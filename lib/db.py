# -*- coding: utf-8 -*-
"""SQLite direct access for Kodi 21 Omega (MyVideos131) with art loading"""
import sqlite3, time, json
from .common import log, DB_PATH

_MOVIE_FIELDS = [
    ('movieid', 'idMovie'), ('title', 'c00'), ('plot', 'c01'), ('tagline', 'c03'),
    ('rating', 'c05'), ('year', 'c07'), ('mpaa', 'c10'), ('genre', 'c14'),
    ('director', 'c15'), ('originaltitle', 'c16'), ('studio', 'c17'),
    ('trailer', 'c20'), ('country', 'c21'), ('premiered', 'c22'), ('sorttitle', 'c13'),
    ('imdbnumber', 'uniqueid_value'), ('userrating', 'userrating'), ('votes', 'votes'),
    ('playcount', 'playCount'), ('lastplayed', 'lastPlayed'), ('dateadded', 'dateAdded'),
    ('runtime', 'totalTimeInSeconds'), ('file', 'strPath'), ('_fname', 'strFileName'), ('resume', 'resumeTimeInSeconds'),
]
_TVSHOW_FIELDS = [
    ('tvshowid', 'idShow'), ('title', 'c00'), ('plot', 'c01'),
    ('rating', 'c05'), ('year', 'c07'), ('genre', 'c14'),
    ('originaltitle', 'c09'), ('mpaa', 'c12'), ('studio', 'c17'),
    ('premiered', 'premiered'), ('sorttitle', 'c11'), ('imdbnumber', 'uniqueid_value'),
    ('userrating', 'userrating'), ('votes', 'votes'),
    ('playcount', 'playCount'), ('lastplayed', 'lastPlayed'), ('dateadded', 'dateAdded'),
    ('episode', 'totalCount'), ('watchedepisodes', 'watchedcount'), ('file', 'strPath'), ('_fname', 'strFileName'),
]
_LIST_FIELDS = ['genre', 'country', 'director', 'studio']
_INT_FIELDS = ['year', 'playcount', 'runtime', 'episode', 'watchedepisodes',
               'userrating', 'votes', 'resume', 'tvshowid', 'movieid']

def _conn(): return sqlite3.connect(DB_PATH)
def _get_val(f, k, d=None): return f[k] if f and k in f else d

def _parse_list(val):
    if val and isinstance(val, str):
        return [v.strip() for v in val.split('/') if v.strip()]
    return val if isinstance(val, list) else ([] if not val else [val])

def _format_item(item):
    for k in _INT_FIELDS:
        if k in item:
            try: item[k] = int(item.get(k,0) or 0)
            except: pass
    try: item['rating'] = float(item.get('rating',0) or 0)
    except: pass
    for k in _LIST_FIELDS:
        if k in item:
            item[k] = _parse_list(item.get(k))
    rv = item.get('resume',0) or 0
    item['resume'] = {'position': rv, 'total': item.get('runtime',0) or 0}
    # Combine strPath + strFileName for full file path
    fname = item.pop('_fname', '') or ''
    fpath = item.get('file', '') or ''
    if fname and fpath:
        item['file'] = fpath.rstrip('/') + '/' + fname
    # Art loaded separately

def _load_art(conn, items, media_type):
    """Batch-load art for a list of items from the art table"""
    if not items: return
    id_key = 'movieid' if media_type == 'movie' else 'tvshowid'
    ids = [str(item.get(id_key, 0)) for item in items if item.get(id_key)]
    if not ids: return

    mtype = media_type if media_type != 'tvshow' else 'tvshow'
    # Kodi art table: art_id, media_id, media_type, type, url
    sql = f"SELECT media_id, type, url FROM art WHERE media_id IN ({','.join(ids)}) AND media_type='{mtype}'"
    cur = conn.execute(sql)
    art_map = {}
    for media_id, art_type, url in cur:
        media_id = str(media_id)
        if media_id not in art_map:
            art_map[media_id] = {}
        art_map[media_id][art_type] = url

    for item in items:
        mid = str(item.get(id_key, 0))
        item['art'] = art_map.get(mid, {})

def _load_cast(conn, items, media_type):
    """Batch-load cast (actors + roles + headshots) for a list of items"""
    if not items: return
    id_key = 'movieid' if media_type == 'movie' else 'tvshowid'
    ids = [str(item.get(id_key, 0)) for item in items if item.get(id_key)]
    if not ids: return

    mtype = media_type if media_type != 'tvshow' else 'tvshow'
    # Kodi actor_link: actor_id, media_id, media_type, role, cast_order
    # actor: actor_id, name, art_urls (Kodi 19+ 头像存此处 JSON 数组；早期版本存 art 表)
    sql = (
        f"SELECT al.media_id, a.name, al.role, al.cast_order, a.actor_id, a.art_urls "
        f"FROM actor_link al "
        f"JOIN actor a ON a.actor_id = al.actor_id "
        f"WHERE al.media_id IN ({','.join(ids)}) AND al.media_type='{mtype}' "
        f"ORDER BY al.media_id, al.cast_order"
    )
    cast_map = {}
    actor_ids = set()
    cur = conn.execute(sql)
    for media_id, name, role, order, actor_id, art_urls in cur:
        mid = str(media_id)
        cast_map.setdefault(mid, []).append({
            'name': name or '',
            'role': role or '',
            'order': int(order or 0),
            'actor_id': actor_id,
            'art_urls': art_urls or '',
        })
        actor_ids.add(str(actor_id))

    # 1) 优先从 art 表取演员头像（Kodi 18 及更早）
    thumb_map = {}
    if actor_ids:
        aids = ','.join(actor_ids)
        try:
            acur = conn.execute(
                f"SELECT media_id, url FROM art WHERE media_id IN ({aids}) AND media_type='actor' AND type='thumb'"
            )
            for actor_id, url in acur:
                thumb_map[str(actor_id)] = url
        except Exception:
            pass

    for item in items:
        mid = str(item.get(id_key, 0))
        cast_list = cast_map.get(mid, [])
        for c in cast_list:
            # 先 art 表，再 art_urls（Kodi 19+），否则空
            thumb = thumb_map.get(str(c.get('actor_id', '')), '')
            if not thumb:
                au = c.get('art_urls', '')
                if au:
                    try:
                        arr = json.loads(au)
                        if isinstance(arr, list) and arr:
                            thumb = arr[0]
                        elif isinstance(arr, str):
                            thumb = arr
                    except Exception:
                        thumb = au  # 当作单个 URL
            c['thumbnail'] = thumb
            c.pop('actor_id', None)
            c.pop('art_urls', None)
        item['cast'] = cast_list

def _build_props(media_type):
    cols_cache = getattr(_build_props, '_cache', {})
    if media_type not in cols_cache:
        table = 'movie_view' if media_type in ('movie','concert','documentary') else 'tvshow_view'
        conn = _conn()
        cur = conn.execute(f'SELECT * FROM {table} LIMIT 0')
        all_cols = [d[0] for d in cur.description]
        conn.close()
        fields = _MOVIE_FIELDS if media_type in ('movie','concert','documentary') else _TVSHOW_FIELDS
        props = {}
        for py_name, db_name in fields:
            for c in (py_name, db_name):
                if c in all_cols:
                    props[py_name] = c
                    break
        cols_cache[media_type] = props
    return cols_cache[media_type]

def _build_sql(media_type, filters, limit, props, offset=0):
    table = 'movie_view' if media_type in ('movie','concert','documentary') else 'tvshow_view'
    selects = [f'{db_col} as {py_name}' for py_name, db_col in props.items()]
    sql = f'SELECT {", ".join(selects)} FROM {table}'
    w = []
    if filters:
        g = _get_val(filters, 'filter.genre')
        if g and g not in ('类型','其他'):
            gc = props.get('genre','c14')
            sv = [g]
            if g == '科幻': sv.append('Sci-Fi & Fantasy')
            elif g == '战争': sv.append('War & Politics')
            elif g == '音乐': sv.extend(['Music', '音樂'])
            w.append('(' + ' OR '.join([f"{gc} LIKE '%{v}%'" for v in sv]) + ')')
        r = _get_val(filters, 'filter.region')
        if r and r != '__other__':
            rc = props.get('country','c21')
            w.append(f"{rc} LIKE '%{r}%'")
        yv = _get_val(filters, 'filter.year')
        if yv and yv not in ('年份',):
            yc = props.get('year','c07')
            ym = {
                'this_year': f"CAST({yc} AS INTEGER) = strftime('%Y','now')",
                '2020s': f"CAST({yc} AS INTEGER) BETWEEN 2020 AND 2029",
                '2010s': f"CAST({yc} AS INTEGER) BETWEEN 2010 AND 2019",
                '2000s': f"CAST({yc} AS INTEGER) BETWEEN 2000 AND 2009",
                '1990s': f"CAST({yc} AS INTEGER) BETWEEN 1990 AND 1999",
                '1980s': f"CAST({yc} AS INTEGER) BETWEEN 1980 AND 1989",
                '1970s': f"CAST({yc} AS INTEGER) BETWEEN 1970 AND 1979",
                '1960s': f"CAST({yc} AS INTEGER) BETWEEN 1960 AND 1969",
                'older': f"CAST({yc} AS INTEGER) < 1960",
            }
            if yv in ym: w.append(ym[yv])
        rks = [k for k in filters if k.startswith('filter.rating.')]
        if rks:
            rc = props.get('rating','c05')
            parts = []
            for k in rks:
                if '10-9' in k: parts.append(f'CAST({rc} AS REAL) >= 9.0')
                elif '9-8' in k: parts.append(f'CAST({rc} AS REAL) BETWEEN 8.0 AND 9.0')
                elif '8-7' in k: parts.append(f'CAST({rc} AS REAL) BETWEEN 7.0 AND 8.0')
                elif '7-6' in k: parts.append(f'CAST({rc} AS REAL) BETWEEN 6.0 AND 7.0')
                elif '6分以下' in k: parts.append(f'CAST({rc} AS REAL) < 6.0')
            if parts: w.append('(' + ' OR '.join(parts) + ')')
        t9 = _get_val(filters, 'filter.t9')
        if t9:
            ot = props.get('originaltitle','c16')
            w.append(f"{ot} LIKE '%{str(t9).strip()}%'")
        lt = _get_val(filters, 'filter.letter')
        if lt:
            tc = props.get('title','c00')
            w.append(f"{tc} LIKE '{lt}%'")
    if w: sql += ' WHERE ' + ' AND '.join(w)
    s = _get_val(filters, 'filter.sort', 'dateadded') if filters else 'dateadded'
    sk = props.get(s, props.get('dateadded','dateAdded'))
    sql += f' ORDER BY {sk if s!="random" else "RANDOM()"} DESC'
    if limit: sql += f' LIMIT {limit}'
    if offset: sql += f' OFFSET {offset}'
    return sql

def sqlite_get_items(filters=None, limit=500, offset=0):
    mt = _get_val(filters, 'filter.mediatype', '') if filters else ''
    results = []
    try:
        conn = _conn(); t0 = time.time()
        if not mt:
            for m in ('movie','tvshow'):
                props = _build_props(m)
                sql = _build_sql(m, filters, limit, props, offset)
                log(f'[SQLite] {m}: {sql[:120]}...')
                cur = conn.execute(sql)
                cols = [d[0] for d in cur.description]
                batch = []
                for row in cur:
                    item = dict(zip(cols, row)); item['media_type'] = m
                    _format_item(item); batch.append(item)
                _load_art(conn, batch, m)
                _load_cast(conn, batch, m)
                results.extend(batch)
        else:
            m = 'tvshow' if mt == 'tvshow' else 'movie'
            props = _build_props(m)
            sql = _build_sql(m, filters, limit, props, offset)
            log(f'[SQLite] {m}: {sql[:120]}...')
            cur = conn.execute(sql)
            cols = [d[0] for d in cur.description]
            for row in cur:
                item = dict(zip(cols, row)); item['media_type'] = mt
                _format_item(item); results.append(item)
            _load_art(conn, results, m)
            _load_cast(conn, results, m)
        conn.close()
        if not mt:
            sk = _get_val(filters,'filter.sort','dateadded') if filters else 'dateadded'
            km = {'dateadded':'dateadded','latest':'year','rating':'rating',
                  'lastplayed':'lastplayed','hot':'playcount'}
            results.sort(key=lambda x: str(x.get(km.get(sk,'dateadded'),'') or ''), reverse=True)
            results = results[:limit]
        log(f'[SQLite] {len(results)} items in {time.time()-t0:.3f}s')
        return results
    except Exception as e:
        log(f'[SQLite] ERR: {e}'); raise


def sqlite_get_sets(filters=None, limit=500, offset=0):
    try:
        conn=_conn(); t0=time.time()
        sql='SELECT idSet as setid, strSet as title, strOverview as plot FROM sets'
        sql+=' ORDER BY strSet'
        if limit: sql+=f' LIMIT {limit}'
        cur=conn.execute(sql)
        cols=[d[0] for d in cur.description]
        results=[]
        for row in cur:
            item=dict(zip(cols,row))
            item['media_type']='set'
            mid=str(item.get('setid',0))
            acur=conn.execute(f"SELECT type,url FROM art WHERE media_id={mid} AND media_type='set'")
            art={}
            for t,u in acur: art[t]=u
            item['art']=art
            # Load progress
            sid=int(item.get('setid',0))
            cur2=conn.execute(f'SELECT COUNT(*),SUM(CASE WHEN playCount>0 THEN 1 ELSE 0 END),SUM(CASE WHEN resumeTimeInSeconds>0 AND totalTimeInSeconds>0 THEN CAST(resumeTimeInSeconds AS REAL)/totalTimeInSeconds ELSE 0 END) FROM movie_view WHERE idSet={sid}')
            r=cur2.fetchone()
            if r: item['total'],item['watched'],item['partial_progress']=r[0]or 0,r[1]or 0,r[2]or 0
            cur3=conn.execute(f'SELECT AVG(CAST(rating AS REAL)) FROM movie_view WHERE idSet={sid} AND CAST(rating AS REAL)>0')
            r2=cur3.fetchone()
            if r2 and r2[0]: item['rating']=round(r2[0],1)
            results.append(item)
        conn.close()
        log(f'[SQLite] sets: {len(results)} items in {time.time()-t0:.3f}s')
        return results[:limit]
    except Exception as e:
        log(f'[SQLite] sets ERR: {e}'); raise


def get_total_count():
    try:
        conn = _conn()
        cur = conn.execute('SELECT COUNT(*) FROM movie_view'); mc = cur.fetchone()[0]
        cur = conn.execute('SELECT COUNT(*) FROM tvshow_view'); tc = cur.fetchone()[0]
        cur = conn.execute('SELECT COUNT(*) FROM sets'); sc = cur.fetchone()[0]
        conn.close(); return mc + tc + sc
    except: return 0
