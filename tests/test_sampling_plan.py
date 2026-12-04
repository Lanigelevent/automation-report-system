# -*- coding: utf-8 -*-
"""T2 阶段 1 A 层 · 切片② 准备件：「写入计划层」的行为守卫（`core/sampling_plan.py`）。

这个模块干什么
--------------
把"**新列该写什么值**"做成**纯函数**：读工作簿 → 定位抽样格 → 校验形态 →
求值 → 产出 ``(行, 值, 修正判定)`` 计划。**不写任何文件**（接线是下一步）。

守卫覆盖
--------
① **形态未登记 ⇒ 拒绝算、如实跳过**（不猜、不静默）；
② 求值错误 / 非数值结果 ⇒ 跳过并留痕；
③ **确定性**：同 seed ⇒ 同值；换 seed ⇒ 换值；
④ 基线值取自**值版**工作簿（改它 ⇒ 结果跟着变）；
⑤ 计划值与**手算**一致（期望值在测试里**按公式手写一遍**，不复用被测实现
   ⇒ 两者不一致时必有一方错）；
⑥ **真模板**上的计划**完整**（无跳过）且与手算一致（本地有真实模板才跑，
   不在场时**显式跳过**——跳过 ≠ 通过）。

⚠ 合成夹具用的是**夹具里的真实公式文本**（`tests/fixtures/sampling_shapes.json`）
  ⇒ CI 上没有真实模板也能覆盖**同一种形态**。
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Any

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.limit_apply import (  # noqa: E402
    LimitPlanError,
    LimitSpec,
    apply_from_config,
    apply_to_plan,
    clamp_freq,
    clamp_linear,
    correction_of,
    excel_ceiling,
    parse_plan,
    preflight,
)
from monitor_tool.core.sampling import (  # noqa: E402
    EvalContext,
    deterministic_uniform,
    evaluate,
)
from monitor_tool.core.sampling_plan import (  # noqa: E402
    plan_from_file,
    plan_from_opx,
    plan_sampling_column,
)

FIXTURE = os.path.join(_HERE, "fixtures", "sampling_shapes.json")
FLAT_SHAPE_ID = "f3ce2b7887f38766"      # 标准·水平位移（flat 族）
#: 支撑轴力形态（最简线性）配一个 ``$I$`` 绝对引用 ⇒ 触发宏的**增量族**口径
#: （签名把列引用归一 ⇒ 与登记形态同签名，仍被 classify 认识）。
INCR_FORMULA = "=OFFSET($I$2,0,-2)+RAND()*(10--10)+-10"


def _flat_formula(lz_ref: str = "A2") -> str:
    """取夹具里的**真实** flat 形态公式，把基线引用换成 ``lz_ref``。

    ⚠ 只换引用（``L2`` → ``A2``）⇒ 形态签名不变（签名把列引用归一）⇒
      仍然被形态注册表认识 ⇒ 测的是**真实形态**，不是另造一个。
    """
    with open(FIXTURE, encoding="utf-8") as fh:
        shapes = json.load(fh)["shapes"]
    for s in shapes:
        if s["shape_id"] == FLAT_SHAPE_ID:
            return s["formula"].replace("L2", lz_ref)
    raise AssertionError("夹具里找不到形态 %s" % FLAT_SHAPE_ID)


def _hand_value(lz: float, rand: float) -> tuple[float, float]:
    """按 flat 形态**手写一遍**公式 ⇒ (落盘值, 修正量)。

    ⚠ **不复用**被测求值器 ⇒ 两者不一致时必有一方错（这是"独立期望值"的意义）。
    """
    noise_min, noise_max = -1.3, 1.3
    tol_now, tol_cum, step = 5.0, 9.5, 0.5
    noise = rand * (noise_max - noise_min) + noise_min
    new = lz + noise
    excess_now = max(0.0, abs(noise) - tol_now)
    excess_cum = max(0.0, abs(new) - tol_cum)
    excess = max(excess_now, excess_cum)
    if excess <= 0:
        correction = 0.0
    else:
        sign = math.copysign(1.0, noise) if excess_now > excess_cum else math.copysign(1.0, new)
        k = math.ceil(excess / step - 1e-9)
        correction = sign * k * step
    value = round(lz + noise - correction, 2)          # Excel ROUND（远离零）
    return value, correction


def _synthetic_workbook(tmp_path, formulas: list[str], base_values: list[float],
                        formula_col: int = 3):
    """造一个小簿：表 ``T``，列 A = 基线（值），列 ``formula_col`` = 抽样公式列。

    ⚠ 默认公式在 **C 列**、目标在 **B 列**（源列在目标列右侧）——与真实模板一致
      （生成列住在分析区，本期新列在日期区末尾）。2026-10-21 之前把两列绑成同一
      列是写错列的根因，测试布局也必须反映"两列不同"。
    """
    import openpyxl
    wbf = openpyxl.Workbook()
    wsf = wbf.active
    wsf.title = "T"
    wbv = openpyxl.Workbook()
    wsv = wbv.active
    wsv.title = "T"
    for i, (formula, base) in enumerate(zip(formulas, base_values), start=2):
        wsf.cell(row=i, column=1, value=base)               # 公式版：A 列是"值"格
        wsf.cell(row=i, column=formula_col, value=formula)  # 公式版：抽样公式列
        wsv.cell(row=i, column=1, value=base)               # 值版：A 列的缓存值
    return wbf, wbv


def _plan(wbf, wbv, seed: str = "seed-A", *,
          source: int = 3, target: int = 2, base: int = 0, sheet: str = "T"):
    """按"源列在右、目标列在左"的真实版式产计划。"""
    return plan_from_opx(wbf, wbv, sheet, source_column=source,
                         target_column=target, seed=seed, base_column=base)


def test_plan_matches_hand_computed_value(tmp_path):
    """计划值必须等于**手算**值（期望值在测试里独立写了一遍公式）。"""
    formula = _flat_formula("A2")
    wbf, wbv = _synthetic_workbook(tmp_path, [formula], [10.0])
    plan = _plan(wbf, wbv)
    assert len(plan.cells) == 1, plan.summary()
    cell = plan.cells[0]
    rand = deterministic_uniform("seed-A", "T", "B2")
    want_value, want_corr = _hand_value(10.0, rand)
    assert cell.value == pytest.approx(want_value, abs=1e-9)
    assert cell.correction is not None
    assert cell.correction.applied is (want_corr != 0.0)
    assert cell.correction.amount == pytest.approx(want_corr, abs=1e-9)
    assert cell.shape


def test_plan_is_deterministic_and_seed_sensitive(tmp_path):
    """同 seed ⇒ 同值；换 seed ⇒ 换值（抽样所有权的前提：可复算）。"""
    formula = _flat_formula("A2")
    wbf, wbv = _synthetic_workbook(tmp_path, [formula], [10.0])
    p1 = _plan(wbf, wbv, "seed-A")
    p2 = _plan(wbf, wbv, "seed-A")
    p3 = _plan(wbf, wbv, "seed-B")
    assert p1.cells[0].value == p2.cells[0].value
    assert p1.cells[0].rand == p2.cells[0].rand
    assert p1.cells[0].value != p3.cells[0].value


def test_plan_reads_baseline_from_value_workbook(tmp_path):
    """基线值取自**值版**（改值版 ⇒ 计划值跟着变）。"""
    formula = _flat_formula("A2")
    wbf, wbv = _synthetic_workbook(tmp_path, [formula], [10.0])
    p1 = _plan(wbf, wbv)
    wbv["T"].cell(row=2, column=1, value=3.0)
    p2 = _plan(wbf, wbv)
    assert p1.cells[0].value != p2.cells[0].value


def test_unknown_shape_is_skipped_not_guessed(tmp_path):
    """形态未登记 ⇒ **跳过并留痕**（不猜、不静默）；计划因此**不完整**。"""
    wbf, wbv = _synthetic_workbook(tmp_path, ["=SUMIFS(A1:A2,B1:B2,1)+RAND()"], [1.0])
    plan = _plan(wbf, wbv)
    assert plan.cells == []
    assert plan.skipped and "形态未登记" in plan.skipped[0][2]
    assert plan.ok is False


def test_non_numeric_result_is_skipped(tmp_path):
    """求值结果不是数值 ⇒ 跳过并留痕（不能把 None/文本写进数据）。"""
    formula = '=LET(x,"abc",x&RAND(),x)'
    wbf, wbv = _synthetic_workbook(tmp_path, [formula], [1.0])
    plan = _plan(wbf, wbv)
    assert plan.cells == []
    assert plan.skipped


def test_non_sampling_formulas_are_ignored(tmp_path):
    """不是抽样格（公式里没有 RAND）⇒ **不产出计划**（计划层只管抽样列）。"""
    wbf, wbv = _synthetic_workbook(tmp_path, ["=A2*2"], [10.0])
    plan = _plan(wbf, wbv)
    assert plan.cells == []
    assert plan.skipped == []


def test_missing_sheet_is_reported_not_crashed(tmp_path):
    """表不在工作簿里 ⇒ 如实记一笔跳过（不抛异常）。"""
    wbf, wbv = _synthetic_workbook(tmp_path, ["=A2*2"], [10.0])
    plan = _plan(wbf, wbv, sheet="不存在的表")
    assert plan.cells == []
    assert plan.skipped


def test_real_template_plan_is_complete_and_matches_hand(tmp_path):
    """**真实模板**上的计划必须完整（无跳过）且与手算一致。

    ⚠ 真实模板在 ``data/``（用户业务数据、不入库）⇒ CI 上不在场 ⇒
      **显式跳过**（跳过 ≠ 通过）。
    """
    tpl = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
    if not os.path.exists(tpl):
        pytest.skip("真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是通过")
    import openpyxl
    wbf = openpyxl.load_workbook(tpl, data_only=False, read_only=False)
    wbv = openpyxl.load_workbook(tpl, data_only=True, read_only=False)
    try:
        # 墙顶水平位移：抽样公式在 G 列（生成列=源列）；模板的日期区到 D 列
        # ⇒ 宏插列后的本期新列是 **E 列**（目标列）。两列**不同**是本轮修复的要点。
        plan = plan_from_opx(wbf, wbv, "墙顶水平位移",
                             source_column=7, target_column=5, seed="seed-real")
        assert plan.cells, "真实模板上没算出任何计划 ⇒ 形态识别或求值有问题"
        assert plan.ok, "真实模板上有跳过：%r" % (plan.skipped[:5],)
        assert (plan.source_column, plan.target_column) == (7, 5)
        assert plan.conflated is False
        assert {c.cell[:1] for c in plan.cells} == {"E"}, "计划格必须落在目标列 E"
        # 逐格与手算对照（第一格）
        cell = plan.cells[0]
        lz = wbv["墙顶水平位移"].cell(row=cell.row, column=12).value   # L 列 = 上次值
        assert isinstance(lz, (int, float))
        want_value, want_corr = _hand_value(float(lz), cell.rand)
        assert cell.value == pytest.approx(want_value, abs=1e-6)
    finally:
        wbf.close()
        wbv.close()


def test_source_and_target_columns_are_recorded_separately(tmp_path):
    """源列（公式）与目标列（写值）**必须分别记录**，且计划格落在目标列。

    ⚠ 这是 2026-10-21 写错列缺陷的结构性守卫：旧 API 只有一个 ``column``，
      从哪列算就写回哪列 ⇒ 生成列公式被覆写。现在两列**都必填**（无默认值）。
    """
    formula = _flat_formula("A2")
    wbf, wbv = _synthetic_workbook(tmp_path, [formula], [10.0])
    plan = _plan(wbf, wbv, source=3, target=2)
    assert plan.source_column == 3
    assert plan.target_column == 2
    assert plan.conflated is False
    assert plan.cells[0].col == 2          # 写入目标
    assert plan.cells[0].source_col == 3   # 公式来源
    assert plan.cells[0].cell == "B2"
    assert "源列 3 → 目标列 2" in plan.summary()


# --------------------------------------------------------------------------- #
# 增量族（``$I$``）：新列 = 上期值 + 增量（与宏 _mfPrefillFromPreviousDate 同口径）
# --------------------------------------------------------------------------- #

def test_incremental_shape_adds_previous_output_value(tmp_path):
    """公式含 ``$I$`` ⇒ 计划值 = **基值（上期输出列） + 增量**。

    ⚠ 宏对这类表（墙身测斜）把 ``prevV + randV`` 填进新列；生成列只产出**本期增量**。
      计划层若只写增量 ⇒ 用户的累计位移会被写成"一次增量"（量级完全错误）。
    """
    plan = plan_sampling_column(
        lambda r: INCR_FORMULA if r == 2 else None,
        lambda r, c: 100.0 if c == 1 else 0.0,   # 上期输出列（目标列左侧）= 100；OFFSET 引用 = 0
        "T", source_column=3, target_column=2, base_column=1, seed="seed-A")
    assert plan.incremental is True
    assert plan.base_column == 1
    assert plan.ok, plan.skipped
    cell = plan.cells[0]
    assert cell.base == 100.0
    # 独立复核：增量由求值器单独算一遍（期望值 = 100 + 增量）
    rand = deterministic_uniform("seed-A", "T", "B2")
    res = evaluate(INCR_FORMULA, EvalContext(
        sheet="T", row=2, col=3, rand_value=rand, resolve=lambda _r, _c: 0.0))
    assert cell.value == pytest.approx(100.0 + float(res.value), abs=1e-12)


def test_incremental_without_base_column_is_refused(tmp_path):
    """增量族但**没给上一期输出列** ⇒ 跳过（fail-closed，绝不把累计值写成增量）。"""
    plan = plan_sampling_column(
        lambda r: INCR_FORMULA if r == 2 else None,
        lambda _r, _c: 0.0,
        "T", source_column=3, target_column=2, seed="seed-A")
    assert plan.cells == []
    assert plan.skipped and "缺少上一期输出列" in plan.skipped[0][2]
    assert plan.ok is False


def test_incremental_empty_base_counts_as_zero(tmp_path):
    """基值为空 / 非数值 ⇒ 按 **0**（宏的 ``_mfPrefillFromPreviousDate`` 口径）。"""
    plan = plan_sampling_column(
        lambda r: INCR_FORMULA if r == 2 else None,
        lambda _r, _c: None,
        "T", source_column=3, target_column=2, base_column=1, seed="seed-A")
    assert plan.ok
    assert plan.cells[0].base == 0.0


def test_plan_from_file_handles_missing_file(tmp_path):
    """文件不在 ⇒ 如实记跳过（不抛）。"""
    plan = plan_from_file(os.path.join(str(tmp_path), "不存在.xlsm"), "T",
                          source_column=3, target_column=2, seed="seed-A")
    assert plan.cells == []
    assert plan.skipped


# --------------------------------------------------------------------------- #
# COM 适配器（接线要用它读**会话内存态**）
# --------------------------------------------------------------------------- #

class _FakeCell:
    """假 COM 单元格。"""

    def __init__(self, row: int, col: int, book: "_FakeSheet") -> None:
        self.row = row
        self.col = col
        self._book = book

    @property
    def Formula(self) -> Any:  # noqa: N802 - COM 属性名
        """该格的公式文本。"""
        return self._book.formulas.get((self.row, self.col))

    @property
    def Value2(self) -> Any:  # noqa: N802 - COM 属性名
        """该格的缓存值（**逐格读** ⇒ 计数，性能守卫用）。"""
        self._book.cell_reads += 1
        return self._book.values.get((self.row, self.col))


class _FakeRange:
    """假 COM 区域（``Cells(a,b)`` / ``Cells(c,d)`` 之间的整块）。"""

    def __init__(self, book: "_FakeSheet", r1: int, c1: int, r2: int, c2: int) -> None:
        self._book = book
        self._r1, self._c1, self._r2, self._c2 = r1, c1, r2, c2

    @property
    def Formula(self) -> Any:  # noqa: N802 - COM 属性名
        """整块的公式（二维数组）。"""
        return self._block("formulas")

    @property
    def Value2(self) -> Any:  # noqa: N802 - COM 属性名
        """整块的缓存值（二维数组）。"""
        return self._block("values")

    def _block(self, attr: str) -> list[list[Any]]:
        src = getattr(self._book, attr)
        out = []
        for r in range(self._r1, self._r2 + 1):
            out.append([src.get((r, c)) for c in range(self._c1, self._c2 + 1)])
        return out


class _FakeSheet:
    """假 COM 工作表（够 `plan_from_com` 用）。"""

    def __init__(self, formulas: dict, values: dict, nrows: int, ncols: int) -> None:
        self.formulas = formulas
        self.values = values
        self._nrows = nrows
        self._ncols = ncols
        self.UsedRange = _FakeUsedRange(self)
        #: 整块读的次数（性能守卫用）
        self.range_reads = 0
        #: 逐格读的次数（性能守卫用）
        self.cell_reads = 0

    def Cells(self, row: int, col: int) -> _FakeCell:  # noqa: N802 - COM 方法名
        """返回一个假单元格。"""
        return _FakeCell(row, col, self)

    def Range(self, a: Any, b: Any = None) -> _FakeRange:  # noqa: N802 - COM 方法名
        """返回一个假区域（``Cells(a,b)`` .. ``Cells(c,d)``）。"""
        self.range_reads += 1
        return _FakeRange(self, a.row, a.col, b.row, b.col)


class _FakeUsedRange:
    """假 ``UsedRange``。"""

    def __init__(self, sheet: _FakeSheet) -> None:
        self.Column = 1
        self.Columns = _FakeCount(sheet._ncols)
        self.Row = 1
        self.Rows = _FakeCount(sheet._nrows)


class _FakeCount:
    """假 ``Columns.Count`` / ``Rows.Count``。"""

    def __init__(self, n: int) -> None:
        self.Count = n


def test_com_adapter_and_opx_adapter_agree():
    """**两种适配器必须产出同一份计划**（同一公式、同一输入 ⇒ 同一结果）。

    ⚠ 为什么重要：接线时读的是**会话内存态**（COM 适配器），而离线核对用的是
      **磁盘文件**（openpyxl 适配器）⇒ 两者若不一致 ⇒ 离线证据对不上真机行为。
    """
    from monitor_tool.core.sampling_plan import plan_from_com

    formula = _flat_formula("A2")
    wbf, wbv = _synthetic_workbook(None, [formula], [10.0])
    plan_opx = _plan(wbf, wbv)
    assert (plan_opx.source_column, plan_opx.target_column) == (3, 2)

    fake = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=3, ncols=3)
    plan_com = plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")

    assert len(plan_opx.cells) == len(plan_com.cells) == 1
    assert plan_com.cells[0].value == pytest.approx(plan_opx.cells[0].value, abs=1e-12)
    assert plan_com.cells[0].rand == plan_opx.cells[0].rand
    assert plan_com.cells[0].cell == plan_opx.cells[0].cell


def test_com_adapter_on_empty_sheet_is_safe():
    """空表（没有行）⇒ 计划为空、不崩。"""
    from monitor_tool.core.sampling_plan import plan_from_com
    fake = _FakeSheet(formulas={}, values={}, nrows=0, ncols=0)
    plan = plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")
    assert plan.cells == []


# --------------------------------------------------------------------------- #
# 性能守卫（2026-10-21 真机实测：逐格读基线 ⇒ +89s ⇒ 必须整列读）
# --------------------------------------------------------------------------- #

def test_baseline_columns_are_read_in_bulk_not_cell_by_cell():
    """被引用的**基线列**必须**整列读**（COM 往返次数与格数无关）。

    ⚠ 真机实测（标准模板 7 张表 / 1228 个抽样格）：初版对基线列走**逐格**
      ``ws.Cells(r, c).Value2`` ⇒ 约 3000+ 次跨进程往返 ⇒ **87ms/格**
      ⇒ A 层整段 **+89 秒**（run_core 合计 21.0s → 110.1s）。
      ⇒ 这条守卫把"整列读"钉死 ⇒ 改回逐格必须显式改本用例并写明理由。
    """
    from monitor_tool.core.sampling_plan import plan_from_com

    formula = _flat_formula("A2")
    nrows = 60
    formulas = {(r, 3): formula.replace("A2", "A%d" % r) for r in range(2, nrows + 1)}
    values = {(r, 1): float(r) for r in range(2, nrows + 1)}
    fake = _FakeSheet(formulas=formulas, values=values, nrows=nrows, ncols=3)

    plan = plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")

    assert len(plan.cells) == nrows - 1
    # 逐格读 **一次都不该有**（基线列走整列快照）
    assert fake.cell_reads == 0, (
        "基线列被逐格读了 %d 次 ⇒ 必须整列读（否则 1228 格要 3000+ 次往返）"
        % fake.cell_reads)
    # 整块读次数 = 被读的列数（本列的公式 + 本列的值 + 基线列的值）
    assert fake.range_reads <= 4, "整块读次数 %d 偏多" % fake.range_reads


def test_bulk_read_failure_falls_back_to_cell_reads():
    """整列读失败 ⇒ **退回逐格读**（不得静默把基线当 0 ⇒ 抽样值会算错）。"""
    from monitor_tool.core.sampling_plan import plan_from_com

    formula = _flat_formula("A2")
    fake = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=3, ncols=3)
    orig_range = fake.Range

    def _boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("boom")

    fake.Range = _boom  # type: ignore[method-assign]
    plan = plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")
    assert plan.cells == []          # 公式列也读不到 ⇒ 计划为空（不是崩）
    fake.Range = orig_range  # type: ignore[method-assign]

    # 只让"基线列"的整列读失败：公式列读得到、值列读得到、基线列读不到
    calls = {"n": 0}

    def _range(a: Any, b: Any = None) -> Any:
        calls["n"] += 1
        if calls["n"] > 2:           # 第 1 次=公式列，第 2 次=值列，第 3 次=基线列
            raise RuntimeError("boom")
        return orig_range(a, b)

    fake2 = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=3, ncols=3)
    fake2.Range = _range  # type: ignore[method-assign]
    plan2 = plan_from_com(fake2, "T", source_column=3, target_column=2, seed="seed-A")
    assert len(plan2.cells) == 1
    assert fake2.cell_reads >= 1, "基线列整列读失败 ⇒ 应退回逐格读"


#: 用户模板「地表垂直位移!F2」的**逐字**公式（含 _xlfn.LET 前缀与 _mm 单位后缀）
REAL_LET = (
    "=_xlfn.LET(_xlpm.NoiseMin_mm,-1.6,_xlpm.NoiseMax_mm,0.5,"
    "_xlpm.MaxDeviation_mm,19.6,_xlpm.CorrectionStep_mm,0.5,_xlpm.Unit_mm,1000,"
    "_xlpm.lz,L2,_xlpm.mf,OFFSET(F2,0,5),"
    "_xlpm.noise_m,(RAND()*(_xlpm.NoiseMax_mm-_xlpm.NoiseMin_mm)+_xlpm.NoiseMin_mm)/_xlpm.Unit_mm,"
    "_xlpm.dev_mm,(_xlpm.lz+_xlpm.noise_m-_xlpm.mf)*_xlpm.Unit_mm,"
    "_xlpm.excess_mm,MAX(0,ABS(_xlpm.dev_mm)-_xlpm.MaxDeviation_mm),"
    "_xlpm.correction_mm,SIGN(_xlpm.dev_mm)*CEILING(_xlpm.excess_mm,_xlpm.CorrectionStep_mm),"
    "ROUND(_xlpm.lz+_xlpm.noise_m-_xlpm.correction_mm/_xlpm.Unit_mm,4))")
# ============================================================================
# §295 逐测点参数：**穿透接线**的判据（走生产同一条 plan_from_opx 路径）
# ============================================================================


def _point_wb(tmp_path, rows):
    """造一个「源列在 F、初始在 K、上期在 L」的小簿（与真实模板同版式）。"""
    import openpyxl
    wbf = openpyxl.Workbook()
    wsf = wbf.active
    wsf.title = "T"
    wbv = openpyxl.Workbook()
    wsv = wbv.active
    wsv.title = "T"
    for r, (init, last) in enumerate(rows, start=2):
        wsf.cell(row=r, column=6, value=REAL_LET)
        wsf.cell(row=r, column=11, value=init)
        wsf.cell(row=r, column=12, value=last)
        wsv.cell(row=r, column=11, value=init)
        wsv.cell(row=r, column=12, value=last)
    return wbf, wbv


def test_plan_from_opx_honours_per_point_overrides(tmp_path):
    """同一份工作簿：配了逐点噪声区间的那一行，生成值必须与表级不同；未配的必须不变。"""
    from monitor_tool.core import point_effect as PE

    rows = [(6.6000, 6.6190)] * 2          # 两行同样的初始/上期
    wbf, wbv = _point_wb(tmp_path, rows)
    base = plan_from_opx(wbf, wbv, "T", source_column=6, target_column=2,
                         seed="seed-A", base_column=0)
    assert len(base.cells) == 2, base.summary()

    ov = PE.PointOverrides(by_row={
        ("T", 2): PE.PointSpec(noise_min=-1.0, noise_max=1.0)})   # 只配第 2 行
    got = plan_from_opx(wbf, wbv, "T", source_column=6, target_column=2,
                        seed="seed-A", base_column=0, overrides=ov)
    assert len(got.cells) == 2, got.summary()
    assert abs(got.cells[0].value - base.cells[0].value) > 1e-9, "配了的那一行必须变"
    assert abs(got.cells[1].value - base.cells[1].value) < 1e-12, "没配的那一行必须逐字不变"


def test_plan_from_opx_with_empty_overrides_is_byte_identical(tmp_path):
    """空覆盖（无 CSV 的默认情形）⇒ 计划必须与本轮前**完全一致**（回退能力）。"""
    from monitor_tool.core import point_effect as PE

    wbf, wbv = _point_wb(tmp_path, [(6.6000, 6.6190)])
    a = plan_from_opx(wbf, wbv, "T", source_column=6, target_column=2, seed="s")
    b = plan_from_opx(wbf, wbv, "T", source_column=6, target_column=2, seed="s",
                      overrides=PE.PointOverrides())
    assert [(c.row, c.value) for c in a.cells] == [(c.row, c.value) for c in b.cells]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------- 限差夹取（§294）
# 并入本文件而非新立套件：夹取发生在 A 层链路内，与计划层同族；
# 新立套件会让全仓 20+ 处「131 套件」的契约数漂移，收益不成比例。

def test_excel_ceiling_matches_excel_semantics():
    """CEILING 向远离零、按 significance 的整数倍取整。"""
    assert excel_ceiling(0.19, 0.5) == 0.5
    assert excel_ceiling(0.51, 0.5) == 1.0
    assert excel_ceiling(-0.19, 0.5) == -0.5
    assert excel_ceiling(0, 0.5) == 0
    assert excel_ceiling(1.0000001, 0.5) == 1.5     # 不容差放水


def test_correction_is_zero_below_limit():
    spec = LimitSpec(limit=19.6, step=0.5)
    assert correction_of(19.6, spec) == 0.0          # 正好压线不修
    assert correction_of(-19.6, spec) == 0.0
    assert correction_of(0.0, spec) == 0.0


def test_correction_sign_and_rounding():
    """超线后：同号、且**向上取整到步长**（不是压回正好贴线）。"""
    spec = LimitSpec(limit=19.6, step=0.5)
    assert correction_of(19.79, spec) == 0.5         # excess 0.19 ⇒ 一个步长
    assert correction_of(-19.79, spec) == -0.5
    assert correction_of(20.7, spec) == 1.5          # excess 1.1 ⇒ 三个步长


def test_clamp_linear_untouched_when_within_limit():
    """未超线：**逐位不变**（不是近似相等）。"""
    spec = LimitSpec(limit=35.0, step=0.5)
    raw, corr = clamp_linear(12.3456789, 0.0, spec, unit=1.0)
    assert raw == 12.3456789
    assert corr == 0.0


def test_clamp_linear_pulls_back_inside():
    """超线：夹完必须落在限内（含"多拉不到一个步长"的余量）。"""
    spec = LimitSpec(limit=35.0, step=0.5)
    # dev=35.6 ⇒ excess=0.6 ⇒ 超过一个步长(0.5) ⇒ 向上取整到 1.0
    raw, corr = clamp_linear(35.6, 0.0, spec, unit=1.0)
    assert corr == 1.0
    assert abs(raw) <= 35.0 + 1e-9
    # 越线仅 0.19（< 一个步长）⇒ 只修 0.5
    raw2, corr2 = clamp_linear(0.0 - 35.19, 0.0, spec, unit=1.0)
    assert corr2 == -0.5
    assert abs(raw2) <= 35.0 + 1e-9


def test_clamp_linear_reproduces_template_case():
    """复现模板实测：累计 19.79mm、限差 19.6、步长 0.5 ⇒ 修 0.5 ⇒ 19.29mm。"""
    spec = LimitSpec(limit=19.6, step=0.5)
    raw_m, corr = clamp_linear(6.61979, 6.6000, spec, unit=1000.0)
    assert corr == 0.5
    assert math.isclose((raw_m - 6.6000) * 1000, 19.29, abs_tol=1e-6)


def test_clamp_freq_roundtrip():
    """频率族：夹取后按模板的 k 反算，物理量确实落回限内。"""
    f0, k = 1500.0, 1.17e-5
    spec = LimitSpec(limit=0.05, step=0.005, kind="freq")
    # 构造：f 使物理量 = k*(f²-f0²) = 0.062（超 0.05）
    target = 0.062
    f_in = math.sqrt(f0 * f0 + target / k)
    f_out, corr = clamp_freq(f_in, f0, k, spec)
    phys_out = k * (f_out * f_out - f0 * f0)
    assert corr > 0
    assert abs(phys_out) <= 0.05 + 1e-9, phys_out


def test_clamp_freq_no_change_within_limit():
    f0, k = 1500.0, 1.17e-5
    spec = LimitSpec(limit=0.5, step=0.01, kind="freq")
    f_in = math.sqrt(f0 * f0 + 0.1 / k)
    f_out, corr = clamp_freq(f_in, f0, k, spec)
    assert f_out == f_in and corr == 0.0


def test_parse_plan_basic_and_blank():
    plan = parse_plan("墙身测斜 = 35, 0.5\n水压力 =\n# 注释行\n支撑轴力 = 8416，50\n")
    assert plan["墙身测斜"] == LimitSpec(limit=35.0, step=0.5)
    assert plan["支撑轴力"] == LimitSpec(limit=8416.0, step=50.0)   # 全角逗号也认
    assert "水压力" not in plan                                      # 留空 = 不夹


def test_parse_plan_rejects_bad_lines():
    """配错必须**抛**（静默跳过比不夹更危险）。"""
    with pytest.raises(ValueError):
        parse_plan("墙身测斜 35 0.5")          # 缺 =
    with pytest.raises(ValueError):
        parse_plan("墙身测斜 = 35")            # 缺步长
    with pytest.raises(ValueError):
        parse_plan("墙身测斜 = abc, 0.5")      # 非数值


def test_spec_rejects_nonpositive():
    with pytest.raises(ValueError):
        LimitSpec(limit=0, step=0.5)
    with pytest.raises(ValueError):
        LimitSpec(limit=35, step=0)


# ------------------------------------------------ 限差：运行前校验 + 夹取留痕（§294 二轮）
class _LmtFakeRange:
    """COM ``Range`` 替身：只暴露 ``Value2``（``_column_numbers`` 只读这一个属性）。"""

    def __init__(self, block: tuple) -> None:
        self.Value2 = block


class _LmtFakeWS:
    """COM 工作表替身：``Cells`` 返回坐标元组，``Range`` 按行取初始值列。"""

    def __init__(self, values: dict[int, float | None]) -> None:
        self._values = values

    def Cells(self, row: int, col: int) -> tuple[int, int]:  # noqa: N802 - 模拟 COM 命名
        return (row, col)

    def Range(self, start: tuple[int, int], end: tuple[int, int]) -> _LmtFakeRange:  # noqa: N802
        nrow = end[0]
        return _LmtFakeRange(tuple((self._values.get(r),) for r in range(1, nrow + 1)))


class _LmtFakeCell:
    def __init__(self, row: int, value: float) -> None:
        self.row, self.value, self.sheet = row, value, "墙身测斜"


class _LmtFakePlan:
    def __init__(self, cells: list[_LmtFakeCell]) -> None:
        self.sheet, self.cells = "墙身测斜", cells


def test_preflight_accepts_valid_and_empty():
    got = preflight({"LIMIT_PLAN": "墙身测斜 = 35, 0.5"})
    assert set(got) == {"墙身测斜"}
    assert got["墙身测斜"].limit == 35.0 and got["墙身测斜"].step == 0.5
    assert preflight({}) == {}                 # 未配置 ⇒ 不夹取（不是错误）
    assert preflight(None) == {}


def test_preflight_rejects_syntax_error_before_wps():
    """配错必须**在开 WPS 前**抛 —— 否则会被 A 层兜底 except 吞掉、退化成「复制上一期」。"""
    for bad in ("墙身测斜 35", "墙身测斜 = abc, 0.5", "墙身测斜 = 35"):
        with pytest.raises(LimitPlanError) as ei:
            preflight({"LIMIT_PLAN": bad})
        assert "启动 WPS 前中止" in str(ei.value)
        assert "LIMIT_PLAN" in str(ei.value)


def test_preflight_rejects_physical_unit_filled_into_freq_sheet():
    """把报告里的 ±8416 kN 直接填给频率表 ⇒ 必须拦（否则配了却一格都不夹 = 静默失效）。"""
    with pytest.raises(LimitPlanError) as ei:
        preflight({"LIMIT_PLAN": "支撑轴力 = 8416, 50"})
    msg = str(ei.value)
    assert "支撑轴力" in msg and "Hz" in msg
    # 反向：同表填合理 Hz ⇒ 放行（防止判据恒真）
    assert preflight({"LIMIT_PLAN": "支撑轴力 = 30, 5"})["支撑轴力"].limit == 30.0
    # 测斜是 mm，35 属正常量级 ⇒ 不得被 Hz 护栏误伤
    assert preflight({"LIMIT_PLAN": "墙身测斜 = 35, 0.5"})["墙身测斜"].limit == 35.0


def test_apply_to_plan_clamps_and_logs_even_when_nothing_clamped():
    """两件事一起判：① 越限值真被拉回；② **没越限也留痕**（否则用户无法判断配置是否生效）。"""
    ws = _LmtFakeWS({2: 0.0, 3: 0.0})
    plan = _LmtFakePlan([_LmtFakeCell(2, 0.7559), _LmtFakeCell(3, 0.2)])
    lines: list[str] = []
    fixed, skipped = apply_to_plan(plan, ws, LimitSpec(limit=0.5, step=0.5), log=lines.append)

    assert (fixed, skipped) == (1, 0)
    assert abs(plan.cells[0].value - 0.2559) < 1e-9      # 0.7559 − CEILING(0.2559,0.5)=0.5
    assert plan.cells[1].value == 0.2                    # 未越限 ⇒ 原样
    assert len(lines) == 1
    assert "夹取 1 格" in lines[0] and "mm" in lines[0]

    # 反向：同一份计划配一个宽松限差 ⇒ 一格都不夹，但**仍留痕 fixed=0**
    plan2 = _LmtFakePlan([_LmtFakeCell(2, 0.7559)])
    lines2: list[str] = []
    fixed2, _ = apply_to_plan(plan2, ws, LimitSpec(limit=50, step=0.5), log=lines2.append)
    assert fixed2 == 0 and plan2.cells[0].value == 0.7559
    assert len(lines2) == 1 and "夹取 0 格" in lines2[0]


def test_apply_to_plan_never_leaves_a_cell_over_limit():
    """不变式：修正量 ≥ 超出量 ⇒ 夹取后**没有一格**仍超限（残留 = 实现坏了）。"""
    ws = _LmtFakeWS({r: 0.0 for r in range(2, 22)})
    values = [0.0, 1.9, -2.7, 0.51, -0.49, 12.3, -33.0, 0.5000001, 5.0, -5.0,
              0.0, 0.75, -0.75, 2.0, -2.0, 0.6, -0.6, 9.99, -9.99, 0.5]
    plan = _LmtFakePlan([_LmtFakeCell(r, v) for r, v in zip(range(2, 22), values)])
    lines: list[str] = []
    fixed, _ = apply_to_plan(plan, ws, LimitSpec(limit=0.5, step=0.5), log=lines.append)

    over = [c.value for c in plan.cells if abs(c.value) > 0.5 + 1e-9]
    assert over == [], "夹后仍有超限格：%r" % (over,)
    assert fixed > 0, "这批样本必须触发夹取，否则判据恒真"
    assert "超限残留" not in lines[0]


def test_apply_to_plan_counts_rows_without_initial_value_as_skipped():
    """没有初始值 ⇒ 无法算累计 ⇒ 跳过并计数（**不拿首行顶替**）。"""
    ws = _LmtFakeWS({2: 0.0})                   # 只有第 2 行有初始值
    plan = _LmtFakePlan([_LmtFakeCell(2, 0.7559), _LmtFakeCell(3, 0.7559)])
    fixed, skipped = apply_to_plan(plan, ws, LimitSpec(limit=0.5, step=0.5))
    assert (fixed, skipped) == (1, 1)
    assert plan.cells[1].value == 0.7559     # 被跳过的那格**没有**被改


# --------------------------------------------------------------------------- #
# §397：计划层的决策边界（算子级变异首跑 30/50，20 个存活体逐条分诊后补的判据）
# --------------------------------------------------------------------------- #
def test_bool_evaluated_result_is_refused(monkeypatch):
    """求值结果若是**布尔**必须被拒 —— ``bool`` 是 ``int`` 的子类，`isinstance` 拦不住。

    缺陷背景（§397 存活体 bool-006）：判据
    ``if not isinstance(res.value, (int, float)) or isinstance(res.value, bool):``
    的 ``or`` 写成 ``and`` ⇒ 布尔被当成数值写进新列（``True`` ⇒ 1.0），
    数据里凭空多出一个"1"，而且形态计数照样 +1（看不出异常）。

    ⚠ 构造方式：真公式写不出"合法形态但求值为布尔"（``=1=2`` 会先被形态识别挡掉），
    故这里**只替换求值器**、保留形态识别与写入逻辑 ⇒ 观测点正是那条守卫本身。
    """
    from monitor_tool.core import sampling_plan as sp

    _real_eval = sp.evaluate

    def _bool_eval(raw, ctx):
        import dataclasses
        return dataclasses.replace(_real_eval(raw, ctx), value=True)

    formula = _flat_formula("A2")
    monkeypatch.setattr(sp, "evaluate", _bool_eval)
    plan = sp.plan_sampling_column(lambda r: formula if r == 2 else None,
                                   lambda _r, _c: 10.0,
                                   "T", source_column=3, target_column=2, seed="s")
    assert plan.cells == [], "布尔结果不得进计划（会被写成 0/1 的假观测值）"
    assert any("不是数值" in s[2] for s in plan.skipped), (
        "必须留痕说明「求值结果不是数值」；实际=%r" % (plan.skipped,))

    # 对照：求值器换回真实现后，同一公式必须照常进计划（防"一律跳过"的恒真）
    monkeypatch.setattr(sp, "evaluate", _real_eval)
    plan2 = sp.plan_sampling_column(lambda r: formula if r == 2 else None,
                                    lambda _r, _c: 10.0,
                                    "T", source_column=3, target_column=2, seed="s")
    assert len(plan2.cells) == 1, "数值结果必须照常写（否则上一条断言恒真）"


def test_summary_names_none_shape_when_empty():
    """摘要里"形态"一项在**没有格子**时必须显示「无」，不能留空。

    缺陷背景（§397 存活体 bool-001）：``"、".join(...) or "无"`` 的 ``or`` 写成 ``and``
    ⇒ 有形态时变成空串（摘要读起来像"漏了字段"），无形态时也一样，两种情形无法区分。
    """
    from monitor_tool.core.sampling_plan import SamplingPlan

    empty = SamplingPlan(sheet="T", source_column=3, target_column=2, seed="s")
    assert "形态 无" in empty.summary(), "空计划摘要必须写明「形态 无」；实际=%r" % (empty.summary(),)

    full = SamplingPlan(sheet="T", source_column=3, target_column=2, seed="s")
    full.shapes["flat"] = 2
    assert "形态 flat×2" in full.summary(), (
        "有形态时必须逐字列出（写成 `and` 会在这里变成空串）；实际=%r" % (full.summary(),))


def test_effective_data_rows_skips_blank_and_direction_rows():
    """有效数据行：空串 / None / 方向标签都不算，**数值 0 必须算**。

    缺陷背景（§397 存活体 cmp-011 / cmp-012 / bool-008 / cmp-013 / bool-010）：
      · ``v is None or v == ""`` 里 ``is``→``is not`` 或 ``==``→``!=`` ⇒ **所有数值格都被当空**
        ⇒ 过滤集合为空 ⇒ 调用方退化成"不过滤"，幻影行又回来了（或反过来把真数据行全过滤掉）；
      · ``and``→``or`` ⇒ 空串格被当成数据行；
      · ``"方向" in v``→``not in`` ⇒ 方向标签行被当数据行（双块表会把过滤集合缩成一行）；
      · ``return rows or None``→``and None`` ⇒ 非空集合被吞成 None（等于永远不过滤）。
    """
    from monitor_tool.core.sampling_plan import _effective_data_rows

    fake = _FakeSheet(
        formulas={},
        values={(2, 1): 5.0, (3, 1): "", (4, 1): "东西方向", (5, 1): None, (6, 1): 0.0},
        nrows=6, ncols=3)
    rows = _effective_data_rows(fake, 6, 2, {})
    assert rows == {2, 6}, (
        "空格/None/方向标签排除，数值 0 必须算作数据行（0 是合法观测值）；实际=%r" % (rows,))


def test_effective_data_rows_reads_expected_columns():
    """判断"哪一行有数据"只许读点号列 1/2 与新列左邻 —— **target_column=1 时不许往下读到 0 列**。

    缺陷背景（§397 存活体 cmp-009）：``if target_column > 1:`` 写成 ``>=`` ⇒
    ``target_column=1`` 时把 ``col 0`` 也读一遍（COM 里列号 0 是非法请求，
    真机上会抛错 ⇒ 整列快照失败 ⇒ fail-open 退化成不过滤）。
    """
    from monitor_tool.core.sampling_plan import _effective_data_rows

    fake = _FakeSheet(formulas={}, values={(2, 1): 1.0}, nrows=3, ncols=5)
    _effective_data_rows(fake, 3, 1, {})
    assert fake.range_reads == 2, (
        "target_column=1 时只读 col1/col2 两列；实际整列读 %d 次" % (fake.range_reads,))

    fake2 = _FakeSheet(formulas={}, values={(2, 1): 1.0}, nrows=3, ncols=5)
    _effective_data_rows(fake2, 3, 5, {})
    assert fake2.range_reads == 3, (
        "target_column=5 时必须连左邻 col4 一起读（覆盖纵向合并的点号列）；实际 %d 次"
        % (fake2.range_reads,))


def test_plan_from_com_single_column_used_range_is_not_bailed():
    """``UsedRange`` 的 ``Column/Count`` 都是 0（整表从未用过）⇒ 按 **1 列**算，不许直接放弃。

    缺陷背景（§397 存活体 cmp-015 / bool-011 / bool-012）：
    ``ncol = (used.Column or 1) + (used.Columns.Count or 1) - 1`` 里
    把 ``or`` 写成 ``and`` ⇒ 两个 0 相加减 1 得 **-1** ⇒ 撞上 ``if ncol < 1:`` 直接返回空计划；
    把守卫写成 ``<=`` ⇒ ``ncol==1`` 也被判非法。两种都让**整列抽样静默失效**（计划 0 格）。
    """
    from monitor_tool.core.sampling_plan import plan_from_com

    formula = _flat_formula("A2")
    fake = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=3, ncols=0)
    fake.UsedRange.Column = 0          # COM 怪癖：整表没用过时 Column 与 Count 都是 0
    plan = plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")
    assert len(plan.cells) == 1, (
        "单列 UsedRange 应算 1 列并照常产计划；实际 %d 格。摘要=%s"
        % (len(plan.cells), plan.summary()))
    rand = deterministic_uniform("seed-A", "T", "B2")
    want_value, _corr = _hand_value(10.0, rand)
    assert plan.cells[0].value == pytest.approx(want_value, abs=1e-9), (
        "值必须由**源列缓存值**算出（源列快照被丢成空 ⇒ 这里会算成 0 基线）")


def test_plan_from_com_first_row_boundary_is_not_bailed():
    """``UsedRange.Row/Rows.Count`` 都是 0 ⇒ 按 **1 行**算：第 1 行有公式时必须产 1 格。

    缺陷背景（§397 存活体 cmp-016 / bool-013）：与上一格同源，只是落在行那一侧。
    """
    from monitor_tool.core.sampling_plan import plan_from_com

    formula = _flat_formula("A2")
    fake = _FakeSheet(formulas={(1, 3): formula}, values={(1, 1): 10.0}, nrows=0, ncols=3)
    fake.UsedRange.Row = 0
    plan = plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")
    assert len(plan.cells) == 1, (
        "nrow 恰为 1 时必须继续（不许因 `<=` 直接放弃）；实际 %d 格。摘要=%s"
        % (len(plan.cells), plan.summary()))


def test_com_col_empty_block_returns_empty_dict():
    """整列快照拿到**空块**（``[]``）⇒ 返回空字典，不许下标越界崩掉。

    缺陷背景（§397 存活体 bool-020）：``if block and isinstance(block[0], ...)`` 的 ``and``
    写成 ``or`` ⇒ 空块会去取 ``block[0]`` ⇒ IndexError 从 `_com_col` 抛出；
    而它是"读不到就返回 None 让调用方降级"的**唯一**读口，崩掉等于整段抽样失败。
    """
    from monitor_tool.core.sampling_plan import _com_col

    class _EmptyRange:
        Value2 = []
        Formula = []

    class _Ws:
        def Cells(self, r, c):  # noqa: N802 - 对齐 COM
            return (r, c)

        def Range(self, a, b):  # noqa: N802 - 对齐 COM
            return _EmptyRange()

    assert _com_col(_Ws(), 1, 3, "Value2") == {}
    assert _com_col(_Ws(), 1, 3, "Formula") == {}


def test_base_column_none_normalized_to_zero_in_every_adapter(tmp_path, monkeypatch):
    """``base_column=None`` 在**四个入口**都要归成 0，不许 ``int(None)`` 抛 TypeError。

    缺陷背景（§397 存活体 bool-007 / bool-016 / bool-021 / bool-022）：
    ``base_column=int(base_column or 0)`` 的 ``or`` 写成 ``and`` ⇒ ``None`` 会变成 ``None``
    ⇒ 紧接着 ``int(None)`` 抛 TypeError。四处分别是：opx 适配器、com 适配器、
    ``plan_from_file`` 的"打开失败"分支、``plan_from_file`` 的"openpyxl 不可用"分支。
    """
    from monitor_tool.core import sampling_plan as sp

    formula = _flat_formula("A2")
    wbf, wbv = _synthetic_workbook(tmp_path, [formula], [10.0])
    p1 = sp.plan_from_opx(wbf, wbv, "T", source_column=3, target_column=2,
                          seed="seed-A", base_column=None)
    assert p1.base_column == 0, "opx 适配器：base_column=None 应归 0"

    fake = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=3, ncols=3)
    p2 = sp.plan_from_com(fake, "T", source_column=3, target_column=2,
                          seed="seed-A", base_column=None)
    assert p2.base_column == 0, "com 适配器：base_column=None 应归 0"

    p3 = sp.plan_from_file(str(tmp_path / "不存在.xlsm"), "T", source_column=3,
                           target_column=2, seed="seed-A", base_column=None)
    assert p3.base_column == 0, "plan_from_file 打开失败分支：base_column=None 应归 0"

    monkeypatch.setitem(sys.modules, "openpyxl", None)   # 让 import openpyxl 走 ImportError
    p4 = sp.plan_from_file(str(tmp_path / "随便.xlsm"), "T", source_column=3,
                           target_column=2, seed="seed-A", base_column=None)
    assert p4.base_column == 0, "plan_from_file 的 openpyxl 不可用分支：base_column=None 应归 0"
    assert any("openpyxl 不可用" in s[2] for s in p4.skipped), (
        "该分支必须留痕说明 openpyxl 不可用；实际=%r" % (p4.skipped,))


def test_plan_from_com_bails_when_used_range_is_degenerate():
    """``UsedRange`` 算出来 ncol<1（真退化）⇒ **必须放弃**；且该分支 base_column 也要归 0。

    缺陷背景（§397 存活体 bool-015 / bool-016）：
      · ``if ncol < 1 or nrow < 1:`` 的 ``or`` 写成 ``and`` ⇒ 只有「列退化」而「行正常」时
        不再短路 ⇒ 拿 ncol=-1 继续跑（列号越界，真机上是 COM 报错，假对象上是空计划，
        行为与"算得出来"不可区分，排查时极难定位）；
      · 该分支里的 ``base_column=int(base_column or 0)`` 写成 ``and`` ⇒ ``None`` 直接 TypeError
        —— 而这条分支恰恰是"出问题时"走的那条，等于**出错时再崩一次**。
    """
    from monitor_tool.core.sampling_plan import plan_from_com

    formula = _flat_formula("A2")
    # ⚠ 坐标必须是**负值**才让 ncol/nrow 落到 <1：`(used.Column or 1)` 已把 0 兜成 1，
    #   所以"0 值"永远算不出退化（这本身是好事）。负值来自 WPS 的异常返回值，
    #   守卫存在的理由就是别拿它去算 -1 列。
    fake = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=3, ncols=0)
    fake.UsedRange.Column = -5         # ncol = -5 + 1 - 1 = -5 ⇒ 退化
    plan = plan_from_com(fake, "T", source_column=3, target_column=2, seed="seed-A")
    assert plan.cells == [], (
        "ncol 退化时必须直接返回空计划（否则拿负列号继续跑）；实际 %d 格" % (len(plan.cells),))

    fake_row = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=0, ncols=3)
    fake_row.UsedRange.Row = -5        # nrow = -5 + 1 - 1 = -5 ⇒ 退化（另一侧短路）
    plan_row = plan_from_com(fake_row, "T", source_column=3, target_column=2, seed="seed-A")
    assert plan_row.cells == [], "nrow 退化时同样必须直接返回空计划"

    fake2 = _FakeSheet(formulas={(2, 3): formula}, values={(2, 1): 10.0}, nrows=3, ncols=0)
    fake2.UsedRange.Column = -5
    plan2 = plan_from_com(fake2, "T", source_column=3, target_column=2,
                          seed="seed-A", base_column=None)
    assert plan2.base_column == 0, "退化分支里 base_column=None 也必须归 0（不许 int(None) 崩）"


# ============================================================================
# §435 算子级变异扩面：限差补偿的零/边界与逐点覆盖
# ============================================================================

def test_clamp_freq_zero_f0_is_not_clamped():
    """f0=0 是无效频率基准 ⇒ 必须原样返回；不能把 0 当成"合法频率"继续反算。"""
    spec = LimitSpec(limit=0.5, step=0.5, kind="freq")
    assert clamp_freq(10.0, 0.0, 1.0, spec) == (10.0, 0.0)


def test_clamp_freq_inner_zero_does_not_clamp():
    """反算内层恰为 0 ⇒ 原式不夹；写成 `< 0` 会走 sqrt(0) 并把值改写。"""
    spec = LimitSpec(limit=1.0, step=25.0, kind="freq")
    # phys = 5² - 3² = 16；excess = 15 ⇒ corr = 25 ⇒ target = -9 ⇒ inner = 9 - 9 = 0
    assert clamp_freq(5.0, 3.0, 1.0, spec) == (5.0, 0.0)


def test_apply_to_plan_uses_per_point_override_and_table_step():
    """逐点报警线必须真的覆盖表级；逐点步长为空时回落到表级步长。"""
    class _Ov:
        by_row = {("墙身测斜", 2): object()}

        def limit_spec(self, _sheet, _row):
            return (0.5, None)

    ws = _LmtFakeWS({2: 0.0})
    plan = _LmtFakePlan([_LmtFakeCell(2, 0.7559)])
    lines: list[str] = []
    fixed, _ = apply_to_plan(plan, ws, LimitSpec(limit=50.0, step=0.5),
                             log=lines.append, overrides=_Ov())
    assert fixed == 1
    assert abs(plan.cells[0].value - 0.2559) < 1e-9
    assert "逐点覆盖" in lines[0]


def test_preflight_accepts_freq_limit_at_exact_upper_bound():
    """频率表限差恰为 1000 Hz ⇒ 合法（`>` 的等号侧不属于"明显单位混用"）。"""
    got = preflight({"LIMIT_PLAN": "支撑轴力 = 1000, 5"})
    assert got["支撑轴力"].limit == 1000.0


def test_apply_from_config_without_sheet_entry_is_noop():
    """该表未列入 LIMIT_PLAN ⇒ 原样返回 0,0；不能拿 None 当 spec 继续夹。"""
    ws = _LmtFakeWS({2: 0.0})
    plan = _LmtFakePlan([_LmtFakeCell(2, 0.7559)])
    fixed, skipped = apply_from_config(plan, ws, {"LIMIT_PLAN": "水压力 = 30, 5"})
    assert (fixed, skipped) == (0, 0)
    assert plan.cells[0].value == 0.7559


def test_apply_from_config_with_matching_sheet_clamps():
    """配置里点名该表 ⇒ 必须真的按该表 spec 夹取（不能把表名吞成空串）。"""
    ws = _LmtFakeWS({2: 0.0})
    plan = _LmtFakePlan([_LmtFakeCell(2, 0.7559)])
    fixed, skipped = apply_from_config(plan, ws, {"LIMIT_PLAN": "墙身测斜 = 0.5, 0.5"})
    assert (fixed, skipped) == (1, 0)
    assert abs(plan.cells[0].value - 0.2559) < 1e-9
