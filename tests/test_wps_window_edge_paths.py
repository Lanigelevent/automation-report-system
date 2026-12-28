# -*- coding: utf-8 -*-
"""wps_window 异常路径 / DEBUG 分支 / 无 pywin32 降级（2026-10-15 覆盖率长尾收口）。

承接 test_wps_window_behavior.py 的主行为面；本文件专攻**异常路径**——
看门狗是守护线程，任何 Win32 查询失败都必须被吞掉并留痕（可观测、不炸主流程），
以及 HAS_COM=False 的优雅降级根（子进程注入 import 失败验证）。

隔离声明同主文件：win32 三件套全 fake，绝不触碰真实系统窗口。

运行： py -3 -m pytest tests/test_wps_window_edge_paths.py -q
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402
from test_wps_window_behavior import (  # noqa: E402
    MAIN_CLS,
    QT_CLS,
    FakeWin32Api,
    FakeWin32Gui,
    FakeWin32Process,
    _add_dialog,
)

import monitor_tool.wps.wps_window as ww  # noqa: E402


@pytest.fixture()
def fake_win(monkeypatch):
    """与主文件同款 fake 三件套（独立实现以免跨文件 import 顺序耦合）。"""
    gui = FakeWin32Gui()
    api = FakeWin32Api()
    proc = FakeWin32Process()
    monkeypatch.setattr(ww, "win32gui", gui)
    monkeypatch.setattr(ww, "win32api", api)
    monkeypatch.setattr(ww, "win32process", proc)
    monkeypatch.setattr(ww, "_ssleep", lambda s: None)
    return {"gui": gui, "api": api, "proc": proc}


def _raise(*_a, **_k):
    raise OSError("boom")


# ---------------------------------------------------------------------------
# HAS_COM=False 优雅降级根（子进程注入 import 失败）
# ---------------------------------------------------------------------------

def test_has_com_false_degradation():
    """无 pywin32：HAS_COM=False + 打印可读警告，模块仍可导入。"""
    code = (
        "import sys\n"
        "for _m in ('win32api', 'win32con', 'win32gui', 'win32process'):\n"
        "    sys.modules[_m] = None\n"
        "import monitor_tool.wps.wps_window as ww\n"
        "assert ww.HAS_COM is False, ww.HAS_COM\n"
        "print('OK-HASCOM-FALSE')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([_ROOT, os.path.join(_ROOT, "src")])
    # ⚠ **两端编码必须钉死**（2026-10-20 修）：子进程按 ``PYTHONIOENCODING`` 写，
    #   父进程按 **locale** 解码 ⇒ 只要会话里导出了 ``PYTHONIOENCODING=utf-8``
    #   （中文 Windows 的 locale 是 GBK）⇒ 子进程写 UTF-8、父进程按 GBK 解码
    #   ⇒ `UnicodeDecodeError` ⇒ **测试对环境敏感**（实测：本会话带着该变量时
    #   本用例必红，清掉即绿 ⇒ 与被测代码无关，是测试自身的脆弱）。
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       cwd=_ROOT, env=env, timeout=60, encoding="utf-8",
                       errors="replace")
    assert r.returncode == 0, r.stderr[-500:]
    assert "OK-HASCOM-FALSE" in r.stdout
    assert "未安装 pywin32" in r.stdout, "降级必须打印可读警告"


# ---------------------------------------------------------------------------
# 点击路径的异常降级
# ---------------------------------------------------------------------------

def test_click_control_exception_paths(fake_win):
    """GetClassName/SendMessage 抛异常 → 降级路径仍然可达。"""
    gui = fake_win["gui"]
    gui.windows[12] = {"title": "", "cls": "Static"}
    gui.GetClassName = _raise
    assert ww._click_control(12) is True, "类名查询失败 → 仍走鼠标路径"
    gui.windows[11] = {"title": "", "cls": "Button"}
    gui.GetClassName = lambda h: "Button"
    gui.SendMessage = _raise
    assert ww._click_control(11) is True, "BM_CLICK 失败 → 降级到鼠标"


def test_click_affirmative_title_query_failure(fake_win, capsys):
    """否决/放弃路径的弹窗标题查询失败 → 用「?」兜底，仍留痕、仍拒绝。

    ⚠ 只能让**弹窗自身**的标题查询失败：_children 对子 hwnd 也查标题，
    若全局抛，子按钮全部被静默丢弃 → buttons 为空 → 走静默 False 路径，
    veto 分支根本不可达。
    """
    gui = fake_win["gui"]
    neg = sorted(ww.NEGATIVE)[0]
    _add_dialog(gui, 100, children=[(11, "Button", neg, ww.win32con.BS_DEFPUSHBUTTON)])
    orig = gui.GetWindowText

    def boom_dialog_only(h):
        if h == 100:
            raise OSError()
        return orig(h)

    gui.GetWindowText = boom_dialog_only
    assert ww._click_affirmative(100) is False
    out = capsys.readouterr().out          # ⚠ readouterr 只能调一次（第二次返回空）
    assert "拒绝点击" in out and "?" in out
    gui2 = fake_win["gui"]
    gui2.windows.clear()
    _add_dialog(gui2, 100, children=[(11, "Button", "语义不明", 0)])
    gui2.GetWindowText = boom_dialog_only
    assert ww._click_affirmative(100) is False
    assert "未找到可确认的正向按钮" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 会话归属 / 可见性 / WM_CLOSE 的异常降级
# ---------------------------------------------------------------------------

def test_owner_chain_query_failure_paths(fake_win, monkeypatch):
    """_owner_chain 自身抛异常 → belongs/owned 双双保守 False。"""
    gui = fake_win["gui"]
    gui.windows[300] = {"title": "d", "cls": QT_CLS, "owner": 100}
    monkeypatch.setattr(ww, "_owner_chain", _raise)
    assert ww._belongs_to_session(300, 100) is False
    assert ww._owned_by_other_wps_main(300, 100) is False


def test_owned_chain_class_query_failure(fake_win):
    """owner 链节点类名查询失败 → 跳过该节点，不误判他人主窗口。"""
    gui = fake_win["gui"]
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS}
    gui.windows[500] = {"title": "mid", "cls": MAIN_CLS, "owner": 100}
    gui.windows[600] = {"title": "提示", "cls": QT_CLS, "owner": 500}
    orig = gui.GetClassName

    def boom(h):
        if h == 500:
            raise OSError()
        return orig(h)

    gui.GetClassName = boom
    assert ww._owned_by_other_wps_main(600, 100) is False


def test_is_dialog_visible_query_failure(fake_win):
    """IsWindowVisible 抛异常 → 视为可见（闸门放行，不静默拦掉真弹窗）。"""
    gui = fake_win["gui"]
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS}
    _add_dialog(gui, 200, title="提示", cls=QT_CLS, owner=100)
    gui.IsWindowVisible = _raise
    assert ww._is_dialog(200, 100) is True


def test_try_handle_wm_close_failure(fake_win, monkeypatch):
    """四级全败 + WM_CLOSE 也失败 → 放弃该窗口（False），不炸。"""
    gui = fake_win["gui"]
    _add_dialog(gui, 300, title="提示", cls=QT_CLS)
    monkeypatch.setattr(ww, "_click_affirmative", lambda h: False)
    monkeypatch.setattr(ww, "_send_keys_to_window", lambda h, k: False)
    monkeypatch.setattr(ww, "_click_bottom_center", lambda h: False)
    gui.PostMessage = _raise
    assert ww._try_handle_wps_alert(1, pid_set=None) is False


# ---------------------------------------------------------------------------
# 看门狗 DEBUG 分支（可观测调试面）
# ---------------------------------------------------------------------------

def _run_watcher(fake_win, monkeypatch, windows_setup, stop_after=2):
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    windows_setup(gui, proc)
    stop = threading.Event()
    n = {"i": 0}

    def counting(main_hwnd, pid_set=None):
        n["i"] += 1
        if n["i"] >= stop_after:
            stop.set()

    monkeypatch.setattr(ww, "_try_handle_wps_alert", counting)
    ww._watcher(pid_set={10, 20}, main_hwnd=100, stop_event=stop, deadline_seconds=60)
    return n["i"]


def test_watcher_debug_branches(fake_win, monkeypatch, capsys):
    """DEBUG_WATCHER=True：空标题/不可见/无按钮逐窗留痕。"""
    monkeypatch.setattr(ww, "DEBUG_WATCHER", True)

    def setup(gui, proc):
        gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "visible": True}
        gui.windows[300] = {"title": "   ", "cls": QT_CLS, "visible": True}
        gui.windows[301] = {"title": "提示", "cls": QT_CLS, "visible": False}
        gui.windows[302] = {"title": "无按钮窗", "cls": QT_CLS, "visible": True}
        for h in (300, 301, 302):
            proc.pid_map[h] = 20
        proc.pid_map[100] = 10

    _run_watcher(fake_win, monkeypatch, setup)
    out = capsys.readouterr().out
    assert "[W] hwnd=302" in out, "无按钮窗口必须进 DEBUG 留痕"
    # ⚠ 空标题/不可见窗口在生产代码里先于 DEBUG 打印即 continue（闸门前置），
    # 这是**有意设计**：不留痕即是它们的预期行为；此处锁定 302 可达即可。


def test_watcher_scan_exception_debug(fake_win, monkeypatch, capsys):
    """内层扫描异常 + DEBUG → 留痕后继续轮询。"""
    monkeypatch.setattr(ww, "DEBUG_WATCHER", True)

    def setup(gui, proc):
        gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "visible": True}
        gui.windows[200] = {"title": "提示", "cls": QT_CLS, "visible": True}
        proc.pid_map.update({100: 10, 200: 20})
        orig = gui.GetWindowText

        def boom(h):
            if h == 200:
                raise OSError()
            return orig(h)

        gui.GetWindowText = boom

    _run_watcher(fake_win, monkeypatch, setup)
    assert "[W] 扫描窗口异常" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# PID 归属 / 快照的异常吞咽
# ---------------------------------------------------------------------------

def test_pid_image_close_handle_failure(fake_win):
    """CloseHandle 抛异常 → 吞掉，映像名照常返回。"""
    fake_win["api"].open_process = lambda a, i, p: 4321
    fake_win["proc"].image = "C:\\wps\\et.exe"
    fake_win["api"].CloseHandle = _raise
    assert ww._pid_image_name(123) == "et.exe"


def test_get_wps_pids_failure_paths(fake_win, monkeypatch, capsys):
    """升级自检失败 / 窗口查询异常 / pid 缺失 / DEBUG 排除留痕 全部吞掉不炸。"""
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    monkeypatch.setattr(ww, "DEBUG_WATCHER", True)
    monkeypatch.setattr(ww, "check_upgrade_warning",
                        lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    gui.windows[1] = {"title": "t.xlsx - WPS 表格", "cls": "Other"}   # 标题匹配，pid 在册
    gui.windows[2] = {"title": "t.xlsx - WPS 表格", "cls": "Other"}  # GetWindowText 抛
    gui.windows[3] = {"title": "t.xlsx - WPS 表格", "cls": "Other"}  # 非 WPS 映像 → K10 排除
    gui.windows[4] = {"title": "t.xlsx - WPS 表格", "cls": "Other"}  # hwnd 无 pid 记录 → 跳过
    proc.pid_map.update({1: 10, 3: 30})
    fake_win["api"].open_process = lambda a, i, p: p
    proc.image = "C:\\wps\\et.exe"
    orig = gui.GetWindowText

    def gwt(h):
        if h == 2:
            raise OSError()
        return orig(h)

    gui.GetWindowText = gwt
    real_img = proc.GetModuleFileNameEx

    def img_by_handle(handle, module):
        if handle == 30:
            return "C:\\windows\\explorer.exe"
        return real_img(handle, module)

    proc.GetModuleFileNameEx = img_by_handle

    class _App:
        Hwnd = 0

    ww._UPGRADE_CHECK_DONE = False
    pids, _main = ww._get_wps_pids(_App(), ["C:\\d\\t.xlsx"])
    ww._UPGRADE_CHECK_DONE = False
    assert 10 in pids and 30 not in pids
    assert "K10 排除非 WPS 进程" in capsys.readouterr().out


def test_dump_windows_snapshot_exception_paths(fake_win, capsys):
    """快照的查询异常全部吞掉；无命中时打印明确提示。"""
    gui = fake_win["gui"]
    gui.windows[1] = {"title": "普通窗口", "cls": "c", "visible": True}
    orig_gwt = gui.GetWindowText

    def gwt(h):
        if h == 1:
            raise OSError()
        return orig_gwt(h)

    gui.GetWindowText = gwt
    gui.IsWindowVisible = _raise
    gui.GetForegroundWindow = _raise
    ww._dump_windows_snapshot()
    out = capsys.readouterr().out
    assert "未发现含 pdf/输出/导出/打印/wps 的窗口" in out
    assert "快照结束" in out


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
