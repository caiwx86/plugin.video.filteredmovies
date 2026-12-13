# -*- coding: utf-8 -*-
"""Emby for Kodi Next Gen（plugin.service.emby-next-gen）媒体库接入。

只做只读查询：读取 Emby 服务器配置、拉取媒体库列表与海报地址。
"""
import glob
import json
import os
import time

import sqlite3

import xbmcaddon
import xbmcvfs

from .common import log

EMBY_ADDON_ID = 'plugin.service.emby-next-gen'
_CACHE = {'time': 0.0, 'libraries': [], 'tags': None}
_CACHE_TTL = 180
_HTTP_TIMEOUT = 4
_SUPPORTED_TYPES = ('movies', 'tvshows', 'mixed', '')
_EXCLUDED_TYPES = ('music', 'musicvideos', 'books', 'homevideos', 'photos',
                   'playlists', 'boxsets', 'live')


def _addon_available():
    """Emby Next Gen 可能以 client/service 两个 id 安装，数据目录也视为可用。"""
    for addon_id in (EMBY_ADDON_ID, 'plugin.video.emby-next-gen', 'plugin.video.embycon'):
        try:
            xbmcaddon.Addon(addon_id)
            return True
        except Exception:
            continue
    try:
        return os.path.isdir(_addon_data_dir())
    except Exception:
        return False


def _addon_data_dir():
    return xbmcvfs.translatePath(f'special://profile/addon_data/{EMBY_ADDON_ID}/')


def _server():
    try:
        folder = _addon_data_dir()
    except Exception:
        return None
    for path in sorted(glob.glob(os.path.join(folder, 'servers_*.json'))):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
        except Exception:
            continue
        if data.get('ServerRemoved'):
            continue
        if not data.get('ServerUrl') or not data.get('AccessToken') or not data.get('UserId'):
            continue
        return data
    return None


def _request(url):
    import urllib.request
    try:
        request = urllib.request.Request(url, headers={'Accept': 'application/json'})
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response:
            return json.loads(response.read().decode('utf-8'))
    except Exception as error:
        log(f"Emby request failed: {error}")
        return None


def _image_url(server, item_id, tag):
    base = server['ServerUrl'].rstrip('/')
    return (f"{base}/emby/Items/{item_id}/Images/Primary?maxHeight=320"
            f"&maxWidth=560&tag={tag}&quality=88&api_key={server['AccessToken']}")


def _kodi_tags():
    """读取 Kodi 中由 Emby 同步产生的标签名；失败时返回 None。"""
    if _CACHE['tags'] is not None:
        return _CACHE['tags']
    tags = None
    try:
        from . import library_access
        sqlite = getattr(library_access.get_access(), 'sqlite', None)
        if sqlite is not None:
            connection = sqlite3.connect(str(sqlite.path))
            try:
                tags = {row[0] for row in connection.execute('SELECT name FROM tag')}
            finally:
                connection.close()
    except Exception as error:
        log(f"Emby tag lookup failed: {error}")
    _CACHE['tags'] = tags
    return tags


def get_libraries(force=False):
    """返回可用的 Emby 媒体库列表；服务器不可达时返回空列表。"""
    now = time.time()
    if not force and _CACHE['libraries'] and now - _CACHE['time'] < _CACHE_TTL:
        return _CACHE['libraries']
    if not force:
        cached = _read_disk_cache()
        if cached:
            _CACHE.update({'time': now, 'libraries': cached})
            return cached

    libraries = []
    if _addon_available():
        server = _server()
        if server:
            base = server['ServerUrl'].rstrip('/')
            data = _request(
                f"{base}/emby/Users/{server['UserId']}/Views?api_key={server['AccessToken']}")
            kodi_tags = _kodi_tags()
            seen_tags = set()
            for item in (data or {}).get('Items') or []:
                name = (item.get('Name') or '').strip()
                item_id = item.get('Id')
                collection_type = (item.get('CollectionType') or '').lower()
                if not name or not item_id:
                    continue
                if collection_type in _EXCLUDED_TYPES:
                    continue
                if collection_type and collection_type not in _SUPPORTED_TYPES:
                    continue
                # 只保留已同步进 Kodi 片库的媒体库（有对应标签）
                if kodi_tags is not None and name not in kodi_tags:
                    continue
                # 标签名唯一（点击后用 Kodi 标签过滤该库内容）
                if name in seen_tags:
                    continue
                seen_tags.add(name)
                image_tag = (item.get('ImageTags') or {}).get('Primary')
                libraries.append({
                    'id': item_id,
                    'name': name,
                    'type': collection_type,
                    'tag': name,
                    'image': _image_url(server, item_id, image_tag) if image_tag else '',
                })

    tag_counts = _kodi_tag_counts()
    for library in libraries:
        library['count'] = tag_counts.get(library['name'], 0)

    _CACHE.update({'time': now, 'libraries': libraries})
    _write_disk_cache(libraries)
    log(f"Emby libraries: {[library['name'] for library in libraries]}")
    return libraries


def _database_path(server):
    return xbmcvfs.translatePath(
        f'special://profile/Database/emby_{server["ServerId"]}.db')


def _cache_path():
    return xbmcvfs.translatePath(
        'special://profile/addon_data/plugin.video.filteredmovies/emby_libraries.json')


def _read_disk_cache():
    try:
        with open(_cache_path(), 'r', encoding='utf-8') as handle:
            data = json.load(handle)
        if time.time() - data.get('time', 0) < _CACHE_TTL:
            return data.get('libraries') or None
    except Exception:
        pass
    return None


def _write_disk_cache(libraries):
    try:
        folder = os.path.dirname(_cache_path())
        if not os.path.exists(folder):
            os.makedirs(folder)
        with open(_cache_path(), 'w', encoding='utf-8') as handle:
            json.dump({'time': time.time(), 'libraries': libraries}, handle)
    except Exception as error:
        log(f"Emby cache write failed: {error}")


def _kodi_tag_counts():
    """Kodi 标签 -> 条目数（Emby 同步的媒体库标签）。"""
    counts = {}
    try:
        from . import library_access
        sqlite = getattr(library_access.get_access(), 'sqlite', None)
        if sqlite is None:
            return counts
        connection = sqlite3.connect(str(sqlite.path))
        try:
            query = ('SELECT t.name, COUNT(*) FROM tag_link link '
                     'JOIN tag t ON t.tag_id = link.tag_id GROUP BY t.name')
            for name, count in connection.execute(query):
                counts[name] = count
        finally:
            connection.close()
    except Exception as error:
        log(f"Emby tag counts failed: {error}")
    return counts


def sync_pending():
    """Emby 插件尚未同步完的条目数（0 表示空闲）。"""
    server = _server()
    if not server:
        return 0
    database = _database_path(server)
    if not os.path.exists(database):
        return 0
    pending = 0
    try:
        connection = sqlite3.connect(database)
        try:
            for table in ('UpdateItems', 'RemoveItems'):
                try:
                    pending += connection.execute(
                        f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                except Exception:
                    continue
        finally:
            connection.close()
    except Exception:
        return 0
    return pending


def _emby_image_url(server, emby_id):
    base = server['ServerUrl'].rstrip('/')
    return (f"{base}/emby/Items/{emby_id}/Images/Primary"
            f"?maxHeight=520&maxWidth=360&quality=90&api_key={server['AccessToken']}")


def _kodi_emby_map(kodi_ids, table):
    """Kodi 条目 ID -> Emby 图片地址。"""
    server = _server()
    identifiers = {int(value) for value in kodi_ids if str(value).isdigit()}
    if not server or not identifiers:
        return {}
    database = _database_path(server)
    if not os.path.exists(database):
        return {}
    mapping = {}
    try:
        connection = sqlite3.connect(database)
        try:
            items = list(identifiers)
            for start in range(0, len(items), 400):
                chunk = items[start:start + 400]
                placeholders = ','.join('?' * len(chunk))
                query = (f'SELECT KodiId, EmbyId FROM {table} '
                         f'WHERE KodiId IN ({placeholders})')
                for kodi_id, emby_id in connection.execute(query, chunk):
                    if emby_id:
                        mapping[int(kodi_id)] = _emby_image_url(server, emby_id)
        finally:
            connection.close()
    except Exception as error:
        log(f"Emby art mapping failed: {error}")
    return mapping


def stream_url(emby_id):
    """Emby 直连播放地址（Kodi 默认播放器可直接播放）。"""
    server = _server()
    if not server or not emby_id:
        return ''
    base = server['ServerUrl'].rstrip('/')
    return (f"{base}/emby/videos/{emby_id}/stream?static=true"
            f"&api_key={server['AccessToken']}")


def _kodi_emby_ids(kodi_ids, table):
    server = _server()
    identifiers = {int(value) for value in kodi_ids if str(value).isdigit()}
    if not server or not identifiers:
        return {}
    database = _database_path(server)
    if not os.path.exists(database):
        return {}
    mapping = {}
    try:
        connection = sqlite3.connect(database)
        try:
            values = list(identifiers)
            for start in range(0, len(values), 400):
                chunk = values[start:start + 400]
                placeholders = ','.join('?' * len(chunk))
                query = f'SELECT KodiId, EmbyId FROM {table} WHERE KodiId IN ({placeholders})'
                for kodi_id, emby_id in connection.execute(query, chunk):
                    if emby_id:
                        mapping[int(kodi_id)] = emby_id
        finally:
            connection.close()
    except Exception as error:
        log(f"Emby play mapping failed: {error}")
    return mapping


def enrich_play_urls(items):
    """为电影条目补 Emby 直连播放地址（播放失败时回退文件路径）。"""
    movie_ids = [item.get('movieid') for item in items
                 if item.get('media_type') in ('movie', 'documentary')]
    mapping = _kodi_emby_ids(movie_ids, 'Movie')
    count = 0
    for item in items:
        if item.get('media_type') not in ('movie', 'documentary'):
            continue
        emby_id = mapping.get(int(item.get('movieid') or 0))
        if not emby_id:
            continue
        item['play_url'] = stream_url(emby_id)
        count += 1
    if count:
        log(f"Emby play urls: {count}/{len(items)}")
    return count


def stream_url_for_kodi(kodi_id, media_type):
    if not kodi_id:
        return ''
    table = 'Movie' if media_type in ('movie', 'documentary') else (
        'Episode' if media_type == 'episode' else None)
    if not table:
        return ''
    mapping = _kodi_emby_ids([kodi_id], table)
    emby_id = mapping.get(int(kodi_id))
    return stream_url(emby_id) if emby_id else ''


def apply_emby_art(items):
    """把海报墙条目的海报替换为 Emby 服务器上的原始海报。"""
    movie_ids, show_ids = [], []
    for item in items:
        media_type = item.get('media_type') or ''
        if media_type in ('movie', 'documentary'):
            movie_ids.append(item.get('movieid'))
        elif media_type == 'tvshow':
            show_ids.append(item.get('tvshowid'))
    movie_map = _kodi_emby_map(movie_ids, 'Movie')
    show_map = _kodi_emby_map(show_ids, 'Series')

    changed = 0
    for item in items:
        media_type = item.get('media_type') or ''
        image = None
        if media_type in ('movie', 'documentary'):
            image = movie_map.get(int(item.get('movieid') or 0))
        elif media_type == 'tvshow':
            image = show_map.get(int(item.get('tvshowid') or 0))
        if not image:
            continue
        art = dict(item.get('art') or {})
        art['poster'] = image
        art['thumb'] = image
        item['art'] = art
        changed += 1
    if changed:
        log(f"Emby art applied: {changed}/{len(items)}")
    return changed


def _kodi_connection():
    """打开 Kodi 片库数据库（只读用途）。"""
    try:
        from . import library_access
        sqlite = getattr(library_access.get_access(), 'sqlite', None)
        if sqlite is not None:
            return sqlite3.connect(str(sqlite.path))
    except Exception as error:
        log(f"Emby Kodi DB open failed: {error}")
    return None


def _kodi_file(connection, media, kodi_id):
    if not connection or not kodi_id:
        return ''
    try:
        if media == 'movie':
            query = ('SELECT f.strFilename FROM movie m '
                     'JOIN files f ON f.idFile = m.idFile WHERE m.idMovie = ?')
        else:
            query = ('SELECT f.strFilename FROM episode e '
                     'JOIN files f ON f.idFile = e.idFile WHERE e.idEpisode = ?')
        row = connection.execute(query, (int(kodi_id),)).fetchone()
        return row[0] if row and row[0] else ''
    except Exception:
        return ''


def _emby_kodi_ids(emby_items):
    """EmbyId -> (media, KodiId)。"""
    server = _server()
    mapping = {}
    if not server:
        return mapping
    database = _database_path(server)
    if not os.path.exists(database):
        return mapping
    movie_ids = [item['emby_id'] for item in emby_items if item['type'] == 'movie']
    episode_ids = [item['emby_id'] for item in emby_items if item['type'] == 'episode']
    try:
        connection = sqlite3.connect(database)
        try:
            for media, table, identifiers in (('movie', 'Movie', movie_ids),
                                              ('episode', 'Episode', episode_ids)):
                if not identifiers:
                    continue
                placeholders = ','.join('?' * len(identifiers))
                query = f'SELECT EmbyId, KodiId FROM {table} WHERE EmbyId IN ({placeholders})'
                for emby_id, kodi_id in connection.execute(query, identifiers):
                    mapping[str(emby_id)] = (media, kodi_id)
        finally:
            connection.close()
    except Exception as error:
        log(f"Emby resume mapping failed: {error}")
    return mapping


def _kodi_poster(connection, media, kodi_id):
    """取 Kodi 片库里的海报，和海报墙上的「继续观看」行保持同一张图。"""
    if not connection or not kodi_id:
        return ''
    try:
        if media == 'episode':
            row = connection.execute(
                'SELECT idShow FROM episode WHERE idEpisode = ?', (int(kodi_id),)).fetchone()
            if not row:
                return ''
            poster = connection.execute(
                "SELECT url FROM art WHERE media_id = ? AND media_type = 'tvshow' AND type = 'poster'",
                (row[0],)).fetchone()
        else:
            poster = connection.execute(
                "SELECT url FROM art WHERE media_id = ? AND media_type = 'movie' AND type = 'poster'",
                (int(kodi_id),)).fetchone()
        return poster[0] if poster and poster[0] else ''
    except Exception as error:
        log(f"Emby kodi poster lookup failed: {error}")
        return ''


def get_resume(limit=24):
    """Emby 服务器继续观看列表（含可播放文件路径）。"""
    server = _server()
    if not server:
        return []
    base = server['ServerUrl'].rstrip('/')
    url = (f"{base}/emby/Users/{server['UserId']}/Items/Resume"
           f"?Limit={int(limit)}&MediaTypes=Video&Fields=ProductionYear,CommunityRating"
           f"&ImageTypeLimit=1&EnableImageTypes=Primary&api_key={server['AccessToken']}")
    data = _request(url)
    items = []
    for item in (data or {}).get('Items') or []:
        item_type = (item.get('Type') or '').lower()
        if item_type not in ('movie', 'episode'):
            continue
        user_data = item.get('UserData') or {}
        position = user_data.get('PlaybackPositionTicks') or 0
        runtime = item.get('RunTimeTicks') or 0
        percent = user_data.get('PlayedPercentage') or 0
        if not percent and position and runtime:
            percent = position * 100.0 / runtime
        image_tag = (item.get('ImageTags') or {}).get('Primary')
        image = _image_url(server, item['Id'], image_tag) if image_tag else ''
        label = item.get('Name') or ''
        if item_type == 'episode' and item.get('SeriesName'):
            season = item.get('ParentIndexNumber')
            number = item.get('IndexNumber')
            prefix = ''
            if season is not None and number is not None:
                prefix = 'S%02dE%02d ' % (season, number)
            label = '%s · %s%s' % (item.get('SeriesName'), prefix, label)
        items.append({
            'emby_id': str(item.get('Id')),
            'type': item_type,
            'label': label,
            'image': image,
            'percent': int(round(percent)) if percent else 0,
            'year': item.get('ProductionYear') or '',
        })

    ids = _emby_kodi_ids(items)
    connection = _kodi_connection()
    try:
        for item in items:
            media, kodi_id = ids.get(item['emby_id'], (item['type'], None))
            item['kodi_id'] = kodi_id
            item['file'] = _kodi_file(connection, media, kodi_id)
            kodi_poster = _kodi_poster(connection, media, kodi_id)
            if kodi_poster:
                item['image'] = kodi_poster
    finally:
        if connection:
            connection.close()
    playable = sum(1 for item in items if item.get('file'))
    log(f"Emby resume items: {len(items)} (playable {playable})")
    return items


def available():
    return bool(get_libraries())
