# -*- coding: utf-8 -*-
"""报警阈值读取（从 `template_precheck` 下沉，2026-12-02 §492）。

为什么单独一个模块：`template_precheck.py` 有**行数预算（286，顶格）**，而 TM-27 的
整簿扫描需要空间；"读模板里的累计报警阈值"本来就可以独立，职责也更单一。
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

#: 比较运算里抠数值（`>=-3.00001` / `<=3` / `>40`）
_CMP_RE = re.compile(r"[<>]=?\s*(-?\d+(?:\.\d+)?)")


def read_alarm_thresholds(wb: Any) -> dict[str, dict[str, Any]]:
    """读每张表的报警阈值：`{sheet: {"cum": {"low","high","cells","conflict"}, "rate": {...}}}`。

    只认"恰好两个数字且下界<0<上界"的判定格；同表同类取众数；出现第二种形态只标
    `conflict=True` 并保留众数，不改写任何东西（本函数**只读**）。
    """
    out: dict[str, dict[str, Any]] = {}
    for ws in wb.worksheets:
        buckets: dict[str, Counter[tuple[float, float]]] = {"cum": Counter(), "rate": Counter()}
        cells: dict[str, list[str]] = {"cum": [], "rate": []}
        for row in ws.iter_rows():
            for cell in row:
                value = cell.value
                if not isinstance(value, str):
                    continue
                if '"累计报警"' in value:
                    kind = "cum"
                elif '"速率报警"' in value:
                    kind = "rate"
                else:
                    continue
                nums = [float(x) for x in _CMP_RE.findall(value)]
                if len(nums) != 2:
                    continue  # 汇总文案格（含字样但没有比较）⇒ 不是判定格
                low, high = min(nums), max(nums)
                if not low < 0 < high:
                    continue
                buckets[kind][(low, high)] += 1
                cells[kind].append(cell.coordinate)
        if not any(buckets[k] for k in buckets):
            continue
        entry: dict[str, Any] = {}
        for kind, counter in buckets.items():
            if not counter:
                continue
            (low, high), _n = counter.most_common(1)[0]
            entry[kind] = {
                "low": low, "high": high,
                "cells": tuple(cells[kind]),
                "conflict": len(counter) > 1,
            }
        if entry:
            out[ws.title] = entry
    return out


__all__ = ["read_alarm_thresholds"]
