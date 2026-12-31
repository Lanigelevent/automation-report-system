# -*- coding: utf-8 -*-
"""R0-1 · 「独族表整列静默漏写」复现判据（缺口在场 ⇒ 现状全绿）。

缺陷形态（2026-12-11 审查 F1-1 推演，本文把它钉成可执行判据）：
    逐轮运行时，宏可能对**某一张表**整列漏写（弹窗被自动确认 / 宏内
    ``catch(e){continue}``）。现有两条对账防线都兜不住「独族表」：

      ① 日期级 ``verify_append_readback``：``_group_families`` 按**各表自身
         起始日期**归族，``behind`` 只在**族内**比较；``_judge_expected`` 用
         ``any(fam == expected for fam in family_max.values())`` ⇒ **任一族命中即过**。
         故「独族表（起始日期与别人都不同）整列未推进」既不进 ``behind``，
         也不会让 ``expected_match`` 变 False ⇒ ``ok`` 仍为 True。
      ② 值级 ``verify_values_readback``：按**各表自身**最大日期定位「新列/上一列」。
         整列没追加的表，其 ``distinct[-1]`` / ``distinct[-2]`` 都是**旧日期** ⇒
         比对的是两个历史列 ⇒ 零 finding、``judged=True``、``note=""``。

⇒ 本文件最初（缺口在场时）全绿；F1-1′（2026-12-11 步骤 12）落地后已反转为
   「必须判出未推进」（``not_advanced == ["支撑轴力"]``、``ok is False``）。
   值级回读仍按**各表自身**最大日期定位 ⇒ 对这一形态看不见（本文件保留该断言，
   说明值级不是这条缺陷的兜底，日期级的推进量维度才是）。

判别力自检（历史记录，步骤 3 已做）：
    缺口在场时把 ``rpt.behind == []`` 改成 ``== ["支撑轴力"]`` 必须 FAIL。
"""
from __future__ import annotations

import datetime
import os
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from monitor_tool.core.readback import (  # noqa: E402
    verify_append_readback,
    verify_values_readback,
)
from monitor_tool.core.readback_pre import capture_pre_last_dates  # noqa: E402


def _d(s: str) -> datetime.date:
    """把 ``YYYY-MM-DD`` 转成 date（夹具表头用真日期，与生产模板一致）。"""
    return datetime.date(*(int(x) for x in s.split("-")))


def _add_sheet(wb, name: str, cols: list[tuple[str, list[float]]]) -> None:
    """建一张表：第 1 行日期表头，其后每列两行数据值（避免触发 missing_rows）。"""
    ws = wb.create_sheet(name)
    for c, (date_s, values) in enumerate(cols, start=1):
        ws.cell(row=1, column=c, value=_d(date_s))
        for r, v in enumerate(values, start=2):
            ws.cell(row=r, column=c, value=v)


def _make_three_sheet_book(tmp_path) -> tuple[str, list[str]]:
    """造三表夹具：A/B 同起始日同族；C 独起始日自成一族。

    构造时三表都**尚未推进**；返回 (路径, 表名清单)，由用例先取基线再推进 A/B。
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name in ("地表垂直位移", "立柱垂直位移"):
        _add_sheet(wb, name, [
            ("2020-08-06", [1.1, 1.2]),
            ("2020-08-07", [2.1, 2.2]),
            ("2020-08-08", [3.1, 3.2]),
        ])
    # C：独族（起始 2021-12），本轮**整列未追加**
    _add_sheet(wb, "支撑轴力", [
        ("2021-12-17", [5.1, 5.2]),
        ("2021-12-18", [6.1, 6.2]),
        ("2021-12-19", [7.1, 7.2]),
    ])
    path = str(tmp_path / "single_sheet_silent_skip.xlsx")
    wb.save(path)
    return path, ["地表垂直位移", "立柱垂直位移", "支撑轴力"]


def _advance_AB(path: str) -> None:
    """模拟运行：只给 A/B 追加 2020-08-09（C 不动）。"""
    wb = openpyxl.load_workbook(path)
    for name in ("地表垂直位移", "立柱垂直位移"):
        ws = wb[name]
        ws.cell(row=1, column=4, value=_d("2020-08-09"))
        ws.cell(row=2, column=4, value=4.1)
        ws.cell(row=3, column=4, value=4.2)
    wb.save(path)


def test_not_advanced_boundary_equal_backward_forward(tmp_path):
    """推进量的三格边界：等于 / 倒退 ⇒ 判未推进；前进 ⇒ 不判。

    钉住 ``last_date <= pre`` 的 ``<=``：换成 ``<`` 会漏「等于」，换成 ``==``
    会漏「倒退」；换成 ``>=`` 会把「前进」也判红。三格各有一个表取到。
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    # 三表各属一族（起始日不同）⇒ behind 全空，信号只剩 not_advanced
    _add_sheet(wb, "地表垂直位移", [("2020-08-01", [1.0]), ("2020-08-02", [2.0])])
    _add_sheet(wb, "立柱垂直位移", [("2020-08-01", [1.0]), ("2020-08-02", [2.0])])
    _add_sheet(wb, "支撑轴力", [("2020-09-01", [1.0]), ("2020-09-02", [2.0]),
                                ("2020-09-03", [3.0]), ("2020-09-04", [4.0])])
    path = str(tmp_path / "not_advanced_boundary.xlsx")
    wb.save(path)

    pre = {
        "地表垂直位移": "2020-08-02",   # 落盘后 == 基线 ⇒ 等于 ⇒ 必须判
        "立柱垂直位移": "2020-08-03",   # 落盘后 < 基线 ⇒ 倒退 ⇒ 必须判
        "支撑轴力": "2020-09-03",       # 落盘后 > 基线 ⇒ 前进 ⇒ 不得判
    }
    rpt = verify_append_readback(
        path, sheet_names=list(pre), expected_last_date="2020-09-04",
        pre_last_dates=pre)
    assert rpt.error is None, rpt.error
    assert rpt.behind == [], "三表各属一族 ⇒ behind 不参与本判据；实际=%r" % (rpt.behind,)
    assert rpt.not_advanced == ["地表垂直位移", "立柱垂直位移"], (
        "等于与倒退都必须判未推进、前进不得判；实际=%r" % (rpt.not_advanced,))
    assert rpt.ok is False, "有未推进表 ⇒ 对账必须判红"


def test_single_family_sheet_silent_skip_is_caught(tmp_path):
    """F1-1′：独族表「支撑轴力」整列未追加 ⇒ 推进量维度必须判出（ok=False）。"""
    path, names = _make_three_sheet_book(tmp_path)

    # 宏前基线（生产函数，真读表头行）
    pre = capture_pre_last_dates(path)
    assert pre == {"地表垂直位移": "2020-08-08",
                   "立柱垂直位移": "2020-08-08",
                   "支撑轴力": "2021-12-19"}, "基线读数与夹具不符：%r" % (pre,)

    _advance_AB(path)

    # ---- 日期级：C 是独族表 ⇒ behind / expected 仍不可见；推进量维度必须判出
    rpt = verify_append_readback(
        path, sheet_names=names, expected_last_date="2020-08-09",
        pre_last_dates=pre)
    assert rpt.error is None, "回读不应出错；error=%r" % (rpt.error,)
    assert {s.name for s in rpt.sheets} == set(names), (
        "空转自检：三张构造表必须全部被读到，否则后续断言无意义；实际=%r"
        % ([s.name for s in rpt.sheets],))
    assert rpt.expected_match is True, (
        "「任一族命中即过」：A/B 族末日期 == 预期 2020-08-09 ⇒ expected_match 应为 True")
    assert rpt.behind == [], (
        "C 是独族表，behind 只在族内比较 ⇒ 不判落后；实际 behind=%r" % (rpt.behind,))
    assert rpt.not_advanced == ["支撑轴力"], (
        "F1-1′：C 运行前后末次日期都是 2021-12-19 ⇒ 必须判未推进；"
        "实际=%r" % (rpt.not_advanced,))
    assert rpt.ok is False, (
        "F1-1′：未推进必须让对账判红（缺口已不再静默）；detail=%r" % (rpt.summary_lines(),))
    assert any("支撑轴力" in ln and "未推进" in ln for ln in rpt.summary_lines()), (
        "摘要必须点名未推进的表；实际=%r" % (rpt.summary_lines(),))

    # ---- 值级：每表按**自身**最大日期定位新列 ⇒ C 比的是两个历史列，零 finding
    vr = verify_values_readback(path, sheet_names=names)
    assert vr.error is None, "值级回读不应出错；error=%r" % (vr.error,)
    assert {s.name for s in vr.sheets} == set(names), (
        "空转自检：值级也必须读到三张表；实际=%r" % ([s.name for s in vr.sheets],))
    for s in vr.sheets:
        assert s.judged is True, "表「%s」应可判（有 ≥2 个日期列）；note=%r" % (s.name, s.note)
        assert s.note == "", "表「%s」不应有不可判原因；note=%r" % (s.name, s.note)
        assert s.missing_rows == 0, "表「%s」不应有缺行迹象；实际=%d" % (s.name, s.missing_rows)
        assert s.identical_to_prev is False, (
            "表「%s」不应被判平推拷贝；实际=True" % s.name)

    # 证据：C 的末次日期确实没动（缺口真实存在，而不是夹具没造出来）
    c = next(s for s in rpt.sheets if s.name == "支撑轴力")
    assert c.last_date == "2021-12-19", (
        "夹具核对：C 应停在 2021-12-19（未追加），实际 %r" % (c.last_date,))


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))

# --------------------------------------------------------------------------- #
# §554 · QA-05 变异基线补登：readback_advance 的判据补齐
# --------------------------------------------------------------------------- #
def test_find_not_advanced_requires_both_inputs():
    """pre_last_dates 或 expected_last_date 任一缺失 ⇒ 返回 []（不得误判未推进）。"""
    from monitor_tool.core.readback_advance import find_not_advanced

    class _S:
        name = "表1"
        last_date = "2026-10-01"
        pre_last_date = None

    assert find_not_advanced([_S()], None, "2026-10-02") == []
    assert find_not_advanced([_S()], {"表1": "2026-10-02"}, None) == []


def test_describe_not_advanced_matches_record_by_name_and_prints_pre_now():
    """文案必须按表名精确匹配记录，并打印运行前/落盘后两个日期（缺记录不崩）。"""
    from types import SimpleNamespace

    from monitor_tool.core.readback_advance import describe_not_advanced

    rep = SimpleNamespace(
        not_advanced=["表2"],
        sheets=[
            SimpleNamespace(name="表1", pre_last_date="2026-09-01", last_date="2026-10-01"),
            SimpleNamespace(name="表2", pre_last_date="2026-10-01", last_date="2026-10-01"),
        ],
    )
    lines = describe_not_advanced(rep)
    assert len(lines) == 1 and "表2" in lines[0]
    assert "运行前末次 2026-10-01" in lines[0] and "落盘后仍是 2026-10-01" in lines[0]
    rep2 = SimpleNamespace(not_advanced=["表X"], sheets=[])
    assert "表X" in describe_not_advanced(rep2)[0]
