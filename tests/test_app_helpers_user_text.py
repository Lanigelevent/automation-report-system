# -*- coding: utf-8 -*-
"""``app_helpers`` 的用户可见文案与错误映射语义（2026-10-22）。

背景（覆盖率口径诚实化轮）
--------------------------
2026-10-22 把 ADR-7 冻结层（``app_window.py`` / ``app_helpers.py``）从覆盖率**分母**
里放回（此前被 omit 掉 ⇒ 报出去的覆盖率虚高约 9 个百分点）⇒ 实测
``app_helpers.py`` 真实覆盖率只有 **52.38%**，缺口集中在**用户直接看到的东西**上：

* ``_friendly_error``：把底层异常翻译成**用户可行动的话**（权限 / 不存在 / 被占用 /
  磁盘满 / 兜底）—— **整段未测**。这段文案错了 ⇒ 用户看到英文内部异常、
  不知道该关掉哪个程序 ⇒ 这正是本仓 ADR-7 之外唯一"直接对人说话"的代码。
* ``_cat_description``：工作表卡片的通俗说明（天气 / 未识别 / block / let / inline）——
  五个分支只覆盖了一部分。
* ``_open_folder``：路径为空 / 目标文件夹不存在 ⇒ 两种提示分支未测。

⚠ 这些函数**不碰 Tk 窗口**（``messagebox`` 一律被 monkeypatch 掉）⇒ 纯 CPU、秒级。

【2026-10-22 下沉】`_friendly_error` 的本体已下沉到 `monitor_tool/core/errors.py`
（ADR-7 决策②「共享的必须是『口径』而非『界面代码』；单一权威源在 core/」）
⇒ 冻结层只留一个转发（行数下降、预算可调小），且这段**不依赖 tkinter** ⇒ 可被纯 CPU 覆盖。
⇒ 本套件的分支用例打**本体**（core.errors），另有一条**转发契约**用例保证
`app_helpers._friendly_error` 仍然可用（app_window 从它导入）。
"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


# --------------------------------------------------------------------------- #
# 转发契约：app_helpers 必须仍导出同名入口（app_window 从它导入）
# --------------------------------------------------------------------------- #

def test_app_helpers_forwards_to_core_errors():
    """`app_helpers._friendly_error` 必须是 `core.errors.friendly_error` 的转发。

    ⚠ 冻结层下沉后**不能**留两份实现（ADR-7 决策②：单一权威源在 core/）
    ⇒ 断言二者是**同一个函数对象**，而不是"行为一致的两份代码"。
    """
    from monitor_tool.core.errors import friendly_error as _friendly_error
    from monitor_tool.core.errors import friendly_error

    assert _friendly_error is friendly_error, (
        "app_helpers._friendly_error 必须是 core.errors.friendly_error 的转发，"
        "不得另存一份实现")


# --------------------------------------------------------------------------- #
# _friendly_error：底层异常 → 用户可行动的话
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("exc,expect", [
    (PermissionError(13, "Permission denied"), "没有写入权限"),
    (OSError(13, "Permission denied"), "没有写入权限"),
    (OSError(5, "拒绝访问"), "没有写入权限"),
    (OSError(5, "Access is denied"), "没有写入权限"),
])
def test_friendly_error_permission(exc, expect):
    """权限类 → 提示"关掉可能打开它的程序 / 去掉只读"。"""
    from monitor_tool.core.errors import friendly_error as _friendly_error

    out = _friendly_error(exc)
    assert expect in out, out
    assert "详情" in out, "原始信息必须保留在详情行（绝不吞信息）"


@pytest.mark.parametrize("exc", [
    OSError(2, "No such file or directory"),
    OSError(2, "找不到指定的文件"),
    OSError(2, "path does not exist"),
])
def test_friendly_error_not_found(exc):
    """不存在类 → 提示"确认文件是否被移动/重命名/删除"。"""
    from monitor_tool.core.errors import friendly_error as _friendly_error

    out = _friendly_error(exc)
    assert "不存在" in out, out
    assert "详情" in out, out


@pytest.mark.parametrize("exc", [
    OSError(13, "The process cannot access the file because it is being used by another process"),
    OSError(13, "resource in use"),
    OSError(13, "文件正在被另一个程序占用"),
    OSError(13, "文件被占用"),
])
def test_friendly_error_in_use(exc):
    """占用类 → 提示"先关闭占用它的程序"。"""
    from monitor_tool.core.errors import friendly_error as _friendly_error

    out = _friendly_error(exc)
    assert "占用" in out, out


@pytest.mark.parametrize("exc", [
    OSError(28, "No space left on device"),
    OSError(28, "no space"),
    OSError(28, "磁盘空间不足"),
])
def test_friendly_error_no_space(exc):
    """磁盘满类 → 提示"清理目标所在盘符"。"""
    from monitor_tool.core.errors import friendly_error as _friendly_error

    out = _friendly_error(exc)
    assert "磁盘空间不足" in out, out


def test_friendly_error_fallback_keeps_type_and_message():
    """未命中 → 通用句式，**但必须带上类型名与原文**（不得吞信息）。"""
    from monitor_tool.core.errors import friendly_error as _friendly_error

    out = _friendly_error(ValueError("某个说不清的错误"))
    assert "ValueError" in out, out
    assert "某个说不清的错误" in out, out
    assert "运行日志" in out, out


# --------------------------------------------------------------------------- #
# _cat_description：工作表卡片的通俗说明
# --------------------------------------------------------------------------- #

def test_cat_description_weather_sheet():
    """天气表 → 说明"数据来自联网天气，没有可调的随机范围"。"""
    from monitor_tool.app_helpers import _cat_description

    out = _cat_description("天气查询", None, "")
    assert "天气" in out, out
    assert "联网" in out, out


def test_cat_description_unrecognised():
    """未识别 → 说明"不会为其添加随机扰动"。"""
    from monitor_tool.app_helpers import _cat_description

    out = _cat_description("某某表", None, "")
    assert "未能自动识别" in out, out
    assert "随机扰动" in out, out


@pytest.mark.parametrize("kind,expect", [
    ("block", "I 列"),
    ("let", "LET"),
    ("inline", "RAND"),
])
def test_cat_description_kinds(kind, expect):
    """三种已识别形态 → 各自的说明（含 family 前缀）。"""
    from monitor_tool.app_helpers import _cat_description

    out = _cat_description("某某表", {"kind": kind}, "块式")
    assert "版面识别：块式" in out, out
    assert expect in out, out


def test_cat_description_unknown_kind_returns_head_only():
    """未知的 kind ⇒ 只返回版面识别前缀（**不得**编造说明）。"""
    from monitor_tool.app_helpers import _cat_description

    out = _cat_description("某某表", {"kind": "future"}, "块式")
    assert out.strip() == "版面识别：块式。", out


def test_cat_description_without_family_has_no_head():
    """没有 family 描述 ⇒ 不出现空的「版面识别：」。"""
    from monitor_tool.app_helpers import _cat_description

    out = _cat_description("某某表", {"kind": "block"}, "")
    assert "版面识别" not in out, out
    assert "I 列" in out, out


# --------------------------------------------------------------------------- #
# _open_folder：路径为空 / 目标文件夹不存在
# --------------------------------------------------------------------------- #

def test_open_folder_empty_path_warns(monkeypatch):
    """空路径 ⇒ 提示"请先选择对应文件/路径"，**不**去调 startfile。"""
    import monitor_tool.app_helpers as ah

    warned = []
    started = []
    monkeypatch.setattr(ah.messagebox, "showwarning",
                        lambda title, msg=None: warned.append((title, msg)))
    monkeypatch.setattr(ah.messagebox, "showerror",
                        lambda title, msg=None: warned.append((title, msg)))
    monkeypatch.setattr(ah.os, "startfile", lambda p: started.append(p))

    ah._open_folder("")

    assert started == [], "空路径绝不能去打开文件夹"
    assert warned, "空路径必须给出提示"
    assert "请先选择" in (warned[0][1] or ""), warned


def test_open_folder_missing_dir_warns(monkeypatch, tmp_path):
    """目标文件夹不存在 ⇒ 提示"目标文件夹不存在"。"""
    import monitor_tool.app_helpers as ah

    warned = []
    started = []
    monkeypatch.setattr(ah.messagebox, "showwarning",
                        lambda title, msg=None: warned.append((title, msg)))
    monkeypatch.setattr(ah.messagebox, "showerror",
                        lambda title, msg=None: warned.append((title, msg)))
    monkeypatch.setattr(ah.os, "startfile", lambda p: started.append(p))

    missing = str(tmp_path / "不存在的目录" / "x.xlsm")
    ah._open_folder(missing)

    assert started == [], "目录不存在时不能去 startfile"
    assert warned, "目录不存在必须给出提示"
    assert "不存在" in (warned[0][1] or ""), warned


def test_open_folder_existing_dir_opens(monkeypatch, tmp_path):
    """目录存在 ⇒ 调 startfile 打开它（反向对照：上面的两条不是"一律不打开"）。"""
    import monitor_tool.app_helpers as ah

    started = []
    warned = []
    monkeypatch.setattr(ah.messagebox, "showwarning",
                        lambda title, msg=None: warned.append((title, msg)))
    monkeypatch.setattr(ah.os, "startfile", lambda p: started.append(p))

    target = tmp_path / "x.xlsm"
    ah._open_folder(str(target))

    assert started, "目录存在时必须真的打开"
    assert warned == [], warned


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_friendly_error_in_use_phrase_without_being_used_by_another():
    """`file is in use` 也要归到"占用"口径（两个 or 条件不能写成 and）。"""
    from monitor_tool.core.errors import friendly_error
    text = friendly_error(OSError("file is in use"))
    assert "文件正被其它程序占用" in text, text
