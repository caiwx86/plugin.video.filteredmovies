# -*- coding: utf-8 -*-
"""海报墙数据接口（移植自 CEBOX 定制分支）。

只依赖上游的 library_access 抽象层，因此 SQLite 直连和 JSON-RPC 两种
片库访问方式都能工作。
"""
from .common import log
from . import video_library as library

_UPSTREAM_MEDIATYPE = {
    'movie': '电影',
    'set': '系列电影',
    'tvshow': '剧集',
    'concert': '演唱会',
    'documentary': '纪录片',
}

_MOVIE_PROPS = [
    "title", "art", "resume", "playcount", "lastplayed", "file", "runtime",
    "year", "rating", "plot", "movieid", "dateadded",
]
_TVSHOW_PROPS = [
    "title", "art", "episode", "watchedepisodes", "lastplayed", "year",
    "rating", "plot", "tvshowid", "dateadded",
]

_SCAN_LIMIT = 200


def _read(access, payload):
    if not access.available:
        return None
    try:
        return access.read(payload)
    except Exception as error:
        log(f"wall: read failed: {error}")
        return None


def total_count(access):
    """电影 + 剧集 + 系列电影 的总数。"""
    sqlite = getattr(access, 'sqlite', None)
    if sqlite is not None:
        import sqlite3
        try:
            connection = sqlite3.connect(str(sqlite.path))
            try:
                total = 0
                for table in ('movie_view', 'tvshow_view', 'sets'):
                    try:
                        total += connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                    except Exception:
                        continue
                return total
            finally:
                connection.close()
        except Exception as error:
            log(f"wall: total count failed: {error}")
            return 0

    payload = [
        {"jsonrpc": "2.0", "id": "movies", "method": "VideoLibrary.GetMovies",
         "params": {"properties": [], "limits": {"start": 0, "end": 0}}},
        {"jsonrpc": "2.0", "id": "tvshows", "method": "VideoLibrary.GetTVShows",
         "params": {"properties": [], "limits": {"start": 0, "end": 0}}},
        {"jsonrpc": "2.0", "id": "sets", "method": "VideoLibrary.GetMovieSets",
         "params": {"properties": [], "limits": {"start": 0, "end": 0}}},
    ]
    results = _read(access, payload)
    total = 0
    if isinstance(results, list):
        for response in results:
            result = response.get("result") or {}
            total += int((result.get("limits") or {}).get("total") or 0)
    return total


def _set_cover_dates(access, items):
    """为电影集补充"最近入库"时间：取集合内电影 dateadded 的最大值。"""
    data = _read(access, {
        "jsonrpc": "2.0", "id": "set_dates", "method": "VideoLibrary.GetMovies",
        "params": {"properties": ["setid", "dateadded"],
                   "limits": {"start": 0, "end": 20000}},
    }) or {}
    dates = {}
    for movie in data.get("movies") or []:
        set_id = movie.get("setid")
        if not set_id:
            continue
        date = movie.get("dateadded") or ""
        if date > dates.get(set_id, ""):
            dates[set_id] = date
    for item in items:
        item["dateadded"] = dates.get(item.get("setid"), "")
    return items


def recently_added(access, kind=None, limit=10):
    """最近加入的内容，kind 为 movie/tvshow/concert/documentary/set/None。"""
    if not access.available:
        return []
    if kind == 'set':
        items = library.get_set_items(access.read, {}, 20000)
        items = _set_cover_dates(access, items)
        items.sort(key=lambda item: item.get("dateadded") or "", reverse=True)
        return items[:limit]
    filters = {"filter.sort": "最新入库"}
    if kind in _UPSTREAM_MEDIATYPE:
        filters["filter.mediatype"] = _UPSTREAM_MEDIATYPE[kind]
    return library.get_items(access, filters=filters, limit=limit)


def continue_watching(access, limit=20):
    """继续观看：进行中的电影 + 有续播点的剧集，按最近播放时间排序。"""
    payload = [
        {"jsonrpc": "2.0", "id": "movies", "method": "VideoLibrary.GetMovies",
         "params": {"properties": _MOVIE_PROPS,
                    "sort": {"method": "lastplayed", "order": "descending"},
                    "limits": {"start": 0, "end": _SCAN_LIMIT}}},
        {"jsonrpc": "2.0", "id": "tvshows", "method": "VideoLibrary.GetTVShows",
         "params": {"properties": _TVSHOW_PROPS,
                    "sort": {"method": "lastplayed", "order": "descending"},
                    "limits": {"start": 0, "end": _SCAN_LIMIT}}},
    ]
    results = _read(access, payload) or []
    items = []
    if isinstance(results, list):
        for response in results:
            result = response.get("result") or {}
            for movie in result.get("movies") or []:
                movie["media_type"] = "movie"
                items.append(movie)
            for show in result.get("tvshows") or []:
                show["media_type"] = "tvshow"
                items.append(show)

    partial = library.get_inprogress_episodes_map(access.read) if items else {}
    picked = []
    for item in items:
        if item["media_type"] == "movie":
            resume = item.get("resume") or {}
            if resume.get("position", 0) > 0 and (item.get("playcount") or 0) == 0:
                picked.append(item)
            continue
        total = item.get("episode") or 0
        watched = item.get("watchedepisodes") or 0
        last_played = item.get("lastplayed") or ""
        if total > 0 and watched < total and (watched > 0 or last_played):
            item["partial_progress"] = partial.get(item.get("tvshowid"), 0.0)
            picked.append(item)

    picked.sort(key=lambda item: item.get("lastplayed") or "", reverse=True)
    return picked[:limit]


def emit(handle, items):
    """把墙面条目写入 Kodi 目录（供 plugin:// 内容控件读取）。"""
    import xbmcplugin
    try:
        from . import emby
        emby.enrich_play_urls(items)
    except Exception:
        pass
    list_items = []
    for m in items:
        li, url, is_folder = library.create_list_item(m)
        if li:
            list_items.append((url, li, is_folder))
    xbmcplugin.addDirectoryItems(handle, list_items, len(list_items))
    xbmcplugin.endOfDirectory(handle, cacheToDisc=True)
    return len(list_items)
