# -*- coding: utf-8 -*-
"""O2 · 回读对账表族守卫 —— behind 只能在「同起始日期」的表族内比较。

缺陷形态（2026-10-14 全量测试 P1-1 真机实测）：
    原实现拿**跨表最晚日期**当统一基准判 behind。而真实模板各表**起始日期
    本就不同**（实测：支撑轴力 2021-12 系列、其余 2020-08 系列、地墙应力
    2020-09 系列），宏按「各表自身最大日期」续列 ⇒ 末次日期天然不同。
    于是逐轮每次都判 behind → ``outcome=warn`` + 「请打开文件核对」，
    而真机逐表核对证明 **10/10 表各恰好 +2 期、无一漏写**（纯误报）。

🔴 **本文件的实现方式（2026-10-14 独立验收后重写，勿回退）**
------------------------------------------------------------------
初版在 ``_mk()`` 里**自行复制了一份族归组 + behind 计算逻辑**，全文件从不
调用生产入口 ``verify_append_readback``。后果：把生产代码退回旧口径后，
本文件 **10 个用例仍全绿** —— 守卫对该修复**零判别力**（自证而非守门）。
提交信息里「4/4 注入缺陷判红」同样是假象：那 4 个注入点是 O1×3 + O3，
**从未覆盖 O2**。

现改为**只经生产入口驱动**：用 openpyxl 构造真实 xlsx（第 1 行写日期表头），
再调 ``verify_append_readback``。被测的族归组 / behind / expected_match
全部由生产代码执行，本文件只断言结果。另加**空转自检**：每条用例都先断言
「生产确实读到了全部构造的表且无 error」—— 否则 detect 口径一旦变化就会导致
``behind == []`` 恒真（最坏的一种假绿）。

判别力（防「改成永远绿」）：
  · 不同族（起始日期不同）→ **不**判 behind（本文件核心）；
  · 同族内真落后（2020-08-09 / 2020-08-07）→ **仍必须**判 behind；
  · 把 behind 退回「跨表最晚日期」→ 用例立即判红。
"""
from __future__ import annotations

import datetime
import os
import sys

import openpyxl
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from monitor_tool.core.readback import verify_append_readback  # noqa: E402


def _make_workbook(path: str, sheets: list[tuple[str, list[str]]]) -> str:
    """构造一份**真实** xlsx：每张表的第 1 行写日期表头。

    为什么造真文件而不是造 dataclass：被测逻辑（族归组 / behind /
    expected_match）全在 ``verify_append_readback`` 里，只有经生产入口
    驱动，本文件才对该逻辑有判别力（见本文件头部说明）。
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, dates in sheets:
        ws = wb.create_sheet(name)
        for col, d in enumerate(dates, start=1):
            ws.cell(row=1, column=col,
                    value=datetime.date(*(int(x) for x in d.split("-"))))
    wb.save(path)
    return path


def _run(tmp_path, sheets: list[tuple[str, list[str]]],
         expected: str | None = None):
    """经**生产入口**跑一次回读对账，并做空转自检。"""
    path = _make_workbook(str(tmp_path / "readback_case.xlsx"), sheets)
    rpt = verify_append_readback(path, expected_last_date=expected)
    # 空转自检：构造的表必须被生产全部读到，否则下文所有断言均无意义
    assert rpt.error is None, "回读不应出错；error=%r" % rpt.error
    assert len(rpt.sheets) == len(sheets), (
        "★ 空转自检：生产应读到 %d 张表，实际 %d 张（%r）——"
        "detect 口径变化会让 behind 恒空而假绿"
        % (len(sheets), len(rpt.sheets), [s.name for s in rpt.sheets]))
    named = {s.name: s for s in rpt.sheets}
    for name, dates in sheets:
        assert name in named, "★ 空转自检：表「%s」未被读到" % name
        if dates:
            assert named[name].last_date == max(dates), (
                "★ 空转自检：表「%s」末次日期应为 %s，实际 %r"
                % (name, max(dates), named[name].last_date))
            assert named[name].first_date == min(dates), (
                "★ 空转自检：表「%s」起始日期应为 %s，实际 %r"
                % (name, min(dates), named[name].first_date))
        else:
            assert named[name].last_date is None, "★ 空转自检：空表不应有日期"
    return rpt


# ---------------------------------------------------------------- 核心：跨族不误报
def test_different_families_not_flagged_as_behind(tmp_path):
    """★ 本轮真实场景：支撑轴力走 2021-12、其余走 2020-08 ⇒ 不该判 behind。"""
    rpt = _run(tmp_path, [
        ("地表垂直位移", ["2020-08-06", "2020-08-07", "2020-08-08", "2020-08-09"]),
        ("立柱垂直位移", ["2020-08-06", "2020-08-07", "2020-08-08", "2020-08-09"]),
        ("坑外水位", ["2020-08-06", "2020-08-07", "2020-08-08", "2020-08-09"]),
        ("支撑轴力", ["2021-12-17", "2021-12-18", "2021-12-19", "2021-12-20"]),
        ("地墙应力", ["2020-09-15", "2020-09-16", "2020-09-17", "2020-09-18"]),
    ])
    assert rpt.behind == [], (
        "★ 不同起始日期的表族之间不应判 behind（逐轮按各表自身最大日期续列，"
        "末次日期天然不同）；实际 behind=%r" % rpt.behind)
    assert rpt.no_dates == []
    assert rpt.ok is True, "各表均已推进 ⇒ 对账应判绿；detail=%r" % rpt.summary_lines()


# ---------------------------------------------------------------- 反向：族内真落后仍判红
def test_same_family_regression_still_flagged(tmp_path):
    """★ 防「改成永远绿」：同族内某表落后 **仍必须**判 behind。"""
    rpt = _run(tmp_path, [
        ("地表垂直位移", ["2020-08-06", "2020-08-07", "2020-08-08", "2020-08-09"]),
        ("立柱垂直位移", ["2020-08-06", "2020-08-07"]),          # ← 漏写
        ("坑外水位", ["2020-08-06", "2020-08-07", "2020-08-08", "2020-08-09"]),
        ("支撑轴力", ["2021-12-17", "2021-12-18", "2021-12-19", "2021-12-20"]),
    ])
    assert rpt.behind == ["立柱垂直位移"], (
        "同族内落后表必须被判 behind（这正是回读对账存在的意义）；实际=%r" % rpt.behind)
    assert rpt.ok is False, "有落后表 ⇒ 对账必须判红"
    lines = rpt.summary_lines()
    assert any("立柱垂直位移" in ln and "落后" in ln for ln in lines), \
        "摘要应指名落后表；实际=%r" % lines


def test_same_family_lag_one_period(tmp_path):
    """落后一期也要抓到（不是只抓大幅落后）。"""
    rpt = _run(tmp_path, [
        ("A表", ["2020-08-06", "2020-08-07", "2020-08-08", "2020-08-09"]),
        ("B表", ["2020-08-06", "2020-08-07", "2020-08-08"]),
    ])
    assert rpt.behind == ["B表"], "落后一期同样必须判红；实际=%r" % rpt.behind


def test_both_families_have_lag_each(tmp_path):
    """两个族各自都有落后表 → 都要抓到（不能只查一个族）。"""
    rpt = _run(tmp_path, [
        ("A1", ["2020-08-06", "2020-08-07", "2020-08-08"]),
        ("A2", ["2020-08-06", "2020-08-07"]),                  # 族1 落后
        ("B1", ["2021-12-17", "2021-12-18", "2021-12-19"]),
        ("B2", ["2021-12-17", "2021-12-18"]),                  # 族2 落后
    ])
    assert sorted(rpt.behind) == ["A2", "B2"], \
        "两个族的落后都要报；实际=%r" % rpt.behind


# ---------------------------------------------------------------- 其它口径不变
def test_no_dates_still_flagged(tmp_path):
    """无日期表仍必须判红（O2 不得削弱这条既有防线）。"""
    rpt = _run(tmp_path, [("A表", ["2020-08-06", "2020-08-07"]), ("空表", [])])
    assert rpt.no_dates == ["空表"], "无日期表必须报出"
    assert rpt.ok is False


# ---------------------------------------------------------------- expected_match
def test_expected_matches_any_family_max(tmp_path):
    """★ expected 应与「任一族内最晚」吻合，而不是与跨表最晚比。

    真机 K=2 实测：宏 appended_dates=['2020-09-17','2020-09-18']，
    表内跨表最晚=2021-12-20（支撑轴力族）⇒ 拿跨表最晚比必然不等（误报）。
    正确口径：只要有一族的族内最晚等于宏报告的那天，就算吻合。
    """
    rpt = _run(tmp_path, [
        ("地表垂直位移", ["2020-08-06", "2020-08-07", "2020-08-08", "2020-08-09"]),
        ("支撑轴力", ["2021-12-17", "2021-12-18", "2021-12-19", "2021-12-20"]),
        ("地墙应力", ["2020-09-15", "2020-09-16", "2020-09-17", "2020-09-18"]),
    ], expected="2020-09-18")
    fam_max = set(rpt._family_max.values())
    assert "2020-09-18" in fam_max, "夹具自检：地墙应力族最晚应为 2020-09-18"
    assert rpt.max_date == "2021-12-20", "夹具自检：跨表最晚应为 2021-12-20"
    assert rpt.expected_match is True, (
        "宏报告 2020-09-18 时应判吻合（它落在地墙应力族），"
        "改动前拿跨表最晚 2021-12-20 比对会误判不吻合")


def test_expected_not_in_any_family_is_false(tmp_path):
    """反向：所有族的族内最晚都对不上 ⇒ 必须判不吻合（闸门不得放宽成永真）。"""
    rpt = _run(tmp_path, [
        ("A表", ["2020-08-06", "2020-08-07"]),
        ("B表", ["2021-12-17", "2021-12-18"]),
    ], expected="2026-07-01")
    assert rpt.expected_match is False, "不存在的一天不应判吻合"


def test_summary_text_mentions_families_not_global_max(tmp_path):
    """不吻合文案应说「各族最末」，不再说「表内实际最末日期」跨表口径。"""
    rpt = _run(tmp_path, [("A表", ["2020-08-06", "2020-08-07"])],
               expected="2026-07-01")
    lines = rpt.summary_lines()
    hit = [ln for ln in lines if "对账不一致" in ln]
    assert hit, "应输出对账不一致行；实际=%r" % lines
    assert "各族最末" in hit[0], "文案应改为各族口径；实际=%r" % hit[0]


def test_summary_mentions_family(tmp_path):
    """告警文案应带族基准，便于用户理解「落后于谁」。"""
    rpt = _run(tmp_path, [
        ("A1", ["2020-08-06", "2020-08-07", "2020-08-08"]),
        ("A2", ["2020-08-06", "2020-08-07"]),
    ])
    lines = [ln for ln in rpt.summary_lines()
             if "A2" in ln and ln.lstrip().startswith("!")]
    assert lines and "落后于本表族最晚的" in lines[0], \
        "告警应说明是族内落后；实际=%r" % lines
    assert "表族=2020-08-06" in lines[0], "告警应标明所属表族；实际=%r" % lines[0]


if __name__ == "__main__":
    raise SystemExit(pytest.main([os.path.abspath(__file__), "-v"]))
