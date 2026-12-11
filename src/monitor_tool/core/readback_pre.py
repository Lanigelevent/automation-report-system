# -*- coding: utf-8 -*-
"""宏前日期值基线（F1-1′ · 2026-12-11 从 ``core/readback.py`` 拆出）。

为什么单独成模块：日期级对账（``ReadbackReport``）是"落盘后比事实"；本模块只在
``run_core`` 里跑一次"运行前末次日期"采集。拆出后 readback 保持对账职责，
采集复用它的只读打开 / 表头行工具（单向依赖：本模块 → readback）。
"""
from __future__ import annotations

import contextlib

from monitor_tool.core.readback import (
    _header_row_dates,
    _open_workbook_readonly,
    _resolve_target_sheets,
)


def capture_pre_last_dates(template_path: str,
                           sheet_names: list[str] | None = None) -> dict[str, str]:
    """宏前基线：每张表的**末次日期**（YYYY-MM-DD）。失败返回 {} 且不抛。

    ⚠ **只读表头行**（``_header_row_dates`` 只看前 ``_HEADER_ROWS`` 行）⇒ 不做全幅扫描
    —— 幻影 UsedRange 的 61.4s→1.3s 教训。
    ⚠ 必须在 **WPS 打开工作簿之前**调用（WPS 持句柄时 openpyxl 只读可能失败）
    ⇒ 失败即返回空 dict ⇒ 对账按「无基线」跳过推进量判定（宁可少判，不误报）。
    """
    out: dict[str, str] = {}
    wb, _err = _open_workbook_readonly(template_path)
    if wb is None:
        return out
    try:
        for name in _resolve_target_sheets(wb, sheet_names):
            try:
                dates = _header_row_dates(wb[name])
            except Exception:  # noqa: BLE001 - 单表读失败不影响其它表
                continue
            if dates:
                out[name] = max(dates).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001 - 基线是增强项，任何失败都不许冒泡
        return {}
    finally:
        with contextlib.suppress(Exception):
            wb.close()
    return out
