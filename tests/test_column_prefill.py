# -*- coding: utf-8 -*-
"""B 层填值（``core/column_prefill.py``）的**行为守卫**（假 COM，不碰 WPS）。

守什么
------
① **默认关**：开关关时**一个字节都不写**（阶段纪律"默认走现路径、回退一行开关"）。
② **只写目标列**：生成列（源列）的公式**一个字节都不许动** ——
   覆写生成列公式是 2026-10-21 验收踩过的真缺陷（计划列 G ≠ 输出列 E）。
③ **值 == 独立手算**：用**手写一遍的公式语义**算出期望值（不依赖被测求值器）
   ⇒ 证明「填进去的就是该填的」，而不是「填进去的和计划一样」（同义反复）。
④ **增量族**：基值取**紧邻左侧的日期列**；基值缺失 ⇒ **拒绝算**（fail-closed）。
⑤ **双块表拒绝**：A 列有「方向」标签 ⇒ 块 2 的块头行日期本轮未实现 ⇒ **一格都不写**。
⑥ **形态未登记 ⇒ 拒绝写**（不猜、不半接管），且**跳过原因必须留在报告里**。
⑦ **不依赖宏**：填值只吃一个**工作表对象**（结构上不可能调 ``app.Run``）。

判别力（铁律 1：打坏它必红）
--------------------------
本文件的守卫经 ``logs/_mutate_check_b3.py`` 做过**变异实证**（改坏 ⇒ 判红 ⇒ 还原 ⇒ 复绿）：
默认开关、双块拒绝、fail-closed、基值列取法四处各注入一次缺陷。
"""
from __future__ import annotations

import math
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import column_prefill as cp  # noqa: E402
from monitor_tool.core import sampling  # noqa: E402


# --------------------------------------------------------------------------- #
# 假 COM：只实现本模块与 A 层用到的几个口子
# --------------------------------------------------------------------------- #
class _FakeCell:
    def __init__(self, ws, row, col):
        self._ws = ws
        self._row = row
        self._col = col

    @property
    def Value(self):
        return self._ws.values.get((self._row, self._col))

    @Value.setter
    def Value(self, v):
        self._ws.values[(self._row, self._col)] = v

    Value2 = Value

    @property
    def Formula(self):
        return self._ws.formulas.get((self._row, self._col))

    @Formula.setter
    def Formula(self, v):
        self._ws.formulas[(self._row, self._col)] = v

    @property
    def NumberFormat(self):
        return self._ws.formats.get((self._row, self._col), "")

    @NumberFormat.setter
    def NumberFormat(self, v):
        self._ws.formats[(self._row, self._col)] = v


class _FakeUsed:
    def __init__(self, ncol, nrow):
        self.Column = 1
        self.Row = 1
        self.Columns = type("C", (), {"Count": ncol})()
        self.Rows = type("R", (), {"Count": nrow})()


class _FakeRange:
    """``Range(cellA, cellB)`` / ``Range("A1:B3")`` 的二维块（值可写）。"""

    def __init__(self, ws, r1, c1, r2, c2):
        self._ws = ws
        self._r1, self._c1, self._r2, self._c2 = r1, c1, r2, c2

    @property
    def Value2(self):
        return [[self._ws.values.get((r, c)) for c in range(self._c1, self._c2 + 1)]
                for r in range(self._r1, self._r2 + 1)]

    @Value2.setter
    def Value2(self, block):
        for i, row in enumerate(block or []):
            for j, v in enumerate(row or []):
                self._ws.values[(self._r1 + i, self._c1 + j)] = v

    @property
    def Formula(self):
        return [[self._ws.formulas.get((r, c)) for c in range(self._c1, self._c2 + 1)]
                for r in range(self._r1, self._r2 + 1)]


class _FakeEntire:
    def __init__(self, ws, letter):
        self._ws = ws
        self._letter = letter

    def Insert(self, *args, **kwargs):
        self._ws.inserted.append(self._letter)


def _a1_to_rc(text: str) -> tuple[int, int]:
    """``"E2"`` → ``(行, 列)``（1-based）。"""
    s = text.strip().upper()
    letters = ""
    i = 0
    while i < len(s) and s[i].isalpha():
        letters += s[i]
        i += 1
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - 64)
    return int(s[i:] or 0), col


class _FakeWs:
    """最小假工作表：``values`` 存字面值、``formulas`` 存公式文本。

    ⚠ **刻意不实现** ``Run`` / ``Execute`` 等宏入口 ⇒ 任何"去调宏"的写法都会
    直接抛 :class:`AttributeError` ⇒ 守卫「B 轨不依赖宏」是**结构性**成立的。
    """

    def __init__(self, values=None, formulas=None, ncol=40, nrow=6):
        self.values = dict(values or {})
        self.formulas = dict(formulas or {})
        self.formats = {}
        self.inserted = []
        self._ncol = ncol
        self._nrow = nrow

    @property
    def UsedRange(self):
        return _FakeUsed(self._ncol, self._nrow)

    def Cells(self, row, col):
        return _FakeCell(self, row, col)

    def Range(self, *args):
        if len(args) == 1 and isinstance(args[0], str):
            spec = args[0].strip().upper()
            if ":" not in spec:
                raise RuntimeError("假 COM：Range(%r) 不支持单格" % spec)
            left, right = spec.split(":", 1)
            if right.isalpha() and left.isalpha():
                # "E:E" ⇒ 整列（插列用）
                return type("R", (), {"EntireColumn": _FakeEntire(self, spec)})()
            r1, c1 = _a1_to_rc(left)
            r2, c2 = _a1_to_rc(right)
            return _FakeRange(self, min(r1, r2), min(c1, c2), max(r1, r2), max(c2, c2))
        a, b = args[0], args[1]
        return _FakeRange(self, min(a._row, b._row), min(a._col, b._col),
                          max(a._row, b._row), max(a._col, b._col))


# --------------------------------------------------------------------------- #
# 夹具：一张"生产·水平位移"形状的表（插列**之后**的状态）
# --------------------------------------------------------------------------- #
#: 生产·水平位移的抽样公式（真模板逐字原文，见 tests/fixtures/sampling_shapes.json）。
#: ⚠ 形态识别会把**列引用与数字字面量**都压成 ``#`` ⇒ 逐行只改行号不影响识别。
BASE_FORMULA = (
    "=_xlfn.LET(_xlpm.lz,NA{r},_xlpm.noise,(RAND()*(1.3--1.3)+-1.3),"
    "_xlpm.new,(_xlpm.lz+_xlpm.noise),_xlpm.steps,"
    "IF(ABS(_xlpm.new)>5,CEILING((ABS(_xlpm.new)-5)/0.5,1),0),"
    "_xlpm.adj,-SIGN(_xlpm.new)*_xlpm.steps*0.5,"
    "ROUND(_xlpm.lz+_xlpm.noise+_xlpm.adj,2))"
)

SHEET = "水平位移"
TARGET_COL = 5          # 本期新列（插在日期段末列 4 之后）
SOURCE_COL = 6          # 生成列（LET+RAND）
BASE_COL = 4            # 上一期输出列（紧邻新列左侧的日期列）
LITERAL_COL = 365       # **NA** 列（公式里 lz 的来源；NA = 14*26+1 = 365）
SEED = "b3-guard-seed"


def _monitor_ws(formula_rows=(2, 3, 4), lz=(1.0, 4.0, 2.0),
                direction_label=False, extra_formulas=None):
    """造一张"插完列、还没填值"的监测表。

    版面：行 1 = 点号 + 3 个日期列（2/3/4）+ **新列 5**（已写表头日期）
    + 生成列 6；数据行 2/3/4；``NA`` 列（39）放 lz 基线。
    """
    values = {(1, 1): "点号", (1, 2): 44047, (1, 3): 44048, (1, 4): 44049,
              (1, 5): 44050}
    formulas = {}
    for i, r in enumerate(formula_rows):
        values[(r + 1, LITERAL_COL)] = lz[i]
        formulas[(r, SOURCE_COL)] = BASE_FORMULA.format(r=r + 1)
    if direction_label:
        values[(2, 1)] = "北方向"
    if extra_formulas:
        formulas.update(extra_formulas)
    ws = _FakeWs(values, formulas, ncol=40, nrow=6)
    ws._ncol, ws._nrow = 40, 6
    return ws


# --------------------------------------------------------------------------- #
# 独立手算（**不依赖被测求值器**）
# --------------------------------------------------------------------------- #
def _excel_ceiling(x: float, sig: float) -> float:
    """Excel ``CEILING(x, sig)``（正数向上取整到 sig 的倍数）。"""
    return math.ceil(x / sig - 1e-12) * sig


def _excel_sign(x: float) -> float:
    """Excel ``SIGN(x)``。"""
    if x > 0:
        return 1.0
    if x < 0:
        return -1.0
    return 0.0


def _excel_round(x: float, n: int) -> float:
    """Excel ``ROUND(x, n)``（四舍五入、**远离零**；不是 Python 的银行家舍入）。"""
    factor = 10 ** n
    y = x * factor
    # 先做 15 位有效数字规整（与 Excel 一致），再远离零取整
    y = float("%.15g" % y)
    return (math.floor(y + 0.5) if y >= 0 else math.ceil(y - 0.5)) / factor


def _expect_cumulative(lz: float, rand: float) -> float:
    """手算「生产·水平位移」形态的期望值（公式语义抄一遍，不问被测实现）。"""
    noise = rand * (1.3 - -1.3) + -1.3
    new = lz + noise
    steps = 0.0 if abs(new) <= 5 else _excel_ceiling((abs(new) - 5) / 0.5, 1)
    adj = -_excel_sign(new) * steps * 0.5
    return _excel_round(lz + noise + adj, 2)


def _rand_of(row: int, col: int = TARGET_COL) -> float:
    """本轮该格的确定性抽样值（种子 → 均匀数的映射另有守卫）。"""
    from monitor_tool.core.sampling_plan import cell_ref
    return sampling.deterministic_uniform(SEED, SHEET, cell_ref(row, col))


# --------------------------------------------------------------------------- #
# ① 默认关
# --------------------------------------------------------------------------- #
def test_module_default_is_off():
    """模块默认必须**关**（阶段纪律：默认走现路径，回退是一行开关）。"""
    assert cp.B_LAYER_PREFILL_ENABLED is False


def test_switch_off_writes_nothing(monkeypatch):
    """开关关 ⇒ **一个字节都不写**（射针必须不响）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", False)
    ws = _monitor_ws()
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.enabled
    assert rep.written == 0
    assert not rep.ok
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None, "开关关闭时不得写目标列"


# --------------------------------------------------------------------------- #
# ② 只写目标列 + 值 == 独立手算
# --------------------------------------------------------------------------- #
def test_enabled_writes_only_target_column(monkeypatch):
    """开关开 ⇒ 值写进**目标列**，生成列的公式**原封不动**。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws()
    before = dict(ws.formulas)
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert rep.ok, rep.summary()
    assert rep.written == 3, "三个抽样行都该被写：%s" % rep.summary()
    assert ws.formulas == before, "生成列的公式**一个字节都不许动**"
    for r in (2, 3, 4):
        assert isinstance(ws.values.get((r, TARGET_COL)), float)


def test_written_value_matches_independent_hand_calc(monkeypatch):
    """写进去的值 == **手算**的期望值（期望值独立写一遍公式，不问被测实现）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws()
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert rep.ok, rep.summary()
    lz_by_row = {2: 1.0, 3: 4.0, 4: 2.0}
    for r, lz in lz_by_row.items():
        want = _expect_cumulative(lz, _rand_of(r))
        got = ws.values.get((r, TARGET_COL))
        assert got is not None, "第 %d 行没写进去" % r
        assert abs(float(got) - want) < 1e-9, \
            "第 %d 行值不符：写入 %r，手算 %r" % (r, got, want)


def test_same_seed_same_value(monkeypatch):
    """同一 seed ⇒ 同一批值（可复算）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws1 = _monitor_ws()
    ws2 = _monitor_ws()
    cp.fill_new_column(ws1, SHEET, TARGET_COL, seed=SEED)
    cp.fill_new_column(ws2, SHEET, TARGET_COL, seed=SEED)
    for r in (2, 3, 4):
        assert ws1.values[(r, TARGET_COL)] == ws2.values[(r, TARGET_COL)]


# --------------------------------------------------------------------------- #
# ③ 增量族（``$I$``）：基值取紧邻左侧的日期列
# --------------------------------------------------------------------------- #
#: 墙身测斜形态（**增量族**：公式里出现 ``$I$`` ⇒ 新列 = 上期值 + 增量）。
#: ⚠ 逐字取自 ``tests/fixtures/sampling_shapes.json``（标准模板真模板原文）——
#:   形态识别靠**结构签名** ⇒ 必须一字不差。
INCR_FORMULA = (
    "=_xlfn.LET(_xlpm.raw,IF($I$5=1,(1-$I$4)*(IF($I$6>=1,$I$9*$I$7*"
    "IF(AND($I$5>0,ISNUMBER(B2)),EXP(-(((B2-$I$8)/$I$10)^2)),0),0)+"
    "IF($I$6>=2,$I$12*$I$7*IF(AND($I$5>0,ISNUMBER(B2)),EXP(-(((B2-$I$11)/$I$13)^2)),0),0)+"
    "IF($I$6>=3,$I$15*$I$7*IF(AND($I$5>0,ISNUMBER(B2)),EXP(-(((B2-$I$14)/$I$16)^2)),0),0))"
    "+$I$4*($I$3+($I$2-$I$3)*RAND()),$I$3+($I$2-$I$3)*RAND()),"
    "_xlpm.cum,$P2+_xlpm.raw,_xlpm.dev,_xlpm.cum-$C2,_xlpm.over,MAX(0,ABS(_xlpm.dev)-$I$17),"
    "_xlpm.corr,SIGN(_xlpm.dev)*CEILING(_xlpm.over,$I$18),_xlpm.raw-_xlpm.corr)"
)


def _incremental_ws():
    """一张增量族形态的表（``$I$`` 参数在第 9 列；参数值取自形态夹具的 resolver）。"""
    ws = _monitor_ws(formula_rows=())
    for r in (2, 3, 4):
        ws.formulas[(r, SOURCE_COL)] = INCR_FORMULA
    # $I$2..$I$18（第 9 列）· B2（第 2 列）· C2（第 3 列）· P2（第 16 列）
    ws.values.update({
        (2, 9): 0.0, (3, 9): 0.0, (4, 9): 1.0, (5, 9): 1.0, (6, 9): 1.0, (7, 9): 1.0,
        (8, 9): 0.0, (9, 9): 1.0, (10, 9): 1.0, (11, 9): 0.0, (12, 9): 0.0, (13, 9): 1.0,
        (14, 9): 0.0, (15, 9): 0.0, (16, 9): 1.0, (17, 9): 5.0, (18, 9): 1.0,
        (2, 2): 0.0, (2, 3): 0.0, (2, 16): 10.0,
        # 上一期输出列（第 4 列）的行值 = 增量族的**基值**
        (2, 4): 1.0, (3, 4): 2.0, (4, 4): 3.0,
    })
    return ws


def test_base_column_is_previous_date_column():
    """增量族的基值列 = **紧邻左侧的日期列**（与 A 层接线层同款判据）。"""
    ws = _monitor_ws()
    assert cp.base_column_of(ws, TARGET_COL) == BASE_COL
    # 左边不是日期列 ⇒ 不给基值（增量族会因此拒绝算，不猜）
    assert cp.base_column_of(ws, TARGET_COL + 3) == 0


def test_incremental_value_is_base_plus_increment(monkeypatch):
    """增量族：新列 = **上期值 + 增量**（漏掉基值就会把累计值写成增量）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _incremental_ws()
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert rep.ok, rep.summary()
    for r in (2, 3, 4):
        got = ws.values.get((r, TARGET_COL))
        assert got is not None, "第 %d 行没写进去" % r
        # 增量部分：用公开求值器单独算一遍（**不经**计划层）⇒ 差值必须正好是基值
        ctx = sampling.EvalContext(
            sheet=SHEET, row=r, col=SOURCE_COL, rand_value=_rand_of(r),
            resolve=lambda rr, cc: ws.values.get((rr, cc)))
        res = sampling.evaluate(INCR_FORMULA, ctx)
        assert res.error is None, res.error
        base = float(ws.values[(r, BASE_COL)])
        want = float(res.value) + base
        assert abs(float(got) - want) < 1e-9, \
            "第 %d 行值不符：写入 %r，期望 %r（增量 %r + 基值 %r）" \
            % (r, got, want, res.value, base)


def test_incremental_without_base_refuses(monkeypatch):
    """增量族**没有基值列** ⇒ **拒绝算**（fail-closed，不写半截）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _incremental_ws()
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED, base_col=0)
    assert not rep.ok
    assert rep.written == 0
    assert "上一期输出列" in (rep.error or "") + " ".join(w for _s, _c, w in rep.skipped)
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None


# --------------------------------------------------------------------------- #
# ④ 双块表拒绝
# --------------------------------------------------------------------------- #
def test_double_block_sheet_is_refused(monkeypatch):
    """双块表且**块头行没有本期日期** ⇒ **一格都不写**，并如实说明原因。

    【§114 轮 A3 · 行为变更的显式更新 + 理由】
    ------------------------------------------------
    此前本用例钉的是「双块表**一律拒绝**」⇒ 因为当时插列侧**只写行 1**，
    块 2 认不出本期 ⇒ 宏的自动填充会**再插一列** ⇒ 同一日期两列。
    ⇒ 现插列侧已按宏的 ``[BLOCK-HDR-V1]`` 把新日期写进各块块头行 ⇒ 双块表**能填**了；
    ⇒ 但填值前**验证前提**：块头行必须**确实**拿到本期日期（不假设、只验证）
    ⇒ 前提不就位 ⇒ **仍然拒绝**（fail-closed，绝不交半残表）。
    """
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(direction_label=True)
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert rep.double_block is True
    assert not rep.ok and rep.written == 0
    assert "双块" in (rep.error or "")
    assert "块头行" in (rep.error or ""), "必须点名「块头行没有本期日期」"
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None


def test_double_block_fills_when_block_header_has_new_date(monkeypatch):
    """块头行**已拿到本期日期**（插列侧写的）⇒ 正常填值（这是 A3 的正向判据）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(direction_label=True)
    # 插列侧做的事：把新日期同步到块 2 的块头行（第 2 行）
    ws.values[(2, TARGET_COL)] = ws.values[(1, TARGET_COL)]
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert rep.double_block is True
    assert rep.ok, rep.summary()
    assert rep.written == 3
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is not None, "第 %d 行没写进去" % r


def test_block_header_date_check_detects_mismatch():
    """块头行日期**与行 1 不一致** ⇒ 判不就位（这是 fail-closed 的前提判据）。"""
    ws = _monitor_ws(direction_label=True)
    ws.values[(2, TARGET_COL)] = 99999          # 块头行拿了个别的日期
    ok, why = cp.block_header_dates_ok(ws, TARGET_COL)
    assert ok is False
    assert "块头行" in why and "≠" in why


def test_direction_label_detection_matches_macro_rule():
    """方向标签判据 = A 列文本**含**「方向」（与宏 ``/方向/.test(a)`` 同口径）。"""
    ws = _monitor_ws()
    assert cp.direction_label_rows(ws) == []
    ws2 = _monitor_ws(direction_label=True)
    assert cp.direction_label_rows(ws2) == [2]
    assert cp.is_double_block(ws2) is True
    assert cp.is_double_block(ws) is False


# --------------------------------------------------------------------------- #
# ⑤ 形态未登记 ⇒ 拒绝写 + 跳过原因必须留痕
# --------------------------------------------------------------------------- #
def test_unknown_shape_refuses_and_reports_reason(monkeypatch):
    """形态未登记 ⇒ **一格都不写**，且**跳过原因要留在报告里**（不静默）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(extra_formulas={(2, SOURCE_COL): "=RAND()*3+1"})
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.ok
    assert rep.written == 0
    assert rep.skipped, "跳过原因必须留痕（不静默）"
    assert "形态" in " ".join(w for _s, _c, w in rep.skipped)
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None


def test_source_equals_target_refuses(monkeypatch):
    """目标列 == 生成列 ⇒ **拒绝**（会覆写生成列的公式）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws()
    rep = cp.fill_new_column(ws, SHEET, SOURCE_COL, seed=SEED)
    assert not rep.ok and rep.written == 0
    assert "生成列" in (rep.error or "")


# --------------------------------------------------------------------------- #
# ⑥ 不依赖宏（结构性）
# --------------------------------------------------------------------------- #
def test_fill_needs_only_a_worksheet(monkeypatch):
    """填值只吃工作表对象 ⇒ **结构上不可能调宏**（假 COM 没有 Run 口子）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws()
    assert not hasattr(ws, "Run")
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert rep.ok, rep.summary()
    assert ws.inserted == [], "填值不得触发任何插列动作"


# --------------------------------------------------------------------------- #
# ⑦ 判别力自检（守卫恒绿 = 没判别力 ⇒ 这里当場打坏一次看看）
# --------------------------------------------------------------------------- #
def test_guard_is_discriminating(monkeypatch):
    """把「双块拒绝」打坏 ⇒ 本文件的判据必须判红（否则守卫恒绿）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(direction_label=True)
    # 变异：假装不是双块表
    monkeypatch.setattr(cp, "is_double_block", lambda _ws: False)
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.double_block, "变异后本应不再判定为双块表（否则本用例恒真）"


# --------------------------------------------------------------------------- #
# ⑧ 降级分支：fail-closed 的**每一道**都要有守卫（读不到 / 判不出 ⇒ 拒绝，不猜）
# --------------------------------------------------------------------------- #
def test_summary_speaks_in_all_three_states():
    """报告的一行摘要：关 / 失败 / 成功 三种状态都要有话说。"""
    assert "未启用" in cp.PrefillReport(enabled=False).summary()
    assert "失败" in cp.PrefillReport(enabled=True, error="坏了").summary()
    assert "写入" in cp.PrefillReport(enabled=True, written=3).summary()


def test_column_values_case_moved_to_block_header_suite():
    """⚠ **【§115 轮 · 迁移说明】**「COM 整块形状规整」这条用例**已迁到**
    ``tests/test_block_header.py::test_column_values_normalizes_every_com_shape``。

    理由（T13：行为变更要显式更新对应测试并写明理由）：
      块头行语义（定位/写入/校验）整体**下沉**到 ``core/block_header.py``
      ⇒ ``_column_values`` 的**实现地址**随之改变 ⇒ 用例跟着走。
    ⇒ **断言的行为一个字没改**（还是那 5 种 COM 形状），只是**被测对象换了地址**。
    ⇒ 本条只留一句「它迁走了」的**路标**，防止下一个人以为这条判据凭空消失。
    """
    from monitor_tool.core import block_header as bh
    assert bh._column_values([[1], [2]], 2) == [1, 2]


def test_block_header_semantics_have_a_single_implementation():
    """块头行语义**只有一处实现**（本模块是**再导出**，不是副本）。

    ⚠ 本仓头号禁忌「同一语义两处实现」⇒ 若是另抄一份，两边会**各自漂移**
    （改一处忘了另一处 ⇒ 双块表行为不一致，且极难查）。
    """
    from monitor_tool.core import block_header as bh
    assert cp.direction_label_rows is bh.direction_label_rows
    assert cp.is_double_block is bh.is_double_block
    assert cp.block_header_dates_ok is bh.block_header_dates_ok


def test_direction_detection_degrades_when_com_fails():
    """读不到行数 / 读不到 A 列 ⇒ 判「没有方向标签」（**宁可漏判，不误判**）。"""

    class _NoUsed:
        values: dict = {}

        @property
        def UsedRange(self):
            raise RuntimeError("COM 读不到 UsedRange")

    class _NoRange(_FakeWs):
        def Range(self, *args):
            raise RuntimeError("COM 读不到 Range")

    assert cp.direction_label_rows(_NoUsed()) == []
    assert cp.direction_label_rows(_NoRange()) == []


def test_base_column_none_when_date_run_unreadable():
    """读不到日期段 ⇒ **不给基值**（增量族会因此拒绝算，不猜）。"""
    assert cp.base_column_of(object(), 5) == 0


def test_fill_refuses_when_generation_column_missing(monkeypatch):
    """找不到唯一的生成列 ⇒ **拒绝填**（版式不认识就不动手）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(formula_rows=())          # 生成列没有公式
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.ok and rep.written == 0
    assert "生成列" in (rep.error or "")
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None


def test_fill_reports_when_generation_lookup_raises(monkeypatch):
    """定位生成列时 COM 抛异常 ⇒ **如实报错**，不崩、不写。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)

    def _boom(_ws):
        raise RuntimeError("COM 炸了")

    monkeypatch.setattr(cp, "sampling_source_column_of", _boom)
    ws = _monitor_ws()
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.ok and rep.written == 0
    assert "定位生成列失败" in (rep.error or "")
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None


def test_fill_reports_when_plan_generation_raises(monkeypatch):
    """生成计划时抛异常 ⇒ **如实报错**，不崩、不写。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)

    def _boom(*a, **kw):
        raise RuntimeError("计划炸了")

    monkeypatch.setattr(cp.sampling_plan, "plan_from_com", _boom)
    ws = _monitor_ws()
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.ok and rep.written == 0
    assert "生成写入计划失败" in (rep.error or "")
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None


def test_fill_refuses_when_plan_has_no_cell(monkeypatch):
    """计划里**一格都没有**（生成列没有可算的抽样格）⇒ **拒绝写**。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(formula_rows=())          # 生成列有列、但没有抽样格
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.ok and rep.written == 0
    assert rep.error
    for r in (2, 3, 4):
        assert ws.values.get((r, TARGET_COL)) is None


# --------------------------------------------------------------------------- #
# run_all_tests 的退出码契约垫片
# --------------------------------------------------------------------------- #
# ⚠ **必须带**：主入口 ``tests/run_all_tests.py`` 是**逐套件子进程**跑的
# （不是 pytest 聚合跑）⇒ 缺这段垫片时子进程「只定义函数就退出」⇒ **零输出**
# ⇒ 主入口判 ``EMPTY（红）``（该判据在 run_all_tests.py 里专门写了这条提示）。
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# --------------------------------------------------------------------------- #
# §329（2026-11-15）幻影 UsedRange：空行也带 RAND 公式 ⇒ 不得写值
#
# 判据放在本文件而不是 test_sampling_plan.py：后者是变异分数基线登记的目标测试，
# 改它会让 tools/_mutation_baseline.json 的测试 sha256 失配（需全量重跑变异 runner）。
# --------------------------------------------------------------------------- #


def _sp_helpers():
    """延迟导入同目录测试夹具（函数内 import ⇒ 不触发 E402）。"""
    import sys
    from pathlib import Path
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import test_sampling_plan as m
    return m._FakeSheet, m._flat_formula


def _phantom_formula_map(nrows=60):
    """所有行（含幻影）源列都有 RAND 公式；基线列 col1 全部给数值 ⇒ 公式可求值。"""
    _FakeSheet, flat = _sp_helpers()
    formula = flat("A2")
    formulas = {(r, 3): formula.replace("A2", "A%d" % r) for r in range(2, nrows + 1)}
    values = {(r, 1): float(r) for r in range(2, nrows + 1)}
    return formulas, values, nrows


def test_row_filter_limits_plan_to_effective_rows():
    """**判别力对照**：row_filter 只放行有效行；不传 ⇒ 全部幻影行照样生成。

    后半句证明过滤不是恒真：把 plan_from_com 的接线摘掉、或把 row_filter 改成
    恒 True，本判据立刻判红。
    """
    from monitor_tool.core.sampling_plan import plan_sampling_column

    formulas, values, nrows = _phantom_formula_map()
    read_f = lambda r: formulas.get((r, 3))
    read_v = lambda r, c: values.get((r, c))
    kw = dict(source_column=3, target_column=2, seed="seed-A", max_rows=nrows)

    filtered = plan_sampling_column(
        read_f, read_v, "T", row_filter=lambda r: r in {2, 3, 4, 5, 6}, **kw)
    legacy = plan_sampling_column(read_f, read_v, "T", **kw)

    assert len(filtered.cells) == 5, (
        "过滤后只应有 5 个有效行的写入计划；实际 %d" % len(filtered.cells))
    assert len(legacy.cells) == nrows - 1, (
        "默认（不传 row_filter）必须逐字保持原行为；实际 %d" % len(legacy.cells))
    assert len(legacy.cells) > len(filtered.cells), "过滤必须真的少写（防恒真）"


def test_plan_from_com_wires_effective_rows_into_row_filter(monkeypatch):
    """plan_from_com 必须把有效行集合接成 row_filter，且读不出来时不接线。"""
    import monitor_tool.core.sampling_plan as sp

    _FakeSheet, flat = _sp_helpers()
    fake = _FakeSheet(formulas={(2, 3): flat("A2")},
                      values={(2, 1): 2.0}, nrows=6, ncols=3)
    captured = {}

    def _spy(*args, **kwargs):
        captured.update(kwargs)
        return sp.SamplingPlan(sheet="T", source_column=3, target_column=2,
                               seed="seed-A")

    monkeypatch.setattr(sp, "plan_sampling_column", _spy)
    sp.plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")
    rf = captured.get("row_filter")
    assert rf is not None, "有效行集合可判时必须接线（否则幻影行照样写）"
    assert rf(2) is True and rf(4) is False, "row_filter 应只放行有效数据行"

    # fail-open：整列读失败 ⇒ 不接线（宁可多写幻影值，绝不漏写真数据）
    monkeypatch.setattr(sp, "_com_col", lambda *a, **k: None)
    captured.clear()
    sp.plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")
    assert captured.get("row_filter") is None, "读不出来必须 fail-open 不过滤"


def test_effective_data_rows_excludes_direction_labels():
    """方向标签行不是数据行（§291 同款口径）；算不出有效行 ⇒ fail-open。

    双块表实测：把「北方向」当有效行会让集合只剩 1 行 ⇒ 反而把真数据行全漏写
    （比幻影值更严重）。
    """
    from monitor_tool.core.sampling_plan import _effective_data_rows

    _FakeSheet, _ = _sp_helpers()
    fake = _FakeSheet(formulas={}, values={(2, 1): "北方向"}, nrows=10, ncols=3)
    assert _effective_data_rows(fake, 10, 2, {}) is None, (
        "只剩方向标签 ⇒ 空集 ⇒ 必须 fail-open（返回 None）")

    fake2 = _FakeSheet(formulas={},
                       values={(2, 1): "北方向", (3, 2): "P-01", (4, 2): "P-02"},
                       nrows=10, ncols=3)
    rows = _effective_data_rows(fake2, 10, 2, {})
    assert rows == {3, 4}, "col2 的点号行才是有效数据行：%r" % (rows,)


def test_base_column_works_with_exactly_two_date_columns():
    """恰好两列日期时也要给基值（`len(run) >= 2` 写成 `> 2` 会让增量族退化成累计）。"""
    ws = _FakeWs({(1, 1): "点号", (1, 2): 44047, (1, 3): 44048}, {}, ncol=10, nrow=6)
    assert cp.base_column_of(ws, 3) == 2

# --------------------------------------------------------------------------- #
# ⑨ A-1 目标形态：生成列为空且上期有值 ⇒ 沿用上期值（与宏预填兜底同口径）
# --------------------------------------------------------------------------- #
def test_carry_previous_when_generated_cell_empty(monkeypatch):
    """合成目标形态：生成列为空、上一期有值 ⇒ 新列沿用上期值（覆盖范围两轨一致）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(formula_rows=(2,), lz=(1.0,))
    # 三行都是有效数据行（点号）；行 3 生成列为空、上一期有值
    ws.values.update({(2, 1): "A1", (3, 1): "A2", (4, 1): "A3", (3, BASE_COL): 7.5})
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert rep.ok, rep.summary()
    assert rep.carried == 1, "应记录沿用上期值 1 格：%s" % rep.summary()
    assert rep.written == 2, "行 2 抽样 + 行 3 沿用上期值：%s" % rep.summary()
    assert ws.values.get((3, TARGET_COL)) == 7.5
    assert ws.values.get((4, TARGET_COL)) is None, "上期也为空的行不得写值"
    assert ws.formulas.get((2, SOURCE_COL), "").startswith("="), "生成列公式不得被改"


def test_carry_previous_non_numeric_refuses(monkeypatch):
    """沿用上期值但上期是非数值 ⇒ fail-closed 拒绝写（不写半截、不猜）。"""
    monkeypatch.setattr(cp, "B_LAYER_PREFILL_ENABLED", True)
    ws = _monitor_ws(formula_rows=(2,), lz=(1.0,))
    ws.values.update({(2, 1): "A1", (3, 1): "A2", (4, 1): "A3", (3, BASE_COL): "坏值"})
    rep = cp.fill_new_column(ws, SHEET, TARGET_COL, seed=SEED)
    assert not rep.ok and rep.written == 0
    assert "非数值" in (rep.error or "")
    assert ws.values.get((3, TARGET_COL)) is None


def test_carry_helper_boundaries_and_fail_closed(monkeypatch):
    """沿用上期值辅助：base_col=0 / 小表 / 读不到源列或上一期列 均按预期处理。"""
    # base_col=0 ⇒ 不启用沿用（直接空，且不得读列）
    ws = _monitor_ws(formula_rows=(2,), lz=(1.0,))
    ws.values.update({(2, 1): "A1", (3, 1): "A2", (3, BASE_COL): 7.5})
    orig_com_col = cp.sampling_plan._com_col

    def _must_not_read(*_a, **_k):
        raise AssertionError("base_col=0 不得读列")

    monkeypatch.setattr(cp.sampling_plan, "_com_col", _must_not_read)
    assert cp._carry_previous_cells(ws, SHEET, SOURCE_COL, TARGET_COL, 0, {2}) == ([], None)
    monkeypatch.setattr(cp.sampling_plan, "_com_col", orig_com_col)

    # 小表 nrow=2：行 2 生成列为空、上一期有值 ⇒ 仍能沿用
    small = _FakeWs({(1, 1): "点号", (1, 2): 44047, (1, 3): 44048,
                     (1, 4): 44049, (1, 5): 44050,
                     (2, 1): "A1", (2, 4): 7.5}, {}, ncol=10, nrow=2)
    cells, err = cp._carry_previous_cells(small, SHEET, SOURCE_COL, TARGET_COL, BASE_COL, set())
    assert err is None and len(cells) == 1 and cells[0].value == 7.5

    # UsedRange.Row/Count 缺失按 1 兜底（不崩）
    class _Used:
        Row = None
        Columns = type("C", (), {"Count": 10})()
        Rows = type("R", (), {"Count": None})()

    class _Ws2(_FakeWs):
        @property
        def UsedRange(self):
            return _Used()

    ws2 = _Ws2({}, {}, ncol=10, nrow=2)
    assert cp._carry_previous_cells(ws2, SHEET, SOURCE_COL, TARGET_COL, BASE_COL, set()) == ([], None)

    # 源列读失败 ⇒ fail-closed 返回错误
    class _FailSource(_FakeWs):
        def Range(self, *args):
            if len(args) == 2 and getattr(args[0], "_col", None) == SOURCE_COL:
                raise RuntimeError("读不到源列")
            return super().Range(*args)

    bad = _FailSource({(1, 1): "点号", (2, 1): "A1", (2, 4): 7.5}, {}, ncol=10, nrow=2)
    cells, err = cp._carry_previous_cells(bad, SHEET, SOURCE_COL, TARGET_COL, BASE_COL, set())
    assert cells is None and "读取生成列/上一期列失败" in (err or "")
