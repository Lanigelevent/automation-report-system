# -*- coding: utf-8 -*-
"""推进量维度：运行前末次日期 vs 落盘末次日期（F1-1′ · 2026-12-11）。

从 ``core/readback.py`` 拆出：口径只有一条「``last_date <= pre`` ⇒ 未推进」，
但边界（等于 / 倒退 / 前进）必须可单测，且 readback 主体已顶行数预算。

⚠ 只比**自身**（不比跨表对齐）⇒ 不重演 O2 的跨族误报；
⚠ 只在逐轮模式（``expected_last_date`` 非空）判 —— 单趟 RunAllMacros 有分步批开关
（BATCH.*），关掉一步会**合法地**整族不追加；逐轮宏无批开关。
"""
from __future__ import annotations

from typing import Any


def find_not_advanced(sheets: Any, pre_last_dates: dict[str, str] | None,
                      expected_last_date: str | None) -> list[str]:
    """把「未推进」的表名逐个标到 ``s.pre_last_date`` 并返回清单。

    未推进 = 落盘末次日期 **等于或早于** 运行前末次日期（等于=没动；小于=倒退）。
    """
    if not pre_last_dates or not expected_last_date:
        return []
    out: list[str] = []
    for s in sheets:
        pre = pre_last_dates.get(s.name)
        if pre is None:
            continue
        s.pre_last_date = pre
        if s.last_date is not None and s.last_date <= pre:
            out.append(s.name)
    return out


def describe_not_advanced(report: Any) -> list[str]:
    """摘要文案：逐条点名未推进的表（运行前 → 落盘后）。"""
    lines: list[str] = []
    for name in report.not_advanced:
        rec = next((x for x in report.sheets if x.name == name), None)
        pre = getattr(rec, "pre_last_date", None) if rec is not None else None
        now = rec.last_date if rec is not None else None
        lines.append(f"! 表「{name}」本轮**未推进**（运行前末次 {pre}，落盘后仍是 {now}）"
                     "——宏可能静默跳过了该表，请核对。")
    return lines
