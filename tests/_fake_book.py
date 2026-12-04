# -*- coding: utf-8 -*-
"""带**真实网格**的 fake 工作簿（2026-10-17 P2-2 第二阶段 / TODO R7）。

为什么需要它
------------
`_recording.py` 的记录代理已经就绪，但实测接入后 `writes` **稳定 0 条** ——
因为现有 fake 用 `MagicMock` 作 workbook，`template_recog` 的内容探测读到的全是
MagicMock、匹配不到任何配置签名键，于是 `_sync_config` 走"新增 0 项"分支、
**一个格子都不写**。

要拿到有意义的写入流水，工作簿必须**看起来像真模板**：A 列有配置签名键、
有日期行、有数据表。本模块提供这个最小结构。

设计原则（与记录代理的分工）
----------------------------
  · 本模块 = **夹具层**：预置内容，让 `run_core` 走真实分支；
  · `_recording.py` = **观察层**：只观察不预设。
两者不能混 —— 一旦让观察层去"猜"内容，它就不再是中立的判据。
所以本模块的网格**显式写死**，少一格就是夹具的缺陷，而不是观察层的锅。

⚠ 它只模拟 `run_core` / `template_recog` / `sheet_sync` 实际用到的 COM 面：
`Cells(r,c).Value2`（读写）、`Rows.Count`、`End(xlUp).Row`、`Sheets(name|index)`、
`Count`、`Activate`、`Save`、`Close`。多一个都不加（加多了会掩盖"某处其实没被调用"）。
"""
from __future__ import annotations

from typing import Any

XL_UP = -4162          # COM 常量：xlUp


class _End:
    """`Cells(r,c).End(xlUp)` 的替身：向上找第一个非空单元格的行号。"""

    __slots__ = ("_sheet", "_row", "_col")

    def __init__(self, sheet: Any, row: int, col: int) -> None:
        self._sheet, self._row, self._col = sheet, row, col

    @property
    def Row(self) -> int:
        for r in range(self._row, 0, -1):
            v = self._sheet._grid.get((r, self._col))
            if v is not None and str(v).strip() != "":
                return r
        return 1


class _Cell:
    """单元格替身：`Value2` / `Value` 读写，`NumberFormat` 记住但不影响值。"""

    __slots__ = ("_sheet", "_row", "_col", "numfmt")

    def __init__(self, sheet: Any, row: int, col: int) -> None:
        self._sheet, self._row, self._col = sheet, row, col
        self.numfmt = None

    @property
    def Value2(self) -> Any:
        return self._sheet._grid.get((self._row, self._col))

    @Value2.setter
    def Value2(self, v: Any) -> None:
        self._sheet.write(self._row, self._col, v)

    # COM 的 Value 与 Value2 在本项目里等价使用（Value2 用于数值/文本）
    @property
    def Value(self) -> Any:
        return self._sheet._grid.get((self._row, self._col))

    @Value.setter
    def Value(self, v: Any) -> None:
        self._sheet.write(self._row, self._col, v)

    @property
    def NumberFormat(self) -> Any:          # noqa: N802 - 对齐 COM 命名
        return self.numfmt

    @NumberFormat.setter
    def NumberFormat(self, v: Any) -> None:  # noqa: N802
        self.numfmt = v

    def End(self, direction: int = XL_UP) -> _End:   # noqa: N802
        return _End(self._sheet, self._row, self._col)


class FakeUsedRange:
    """`ws.UsedRange` 替身：只暴露预平移真正读的四个量。

    【2026-10-18 补】此前 FakeGridSheet 没有 UsedRange，`_prefill_shift_sheet` 一读就
    抛 `AttributeError("'FakeGridSheet' object has no attribute 'UsedRange'")`，被外层
    `except` 兜住后打印「宏前预平移失败…（速度回退）」——**这条警告是真 WPS 路径上不存在
    的**，于是行为快照与实现永久不一致。

    ⚠ 处置纪律：这是**夹具失真**（真 WPS 有 UsedRange），不是产品缺陷。修法是补夹具，
    **不是**用 `UPDATE_SNAPSHOTS=1` 把「预平移在 fake 下失败」固化成预期行为——那等于
    承认"测试夹具不模拟 UsedRange 是对的"，正是本轮在治的那类掩盖。
    """

    def __init__(self, r1: int, c1: int, r2: int, c2: int) -> None:
        self.Row, self.Column = r1, c1
        self.Rows = _Rows(r2 - r1 + 1)
        self.Columns = _Rows(c2 - c1 + 1)


class FakeRange:
    """`ws.Range(a, b)` 替身：`Value2` 读写直通网格（2D tuple，与 WPS 同形）。

    语义与 `test_run_core_fake.py::_Range` 保持一致（单格返回标量——真实 COM 就是
    这么做的，把单格返回成 1×1 元组会让调用方的类型判断走错分支）。
    """

    def __init__(self, sheet: Any, r1: int, c1: int, r2: int, c2: int) -> None:
        self._s, self._r1, self._c1, self._r2, self._c2 = sheet, r1, c1, r2, c2

    @property
    def Value2(self) -> Any:                        # noqa: N802 - 对齐 COM 命名
        s = self._s
        if self._r1 == self._r2 and self._c1 == self._c2:
            return s._grid.get((self._r1, self._c1))
        return tuple(tuple(s._grid.get((r, c)) for c in range(self._c1, self._c2 + 1))
                     for r in range(self._r1, self._r2 + 1))

    @Value2.setter
    def Value2(self, v: Any) -> None:                # noqa: N802
        s = self._s
        if not isinstance(v, (list, tuple)):
            s.write(self._r1, self._c1, v)
            return
        for i, row in enumerate(v):
            vals = list(row) if isinstance(row, (list, tuple)) else [row]
            for j, val in enumerate(vals):
                s.write(self._r1 + i, self._c1 + j, val)


class FakeGridSheet:
    """带网格的工作表替身。`writes` 是**这个 sheet 自己**的写入流水。"""

    def __init__(self, name: str, grid: dict[tuple[int, int], Any] | None = None,
                 rows: int = 200) -> None:
        self.Name = name
        self._grid: dict[tuple[int, int], Any] = dict(grid or {})
        self.writes: list[tuple[int, int, Any]] = []
        self.activations = 0
        # `Rows.Count`：`_last_row` 用 ws.Cells(ws.Rows.Count, c).End(xlUp).Row
        self.Rows = _Rows(rows)

    def Cells(self, row: int, col: int) -> _Cell:      # noqa: N802
        return _Cell(self, row, col)

    def Range(self, a: _Cell, b: _Cell) -> FakeRange:   # noqa: N802 - 对齐 COM 命名
        """两角定位的区域。真 COM 收 Range 对象；这里收 _Cell（本项目唯一用法）。"""
        return FakeRange(self, a._row, a._col, b._row, b._col)

    @property
    def UsedRange(self) -> FakeUsedRange:               # noqa: N802 - 对齐 COM 命名
        """内容包围盒。空网格返回 1×1（与真 WPS 对空表的观感一致）。"""
        if not self._grid:
            return FakeUsedRange(1, 1, 1, 1)
        rs = [r for (r, _) in self._grid]
        cs = [c for (_, c) in self._grid]
        return FakeUsedRange(1, 1, max(rs), max(cs))

    def write(self, row: int, col: int, value: Any) -> None:
        self._grid[(row, col)] = value
        self.writes.append((row, col, value))

    def val(self, row: int, col: int) -> Any:
        return self._grid.get((row, col))

    def Activate(self) -> None:                        # noqa: N802
        self.activations += 1


class _Rows:
    __slots__ = ("Count",)

    def __init__(self, count: int) -> None:
        self.Count = count


class _Sheets:
    """工作表集合：支持 Count / 按名 / 按下标 / 迭代（template_recog 会枚举）。"""

    def __init__(self, sheets: list[FakeGridSheet]) -> None:
        self._items = list(sheets)

    @property
    def Count(self) -> int:                            # noqa: N802
        return len(self._items)

    def __call__(self, key: Any = None) -> Any:
        if key is None:
            return self
        if isinstance(key, int):
            return self._items[key - 1]
        for s in self._items:
            if s.Name == key:
                return s
        raise KeyError("无此工作表：%r" % (key,))

    def __iter__(self):                                # type: ignore[override]
        return iter(self._items)

    def __getitem__(self, key: Any) -> FakeGridSheet:
        return self(key)


class FakeGridBook:
    """工作簿替身。`saved` / `closed` 自己计数（不再依赖 MagicMock 的 side_effect）。"""

    def __init__(self, name: str, sheets: list[FakeGridSheet],
                 full_name: str = "") -> None:
        self.Name = name
        self.FullName = full_name
        self._sheets = _Sheets(sheets)
        self.Saved = True
        self.saves = 0
        self.closes: list[Any] = []
        self.activations = 0

    @property
    def Sheets(self) -> _Sheets:                       # noqa: N802
        return self._sheets

    @property
    def Worksheets(self) -> _Sheets:                   # noqa: N802
        return self._sheets

    def Activate(self) -> None:                        # noqa: N802
        self.activations += 1

    def Save(self) -> None:                            # noqa: N802
        self.saves += 1
        self.Saved = True

    def Close(self, save_changes: Any = None) -> None:  # noqa: N802
        self.closes.append(save_changes)


# --------------------------------------------------------------------------- #
# 最小可用模板结构
# --------------------------------------------------------------------------- #
# 配置表必须命中 ≥2 个 _CONFIG_SIG 强签名键，否则 template_recog 判定"不是配置表"。
# 这里取两个**语义真实**的键（而非随便挑）：SILENT_MODE 管静默、GEN_PERIODS 管期数，
# 它们在 run_core 的配置写回路径上都真的会被读到。
CONFIG_SHEET_NAME = "_WeatherConfig"
CONFIG_GRID: dict[tuple[int, int], Any] = {
    (1, 1): "参数名", (1, 2): "值",
    (2, 1): "SILENT_MODE", (2, 2): "1",
    (3, 1): "GEN_PERIODS", (3, 2): "3",
    (4, 1): "GEN_DATE_LIST", (4, 2): "2026-01-01,2026-01-08",
}
DATA_SHEET_NAME = "原始数据"
DATA_GRID: dict[tuple[int, int], Any] = {
    (1, 1): "测点编号", (1, 2): "日期", (1, 3): "本次变化量(mm)",
    (2, 1): "JC-001", (2, 2): "2026-01-01", (2, 3): 1.2,
    (3, 1): "JC-002", (3, 2): "2026-01-01", (3, 3): -0.8,
}


def make_book(name: str = "汇总表.xlsm", *, with_data: bool = True) -> FakeGridBook:
    """造一个"像模板"的工作簿（配置表 + 可选数据表）。"""
    sheets = [FakeGridSheet(CONFIG_SHEET_NAME, CONFIG_GRID)]
    if with_data:
        sheets.append(FakeGridSheet(DATA_SHEET_NAME, DATA_GRID))
    return FakeGridBook(name, sheets, full_name=name)
