# -*- coding: utf-8 -*-
"""模板预检（``core/template_precheck.py``）的行为判据。

为什么要有这个套件
------------------
预检的价值全在「**该拦的拦住、不该拦的别拦**」两件事上。本套件刻意把两类反例都钉住：

* **正例**：真模板读得出 9 张表的报警阈值、阈值一致时不报、宏部件在时不报；
* **反例**：汇总列（含 `"累计报警"` 字样但没有比较数字）**不许**被当成判定格、
  频率族（Hz）**不许**做数值对账、缺表**必须**是 error。
  （**宏丢失不在这里测**：它由 `run_core` 的 K12 硬闸负责并绑定 `MACRO_LOST_HINT` 文案；
  预检再判一次会造出第二份文案，反而让 `test_macro_lost` 的断言失效 —— 2026-12-01 实测踩到。）

⚠ 最后一条尤其重要：预检如果只会"报一堆 warn"，它就退化成噪音；
如果 error 判据恒假（比如读不到时静默返回空列表），它就成了"永远绿"的装饰品。

⚠ 真模板（`data/templates/模板.xlsm`）**不入库**：CI 上读不到时**显式 skip 并说明**，
不当成通过；结构形态的判据改用本文件自造的假工作簿，两条腿分开走。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.core import template_precheck as tp  # noqa: E402

_REAL_TEMPLATE = _ROOT / "data" / "templates" / "模板.xlsm"


def _wb_with(*sheets: dict[str, str]):
    """造一个只有公式文本的工作簿：`sheets = ({"A1": "=IF(...)"} , ...)` 每项一张表。"""
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for idx, cells in enumerate(sheets, start=1):
        ws = wb.create_sheet(title=f"表{idx}")
        for addr, value in cells.items():
            ws[addr] = value
    return wb


def test_cum_formula_reads_low_and_high():
    """累计判定格：两个数字且下界<0<上界 ⇒ 认；返回的是**原样字面量**（不归一 ε）。"""
    wb = _wb_with({"B2": '=IF(AND(A2>=-20.00001,A2<=20.00001),"正常","累计报警")'})
    table = tp.read_alarm_thresholds(wb)
    assert "表1" in table
    cum = table["表1"]["cum"]
    assert cum["low"] == pytest.approx(-20.00001)
    assert cum["high"] == pytest.approx(20.00001)
    assert cum["conflict"] is False


def test_summary_cell_with_keyword_but_no_numbers_is_not_a_judge():
    """汇总列（`"累计,速率报警"` 文案）含关键词但**没有比较数字** ⇒ 不许当成判定格。

    ⚠ 这是真模板里的实际形态（垂直位移的 NF 列）：若只按关键词判，会读出一堆假阈值。
    """
    wb = _wb_with({"C2": '=IF(AND(A2="正常",B2="正常"),"","第2行:累计,速率报警")'})
    table = tp.read_alarm_thresholds(wb)
    assert table == {}


def test_two_shapes_in_one_sheet_flags_conflict():
    """同表同类出现两种阈值 ⇒ 取众数并标记 conflict（不许静默取第一行）。"""
    wb = _wb_with({
        "A1": '=IF(AND(X1>=-20,X1<=20),"正常","累计报警")',
        "A2": '=IF(AND(X2>=-20,X2<=20),"正常","累计报警")',
        "A3": '=IF(AND(X3>=-25,X3<=25),"正常","累计报警")',
    })
    table = tp.read_alarm_thresholds(wb)
    assert table["表1"]["cum"]["high"] == pytest.approx(20)
    assert table["表1"]["cum"]["conflict"] is True


def test_zero_low_boundary_is_not_a_judge_cell():
    """下界**恰好 0**：`low < 0` 为假 ⇒ 不认（0 不是负数 ⇒ 不是"下界<0<上界"形态）。

    🔴 等号侧边界：变异 `Lt→LtE`（`low <= 0`）会把这一格认成判定格，
    读出一个 low=0 的假阈值 —— 现有用例的下界全是 -20/-25/-35 这类负数，抓不到它。
    """
    wb = _wb_with({"B2": '=IF(AND(A2>=0,A2<=20),"正常","累计报警")'})
    assert tp.read_alarm_thresholds(wb) == {}


def test_zero_high_boundary_is_not_a_judge_cell():
    """上界**恰好 0**：`0 < high` 为假 ⇒ 不认（对称的另一侧边界，同样只此一格）。"""
    wb = _wb_with({"B2": '=IF(AND(A2>=-20,A2<=0),"正常","累计报警")'})
    assert tp.read_alarm_thresholds(wb) == {}


def test_hz_sheet_is_not_compared_numerically():
    """频率族的限差是 Hz，模板阈值是物理量 ⇒ 只能报「无法自动对账」，不做数值比较。"""
    wb = _wb_with({"A1": '=IF(AND(X1>=-8416,X1<=8416),"正常","累计报警")'})
    # 表名撞上 SHEET_LIMIT_UNIT 的 Hz 族
    wb["表1"].title = "支撑轴力"
    findings = tp.check_alarm_vs_limits(wb, {"支撑轴力": 5.0})
    codes = [f.code for f in findings]
    assert "ALERT_UNIT_UNCOMPARABLE" in codes
    assert "ALERT_MISMATCH" not in codes


def test_mismatch_and_match():
    """阈值不一致 ⇒ ALERT_MISMATCH；一致（含 ε 形态差）⇒ 不报。"""
    wb = _wb_with({"A1": '=IF(AND(X1>=-20.00001,X1<=20.00001),"正常","累计报警")'})
    wb["表1"].title = "墙顶水平位移"
    assert not [f for f in tp.check_alarm_vs_limits(wb, {"墙顶水平位移": 20.0})
                if f.code == "ALERT_MISMATCH"]
    bad = tp.check_alarm_vs_limits(wb, {"墙顶水平位移": 40.0})
    assert [f for f in bad if f.code == "ALERT_MISMATCH"]


def test_missing_limit_for_sheet_is_reported():
    """模板有报警线但工具没配限差 ⇒ 必须点名（否则数据漂走且不夹取）。"""
    wb = _wb_with({"A1": '=IF(AND(X1>=-35,X1<=35),"正常","累计报警")'})
    wb["表1"].title = "墙身测斜"
    codes = [f.code for f in tp.check_alarm_vs_limits(wb, {})]
    assert "ALERT_NO_LIMIT" in codes


def test_missing_sheet_is_error(tmp_path):
    """配置里写了、模板里没有 ⇒ MISSING_SHEET/error；这个错误必须让 report.ok() 为 False。"""
    from openpyxl import Workbook

    path = tmp_path / "plain.xlsx"
    wb = Workbook()
    wb.active.title = "垂直位移"
    wb.save(path)
    report = tp.check_template(str(path), expected_sheets=["垂直位移", "不存在的表"])
    subjects = [f.subject for f in report.errors if f.code == "MISSING_SHEET"]
    assert subjects == ["不存在的表"]
    assert report.ok() is False


def test_unreadable_template_warns_but_does_not_block(tmp_path):
    """打不开的文件 ⇒ TEMPLATE_UNREADABLE/**warn** + 记 skipped，**不中止**。

    ⚠ 这条判据的方向是刻意选的：预检只增强、不抢"能不能跑"的判定权。把它做成 error 会打红
    一批**用假夹具**的既有用例（首次接线实测 12 个），而那属于判据位置错误，不是产品缺陷。
    但同时必须**回报**（不许静默返回空清单冒充"检查过"）。
    """
    path = tmp_path / "broken.xlsm"
    path.write_bytes(b"not a zip")
    report = tp.check_template(str(path))
    assert [f for f in report.warnings if f.code == "TEMPLATE_UNREADABLE"]
    assert report.errors == []
    assert report.ok() is True
    assert any("工作簿打不开" in s for s in report.skipped)


def test_format_report_distinguishes_checked_and_skipped():
    """报告必须让读者分清「查了什么 / 没查什么」—— 否则"未检查"会被读成"没问题"。"""
    report = tp.Report()
    report.checked.append("工作表清单")
    report.skipped.append("报警阈值对账（未提供限差计划）")
    text = tp.format_report(report)
    assert "已检查" in text
    assert "未检查" in text
    assert "模板预检未发现问题" in text


@pytest.mark.skipif(not _REAL_TEMPLATE.exists(),
                    reason="真模板不入库（data/ 在 CI 上不存在）⇒ 结构形态由假工作簿覆盖")
def test_real_template_nine_sheets_and_epsilon_kept():
    """真模板：9 张表都读得出阈值；速率阈值保留 ε 字面量（不归一）。"""
    from openpyxl import load_workbook

    wb = load_workbook(str(_REAL_TEMPLATE), keep_vba=True)
    try:
        table = tp.read_alarm_thresholds(wb)
    finally:
        wb.close()
    assert len(table) == 9, sorted(table)
    rate = table["地表垂直位移"]["rate"]
    assert rate["high"] == pytest.approx(3.00001)
    # 累计判定在 P 列；汇总列（NF，含「累计,速率报警」文案但没有比较数字）**不许**被误认进来
    cum = table["地表垂直位移"]["cum"]
    assert cum["high"] == pytest.approx(40)
    assert all(c.startswith("P") for c in cum["cells"]), cum["cells"][:5]


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-q"]))


# --------------------------------------------------------------------------- #
# TM-27（§492）：把「半参数化形态」接进预检 —— 这条判据测的是**预检真的会报**
# --------------------------------------------------------------------------- #
# 为什么单列：`core/param_shape.py` 从 §481 到 §491 一直只是"审计判据"（只在主套件里跑），
# 而 TM-27 的口径是「**在用**模板不得含 ≥2 偏移项」——必须对用户手上那份真的跑一遍。
# 合成工作簿不依赖 `data/`，本地与 CI 都真跑。

_HALF_A1A2 = "=LET(_xlpm.n,RAND()*0.8-0.5,_xlpm.n)"          # 幅值 + 下界写死
_HALF_A3 = "=LET(_xlpm.flag,ABS(_xlpm.new)>9.6,_xlpm.flag)"   # 阈值写死在**绑定值**里
_HALF_LIM = "=LET(_xlpm.step,CEILING((ABS(_xlpm.new)-9.6)/0.5,1),_xlpm.step)"   # 步长写死


def test_half_parameterized_is_reported_by_precheck():
    """四种形态各一条 ⇒ 预检必须点名，且都是 `warn`（不阻断运行）。"""
    wb = _wb_with({"A1": _HALF_A1A2}, {"A1": _HALF_A3}, {"A1": _HALF_LIM})
    findings, _scanned, truncated = tp.check_half_parameterized(wb)
    assert truncated is False
    assert len(findings) == 3, [f.subject for f in findings]
    assert all(f.code == "HALF_PARAMETERIZED" and f.level == "warn" for f in findings)
    detail = " ".join(f.detail for f in findings)
    for kw in ("噪声幅值", "噪声下界", "限差阈值", "修正步长"):
        assert kw in detail, "缺形态说明：%s" % kw
    assert all("!" in f.subject for f in findings), "subject 必须指到 表!格"


def test_half_parameterized_truncation_is_visible():
    """扫描被上限截断时必须**说出来**（truncated=True），不能当"查过没问题"。"""
    wb = _wb_with({"A1": _HALF_A1A2})
    _findings, scanned, truncated = tp.check_half_parameterized(wb, max_cells=0)
    assert truncated is True
    assert scanned == 1, "超限即返回，scanned 应停在 max_cells+1"


def test_half_parameterized_limit_equal_to_cell_count_is_not_truncated():
    """上限**恰好等于**格数时不算截断：`scanned > max_cells` 与 `>=` 的差别只在这一格（§496）。"""
    wb = _wb_with({"A1": _HALF_A1A2})
    cells = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for _cell in row)
    assert cells == 1, "构造前提：这张假工作簿只有 1 格（改了 _wb_with 就要重算）"
    findings, scanned, truncated = tp.check_half_parameterized(wb, max_cells=cells)
    assert truncated is False, "恰好扫满上限不是截断，否则用户会被告知「没扫完」"
    assert scanned == cells
    assert len(findings) == 1


@pytest.mark.skipif(not _REAL_TEMPLATE.is_file(), reason="真模板不入库（CI 由夹具注入提供）")
def test_real_template_has_no_half_parameterized():
    """真模板是**全参数化**的 ⇒ 一条都不许报（否则用户每次运行都会看到噪音）。"""
    report = tp.check_template(str(_REAL_TEMPLATE))
    half = [f for f in report.findings if f.code == "HALF_PARAMETERIZED"]
    assert half == [], "真模板不该有半参数化命中：%s" % [f.subject for f in half]
    assert "半参数化形态（TM-27）" in report.checked, "预检必须声明查过这一项"


# --------------------------------------------------------------------------- #
# §554 · QA-05 变异基线补登：容差等号边界 / enforce 接线 / CLI 参数解析
# --------------------------------------------------------------------------- #
def test_mismatch_boundary_exactly_at_tolerance_not_reported(monkeypatch):
    """差值**恰等于** _EPS_TOL ⇒ 不报 ALERT_MISMATCH（`>` 写成 `>=` 会在边界多报）。"""
    monkeypatch.setattr(tp, "_EPS_TOL", 0.5)
    wb = _wb_with({"A1": '=IF(AND(X1>=-20,X1<=20),"正常","累计报警")'})
    wb["表1"].title = "墙顶水平位移"
    exact = tp.check_alarm_vs_limits(wb, {"墙顶水平位移": 20.5})
    assert not [f for f in exact if f.code == "ALERT_MISMATCH"], exact
    over = tp.check_alarm_vs_limits(wb, {"墙顶水平位移": 20.51})
    assert [f for f in over if f.code == "ALERT_MISMATCH"], over


def test_enforce_logs_warnings_and_handles_none_log(monkeypatch):
    """warn 必须逐条交给 log；log=None 时照常返回（不得把 None 当函数调）。"""
    calls = []
    rep = tp.Report(findings=[tp.Finding("W_TEST", "warn", "表1", "详情", "动作")])
    monkeypatch.setattr(tp, "check_template", lambda path, limits=None: rep)
    tp.enforce("x.xlsm", None, log=lambda s: calls.append(s))
    assert calls and "模板预检告警" in calls[0] and "表1" in calls[0]
    assert tp.enforce("x.xlsm", None, log=None) is None


def test_enforce_raises_when_report_not_ok(monkeypatch):
    """error 级结论必须中止（RuntimeError）；warn 级不得误抛。"""
    rep = tp.Report(findings=[tp.Finding("E_TEST", "error", "表1", "详情", "动作")])
    monkeypatch.setattr(tp, "check_template", lambda path, limits=None: rep)
    try:
        tp.enforce("x.xlsm", None)
        raise AssertionError("error 级结论竟未抛 RuntimeError")
    except RuntimeError as exc:
        assert "模板预检未通过" in str(exc)


def test_parse_limit_args_valid_and_invalid():
    """`表名=数值` 正常解析；缺 `=` / 缺表名必须 ValueError；None/空安全。"""
    assert tp._parse_limit_args(["表1=10", "表2=3.5"]) == {"表1": 10.0, "表2": 3.5}
    assert tp._parse_limit_args(None) == {}
    assert tp._parse_limit_args([]) == {}
    for bad in (["表1"], ["=5"]):
        try:
            tp._parse_limit_args(bad)
            raise AssertionError("非法参数未抛 ValueError：%r" % (bad,))
        except ValueError:
            pass
