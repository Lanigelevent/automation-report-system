# -*- coding: utf-8 -*-
"""R0-5 · 「写前备份失败静默」复现判据（缺口在场）。

五条写前备份路径的失败语义（2026-12-11 审查 F1-5 核实）：

  | 路径 | 位置 | 失败时 | 进结果对象？ |
  | --- | --- | --- | --- |
  | 预运行备份 · 单趟 | ``run_single.py`` | 继续 | ✅ 有（§400 已修，**对照**） |
  | 预运行备份 · 逐轮 | ``run_rounds.py`` | 继续 | ❌ 只有 print |
  | 写前备份 · 收尾保存 | ``run_session.py`` | 继续保存 | ❌ 只有 print |
  | 写前备份 · 中间落盘 | ``run_rounds.py`` | 继续落盘 | ❌ 只有 print |

⇒ 本文件最初（缺口在场时）第 2/3/4 条断言「结果对象里没有备份失败告警」全绿；
   F1-5′（2026-12-11 步骤 8）落地后已反转为「必须写进 ``RunResult.backup_warnings``」。
   现在四条用例共同钉住：**单趟/逐轮/收尾/中间落盘**四条路径的备份失败都进摘要通道，
   且 ``print`` 通道保留（Web 实时日志仍要能看到）。

🔴 对照组必须保留：它证明这套判据能区分「已修」与「未修」，不是恒真断言。
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import time
from types import SimpleNamespace

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import test_run_core_fake as tcf  # noqa: E402  （复用已验证的 fake 夹具）
import monitor_tool.core.run_rounds as rr  # noqa: E402
import monitor_tool.core.run_session as rsn  # noqa: E402
import monitor_tool.core.run_single as rs  # noqa: E402
from monitor_tool.core.run_result import RunResult  # noqa: E402

_PRERUN_MSG = "预运行备份创建失败"
_PREWRITE_MSG = "写前自动备份失败"


def test_control_single_pass_prerun_failure_is_visible(tmp_path, monkeypatch):
    """**对照组**：单趟预运行备份失败已进用户可见通道（证明判据能区分修没修）。

    与 ``test_run_core_fake.py::test_single_pass_prerun_backup_failure_reaches_user_channel``
    同形；保留独立副本是为了让本文件自带「正/反两侧」——没有这条正对照，
    下面三条「不含」断言就是恒真的。
    """
    monkeypatch.setattr(rs, "_backup_template_prerun", lambda p: None)
    monkeypatch.setattr(rs, "_disk_log", lambda s, *a, **k: None)

    tpl, daily, _cfg, hooks = tcf._rich_setup(tmp_path)
    err, hooks, _out, res = tcf._run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    tcf._no_exception(err)
    assert res is not None, "场景返回了 RunResult（观察点存在）"
    assert any(_PRERUN_MSG in w for w in res.template_warnings), (
        "对照组：单趟预运行备份失败必须进用户可见通道；实际 warnings=%r"
        % (res.template_warnings,))


def test_rounds_prerun_failure_only_prints(tmp_path, monkeypatch):
    """缺口在场：逐轮预运行备份失败**只 print**，不进结果对象。"""
    monkeypatch.setattr(rr, "_backup_template_prerun", lambda p: None)

    # 逐轮分支用 test_case1 已验证的 FakeHooks 形态（RichHooks 的配置表会让
    # 本场景在第 1 轮后停住，见 test_case1 与 RichHooks 的注释）。
    tpl, daily = tcf._make_files(tmp_path)
    hooks = tcf.FakeHooks()
    # ⚠ 逐轮分支的判据是 export_pdf and dwb and rounds>=2（run_session._prepare_execution）
    # ⇒ 必须带日报表并勾 PDF，否则 rounds=2 也走单趟（日志有一行「走的是单趟模式」）。
    err, hooks, out, res = tcf._run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2,
        pdf_mode="com", recalc_mode="full", hooks=hooks)
    tcf._no_exception(err)
    assert len(hooks.macro_calls) == 2, "前置：必须走逐轮分支（rounds=2）"
    assert res is not None, "场景返回了 RunResult"
    assert _PRERUN_MSG in out, "print 通道保留（Web 实时日志仍要能看到）"
    assert any(_PRERUN_MSG in w for w in res.backup_warnings), (
        "F1-5′：逐轮预运行备份失败必须进 backup_warnings；实际=%r"
        % (getattr(res, "backup_warnings", None),))
    assert any(_PRERUN_MSG in ln for ln in res.summary_lines()), (
        "F1-5′：告警必须真的进摘要（写进结果对象 ≠ 用户看得见）；实际=%r"
        % (res.summary_lines(),))


def test_finish_save_prewrite_failure_only_prints(tmp_path, monkeypatch):
    """缺口在场：收尾保存的写前备份失败**只 print**，且保存照常执行。"""
    monkeypatch.setattr(rsn, "_backup_template_before_write", lambda p: None)

    tpl, daily, _cfg, hooks = tcf._rich_setup(tmp_path)
    err, hooks, out, res = tcf._run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    tcf._no_exception(err)
    assert hooks.saved["wb"] >= 1, "备份失败不得阻断主写：汇总表仍须保存"
    assert _PREWRITE_MSG in out, "print 通道保留（Web 实时日志仍要能看到）"
    assert res is not None, "场景返回了 RunResult"
    assert any(_PREWRITE_MSG in w for w in res.backup_warnings), (
        "F1-5′：收尾保存的写前备份失败必须进 backup_warnings；实际=%r"
        % (getattr(res, "backup_warnings", None),))
    assert any(_PREWRITE_MSG in ln for ln in res.summary_lines()), (
        "F1-5′：收尾保存的告警必须真的进摘要；实际=%r" % (res.summary_lines(),))


def test_intermediate_save_prewrite_failure_only_prints(tmp_path, monkeypatch):
    """缺口在场：中间落盘的写前备份失败**只 print**，且落盘照常执行。"""
    tpl, _daily = tcf._make_files(tmp_path)

    class _WB:
        def __init__(self) -> None:
            self.save_calls = 0

        def Save(self):  # noqa: N802 - 模拟 COM 签名
            self.save_calls += 1

    wb = _WB()
    ctx = SimpleNamespace(
        intermediate_save_off=False,
        result=RunResult(rounds_done=1),
        rounds_saved=0,
        last_save_at=time.time(),
        rounds=2,
        wb=wb,
        template_path=tpl,
        main_hwnd=0,
        pids=set(),
        progress_cb=None,
    )

    monkeypatch.setattr(rr, "should_intermediate_save", lambda *a, **k: True)
    monkeypatch.setattr(rr, "_backup_template_before_write", lambda p: None)
    monkeypatch.setattr(rr, "_safe_com_op", lambda fn, **k: fn())

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        done = rr._maybe_intermediate_save(ctx)
        done2 = rr._maybe_intermediate_save(ctx)   # 第二轮：同一条告警必须去重
    out = buf.getvalue()

    assert done is True and done2 is True, "备份失败不得阻断落盘：中间保存仍应成功"
    assert wb.save_calls == 2, "汇总表 Save 必须每轮真的被调用"
    assert _PREWRITE_MSG in out, "print 通道保留（Web 实时日志仍要能看到）"
    assert sum(1 for w in ctx.result.backup_warnings if _PREWRITE_MSG in w) == 1, (
        "F1-5′：中间落盘每轮都会走到 ⇒ 同一告警只进一次；实际=%r"
        % (ctx.result.backup_warnings,))
    assert any(_PREWRITE_MSG in ln for ln in ctx.result.summary_lines()), (
        "F1-5′：中间落盘告警必须真的进摘要；实际=%r" % (ctx.result.summary_lines(),))


if __name__ == "__main__":
    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))