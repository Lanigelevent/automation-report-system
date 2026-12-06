"""宏后**天气收尾**（§293 从 ``run_single`` 下沉）：对齐 → 接管 → 回写 → 复核 → 回落。

为什么要单独一个模块
--------------------
这段逻辑在单趟路径里夹在「时程源行同步」与「联动刷新日报表」之间，占 ``run_single``
近百行，而它自身有**一条独立的判定链**（取数日期对齐 / 软件侧接管覆盖 / 失败回落）。
受管模块（``run_single``）是风险集中点、预算只减不增 ⇒ 把这条链整体下沉到这里，
主链路只留一次调用；判定链的每一格都能在 ``tests/test_weather_date_align.py`` 里
用假 ctx 直接跑（不碰 WPS）。

顺序为什么不能动
----------------
* **对齐**必须在「回写」与日报表联动刷新之前：日报表刷新时才会把天气取走；
* **接管**写早了会被对齐覆盖，写晚了日报表已经把 ``N/A`` 取走；
* **回写**是兜底（宏把天气写进了另一张同构表时把那一行搬过来）；
* **复核**是第二道闸（回写可能没跑），只看产物里用户真正会看到的那几格；
* **回落**必须在复核之后：只有"软件侧确实没取到"才允许再花约 5s 跑一次宏。

⚠ 全部失败路径**只降级、必留痕**：天气取不到不许让整轮失败，但也绝不能用上一期的
旧值冒充本期（``weather_ok=False`` 会一路传到结果与界面）。
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from monitor_tool.core.sheet_sync import run_macro_robust
from monitor_tool.core.template_recog import detect_weather_sheet
from monitor_tool.core.weather_align import apply_after_macro, newest_column_date, weather_row_date
from monitor_tool.core.weather_cache import prune_failed_weather_cache
from monitor_tool.core.weather_sync import (
    WEATHER_REFRESH_MACRO,
    _com_row,
    sync_weather_row,
    weather_conclusion,
    weather_failure_message,
)
from monitor_tool.core.weather_takeover import apply_write as _weather_apply_write
from monitor_tool.core.weather_takeover import plan_write as _weather_plan_write


def weather_refresh_decision(*, software_takeover: bool, weather_ok: Any) -> str:
    """宏后**天气取数**决策 —— 唯一判定源，调用方只按返回值执行。

    * ``"macro"``：没有软件侧接管 ⇒ 对齐之后照老路调宏重取（那是唯一取数通道）；
    * ``"skip"``：软件侧接管在场 ⇒ **跳过**那次宏重取 —— 接管随后用软件取数整行覆盖
      18 格，宏这次的结果本来就会被丢掉，而它真机实测要 4.6s（又一次网络往返）；
    * ``"fallback"``：接管在场但**判据已判失败**（``weather_ok is False``）⇒ 回落调宏重取。

    ⚠ ``weather_ok is None`` = 还没判 ⇒ **不算失败**（不许因为"没读到"就多跑一次
      约 5s 的宏）。这一格是"省时间"与"不静默旧值"之间的分界，用行为用例钉住。
    """
    if not software_takeover:
        return "macro"
    if weather_ok is False:
        return "fallback"
    return "skip"


def _refresh_weather_macro(ctx: Any) -> bool:
    """按**本期**日期重取一次天气（零参宏入口；失败只降级，不抛）。"""
    return run_macro_robust(ctx.app, ctx.wb, ctx.template_path,
                            WEATHER_REFRESH_MACRO,
                            ctx.main_hwnd, ctx.pids, sleep=ctx.hooks.sleep)


def read_weather_verdict(ctx: Any, *, say: Callable[[str], Any] | None = None,
                         log: Callable[[str], Any] | None = None) -> tuple[Any, str | None]:
    """**独立复核**天气三格 ⇒ ``(ok, message)``；读不到 ⇒ ``(None, None)``。

    为什么要复核：回写路径可能**根本没跑**（只有一张天气表 ⇒ 早退）⇒ 那时天气栏到底
    有没有数就没人管了。判据先读「日志」列（宏自己写的结论）——失败态下三格会**留着
    上一期的旧值**，只看三格会把上一期天气当本期。
    """
    def _say(msg: str) -> None:
        if say is not None:
            try:
                say(msg)
            except Exception:  # 打印回调坏了也不许影响主流程（同模块 docstring 的降级口径）
                pass

    def _log(msg: str) -> None:
        if log is not None:
            try:
                log(msg)
            except Exception:  # 写盘回调坏了也不许影响主流程（留痕失败优先于留痕完整）
                pass

    try:
        name = detect_weather_sheet(ctx.wb)
        if not name:
            return None, None
        sheet = ctx.wb.Worksheets(name)
        ncol = min(sheet.UsedRange.Columns.Count, 60)
        row = _com_row(sheet, 2, ncol)
        hdr = _com_row(sheet, 1, ncol)
        wc = weather_conclusion(hdr, row)
        if wc.get("message"):
            _say("! " + str(wc["message"]))
        return wc.get("ok"), (str(wc["message"]) if wc.get("message") else None)
    except Exception as exc:
        _log("! 天气复核异常：%r（主流程不受影响）\n" % (exc,))
        return None, None


def _takeover(ctx: Any, *, say: Callable[[str], Any], log: Callable[[str], Any]) -> None:
    """软件侧接管：按本期日期取数并**整行覆盖**天气行（失败只降级留痕）。"""
    fetch = getattr(ctx, "weather_fetch", None)
    if fetch is None:
        return
    try:
        day = newest_column_date(ctx)
        if day is None:
            log("! 天气接管：读不到本期新增列日期 ⇒ 本轮不接管（保持宏的取数结果）\n")
            return
        texts, note = fetch(day)
        if not texts:
            log("! 天气接管：%s ⇒ 一格不写（不拿上一期旧值冒充本期）\n" % (note,))
            return
        plan = _weather_plan_write(ctx, texts)
        res = _weather_apply_write(ctx, plan, say=say, log=log)
        log("天气接管：%s｜写 %d 格｜跳过 %d 条\n"
            % (note, res.get("written", 0), len(res.get("skipped") or [])))
        for s in (plan.get("skipped") or [])[:3]:
            log("! 天气接管计划：%s\n" % s)
        if res.get("overwrote_formulas"):
            for f in res["overwrote_formulas"][:3]:
                log("⚠ 天气接管覆盖了公式：%s（要还原把该格改回原公式）\n" % f)
    except Exception as exc:
        log("! 天气接管阶段异常：%r（主流程不受影响）\n" % (exc,))


def _sync_back(ctx: Any, *, say: Callable[[str], Any], log: Callable[[str], Any]) -> None:
    """兜底回写：宏把天气写进了**另一张**同构表时，把那一行搬到日报表指向的那张。"""
    try:
        ws = sync_weather_row(ctx)
        if ws.get("written"):
            say("天气回写：「%s」→ 用户表「%s」%d 格（报告上天气不再为空）。"
                % (ws.get("source"), ws.get("target"), ws["written"]))
        # 把「天气到底取到没有」**带进结果**：旧口径只判"非空" ⇒ 宏写的占位符（N/A）
        # 会被当真数据回写 ⇒ 日报表封面显示 N/A 而程序报"完成" = 静默假绿。
        if ws.get("placeholders"):
            ctx.result.weather_ok = False
            ctx.result.weather_note = str(
                ws.get("message") or weather_failure_message(
                    str(ws.get("reason") or ""), stale=bool(ws.get("stale"))))
            say("! " + ctx.result.weather_note)
        elif ws.get("checked"):
            ctx.result.weather_ok = True
        for s in (ws.get("skipped") or [])[:2]:
            log("! 天气回写：%s\n" % s)
    except Exception as exc:
        log("! 天气回写阶段异常：%r（主流程不受影响）\n" % (exc,))


def run_post_macro_weather(ctx: Any, *, safe_op: Callable[..., Any] | None = None,
                           main_hwnd: Any = None, pid_set: Any = None,
                           refresh_macro: Callable[[Any], bool] | None = None,
                           say: Callable[[str], Any] | None = None,
                           log: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """单趟路径**宏之后**的天气整段（见模块 docstring 的顺序约束）。

    :return: ``{"decision", "aligned", "refreshed", "weather_ok", "fallback"}`` ——
        **跳过/失败也有读数**，绝不返回"看起来像成功"的空壳。
    """
    _say = say if say is not None else (lambda _m: None)
    _log = log if log is not None else (lambda _m: None)
    refresh = refresh_macro or _refresh_weather_macro
    takeover = getattr(ctx, "weather_fetch", None) is not None

    decision = weather_refresh_decision(software_takeover=takeover, weather_ok=None)
    refresh_cb = refresh if decision == "macro" else None
    if refresh_cb is None:
        _log("天气对齐：软件侧接管在场 ⇒ 跳过宏重取（省一次取数；软件侧取不到时回落）\n")

    aligned = False
    refreshed = False
    try:
        al = apply_after_macro(
            ctx, safe_op=safe_op, main_hwnd=main_hwnd, pid_set=pid_set,
            refresh=None if refresh_cb is None else (lambda: refresh_cb(ctx)),
            say=_say, log=_log)
        aligned = bool(al.get("aligned"))
        refreshed = bool(al.get("refreshed"))
    except Exception as exc:
        _log("! 天气日期对齐阶段异常：%r（主流程不受影响）\n" % (exc,))

    _takeover(ctx, say=_say, log=_log)
    _sync_back(ctx, say=_say, log=_log)

    ok, note = (None, None)
    if ctx.result.weather_ok is None:
        ok, note = read_weather_verdict(ctx, say=_say, log=_log)
        if ok is not None:
            ctx.result.weather_ok = ok
            if note:
                ctx.result.weather_note = note

    fallback = False
    if weather_refresh_decision(software_takeover=takeover,
                                weather_ok=ctx.result.weather_ok) == "fallback":
        _log("! 软件侧天气未取到 ⇒ 回落到宏重取一次（本轮多花约 4~5s）\n")
        fallback = True
        if refresh(ctx):
            ctx.result.weather_ok = None
            ctx.result.weather_note = None
            ok2, note2 = read_weather_verdict(ctx, say=_say, log=_log)
            if ok2 is not None:
                ctx.result.weather_ok = ok2
                if note2:
                    ctx.result.weather_note = note2

    day = newest_column_date(ctx) or weather_row_date(ctx)
    if day is not None:
        cleaned = prune_failed_weather_cache(
            ctx, day, safe_op=safe_op, main_hwnd=main_hwnd, pid_set=pid_set)
        if cleaned.get("removed"):
            _log("天气缓存清理：删除目标日期 %s 的失败条目 %d 条（下次同一天可重试）。\n"
                 % (cleaned.get("target"), cleaned["removed"]))
        for _s in (cleaned.get("skipped") or [])[:3]:
            _log("! 天气缓存清理：%s\n" % _s)

    return {"decision": decision, "aligned": aligned, "refreshed": refreshed,
            "weather_ok": ctx.result.weather_ok, "fallback": fallback}
