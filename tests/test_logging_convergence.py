# -*- coding: utf-8 -*-
"""C-1 日志收敛路径覆盖：触发异常/降级分支的 app_logger 输出，守住增量覆盖率。

原 print 调用改为 app_logger 后，历史离线套件未触达的异常日志行会进入增量覆盖率
分母；本套件以最小假对象直接驱动这些「失败只留痕不中断」分支，验证日志真的可达。
"""
from __future__ import annotations

import logging
import os
import sys
from types import SimpleNamespace

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


def _boom(*_a, **_k):
    """测试用抛错替身。"""
    raise RuntimeError("boom")


def test_applog_emit_none_stream_and_write_error(monkeypatch, capsys):
    """applog handler：stdout=None 静默返回；write 抛错交 handleError 不反噬。"""
    from monitor_tool.utils import applog as A

    monkeypatch.setattr(logging, "raiseExceptions", False)
    monkeypatch.setattr(A.sys, "stdout", None)
    A.app_logger.info("dropped-when-none")
    capsys.readouterr()

    class _Bad:
        def write(self, _s):
            raise OSError("write boom")

    monkeypatch.setattr(A.sys, "stdout", _Bad())
    A.app_logger.info("write-fails")
    assert capsys.readouterr().out == ""


def test_rotate_failure_logged(monkeypatch, capsys):
    """_rotate_if_needed 异常分支必须留痕且不外抛。"""
    from monitor_tool.utils import log as lm

    monkeypatch.setattr(lm.os.path, "getsize", lambda _p: lm.MAX_LOG_BYTES + 1)
    monkeypatch.setattr(lm.os.path, "exists", lambda _p: False)
    monkeypatch.setattr(lm.os, "replace", _boom)
    lm._rotate_if_needed("dummy.log")
    assert "运行日志轮转失败" in capsys.readouterr().out


def test_point_scan_level_params_warns_on_read_failure(monkeypatch, capsys):
    """sheet_level_params 读参数异常：stderr 留痕，默认列留空。"""
    from monitor_tool.core import point_scan
    from monitor_tool.core import random_inject as ri

    monkeypatch.setattr(ri, "_read_random_values", _boom)
    assert point_scan.sheet_level_params(object()) == {}
    assert "读不到表级随机参数" in capsys.readouterr().err


def test_template_precheck_main_logs_report(monkeypatch, capsys):
    """template_precheck.main 通过 app_logger 输出报告并返回判定码。"""
    from monitor_tool.core import template_precheck as tp

    report = SimpleNamespace(ok=lambda: True)
    monkeypatch.setattr(tp, "check_template", lambda *a, **k: report)
    monkeypatch.setattr(tp, "format_report", lambda _r: "PRECHECK-REPORT-X")
    assert tp.main(["x.xlsm"]) == 0
    assert "PRECHECK-REPORT-X" in capsys.readouterr().out


def test_settings_non_dict_logs_and_defaults(monkeypatch, tmp_path, capsys):
    """settings.json 是 list 等非 dict：留痕并非崩溃。"""
    from monitor_tool.core import settings as st

    p = tmp_path / "settings.json"
    p.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(st, "SETTINGS_PATH", str(p))
    assert isinstance(st.load_settings(), dict)
    assert "偏好文件格式异常" in capsys.readouterr().out


def test_config_io_read_and_save_warn_paths(monkeypatch, tmp_path, capsys):
    """read/save_full_config 的识别警告与插入空行失败日志。"""
    import openpyxl

    from monitor_tool.core import config_io as ci

    monkeypatch.setattr(ci, "score_sheets", lambda _wb: {})
    monkeypatch.setattr(ci, "detect_config_sheet", lambda _wb, scores=None: "配置表")
    monkeypatch.setattr(ci, "recognition_warnings", lambda _wb, scores=None: ["warn-x"])

    class _WS:
        max_row = 5

        def iter_rows(self, values_only=True):
            return iter([])

        def cell(self, row=None, column=None, value=None):
            return SimpleNamespace(value=value, data_type="n")

        def insert_rows(self, *_a, **_k):
            raise RuntimeError("insert fail")

    class _WB:
        def __getitem__(self, _name):
            return _WS()

    all_kv, sw, err = ci.read_full_config(wb=_WB())
    assert err is None and all_kv == {} and sw == {}

    monkeypatch.setattr(openpyxl, "load_workbook", lambda _p: _WB())
    monkeypatch.setattr(ci, "file_is_locked", lambda _p: False)
    monkeypatch.setattr(ci, "_sync_config", lambda *_a, **_k: (0, 0))
    monkeypatch.setattr(ci, "_plan_switch_writes", lambda *_a, **_k: ([], ["新表"], 1))
    monkeypatch.setattr(ci, "_save_xlsm_preserve_macro", lambda *_a, **_k: None)
    ci.save_full_config(str(tmp_path / "x.xlsm"), {}, {}, {})
    out = capsys.readouterr().out
    assert "warn-x" in out and "插入空行失败" in out and "已放弃追加" in out


def test_sheet_sync_failure_logs(monkeypatch, capsys):
    """_ComSheet/_OpxSheet 写失败与开关追加失败/插入失败留痕。"""
    from monitor_tool.core import sheet_sync as ss

    class _BadCellsWS:
        max_row = 5

        def Cells(self, *_a, **_k):
            raise RuntimeError("cells fail")

    ss._ComSheet(_BadCellsWS()).set(1, 2, "v")

    class _BadOpxWS:
        max_row = 5

        def cell(self, **_k):
            raise RuntimeError("opx fail")

    ss._OpxSheet(_BadOpxWS()).set(1, 2, "v")

    class _Cell:
        def __init__(self):
            self.NumberFormat = None
            self.Value2 = None

    class _WS:
        max_row = 10

        def Cells(self, r, c):
            return _Cell()

        def Rows(self, *_a):
            return SimpleNamespace(Insert=_boom)

    monkeypatch.setattr(ss, "_last_row", lambda _ws: 10)
    monkeypatch.setattr(ss.time, "sleep", lambda *_a: None)

    # 写入已有开关失败
    monkeypatch.setattr(ss, "_plan_switch_writes", lambda *_a, **_k: ([(2, True)], [], 0))
    assert ss._write_sheet_switches(_BadCellsWS(), {"a": True}) == []
    # 插入失败 3 次后放弃追加
    monkeypatch.setattr(ss, "_plan_switch_writes", lambda *_a, **_k: ([], ["新表"], 5))
    assert ss._write_sheet_switches(_WS(), {"新表": True}) == []
    # 无开关区且写区块/写开关均失败
    monkeypatch.setattr(ss, "_plan_switch_writes", lambda *_a, **_k: ([], ["新表"], 0))
    assert ss._write_sheet_switches(_BadCellsWS(), {"新表": True}) == []
    out = capsys.readouterr().out
    for needle in ("写入单元格", "写入开关失败", "插入空行失败", "已放弃追加", "新建工作表开关区块失败", "追加工作表开关失败"):
        assert needle in out, needle


def test_run_shift_calc_and_prefill_failure_logs(monkeypatch, capsys):
    """run_shift：开关读取/切 MANUAL/恢复/重算失败均留痕且不上抛。"""
    from monitor_tool.core import run_shift as rs

    monkeypatch.setattr(rs, "_macro_gate_allows_shift", lambda _cfg: (True, ""))
    monkeypatch.setattr(rs, "_disabled_sheets_for_shift", _boom)
    assert rs._prefill_na_before_macro(SimpleNamespace(cfg_sheet=object())) is False

    monkeypatch.setattr(rs.com_guard, "guard_com_get", lambda *_a, **_k: -4105)
    monkeypatch.setattr(rs, "_safe_com_setattr", _boom)
    ctx = SimpleNamespace(app=object(), _calc_touched=False, _calc_orig=None,
                          main_hwnd=None, pids=set())
    assert rs._set_calc_manual(ctx) is False

    ctx2 = SimpleNamespace(app=object(), _calc_touched=True, _calc_orig=-4105,
                           main_hwnd=None, pids=set())
    rs._restore_calc_mode(ctx2)

    monkeypatch.setattr(rs, "_safe_com_op", _boom)
    monkeypatch.setattr(rs, "_restore_calc_mode", _boom)
    rs._exit_macro_calc_mode(ctx2)
    out = capsys.readouterr().out
    assert "读取工作表开关失败" in out and "设置手动计算失败" in out
    assert "恢复计算模式失败" in out and "宏后全簿重算失败" in out


def test_run_rounds_failure_logs(monkeypatch, capsys):
    """run_rounds：日报表刷新异常/PDF 无日报表/导出文件缺失/进度回调异常。"""
    from monitor_tool.core import run_rounds as rr

    tmr = SimpleNamespace(mark=lambda *_a: None)
    ctx = SimpleNamespace(
        dwb=SimpleNamespace(Activate=_boom), main_hwnd=None, pids=set(),
        hooks=SimpleNamespace(sleep=lambda *_a: None), sleep_scale=1.0,
        recalc_mode="auto", export_pdf=True, result=SimpleNamespace(
            pdf_skipped="", pdf_files=[], pdf_exported=0, backup_warnings=[],
            rounds_done=2),
    )
    rr._round_refresh_daily(ctx, 1, tmr)
    ctx_no_dwb = SimpleNamespace(export_pdf=True, dwb=None,
                                 result=SimpleNamespace(pdf_skipped=""))
    rr._round_export_pdf(ctx_no_dwb, 1, 2, "2026-12-26", set())

    ctx2 = SimpleNamespace(
        export_pdf=True, dwb=SimpleNamespace(Activate=lambda: None),
        pdf_path="out.pdf", daily_path="daily.xlsm", app=object(),
        main_hwnd=None, pids=set(),
        result=SimpleNamespace(pdf_skipped="", pdf_files=[], pdf_exported=0),
        _pdf_export=lambda *_a: None, export_pdf_ok=True,
    )
    monkeypatch.setattr(rr, "_round_pdf_name", lambda *_a: ("C:/nonexistent/out.pdf", True))
    rr._round_export_pdf(ctx2, 1, 2, "2026-12-26", set())

    ctx3 = SimpleNamespace(
        intermediate_save_off=False, result=SimpleNamespace(rounds_done=2, backup_warnings=[]),
        rounds_saved=0, last_save_at=1.0, template_path="", _silent_row=None,
        wb=SimpleNamespace(Save=lambda: None), main_hwnd=None, pids=set(), rounds=3,
        progress_cb=_boom,
    )
    monkeypatch.setattr(rr, "should_intermediate_save", lambda *_a: True)
    monkeypatch.setattr(rr, "_backup_template_before_write", lambda *_a: "bk")
    monkeypatch.setattr(rr, "_safe_com_op", lambda *_a, **_k: None)
    monkeypatch.setattr(rr, "_refresh_disk_baseline", lambda *_a: None)
    assert rr._maybe_intermediate_save(ctx3) is True
    out = capsys.readouterr().out
    assert "第 1 轮日报表刷新异常" in out
    assert "没有日报表工作簿" in out
    assert "导出调用已返回但文件不存在" in out
    assert "进度回调失败（落盘信息可能未显示" in out


def test_run_single_recalc_daily_failures_logged(monkeypatch, capsys):
    """_recalc_daily：CalculateFull/Calculate/RefreshAll 失败均留痕。"""
    from monitor_tool.core import run_single as rs

    app = SimpleNamespace(CalculateFull=lambda: None, Calculate=lambda: None)
    dwb = SimpleNamespace(RefreshAll=lambda: None)
    monkeypatch.setattr(rs, "_safe_com_op", _boom)
    assert rs._recalc_daily(app, dwb, "full") == []
    monkeypatch.setattr(rs.com_guard, "guard_com_get", lambda *_a, **_k: rs.XL_CALC_AUTOMATIC)
    assert rs._recalc_daily(app, dwb, "auto") == []
    out = capsys.readouterr().out
    assert "全簿重算失败" in out
    assert "外部链接刷新失败（RefreshAll）" in out
    assert "外部链接刷新失败（auto 模式仅此一步）" in out


def test_run_core_failure_logs(monkeypatch, tmp_path, capsys):
    """run_core：AutomationSecurity/RANDOM_SEED/开簿探测失败/随机参数归一留痕。"""
    from monitor_tool.core import random_inject as ri
    from monitor_tool.core import run_core as rc

    class _App:
        @property
        def AutomationSecurity(self):
            return 1

        @AutomationSecurity.setter
        def AutomationSecurity(self, _v):
            raise RuntimeError("security fail")

    assert rc._set_automation_security(_App(), 3) == 1

    assert rc._apply_random_seed(SimpleNamespace(random_seed="bad")) is False

    class _BadWS:
        Name = "表1"
        UsedRange = SimpleNamespace(Replace=_boom)

    monkeypatch.setattr(rc, "_find_seeded_expr", lambda _p: "OLD")
    rc._apply_random_seed(SimpleNamespace(
        random_seed=0, template_path="x", wb=SimpleNamespace(Worksheets=[_BadWS()])))
    rc._apply_random_seed(SimpleNamespace(
        random_seed=7, template_path="x", wb=SimpleNamespace(Worksheets=[_BadWS()])))

    tpl = tmp_path / "tpl.xlsm"
    tpl.write_bytes(b"x")
    monkeypatch.setattr(rc, "_find_open_workbook", _boom)
    monkeypatch.setattr(rc, "_autofill_modules", lambda *_a: {})
    rc._autofill_modules_run(SimpleNamespace(
        template_path=str(tpl), daily_path=None, app=None,
        result=SimpleNamespace(template_warnings=[])))

    ctx = SimpleNamespace(random_values={"表": {"NoiseMin": 1}},
                          random_notes=["归一说明"], template_path=str(tpl),
                          sheet_values=None, wb=object())
    monkeypatch.setattr(ri, "_plan_random_writes_from_disk", lambda *_a: {"plan": 1})
    monkeypatch.setattr(ri, "mismatched_cells", lambda *_a: [])
    monkeypatch.setattr(ri, "write_in_session", lambda *_a: (1, 1))
    rc._inject_random_values(ctx)
    out = capsys.readouterr().out
    for needle in ("AutomationSecurity=3", "RANDOM_SEED 不是整数", "还原真随机",
                   "确定性随机：表 表1 改写失败", "随机参数已按规则归一"):
        assert needle in out, needle


def test_wps_pdf_cleanup_failure_logs(monkeypatch, tmp_path, capsys):
    """wps_pdf：旧 PDF 删除成功/失败与特征自检失败分支留痕。"""
    from monitor_tool.wps import wps_pdf as wp

    p = tmp_path / "old.pdf"
    p.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(wp, "check_pdf_upgrade_warning", _boom)
    monkeypatch.setattr(wp, "_bring_to_front", _boom)
    with pytest.raises(RuntimeError, match="boom"):
        wp.export_pdf_via_wps_ui(None, None, set(), str(p), None)
    out = capsys.readouterr().out
    assert "WPS PDF 特征自检" in out and "已删除旧 PDF" in out

    p.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(wp, "check_pdf_upgrade_warning", lambda: None)
    monkeypatch.setattr(wp.os, "remove", _boom)
    with pytest.raises(RuntimeError, match="boom"):
        wp.export_pdf_via_wps_ui(None, None, set(), str(p), None)
    assert "删除旧 PDF 失败" in capsys.readouterr().out

    p.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(wp, "_safe_com_op", _boom)
    wb = SimpleNamespace(Activate=lambda: None, ExportAsFixedFormat=lambda *_a: None)
    with pytest.raises(RuntimeError, match="COM 导出 PDF 失败"):
        wp.export_pdf_via_com(None, None, set(), str(p), wb)
    assert "删除旧 PDF 失败" in capsys.readouterr().out


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
