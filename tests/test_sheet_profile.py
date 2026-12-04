# -*- coding: utf-8 -*-
"""`core/sheet_profile.py` 的行为级用例（离线假快照，不需要 WPS）。

覆盖面按宏 `MF_DetectSheet` 的九步走：日期列连续段、方向标签、点号列、二次键、
合并点号、数据块、追加列、分析区边界、格式族。**每族至少一例**，另加四类边界。
"""
from __future__ import annotations

import os
import sys
from typing import Any, Sequence

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest  # noqa: E402

from monitor_tool.core.let_params import read_let_spec, unit_of_let  # noqa: E402
from monitor_tool.core import point_effect as PointEffect  # noqa: E402
from monitor_tool.core.point_params import (  # noqa: E402
    CSV_HEADER,
    PointKey,
    PointParamsError,
    PointRow,
    PointSpec,
    iter_points,
    parse_csv,
    to_csv,
    unit_for_kind,
    validate_spec,
    verify_against,
)
from monitor_tool.core.point_scan import (  # noqa: E402
    expand_group_specs,
    group_points,
    should_merge_by_point,
    sub_key_header,
)
from monitor_tool.core.sheet_profile import (  # noqa: E402
    Block,
    SheetProfile,
    WsSnapshot,
    _first_scalar_row,
    detect_sheet,
    normalize_date,
)

DATE_BASE = 46000  # 2025-12 附近，落在 date_conv 的日期序列号区间内


class FakeSnapshot:
    """最小的 SheetSnapshot 实现：二维表 + 合并区集合。"""

    def __init__(self, grid: list[list[Any]], merges: set[tuple[int, int]] | None = None) -> None:
        self._grid = grid
        self._merges = merges or set()
        self.max_row = len(grid)
        self.max_col = max((len(r) for r in grid), default=0)

    def row_values(self, r: int) -> Sequence[Any]:
        if 1 <= r <= self.max_row:
            return self._grid[r - 1]
        return []

    def value(self, r: int, c: int) -> Any:
        if 1 <= r <= self.max_row:
            row = self._grid[r - 1]
            if 1 <= c <= len(row):
                return row[c - 1]
        return None

    def is_merged(self, r: int, c: int) -> bool:
        return (r, c) in self._merges

    def merged_value(self, r: int, c: int) -> Any:
        """合并区内的格返回左上角值；本假件只支持「左上角就是 (r,c)」与纵向合并链。"""
        if (r, c) not in self._merges:
            return self.value(r, c)
        rr = r
        while (rr - 1, c) in self._merges:
            rr -= 1
        return self.value(rr, c)


def _f1_grid() -> list[list[Any]]:
    """F1：单块、点号在 A 列、日期列 E/F/G、分析区从 H 开始。"""
    return [
        ["点号", "初始高程", "上次", "本次", "编号", 46000, 46001, 46002,
         "本次变量", "累计变量", "变化速率", "报警"],
        ["A1", 10.0, 1.0, 1.1, 1, 0.90, 0.91, 0.92, None, None, None, None],
        ["A2", 11.0, 1.1, 1.2, 2, 0.80, 0.81, 0.82, None, None, None, None],
    ]


def test_f1_single_block_point_in_a():
    p = detect_sheet(FakeSnapshot(_f1_grid()))
    assert p.family == "F1_单块_点号在A列"
    assert p.point_id_col == 1
    assert p.has_direction is False
    assert [d.col for d in p.date_cols] == [6, 7, 8]
    assert [d.date for d in p.date_cols] == ["2025-12-09", "2025-12-10", "2025-12-11"]
    assert p.first_date_col == 6
    # 连续段末列 8 ⇒ +1 = 9，但第 9 列已有「本次变量」表头 ⇒ 退到整表最右列 + 1（绝不覆盖）
    assert p.append_col == 13
    assert len(p.blocks) == 1 and p.blocks[0].first_row == 2 and p.blocks[0].last_row == 3
    assert p.pid_col_header == "点号"


def test_f1_analysis_boundary_is_first_non_date_header():
    """分析区边界 = 首个「非空且非日期」的列 ⇒ 第 9 列（本次变量）。"""
    p = detect_sheet(FakeSnapshot(_f1_grid()))
    assert p.analysis_boundary == 9


def test_analysis_boundary_skips_empty_header_cells():
    """分析区边界必须**跳过空表头格**，只认「非空且非日期」的列。

    🔴 §353 补此用例的由来：`_analysis_boundary` 的实现是
    ``if not _is_empty(v) and not is_date_cell(v)``；把 `not _is_empty(v)` 去掉
    （改成只看「是否日期」）后，**原先全部用例仍全绿** —— 因为它们的数据里
    日期列与分析区表头之间没有空列。这是真实的覆盖缺口（变异不可观测）。
    本用例专门构造「日期段后紧跟一个空表头列、再才是分析区表头」，
    让「跳过空格」这条被钉住：正确实现应返回分析区表头所在的第 11 列，
    而「空也算边界」的错误实现会返回第 10 列（空列）。
    """
    grid = [
        ["点号", "初始高程", "上次", "本次", "编号",
         46000, 46001, 46002, None, "本次变量", "累计变量", "报警"],
        ["A1", 10.0, 1.0, 1.1, 1, 0.90, 0.91, 0.92, None, None, None, None],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    # 第 6/7/8 列是日期，第 9 列表头为空（None）⇒ 不是边界；边界应是第 10 列「本次变量」。
    # 「空也算边界」的错误实现会返回第 9 列。
    assert p.analysis_boundary == 10, "空表头列不得被当成分析区边界：%r" % (p.analysis_boundary,)
    assert p.analysis_boundary != 9, "第 9 列是空表头，不能成为边界"


def test_f2_point_in_b_when_column_a_empty():
    grid = [
        ["", "点号", "", "", "编号", 46000, 46001],
        ["", "B1", "", "", 1, 0.5, 0.6],
        ["", "B2", "", "", 2, 0.4, 0.5],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.family == "F2_单块_点号在B列"
    assert p.point_id_col == 2
    assert p.pid_col_header == "点号"


def test_f3_two_blocks_by_direction_labels():
    """F3：A 列「北方向」「东方向」两块，块日期列取各自块头行。"""
    grid = [
        ["测点", "", "", "", "编号", 46000, 46001],
        ["北方向", "", "", "", "", 46000, 46001],
        ["N1", 1.0, 1.1, 1.2, 1, 0.5, 0.6],
        ["N2", 1.0, 1.1, 1.2, 2, 0.5, 0.6],
        ["东方向", "", "", "", "", 46002, 46003],
        ["E1", 2.0, 2.1, 2.2, 1, 0.7, 0.8],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.family == "F3_双块_北东方向"
    assert p.has_direction is True
    assert p.point_id_col == 2
    assert len(p.blocks) == 2
    b0, b1 = p.blocks
    assert (b0.header_row, b0.first_row, b0.last_row) == (2, 3, 4)
    assert (b1.header_row, b1.first_row, b1.last_row) == (5, 6, 6)
    assert [d.col for d in b0.date_cols] == [6, 7]
    assert [d.date for d in b1.date_cols] == ["2025-12-11", "2025-12-12"]
    assert b0.label == "北方向"


def test_f4_secondary_key_from_duplicate_point_ids():
    """F4：点号重复 ⇒ 取点号右侧第一列为二次键。"""
    grid = [
        ["点号", "深度", "", "", "编号", 46000, 46001],
        ["A1", 0.5, 1.0, 1.1, 1, 0.5, 0.6],
        ["A1", 1.0, 1.0, 1.1, 2, 0.5, 0.6],
        ["A2", 0.5, 1.0, 1.1, 3, 0.5, 0.6],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.family == "F4_点号深度多行"
    assert p.secondary_key_col == 2


def test_secondary_key_refused_when_header_starts_with_initials():
    """二次键候选列表头以「初始」开头 ⇒ 放弃（宏 `/^初始/` 规则）。"""
    grid = [
        ["点号", "初始深度", "", "", "编号", 46000, 46001],
        ["A1", 0.5, 1.0, 1.1, 1, 0.5, 0.6],
        ["A1", 1.0, 1.0, 1.1, 2, 0.5, 0.6],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.secondary_key_col == 0


def test_merged_point_detected():
    """点号列纵向合并 ⇒ merged_point=True（并因此归到 F4）。"""
    grid = [
        ["点号", "深度", "", "", "编号", 46000, 46001],
        ["A1", 0.5, 1.0, 1.1, 1, 0.5, 0.6],
        [None, 1.0, 1.0, 1.1, 2, 0.5, 0.6],
    ]
    p = detect_sheet(FakeSnapshot(grid, merges={(2, 1), (3, 1)}))
    assert p.merged_point is True
    assert p.family == "F4_点号深度多行"


def test_string_date_is_not_a_date_column():
    """字符串 "2025-12-01" **不算**日期列（宏 `_mfIsDate` 只认日期对象/序列号）。

    归一（`normalize_date`）认它是为了把已判定为日期的格转成 YYYY-MM-DD；
    两者职责不同 —— 混用会让 date_cols 多出列、把 appendCol 推到分析区里去。
    """
    grid = [
        ["点号", "", "2025-12-01", 46000, 46001],
        ["A1", "", "2025-12-02", 0.9, 0.91],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert [d.col for d in p.date_cols] == [4, 5]
    assert p.first_date_col == 4


def test_isolated_date_after_gap_is_excluded():
    """日期列只取「从首个日期列起的连续段」—— 隔断后的派生日期必须被排除。"""
    grid = [
        ["点号", "", "", 46000, 46001, "", 46003, "", "", ""],
        ["A1", "", "", 0.9, 0.91, "", 0.93, "", "", ""],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert [d.col for d in p.date_cols] == [4, 5]
    assert p.first_date_col == 4


def test_append_col_falls_back_when_target_occupied():
    """连续段末列 + 1 已被占用 ⇒ 退化到整表最右列 + 1（绝不覆盖）。"""
    grid = [
        ["点号", "", "", 46000, 46001, "占位", "", ""],
        ["A1", "", "", 0.9, 0.91, "x", "", ""],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.append_col == 9


def test_append_col_falls_back_when_target_merged():
    grid = [
        ["点号", "", "", 46000, 46001, None, None],
        ["A1", "", "", 0.9, 0.91, None, None],
    ]
    p = detect_sheet(FakeSnapshot(grid, merges={(1, 6)}))
    assert p.append_col == 8  # cand=6 处于合并 ⇒ 退到 maxCol+1


def test_no_date_column_gives_max_col_plus_one():
    """整表没有日期列 ⇒ first_date_col = max_col + 1、append_col 同步退化。"""
    grid = [["点号", "初始", "上次", "本次"], ["A1", 1, 2, 3]]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.date_cols == ()
    assert p.first_date_col == 5
    # runLast = firstDateCol-1 = 4 ⇒ appendCol = 5（第 5 列越界视为空格 ⇒ 不退化）
    assert p.append_col == 5


def test_normalize_date_accepts_serial_string_and_rejects_junk():
    """日期归一：序列号/字符串/真日期都认，普通编号与文本不认。"""
    import datetime

    assert normalize_date(DATE_BASE) == "2025-12-09"
    assert normalize_date("2025-12-01 08:00") == "2025-12-01"
    assert normalize_date("2025/12/01") == "2025-12-01"
    assert normalize_date(datetime.date(2025, 12, 1)) == "2025-12-01"
    assert normalize_date(1234) is None      # 低于序列号下限，当普通编号
    assert normalize_date("点号") is None
    assert normalize_date(None) is None
    assert normalize_date(0) is None


def test_point_header_empty_string_is_kept_as_is():
    """空串**是** string ⇒ 宏原样返回 ""（只有非字符串才兜底成「点号」）。"""
    grid = [
        ["", 1, 46000, 46001],
        ["A1", "x", 0.9, 0.91],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.pid_col_header == ""


def test_point_header_falls_back_when_not_string():
    """点号列表头是数字（非字符串）⇒ 兜底成「点号」。"""
    grid = [
        [7, 1, 46000, 46001],
        ["A1", "x", 0.9, 0.91],
    ]
    p = detect_sheet(FakeSnapshot(grid))
    assert p.point_id_col == 1
    assert p.pid_col_header == "点号"




# ============================================================================
# 逐测点参数（§295）：识别 / CSV 往返 / 配错即拒 / 行号漂移核对
# 并入本套件而不是新立套件：同属「表结构画像」域，且新增套件会让全仓
# 「162 套件」这类契约数漂移（一次改 7 处文档）。
# ============================================================================

class _PtSnap:
    """``SheetSnapshot`` 替身：1-based，行用 list 给。"""

    def __init__(self, grid):
        self._g = grid
        self.max_row = len(grid)
        self.max_col = max(len(r) for r in grid) if grid else 0

    def row_values(self, r):
        return tuple(self._g[r - 1])

    def value(self, r, c):
        if 1 <= r <= self.max_row and 1 <= c <= len(self._g[r - 1]):
            return self._g[r - 1][c - 1]
        return None

    def is_merged(self, r, c):
        return False

    def merged_value(self, r, c):
        return self.value(r, c)


def _pt_profile(pid_col=1, sub_col=0, blocks=((0, 2, 4),)):
    return SheetProfile(
        family="let", point_id_col=pid_col, secondary_key_col=sub_col,
        merged_point=False, has_direction=False, first_date_col=3, date_cols=(),
        blocks=tuple(Block(index=i, label="", header_row=fr - 1, first_row=fr,
                           last_row=lr, date_cols=()) for i, fr, lr in blocks),
        append_col=0, analysis_boundary=0, max_row=10, max_col=10,
        pid_col_header="点号")


# --------------------------------------------------------------------- 识别
def test_iter_points_basic_and_skips_headers():
    grid = [
        ["点号", "初始值"],
        ["D1-1", 6.6],
        ["D1-2", 6.7],
        ["", None],            # 空行
        ["方向", ""],           # 方向标签行
    ]
    got = iter_points("地表垂直位移", _pt_profile(blocks=((0, 2, 5),)), _PtSnap(grid))
    assert [r.key.point_id for r in got] == ["D1-1", "D1-2"]
    assert [r.key.row for r in got] == [2, 3]
    assert got[0].init_value == pytest.approx(6.6)
    assert got[0].key.label() == "地表垂直位移/D1-1"


def test_iter_points_uses_sub_key_so_repeats_are_distinct():
    """墙身测斜：同一点号 + 不同深度 ⇒ 必须是不同的点（实测 65 行只有 1 个点号）。"""
    grid = [
        ["点号", "深度"],
        ["Z-01", 1],
        ["Z-01", 2],
        ["Z-01", 3],
    ]
    got = iter_points("墙身测斜", _pt_profile(pid_col=1, sub_col=2, blocks=((0, 2, 4),)),
                      _PtSnap(grid))
    assert len(got) == 3
    assert [r.key.sub_key for r in got] == ["1", "2", "3"]
    assert len({r.key.label() for r in got}) == 3, "副键必须让标签唯一"
    assert got[0].key.label() == "墙身测斜/Z-01[1]"


def test_iter_points_without_point_id_column_returns_empty():
    assert iter_points("空表", _pt_profile(pid_col=0), _PtSnap([["x"]])) == []


# --------------------------------------------------------------------- CSV
def _rows():
    grid = [["点号", "初始值"], ["D1-1", 6.6], ["D1-2", 6.7]]
    return iter_points("地表垂直位移", _pt_profile(blocks=((0, 2, 3),)), _PtSnap(grid))


def test_csv_roundtrip_keeps_overrides_and_blanks():
    rows = _rows()
    k1 = rows[0].key
    spec = PointSpec(noise_min=-0.8, noise_max=0.3, alarm=40.0, step=0.5)
    text = to_csv(rows, specs={k1: spec}, unit="mm")
    assert text.splitlines()[0] == ",".join(CSV_HEADER)

    got = parse_csv(text)
    # 只配了第一行 ⇒ 只有它进配置（第二行全空 = 不覆盖）
    assert set(got) == {k1}
    assert got[k1] == spec


def test_csv_blank_cells_mean_no_override():
    rows = _rows()
    text = to_csv(rows)
    assert parse_csv(text) == {}, "全空 CSV 不得产生任何覆盖（否则等于悄悄改参数）"


@pytest.mark.parametrize("col,value,expect", [
    ("噪声下限", "abc", "不是有限数值"),
    ("噪声上限", "nan", "不是有限数值"),
    ("修正步长", "0", "必须为正"),
    ("报警线", "-3", "必须为正"),
])
def test_csv_rejects_bad_numbers(col, value, expect):
    text = ("表,块,行,点号\n地表垂直位移,0,2,D1-1\n").replace(
        "表,块,行,点号", "表,块,行,点号," + col).replace("D1-1", "D1-1," + value)
    with pytest.raises(PointParamsError) as ei:
        parse_csv(text)
    assert expect in str(ei.value), str(ei.value)


def test_csv_rejects_inverted_noise_range():
    text = "表,块,行,点号,噪声下限,噪声上限\n地表垂直位移,0,2,D1-1,0.5,-1.6\n"
    with pytest.raises(PointParamsError) as ei:
        parse_csv(text)
    assert "必须小于" in str(ei.value)


def test_csv_rejects_missing_and_unknown_columns():
    with pytest.raises(PointParamsError) as ei:
        parse_csv("表,行,点号\n地表垂直位移,2,D1-1\n")
    assert "缺必需列" in str(ei.value)

    with pytest.raises(PointParamsError) as ei2:
        parse_csv("表,块,行,点号,噪声下x\n地表垂直位移,0,2,D1-1,1\n")
    assert "不认识的列" in str(ei2.value)


def test_csv_rejects_blank_identity():
    with pytest.raises(PointParamsError) as ei:
        parse_csv("表,块,行,点号,报警线\n地表垂直位移,0,2,,40\n")
    assert "不能为空" in str(ei.value)


# --------------------------------------------------------------- 行号漂移核对
def test_verify_flags_row_shift_that_would_misapply():
    """行号漂了但点号对不上 ⇒ 必须点名（这是最危险的一种：数据看着正常但是错的）。"""
    rows = _rows()
    ok = {rows[0].key: PointSpec(alarm=40.0)}
    assert verify_against(rows, ok) == []

    # 模板里 D1-1 被插了一行 ⇒ 原来的第 2 行现在是 D1-2
    grid = [["点号", "初始值"], ["新点", 1.0], ["D1-1", 6.6], ["D1-2", 6.7]]
    moved = iter_points("地表垂直位移", _pt_profile(blocks=((0, 2, 4),)), _PtSnap(grid))
    problems = verify_against(moved, ok)
    assert len(problems) == 1
    assert "点号现在是" in problems[0] and "D1-1" in problems[0]


def test_verify_flags_missing_row_and_changed_subkey():
    rows = _rows()
    ghost = {PointKey("地表垂直位移", 0, 99, "X-9", ""): PointSpec(alarm=10.0)}
    assert any("不在块" in p for p in verify_against(rows, ghost))

    grid = [["点号", "深度"], ["Z-01", 1]]
    base = iter_points("墙身测斜", _pt_profile(sub_col=2, blocks=((0, 2, 2),)), _PtSnap(grid))
    changed = {PointKey("墙身测斜", 0, 2, "Z-01", "2"): PointSpec(alarm=35.0)}
    assert any("副键现在是" in p for p in verify_against(base, changed))


def test_unit_hint_matches_kind():
    assert unit_for_kind("let") == "mm"
    assert unit_for_kind("block") == "mm/m"
    assert unit_for_kind("unknown") == "", "未知族不猜单位"


# ============================================================================
# 逐测点参数·生效层（§295 第二步）：字面量替换 / 按点夹取 / 行号漂移
# 并入本套件（同域），避免新增套件导致全仓「162 套件」契约数漂移。
# ============================================================================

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


def test_rewrite_replaces_noise_literals_only():
    got = PointEffect.rewrite_formula(REAL_LET, {"NoiseMin": -0.2, "NoiseMax": 0.1})
    assert set(got.applied) == {"NoiseMin", "NoiseMax"}
    assert "_xlpm.NoiseMin_mm,-0.2," in got.formula
    assert "_xlpm.NoiseMax_mm,0.1," in got.formula
    assert "_xlpm.MaxDeviation_mm,19.6," in got.formula, "未配的项不得被改"
    assert "_xlpm.CorrectionStep_mm,0.5," in got.formula


def test_rewrite_does_not_touch_the_now_variant():
    """MaxDeviation 与 MaxDeviationNow 互为前缀 —— 覆盖前者不得碰后者。"""
    f = REAL_LET.replace("_xlpm.MaxDeviation_mm,", "_xlpm.MaxDeviationNow_mm,5,")
    got = PointEffect.rewrite_formula(f, {"MaxDeviation": 33.0})
    assert "_xlpm.MaxDeviationNow_mm,5," in got.formula, "本次限差被误改"
    assert "MaxDeviation" not in got.applied, "只该改累计那一个"


def test_rewrite_skips_non_literal_binding_and_notes_it():
    f = REAL_LET.replace("_xlpm.NoiseMin_mm,-1.6,", "_xlpm.NoiseMin_mm,(A1-B1),")
    got = PointEffect.rewrite_formula(f, {"NoiseMin": -0.2})
    assert got.applied == (), "非字面量不得被替换"
    assert got.formula == f
    assert any("不是字面量形态" in n for n in got.notes)


def test_rewrite_ignores_absent_token():
    got = PointEffect.rewrite_formula("=A1+B1", {"NoiseMin": 1.0})
    assert got.formula == "=A1+B1" and got.applied == () and got.notes == ()


def test_overrides_expose_tokens_and_limit():
    ov = PointEffect.PointOverrides(by_row={
        ("地表垂直位移", 5): PointSpec(noise_min=-0.2, noise_max=0.1, alarm=30.0, step=0.5)})
    assert ov.tokens_for("地表垂直位移", 5) == {
        "NoiseMin": -0.2, "NoiseMax": 0.1, "MaxDeviation": 30.0, "CorrectionStep": 0.5}
    assert ov.limit_spec("地表垂直位移", 5) == (30.0, 0.5)
    assert ov.tokens_for("地表垂直位移", 6) == {}, "未配置的点必须回落到表级"
    assert ov.limit_spec("地表垂直位移", 6) is None


def test_load_csv_missing_file_is_empty_but_bad_file_raises(tmp_path):
    assert PointEffect.load_csv(str(tmp_path / "不存在.csv")).by_row == {}
    bad = tmp_path / "bad.csv"
    bad.write_text("表,块,行,点号,噪声下限\n地表垂直位移,0,2,D1-1,abc\n", encoding="utf-8")
    with pytest.raises(PointParamsError):
        PointEffect.load_csv(str(bad))


def test_preflight_flags_rows_that_are_not_data_rows():
    ov = PointEffect.PointOverrides(by_row={
        ("地表垂直位移", 1): PointSpec(alarm=30.0),
        ("地表垂直位移", 99): PointSpec(alarm=30.0)})
    problems = PointEffect.preflight(ov, inventory_pairs={("地表垂直位移", 2)})
    assert any("必须是数据行" in p for p in problems)
    assert any("没有这个数据行" in p for p in problems)


def test_real_formula_per_point_noise_changes_the_result():
    """端到端（离线）：同一格、同一 RAND，只改该点的噪声上下限 ⇒ 生成值必须不同。"""
    from monitor_tool.core.sampling import EvalContext, evaluate

    init, last = 6.6000, 6.6190            # 已累计 +19.0mm（未到 19.6 的夹取线）

    def run(tokens):
        f = PointEffect.rewrite_formula(REAL_LET, tokens).formula

        def resolve(r, c):
            return {12: last, 11: init}.get(c, 0)      # L=上次高程, K=初始高程

        ctx = EvalContext(sheet="地表垂直位移", row=2, col=6, rand_value=0.25,
                          resolve=resolve)
        return float(evaluate(f, ctx).value)

    base_v = run({})                                # 表级 -1.6 ~ 0.5
    narrow = run({"NoiseMin": -0.2, "NoiseMax": 0.1})
    wide = run({"NoiseMin": -1.0, "NoiseMax": 1.0})
    assert narrow != base_v and wide != base_v and narrow != wide
    # 区间真被用上：RAND=0.25 时 noise = min + 0.25*(max-min)
    #   窄 -0.2~0.1 ⇒ -0.125mm；宽 -1.0~1.0 ⇒ -0.5mm
    # ⚠ 公式最后 ROUND(…,4) 是「按米保留 4 位」= **0.1mm 分辨率**
    #   ⇒ -0.125mm 落盘为 -0.1mm（不是 -0.125）—— 这条也必须钉住，
    #   否则以后有人"顺手"把 ROUND 改细，判据不会响。
    assert abs((narrow - last) * 1000 - (-0.1)) < 1e-9
    assert abs((wide - last) * 1000 - (-0.5)) < 1e-9


# ============================================================================
# 逐测点参数·分组（§295 界面口径）：测斜类「一个点号多行共享一套设置」
# ============================================================================

class _GrpSnap:
    """只够 `sub_key_header` / `should_merge_by_point` 用的最小快照。"""

    def __init__(self, header_row: dict[int, object]) -> None:
        self._h = header_row

    def value(self, r: int, c: int):
        return self._h.get(c) if r == 1 else None


class _GrpProfile:
    def __init__(self, sub_col: int) -> None:
        self.secondary_key_col = sub_col
        self.blocks = (Block(index=0, label="", header_row=1, first_row=2,
                             last_row=99, date_cols=()),)


def _pr(sheet: str, row: int, pid: str, sub: str = "") -> PointRow:
    return PointRow(key=PointKey(sheet=sheet, block=0, row=row, point_id=pid, sub_key=sub))


def test_sub_key_header_reads_first_block_header():
    snap = _GrpSnap({2: "深度"})
    assert sub_key_header(_GrpProfile(2), snap) == "深度"
    # 没有副键列 ⇒ 空串（不是 "None"、也不是 0）
    assert sub_key_header(_GrpProfile(0), snap) == ""


def test_should_merge_only_when_sub_key_header_is_depth():
    """判据是**副键列表头**，不是表名：改个表名不该改变合并行为。"""
    assert should_merge_by_point(_GrpProfile(2), _GrpSnap({2: "深度"})) is True
    # 水压力的副键是「埋深」：逐埋深是**不同传感器**，不合并
    assert should_merge_by_point(_GrpProfile(2), _GrpSnap({2: "埋深"})) is False
    # 没有副键列
    assert should_merge_by_point(_GrpProfile(0), _GrpSnap({2: "深度"})) is False


def test_group_points_merges_only_when_asked():
    rows = [_pr("墙身测斜", 2, "Z-01", "1"), _pr("墙身测斜", 3, "Z-01", "2"),
            _pr("墙身测斜", 4, "Z-01", "3")]
    merged = group_points(rows, merge=True)
    assert len(merged) == 1
    assert merged[0].rows == (2, 3, 4)
    assert merged[0].merged is True
    assert "3 行数据共享" in merged[0].label()

    # 不合并 ⇒ 一行一组（水压力/其它表的默认口径）
    flat = group_points(rows, merge=False)
    assert len(flat) == 3
    assert [g.rows for g in flat] == [(2,), (3,), (4,)]
    assert flat[0].merged is False


def test_group_points_keeps_blocks_apart_and_order():
    """两个方向块里出现同一个点号时**不能合并**（不同块是不同数据）。"""
    rows = [_pr("立柱水平位移", 2, "L-1"), _pr("立柱水平位移", 3, "L-1"),
            PointRow(key=PointKey(sheet="立柱水平位移", block=1, row=50,
                                  point_id="L-1"))]
    groups = group_points(rows, merge=True)
    assert len(groups) == 2, "跨块被合并了：%r" % [(g.key.block, g.rows) for g in groups]
    assert groups[0].rows == (2, 3) and groups[0].key.block == 0
    assert groups[1].rows == (50,) and groups[1].key.block == 1


def test_expand_group_specs_writes_same_spec_to_every_row():
    """测斜 65 行必须**逐行**写同一套参数，否则 A 层按行取值只命中第一行。"""
    groups = group_points([_pr("墙身测斜", r, "Z-01") for r in (2, 3, 4)], merge=True)
    spec = PointSpec(alarm=35.0, step=0.5)
    out = expand_group_specs(groups, {(0, "Z-01"): spec})
    assert sorted(k.row for k in out) == [2, 3, 4]
    assert all(v == spec for v in out.values())
    # 空 spec ⇒ 不展开（该点沿用表级，不能凭空写出 0）
    assert expand_group_specs(groups, {(0, "Z-01"): PointSpec()}) == {}


# ============================================================================
# 表级 LET 字面量读取（§295 深度优化）：界面要能显示"留空即沿用"的那个默认值
# ============================================================================

REAL_LET_FOR_READ = (
    "=_xlfn.LET(_xlpm.NoiseMin_mm,-1.6,_xlpm.NoiseMax_mm,0.5,"
    "_xlpm.MaxDeviation_mm,19.6,_xlpm.CorrectionStep_mm,0.5,_xlpm.Unit_mm,1000,"
    "ROUND(_xlpm.lz+_xlpm.noise_m-_xlpm.correction_mm/_xlpm.Unit_mm,4))")


class _LetCell:
    def __init__(self, value) -> None:
        self.value = value


class _LetWS:
    def __init__(self, value, *, at=(2, 6), rows: int = 3, cols: int = 8) -> None:
        self._value, self._at = value, at
        self.max_row, self.max_column = rows, cols

    def cell(self, r, c):
        return _LetCell(self._value if (r, c) == self._at else None)


class _ArrayFormula:
    """WPS 存盘后 LET 的形态：``.text`` 才是公式，对象本身不是 str。"""

    def __init__(self, text: str) -> None:
        self.text = text


def test_read_let_spec_gets_all_four_literals():
    got = read_let_spec(_LetWS(REAL_LET_FOR_READ))
    assert got == {"noise_min": -1.6, "noise_max": 0.5, "alarm": 19.6, "step": 0.5}


def test_read_let_spec_handles_array_formula_from_wps():
    """WPS 存盘后 LET 变 ArrayFormula ⇒ isinstance(str) 的解析器会静默跳过。"""
    got = read_let_spec(_LetWS(_ArrayFormula(REAL_LET_FOR_READ)))
    assert got["noise_min"] == -1.6 and got["alarm"] == 19.6


def test_read_let_spec_returns_empty_not_zero_when_absent():
    assert read_let_spec(_LetWS("=A1+B1")) == {}
    # 绑定不是字面量（表达式）⇒ 不猜、不填 0
    dynamic = REAL_LET_FOR_READ.replace("_xlpm.NoiseMin_mm,-1.6,", "_xlpm.NoiseMin_mm,(A1-B1),")
    got = read_let_spec(_LetWS(dynamic))
    assert "noise_min" not in got and got.get("noise_max") == 0.5


def test_read_let_spec_rejects_cell_without_noise_literals():
    """**只读到 alarm/step、噪声上下限一个都没读到**的格不算"读成功"，要继续往下找。

    判别力：`if "noise_min" in found or "noise_max" in found:` 的**第一处** `in`
    写成 `not in` ⇒ 该格（noise_min 绑成表达式、且没有 NoiseMax）会被当成命中并直接返回
    `{alarm, step}` ⇒ 界面显示出"报警线 19.6"却完全没有噪声区间（半份参数照单全收）。
    """
    partial = REAL_LET_FOR_READ.replace("_xlpm.NoiseMin_mm,-1.6,", "_xlpm.NoiseMin_mm,(A1-B1),")
    partial = partial.replace("_xlpm.NoiseMax_mm,0.5,", "")
    assert read_let_spec(_LetWS(partial)) == {}, (
        "噪声上下限都没读到时不得返回 alarm/step：%r" % (read_let_spec(_LetWS(partial)),))


def test_unit_of_let_detects_mm_suffix_only():
    assert unit_of_let(_LetWS(REAL_LET_FOR_READ)) == "mm"
    plain = REAL_LET_FOR_READ.replace("_mm", "")
    assert unit_of_let(_LetWS(plain)) == ""



# ---------------------------------------------------------------------------
# 快照适配层与长度边界的判据（§415 · 算子级变异扩面时补）
#
# `sheet_profile` 纳入算子级变异首跑 **23/34 = 0.6765、11 存活**，缺口集中在两处：
#   ① 私有助手 `_first_scalar_row` 的**长度与形态**边界（此前零判据）；
#   ② COM 适配层 `WsSnapshot` 的**降级口径**（`UsedRange` 读不到时按 1，绝不抛）；
#   ③ 二次键列的 `cand == max_col` 边界（最后一列也可能就是二次键列）。
# 这三处都不会让 `detect_sheet` 在"正常表"上算错，所以原有用例一条都没碰到它们。
# ---------------------------------------------------------------------------


class _UsedRange:
    """假的 `UsedRange`：四个字段都可单独设成 None（模拟 COM 读不到 ⇒ 降级）。"""

    def __init__(self, row, rows, col, cols) -> None:
        self.Row = row
        self.Column = col
        self.Rows = type("_R", (), {"Count": rows})()
        self.Columns = type("_C", (), {"Count": cols})()


class _ComCell:
    def __init__(self, ws: "_ComWs", r: int, c: int) -> None:
        self._ws, self.r, self.c = ws, r, c


class _ComRange:
    """假 `Range`：`Value2` 按 WPS 形态给 ``((v1, …),)``（单行多列）。"""

    def __init__(self, ws: "_ComWs", r: int, c1: int, c2: int) -> None:
        self._ws, self.r, self.c1, self.c2 = ws, r, c1, c2

    @property
    def Value2(self):
        self._ws.range_reads += 1
        row = self._ws.grid[self.r - 1]
        return (tuple(row[self.c1 - 1:self.c2]),)


class _ComWs:
    """最小 COM 工作表：只实现 `UsedRange` / `Cells` / `Range`，并统计调用次数。"""

    def __init__(self, grid, used: _UsedRange) -> None:
        self.grid = grid
        self._used = used
        self.cell_calls = 0
        self.range_reads = 0

    @property
    def UsedRange(self):
        return self._used

    def Cells(self, r: int, c: int):
        self.cell_calls += 1
        return _ComCell(self, r, c)

    def Range(self, a, b):
        return _ComRange(self, a.r, a.c, b.c)


def test_snapshot_degrades_when_usedrange_fields_are_missing():
    """`UsedRange` 的四个字段读不到（None）⇒ 一律按 1 算，**绝不抛给画像层**。

    判别力：`used.Row or 1` / `used.Rows.Count or 1` 的 `or` 写成 `and` ⇒
    `None + …` 直接 TypeError —— 而这里正是"COM 半残"时唯一的降级点。
    """
    ws = _ComWs([["点号"]], _UsedRange(None, None, None, None))
    snap = WsSnapshot(ws)
    assert (snap.max_row, snap.max_col) == (1, 1)


def test_snapshot_uses_batch_row_read_without_per_cell_fallback():
    """`row_values` 走**批量读**；剥层成功时不得退回逐格（慢 100 倍）。

    判别力：剥层结果判定写成 `if vals is` ⇒ 批量拿到的行被丢弃、退回逐格；
    逐格回退本身不改变返回值，所以只能靠 COM 调用次数看出来。
    """
    grid = [["点号", "初始高程", "上次高程"]]
    ws = _ComWs(grid, _UsedRange(1, 1, 1, 3))
    snap = WsSnapshot(ws)
    assert snap.row_values(1) == ["点号", "初始高程", "上次高程"]
    assert ws.range_reads == 1, "必须走一次批量 Range 读"
    assert ws.cell_calls == 2, "只允许 Range 两端各取一次 Cells（逐格回退会变成 3 次）"


def test_first_scalar_row_accepts_exact_length_row():
    """`_first_scalar_row`：长度**恰好等于** need 的一行必须被采纳（不是"短一行"）。

    判别力：`len(vals) >= need` 写成 `>` ⇒ 恰好够长的行被判"剥不出来"，
    退回逐格读（值同、代价差 100 倍），且多层嵌套的剥层也随之失效。
    """
    assert _first_scalar_row([1, 2, 3], 3) == [1, 2, 3]
    assert _first_scalar_row([[[1, 2, 3]]], 3) == [1, 2, 3]
    assert _first_scalar_row([1, 2], 3) is None
    assert _first_scalar_row([], 3) is None


def test_first_scalar_row_returns_none_for_scalar_block():
    """单格取值（标量）不是行 ⇒ 返回 None；**不得抛 TypeError**。

    判别力：`if not isinstance(cur, (list, tuple)) or not cur` 的 `or` 写成 `and`
    ⇒ 标量输入会继续往下走 `cur[0]` ⇒ 单列表读一行时整条链路崩掉；
    两个 `not` 各自去掉 ⇒ 非空列表当场被判"剥不出来"（绕开批量路径）。
    """
    assert _first_scalar_row(123, 1) is None
    assert _first_scalar_row(None, 1) is None
    assert _first_scalar_row([[7]], 1) == [7]


def test_secondary_key_col_can_be_last_column():
    """二次键列候选**等于末列**时必须采纳（不能当成"越界"）。

    判别力：`if cand > snap.max_col` 写成 `>=` ⇒ 只有两列的表（点号 + 次序）
    永远算不出二次键列 ⇒ 深度多行（F4）被误判成单行族。
    """
    snap = FakeSnapshot([["点号", "次序"], ["P1", 1], ["P1", 2]])
    prof = detect_sheet(snap)
    assert prof.point_id_col == 1
    assert prof.secondary_key_col == 2



# ============================================================================
# §432 算子级变异扩面：逐点生效层的边界与缓存
# ⚠ 下面每条都对应一个**存活变异体**；只测正常路径时，`or`/`not`/`<=`
#   在常规样本上同形，变异体存活 = 这条判据没有判别力。
# ============================================================================

def test_default_path_falls_back_when_appdata_empty(monkeypatch):
    """APPDATA 为空串时必须回落到 home，不能拼出相对路径。"""
    monkeypatch.delenv(PointEffect.ENV_PATH, raising=False)
    monkeypatch.setenv("APPDATA", "")
    monkeypatch.setattr(PointEffect.os.path, "expanduser", lambda _p: "HOME")
    assert PointEffect.default_path() == os.path.join(
        "HOME", "监测数据自动添加工具", "point_params.csv")


def test_apply_collects_each_note_once():
    """同一「非字面量绑定」备注只收一次（逐行刷屏会淹没真正的异常）。"""
    ov = PointEffect.PointOverrides(by_row={
        ("s", 2): PointSpec(noise_min=-0.2)})
    formula = "_xlpm.NoiseMin_mm,(A1-B1),_xlpm.NoiseMax_mm,1,"
    ov.apply("s", 2, formula)
    ov.apply("s", 2, formula)
    assert len(ov.notes) == 1, ov.notes


def test_active_cache_hits_and_reloads_on_mtime(tmp_path, monkeypatch):
    """同一文件同一 mtime ⇒ 复用对象；mtime 变了 ⇒ 必须重读（否则配置改了不生效）。"""
    p = tmp_path / "point_params.csv"
    p.write_text(
        "表,块,行,点号,副键,噪声下限,噪声上限,报警线,修正步长,单位\n"
        "地表垂直位移,0,2,D1-1,,-0.2,0.1,30,0.5,mm\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(PointEffect, "default_path", lambda: str(p))
    PointEffect.reset_cache()
    first = PointEffect.active()
    second = PointEffect.active()
    assert first is second, "同路径同 mtime 必须命中缓存"

    p.write_text(
        "表,块,行,点号,副键,噪声下限,噪声上限,报警线,修正步长,单位\n"
        "地表垂直位移,0,2,D1-1,,-0.3,0.1,30,0.5,mm\n",
        encoding="utf-8",
    )
    mtime = os.path.getmtime(p)
    os.utime(p, (mtime + 10, mtime + 10))
    third = PointEffect.active()
    assert third is not first, "mtime 变了必须重读，不能拿旧覆盖跑"
    assert third.tokens_for("地表垂直位移", 2)["NoiseMin"] == -0.3


def test_cell_overrides_skips_tokens_without_a_param_cell():
    """参数区没有该 token 的格子 ⇒ 跳过；不能把 None 当坐标去 int()。"""
    ov = PointEffect.PointOverrides(by_row={
        ("墙身测斜", 2): PointSpec(noise_min=-0.2, noise_max=0.1, alarm=30.0, step=0.5)})
    got = PointEffect.cell_overrides("墙身测斜", 2, {"NoiseMin": (5, 3)}, ov)
    assert got == {(5, 3): -0.2}


def test_apply_log_ignores_zero_and_dedupes_notes():
    """0 项不算"生效"；同一备注只留一条（否则日志会被逐行刷屏）。"""
    log = PointEffect.ApplyLog()
    log.touch("S", 0)
    assert log.points == 0 and log.summary() == ""
    log.touch("S", 2)
    assert log.points == 1
    assert "S 2 项" in log.summary()
    log.note("同一异常")
    log.note("同一异常")
    assert log.notes == ["同一异常"]


def test_apply_log_summary_covers_all_three_states():
    """空 / 只有备注 / 只有生效点 —— 三种状态都不能被 `and`/`or` 写反吞掉。"""
    assert PointEffect.ApplyLog().summary() == ""
    assert PointEffect.ApplyLog(notes=["未生效"]).summary() != ""
    log = PointEffect.ApplyLog()
    log.touch("S", 1)
    assert log.summary() != ""


def test_rewrite_rejects_non_string_without_crashing():
    """非字符串公式必须原样返回（守卫先短路），不能走进正则去 search。"""
    got = PointEffect.rewrite_formula(None, {"NoiseMin": 1.0})
    assert got.formula is None
    assert got.applied == () and got.notes == ()


def test_problems_against_prefers_declared_key():
    """CSV 里声明的点号必须优先于模板同行的点号（否则套错点也能"通过"）。"""
    rows = _rows()
    declared = PointKey("地表垂直位移", 0, 2, "WRONG", "")
    ov = PointEffect.PointOverrides(
        by_row={("地表垂直位移", 2): PointSpec(alarm=30.0)},
        keys={("地表垂直位移", 2): declared},
    )
    problems = PointEffect.problems_against(ov, rows)
    assert problems, "声明的点号与模板不一致时必须点名"
    assert "点号" in problems[0]


def test_problems_against_falls_back_to_inventory_row_key():
    """旧调用方没填 keys ⇒ 用模板同行的完整键核对，不能随手拿"第一行"。"""
    rows = [_rows()[0]]
    ov = PointEffect.PointOverrides(by_row={
        ("地表垂直位移", 2): PointSpec(alarm=30.0)})
    assert PointEffect.problems_against(ov, rows) == []


def test_problems_against_without_any_key_still_returns_problems():
    """既无声明键、也无同号 inventory 行 ⇒ 用占位键如实报"行不存在"，不能塞 None。"""
    ov = PointEffect.PointOverrides(by_row={("s", 2): PointSpec(alarm=30.0)})
    problems = PointEffect.problems_against(ov, [])
    assert problems


def test_preflight_allows_row_two_and_omitted_inventory():
    """row=2 是合法数据行；`inventory_pairs` 省略时不得去 `in None`。"""
    ov = PointEffect.PointOverrides(by_row={
        ("地表垂直位移", 2): PointSpec(alarm=30.0)})
    assert PointEffect.preflight(ov) == []
    assert PointEffect.preflight(ov, inventory_pairs=None) == []


# ============================================================================
# §434 算子级变异扩面：逐点 CSV 的解析/校验边界
# ============================================================================

def test_iter_points_skips_missing_point_id():
    """点号格为空 ⇒ 跳过；不能把 None 变成字符串 "None" 当成测点。"""
    prof = _pt_profile(blocks=((0, 2, 3),))
    rows = iter_points("S", prof, _PtSnap([["点号"], [None], ["D1-1"]]))
    assert [r.key.point_id for r in rows] == ["D1-1"]


def test_to_csv_does_not_use_sheet_params_for_alarm_or_step():
    """导出时只有噪声上下限可借表级值；报警线/步长必须留空，不能顶替。"""
    base = _rows()[0]
    row = PointRow(key=base.key, sheet_params={
        "noise_min": -1.0, "alarm": 99.0, "step": 9.0})
    got = parse_csv(to_csv([row]))
    spec = got[row.key]
    assert spec.noise_min == -1.0
    assert spec.alarm is None and spec.step is None


def test_check_spec_rejects_equal_bounds_and_zero_alarm():
    """噪声上下限相等、报警线为 0 都必须拒（`>=`/`<=` 的等号侧不是"合法边界"）。"""
    with pytest.raises(PointParamsError):
        validate_spec(PointSpec(noise_min=1.0, noise_max=1.0), "x")
    with pytest.raises(PointParamsError):
        validate_spec(PointSpec(alarm=0.0), "x")


def test_parse_csv_defaults_blank_block_and_subkey():
    """块留空 = 0；副键留空 = ""（不能变成字符串 "None"）。"""
    text = "\n".join([
        ",".join(CSV_HEADER),
        "S,,2,P,,-0.2,,,,",
    ]) + "\n"
    got = parse_csv(text)
    key = PointKey("S", 0, 2, "P", "")
    assert key in got, got
    assert got[key].noise_min == -0.2
    assert got[key].noise_max is None


def test_parse_csv_allows_only_one_noise_bound():
    """只填一侧噪声界是合法的（另一侧沿用表级），不能拿 None 去比较。"""
    text = "\n".join([
        ",".join(CSV_HEADER),
        "S,0,2,P,,-0.2,,,,",
    ]) + "\n"
    got = parse_csv(text)
    assert got[PointKey("S", 0, 2, "P", "")].noise_min == -0.2


def test_parse_csv_without_subkey_column_defaults_to_empty():
    """CSV 连「副键」列都没有时，sub_key 必须是空串（不能变成字符串 "None"）。"""
    text = "\n".join([
        "表,块,行,点号,噪声下限",
        "S,0,2,P,-0.2",
    ]) + "\n"
    got = parse_csv(text)
    assert PointKey("S", 0, 2, "P", "") in got, got


def test_parse_csv_skips_fully_blank_rows():
    """Excel 另存留下的整行空行必须跳过，不能被当成"表/点号为空"报错。"""
    text = "\n".join([
        ",".join(CSV_HEADER),
        "S,0,2,P,,-0.2,,,,",
        ",,,,,,,,,",
    ]) + "\n"
    got = parse_csv(text)
    assert list(got) == [PointKey("S", 0, 2, "P", "")]


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))


def test_append_col_uses_first_date_col_when_no_span():
    """没有连续日期段时，追加列取 **first_date_col**（不是整表最右列）。

    ⚠ `first_date_col > 1` 写成 `< 1` 会让正常表（首个日期列在中间）一律退到
      `max_col + 1` ⇒ 新列被推到**分析区右侧**（那里是派生公式区）⇒ 表结构错位，
      而界面显示"已追加一列"。
    """
    from monitor_tool.core import sheet_profile as sp

    snap = FakeSnapshot([["点号", "", "", "", "", "", "", "", ""]])
    assert sp._append_col(snap, [], 3) == 3


def test_preflight_rejects_row_one_alone():
    """**单独**放一个行号 1 的点，也必须被点名（不许被另一行的命中掩护）。

    ⚠ 既有用例把 row=1 与 row=99 放在一起，断言是 `any(...)` ⇒ `row < 2` 写成 `row > 2`
      时 row=99 仍能命中"必须是数据行"，整条测试照绿 —— **两行样本互相掩护**。
      这条只放 row=1，逼判据对"恰好一行"的场景给结论。
    """
    ov = PointEffect.PointOverrides(by_row={("地表垂直位移", 1): PointSpec(alarm=30.0)})
    problems = PointEffect.preflight(ov)
    assert any("必须是数据行" in p for p in problems), problems
