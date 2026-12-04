# -*- coding: utf-8 -*-
"""T1 预平移**写入路径**的行为守卫（`core/run_core.py::_prefill_shift_sheet` 等）。

为什么要有（2026-10-20 · T1 重新启用的前置③）
------------------------------------------------
预平移（宏前在 Python 侧预演宏的「本次→上次」平移）是**唯一**一条"工具自己写值"
的路径 —— 正是它让 E1-b「本轮是否触发修正」将来可判。但它此前**零用例覆盖**
（原夹具的配置表带下划线前缀 ⇒ 恒被跳过 ⇒ n_sheets 恒 0）⇒ 一旦启用，写错就是
**「上次」列永久停在错值、且无任何报错**（历史教训：Cody 2026-10-18 审查）。

本守卫**不打 WPS**：用假 COM（2D 网格）覆盖写入路径的**行为**（ADR-6：不读源码
做字面断言，只看实际写出去的数据）。

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 「本次→上次」逐行复制（值中立：只写「本次」有值的行）
  ② 「本次」为空（None）的行 ⇒ **目标格完全不写**（宏的 `if (v !== null)`；
     写回旧「上次」缓存值会把目标格里的公式换成静态值 —— 2026-10-20 修）
  ③ 「本期/上期」前缀同样识别
  ④ 后缀不匹配的列**不配对**（不得写）
  ⑤ 非空源行**无条件写**（宏没有「值相等就跳过」的捷径 ⇒ 中间态必须同源）
  ⑥ 写入必须是**二维数组**（一维会被 WPS 静默填成同值 ⇒ 整列被写成同一个数）
  ⑦ 无表头对 / 尺寸不足 ⇒ 零写入、返回 False
  ⑧ 批量读长度不符 ⇒ 退回逐格，**长度必须补齐**（否则 zip 静默截断 ⇒ 半平移）
  ⑨ 宏闸门布尔判定与 JSA 逐字一致（空值⇒true；非 "true"⇒false；**不 trim**）
  ⑩ 闸门**fail-closed**（读不到 / 非 true ⇒ 不允许平移）
  ⑪ T1 状态**三态**可区分：disabled / applied / fallback（fallback ≠ disabled）
  ⑫ **二次平移校正**：宏前的显式重算会推进 `=上次+1` 的「本次」，宏再平移 ⇒ 多走一期
     ⇒ 宏后按平移前快照把「上次」校正回运行前「本次」；宏失败则整体回滚。
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# 【§99 行数债轮 · 2026-10-24】T1 平移链已搬到 core/run_shift.py。
#   ⚠ **打桩目标是「名字被解析的那个模块的命名空间」**，不是「函数定义在哪」：
#     本套件直接调 `_prefill_shift_sheet` 等函数，其内部调用的 `_disk_log`
#     在 **run_shift** 的命名空间里解析 ⇒ 持久化日志通道的打桩必须打在 `_shift`
#     （打在 `_rc` 上是**空转** ⇒ 射针不响 ⇒ 用例"看着绿实际没被打桩"的假绿）。
import monitor_tool.core.run_shift as _shift  # noqa: E402  （【§99】平移链的生产模块：链内调用在这里解析）
from monitor_tool.core.run_core import (  # noqa: E402
    T1_STATE_APPLIED,
    T1_STATE_DISABLED,
    T1_STATE_FALLBACK,
    T1_STATES,
    _disabled_sheets_for_shift,
    _macro_flag,
    _macro_gate_allows_shift,
    _prefill_shift_sheet,
    _restore_shift_plan,
    t1_state,
)

XL_UP = -4162  # xlUp（只用于假 COM 的 End(xlUp)）


# --------------------------------------------------------------------------- #
# 假 COM：2D 网格 + Range/Cells/UsedRange/End
# --------------------------------------------------------------------------- #
class _FakeCell:
    def __init__(self, ws: "_FakeSheet", row: int, col: int) -> None:
        self._ws = ws
        self.Row = row
        self.Column = col

    @property
    def Value2(self):  # noqa: N802 - 模拟 COM 命名
        return self._ws.get(self.Row, self.Column)

    @Value2.setter
    def Value2(self, v) -> None:  # noqa: N802
        self._ws.cell_writes.append((self.Row, self.Column, v))
        self._ws.set(self.Row, self.Column, v)

    def End(self, _direction: int) -> "_FakeCell":  # noqa: N802
        """`End(xlUp)`：本列最后一个有数据行（同列自下往上找）。"""
        r = 1
        for i in range(self.Row, 0, -1):
            if self._ws.get(i, self.Column) is not None:
                r = i
                break
        return _FakeCell(self._ws, r, self.Column)


class _FakeRange:
    def __init__(self, ws: "_FakeSheet", a: _FakeCell, b: _FakeCell) -> None:
        self._ws = ws
        self.r1, self.r2 = min(a.Row, b.Row), max(a.Row, b.Row)
        self.c1, self.c2 = min(a.Column, b.Column), max(a.Column, b.Column)
        self.truncate_read = False   # 模拟"批量读长度不符"

    @property
    def Value2(self):  # noqa: N802
        block = [[self._ws.get(r, c) for c in range(self.c1, self.c2 + 1)]
                 for r in range(self.r1, self.r2 + 1)]
        return block[:1] if self.truncate_read else block

    @Value2.setter
    def Value2(self, v) -> None:  # noqa: N802
        if self._ws.fail_array_write:
            raise RuntimeError("合并单元格：数组写失败")
        self._ws.writes.append((self.r1, self.c1, self.r2, self.c2, v))
        rows = v if isinstance(v, (list, tuple)) else [v]
        for i, row in enumerate(rows):
            cells = row if isinstance(row, (list, tuple)) else [row]
            for j, val in enumerate(cells):
                self._ws.set(self.r1 + i, self.c1 + j, val)


class _FakeUsedRange:
    def __init__(self, ws: "_FakeSheet") -> None:
        self.Row = 1
        self.Column = 1
        self.Rows = type("R", (), {"Count": ws.nrows})()
        self.Columns = type("C", (), {"Count": ws.ncols})()


class _FakeSheet:
    """最小可用的工作表假体（够 `_prefill_shift_sheet` / `_last_row` 用）。"""

    def __init__(self, name: str, grid: list[list]) -> None:
        self.Name = name
        self._grid = [list(row) for row in grid]
        self.nrows = len(self._grid)
        self.ncols = max((len(r) for r in self._grid), default=0)
        self.writes: list[tuple] = []
        self.cell_writes: list[tuple] = []
        self.fail_array_write = False   # 模拟"数组写失败（合并单元格等）"
        self.Rows = type("R", (), {"Count": max(self.nrows, 1)})()
        self.Columns = type("C", (), {"Count": max(self.ncols, 1)})()
        self.truncate_bulk_read = False   # 模拟"批量读长度不符"

    def get(self, r: int, c: int):
        if 1 <= r <= self.nrows and 1 <= c <= len(self._grid[r - 1]):
            return self._grid[r - 1][c - 1]
        return None

    def set(self, r: int, c: int, v) -> None:
        while len(self._grid) < r:
            self._grid.append([])
        row = self._grid[r - 1]
        while len(row) < c:
            row.append(None)
        row[c - 1] = v

    def insert_col(self, c: int, header=None) -> None:
        """模拟宏**插入**一列（追加日期列的真实行为：右侧列号整体 +1）。"""
        for row in self._grid:
            row.insert(c - 1, None)
        self._grid[0][c - 1] = header
        self.ncols = max((len(r) for r in self._grid), default=0)

    def Cells(self, r: int, c: int) -> _FakeCell:  # noqa: N802
        return _FakeCell(self, r, c)

    def Range(self, a: _FakeCell, b: _FakeCell) -> _FakeRange:  # noqa: N802
        rng = _FakeRange(self, a, b)
        if self.truncate_bulk_read:
            # 批量读**少给几行**（真实 WPS 偶尔出现）⇒ 读侧必须退回逐格；
            # **写**不受影响（写路径必须仍是完整的二维数组写）。
            rng.truncate_read = True
        return rng

    @property
    def UsedRange(self):  # noqa: N802
        return _FakeUsedRange(self)


# --------------------------------------------------------------------------- #
# ① ③ 基本平移（两种前缀）
# --------------------------------------------------------------------------- #
def test_cur_to_prev_copies_values() -> None:
    """「本次→上次」：上次列被写成本次列的值（值中立）。"""
    ws = _FakeSheet("地表垂直位移", [
        ["点号", "本次高程", "上次高程"],
        ["P1", 10.5, 10.1],
        ["P2", 11.5, 11.1],
    ])
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(2, 3) == 10.5
    assert ws.get(3, 3) == 11.5


def test_cur_to_prev_period_prefix() -> None:
    """「本期/上期」前缀同样识别（4 张表用的是这一组前缀）。"""
    ws = _FakeSheet("墙身测斜", [
        ["点号", "本期变化", "上期变化"],
        ["P1", 0.6, 0.2],
    ])
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(2, 3) == 0.6


# --------------------------------------------------------------------------- #
# ② null 语义：本次为空 ⇒ 保留上次旧值
# --------------------------------------------------------------------------- #
def test_none_in_current_keeps_previous_value() -> None:
    """「本次」为空（None）的行 ⇒ **保留**「上次」旧值（宏的 `if (v !== null)`）。"""
    ws = _FakeSheet("水压力", [
        ["点号", "本次值", "上次值"],
        ["P1", 1.0, 0.5],
        ["P2", None, 0.7],     # 本次没值 ⇒ 上次保持 0.7
    ])
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(2, 3) == 1.0
    assert ws.get(3, 3) == 0.7, "本次为空的行不得被清空"


def test_none_in_current_does_not_touch_target_cell() -> None:
    """🔴 **源为空的行 ⇒ 目标格必须逐字节不变**（不许写回缓存值）。

    为什么这是硬要求（2026-10-20 与 JSA 逐条比对查实）：宏的
    `_mfShiftCurrentToPrevious` 明确**不写**这些格 —— 注释原文「目标格可能带公式，
    写回缓存值会毁掉公式」。⇒ 旧版 Python 实现把整列都写了（源空处写回旧的
    「上次」**缓存值**）⇒ **把公式换成了静态值** ⇒ 一旦启用 T1 就会破坏
    「上次」列的公式（宏随后只修 NA/水位/累计三类，其余列的公式就永久丢了）。
    ⇒ 这里用**公式哨兵**（格内放一个公式字符串）断言"压根没碰过"。
    """
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次值", "上次值"],
        ["P1", 1.0, "=X2"],     # 目标格带公式
        ["P2", None, "=X3"],    # 源为空 ⇒ 该格必须**原样不动**
    ])
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(3, 3) == "=X3", "源为空的行，目标格必须逐字节不变（公式不得被写成值）"
    assert (3, 3, "=X3") not in ws.cell_writes, \
        "源为空的行**不得发生任何写**（宏语义）：%r" % (ws.cell_writes,)


# --------------------------------------------------------------------------- #
# ②b 写入形态：头部连续非空段 ⇒ 一次二维数组写；其余非空行 ⇒ 逐格写
# --------------------------------------------------------------------------- #
def test_head_segment_array_write_and_tail_per_cell() -> None:
    """与宏同形态：头部**连续非空段**一次二维数组写，段后非空行**逐格**写。"""
    ws = _FakeSheet("地表垂直位移", [
        ["点号", "本次高程", "上次高程"],
        ["P1", 1.0, 0.1],
        ["P2", 2.0, 0.2],
        ["P3", None, 0.3],     # 空 ⇒ 打断连续段
        ["P4", 4.0, 0.4],     # 段后非空 ⇒ 逐格写
    ])
    assert _prefill_shift_sheet(ws) is True
    assert len(ws.writes) == 1, "头部连续段应只发生**一次**数组写：%r" % (ws.writes,)
    _r1, _c1, _r2, _c2, payload = ws.writes[0]
    assert (_r1, _c1, _r2, _c2) == (2, 3, 3, 3), "数组写范围应是第 2~3 行：%r" % (ws.writes,)
    assert payload == [[1.0], [2.0]], "数组写载荷应是二维 N×1：%r" % (payload,)
    assert (5, 3, 4.0) in ws.cell_writes, "段后非空行必须逐格写：%r" % (ws.cell_writes,)
    assert ws.get(5, 3) == 4.0


def test_array_write_failure_falls_back_to_per_cell() -> None:
    """数组写失败（合并单元格等）⇒ **整段回退逐格**，不得半途而废。"""
    ws = _FakeSheet("墙身测斜", [
        ["点号", "本次值", "上次值"],
        ["P1", 1.0, 0.1],
        ["P2", 2.0, 0.2],
    ])
    ws.fail_array_write = True
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(2, 3) == 1.0 and ws.get(3, 3) == 2.0, "回退逐格后值必须正确"
    assert (2, 3, 1.0) in ws.cell_writes and (3, 3, 2.0) in ws.cell_writes, \
        "数组写失败必须整段回退逐格：%r" % (ws.cell_writes,)


def test_tail_only_shift_still_counts_as_shifted() -> None:
    """只有**段后**非空行（头段为空）时 ⇒ 该表**仍算被平移**（`did=True`）。

    为什么要有这条：调用方靠 `did` 决定"要不要切 MANUAL"⇒ 若段后写 happened
    却不计数 ⇒ 会**切了 MANUAL 却没有预平移** ⇒ LET 列按旧基线算 ⇒ 数据错。
    """
    ws = _FakeSheet("地墙应力", [
        ["点号", "本次值", "上次值"],
        ["P1", None, 0.1],     # 头段为空
        ["P2", 2.0, 0.2],     # 段后非空
    ])
    assert _prefill_shift_sheet(ws) is True, "段后写了就算被平移"
    assert ws.get(3, 3) == 2.0
    assert (3, 3, 2.0) in ws.cell_writes


# --------------------------------------------------------------------------- #
# ④ 后缀不匹配 ⇒ 不配对
# --------------------------------------------------------------------------- #
def test_suffix_mismatch_is_not_paired() -> None:
    """「本次高程」与「上次位移」后缀不同 ⇒ 不得配对（零写入）。"""
    ws = _FakeSheet("立柱水平位移", [
        ["点号", "本次高程", "上次位移"],
        ["P1", 1.0, 2.0],
    ])
    assert _prefill_shift_sheet(ws) is False
    assert ws.writes == []
    assert ws.get(2, 3) == 2.0


# --------------------------------------------------------------------------- #
# ④b 表头语义：只认字符串、不 trim（宏 `typeof h !== "string"` / `substring(2)`）
# --------------------------------------------------------------------------- #
def test_header_leading_space_is_not_paired() -> None:
    """带前导空格的表头 ⇒ 宏 `indexOf("本次") === 0` 为假 ⇒ 不得配对。"""
    ws = _FakeSheet("地表垂直位移", [
        ["点号", " 本次高程", "上次高程"],
        ["P1", 1.0, 0.9],
    ])
    assert _prefill_shift_sheet(ws) is False
    assert ws.writes == [] and ws.cell_writes == []
    assert ws.get(2, 3) == 0.9


def test_header_trailing_space_pairs_only_when_both_sides_match() -> None:
    """尾空格：key 是 `substring(2)`（不 trim）⇒ 两侧都带空格才配对。"""
    ws = _FakeSheet("立柱垂直位移", [
        ["点号", "本次高程 ", "上次高程 "],
        ["P1", 1.0, 0.9],
    ])
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(2, 3) == 1.0

    ws2 = _FakeSheet("立柱垂直位移", [
        ["点号", "本次高程", "上次高程 "],
        ["P1", 1.0, 0.9],
    ])
    assert _prefill_shift_sheet(ws2) is False, "一侧带尾空格 ⇒ key 不同 ⇒ 宏也不配"
    assert ws2.writes == [] and ws2.cell_writes == []


def test_non_string_header_is_ignored() -> None:
    """数值表头不是 JS string ⇒ 宏直接 `continue` ⇒ 不配对。"""
    ws = _FakeSheet("x", [
        ["点号", 20260101, "上次高程"],
        ["P1", 1.0, 0.9],
    ])
    assert _prefill_shift_sheet(ws) is False
    assert ws.writes == [] and ws.cell_writes == []


@pytest.mark.parametrize("sheet,cur,prev", [
    ("墙身测斜", "本期变化", "上期变化"),
    ("支撑轴力", "本期轴力(kN)", "上期轴力(kN)"),
    ("水压力", "本次水压强(MPa)", "上次水压强(MPa)"),
    ("地墙应力", "本次钢筋应力(MPa)", "上次钢筋应力(MPa)"),
])
def test_f4_sheet_real_header_pairs(sheet, cur, prev) -> None:
    """4 张 F4 表（模板实测表头）必须被同一套「后缀配对」覆盖。

    2026-10-20 从 `data/templates/模板.xlsm` 逐表读出的真实表头：
    墙身测斜=本期变化/上期变化；支撑轴力=本期/上期轴力(kN)；
    水压力=本次/上次水压强(MPa)；地墙应力=本次/上次钢筋应力(MPa)。
    宏会对它们平移；预平移漏掉 ⇒ MANUAL 下这 4 张表的 LET/RAND 链断裂。
    """
    ws = _FakeSheet(sheet, [
        ["点号", cur, prev],
        ["P1", 0.6, 0.2],
    ])
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(2, 3) == 0.6


# --------------------------------------------------------------------------- #
# ⑤ 值与旧值相同 ⇒ 照样写（宏没有相等判断）
# --------------------------------------------------------------------------- #
def test_no_change_means_no_write() -> None:
    """🔴 值与旧值**相同也照样写** —— 这是与宏同源的必要修正（2026-10-20）。

    旧版 Python 实现有"合并结果与原「上次」列相同 ⇒ 跳过写入"的捷径，**宏没有**：
    JSA 的 `_mfShiftCurrentToPrevious` 对「本次」非空的行**无条件写**。⇒ 两者的
    "中间态"不同（目标格若是公式，捷径会把它**留在公式态**，宏会写成值）⇒
    预平移与宏**不同源**。⇒ 捷径已删除，此处固化宏语义：**写**，且该表算被平移。
    """
    ws = _FakeSheet("坑外水位", [
        ["点号", "本次水位", "上次水位"],
        ["P1", 3.0, 3.0],
    ])
    assert _prefill_shift_sheet(ws) is True, "宏语义：非空源行**一律写** ⇒ 该表算被平移"
    assert len(ws.writes) == 1 and ws.writes[0][4] == [[3.0]], \
        "必须发生一次数组写（值相同也写）：%r" % (ws.writes,)


# --------------------------------------------------------------------------- #
# ⑥ 写入必须是二维数组
# --------------------------------------------------------------------------- #
def test_write_is_two_dimensional() -> None:
    """写入必须是**二维数组**（一维会被 WPS 静默填成同值 ⇒ 整列写成同一个数）。"""
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次轴力", "上次轴力"],
        ["P1", 5.0, 4.0],
        ["P2", 6.0, 3.0],
    ])
    assert _prefill_shift_sheet(ws) is True
    assert ws.writes, "应当有写入"
    _r1, _c1, _r2, _c2, payload = ws.writes[0]
    assert isinstance(payload, (list, tuple)), "必须写成二维数组"
    assert all(isinstance(row, (list, tuple)) and len(row) == 1 for row in payload), \
        "每一行必须是单元素列表（N×1）：%r" % (payload,)


# --------------------------------------------------------------------------- #
# ⑦ 无表头对 / 尺寸不足
# --------------------------------------------------------------------------- #
def test_no_header_pair_is_noop() -> None:
    """没有「本次/上次」表头对 ⇒ 零写入、返回 False。"""
    ws = _FakeSheet("地墙应力", [
        ["点号", "初值", "日期"],
        ["P1", 1.0, 20260101],
    ])
    assert _prefill_shift_sheet(ws) is False
    assert ws.writes == []


def test_too_small_sheet_is_noop() -> None:
    """只有 1 行 / 1 列 ⇒ 直接返回 False（不读不写）。"""
    ws = _FakeSheet("x", [["本次高程"]])
    assert _prefill_shift_sheet(ws) is False
    assert ws.writes == []


# --------------------------------------------------------------------------- #
# ⑧ 批量读长度不符 ⇒ 退回逐格，长度必须补齐（防"半平移"）
# --------------------------------------------------------------------------- #
def test_truncated_bulk_read_does_not_half_shift() -> None:
    """批量读少给行时必须退回逐格，**长度补齐** ⇒ 不得只平移前几行。"""
    ws = _FakeSheet("地表垂直位移", [
        ["点号", "本次高程", "上次高程"],
        ["P1", 10.5, 10.1],
        ["P2", 11.5, 11.1],
        ["P3", 12.5, 12.1],
    ])
    ws.truncate_bulk_read = True
    assert _prefill_shift_sheet(ws) is True
    assert ws.get(2, 3) == 10.5
    assert ws.get(3, 3) == 11.5, "中间行必须也被平移（半平移 ⇒ 该列永久错值）"
    assert ws.get(4, 3) == 12.5, "末行必须也被平移"


# --------------------------------------------------------------------------- #
# ⑨ 宏闸门布尔判定：与 JSA 逐字一致
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw,expect", [
    (None, True),          # getVal 默认 "true"
    ("", True),            # 空串 ⇒ 默认 "true"
    ("true", True),
    ("TRUE", True),        # 大小写不敏感
    ("false", False),
    ("1", False),          # 不接受 "1"
    (" true ", False),     # **不 trim**（JSA 也不 trim）
    (False, False),        # 布尔 False ⇒ "false"
    (True, True),
])
def test_macro_flag_matches_jsa(raw, expect) -> None:
    """布尔判定与 JSA 逐字一致：空值⇒true；其余必须**恰好**是 "true"。"""
    assert _macro_flag(raw) is expect


# --------------------------------------------------------------------------- #
# ⑩ 闸门 fail-closed
# --------------------------------------------------------------------------- #
def _cfg_sheet(pairs: list[tuple[str, str]]) -> _FakeSheet:
    grid = [["键", "值"]] + [[k, v] for k, v in pairs]
    return _FakeSheet("配置", grid)


def test_gate_allows_when_all_true() -> None:
    """全部闸门为 true ⇒ 允许平移。"""
    ok, why = _macro_gate_allows_shift(_cfg_sheet([
        ("ENABLE_MONITOR_FILL", "true"),
        ("BATCH_DISPLACEMENT_V", "true"),
        ("BATCH_DISPLACEMENT_H", "true"),
        ("BATCH_WATER_LEVEL", "true"),
        ("BATCH_STRUCTURE", "true"),
    ]))
    assert ok is True, why


def test_gate_blocks_when_main_switch_off() -> None:
    """ENABLE_MONITOR_FILL 非 true ⇒ 宏整段跳过 ⇒ 也不许平移。"""
    ok, why = _macro_gate_allows_shift(_cfg_sheet([
        ("ENABLE_MONITOR_FILL", "false"),
        ("BATCH_DISPLACEMENT_V", "true"),
    ]))
    assert ok is False
    assert "ENABLE_MONITOR_FILL" in why


def test_gate_blocks_when_batch_key_off() -> None:
    """某个 BATCH_* 非 true ⇒ 该类别不平移。"""
    ok, why = _macro_gate_allows_shift(_cfg_sheet([
        ("ENABLE_MONITOR_FILL", "true"),
        ("BATCH_WATER_LEVEL", "false"),
    ]))
    assert ok is False
    assert "BATCH_WATER_LEVEL" in why


def test_gate_is_fail_closed_when_unreadable() -> None:
    """**读不到**闸门 ⇒ 必须判"不允许"（fail-closed），不得猜。"""
    class _Boom:
        Name = "配置"

        def Cells(self, *_a):  # noqa: N802
            raise RuntimeError("boom")

        Rows = type("R", (), {"Count": 3})()

    ok, why = _macro_gate_allows_shift(_Boom())
    assert ok is False
    assert why


# --------------------------------------------------------------------------- #
# ⑩b 工作表开关：与宏 `readSheetSwitches` 逐字同源
# --------------------------------------------------------------------------- #
def _switch_cfg(rows: list[tuple[str, object]]) -> _FakeSheet:
    """构造带「工作表自动新增数据开关」区块的配置表假体。"""
    return _FakeSheet("配置", [
        ["=== 工作表自动新增数据开关 ==="],
    ] + [[k, v] for k, v in rows])


@pytest.mark.parametrize("raw,disabled", [
    (None, False),          # 宏 _mfIsEmpty(null) ⇒ 默认 "true" ⇒ 启用
    ("", False),            # 宏 _mfIsEmpty("")   ⇒ 默认 "true" ⇒ 启用
    ("true", False),
    ("TRUE", False),        # toLowerCase() ⇒ "true"
    ("True", False),
    (" false ", True),      # 不 trim ⇒ 禁用
    (" true ", True),       # 不 trim ⇒ **禁用**（旧实现误判成启用）
    ("1", True),
    (False, True),          # false.toString() ⇒ "false"
    (True, False),
])
def test_sheet_switch_semantics_match_macro(raw, disabled) -> None:
    """空值默认启用、不 trim、只有 toString().toLowerCase()=="true" 才启用。"""
    got = _disabled_sheets_for_shift(_switch_cfg([("地表垂直位移", raw)]))
    assert ("地表垂直位移" in got) is disabled


def test_sheet_switch_absent_key_is_enabled() -> None:
    """不在开关表里的表 ⇒ 宏 fail-open 默认启用（不得被算成禁用）。"""
    got = _disabled_sheets_for_shift(_switch_cfg([("别的表", "false")]))
    assert "地表垂直位移" not in got


# --------------------------------------------------------------------------- #
# ⑪ T1 状态三态
# --------------------------------------------------------------------------- #
def test_t1_state_three_states() -> None:
    """三态可区分：disabled / applied / fallback（**fallback ≠ disabled**）。"""
    assert t1_state(enabled=False, applied=False) == T1_STATE_DISABLED
    assert t1_state(enabled=True, applied=True) == T1_STATE_APPLIED
    assert t1_state(enabled=True, applied=False) == T1_STATE_FALLBACK
    assert t1_state(enabled=False, applied=True) == T1_STATE_DISABLED, \
        "没启用就不该报 applied（矛盾输入取保守值）"
    assert len(set(T1_STATES)) == 3, "必须恰好三态：%r" % (T1_STATES,)
    assert T1_STATE_FALLBACK != T1_STATE_DISABLED, \
        "『开着但回退』必须与『关着』区分开（两态会掩盖它）"


# --------------------------------------------------------------------------- #
# ⑫ 二次平移校正（宏前显式重算推进「本次」⇒ 宏再平移会多走一期）
# --------------------------------------------------------------------------- #
def test_plan_records_pre_shift_snapshots() -> None:
    """传 plan 时，每对列在写入前记录两侧快照（回滚/校正的唯一依据）。"""
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17)],
        ["P2", date(2021, 12, 18), date(2021, 12, 17)],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    assert len(plan) == 1, "应当恰好记录一对列：%r" % (plan,)
    t = plan[0]
    assert t.ws is ws
    assert t.prev_header == "上次日期", "宏后必须按**表头文本**重新定位列"
    assert t.prev_col_before == 3
    assert t.cur_before == [date(2021, 12, 18), date(2021, 12, 18)]
    assert t.prev_before == [date(2021, 12, 17), date(2021, 12, 17)], \
        "prev_before 必须是**平移前**的值（写后读会拿到新值 ⇒ 回滚失效）"


def test_restore_relocates_column_after_macro_insertion() -> None:
    """🔴 真机缺陷复现：宏**插入**日期列后，右侧列号 +1 ⇒ 校正必须按表头定位。

    实测支撑轴力 max_col 31→32：预平移时「上次日期」在 col 23，宏后到 col 24。
    按旧列号写 ⇒ 把日期写进「变化速率」（误写 894 格、公式被毁），而真正的
    「上次日期」仍是错误值（多走一期）。
    """
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期", "备注"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17), "x"],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    ws.insert_col(2, "新日期")   # 宏插入新日期列 ⇒ 本次/上次日期右移到 3/4
    ws.set(2, 3, date(2021, 12, 19))   # 显式重算推进的「本次」
    ws.set(2, 4, date(2021, 12, 19))   # 宏把推进后的「本次」写进「上次」
    assert _restore_shift_plan(plan, macro_ok=True) is True
    assert ws.get(2, 4) == date(2021, 12, 18), "应按表头定位并把「上次」校正回运行前「本次」"
    assert ws.get(2, 3) == date(2021, 12, 19), \
        "校正不得写到宏后右移的「本次」列（按旧列号会写到这里）"
    assert ws.get(1, 2) == "新日期" and ws.get(2, 2) is None, "插入列本身不得被改动"


def test_restore_reports_failure_when_previous_header_missing(monkeypatch) -> None:
    """宏删列/改表头 ⇒ 不得猜列写，必须判失败**且写进持久化日志**。

    为什么连日志通道一起钉：这行诊断在 exe 里若走裸 print 会被丢进 devnull
    （`_verify_observability_reachable` 的棘轮只许下降）⇒ 用户永远看不到
    「请勿保存」这句最关键的话。
    """
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17)],
    ])
    logged: list[str] = []
    monkeypatch.setattr(_shift, "_disk_log", logged.append)
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    ws.set(1, 3, "其它表头")
    assert _restore_shift_plan(plan, macro_ok=True) is False, \
        "目标列找不到时必须判失败，不能静默跳过"
    assert logged and "上次日期" in logged[0] and "请勿保存" in logged[0], \
        "失败必须写进持久化日志（exe 内 print 不可达）：%r" % (logged,)


def test_restore_after_macro_undoes_date_second_shift() -> None:
    """🔴 真机缺陷复现：运行前本次=12-18，宏后上次=12-19 ⇒ 校正回 12-18。

    「本次日期」公式是 `=上次日期+1`：预平移写上次=12-18 后，显式重算把本次
    推进到 12-19；宏在 MANUAL 下再平移一次 ⇒ 上次=12-19（多走一期）。
    """
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17)],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    # 模拟：显式重算推进「本次」；宏随后把推进后的「本次」写进「上次」
    ws.set(2, 2, date(2021, 12, 19))
    ws.set(2, 3, date(2021, 12, 19))
    assert _restore_shift_plan(plan, macro_ok=True) is True
    assert ws.get(2, 3) == date(2021, 12, 18), \
        "运行后「上次」必须等于运行前「本次」（A1 平移不变量）"


def test_restore_leaves_null_source_formula_untouched() -> None:
    """源为空的行（目标格带公式）⇒ 校正阶段**零写入**（宏本就不写这些格）。"""
    ws = _FakeSheet("水压力", [
        ["点号", "本次值", "上次值"],
        ["P1", 1.0, 0.5],
        ["P2", None, "=X3"],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    arr_before, cell_before = len(ws.writes), len(ws.cell_writes)
    assert _restore_shift_plan(plan, macro_ok=True) is True
    assert ws.get(3, 3) == "=X3", "源为空的行，公式不得被写成值"
    assert (len(ws.writes), len(ws.cell_writes)) == (arr_before, cell_before), \
        "无脏格时校正不得产生任何写：%r / %r" % (ws.writes, ws.cell_writes)


def test_restore_reverts_macro_write_on_null_source_row() -> None:
    """源为空但重算"长出"了值、宏把它写进「上次」⇒ 恢复运行前「上次」。"""
    ws = _FakeSheet("水压力", [
        ["点号", "本次值", "上次值"],
        ["P1", 1.0, 0.5],
        ["P2", None, 0.7],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    ws.set(3, 2, 2.5)      # 重算后本次非空
    ws.set(3, 3, 2.5)      # 宏写进上次
    assert _restore_shift_plan(plan, macro_ok=True) is True
    assert ws.get(3, 3) == 0.7, "宏在 AUTO 下不会写源为空的行 ⇒ 必须恢复原值"


def test_restore_rollback_when_macro_failed() -> None:
    """宏失败 ⇒ 回滚到**平移前**「上次」，让后续 AUTO 宏看到与改前一致的基线。"""
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17)],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    ws.set(2, 2, date(2021, 12, 19))
    ws.set(2, 3, date(2021, 12, 19))
    assert _restore_shift_plan(plan, macro_ok=False) is True
    assert ws.get(2, 3) == date(2021, 12, 17), "失败回滚必须回到运行前的「上次」"


def test_restore_groups_contiguous_dirty_rows_into_array_write() -> None:
    """连续脏行合并为**一次**二维数组写（回滚整段时不做逐格 COM 往返）。"""
    ws = _FakeSheet("地表垂直位移", [
        ["点号", "本次高程", "上次高程"],
        ["P1", 10.5, 10.1],
        ["P2", 11.5, 11.1],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    ws.set(2, 3, 99.0)     # 模拟被二次写坏
    ws.set(3, 3, 98.0)
    arr_before = len(ws.writes)
    assert _restore_shift_plan(plan, macro_ok=True) is True
    assert len(ws.writes) == arr_before + 1, \
        "连续两行应合并为一次数组写：%r" % (ws.writes,)
    assert [ws.get(2, 3), ws.get(3, 3)] == [10.5, 11.5]


def test_restore_array_write_failure_falls_back_to_per_cell() -> None:
    """校正的数组写失败（合并单元格等）⇒ 整段回退逐格，值仍必须正确。"""
    ws = _FakeSheet("地表垂直位移", [
        ["点号", "本次高程", "上次高程"],
        ["P1", 10.5, 10.1],
        ["P2", 11.5, 11.1],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    ws.set(2, 3, 99.0)
    ws.set(3, 3, 98.0)
    ws.fail_array_write = True
    assert _restore_shift_plan(plan, macro_ok=True) is True
    assert [ws.get(2, 3), ws.get(3, 3)] == [10.5, 11.5]
    assert (2, 3, 10.5) in ws.cell_writes and (3, 3, 11.5) in ws.cell_writes


def test_restore_is_idempotent() -> None:
    """校正一次后再次校正 ⇒ 无脏格、零写入（异常重入不得反复改写）。"""
    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17)],
    ])
    plan: list = []
    assert _prefill_shift_sheet(ws, plan=plan) is True
    ws.set(2, 3, date(2021, 12, 19))
    assert _restore_shift_plan(plan, macro_ok=True) is True
    arr_before, cell_before = len(ws.writes), len(ws.cell_writes)
    assert _restore_shift_plan(plan, macro_ok=True) is True
    assert (len(ws.writes), len(ws.cell_writes)) == (arr_before, cell_before)


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
#   本项目已因此栽过多次（2026-10-20 当天就栽了两回），新增套件必须带。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# --------------------------------------------------------------------------- #
# §402：平移链的判据边界（算子级变异首跑 53/78，25 个存活体）
#   存量 35 条已把"主链路"守得较严（宏闸门/配对/两段式/校正/回滚都有），
#   存活体集中在**辅助判据的边界**：值比较、单行读、单列定位、零 UsedRange。
# --------------------------------------------------------------------------- #
class _ZeroColSheet(_FakeSheet):
    """``UsedRange.Column`` 为 0 的表（COM 里"从未有过内容"的形态）。"""

    @property
    def UsedRange(self):  # noqa: N802
        ur = _FakeUsedRange(self)
        ur.Column = 0
        return ur


class _ZeroRowSheet(_FakeSheet):
    @property
    def UsedRange(self):  # noqa: N802
        ur = _FakeUsedRange(self)
        ur.Row = 0
        return ur


class _EmptyHdrSheet(_FakeSheet):
    """表头行 Range 返回 ``[]``（整行空）。"""

    def Range(self, a, b):  # noqa: N802
        if a.Row == 1 and b.Row == 1:
            class _R:
                Value2 = []
            return _R()
        return super().Range(a, b)


def test_same_cell_value_equal_values_from_distinct_objects() -> None:
    """两个**值相等但对象不同**的格必须判"同一个值"（`is` ≠ `==`）。

    缺陷背景（§402 存活体 cmp-021 / cmp-022 / cmp-023）：
    ``if a is None or b is None: return a is b`` 里把 ``is None`` 写成 ``is not None``、
    或把 ``return a is b`` 写成 ``a is not b`` ⇒ 判定退化成**对象同一性**。
    两段式快照里 ``cur`` 是宏前读的、``post`` 是宏后读的 —— **永远是两个不同的对象**
    ⇒ 每一格都判"脏" ⇒ 校正把整列无条件重写一遍（每次运行白写数百格，
    且在 AUTO 下每写一格触发一次重算）；反过来 ``a is not b`` 会让"两侧都空"判成不同。
    """
    assert _shift._same_cell_value(float("2.5"), float("2.5")) is True, (
        "值相等但对象不同 ⇒ 必须判同一个值（否则校正会无条件重写整列）")
    assert _shift._same_cell_value(date(2021, 12, 18), date(2021, 12, 18)) is True
    assert _shift._same_cell_value("abc", "abc") is True
    assert _shift._same_cell_value(None, None) is True
    assert _shift._same_cell_value(None, 1) is False
    assert _shift._same_cell_value(1, None) is False


def test_same_cell_value_bool_text_and_tolerance() -> None:
    """布尔按等值、数值留 1e-9 余量（**含边界**）、类型不同时不许抛错。

    缺陷背景（§402 存活体 cmp-024 / cmp-025 / bool-014）：
      · ``return a == b`` 写成 ``!=``（布尔分支）⇒ ``True`` 与 ``True`` 判成不同
        ⇒ 布尔列（开关类）每格都被当成脏格重写；
      · ``abs(...) <= 1e-9`` 写成 ``<`` ⇒ **恰好差 1e-9** 的两值判成不同
        （浮点缓存值经一次重算后常落在这一格）⇒ 同样是无条件重写；
      · ``isinstance(a,(int,float)) and isinstance(b,(int,float))`` 的 ``and`` 写成 ``or``
        ⇒ 数字与文本比大小时 ``float("abc")`` 抛 ValueError ⇒ **校正整段中断**，
        调用方只看到"校正失败、该列可能停在错值"，而真正原因是一个文本格。
    """
    assert _shift._same_cell_value(True, True) is True
    assert _shift._same_cell_value(True, False) is False
    assert _shift._same_cell_value(0.0, 1e-9) is True, (
        "差值恰好等于容差 1e-9 时必须算相同（`<=` 不是 `<`）")
    assert _shift._same_cell_value(0.0, 1e-8) is False
    assert _shift._same_cell_value(1, "abc") is False, (
        "数字 vs 文本必须判不同且**不许抛 ValueError**")


class _ScalarRangeSheet(_FakeSheet):
    """多格 Range 却返回**标量**（COM 的 1×1 语义被误用到 N×1 上）。"""

    def Range(self, a, b):  # noqa: N802
        if a.Row != b.Row or a.Column != b.Column:
            class _R:
                Value2 = 7.0
            return _R()
        return super().Range(a, b)


def test_read_col_block_keeps_exact_length_when_bulk_read_returns_scalar() -> None:
    """``_read_col_block`` 必须**保证**返回长度恰为 (r2-r1+1)，标量批量读也要补齐。

    缺陷背景（§402 存活体 cmp-013）：``return [v] if n == 1 else _read_col_cells(...)``
    的 ``n == 1`` 写成 ``n != 1`` ⇒ 多格却只拿到标量时返回**长度 1** 的列表
    ⇒ 调用方 `zip(cur, prev)` 静默截断 ⇒ **只平移第一行**（半平移），
    且新列 LET 已按新基线重算 ⇒ 那一列永久错值、无任何报错。
    """
    ws = _ScalarRangeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", 1.0, 0.0], ["P2", 2.0, 0.0], ["P3", 3.0, 0.0],
    ])
    got = _shift._read_col_block(ws, 2, 2, 4)
    assert len(got) == 3, "长度必须恰为 3（否则 zip 静默截断、只平移第一行）；实际=%r" % (got,)


def test_write_cell_runs_handles_single_cell_without_index_error() -> None:
    """``_write_cell_runs`` 的**单个连续段**也必须正常写（外循环不能越界取空段）。

    缺陷背景（§402 存活体 cmp-027）：``while i < n:`` 写成 ``<=`` ⇒ 最后一段写完后
    i == n 仍进循环 ⇒ ``run = cells[n:n+1]`` 为空 ⇒ ``run[0]`` IndexError
    ⇒ 校正**每次都会抛错**（被 `_restore_shift_plan` 兜成"该列可能停在错值"）。
    """
    ws = _FakeSheet("支撑轴力", [["点号", "上次日期"], ["P1", 0.0]])
    _shift._write_cell_runs(ws, 2, [(2, 9.0)])
    assert ws.get(2, 2) == 9.0, "单格脏格必须写进去；实际=%r" % (ws.get(2, 2),)


def test_prefill_pairs_exactly_two_columns() -> None:
    """只有两列（一对本次/上次）时也必须平移 —— `ncol < 2` 的边界是 2 本身。

    缺陷背景（§402 存活体 cmp-015）：``if ncol < 2 or nrow < 2:`` 的 ``<`` 写成 ``<=``
    ⇒ **恰好两列**的表被判"太小"直接跳过 ⇒ 那类表（只有一对日期列）永远不预平移，
    宏在 MANUAL 下平移后「上次」停在旧基线（无报错）。
    """
    ws = _FakeSheet("支撑轴力", [
        ["本次日期", "上次日期"],
        [date(2021, 12, 18), date(2021, 12, 17)],
    ])
    assert _prefill_shift_sheet(ws) is True, "两列表必须照常平移"
    assert ws.get(2, 2) == date(2021, 12, 18), "「上次」必须被写成运行前「本次」"


def test_prefill_survives_zero_used_range_origin() -> None:
    """``UsedRange.Column/Row`` 为 0 时必须按 **1** 兜底（不许算出 -1 直接放弃）。

    缺陷背景（§402 存活体 bool-005 / bool-007）：``(ur.Column or 1) + (ur.Columns.Count or 1) - 1``
    的 ``or`` 写成 ``and`` ⇒ 0 值算出 **-1** ⇒ ``ncol < 2`` 成立 ⇒ **整表静默跳过**
    （症状是"这台机器上预平移永远 0 张表"，退回 auto-calc 后数据仍对但慢一倍，
    排查时看不出与 UsedRange 有关）。行/列两侧各有一处。
    """
    col0 = _ZeroColSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17)],
    ])
    assert _prefill_shift_sheet(col0) is True, "UsedRange.Column=0 时必须按 1 兜底"
    assert col0.get(2, 3) == date(2021, 12, 18)

    row0 = _ZeroRowSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        ["P1", date(2021, 12, 18), date(2021, 12, 17)],
    ])
    assert _prefill_shift_sheet(row0) is True, "UsedRange.Row=0 时必须按 1 兜底"
    assert row0.get(2, 3) == date(2021, 12, 18)


def test_find_col_by_header_single_column_and_zero_origin() -> None:
    """宏后定位列：**单列**表也要能定位；``UsedRange.Column=0`` 时同样按 1 兜底。

    缺陷背景（§402 存活体 cmp-030 / bool-016）：
      · ``if ncol < 1: return None`` 写成 ``<=`` ⇒ ``ncol == 1``（表里只有一列）
        直接返回 None ⇒ 校正抛「宏后找不到表头」⇒ 该列**永远不被校正**；
      · ``(ur.Column or 1) + ...`` 的 ``or`` 写成 ``and`` ⇒ 0 值算出 -1 ⇒ 同样返回 None。
    """
    one = _FakeSheet("支撑轴力", [["上次日期"], [date(2021, 12, 17)]])
    assert _shift._find_col_by_header(one, "上次日期") == 1, "单列表必须能定位到第 1 列"
    assert _shift._find_col_by_header(one, "不存在的表头") is None

    # ⚠ 目标表头必须放在**最后一列**：`Column=0` 使 ncol 少 1，只有那一列会被切掉。
    #   放在第 1 列时两种实现都读得到 ⇒ 变异不可观测（本轮实测漏杀，改后才杀掉）。
    zero = _ZeroColSheet("支撑轴力", [
        ["点号", "备注", "上次日期"], [1, "x", date(2021, 12, 17)],
    ])
    assert _shift._find_col_by_header(zero, "上次日期") == 3, (
        "UsedRange.Column=0 时必须按 1 兜底（少算一列 ⇒ 末列表头定位不到 ⇒ 该列永不校正）")


def test_header_row_returning_empty_list_is_not_a_crash() -> None:
    """表头行读回**空列表**时，定位与平移都必须安全返回"没有"，不许 IndexError。

    缺陷背景（§402 存活体 bool-018 / bool-010）：``row1 = hdr[0] if hdr and isinstance(hdr[0], ...) ...``
    的 ``and`` 写成 ``or`` ⇒ ``hdr`` 为空列表时仍去取 ``hdr[0]`` ⇒ IndexError
    从 `_find_col_by_header` / `_prefill_shift_sheet` 抛出 —— 前者被兜成"校正失败"、
    后者让**整个预平移链**在切 MANUAL 之后崩掉（异常出口里才回滚）。
    """
    ws = _EmptyHdrSheet("支撑轴力", [["本次日期", "上次日期"], [1, 2]])
    assert _shift._find_col_by_header(ws, "上次日期") is None
    assert _prefill_shift_sheet(ws) is False, "无表头对 ⇒ 返回 False（零写入）"


class _Workbook:
    def __init__(self, sheets):
        self.Worksheets = sheets


class _App:
    Calculation = -4105          # xlCalculationAutomatic

    def __init__(self):
        self.calced = 0

    def Calculate(self):  # noqa: N802
        self.calced += 1


def _t1_ctx(cfg_grid, sheets):
    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.cfg_sheet = _FakeSheet("_WeatherConfig", cfg_grid)
    ctx.wb = _Workbook(sheets)
    ctx.app = _App()
    ctx.main_hwnd = None
    ctx.pids = set()
    return ctx


def test_prefill_skips_underscore_sheet_without_losing_its_name() -> None:
    """``_`` 前缀的工作表必须被跳过 —— 读表名时不许把名字吞成空串。

    缺陷背景（§402 存活体 bool-022）：``str(getattr(ws, "Name", "") or "")`` 的 ``or``
    写成 ``and`` ⇒ 名字非空时**反而得到空串** ⇒ ``name.startswith("_")`` 恒假
    ⇒ ``_`` 前缀的辅助表（模板里的中间计算表）也会被平移 —— 宏明确跳过这些表，
    于是 Python 写了、宏没写 ⇒ 该表「上次」列与宏的预期不一致且静默。
    """
    helper = _FakeSheet("_临时计算", [
        ["本次日期", "上次日期"],
        [date(2021, 12, 18), date(2021, 12, 17)],
    ])
    ctx = _t1_ctx([["ENABLE_MONITOR_FILL", "true"]], [helper])
    assert _shift._prefill_na_before_macro(ctx) is False, (
        "唯一一张表是 `_` 前缀 ⇒ 应判「0 张表」，不做该优化")
    assert helper.writes == [], "`_` 前缀的表不许被平移；实际写了 %r" % (helper.writes,)


def test_prefill_shifts_normal_sheet_of_same_shape() -> None:
    """对照：同一形状但**没有**下划线前缀的表必须被平移（防上一条恒真的假绿）。"""
    normal = _FakeSheet("垂直位移", [
        ["本次日期", "上次日期"],
        [date(2021, 12, 18), date(2021, 12, 17)],
    ])
    ctx = _t1_ctx([["ENABLE_MONITOR_FILL", "true"]], [normal])
    assert _shift._prefill_na_before_macro(ctx) is True
    assert normal.get(2, 2) == date(2021, 12, 18), "普通表必须被平移"
    assert getattr(ctx, "_t1_shift_plan", None), "成功后必须挂上校正计划"


def test_prefill_logs_incomplete_rollback(monkeypatch) -> None:
    """回滚**不完整**时必须写进持久化日志（那句"请勿保存"是用户唯一的止损提示）。

    缺陷背景（§402 存活体 not-013）：``if not _restore_shift_plan(plan, macro_ok=False):``
    删掉 ``not`` ⇒ 判据反过来：回滚**成功**时才打这句告警（狼来了），
    而回滚**失败**（列已改名/被删，写不回去）时一声不响 ⇒ 用户照常保存，
    把「上次」列停在错值的文件覆盖掉唯一的好备份。
    """
    renamed: list = []

    class _RenameOnCalcApp:
        Calculation = -4105

        def Calculate(self):  # noqa: N802
            # 先改掉表头（随后按表头定位必然失败），再让重算抛错（进入回滚路径）
            for ws in renamed:
                ws.set(1, 3, "被改掉的上次")
            raise RuntimeError("模拟显式重算失败")

    ws = _FakeSheet("支撑轴力", [
        ["点号", "本次日期", "上次日期"],
        [1, date(2021, 12, 18), date(2021, 12, 17)],
    ])
    renamed.append(ws)
    logged: list[str] = []
    monkeypatch.setattr(_shift, "_disk_log", logged.append)

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.cfg_sheet = _FakeSheet("_WeatherConfig", [["ENABLE_MONITOR_FILL", "true"]])
    ctx.wb = type("WB", (), {"Worksheets": [ws]})()
    ctx.app = _RenameOnCalcApp()
    ctx.main_hwnd = None
    ctx.pids = set()

    assert _shift._prefill_na_before_macro(ctx) is False, "预平移必须判失败（并回滚）"
    joined = "".join(logged)
    assert "回滚不完整" in joined, (
        "回滚失败必须留痕（否则用户会覆盖掉唯一的好备份）；实际日志=%r" % (logged,))


def test_same_cell_value_bool_never_uses_numeric_tolerance() -> None:
    """布尔与数值混比时必须按**等值**，不许套用 1e-9 容差。

    缺陷背景（§402 存活体 bool-013）：``isinstance(a, bool) or isinstance(b, bool)``
    的 ``or`` 写成 ``and`` ⇒ **只有两侧都是布尔**才走等值分支；一侧布尔、一侧数值时会
    落进数值分支按 ``abs(a-b) <= 1e-9`` 判 ⇒ ``False`` 与 ``1e-9`` 被判成**同一个值**
    （实测：`_same_cell_value(False, 1e-9)` 由 False 变成 True，两个方向都变）
    ⇒ 该格不再被视为脏格、**不会被校正**，而它实际上是一个布尔被写成了浮点数。
    """
    assert _shift._same_cell_value(False, 1e-9) is False, (
        "布尔 vs 数值必须按等值（套容差会把 False 与 1e-9 判成同一个值）")
    assert _shift._same_cell_value(1e-9, False) is False
    # 对照：两侧都是布尔时照等值判（防"一律返回 False"的恒真）
    assert _shift._same_cell_value(False, False) is True
