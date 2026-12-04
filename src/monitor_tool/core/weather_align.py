"""天气**取数日期**对齐到本期新增列（A-17 的修法，2026-11-03 §186 立项）。

要修的是什么（一手证据 = 开发日志 §185 与 `logs/_tmp/_s185_a17_*.txt`）
--------------------------------------------------------------------------
宏的天气步按「天气表第 2 行日期格**当时求到的值**」去查天气，而这一格在真实模板里
**不是常量，是一条公式链**：

    天气查询!B2  =  =垂直位移!MU1
    垂直位移!MU1 =  =NJ2          （NJ1 表头 = 「本次时间」）
    垂直位移!NJ2 =  =NI2+1        （NI1 表头 = 「上次时间」，NI2 是**常量**）

⇒ 取数日期 = 「上次时间」+ 步长，**与宏这次往数据区插入的那一列没有任何因果绑定**。
而宏期 `initRuntimeEnvironment` 把计算切成 MANUAL（恢复 AUTO 在天气运行器的 `finally`）
⇒ `processRows` 用 Value2 读到的还是**上一次重算**留下的缓存值。
真机实测（§185）：正常每日一跑也会 新增列 11-03 / 取数 11-02 ⇒ **每天都差一期**。

修法（本模块只有一条动作）
--------------------------
**改上游输入格，不碰那条公式**：把链尾那一格常量（NI2）写成
``序列号(本期日期) − 步长``，再显式重算一次 ⇒ `B2` 自然求到本期日期 ⇒ 宏随后取对的那一天。

* ⚠ **写整数序列号，绝不写 `datetime`**（§185 又踩一次：写 datetime 被 WPS 按 UTC
  存成「前一天 16:00」⇒ 取数再偏一天），口径单源 = ``core/column_insert.date_serial``；
* ⚠ **不许覆盖 `B2` 的公式**（那是 `set_weather_date` 的老动作，会把这张表永久改成常量；
  普查 316 份里已有 25 份是常量 ⇒ 那批只能继续走常量分支，见 :func:`resolve_date_chain` 的
  ``mode="constant"``）；
* 链解析不出来（跨表名找不到 / 公式形状不认识 / 超过跳数上限 / 循环引用）⇒
  **显式返回原因**，调用侧保持今天的行为并留痕 —— 绝不"猜一个格子"去写。

顺序要求
--------
必须在**宏跑完之后**、`sync_weather_row`（天气回写）与日报表联动刷新**之前**：
对齐后还要再调一次零参 ``MF_RefreshWeather``，回写与 PDF 才拿得到对的这一天。
"""
from __future__ import annotations

import datetime
import re
from collections.abc import Callable
from typing import Any

from monitor_tool.core.column_ref import col_index
from monitor_tool.core.date_conv import date_serial, serial_date
from monitor_tool.core.sampling_wiring import date_run_columns_of
from monitor_tool.core.weather_sync import _com_row, _find_weather_sheet, date_column_index

#: 链的最大跳数（真机观测到的真实链是 3 跳：B2 → MU1 → NJ2 → NI2）。
#: 上限存在只是为了**不漫游**：超了就直接放弃并说明，而不是继续猜。
MAX_HOPS = 4

#: `=表名!AB12` / `='表 名'!$AB$12` / `=AB12+1`（同表引用）都支持；
#: **列字母只认大写**（台账 N11 的口径：识别侧不忽略大小写，小写引用不当公式引用解析）。
_REF_SHEET = re.compile(
    r"^=?\s*(?:'(?P<qsheet>[^']+)'|(?P<sheet>[^!\s+*/^()'&=]+))!\$?(?P<col>[A-Z]{1,3})"
    r"\$?(?P<row>\d{1,7})(?:\s*(?P<sign>[+-])\s*(?P<off>\d+(?:\.\d+)?))?\s*$")
_REF_LOCAL = re.compile(
    r"^=?\s*\$?(?P<col>[A-Z]{1,3})\$?(?P<row>\d{1,7})"
    r"(?:\s*(?P<sign>[+-])\s*(?P<off>\d+(?:\.\d+)?))?\s*$")


def _parse_ref(formula: str, cur_sheet: str) -> tuple[str, int, int, int] | None:
    """公式 → ``(表名, 行, 列, 数值偏移)``；形状不认识 ⇒ ``None``（**不猜**）。"""
    f = str(formula or "").strip()
    if not f.startswith("="):
        return None
    m = _REF_SHEET.match(f)
    sheet = cur_sheet
    if m:
        sheet = (m.group("qsheet") or m.group("sheet") or cur_sheet).strip()
    else:
        m = _REF_LOCAL.match(f)
        if not m:
            return None
    col = col_index(m.group("col"))
    if col < 1:
        return None
    off = 0
    if m.group("off"):
        off = int(float(m.group("off")))
        if m.group("sign") == "-":
            off = -off
    return sheet, int(m.group("row")), col, off


def resolve_date_chain(ctx: Any, *, max_hops: int = MAX_HOPS) -> dict[str, Any]:
    """从天气表第 2 行的日期格出发，顺着引用走到**可写的常量格**。

    :return: ``{"mode": "chain"|"constant"|"none", "reason", "sheet", "col", "formula",
                "current": date|None, "write": {"sheet","row","col","label"}, "step": int,
                "hops": [引用经过的格子]}``

    * ``mode="chain"``：日期格是公式 ⇒ 要写的是链尾常量格（保住公式）；
    * ``mode="constant"``：日期格本身就是常量（被历史 ``set_weather_date`` 改写过的那批）
      ⇒ 可写格就是它自己；
    * ``mode="none"``：认不出来 ⇒ ``reason`` 说明卡在第几跳，调用侧**不得**继续动手。
    """
    out: dict[str, Any] = {"mode": "none", "reason": "", "sheet": "", "col": 0,
                           "formula": "", "current": None,
                           "write": {"sheet": "", "row": 0, "col": 0, "label": ""},
                           "step": 0, "hops": []}
    found = _find_weather_sheet(ctx)
    if not found:
        out["reason"] = "工作簿里没有天气表（按内容指纹认不出）"
        return out
    name, ws, ncol = found
    col = date_column_index(_com_row(ws, 1, min(ncol, 60)))
    if not col:
        out["reason"] = "天气表里找不到日期列（行1 无「日期」表头）"
        return out
    out["sheet"], out["col"] = name, col
    wb = getattr(ctx, "wb", None)
    if wb is None:
        out["reason"] = "没有工作簿对象"
        return out

    sheet_name, row, step = name, 2, 0
    seen: set[tuple[str, int, int]] = set()
    hops: list[str] = []
    cur_ws = ws
    for hop in range(max_hops + 1):
        key = (sheet_name, row, col)
        if key in seen:
            out["reason"] = "引用链出现循环（第 %d 跳回到 %s）" % (hop, key)
            return out
        seen.add(key)
        try:
            cell = cur_ws.Cells(row, col)
            formula = str(getattr(cell, "Formula", "") or "")
            value = getattr(cell, "Value2", None)
        except Exception as exc:
            out["reason"] = "第 %d 跳读格失败：%r" % (hop, exc)
            return out
        if hop == 0:
            out["formula"] = formula
            out["current"] = serial_date(value)
        if not formula.startswith("="):
            out["mode"] = "constant" if hop == 0 else "chain"
            out["step"] = step
            out["write"] = {"sheet": sheet_name, "row": row, "col": col,
                            "label": "%s!行%d列%d" % (sheet_name, row, col)}
            out["hops"] = hops
            return out
        nxt = _parse_ref(formula, sheet_name)
        if not nxt:
            out["reason"] = ("第 %d 跳的引用形状不认识（%s!行%d列%d = %r）"
                             % (hop, sheet_name, row, col, formula[:60]))
            return out
        nsheet, nrow, ncol_i, off = nxt
        hops.append("%s!行%d列%d%s" % (sheet_name, row, col,
                                      ("%+d" % off) if off else ""))
        step += off
        sheet_name, row, col = nsheet, nrow, ncol_i
        try:
            cur_ws = wb.Worksheets(nsheet)
        except Exception as exc:
            out["reason"] = "第 %d 跳引用的表「%s」取不到：%r" % (hop + 1, nsheet, exc)
            return out
    out["reason"] = "引用链超过 %d 跳上限（不漫游）" % max_hops
    return out


def as_date(value: Any) -> datetime.date | None:
    """把「本轮日期」的各种写法（ISO 串 / 带时间的串 / date / datetime / 序列号）归一成 `date`。

    ⚠ 为什么要把**日期部分单独切出来**：逐轮路径传进来的可能是宏返回值
    ``"2026-11-03 00:00:00"``（pywin32 把日期格读成 time 对象再 `str()`）
    ⇒ 直接按 ``-`` 切第三段会撞上 ``"03 00:00:00"`` ⇒ ``int()`` 失败 ⇒ 整条对齐白做。
    """
    if isinstance(value, str):
        head = value.strip().split()[0] if value.strip() else ""
        try:
            y, m, d = (int(x) for x in head.split("-")[:3])
            return datetime.date(y, m, d)
        except Exception:
            return None
    return serial_date(value)


def newest_column_date(ctx: Any) -> datetime.date | None:
    """本期**新增列**的日期 = 各监测表行 1「首段连续日期列」最右那一格的日期，取全局最大。

    列定位复用 :func:`monitor_tool.core.sampling_wiring.date_run_columns_of`
    （与宏 ``MF_DetectSheet.appendCol`` 同源的**唯一**判据）⇒ 本函数不自写第二份连续段判定。
    读不到 ⇒ ``None``（调用侧必须显式跳过，不许拿"今天"顶替 —— 那正是 A-17 的病灶）。
    """
    wb = getattr(ctx, "wb", None)
    if wb is None:
        return None
    best: datetime.date | None = None
    try:
        sheets = wb.Worksheets
        count = sheets.Count
    except Exception:
        return None
    for i in range(1, count + 1):
        try:
            ws = sheets(i)
            cols = date_run_columns_of(ws)
            if not cols:
                continue
            d = serial_date(ws.Cells(1, cols[-1]).Value2)
        except Exception:
            continue
        if d and (best is None or d > best):
            best = d
    return best


def weather_row_date(ctx: Any) -> datetime.date | None:
    """天气表第 2 行「日期」格的**当前值**（= 报告上写的那一天，也是宏实际取数的那一天）。

    为什么用这一格而不是 ``B2`` 链的求值：宏跑完时 `restoreRuntimeEnvironment` 会把
    计算切回 AUTO 并整表重算 ⇒ `B2` 已经"追上"本期日期，**但天气行里装的可能还是上一趟
    那一天的数**（§186 实测：`B2` 已是 11-03、天气行还是 08-09）⇒ 判断"要不要重取"
    只能看**行里的日期**，不能看链的当前求值。
    """
    found = _find_weather_sheet(ctx)
    if not found:
        return None
    _name, ws, ncol = found
    col = date_column_index(_com_row(ws, 1, min(ncol, 60)))
    if not col:
        return None
    try:
        return serial_date(ws.Cells(2, col).Value2)
    except Exception:
        return None


def align_weather_date(ctx: Any, target: Any, *,
                       chain: dict[str, Any] | None = None,
                       force: bool = False,
                       safe_op: Callable[..., Any] | None = None,
                       main_hwnd: Any = None,
                       pid_set: Any = None) -> dict[str, Any]:
    """把天气取数日期对齐到 ``target``（本期新增列那一天），**不覆盖日期格的公式**。

    :param target: 本期日期（ISO 串 / date / 序列号）。
    :param chain: 已经算好的链（省一次读）；缺省时内部自取 :func:`resolve_date_chain`。
    :param force: ``True`` ⇒ 即使链现在**求值已等于** target 也照写上游格并重算一次。

        ⚠ 为什么需要它（§186 真机实测）：宏跑完 `restoreRuntimeEnvironment` 会把计算切回
        AUTO 并整表重算 ⇒ `B2` 已经"追上"本期日期，但**天气行里装的是上一趟那天的数**
        ⇒ 只看链的求值会误判成"已同源"而跳过 ⇒ 缺陷照旧。调用侧应当先比
        :func:`weather_row_date` 与本期日期，不等就 ``force=True`` 重取。

    :param safe_op: COM 护栏（生产传 ``wps_com._safe_com_op``）；缺省直连调用（单测用假对象）。
    :return: ``{"attempted", "changed", "already", "mode", "before", "after", "target",
                "label", "written", "reason"}`` —— **任何不动手的分支都必须带 reason**
                （静默跳过 = 本仓红线「不许静默假绿」）。
                调用侧按**机器可读字段**分派（``changed`` / ``already``），
                **不许**拿 ``reason`` 的中文措辞做判定。
    """
    ch = chain or resolve_date_chain(ctx)
    out: dict[str, Any] = {"attempted": False, "changed": False, "already": False,
                           "mode": ch.get("mode"),
                           "before": ch.get("current"), "after": ch.get("current"),
                           "target": None, "label": ch.get("write", {}).get("label", ""),
                           "written": 0, "reason": ch.get("reason", "")}
    td = as_date(target)
    if td is None:
        out["reason"] = "目标日期解析不出来（%r）" % (target,)
        return out
    out["target"] = td
    out["attempted"] = True
    if ch.get("mode") == "none":
        return out
    before = ch.get("current")
    if before == td and not force:
        out["already"] = True
        out["reason"] = "已同源（一字不写，不重算）"
        return out

    wb = getattr(ctx, "wb", None)
    if wb is None:
        out["reason"] = "没有工作簿对象"
        return out
    w = ch["write"]
    step = int(ch.get("step") or 0)
    value = date_serial(td) - step
    try:
        cell = wb.Worksheets(w["sheet"]).Cells(w["row"], w["col"])
        cell.Value = int(value)
        try:
            cell.NumberFormat = "yyyy-mm-dd"
        except Exception:
            pass
        out["written"] = 1
    except Exception as exc:
        out["reason"] = "写上游输入格失败：%r" % (exc,)
        out["label"] = w.get("label", "")
        return out

    app = getattr(ctx, "app", None)
    if app is not None:
        try:
            if safe_op is not None:
                safe_op(app.Calculate, main_hwnd=main_hwnd, pid_set=pid_set)
            else:
                app.Calculate()
        except Exception as exc:
            out["reason"] = "写完了但重算失败：%r（取数日期可能仍未生效）" % (exc,)

    try:
        found2 = _find_weather_sheet(ctx)
        if not found2:
            out["reason"] = (out.get("reason") or "") + " 复核读回时认不出天气表"
            return out
        _nm, ws2, ncol2 = found2
        col2 = date_column_index(_com_row(ws2, 1, min(ncol2, 60)))
        out["after"] = serial_date(ws2.Cells(2, col2).Value2)
        out["label"] = w.get("label", "")
    except Exception as exc:
        out["reason"] = (out.get("reason") or "") + " 复核读回失败：%r" % (exc,)
        return out
    out["changed"] = (out["after"] == td)
    if not out["changed"]:
        # ⚠ **追加**而不是覆盖：上面若已记过「重算失败」，那条信息更靠近根因，不能被冲掉
        _extra = ("写完并重算后仍不等（实际 %s ≠ 目标 %s）" % (out["after"], td))
        out["reason"] = (out["reason"] + "；" + _extra) if out["reason"] else _extra
    return out


def apply_after_macro(ctx: Any, *, safe_op: Callable[..., Any] | None = None,
                      main_hwnd: Any = None, pid_set: Any = None,
                      refresh: Callable[[], bool] | None = None,
                      say: Callable[[str], Any] | None = None,
                      log: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """**单趟路径宏跑完之后**的那一步：把天气对齐到本期、再重取一次。

    为什么需要它（§186 真机两次实测）
    --------------------------------
    * 宏内的天气步读的是宏期缓存（旧日期）⇒ 报告会拿上一趟那天的天气；
    * 宏跑完 `restoreRuntimeEnvironment` 切回 AUTO 整表重算 ⇒ `B2`（同时就是天气行
      「日期」那一格）**已经"追上"** 本期日期，而天气行里的数还是旧的、缓存新键也还是
      旧日期 ⇒ **任何"看某一格当前求值"的闸门都会误判成已同源**。
    ⇒ 唯一可信的闸门是「本期新增列日期」本身：拿到就对齐 + 重取（幂等），拿不到才跳过。

    :param refresh: 重取天气的回调（生产传 ``run_macro_robust(..., MF_RefreshWeather, ...)``
        的闭包）；返回 ``False`` ⇒ 只留痕不抛错。**传 ``None`` = 另有取数通道**
        （软件侧接管会整行覆盖天气行）⇒ 只做日期对齐、不调宏（§293 省一次网络往返）。
    :param say: 面向用户的提示通道（生产传 ``print``）。
    :param log: 持久化留痕通道（生产传 ``_disk_log``）。
    :return: ``{"target", "row", "aligned", "refreshed", "reason"}`` —— **跳过也有 reason**。
    """
    def _say(msg: str) -> None:
        if say is not None:
            try:
                say(msg)
            except Exception:
                pass

    def _log(msg: str) -> None:
        if log is not None:
            try:
                log(msg)
            except Exception:
                pass

    out: dict[str, Any] = {"target": None, "row": None, "aligned": False,
                           "refreshed": False, "reason": ""}
    target = newest_column_date(ctx)
    out["target"] = target
    if target is None:
        out["reason"] = "读不到本期新增列日期"
        _log("! 天气日期对齐：读不到本期新增列日期 ⇒ 本轮不接管（保持宏的取数结果）\n")
        return out
    row = weather_row_date(ctx)
    out["row"] = row
    al = align_weather_date(ctx, target, force=True, safe_op=safe_op,
                            main_hwnd=main_hwnd, pid_set=pid_set)
    out["aligned"] = bool(al.get("changed"))
    out["reason"] = str(al.get("reason") or "")
    if al.get("changed"):
        _say("天气取数日期已对齐到本期（%s，改上游输入格 %s，日期格公式未动）⇒ %s。"
             % (target, al.get("label"),
                "重取天气" if refresh is not None else "取数交由软件侧接管（跳过宏重取）"))
        _log("天气日期对齐：目标=%s（该格显示值 %s，宏内那一次取的是缓存里的旧日期）"
             "｜改上游输入格 %s｜模式=%s\n"
             % (target, row, al.get("label"), al.get("mode")))
        if refresh is not None:
            try:
                ok = bool(refresh())
            except Exception as exc:
                ok = False
                _log("! 天气重取阶段异常：%r（不影响本轮数据）\n" % (exc,))
            out["refreshed"] = ok
            if not ok:
                _log("! 天气日期已对齐但刷新宏未成功（不影响本轮数据）\n")
    else:
        _log("! 天气日期对齐未生效：%s（本轮保持宏的取数结果，不静默）\n"
             % (out["reason"] or al.get("mode")))
    return out

