# -*- coding: utf-8 -*-
import os
import sys
import urllib.parse
import json
import time
import base64
import uuid

import xbmc
import xbmcgui
import xbmcplugin

from lib.common import ADDON_PATH, ADDON_DATA_PATH, get_addon, get_setting, get_skin_name, jsonrpc_request, normalize_addon_settings, notification, log
from lib import filter_cache, library_access
from lib import video_library as library
from lib import wall
from lib import emby
from lib.playlist_library import get_autoplay_next_values, set_autoplay_next_values

if not os.path.exists(ADDON_DATA_PATH):
    os.makedirs(ADDON_DATA_PATH)
SKIP_DATA_FILE = os.path.join(ADDON_DATA_PATH, 'skip_intro_data.json')
PAGER_SIZE = 300
try:
    HANDLE = int(sys.argv[1])
except (IndexError, ValueError):
    HANDLE = -1


def load_skip_data():
    if not os.path.exists(SKIP_DATA_FILE):
        return {}
    try:
        with open(SKIP_DATA_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        log(f"Error loading skip data: {e}")
        return {}

def save_skip_data(data):
    try:
        with open(SKIP_DATA_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception as e:
        log(f"Error saving skip data: {e}")

def get_current_tvshow_info():
    try:
        # 使用 JSON-RPC 获取可靠的 ID 和标题
        result = jsonrpc_request({
            "jsonrpc": "2.0",
            "method": "Player.GetItem",
            "params": {
                "properties": ["tvshowid", "showtitle", "season", "file"],
                "playerid": 1,
            },
            "id": 1,
        }) or {}

        if 'item' in result:
            item = result['item']
            tvshow_id = item.get('tvshowid')
            show_title = item.get('showtitle')
            season = item.get('season', -1)
            
            # 1. 优先使用已刮削的剧集信息
            if tvshow_id and tvshow_id != -1 and show_title:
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


def ensure_autoplay_next_setting_after_mark(tvshow_id):
    if not tvshow_id:
        return

    item_type = ""
    result = jsonrpc_request({
        "jsonrpc": "2.0",
        "method": "Player.GetItem",
        "params": {
            "playerid": 1,
        },
        "id": "Player.GetItem",
    }) or {}
    if isinstance(result, dict):
        item = result.get("item") or {}
        item_type = str(item.get("type") or "").lower()

    # 仅对剧集或目录模式提示；电影/音乐视频不处理。
    if item_type in ("movie", "musicvideo") and not str(tvshow_id).startswith("directory:"):
        return

    if str(tvshow_id).startswith("directory:"):
        required_value = 4
        required_label = "未分类"
    else:
        required_value = 2
        required_label = "剧集"

    current_values = get_autoplay_next_values()
    if required_value in current_values:
        return

    message = (
        f"跳过片头/片尾需要打开设置-播放器-自动播放下一集({required_label})。\n"
        "是否自动添加该设置并退出，然后手动重新播放？"
    )
    confirmed = xbmcgui.Dialog().yesno(
        "自动播放下一集未开启",
        message,
        yeslabel="确定",
        nolabel="取消",
    )
    if not confirmed:
        return

    new_values = current_values + [required_value]
    if not set_autoplay_next_values(new_values):
        notification("自动添加设置失败，请手动开启", sound=True)
        return

    try:
        player = xbmc.Player()
        if player.isPlayingVideo():
            player.stop()
    except Exception as e:
        log(f"Error stopping playback after setting autoplay next: {e}")
    # notification(f"已自动开启自动播放下一集({required_label})，已退出播放，请手动重新播放", duration=2800)

def record_skip_point():
    # 1. 尝试处理 ISO 电影的历史进度跳转
    try:
        player = xbmc.Player()
        if player.isPlayingVideo():
            playing_file = player.getPlayingFile()
            # 检查是否为蓝光 ISO (包含 bluray:// 和 .mpls)
            if playing_file.endswith("iso") or playing_file.endswith("ISO") or ("bluray://" in playing_file and ".mpls" in playing_file):
                # 获取当前电影 ID
                res_json = jsonrpc_request({
                    "jsonrpc": "2.0",
                    "method": "Player.GetItem",
                    "params": {"properties": ["file"], "playerid": 1},
                    "id": "get_item_db",
                }) or {}

                if 'item' in res_json:
                    item = res_json['item']
                    movie_id = item.get('id')
                    media_type = item.get('type')
                    
                    if movie_id and media_type == 'movie':
                        # 通过所选片库访问方式获取历史进度。
                        res_resume_json = library_access.get_access().read({
                            "jsonrpc": "2.0",
                            "method": "VideoLibrary.GetMovieDetails",
                            "params": {
                                "movieid": movie_id,
                                "properties": ["resume"],
                            },
                            "id": "get_resume",
                        }) or {}

                        if 'moviedetails' in res_resume_json:
                            details = res_resume_json['moviedetails']
                            resume = details.get('resume', {})
                            position = resume.get('position', 0)
                            
                            if position > 0:
                                notification(f"跳转至历史进度 {int(position)}秒")
                                player.seekTime(position)
                                return # 成功跳转，直接返回
    except Exception as e:
        log(f"Error in ISO jump logic: {e}")

    # 2. 原有的剧集跳过逻辑
    tvshow_id, show_title, season = get_current_tvshow_info()
    if not tvshow_id:
        notification("无法识别剧集或文件夹信息", sound=True)
        return

    try:
        player = xbmc.Player()
        current_time = player.getTime()
        total_time = player.getTotalTime()
        
        if total_time <= 0:
            return

        percentage = (current_time / total_time) * 100
        data = load_skip_data()
        
        if tvshow_id not in data:
            data[tvshow_id] = {"title": show_title, "seasons": {}}
        elif "time" in data[tvshow_id]:
            # 迁移旧格式
            old_time = data[tvshow_id]["time"]
            data[tvshow_id] = {"title": show_title, "seasons": {"1": {"intro": old_time}}}
            del data[tvshow_id]["time"]
        
        if "seasons" not in data[tvshow_id]:
            data[tvshow_id]["seasons"] = {}
            
        data[tvshow_id]["title"] = show_title 
        
        # 获取现有的季数据
        season_data = data[tvshow_id]["seasons"].get(season, {})
        # 处理旧格式（如果只是一个数字）
        if isinstance(season_data, (int, float)):
            season_data = {"intro": season_data}
            
        msg = ""
        if percentage < 20:
            season_data["intro"] = current_time
            m, s = divmod(int(current_time), 60)
            msg = f"已记录片头: {m:02d}:{s:02d}"
        elif percentage > 80:
            # 记录片尾时长 (总时长 - 当前时间)
            outro_duration = total_time - current_time
            season_data["outro"] = outro_duration
            m, s = divmod(int(outro_duration), 60)
            msg = f"已记录片尾时长: {m:02d}:{s:02d}"
        else:
            
            notification("请在剧集前或后20%时间段内调用", sound=True)
            return

        data[tvshow_id]["seasons"][season] = season_data
        save_skip_data(data)
        
        # 通知 service 重新加载数据
        xbmcgui.Window(10000).setProperty("MFG.Reload", "true")
        
        notification(f"{msg} (第{season}季)")
        log(f"Recorded skip point for {show_title} Season {season}: {season_data}")
        ensure_autoplay_next_setting_after_mark(tvshow_id)
        
    except Exception as e:
        log(f"Error recording skip point: {e}")
        notification("无法记录请查阅日志", sound=True)

def delete_skip_point():
    tvshow_id, show_title, season = get_current_tvshow_info()
    if not tvshow_id:
        notification("无法识别剧集或文件夹信息", sound=True)
        return

    try:
        player = xbmc.Player()
        current_time = player.getTime()
        total_time = player.getTotalTime()
        
        if total_time <= 0:
            return

        percentage = (current_time / total_time) * 100
        data = load_skip_data()
        
        if tvshow_id not in data or "seasons" not in data[tvshow_id] or season not in data[tvshow_id]["seasons"]:
            notification("无片头片尾标记点", sound=True)
            return

        season_data = data[tvshow_id]["seasons"][season]
        if isinstance(season_data, (int, float)):
             season_data = {"intro": season_data}

        msg = ""
        if percentage < 20:
            if "intro" in season_data:
                del season_data["intro"]
                msg = "已删除片头记录"
            else:
                msg = "当前无片头记录"
        elif percentage > 80:
            if "outro" in season_data:
                del season_data["outro"]
                msg = "已删除片尾记录"
            else:
                msg = "当前无片尾记录"
        else:
            notification("删除失败 请在剧集前或后20%时间段内调用", sound=True)
            return

        # Clean up empty dicts
        if not season_data:
            del data[tvshow_id]["seasons"][season]
        else:
            data[tvshow_id]["seasons"][season] = season_data
            
        if not data[tvshow_id]["seasons"]:
            del data[tvshow_id]

        save_skip_data(data)
        
        # 通知 service 重新加载数据
        xbmcgui.Window(10000).setProperty("MFG.Reload", "true")
        notification(msg)
        
    except Exception as e:
        log(f"Error deleting skip point: {e}")
        notification("删除错误", sound=True)

def open_playing_tvshow():
    # xbmc.executebuiltin("Dialog.Close(all,true)")
    # xbmc.sleep(100)
    
    try:
        if not xbmc.Player().isPlayingVideo():
            return
            
        json_query = {
            "jsonrpc": "2.0",
            "method": "Player.GetItem",
            "params": {
                "properties": ["tvshowid", "season"],
                "playerid": 1
            },
            "id": 1
        }
        response = jsonrpc_request(json_query) or {}

        if 'item' in response:
            item = response['item']
            tvshow_id = item.get('tvshowid')
            season = item.get('season', -1)
            item_type = item.get('type')
            
            if item_type == 'episode' and tvshow_id and tvshow_id != -1:
                if season != -1:
                    log(f"Opening TVShow ID: {tvshow_id} Season: {season}")
                    path = f"videodb://tvshows/titles/{tvshow_id}/{season}/"
                else:
                    log(f"Opening TVShow ID: {tvshow_id}")
                    path = f"videodb://tvshows/titles/{tvshow_id}/"
                xbmc.executebuiltin(f"ActivateWindow(Videos,{path},return)")
            else:
                log("Current playing item is not a TV show, opening Playlist")
                xbmc.executebuiltin("ActivateWindow(VideoPlaylist)")
    except Exception as e:
        log(f"Error opening playing tvshow: {e}")

def force_prev():
    try:
        player = xbmc.Player()
        if not player.isPlaying():
            return
        
        # 统一使用播放列表逻辑，不再单独处理剧集
        if player.isPlayingVideo():
            playlist_id = xbmc.PLAYLIST_VIDEO
        else:
            playlist_id = xbmc.PLAYLIST_MUSIC
            
        pl = xbmc.PlayList(playlist_id)
        pos = pl.getposition()
        
        if pos > 0:
            log(f"ForcePrev: Jumping to playlist pos {pos-1}")
            
            # 获取 active player id
            active_player_id = 1
            try:
                p_res = jsonrpc_request({
                    "jsonrpc": "2.0",
                    "method": "Player.GetActivePlayers",
                    "id": 1,
                }) or []
                if len(p_res) > 0:
                    active_player_id = p_res[0]['playerid']
            except: pass

            json_query_goto = {
                "jsonrpc": "2.0",
                "method": "Player.GoTo",
                "params": {
                    "playerid": active_player_id,
                    "to": pos - 1
                },
                "id": 1
            }
            jsonrpc_request(json_query_goto)
        else:
            log("ForcePrev: At start of playlist, restarting")
            notification("已是第一个")
            player.seekTime(0)

    except Exception as e:
        log(f"Error in force_prev: {e}")
        notification("操作失败", sound=True)

def set_subtitle(index_str):
    log(f"set_subtitle called with index: {index_str}")
    try:
        if index_str is None:
            log("Error: index is None")
            return
            
        index = int(index_str)
        log(f"Setting subtitle to index: {index}")
        player = xbmc.Player()
        if not player.isPlaying(): 
            log("Player not playing, aborting")
            return
        
        # Get current state to decide toggle
        current_index = -1
        is_enabled = False
        
        try:
            r = jsonrpc_request({
                "jsonrpc": "2.0",
                "method": "Player.GetProperties",
                "params": {"playerid": 1, "properties": ["subtitleenabled", "currentsubtitle"]},
                "id": 1,
            }) or {}
            if r:
                is_enabled = r.get('subtitleenabled', False)
                current_stream = r.get('currentsubtitle', {})
                current_index = current_stream.get('index', -1)
        except: pass
        
        if is_enabled and index == current_index:
             player.showSubtitles(False)
             notification("字幕已关闭")
        else:
             player.setSubtitleStream(index)
             player.showSubtitles(True)
        notification("字幕已切换")
        # Refresh the list to update selection state
        populate_subtitle_list()
             
    except Exception as e:
        log(f"Error setting subtitle: {e}")

def populate_subtitle_list():
    log("populate_subtitle_list function started")
    from lib.media_info import get_subtitle_items
    display_items, current_index, is_enabled, player = get_subtitle_items(suppress_warning=True)
    
    # Try to find the control in VideoOSD (12901)
    potential_windows = [12901, 2901]
    current_dialog = xbmcgui.getCurrentWindowDialogId()
    if current_dialog:
        potential_windows.insert(0, current_dialog)
        
    log(f"Debug Window IDs - Window: {xbmcgui.getCurrentWindowId()}, Dialog: {xbmcgui.getCurrentWindowDialogId()}")
    for win_id in potential_windows:
        try:
            win = xbmcgui.Window(win_id)
            try:
                ctrl = win.getControl(80000)
                log(f"Found OSD control 80000 in window {win_id}")
                log("Populating OSD list 80000")
                ctrl.reset()
                
                if not display_items:
                    return

                active_pos = -1
                for i, item in enumerate(display_items):
                    li = xbmcgui.ListItem(label=item['label'])
                    li.setProperty("index", str(item['index'])) # Real index
                    if item['is_active']:
                        li.setProperty("IsActive", "true")
                        li.select(True)
                        active_pos = i
                    ctrl.addItem(li)
                
                if active_pos != -1:
                    ctrl.selectItem(active_pos)

                xbmcgui.Window(10000).setProperty("OSDSubtitleListOpen", "false")
                return
            except:
                pass
        except:
            pass
    log("OSD control 80000 not found in windows 12901")

def open_media_selector(initial_tab):
    """打开统一字幕/音轨选择器，initial_tab 为 'subtitle' 或 'audio'。"""
    from lib import window_handler
    position = get_setting('osd_selector_position') or 'center'
    valid_positions = {'top_left', 'top_right', 'center', 'bottom_left', 'bottom_right'}
    if position not in valid_positions:
        position = 'center'
    xbmcgui.Window(10000).setProperty("MFG.SelectorPosition", position)
    raw_value = get_setting('osd_selector_bg_opacity') or '90'
    try:
        percent = int(raw_value)
    except Exception:
        percent = 90
    percent = max(0, min(100, percent))
    alpha = int(round((percent / 100.0) * 255))
    xbmcgui.Window(10000).setProperty("MFG.SelectorBgColor", '{:02X}FFFFFF'.format(alpha))
    xbmcgui.Window(10000).setProperty("MFG.SelectorTab", initial_tab)
    w = window_handler.MediaSelectWindow('Custom_1112_MediaSelect.xml', ADDON_PATH, 'Default', '1080i')
    w.setInitialTab(initial_tab)
    w.doModal()
    del w


def select_subtitle():
    log("select_subtitle function started")
    open_media_selector("subtitle")


def open_osd_subtitle_list():
    from lib.media_info import get_subtitle_items
    display_items, current_index, is_enabled, player = get_subtitle_items()
    if not display_items:
        return

    from lib import window_handler
    w = window_handler.OSDListWindow('Custom_1113_OSDSubtitleList.xml', ADDON_PATH, 'Default', '1080i')
    w.setItems(display_items)

    def on_select(item):
        real_index = item["index"]
        try:
            _player = xbmc.Player()
            if is_enabled and real_index == current_index:
                _player.showSubtitles(False)
                notification("字幕已关闭")
            else:
                _player.setSubtitleStream(real_index)
                _player.showSubtitles(True)
                notification(f"字幕已切换至: {item['label'].strip()}")
            xbmcgui.Window(10000).setProperty("OSDSubtitleListOpen", "true")
        except:
            pass

    w.setCallback(on_select)
    xbmcgui.Window(10000).setProperty("OSDSubtitleListOpen", "true")
    w.doModal()
    del w

def select_audio():
    log("select_audio function started")
    open_media_selector("audio")


def populate_audio_list():
    log("populate_audio_list function started")
    from lib.media_info import get_audio_items
    display_items, current_index = get_audio_items(suppress_warning=True)
    
    # Try to find the control in VideoOSD (12901)
    potential_windows = [12901, 2901]
    current_dialog = xbmcgui.getCurrentWindowDialogId()
    if current_dialog:
        potential_windows.insert(0, current_dialog)
        
    for win_id in potential_windows:
        try:
            win = xbmcgui.Window(win_id)
            try:
                # Use control 80001 for audio list
                ctrl = win.getControl(80001)
                log(f"Found OSD control 80001 in window {win_id}")
                ctrl.reset()
                
                if not display_items:
                    return

                active_pos = -1
                for i, item in enumerate(display_items):
                    li = xbmcgui.ListItem(label=item['label'])
                    li.setProperty("index", str(item['index'])) # Real index
                    if item['is_active']:
                        li.setProperty("IsActive", "true")
                        li.select(True)
                        active_pos = i
                    ctrl.addItem(li)
                
                if active_pos != -1:
                    ctrl.selectItem(active_pos)

                xbmcgui.Window(10000).setProperty("OSDAudioListOpen", "false")
                return
            except:
                pass
        except:
            pass
    log("OSD control 80001 not found in windows 12901")

def open_osd_audio_list():
    from lib.media_info import get_audio_items
    display_items, current_index = get_audio_items()
    if not display_items:
        return

    from lib import window_handler
    w = window_handler.OSDListWindow('Custom_1115_OSDAudioList.xml', ADDON_PATH, 'Default', '1080i')
    w.setItems(display_items)

    def on_select(item):
        real_index = item["index"]
        try:
            _player = xbmc.Player()
            if real_index == current_index:
                notification("已是当前音轨")
            else:
                _player.setAudioStream(real_index)
                notification(f"音轨已切换至: {item['label'].strip()}")
            xbmcgui.Window(10000).setProperty("OSDAudioListOpen", "true")
        except:
            pass

    w.setCallback(on_select)
    xbmcgui.Window(10000).setProperty("OSDAudioListOpen", "true")
    w.doModal()
    del w

def set_home_background(image):
    # Show dialog
    dialog = xbmcgui.Dialog()
    options = ["设为全局背景", "重置背景"] # Set as Global Background, Reset Background
    # Use contextmenu instead of select for a smaller dialog
    ret = dialog.contextmenu(options)
    
    if ret == 0:
        if image:
            xbmc.executebuiltin(f'Skin.SetString(CustomHomeBackground,{image})')
            # 使用插件图标代替默认的 info 图标
            notification("全局背景已更新")
        else:
            notification("错误:无法获取当前背景图片", sound=True)
    elif ret == 1:
        xbmc.executebuiltin('Skin.SetString(CustomHomeBackground,)')
        notification("背景已重置, 全局背景已恢复默认")

_WALL_XML_TAGS = ('left', 'top', 'width', 'height', 'centertop', 'centerleft',
                  'centerright', 'centerbottom', 'bordersize')


def _scale_wall_xml(text, scale):
    """按 GUI 分辨率缩放窗口坐标（字体由皮肤负责，不缩放）。"""
    tag_pattern = re.compile(r'<(' + '|'.join(_WALL_XML_TAGS) + r')>([^<]*)</\1>')

    def scale_tag(match):
        tag, raw = match.group(1), match.group(2).strip()
        if not raw or '%' in raw or '$' in raw:
            return match.group(0)
        try:
            value = float(raw)
        except ValueError:
            return match.group(0)
        return '<%s>%d</%s>' % (tag, int(round(value * scale)), tag)

    text = tag_pattern.sub(scale_tag, text)

    layout_pattern = re.compile(r'<(itemlayout|focusedlayout) width="(\d+)" height="(\d+)"')

    def scale_layout(match):
        width = int(round(int(match.group(2)) * scale))
        height = int(round(int(match.group(3)) * scale))
        return '<%s width="%d" height="%d"' % (match.group(1), width, height)

    return layout_pattern.sub(scale_layout, text)


def _scaled_window_xml(xml_file):
    """GUI 分辨率非 1920 时生成一份按比例缩放的窗口 XML（缓存到插件目录）。"""
    try:
        screen_width = int(xbmcgui.getScreenWidth())
    except Exception:
        try:
            screen_width = int(xbmc.getInfoLabel('System.ScreenWidth') or 1920)
        except (TypeError, ValueError):
            screen_width = 1920
    if screen_width <= 0 or abs(screen_width - 1920) < 8:
        return xml_file
    scale = screen_width / 1920.0
    base_dir = os.path.join(ADDON_PATH, 'resources', 'skins', 'Default', '1080i')
    source = os.path.join(base_dir, xml_file)
    if not os.path.exists(source):
        return xml_file
    scaled_name = xml_file.replace('.xml', '_%dx.xml' % screen_width)
    scaled_path = os.path.join(base_dir, scaled_name)
    try:
        if (not os.path.exists(scaled_path) or
                os.path.getmtime(scaled_path) < os.path.getmtime(source)):
            with open(source, 'r', encoding='utf-8') as handle:
                content = handle.read()
            with open(scaled_path, 'w', encoding='utf-8') as handle:
                handle.write(_scale_wall_xml(content, scale))
            log(f"Generated scaled window {scaled_name} (scale={scale:.3f})")
        return scaled_name
    except Exception as error:
        log(f"Scaled window generation failed: {error}")
        return xml_file


def _open_wall_window(xml_file, prefetch=True, query=None):
    """打开海报墙窗口（5111 首页 / 5112 全部 / 5113 搜索 / 5114 类型页）。"""
    home = xbmcgui.Window(10000)
    home.clearProperty("MFG.T9Input")
    home.clearProperty("MFG.IsRefreshing")
    xml_file = _scaled_window_xml(xml_file)
    reload_id = "first_" + uuid.uuid4().hex
    access = library_access.get_access()
    if prefetch and access.available:
        filter_cache.start(reload_id, query or _filter_query(), access)
    try:
        home.setProperty("MFG.ReloadID", reload_id)
        from lib import window_handler
        w = window_handler.FilterWindow(xml_file, ADDON_PATH, 'Default', '1080i')
        w.doModal()
        w.cleanup()
    finally:
        if prefetch and access.available:
            filter_cache.discard(reload_id)


def _wall_total_count():
    try:
        return wall.total_count(library_access.get_access())
    except Exception as e:
        log(f"Error getting total count: {e}")
        return 0


def launch_t9():
    log("Launching poster wall window")
    access = library_access.get_access()
    if access.available and _wall_total_count() == 0:
        log("Library empty, showing empty state")
        _open_wall_window('Custom_1111_EmptyState.xml', prefetch=False)
        return

    home = xbmcgui.Window(10000)
    home.clearProperty("MFG.LibraryTag")
    home.setProperty("MFG.PageTitle", "全部影片")
    try:
        home.setProperty("MFG.HasEmbyLibraries", "true" if emby.available() else "false")
        pending = emby.sync_pending()
        home.setProperty("MFG.EmbySyncText",
                         ('同步中 %d' % pending) if pending else "")
    except Exception as error:
        log(f"Emby detection failed: {error}")
        home.setProperty("MFG.HasEmbyLibraries", "false")

    skin_name = get_skin_name()
    xml_file = 'Custom_5111_MovieFilter.xml'

    if skin_name == "horizon":
        # Horizon 2 does not have font10/font12/font13.
        # Generate a specific XML with valid fonts if it doesn't exist.
        base_dir = os.path.join(ADDON_PATH, 'resources', 'skins', 'Default', '1080i')
        horizon_xml = 'Custom_5111_MovieFilter_Horizon.xml'
        horizon_xml_path = os.path.join(base_dir, horizon_xml)

        if not os.path.exists(horizon_xml_path):
            log("Generating Horizon specific XML...")
            src_xml_path = os.path.join(base_dir, xml_file)
            try:
                with open(src_xml_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                # Replace fonts with Horizon equivalents
                content = content.replace('font10', 'font_tiny')
                content = content.replace('font12', 'font_mini')
                content = content.replace('font13', 'font_small')

                with open(horizon_xml_path, 'w', encoding='utf-8') as f:
                    f.write(content)
                log(f"Generated {horizon_xml}")
            except Exception as e:
                log(f"Error generating Horizon XML: {e}")

        if os.path.exists(horizon_xml_path):
            xml_file = horizon_xml

    _open_wall_window(xml_file)


def launch_all_movie():
    """打开「全部影片」海报墙（5112）。"""
    log("Launching all movie window")
    home = xbmcgui.Window(10000)
    home.clearProperty("MFG.LibraryTag")
    home.setProperty("MFG.PageTitle", "全部影片")
    _open_wall_window('Custom_5112_AllMovie.xml')


def launch_search_movie():
    """打开「搜索」海报墙（5113），T9 输入直接过滤海报墙。"""
    log("Launching search movie window")
    home = xbmcgui.Window(10000)
    home.clearProperty("MFG.LibraryTag")
    home.setProperty("MFG.SearchMode", "true")
    xbmc.executebuiltin("Skin.SetString(MFG.State,)")
    try:
        _open_wall_window('Custom_5113_SearchMovie.xml', prefetch=False)
    finally:
        home.clearProperty("MFG.SearchMode")


def launch_mediatype_view(mediatype="movie"):
    """按媒体类型打开海报墙（5114）。"""
    title_map = {"movie": "电影", "set": "系列合集", "tvshow": "电视剧",
                 "concert": "演唱会", "documentary": "纪录片"}
    api_map = {"movie": "电影", "set": "系列电影", "tvshow": "剧集",
               "concert": "演唱会", "documentary": "纪录片"}
    id_map = {"movie": 6002, "set": 6003, "tvshow": 6004, "concert": 6005,
              "documentary": 6006}
    home = xbmcgui.Window(10000)
    home.clearProperty("MFG.LibraryTag")
    home.setProperty("MFG.PageTitle", title_map.get(mediatype, "全部影片"))
    state = json.dumps({"filter.mediatype": {
        "id": id_map.get(mediatype, 6001),
        "value": api_map.get(mediatype, ""),
    }})
    xbmc.executebuiltin(
        'Skin.SetString(MFG.State,' + base64.b64encode(state.encode('utf-8')).decode('utf-8') + ')')
    query = {"filters": {"filter.mediatype": api_map.get(mediatype, "")},
             "limit": _positive_limit('filter_limit', 300)}
    _open_wall_window('Custom_5114_Movie.xml', query=query)


def get_emby_libraries():
    """输出 Emby 媒体库列表（服务器不可用时给出占位提示）。"""
    home = xbmcgui.Window(10000)
    try:
        libraries = emby.get_libraries()
    except Exception as error:
        log(f"Emby libraries failed: {error}")
        libraries = []
    home.setProperty("MFG.HasEmbyLibraries", "true" if libraries else "false")

    if not libraries:
        addon = get_addon()
        placeholder = xbmcgui.ListItem(label=addon.getLocalizedString(32185))
        placeholder.setArt({'thumb': 'special://skin/extras/icons/addons.png'})
        xbmcplugin.addDirectoryItem(
            HANDLE, 'plugin://plugin.video.filteredmovies/?mode=noop',
            placeholder, isFolder=True)
        xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=True)
        return

    for library in libraries:
        count = library.get('count') or 0
        label = library['name']
        if count:
            label = '%s  ·  %d' % (label, count)
        item = xbmcgui.ListItem(label=label)
        art = {'thumb': library['image'], 'fanart': library['image']}
        if library['image']:
            art['poster'] = library['image']
        item.setArt(art)
        item.setProperty('IsPlayable', 'false')
        item.setProperty('MFG.LibraryTag', library['tag'])
        item.setProperty('MFG.LibraryTitle', library['name'])
        tags = library.get('tags') or [library['tag']]
        url = ('plugin://plugin.video.filteredmovies/?mode=launch_emby_library'
               '&tags=%s&title=%s' % (urllib.parse.quote(json.dumps(tags)),
                                      urllib.parse.quote(library['name'])))
        xbmcplugin.addDirectoryItem(HANDLE, url, item, isFolder=True)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=True)


def get_emby_resume(limit=24):
    """输出 Emby 继续观看列表（可直接播放）。"""
    try:
        items = emby.get_resume(int(limit))
    except Exception as error:
        log(f"Emby resume failed: {error}")
        items = []

    if not items:
        addon = get_addon()
        placeholder = xbmcgui.ListItem(label=addon.getLocalizedString(32185))
        placeholder.setArt({'thumb': 'special://skin/extras/icons/video.png'})
        xbmcplugin.addDirectoryItem(
            HANDLE, 'plugin://plugin.video.filteredmovies/?mode=noop',
            placeholder, isFolder=True)
        xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=True)
        return

    list_items = []
    for item in items:
        listing = xbmcgui.ListItem(label=item['label'])
        art = {'thumb': item['image'], 'poster': item['image'],
               'fanart': item['image']}
        listing.setArt(art)
        if item.get('percent'):
            listing.setProperty('ResumePercent', str(item['percent']))
        if item.get('kodi_id'):
            listing.setProperty('MFG.KodiId', str(item['kodi_id']))
        listing.setProperty('MFG.MediaType', item['type'])
        play_url = emby.stream_url(item['emby_id'])
        if play_url:
            list_items.append((play_url, listing, False))
        else:
            url = 'plugin://plugin.video.filteredmovies/?mode=noop'
            list_items.append((url, listing, True))
    xbmcplugin.addDirectoryItems(HANDLE, list_items, len(list_items))
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=True)


def _video_db_path():
    try:
        sqlite = getattr(library_access.get_access(), 'sqlite', None)
        if sqlite is not None:
            return str(sqlite.path)
    except Exception as error:
        log(f"Video DB path failed: {error}")
    return ''


def _resolve_media_file(kodi_id, media_type):
    path = _video_db_path()
    if not path or not kodi_id:
        return ''
    try:
        import sqlite3
        connection = sqlite3.connect(path)
        try:
            if media_type in ("movie", "documentary", "set"):
                query = ('SELECT f.strFilename FROM movie m '
                         'JOIN files f ON f.idFile = m.idFile WHERE m.idMovie = ?')
            elif media_type == "episode":
                query = ('SELECT f.strFilename FROM episode e '
                         'JOIN files f ON f.idFile = e.idFile WHERE e.idEpisode = ?')
            else:
                return ''
            row = connection.execute(query, (int(kodi_id),)).fetchone()
            return row[0] if row and row[0] else ''
        finally:
            connection.close()
    except Exception as error:
        log(f"Resolve media file failed: {error}")
        return ""


def _set_playcount(kodi_id, media_type, playcount):
    methods = {"movie": "VideoLibrary.SetMovieDetails",
               "documentary": "VideoLibrary.SetMovieDetails",
               "episode": "VideoLibrary.SetEpisodeDetails",
               "tvshow": "VideoLibrary.SetTVShowDetails"}
    id_keys = {"movie": "movieid", "documentary": "movieid",
               "episode": "episodeid", "tvshow": "tvshowid"}
    method = methods.get(media_type)
    id_key = id_keys.get(media_type)
    if not method or not id_key or not kodi_id:
        return
    payload = {"jsonrpc": "2.0", "id": 1, "method": method,
               "params": {id_key: int(kodi_id), "playcount": int(playcount)}}
    xbmc.executeJSONRPC(json.dumps(payload))


def play_library_item(media_type, kodi_id):
    """使用 Kodi/Emby 插件默认播放逻辑播放片库条目；失败时回退 Emby 直连。"""
    try:
        item_id = int(kodi_id)
    except (TypeError, ValueError):
        return
    if media_type in ("movie", "documentary"):
        params = {"item": {"movieid": item_id}}
    elif media_type == "episode":
        params = {"item": {"episodeid": item_id}}
    else:
        return
    log(f"play_library type={media_type} id={item_id}")
    xbmc.executeJSONRPC(json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "Player.Open", "params": params,
    }))

    def _fallback():
        xbmc.sleep(4000)
        try:
            active = json.loads(xbmc.executeJSONRPC(
                '{"jsonrpc":"2.0","id":1,"method":"Player.GetActivePlayers"}'))
            if active.get("result"):
                return
        except Exception:
            return
        url = emby.stream_url_for_kodi(item_id, media_type)
        if url:
            log(f"play_library fallback to emby stream: {item_id}")
            xbmc.Player().play(url)

    import threading
    threading.Thread(target=_fallback).start()


def show_item_menu(kodi_id, media_type):
    if not kodi_id or not media_type:
        return
    from lib import window_handler
    options = [("播放", "play"), ("标记为已看", "watched"),
               ("标记为未看", "unwatched"), ("删除", "delete")]
    display = []
    for label, action in options:
        display.append({"label": label, "action": action, "is_active": False})
    w = window_handler.DialogSelectWindow('Custom_1118_ItemMenu.xml', ADDON_PATH,
                                          'Default', '1080i')
    w.setItems(display)
    w.doModal()
    index = w.selected_index
    del w
    if index < 0 or index >= len(display):
        return
    action = display[index]["action"]
    log(f"Item menu action={action} id={kodi_id} type={media_type}")
    if action == "play":
        play_library_item(media_type, kodi_id)
    elif action == "watched":
        _set_playcount(kodi_id, media_type, 1)
        notification("已标记为已看")
    elif action == "unwatched":
        _set_playcount(kodi_id, media_type, 0)
        notification("已标记为未看")
    elif action == "delete":
        xbmc.executebuiltin('RunScript(plugin.video.filteredmovies,?mode=delete_movie&id=%s&type=%s)'
                            % (kodi_id, media_type))


def launch_emby_library(tags, title):
    """按 Emby 媒体库标签（一个或多个）过滤 Kodi 片库，打开海报墙。"""
    tags = [tag for tag in tags if tag]
    log(f"Launching Emby library: {title} (tags={tags})")
    if not tags:
        return
    home = xbmcgui.Window(10000)
    home.clearProperty("MFG.LibraryTag")
    home.clearProperty("MFG.LibraryTags")
    if len(tags) > 1:
        home.setProperty("MFG.LibraryTags", json.dumps(tags))
    else:
        home.setProperty("MFG.LibraryTag", tags[0])
    home.setProperty("MFG.PageTitle", title or tags[0])
    query = {"filters": {"filter.libraries": tags} if len(tags) > 1
             else {"filter.library": tags[0]},
             "limit": _positive_limit('filter_limit', 300)}
    try:
        _open_wall_window('Custom_5112_AllMovie.xml', query=query)
    finally:
        home.clearProperty("MFG.LibraryTag")
        home.clearProperty("MFG.LibraryTags")


def _emit_wall_items(items):
    count = wall.emit(HANDLE, items)
    log(f"Wall content emitted: {count} items")
    return count


def get_total_count():
    home = xbmcgui.Window(10000)
    library_tag = home.getProperty("MFG.LibraryTag")
    library_tags = home.getProperty("MFG.LibraryTags")
    if library_tag or library_tags:
        # Emby 媒体库视图：显示该库的条目数
        try:
            access = library_access.get_access()
            if library_tags:
                filters = {"filter.libraries": json.loads(library_tags)}
            else:
                filters = {"filter.library": library_tag}
            items = library.get_items(access, filters=filters, limit=5000)
            total = len(items)
        except Exception as error:
            log(f"Emby library count failed: {error}")
            total = 0
    else:
        total = _wall_total_count()
    log(f"Wall total count: {total}")
    home.setProperty("MFG.TotalCount", str(total))
    log(f"Wall total count: {total}")


def get_continue_watching(limit=20):
    access = library_access.get_access()
    items = wall.continue_watching(access, limit)
    _emit_wall_items(items)
    xbmcgui.Window(10000).setProperty(
        "MFG.HasContinueWatching", "true" if items else "false")


def get_recently_added(kind, limit=10):
    access = library_access.get_access()
    items = wall.recently_added(access, kind, limit)
    _emit_wall_items(items)
    prop = {
        None: "MFG.HasRecent",
        'movie': "MFG.HasRecentMovies",
        'tvshow': "MFG.HasRecentTVShows",
        'concert': "MFG.HasRecentConcerts",
        'documentary': "MFG.HasRecentDocs",
        'set': "MFG.HasRecentSets",
    }.get(kind, "MFG.HasRecent")
    xbmcgui.Window(10000).setProperty(prop, "true" if items else "false")


def delete_movie(movie_id, media_type):
    """从片库删除影片/剧集/系列（右键菜单）。"""
    if not movie_id:
        return
    name_map = {"movie": "电影", "tvshow": "剧集", "set": "系列"}
    method_map = {
        "movie": ("VideoLibrary.RemoveMovie", "movieid"),
        "tvshow": ("VideoLibrary.RemoveTVShow", "tvshowid"),
        "set": ("VideoLibrary.RemoveMovieSet", "setid"),
    }
    if media_type not in method_map:
        return
    method, id_key = method_map[media_type]
    name = name_map.get(media_type, "影片")
    addon = get_addon()
    if not xbmcgui.Dialog().yesno(addon.getLocalizedString(32165) + name,
                                  addon.getLocalizedString(32166) % name):
        return
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps({
            "jsonrpc": "2.0", "method": method,
            "params": {id_key: int(movie_id)}, "id": 1})))
        if "error" in response:
            notification(addon.getLocalizedString(32168) +
                         str(response["error"].get("message", "")), sound=True)
            return
        notification(addon.getLocalizedString(32167))
        xbmcgui.Window(10000).setProperty("MFG.ReloadID", "del_" + str(time.time()))
    except Exception as e:
        log(f"Delete movie failed: {e}")
        notification(addon.getLocalizedString(32168) + str(e), sound=True)


def clear_artwork(movie_id, media_type):
    """清除海报/艺术图缓存后刷新。"""
    if not movie_id:
        return
    rpc_map = {
        "movie": ("VideoLibrary.SetMovieDetails", "movieid"),
        "tvshow": ("VideoLibrary.SetTVShowDetails", "tvshowid"),
        "set": ("VideoLibrary.SetMovieSetDetails", "setid"),
    }
    method, id_key = rpc_map.get(media_type, rpc_map["movie"])
    try:
        payload = {"jsonrpc": "2.0", "method": method,
                   "params": {id_key: int(movie_id),
                              "art": {"poster": None, "fanart": None, "banner": None,
                                      "thumb": None, "clearlogo": None, "clearart": None,
                                      "discart": None, "landscape": None}},
                   "id": 1}
        response = json.loads(xbmc.executeJSONRPC(json.dumps(payload)))
        if "error" in response:
            notification("清除失败", sound=True)
            return
        notification("已清除海报缓存")
        xbmcgui.Window(10000).setProperty("MFG.ReloadID", "art_" + str(time.time()))
    except Exception as e:
        log(f"Clear artwork failed: {e}")
        notification("清除失败", sound=True)


def _positive_limit(setting_id, default):
    """读取结果条数设置；旧版遗留的 0 / 非法值回退到默认值。"""
    try:
        value = int(float(get_setting(setting_id) or default))
    except (TypeError, ValueError):
        return default
    return value if value >= 6 else default


def _filter_query(t9_input=""):
    filter_state = {}
    blob = xbmc.getInfoLabel('Skin.String(MFG.State)')
    if blob:
        try:
            decoded = base64.b64decode(blob).decode('utf-8')
            filter_state = json.loads(decoded)
        except Exception as e:
            log(f"Error loading state blob: {e}")

    filters = {}
    for group, item in filter_state.items():
        if group == 'filter.rating':
            for obj in item:
                val = obj['value']
                if val:
                    filters[f"{group}.{val}"] = True
        elif isinstance(item, list):
            values = [obj.get('value') for obj in item
                      if obj.get('value')]
            if values:
                filters[group] = values
        else:
            val = item['value']
            if val is not None:
                filters[group] = val

    if xbmcgui.Window(10000).getProperty("MFG.Chip.Unwatched") == "true":
        filters["chip.unwatched"] = True
    if xbmcgui.Window(10000).getProperty("MFG.Chip.Recent") == "true":
        filters["chip.recent"] = True
    if xbmcgui.Window(10000).getProperty("MFG.Chip.4k") == "true":
        filters["chip.4k"] = True

    library_tags = xbmcgui.Window(10000).getProperty("MFG.LibraryTags")
    if library_tags:
        try:
            tags = json.loads(library_tags)
            if tags:
                filters["filter.libraries"] = tags
        except Exception:
            pass
    else:
        library_tag = xbmcgui.Window(10000).getProperty("MFG.LibraryTag")
        if library_tag:
            filters["filter.library"] = library_tag

    t9_value = t9_input.strip()
    if t9_value:
        # T9 搜索只沿用影视范围、排序和 Emby 媒体库标签，纯数字查询限定在索引分段开头。
        filters = {key: filters[key] for key in
                   ("filter.mediatype", "filter.sort", "filter.library",
                    "filter.libraries") if key in filters}
        filters["filter.t9"] = f"|{t9_value}" if t9_value.isdigit() else t9_value
        limit = _positive_limit('search_limit', 72)
    else:
        limit = _positive_limit('filter_limit', 300)
    return {"filters": filters, "limit": limit}


def filter_list(reload_param, page_param=None):
    # 先清空，再填充新的，保证页面永远都是显示前两行
    if reload_param.startswith("clear_"):
        xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
        return

    try:
        page = max(1, int(page_param or 1))
    except (TypeError, ValueError):
        page = 1

    home = xbmcgui.Window(10000)
    query = _filter_query(home.getProperty("MFG.T9Input"))
    access = library_access.get_access()

    if page > 1:
        # 分页：只取当前页（多取 1 条判断是否还有下一页）
        paged_query = dict(query)
        paged_query["limit"] = page * PAGER_SIZE + 1
        full_items = library.get_items(access, **paged_query)
        has_more = len(full_items) > page * PAGER_SIZE
        items = full_items[(page - 1) * PAGER_SIZE: page * PAGER_SIZE]
    else:
        full_items = filter_cache.take(reload_param, query, access.cache_key)
        if full_items is None:
            full_items = library.get_items(access, **query)
        else:
            log(f"Used filter prefetch for {reload_param}: {len(full_items)} items")
        has_more = len(full_items) > PAGER_SIZE
        items = full_items[:PAGER_SIZE]
    
    if home.getProperty("MFG.SearchMode"):
        home.setProperty("MFG.SearchCount", str(len(items)))

    try:
        emby.enrich_play_urls(items)
    except Exception as error:
        log(f"Emby play enrich failed: {error}")

    if home.getProperty("MFG.LibraryTag") or home.getProperty("MFG.LibraryTags"):
        # Emby 媒体库视图：海报取自 Emby 原图，数量显示为该库条目数
        try:
            emby.apply_emby_art(items)
        except Exception as error:
            log(f"Emby art apply failed: {error}")
        home.setProperty("MFG.TotalCount", str(len(items)))

    list_items = []
    for m in items:
        li, url, is_folder = library.create_list_item(m)
        if li:
            list_items.append((url, li, is_folder))

    if has_more:
        next_item = xbmcgui.ListItem(label="下一页")
        next_item.setArt({'thumb': 'special://skin/extras/icons/arrow-right.png'})
        next_url = ('plugin://plugin.video.filteredmovies/?mode=filter_list'
                    '&reload=%s&page=%d' % (urllib.parse.quote(reload_param), page + 1))
        list_items.append((next_url, next_item, True))

    xbmcplugin.addDirectoryItems(HANDLE, list_items, len(list_items))
    if page > 1:
        # updateListing=True 让 Kodi 把新一页追加到现有列表，而不是重建
        xbmcplugin.endOfDirectory(HANDLE, succeeded=True, updateListing=True,
                                  cacheToDisc=False)
    else:
        # cacheToDisc=False 确保每次刷新都不保留之前的焦点位置，从而回到开头
        xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
    
    if not reload_param.startswith("first_"):
        # 首次加载要的是快,不使用淡入效果
        # 列表加载完成，触发淡入动画
        xbmc.sleep(100)
        home.setProperty("MFG.IsRefreshing", "false")
    log(f"Filtered list populated with {len(list_items)} items")

def set_vs10_mode(target_mode=None):
    try:
        raw_mode = xbmc.getInfoLabel("Player.Process(amlogic.vs10.mode.raw)")
        # 不支持该标签的构建可能返回标签原文，而不是空字符串。
        if not raw_mode or not raw_mode.isdecimal():
            log(f"VS10 mode not available: amlogic.vs10.mode.raw={raw_mode!r}")
            notification("VS10引擎未就绪或不受支持")
            return
        log(f"Current VS10 raw mode: {raw_mode}")
        mode_names = {
            "vs10.original": "Origin",
            "vs10.sdr": "SDR",
            "vs10.hdr10": "HDR10",
            "vs10.dv": "Dolby Vision"
        }

        if target_mode and target_mode in mode_names:
            xbmc.executebuiltin(f"Action({target_mode})")
            # notification("VS10 Mode", f"Switched to {mode_names.get(target_mode)}")
            if target_mode == "vs10.original":
                message = "关闭VS10转码，使用原始输出"
            else:
                message = f"使用VS10转码为{mode_names.get(target_mode)}"
            notification(message,duration=4000)
            return

        hdr_type = xbmc.getInfoLabel("Player.Process(video.hdr.type)")
        
        available_modes = ["vs10.original"]
        
        if "SDR" in hdr_type or "HDR" in hdr_type:
            available_modes.append("vs10.dv")
            
        if "SDR" in hdr_type or "HLG" in hdr_type:
            available_modes.append("vs10.hdr10")
            
        available_modes.append("vs10.sdr")
        
        current_mode = "vs10.original"
        if raw_mode == "3":
            current_mode = "vs10.sdr"
        elif raw_mode == "2":
            current_mode = "vs10.hdr10"
        elif raw_mode in ["0", "1"]:
            if "Dolby" in hdr_type:
                current_mode = "vs10.original"
            else:
                current_mode = "vs10.dv"
        elif raw_mode == "5":
            current_mode = "vs10.original"
            
        try:
            curr_index = available_modes.index(current_mode)
            next_index = (curr_index + 1) % len(available_modes)
            next_mode = available_modes[next_index]
        except ValueError:
            next_mode = available_modes[0]
            
        xbmc.executebuiltin(f"Action({next_mode})")
        
        if next_mode == "vs10.original":
                message = "关闭VS10转码，使用原始输出"
        else:
            message = f"使用VS10转码为{mode_names.get(next_mode, next_mode)}"
        notification(message,duration=4000)
        
    except Exception as e:
        log(f"Error cycling VS10 mode: {e}")

def toggle_favourite():
    """与原生右键菜单的"添加到收藏夹/从收藏夹移除"行为一致"""
    # 从当前选中的 ListItem 读取信息，与原生 context menu 一致
    title = xbmc.getInfoLabel('ListItem.Label')
    dbid = xbmc.getInfoLabel('ListItem.DBID')
    dbtype = xbmc.getInfoLabel('ListItem.DBType')
    is_folder = xbmc.getCondVisibility('ListItem.IsFolder')
    path = xbmc.getInfoLabel('ListItem.FolderPath') if is_folder else xbmc.getInfoLabel('ListItem.FilenameAndPath')
    thumb = xbmc.getInfoLabel('ListItem.Art(poster)') or xbmc.getInfoLabel('ListItem.Thumb')
    log(f"Toggle Favourite - Title: {title}, DBID: {dbid}, DBType: {dbtype}, IsFolder: {is_folder}, Path: {path}, Thumb: {thumb}")
    if not path or not title:
        notification("无法获取项目信息", sound=True)
        return

    # script:// 路径去掉尾部斜杠，避免收藏夹中插件名多出 /
    if path.startswith("script://"):
        path = path.rstrip('/')

    # 对于库中的 folder 类型(tvshow/set)，使用 videodb 路径
    if dbid and dbid.isdigit() and int(dbid) > 0 and is_folder:
        if dbtype == "tvshow":
            path = f"videodb://tvshows/titles/{dbid}/"
        elif dbtype == "set":
            path = f"videodb://movies/sets/{dbid}/"

    # 判断收藏类型：folder 用 window，其余用 media
    if is_folder:
        fav_type = "window"
    else:
        fav_type = "media"

    # 检查是否已在收藏夹
    fav_resp = jsonrpc_request({
        "jsonrpc": "2.0",
        "method": "Favourites.GetFavourites",
        "params": {"properties": ["path", "windowparameter"]},
        "id": 1,
    }) or {}
    favourites = fav_resp.get("favourites") or []
    log(f"Current favourites: {favourites}")
    is_favourite = False
    if path.startswith("favourites://"):
        is_favourite = True
    else:
        for fav in favourites:
            fp = fav.get("path", "") or fav.get("windowparameter", "")
            if fp == path:
                is_favourite = True
                break

    # 调用 AddFavourite（内部实现为 AddOrRemove，即切换）
    add_params = {"title": title, "type": fav_type}
    if fav_type == "media":
        add_params["path"] = path
    else:
        add_params["window"] = "videos"
        add_params["windowparameter"] = path
    if thumb:
        add_params["thumbnail"] = thumb

    jsonrpc_request({
        "jsonrpc": "2.0",
        "method": "Favourites.AddFavourite",
        "params": add_params,
        "id": 1,
    })
    if is_favourite:
        notification("已从收藏夹移除", title=title)
    else:
        notification("已添加到收藏夹", title=title)

def confirm_stop_playback():
    if not xbmc.Player().isPlayingVideo():
        notification("当前没有正在播放的视频")
        return

    title = xbmc.getInfoLabel('Player.Title') or ''
    message = f"确定停止播放 {title}？" if title else "确定停止当前播放？"

    # yesnocustom 返回值: 0=No(返回), 1=Yes(退出), 2=Custom(后台播放)
    ret = xbmcgui.Dialog().yesnocustom("停止确认", message,
                                        customlabel="后台播放",
                                        yeslabel="确定",
                                        nolabel="返回",
                                        defaultbutton=xbmcgui.DLG_YESNO_YES_BTN)
    if ret == 1:
        xbmc.Player().stop()
    elif ret == 2:
        xbmc.executebuiltin("Action(Back)")


def select_playback_speed():
    if not xbmc.getCondVisibility('Player.TempoEnabled'):
        notification("请在设置-播放器-视频中开启同步回放显示", sound=True)
        return
    
    if xbmc.getCondVisibility('Player.Paused'):
        notification("播放暂停时无法调整速度", sound=True)
        return

    # 1. Get current speed
    try:
        current_speed_str = xbmc.getInfoLabel('Player.PlaySpeed')
        current_speed = float(current_speed_str)
    except Exception as e:
        log(f"Error getting current playback speed: {e}")
        current_speed = 1.0
    log(f"Current playback speed: {current_speed}")
    # 2. Prepare items
    speeds = [0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5]
    display_items = []
    
    for s in speeds:
        label = f"{s:.1f}x"
        is_active = abs(s - current_speed) < 0.05
        if is_active:
            label = f"✓ {label}"
        else:
            label = f"    {label}"
            
        display_items.append({
            "label": label,
            "speed": s,
            "is_active": is_active
        })

    # 3. Open Dialog
    from lib import window_handler
    w = window_handler.DialogSelectWindow('Custom_1116_SpeedSelect.xml', ADDON_PATH, 'Default', '1080i')
    w.setItems(display_items)
    w.doModal()
    
    ret_index = w.selected_index
    del w
    
    if ret_index == -1:
        return

    if ret_index < len(display_items):
        selected_item = display_items[ret_index]
        target_speed = selected_item["speed"]
        
        if abs(target_speed - current_speed) < 0.05:
            return # Same speed
            
        # Apply speed using PlayerControl(TempoUp/Down) logic
        diff = target_speed - current_speed
        steps = int(round(diff / 0.1))
        
        log(f"Adjusting speed: {current_speed} -> {target_speed} (steps: {steps})")
        
        if steps > 0:
            for _ in range(steps):
                xbmc.executebuiltin('PlayerControl(TempoUp)')
        elif steps < 0:
            for _ in range(abs(steps)):
                xbmc.executebuiltin('PlayerControl(TempoDown)')
                
        notification(f"{target_speed:.1f}x", title="播放速度")

def restart_linux_kodi():
    if not xbmc.getCondVisibility("System.Platform.Linux") or xbmc.getCondVisibility("System.Platform.Android"):
        notification("当前系统不支持此操作", sound=True)
        return
        
    log("Executing system level Kodi restart (kill -4 -> wait -> kill -9)")
    notification("正在发送重启指令...")
    xbmc.sleep(1000)
    
    kodi_pid = os.getpid()
    
    # 将包含kill逻辑的脚本独立出来，作为完全后台运行的命令
    # 为了避免 kodi 退出时导致 sh 进程被杀，利用 daemon 方式或双层 nohup
    kill_script = (
        f"kill -TERM {kodi_pid} 2>/dev/null; "
        f"for i in $(seq 1 10); do "
        f"  kill -0 {kodi_pid} 2>/dev/null || exit 0; "
        f"  sleep 1; "
        f"done; "
        f"kill -KILL {kodi_pid} 2>/dev/null"
    )
    
    # os.system 中让脚本后台完全脱离 kodi
    cmd = f"nohup sh -c '{kill_script}' >/dev/null 2>&1 &"
    os.system(cmd)

def reboot_from_nand():
    has_nand = os.path.exists("/dev/system") or os.path.exists("/dev/userdata") or os.path.exists("/dev/env")
    if not has_nand:
        notification("当前系统不支持或未检测到内部存储", sound=True)
        return
        
    log("Executing system level reboot from NAND")
    notification("正在从内部存储重启...")
    xbmc.sleep(1000)
    
    os.system("/usr/sbin/rebootfromnand")
    xbmc.executebuiltin("Reset")

def normalize_legacy_settings():
    """修复 CEBOX 定制版遗留的非法设置值（filter_limit/search_limit 为 0 等）。"""
    try:
        normalize_addon_settings()
    except Exception as error:
        log(f"Setting normalization failed: {error}")


def router(paramstring):
    log(f"Router called with: {paramstring}")
    if not paramstring:
        launch_t9()
        return

    # 右键菜单/皮肤可能直接把条目路径传入，按当前条目清除艺术图缓存
    if paramstring.startswith("videodb://") or paramstring.startswith("plugin://"):
        item_id = xbmc.getInfoLabel("ListItem.DBID")
        item_type = xbmc.getInfoLabel("ListItem.DBType")
        if item_id and item_type:
            clear_artwork(item_id, item_type)
        return

    # 解析路径，例如 plugin://..../?mode=play&movieid=1
    params = dict(urllib.parse.parse_qsl(paramstring.lstrip('?')))
    mode = params.get("mode")

    # ---- 海报墙（移植自 CEBOX 定制分支）----
    if mode == "launch_all_movie":
        launch_all_movie()
        return

    if mode == "launch_search_movie":
        launch_search_movie()
        return

    if mode == "launch_mediatype_view":
        launch_mediatype_view(params.get("mediatype", "movie"))
        return

    if mode == "toggle_chip":
        home = xbmcgui.Window(10000)
        chip = (params.get("chip") or "").strip()
        if chip:
            prop = "MFG.Chip." + chip.capitalize()
            color_prop = "MFG.ChipColor." + chip.capitalize()
            active = home.getProperty(prop) == "true"
            home.setProperty(prop, "false" if active else "true")
            home.setProperty(color_prop, "" if active else
                             (home.getProperty("MFG.FocusColor") or "FFEB9E17"))
            home.setProperty("MFG.ReloadID", "clear_" + uuid.uuid4().hex)
            xbmc.sleep(150)
            home.setProperty("MFG.ReloadID", uuid.uuid4().hex)
        return

    if mode == "emby_resume":
        get_emby_resume(params.get("limit") or 24)
        return

    if mode == "play_library":
        play_library_item(params.get("type") or "", params.get("id") or "")
        return

    if mode == "item_menu":
        show_item_menu(params.get("id") or "", params.get("type") or "")
        return

    if mode == "emby_libraries":
        get_emby_libraries()
        return

    if mode == "launch_emby_library":
        raw_tags = params.get("tags") or ""
        if raw_tags:
            try:
                tags = json.loads(raw_tags)
            except Exception:
                tags = [tag.strip() for tag in raw_tags.split(",") if tag.strip()]
        else:
            tags = [params.get("tag") or ""]
        launch_emby_library(tags, params.get("title") or "")
        if HANDLE != -1:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return

    if mode == "noop":
        if HANDLE != -1:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return

    if mode == "get_total_count":
        get_total_count()
        return

    if mode == "get_continue_watching":
        get_continue_watching(int(params.get("limit", 20)))
        return

    if mode == "get_recently_added":
        get_recently_added(None, int(params.get("limit", 20)))
        return

    if mode == "get_recently_added_movies":
        get_recently_added('movie', int(params.get("limit", 10)))
        return

    if mode == "get_recently_added_tvshows":
        get_recently_added('tvshow', int(params.get("limit", 10)))
        return

    if mode == "get_recently_added_concerts":
        get_recently_added('concert', int(params.get("limit", 10)))
        return

    if mode == "get_recently_added_documentaries":
        get_recently_added('documentary', int(params.get("limit", 10)))
        return

    if mode == "get_recently_added_sets":
        get_recently_added('set', int(params.get("limit", 10)))
        return

    if mode == "delete_movie":
        delete_movie(params.get("id"), params.get("type", "movie"))
        return

    if mode == "clear_artwork":
        clear_artwork(params.get("id") or xbmc.getInfoLabel("ListItem.DBID"),
                      params.get("type") or xbmc.getInfoLabel("ListItem.DBType") or "movie")
        return

    
    if mode == "select_playback_speed":
        select_playback_speed()
        return

    if mode == "select_audio":
        select_audio()
        return

    if mode == "populate_audio_list":
        populate_audio_list()
        return

    if mode == "open_osd_audio_list":
        open_osd_audio_list()
        return

    if mode == "set_home_background":
        image = params.get("image", "")
        set_home_background(image)
        return

    if mode == "launch_t9":
        launch_t9()
        return

    if mode == "filter_list":
        reload_param = params.get('reload', '')
        filter_list(reload_param, params.get('page'))
        return

    if mode == "open_playing_tvshow":
        open_playing_tvshow()
        return

    if mode == "record_skip_point":
        record_skip_point()
        return

    if mode == "delete_skip_point":
        delete_skip_point()
        return

    if mode == "restart_linux_kodi":
        restart_linux_kodi()
        return

    if mode == "reboot_from_nand":
        reboot_from_nand()
        return

    if mode == "select_subtitle":
        log("Entering select_subtitle mode")
        select_subtitle()
        return

    if mode == "open_osd_subtitle_list":
        open_osd_subtitle_list()
        return

    if mode == "populate_subtitle_list":
        log("Entering populate_subtitle_list mode")
        populate_subtitle_list()
        return


    if mode == "set_subtitle":
        index = params.get("index")
        set_subtitle(index)
        return

    if mode == "force_prev":
        force_prev()
        return

    if mode == "toggle_favourite":
        toggle_favourite()
        return

    if mode == "set_vs10_mode":
        target = params.get("target_mode")
        set_vs10_mode(target)
        return

    if mode == "confirm_stop_playback":
        confirm_stop_playback()
        return

if __name__ == "__main__":
    # 修复旧版遗留的非法设置
    normalize_legacy_settings()
    # sys.argv[0] 是 plugin://...; sys.argv[2] 是 '?xxx'
    # log(sys.argv)
    if HANDLE != -1 and len(sys.argv) > 2:
        router(sys.argv[2])
    elif len(sys.argv) > 1:
        router(sys.argv[1])
    else:
        router("")
