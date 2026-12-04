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
from monitor_tool.core.sheet_profile import SheetSnapshot, detect_sheet

PREV_TITLES = ("上次高程", "上次水位", "上次累计")
CUR_TITLES = ("本次高程", "本次水位", "本次累计")
NI_TITLE = "上次时间"
NJ_TITLE = "本次时间"
VAR_TITLES = ("本次变量", "本次变位", "本次变化量")
PID_TITLES = ("点号", "监测点号", "测点", "编号")

_RE_NJ = re.compile(r"^=([A-Z]{1,2})\$1$")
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


def headers_of(snap: SheetSnapshot) -> dict[str, int]:
    """行 1 表头 → 列号（同名取第一列，与宏的 `hv ===` 全等判断同义）。"""
    out: dict[str, int] = {}
    for c in range(1, snap.max_col + 1):
        v = snap.value(1, c)
        if isinstance(v, str) and (v in PREV_TITLES + CUR_TITLES + VAR_TITLES
                                  + (NI_TITLE, NJ_TITLE) or "速率" in v):
            out.setdefault(v, c)
    return out


def wide_last_row(snap: SheetSnapshot, hdr: dict[str, int]) -> int:
    """§290 宽口径末行（**仅诊断对照**）：点号候选 = 表头匹配 + 首两列。"""
    cand = sorted({c for h, c in hdr.items() if h in PID_TITLES} | {1, 2})
    for r in range(snap.max_row, 1, -1):
        if any(not _empty(snap.value(r, c)) for c in cand):
            return r
    return 2


def macro_rows(snap: SheetSnapshot) -> set[int]:
    """宏口径行集合：``[2, End(xlUp)@pointIdCol] ∪ 各块 [firstRow, lastRow]``。"""
    prof = detect_sheet(snap)
    pid = prof.point_id_col
    end = 2
    for r in range(snap.max_row, 1, -1):
        if not _empty(snap.value(r, pid)):
            end = r
            break
    rows = set(range(2, end + 1))
    for blk in prof.blocks:
        if blk.header_row != 1:
            # 🔴 §292 真机两臂首跑抓到：方向标签行（`blk.header_row`）本身不是数据行。
            #   宏的 headerRows 循环对该块写的是 [firstRow, lastRow]，不含 headerRow；
            #   而 [2, End(xlUp)] 会把它包进来。COM 的 Value2 把日期存成**数字序列号**，
            #   离线那句 isinstance(datetime) 判定在 COM 侧读不出来 ⇒ 只能在这里排除。
            #   实测：不排除会让 B 臂在「立柱水平位移」行 47 多写 2 格公式。
            rows.discard(blk.header_row)
            rows |= set(range(blk.first_row, blk.last_row + 1))
    return rows


def _empty(v: Any) -> bool:
    return v is None or v == ""


def build_sheet_plan(
    snap: SheetSnapshot,
    formula_at: FormulaReader,
    sheet: str,
    *,
    strict: bool = True,
) -> SheetWritePlan | None:
    """读表结构 → 生成"该写哪些格"的清单；反解不出轮次 ⇒ ``None``（不猜）。"""
    hdr = headers_of(snap)
    if NJ_TITLE not in hdr or NI_TITLE not in hdr:
        return None
    # 日期列取生产同源画像（COM 的 Value2 是序列号、openpyxl 是 datetime，都能解）；
    # 不用「扫行1 判 isinstance(datetime)」——那会让 COM 侧一列都找不到。
    dates = [dc.col for dc in detect_sheet(snap).date_cols]
    rnd = infer_round(dates, formula_at(2, hdr[NJ_TITLE]))
    if rnd is None:
        return None

    # OFFSET 基准列是**表结构的一部分**，从现存公式读出来保持与宏一致
    base: dict[str, int] = {}
    for t in CUR_TITLES:
        if t in hdr:
            b = parse_cur_base(formula_at(2, hdr[t]))
            if b is not None:
                base[t] = b

    var_col = next((c for h, c in hdr.items() if h in VAR_TITLES), None)
    rate_col = next((c for h, c in hdr.items() if "速率" in h), None)
    ni, nj = hdr[NI_TITLE], hdr[NJ_TITLE]
    prev_header_value = snap.value(1, rnd.prev_col)
    allowed = macro_rows(snap) if strict else None
    cand = sorted({c for h, c in hdr.items() if h in PID_TITLES} | {1, 2})

    cells: list[CellWrite] = []
    for row in range(2, wide_last_row(snap, hdr) + 1):
        if allowed is not None and row not in allowed:
            continue                       # §291：宏不写的行，Python 也不写
        # §287：块头/方向行不是数据行。离线样本里这些格是 datetime；COM 的
        # Value2 是数字序列号 ⇒ 判不出来，但 strict 模式的 ``allowed``（宏口径
        # 行集合）已经把它们排除在外，所以 COM 侧不依赖本判定。
        if any(isinstance(snap.value(row, c), (datetime.date, datetime.datetime))
               for c in dates):
            continue
        if all(_empty(snap.value(row, c)) for c in cand):
            continue                       # 点号为空 ⇒ 空行
        cells.append(CellWrite(row, nj, expect_nj(rnd.last_col), True, NJ_TITLE))
        cells.append(CellWrite(row, ni, prev_header_value, False, NI_TITLE))
        for t in PREV_TITLES:
            if t in hdr:
                cells.append(CellWrite(row, hdr[t], expect_prev_ref(rnd.prev_col, row),
                                       True, t))
        for t in CUR_TITLES:
            if t in hdr and t in base:
                cells.append(CellWrite(row, hdr[t],
                                       expect_cur_offset(base[t], rnd.last_col, row),
                                       True, t))
        if var_col and rate_col:
            cells.append(CellWrite(row, rate_col,
                                   expect_rate(var_col, nj, ni, row), True, "变化速率"))
    return SheetWritePlan(sheet, rnd.last_col, rnd.prev_col, tuple(cells))


__all__ = [
    "CellWrite", "FormulaReader", "NI_TITLE", "NJ_TITLE", "Round", "SheetWritePlan",
    "build_sheet_plan", "expect_cur_offset", "expect_nj", "expect_prev_ref",
    "expect_rate", "headers_of", "infer_round", "macro_rows", "text_of",
    "wide_last_row",
]
