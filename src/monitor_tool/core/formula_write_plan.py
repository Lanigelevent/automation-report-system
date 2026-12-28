# -*- coding: utf-8 -*-
"""生产侧：`MF_FixRateFormula` 的**写入计划**（纯函数，不碰 COM、不写文件）。

定位（2026-11-09 §292 · P1）
----------------------------
这是全仓**唯一**的计划生成实现。`tools/_p1_write_plan.py` 只提供 openpyxl 快照
与便利入口，判据 `tools/_verify_p1_write_plan.py` 与表内**宏产物**逐格对账、
`tools/_verify_fix_rate.py` 用独立的形态尺子交叉验证 —— 不是"读侧自读自比"。

接口刻意与 COM 解耦
-------------------
* ``snap``：实现 :class:`SheetSnapshot` 协议（COM 用 ``WsSnapshot``，离线用
  ``tools/_p1_write_plan.XlSnapshot``）；提供 ``Value2`` 语义的值与合并格信息。
* ``formula_at(row, col)``：读**公式文本**（COM 是 ``Cells(r,c).Formula``；
  openpyxl 是 ``data_only=False`` 的 ``cell.value``）。
  ⚠ 只允许用它读「本次时间 / 本次X」这类**结构元数据**来反解轮次与 OFFSET 基准列，
  **绝不读待写目标格再回写**（那是自读自比，会让判据恒真）。

行范围（§291）
--------------
``strict=True``（默认）复刻宏的 ``headerRows`` 循环：``hr===1`` 用
``Cells(Rows.Count, prof.pointIdCol).End(xlUp)`` 定末行，其余按 ``prof.blocks``
的 ``[firstRow, lastRow]``；结构画像来自生产同源的 ``detect_sheet``。
``strict=False`` 是 §290 的宽口径，**只作诊断对照**，会多写宏不碰的历史残留格。
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from typing import Any, Protocol

from monitor_tool.core.column_ref import col_index, col_letter
from monitor_tool.core.date_conv import date_serial
from monitor_tool.core.sheet_profile import SheetSnapshot, detect_sheet

PREV_TITLES = ("上次高程", "上次水位", "上次累计")
CUR_TITLES = ("本次高程", "本次水位", "本次累计")
NI_TITLE = "上次时间"
NJ_TITLE = "本次时间"
VAR_TITLES = ("本次变量", "本次变位", "本次变化量")
PID_TITLES = ("点号", "监测点号", "测点", "编号")

_RE_NJ = re.compile(r"^=([A-Z]{1,2})\$1$")
_TEXT_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
_RE_CUR_OFFSET = re.compile(r"^=OFFSET\(\$?([A-Z]{1,2})\$?(\d+),0,(-?\d+)\)$", re.I)


class FormulaReader(Protocol):
    """读公式文本的可调用对象（1-based 行列号）。"""

    def __call__(self, row: int, col: int) -> Any:
        ...


@dataclass(frozen=True)
class CellWrite:
    """一个格的写入指令；``is_formula`` 区分公式文本与静态值（COM 写法不同）。"""

    row: int
    col: int
    value: Any
    is_formula: bool
    kind: str


@dataclass(frozen=True)
class SheetWritePlan:
    """一张表的完整写入计划。"""

    sheet: str
    last_col: int
    prev_col: int
    cells: tuple[CellWrite, ...]

    def is_empty(self) -> bool:
        """计划里一个格都没有。"""
        return not self.cells


@dataclass(frozen=True)
class Round:
    """现存公式对应的那一轮（从「本次时间」反解）。"""

    last_col: int
    prev_col: int


def text_of(v: Any) -> str:
    """取公式文本（兼容 openpyxl 的 ``ArrayFormula`` 与 WPS 存盘后的形态）。"""
    return "" if v is None else str(getattr(v, "text", v))


def infer_round(date_cols: list[int], nj_formula: Any) -> Round | None:
    """从「本次时间」公式反解该轮的最后/上一日期列；反解不出 ⇒ ``None``（不猜）。"""
    m = _RE_NJ.match(text_of(nj_formula).strip())
    if not m:
        return None
    last = col_index(m.group(1))
    if last not in date_cols:
        return None
    earlier = [c for c in sorted(date_cols) if c < last]
    return Round(last, earlier[-1]) if earlier else None


def expect_nj(last_col: int) -> str:
    """本次时间：``=<L>$1``（绝对行引用行 1 的日期表头）。"""
    return "=%s$1" % col_letter(last_col)


def expect_prev_ref(prev_col: int, row: int) -> str:
    """上次X：``=<P><row>``，引用上一日期列同行。"""
    return "=%s%d" % (col_letter(prev_col), row)


def expect_cur_offset(base_col: int, last_col: int, row: int) -> str:
    """本次X：``=OFFSET(<base><row>,0,<last-base>)``（插入新列后仍指向末日期列）。"""
    return "=OFFSET(%s%d,0,%d)" % (col_letter(base_col), row, last_col - base_col)


def expect_rate(var_col: int, nj_col: int, ni_col: int, row: int) -> str:
    """变化速率：本次变量除以「本次时间 − 上次时间」的天数差。"""
    return "=%s%d/(%s%d-%s%d)" % (col_letter(var_col), row,
                                  col_letter(nj_col), row, col_letter(ni_col), row)


def parse_cur_base(formula: Any) -> int | None:
    """解析「本次X」的 OFFSET 基准列；形态不符 ⇒ ``None``。"""
    m = _RE_CUR_OFFSET.match(text_of(formula).strip())
    return col_index(m.group(1)) if m else None


def text_date_serial(v: Any) -> int | None:
    """``_mfDateFromStr`` 可解析的文本日期（``YYYY-MM-DD...``）→ Excel 序列号；否则 None。"""
    if not isinstance(v, str):
        return None
    m = _TEXT_DATE_RE.match(v.strip())
    if not m:
        return None
    try:
        d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return date_serial(d)


def sheet_is_planned(name: str, switches: dict[str, bool] | None = None,
                     *, aux: bool = False) -> bool:
    """宏等价的可规划表判定：非下划线、非辅助/配置/天气表、未被开关表显式禁用。"""
    if not name or name.startswith("_"):
        return False
    if aux:
        return False
    if switches and switches.get(name) is False:
        return False
    return True


def headers_of_row(snap: SheetSnapshot, row: int) -> dict[str, int]:
    """指定表头行 → 列号（同名取第一列，与宏的 `hv ===` 全等判断同义）。"""
    out: dict[str, int] = {}
    for c in range(1, snap.max_col + 1):
        v = snap.value(row, c)
        if isinstance(v, str) and (v in PREV_TITLES + CUR_TITLES + VAR_TITLES
                                  + (NI_TITLE, NJ_TITLE) or "速率" in v):
            out.setdefault(v, c)
    return out


def headers_of(snap: SheetSnapshot) -> dict[str, int]:
    """行 1 表头 → 列号（兼容旧调用方）。"""
    return headers_of_row(snap, 1)


def wide_last_row(snap: SheetSnapshot, hdr: dict[str, int]) -> int:
    """§290 宽口径末行（**仅诊断对照**）：点号候选 = 表头匹配 + 首两列。"""
    cand = sorted({c for h, c in hdr.items() if h in PID_TITLES} | {1, 2})
    for r in range(snap.max_row, 1, -1):
        if any(not _empty(snap.value(r, c)) for c in cand):
            return r
    return 2


def _header_has_macro_targets(hdr: dict[str, int]) -> bool:
    """宏 ``MF_FixRateFormula`` 会处理的表头：至少含时间列或上次X 标题。"""
    return any(t in hdr for t in PREV_TITLES + (NI_TITLE, NJ_TITLE))


def macro_rows(snap: SheetSnapshot) -> set[int]:
    """宏口径行集合：``[2, End(xlUp)@pointIdCol] ∪ 含目标表头的块 [firstRow, lastRow]``。

    与 ``MF_FixRateFormula`` 的 ``headerRows`` 循环逐条件对齐：
      · ``hr === 1`` 写 ``[2, End(xlUp)@pointIdCol]``，**不跳过**中间空行/方向行；
      · 其余块头行只在扫描到 ``上次/本次时间`` 或 ``上次X`` 时写 ``[firstRow, lastRow]``；
      · 块头行本身若落在 ``[2, End]`` 内会被行1循环写入（真机两臂验证：
        ``立柱水平位移`` 行 47 的 ``本次/上次时间`` 即由此而来）。
    """
    prof = detect_sheet(snap)
    pid = prof.point_id_col
    end = 2
    for r in range(snap.max_row, 1, -1):
        if not _empty(snap.value(r, pid)):
            end = r
            break
    rows = set(range(2, end + 1))
    for blk in prof.blocks:
        if blk.header_row != 1 and _header_has_macro_targets(
                headers_of_row(snap, blk.header_row)):
            rows |= set(range(blk.first_row, blk.last_row + 1))
    return rows


def _empty(v: Any) -> bool:
    return v is None or v == ""


def _has_formula_at(formula_at: FormulaReader, row: int, col: int) -> bool:
    """目标格当前是否为公式（P1 只重写原公式格，不改写模板占位符/静态值）。"""
    return text_of(formula_at(row, col)).strip().startswith("=")


def build_sheet_plan(
    snap: SheetSnapshot,
    formula_at: FormulaReader,
    sheet: str,
    *,
    strict: bool = True,
    allow_round_fallback: bool = False,
) -> SheetWritePlan | None:
    """读表结构 → 生成"该写哪些格"的清单；反解不出轮次 ⇒ ``None``（不猜）。

    与宏 ``MF_FixRateFormula`` 对齐的补齐：
      · 主表头行 1 之外，再遍历各方向块表头 ``blocks[].header_row``（块内数据行
        ``[first_row, last_row]``，块头行本身不写）；
      · 文本型日期表头按宏 ``_mfDateFromStr`` 规则归一成序列号，并用于
        「上次时间」静态值；
      · 「变化速率」只在目标格本身是公式时重写（占位符 ``/`` 与空值保持原样）；
      · 调用方按 :func:`sheet_is_planned` / 内容指纹过滤禁用表与辅助表。
    """
    prof = detect_sheet(snap)
    hdr = headers_of_row(snap, 1)
    if NJ_TITLE not in hdr or NI_TITLE not in hdr:
        return None
    dates = [dc.col for dc in prof.date_cols]
    rnd = infer_round(dates, formula_at(2, hdr[NJ_TITLE]))
    if rnd is None and allow_round_fallback and len(dates) >= 2:
        # 宏内 MF_FixRateFormula 被 P1 抑制门跳过时，本次时间公式可能仍是旧形态；
        # 单趟宏刚追加的日期列就是 date_cols 最后一列（仅在 P1 显式启用时兜底）。
        rnd = Round(dates[-1], dates[-2])
    if rnd is None:
        return None

    def _base_for(hdr_map: dict[str, int], anchor_row: int) -> dict[str, int]:
        """从指定表头行的「本次X」公式解析 OFFSET 基准列；解析不出不猜。"""
        out: dict[str, int] = {}
        for t in CUR_TITLES:
            if t in hdr_map:
                b = parse_cur_base(formula_at(anchor_row, hdr_map[t]))
                if b is not None:
                    out[t] = b
        return out

    raw_prev = snap.value(1, rnd.prev_col)
    serial_prev = text_date_serial(raw_prev)
    prev_header_value = serial_prev if serial_prev is not None else raw_prev
    allowed = macro_rows(snap) if strict else None
    block_header_rows = {blk.header_row for blk in prof.blocks if blk.header_row != 1}

    cells: list[CellWrite] = []
    index: dict[tuple[int, int], int] = {}

    def _put(cw: CellWrite) -> None:
        """按 (row,col) 去重写入清单；后写覆盖前写（保持宏的 headerRows 顺序）。"""
        key = (cw.row, cw.col)
        if key in index:
            cells[index[key]] = cw        # 后写的块表头覆盖前写的同行列（宏顺序）
        else:
            index[key] = len(cells)
            cells.append(cw)

    def _emit(hdr_map: dict[str, int], rows, anchor_row: int) -> None:
        """按一份表头映射为 rows 生成时间/上次X/本次X/变化速率计划。"""
        ni, nj = hdr_map.get(NI_TITLE), hdr_map.get(NJ_TITLE)
        var_col = next((c for h, c in hdr_map.items() if h in VAR_TITLES), None)
        rate_col = next((c for h, c in hdr_map.items() if "速率" in h), None)
        base = _base_for(hdr_map, anchor_row)
        cand = sorted({c for h, c in hdr_map.items() if h in PID_TITLES} | {1, 2})
        for row in rows:
            if allowed is not None and row not in allowed:
                continue
            # 时间/上次X：宏 MF_FixRateFormula 对行范围内所有行无条件写（含空行、方向行）
            if ni is not None and nj is not None:
                _put(CellWrite(row, nj, expect_nj(rnd.last_col), True, NJ_TITLE))
                _put(CellWrite(row, ni, prev_header_value, False, NI_TITLE))
            for t in PREV_TITLES:
                if t in hdr_map:
                    _put(CellWrite(row, hdr_map[t],
                                   expect_prev_ref(rnd.prev_col, row), True, t))
            # 本次X/变化速率：P1 补齐部分只在数据行上写，方向块头与空白行保持原样
            if row in block_header_rows:
                continue
            if any(isinstance(snap.value(row, c), (datetime.date, datetime.datetime))
                   for c in dates):
                continue
            if all(_empty(snap.value(row, c)) for c in cand):
                continue
            for t in CUR_TITLES:
                if t in hdr_map and t in base \
                        and _has_formula_at(formula_at, row, hdr_map[t]):
                    _put(CellWrite(row, hdr_map[t],
                                   expect_cur_offset(base[t], rnd.last_col, row), True, t))
            if var_col and rate_col and ni is not None and nj is not None:
                # 宏不重写「变化速率」列：模板原有公式由 WPS 插列自动平移；字面占位符
                # （如 "/"）或空值必须保持原样，否则与宏产物不等价。
                if _has_formula_at(formula_at, row, rate_col):
                    _put(CellWrite(row, rate_col,
                                   expect_rate(var_col, nj, ni, row), True, "变化速率"))

    _emit(hdr, range(2, wide_last_row(snap, hdr) + 1), 2)
    seen_headers = {1}
    for blk in prof.blocks:
        if blk.header_row in seen_headers:
            continue
        seen_headers.add(blk.header_row)
        bhdr = headers_of_row(snap, blk.header_row)
        if _header_has_macro_targets(bhdr):
            _emit(bhdr, range(blk.first_row, blk.last_row + 1), blk.first_row)

    date_cols = []
    for blk in prof.blocks:
        for dc in blk.date_cols:
            if dc.col not in date_cols:
                date_cols.append(dc.col)
    for dc in prof.date_cols:
        if dc.col not in date_cols:
            date_cols.append(dc.col)
    for col in date_cols:
        serial = text_date_serial(snap.value(1, col))
        if serial is not None:
            _put(CellWrite(1, col, serial, False, "日期表头归一化"))
    return SheetWritePlan(sheet, rnd.last_col, rnd.prev_col, tuple(cells))


__all__ = [
    "CellWrite", "FormulaReader", "NI_TITLE", "NJ_TITLE", "Round", "SheetWritePlan",
    "build_sheet_plan", "expect_cur_offset", "expect_nj", "expect_prev_ref",
    "expect_rate", "headers_of", "headers_of_row", "infer_round", "macro_rows",
    "sheet_is_planned", "text_date_serial", "text_of", "wide_last_row",
]
