# -*- coding: utf-8 -*-
"""WP-07 拆分前置的覆盖判据（A-37 · WP-07，2026-12-28）。

为什么单独一套件（而不是塞进 test_run_core_fake.py）：
  变异基线按目标测试文件的 sha256 钉新鲜度 —— 改 test_run_core_fake.py 会连锁作废
  run_rounds / run_shift 等**本轮源码未动**的模块基线（重跑一次 run_shift 变异≈5 分钟）。
  新文件只被显式登记为 run_core 的判别面（见 _verify_mutation_baseline.py 的
  EXPECTED_TESTS），用于把 run_core 变异分拉到拍板要求的 ≥0.90。

覆盖范围（拆 _run_single / _prepare_execution 前先把未覆盖行补上，满足增量覆盖 ≥90%）：
  · _run_single 的 31 行未覆盖分支（各阶段异常兜底 / T1 恢复 / P1 抑制门 /
    进度回调失败 / 日报刷新超时与降级 / PDF 追加日期与文件缺失）；
  · _prepare_execution 的 10 行未覆盖分支（配置定位失败 / 体检与护栏异常 /
    GEN_PERIODS 非法回落 / 静默模式启用失败）。
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402
from _win32_stub import install_inert_win32, restore_inert_win32  # noqa: E402
from test_run_core_fake import (  # noqa: E402
    _no_exception,
    _rich_setup,
    _run_quiet,
)


@pytest.fixture(scope="module", autouse=True)
def _inert_win32():
    """密封性：本套件的 fake 运行绝不允许触碰真实 Win32 窗口（同 test_run_core_fake）。"""
    saved = install_inert_win32()
    yield
    restore_inert_win32(saved)


# ==================== WP-07 覆盖前置：_run_single 兜底分支 ====================
# 【A-37 · WP-07（2026-12-28）】拆分 _run_single 之前先把其 31 行未覆盖分支补上判据
# （增量覆盖率门禁 ≥90%：拆分=整段行变"新增行"，未覆盖行会拖红）。
# 全部走可注入 seam（monkeypatch run_single 命名空间里的名字 / 传 progress_cb），
# 不触碰真实 COM。


def test_single_optional_phases_raise_are_contained(tmp_path, monkeypatch):
    """单趟链的容错分支：快照/天气激活/A层抽样/时程行/进度回调抛错时主流程继续。"""
    from monitor_tool.core import run_single as rs_mod

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    monkeypatch.setattr(rs_mod.sampling_apply, "T2_SAMPLING_ENABLED", True)

    def _boom(*a, **k):
        raise RuntimeError("注入阶段异常")

    for name in ("capture_t2_date_snapshot", "activate_weather_sheet",
                 "apply_t2_sampling", "apply_series_rows"):
        monkeypatch.setattr(rs_mod, name, _boom)

    calls = []

    def _bad_progress(done, total, msg):
        calls.append((done, total, msg))
        raise RuntimeError("进度回调注入失败")

    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1,
        progress_cb=_bad_progress, hooks=hooks)
    _no_exception(err)
    assert len(calls) == 2, "两处进度回调都被调用（异常各自被吞掉）"
    assert hooks.saved["wb"] >= 1, "各阶段异常不得阻断保存"


def test_single_t1_restore_and_p1_suppression_paths(tmp_path, monkeypatch):
    """T1 恢复阶段抛错（留痕不中断）+ P1 抑制门开/关（finally 复位）。"""
    from monitor_tool.core import run_single as rs_mod

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    marks = []
    monkeypatch.setattr(rs_mod, "_prefill_na_before_macro", lambda ctx: True)
    monkeypatch.setattr(rs_mod, "_enter_macro_calc_mode", lambda ctx: None)
    monkeypatch.setattr(rs_mod, "_exit_macro_calc_mode", lambda ctx: marks.append("exit"))

    def _bad_restore(plan, macro_ok):
        raise RuntimeError("恢复注入失败")

    monkeypatch.setattr(rs_mod, "_restore_shift_plan", _bad_restore)
    monkeypatch.setattr(rs_mod, "p1_enabled", lambda: True)
    monkeypatch.setattr(rs_mod, "set_macro_fixrate_suppression",
                        lambda app, flag, log=None: marks.append(("p1", flag)))
    monkeypatch.setattr(rs_mod, "apply_p1_formula_writes", lambda ctx, log=None: None)

    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert ("p1", True) in marks, "P1 抑制门应先开"
    assert ("p1", False) in marks, "P1 抑制门必须在 finally 复位"
    assert "exit" in marks, "恢复计算模式必须执行"
    assert hooks.saved["wb"] >= 1


def test_single_result_attr_failure_is_swallowed(tmp_path, monkeypatch):
    """t1_state 写入结果对象失败也要被吞掉（不阻断主流程）。"""
    import monitor_tool.core.run_core as rc_mod
    from monitor_tool.core.run_result import RunResult

    class _RejectT1State(RunResult):
        def __init__(self, *a, **k):
            object.__setattr__(self, "_armed", False)
            super().__init__(*a, **k)
            object.__setattr__(self, "_armed", True)

        def __setattr__(self, name, value):
            if name == "t1_state" and getattr(self, "_armed", False):
                raise RuntimeError("结果对象拒绝写 t1_state")
            super().__setattr__(name, value)

    monkeypatch.setattr(rc_mod, "RunResult", _RejectT1State)
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.saved["wb"] >= 1


def test_single_daily_refresh_timeout_propagates_and_error_contained(tmp_path, monkeypatch):
    """日报表联动刷新：ComCallTimeout 必须上抛（WPS 无响应立即中止）；普通异常只降级。"""
    from monitor_tool.core import run_single as rs_mod

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)

    def _timeout(app, dwb, mode):
        raise rs_mod.ComCallTimeout("刷新日报表", 1.0)

    monkeypatch.setattr(rs_mod, "_recalc_daily", _timeout)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    assert err is not None and isinstance(err, rs_mod.ComCallTimeout), \
        "ComCallTimeout 被吞掉了：%r" % (err,)

    (tmp_path / "b").mkdir()
    tpl2, daily2, _cfg2, hooks2 = _rich_setup(tmp_path / "b")

    def _boom(*a, **k):
        raise RuntimeError("刷新普通异常")

    monkeypatch.setattr(rs_mod, "_recalc_daily", lambda app, dwb, mode: None)
    monkeypatch.setattr(rs_mod, "_update_links_to_summary", _boom)
    err2, hooks2, _out2 = _run_quiet(
        template_path=tpl2, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily2, export_pdf=False, rounds=1, hooks=hooks2)
    _no_exception(err2)
    assert hooks2.saved["wb"] >= 1, "普通刷新异常不得阻断保存"


def test_single_pdf_append_date_and_missing_export_file(tmp_path, monkeypatch):
    """PDF 追加查询日期命名 + 导出调用返回但文件不在时的如实留痕。"""
    from monitor_tool.core import run_single as rs_mod

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    monkeypatch.setattr(rs_mod, "detect_weather_sheet", lambda wb: "_WeatherConfig")
    monkeypatch.setattr(rs_mod, "_get_query_date", lambda wb, name: "2026.12.28")
    # 导出器"成功"返回但不写盘 ⇒ 走「调用已返回但文件不存在」分支
    hooks.pdf_exporter = lambda mode: (lambda app, hwnd, pids, path, wb: True)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, pdf_append_date=True, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "按天气查询日期命名 PDF" in out, out
    assert "导出调用已返回但文件不存在" in out, out


# ==================== WP-07 覆盖前置：_prepare_execution 的容错/降级分支 ====================
# 【A-37 · WP-07（2026-12-28）】拆分 _prepare_execution 前补齐 10 行未覆盖分支。


def test_prepare_execution_config_locate_failure_is_actionable(tmp_path, monkeypatch):
    """配置表按指纹定位抛错 ⇒ 包装成带可行动文案的 RuntimeError（不吞）。"""
    import monitor_tool.core.run_session as rsn

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)

    def _boom(*a, **k):
        raise RuntimeError("打分注入失败")

    monkeypatch.setattr(rsn, "score_sheets", _boom)
    err, _hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError), err
    assert "未找到配置表" in str(err), str(err)


def test_prepare_execution_health_and_scale_failures_do_not_block(tmp_path, monkeypatch):
    """模板体检/规模护栏自身抛错 ⇒ 只告警留痕，绝不阻断主流程。"""
    import monitor_tool.core.run_session as rsn

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)

    def _boom(*a, **k):
        raise RuntimeError("护栏注入失败")

    monkeypatch.setattr(rsn, "check_phantom_columns", _boom)
    monkeypatch.setattr(rsn, "check_scale_budget", _boom)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.saved["wb"] >= 1, "体检/护栏异常不得阻断保存"


def test_prepare_execution_bad_gen_periods_and_silent_mode_failure_contained(tmp_path, monkeypatch):
    """GEN_PERIODS 非整数回落 1；启用静默模式抛错只降级不阻断。"""
    import monitor_tool.core.run_session as rsn

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)

    def _boom(*a, **k):
        raise RuntimeError("静默位注入失败")

    monkeypatch.setattr(rsn, "_ensure_silent_mode", _boom)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={"GEN_PERIODS": "abc"}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.saved["wb"] >= 1, "静默模式启用失败只降级，主流程必须继续"


# ==================== WP-07 变异分数 ≥0.90：补杀 run_core 存活变异体 ====================
# 【A-37 · WP-07（2026-12-28）】拍板要求 run_core 变异分数 ≥0.90（原 62/73=0.8493）。
# 以下用例各自对一条存活变异体给出可观测差异（日志文案 / 调用记录 / 属性有无）。


def test_run_core_logs_probed_macro_mismatch(tmp_path, monkeypatch):
    """请求宏与探测宏不一致时，日志必须说明「未找到…按内容探测改用」。"""
    import monitor_tool.core.run_core as rc_mod

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    monkeypatch.setattr(rc_mod, "resolve_run_macro_from_file",
                        lambda path, macro: "MF_PROBED_MACRO")
    monkeypatch.setattr(rc_mod, "is_runnable_macro", lambda path, macro: True)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_REQUESTED_MACRO",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "MF_REQUESTED_MACRO" in out and "按内容探测改用" in out, out
    assert any("MF_PROBED_MACRO" in c for c in hooks.macro_calls), hooks.macro_calls


def test_autofill_modules_run_skips_missing_template(tmp_path, monkeypatch):
    """模板路径不存在时模块自动补全直接返回（不得对不存在的路径做探测/补全）。"""
    import types

    import monitor_tool.core.run_core as rc_mod

    called = []
    monkeypatch.setattr(rc_mod, "_autofill_modules",
                        lambda *a, **k: called.append(a) or {})
    ctx = types.SimpleNamespace(template_path=str(tmp_path / "不存在.xlsm"),
                                daily_path=None, app=None, result=None)
    rc_mod._autofill_modules_run(ctx)
    assert called == [], "不存在的模板不得进入自动补全"


def test_macro_repatch_failure_logs_error_reason(tmp_path, monkeypatch):
    """自动重打失败时必须如实报告 error/upgrade 原因（不得静默成功或写成「未知原因」）。"""
    import monitor_tool.core.run_core as rc_mod
    import monitor_tool.core.template_patch as tp_mod

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    logs = []
    monkeypatch.setattr(rc_mod, "_disk_log", lambda m, *a, **k: logs.append(str(m)))
    monkeypatch.setattr(rc_mod, "check_macro_current", lambda path: "缺少补丁标记")
    monkeypatch.setattr(rc_mod, "_file_is_locked", lambda path: False)
    monkeypatch.setattr(tp_mod, "patch_template",
                        lambda path: {"after": {"ok": False}, "error": "顶层错误E"})
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    joined = "\n".join(logs)
    assert "未完全成功：顶层错误E" in joined, joined
    assert "已自动重打宏补丁" not in joined, joined


def test_macro_repatch_failure_without_top_error_uses_upgrade_error(tmp_path, monkeypatch):
    """顶层 error 为空时退到 upgrade.error（or→and 变异会丢掉它）。"""
    import monitor_tool.core.run_core as rc_mod
    import monitor_tool.core.template_patch as tp_mod

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    logs = []
    monkeypatch.setattr(rc_mod, "_disk_log", lambda m, *a, **k: logs.append(str(m)))
    monkeypatch.setattr(rc_mod, "check_macro_current", lambda path: "缺少补丁标记")
    monkeypatch.setattr(rc_mod, "_file_is_locked", lambda path: False)
    monkeypatch.setattr(tp_mod, "patch_template",
                        lambda path: {"after": {"ok": False}, "upgrade": {"error": "升级错误U"}})
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    joined = "\n".join(logs)
    assert "未完全成功：升级错误U" in joined, joined


def test_random_values_reach_ctx_and_injector(tmp_path, monkeypatch):
    """RunConfig.random_values 必须原样进 ctx.random_values（or→and 变异会把它洗成 {}）。"""
    import monitor_tool.core.config_validate as cv_mod
    import monitor_tool.core.run_core as rc_mod

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    seen = []
    monkeypatch.setattr(cv_mod, "random_params_problem", lambda values: [])
    monkeypatch.setattr(rc_mod, "_inject_random_values", lambda ctx: seen.append(ctx.random_values))
    rv = {"垂直位移": {"noise": [0.1, 0.2]}}
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1,
        random_values=rv, hooks=hooks)
    _no_exception(err)
    assert seen == [rv], seen


def test_cancel_event_unset_does_not_cancel(tmp_path):
    """传了 cancel_event 但未置位时不得误判为「已取消」（And→Or 变异会跳过宏）。"""
    import threading

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    ev = threading.Event()  # 未置位
    err, hooks, _out, res = _run_quiet_res_plus(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1,
        cancel_event=ev, hooks=hooks)
    _no_exception(err)
    assert hooks.macro_calls, "未置位的 cancel_event 不得跳过宏执行"
    assert (res.stop_reason or "") != "cancelled", res.stop_reason


def test_early_failure_does_not_set_run_result_attr(tmp_path, monkeypatch):
    """早失败（无产出）连 run_result 属性都不挂（And→Or 变异会挂一个 None 属性）。"""
    import monitor_tool.core.run_session as rsn

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    monkeypatch.setattr(rsn, "_file_is_locked", lambda p: True)
    err, _hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError), err
    assert not hasattr(err, "run_result"), "无产出的早失败不得挂 run_result（即便是 None）"


def _run_quiet_res_plus(**kw):
    """同 test_run_core_fake._run_quiet_res，额外从异常上优先取 run_result。"""
    import contextlib
    import io

    from monitor_tool.core.run_core import RunConfig, run_core

    buf = io.StringIO()
    hooks = kw.pop("hooks")
    try:
        with contextlib.redirect_stdout(buf):
            res = run_core(RunConfig(**kw), _hooks=hooks)
        return None, hooks, buf.getvalue(), res
    except Exception as e:  # noqa: BLE001
        return e, hooks, buf.getvalue(), getattr(e, "run_result", None)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))
