# -*- coding: utf-8 -*-
"""天气缓存的**失败条目清理**（A-28 剩余边界）。

厂商宏在四个 ``ENABLE_*`` 全关或取数失败时，仍会把一条全字段「无数据」结果写进
``_WeatherCache``。这条失败结论会在恢复联网后挡住**同一天**的重试。软件接管路径
本来就不读写这套缓存，但 ``MONITOR_WEATHER_TAKEOVER=0`` 回退到宏时仍会遇到它。

本模块不改厂商宏，只在宏刷新之后删除**本轮目标日期**且不可用的缓存条目：
``data.log`` 不是精确 ``OK`` 的条目不允许继续占住这一天。其它日期、OK 条目、
坏 JSON 或形状不明的条目一律保留并留痕，宁可下次多查一次，也不误删用户证据。
"""
from __future__ import annotations

import datetime
import json
from typing import Any, Callable

from monitor_tool.core import weather_upstream
from monitor_tool.core.com_support import com_flat_block
from monitor_tool.core.module_autofill import CACHE_SHEET


def _target_date(value: Any) -> datetime.date | None:
    """把目标日期归一成 ``date``；认不出返回 ``None``（不猜）。"""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    text = str(value or "").strip().split()[0] if str(value or "").strip() else ""
    try:
        return datetime.date.fromisoformat(text[:10])
    except ValueError:
        return None


def _key_date(key: Any) -> datetime.date | None:
    """``<lat>,<lon>|<YYYY-MM-DD>`` 的日期部分；形态不对返回 ``None``。"""
    head = str(key or "").split("|", 1)
    if len(head) != 2:
        return None
    return _target_date(head[1])


def _block_rows(block: Any, row_count: int) -> list[list[Any]]:
    """把 COM ``Value2`` 块还原成行；只接受本模块预期的二维形状。"""
    if row_count <= 0 or block is None:
        return []
    if row_count == 1:
        return [com_flat_block(block)]
    if not isinstance(block, (list, tuple)):
        return []
    rows: list[list[Any]] = []
    for row in block:
        if isinstance(row, (list, tuple)):
            rows.append(list(row))
        else:
            rows.append([row])
    return rows


def prune_failed_weather_cache(ctx: Any, day: Any, *,
                               safe_op: Callable[..., Any] | None = None,
                               main_hwnd: Any = None,
                               pid_set: Any = None) -> dict[str, Any]:
    """删除目标日期中 ``data.log != OK`` 的缓存条目，返回执行读数。

    COM 调用统一经 ``safe_op`` 护栏；任何读/删失败只记录到 ``skipped``，绝不抛到
    主流程。坏 JSON 与缺 ``data`` 对象的条目保留，避免把不明结构当失败证据删除。
    """
    target = _target_date(day)
    out: dict[str, Any] = {"attempted": False, "scanned": 0, "removed": 0,
                           "target": target.isoformat() if target else "", "skipped": []}
    if target is None:
        out["skipped"].append("目标日期认不出，未清理天气缓存")
        return out

    def _call(fn: Callable[[], Any]) -> Any:
        if safe_op is not None:
            return safe_op(fn, main_hwnd=main_hwnd, pid_set=pid_set)
        return fn()

    wb = getattr(ctx, "wb", None)
    if wb is None:
        out["skipped"].append("没有工作簿对象")
        return out
    out["attempted"] = True
    try:
        ws = _call(lambda: wb.Worksheets(CACHE_SHEET))
        used = _call(lambda: ws.UsedRange)
        rows_obj = getattr(used, "Rows", None)
        row_count = int(getattr(rows_obj, "Count", 0) or 0)
        last_row = int(getattr(used, "Row", 1) or 1) + row_count - 1
    except Exception as exc:  # noqa: BLE001 — 缓存清理失败不得影响主流程
        out["skipped"].append("读取 _WeatherCache 失败：%r" % (exc,))
        return out
    if last_row < 2:
        return out

    try:
        block = _call(lambda: ws.Range(ws.Cells(2, 1), ws.Cells(last_row, 2)).Value2)
    except Exception as exc:  # noqa: BLE001 — 同上
        out["skipped"].append("读取天气缓存块失败：%r" % (exc,))
        return out
    rows = _block_rows(block, last_row - 1)
    out["scanned"] = len(rows)
    remove_rows: list[int] = []
    for offset, row in enumerate(rows, start=2):
        key = row[0] if row else None
        if _key_date(key) != target:
            continue
        raw = row[1] if len(row) > 1 else None
        try:
            entry = json.loads(str(raw or ""))
        except (TypeError, ValueError):
            out["skipped"].append("第 %d 行缓存 JSON 损坏，保留待人工核查" % offset)
            continue
        if not isinstance(entry, dict):
            out["skipped"].append("第 %d 行缓存不是 JSON 对象，保留待人工核查" % offset)
            continue
        if not isinstance(entry.get("data"), dict):
            out["skipped"].append("第 %d 行缓存缺少 data 对象或形状不明，保留待人工核查" % offset)
            continue
        usable, why = weather_upstream.entry_usability(entry)
        if not usable:
            remove_rows.append(offset)
            out["skipped"].append("第 %d 行目标日期缓存不可用，删除：%s" % (offset, why))

    for row_no in sorted(remove_rows, reverse=True):
        try:
            _call(lambda: ws.Rows(row_no).Delete())
            out["removed"] += 1
        except Exception as exc:  # noqa: BLE001 — 删失败只留痕
            out["skipped"].append("第 %d 行删除失败：%r" % (row_no, exc))
    return out
