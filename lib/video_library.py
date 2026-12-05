# -*- coding: utf-8 -*-
from .common import log, DB_PATH, TEXTURES_DB_PATH, THUMBNAILS_PATH
import xbmc
import xbmcgui
import xbmcaddon
import json
import time
import urllib.parse

# TTL-based query result cache
_QUERY_CACHE = {}
_CACHE_TTL = 30

def _cache_key(filters, limit):
    if filters:
        items = tuple(sorted((k, str(v)) for k, v in filters.items()))
    else:
        items = ()
    return (items, limit)

def _cache_get(key):
    entry = _QUERY_CACHE.get(key)
    if entry is not None:
        ts, data = entry
        if time.time() - ts < _CACHE_TTL:
            return data
        del _QUERY_CACHE[key]
    return None

def _cache_set(key, data):
    _QUERY_CACHE[key] = (time.time(), data)
    if len(_QUERY_CACHE) > 50:
        oldest = min(_QUERY_CACHE.items(), key=lambda x: x[1][0])
        del _QUERY_CACHE[oldest[0]]

_PROGRESS_CACHE = {}

# 模块级 props 常量，避免多处重复定义
_MOVIE_PROPS = [
    "title", "art", "dateadded", "rating", "year", "file", "resume", "runtime",
    "lastplayed", "playcount", "genre", "plot", "country", "premiered", "mpaa",
    "trailer", "tagline", "director", "studio", "originaltitle", "imdbnumber",
    "sorttitle", "userrating", "votes", "streamdetails",
]
_TVSHOW_PROPS = [
    "title", "art", "dateadded", "rating", "year", "episode", "watchedepisodes",
    "file", "lastplayed", "playcount", "genre", "plot", "premiered", "mpaa",
    "studio", "originaltitle", "imdbnumber", "sorttitle", "userrating", "votes",
]

_PROGRESS_CACHE_TTL = 60


def get_search_field():
    """返回用户选择的搜索索引字段名（originaltitle 或 sorttitle）。"""
    return xbmcaddon.Addon('plugin.video.filteredmovies').getSetting('search_field') or 'originaltitle'


def get_filter_val(filters, key, default=None):
    if filters and key in filters:
        return filters[key]
    return default

def has_t9_filter(filters):
    t9 = get_filter_val(filters, "filter.t9")
    if t9 is None:
        return False
    return bool(str(t9).strip())

def _t9_match_distance(field_value, search_str):
    """计算搜索串在目标字段中匹配位置到最近前一个 | 的距离，距离越小越好。"""
    if not field_value or not search_str:
        return float('inf')
    target = field_value if field_value.startswith('|') else '|' + field_value
    min_dist = float('inf')
    start = 0
    while True:
        pos = target.find(search_str, start)
        if pos < 0:
            break
        pipe_pos = target.rfind('|', 0, pos)
        dist = pos - pipe_pos - 1 if pipe_pos >= 0 else pos
        if dist < min_dist:
            min_dist = dist
            if min_dist == 0:
                break
        start = pos + 1
    return min_dist


def jsonrpc_get_items(filters=None, limit=500, offset=0):
    """
    获取筛选项 - 纯 SQLite 直读，彻底移除 JSON-RPC。
    SQLite 失败时返回空列表。
    """
    media_type = get_filter_val(filters, "filter.mediatype", "all")
    t9_val = get_filter_val(filters, "filter.t9")
    t9_active = t9_val is not None and str(t9_val).strip() != "" and not str(t9_val).strip().startswith('|')

    log(f"jsonrpc_get_items: type={media_type}, limit={limit}")

    # Use cache for non-T9 queries
    if not t9_active:
        ck = _cache_key(filters, limit)
        cached = _cache_get(ck)
        if cached is not None:
            log(f"jsonrpc_get_items: cache hit, returning {len(cached)} items")
            return cached

    # 纯 SQLite 直读 - 无 JSON-RPC 回退
    items = _sqlite_get_items(media_type, filters, limit, offset)

    if items is None:
        items = []

    # T9 distance sorting
    if t9_active:
        raw_t9 = str(t9_val).strip()
        _sf = get_search_field()
        def _t9_key(item):
            if item.get("media_type") == "set":
                field = item.get("plot", "")
            else:
                field = item.get(_sf, "")
            return _t9_match_distance(field, raw_t9)
        items.sort(key=_t9_key)
    else:
        _cache_set(ck, items)

    return items


def _sqlite_get_items(media_type, filters, limit, offset=0):
    """纯 SQLite 查询入口 - 不涉及任何 JSON-RPC"""
    try:
        from . import db
        if media_type == "set":
            return db.sqlite_get_sets(filters, limit, offset)
        elif media_type == "concert":
            # 演唱会: TMDB 返回 音乐/Music/音樂 三种，SQL 阶段全匹配
            cf = dict(filters) if filters else {}
            cf["filter.genre"] = "音乐"
            items = db.sqlite_get_items(cf, limit * 2)
            # 二次严格匹配：只有一个 genre 且是三种之一
            concert_genres = ('音乐', 'Music', '音樂')
            items = [x for x in items if x.get('genre') and len(x.get('genre', [])) == 1
                     and x['genre'][0] in concert_genres]
            items = items[:limit]
            return items
        elif media_type == "documentary":
            import re
            items = db.sqlite_get_items(filters, limit * 2, offset)
            doc_re = re.compile(r'纪录|记录|Documentary|紀錄', re.I)
            items = [x for x in items if any(doc_re.search(g) for g in x.get('genre',[]))]
            return items[:limit]
        else:
            return db.sqlite_get_items(filters, limit, offset)
    except Exception as e:
        log(f"_sqlite_get_items: SQLite failed ({e})", xbmc.LOGERROR)
        return []


def clear_query_cache():
    """Clear all cached query results and progress maps."""
    global _QUERY_CACHE, _PROGRESS_CACHE
    _QUERY_CACHE.clear()
    _PROGRESS_CACHE.clear()
    log("Query caches cleared")


def get_total_count():
    """获取所有影片的总数（电影 + 剧集 + 系列电影）- 纯 SQLite"""
    try:
        from . import db
        return db.get_total_count()
    except Exception as e:
        log(f"Error getting total count: {e}")
        return 0


def _get_inprogress_episodes_map(conn=None):
    """
    SQLite 直读：获取所有进行中剧集的进度映射。
    返回 {tvshow_id: partial_progress_float}
    """
    import sqlite3
    result = {}
    close_conn = conn is None
    try:
        if conn is None:
            conn = sqlite3.connect(DB_PATH)
        cur = conn.execute(
            "SELECT idShow, "
            "SUM(CASE WHEN resumeTimeInSeconds>0 AND totalTimeInSeconds>0 "
            "    THEN CAST(resumeTimeInSeconds AS REAL)/totalTimeInSeconds ELSE 0 END) as partial, "
            "SUM(CASE WHEN playCount IS NULL OR playCount=0 THEN 1 ELSE 0 END) as unwatched "
            "FROM episode_view "
            "WHERE resumeTimeInSeconds>0 "
            "GROUP BY idShow"
        )
        for row in cur:
            result[row[0]] = float(row[1] or 0)
        if close_conn:
            conn.close()
    except Exception as e:
        log(f"Error in _get_inprogress_episodes_map: {e}", xbmc.LOGERROR)
        if close_conn and conn:
            try: conn.close()
            except: pass
    return result


def _get_movieset_progress_map(conn=None):
    """
    SQLite 直读：获取所有电影集的进度映射。
    返回 {setid: {total, watched, partial, rating_sum, rating_count}}
    """
    import sqlite3
    result = {}
    close_conn = conn is None
    try:
        if conn is None:
            conn = sqlite3.connect(DB_PATH)
        cur = conn.execute(
            "SELECT idSet, COUNT(*) as total, "
            "SUM(CASE WHEN playCount>0 THEN 1 ELSE 0 END) as watched, "
            "SUM(CASE WHEN resumeTimeInSeconds>0 AND totalTimeInSeconds>0 "
            "    THEN CAST(resumeTimeInSeconds AS REAL)/totalTimeInSeconds ELSE 0 END) as partial, "
            "SUM(CASE WHEN CAST(c05 AS REAL)>0 THEN CAST(c05 AS REAL) ELSE 0 END) as rating_sum, "
            "SUM(CASE WHEN CAST(c05 AS REAL)>0 THEN 1 ELSE 0 END) as rating_count "
            "FROM movie_view WHERE idSet IS NOT NULL AND idSet>0 GROUP BY idSet"
        )
        for row in cur:
            result[row[0]] = {
                "total": row[1] or 0, "watched": row[2] or 0,
                "partial": float(row[3] or 0), "rating_sum": float(row[4] or 0),
                "rating_count": row[5] or 0,
            }
        if close_conn:
            conn.close()
    except Exception as e:
        log(f"Error in _get_movieset_progress_map: {e}", xbmc.LOGERROR)
        if close_conn and conn:
            try: conn.close()
            except: pass
    return result


def create_list_item(m):
    li = xbmcgui.ListItem(label=m["title"])
    li.setContentLookup(False)
    # 设置海报/缩略图 — 直接传原始 URL，由 Kodi 纹理缓存系统处理
    # Kodi 会对已解码纹理做 GPU 缓存，滚动时无需重复解码
    art = m.get("art", {})
    art_dict = {}
    media_type = m.get("media_type", "movie")
    if art:
        for key in ("poster", "fanart", "thumb"):
            if key in art and art[key]:
                # 优先使用 Kodi 已缓存的本地纹理，避免渲染时再联网下载导致海报缺失
                resolved = _get_cached_texture_path(art[key])
                if resolved:
                    art_dict[key] = resolved
        # thumb 缺失时回退到 poster，保证海报墙始终有图可显示
        if "thumb" not in art_dict:
            art_dict["thumb"] = art_dict.get("poster", "") or art.get("poster", "")
    li.setArt(art_dict)


    # ID 处理
    url = ""
    is_folder = False

    if media_type in ("movie", "documentary", "concert"):
        item_id = m.get("movieid")
        if "file" in m:
            url = m["file"]
        else:
            url = f"videodb://movies/titles/{item_id}"
        is_folder = False
    elif media_type == "tvshow":
        item_id = m.get("tvshowid")
        url = f"videodb://tvshows/titles/{item_id}/"
        is_folder = True
    elif media_type == "set":
        item_id = m.get("setid")
        url = f"videodb://movies/sets/{item_id}/"
        is_folder = True
    else:
        item_id = m.get("movieid")
        url = f"videodb://movies/titles/{item_id}"
        is_folder = False

    if not item_id:
        return None, None, False

    # 设置 IsPlayable
    if not is_folder:
        li.setProperty("IsPlayable", "true")
        li.setIsFolder(False)
    else:
        li.setProperty("IsPlayable", "false")
        li.setIsFolder(True)

    info_tag = li.getVideoInfoTag()
    info_tag.setTitle(m["title"])
    info_tag.setYear(m.get("year", 0))
    info_tag.setRating(m.get("rating", 0.0))
    if "dateadded" in m:
        info_tag.setDateAdded(m["dateadded"])
    info_tag.setDuration(m.get("runtime", 0))
    if "genre" in m:
        info_tag.setGenres(m["genre"])
    if "country" in m:
        info_tag.setCountries(m["country"])
    if "premiered" in m:
        info_tag.setPremiered(m["premiered"])
    if "mpaa" in m:
        info_tag.setMpaa(m["mpaa"])
    if "tagline" in m:
        info_tag.setTagLine(m["tagline"])
    if "director" in m and m["director"]:
        val = m["director"]
        info_tag.setDirectors(val if isinstance(val, list) else [val])
    if "studio" in m and m["studio"]:
        val = m["studio"]
        info_tag.setStudios(val if isinstance(val, list) else [val])
    if "originaltitle" in m:
        info_tag.setOriginalTitle(m["originaltitle"])
    if "imdbnumber" in m:
        info_tag.setIMDBNumber(m["imdbnumber"])
    if "userrating" in m:
        info_tag.setUserRating(int(m.get("userrating", 0) or 0))
    if "votes" in m:
        info_tag.setVotes(int(m.get("votes", 0) or 0))
    if "trailer" in m:
        info_tag.setTrailer(m["trailer"])
    if "plot" in m:
        info_tag.setPlot(m["plot"])

    # Cast: 让 Kodi 信息对话框能显示演员与头像
    # 注意: Kodi 21(Omega) 的 setCast 只接受 List[xbmc.Actor]，不接受 dict
    cast = m.get("cast")
    if cast:
        try:
            from xbmc import Actor
            use_actor_obj = True
        except Exception:
            use_actor_obj = False
        cast_list = []
        for c in cast:
            thumb = c.get("thumbnail", "")
            # 演员头像同样优先走本地纹理缓存
            if thumb:
                thumb = _get_cached_texture_path(thumb)
            if use_actor_obj:
                cast_list.append(Actor(
                    name=c.get("name", ""),
                    role=c.get("role", ""),
                    thumbnail=thumb,
                    order=int(c.get("order", 0) or 0),
                ))
            else:
                # 旧版 Kodi(<=18) 回退：dict 列表
                cast_list.append({
                    "name": c.get("name", ""),
                    "role": c.get("role", ""),
                    "thumbnail": thumb,
                    "order": int(c.get("order", 0) or 0),
                })
        if cast_list:
            try:
                info_tag.setCast(cast_list)
            except Exception as e:
                log(f"setCast failed: {e}", xbmc.LOGWARNING)

    if "playcount" in m:
        info_tag.setPlaycount(m.get("playcount", 0))

    if "file" in m:
        info_tag.setFilenameAndPath(m["file"])
        if media_type in ("movie", "documentary", "concert"):
            info_tag.setPath(f"/@movies/{item_id}")
        else:
            info_tag.setPath(m["file"])

    # streamdetails
    sd = m.get("streamdetails")
    if sd:
        for vs in sd.get("video", [])[:1]:
            li.addStreamInfo("video", {"duration": vs.get("duration", m.get("runtime", 0)), "width": vs.get("width", 0), "height": vs.get("height", 0), "aspect": vs.get("aspect", 0.0), "codec": vs.get("codec", ""), "stereomode": vs.get("stereomode", "")})
        for astr in sd.get("audio", []):
            li.addStreamInfo("audio", {"codec": astr.get("codec", ""), "language": astr.get("language", ""), "channels": astr.get("channels", 0)})
        for sstr in sd.get("subtitle", []):
            li.addStreamInfo("subtitle", {"language": sstr.get("language", "")})

    # 设置断点续播点
    resume = m.get("resume", {})

    if media_type == "tvshow":
        total_episodes = m.get("episode", 0)
        watched_episodes = m.get("watchedepisodes", 0)
        last_played = m.get("lastplayed", "")

        if total_episodes > 0:
            partial = m.get("partial_progress", 0.0)
            val = float(watched_episodes) + partial

            pct = int((val / total_episodes) * 100)
            if pct > 100: pct = 100
            if (partial > 0 or (watched_episodes == 0 and last_played)) and pct == 0:
                pct = 1

            if pct == 100: pct = 0

            li.setProperty("SkinPercentPlayed", str(pct))

    elif media_type == "set":
        total_movies = m.get("total", 0)
        watched_movies = m.get("watched", 0)

        if total_movies > 0:
            partial = m.get("partial_progress", 0.0)
            val = float(watched_movies) + partial

            pct = int((val / total_movies) * 100)
            if pct > 100: pct = 100

            if (partial > 0 or watched_movies > 0) and pct == 0:
                pct = 1

            if pct == 100: pct = 0

            li.setProperty("SkinPercentPlayed", str(pct))

    elif resume and "position" in resume and resume["position"] > 0:
        total = resume.get("total", 0)
        if total == 0:
            total = m.get("runtime", 0)

        if total > 0:
            info_tag.setResumePoint(resume["position"], total)
            pct = int((resume["position"] / total) * 100)
            li.setProperty("SkinPercentPlayed", str(pct))
        else:
            info_tag.setResumePoint(resume["position"])
            pass

    info_tag.setMediaType(media_type if media_type not in ["documentary", "concert"] else "movie")
    info_tag.setDbId(int(item_id))

    li.setPath(url)
    dbtype_map = {"movie": "movie", "tvshow": "tvshow", "set": "set", "concert": "movie", "documentary": "movie"}
    li.setProperty("DBTYPE", dbtype_map.get(media_type, "movie"))
    li.setProperty("targetwindow", "videos")
    li.setProperty("FilteredMovies", "true")

    return li, url, is_folder


# 纹理缓存映射（模块级，避免重复查询 Textures13.db）
_TEXTURE_PATH_CACHE = {}
_TEXTURE_CACHE_LOADED = False

def _get_cached_texture_path(url):
    """将远程 TMDB URL 解析为 Kodi 本地纹理缓存路径。

    若 Kodi 此前已缓存该图（原生视频库刮削后会缓存），直接返回本地路径，
    海报墙即可离线/秒显；未缓存时回退到原始 URL，交由 Kodi 联网下载。
    """
    global _TEXTURE_CACHE_LOADED, _TEXTURE_PATH_CACHE
    if not url:
        return url
    # 本地路径 / 特殊协议（非远程）直接返回
    if not (url.startswith("http") or url.startswith("image://")):
        return url
    # 懒加载：首次调用时一次加载所有纹理映射（带超时，避免 Kodi 写库时锁等待）
    if not _TEXTURE_CACHE_LOADED:
        try:
            import sqlite3
            conn = sqlite3.connect(TEXTURES_DB_PATH, timeout=5)
            cur = conn.execute("SELECT url, cachedurl FROM texture")
            for src, cached in cur:
                if not src or not cached:
                    continue
                _TEXTURE_PATH_CACHE[src] = cached
                _TEXTURE_PATH_CACHE.setdefault(src.lower(), cached)
            conn.close()
            log(f"Loaded {len(_TEXTURE_PATH_CACHE)} texture cache mappings")
        except Exception as e:
            log(f"Failed to load texture cache: {e}", xbmc.LOGERROR)
        _TEXTURE_CACHE_LOADED = True
    # 1) 直接匹配原始 URL
    cached = _TEXTURE_PATH_CACHE.get(url) or _TEXTURE_PATH_CACHE.get(url.lower())
    # 2) 若是 image:// 包装，解码内部源 URL 再匹配
    if not cached and url.startswith("image://"):
        inner = url[len("image://"):].rstrip("/")
        try:
            decoded = urllib.parse.unquote(inner)
        except Exception:
            decoded = inner
        cached = _TEXTURE_PATH_CACHE.get(decoded) or _TEXTURE_PATH_CACHE.get(decoded.lower())
    if cached:
        return f"{THUMBNAILS_PATH}{cached}"
    # 未缓存：回退到原始远程 URL，交由 Kodi 联网下载（而非留空）
    return url


def _load_art_batch(conn, media_ids, media_type, items, id_key):
    """Batch load art for a list of items"""
    if not media_ids:
        return
    mtype = media_type if media_type != 'tvshow' else 'tvshow'
    try:
        sql = f"SELECT media_id, type, url FROM art WHERE media_id IN ({','.join(media_ids)}) AND media_type='{mtype}'"
        cur = conn.execute(sql)
        art_map = {}
        for media_id, art_type, url in cur:
            mid = str(media_id)
            if mid not in art_map:
                art_map[mid] = {}
            art_map[mid][art_type] = url
        for item in items:
            mid = str(item.get(id_key, 0))
            item['art'] = art_map.get(mid, {})
    except Exception:
        pass


def get_continue_watching_items(limit=20):
    """
    获取所有类型的"继续观看"内容（电影、剧集、电影集）- 纯 SQLite 实现。
    混合显示，按最近播放时间排序。
    """
    import sqlite3
    from . import db
    all_items = []
    db_path = DB_PATH

    try:
        conn = sqlite3.connect(db_path)

        # ==================== 0. 预加载进度映射（共用连接） ====================
        partial_map = _get_inprogress_episodes_map(conn)
        set_progress_map = _get_movieset_progress_map(conn)

        # ==================== 1. 进行中的电影 (SQLite) ====================
        try:
            cur = conn.execute(
                "SELECT idMovie, c00, c01, c03, rating, c07, c10, c14, c15, c16, c17, "
                "c20, c21, c22, c13, uniqueid_value, userrating, votes, "
                "playCount, lastPlayed, dateAdded, totalTimeInSeconds, resumeTimeInSeconds, "
                "strPath, strFileName "
                "FROM movie_view "
                "WHERE resumeTimeInSeconds>0 AND (playCount IS NULL OR playCount=0) "
                "ORDER BY lastPlayed DESC "
                "LIMIT ?", (limit,)
            )
            cols = [d[0] for d in cur.description]
            movie_ids = []
            for row in cur:
                m = dict(zip(cols, row))
                _format_sqlite_item(m, 'movie')
                m["media_type"] = "movie"
                m["sort_time"] = m.get("lastplayed", "")
                all_items.append(m)
                movie_ids.append(str(m.get('movieid', 0)))
            # Batch load art / cast for movies
            if movie_ids:
                movie_items = all_items[-len(movie_ids):]
                _load_art_batch(conn, movie_ids, 'movie', movie_items, 'movieid')
                db._load_cast(conn, movie_items, 'movie')
            log(f"Found {len(movie_ids)} in-progress movies (SQLite)")
        except Exception as e:
            log(f"Error fetching in-progress movies (SQLite): {e}", xbmc.LOGERROR)

        # ==================== 2. 进行中的剧集 (SQLite) ====================
        try:
            # 查询有续播点的剧集 -> 对应 tvshow
            cur = conn.execute(
                "SELECT DISTINCT e.idShow, e.lastPlayed "
                "FROM episode_view e "
                "WHERE e.resumeTimeInSeconds>0 AND (e.playCount IS NULL OR e.playCount=0) "
                "ORDER BY e.lastPlayed DESC"
            )
            tvshow_lastplayed = {}
            for row in cur:
                tid, lp = row[0], row[1] or ""
                if tid not in tvshow_lastplayed or lp > tvshow_lastplayed[tid]:
                    tvshow_lastplayed[tid] = lp

            # 进度映射已在函数开头预加载

            if tvshow_lastplayed:
                tvshow_before = len(all_items)
                for tvshow_id, lastplayed in list(tvshow_lastplayed.items())[:limit]:
                    try:
                        cur2 = conn.execute(
                            "SELECT idShow, c00, c01, rating, c07, c14, c09, c12, c17, "
                            "premiered, c11, uniqueid_value, userrating, votes, "
                            "playCount, lastPlayed, dateAdded, totalCount, watchedcount, "
                            "strPath, strFileName "
                            "FROM tvshow_view WHERE idShow=?", (tvshow_id,)
                        )
                        cols2 = [d[0] for d in cur2.description]
                        row2 = cur2.fetchone()
                        if row2:
                            tvshow = dict(zip(cols2, row2))
                            _format_sqlite_item(tvshow, 'tvshow')
                            tvshow["media_type"] = "tvshow"
                            tvshow["sort_time"] = lastplayed
                            tvshow["partial_progress"] = partial_map.get(tvshow_id, 0.0)
                            all_items.append(tvshow)
                    except Exception as e:
                        log(f"Error fetching tvshow {tvshow_id}: {e}", xbmc.LOGERROR)

                # Batch load art / cast for tvshows
                tvshow_items = all_items[tvshow_before:]
                tvshow_ids = [str(x.get('tvshowid', 0)) for x in tvshow_items]
                if tvshow_ids:
                    _load_art_batch(conn, tvshow_ids, 'tvshow', tvshow_items, 'tvshowid')
                    db._load_cast(conn, tvshow_items, 'tvshow')

            log(f"Found {len(tvshow_lastplayed)} in-progress TV shows (SQLite)")
        except Exception as e:
            log(f"Error fetching in-progress TV shows (SQLite): {e}", xbmc.LOGERROR)

        # ==================== 3. 进行中的电影集 (SQLite) ====================
        try:
            # 进度映射已在函数开头预加载

            inprogress_set_ids = []
            for set_id, progress in set_progress_map.items():
                total = progress.get("total", 0)
                watched = progress.get("watched", 0)
                partial = progress.get("partial", 0.0)
                if total > 0 and (watched > 0 or partial > 0) and (watched + partial < total):
                    inprogress_set_ids.append(set_id)

            if inprogress_set_ids:
                id_list = ",".join(str(s) for s in inprogress_set_ids)
                cur = conn.execute(
                    f"SELECT idSet, strSet, strOverview FROM sets WHERE idSet IN ({id_list})"
                )
                cols = [d[0] for d in cur.description]
                for row in cur:
                    movie_set = dict(zip(cols, row))
                    sid = movie_set.get("idSet")
                    movie_set["setid"] = sid
                    movie_set["title"] = movie_set.get("strSet", "")
                    movie_set["plot"] = movie_set.get("strOverview", "")
                    movie_set["media_type"] = "set"

                    progress = set_progress_map.get(sid, {})
                    movie_set["total"] = progress.get("total", 0)
                    movie_set["watched"] = progress.get("watched", 0)
                    movie_set["partial_progress"] = progress.get("partial", 0.0)
                    r_sum = progress.get("rating_sum", 0.0)
                    r_count = progress.get("rating_count", 0)
                    if r_count > 0:
                        movie_set["rating"] = round(r_sum / r_count, 1)

                    # 加载 art
                    acur = conn.execute(
                        f"SELECT type,url FROM art WHERE media_id={sid} AND media_type='set'"
                    )
                    art = {}
                    for t, u in acur:
                        art[t] = u
                    movie_set["art"] = art

                    # 最后播放时间
                    cur_lp = conn.execute(
                        "SELECT MAX(lastPlayed) FROM movie_view WHERE idSet=?", (sid,)
                    )
                    lp_row = cur_lp.fetchone()
                    movie_set["sort_time"] = lp_row[0] or ""
                    movie_set["lastplayed"] = movie_set["sort_time"]

                    all_items.append(movie_set)

            log(f"Found {len(inprogress_set_ids)} in-progress movie sets (SQLite)")
        except Exception as e:
            log(f"Error fetching in-progress movie sets (SQLite): {e}", xbmc.LOGERROR)

        conn.close()

    except Exception as e:
        log(f"Error in get_continue_watching_items (SQLite): {e}", xbmc.LOGERROR)

    # ==================== 4. 按最后播放时间排序 ====================
    def sort_key(item):
        sort_time = item.get("sort_time", "")
        return sort_time if sort_time else "0000-00-00 00:00:00"

    all_items.sort(key=sort_key, reverse=True)

    # ==================== 5. 限制数量 ====================
    result = all_items[:limit]

    log(f"Continue watching: returning {len(result)} items (movies: {sum(1 for x in result if x.get('media_type')=='movie')}, "
        f"tvshows: {sum(1 for x in result if x.get('media_type')=='tvshow')}, "
        f"sets: {sum(1 for x in result if x.get('media_type')=='set')})")

    return result


def _format_sqlite_item(item, media_type):
    """将 SQLite 原始字段格式化为与 JSON-RPC 兼容的字典"""
    # Rename columns from SQLite to JSON-RPC style
    col_map = {
        'idMovie': 'movieid', 'idShow': 'tvshowid', 'idSet': 'setid',
        'c00': 'title', 'c01': 'plot', 'c03': 'tagline',
        'c05': 'rating', 'c07': 'year', 'c10': 'mpaa', 'c14': 'genre',
        'c15': 'director', 'c16': 'originaltitle', 'c17': 'studio',
        'c20': 'trailer', 'c21': 'country', 'c22': 'premiered',
        'c13': 'sorttitle', 'c09': 'originaltitle', 'c12': 'mpaa',
        'c11': 'sorttitle',
        'uniqueid_value': 'imdbnumber',
        'userrating': 'userrating', 'votes': 'votes',
        'playCount': 'playcount', 'lastPlayed': 'lastplayed',
        'dateAdded': 'dateadded', 'totalTimeInSeconds': 'runtime',
        'strPath': 'file', 'strFileName': '_fname',
        'resumeTimeInSeconds': 'resume_position',
        'totalCount': 'episode', 'watchedcount': 'watchedepisodes',
        'strSet': 'title', 'strOverview': 'plot',
    }
    # Build mapped keys first
    mapped = {}
    for k, v in item.items():
        new_k = col_map.get(k, k)
        mapped[new_k] = v

    # Parse list fields
    for field in ('genre', 'country', 'director', 'studio'):
        val = mapped.get(field)
        if val and isinstance(val, str):
            mapped[field] = [x.strip() for x in val.split('/') if x.strip()]
        else:
            mapped[field] = []

    # Convert numeric fields
    for field in ('year', 'playcount', 'runtime', 'episode', 'watchedepisodes',
                  'userrating', 'votes', 'movieid', 'tvshowid', 'setid'):
        if field in mapped:
            try: mapped[field] = int(mapped[field] or 0)
            except: pass

    # Rating to float
    try: mapped['rating'] = float(mapped.get('rating', 0) or 0)
    except: mapped['rating'] = 0.0

    # Build resume object
    resume_pos = mapped.pop('resume_position', 0) or 0
    mapped['resume'] = {'position': resume_pos, 'total': mapped.get('runtime', 0) or 0}

    # Combine file path
    fname = mapped.pop('_fname', '') or ''
    fpath = mapped.get('file', '') or ''
    if fname and fpath:
        mapped['file'] = fpath.rstrip('/') + '/' + fname

    # Art stays empty - will be loaded separately if needed
    if 'art' not in mapped:
        mapped['art'] = {}

    # Write back to original item dict (in-place)
    item.clear()
    item.update(mapped)
