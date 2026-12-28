"""备份恢复对话框的**早退分支**守卫（【覆盖率缺口】2026-10-13）。

`show_restore_picker` / `undo_last_append` 的主体是 Tk 窗口，单测跑不起；
但它们开头各有两条"前置不满足"的分支，是**唯一能在用户真机上触发**的路径：

  · 没选模板 / 模板已被挪走 → 报错"请先选择有效的模板文件"；
  · 模板有效但 backups/ 为空 → 提示"无备份" / "无可撤销"。

这两条此前零覆盖，而它们恰是用户最常撞上的（e.g. 刚装好还没运行过一次）。
这里的验法：把 tk/messagebox 全部打桩，只驱动控制流，不建真窗口。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT / "src",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


@pytest.fixture
def ui(monkeypatch):
    """导入 backup_dialog 并替换掉 tk 三件套与 messagebox。"""
    import tkinter as tk

    from monitor_tool.ui import backup_dialog as m

    calls = {"error": [], "info": [], "ask": [], "restore": []}

    class _Msg:
        @staticmethod
        def showerror(t, m_, **kw):
            calls["error"].append((t, m_))
            return False

        @staticmethod
        def showinfo(t, m_, **kw):
            calls["info"].append((t, m_))
            return False

        @staticmethod
        def askyesno(t, m_, **kw):
            calls["ask"].append((t, m_))
            return False

    monkeypatch.setattr(m, "messagebox", _Msg)
    monkeypatch.setattr(m, "tk", tk)
    # Toplevel/Listbox/ttk 一律打桩（绝不建真窗口）
    monkeypatch.setattr(m.tk, "Toplevel", lambda *a, **k: _raise_no_display())
    return m, calls


def _raise_no_display():
    raise AssertionError("不应走到创建窗口这一步（前置分支未被满足）")


def test_picker_requires_valid_template(ui, tmp_path):
    """没选模板 → 报错并**不得**尝试列备份/建窗口。"""
    m, calls = ui
    m.show_restore_picker(None, lambda: str(tmp_path / "不存在.xlsm"), lambda *a, **k: None)
    assert calls["error"], f"未给出错误提示：{calls}"
    t, msg = calls["error"][0]
    assert "模板" in msg, f"应提示先选模板：{msg}"


def test_picker_requires_non_empty_path(ui):
    """路径为空串也要报错，不能当成有效路径继续。"""
    m, calls = ui
    m.show_restore_picker(None, lambda: "   ", lambda *a, **k: None)
    assert calls["error"], f"空白路径未报错：{calls}"


def test_picker_reports_when_no_backups(ui, tmp_path, monkeypatch):
    """模板有效但 backups/ 为空 → 提示"无备份"，且不得建窗口。"""
    m, calls = ui
    tpl = tmp_path / "模板.xlsm"
    tpl.write_bytes(b"x")
    monkeypatch.setattr(m, "list_backups", lambda p: [])
    m.show_restore_picker(None, lambda: str(tpl), lambda *a, **k: None)
    assert calls["info"], f"未提示无备份：{calls}"
    t, msg = calls["info"][0]
    assert "无备份" in t or "备份" in msg, f"提示未说明是备份为空：{t} / {msg}"


def test_undo_requires_valid_template(ui, tmp_path):
    """撤销同样要求有效模板。"""
    m, calls = ui
    m.undo_last_append(None, lambda: str(tmp_path / "不存在.xlsm"), lambda *a, **k: None)
    assert calls["error"], f"未给出错误提示：{calls}"


def test_undo_reports_when_no_auto_backup(ui, tmp_path, monkeypatch):
    """模板有效但没有任何自动备份 → 提示"无可撤销"，且不得问确认。"""
    m, calls = ui
    tpl = tmp_path / "模板.xlsm"
    tpl.write_bytes(b"x")
    monkeypatch.setattr(m, "_latest_auto_backup", lambda p: None)
    m.undo_last_append(None, lambda: str(tpl), lambda *a, **k: None)
    assert calls["info"], f"未提示无可撤销：{calls}"
    assert not calls["ask"], f"无备份时不应弹确认框：{calls['ask']}"
    assert not calls["restore"], f"无备份时不得调用恢复：{calls['restore']}"


def test_picker_does_not_restore_when_prereq_fails(ui, tmp_path):
    """前置不满足时绝不得触发恢复动作（否则会拿空路径去覆盖用户模板）。"""
    m, calls = ui
    restore = []
    m.show_restore_picker(None, lambda: str(tmp_path / "不存在.xlsm"),
                          lambda *a, **k: restore.append(k))
    assert not restore, f"前置不满足却调用了恢复：{restore}"


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
