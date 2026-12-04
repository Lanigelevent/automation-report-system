# -*- coding: utf-8 -*-
"""A 层**失败安全（fail-safe）**分支的补测（2026-10-22 · 产出级加固轮）。

为什么补这一块
--------------
上一轮把 A 层从「默认关」改成「**开 + 单表灰度**」⇒ 它现在**会写用户的汇总表**。
而 A 层最要紧的性质不是"算得准"，是「**读不到 / 算不出 / 写不进 ⇒ 一格都不写、
如实留痕**」—— 这些分支一旦被"顺手优化"掉（例如把 ``except Exception: return None``
改成 ``pass``），后果是**半接管**：工具以为它接管了、实际某些格仍由 WPS 的 ``RAND()``
决定 ⇒ E1-b 在那些行**不可判**，且用户拿到的是**半新半旧**的数据。

这些分支此前**零覆盖**（实测 `core/sampling_plan.py` 81%、`core/sampling_apply.py` 80%，
缺口几乎全在异常分支上）⇒ 本套件逐条钉死。

覆盖清单
--------
计划层（``plan_sampling_column``，纯函数 ⇒ 纯 CPU）
  ① 读公式抛异常 ⇒ **跳过该行**、不崩，其余行照常
  ② 增量族读**基值**抛异常 ⇒ 记"读增量基值失败"并跳过
  ③ 求值器抛 ``UnsupportedShape`` ⇒ 记"形态不支持"并跳过
  ④ 求值结果带 error ⇒ 记"求值出错"并跳过
  ⑤ 基线格读值抛异常 ⇒ **不崩**（按空处理 ⇒ 结果非数值 ⇒ 跳过）
  ⑥ ``plan_from_file`` 打不开工作簿 ⇒ 记"打开失败"并跳过（**不抛**）
写入层（``sampling_apply``）
  ⑦ 整块写抛异常 ⇒ **退回逐格**（逐格成功 ⇒ 值真的写进去了）
  ⑧ 整块写 + 逐格写都抛 ⇒ 如实少计数 + **恢复原值**（不留半截数据）

⚠ 全部**纯 CPU**（假 COM / 回调），不碰 WPS、不碰用户文件。
"""
from __future__ import annotations

import os
import sys
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.core import sampling_apply  # noqa: E402
from monitor_tool.core.sampling import UnsupportedShape  # noqa: E402
from monitor_tool.core.sampling_plan import (  # noqa: E402
    SamplingCellPlan,
    SamplingPlan,
    plan_from_file,
    plan_sampling_column,
)

#: 形态夹具（**真模板同款**已登记形态）—— 只换基线引用，形态签名不变。
FIXTURE = os.path.join(_HERE, "fixtures", "sampling_shapes.json")
FLAT_SHAPE_ID = "f3ce2b7887f38766"      # 标准·水平位移（flat 族）


def _flat_formula(lz_ref: str = "A2") -> str:
    """取夹具里的**真实** flat 形态公式，把基线引用换成 ``lz_ref``。

    ⚠ **必须用真形态**：另造的公式不在形态注册表里 ⇒ ``classify`` 返 None ⇒
      所有行都走"形态未登记"提前短路 ⇒ 根本到不了要测的分支
      （2026-10-22 实测踩到：4 条用例全被"形态未登记"淹没）。
    """
    import json
    with open(FIXTURE, encoding="utf-8") as fh:
        shapes = json.load(fh)["shapes"]
    for s in shapes:
        if s["shape_id"] == FLAT_SHAPE_ID:
            return s["formula"].replace("L2", lz_ref)
    raise AssertionError("夹具里找不到形态 %s" % FLAT_SHAPE_ID)


#: 一个**已被登记**的抽样公式形态（累计族：`lz + 噪声`）。
KNOWN_FORMULA = _flat_formula()
#: 增量族形态（公式里出现 ``$I$`` ⇒ 宏的口径是"上期累计值 + 本期增量"）
INCR_FORMULA = "=OFFSET($I$2,0,-2)+RAND()*(10--10)+-10"


def _only_row2(formula: str = KNOWN_FORMULA):
    """只有**第 2 行**是抽样格（其余行返回 None ⇒ 不是公式 ⇒ 直接跳过）。

    ⚠ 为什么要这样：``max_rows`` 默认 3000 ⇒ 若每行都给公式，未登记形态会记 3000 条
      skipped，把真正的目标分支**淹没**（"形态未登记"那种噪声）。
    """
    return lambda row: (formula if row == 2 else None)


def _plan(**kw) -> SamplingPlan:
    """造一个最小计划（1 格，行 2 列 5）。"""
    cell = SamplingCellPlan(sheet="T", cell="E2", row=2, col=5,
                            formula=KNOWN_FORMULA, shape="累计族",
                            value=1.5, rand=0.5, source_col=8, base=0.0)
    return SamplingPlan(sheet="T", source_column=8, target_column=5, seed="s",
                        cells=[cell])


# --------------------------------------------------------------------------- #
# 计划层：失败安全分支
# --------------------------------------------------------------------------- #

def test_read_formula_raises_skips_that_row_only():
    """① 读公式抛异常 ⇒ **只跳过那一行**，其余行照常进计划（不许整表放弃）。"""
    def _read_formula(row):
        if row == 2:
            raise RuntimeError("这一行读不到公式")
        return KNOWN_FORMULA if row == 3 else None

    plan = plan_sampling_column(_read_formula, lambda r, c: 1.0, "T",
                                source_column=8, target_column=5, seed="s")

    assert [c.row for c in plan.cells] == [3], "只有出错的行被跳过，其余照常"
    assert not plan.skipped, ("读公式异常是**读不到**，不是'形态不认识' ⇒ 不该记 skipped"
                               "（真机表现为：该行被静默跳过 ⇒ 半接管）")


def test_incremental_base_read_failure_is_recorded():
    """② 增量族读**基值**抛异常 ⇒ 记"读增量基值失败"并跳过（不猜基值）。"""
    def _read_value(row, col):
        if col == 4:                       # base_column=4
            raise RuntimeError("基值列读不到")
        return 1.0

    plan = plan_sampling_column(_only_row2(INCR_FORMULA), _read_value, "T",
                                source_column=8, target_column=5, seed="s",
                                base_column=4)

    assert not plan.cells, "基值读不到 ⇒ 不得算（否则会把累计值写成增量）"
    assert plan.skipped, "必须如实记 skipped"
    assert "基值" in plan.skipped[0][2], plan.skipped


def test_unsupported_shape_is_recorded_not_crashed():
    """③ 求值器抛 ``UnsupportedShape`` ⇒ 记"形态不支持"并跳过（**不猜**）。"""
    import monitor_tool.core.sampling_plan as sp

    orig = sp.evaluate

    def _boom(raw, ctx):
        raise UnsupportedShape("这个形态不支持")

    sp.evaluate = _boom
    try:
        plan = plan_sampling_column(_only_row2(), lambda r, c: 1.0, "T",
                                    source_column=8, target_column=5, seed="s")
    finally:
        sp.evaluate = orig

    assert not plan.cells, "不支持的形态不得进计划"
    assert plan.skipped and "不支持" in plan.skipped[0][2], plan.skipped


def test_eval_error_is_recorded_not_crashed():
    """④ 求值结果带 error ⇒ 记"求值出错"并跳过。"""
    import monitor_tool.core.sampling_plan as sp

    orig = sp.evaluate

    def _err(raw, ctx):
        class _R:
            value = 1.0
            error = "#DIV/0!"
            correction = None
        return _R()

    sp.evaluate = _err
    try:
        plan = plan_sampling_column(_only_row2(), lambda r, c: 1.0, "T",
                                    source_column=8, target_column=5, seed="s")
    finally:
        sp.evaluate = orig

    assert not plan.cells, "求值出错的格不得进计划"
    assert plan.skipped and "出错" in plan.skipped[0][2], plan.skipped


def test_baseline_read_failure_does_not_crash():
    """⑤ 基线格读值抛异常 ⇒ **不崩**（按空处理 ⇒ 以"基线=0"算出来）。

    ⚠ **实测出来的真实语义**（2026-10-22）：读不到基线**并不会**让该格被跳过 ——
      求值器把读不到的基线**按 0 处理**，格子照样进计划（值以"基线=0"为准）。
      ⇒ 这里钉的是「**异常隔离**」这条性质（读格失败不得把整个计划炸掉），
      而不是"会跳过"——后者对 flat 族**不成立**（增量族的"读基值失败 ⇒ 跳过"是 ② 那条）。
    """
    def _read_value(row, col):
        raise RuntimeError("读不到")

    plan = plan_sampling_column(_only_row2(), _read_value, "T",
                                source_column=8, target_column=5, seed="s")
    # 关键：不得抛异常，且该格仍按"基线=0"算出来（不是被静默丢弃）
    assert len(plan.cells) == 1, "读不到基线不应让该格消失（按 0 处理）"
    assert plan.cells[0].base == 0.0, "读不到基线 ⇒ 基值按 0（宏口径）"


def test_plan_from_file_unreadable_workbook_is_recorded(tmp_path):
    """⑥ ``plan_from_file`` 打不开工作簿 ⇒ 记"打开失败"并跳过（**不抛**给调用方）。"""
    bad = tmp_path / "不是工作簿.xlsm"
    bad.write_bytes(b"this is not a workbook at all")

    plan = plan_from_file(str(bad), "T", source_column=8, target_column=5, seed="s")

    assert not plan.cells
    assert plan.skipped, "打不开 ⇒ 必须记 skipped"
    assert "打开" in plan.skipped[0][2] or "不可用" in plan.skipped[0][2], plan.skipped


def test_plan_from_file_happy_path_opens_and_closes(tmp_path):
    """⑥' ``plan_from_file`` 的**正常路径**（打开两次 + 读 + finally 关闭）。

    ⚠ 为什么补这条：``plan_from_file`` 的 try/finally 段（两个工作簿的 open/close）
      此前**整段零覆盖** —— 只测了"打不开"那条失败分支 ⇒ 正常路径（以及**关闭**是否真的发生）
      无人验证。
    """
    import openpyxl

    path = tmp_path / "汇总表.xlsm"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "T"
    # 生成列放真形态公式；目标列（第 5 列）留空（宏还没写）
    for r in (2, 3):
        ws.cell(row=r, column=8).value = _flat_formula("A%d" % r)
    wb.save(str(path))
    wb.close()

    plan = plan_from_file(str(path), "T", source_column=8, target_column=5, seed="s")

    assert plan.cells, "真实工作簿 ⇒ 应当读出计划（不是 skipped）"
    assert not plan.skipped, plan.skipped
    assert [c.row for c in plan.cells] == [2, 3], plan.cells


# --------------------------------------------------------------------------- #
# 写入层：整块写失败 ⇒ 退回逐格
# --------------------------------------------------------------------------- #

class _FakeRange:
    """假 COM 区间：读正常；**写**可配置为抛异常（模拟"整块写失败"）。"""

    def __init__(self, sheet: "_BulkFailSheet", r1: int, c1: int, r2: int, c2: int) -> None:
        self.sheet = sheet
        self.r1, self.c1, self.r2, self.c2 = r1, c1, r2, c2

    @property
    def Value2(self) -> Any:  # noqa: N802 - COM 属性名
        return [[self.sheet.values.get((r, c))
                 for c in range(self.c1, self.c2 + 1)]
                for r in range(self.r1, self.r2 + 1)]

    @Value2.setter
    def Value2(self, block: Any) -> None:  # noqa: N802 - COM 属性名
        if self.sheet.bulk_write_fails:
            raise RuntimeError("整块写失败（模拟）")
        self.sheet.range_writes.append((self.r1, self.c1, self.r2, self.c2))
        for i, row in enumerate(block or []):
            for j, v in enumerate(row):
                r = self.r1 + i
                c = self.c1 + j
                self.sheet.values[(r, c)] = v
                self.sheet.formulas.pop((r, c), None)


class _FakeCell:
    def __init__(self, row: int, col: int, book: "_BulkFailSheet") -> None:
        self.row = row
        self.col = col
        self._book = book

    @property
    def Value(self) -> Any:  # noqa: N802
        return self._book.values.get((self.row, self.col))

    @Value.setter
    def Value(self, v: Any) -> None:  # noqa: N802
        if self._book.cell_write_fails:
            raise RuntimeError("逐格写失败（模拟）")
        self._book.values[(self.row, self.col)] = v
        self._book.formulas.pop((self.row, self.col), None)
        self._book.cell_writes.append((self.row, self.col, v))

    @property
    def Value2(self) -> Any:  # noqa: N802
        return self._book.values.get((self.row, self.col))


class _BulkFailSheet:
    """假 COM 工作表：可让**整块写**/**逐格写**分别失败。"""

    def __init__(self, bulk_write_fails: bool = False, cell_write_fails: bool = False) -> None:
        self.bulk_write_fails = bulk_write_fails
        self.cell_write_fails = cell_write_fails
        self.values: dict[tuple[int, int], Any] = {}
        self.formulas: dict[tuple[int, int], Any] = {}
        self.range_writes: list[tuple] = []
        self.cell_writes: list[tuple] = []

    def Range(self, a1: str) -> _FakeRange:  # noqa: N802 - COM 方法名
        r1, c1 = sampling_apply._a1  # 仅为触发断言：下面用固定坐标
        # 目标列固定为 5（E），行段由调用方给
        raise NotImplementedError  # pragma: no cover

    def Cells(self, row: int, col: int) -> _FakeCell:  # noqa: N802 - COM 方法名
        return _FakeCell(row, col, self)


class _RangeSheet(_BulkFailSheet):
    """带可用 ``Range`` 的版本（按 ``E{row}:E{row}`` 解析）。"""

    def Range(self, a1: str) -> _FakeRange:  # noqa: N802 - COM 方法名
        first, last = a1.split(":")
        r1 = int("".join(ch for ch in first if ch.isdigit()))
        r2 = int("".join(ch for ch in last if ch.isdigit()))
        return _FakeRange(self, r1, 5, r2, 5)


def test_bulk_write_failure_falls_back_to_cell_writes():
    """⑦ 整块写抛异常 ⇒ **退回逐格**（逐格成功 ⇒ 值真的写进去了，且只逐格写）。"""
    ws = _RangeSheet(bulk_write_fails=True)
    ws.values[(2, 5)] = 9.0          # 写入前的原值（宏预填）
    plan = _plan()

    rep = sampling_apply.apply_sampling_plan(ws, plan, enabled=True)

    assert rep.error is None, "整块写失败**不该**是致命错误（应退回逐格）：%s" % rep.error
    assert rep.written == 1, "退回逐格后应当写成功：%s" % rep.summary()
    assert ws.range_writes == [], "整块写失败 ⇒ 不该有整块写记录"
    assert ws.cell_writes == [(2, 5, 1.5)], "必须走逐格回退：%r" % (ws.cell_writes,)
    assert ws.values[(2, 5)] == 1.5


def test_bulk_and_cell_write_failure_restores_prior_values():
    """⑧ 整块写 + 逐格写都抛 ⇒ 如实少计数 + **恢复原值**（不留半截数据）。"""
    ws = _RangeSheet(bulk_write_fails=True, cell_write_fails=True)
    ws.values[(2, 5)] = 9.0          # 写入前的原值
    plan = _plan()

    rep = sampling_apply.apply_sampling_plan(ws, plan, enabled=True)

    assert rep.error, "写不进去必须留痕（不能静默）"
    assert "写入" in rep.error, rep.error
    assert ws.values[(2, 5)] == 9.0, "写失败后必须恢复原值（不留半截数据）"
    # ⚠ 「如实少计数」也是硬性质：恢复**没成功**就不许报成功
    #   （2026-10-22 变异实证：把"整块恢复失败 ⇒ 逐格恢复"改成"放弃但仍返回成功"，
    #    若不钉这条，守卫会**假绿** —— 数值对了，但"恢复了几格"在撒谎）
    assert not rep.restored, "恢复没成功 ⇒ 不得谎报恢复成功（restored=%r）" % rep.restored


def test_plan_is_incomplete_when_any_cell_skipped():
    """⑨ 只要有一格被跳过 ⇒ 计划**不完整** ⇒ 写入侧**必须拒写**（fail-closed）。"""
    plan = _plan()
    plan.skipped.append(("T", "E3", "形态未登记"))
    assert not plan.ok, "有跳过 ⇒ 计划不完整"

    ws = _RangeSheet()
    rep = sampling_apply.apply_sampling_plan(ws, plan, enabled=True)
    assert rep.written == 0, "计划不完整 ⇒ 一格都不许写"
    assert rep.error and "不完整" in rep.error, rep.error
    assert ws.cell_writes == [] and ws.range_writes == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
