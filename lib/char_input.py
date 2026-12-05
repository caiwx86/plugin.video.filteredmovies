# -*- coding: utf-8 -*-
"""T9 搜索输入：追加字母/数字、删除、清空，并刷新海报墙。"""
import sys
import time

import xbmc
import xbmcgui

CLEAR_TOKENS = ('CLR', 'CLEAR')
DELETE_TOKENS = ('DEL', 'BACKSPACE', 'BKSP')


def refresh(home):
    home.setProperty('MFG.IsRefreshing', 'true')
    home.setProperty('MFG.ReloadID', 'clear_' + str(time.time()))
    xbmc.sleep(120)
    home.setProperty('MFG.ReloadID', str(time.time()))
    home.setProperty('MFG.IsRefreshing', 'false')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        raise SystemExit
    token = sys.argv[1].upper()
    home = xbmcgui.Window(10000)
    current = home.getProperty('MFG.T9Input') or ''
    if token in CLEAR_TOKENS:
        new_value = ''
    elif token in DELETE_TOKENS:
        new_value = current[:-1]
    else:
        new_value = current + token
    home.setProperty('MFG.T9Input', new_value)
    refresh(home)
