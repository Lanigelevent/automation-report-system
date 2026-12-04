# -*- coding: utf-8 -*-
"""派生量（变化量 / 速率）公式的**解析与计算**（模板公式是唯一真值源）。

为什么需要它（2026-11-08 §276）
-------------------------------
「Python 算好每期每测点」的第一步是派生量。普查 10 张表后发现：**每张表都不一样**，
不能按固定列号假设 ——

| 表 | 变化量 | 速率 |
|---|---|---|
| 地表/墙顶/立柱垂直位移 | `=(M2-L2)*1000` | `=I2/(U2-T2)` |
| 墙顶/立柱水平位移 | `=(M2-L2)`（**没有 ×1000**） | `=J2/(U2-T2)` |
| **坑外水位** | `=(L2-M2)*1000`（**上次 − 本次**） | `=I2/(U2-T2)` |
| 墙身测斜 / 地墙应力 | `=(Q2-P2)` | `=M2/(S2-R2)` |
| 支撑轴力 | `=T2-S2` | `=U2/(X2-W2)` |
| 水压力 | `=N2-M2` | `=O2/(T2-S2)` |

⚠ **坑外水位方向相反是业务语义**（水位上升为正），不是笔误 ⇒ 绝不能"统一成 M−L"。
⚠ 垂直位移有 ×1000（米→毫米）、水平位移没有 ⇒ 也不能统一。

所以本模块**逐表解析**：从公式文本反推「谁减谁、乘多少、速率是哪个除以哪两个之差」，
**不猜、不套模板**。形态不认识就返回 ``None``（宁可少算，不可算错）。

边界：本模块**只覆盖纯差分/纯速率**这两类。轴力 `7.95*(K²-J²)*1e-5`、水压力
`ABS(U*(L²-K²)*V)`、测斜里的精度补偿式等属**工程计算公式**，不在其中 —— 那些要独立评估，
复刻错一处就是数据错。
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable

# 列字母换算**不另写一份**（台账 N2：「列字母→列号只剩一份」，真值在 core/column_ref.py）
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from monitor_tool.core.column_ref import col_index  # noqa: E402

#: `=(M2-L2)*1000` / `=(M2-L2)` / `=(L2-M2)*1000`
_DELTA = re.compile(
    r"^=\(?([A-Z]{1,2})2\s*-\s*([A-Z]{1,2})2\)?\s*(?:\*\s*([\d.]+))?$"
)

#: `=I2/(U2-T2)`
_RATE = re.compile(
    r"^=([A-Z]{1,2})2\s*/\s*\(([A-Z]{1,2})2\s*-\s*([A-Z]{1,2})2\)$"
)


@dataclass(frozen=True)
class DeltaSpec:
    """变化量：``(left - right) * factor``。"""

    sheet: str
    col: int
    left: str
    right: str
    factor: float
    expr: str

    def compute(self, get: Callable[[str], Any]) -> float | None:
        """按公式算（依赖列取不到 ⇒ ``None``，不拿 0 顶替）。"""
        a, b = _num(get(self.left)), _num(get(self.right))
        if a is None or b is None:
            return None
        return (a - b) * self.factor


@dataclass(frozen=True)
class RateSpec:
    """速率：``num / (denom_left - denom_right)``（分母是"天数"，为 0 ⇒ ``None``）。"""

    sheet: str
    col: int
    num: str
    denom_left: str
    denom_right: str
    expr: str

    def compute(self, get: Callable[[str], Any]) -> float | None:
        n = _num(get(self.num))
        d1, d2 = _num(get(self.denom_left)), _num(get(self.denom_right))
        if n is None or d1 is None or d2 is None:
            return None
        days = d1 - d2
        if days == 0:
            return None          # 除零 ⇒ 不算（Excel 会给 #DIV/0!，同样不是数值）
        return n / days


def _num(v: Any) -> float | None:
    """取数值：bool 不算数、字符串不硬转（与"不猜"口径一致）。"""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def formula_text(v: Any) -> Any:
    """取公式文本：**兼容 openpyxl 的 `ArrayFormula`**。

    ⚠ 真机实测（2026-11-08）：WPS 保存后的 `.xlsm` 里，`LET` 一类公式被存成**数组公式**，
    `openpyxl` 读回来是 `ArrayFormula` 对象（有 `.text`），**不是 `str`** ⇒
    所有 `isinstance(v, str)` 的解析器都会把它当"非公式"跳过（静默失效）。
    模板原始文件里读出来是 `str`，所以离线测不出来 —— 只有真机跑过才现形。
    """
    if v is None:
        return None
    return getattr(v, "text", v)


def parse_delta(sheet: str, col: int, formula: Any) -> DeltaSpec | None:
    """解析变化量公式；形态不认识 ⇒ ``None``。"""
    formula = formula_text(formula)
    if not isinstance(formula, str):
        return None
    m = _DELTA.match(formula.strip())
    if not m:
        return None
    return DeltaSpec(sheet=sheet, col=col, left=m.group(1), right=m.group(2),
                     factor=float(m.group(3)) if m.group(3) else 1.0,
                     expr=formula.strip())


def parse_rate(sheet: str, col: int, formula: Any) -> RateSpec | None:
    """解析速率公式；形态不认识 ⇒ ``None``。"""
    formula = formula_text(formula)
    if not isinstance(formula, str):
        return None
    m = _RATE.match(formula.strip())
    if not m:
        return None
    return RateSpec(sheet=sheet, col=col, num=m.group(1),
                    denom_left=m.group(2), denom_right=m.group(3),
                    expr=formula.strip())


def scan_sheet(ws: Any, max_col: int = 26) -> list[DeltaSpec | RateSpec]:
    """扫一张表数据首行（第 2 行）的派生量公式（列位置因表而异，不写死列号）。"""
    out: list[DeltaSpec | RateSpec] = []
    for c in range(2, max_col + 2):
        try:
            v = ws.cell(2, c).value
        except Exception:  # noqa: BLE001 — 越界/读不到 ⇒ 跳过
            continue
        hit = parse_delta(ws.title, c, v) or parse_rate(ws.title, c, v)
        if hit is not None:
            out.append(hit)
    return out


def row_getter(ws: Any, row: int) -> Callable[[str], Any]:
    """绑定到某一行的取值器：``get("M")`` ⇒ 该行 M 列的值（**缓存值**，需 data_only）。"""

    def get(letters: str) -> Any:
        try:
            return ws.cell(row, col_index(letters)).value
        except Exception:  # noqa: BLE001
            return None

    return get
