# -*- coding: utf-8 -*-
"""`MF_FixRateFormula` 的**判据侧 oracle**（纯函数，不执行写入）。

⚠ **定位（2026-11-09 §288）**：本模块只读、不写、不接运行时。
它是用来与宏写出的公式逐格对账的**独立尺子**；生产侧若要接管公式重写，
见 `docs/软件接管方案_运算与回填.md` 的 P1。

宏里的第三件算法（2026-11-08 §285）
----------------------------------
追加一期之后，宏 `MF_FixRateFormula()` 会把「时间列 / 上次值 / 本次值 / 变化速率」四类格
按新的日期列位置重写一遍。它产生的**不是数值而是公式文本与静态值** ⇒ 表里现成的内容
就是真值 ⇒ **可以离线逐格对账**（不必开 WPS）。

五条规则（逐字复刻宏的写法）
----------------------------
设 ``L`` = 该轮"最后日期列"、``P`` = 它的前一个日期列、``row`` = 数据行：

1. **本次时间** ``= <L>$1`` —— 绝对行引用行 1 的日期表头
2. **上次时间** = ``P 列行1`` 的**静态值**（宏 `[PREV-VALUE-V1]`：纯值非公式）
3. **上次X**（高程/水位/累计）``= <P><row>`` —— 引用上一日期列同行
4. **本次X**（高程/水位/累计）``= OFFSET(<base><row>,0,<L − base>)`` —— 宏用 OFFSET
   写成"相对基准列的偏移"，于是插入新列后仍指向最后日期列（`[FIX-RATE-V2]`）
5. **变化速率** ``= <本次变量><row>/(<本次时间><row> − <上次时间><row>)``

⚠ 关键理解（我当时也搞错过）：宏指的是**"该轮的最后日期列"**，不是"表里现在的最后日期列"。
表可能被多轮追加过，而每轮的公式只保证**那一轮**自洽 ⇒ 本模块先从「本次时间」公式
**反解出是哪一轮**（见 `infer_round`），再按那一轮断言其余各列。这样对任何"跑过工具的表"
都成立，而不要求它是最新状态。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from monitor_tool.core.column_ref import col_index, col_letter

#: 表头 → 类别（宏的 `hv === "..."` 全等判断，故这里也用全等）
PREV_TITLES = ("上次高程", "上次水位", "上次累计")
CUR_TITLES = ("本次高程", "本次水位", "本次累计")
NI_TITLE = "上次时间"
NJ_TITLE = "本次时间"

#: 「本次时间」的形态：`=E$1`（绝对行）
_RE_NJ = re.compile(r"^=([A-Z]{1,2})\$1$")
#: 「上次X」的形态：`=D2`（同行引用，无 $）
_RE_PREV_REF = re.compile(r"^=([A-Z]{1,2})(\d+)$")
#: 「本次X」的形态：`=OFFSET(H2,0,-3)`
_RE_CUR_OFFSET = re.compile(r"^=OFFSET\(\$?([A-Z]{1,2})\$?(\d+),0,(-?\d+)\)$", re.I)
#: 「变化速率」的形态：`=J2/(V2-U2)`
_RE_RATE = re.compile(r"^=([A-Z]{1,2})(\d+)/\(([A-Z]{1,2})\3-([A-Z]{1,2})\3\)$")


@dataclass(frozen=True)
class Round:
    """表里现存公式所对应的**那一轮**（从「本次时间」反解）。"""

    last_col: int
    prev_col: int


def _text(v: Any) -> str:
    """取公式文本（兼容 openpyxl 的 `ArrayFormula`）。"""
    return "" if v is None else str(getattr(v, "text", v))


def infer_round(date_cols: list[int], nj_formula: Any) -> Round | None:
    """从「本次时间」公式反解该轮的最后/上一日期列；反解不出 ⇒ ``None``（不猜）。"""
    m = _RE_NJ.match(_text(nj_formula).strip())
    if not m:
        return None
    last = col_index(m.group(1))
    if last not in date_cols:
        return None                      # 引用的列根本不是日期列 ⇒ 不是这套规则的产物
    earlier = [c for c in sorted(date_cols) if c < last]
    if not earlier:
        return None                      # 没有"上一个日期列"，无从判定
    return Round(last_col=last, prev_col=earlier[-1])


# ---- 期望值 ---------------------------------------------------------------- #

def expect_nj(last_col: int) -> str:
    """本次时间：``=<L>$1``。"""
    return "=%s$1" % col_letter(last_col)


def expect_ni(prev_header_value: Any) -> Any:
    """上次时间：上一日期列行 1 的**静态值**（宏写的是值，不是公式）。"""
    return prev_header_value


def expect_prev_ref(prev_col: int, row: int) -> str:
    """上次X：``=<P><row>``。"""
    return "=%s%d" % (col_letter(prev_col), row)


def expect_cur_offset(base_col: int, last_col: int, row: int) -> str:
    """本次X：``=OFFSET(<base><row>,0,<last − base>)``（偏移可以为负）。"""
    return "=OFFSET(%s%d,0,%d)" % (col_letter(base_col), row, last_col - base_col)


def expect_rate(var_col: int, nj_col: int, ni_col: int, row: int) -> str:
    """变化速率：``=<本次变量><row>/(<本次时间><row>-<上次时间><row>)``。"""
    return "=%s%d/(%s%d-%s%d)" % (col_letter(var_col), row,
                                  col_letter(nj_col), row,
                                  col_letter(ni_col), row)


def parse_cur_offset(formula: Any) -> tuple[int, int] | None:
    """解析「本次X」的 OFFSET ⇒ ``(base_col, result_col)``；形态不符 ⇒ ``None``。"""
    m = _RE_CUR_OFFSET.match(_text(formula).strip())
    if not m:
        return None
    base = col_index(m.group(1))
    return base, base + int(m.group(3))


def parse_prev_ref(formula: Any) -> int | None:
    """解析「上次X」的同行引用 ⇒ 被引用的列号；形态不符 ⇒ ``None``。"""
    m = _RE_PREV_REF.match(_text(formula).strip())
    return col_index(m.group(1)) if m else None
