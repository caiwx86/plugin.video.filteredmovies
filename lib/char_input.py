# -*- coding: utf-8 -*-
"""
字母输入处理脚本
当用户点击A-Z字母按钮时，将字母添加到T9输入框
"""
import sys
import xbmcgui

if __name__ == '__main__':
    # 获取传入的字母参数
    if len(sys.argv) > 1:
        char = sys.argv[1].upper()

        # 获取当前输入内容
        home = xbmcgui.Window(10000)
        current_input = home.getProperty("MFG.T9Input") or ""

        # 添加新字母
        new_input = current_input + char

        # 更新输入框
        home.setProperty("MFG.T9Input", new_input)
