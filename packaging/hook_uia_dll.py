# -*- coding: utf-8 -*-
"""PyInstaller 运行时钩子：把打包解压目录纳入 ctypes 的 DLL 搜索路径。

uiautomation 以 ``ctypes.cdll.UIAutomationClient_VC140_X64``（裸名）加载其
native DLL。one-file 模式下该 DLL 被解压到 ``sys._MEIPASS``，而 ctypes 裸名
加载默认不搜 ``_MEIPASS``（只搜 exe 同目录与系统 PATH），会导致打包后 exe 在
dialog PDF 导出时找不到 DLL。此钩子在启动时把 ``_MEIPASS`` 加入 DLL 搜索目录，
使裸名加载生效。仅打包态（frozen）执行；开发态无副作用。
"""
import os
import sys

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    try:
        os.add_dll_directory(sys._MEIPASS)
    except Exception:
        pass
