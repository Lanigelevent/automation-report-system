# -*- coding: utf-8 -*-
"""`core/date_plan.py` 的行为用例（纯函数，无 IO）。

重点不是"能解析"，而是**三份历史实现的口径差异**都被显式表达出来：
tokens/scan 的边界、严格/非严格的 `2/30`、去重计数、以及"大于某日的最小日期"。
"""
from __future__ import annotations

import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from monitor_tool.core.date_plan import (  # noqa: E402
    next_date_after,
    parse_date_list,
)

D = datetime.date


def test_tokens_mode_splits_on_all_macro_separators():
    """宏的分隔符全集：; , ， ； \\t \\n \\r —— 全都要切得开。"""
    text = "2026-12-09;2026-12-10,2026-12-11，2026-12-12；2026-12-13\t2026-12-14\n2026-12-15"
    plan = parse_date_list(text, mode="tokens")
    assert plan.normalized == ("2026-12-09", "2026-12-10", "2026-12-11",
                               "2026-12-12", "2026-12-13", "2026-12-14", "2026-12-15")
    assert plan.invalid == ()


def test_tokens_mode_accepts_cn_and_slash_and_dot_forms():
    """年/月/日、斜杠、点号形态都认（宏做的是字符替换后前缀匹配）。"""
    plan = parse_date_list("2026年12月9日;2026/12/10;2026.12.11", mode="tokens")
    assert plan.normalized == ("2026-12-09", "2026-12-10", "2026-12-11")


def test_tokens_mode_rejects_prefix_noise_but_scan_accepts_it():
    """⚠ 三份实现最容易分歧的一处：段首有杂字。

    * 宏（= tokens 模式）用 ``^(\\d{4})-`` 前缀匹配 ⇒ ``x2026-12-09`` **不认**；
    * 配置校验 / UI 导入（= scan 模式）全局扫 ⇒ **认**。
    """
    text = "x2026-12-09"
    assert parse_date_list(text, mode="tokens").valid == ()
    assert parse_date_list(text, mode="scan").normalized == ("2026-12-09",)


def test_strict_calendar_rejects_feb_30():
    """严格模式：2/30 判无效（配置校验路径要拦）。"""
    plan = parse_date_list("2026-02-30", mode="tokens", strict_calendar=True)
    assert plan.valid == ()
    assert plan.invalid == ("2026-02-30",)


def test_non_strict_calendar_carries_over_like_js_date():
    """非严格模式：复刻 JS ``new Date(2026,1,30)`` 的进位 ⇒ 2026-03-02。"""
    plan = parse_date_list("2026-02-30", mode="tokens", strict_calendar=False)
    assert plan.normalized == ("2026-03-02",)
    assert plan.invalid == ()


def test_out_of_range_month_and_day_are_invalid_in_both_modes():
    """月 13 / 日 32 在两种严格度下都无效（宏也先拦 1..12 / 1..31）。"""
    for strict in (True, False):
        plan = parse_date_list("2026-13-01;2026-12-32", mode="tokens",
                               strict_calendar=strict)
        assert plan.valid == (), "strict=%s" % strict


def test_range_bounds_include_first_day_of_year_month_and_month_end():
    """区间守卫是**闭区间**：1 月、1 日、31 日必须放行（每月 1 日是最常用的监测日）。

    【§393 · 变异扩面抓到的缺口】原有 12 条用例只用到 ``12-09``…``12-15``，
    **从未取到 1 月 / 1 日 / 31 日** ⇒ 把 ``_MO_RANGE[0] <= mo`` 写成 ``< mo``（1 月全拒）
    或 ``_DAY_RANGE[0] <= d`` 写成 ``< d``（每月 1 日全拒）时全绿 ——
    这正是 ``decision-ops-v1`` 在 ``date_plan`` 上的 **cmp-001 / cmp-003 / cmp-004**
    三个存活体。日期清单错一格 = 整段数据写进错误的日期列，所以边界必须钉死。
    """
    plan = parse_date_list("2026-01-05;2026-12-01;2026-01-31;2026-01-01", mode="tokens")
    assert plan.normalized == ("2026-01-01", "2026-01-05", "2026-01-31", "2026-12-01")
    assert plan.invalid == ()
    # scan 模式走的是另一条取词链路，边界同样要成立
    assert parse_date_list("2026-01-01", mode="scan").normalized == ("2026-01-01",)


def test_range_bounds_reject_zero_month_and_zero_day():
    """区间**下界 0 侧**也要拒绝：``2026-00-15`` / ``2026-12-00``。

    只测上界（13 月 / 32 日）会漏掉下界，而 ``_MO_RANGE[0] <= mo`` 的下界一旦被判反，
    受害的恰恰是"1 月 / 1 日"这类最常见的边界日期（见上一条）。
    """
    for strict in (True, False):
        plan = parse_date_list("2026-00-15;2026-12-00", mode="tokens",
                               strict_calendar=strict)
        assert plan.valid == (), "strict=%s" % strict
        assert len(plan.invalid) == 2, "strict=%s" % strict


def test_carry_over_flag_only_fires_when_the_date_actually_moves():
    """``_build`` 的第二返回值 = 「是否真的按 JS 进位修正过」。

    【§393 根因修复】它原先是 ``base != date(y, mo, min(d, 28))`` —— 对照基准在 d>28 时
    与"请求的日期"不重合 ⇒ **所有 d>28 的合法日期都被报成进位**（12-31 / 01-31 / 06-30 全中）。
    该标志当前被 ``parse_date_list`` 丢弃，所以线上从未暴露；但它将来若要用
    （例如提示用户"2/30 已进位为 3/2"），错的值就是**对合法输入的假告警**。
    """
    from monitor_tool.core.date_plan import _build

    # 合法日期（含月末 30/31 日）一律"未进位"
    for y, mo, d in ((2026, 2, 28), (2026, 12, 31), (2026, 1, 31), (2026, 6, 30)):
        built, carried = _build(y, mo, d, False)
        assert built == D(y, mo, d), (y, mo, d)
        assert carried is False, "合法日期 %s 被误报为进位" % ((y, mo, d),)
    # 真进位：2/30 ⇒ 3/2；4/31 ⇒ 5/1
    assert _build(2026, 2, 30, False) == (D(2026, 3, 2), True)
    assert _build(2026, 4, 31, False) == (D(2026, 5, 1), True)
    # 严格模式一律不走进位路径（2/30 直接判无效）
    assert _build(2026, 2, 30, True) == (None, False)


def test_duplicates_are_counted_and_dropped():
    """重复日期只留一个，并**计数**（UI 导入要能如实告诉用户去掉了几条）。"""
    plan = parse_date_list("2026-12-09;2026/12/09;2026年12月9日", mode="tokens")
    assert plan.normalized == ("2026-12-09",)
    assert plan.duplicates == 2


def test_result_is_sorted_ascending():
    """乱序输入 ⇒ 升序输出（宏 ``out.sort`` 的同一行为）。"""
    plan = parse_date_list("2026-12-11;2026-12-09;2026-12-10", mode="tokens")
    assert plan.normalized == ("2026-12-09", "2026-12-10", "2026-12-11")


def test_text_without_any_date_yields_empty_plan():
    plan = parse_date_list("没有任何日期 here", mode="scan")
    assert plan.valid == () and plan.normalized == ()
    assert parse_date_list("", mode="tokens").valid == ()


def test_as_text_round_trips_for_ui_import():
    """UI 导入后回填输入框的形态：``YYYY-MM-DD; …``。"""
    plan = parse_date_list("2026/12/10;2026-12-09", mode="scan")
    assert plan.as_text() == "2026-12-09; 2026-12-10"


def test_next_date_after_picks_smallest_greater_than_latest():
    """宏 ``[APPEND-NEXT-V2]``：取「大于全局最大日期的最小者」。"""
    plan = parse_date_list("2026-12-09;2026-12-11;2026-12-13", mode="tokens")
    assert next_date_after(plan, D(2026, 12, 10)) == D(2026, 12, 11)
    assert next_date_after(plan, D(2026, 12, 13)) is None
    assert next_date_after(plan, None) == D(2026, 12, 9)


def test_bad_mode_is_loud():
    """模式写错要**响亮报错**，不能静默回退成某种默认（否则口径再次分叉）。"""
    try:
        parse_date_list("2026-12-09", mode="fuzzy")
    except ValueError as exc:
        assert "tokens" in str(exc)
    else:
        raise AssertionError("非法 mode 必须抛 ValueError")


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))
