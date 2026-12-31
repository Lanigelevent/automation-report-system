# -*- coding: utf-8 -*-
"""天气数据的**活动表就位**与**回写**（2026-10-23 真机实证定位根因）。

症状
----
用户模板上，日报表封面的「气温 / 天气 / 风速」**恒为 0 或空**。

根因（一手证据 · 真机探针 + 宏的 ``_RunLog``）
------------------------------------------------
1. **主因：宏把天气写进「活动表」，不是「天气表」。**
   宏的天气步 ``WeatherByHeader_Engineering_CrossValidator()`` →
   ``createSheetContext(STATE, undefined)`` ⇒ 取 ``app.ActiveSheet``；
   而 ``RunAllMacros`` 的天气步会先恢复「宏启动时的活动表」。
   用户模板的 ``workbookView`` **没有 ``activeTab``** ⇒ 默认活动表 = 第 0 张
   （``地表垂直位移``）⇒ 宏遍历了它的 104 行、逐行报「日期无效或超范围」、
   **一次 API 都没发**（``_RunLog``：「API请求总数：0 次」）。
   ⇒ 对策：``activate_weather_sheet()`` —— **跑宏前把天气表激活**。
2. **次因（已被 ① 覆盖，但保留兜底）：宏写的那张与用户读的那张可能不是同一张。**
   极端情况下宏会自己建一张同结构的表 ⇒ 日报表外链指向的那张就没数据。
   ⇒ 对策：``sync_weather_row()`` —— 把那一行**回写**到用户实际在用的那张表。

为什么要「回写」而不是「改名」
------------------------------
* 改名 ⇒ 宏跑时若仍会建同名表 ⇒ **重名**（Excel/WPS 不允许）；
* 改名 ⇒ 宏按**内容指纹**认表 ⇒ 两张同构表 ⇒ 报「2 张结构相同」歧义；
* 预建标准名的表 ⇒ 宏若无条件建 ⇒ 同样撞名。
回写不碰表名/结构，**无论用户把天气表叫什么名都对**。

顺序要求
--------
* ``activate_weather_sheet()`` 必须在**宏跑之前**（否则宏仍会跑错表）；
* ``sync_weather_row()`` 必须在**宏跑完之后、日报表联动刷新之前**
  ⇒ 否则日报表读到的是旧值。
"""
from __future__ import annotations

import datetime
from typing import Any

from monitor_tool.core.com_support import com_flat_block
from monitor_tool.core.date_conv import date_serial
from monitor_tool.core.template_recog import detect_weather_sheet_candidates

# 2026-12-31 A4h：天气结论判定与文案抽到 weather_verdict.py（纯搬移，显式再导出）
from monitor_tool.core.weather_verdict import SOFTWARE_OK_NOTE as SOFTWARE_OK_NOTE
from monitor_tool.core.weather_verdict import WEATHER_LOG_HEADER as WEATHER_LOG_HEADER
from monitor_tool.core.weather_verdict import WEATHER_OK_NOTES as WEATHER_OK_NOTES
from monitor_tool.core.weather_verdict import date_column_index as date_column_index
from monitor_tool.core.weather_verdict import weather_conclusion as weather_conclusion
from monitor_tool.core.weather_verdict import weather_failure_message as weather_failure_message
from monitor_tool.core.weather_verdict import weather_fetch_verdict as weather_fetch_verdict
from monitor_tool.core.weather_verdict import weather_log_column as weather_log_column
from monitor_tool.utils import perf_switches

#: （默认关）：一次运行内「天气表定位结果」缓存，键 = (id(ctx), id(wb))。
#: 只缓存**命中**（认不出绝不缓存成"没有"）；宏会插列 ⇒ 宏后必须失效。
_WEATHER_SHEET_CACHE: dict[tuple[int, int], tuple[str, Any, int]] = {}


def invalidate_weather_sheet_cache(ctx: Any) -> None:
    """让定位缓存失效：宏执行完毕（插列会改 ncol）或会话收尾时调用。

    ⚠ 整表清空而不是按 ctx 删一项：``id()`` 在对象销毁后可能被复用，
    只删一项会让「下一次运行恰好拿到同一个 id」的会话读到上一次的 COM 对象。
    """
    _WEATHER_SHEET_CACHE.clear()  # 见下方：键含 ctx/wb 身份，收尾整表清空

#: 零参天气刷新入口的宏名（由 ``core/template_patch.py`` 注入到模板的 JSA 宏里）。
#:
#: ⚠ 为什么必须是**零参**：宏里的天气运行器
#: ``WeatherByHeader_Engineering_CrossValidator(sheetName)`` 带参，而 COM 的
#: ``app.Run`` **只接受零参函数** ⇒ 带参的调不动 ⇒ 逐轮路径永远刷不到天气。
WEATHER_REFRESH_MACRO = "MF_RefreshWeather"

#: 天气表的**内容指纹关键词**（与宏侧 ``MF_IsAuxSheet`` 同口径：命中 ≥2 个）
_WEATHER_KEYWORDS = ("天气", "气温", "城市", "降水量", "风速", "日照")


def _is_weather_header(values: list[Any]) -> bool:
    hits = 0
    for v in values:
        s = str(v or "")
        if any(k in s for k in _WEATHER_KEYWORDS):
            hits += 1
    return hits >= 2


def _com_row(ws, row: int, ncol: int) -> list[Any]:
    """整行读（一次 Range ⇒ 列表）；失败返回空表。

    ⚠ **形状陷阱（2026-10-22 实测踩过）**：``Range(行,1)-(行,n)`` 的 ``Value2`` 返回
    **1×N 二维数组**（不是 N×1，也不是一维）⇒ 直接展平会把 N 个值压成 1 个 ⇒
    指纹永远匹配不上 ⇒ 「工作簿里没有天气表」。
    ⇒ 展平口径**统一到** ``core/com_support.py::com_flat_block``（**单一事实源**，
    2026-10-23 收口：此前本模块与 ``core/chart_rows.py`` 各存一份**逐字等价**的实现，
    修一处漏一处不会有任何告警 ⇒ 现在两处都改为委托）。
    """
    try:
        block = ws.Range(ws.Cells(row, 1), ws.Cells(row, ncol)).Value2
    except Exception:  # noqa: BLE001
        return []
    return com_flat_block(block)


def _com_write_row(ws, row: int, values: list[Any]) -> int:
    """把一行写回（只写有值的格；空值跳过 ⇒ 不覆盖用户自己的内容）。"""
    n = 0
    for i, v in enumerate(values, start=1):
        if v is None or v == "":
            continue
        try:
            ws.Cells(row, i).Value = v
            n += 1
        except Exception:  # noqa: BLE001
            continue
    return n


def _find_weather_sheet(ctx) -> tuple[str, Any, int] | None:
    """按**内容指纹**找天气表 ⇒ ``(表名, 表对象, 列数)``；找不到返回 None。

    指纹口径与宏侧 ``MF_IsAuxSheet`` 一致：行 1 命中天气关键词 ≥2。
    ⚠ 真实 COM 的 ``Range.Value2`` 对 1 行 N 列返回 **1×N 二维数组**
    ⇒ 展平必须按实际形状处理（见 :func:`_com_row`）。
    """
    wb = getattr(ctx, "wb", None)
    if wb is None:
        return None
    # 命中才缓存；开关关时这一层完全不参与（逐字等价）。
    if perf_switches.on("b2"):
        hit = _WEATHER_SHEET_CACHE.get((id(ctx), id(wb)))
        if hit is not None:
            return hit
    try:
        sheets = wb.Worksheets
    except Exception:  # noqa: BLE001
        return None
    for i in range(1, sheets.Count + 1):
        try:
            ws = sheets(i)
            name = str(ws.Name)
            used = ws.UsedRange
            ncol = (used.Column or 1) + (used.Columns.Count or 1) - 1
            hdr = _com_row(ws, 1, min(ncol, 60))
        except Exception:  # noqa: BLE001
            continue
        if _is_weather_header(hdr):
            result = (name, ws, ncol)
            if perf_switches.on("b2"):
                _WEATHER_SHEET_CACHE[(id(ctx), id(wb))] = result
            return result
    return None


def activate_weather_sheet(ctx) -> dict[str, Any]:
    """把**天气表**设为活动表（WPS 会话内）—— 跑宏前的**必要**准备。

    为什么必须（2026-10-23 真机实证 · 根因）
    -------------------------------------
    宏的天气步 ``WeatherByHeader_Engineering_CrossValidator()`` 内部走
    ``createSheetContext(STATE, undefined)`` ⇒ 取的是 ``app.ActiveSheet``；
    而 ``RunAllMacros`` 的天气步会**先恢复「宏启动时的活动表」**（位移步骤会
    激活各自的工作表）。⇒ **宏把天气写进「活动表」，而不是「天气表」**。

    实测（用户模板 · 真机探针）：
      · 模板 ``xl/workbook.xml`` 的 ``workbookView`` **没有 ``activeTab``**
        ⇒ WPS 打开后默认活动表 = 第 0 张（``地表垂直位移``）；
      · 宏的 ``_RunLog`` 逐行写「日期无效或超范围」共 **104 行**
        （= ``地表垂直位移`` 的数据行数），且**「API请求总数：0 次」**
        ⇒ 天气步遍历了错误的表，一次网络请求都没发；
      · 天气表行 2 因此只剩「城市 + 日期」，气温/天气/风速恒为空
        ⇒ 日报表外链 ``[4]天气查询!$C$2/$D$2/$E$2`` 读到的也是空 ⇒ 报告上天气恒 0。

    ⇒ 跑宏前把天气表激活，问题即解；本函数**只认内容指纹**，不认表名
    ⇒ 用户把表改名也能认出来。

    :return: ``{"activated": bool, "sheet": 表名, "candidates": [...], "skipped": [...]}``
    """
    out: dict[str, Any] = {"activated": False, "sheet": "", "candidates": [],
                           "skipped": []}
    wb = getattr(ctx, "wb", None)
    if wb is None:
        out["skipped"].append("没有工作簿")
        return out
    try:
        chosen, candidates = detect_weather_sheet_candidates(wb)
    except Exception as exc:  # noqa: BLE001
        out["skipped"].append("识别天气表失败：%r" % (exc,))
        return out
    out["candidates"] = [nm for nm, _ in (candidates or [])]
    if not chosen:
        out["skipped"].append("工作簿里没有天气表（按内容指纹认不出）")
        return out
    if len(candidates or []) > 1:
        out["skipped"].append("天气表指纹歧义：%d 张结构相同（%s），已选用「%s」"
                              % (len(candidates), "、".join(out["candidates"]), chosen))
    try:
        wb.Worksheets(chosen).Activate()
    except Exception as exc:  # noqa: BLE001
        out["skipped"].append("激活天气表「%s」失败：%r" % (chosen, exc))
        return out
    out["activated"] = True
    out["sheet"] = chosen
    return out


def set_weather_date(ctx, date_str: str) -> dict[str, Any]:
    """把**本轮日期**写进天气表第 2 行的日期格（宏按那一行的日期去查天气）。

    为什么必须由 exe 写（2026-10-23 实测）
    --------------------------------------
    · 宏的天气步**只读**日期格（``parseExcelDate(ctx.data[r][ctx.colIdx["DATE"]])``），
      **从不写**它（``WRITE_FIELD_CONFIG`` 里没有 DATE）⇒ 天气表里的日期是**输入**；
    · 逐轮宏（``MF_AppendNextDateColumn``）只给**监测表**追加日期列
      （天气表是辅助表，被 ``MF_IsAuxSheet`` 跳过）⇒ 天气表日期**不会自动前进**；
    ⇒ 逐轮每轮必须先把日期写对，再让宏去查。

    ⚠ 两条纪律：
    ① **先试** ``core/weather_align.align_weather_date``（改上游输入格、保住公式）——
       直接写本函数会**毁掉**日期格那条公式；
    ② 写了就写**整数序列号**（``core.date_conv.date_serial``）并补 ``NumberFormat``：
       写 `datetime` 会被 WPS 按 UTC 存成「前一天 16:00」⇒ 取数偏一天（陷阱 A29）。

    【剩余②】走到这里说明链**认不出来**（``mode="none"``）⇒ 这一写是用客户表的
    递轮换本期取数日期对上。为何**不"写完自动还原"**（我一度要做的那个更漂亮版本，被一条
    数据流事实否掉）：``sync_weather_row`` 回写的是**整行**、日期格自己也在其中 ⇒ 提前还原
    会把**报告那一行的日期**带回链上的旧值（模板保住了、产出错了 ⇒ 比原缺陷更糟）；完整
    推演与普查读数见陷阱清单 **A30** 。
    ⇒ 本轮只把代价变成**可审计**：覆盖前把原公式抄进返回值，由调用侧留痕并告诉用户怎么填回。

    :return: ``{"written": bool, "sheet": 表名, "col": 列号, "skipped": [...],
                "value": 写入的原样, "overwrote_formula": 被覆盖掉的公式（不是公式⇒空串）,
                "overwrote_at": "表名!行2列N"}``
    """
    out: dict[str, Any] = {"written": False, "sheet": "", "col": 0, "skipped": [], "value": None,
                           "overwrote_formula": "", "overwrote_at": ""}
    found = _find_weather_sheet(ctx)
    if not found:
        out["skipped"].append("工作簿里没有天气表（按内容指纹认不出）")
        return out
    name, ws, ncol = found
    out["sheet"] = name
    col = date_column_index(_com_row(ws, 1, min(ncol, 60)))
    if not col:
        out["skipped"].append("天气表里找不到日期列（行1 无「日期」表头）")
        return out
    out["col"] = col
    try:
        y, m, d = (int(x) for x in str(date_str).strip().split("-")[:3])
        value: object = date_serial(datetime.date(y, m, d))
    except Exception:  # noqa: BLE001 - 解析不了就写原字符串（宏侧能解析 ISO 串）
        value = str(date_str).strip()
    out["value"] = value
    # 【剩余②】**覆盖前先把这一格原本的公式抄下来**（一次 COM 读，不改任何值）。
    # 读不到就当没有：这一格本来就是常量时不该报"毁掉公式"，而读失败也不该挡住写值
    # —— 写值失败另有兜底，这里的职责只是让"万一毁掉"这件事**留下还原凭据**。
    try:
        _prev = str(getattr(ws.Cells(2, col), "Formula", "") or "").strip()
    except Exception:  # noqa: BLE001 - 取证读失败不影响主动作（见上方注释）
        _prev = ""
    if _prev.startswith("="):
        out["overwrote_formula"] = _prev
        out["overwrote_at"] = "%s!行2列%d" % (name, col)
    try:
        ws.Cells(2, col).Value = value
    except Exception as exc:  # noqa: BLE001
        # 退到 ISO 字符串（宏的 parseExcelDate 认 ISO 格式）
        try:
            ws.Cells(2, col).Value = str(date_str).strip()
            out["value"] = str(date_str).strip()
        except Exception as exc2:  # noqa: BLE001
            out["skipped"].append("写日期失败：%r / %r" % (exc, exc2))
            return out
    if isinstance(out["value"], int):
        # 写了编号 ⇒ 补日期格式（宏的 [TZFIX-BATCH-V1] 同一收尾），否则用户看到的是 46327
        try:
            ws.Cells(2, col).NumberFormat = "yyyy-mm-dd"
        except Exception:  # noqa: BLE001 - 格式失败不影响值
            pass
    out["written"] = True
    return out


#: 天气值里的**无效占位**（宏判「日期无效或超范围」时写的就是它们）。
#:
#: ⚠ 这份清单是**判据口径的唯一事实源**：2026-10-23 真机实证，宏在
#: 「日期超出历史窗口」时会把天气/气温/风速三格写成 ``N/A``
#: ⇒ 报告上出现 ``N/A``（而不是 0）⇒ **这是「宏执行了但没取到数」的信号**。
#: 早期验收口径把 ``N/A`` 当成「机制已生效、可接受」⇒ **等于放行了一个已修的缺陷**
#: （当时「单趟首期天气 N/A」其实已被窗口放宽修好，却被误登记成「已知未修」）。
#: ⇒ 现在统一：**出现这些占位即判失败**。
#:
#: 【2026-10-24 · U1 真机取证 · 删掉 "0" / "0.0"】
#: ------------------------------------------------------
#: 原清单含 ``"0"`` / ``"0.0"``，且数值 0 一律判「不是真实天气」，理由写的是
#: 「宏的空/失败态写 0」。**真机实测证明这条假设不成立**：
#:   · 失败态（日期超范围）写的是 ``N/A``，**从不写 0**；
#:   · 失败态还会**保留上一期的旧值**（三格原封不动）⇒ 见
#:     :func:`weather_fetch_verdict` 读「日志」列拿权威结论；
#:   · 合法天气里**确实会出现 0**：降雪量 ``'0.0 cm'``、紫外线 ``11.0``、
#:     湿度 ``0.88``、降水概率 ``0.99``（实测值）⇒ 0℃ / 0 km/h 是常态。
#: ⇒ 留着「0 = 失败」这条**无据**规则，只会把**合法天气误杀** ⇒ 天气栏写不进
#:   日报表（报告缺天气）⇒ 删掉。
WEATHER_PLACEHOLDERS = ("N/A", "NA", "无数据", "未知", "无", "", "日期无效或超范围")

def weather_value_is_real(value: Any) -> bool:
    """这一格是不是**真实天气值**（不是 ``N/A`` / 空 / 「无数据」这类占位）。

    为什么单独一个函数（2026-10-23）
    ------------------------------
    「天气栏有没有真值」的判据此前散落在一次性验收脚本里，且口径不一致
    （有的把 ``N/A`` 当可接受）⇒ **放行了一个已修的缺陷**。
    ⇒ 收进 ``core``（生产模块）作**唯一事实源**，exe / 测试 / 验收脚本共用。

    :param value: 单元格的值（字符串或数值）
    :return: True 表示这是真实天气值
    """
    if value is None:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # 【2026-10-24 · U1 真机取证】**数值 0 是合法天气**（0℃ / 0 km/h /
        # 湿度 0.88 / 降水概率 0.99 …实测值）；失败态写的是 ``N/A``，**从不写 0**
        # ⇒ 「数值 0 = 失败态」是无据假设，只会**误杀合法天气** ⇒ 判为真实。
        return True
    text = str(value).strip()
    if not text:
        return False
    if text in WEATHER_PLACEHOLDERS:
        return False
    # 「异常:xxx」「未知xxx」这类也要拒
    if text.startswith("异常") or text.startswith("未知"):
        return False
    return True


def weather_row_is_real(values: list[Any]) -> bool:
    """天气三格（**天气 / 气温 / 风速**）里**至少两格**是真实值 ⇒ 这一期算取到了天气。

    口径与真机一致：三个字段任意一个可能因厂商字段缺失而空
    （如 archive 端点不含降水概率/UV）⇒ 要求「至少两格」。

    :param values: 天气三格的**值**（顺序：天气、气温、风速）
    :return: True 表示这一期取到了真实天气
    """
    picked = [v for v in list(values)[:3] if weather_value_is_real(v)]
    return len(picked) >= 2


def sync_weather_row(ctx) -> dict[str, Any]:
    """把「天气查询」当天的数据**回写**到用户实际在用的那张表（WPS 会话内）。

    :return: ``{"written": 格数, "source": 源表名, "target": 目标表名,
               "skipped": [...], "checked": bool, "placeholders": bool,
               "reason": str, "stale": bool, "logColumn": bool}``

    ``checked`` / ``placeholders``（2026-10-23 · F1）
    ----------------------------------------------
    调用方据此判断「天气**真的**取到了没有」：

    · ``checked=True`` 且 ``placeholders=False`` ⇒ 取到了真实天气；
    · ``placeholders=True`` ⇒ 宏只写到了**占位符**（``N/A``）⇒ 天气**没到手**
      ⇒ 旧口径（判"非空"）会把 ``N/A`` 当真数据回写 ⇒ 报告封面显示 N/A 而程序
      报"完成" ⇒ **静默假绿**。现在**如实标出**并交由调用方告知用户。

    ``reason`` / ``stale`` / ``logColumn``（2026-10-24 · U1）
    -----------------------------------------------------------
    · ``reason``：失败原因（取自天气表**「日志」列**的原文，如「日期无效或超范围」）；
    · ``stale``：失败时三格**留着上一期的旧值**（真机实证）⇒ **不得回写**；
    · ``logColumn``：这张表**有没有**「日志」列（没有 ⇒ 退回占位符判据，不猜）。
    """
    out: dict[str, Any] = {"written": 0, "source": "", "target": "", "skipped": [],
                           "checked": False, "placeholders": False,
                           # 【2026-10-24 · U1】失败原因（取自天气表「日志」列）
                           # 与「失败时三格留着旧值」的标记 ⇒ 调用方可如实告知用户。
                           "reason": "", "stale": False, "logColumn": False,
                           # 给用户看的话（**单一事实源**：core 造，调用方不自己编）
                           "message": ""}
    wb = getattr(ctx, "wb", None)
    if wb is None:
        out["skipped"].append("没有工作簿")
        return out
    try:
        sheets = wb.Worksheets
    except Exception as exc:  # noqa: BLE001
        out["skipped"].append("取工作表集合失败：%r" % (exc,))
        return out

    # ① 找「宏写的那张」：优先按**表名**「天气查询」，否则按内容指纹
    names = []
    try:
        for i in range(1, sheets.Count + 1):
            names.append(str(sheets(i).Name))
    except Exception as exc:  # noqa: BLE001
        out["skipped"].append("列工作表失败：%r" % (exc,))
        return out
    candidates = []
    for nm in names:
        try:
            ws = sheets(nm)
            used = ws.UsedRange
            ncol = (used.Column or 1) + (used.Columns.Count or 1) - 1
            hdr = _com_row(ws, 1, min(ncol, 60))
        except Exception:  # noqa: BLE001
            continue
        if _is_weather_header(hdr):
            candidates.append((nm, ws, ncol, hdr))
    if not candidates:
        out["skipped"].append("工作簿里没有天气表")
        return out

    src = None
    for item in candidates:
        if item[0] == "天气查询":
            src = item
            break
    if src is None:
        # 没有标准名那张 ⇒ 用**有数据**的那张（行 2 非空）作源
        for item in candidates:
            row2 = _com_row(item[1], 2, item[2])
            if any(v not in (None, "") for v in row2[1:4]):
                src = item
                break
    if src is None:
        out["skipped"].append("没有可用的天气数据源")
        return out
    out["source"] = src[0]

    src_row = _com_row(src[1], 2, src[2])
    # 🔴 **必须用天气值判据**（``weather_row_is_real``），不能用"非空"判定。
    #   宏在「日期超出历史窗口 / API 请求失败」时写的是字符串 ``"N/A"``，
    #   而 ``"N/A" not in (None, "")`` 为 **True** ⇒ 旧口径把 N/A 当成真实天气
    #   ⇒ 回写进用户表 ⇒ 日报表封面显示 N/A，而运行结果报"完成"、日志无告警
    #   （2026-10-23 开发者视角审查抓到的真缺陷 F1：判据只接进了测试、没接进生产）。
    out["checked"] = True
    # 【2026-10-24 · U1】**先看宏自己写的结论**（天气表「日志」列）：
    #   失败态（日期无效/超范围）时宏**不清空**三格 ⇒ 三格里留着**上一期**的
    #   真实天气 ⇒ 任何「看三格像不像真值」的判据都会把**上一期的天气**当成本期的
    #   ⇒ 回写进用户表 ⇒ 日报表上出现上一期的天气（静默错数据）。
    #   ⇒ 日志列写明失败时：**判失败 + 绝不回写**。
    _verdict = weather_fetch_verdict(src[3], src_row)
    out["logColumn"] = bool(_verdict.get("available"))
    if _verdict.get("ok") is False:
        out["placeholders"] = True
        out["reason"] = _verdict.get("note") or ""
        out["stale"] = bool(_verdict.get("stale"))
        out["message"] = weather_failure_message(out["reason"], stale=out["stale"])
        out["skipped"].append(
            "「%s」天气表的日志列写明「%s」⇒ 宏**没取到**天气"
            "（此时三格里留着上一期的旧值，**不回写**，免得把上一期天气当本期）"
            % (src[0], _verdict.get("note") or "（无说明）"))
        return out
    if not weather_row_is_real(list(src_row[2:5])):
        out["skipped"].append(
            "「%s」第 2 行没有**真实**天气值（占位/空：%r）"
            "⇒ 宏没取到天气（API 不可达 / 日期超出历史窗口 / 厂商字段缺失）"
            % (src[0], list(src_row[2:5])))
        out["placeholders"] = True
        out["reason"] = "天气三格是占位符/空"
        out["message"] = weather_failure_message()
        return out

    # ② 找「用户实际在用的那张」：其余候选里，**行 2 有城市/日期**的那张
    target = None
    for item in candidates:
        if item[0] == src[0]:
            continue
        row2 = _com_row(item[1], 2, item[2])
        if any(v not in (None, "") for v in row2[0:2]):
            target = item
            break
    if target is None:
        out["skipped"].append("只找到一张天气表（宏写的就是用户读的那张？）⇒ 无需回写")
        return out
    out["target"] = target[0]
    out["written"] = _com_write_row(target[1], 2, src_row)
    return out
