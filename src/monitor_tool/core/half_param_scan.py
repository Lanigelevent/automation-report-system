# -*- coding: utf-8 -*-
"""TM-27：把 `param_shape` 的「半参数化」检测器用到**整本工作簿**上（预检用）。

为什么单独一个模块
------------------
`core/template_precheck.py` 有**行数预算（286，顶格）**，而"遍历整簿 + 上限 + 截断"
属于扫描细节，不该占预检本体的行数。预检只负责把这里的结果转成 `Finding` 并记账。

口径（TM-27：在用模板不得含 ≥2 偏移项）
--------------------------------------
* 只扫**含 `LET(` 的公式格**：形态检测器要求 LET 结构，扫别的格没有意义；
* 格数上限 **50 万**（真模板实测 ~20 万格 / 0.35s）；超限**返回 truncated=True**，
  由调用方记 `skipped` —— 截断必须可见，不能当"查过没问题"；
* 四类形态的人话在 `KIND_TEXT`，与 `param_shape` 的 `A1/A2/A3/LIM` 一一对应（改一处要同改）。
"""
from __future__ import annotations

from typing import Any

#: 扫描格数上限。只防"幻影 UsedRange"（曾见 WPS 视角 15511 列）把预检拖成分钟级。
DEFAULT_MAX_CELLS = 500_000

#: 形态代码 → 人话（与 `param_shape` 的四类一一对应）
KIND_TEXT = {
    "A1": "噪声幅值写死（RAND()*字面量）",
    "A2": "噪声下界写死（…-字面量）",
    "A3": "限差阈值写死（ABS(...)>字面量）",
    "LIM": "修正步长写死（CEILING(…,字面量)）",
}

#: 一条命中的说明文案（预检 `Finding.detail` 用它）
DETAIL_TMPL = "公式里有半参数化形态：%s"

#: 一条命中的处置建议（预检 `Finding.action` 用它）
ACTION = "改成全参数化（引用参数格），或确认这处写死有依据（客户模板属客户资产，改公式需人工）"


def scan_workbook(wb: Any, *, max_cells: int = DEFAULT_MAX_CELLS):
    """扫描整簿，返回 ``(hits, scanned, truncated)``。

    ``hits`` 的元素是 ``(sheet_name, coordinate, [kind, ...])``；``truncated=True``
    表示撞到上限提前返回（调用方必须记 `skipped`）。
    """
    from monitor_tool.core.param_shape import half_parameterized  # ADR-3-lazy

    hits: list[tuple[str, str, list[str]]] = []
    scanned = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                scanned += 1
                if scanned > max_cells:
                    return hits, scanned, True
                value = cell.value
                if not isinstance(value, str) or "let(" not in value.lower():
                    continue
                found = half_parameterized(value)
                if found:
                    hits.append((ws.title, cell.coordinate, found))
    return hits, scanned, False


def describe(kinds: list[str]) -> str:
    """把形态代码列表转成人话（未知代码原样保留，不静默吞）。"""
    return "、".join(KIND_TEXT.get(k, k) for k in kinds)


__all__ = ["ACTION", "DEFAULT_MAX_CELLS", "DETAIL_TMPL", "KIND_TEXT", "describe", "scan_workbook"]
