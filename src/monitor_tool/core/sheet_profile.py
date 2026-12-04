# -*- coding: utf-8 -*-
"""表结构画像的**纯函数**实现（宏 ``MF_DetectSheet`` 的 Python 对应物）。

为什么要它（2026-11-08 §272）
-----------------------------
目标方向是「软件侧做全部运算与回填，JSA 宏只做机械操作」。搬之前先得有一份**看得懂表结构**的
纯计算 —— 否则 Python 连"哪一列是日期列、哪一列是点号、数据块从哪行到哪行"都不知道，
所谓"算好每期每测点的值"无从谈起。

本模块只做**读快照 → 算画像**：真正的 COM 读取由调用方提供 :class:`SheetSnapshot`，
因此它可以完全离线测试（构造快照即可，不必起 WPS）。

逐字对齐的依据
--------------
`MF_DetectSheet`（模板 ``xl/JDEData.bin`` 解码后 4441 行起，9 步）+ 六个辅助函数
（``_mfVal`` / ``_mfIsMerged`` / ``_mfMergedVal`` / ``_mfIsDate`` / ``_mfNormDate`` /
``_mfIsEmpty``）。**日期口径不另立一份**：序列号区间复用
:data:`monitor_tool.core.date_conv.serial_date`（与宏 ``XL_SERIAL_MIN/MAX`` = 20000/80000 同源）。

⚠ 本模块**不写表**、不持 COM 句柄、不做网络请求 —— 只产出不可变的 :class:`SheetProfile`。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol, Sequence

from monitor_tool.core.date_conv import serial_date
from monitor_tool.core.sampling_wiring import first_date_run_from_row1

#: 宏 ``_mfNormDate`` 认的字符串日期形态（``YYYY-MM-DD`` / ``YYYY/MM/DD``，后段可省略）。
_STR_DATE = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2})")

#: 方向标签的判据（宏用 ``/方向/.test(a)``）。
_DIR_MARK = "方向"

#: 二次键列的表头排除规则（``/^初始/``）。
_SECONDARY_EXCLUDE = "初始"

#: 点号列探测只看前面这么多行（宏 ``Math.min(maxRow, 60)``）。
_POINT_SCAN_ROWS = 60


class SheetSnapshot(Protocol):
    """工作表**只读快照**的访问接口（COM 侧只需实现这五个成员）。

    1-based 行列号，与 WPS/Excel 一致；空单元格一律给 ``None``。
    """

    max_row: int
    max_col: int

    def row_values(self, r: int) -> Sequence[Any]:
        """整行取值（长度至少 ``max_col``，缺位用 ``None`` 补齐）。"""

    def value(self, r: int, c: int) -> Any:
        """单格取值（越界/异常一律 ``None``，与宏 ``_mfVal`` 的 try/catch 同义）。"""

    def is_merged(self, r: int, c: int) -> bool:
        """该格是否处于合并区（宏 ``Cells(r,c).MergeCells``）。"""

    def merged_value(self, r: int, c: int) -> Any:
        """该格所在的合并区左上角值（未合并时等同 :meth:`value`）。"""


@dataclass(frozen=True)
class DateCol:
    """一个日期列（列号 + 归一化后的 ``YYYY-MM-DD``）。"""

    col: int
    date: str


@dataclass(frozen=True)
class Block:
    """一个数据块（无方向标签时整表一块；有方向标签时每个标签行一块）。"""

    index: int
    label: str
    header_row: int
    first_row: int
    last_row: int
    date_cols: tuple[DateCol, ...]


@dataclass(frozen=True)
class SheetProfile:
    """表结构画像（12 个字段，与宏 ``MF_DetectSheet`` 的返回对象一一对应）。"""

    family: str
    point_id_col: int
    secondary_key_col: int
    merged_point: bool
    has_direction: bool
    first_date_col: int
    date_cols: tuple[DateCol, ...]
    blocks: tuple[Block, ...]
    append_col: int
    analysis_boundary: int
    max_row: int
    max_col: int
    pid_col_header: str


def normalize_date(v: Any) -> str | None:
    """把单元格值归一成 ``YYYY-MM-DD``；不是日期形态就返回 ``None``。

    对应宏 ``_mfIsDate`` + ``_mfNormDate`` 的组合语义：
    * 序列号（``serial_date`` 能解出来）⇒ 换算；
    * 字符串匹配 ``^YYYY[-/]MM[-/]DD`` ⇒ 取前三段（**不校验真实日历合法性**，与宏一致）；
    * 其余 ⇒ ``None``。
    """
    d = serial_date(v)
    if d is not None:
        return "%04d-%02d-%02d" % (d.year, d.month, d.day)
    if isinstance(v, str):
        m = _STR_DATE.match(v)
        if m:
            return "%s-%s-%s" % (m.group(1), m.group(2), m.group(3))
    return None


def _is_empty(v: Any) -> bool:
    """宏 ``_mfIsEmpty``：``null`` / ``undefined`` / 空串 三种才算空（``0`` 不算）。"""
    return v is None or v == ""


def _first_scalar_row(block: Any, need: int) -> list[Any] | None:
    """从 COM 的 ``Value2`` 嵌套结构里剥出一段「元素全是标量」的行；剥不出 ⇒ ``None``。

    真实形态（WPS/Excel）：单格 = 标量；单行 = ``((v1…vn),)``；多行 = ``((…),(…))``。
    测试假件可能再多包一层 ⇒ 统一「剥到元素不是容器为止」，取长度 ≥ ``need`` 的第一行。
    """
    cur = block
    for _ in range(4):
        if not isinstance(cur, (list, tuple)) or not cur:
            return None
        head = cur[0]
        if isinstance(head, (list, tuple)):
            cur = head
            continue
        vals = list(cur)
        if len(vals) >= need:
            return vals[:need]
        return None
    return None


def is_date_cell(v: Any) -> bool:
    """该格是否"日期列"（**严格口径**：只认日期对象/序列号，不认字符串）。

    复用 ``sampling_wiring.first_date_run_from_row1`` 的判定（单元素列表的连续段
    就是它自己）⇒ 「什么算日期」全仓只有一处实现，不在这里再抄一遍。
    """
    return bool(first_date_run_from_row1([v]))


def _dates_in_row(snap: SheetSnapshot, r: int) -> list[DateCol]:
    """该行的「首段连续日期列」（判定复用单源，日期值再归一成 YYYY-MM-DD）。"""
    vals = list(snap.row_values(r))
    return [DateCol(col=c, date=normalize_date(snap.value(r, c)) or "")
            for c in first_date_run_from_row1(vals)]


def _direction_labels(snap: SheetSnapshot) -> list[tuple[int, str]]:
    """A 列里带「方向」字样的行（宏用 ``typeof a === "string" && /方向/``）。"""
    labels: list[tuple[int, str]] = []
    for r in range(1, snap.max_row + 1):
        a = snap.value(r, 1)
        if isinstance(a, str) and _DIR_MARK in a:
            labels.append((r, a))
    return labels


def _point_id_col(snap: SheetSnapshot, dir_labels: list[tuple[int, str]]) -> int:
    """点号列：有方向标签 ⇒ B 列；否则 A 列前 60 行有非空字符串 ⇒ A 列，否则 B 列。"""
    if dir_labels:
        return 2
    for r in range(2, min(snap.max_row, _POINT_SCAN_ROWS) + 1):
        av = snap.value(r, 1)
        if isinstance(av, str) and av:
            return 1
    return 2


def _secondary_key_col(snap: SheetSnapshot, pid_col: int) -> int:
    """二次键列：点号列出现重复值 ⇒ 取点号列右侧第一列（表头以「初始」开头则放弃）。"""
    seen: set[str] = set()
    dup = False
    for r in range(2, snap.max_row + 1):
        v = snap.merged_value(r, pid_col)
        if _is_empty(v):
            continue
        key = str(v)
        if key in seen:
            dup = True
            break
        seen.add(key)
    if not dup:
        return 0
    cand = pid_col + 1
    if cand > snap.max_col:
        return 0
    h = snap.value(1, cand)
    if isinstance(h, str) and h.startswith(_SECONDARY_EXCLUDE):
        return 0
    return cand


def _merged_point(snap: SheetSnapshot, pid_col: int) -> bool:
    """点号列是否被纵向合并（支撑轴力 / 地墙应力那类表）。"""
    for r in range(2, snap.max_row + 1):
        if snap.is_merged(r, pid_col):
            return True
    return False


def _build_blocks(
    snap: SheetSnapshot, dir_labels: list[tuple[int, str]], date_cols: list[DateCol]
) -> list[Block]:
    """划分数据块：无方向标签 ⇒ 整表一块；有 ⇒ 每个标签行一块（日期列取块头行）。"""
    if not dir_labels:
        return [Block(index=0, label="", header_row=1, first_row=2,
                      last_row=snap.max_row, date_cols=tuple(date_cols))]
    blocks: list[Block] = []
    for i, (row, label) in enumerate(dir_labels):
        next_row = dir_labels[i + 1][0] if i + 1 < len(dir_labels) else snap.max_row + 1
        blocks.append(Block(
            index=i,
            label=label,
            header_row=row,
            first_row=row + 1,
            last_row=next_row - 1,
            date_cols=tuple(_dates_in_row(snap, row)),
        ))
    return blocks


def _append_col(snap: SheetSnapshot, date_cols: list[DateCol], first_date_col: int) -> int:
    """追加列位置：连续日期段末列 + 1；该格非空或处于合并 ⇒ 退到整表最右列 + 1（绝不覆盖）。"""
    if date_cols:
        cand = date_cols[-1].col + 1
    else:
        cand = (first_date_col - 1 if first_date_col > 1 else snap.max_col) + 1
    if not _is_empty(snap.value(1, cand)) or snap.is_merged(1, cand):
        return snap.max_col + 1
    return cand


def _analysis_boundary(snap: SheetSnapshot, first_date_col: int) -> int:
    """分析区边界：行 1 里首个「非空且不是日期」的列（自动填充只许写它左边）。"""
    for c in range(first_date_col, snap.max_col + 1):
        v = snap.value(1, c)
        # 用严格口径（is_date_cell）：宏把「字符串日期」也当分析区起点，
        # 若这里用 normalize_date 判日期，边界会往右偏。
        if not _is_empty(v) and not is_date_cell(v):
            return c
    return snap.max_col + 1


def _family(has_direction: bool, pid_col: int, secondary: int, merged: bool) -> str:
    """格式族（F1/F2/F3/F4），与宏的判定顺序**逐条对齐**（顺序换了结果就变）。"""
    if has_direction:
        return "F3_双块_北东方向"
    if pid_col == 2 and secondary == 0:
        return "F2_单块_点号在B列"
    if secondary != 0 or merged:
        return "F4_点号深度多行"
    return "F1_单块_点号在A列"


class WsSnapshot:
    """把 COM 工作表（``ws``）包成 :class:`SheetSnapshot`（**鸭子类型，不 import win32com**）。

    与宏的读法逐条对齐：``UsedRange`` 定边界、``Cells(r,c).Value2`` 取值、
    ``Cells(r,c).MergeCells`` 判合并、``MergeArea.Cells(1,1).Value2`` 取左上角。
    任何读失败都**降级成空/未合并**（宏的 ``try/catch`` 同义），绝不抛给画像层。
    """

    def __init__(self, ws: Any) -> None:
        self._ws = ws
        used = ws.UsedRange
        self.max_row = int((used.Row or 1) + (used.Rows.Count or 1) - 1)
        self.max_col = int((used.Column or 1) + (used.Columns.Count or 1) - 1)

    def row_values(self, r: int) -> list[Any]:
        """整行取值：先试一次 ``Range`` 批量读，**剥层失败就逐格回退**。

        ⚠ COM 的 ``Range(...).Value2`` 形态随实现而变：真实 WPS 单行是
        ``((v1, v2, …),)``，而单格是标量、多行是 ``((…), (…))``；测试里的假 COM
        还可能再包一层。⇒ 这里**剥到「元素是标量」为止**，拿第一段长度够的行；
        剥不出来就逐格读（慢但绝不会把结构当值）。
        """
        try:
            block = self._ws.Range(self._ws.Cells(r, 1),
                                   self._ws.Cells(r, self.max_col)).Value2
        except Exception:  # noqa: BLE001 — 批量读失败 ⇒ 走逐格
            block = None
        vals = _first_scalar_row(block, self.max_col)
        if vals is not None:
            return vals
        return [self.value(r, c) for c in range(1, self.max_col + 1)]

    def value(self, r: int, c: int) -> Any:
        """单格取值（越界/异常 ⇒ ``None``，与宏 ``_mfVal`` 同义）。"""
        try:
            return self._ws.Cells(r, c).Value2
        except Exception:  # noqa: BLE001
            return None

    def is_merged(self, r: int, c: int) -> bool:
        """是否处于合并区（宏 ``Cells(r,c).MergeCells``）。"""
        try:
            return bool(self._ws.Cells(r, c).MergeCells)
        except Exception:  # noqa: BLE001
            return False

    def merged_value(self, r: int, c: int) -> Any:
        """合并区左上角的值（宏 ``_mfMergedVal``）。"""
        try:
            return self._ws.Cells(r, c).MergeArea.Cells(1, 1).Value2
        except Exception:  # noqa: BLE001
            return self.value(r, c)


def detect_sheet(snap: SheetSnapshot) -> SheetProfile:
    """读快照 → 算画像（宏 ``MF_DetectSheet`` 的九步，纯函数、无副作用）。"""
    date_cols = _dates_in_row(snap, 1)
    first_date_col = date_cols[0].col if date_cols else snap.max_col + 1

    dir_labels = _direction_labels(snap)
    pid_col = _point_id_col(snap, dir_labels)
    secondary = _secondary_key_col(snap, pid_col)
    merged = _merged_point(snap, pid_col)

    header = snap.value(1, pid_col)
    return SheetProfile(
        family=_family(bool(dir_labels), pid_col, secondary, merged),
        point_id_col=pid_col,
        secondary_key_col=secondary,
        merged_point=merged,
        has_direction=bool(dir_labels),
        first_date_col=first_date_col,
        date_cols=tuple(date_cols),
        blocks=tuple(_build_blocks(snap, dir_labels, date_cols)),
        append_col=_append_col(snap, date_cols, first_date_col),
        analysis_boundary=_analysis_boundary(snap, first_date_col),
        max_row=snap.max_row,
        max_col=snap.max_col,
        pid_col_header=header if isinstance(header, str) else "点号",
    )
