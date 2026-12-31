# -*- coding: utf-8 -*-
"""天气取数结论判定与用户文案（从 ``core/weather_sync.py`` 抽出的纯逻辑层）。

判据以天气表「日志」列的**精确结论集合**为准（``OK`` / ``OK(SOFTWARE)``）：
日志说失败时三格可能留着上一期的旧值 ⇒ 必须标记 ``stale``，调用方不得回写；
没有日志列的老模板则退回「至少两格真实值」的占位符判据（不猜）。
"""
from __future__ import annotations

from typing import Any

#: 日志列里算成功的两种结论：宏取到 = `OK`；软件接管取到并覆盖 = `OK(SOFTWARE)`。
#: ⚠ 用**精确集合**，不用「含 OK」/`startswith("OK")`：宏失败写的 `SYSTEM:weather:无数据+NO_DATA; …`
#:   与将来的 `OK-ish` 都会被子串放进来 ⇒ 那正是 A-28 的病根（一条失败结论占住这一天）。
SOFTWARE_OK_NOTE = "OK(SOFTWARE)"
WEATHER_OK_NOTES = ("OK", SOFTWARE_OK_NOTE)

#: 天气表里承载「本次取数结论」的**日志列**表头名。
#:
#: 【2026-10-24 · U1 真机取证】该列是真机上的**权威标记**：
#:   · 取到天气 ⇒ 写 ``"OK"``；
#:   · 没取到（日期无效/超范围/API 不可达…）⇒ 写明原因（如 ``"日期无效或超范围"``）。
#: ⇒ 有它就不必**猜**（此前靠「三格是不是占位符」猜 ⇒ 失败态保留旧值时会把
#:   **上一期的天气**当真数据回写 ⇒ 静默错数据）。
WEATHER_LOG_HEADER = "日志"


def date_column_index(hdr: list[Any]) -> int:
    """天气表行 1 的**日期列**列号（1-based）；找不到 ⇒ 0。

    口径：优先**精确**等于「日期」；否则取**包含**「日期」的那一列（用户改过列名时兜底）。

    ⚠ 单源（同族纪律）：本函数同时被 :func:`set_weather_date` 与
    ``core/weather_align.py`` 的链解析用 ⇒ 「哪一列是日期」在两处**必须是同一个判据**。
    """
    col = 0
    for i, h in enumerate(hdr, start=1):
        if str(h or "").strip() == "日期":
            return i
    for i, h in enumerate(hdr, start=1):
        if "日期" in str(h or ""):
            col = i
            break
    return col


def weather_log_column(header: list[Any]) -> int:
    """按**表头名**找天气表「日志」列的列号（1 基）；找不到返回 0。

    ⚠ 按**名字**找而不是写死列号：天气表的列数随厂商字段变化（实测 24 列），
    写死下标会在字段增减后**读到别的列** ⇒ 判据就建立在错数据上。
    """
    for idx in range(1, len(list(header)) + 1):
        name = str(header[idx - 1] or "").strip()
        if name == WEATHER_LOG_HEADER:
            return idx
    return 0


def weather_fetch_verdict(header: list[Any], row: list[Any]) -> dict[str, Any]:
    """读天气表的**日志列**，给出「本次天气到底取到没有」的**权威结论**。

    【2026-10-24 · U1 真机取证 · 为什么要有这道】
    --------------------------------------------
    失败态（日期无效/超范围）时，宏**不会清空**三格 ⇒ 三格里留着**上一期**的
    真实天气（实测：'小雨' / '26°C~32°C' / '11.8 km/h' 原封不动）⇒
    任何「看三格像不像真值」的判据都会**把上一期的天气当成本期的** ⇒
    回写进用户表 ⇒ **日报表上出现上一期的天气**（静默错数据）。

    ⇒ 判据改成**读宏自己写的结论**（日志列）：
      · ``"OK"`` ⇒ 这次真的取到了；
      · 其它文字 ⇒ 没取到，文字就是**原因**（如「日期无效或超范围」）；
      · 没有日志列（老模板/别的厂商表）⇒ ``available=False``，由调用方**退回**
        占位符判据（**不猜**）。

    :param header: 天气表**行 1**（表头）
    :param row: 天气表**行 2**（数据行）
    :return: ``{"available": bool, "ok": bool | None, "note": str, "stale": bool}``
        · ``ok=None`` ⇒ 没有日志列、判不了（调用方退回占位符判据）；
        · ``stale=True`` ⇒ 失败时三格留着旧值 ⇒ **不得回写**。
    """
    out: dict[str, Any] = {"available": False, "ok": None, "note": "", "stale": False}
    idx = weather_log_column(list(header or []))
    if not idx:
        return out
    out["available"] = True
    try:
        raw = list(row or [])[idx - 1]
    except IndexError:
        raw = None
    note = str(raw or "").strip()
    out["note"] = note
    if not note:
        # 有日志列但**空的** ⇒ 宏没写过结论（可能整步没跑）⇒ 判不了，不猜。
        out["ok"] = None
        return out
    out["ok"] = (note in WEATHER_OK_NOTES)   # 精确集合，理由见常量处
    if not out["ok"]:
        # 失败态：三格留着旧值（真机实证）⇒ 标记 stale，调用方不得回写。
        out["stale"] = True
    return out


def weather_failure_message(reason: str = "", *, stale: bool = False) -> str:
    """把「天气没取到」翻成一句**给用户看**的话（单一事实源；文案不散落在调用方）。

    :param reason: 失败原因原文（取自天气表「日志」列，如「日期无效或超范围」）
    :param stale: 失败时三格**留着上一期的旧值**（真机实证）⇒ 必须明说「不会写进报告」
    :return: 中文说明
    """
    head = ("天气未取到（天气表日志列写明「%s」）" % reason) if reason else \
        "天气未取到（宏只写到了占位符 N/A）"
    tail = ("：常见原因是天气 API 不可达 / 未填 API Key 且 Open-Meteo 兜底也失败 / "
            "该期日期超出宏的历史窗口。")
    body = ("本次报告的天气栏**不会**写进上一期的旧值 —— 监测数据本身不受影响。"
            if stale else
            "本次报告的天气栏会显示 N/A —— 监测数据本身不受影响。")
    return head + tail + body


def weather_conclusion(header: list[Any], row: list[Any]) -> dict[str, Any]:
    """给出「本次天气**取到没有**」的结论 + 给用户看的话（**单一事实源**）。

    ⚠ 为什么要它：调用方（run_core 的单趟 / 逐轮 / 收尾复核三处）都只该
    「取结论 + 写进 RunResult」，**判据与文案必须只有一份** ⇒ 否则三处迟早漂移。

    :param header: 天气表**行 1**（表头）
    :param row: 天气表**行 2**（数据行）
    :return: ``{"ok": bool | None, "note": str, "stale": bool, "message": str}``
        · ``ok=None`` ⇒ 没有日志列、判不了（退回占位符判据）；
        · ``message`` 非空 ⇒ 有话要说（失败原因 / 兜底说明）。
    """
    # ADR-3-lazy: weather_sync 再导出本模块，模块级互引会成环；且需动态命中测试对
    # weather_sync.WEATHER_PLACEHOLDERS 的替换，不能把谓词提到这里绑定旧常量。
    from monitor_tool.core.weather_sync import weather_row_is_real

    verdict = weather_fetch_verdict(header, row)
    out: dict[str, Any] = {"ok": verdict.get("ok"), "note": verdict.get("note") or "",
                           "stale": bool(verdict.get("stale")), "message": ""}
    if out["ok"] is False:
        out["message"] = weather_failure_message(out["note"], stale=out["stale"])
        return out
    if out["ok"] is True:
        if not weather_row_is_real(list(row[2:5])):
            # 日志说 OK、但三格里仍有占位符（厂商字段缺失的形态）⇒ 按「至少两格真值」再判一次
            out["ok"] = False
            out["message"] = weather_failure_message()
        return out
    # 没有日志列（老模板 / 别的厂商表）⇒ 退回占位符判据（**不猜**）
    if weather_row_is_real(list(row[2:5])):
        out["ok"] = True
    else:
        out["ok"] = False
        out["message"] = weather_failure_message()
    return out
