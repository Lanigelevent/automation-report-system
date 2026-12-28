# -*- coding: utf-8 -*-
"""生成值复算器（**只读**，不写表）：按模板 LET 规则独立算出「本次观测值」。

为什么是"只读"（2026-11-08 §277）
---------------------------------
维护者改选 A 形态：Python 复算一份用于**跨轨比对**，**不写回表**。
（B 形态"写值覆盖 LET 公式"会让客户表不再自动生成，代价不可接受。）

三个硬约束实测所得：
1. 模板现状 **20 个生成格是 `RAND()`** ⇒ 真随机不可复现 ⇒ 只能 SKIP，除非先种子化；
2. 种子化表达式形态固定：``MOD(ABS(SIN((seed+ROW()*13+COLUMN()*7)*0.7391)*10000),1)``
   —— 给定 seed/row/col 可离线精确求值；
3. ``limit_judge.parse_limit_spec`` **两种形态都能解析**（实测：RAND 形态 True、种子化 True），
   所以**不需要改 `src/`**；修正与落盘值直接复用 ``_rule_correction`` / ``_predict_landed``。

单位口径（易错，已实测对齐）
---------------------------
* LET 里 ``noise_m = (r*(NoiseMax-NoiseMin)+NoiseMin)/Unit`` ⇒ **米**；
* ``_rule_correction`` 的 ``noise`` 参数是**毫米**（内部 ``(lz + noise/unit - mf)*unit``）；
* 两者换算正好抵消 ⇒ 本模块直接算 ``noise_mm = r*(NoiseMax-NoiseMin)+NoiseMin``。

⇒ 本模块**不猜随机**：拿不到 `r` 就返回 ``None``（"算不了"），由判据如实 SKIP。
"""
from __future__ import annotations

import math
import os
import re
import sys
from dataclasses import dataclass
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from monitor_tool.core.limit_judge import (  # noqa: E402
    LimitSpec,
    _predict_landed,
    _rule_correction,
    parse_limit_spec,
)

#: 种子化伪随机（与 `run_core._SEEDED_RAND` 同一形态，参数化 seed）
_SEEDED = re.compile(
    r"MOD\(ABS\(SIN\(\((\d+)\+ROW\(\)\*13\+COLUMN\(\)\*7\)\*0\.7391\)\*10000\),1\)"
)


@dataclass(frozen=True)
class GenSpec:
    """一张表的「生成值」定义：限差结构 + 随机项形态。"""

    limit: LimitSpec
    seed: int | None          # 种子化 ⇒ 有值；`RAND()` ⇒ None（不可复算）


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


def seeded_rand(seed: int, row: int, col: int) -> float:
    """复刻 ``_SEEDED_RAND`` 的取值（Excel 的 ``MOD(x,1)`` 与 Python ``%`` 同为取小数部分）。"""
    v = abs(math.sin((seed + row * 13 + col * 7) * 0.7391)) * 10000.0
    return math.fmod(v, 1.0)


def parse_gen_spec(sheet: str, formula: Any, value_col: int,
                   anchor_row: int = 2) -> GenSpec | None:
    """解析生成公式 ⇒ :class:`GenSpec`；限差结构不认识 ⇒ ``None``。

    ``seed`` 字段：命中种子化表达式就给种子；只有 ``RAND()`` 就给 ``None``
    （**不当作失败** —— 它只是"这次算不了"，由调用方决定 SKIP 还是报错）。
    """
    formula = formula_text(formula)
    if not isinstance(formula, str) or not formula:
        return None
    limit = parse_limit_spec(sheet, formula, value_col, anchor_row)
    if limit is None:
        return None
    m = _SEEDED.search(formula)
    return GenSpec(limit=limit, seed=int(m.group(1)) if m else None)


def compute(spec: GenSpec, row: int, lz: float | None, mf: float | None) -> float | None:
    """按模板规则算**第 ``row`` 行**的落盘值（米，模板的 ROUND 位数）。

    任一项缺失 ⇒ ``None``：

    * ``spec.seed is None``（公式是 `RAND()`）⇒ 随机不可复现；
    * ``lz``（上次值）或 ``mf``（对照值）取不到 ⇒ 无从计算。

    ⚠ ``row`` 必须传**真实行号**：种子表达式里带 ``ROW()``，每行的随机序列不同。
    """
    if spec.seed is None or lz is None:
        return None
    lim = spec.limit
    if lim.shape == "unit" and mf is None:
        return None
    r = seeded_rand(spec.seed, row, lim.value_col)
    noise_mm = r * (lim.noise_max - lim.noise_min) + lim.noise_min
    corr = _rule_correction(lim, lz, mf if mf is not None else lz, noise_mm)
    return _predict_landed(lim, lz, noise_mm, corr)
