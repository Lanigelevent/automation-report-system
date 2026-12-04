# -*- coding: utf-8 -*-
"""Tk 根创建重试守卫（`tests/_tkroot.py`）—— 瞬时签名必须**真的**被重试。

背景（TODO ⑱）：单进程 `pytest tests`（CI 同款口径）偶发 `_tkinter.TclError`，
失败在**创建阶段**而非回调；复跑即绿，只制造假红。项目为此加了"有界重试"
（`_tkroot.make_tk_root`）——但**该模块此前零行为测试**，于是它悄悄失效了：

🔴 **2026-10-15 实测抓到的失效**：瞬时签名只认 ``init.tcl``，而 Tcl 报错有
**两个变体**（缺哪个文件先被撞上就报哪个）：
  · ``Can't find a usable init.tcl ... couldn't read file``        ← 原判据内
  · ``Can't find a usable tk.tcl in the following directories:``   ← **漏网**
后者**根本没进重试**就被原样抛出 ⇒ CI 单进程口径出现
``FAILED tests/test_readback_summary.py::test_validation_messages``，
有界重试形同虚设。

本文件用 fake tk 驱动**生产函数** `make_tk_root`，钉死四条不变量：
  ① init.tcl 变体 → 必须重试并成功；
  ② **tk.tcl 变体 → 同样必须重试并成功**（本轮新修，改前直接抛）；
  ③ 真·无 display / 非 Tcl 错误 → **不得**重试（重试无益，且会把"真无 GUI"
     和"抖动"混为一色，是本项目最忌的假绿）；
  ④ 重试耗尽 → 抛出**最后一次**异常（不是第一次，便于定位）。

判别力：把 `_TRANSIENT_MARKS` 退回只含 ``init.tcl`` → 用例 ② 立即判红。
"""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)          # _tkroot 与测试同目录，按模块名导入
sys.path.insert(0, os.path.join(ROOT, "src"))

import _tkroot  # noqa: E402

try:
    import tkinter as _tkinter

    _TclError = _tkinter.TclError
except Exception:                                  # noqa: BLE001
    class _TclError(Exception):                    # 无 tkinter 时退化，不影响判据
        pass


_OK = object()


class _FakeTk:
    """按计划抛错的 fake tkinter：前 n 次抛指定异常，之后返回哨兵。"""

    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    def Tk(self):
        self.calls += 1
        if self.calls <= len(self.errors):
            raise self.errors[self.calls - 1]
        return _OK


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """重试间隔置 0：本文件测的是重试语义，不是等待时长。"""
    monkeypatch.setattr(_tkroot, "_DELAY", 0.0)


# ---------------------------------------------------------------- ① init.tcl 变体
def test_init_tcl_variant_is_retried():
    msg = ("Can't find a usable init.tcl in the following directories: \n"
           "    C:/x/tcl8.6\n\nC:/x/tcl8.6/init.tcl: couldn't read file")
    fake = _FakeTk([_TclError(msg), _TclError(msg)])
    assert _tkroot.make_tk_root(fake) is _OK
    assert fake.calls == 3, "两次瞬时失败后应重试至成功；实际调用 %d 次" % fake.calls


# ---------------------------------------------------------------- ② ★ 本轮新修
def test_tk_tcl_variant_is_retried():
    """★ 核心守卫：`tk.tcl` 变体同样必须进重试（改前签名不命中 ⇒ 直接抛出）。"""
    msg = "Can't find a usable tk.tcl in the following directories: \n    C:/x/tk8.6"
    fake = _FakeTk([_TclError(msg), _TclError(msg)])
    assert _tkroot.make_tk_root(fake) is _OK, (
        "★ tk.tcl 变体必须被判为瞬时失败并重试（它才是 2026-10-15 CI 假红的真因）；"
        "当前签名判据未覆盖该变体")
    assert fake.calls == 3, "两次瞬时失败后应重试至成功；实际调用 %d 次" % fake.calls


def test_tcl_find_library_variant_is_retried():
    """★ 第三种变体（同夜实测）：`invalid command name "tcl_findLibrary"`。

    init.tcl 没加载成功 ⇒ 它定义的过程不存在。该报文不含 init.tcl / tk.tcl 任一样式，
    按签名白名单判定同样会漏 —— 故判据已改为「Tk() 创建期的 TclError 一律重试」。
    """
    fake = _FakeTk([_TclError('invalid command name "tcl_findLibrary"')])
    assert _tkroot.make_tk_root(fake) is _OK, (
        "★ 初始化期「tcl_findLibrary 不存在」必须被判为瞬时失败并重试")
    assert fake.calls == 2


def test_couldnt_read_file_variant_is_retried():
    """第三类签名："couldn't read file" 亦须重试。"""
    fake = _FakeTk([_TclError("couldn't read file \"C:/x/foo.tcl\": permission denied")])
    assert _tkroot.make_tk_root(fake) is _OK
    assert fake.calls == 2


# ---------------------------------------------------------------- ③ 反向：不得重试
def test_no_display_is_not_retried():
    """真·无 display ⇒ 不得重试（重试无益，且会与"抖动"混色）。"""
    fake = _FakeTk([_TclError("no display name and no $DISPLAY environment variable")])
    with pytest.raises(_TclError):
        _tkroot.make_tk_root(fake)
    assert fake.calls == 1, "非瞬时签名必须原样抛出、一次都不重试；实际 %d 次" % fake.calls


def test_non_tcl_error_is_not_retried():
    fake = _FakeTk([RuntimeError("boom")])
    with pytest.raises(RuntimeError):
        _tkroot.make_tk_root(fake)
    assert fake.calls == 1


# ---------------------------------------------------------------- ④ 耗尽后抛最后一次
def test_exhausted_retries_raise_last_error():
    msg = "Can't find a usable init.tcl ... couldn't read file"
    errors = [_TclError(msg) for _ in range(_tkroot._ATTEMPTS)]
    fake = _FakeTk(errors)
    with pytest.raises(_TclError) as ei:
        _tkroot.make_tk_root(fake)
    assert fake.calls == _tkroot._ATTEMPTS, "应按 _ATTEMPTS 用尽重试"
    assert ei.value is errors[-1], "抛出的必须是**最后一次**异常（便于定位，不是第一次）"


def test_attempts_budget_is_bounded():
    """有界重试：既不能为 1（等于没重试），也不能无限。"""
    assert 2 <= _tkroot._ATTEMPTS <= 10, "_ATTEMPTS 应是有界的小整数；实际=%r" % (
        _tkroot._ATTEMPTS,)


if __name__ == "__main__":
    raise SystemExit(pytest.main([os.path.abspath(__file__), "-v"]))
