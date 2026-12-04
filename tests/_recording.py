# -*- coding: utf-8 -*-
"""给 fake 工作簿挂"单元格写入流水"（2026-10-17 P2-2 第二阶段）。

要解决什么
----------
第一阶段的行为快照能抓「少跑一轮 / 顺序变了 / 退出铁律破了」，但**抓不到"写错了值"** ——
因为现有 fake 用 `MagicMock` 作 workbook，没有单元格面。而拆分 `_run`/`_run_rounds`
最危险的情形恰恰是：宏调了 3 次、result 字段也都对，**但某个单元格写到了别的行/列**。

本模块给 MagicMock 套一层**记录代理**：
  · `wb.Worksheets(name)` → 代理 sheet；`sheet.Cells(r, c)` → 代理 cell；
  · 对 cell 的 `Value2` / `Value` **赋值**时记一条 `(sheet, row, col, kind, value)`；
  · 其余一切（`Save` 的 side_effect、`End(xlUp)`、`NumberFormat`、未定义的属性）
    原样透传给 inner —— **行为零变更**，这是硬约束：一旦代理改变了行为，
    快照就不再是"真机行为的替身"，而是"代理自身的行为"。

为什么不用项目里已有的 `FakeSheet`
----------------------------------
`FakeSheet` 是一个**真网格**（`_grid` dict），用它就得先把模板内容（配置表键值、
日期行、开关区…）全部造出来让它"看起来像真模板"。那是重建夹具，不是记录 ——
而且一旦漏造一个单元格，`run_core` 就会走另一条分支，快照从此不可信。
记录代理不预设任何内容，**只观察**，所以它不会把 fake 变成"另一种实现"。
"""
from __future__ import annotations

from typing import Any


class CellLog:
    """写入流水（按发生顺序）。"""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def record(self, sheet: str, row: int, col: int, kind: str, value: Any) -> None:
        self.items.append({"sheet": sheet, "row": row, "col": col,
                           "kind": kind, "value": value})

    def as_rows(self) -> list[list[Any]]:
        """归一成可直接进 JSON 的紧凑形态：`[sheet, row, col, kind, value]`。"""
        return [[i["sheet"], i["row"], i["col"], i["kind"], i["value"]]
                for i in self.items]


class _RecCell:
    """单元格代理：拦 `Value2` / `Value` 的赋值，其余透传。"""

    __slots__ = ("_inner", "_log", "_sheet", "_row", "_col")

    def __init__(self, inner: Any, log: CellLog, sheet: str, row: int, col: int) -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_log", log)
        object.__setattr__(self, "_sheet", sheet)
        object.__setattr__(self, "_row", row)
        object.__setattr__(self, "_col", col)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("Value2", "Value"):
            self._log.record(self._sheet, self._row, self._col, name, value)
        setattr(self._inner, name, value)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _RecSheet:
    """工作表代理：拦 `Cells(r, c)`（含 `Cells[r, c]` 的等价写法），其余透传。"""

    __slots__ = ("_inner", "_log", "_name", "_cells")

    def __init__(self, inner: Any, log: CellLog, name: str) -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_log", log)
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_cells", {})

    def Cells(self, row: Any = None, col: Any = None) -> Any:  # noqa: N802 - 对齐 COM 命名
        """按位置缓存 cell 代理（同一格多次读写复用同一个包装对象）。"""
        key = (row, col)
        cached = self._cells.get(key)
        if cached is None:
            inner = self._inner.Cells(row, col)
            cached = _RecCell(inner, self._log, self._name, row, col)
            self._cells[key] = cached
        return cached

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        # 对 sheet 的属性赋值（如 Name / Visible）一律透传，避免代理比 inner 更"严格"
        setattr(self._inner, name, value)


class RecBook:
    """工作簿代理：拦 `Worksheets(name)` / `Sheets(name)`，其余透传（含 Save 的 side_effect）。"""

    __slots__ = ("_inner", "_log", "_label", "_sheets")

    def __init__(self, inner: Any, log: CellLog, label: str) -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_log", log)
        object.__setattr__(self, "_label", label)
        object.__setattr__(self, "_sheets", {})

    def _sheet(self, key: Any) -> Any:
        cached = self._sheets.get(key)
        if cached is None:
            inner = self._inner.Worksheets(key)
            cached = _RecSheet(inner, self._log, "%s/%s" % (self._label, key))
            self._sheets[key] = cached
        return cached

    # 项目里两条取表路径都见过（run_core 用 Worksheets、random_inject 也用 Worksheets；
    # Sheets 是 COM 的别名）—— 两个都拦，否则某些分支的写入会漏记。
    def Worksheets(self, key: Any = None) -> Any:  # noqa: N802
        if key is None:
            return self._inner.Worksheets
        return self._sheet(key)

    def Sheets(self, key: Any = None) -> Any:  # noqa: N802
        if key is None:
            return self._inner.Sheets
        return self._sheet(key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        # 只读语义：对 wb 的属性赋值一律透传（例如 Saved = True）
        setattr(self._inner, name, value)
