# -*- coding: utf-8 -*-
"""R0-3′ · 「窗口枚举失败 ⇒ 用户 WPS 被判可强杀」复现判据（缺口在场）。

缺陷形态（2026-12-11 审查 F1-6/F1-7 核实）：
    ``tests/_wps_quiesce.py::_window_pids`` 用
    ``user32.EnumWindows(WNDENUMPROC(_cb), 0)`` 取「有可见窗口的进程」，
    而 ctypes 调 ``EnumWindows`` 失败时**返回 0 而不抛异常**（未设 errcheck）
    ⇒ ``_cb`` 一次都不被调用 ⇒ 返回**空集**。随后
    ``headless_pids(remaining, set())`` 把**全部**残留判成「无窗口僵尸」
    ⇒ ``_terminate`` 逐个强杀 ⇒ **用户正开着的 WPS（含未保存文档）被结束**。
    那条 ``except Exception`` 分支是死代码 —— 它以为会抛，实际永远走不到。

本判据用两个**真实子进程**充当「本该受保护的 WPS」：
    ``_window_pids`` 返回空集 = 枚举失败后的真实产物 ⇒ 现状下两者都会进
    ``terminated``。F1-6 修复后（枚举失败必须 fail-safe，不得把空集读成
    「全都没有窗口」），本断言反转。

🔴 只结束本判据自己起的子进程；不碰任何真实 WPS。
判别力自检：``_window_pids`` 改回 ``{pid1}`` ⇒ 「两个都被终止」必须 FAIL。
"""
from __future__ import annotations

import os
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _wps_quiesce as wq  # noqa: E402


class _FakeBook:
    """假工作簿：Close 时从所属集合移除自己（与既有 test_wps_quiesce 同形）。"""

    def __init__(self, full_name: str) -> None:
        self.FullName = full_name
        self.closed: list[bool] = []
        self._owner = None

    def Close(self, SaveChanges=False):  # noqa: N802 - 模拟 COM 签名
        self.closed.append(SaveChanges)
        if self._owner is not None:
            self._owner.remove(self)


class _FakeBooks:
    def __init__(self, books) -> None:
        self._books = list(books)
        for b in self._books:
            b._owner = self

    @property
    def Count(self):  # noqa: N802 - 模拟 COM 签名
        return len(self._books)

    def __iter__(self):
        return iter(list(self._books))

    def remove(self, book) -> None:
        if book in self._books:
            self._books.remove(book)


class _FakeApp:
    def __init__(self, books) -> None:
        self.Workbooks = _FakeBooks(books)
        self.quit_calls = 0

    def Quit(self):  # noqa: N802 - 模拟 COM 签名
        self.quit_calls += 1


def _dispatcher(app):
    def _dispatch(progid: str):
        if progid != "Ket.Application":
            raise RuntimeError("没有这个 ProgID")
        return app
    return _dispatch


def test_enum_failure_treats_all_remaining_as_killable(monkeypatch):
    """缺口在场：窗口枚举失败（空集）⇒ 全部残留被判「无窗口」并被强杀。"""
    children = [
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        for _ in range(2)
    ]
    try:
        monkeypatch.setattr(
            wq, "_et_pids",
            lambda: [c.pid for c in children if c.poll() is None])
        # 枚举失败的真实产物就是空集：_cb 一次都没被调用
        monkeypatch.setattr(wq, "_window_pids", lambda: set())

        book = _FakeBook(r"C:\tmp\case_enum\汇总表.xlsm")
        app = _FakeApp([book])
        rep = wq.quiesce_wps(
            paths=[r"C:\tmp\case_enum\汇总表.xlsm"], timeout=0.2,
            dispatch=_dispatcher(app), settle_timeout=2.0)

        assert set(rep["terminated"]) == {c.pid for c in children}, (
            "缺口在场：枚举失败返回空集 ⇒ 有窗口的进程也被列入可强杀集合；"
            "实际 terminated=%r（期望两个替身都被结束）" % (rep["terminated"],))
        assert rep["ok"] is True, "替身被杀后应无残留；实际=%r" % (rep,)
        for c in children:
            assert c.poll() is not None, "缺口实证：替身进程真的被结束了"
    finally:
        for c in children:
            if c.poll() is None:
                c.kill()
            c.wait(timeout=10)


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))