# -*- coding: utf-8 -*-
"""规模护栏（**T3-a** · 2026-10-20）—— G2 公式总量 / G3 写入量预算。

背景
----
P7-2 实测：auto-calc 开启时**逐格写约 32ms/格**（943 行的表单表 30.15s），
30 轮 × 全表行数 ⇒ 宏阶段可到**小时级**。P7-1② 的幻影列预检只抓「列」这一维，
「行数 × 轮数」这一维此前**无任何判据** ⇒ 慢同样是"跑完才知道"。

阈值不是拍脑袋
--------------
2026-10-20 只读实测生产模板（`data/templates/模板.xlsm`）：

    公式总数 **6950**（与路线图 §十七.6 记的 6951 吻合）· 扫描行数合计 **2540**
    单表最多：墙身测斜 1359 条 / 943 行；地墙应力 557 条 / 861 行

⇒ 阈值取实测值的 **2 倍**（留余量 + 能在大出一个量级时报警）：

    FORMULA_TOTAL_WARN = 14000   （2 × 6950）
    WRITE_VOLUME_WARN  = 150000  （2 × 30 轮 × 2540 行 ≈ 76200）

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 公式总量超阈值 ⇒ 判超限；**恰好等于阈值 ⇒ 不判**（边界是 `>` 不是 `>=`）
  ② 写入量超阈值 ⇒ 判超限；轮数 ≤ 0 按 1 轮算（不许出现除零/负数）
  ③ 模板读不到 ⇒ 必须显式说"**未验证**"（不许静默返回"未超限"）
  ④ 扫描结果必须**逐表**给对（公式条数 / 行数），否则阈值就是拿错数据在比
  ⑤ 接线必须真的把告警送进 `RunResult.template_warnings`（接线在
     `tests/test_run_core_fake.py::test_scale_budget_warning_reaches_result`）
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.core import template_health as th  # noqa: E402


def _make_book(path: Path, sheets: dict[str, tuple[int, int]]) -> Path:
    """造一本合成模板：``{表名: (公式行数, 数据行数)}``。"""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, (formula_rows, data_rows) in sheets.items():
        ws = wb.create_sheet(title=name)
        for r in range(1, formula_rows + 1):
            ws.cell(row=r, column=1).value = "=1+1"
        for r in range(formula_rows + 1, data_rows + 1):
            ws.cell(row=r, column=2).value = r
    wb.save(str(path))
    return path


# --------------------------------------------------------------------------- #
# ① 公式总量（G2）
# --------------------------------------------------------------------------- #

def test_formula_total_over_threshold_is_flagged() -> None:
    """超阈值 ⇒ 判超限，且说明里带**实测基线**（让人知道依据）。"""
    over, why = th.judge_formula_total(th.FORMULA_TOTAL_WARN + 1)
    assert over is True
    assert str(th.FORMULA_TOTAL_WARN) in why
    assert str(th.MEASURED_FORMULA_TOTAL) in why


def test_formula_total_exactly_at_threshold_is_not_flagged() -> None:
    """**恰好等于阈值 ⇒ 不判**（边界是 `>` 不是 `>=`；否则会误伤刚好到包络的模板）。"""
    over, why = th.judge_formula_total(th.FORMULA_TOTAL_WARN)
    assert over is False
    assert "之内" in why


def test_formula_total_below_threshold_is_not_flagged() -> None:
    """生产模板的实测值（6950）必须**不**告警（阈值不能把现役模板判红）。"""
    over, _why = th.judge_formula_total(th.MEASURED_FORMULA_TOTAL)
    assert over is False


# --------------------------------------------------------------------------- #
# ② 写入量预算（G3）
# --------------------------------------------------------------------------- #

def test_write_volume_over_threshold_is_flagged() -> None:
    """超包络 ⇒ 判超限，并给出**粗估**耗时（量级参考，不是承诺）。

    ⚠ 生产模板的实测规模（30 轮 × 2540 行 = 76200）**在** 2× 包络之内
    ⇒ 告警要 60 轮才触发（见下一条：实测规模不告警）。
    """
    rows = th.MEASURED_TOTAL_ROWS
    over, why = th.judge_write_budget(rows, 60)
    assert over is True
    assert "粗估" in why, why
    assert "分钟" in why


def test_write_volume_under_threshold_is_not_flagged() -> None:
    """生产模板的实测规模（30 轮 × 2540 行）必须**不**告警。"""
    over, _why = th.judge_write_budget(th.MEASURED_TOTAL_ROWS, 30)
    assert over is False


def test_write_volume_treats_non_positive_rounds_as_one() -> None:
    """轮数 ≤ 0 按 1 轮算（不许出现 0 格/负数的荒谬结论）。

    ⚠ **负轮数**也要覆盖：`int(-1 or 1)` 仍是 -1（`or` 只挡 0/None）⇒
    少了 `max(1, …)` 兜底就会算出**负的写入量**。
    """
    for rounds in (0, -1, None):
        over, why = th.judge_write_budget(100, rounds)
        # ⚠ 断言要**整段**匹配："-1 轮 × 100 行" 里也含 "1 轮 × 100 行" 子串 ⇒
        #   只查子串会放过"负轮数算出负写入量"的缺陷。
        assert "写入量 100 格（1 轮 × 100 行）" in why, \
            "rounds=%r 应当按 1 轮算：%s" % (rounds, why)
        assert over is False


# --------------------------------------------------------------------------- #
# ③④ 扫描与组合判据
# --------------------------------------------------------------------------- #

def test_scan_scale_counts_formulas_and_rows_per_sheet(tmp_path: Path) -> None:
    """扫描必须**逐表**给对公式条数与行数（阈值就是拿这些数在比）。"""
    p = _make_book(tmp_path / "t.xlsx", {"甲": (3, 10), "乙": (5, 6)})
    scale = th.scan_scale(str(p))
    assert scale["per_sheet"]["甲"] == {"formulas": 3, "rows": 10}
    assert scale["per_sheet"]["乙"] == {"formulas": 5, "rows": 6}
    assert scale["formulas"] == 8
    assert scale["rows"] == 16


def test_check_scale_budget_reports_both_dimensions(tmp_path: Path) -> None:
    """G2 与 G3 都要出告警，且**只告警不改结果**（返回的是文案列表）。"""
    p = _make_book(tmp_path / "t2.xlsx", {"甲": (20, 100)})
    msgs = th.check_scale_budget(str(p), rounds=30,
                                 formula_threshold=5, volume_threshold=100)
    assert len(msgs) == 2, msgs
    assert any("G2" in m for m in msgs)
    assert any("G3" in m for m in msgs)


def test_check_scale_budget_silent_when_within_envelope(tmp_path: Path) -> None:
    """在包络内 ⇒ **零告警**（不制造噪音）。"""
    p = _make_book(tmp_path / "t3.xlsx", {"甲": (2, 3)})
    msgs = th.check_scale_budget(str(p), rounds=1)
    assert msgs == []


def test_check_scale_budget_reports_unverified_when_file_unreadable(tmp_path: Path) -> None:
    """模板读不到 ⇒ 必须显式说"**未验证**"，不许静默当成"未超限"。"""
    bad = tmp_path / "bad.xlsm"
    bad.write_bytes(b"not a workbook")
    msgs = th.check_scale_budget(str(bad), rounds=1)
    assert len(msgs) == 1
    assert "未验证" in msgs[0]
    assert "规模护栏未执行" in msgs[0]


def test_check_scale_budget_uses_module_thresholds_at_call_time(
        tmp_path: Path, monkeypatch) -> None:
    """阈值必须**在调用时刻**读模块常量（否则 monkeypatch 改不动 ⇒ 守卫无判别力）。"""
    p = _make_book(tmp_path / "t4.xlsx", {"甲": (4, 4)})
    assert th.check_scale_budget(str(p), rounds=1) == []
    monkeypatch.setattr(th, "FORMULA_TOTAL_WARN", 2)
    msgs = th.check_scale_budget(str(p), rounds=1)
    assert any("G2" in m for m in msgs), msgs


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）——
#   2026-10-20 已栽过一次（另两个套件长期缺入口），本次新增套件必须带。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# ============================================================================
# §445 模板体检的算子级判据（审计 6/18，缺口在双阈值/便宜筛/默认 reader）
# ============================================================================

def test_judge_columns_nonpositive_boundaries_are_unverifiable() -> None:
    """0 也是非正数：不得判"正常"，必须说"无法判定"。"""
    for used, content in ((0, 10), (10, 0), (0, 0)):
        bad, why = th.judge_columns(used, content)
        assert bad is False and "无法判定" in why


def test_judge_columns_phantom_requires_both_thresholds() -> None:
    """倍数与绝对差必须同时满足；只超一个或倍数恰好相等都不告警。"""
    eq_ratio, _ = th.judge_columns(600, 300, ratio=2.0, min_delta=50)
    assert eq_ratio is False
    only_delta, _ = th.judge_columns(520, 300, ratio=2.0, min_delta=50)
    assert only_delta is False
    phantom, why = th.judge_columns(700, 300, ratio=2.0, min_delta=50)
    assert phantom is True and "幻影列" in why


def test_judge_columns_delta_equal_to_min_is_not_phantom() -> None:
    """绝对差恰好等于下限也不告警（`>`，不是 `>=`）。"""
    bad, _ = th.judge_columns(350, 300, ratio=1.0, min_delta=50)
    assert bad is False


def _fake_wb(sheet_columns: dict[str, int]):
    class _Cols:
        def __init__(self, n: int) -> None:
            self.Count = n

    class _Range:
        def __init__(self, n: int) -> None:
            self.Columns = _Cols(n)

    class _Sheet:
        def __init__(self, name: str, n: int) -> None:
            self.Name = name
            self.UsedRange = _Range(n)

    items = [_Sheet(name, n) for name, n in sheet_columns.items()]

    class _Sheets:
        Count = len(items)

        def __call__(self, i: int):
            return items[i - 1]

    class _Wb:
        Worksheets = _Sheets()

    return _Wb()


def test_check_phantom_uses_default_reader_and_floor_is_inclusive(monkeypatch) -> None:
    """未注入 reader 时必须走模块默认 reader；列数恰等于 floor 也要进便宜筛。"""
    called: list[str] = []

    def _reader(path: str) -> dict[str, int]:
        called.append(path)
        return {"S": 10}

    monkeypatch.setattr(th, "content_columns", _reader)
    msgs = th.check_phantom_columns(_fake_wb({"S": 500}), "t.xlsm",
                                    floor=500, ratio=1.0, min_delta=10)
    assert called == ["t.xlsm"]
    assert msgs and "S" in msgs[0]


def test_check_phantom_skips_expensive_reader_when_no_suspects() -> None:
    """便宜筛未命中 ⇒ 一次昂贵读取都不能做（成本守卫，不是结果守卫）。"""
    def _must_not_call(_path: str) -> dict[str, int]:
        raise AssertionError("没有嫌疑表时不得调用昂贵 reader")

    msgs = th.check_phantom_columns(_fake_wb({"S": 499}), "t.xlsm",
                                    floor=500, content_reader=_must_not_call)
    assert msgs == []


def test_write_budget_exact_limit_is_not_over() -> None:
    """写入量恰好等于阈值不算超限（Gt 的等号侧不能滑成 GtE）。"""
    over, why = th.judge_write_budget(100, 3, threshold=300)
    assert over is False and "在已验证包络" in why


def test_content_columns_none_max_column_is_zero_not_skipped(monkeypatch) -> None:
    """只读表 max_column=None 要记 0（不能整表消失，`or 0` 写成 `and 0` 会漏掉）。"""
    class _Ws:
        title = "S"
        max_column = None

    class _FakeWb:
        worksheets = [_Ws()]

        def close(self) -> None:
            pass

    monkeypatch.setattr(openpyxl, "load_workbook", lambda *_a, **_kw: _FakeWb())
    assert th.content_columns("t.xlsm") == {"S": 0}
