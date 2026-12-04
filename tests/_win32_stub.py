# -*- coding: utf-8 -*-
"""fake 套件的 Win32 隔离桩（2026-09-02）。

用途
----
把 ``monitor_tool.wps.wps_window`` 的 ``win32gui`` 换成**不产出任何窗口**的惰性实现，
使看门狗（``_watcher``）与弹窗消纳（``_try_handle_wps_alert``）在 fake 场景下
彻底空转，从而保证 fake 套件**绝不触碰真实系统窗口**。

为何必须隔离
------------
2026-09-02 事故：K11 把「拥有 WPS 主窗口的进程」纳入看门狗作用域后，本机真实
存在的 wps.exe 被收进 ``pid_set``，``test_run_core_fake.py`` 用例3 于是开始对
**真实系统窗口**执行 ``_bring_to_front`` / ``keybd_event`` / ``time.sleep``，
挂起超过 180s。

根因不在 K11（生产环境正需要覆盖承载 UI 的外壳进程），而在 fake 套件从未隔离
Win32 API——此前只是「碰巧」没有任何真实窗口标题命中 fake 工作簿文件名，才一直
没出事。这类靠运气的密封性必须换成结构性隔离。

用法
----
    from _win32_stub import install_inert_win32
    install_inert_win32()      # 必须在触发 run_core 之前调用
"""
from __future__ import annotations


class InertWin32Gui(object):
    """惰性 win32gui：枚举类方法不产出窗口，其余返回安全的空值。"""

    # ---- 枚举：核心隔离点，不回调任何 hwnd ----
    def EnumWindows(self, cb, ctx):
        return True

    def EnumChildWindows(self, hwnd, cb, ctx):
        return True

    # ---- 查询：一律空 ----
    def GetWindowText(self, hwnd):
        return ""

    def GetClassName(self, hwnd):
        return ""

    def GetWindowLong(self, hwnd, idx):
        return 0

    def GetWindowRect(self, hwnd):
        return (0, 0, 0, 0)

    def IsWindowVisible(self, hwnd):
        return False

    def IsWindow(self, hwnd):
        return False

    def GetForegroundWindow(self):
        return 0

    # ---- 副作用：一律安全返回，绝不真正操作窗口 ----
    def PostMessage(self, *args):
        return 0

    def SendMessage(self, *args):
        return 0

    def SetForegroundWindow(self, hwnd):
        return True

    def ShowWindow(self, hwnd, cmd):
        return True


def install_inert_win32(wps_window=None):
    """安装惰性 win32gui；**返回安装前那个** win32gui，供 :func:`restore_inert_win32` 还原。

    ⚠ 2026-10-16 语义变更：原实现返回「被改造的模块」，且**没有任何还原路径**。
    它在 ``test_run_core_fake.py`` 里是**模块级**调用 ⇒ 单进程 ``pytest tests`` 时
    **收集阶段即永久替换** ``wps_window.win32gui``，同进程后续套件全部跑在惰性桩上。
    实测后果：``test_silent_except_logging.py`` 有一条跨模块用例（断言 wps_pdf 与
    wps_window 共用同一个 win32gui 对象）在单进程下判红、一文件一进程下却绿 ——
    正是该污染造成的「模块身份分裂」。故现在返回原值，并由调用方配对还原。
    """
    if wps_window is None:
        import monitor_tool.wps.wps_window as wps_window  # noqa: F811
    saved = getattr(wps_window, "win32gui", None)
    wps_window.win32gui = InertWin32Gui()
    return saved


def restore_inert_win32(saved, wps_window=None):
    """把 ``wps_window.win32gui`` 还原为安装前的对象（``saved`` 由 ``install`` 返回）。

    单进程跑的必要条件：不还原就会让后续套件看到惰性桩，制造与真实环境不一致的
    假绿/假红（且完全无声）。
    """
    if wps_window is None:
        import monitor_tool.wps.wps_window as wps_window  # noqa: F811
    if saved is not None:
        wps_window.win32gui = saved
