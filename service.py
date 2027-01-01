# -*- coding: utf-8 -*-
import os
import json
import time
import traceback
import threading

import xbmc
import xbmcgui
import xbmcvfs

from lib.common import ADDON_PATH, ADDON_DATA_PATH, get_setting, get_skin_name, jsonrpc_request, normalize_addon_settings, notification, log
from lib.playlist_library import EpisodePlayList, get_season_episode

if not os.path.exists(ADDON_DATA_PATH):
    os.makedirs(ADDON_DATA_PATH)

SKIP_DATA_FILE = os.path.join(ADDON_DATA_PATH, 'skip_intro_data.json')

def warmup_xml_cache():
    try:
        # 预读取 XML 文件以利用文件系统缓存
        xml_dir = os.path.join(ADDON_PATH, 'resources', 'skins', 'Default', '1080i')
        target_files = ['Custom_5111_MovieFilter.xml', 'Custom_5111_MovieFilter_Horizon.xml']
        
        for f_name in target_files:
            f_path = os.path.join(xml_dir, f_name)
            if os.path.exists(f_path):
                with open(f_path, 'rb') as f:
                    _ = f.read()
                log(f"Warmed up cache for {f_name}")
    except Exception as e:
        log(f"-----Error warming up XML cache: {e}")

def load_skip_data():
    if not os.path.exists(SKIP_DATA_FILE):
        return {}
    try:
        with open(SKIP_DATA_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        log(f"Error loading skip data: {e}")
        return {}

class TransparentOverlay(xbmcgui.WindowXML):
    """Windows 平台的透明遮罩：PGS 字幕在缩放的画面里被裁切时的修复用窗口。"""

    def __init__(self, *args, **kwargs):
        self.should_close = False
        self.close_action_id = None
        xbmcgui.WindowXML.__init__(self, *args, **kwargs)

    def onInit(self):
        pass

    def onAction(self, action):
        # 收到任何按键操作就关闭自己，由 PlayerMonitor 转发给播放器
        self.close_action_id = action.getId()
        self.should_close = True


class PlayerMonitor(xbmc.Player):
    def __init__(self):
        xbmc.Player.__init__(self)
        self.transparent_overlay = None
        self.last_overlay_close_time = 0
        self.current_outro_time = None
        self.outro_triggered = False
        self.outro_countdown_start = None
        self.cancel_skip = False
        self.current_player_item = None
        self.current_season_info = None

    def refresh_current_player_item(self):
        result = jsonrpc_request({
            "jsonrpc": "2.0",
            "method": "Player.GetItem",
            "params": {
                "properties": ["tvshowid", "showtitle", "season", "episode", "file"],
                "playerid": 1,
            },
            "id": "Player.GetItem",
        }) or {}

        item = result.get('item') if isinstance(result, dict) else None
        if isinstance(item, dict):
            # 统一补齐 episode（第几集），供播放列表补全逻辑直接使用。
            episode_no = item.get('episode')
            try:
                item['episode'] = int(episode_no) if episode_no is not None else None
            except (TypeError, ValueError):
                item['episode'] = None

        self.current_player_item = item
        return self.current_player_item

    def refresh_current_season_info(self):
        item = self.current_player_item
        if not isinstance(item, dict):
            item = self.refresh_current_player_item()
        if not isinstance(item, dict):
            self.current_season_info = None
            return None

        tvshow_id = item.get('tvshowid')
        season = item.get('season')
        if tvshow_id in (None, -1) or season in (None, -1):
            self.current_season_info = None
            return None

        cached = self.current_season_info if isinstance(self.current_season_info, dict) else None
        if cached and cached.get('tvshowid') == int(tvshow_id) and cached.get('season') == int(season):
            return cached

        self.current_season_info = get_season_episode(tvshow_id, season)
        return self.current_season_info

    def get_current_tvshow_info(self):
        item = self.current_player_item
        if not isinstance(item, dict):
            item = self.refresh_current_player_item()
        if not isinstance(item, dict):
            return None, None, None

        try:
            tvshow_id = item.get('tvshowid')
            show_title = item.get('showtitle')
            season = item.get('season')
            if season is None:
                season = -1
            # 1. 优先使用已刮削的剧集信息
            if tvshow_id and tvshow_id != -1:
                return str(tvshow_id), show_title, str(season)
            # 2. 兼容未刮削的文件/文件夹模式
            file_path = item.get('file')
            if file_path:
                # 忽略插件流或 PVR
                if file_path.startswith("plugin://") or file_path.startswith("pvr://"):
                    return None, None, None
                # 使用 os.path 处理路径 (自动适配系统分隔符)
                parent_dir = os.path.dirname(file_path)
                dir_name = os.path.basename(parent_dir)
                if not dir_name:
                    dir_name = "Unknown Folder"
                # 使用 "directory:路径" 作为 ID，如果是不同路径则视为不同剧集
                # 默认季数为 1
                return f"directory:{parent_dir}", dir_name, "1"
        except Exception as e:
            log(f"Error getting TV show info: {e}")
        return None, None, None

    def onAVStarted(self):
        # 视频开始播放（包括切集）时触发
        # 稍微延迟一下，确保元数据已加载
        xbmc.sleep(1000)
        self.refresh_current_player_item()
        self.check_intro()
        self.update_outro_info()
        self.load_iso_subtitles()
        if get_setting('autofill_playlist_on_play') != 'false':
            item = self.current_player_item if isinstance(self.current_player_item, dict) else {}
            if item.get('episode') and item['episode'] != -1:
                log("Auto-fix playlist check...")
                try:
                    self.refresh_current_season_info()
                    EpisodePlayList(
                        current_episode=item['episode'],
                        current_season=self.current_season_info,
                    ).fix_playlist()
                except ValueError as error:
                    # 未刮削/目录模式等场景没有合法的季信息，跳过补全即可。
                    log(f"Auto-fix playlist skipped: {error}")
                except Exception as error:
                    log(f"Auto-fix playlist failed: {error}", xbmc.LOGERROR)
                else:
                    log("Auto-fix playlist check completed.")

    def update_outro_info(self):
        self.current_outro_time = None
        self.outro_triggered = False
        self.outro_countdown_start = None
        self.cancel_skip = False
        
        if not self.isPlayingVideo():
            return

        tvshow_id, show_title, season = self.get_current_tvshow_info()
        if not tvshow_id: return

        data = load_skip_data()
        if tvshow_id not in data: return
        
        record = data[tvshow_id]
        if "seasons" in record and season in record["seasons"]:
            s_data = record["seasons"][season]
            if isinstance(s_data, dict):
                # 获取片尾时长（兼容旧数据里可能保存的字符串数字）
                try:
                    outro_duration = float(s_data.get("outro") or 0)
                except (TypeError, ValueError):
                    outro_duration = 0.0
                if outro_duration > 0:
                    try:
                        total_time = self.getTotalTime()
                        if total_time > 0:
                            # 计算触发时间点 = 总时长 - 片尾时长
                            self.current_outro_time = total_time - outro_duration
                            log(f"Outro skip set for {show_title} S{season}. Duration: {outro_duration}, Trigger at: {self.current_outro_time}")
                    except Exception as e:
                        log(f"Error calculating outro trigger: {e}")

    def check_intro(self):
        if not self.isPlayingVideo():
            return

        tvshow_id, show_title, season = self.get_current_tvshow_info()
        if not tvshow_id:
            return

        data = load_skip_data()
        if tvshow_id not in data:
            return

        record = data[tvshow_id]
        skip_time = 0
        
        if "seasons" in record and season in record["seasons"]:
            val = record["seasons"][season]
            if isinstance(val, dict):
                skip_time = val.get("intro", 0)
            else:
                skip_time = val
        elif "time" in record:
            skip_time = record["time"]

        # 兼容旧数据里可能保存的字符串数字
        try:
            skip_time = float(skip_time or 0)
        except (TypeError, ValueError):
            skip_time = 0.0

        if skip_time > 0:
            try:
                current_time = self.getTime()
                # 如果当前时间小于跳过点（说明在片头范围内），则执行跳过
                if current_time < skip_time:
                    log(f"Auto skipping intro for {show_title} S{season}. Current: {current_time}, Target: {skip_time}")
                    self.seekTime(skip_time)
                    notification(f"自动跳过片头 已跳转至 {int(skip_time)}秒")
            except Exception as e:
                log(f"Error during skip: {e}")

    def load_iso_subtitles(self):
        if get_setting('auto_load_iso_subtitles') != 'true':
            return
        log("Checking for ISO subtitles...")
        try:
            if not self.isPlayingVideo():
                log("Not playing video, skipping ISO subtitle check.")
                return

            item = self.current_player_item
            if not isinstance(item, dict):
                item = self.refresh_current_player_item()

            playing_file = None
            if isinstance(item, dict):
                item_file = item.get('file')
                if item_file:
                    log(f"Player.GetItem returned file: {item_file}")
                    playing_file = item_file

            if not playing_file:
                 log("No playing file found via JSONRPC, skipping ISO subtitle check.")
                 return

            # Skip HTTP/HTTPS streams
            if playing_file.lower().startswith(('http://', 'https://')):
                log("HTTP stream detected, skipping ISO subtitle check.")
                return

            # Strip query parameters if any
            if '?' in playing_file:
                playing_file = playing_file.split('?')[0]
            
            # Check if it's an ISO file
            if not playing_file.lower().endswith('.iso'):
                # log(f"Not an ISO file {playing_file}, skipping ISO subtitle check.")
                return
                
            log(f"ISO file detected: {playing_file}, checking for external subtitles...")
            
            # Get directory and base name
            # Normalize path separators
            playing_file = playing_file.replace('\\', '/')
            last_sep_idx = playing_file.rfind('/')
            
            if last_sep_idx == -1:
                return
                
            dir_path = playing_file[:last_sep_idx + 1]
            file_name = playing_file[last_sep_idx + 1:]
            base_name = file_name[:-4] # remove .iso
            
            # Common subtitle extensions
            sub_exts = ['.srt', '.ass', '.ssa', '.sub', '.smi', '.vtt']
            
            # List directory contents
            dirs, files = xbmcvfs.listdir(dir_path)
            
            # Find matching subtitles
            subtitles_to_load = []
            for f in files:
                f_lower = f.lower()
                base_lower = base_name.lower()
                if any(f_lower.endswith(ext) for ext in sub_exts):
                    if f_lower.startswith(base_lower):
                        remainder = f_lower[len(base_lower):]
                        # Check strict matching (either exact match + ext, or followed by separator)
                        # e.g. movie.srt, movie.en.srt, movie_en.srt
                        if remainder in sub_exts or remainder.startswith('.') or remainder.startswith('-') or remainder.startswith('_'):
                            sub_path = dir_path + f
                            subtitles_to_load.append(sub_path)
            
            # Sort subtitles to have deterministic loading order
            subtitles_to_load.sort()
            
            if subtitles_to_load:
                log(f"Found {len(subtitles_to_load)} external subtitles for ISO: {subtitles_to_load}")
                for sub in subtitles_to_load:
                    self.setSubtitles(sub)
                    log(f"Loaded subtitle: {sub}")
        except Exception as e:
            log(f"Error loading ISO subtitles: {e}")

    def get_video_zoom(self):
        try:
            result = json.loads(xbmc.executeJSONRPC(json.dumps({
                "jsonrpc": "2.0", "method": "Player.GetViewMode", "id": "viewmode"})))
            if 'result' in result and 'zoom' in result['result']:
                return float(result['result']['zoom'])
        except Exception:
            pass
        return 1.0

    def get_screen_aspect_ratio(self):
        try:
            width = float(xbmc.getInfoLabel('System.ScreenWidth'))
            height = float(xbmc.getInfoLabel('System.ScreenHeight'))
            if height > 0:
                return width / height
        except Exception:
            pass
        return 0.0

    def close_transparent_overlay(self):
        if not self.transparent_overlay:
            return
        try:
            self.transparent_overlay.close()
        except Exception as e:
            log(f"Error closing transparent overlay: {e}", xbmc.LOGERROR)
        finally:
            self.transparent_overlay = None

    def show_transparent_overlay(self):
        if self.transparent_overlay:
            return
        try:
            self.transparent_overlay = TransparentOverlay(
                'script-transparent-overlay.xml', ADDON_PATH, 'Default', '1080i')
            self.transparent_overlay.show()
        except Exception as e:
            log(f"Error showing transparent overlay: {e}", xbmc.LOGERROR)

    def check_overlay_visibility(self):
        """Windows 平台：画面缩放且无其他 OSD 时显示透明遮罩，并把按键转发给播放器。"""
        if self.transparent_overlay and self.transparent_overlay.should_close:
            action_id = self.transparent_overlay.close_action_id
            self.close_transparent_overlay()
            self.last_overlay_close_time = time.time()
            if xbmcgui.getCurrentWindowId() == 10000:
                xbmc.executebuiltin("ActivateWindow(fullscreenvideo)")
            action_map = {
                1: "stepback", 2: "stepforward", 3: "bigstepforward", 4: "bigstepback",
                5: "pageup", 6: "pagedown", 7: "osd", 8: "highlight", 9: "parentdir",
                10: "back", 11: "info", 13: "stop", 14: "skipnext", 15: "skipprevious",
                18: "fullscreen", 19: "aspectratio", 20: "stepforward", 21: "stepback",
                22: "bigstepforward", 23: "bigstepback", 24: "osd", 25: "showsubtitles",
                26: "nextsubtitle", 36: "fullscreen", 76: "smallstepback",
                77: "fastforward", 78: "rewind", 79: "play", 88: "volumeup",
                89: "volumedown", 91: "mute", 92: "back",
                100: "leftclick", 101: "rightclick", 102: "middleclick",
                103: "doubleclick", 104: "wheelup", 105: "wheeldown",
                106: "mousedrag", 107: "mousemove",
            }
            action_str = action_map.get(action_id)
            if action_str:
                xbmc.executebuiltin(f"Action({action_str})")
            else:
                log(f"Unmapped overlay action ID: {action_id}", xbmc.LOGWARNING)
            return

        if time.time() - self.last_overlay_close_time < 1.5:
            return

        # 仅 Windows 平台启用
        if not xbmc.getCondVisibility("System.Platform.Windows"):
            return

        if not self.isPlayingVideo():
            if self.transparent_overlay:
                self.close_transparent_overlay()
            return

        should_show = False
        if self.get_screen_aspect_ratio() > 1.8 and self.get_video_zoom() > 1.01:
            if xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)"):
                has_osd = xbmc.getCondVisibility("Window.IsVisible(videoosd)")
                has_seekbar = (xbmc.getCondVisibility("Window.IsVisible(seekbar)") or
                               xbmc.getCondVisibility("Window.IsVisible(playercontrols)"))
                has_dialog = xbmc.getCondVisibility("System.HasActiveModalDialog")
                should_show = not (has_osd or has_seekbar or has_dialog)
            elif self.transparent_overlay:
                should_show = True

        if self.transparent_overlay:
            if not should_show:
                self.close_transparent_overlay()
        elif should_show:
            self.show_transparent_overlay()

    def onPlayBackStopped(self):
        self.close_transparent_overlay()

    def onPlayBackEnded(self):
        self.close_transparent_overlay()


class SkipCountdownWindow(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kwargs):
        xbmcgui.WindowXMLDialog.__init__(self, *args, **kwargs)
        self.cancelled = False
        self.is_ready = False
        
    def onInit(self):
        self.is_ready = True
        
    def onAction(self, action):
        action_id = action.getId()
        # 10: ACTION_PREVIOUS_MENU, 92: ACTION_NAV_BACK
        if action_id in [10, 92]:
            self.cancelled = True
            self.close()
        # 转发常用播放控制按键 (避免被模态窗口拦截)
        elif action_id in [1, 15]: # Left, StepBack
            xbmc.executebuiltin("PlayerControl(SmallSkipBackward)")
        elif action_id in [2, 14]: # Right, StepForward
            xbmc.executebuiltin("PlayerControl(SmallSkipForward)")
        elif action_id in [3, 20]: # Up, BigStepForward
            xbmc.executebuiltin("PlayerControl(BigSkipForward)")
        elif action_id in [4, 21]: # Down, BigStepBack
            xbmc.executebuiltin("PlayerControl(BigSkipBackward)")
        elif action_id == 7: # Select/Enter -> OSD
            xbmc.executebuiltin("ActivateWindow(VideoOSD)")
        elif action_id == 77: # PlayerForward
            xbmc.executebuiltin("PlayerControl(Forward)")
        elif action_id == 78: # PlayerRewind
            xbmc.executebuiltin("PlayerControl(Rewind)")
        elif action_id == 12: # Pause/Play
             xbmc.executebuiltin("PlayerControl(Play)")
            
    def update_text(self, text):
        if not self.is_ready: return
        try:
            # 确保控件存在
            ctrl = self.getControl(100)
            if ctrl:
                ctrl.setLabel(text)
        except:
            pass

def set_rounded():
    # 1. Set Rounded Posters Property（自带圆角遮罩，默认开启）
    style = get_setting('style') or 'auto'
    if style == 'rounded':
        use_rounded = True
    elif style == 'square':
        use_rounded = False
    else:
        use_rounded = True
    if use_rounded:
        xbmc.executebuiltin('SetProperty(MFG.UseRounded,true,home)')
    else:
        xbmc.executebuiltin('ClearProperty(MFG.UseRounded,home)')

def init_skin_properties():
    set_rounded()
    # 1. Set current skin ID as a window property for use in context menu visibility conditions
    xbmc.executebuiltin('SetProperty(MFG.SkinID,' + xbmc.getSkinDir() + ',home)')
    # 2. 主题色：皮肤提供高亮色时跟随皮肤，否则用自带 AF3 风格强调色
    accent = xbmc.getInfoLabel('Skin.String(focuscolor.name)').strip() or 'FF607D8B'
    progress = xbmc.getInfoLabel('Skin.String(watchedprogresscolor.name)').strip() or 'FF03B585'
    xbmc.executebuiltin('SetProperty(MFG.FocusColor,' + accent + ',home)')
    xbmc.executebuiltin('SetProperty(MFG.ProgressBarColor,' + progress + ',home)')
    xbmc.executebuiltin('SetProperty(MFG.CenterWindow,true,home)')
    
    # 3. Initialize Return Targets for Navigation Memory
    # UP Targets (Default Down)
    xbmc.executebuiltin('SetProperty(Return_1013,6001,home)')
    xbmc.executebuiltin('SetProperty(Return_6004,2005,home)')
    xbmc.executebuiltin('SetProperty(Return_6006,2007,home)')
    xbmc.executebuiltin('SetProperty(Return_4003,5003,home)')
    xbmc.executebuiltin('SetProperty(Return_4004,5005,home)')
    xbmc.executebuiltin('SetProperty(Return_3004,2005,home)')
    xbmc.executebuiltin('SetProperty(Return_Key6,6001,home)')
    xbmc.executebuiltin('SetProperty(Return_KeyClr,4001,home)')
    
    # DOWN Targets (Default Up)
    xbmc.executebuiltin('SetProperty(Return_4005,3006,home)')
    xbmc.executebuiltin('SetProperty(Return_4007,3008,home)')
    xbmc.executebuiltin('SetProperty(Return_4010,3012,home)')

if __name__ == '__main__':
    log("Service started")    
    # Start prefetch thread
    threading.Thread(target=warmup_xml_cache).start()

    init_skin_properties()

    # 修复 CEBOX 定制版遗留的非法设置（filter_limit/search_limit 为 0）
    normalize_addon_settings()

    # 预热筛选按钮可用性（按片库内容隐藏空筛选项），避免首次打开窗口卡顿
    def _warmup_availability():
        try:
            from lib.window_handler import _update_filter_availability
            _update_filter_availability(force=True)
            log("Filter availability pre-warmed")
        except Exception as error:
            log(f"Filter availability pre-warm failed: {error}")

    threading.Thread(target=_warmup_availability).start()
    monitor = xbmc.Monitor()
    player = PlayerMonitor()
    
    countdown_window = None
    countdown_thread = None
    
    # 倒计时状态
    countdown_active = False
    countdown_remaining = 0.0
    last_tick_time = time.time()
    
    # 记录上一次的皮肤 ID，用于检测皮肤切换
    last_skin = xbmc.getSkinDir()
    last_style = get_setting('style') or 'auto'
    while not monitor.abortRequested():
        # 1. 检测皮肤切换
        current_skin = xbmc.getSkinDir()
        if current_skin != last_skin:
            log(f"Skin changed from {last_skin} to {current_skin}. Re-initializing properties.")
            last_skin = current_skin
            init_skin_properties()
        
        # 检查风格变更
        current_style = get_setting('style') or 'auto'
        if current_style != last_style:
            log(f"Style setting changed from {last_style} to {current_style}. Re-evaluating rounded settings.")
            last_style = current_style
            set_rounded()

        # Windows 透明遮罩修复（其他平台内部直接返回）
        try:
            player.check_overlay_visibility()
        except Exception as error:
            log(f"Overlay check failed: {error}", xbmc.LOGERROR)

        current_tick_time = time.time()
        dt = current_tick_time - last_tick_time
        last_tick_time = current_tick_time
        
        # 检查是否需要重新加载数据
        if xbmcgui.Window(10000).getProperty("MFG.Reload") == "true":
            xbmcgui.Window(10000).clearProperty("MFG.Reload")
            log("Reload signal received, updating info...")
            player.update_outro_info()
            # 重置倒计时状态
            countdown_active = False

        # 检查片尾跳过
        if player.isPlayingVideo() and player.current_outro_time:
            try:
                current_time = player.getTime()
                trigger_time = player.current_outro_time
                # 设定触发范围起点 (提前6秒)
                start_threshold = trigger_time - 6
                
                if current_time < start_threshold:
                    # 在片尾范围之前：重置所有状态，允许再次触发
                    if player.cancel_skip: 
                        player.cancel_skip = False
                    # if player.outro_triggered: 
                    #     player.outro_triggered = False
                    
                    if countdown_active:
                        countdown_active = False
                        log("Playback time before outro range. Resetting countdown.")
                    
                    if countdown_window:
                        countdown_window.close()
                        if countdown_thread: countdown_thread.join()
                        countdown_window = None
                        countdown_thread = None

                elif not player.outro_triggered and not player.cancel_skip:
                    # 检查冷却时间 (防止重复触发)


                    # 在片尾范围内，且未触发/未取消：执行倒计时
                    
                    # 如果倒计时未激活，则初始化
                    if not countdown_active:
                        countdown_active = True
                        countdown_remaining = 6.0
                        log(f"Entered outro range. Starting countdown: {countdown_remaining}s")
                    
                    # 如果未暂停，则递减倒计时
                    if not xbmc.getCondVisibility("Player.Paused"):
                        countdown_remaining -= dt
                    
                    # 初始化倒计时窗口
                    if not countdown_window:
                        countdown_window = SkipCountdownWindow("notification_overlay.xml", ADDON_PATH)
                        # 在新线程中显示窗口，以免阻塞主循环
                        countdown_thread = threading.Thread(target=countdown_window.doModal)
                        countdown_thread.start()
                    
                    # 更新提示文字
                    display_seconds = int(countdown_remaining) + 1 # 向上取整显示
                    countdown_window.update_text(f"即将跳过片尾... {display_seconds}秒 (按返回取消)")
                    
                    # 检查是否被用户取消
                    if countdown_window.cancelled:
                        player.cancel_skip = True
                        notification("自动跳过片尾 已取消")
                        # 清理窗口
                        if countdown_thread and countdown_thread.is_alive():
                            countdown_thread.join()
                        countdown_window = None
                        countdown_thread = None
                        countdown_active = False
                        continue

                    # 倒计时结束，触发跳过
                    if countdown_remaining <= 0:
                        player.outro_triggered = True
                        log("Countdown finished. Auto skipping outro -> Next episode")
                        # notification("自动跳过片尾")
                        # 关闭窗口
                        if countdown_window:
                            countdown_window.close()
                            if countdown_thread and countdown_thread.is_alive():
                                countdown_thread.join()
                            countdown_window = None
                            countdown_thread = None
                            
                        xbmc.executebuiltin("PlayerControl(Next)")
                        countdown_active = False

            except Exception as e:
                log(f"Error checking outro: {e}")
                log(traceback.format_exc())
                # 出错时清理窗口
                if countdown_window:
                    countdown_window.close()
                    countdown_window = None
                countdown_active = False
        else:
            # 不满足跳过条件（如暂停、停止、已跳过、已取消），清理窗口
            if countdown_window:
                countdown_window.close()
                if countdown_thread: countdown_thread.join()
                countdown_window = None
                countdown_thread = None
            countdown_active = False
        
        if monitor.waitForAbort(0.3):
            break
