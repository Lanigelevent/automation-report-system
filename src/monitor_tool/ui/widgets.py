"""纯 UI 工具：日志重定向、版本读取、Win32 文件拖放。"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from typing import Any

# 2026-09-02（I4/ADR-2）：本模块是纯 UI 叶子工具，不再反向依赖 core.constants。
# APP_VERSION_FALLBACK 原在 core.constants（唯一消费方即下方 _get_app_version），
# 属"远距离作用"，迁回属地定义。（2026-09-06 残留清理：移除未使用的 `import tkinter as tk` 与 `_log_tag`。）
# （2026-10-08 R3：_Redirector 已迁 utils/log_redirect.py，此处不 re-export，
#  引用方（app_window / GUI 入口）直接从新位置导入。）
# 2026-09-16（结构整理 · 版本单一源）：版本号不再在 UI 层写死。
# 原 ``APP_VERSION_FALLBACK = "2026.8.29.0"`` 自 2026-08-29 起未更新，
# 而 2026-09-06 已发版 —— 用户从 GUI 读到的版本落后 18 天。
# 现改为从 utils.version（全项目唯一版本源）取值，发版只需改那一行。
from monitor_tool.utils.log import _disk_log
from monitor_tool.utils.version import __version__ as _VERSION

# 展示用版本号回退值（_get_app_version 读 exe 版本资源失败时使用；I4/ADR-2 迁入属地）。
# 保持**顶层赋值**形态（而非直接 re-export）：test_token_single_source 的
# 「迁出名属地」守卫要求 widgets.py 顶层绑定这个名字。
APP_VERSION_FALLBACK = _VERSION

def _get_app_version() -> str:
    """展示用版本号：优先读 exe 嵌入版本资源，失败回退常量。"""
    try:
        import win32api
        p = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
        info = win32api.GetFileVersionInfo(p, "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return "%d.%d.%d.%d" % ((ms >> 16) & 0xffff, ms & 0xffff,
                               (ls >> 16) & 0xffff, ls & 0xffff)
    except Exception:
        return APP_VERSION_FALLBACK

def _enable_drop_target(widget: Any, on_drop: Callable[[str], None]) -> None:
    """为 Tk 控件启用 Windows 原生文件拖放（无需第三方库）。拖入的文件路径回调 on_drop(path)。

    实现：子类化控件窗口过程，拦截 WM_DROPFILES，其余消息透传给原过程。
    失败（含非 Windows / 32 位环境）**留痕但不抛错**。

    ⚠【2026-10-03 UAT-D 重放抓获的双重缺陷，修复时勿回退】：
      ① `wintypes` **从未定义 LRESULT**（typeshed 与 CPython 运行时实测均无）——
         本函数首行的 `WINFUNCTYPE(wintypes.LRESULT, …)` 抛 AttributeError 被下方
         `except: pass` 静默吞掉 → **拖放功能自引入起从未生效**（docstring 声称的
         能力与事实不符，属「假成功」家族）。旧版「失败静默忽略」正是缺陷潜伏的
         原因（同 P0-D 教训），已改为留痕。
      ② 子类化后 `CallWindowProcW` **必须声明 argtypes/restype**：windll 无声明时
         ctypes 把 64 位 wp/lp 压成 c_int → 每条窗口消息一次 OverflowError
         （实测 150 秒 131 万次）并伴生 access violation。64 位透传三件套
         （CallWindowProcW / SetWindowLongPtrW / DragQueryFileW）全部显式声明。
    """
    try:
        import ctypes
        from ctypes import wintypes
        WM_DROPFILES = 0x0233
        GWL_WNDPROC = -4
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        # LRESULT = 指针尺寸有符号整数，与 LPARAM（c_longlong）同型——wintypes 没有
        # 这个别名，直接用 LPARAM，不再猜
        _LRESULT = wintypes.LPARAM
        WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND,
                                    wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        # 64 位安全三件套：无 argtypes 时大整数句柄/参数会在转换时溢出
        _call_wnd_proc = user32.CallWindowProcW
        _call_wnd_proc.argtypes = [WNDPROC, wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM]
        _call_wnd_proc.restype = _LRESULT
        _set_wnd_proc = user32.SetWindowLongPtrW
        _set_wnd_proc.argtypes = [wintypes.HWND, ctypes.c_int, WNDPROC]
        _set_wnd_proc.restype = _LRESULT
        shell32.DragQueryFileW.argtypes = [wintypes.WPARAM, wintypes.UINT,
                                           wintypes.LPWSTR, wintypes.UINT]
        shell32.DragFinish.argtypes = [wintypes.WPARAM]
        hwnd = int(widget.winfo_id())
        buf = ctypes.create_unicode_buffer(1024)

        def _proc(h: int, msg: int, wp: int, lp: int) -> int:
            """子类化窗口过程：拦截 WM_DROPFILES 解析拖入路径，其余消息透传原过程。"""
            if msg == WM_DROPFILES:
                n = shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)
                paths = []
                for i in range(n):
                    shell32.DragQueryFileW(wp, i, buf, 1024)
                    paths.append(buf.value)
                shell32.DragFinish(wp)
                if paths:
                    widget.after(0, lambda: on_drop(paths[0]))
                return 0
            return _call_wnd_proc(old_proc, h, msg, wp, lp)

        new_proc = WNDPROC(_proc)
        old_proc = WNDPROC(_set_wnd_proc(hwnd, GWL_WNDPROC, new_proc))
        widget._drop_new = new_proc  # 保持引用，避免被 GC 回收导致回调失效
    except Exception as e:
        # 留痕不抛错：拖放失效不得静默（P0-D 教训——静默正是缺陷潜伏数轮的原因）。
        # 拖放不可用不影响运行主流程（路径框手动选择始终可用）。
        # 【2026-10-16 S110】原实现是「try: print(...) except: pass」：print 在交付形态
        # 下**不可达**（两份 .spec 均 console=False → sys.stdout is None，print 静默
        # 空转），所以那条「留痕」实为空留痕，且外层 try/except 又把它二次吞掉。
        # 改走唯一落盘口 _disk_log（已含脱敏 + 轮转，且自身吞写盘异常，不会反噬本处）。
        _disk_log(f"! [拖放] 文件拖放启用失败（该控件无拖放；可改用「浏览」按钮选文件）：{e!r}\n")
