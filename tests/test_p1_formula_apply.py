# -*- coding: utf-8 -*-
"""P1 COM 执行器的**离线**行为判据（不启动 WPS，2026-11-09 §292）。

为什么需要假 COM：真机两臂只能看最终产物，看不出「公式被写成纯文本」这类
中间形态；而 `Range.Formula = [[...]]` 在 WPS 上可能抛异常 ⇒ 必须证明
批量失败时整段回退逐格、且不丢格。

五条判据：
  ① 默认关 ⇒ **零 COM 调用**（用户可见行为逐字不变）；
  ② 公式格走 `.Formula`、静态值格走 `.Value2`（混用即判红）；
  ③ 连续行分段（一次数组写一段）；
  ④ 批量抛异常 ⇒ 整段回退逐格，且写入内容不变；
  ⑤ 单表异常不向外抛（主链路一行调用的前提）。
"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(_ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "src"))

import pytest  # noqa: E402

from monitor_tool.core import formula_write_plan as fwp  # noqa: E402
from monitor_tool.core import p1_formula_apply as p1  # noqa: E402
from monitor_tool.core.formula_write_plan import CellWrite, SheetWritePlan  # noqa: E402


class _Cell:
    def __init__(self, ws: "FakeWs", r: int, c: int) -> None:
        self._ws, self.r, self.c = ws, r, c

    @property
    def Formula(self) -> str:
        return str(self._ws.writes.get((self.r, self.c, "formula"), ""))

    @Formula.setter
    def Formula(self, v) -> None:
        self._ws._set(self.r, self.c, "formula", v)

    @property
    def Value2(self):
        return self._ws.writes.get((self.r, self.c, "value"))

    @Value2.setter
    def Value2(self, v) -> None:
        self._ws._set(self.r, self.c, "value", v)


class _Range:
    def __init__(self, ws: "FakeWs", r1: int, c: int, r2: int) -> None:
        self._ws, self.r1, self.c, self.r2 = ws, r1, c, r2

    def _assign(self, kind: str, v) -> None:
        if self._ws.fail_batch:
            raise RuntimeError("批量写被注入为失败")
        rows = self.r2 - self.r1 + 1
        if isinstance(v, (list, tuple)):
            flat = [x[0] if isinstance(x, (list, tuple)) else x for x in v]
            assert len(flat) == rows, "批量写行数必须与区间一致"
        else:
            flat = [v] * rows
        for i, val in enumerate(flat):
            self._ws._direct(self.r1 + i, self.c, kind, val)

    @property
    def Formula(self):
        return None

    @Formula.setter
    def Formula(self, v) -> None:
        self._assign("formula", v)

    @property
    def Value2(self):
        return None

    @Value2.setter
    def Value2(self, v) -> None:
        self._assign("value", v)


class FakeWs:
    """只实现执行器用到的 COM 成员；每次写入都留痕，便于逐格断言。"""

    def __init__(self, *, fail_batch: bool = False) -> None:
        self.writes: dict[tuple[int, int, str], object] = {}
        self.calls = 0
        self.fail_batch = fail_batch

    def Cells(self, r: int, c: int) -> _Cell:
        self.calls += 1
        return _Cell(self, r, c)

    def Range(self, a: _Cell, b: _Cell) -> _Range:
        self.calls += 1
        return _Range(self, a.r, a.c, b.r)

    def _direct(self, r: int, c: int, kind: str, v) -> None:
        self.writes[(r, c, kind)] = v

    def _set(self, r: int, c: int, kind: str, v) -> None:
        self.calls += 1
        self._direct(r, c, kind, v)


def _plan() -> SheetWritePlan:
    cells = (
        CellWrite(2, 22, "=G$1", True, "本次时间"),
        CellWrite(3, 22, "=G$1", True, "本次时间"),
        CellWrite(2, 21, 44050, False, "上次时间"),
        CellWrite(3, 21, 44050, False, "上次时间"),
        CellWrite(5, 22, "=H$1", True, "本次时间"),   # 断开一段 ⇒ 应分成两段
    )
    return SheetWritePlan("T", 7, 6, cells)


def test_build_time_flag_is_off_by_default():
    """值级契约：构建期常量翻转不会让任何 COM 行为断言变红 ⇒ 必须专门盯住。"""
    assert p1.P1_FORMULA_TAKEOVER is False, "P1_FORMULA_TAKEOVER 构建期必须默认关"


def test_default_off_makes_zero_com_calls(monkeypatch):
    monkeypatch.delenv(p1._ENV_FLAG, raising=False)
    monkeypatch.setattr(p1, "P1_FORMULA_TAKEOVER", False)
    ws = FakeWs()
    ctx = type("Ctx", (), {"wb": type("Wb", (), {"Worksheets": ws})()})()
    r = p1.apply_p1_formula_writes(ctx)
    assert r["enabled"] is False and r["written"] == 0
    assert ws.calls == 0, "默认关时不得碰 COM（否则用户可见行为会变）"


def test_formula_uses_formula_setter_and_static_uses_value2():
    ws = FakeWs()
    n = p1._apply_plan(ws, _plan(), lambda _m: None)
    assert n == 5
    assert ws.writes[(2, 22, "formula")] == "=G$1"
    assert ws.writes[(3, 22, "formula")] == "=G$1"
    assert ws.writes[(5, 22, "formula")] == "=H$1"
    assert ws.writes[(2, 21, "value")] == 44050
    assert ws.writes[(3, 21, "value")] == 44050
    assert (2, 22, "value") not in ws.writes, "公式绝不能落到 Value2"
    assert (2, 21, "formula") not in ws.writes, "静态值绝不能落到 Formula"


def test_runs_split_on_row_gap():
    cells = [CellWrite(r, 22, "=G$1", True, "本次时间") for r in (2, 3, 5, 6, 9)]
    runs = p1._runs(cells)
    assert [[c.row for c in run] for run in runs] == [[2, 3], [5, 6], [9]]


def test_batch_failure_falls_back_to_per_cell_without_losing_cells():
    ws = FakeWs(fail_batch=True)
    logs: list[str] = []
    n = p1._apply_plan(ws, _plan(), logs.append)
    assert n == 5, "回退后仍须写满所有格"
    assert any("回退逐格" in m for m in logs), "回退必须可见（不许静默）"
    assert ws.writes[(2, 22, "formula")] == "=G$1"
    assert ws.writes[(5, 22, "formula")] == "=H$1"
    assert ws.writes[(2, 21, "value")] == 44050


def test_impl_never_raises_to_main_chain():
    """ctx 完全没有 wb 时，整体兜底必须吞掉异常并如实留痕。"""
    logs: list[str] = []
    old = p1.P1_FORMULA_TAKEOVER
    p1.P1_FORMULA_TAKEOVER = True
    try:
        r = p1.apply_p1_formula_writes(object(), log=logs.append)
    finally:
        p1.P1_FORMULA_TAKEOVER = old
    assert r["enabled"] is True and r["written"] == 0
    assert r["errors"] and any("整体异常" in m for m in logs)



# ===========================================================================
# 写入计划生成器（`core/formula_write_plan.py`）的行为判据（§414 专项）
#
# 为什么放在本文件：这两半属**同一条 P1 链** —— 生成器算出"该写哪些格"，
# 执行器把清单写进表；执行器侧的判据一直建立在生成器造出来的 `CellWrite` 上，
# 但**生成器自己的 33 个决策点一条判据都没有**（只被 `tools/_verify_p1_write_plan.py`
# 那份需要真机数据的对账脚本间接覆盖）。算子级变异首跑 **1/33 = 0.0303**，
# 是本仓迄今最低的分数，缺口就在这里。
#
# 假工作表一律用离线的 `_FakeSheet`（与 `tests/test_sheet_profile.py` 同思路）：
# 生成器只依赖 `SheetSnapshot` 协议，不起 WPS。
# ===========================================================================

# 表头行：列位置与真实模板同序（点号 / 初始 / 上次时间 / 上次X / 本次时间 / 本次X / 编号 / 日期段 / 分析列）
_HDR = ["点号", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程", "本次水位",
        "编号", 46000, 46001, 46002, "本次变量", "变化速率"]


class _FakeSheet:
    """最小 `SheetSnapshot`：二维表 + 无合并。"""

    def __init__(self, grid):
        self._grid = grid
        self.max_row = len(grid)
        self.max_col = max(len(r) for r in grid)

    def row_values(self, r):
        return self._grid[r - 1] if 1 <= r <= self.max_row else []

    def value(self, r, c):
        if 1 <= r <= self.max_row and 1 <= c <= len(self._grid[r - 1]):
            return self._grid[r - 1][c - 1]
        return None

    def is_merged(self, r, c):
        return False

    def merged_value(self, r, c):
        return self.value(r, c)


def _row(point, *, nj="=K$1"):
    """一条正常数据行：点号 / 初始 / 上次时间(值) / 上次高程 / 本次时间(公式) / 本次X / 编号 / 日期。"""
    return [point, 10.0, 46001, "=H{r}", nj, "=OFFSET(I{r},0,2)", "=OFFSET(J{r},0,1)", 1,
            0.9, 0.91, 0.92, None, "=L{r}/(E{r}-C{r})"]


def _row_at(r, point, *, nj="=K$1"):
    return [x.format(r=r) if isinstance(x, str) else x for x in _row(point, nj=nj)]


def _simple_grid():
    """单块表（点号在 A 列），日期段 I/J/K，末行之后留一个**全空行**。"""
    return [_HDR, _row_at(2, "A1"), _row_at(3, "A2"), [None] * 13]


def _direction_grid():
    """双块表（A 列方向标签、点号在 B 列）：块头行本身**不是**数据行。"""
    hdr = ["", "点号", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程",
           "编号", 46000, 46001, 46002, "本次变量", "变化速率"]

    def head(label):
        return [label, None, None, 46001, "=H2", "=K$1", "=OFFSET(I2,0,2)", None,
                46000, 46001, 46002, None, None]

    def data(r, point):
        return [None, point, 10.0, 46001, "=H%d" % r, "=K$1", "=OFFSET(I%d,0,2)" % r, 1,
                0.9, 0.91, 0.92, None, None]

    return [hdr, head("北方向"), data(3, "B1"), data(4, "B2"),
            head("东方向"), data(6, "B3"), data(7, "B4")]


def _cells(plan):
    return [(c.row, c.col, c.value, c.is_formula, c.kind) for c in plan.cells]


def test_text_of_normalises_none_and_formula_objects():
    """`text_of`：None ⇒ 空串；带 `.text` 的对象（WPS 存盘后的 ArrayFormula）取 text。

    判别力：`v is None` 写成 `is not None` ⇒ None 被 `str()` 成 `"None"`，
    后续正则全部失配（本次时间反解不出轮次，整表静默不写）。
    """

    class _Arr:
        text = "=K$1"

    assert fwp.text_of(None) == ""
    assert fwp.text_of(_Arr()) == "=K$1"
    assert fwp.text_of("=K$1") == "=K$1"


def test_empty_predicate_treats_none_and_blank_as_empty():
    """`_empty`：`None` 与 `""` 算空；`0` 与 `"0"` **不算空**（数值 0 是合法观测值）。

    判别力：三个算子各自会打穿一格 —— `is not None` 让 None 变成"非空"、
    `!= ""` 让空串变成"非空"、`and` 让两者都变成"非空"（空行被当数据行写公式）。
    """
    assert fwp._empty(None) is True
    assert fwp._empty("") is True
    assert fwp._empty(0) is False
    assert fwp._empty("0") is False


def test_is_empty_plan_flag():
    """`SheetWritePlan.is_empty` 必须返回**布尔**，空格清单为真、有格为假。

    判别力：`not self.cells` 去掉 `not` ⇒ 返回元组本身（空计划返回 `()` 为假值）
    ⇒ 调用方"没有可写的格"这一判断整体反转。
    """
    assert fwp.SheetWritePlan("T", 11, 10, ()).is_empty() is True
    one = (fwp.CellWrite(2, 5, "=K$1", True, "本次时间"),)
    assert fwp.SheetWritePlan("T", 11, 10, one).is_empty() is False


def test_infer_round_resolves_previous_column_and_refuses_unknown():
    """从「本次时间」反解该轮：末列 + **严格小于末列**的最近日期列；反解不出 ⇒ None。

    判别力：`last not in date_cols` 写成 `in` ⇒ 合法表直接返回 None（整表不写）；
    `c < last` 写成 `<=` ⇒ 上一列取到末列自己（"上次X"与"本次X"指同一列）。
    """
    assert fwp.infer_round([9, 10, 11], "=K$1") == fwp.Round(11, 10)
    assert fwp.infer_round([9, 10, 11], "=L$1") is None, "末列不在日期列清单里 ⇒ 不猜"
    assert fwp.infer_round([11], "=K$1") is None, "没有更早的日期列 ⇒ 不猜"
    assert fwp.infer_round([9, 10, 11], "=1.5") is None, "形态不符 ⇒ 不猜"


def test_headers_of_reads_titles_and_rate_suffix():
    """表头识别：六个固定标题 + 任意含「速率」的列；无关列不得进映射。

    判别力：`v in ...` 写成 `not in` ⇒ 全部固定标题被排除（计划为空表行）；
    `or "速率" in v` 写成 `and` ⇒ 变化速率列丢失（该期速率永久空白）。
    """
    hdr = fwp.headers_of(_FakeSheet(_simple_grid()))
    assert hdr["上次高程"] == 4 and hdr["本次时间"] == 5 and hdr["本次水位"] == 7
    assert hdr["本次变量"] == 12 and hdr["变化速率"] == 13
    assert "点号" not in hdr and "编号" not in hdr


def test_wide_last_row_ignores_analysis_columns():
    """宽口径末行只看点号列与首两列；**分析列有内容**不得把末行往下拉。

    判别力：`_empty` 取反 ⇒ 末行变成"最后一个有空格的判断"（几乎总是第 2 行）；
    cand 的 `h in PID_TITLES` 写成 `not in` ⇒ 分析列（变化速率）被当点号候选，
    用户在某行手写的备注会把末行拖到那一行 ⇒ 多写公式。
    """
    grid = _simple_grid()
    grid[3][12] = "手写备注"          # 第 4 行只有「变化速率」列有内容
    snap = _FakeSheet(grid)
    assert fwp.wide_last_row(snap, fwp.headers_of(snap)) == 3


def test_macro_rows_matches_row1_range_and_block_targets():
    """宏口径行集合：行1 的 ``[2, End(xlUp)]`` 含中间方向行；其余块头只在有目标表头时展开。

    判别力：``blk.header_row != 1`` 写成 ``==`` ⇒ 含目标表头的块区间不展开；
    ``_macro_header_has_targets`` 去掉 ⇒ 无目标表头的方向行也把整块拖进来。
    """
    assert sorted(fwp.macro_rows(_FakeSheet(_direction_grid()))) == [2, 3, 4, 5, 6, 7]
    # 块2 表头含「上次/本次时间」，且尾部有空白行（End(xlUp) 只到 row7）⇒ 块区间必须并进来
    ncol = 13
    hdr = ["", "点号", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程",
           "编号", 46000, 46001, 46002, "本次变量", "变化速率"]
    def pad(row):
        return list(row) + [None] * (ncol - len(row))
    head1 = pad(["北方向", None, None, 46001, "=H2", "=K$1", "=OFFSET(I2,0,2)",
                 None, 46000, 46001, 46002, None, None])
    data3 = pad([None, "B1", 10.0, 46001, "=H3", "=K$1", "=OFFSET(I3,0,2)", 1,
                 0.9, 0.91, 0.92, None, None])
    head2 = pad(["东方向", None, None, "上次时间", "本次时间", "上次高程"])
    data6 = pad([None, "B2", 10.0, 46001, "=H6", "=K$1", "=OFFSET(I6,0,2)", 1,
                 0.9, 0.91, 0.92, None, None])
    grid = [pad(hdr), head1, data3, head2, data6, pad([])]
    assert sorted(fwp.macro_rows(_FakeSheet(grid))) == [2, 3, 4, 5, 6]


def test_macro_rows_stops_at_last_point_id():
    """`[2, End(xlUp)@点号列]`：尾部空行不得被算进宏口径行集合。

    判别力：`if not _empty(...)` 去掉 `not` ⇒ 末行取到**最后一个空点号的行**
    ⇒ 空行进写入范围。
    """
    assert sorted(fwp.macro_rows(_FakeSheet(_simple_grid()))) == [2, 3]


def test_build_plan_writes_exact_cell_set():
    """单块表：逐格核对（行/列/值/是否公式/种类）—— 这是计划层的主判据。

    判别力：覆盖 11 个算子 —— 两个时间表头的 `or`、`in` 系列、OFFSET 基准的
    `is not None`、变量列/速率列的 `in`/`not in`、速率两列 `and`、相邻格写入。
    """
    snap = _FakeSheet(_simple_grid())
    plan = fwp.build_sheet_plan(snap, snap.value, "表1")
    assert plan is not None
    assert (plan.sheet, plan.last_col, plan.prev_col) == ("表1", 11, 10)
    assert _cells(plan) == [
        item for r in (2, 3) for item in (
            (r, 5, "=K$1", True, "本次时间"),
            (r, 3, 46001, False, "上次时间"),
            (r, 4, "=J%d" % r, True, "上次高程"),
            (r, 6, "=OFFSET(I%d,0,2)" % r, True, "本次高程"),
            (r, 7, "=OFFSET(J%d,0,1)" % r, True, "本次水位"),
            (r, 13, "=L%d/(E%d-C%d)" % (r, r, r), True, "变化速率"),
        )]


def test_build_plan_needs_both_time_headers_without_crashing():
    """缺「本次时间」或「上次时间」⇒ 返回 None，**不得抛 KeyError**。

    判别力：`NJ not in hdr or NI not in hdr` 写成 `and` ⇒ 只缺一个时继续往下走，
    `hdr[NJ_TITLE]` 直接 KeyError（调用方看到的是崩溃而不是"这张表不归本工具管"）。
    """
    no_nj = [list(row) for row in _simple_grid()]
    no_nj[0][4] = "本次值"
    assert fwp.build_sheet_plan(_FakeSheet(no_nj), _FakeSheet(no_nj).value, "T") is None

    no_ni = [list(row) for row in _simple_grid()]
    no_ni[0][2] = "上次值"
    assert fwp.build_sheet_plan(_FakeSheet(no_ni), _FakeSheet(no_ni).value, "T") is None

    no_dates = [list(row) for row in _simple_grid()]
    for c in (8, 9, 10):
        no_dates[0][c] = None
    assert fwp.build_sheet_plan(_FakeSheet(no_dates), _FakeSheet(no_dates).value, "T") is None


def test_build_plan_strict_scope_excludes_tail_residue():
    """strict（生产默认）只写宏会写的行；宽口径才纳入点号列之外的尾部残留行。

    判别力：`allowed is not None and row not in allowed` 的 `is not None` 写成 `is`
    ⇒ strict 模式彻底不筛行；`and` 写成 `or` ⇒ strict=False 时一行都不写。
    """
    grid = [list(row) for row in _simple_grid()]
    grid[3][1] = "尾部残留"          # 行4 点号列(1)为空，但第2列有残留
    snap = _FakeSheet(grid)
    strict = fwp.build_sheet_plan(snap, snap.value, "表2")
    assert strict is not None
    assert sorted({c.row for c in strict.cells}) == [2, 3]

    wide = fwp.build_sheet_plan(snap, snap.value, "表2", strict=False)
    assert wide is not None
    assert sorted({c.row for c in wide.cells}) == [2, 3, 4], (
        "宽口径应把尾部残留行也写进去（这正是它只能做诊断对照的原因）")


def test_build_plan_writes_macro_rows_including_direction_rows():
    """方向块头行落在行1 的 ``[2, End(xlUp)]`` 内时，时间/上次X 必须照宏写。

    判别力：若按“块头是标签行”跳过 → ``立柱水平位移`` 行 24/47 在抑制宏后缺
    `本次/上次时间` 与 `上次累计`（真机两臂 4 格差异）；本次X/变化速率仍只在
    数据行写，不在方向行改写块头公式。
    """
    snap = _FakeSheet(_direction_grid())
    plan = fwp.build_sheet_plan(snap, snap.value, "表2")
    assert plan is not None
    assert sorted({c.row for c in plan.cells}) == [2, 3, 4, 5, 6, 7]
    for row in (2, 5):
        cells = {(c.col, c.kind) for c in plan.cells if c.row == row}
        assert (4, "上次时间") in cells and (6, "本次时间") in cells
        assert (5, "上次高程") in cells
        assert not any(kind in ("本次高程", "变化速率") for _c, kind in cells)


def test_build_plan_date_row_gets_time_writes_but_skips_cur_rate():
    """日期格夹杂行（如块内重复日期行）：宏仍写时间/上次X，P1 不补写本次X/速率。"""
    import datetime
    grid = [list(row) for row in _simple_grid()]
    grid[1][8] = datetime.datetime(2020, 8, 6)   # 行2 日期列有日期对象
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    cells = {(c.col, c.kind) for c in plan.cells if c.row == 2}
    assert (5, "本次时间") in cells and (3, "上次时间") in cells and (4, "上次高程") in cells
    assert not any(kind in ("本次高程", "本次水位", "变化速率") for _c, kind in cells)


def test_build_plan_block_header_with_all_targets_expands_block():
    """块表头同时含全部上次X/时间标题时也必须展开块区间（宏条件为任一命中）。"""
    ncol = 15
    def pad(row):
        return list(row) + [None] * (ncol - len(row))
    hdr = pad(["", "点号", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程",
               "编号", 46000, 46001, 46002, "本次变量", "变化速率"])
    head1 = pad(["北方向", None, None, 46001, "=H2", "=K$1", "=OFFSET(I2,0,2)",
                 None, 46000, 46001, 46002, None, None])
    def data(r, point):
        return pad([None, point, 10.0, 46001, "=H%d" % r, "=K$1",
                    "=OFFSET(I%d,0,2)" % r, 1, 0.9, 0.91, 0.92, None, None])
    all_targets = pad(["东方向", None, None, None, None, None, None,
                       "上次高程", "上次水位", "上次累计", "上次时间", "本次时间"])
    grid = [hdr, head1, data(3, "B1"), data(4, "B2"),
            all_targets, data(6, "B3"), data(7, "B4")]
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    cells = {(c.row, c.col, c.kind) for c in plan.cells}
    assert (6, 8, "上次高程") in cells and (6, 9, "上次水位") in cells \
        and (6, 10, "上次累计") in cells
    assert (6, 11, "上次时间") in cells and (6, 12, "本次时间") in cells
    assert (7, 12, "本次时间") in cells


def test_build_plan_ghost_row_gets_only_macro_time_writes():
    """点号/首两列全空：宏仍无条件写时间/上次X，但本次X/变化速率不得补写。

    判别力：cand 判据若整体去掉 ⇒ 幽灵行会被补上本次高程/变化速率公式；
    若连时间/上次X 也跳过 ⇒ 抑制宏后空行时间列与宏两臂不等价。
    """
    grid = _simple_grid()
    grid[3] = _row_at(4, "A3")
    grid[3][0] = None          # 点号为空
    grid[3][1] = None          # 首两列也为空
    grid[3][7] = 9             # 只有「编号」列有内容
    grid.insert(4, _row_at(5, "A4"))
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    ghost = [(c.col, c.kind) for c in plan.cells if c.row == 4]
    assert ghost == [(5, "本次时间"), (3, "上次时间"), (4, "上次高程")]


def test_build_plan_rate_needs_both_columns():
    """变化速率：`本次变量` 与 `速率` 列**同时存在**才写；缺一个就不写、不崩。

    判别力：两个 `in` 写成 `not in` ⇒ 变量列取到别的列（速率公式引用错列）；
    `if var_col and rate_col` 写成 `or` ⇒ 缺变量列时 `expect_rate(None,...)` 抛 TypeError。
    """
    no_var = [list(row) for row in _simple_grid()]
    no_var[0][11] = "其它量"
    snap = _FakeSheet(no_var)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None and not any(c.col == 13 for c in plan.cells)

    no_rate = [list(row) for row in _simple_grid()]
    no_rate[0][12] = "其它率"
    snap = _FakeSheet(no_rate)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    assert not any(c.col == 1 for c in plan.cells), "缺速率列时不得把公式写进点号列"


def test_build_plan_rate_only_when_target_cell_is_formula():
    """变化速率列只在目标格原本是公式时重写；占位符 `/` 与空值保持原样（与宏一致）。

    判别力：`startswith("=")` 去掉 ⇒ 占位符被公式覆盖（真机测试基准 8 格差异根因）；
    改成 `not ...` ⇒ 现有公式模板整列漏写（标准模板 1905 格对照失败）。
    """
    grid = [list(row) for row in _simple_grid()]
    grid[1][12] = "/"         # 数据行 2：字面占位符
    grid[2][12] = None        # 数据行 3：空值
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    assert not any(c.col == 13 and c.kind == "变化速率" for c in plan.cells), \
        "占位符 / 空值不得被写成变化速率公式"
    grid[1][12] = "=L2/(E2-C2)"    # 数据行 2：已有公式
    grid[2][12] = "/"              # 数据行 3：仍为占位符
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    rate_cells = [(c.row, c.value) for c in plan.cells if c.kind == "变化速率"]
    assert rate_cells == [(2, "=L2/(E2-C2)")], "公式格仍须写，占位符格不得写"

    # 判定必须读 formula_at（而非 Value2/缓存值）：公式求值成数字仍算公式
    grid2 = [list(row) for row in _simple_grid()]
    grid2[1][12] = 0.123
    grid2[2][12] = 0.456
    snap2 = _FakeSheet(grid2)
    formula_map = {2: "=L2/(E2-C2)", 3: "=L3/(E3-C3)"}
    plan2 = fwp.build_sheet_plan(
        snap2, lambda r, c: formula_map.get(r) if c == 13 else snap2.value(r, c), "T")
    assert plan2 is not None
    assert sorted(c.row for c in plan2.cells if c.kind == "变化速率") == [2, 3]


def test_build_plan_prev_unconditional_and_cur_formula_only():
    """上次X 按宏口径无条件重写；本次X 只重写原公式格（占位符保持原样）。

    判别力：PREV 加公式门 ⇒ 抑制宏后宏留下的数值/占位被跳过（两臂 8 格差异）；
    CUR 漏公式门 ⇒ 占位符被覆盖成公式。
    """
    grid = [list(row) for row in _simple_grid()]
    grid[1][3] = "/"                  # 行2 上次高程：占位符
    grid[1][5] = "=OFFSET(I2,0,2)"    # 行2 本次高程：公式
    grid[2][3] = "=H3"                # 行3 上次高程：公式
    grid[2][5] = "/"                  # 行3 本次高程：占位符
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    cells = {(c.row, c.col): c for c in plan.cells}
    assert (2, 4) in cells and (3, 4) in cells, "上次X 按宏口径无条件写公式"
    assert (2, 6) in cells and (3, 6) not in cells, "本次X 仅公式格照写、占位符跳过"


def test_build_plan_cur_cells_need_offset_base():
    """「本次X」必须有可解析的 OFFSET 基准列；解析不出 ⇒ 该列不写（不猜）。

    判别力：`if b is not None` 写成 `is` ⇒ 基准永远不写入映射（本次X列整列消失）；
    `t in hdr and t in base` 写成 `or` ⇒ 无基准时 `base[t]` KeyError。
    """
    grid = [list(row) for row in _simple_grid()]
    for row in grid[1:3]:
        row[6] = "=1.5"          # 「本次水位」公式不是 OFFSET 形态
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    assert not any(c.col == 7 for c in plan.cells), "没有基准列就不该写这一列"
    assert any(c.col == 6 for c in plan.cells), "另一列有基准，必须照写"



# ===========================================================================
# 执行器主循环的边界（§426 · 算子级变异扩面时补）
#
# `p1_formula_apply` 纳入算子级变异首跑 **6/13 = 0.4615、7 存活**：缺口都在
# 「跳过什么、跳过时说什么」——空白表名、下划线辅助表、无计划表、计划为空、
# 单表失败，这五格此前一条判据都没有（既有用例只测写值与批量回退）。
#
# 计划生成器本身另有一套判据（同文件 §414 那一节），这里把 `build_sheet_plan`
# 打桩，专测**主循环的取舍**。
# ===========================================================================
def _book(sheets):
    """最小工作簿替身：``Worksheets`` 既有 ``Count`` 又可按下标调用。"""

    class _Coll:
        def __init__(self, items):
            self._items = list(items)
            self.Count = len(self._items)

        def __call__(self, i):
            return self._items[i - 1]

    return type("Wb", (), {"Worksheets": _Coll(sheets)})()


def _ctx_for(sheets):
    return type("Ctx", (), {"wb": _book(sheets)})()


def _stub_plan(monkeypatch, plan_for):
    """把计划生成打成按表名给结论的桩（生成器自己的判据在 §414 那一节）。"""
    monkeypatch.setattr(p1, "p1_enabled", lambda: True)
    monkeypatch.setattr(p1, "WsSnapshot", lambda _ws: object())
    monkeypatch.setattr(p1, "build_sheet_plan",
                        lambda _snap, _f, name, strict=True, allow_round_fallback=False: plan_for(name))


def test_unnamed_and_helper_sheets_are_skipped(monkeypatch):
    """**空白表名**与**下划线辅助表**一律跳过，只有真表被写。

    判别力：`if not name or name.startswith("_")` 的 `not` 去掉 ⇒ 所有有名字的表都被跳过
    （一格都不写却报 enabled）；`or` 写成 `and` ⇒ 空表名的工作表被当数据表处理
    （计划里没有它的表头 ⇒ 报一堆"失败"或写出空计划）。
    """
    monkeypatch.setattr(p1, "_LAST_STATS", {})
    # 桩对**每张表**都给计划：这样"该不该跳过"只由名字判据决定（否则空表名会被
    # "无计划"那条分支兜住，名字判据写反也看不出来）。
    _stub_plan(monkeypatch, lambda _name: _plan())
    blank = FakeWs()
    blank.Name = ""
    helper = FakeWs()
    helper.Name = "_辅助"
    real = FakeWs()
    real.Name = "T1"
    r = p1.apply_p1_formula_writes(_ctx_for([blank, helper, real]))
    assert r["enabled"] is True
    assert r["sheets"] == 1, "只有真表该被写：%r" % (r,)
    assert r["written"] == 5


def test_sheet_without_plan_is_skipped_silently(monkeypatch):
    """反解不出计划（表头不匹配）⇒ **静默跳过**，不得记一条"失败"。

    判别力：`if plan is None or plan.is_empty()` 的 `is` 写成 `is not None` ⇒
    `None.is_empty()` 抛 AttributeError 并被记进 errors ⇒ 每张非数据表都报一条假失败
    （用户看到一串"P1 公式接管失败"，实际只是那张表不归本工具管）。
    """
    _stub_plan(monkeypatch, lambda _name: None)
    ws = FakeWs()
    ws.Name = "T1"
    r = p1.apply_p1_formula_writes(_ctx_for([ws]))
    assert r["errors"] == [], "无计划不是失败：%r" % (r,)
    assert r["sheets"] == 0 and r["written"] == 0


def test_empty_plan_does_not_count_as_a_written_sheet(monkeypatch):
    """计划**非空对象但零格** ⇒ 既不算写入表，也不进 written。

    判别力：`plan is None or plan.is_empty()` 的 `or` 写成 `and` ⇒ 空计划照旧往下走
    ⇒ `stats["sheets"] += 1`（统计里凭空多一张"已接管"的表，与 written=0 自相矛盾）。
    """
    empty = SheetWritePlan("T1", 11, 10, ())
    _stub_plan(monkeypatch, lambda _name: empty)
    ws = FakeWs()
    ws.Name = "T1"
    r = p1.apply_p1_formula_writes(_ctx_for([ws]))
    assert r["sheets"] == 0, "空计划不该计一张表：%r" % (r,)
    assert r["written"] == 0


def test_single_sheet_failure_is_logged_and_does_not_stop_others(monkeypatch):
    """单表异常只记账、不中断其余表，且**必须留痕**（否则用户无从知道哪张没接上）。

    判别力：`_apply_impl._log` 里的 `if log is not None:` 写成 `is` ⇒ 传了 log 也
    一句话不说（统计里有 error、界面上什么也没有）。
    """
    def _plan_for(name):
        if name == "坏表":
            raise RuntimeError("计划阶段炸了")
        return _plan() if name == "T1" else None

    _stub_plan(monkeypatch, _plan_for)
    bad = FakeWs()
    bad.Name = "坏表"
    good = FakeWs()
    good.Name = "T1"
    logs: list[str] = []
    r = p1.apply_p1_formula_writes(_ctx_for([bad, good]), log=logs.append)
    assert r["sheets"] == 1 and r["written"] == 5, r
    assert any("P1 公式接管在" in m for m in logs), "单表失败必须留痕：%r" % (logs,)

if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# ===========================================================================
# A-2 缺口补齐（2026-12-26 只读验证授权）：文本日期归一化、块表头列、
# 辅助/禁用表过滤（仍不接生产开关：P1_FORMULA_TAKEOVER 默认 False）
# ===========================================================================

def test_sheet_is_planned_matches_macro_filter():
    """sheet_is_planned：下划线/辅助/显式禁用才跳过；未登记开关表默认 fail-open。"""
    assert fwp.sheet_is_planned("监测表") is True
    assert fwp.sheet_is_planned("_WeatherConfig") is False
    assert fwp.sheet_is_planned("配置表", aux=True) is False
    assert fwp.sheet_is_planned("禁用表", {"禁用表": False}) is False
    assert fwp.sheet_is_planned("启用表", {"启用表": True}) is True
    assert fwp.sheet_is_planned("未列表", {"禁用表": False}) is True


def test_text_date_serial_matches_macro_prefix_rule():
    """text_date_serial：仅认 `YYYY-MM-DD` 前缀（同 _mfDateFromStr）；非法/非串 ⇒ None。"""
    import datetime

    from monitor_tool.core.date_conv import date_serial

    assert fwp.text_date_serial("2026-09-18") == date_serial(datetime.date(2026, 9, 18))
    assert fwp.text_date_serial("2026-09-18 00:00:00") == date_serial(datetime.date(2026, 9, 18))
    assert fwp.text_date_serial("2026/09/18") is None
    assert fwp.text_date_serial("不是日期") is None
    assert fwp.text_date_serial(None) is None
    assert fwp.text_date_serial(46263) is None


def test_build_plan_normalizes_text_date_headers_and_prev_value():
    """文本日期表头：归一化写入 row1 + 「上次时间」静态值用序列号（同宏）。"""
    import datetime

    from monitor_tool.core.date_conv import date_serial

    grid = [list(row) for row in _simple_grid()]
    grid[0][8] = "2026-09-17"
    grid[0][9] = "2026-09-18"
    grid[0][10] = "2026-09-19"

    class _TextDateSheet(_FakeSheet):
        """合成快照：dateCols 已识别（row_values 给日期对象），单格 Value2 返回文本。"""

        def row_values(self, r):
            vals = list(super().row_values(r))
            if r == 1:
                vals[8] = datetime.datetime(2026, 9, 17)
                vals[9] = datetime.datetime(2026, 9, 18)
                vals[10] = datetime.datetime(2026, 9, 19)
            return vals

    snap = _TextDateSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    s17 = date_serial(datetime.date(2026, 9, 17))
    s18 = date_serial(datetime.date(2026, 9, 18))
    s19 = date_serial(datetime.date(2026, 9, 19))
    norms = {(c.row, c.col): c for c in plan.cells if c.kind == "日期表头归一化"}
    assert norms[(1, 9)].value == s17 and norms[(1, 9)].is_formula is False
    assert norms[(1, 10)].value == s18
    assert norms[(1, 11)].value == s19
    ni_vals = {c.value for c in plan.cells if c.kind == "上次时间" and c.row in (2, 3)}
    assert ni_vals == {s18}, "「上次时间」静态值必须与宏一样写入归一后的序列号"


def test_build_plan_writes_direction_block_header_columns():
    """方向块表头行（非行1）的列映射也必须生成计划；块头行本身不是数据行。"""
    ncol = 15
    def pad(row):
        return list(row) + [None] * (ncol - len(row))

    hdr = pad(["", "点号", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程",
               "编号", 46000, 46001, 46002, "本次变量", "变化速率"])
    block1_head = pad(["北方向", None, None, 46001, "=H2", "=K$1", "=OFFSET(I2,0,2)",
                       None, 46000, 46001, 46002, None, None])

    def data(r, point):
        return pad([None, point, 10.0, 46001, "=H%d" % r, "=K$1",
                    "=OFFSET(I%d,0,2)" % r, 1, 0.9, "=H%d" % r, 0.92, None, None])

    # 块 2 表头行把「上次时间/本次时间/上次高程」放在与行1不同的列（8/9/10）
    block2_head = pad(["东方向", None, None, None, None, None, None,
                       "上次时间", "本次时间", "上次高程"])
    grid = [hdr, block1_head, data(3, "B1"), data(4, "B2"),
            block2_head, data(6, "B3"), data(7, "B4")]
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "双块")
    assert plan is not None
    cells = {(c.row, c.col): c for c in plan.cells}
    assert (6, 8) in cells and cells[(6, 8)].kind == "上次时间"
    assert cells[(6, 8)].value == 46001 and cells[(6, 8)].is_formula is False
    assert cells[(6, 9)].kind == "本次时间" and cells[(6, 9)].value == "=K$1"
    assert cells[(6, 10)].kind == "上次高程" and cells[(6, 10)].value == "=J6"
    assert (7, 8) in cells and (7, 9) in cells and (7, 10) in cells
    # 行1 的 [2, End] 循环也会写块头行的时间/上次X；但块头行不补写本次X/变化速率
    for row in (2, 5):
        assert (row, 4) in cells and (row, 6) in cells and (row, 5) in cells
        assert not any(r == row and c in (7, 13) for r, c in cells), (
            "块表头/方向行不得被补写本次X/变化速率公式")


def test_read_switch_map_parses_com_switch_section():
    """p1._read_switch_map：解析配置表开关区块；无值=启用、false=禁用、无配置=fail-open 空映射。"""
    class _EndCell:
        Row = 4

        def End(self, _xl):
            return self

    class _Cfg:
        Rows = type("R", (), {"Count": 10})()

        def __init__(self):
            self.grid = {
                (1, 1): "=== 工作表自动新增数据开关 ===",
                (2, 1): "启用表", (2, 2): "true",
                (3, 1): "禁用表", (3, 2): "false",
                (4, 1): "空值表", (4, 2): None,
            }

        def Cells(self, r, c):
            if r == self.Rows.Count:
                return _EndCell()
            return type("C", (), {"Value2": self.grid.get((r, c))})()

    assert p1._read_switch_map(None) == {}
    sw = p1._read_switch_map(_Cfg())
    assert sw == {"启用表": True, "禁用表": False, "空值表": True}


def test_apply_impl_skips_aux_and_disabled_sheets(monkeypatch):
    """执行器主循环：下划线/辅助/禁用表不进 build_sheet_plan，其余表照常进入。"""
    class _Sheet:
        def __init__(self, name, aux=False):
            self.Name = name
            self.aux = aux

    class _SheetSet:
        def __init__(self, items):
            self._items = items

        @property
        def Count(self):
            return len(self._items)

        def __call__(self, i):
            return self._items[i - 1]

    sheets = [_Sheet("_WeatherConfig"), _Sheet("辅助表", aux=True),
              _Sheet("禁用表"), _Sheet("启用表"), _Sheet("未列表")]
    ctx = type("Ctx", (), {
        "wb": type("Wb", (), {"Worksheets": _SheetSet(sheets)})(),
        "cfg_sheet": object(),
    })()
    seen = []
    monkeypatch.setattr(p1, "P1_FORMULA_TAKEOVER", True)
    monkeypatch.setattr(p1, "_read_switch_map", lambda _cfg: {"禁用表": False})
    monkeypatch.setattr(p1, "_is_aux_sheet", lambda ws: ws.aux)
    monkeypatch.setattr(p1, "WsSnapshot", lambda ws: ws)
    monkeypatch.setattr(p1, "build_sheet_plan",
                        lambda _snap, _fa, name, strict=True, allow_round_fallback=False: seen.append(name) or None)
    stats = p1.apply_p1_formula_writes(ctx)
    assert seen == ["启用表", "未列表"]
    assert stats["enabled"] is True and stats["written"] == 0 and stats["errors"] == []


def test_build_plan_normalizes_date_col_from_block_date_cols(monkeypatch):
    """块 dateCols 中额外日期列（不在 row1 date_cols 里）也参与文本日期归一化。

    判别力：`if dc.col not in date_cols` 写成 `in` ⇒ 块 dateCols 被整段跳过，
    row1 之外的归一化漏写（行 302 存活体）。
    """
    import datetime
    from types import SimpleNamespace

    from monitor_tool.core.date_conv import date_serial

    grid = [list(row) + [None, None] for row in _simple_grid()]
    grid[0][14] = "2026-09-20"
    snap = _FakeSheet(grid)
    prof = SimpleNamespace(
        point_id_col=1,
        date_cols=[SimpleNamespace(col=c) for c in (9, 10, 11)],
        blocks=[SimpleNamespace(header_row=1, first_row=2, last_row=3,
                                date_cols=[SimpleNamespace(col=c) for c in (9, 10, 11, 15)])],
    )
    monkeypatch.setattr(fwp, "detect_sheet", lambda _snap: prof)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    norms = {c.col: c for c in plan.cells if c.kind == "日期表头归一化"}
    assert norms[15].value == date_serial(datetime.date(2026, 9, 20))


def test_build_plan_normalizes_date_col_only_in_profile(monkeypatch):
    """prof.date_cols 有而 blocks[].dateCols 为空时仍要归一化（行 305 存活体）。"""
    import datetime
    from types import SimpleNamespace

    from monitor_tool.core.date_conv import date_serial

    grid = [list(row) for row in _simple_grid()]
    grid[0][8] = "2026-09-17"
    grid[0][9] = "2026-09-18"
    grid[0][10] = "2026-09-19"
    snap = _FakeSheet(grid)
    prof = SimpleNamespace(
        point_id_col=1,
        date_cols=[SimpleNamespace(col=c) for c in (9, 10, 11)],
        blocks=[SimpleNamespace(header_row=1, first_row=2, last_row=3, date_cols=[])],
    )
    monkeypatch.setattr(fwp, "detect_sheet", lambda _snap: prof)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    norms = {c.col: c for c in plan.cells if c.kind == "日期表头归一化"}
    assert norms[9].value == date_serial(datetime.date(2026, 9, 17))
    assert norms[11].value == date_serial(datetime.date(2026, 9, 19))


def test_build_plan_block_header_needs_both_time_titles():
    """块表头行只有单个时间标题时不得写时间公式（宏要求 njCol 与 niCol 同时存在）。"""
    grid = _direction_grid()
    grid[4][7] = "本次时间"          # 块 2 表头只有「本次时间」，没有「上次时间」
    snap = _FakeSheet(grid)
    plan = fwp.build_sheet_plan(snap, snap.value, "T")
    assert plan is not None
    assert not any(c.row in (6, 7) and c.col == 8 for c in plan.cells), (
        "nj/ni 不齐时不得写「本次时间」（or 写反会多写格）")


def test_apply_impl_unnamed_sheet_skipped_before_sheet_filter(monkeypatch):
    """空表名必须由名字判据直接跳过（不让到 sheet_is_planned 兜底）。"""
    _stub_plan(monkeypatch, lambda _name: _plan())
    monkeypatch.setattr(p1, "sheet_is_planned", lambda *_a, **_k: True)
    blank = FakeWs()
    blank.Name = ""
    real = FakeWs()
    real.Name = "T1"
    r = p1.apply_p1_formula_writes(_ctx_for([blank, real]))
    assert r["sheets"] == 1 and r["written"] == 5


def test_is_aux_sheet_uses_config_or_weather_fingerprint(monkeypatch):
    """`_is_aux_sheet`：配置/天气任一命中即辅助；两者皆否才放行（or 写成 and 会被抓）。"""
    monkeypatch.setattr(p1._tr, "_is_config_sheet", lambda ws: getattr(ws, "cfg", False))
    monkeypatch.setattr(p1._tr, "_is_weather_sheet", lambda ws: getattr(ws, "wx", False))
    assert p1._is_aux_sheet(type("W", (), {"cfg": True, "wx": False})()) is True
    assert p1._is_aux_sheet(type("W", (), {"cfg": False, "wx": True})()) is True
    assert p1._is_aux_sheet(type("W", (), {"cfg": False, "wx": False})()) is False


def test_set_macro_fixrate_suppression_toggles_and_swallows_errors():
    """抑制门开关：置位/复位调用正确零参宏；旧模板缺宏只留痕不抛错。"""
    calls = []

    class _App:
        def Run(self, name):
            calls.append(name)
            return True

    logs = []
    assert p1.set_macro_fixrate_suppression(_App(), True, log=logs.append) is True
    assert p1.set_macro_fixrate_suppression(_App(), False, log=logs.append) is True
    assert calls == ["MF_P1TakeoverOn", "MF_P1TakeoverOff"]
    assert any("置位" in m for m in logs) and any("复位" in m for m in logs)

    class _BadApp:
        def Run(self, _name):
            raise RuntimeError("宏不存在")

    bad_logs = []
    assert p1.set_macro_fixrate_suppression(_BadApp(), True, log=bad_logs.append) is False
    assert any("失败" in m for m in bad_logs)

def test_build_plan_round_fallback_only_when_enabled():
    """P1 抑制宏后「本次时间」公式可能非末列引用；仅显式启用时按末两日期列兜底。"""
    grid = [list(row) for row in _simple_grid()]
    grid[1][4] = "=K2+1"             # 行2 本次时间：宏未改写时的旧形态
    grid[2][4] = "=K3+1"
    snap = _FakeSheet(grid)
    assert fwp.build_sheet_plan(snap, snap.value, "T") is None, "默认不得猜轮次"
    plan = fwp.build_sheet_plan(snap, snap.value, "T", allow_round_fallback=True)
    assert plan is not None
    assert (plan.last_col, plan.prev_col) == (11, 10)
    # 恰有两个日期列时兜底仍成立（len(dates) >= 2 边界）
    grid2 = [list(row) for row in grid]
    grid2[0][8] = "非日期占位"
    for row in grid2[1:]:
        row[8] = "id"
    snap2 = _FakeSheet(grid2)
    plan2 = fwp.build_sheet_plan(snap2, snap2.value, "T", allow_round_fallback=True)
    assert plan2 is not None and (plan2.last_col, plan2.prev_col) == (11, 10)
