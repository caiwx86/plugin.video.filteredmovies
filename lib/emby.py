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
    try:
        xbmcaddon.Addon(EMBY_ADDON_ID)
        return True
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
            f"&tag={tag}&quality=90&api_key={server['AccessToken']}")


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

    _CACHE.update({'time': now, 'libraries': libraries})
    log(f"Emby libraries: {[library['name'] for library in libraries]}")
    return libraries


def available():
    return bool(get_libraries())
