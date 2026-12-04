# -*- coding: utf-8 -*-
"""双轨等价闸（**T2 阶段 0**）—— 行为守卫。

核心口径（为什么是双模式）
--------------------------
``RAND()`` 不可复现 ⇒ 同一输入双跑，**抽样格必然不同** ⇒ 跨轨比对只能：

  · **确定性格**（日期表头 / **上一期**列）⇒ **逐格精确相等**；
  · **抽样格**（**本期新增列**）⇒ **统计等价**（容差按抽样误差给，不是拍脑袋）。

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 两份完全相同的产物          ⇒ 等价（不误报）
  ② **上一期列被改一格**        ⇒ 不等价（确定性格有牙）
  ③ **本期新增列被整体缩放**    ⇒ 不等价（统计格有牙）
  ④ 本期新增列的差异**落在抽样误差内** ⇒ 仍等价（**不假红**）
  ⑤ 日期表头不同                ⇒ 不等价
  ⑥ 表头定位不到日期列          ⇒ **不可比**（既不判红也不判绿）
  ⑦ 文件打不开                  ⇒ error（**不抛**、不静默）
  ⑧ 另一条轨里没有这张表        ⇒ 不可比
  ⑨ **样本不足（n<8）**         ⇒ 跳过极值判据**并明说**（§111 轮：恒红与恒绿同样有害）
  ⑩ **刻度盲区**                ⇒ 同样形状、不同刻度 ⇒ 结论必须一致（§111 轮）
  ⑪ **n≥8 时极值判据有牙**      ⇒ 真离群仍判红（不许修成恒绿）
  ⑫ **单源一致性**              ⇒ 真机对照套件与双轨闸**同一份口径**（不许两处各写一份）
"""
from __future__ import annotations

import datetime
import sys
from pathlib import Path

import openpyxl
import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.core.dual_track import (  # noqa: E402
    EquivalenceReport,
    SheetEquivalence,
    StatProfile,
    _same_number,
    _stat_equal,
    compare_runs,
    stat_equivalent,
    stat_verdict_stability,
)

D1 = datetime.datetime(2020, 8, 6)
D2 = datetime.datetime(2020, 8, 7)


def _make(path: Path, prev_vals, new_vals, *, d1=D1, d2=D2) -> Path:
    """造一本"两期"的合成产物：行 1 是表头（C=上期 / D=本期），行 2+ 是值。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "垂直位移"
    ws["A1"] = "点号"
    ws["C1"] = d1
    ws["D1"] = d2
    for i, (a, b) in enumerate(zip(prev_vals, new_vals)):
        r = i + 2
        ws["A%d" % r] = "P%d" % r
        ws["C%d" % r] = a
        ws["D%d" % r] = b
    wb.save(str(path))
    return path


def _two(tmp_path: Path, prev_vals, new_vals, new_vals_b=None):
    a = _make(tmp_path / "a.xlsx", prev_vals, new_vals)
    b = _make(tmp_path / "b.xlsx", prev_vals,
              new_vals if new_vals_b is None else new_vals_b)
    return str(a), str(b)


# --------------------------------------------------------------------------- #
# ① 相同 ⇒ 等价
# --------------------------------------------------------------------------- #

def test_identical_products_are_equivalent(tmp_path: Path) -> None:
    """两份完全相同的产物 ⇒ 等价（闸门不误报）。"""
    a, b = _two(tmp_path, [1.0, 2.0, 3.0], [1.1, 2.1, 3.1])
    rep = compare_runs(a, b)
    assert rep.error is None
    assert rep.equivalent is True
    assert rep.sheets[0].exact_checked == 3
    assert rep.sheets[0].stat_checked is True


# --------------------------------------------------------------------------- #
# ② 上一期列被改一格 ⇒ 不等价（确定性格有牙）
# --------------------------------------------------------------------------- #

def test_prev_column_single_cell_change_is_detected(tmp_path: Path) -> None:
    """**只改一格**也必须判红 —— 这是确定性格的判别力锚点。"""
    a = _make(tmp_path / "a.xlsx", [1.0, 2.0, 3.0], [1.1, 2.1, 3.1])
    b = _make(tmp_path / "b.xlsx", [1.0, 2.5, 3.0], [1.1, 2.1, 3.1])
    rep = compare_runs(str(a), str(b))
    assert rep.equivalent is False
    assert rep.mismatched, "改一格必须被抓到"
    assert "上一期" in rep.mismatched[0].stat_mismatch


# --------------------------------------------------------------------------- #
# ③ 本期新增列被整体缩放 ⇒ 不等价（统计格有牙）
# --------------------------------------------------------------------------- #

def test_new_column_systematic_shift_is_detected(tmp_path: Path) -> None:
    """抽样列被**系统性**放大 ⇒ 均值/极值都超容差 ⇒ 判红。

    ⚠ 这正是跨轨 oracle 的**能力边界**：单格错误在抽样格上抓不到
    （RAND 不可复现），只有**系统性**偏差才抓得到 ⇒ 已在模块头写明，
    并是 T2 阶段 1「Python 轨自己拥有抽样」的设计依据。

    ⚠ **T13 更新（2026-10-25 · §111 轮）**：样本量从 3 提到 **10**。
    理由（不是"把用例改绿"）：§111 轮给极值判据加了**最小样本量门槛**
    （``STAT_EXTREME_MIN_N = 8``）⇒ **n<8 时极值判据被跳过** ⇒ 旧用例
    （n=3、靠极值判红）**必然变绿** ⇒ 它已不再测"系统性偏差能不能抓到"。
    ⇒ 改用 n=10（≥门槛）继续测**同一条能力**（系统性放大必须判红）。
    ⇒ 「n<8 时靠什么抓」由下面的 ``test_small_sample_systematic_shift_caught_by_mean``
    单独钉住（均值判据在小样本上仍然有牙）⇒ **没有把能力放掉**。
    """
    vals_a = [float(i) for i in range(1, 11)]
    vals_b = [v * 1.5 for v in vals_a]
    # ⚠ 上期列也要给 10 行（``_make`` 用 zip 定行数 ⇒ 上期短了会把新列截短）
    a, b = _two(tmp_path, [1.0] * 10, vals_a, new_vals_b=vals_b)
    rep = compare_runs(a, b)
    assert rep.equivalent is False
    assert rep.mismatched
    assert "本期新增列" in rep.mismatched[0].stat_mismatch


def test_small_sample_systematic_shift_caught_by_mean(tmp_path: Path) -> None:
    """n < 8（极值判据跳过）时，**均值判据仍然有牙**（不许闸门在小样本上恒绿）。

    ⚠ §111 轮给极值判据加了样本量门槛 ⇒ 小样本只剩均值/标准差两条判据
    ⇒ 必须证明**它俩仍能抓住系统性偏差**（否则小样本就是"不设防"）。
    """
    a, b = _two(tmp_path, [1.0, 2.0, 3.0], [1.0, 2.0, 3.0],
                new_vals_b=[11.0, 12.0, 13.0])
    rep = compare_runs(a, b)
    assert rep.equivalent is False, rep.summary_lines()
    assert "均值" in rep.mismatched[0].stat_mismatch


# --------------------------------------------------------------------------- #
# ④ 抽样误差内的差异 ⇒ 仍等价（不假红）
# --------------------------------------------------------------------------- #

def test_sampling_noise_within_tolerance_stays_equivalent(tmp_path: Path) -> None:
    """抽样列的**微小**差异（落在抽样误差内）⇒ 仍判等价。

    ⚠ 这是闸门的另一半判别力：只会判红的闸门等于没有闸门。
    两条轨各自抽 RAND ⇒ 值必然略有不同 ⇒ 若容差给得太紧就会**天天假红**。
    """
    a, b = _two(tmp_path, [1.0, 2.0, 3.0], [10.0, 12.0, 14.0, 11.0, 13.0],
                new_vals_b=[10.1, 12.1, 14.1, 11.1, 13.1])
    rep = compare_runs(a, b)
    assert rep.equivalent is True, rep.summary_lines()


def test_stat_equal_uses_sampling_error_tolerance() -> None:
    """均值的容差必须**随标准误放大**（小样本 + 大方差 ⇒ 容差大）。"""
    a = StatProfile(count=4, mean=10.0, std=1.0, min=8.0, max=12.0, median=10.0)
    # 均值差 0.5：标准误 = 1.0/√4 = 0.5 ⇒ 容差 3×0.5 = 1.5 ⇒ 0.5 在容差内
    b = StatProfile(count=4, mean=10.5, std=1.0, min=8.0, max=12.0, median=10.5)
    ok, why = _stat_equal(a, b)
    assert ok is True, why
    # 均值差 3.0 ⇒ 超容差 ⇒ 判不等价
    c = StatProfile(count=4, mean=13.0, std=1.0, min=8.0, max=12.0, median=13.0)
    ok, why = _stat_equal(a, c)
    assert ok is False
    assert why


def test_stat_equal_flags_count_mismatch() -> None:
    """有效值个数不同（漏写/多写）⇒ 判不等价（**不**被均值容差掩盖）。"""
    a = StatProfile(count=4, mean=10.0, std=1.0, min=8.0, max=12.0, median=10.0)
    b = StatProfile(count=3, mean=10.0, std=1.0, min=8.0, max=12.0, median=10.0)
    ok, why = _stat_equal(a, b)
    assert ok is False
    assert "个数" in why


# --------------------------------------------------------------------------- #
# ⑤⑥⑦⑧ 结构与异常路径
# --------------------------------------------------------------------------- #

def test_different_date_header_is_detected(tmp_path: Path) -> None:
    """两条轨追加的**日期不同** ⇒ 不等价（"跑的是不是同一期"都没对齐）。"""
    a = _make(tmp_path / "a.xlsx", [1.0], [1.1], d2=D2)
    b = _make(tmp_path / "b.xlsx", [1.0], [1.1],
              d2=datetime.datetime(2020, 8, 8))
    rep = compare_runs(str(a), str(b))
    assert rep.equivalent is False
    assert "日期表头" in rep.mismatched[0].stat_mismatch


def test_sheet_without_date_columns_is_not_comparable(tmp_path: Path) -> None:
    """表头里没有日期列 ⇒ **不可比**（既不判红也不判绿 —— "没验"≠"通过"）。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "垂直位移"
    ws["A1"] = "点号"
    ws["A2"] = 1
    p = tmp_path / "nodate.xlsx"
    wb.save(str(p))
    rep = compare_runs(str(p), str(p))
    assert rep.equivalent is False
    assert rep.sheets[0].status == "不可比"


def test_unreadable_file_yields_error_not_exception(tmp_path: Path) -> None:
    """文件打不开 ⇒ error（**不抛**、不静默）。"""
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook")
    rep = compare_runs(str(bad), str(bad))
    assert rep.error is not None
    assert rep.equivalent is False
    assert "未验证" in "\n".join(rep.summary_lines())


def test_sheet_missing_in_other_track_is_not_comparable(tmp_path: Path) -> None:
    """另一条轨里没有这张表 ⇒ 不可比。"""
    a = _make(tmp_path / "a.xlsx", [1.0], [1.1])
    wb = openpyxl.Workbook()
    wb.active.title = "别的表"
    b = tmp_path / "b.xlsx"
    wb.save(str(b))
    rep = compare_runs(a, str(b))
    assert rep.sheets[0].status == "不可比"
    assert rep.equivalent is False


def test_stat_profile_ignores_non_numeric_values() -> None:
    """统计画像只收**有限数值**（None / 文本 / 布尔 / NaN 一律排除）。"""
    p = StatProfile.of([1.0, None, "x", True, 3.0, float("nan")])
    assert p.count == 2
    assert p.mean == pytest.approx(2.0)
    assert p.min == 1.0 and p.max == 3.0


# --------------------------------------------------------------------------- #
# ⑨⑩⑪⑫ §111 轮：判据自身的修正（样本量门槛 / 刻度无关）+ 单源一致性
# --------------------------------------------------------------------------- #
# ⚠ **为什么这一段要单独钉**（2026-10-25 · §111 轮的由来）：
#   真机跑批时「生产汇总表 · 水平位移（n=5）」出现**同一份输入、连续两跑结论相反**
#   ⇒ 判红的那次是**假红**（不是产品坏了）⇒ 根因在**判据自身**：
#     ① 极值分母用 ``|max|`` ⇒ 严格程度取决于数值**落在哪**（刻度盲区）；
#     ② 极值是**次序统计量** ⇒ n 小时分不清「真离群」与「两次独立抽样的正常差异」。
#   ⇒ 修正：**分母换成合并跨度**（与位置无关）+ **n<8 跳过极值判据并明说**。

def test_small_sample_skips_extreme_criterion_and_says_so() -> None:
    """n < 8 ⇒ 极值判据**跳过**，且**必须明说**（禁静默假绿）。

    ⚠ 这条样本就是真机现场那一条（n=5、最大值离群 43% 跨度）：
    旧口径（分母 = |max| = 70 ⇒ 容差 17.5 ⇒ 差 30 超容差）会**判红**
    ⇒ 那就是「同一输入、两次结论」的**假红**来源。
    """
    a = [0.0, 10.0, 20.0, 30.0, 40.0]
    b = [0.0, 10.0, 20.0, 30.0, 70.0]
    v = stat_equivalent(a, b)
    assert v.ok is True, v.reason
    assert v.skipped, "样本不足必须**明说**跳过了判据（禁静默）"
    assert "跳过" in v.skipped
    assert "n=5" in v.skipped
    assert "跳过" in v.note, "结论串里也要能看到跳过（真机套件直接打 note）"


def test_gate_report_shows_which_criterion_was_skipped(tmp_path: Path) -> None:
    """双轨闸的**结论行**必须写明「跳过了哪条判据」。

    ⚠ 跳过一条判据的"等价"与跑完全部判据的"等价"**不是一回事** ⇒ 必须看得见。
    """
    prev = [1.0, 2.0, 3.0, 4.0, 5.0]
    new_a = [0.0, 10.0, 20.0, 30.0, 40.0]
    new_b = [0.0, 10.0, 20.0, 30.0, 70.0]
    a, b = _two(tmp_path, prev, new_a, new_vals_b=new_b)
    rep = compare_runs(a, b)
    assert rep.error is None
    assert rep.equivalent is True, rep.summary_lines()
    assert rep.sheets[0].stat_skipped, "闸门结论必须带上「跳过了哪条判据」"
    assert "跳过" in "\n".join(rep.summary_lines())


def test_extreme_criterion_verdict_is_scale_invariant() -> None:
    """同样形状的分布，放在不同**刻度**上 ⇒ 结论必须一致（判据与位置无关）。

    ⚠ 旧口径（分母 = ``max(|x|,|y|)``）在这里**分叉**：
      · 跨零那对 ⇒ 分母 65 ⇒ 容差 16.25 ⇒ 差 20 **判红**；
      · 平移到 +1000 ⇒ 分母 1065 ⇒ 容差 266 ⇒ **判绿**；
    ⇒ 同样形状、两套结论 ⇒ **刻度盲区**。改用合并跨度后两边一致。
    """
    near_a = [-45.0, -35.0, -25.0, -15.0, -5.0, 5.0, 15.0, 25.0, 35.0, 45.0]
    near_b = [-45.0, -35.0, -25.0, -15.0, -5.0, 5.0, 15.0, 25.0, 35.0, 65.0]
    ok_near = stat_equivalent(near_a, near_b)
    ok_far = stat_equivalent([x + 1000.0 for x in near_a],
                              [x + 1000.0 for x in near_b])
    assert ok_near.ok == ok_far.ok, "同样形状、不同刻度 ⇒ 结论必须一致（刻度盲区）"
    assert ok_near.ok is True, ok_near.reason


def test_extreme_criterion_still_has_teeth_when_sample_is_large() -> None:
    """n ≥ 8 ⇒ 极值判据**必须有牙**（不许把判据修成恒绿闸门）。"""
    a = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0]
    b = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 140.0]
    v = stat_equivalent(a, b)
    assert v.ok is False, "n=10 的真离群必须判红"
    assert "最大值" in v.reason
    assert v.skipped == "", "n=10 时不该跳过任何判据"


def test_real_machine_suite_shares_the_same_statistical_source() -> None:
    """真机对照套件与双轨闸**必须同一份口径**（两处各写一份 ⇒ 口径会漂移）。

    ⚠ 这条不是"读源码文本做字面断言"（ADR-6 禁止）⇒ 而是**行为级**探针：
    同一批样本喂给两边 ⇒ **结论必须一致** ⇒ 谁偷偷抄回一份旧口径，谁就判红。
    """
    tests_dir = _ROOT / "tests"
    if str(tests_dir) not in sys.path:
        sys.path.insert(0, str(tests_dir))
    import verify_sampling_dual_track as vsd  # noqa: PLC0415 - 延迟导入（只在守卫里需要）

    cases = [
        # （A 列, B 列, 期望结论）
        ([1.0, 2.0, 3.0], [1.0, 2.0, 3.0], True),
        # n=5 ⇒ 极值判据跳过 ⇒ 等价（且明说跳过）
        ([0.0, 10.0, 20.0, 30.0, 40.0], [0.0, 10.0, 20.0, 30.0, 70.0], True),
        # n=10 ⇒ 极值离群 ⇒ 不等价
        ([0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0],
         [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 140.0], False),
    ]
    for a_vals, b_vals, expected in cases:
        core = stat_equivalent(a_vals, b_vals)
        suite_ok, suite_why = vsd.stat_equivalent_verbose(a_vals, b_vals)
        assert core.ok is expected, (core, expected)
        assert suite_ok is core.ok, (
            "统计口径漂移：双轨闸 %r vs 真机套件 %r（%s）" % (core.ok, suite_ok, suite_why))


# --------------------------------------------------------------------------- #
# ⑬⑭⑮ §112 轮 A6：判据**自身**的稳定性自检（把 §111 的假红教训制度化）
# --------------------------------------------------------------------------- #

def test_stat_verdict_stability_flags_unstable_criterion() -> None:
    """**另一次真实抽样**上结论**翻转** ⇒ 判据本身不可信 ⇒ 必须报出来。

    ⚠ 这正是 §111 轮那条假红的形态（**同一输入、两跑结论相反**）：
    样本 n=8、最大值带一个离群点 ⇒ 第一次抽样判红；另一次抽样（离群点没了）判绿
    ⇒ **结论随抽样翻转** ⇒ 这条判据在这个样本量上**不是闸门**。
    """
    a = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0]
    b = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 95.0]
    b_alt = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 65.0]
    rep = stat_verdict_stability(a, b, b_alt)
    assert rep.stable is False, rep.note
    assert rep.first_ok is False and rep.second_ok is True, rep.note
    assert "翻转" in rep.note


def test_stat_verdict_stability_passes_for_healthy_sample() -> None:
    """健康样本（两次抽样都判绿）⇒ 结论**不翻转** ⇒ 判据可信（不许恒红）。"""
    a = [float(i) for i in range(10)]
    b = [float(i) for i in range(10)]
    b_alt = [float(i) + 0.5 for i in range(10)]
    rep = stat_verdict_stability(a, b, b_alt)
    assert rep.stable is True, rep.note
    assert rep.first_ok is True and rep.second_ok is True, rep.note


def test_stat_verdict_stability_is_deterministic_and_empty_safe() -> None:
    """① 同一输入 ⇒ 同一结论（守卫必须可复现）；② 空样本**不误报**。"""
    a = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0]
    b = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 95.0]
    b_alt = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 65.0]
    assert stat_verdict_stability(a, b, b_alt) == stat_verdict_stability(a, b, b_alt)
    empty = stat_verdict_stability([], [], [])
    assert empty.stable is True, "空样本不得误报不稳定"


# --------------------------------------------------------------------------- #
# ⑯ §431 算子级变异扩面：边界与异常形状
# ⚠ 这一段不是"再测一遍 happy path"，而是把每个**存活的比较/布尔变异体**
#   对应的**边界输入**钉住 —— 只测中间值的话，`>` 写成 `>=`、`or` 写成 `and`
#   在正常样本上完全同形，变异体存活 = 这条判据没有判别力。
# --------------------------------------------------------------------------- #

def test_single_numeric_sample_has_zero_std() -> None:
    """单个有效值 ⇒ std 必须为 0，不能进 ``statistics.stdev``（n=1 会抛）。"""
    p = StatProfile.of([5.0])
    assert p.count == 1
    assert p.std == 0.0, "n=1 时 stdev 无定义，口径是 0.0"


def test_bool_values_compare_by_identity_not_tolerance() -> None:
    """布尔值按**等值**比，不参与浮点容差（True 与 1.0000000005 不等价）。"""
    assert _same_number(True, True) is True
    assert _same_number(True, False) is False
    assert _same_number(True, 1.0000000005) is False, (
        "bool 与数值混比必须走等值分支；走数值容差会把 True 认成 1.0000000005")


def test_non_finite_numbers_compare_by_equality() -> None:
    """inf 与 inf 必须判相等；不能因为"非有限"就一律判不等。"""
    inf = float("inf")
    assert _same_number(inf, inf) is True
    assert _same_number(inf, -inf) is False


def test_exact_tolerance_boundary_is_equivalent() -> None:
    """差值**恰好等于**容差时必须判等价（``<=`` 的边界语义）。"""
    assert _same_number(0.0, 1e-9) is True, "差值恰为 EXACT_ATOL 应算相等"
    assert _same_number(1.0, 1.0 + 5e-10) is True
    assert _same_number(0.0, 2e-9) is False


def test_string_values_compare_by_equality_and_never_coerce() -> None:
    """文本按等值比；数值与文本**不得**被强转成同一个数。"""
    assert _same_number("A", "A") is True
    assert _same_number("A", "B") is False
    assert _same_number(1.0, "1") is False, "数值与文本不能因 float('1') 而被认成相等"


def test_mean_tolerance_boundary_is_equivalent() -> None:
    """均值差**恰好等于** 3 个标准误 ⇒ 仍等价（边界不属于"不同"）。"""
    a = StatProfile(count=4, mean=10.0, std=4.0, min=0.0, max=20.0, median=10.0)
    b = StatProfile(count=4, mean=16.0, std=4.0, min=0.0, max=20.0, median=16.0)
    ok, why = _stat_equal(a, b)
    assert ok is True, why


def test_zero_std_skips_shape_ratio() -> None:
    """一侧 std=0 时形状比无定义 ⇒ 跳过该判据，不能拿 0 当分母判红。"""
    a = StatProfile(count=3, mean=10.0, std=0.0, min=10.0, max=10.0, median=10.0)
    b = StatProfile(count=3, mean=10.0, std=1.0, min=10.0, max=10.0, median=10.0)
    ok, why = _stat_equal(a, b)
    assert ok is True, why


def test_std_ratio_boundary_is_equivalent() -> None:
    """标准差比值**恰好等于** 2 倍 ⇒ 仍等价（``>`` 而不是 ``>=``）。"""
    a = StatProfile(count=3, mean=10.0, std=1.0, min=0.0, max=20.0, median=10.0)
    b = StatProfile(count=3, mean=10.0, std=2.0, min=0.0, max=20.0, median=10.0)
    ok, why = _stat_equal(a, b)
    assert ok is True, why


def test_extreme_tolerance_boundary_is_equivalent() -> None:
    """极值差**恰好等于**合并跨度的 25% ⇒ 仍等价（边界不判红）。"""
    a = StatProfile(count=8, mean=43.75, std=27.5, min=0.0, max=100.0, median=50.0)
    b = StatProfile(count=8, mean=46.875, std=21.9, min=25.0, max=100.0, median=50.0)
    ok, why = _stat_equal(a, b)
    assert ok is True, why


def test_extreme_criterion_not_skipped_at_exact_threshold() -> None:
    """n **恰好等于** 8 ⇒ 极值判据必须执行（不是 n<8 的门槛内侧）。"""
    vals = [float(i) for i in range(8)]
    v = stat_equivalent(vals, vals)
    assert v.ok is True
    assert v.skipped == "", "n=8 已到门槛，不应再报「极值判据跳过」"


def test_sheet_filter_includes_named_sheet(tmp_path: Path) -> None:
    """``sheet_names`` 是**白名单**：点名的表必须被比到，不能被过滤掉。"""
    a, b = _two(tmp_path, [1.0, 2.0, 3.0], [1.1, 2.1, 3.1])
    rep = compare_runs(a, b, sheet_names=["垂直位移"])
    assert len(rep.sheets) == 1
    assert rep.sheets[0].status == "等价"
    assert rep.equivalent is True


def test_summary_of_empty_report_is_explicit() -> None:
    """没有可比表 ⇒ 结论必须写明「未识别到可比的表」，不能退化成 0 张表的绿。"""
    lines = EquivalenceReport().summary_lines()
    assert any("未识别到可比的表" in line for line in lines), lines


def test_summary_uses_not_comparable_only_for_that_status() -> None:
    """「不等价」不能被写成「不可比」——两者对用户的含义完全不同。"""
    rep = EquivalenceReport(sheets=[
        SheetEquivalence(sheet="S", status="不等价", stat_mismatch="均值不同"),
    ])
    text = "\n".join(rep.summary_lines())
    assert "**不等价**" in text
    assert "不可比" not in text


def test_summary_falls_back_to_exact_mismatches() -> None:
    """``stat_mismatch`` 为空时，结论行必须回落到逐格差异清单（不能只剩空括号）。"""
    rep = EquivalenceReport(sheets=[
        SheetEquivalence(sheet="S", status="不等价",
                         exact_mismatches=["上一期第 2 行：1 vs 2"]),
    ])
    text = "\n".join(rep.summary_lines())
    assert "第 2 行" in text, "逐格差异必须出现在结论里"


def test_one_sided_missing_prev_value_is_a_mismatch(tmp_path: Path) -> None:
    """一侧为空、另一侧有值 ⇒ 必须计入核对并判不等价（不能当"两边都空"跳过）。"""
    a = _make(tmp_path / "a.xlsx", [1.0, 2.0, 3.0], [1.1, 2.1, 3.1])
    b = _make(tmp_path / "b.xlsx", [1.0, None, 3.0], [1.1, 2.1, 3.1])
    rep = compare_runs(str(a), str(b))
    assert rep.equivalent is False
    assert rep.sheets[0].exact_checked == 3, (
        "三行都参与核对：中间那行是「一侧空、一侧有值」而不是「两边都空」")
    assert rep.sheets[0].exact_mismatches, "单侧空值必须留下差异"


def test_one_sided_missing_date_columns_is_not_comparable(tmp_path: Path) -> None:
    """只有一侧能定位日期列 ⇒ **不可比**；不能因另一侧为 None 而崩。"""
    a = _make(tmp_path / "a.xlsx", [1.0], [1.1])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "垂直位移"
    ws["A1"] = "点号"
    ws["A2"] = 1
    b = tmp_path / "nodate.xlsx"
    wb.save(str(b))
    rep = compare_runs(str(a), str(b))
    assert rep.error is None
    assert rep.sheets[0].status == "不可比"
    assert rep.equivalent is False


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）——
#   2026-10-20 已栽过一次（另两个套件长期缺入口），本次新增套件必须带。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_stat_equal_flags_std_shape_mismatch() -> None:
    """两臂标准差差一倍 ⇒ 必须由**标准差闸**判不等价（不许被均值/极值兜底掩盖）。

    ⚠ `lo > 0` 写成 `lo < 0` 时该闸**恒不触发**（标准差非负）⇒ 离散度完全不同也能过，
      而报告会说"等价"——双轨等价闸从此只比均值，抽样噪声大的臂再也不会被判出来。
    """
    a = StatProfile(count=4, mean=10.0, std=1.0, min=8.0, max=12.0, median=10.0)
    b = StatProfile(count=4, mean=10.0, std=5.0, min=5.0, max=15.0, median=10.0)
    ok, why = _stat_equal(a, b)
    assert ok is False
    assert "标准差" in why, "必须由 std 闸判出来（实际：%r）" % (why,)


def test_sheet_columns_accepts_three_distinct_dates() -> None:
    """表头有**三个**不同日期时也必须能定位（`len(distinct) < 2` 写成 `> 2` 会判成不可定位）。

    ⚠ 判反的后果：多期报表（真机常见 3 期以上）会被判成"定位不了"⇒ 该表整段跳过比对
      ⇒ 双轨等价闸对**期数最多的表**完全失效，而报告只说"跳过"。
      既有用例只用两列日期（恰好落在 `< 2` 的边界外），变异看不出来。
    """
    class _Ws:
        def iter_rows(self, *, min_row=1, max_row=None, max_col=None, values_only=True):
            rows = [(None, datetime.date(2026, 1, 1), datetime.date(2026, 1, 2),
                     datetime.date(2026, 1, 3))]
            end = max_row if max_row is not None else len(rows)
            for row in rows[min_row - 1:end]:
                yield tuple(row[:max_col]) if max_col else tuple(row)

    from monitor_tool.core import dual_track as dt

    got = dt._sheet_columns(_Ws())
    assert got is not None, "三个不同日期必须能定位"
    _hdr, cols, new_col, prev_col = got
    assert len(cols) == 3
    assert (new_col, prev_col) == (4, 3), "新/旧列取最后两个不同日期"
