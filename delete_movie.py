# -*- coding: utf-8 -*-
"""右键菜单：从片库删除影片/剧集/系列（电影、剧集、合集）。"""
import json

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon(id="plugin.video.filteredmovies")

METHODS = {
    "movie": ("VideoLibrary.RemoveMovie", "movieid", "电影"),
    "tvshow": ("VideoLibrary.RemoveTVShow", "tvshowid", "剧集"),
    "set": ("VideoLibrary.RemoveMovieSet", "setid", "系列"),
}

if __name__ == '__main__':
    dbid = xbmc.getInfoLabel("ListItem.DBID")
    dbtype = xbmc.getInfoLabel("ListItem.DBType")
    label = xbmc.getInfoLabel("ListItem.Label")
    xbmc.log("[plugin.video.filteredmovies] delete_movie: DBID=%s DBType=%s" % (dbid, dbtype),
             xbmc.LOGINFO)

    if dbid and dbtype in METHODS:
        method, id_key, name = METHODS[dbtype]
        title = ADDON.getLocalizedString(32165) + name
        message = ADDON.getLocalizedString(32166) % label
        if xbmcgui.Dialog().yesno(title, message):
            try:
                query = {"jsonrpc": "2.0", "method": method,
                         "params": {id_key: int(dbid)}, "id": 1}
                response = json.loads(xbmc.executeJSONRPC(json.dumps(query)))
                if "error" in response:
                    xbmcgui.Dialog().notification(
                        "FilteredMovies",
                        ADDON.getLocalizedString(32168) +
                        str(response["error"].get("message", "")), time=2500)
                else:
                    xbmcgui.Dialog().notification(
                        "FilteredMovies", ADDON.getLocalizedString(32167), time=2000)
                    xbmcgui.Window(10000).setProperty("MFG.ReloadID", "del_cm_" + str(dbid))
            except Exception as error:
                xbmcgui.Dialog().notification(
                    "FilteredMovies", ADDON.getLocalizedString(32168) + str(error), time=2500)
