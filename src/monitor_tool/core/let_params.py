"""从 LET 生成公式里**只读**取出表级随机参数（界面展示用）。

背景：垂直位移 / 坑外水位这一族表把噪声区间、限差、步长**写死在公式字面量**里
（``LET(_xlpm.NoiseMin_mm,-1.6,…)``），根本没有参数格 ⇒ ``random_inject._read_random_values``
读不到它们。界面上的「留空 = 沿用表级参数」因此显示不出默认值，用户只能猜。

本模块只做一件事：从生成公式里把这几个字面量读出来给界面看。**不写回模板、不参与求值**，
也不与逐点覆盖冲突 —— 逐点覆盖仍由 ``point_effect`` 在求值时替换字面量。

⚠ 必须兼容 ``ArrayFormula``：WPS 存盘后 LET 会变成数组公式对象（有 ``.text`` 不是 ``str``），
直接用 ``isinstance(v, str)`` 会静默跳过（离线测不出的形态，见公式文本归一 ``text_of``）。
"""
from __future__ import annotations

import re
from typing import Any

from monitor_tool.core.formula_write_plan import text_of

#: ``_xlpm.NoiseMin_mm,-1.6,`` / ``_xlpm.NoiseMax,0.5,`` —— 只认字面量，不认表达式
_TOKEN_RE = re.compile(
    r"_xlpm\.(NoiseMin|NoiseMax|MaxDeviation|CorrectionStep)(?:_[A-Za-z]+)?\s*,\s*"
    r"(-?\d+(?:\.\d+)?)\s*,")

_FIELD = {
    "NoiseMin": "noise_min",
    "NoiseMax": "noise_max",
    "MaxDeviation": "alarm",
    "CorrectionStep": "step",
}


def read_let_spec(ws: Any, *, max_rows: int = 4, max_cols: int = 24) -> dict[str, float | None]:
    """扫前几行/列找含 ``_xlpm.NoiseMin`` 的公式，读出四个字面量。

    找不到 ⇒ 空字典（调用方据此显示"读不到"，**不填 0** —— 0 会被误当成真实默认值）。
    """
    for r in range(1, min(int(ws.max_row or 0), max_rows) + 1):
        for c in range(1, min(int(ws.max_column or 0), max_cols) + 1):
            formula = text_of(ws.cell(r, c).value)
            if "_xlpm.NoiseMin" not in formula:
                continue
            found: dict[str, float | None] = {}
            for m in _TOKEN_RE.finditer(formula):
                key = _FIELD.get(m.group(1))
                if key:
                    found[key] = float(m.group(2))
            if "noise_min" in found or "noise_max" in found:
                return found
    return {}


def unit_of_let(ws: Any, *, max_rows: int = 4, max_cols: int = 24) -> str:
    """``_xlpm.NoiseMin_mm`` 这种带 ``_mm`` 后缀的族，落盘单位是 mm。"""
    for r in range(1, min(int(ws.max_row or 0), max_rows) + 1):
        for c in range(1, min(int(ws.max_column or 0), max_cols) + 1):
            if "_xlpm.NoiseMin_mm" in text_of(ws.cell(r, c).value):
                return "mm"
    return ""
