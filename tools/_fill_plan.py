# -*- coding: utf-8 -*-
"""预填与「本次→上次」滚动的**判据侧 oracle**（宏 ``_mfShiftCurrentToPrevious`` /
``_mfPrefillFromPreviousDate`` 的独立复算）。

⚠ **定位（2026-11-09 §288 盘点纠正）**：本模块**不是生产实现**。
生产侧早在 `src/monitor_tool/core/run_shift.py::_prefill_na_before_macro` 里用 Python
写过一遍「本次→上次」平移（T1 链，已启用），宏随后再写一次同值覆盖。
本文件是**第三份**、刻意独立的复算，只用于对照判据（"验读侧不能拿读侧函数自读自比"
⇒ 必须另写一份）。**不要把它接进运行时当作写入实现**；真要接管，走 `docs/软件接管方案_运算与回填.md` 的 P1/P2。

为什么要有它（2026-11-08 §283）
------------------------------
宏里只剩三件算法事：**结构画像**（已搬成 `core/sheet_profile`）、**本次→上次**、
**预填复制**。后两件就是"回填"的核心 —— 本模块把它们变成**可离线验证的计划**：
给定各列的值快照，算出「该往哪些格写什么值」，**不执行写入**。

⚠ 本模块**不做 I/O、不碰 COM**：写入仍由调用方（COM 层或宏）执行。
    这样"算法对不对"可以逐值对账，而不必先接管写入。

两条被复刻的硬语义（都不是显然的，都是踩出来的）
------------------------------------------------
1. **两段式滚动**（`[SHIFT-SNAP-V1]`，E08b / 2026-10-14）：先把「本次」列**整列快照**，
   再统一写「上次」列。若逐行实时读写，「本次」列公式依赖「上次」列时（如 `=Y$2/=X2+1`），
   写第 2 行后公式链即变 ⇒ 后面的行会把**已滚动的本次**再滚一次（+2）
   ⇒ `上次 = 本次` ⇒ 变化速率分母归零 ⇒ `#DIV/0!`。
2. **空白行不写**：不是"写空值"，是**根本不写** —— 目标格可能带公式，写回缓存值会毁掉公式。

预填的两种口径（由生成列公式里有没有 ``$I$`` 决定）
---------------------------------------------------
* **累计型**（无 `$I$`）：`生成列有值 ⇒ 用生成列；否则用上一日期列的值`
* **增量型**（有 `$I$`，即"本次相对上次"）：`生成列有值 ⇒ 上一日期列的值 + 生成列值`（上一列非数字时基数为 0）；否则用上一日期列的值

⚠ 与宏一致地：**只写「首个非空 ~ 末个非空」区间**；区间内有空洞 ⇒ 退化为逐格（只写非空的）。

证据边界（2026-11-08 §287 真机实测，**别以为一条证据就够**）
--------------------------------------------------------------
本模块的正确性由**两半**共同支撑，缺一不可：

1. **直接证据**（`tests/verify_fill_plan_live.py` 判据④）：追加后用「追加前『本次X』列的值」
   算出计划，与**宏真正写进「上次X」列的值**逐格比 ⇒ 实测 **10 张表 714 格差异 0**。
2. **间接依赖**（§285 的 `_verify_fix_rate` 861 格离线判据）：因为同一次运行末尾
   `MF_FixRateFormula` 会把「上次X」改写成 `=<上一日期列><row>` 公式，
   **`_mfShiftCurrentToPrevious` 写下的字面值随后被覆盖**（宏注释原话："原常为字面值，多轮后失真"）。
   于是"追加后上次X == 追加前本次X"这个等式，其实同时依赖 FixRateFormula 的规则 ——
   它能过，不等于 shift 单独正确。

⇒ 所以判据③（滚动自洽）只能当**联动证据**，④ 才是对本模块的**直接**证据。

另一个实测坑：这类表是**多块结构**，块与块之间有「块头日期行 / 方向标签行」
（日期列上存的是日期而不是数值；有的行 col1 写着「东西方向」而不是点号）。
宏对这些行**不做数据计算**，把 `=D47` 引用到日期格就得到序列号 `44050`。
判据必须先按"点号非空 **且** 日期列上不是日期"划出数据行，否则量到的差异全是自己划错了边界。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence


def is_empty(v: Any) -> bool:
    """宏 ``_mfIsEmpty``：``None`` / ``""`` 才算空（``0`` 不算）。"""
    return v is None or v == ""


@dataclass(frozen=True)
class ColumnWrite:
    """一组写指令：从 ``start_row`` 起，按顺序写 ``values``（``None`` = **跳过不写**）。"""

    col: int
    start_row: int
    values: tuple[Any, ...]

    def cells(self) -> list[tuple[int, Any]]:
        """展开成 ``[(row, value)]``，**跳过不写的格不出现**（调用方据此决定真的写哪些）。"""
        return [(self.start_row + i, v) for i, v in enumerate(self.values)
                if not is_empty(v)]


@dataclass(frozen=True)
class FillPlan:
    """一次「滚动 + 预填」的完整计划（分两组，互不影响）。"""

    shift: tuple[ColumnWrite, ...] = ()
    prefill: tuple[ColumnWrite, ...] = field(default_factory=tuple)

    def is_empty(self) -> bool:
        return not self.shift and not self.prefill


def shift_current_to_previous(
    current_col: int,
    previous_col: int,
    current_values: Sequence[Any],
    first_row: int = 2,
) -> ColumnWrite | None:
    """「本次」列快照 → 写「上次」列的计划。

    :param current_values: 「本次」列从 ``first_row`` 起的值（**必须先整列快照**，见模块头 ①）
    :param previous_col: 「上次」列号

    末尾的空白段**不入计划**（宏也只写「头部连续非空」段）。
    """
    vals = list(current_values)
    n = 0
    for v in vals:
        if is_empty(v):
            break
        n += 1
    if n == 0:
        return None
    return ColumnWrite(col=previous_col, start_row=first_row, values=tuple(vals[:n]))


def prefill_values(
    prev_values: Sequence[Any],
    rand_values: Sequence[Any],
    cumulative: bool,
) -> list[Any]:
    """按宏的两种口径算"新列该填什么"（``None`` = 该格不写）。"""
    out: list[Any] = []
    for i in range(len(prev_values)):
        prev = prev_values[i]
        rand = rand_values[i] if i < len(rand_values) else None
        if cumulative:
            if not is_empty(rand):
                out.append(rand)
            elif not is_empty(prev):
                out.append(prev)
            else:
                out.append(None)
        else:
            if not is_empty(rand):
                base = prev if (not is_empty(prev) and isinstance(prev, (int, float))
                                and not isinstance(prev, bool)) else 0
                out.append(base + rand)
            elif not is_empty(prev):
                out.append(prev)
            else:
                out.append(None)
    return out


def plan_prefill(
    new_col: int,
    prev_values: Sequence[Any],
    rand_values: Sequence[Any],
    cumulative: bool,
    first_row: int = 2,
) -> ColumnWrite | None:
    """预填计划：**只覆盖「首个非空 ~ 末个非空」区间**（与宏一致）。"""
    vals = prefill_values(prev_values, rand_values, cumulative)
    idx = [i for i, v in enumerate(vals) if not is_empty(v)]
    if not idx:
        return None
    lo, hi = idx[0], idx[-1]
    return ColumnWrite(col=new_col, start_row=first_row + lo,
                       values=tuple(vals[lo:hi + 1]))


def is_cumulative_from_formula(formula: Any) -> bool:
    """生成列公式里**没有** ``$I$`` ⇒ 累计型；有 ⇒ 增量型（宏的原判据，逐字复刻）。"""
    text = formula if isinstance(formula, str) else ""
    return "$I$" not in text


def plan_for_sheet(
    current_col: int,
    previous_col: int,
    current_values: Sequence[Any],
    new_col: int,
    prev_date_values: Sequence[Any],
    rand_values: Sequence[Any],
    rand_formula: Any,
    first_row: int = 2,
) -> FillPlan:
    """把两组计划拼成一份（对应宏里"平移 + 预填"先后发生的两次写入）。"""
    shift = shift_current_to_previous(current_col, previous_col, current_values, first_row)
    pre = plan_prefill(new_col, prev_date_values, rand_values,
                       is_cumulative_from_formula(rand_formula), first_row)
    return FillPlan(shift=(shift,) if shift else (),
                    prefill=(pre,) if pre else ())
