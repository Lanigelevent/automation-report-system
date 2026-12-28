# -*- coding: utf-8 -*-
"""P1 · 把生产侧写入计划交给 COM 执行（**默认关**，2026-11-09 §292）。

放进主链路的位置
----------------
``run_single.py`` 宏执行完、``com_guard.raise_if_wedged`` 之后，日报表联动刷新之前。
此时宏已把公式写好 ⇒ Python 再写一遍**同值** ⇒ 默认关时用户可见行为逐字不变，
打开时由两臂对照（``_verify_fix_rate --compare``）证明产物等价。

为什么默认关
------------
这是「接管」的第一期：宏仍是写入的权威，Python 只是**证明自己能写对**。
任何异常都只降级留痕，绝不阻断主流程；关掉开关立即回到原路径。

开关
----
* 构建期常量 ``P1_FORMULA_TAKEOVER = False``（默认关）；
* 环境变量 ``MONITOR_P1_FORMULA_TAKEOVER=1`` 可开（真机两臂的 B 臂用它）。

⚠ 写公式必须用 ``.Formula``，静态值必须用 ``.Value2`` —— 混用会把公式
写成纯文本，或把日期序列号写成公式，两臂对照会逐格抓到。
"""
from __future__ import annotations

import os
from typing import Any, Callable

from monitor_tool.core import template_recog as _tr
from monitor_tool.core.formula_write_plan import (
    SheetWritePlan,
    build_sheet_plan,
    sheet_is_planned,
    text_of,
)
from monitor_tool.core.run_shift import _write_cell, _write_col_block
from monitor_tool.core.sheet_profile import WsSnapshot
from monitor_tool.core.sheet_sync import _iter_switch_rows, _last_row, _safe_com_val

#: 构建期默认关；只有显式置 1 才接管（ADR 决策见 docs/软件接管方案_运算与回填.md P1）
P1_FORMULA_TAKEOVER = False
_ENV_FLAG = "MONITOR_P1_FORMULA_TAKEOVER"

#: 最近一次执行的统计（供两臂真机判据证明「B 臂真的写了」，只读、不改 RunResult 契约）
_LAST_STATS: dict = {"enabled": False, "written": 0, "sheets": 0, "errors": []}


def last_stats() -> dict:
    """返回最近一次 ``apply_p1_formula_writes`` 的统计副本。"""
    return dict(_LAST_STATS)


def p1_enabled() -> bool:
    """是否接管（构建期常量 OR 环境变量）。"""
    return bool(P1_FORMULA_TAKEOVER or os.environ.get(_ENV_FLAG, "0") == "1")


def _is_aux_sheet(ws: Any) -> bool:
    """与宏 ``MF_IsAuxSheet`` 同口径：配置/天气内容指纹；读取异常按非辅助（fail-open）。"""
    try:
        return bool(_tr._is_config_sheet(ws) or _tr._is_weather_sheet(ws))
    except Exception:  # noqa: BLE001 - 指纹读不到不把表误判成辅助表
        return False


def _read_switch_map(cfg_sheet: Any) -> dict[str, bool]:
    """从配置表读开关映射（宏 ``MF_IsSheetEnabled`` 的 map）；缺失/异常 ⇒ 空映射（fail-open）。"""
    if cfg_sheet is None:
        return {}
    try:
        last = _last_row(cfg_sheet)
        read = lambda r, c: _safe_com_val(cfg_sheet, r, c)  # noqa: E731
        out: dict[str, bool] = {}
        for r, key in _iter_switch_rows(read, last):
            val = read(r, 2)
            out[key] = True if val is None else str(val).strip().lower() == "true"
        return out
    except Exception:  # noqa: BLE001 - 读不到开关按宏 fail-open（全部默认启用）
        return {}


def _runs(cells: list[Any]) -> list[list[Any]]:
    """把同列的格按**连续行**切段（数组写一次一段，减少 COM 往返）。"""
    out: list[list[Any]] = []
    cur: list[Any] = []
    for c in cells:
        if cur and c.row != cur[-1].row + 1:
            out.append(cur)
            cur = []
        cur.append(c)
    if cur:
        out.append(cur)
    return out


def _apply_run(ws: Any, run: list[Any], log: Callable[[str], None]) -> int:
    """写一段；优先批量数组，失败**整段回退逐格**（与 run_shift 同款）。"""
    col = run[0].col
    r1, r2 = run[0].row, run[-1].row
    is_formula = run[0].is_formula
    vals = [text_of(c.value) if is_formula else c.value for c in run]
    rng = ws.Range(ws.Cells(r1, col), ws.Cells(r2, col))
    try:
        if is_formula:
            if all(v == vals[0] for v in vals):
                rng.Formula = vals[0]                 # 同值公式：宏同款整段赋值
            else:
                rng.Formula = [[v] for v in vals]     # 逐行不同：2D 数组
        else:
            _write_col_block(ws, r1, col, vals)       # 静态值走已验证的批量通道
        return len(run)
    except Exception as _e:  # noqa: BLE001 - 批量失败不得丢数据
        log("! P1 批量写失败（%r）⇒ 整段回退逐格：%s 行%d..%d\n"
            % (_e, "公式" if is_formula else "静态值", r1, r2))
        for c, v in zip(run, vals):
            try:
                if is_formula:
                    ws.Cells(c.row, col).Formula = v
                else:
                    _write_cell(ws, c.row, col, v)
            except Exception as _e2:  # noqa: BLE001
                log("! P1 逐格写仍失败：%s 行%d 列%d %r\n" % (c.kind, c.row, col, _e2))
                raise
        return len(run)


def _apply_plan(ws: Any, plan: SheetWritePlan, log: Callable[[str], None]) -> int:
    """一张表：按「列 + 是否公式」分组后逐段写。"""
    groups: dict[tuple[int, bool], list[Any]] = {}
    for c in plan.cells:
        groups.setdefault((c.col, c.is_formula), []).append(c)
    written = 0
    for (_col, _is_formula), cells in groups.items():
        for run in _runs(sorted(cells, key=lambda x: x.row)):
            written += _apply_run(ws, run, log)
    return written


def apply_p1_formula_writes(ctx: Any, *, log: Callable[[str], None] | None = None) -> dict:
    """宏后执行 P1 写入；返回统计字典。

    🔴 兜底放在**本模块内部**（§292）：主链路 `run_single.py` 是行数顶格锁的受管模块，
    这里保证绝不向外抛异常 ⇒ 主链路只需一行调用，不必再包一层 try/except。
    """
    global _LAST_STATS
    try:
        stats = _apply_impl(ctx, log=log)
    except Exception as _e:  # noqa: BLE001 - 接管失败不得影响数据落盘
        if log is not None:
            log("! P1 公式接管整体异常：%r（主流程不受影响）\n" % (_e,))
        stats = {"enabled": True, "written": 0, "sheets": 0, "errors": [repr(_e)]}
    _LAST_STATS = stats
    return stats


def _apply_impl(ctx: Any, *, log: Callable[[str], None] | None = None) -> dict:
    """逐表生成计划并写入；单表异常只记账，不影响其余表。"""
    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    if not p1_enabled():
        return {"enabled": False, "written": 0, "sheets": 0, "errors": []}
    stats: dict[str, Any] = {"enabled": True, "written": 0, "sheets": 0, "errors": []}
    wb = ctx.wb
    try:
        count = int(wb.Worksheets.Count)
    except Exception as _e:  # noqa: BLE001
        stats["errors"].append("读工作表数失败：%r" % (_e,))
        return stats
    switches = _read_switch_map(getattr(ctx, "cfg_sheet", None))
    for i in range(1, count + 1):
        try:
            ws = wb.Worksheets(i)
            name = str(ws.Name or "")
        except Exception:  # noqa: BLE001
            continue
        if not name or name.startswith("_"):
            continue
        # 与宏 MF_FixRateFormula 同口径：跳过配置/天气/辅助表与开关表显式禁用的表
        if _is_aux_sheet(ws) or not sheet_is_planned(name, switches):
            continue
        try:
            def formula_at(row: int, col: int, _ws: Any = ws) -> Any:
                """读 COM 公式文本（``.Formula``，不是 ``.Value2``）。"""
                return _ws.Cells(row, col).Formula

            plan = build_sheet_plan(WsSnapshot(ws), formula_at, name, strict=True,
                                    allow_round_fallback=True)
            if plan is None or plan.is_empty():
                continue
            n = _apply_plan(ws, plan, _log)
            stats["written"] += n
            stats["sheets"] += 1
        except Exception as _e:  # noqa: BLE001 - 单表失败不影响其余表
            stats["errors"].append("%s：%r" % (name, _e))
            _log("! P1 公式接管在「%s」失败：%r（该表保持宏的结果）\n" % (name, _e))
    _log("P1 公式接管：%d 张表 / 写 %d 格 / 失败 %d 张\n"
         % (stats["sheets"], stats["written"], len(stats["errors"])))
    return stats


def set_macro_fixrate_suppression(app: Any, enabled: bool, *,
                                  log: Callable[[str], None] | None = None) -> bool:
    """通过零参宏 ``MF_P1TakeoverOn/Off`` 置位/复位宏内速率修正抑制门（默认关）。

    模板未注入该门（旧模板）时 ``app.Run`` 失败 ⇒ 只留痕、返回 False，宏仍按原路径运行，
    P1 之后同值重写；绝不因抑制门失败而阻断主流程。
    """
    macro = "MF_P1TakeoverOn" if enabled else "MF_P1TakeoverOff"
    try:
        app.Run(macro)
        if log is not None:
            log("P1 宏内速率修正抑制门：%s\n" % ("置位" if enabled else "复位"))
        return True
    except Exception as _e:  # noqa: BLE001 - 默认关/旧模板不因门失败阻断
        if log is not None:
            log("! P1 宏内速率修正抑制门%s失败（%s）：%r（宏按原路径运行）\n"
                % ("置位" if enabled else "复位", macro, _e))
        return False


__all__ = ["P1_FORMULA_TAKEOVER", "apply_p1_formula_writes", "last_stats", "p1_enabled", "set_macro_fixrate_suppression"]
