# -*- coding: utf-8 -*-
"""限差判官（【E1 / R2-1 V3-V4 注入侧】）—— 行为守卫。

背景
----
路线图 §十七.6 查实：**限差是模板公式在判，且模板会把越限差的值自动修正掉**
⇒ "回读判限差"是恒绿的假绿 ⇒ V3/V4 的落点必须改到**注入侧**。

本模块（``core/limit_judge.py``）给出的结论分三类：

  ① **可判定**：抽样被模板夹取的概率（关于配置的精确事实）；
  ② **可判定**：落盘值还能不能由模板公式产生（自洽性）；
  ③ **已证不可判定**：这一轮模板到底有没有施加修正 —— 修正是**多对一映射**
     （把越限差抽样折回容差带内），"抽样/修正"的拆分信息在落盘时已丢失。

判别力（每条都必须能"打坏它必红"）
----------------------------------
  ① 未夹取的行 ⇒ 判"自洽"，且**反解出的净变化**等于真值（误差 < 1e-6）
  ② 夹取发生的行 ⇒ 判"**不确定**"（多假设）—— 这是"多对一"结论的**实证**
  ③ **两个不同的真实历史**（未夹取 / 已夹取）产生**同一个落盘值** ⇒
     判官给出**同一个结论** ⇒ 证明"这一轮是否夹取"回读侧不可判定
  ④ 落盘值被篡改成模板公式产生不出的样子 ⇒ 判"**不自洽**"（真能判红的那类）
  ⑤ 模板形态不认识（block 形）⇒ 判"**未覆盖**"（不是"已判"，更不是"没问题"）
  ⑥ 噪声区间宽于限差 ⇒ 夹取概率 > 0；窄于限差 ⇒ 恰为 0
  ⑦ 同列下方的**汇总块**（派生公式）不得被当成随机格
  ⑧ 摘要文案必须区分三态，且**档位跟随开关**（不许写死）

用合成工作簿而非真机模板：判官只依赖"公式 + 落盘值 + 常量格"这一层结构。
⚠ openpyxl **不计算公式** ⇒ 合成簿里公式格没有缓存值 ⇒ 判官读不到落盘值。
本文件用 ``_patch_cached_values`` 直接改写 sheet XML 注入缓存值（等价于
"模板算过一次并落盘"），从而走**真实读回路径**。
"""
from __future__ import annotations

import math
import re
import shutil
import sys
import zipfile
from pathlib import Path

import openpyxl
import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.core.column_ref import col_index  # noqa: E402
from monitor_tool.core.limit_judge import (  # noqa: E402
    _RE_ISNUM_OFFSET,
    _RE_OFFSET,
    _RE_REF,
    _clamp_ratio,
    _excel_round,
    _judge_row,
    _parse_mf,
    _resolve_ref_col,
    _rule_correction,
    _split_let,
    judge_template_limits,
    parse_limit_spec,
)

# 生产模板的两种限差形态（逐字取自 data/templates/模板.xlsm 的真实公式）
UNIT_FORMULA = (
    "=_xlfn.LET(_xlpm.NoiseMin_mm,{nmin},_xlpm.NoiseMax_mm,{nmax},"
    "_xlpm.MaxDeviation_mm,{tolcum},_xlpm.MaxDeviationNow_mm,{tolnow},"
    "_xlpm.CorrectionStep_mm,{step},_xlpm.Unit_mm,{unit},"
    "_xlpm.lz,L{r},_xlpm.mf,OFFSET(F{r},0,5),"
    "_xlpm.noise_m,(RAND()*(_xlpm.NoiseMax_mm-_xlpm.NoiseMin_mm)"
    "+_xlpm.NoiseMin_mm)/_xlpm.Unit_mm,"
    "_xlpm.dev_mm,(_xlpm.lz+_xlpm.noise_m-_xlpm.mf)*_xlpm.Unit_mm,"
    "_xlpm.excessNow_mm,MAX(0,ABS(_xlpm.noise_m)*_xlpm.Unit_mm"
    "-_xlpm.MaxDeviationNow_mm),"
    "_xlpm.excessCum_mm,MAX(0,ABS(_xlpm.dev_mm)-_xlpm.MaxDeviation_mm),"
    "_xlpm.excess_mm,MAX(_xlpm.excessNow_mm,_xlpm.excessCum_mm),"
    "_xlpm.correction_mm,IF(_xlpm.excessNow_mm>_xlpm.excessCum_mm,"
    "SIGN(_xlpm.noise_m),SIGN(_xlpm.dev_mm))"
    "*CEILING(_xlpm.excess_mm,_xlpm.CorrectionStep_mm),"
    "ROUND(_xlpm.lz+_xlpm.noise_m-_xlpm.correction_mm/_xlpm.Unit_mm,4))"
)

FLAT_FORMULA = (
    "=_xlfn.LET(_xlpm.NoiseMin,{nmin},_xlpm.NoiseMax,{nmax},"
    "_xlpm.MaxDeviation,{tolcum},_xlpm.MaxDeviationNow,{tolnow},"
    "_xlpm.CorrectionStep,{step},"
    "_xlpm.lz,L{r},"
    "_xlpm.noise,RAND()*(_xlpm.NoiseMax-_xlpm.NoiseMin)+_xlpm.NoiseMin,"
    "_xlpm.new,_xlpm.lz+_xlpm.noise,"
    "_xlpm.excessNow,MAX(0,ABS(_xlpm.noise)-_xlpm.MaxDeviationNow),"
    "_xlpm.excessCum,MAX(0,ABS(_xlpm.new)-_xlpm.MaxDeviation),"
    "_xlpm.excess,MAX(_xlpm.excessNow,_xlpm.excessCum),"
    "_xlpm.correction,IF(_xlpm.excessNow>_xlpm.excessCum,SIGN(_xlpm.noise),"
    "SIGN(_xlpm.new))*CEILING(_xlpm.excess,_xlpm.CorrectionStep),"
    "ROUND(_xlpm.lz+_xlpm.noise-_xlpm.correction,2))"
)

# block 形（墙身测斜）：**本判官不支持** ⇒ 必须报"未覆盖"
BLOCK_FORMULA = (
    "=_xlfn.LET(_xlpm.raw,$I$3+($I$2-$I$3)*RAND(),"
    "_xlpm.cum,$P2+_xlpm.raw,_xlpm.dev,_xlpm.cum-$C2,"
    "_xlpm.over,MAX(0,ABS(_xlpm.dev)-$I$17),"
    "_xlpm.corr,SIGN(_xlpm.dev)*CEILING(_xlpm.over,$I$18),"
    "_xlpm.raw-_xlpm.corr)"
)

UNIT_PARAMS = dict(nmin=-1.6, nmax=0.5, tolcum=19.6, tolnow=5, step=0.5, unit=1000)
WIDE_PARAMS = dict(nmin=-10.0, nmax=10.0, tolcum=19.6, tolnow=5, step=0.5, unit=1000)
FLAT_PARAMS = dict(nmin=-1.3, nmax=1.3, tolcum=9.5, tolnow=5, step=0.5)


def _sign(x: float) -> int:
    return 1 if x > 0 else (-1 if x < 0 else 0)


def _simulate_unit(lz: float, mf: float, noise_mm: float,
                   params: dict) -> tuple[float, float]:
    """按**模板公式**复算某格的落盘值与修正量（模拟 WPS 算完的结果）。"""
    dev = (lz + noise_mm / params["unit"] - mf) * params["unit"]
    ex_now = max(0.0, abs(noise_mm) - params["tolnow"])
    ex_cum = max(0.0, abs(dev) - params["tolcum"])
    excess = max(ex_now, ex_cum)
    corr = 0.0
    if excess > 0:
        s = _sign(noise_mm) if ex_now > ex_cum else _sign(dev)
        corr = s * math.ceil(excess / params["step"] - 1e-9) * params["step"]
    landed = _excel_round(lz + (noise_mm - corr) / params["unit"], 4)
    return landed, corr


def _simulate_flat(lz: float, noise: float, params: dict) -> tuple[float, float]:
    """按**模板公式**复算 flat 形的落盘值与修正量。"""
    new = lz + noise
    ex_now = max(0.0, abs(noise) - params["tolnow"])
    ex_cum = max(0.0, abs(new) - params["tolcum"])
    excess = max(ex_now, ex_cum)
    corr = 0.0
    if excess > 0:
        s = _sign(noise) if ex_now > ex_cum else _sign(new)
        corr = s * math.ceil(excess / params["step"] - 1e-9) * params["step"]
    return _excel_round(lz + noise - corr, 2), corr


def _patch_cached_values(path: Path, values: dict[str, float]) -> None:
    """把**缓存值**写进 xlsx 的 sheet XML（openpyxl 不算公式）。

    等价于"模板算过一次并落盘"，让判官走**真实读回路径**。
    """
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        blobs = {n: zf.read(n) for n in names}
    sheet = "xl/worksheets/sheet1.xml"
    xml = blobs[sheet].decode("utf-8")
    for ref, val in values.items():
        pat = re.compile(r'(<c r="%s"[^>]*>)(.*?)(</c>)' % re.escape(ref), re.S)
        m = pat.search(xml)
        assert m, "找不到单元格 %s" % ref
        inner = re.sub(r"<v>.*?</v>", "", m.group(2), flags=re.S)
        tag = "<v>%r</v>" % float(val)
        if "</f>" in inner:
            inner = inner.replace("</f>", "</f>" + tag)
        else:
            inner = inner + tag
        xml = xml[:m.start()] + m.group(1) + inner + m.group(3) + xml[m.end():]
    blobs[sheet] = xml.encode("utf-8")
    tmp = path.with_suffix(".tmp.xlsx")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for n in names:
            zf.writestr(n, blobs[n])
    shutil.move(str(tmp), str(path))


def _make_unit_book(path: Path, rows: list[dict],
                    extra: dict[str, str] | None = None,
                    params: dict | None = None,
                    mutate=None) -> Path:
    """造一本 unit 形的合成汇总表。

    ``rows`` 每项：``{"lz":…, "mf":…, "landed":…, "noise":…}``；
    ``landed`` 缺省时按模板公式由 ``noise`` 复算。
    ``extra``：额外的公式格（如汇总块）—— 必须在**保存前**写入，
    否则 openpyxl 二次保存会**丢掉缓存值**（公式不算值，缓存值随重存蒸发）。
    ⚠ ``params`` 必须与模拟落盘值所用的参数**一致** —— 公式里的限差参数
    就是判官反解的依据，两者不一致时判官判"不自洽"（那是**正确**行为）。
    ``mutate``：对公式串做最后一道改写（只为造**变体**，如把 ``OFFSET`` 改小写）；
    缓存值仍按模板公式复算 ⇒ 变体若「仍被判定」就说明收紧失效（见 N11 端到端测试）。
    """
    prm = params or UNIT_PARAMS
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "位移表"
    cached: dict[str, float] = {}
    for i, row in enumerate(rows):
        r = i + 2
        f = UNIT_FORMULA.format(r=r, **prm)
        ws["F%d" % r] = mutate(f) if mutate else f
        ws["K%d" % r] = row["mf"]              # 对照值（mf = OFFSET(F,0,5)）
        ws["L%d" % r] = row["lz"]              # 上次值
        landed = row.get("landed")
        if landed is None:
            landed, _corr = _simulate_unit(row["lz"], row["mf"],
                                           row["noise"], prm)
        cached["F%d" % r] = landed
    for ref, formula in (extra or {}).items():
        ws[ref] = formula
    wb.save(str(path))
    _patch_cached_values(path, cached)
    return path


def _make_flat_book(path: Path, rows: list[dict]) -> Path:
    """造一本 flat 形的合成汇总表。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "水平位移表"
    cached: dict[str, float] = {}
    for i, row in enumerate(rows):
        r = i + 2
        ws["G%d" % r] = FLAT_FORMULA.format(r=r, **FLAT_PARAMS)
        ws["L%d" % r] = row["lz"]
        landed = row.get("landed")
        if landed is None:
            landed, _corr = _simulate_flat(row["lz"], row["noise"], FLAT_PARAMS)
        cached["G%d" % r] = landed
    wb.save(str(path))
    _patch_cached_values(path, cached)
    return path


# --------------------------------------------------------------------------- #
# ① 未夹取 ⇒ 自洽 + 反解净变化正确
# --------------------------------------------------------------------------- #

def test_unit_row_without_correction_is_consistent(tmp_path: Path) -> None:
    """未夹取的行：判"自洽"，反解净变化 == 真值。"""
    p = _make_unit_book(tmp_path / "t1.xlsx", [
        {"lz": 6.6287, "mf": 6.6287, "noise": -0.8},
        {"lz": 6.7014, "mf": 6.7014, "noise": 0.2},
    ])
    rep = judge_template_limits(str(p))
    assert rep.error is None
    assert len(rep.judged_sheets) == 1
    sheet = rep.judged_sheets[0]
    assert sheet.rows_judged == 2
    assert sheet.rows_inconsistent == 0
    assert sheet.rows_ambiguous == 0
    # W1-4 变异补测：噪声区间完全落在限差内 ⇒ **没有一行**可能被夹取。
    # 原断言只看 judged/inconsistent，把 `clamp_ratio > 0` 放宽成 `>=` 也照样绿。
    assert sheet.rows_clampable == 0
    assert sheet.max_clamp_ratio == 0.0
    nets = sorted(r.effective_net for r in sheet.rows)
    # ⚠ 反解精度受模板的 ROUND 量化限制：unit 形落盘保留 4 位小数（米）⇒
    #   净变化的分辨率是 0.0001 m = 0.1 mm ⇒ 误差上界 0.05 mm。
    assert nets[0] == pytest.approx(-0.8, abs=0.05)
    assert nets[1] == pytest.approx(0.2, abs=0.05)


def test_flat_shape_is_judged(tmp_path: Path) -> None:
    """flat 形（同单位、无对照列）同样能判。"""
    p = _make_flat_book(tmp_path / "t2.xlsx", [
        {"lz": 7.3342, "noise": -0.99},
        {"lz": 7.5, "noise": 1.1},
    ])
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_judged == 2
    assert sheet.rows_inconsistent == 0
    nets = sorted(r.effective_net for r in sheet.rows)
    # flat 形落盘保留 2 位小数 ⇒ 净变化分辨率 0.01 ⇒ 误差上界 0.005
    assert nets[0] == pytest.approx(-0.99, abs=0.005)
    assert nets[1] == pytest.approx(1.1, abs=0.005)


# --------------------------------------------------------------------------- #
# ②③ 夹取发生 ⇒ 不可判定（**多对一**的实证）
# --------------------------------------------------------------------------- #

def test_clamped_row_is_ambiguous_not_a_fact(tmp_path: Path) -> None:
    """被模板夹取的行 ⇒ 判"不确定"（多假设），**不**谎称"未触发"。

    ⚠ 抽样取 ``-8.4``（不是 ``-8.0``）：``-8.0`` 时修正量恰好落在
    ``CorrectionStep`` 的整数倍边界上，落盘量化区间（±0.05 mm）会**跨过**
    该边界 ⇒ 模板规则在区间内不恒定 ⇒ 候选被排除、结论落回"自洽"。
    取 ``-8.4`` 让规则在量化区间内恒定，才能真正构造出"多假设"。
    """
    lz = mf = 6.6287
    landed, corr = _simulate_unit(lz, mf, -8.4, WIDE_PARAMS)
    assert corr != 0, "本用例的前提就是触发了修正"
    p = _make_unit_book(tmp_path / "t3.xlsx", [
        {"lz": lz, "mf": mf, "landed": landed},
    ], params=WIDE_PARAMS)
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_ambiguous == 1, "夹取行必须落在'不确定'分支"
    assert sheet.rows_judged == 0
    assert sheet.rows[0].hypotheses >= 2


def test_two_histories_same_landed_value_same_verdict(tmp_path: Path) -> None:
    """**两个不同的真实历史**（未夹取 / 已夹取）落到同一个落盘值 ⇒ 判官结论相同。

    这就是"这一轮是否被夹取**不可判定**"的**行为级实证**：
    观测相同 ⇒ 结论必然相同 ⇒ 不可能从落盘值反推事实。
    """
    lz = mf = 6.6287
    landed_clamped, corr = _simulate_unit(lz, mf, -8.4, WIDE_PARAMS)
    assert corr != 0
    # 找一个"未夹取"也能落到同一落盘值的噪声（-4.9：|n| < 本次限差 5 ⇒ 不修正）
    landed_plain, corr_plain = _simulate_unit(lz, mf, -4.9, WIDE_PARAMS)
    assert corr_plain == 0
    assert landed_plain == landed_clamped, "本用例的前提是两个历史落到同一落盘值"

    pa = _make_unit_book(tmp_path / "a.xlsx", [{"lz": lz, "mf": mf,
                                                 "landed": landed_clamped}],
                         params=WIDE_PARAMS)
    pb = _make_unit_book(tmp_path / "b.xlsx", [{"lz": lz, "mf": mf,
                                                 "landed": landed_plain}],
                         params=WIDE_PARAMS)
    va = judge_template_limits(str(pa)).judged_sheets[0].rows[0]
    vb = judge_template_limits(str(pb)).judged_sheets[0].rows[0]
    assert va.status == vb.status
    assert va.hypotheses == vb.hypotheses
    assert va.effective_net == pytest.approx(vb.effective_net, abs=1e-9)


# --------------------------------------------------------------------------- #
# ④ 不自洽 ⇒ 真能判红的那一类
# --------------------------------------------------------------------------- #

def test_tampered_value_is_inconsistent(tmp_path: Path) -> None:
    """落盘值被改成模板公式产生不出的样子 ⇒ 判"不自洽"。"""
    p = _make_unit_book(tmp_path / "t4.xlsx", [
        {"lz": 6.6287, "mf": 6.6287, "landed": 6.6287 + 5.0},
    ])
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_inconsistent == 1
    assert sheet.rows_judged == 0
    assert rep.total_inconsistent == 1


def test_inconsistent_sheet_is_summarised_as_such(tmp_path: Path) -> None:
    """不自洽必须出现在摘要里（不能被读成"没问题"）。"""
    p = _make_unit_book(tmp_path / "t5.xlsx", [
        {"lz": 6.6287, "mf": 6.6287, "landed": 6.6287 + 5.0},
    ])
    text = "\n".join(judge_template_limits(str(p)).summary_lines())
    assert "不自洽" in text


# --------------------------------------------------------------------------- #
# ⑤ 未覆盖形态
# --------------------------------------------------------------------------- #

def test_unsupported_shape_reported_as_uncovered(tmp_path: Path) -> None:
    """block 形（墙身测斜）⇒ 判"未覆盖"，**不是**"已判"。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "墙身测斜"
    ws["H2"] = BLOCK_FORMULA
    p = tmp_path / "t6.xlsx"
    wb.save(str(p))
    rep = judge_template_limits(str(p))
    assert len(rep.judged_sheets) == 0
    assert len(rep.uncovered_sheets) == 1
    assert rep.uncovered_sheets[0].status == "未覆盖"
    text = "\n".join(rep.summary_lines())
    assert "未覆盖" in text
    assert "墙身测斜" in text


def test_summary_mentions_undecidable_correction(tmp_path: Path) -> None:
    """摘要必须写明"是否夹取不可判定"（不许让用户以为验过了）。"""
    p = _make_unit_book(tmp_path / "t7.xlsx", [
        {"lz": 6.6287, "mf": 6.6287, "noise": -0.8},
    ])
    text = "\n".join(judge_template_limits(str(p)).summary_lines())
    assert "不可判定" in text


# --------------------------------------------------------------------------- #
# ⑥ 夹取概率（关于配置的精确事实）
# --------------------------------------------------------------------------- #

def test_clamp_ratio_zero_when_noise_inside_limit() -> None:
    """噪声区间完全落在限差内 ⇒ 夹取概率恰为 0。"""
    spec = parse_limit_spec("位移表", UNIT_FORMULA.format(r=2, **UNIT_PARAMS), 6)
    assert spec is not None
    assert _clamp_ratio(spec, 6.6287, 6.6287) == 0.0


def test_clamp_ratio_positive_when_noise_exceeds_limit() -> None:
    """噪声区间宽于限差 ⇒ 夹取概率 > 0（精确值可复算）。"""
    spec = parse_limit_spec("位移表", UNIT_FORMULA.format(r=2, **WIDE_PARAMS), 6)
    assert spec is not None
    ratio = _clamp_ratio(spec, 6.6287, 6.6287)
    # |n| > 5 的部分占 [-10,10] 的一半 ⇒ 50%
    assert ratio == pytest.approx(0.5, abs=1e-9)


def test_clamp_ratio_reported_per_sheet(tmp_path: Path) -> None:
    """夹取概率必须进摘要（否则等于没判）。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "位移表"
    cached: dict[str, float] = {}
    for i, noise in enumerate((-8.0, 0.2)):
        r = i + 2
        ws["F%d" % r] = UNIT_FORMULA.format(r=r, **WIDE_PARAMS)
        ws["K%d" % r] = 6.6287
        ws["L%d" % r] = 6.6287
        landed, _c = _simulate_unit(6.6287, 6.6287, noise, WIDE_PARAMS)
        cached["F%d" % r] = landed
    p = tmp_path / "t8.xlsx"
    wb.save(str(p))
    _patch_cached_values(p, cached)
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_clampable == 2
    assert sheet.max_clamp_ratio == pytest.approx(0.5, abs=1e-9)
    text = "\n".join(rep.summary_lines())
    assert "夹取" in text


# --------------------------------------------------------------------------- #
# ⑦ 汇总块不得被当成随机格
# --------------------------------------------------------------------------- #

def test_value_on_correction_step_boundary_is_ambiguous(tmp_path: Path) -> None:
    """落盘值正好落在**修正步长边界**上 ⇒ 量化区间内规则不恒定 ⇒ 判"不确定"。

    ⚠ 这里最容易出**假绿**：若只用量化区间的**中点**判一次规则，
    就会草率地判成"自洽"（而真相是模板确实算出了这个值）。
    正确姿态是"**无法定论**"—— 既不说"没问题"，也不说"数据坏了"。
    """
    lz = mf = 6.6287
    landed, corr = _simulate_unit(lz, mf, -8.0, WIDE_PARAMS)
    assert corr != 0
    p = _make_unit_book(tmp_path / "t12.xlsx", [
        {"lz": lz, "mf": mf, "landed": landed},
    ], params=WIDE_PARAMS)
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_ambiguous == 1, "边界值必须落进'不确定'分支"
    assert sheet.rows_judged == 0
    assert sheet.rows_inconsistent == 0, "边界值**不是**'不自洽'（它可能就是模板算出来的）"


def test_narrow_interval_on_step_boundary_is_ambiguous(tmp_path: Path) -> None:
    """**窄**噪声区间 + 落点恰在修正步长边界 ⇒ 判"不确定"（不是"自洽"）。

    ⚠ 这是最容易出假绿的地方：量化区间（±0.05 mm）跨过了 ``CEILING`` 的
    边界 ⇒ 模板规则在区间内**不恒定** ⇒ 唯一候选无法定论。
    若偷懒只取区间**中点**判一次规则，就会得出"自洽"的假结论。
    窄区间保证**只有一个候选** ⇒ 结论差异无处遁形。
    """
    narrow = dict(nmin=-8.1, nmax=-7.9, tolcum=19.6, tolnow=5, step=0.5, unit=1000)
    lz = mf = 6.6287
    landed, corr = _simulate_unit(lz, mf, -8.0, narrow)
    assert corr != 0
    p = _make_unit_book(tmp_path / "t13.xlsx", [
        {"lz": lz, "mf": mf, "landed": landed},
    ], params=narrow)
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_ambiguous == 1, "边界值必须落进'不确定'分支"
    assert sheet.rows_judged == 0, "只取中点会误判成'自洽'（假绿）"
    assert sheet.rows_inconsistent == 0


def test_two_blocks_with_different_params_are_judged_separately(tmp_path: Path) -> None:
    """同表两个 LET 块（参数不同）⇒ **各判各的**，不能只判第一个块。

    真实模板里一张表可能有多块（"单块·点号在A列" 的多块变体），
    各块的限差参数不同 ⇒ 混在一起算夹取概率就是错的。
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "位移表"
    cached: dict[str, float] = {}
    for i, noise in enumerate((-0.8, 0.2)):          # 块 A：窄噪声区间
        r = i + 2
        ws["F%d" % r] = UNIT_FORMULA.format(r=r, **UNIT_PARAMS)
        ws["K%d" % r] = 6.6287
        ws["L%d" % r] = 6.6287
        landed, _c = _simulate_unit(6.6287, 6.6287, noise, UNIT_PARAMS)
        cached["F%d" % r] = landed
    for i, noise in enumerate((-8.4, 0.2)):          # 块 B：宽噪声区间（超限差）
        r = i + 6
        ws["F%d" % r] = UNIT_FORMULA.format(r=r, **WIDE_PARAMS)
        ws["K%d" % r] = 6.6287
        ws["L%d" % r] = 6.6287
        landed, _c = _simulate_unit(6.6287, 6.6287, noise, WIDE_PARAMS)
        cached["F%d" % r] = landed
    p = tmp_path / "t11.xlsx"
    wb.save(str(p))
    _patch_cached_values(p, cached)
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    total = sheet.rows_judged + sheet.rows_ambiguous + sheet.rows_inconsistent
    assert total == 4, "两个块都必须被判定（只判第一个块是错的）"
    assert sheet.max_clamp_ratio == pytest.approx(0.5, abs=1e-9)


def test_summary_block_rows_are_not_judged(tmp_path: Path) -> None:
    """同列下方的派生公式（汇总块）不是随机格 ⇒ 不得计入判定。"""
    p = _make_unit_book(tmp_path / "t9.xlsx", [
        {"lz": 6.6287, "mf": 6.6287, "noise": -0.8},
    ], extra={"F6": "=ROUND((F2-K2)*1000,2)"})
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_judged == 1, "汇总块那一行不得被算作随机格"
    assert sheet.rows_inconsistent == 0


# --------------------------------------------------------------------------- #
# ⑧ 摘要档位跟随开关
# --------------------------------------------------------------------------- #

def test_summary_stage_follows_switch(tmp_path: Path) -> None:
    """档位标记必须跟随开关（关着就不能说"判红"）。"""
    import monitor_tool.core.limit_judge as lj

    p = _make_unit_book(tmp_path / "t10.xlsx", [
        {"lz": 6.6287, "mf": 6.6287, "noise": -0.8},
    ])
    old = lj.LIMIT_JUDGE_JUDGE
    try:
        lj.LIMIT_JUDGE_JUDGE = False
        off = "\n".join(judge_template_limits(str(p)).summary_lines())
        lj.LIMIT_JUDGE_JUDGE = True
        on = "\n".join(judge_template_limits(str(p)).summary_lines())
    finally:
        lj.LIMIT_JUDGE_JUDGE = old
    assert "只报告" in off
    assert "判红" in on
    assert "只报告" not in on


# --------------------------------------------------------------------------- #
# ⑨ 结构性：解析器只认完全理解的形态
# --------------------------------------------------------------------------- #

def test_cum_dimension_correction_is_detected(tmp_path: Path) -> None:
    """**累计维度**（V4）触发修正时，判官照样能反解出修正量。

    构造：让「对照值 mf」明显小于「上次值 lz」⇒ 累计偏差（dev）本就超限差
    ⇒ 模板必然施加修正，且**修正的符号取自 dev**（不是噪声）。
    """
    lz = 6.6287
    mf = 6.0                       # 累计偏差基线 = (lz − mf) × 1000 = 628.7 mm ≫ 限差
    landed, corr = _simulate_unit(lz, mf, -0.8, UNIT_PARAMS)
    assert corr != 0, "本用例的前提就是累计维度触发了修正"
    p = _make_unit_book(tmp_path / "t15.xlsx", [
        {"lz": lz, "mf": mf, "landed": landed},
    ])
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    # 落盘值必须仍能被模板公式产生（自洽或不确定），但**不能**是"不自洽"：
    assert sheet.rows_inconsistent == 0, "累计维度下判官不得误报不自洽"
    assert sheet.rows_judged + sheet.rows_ambiguous == 1


def test_non_random_sheet_is_not_listed(tmp_path: Path) -> None:
    """没有随机公式的表**不进报告**（不是"未覆盖"）。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "天气"
    ws["A1"] = "点号"
    ws["A2"] = 1
    p = tmp_path / "t16.xlsx"
    wb.save(str(p))
    rep = judge_template_limits(str(p))
    assert rep.sheets == []
    assert "未识别到可判的随机表" in "\n".join(rep.summary_lines())


def test_sheet_name_filter_limits_scope(tmp_path: Path) -> None:
    """``sheet_names`` 过滤：只判名单内的表。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "位移表"
    cached: dict[str, float] = {}
    for i, noise in enumerate((-0.8, 0.2)):
        r = i + 2
        ws["F%d" % r] = UNIT_FORMULA.format(r=r, **UNIT_PARAMS)
        ws["K%d" % r] = 6.6287
        ws["L%d" % r] = 6.6287
        landed, _c = _simulate_unit(6.6287, 6.6287, noise, UNIT_PARAMS)
        cached["F%d" % r] = landed
    p = tmp_path / "t17.xlsx"
    wb.save(str(p))
    _patch_cached_values(p, cached)
    assert judge_template_limits(str(p), sheet_names=["位移表"]).judged_sheets
    assert judge_template_limits(str(p), sheet_names=["不存在的表"]).judged_sheets == []


def test_row_with_empty_value_cell_is_skipped(tmp_path: Path) -> None:
    """随机格没有落盘值（空）⇒ 跳过该行，不牵连整表。"""
    p = _make_unit_book(tmp_path / "t18.xlsx", [
        {"lz": 6.6287, "mf": 6.6287, "noise": -0.8},
        {"lz": 6.7014, "mf": 6.7014, "noise": 0.2},
    ])
    wb = openpyxl.load_workbook(str(p))
    ws = wb["位移表"]
    ws["F3"] = None                  # 第二个点没有落盘值
    wb.save(str(p))
    wb.close()
    # ⚠ openpyxl 二次保存会**丢掉缓存值** ⇒ 这里只能验"不判成不自洽"，
    #   落盘值相关的用例请用 _make_unit_book 一次成型。
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0] if rep.judged_sheets else None
    if sheet is not None:
        assert sheet.rows_inconsistent == 0


def test_excel_round_is_half_away_from_zero() -> None:
    """Excel 的 ``ROUND`` 是"四舍五入、**远离零**"。

    ⚠ Python 内建 ``round()`` 是**银行家舍入**（.5 进偶）⇒ 用它复算落盘值
    会在恰好 .5 时差一格，判官会把正常数据判成"不自洽"。
    """
    assert _excel_round(2.5, 0) == 3.0
    assert _excel_round(-2.5, 0) == -3.0
    assert _excel_round(0.125, 2) == 0.13
    assert _excel_round(1.23456, 3) == 1.235


@pytest.mark.parametrize("mutate, why", [
    (lambda f: f.replace("_xlpm.MaxDeviationNow_mm,5,", ""), "缺本次限差"),
    (lambda f: f.replace("_xlpm.CorrectionStep_mm,0.5", "_xlpm.CorrectionStep_mm,0"),
     "修正步长为 0"),
    (lambda f: f.replace("_xlpm.MaxDeviationNow_mm,5", "_xlpm.MaxDeviationNow_mm,-5"),
     "限差为负"),
    (lambda f: f.replace("_xlpm.NoiseMin_mm,-1.6", "_xlpm.NoiseMin_mm,0.5")
                  .replace("_xlpm.NoiseMax_mm,0.5", "_xlpm.NoiseMax_mm,-1.6"),
     "噪声区间反向"),
    (lambda f: f.replace("_xlpm.NoiseMin_mm,-1.6", "_xlpm.NoiseMin_mm,K2"),
     "参数不是字面量"),
    (lambda f: f.replace("_xlpm.Unit_mm,1000", "_xlpm.Unit_mm,0"), "单位为 0"),
    (lambda f: f.replace("_xlpm.dev_mm,(_xlpm.lz+_xlpm.noise_m-_xlpm.mf)*_xlpm.Unit_mm",
                          "_xlpm.dev_mm,_xlpm.lz"), "dev 结构变了"),
    # W1-4 变异补测：**整个 dev 绑定缺失**（不是结构变）—— 变体 bool-011 会把
    # "缺 mf **或** 缺 dev" 翻成 "缺 mf **且** 缺 dev" ⇒ 此处直接 KeyError。
    (lambda f: f.replace("_xlpm.dev_mm,(_xlpm.lz+_xlpm.noise_m-_xlpm.mf)*"
                          "_xlpm.Unit_mm,", ""), "缺 dev 绑定（不得 KeyError）"),
    (lambda f: f.replace("_xlpm.excessNow_mm,MAX(0,ABS(_xlpm.noise_m)*_xlpm.Unit_mm"
                          "-_xlpm.MaxDeviationNow_mm)",
                          "_xlpm.excessNow_mm,MAX(0,ABS(_xlpm.noise_m)-_xlpm.MaxDeviationNow_mm)"),
     "excessNow 结构变了"),
    (lambda f: f.replace("ROUND(_xlpm.lz+_xlpm.noise_m-_xlpm.correction_mm/_xlpm.Unit_mm,4)",
                          "ROUND(_xlpm.lz+_xlpm.noise_m+_xlpm.correction_mm/_xlpm.Unit_mm,4)"),
     "最终表达式结构变了"),
    (lambda f: f.replace("_xlpm.lz,L2", "_xlpm.lz,SUM(L2)"), "上次值不是单元格引用"),
])
def test_parse_rejects_malformed_formulas(mutate, why) -> None:
    """结构对不上的公式一律**解析失败**（不猜、不半懂半猜地判）。"""
    f = mutate(UNIT_FORMULA.format(r=2, **UNIT_PARAMS))
    assert parse_limit_spec("位移表", f, 6) is None, "应当拒绝：%s" % why


def test_judge_reports_error_when_file_missing(tmp_path: Path) -> None:
    """文件读不到 ⇒ 显式报错（不抛、不静默当"没问题"）。"""
    rep = judge_template_limits(str(tmp_path / "不存在.xlsx"))
    assert rep.error is not None
    text = "\n".join(rep.summary_lines())
    assert "未完成" in text and "未验证" in text


def test_judge_reports_error_when_file_is_not_a_workbook(tmp_path: Path) -> None:
    """非工作簿文件 ⇒ 显式报错。"""
    p = tmp_path / "bad.xlsx"
    p.write_bytes(b"not a zip")
    rep = judge_template_limits(str(p))
    assert rep.error is not None


def test_mf_fallback_to_lz_when_counterpart_not_numeric(tmp_path: Path) -> None:
    """``IF(ISNUMBER(OFFSET(...)),OFFSET(...),lz)`` 形态：对照值非数字 ⇒ 退回上次值。

    真实模板的"坑外水位"就是这个写法（首期没有对照值）。
    """
    f = UNIT_FORMULA.format(r=2, **UNIT_PARAMS).replace(
        "_xlpm.mf,OFFSET(F2,0,5)",
        "_xlpm.mf,IF(ISNUMBER(OFFSET(F2,0,5)),OFFSET(F2,0,5),_xlpm.lz)")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "坑外水位"
    ws["F2"] = f
    ws["L2"] = 6.6287                      # 上次值
    ws["K2"] = "（空）"                     # 对照值不是数字 ⇒ 走兜底
    p = tmp_path / "t14.xlsx"
    wb.save(str(p))
    _patch_cached_values(p, {"F2": 6.6287 - 0.0008})
    rep = judge_template_limits(str(p))
    sheet = rep.judged_sheets[0]
    assert sheet.rows_judged == 1, "对照值非数字时必须退回上次值，而不是整表不判"
    assert sheet.rows_inconsistent == 0


def test_clamp_ratio_zero_for_degenerate_interval() -> None:
    """噪声区间退化为一个点 ⇒ 夹取概率按 0 处理（不除零）。"""
    spec = parse_limit_spec("位移表", UNIT_FORMULA.format(
        r=2, **dict(UNIT_PARAMS, nmin=-1.0, nmax=-1.0)), 6)
    assert spec is not None
    assert _clamp_ratio(spec, 6.6287, 6.6287) == 0.0


def test_parse_rejects_unknown_shape() -> None:
    """非 LET / 缺参数 ⇒ 解析失败（不猜）。"""
    assert parse_limit_spec("x", "=SUM(A1:A2)", 6) is None
    assert parse_limit_spec("x", "=A1+B1", 6) is None
    assert parse_limit_spec("x", BLOCK_FORMULA, 8) is None


def test_parse_accepts_production_formulas() -> None:
    """两种生产形态都能解析出限差参数。"""
    spec = parse_limit_spec("位移表", UNIT_FORMULA.format(r=2, **UNIT_PARAMS), 6)
    assert spec is not None
    assert spec.shape == "unit"
    assert spec.noise_min == -1.6 and spec.noise_max == 0.5
    assert spec.tol_now == 5 and spec.tol_cum == 19.6
    assert spec.step == 0.5 and spec.unit == 1000
    assert spec.lz_col == 12 and spec.mf_col == 11
    assert spec.round_digits == 4

    spec2 = parse_limit_spec("水平位移表", FLAT_FORMULA.format(r=2, **FLAT_PARAMS), 7)
    assert spec2 is not None
    assert spec2.shape == "flat"
    assert spec2.noise_min == -1.3 and spec2.noise_max == 1.3
    assert spec2.unit == 1.0 and spec2.round_digits == 2


# --------------------------------------------------------------------------- #
# 【§129 · N11】单元格引用**只认大写** ⇒ 小写形态从「静默错列」变成「明确不判」
# --------------------------------------------------------------------------- #
# 背景：`_RE_OFFSET` / `_RE_ISNUM_OFFSET` 曾带 `re.IGNORECASE`，而 `_RE_REF` 不带
#   ⇒ `offset($f$2,0,5)` 这类小写引用会走到 `col_index("f")` 算出 `102-64 = 38`
#   （正确是 6）⇒ 判官拿着一个**错列号**给出「看起来正常」的结论（比报错更坏）。
#   修法取**收紧识别**，不在 `col_index` 里 `upper()` 归一（那是台账里的修法②，
#   影响面覆盖全部调用方，且会把小写悄悄变成「能判」）⇒ 小写从此解析失败 ⇒
#   该表进「未覆盖」清单，而不是继续产出一个错值。
#   取证（2026-10-29）：仓内 295 份工作簿、大写 `OFFSET(` 49676 次、小写 0 次
#   ⇒ 收紧不影响任何真实模板（台账 N11 留痕）。


def test_n11_uppercase_reference_still_parses_to_the_right_columns() -> None:
    """基线（收紧不能把现网形态一起收紧掉）：大写引用照旧解析且**列号逐字正确**。

    ⚠ 兜底链的退回目标是**已剥掉 `_xlpm.` 前缀**的绑定名（`lz` 而不是 `_xlpm.lz`）
    —— 前缀由 `_let_parts` 处理，直接喂整名会因点号而匹配不上（本轮实测踩过）。
    """
    assert _resolve_ref_col("OFFSET(F2,0,5)", 2) == (11, None)
    assert _parse_mf("IF(ISNUMBER(OFFSET(F2,0,5)),OFFSET(F2,0,5),lz)", 2) == \
        (11, None, True)
    spec = parse_limit_spec("位移表", UNIT_FORMULA.format(r=2, **UNIT_PARAMS), 6)
    assert spec is not None and spec.lz_col == 12 and spec.mf_col == 11


@pytest.mark.parametrize("mutate,why", [
    (lambda f: f.replace("OFFSET(F2,0,5)", "offset(F2,0,5)"), "函数名小写"),
    (lambda f: f.replace("OFFSET(F2,0,5)", "OFFSET(f2,0,5)"),
     "列字母小写（这一支就是算出 38 的那个洞）"),
    (lambda f: f.replace("OFFSET(F2,0,5)", "Offset($f$2,0,5)"), "函数名与列字母都小写"),
    (lambda f: f.replace("OFFSET(F2,0,5)", "offset($F$2,0,5)"), "函数名小写 + 绝对引用"),
])
def test_n11_lowercase_reference_forms_are_not_judged(mutate, why) -> None:
    """小写形态 ⇒ `parse_limit_spec` 返回 None（整表不判），**不是**产出错列号。"""
    f = mutate(UNIT_FORMULA.format(r=2, **UNIT_PARAMS))
    assert parse_limit_spec("位移表", f, 6) is None, "应当不判：%s" % why


def test_n11_lowercase_forms_never_yield_the_wrong_column_38() -> None:
    """直接钉住 N11 的**症状**：任何入口都产不出 38 这个错列号。"""
    for expr in ("offset(F2,0,5)", "offset($f$2,0,5)", "OFFSET(f2,0,5)",
                 "Offset($F$2,0,5)", "if(isnumber(OFFSET(F2,0,5)),"
                                   "OFFSET(F2,0,5),lz)",
                 "IF(ISNUMBER(offset(F2,0,5)),OFFSET(F2,0,5),lz)"):
        assert _resolve_ref_col(expr, 2) is None, "小写引用被吃下了：%s" % expr
        assert _parse_mf(expr, 2) is None, "小写对照值被吃下了：%s" % expr


def test_n11_lowercase_isnumber_fallback_chain_is_not_judged() -> None:
    """`IF(ISNUMBER(OFFSET(...)),OFFSET(...),lz)` 兜底链的小写形态同样不判。

    ⚠ 这一支单独测：它走 `_RE_ISNUM_OFFSET`，与 `_RE_OFFSET` 是**两个正则**——
    只去掉其中一个的 `IGNORECASE` 就是「修了一半」，必须各自咬得住。
    """
    base = UNIT_FORMULA.format(r=2, **UNIT_PARAMS).replace(
        "_xlpm.mf,OFFSET(F2,0,5)",
        "_xlpm.mf,IF(ISNUMBER(OFFSET(F2,0,5)),OFFSET(F2,0,5),_xlpm.lz)")
    assert parse_limit_spec("位移表", base, 6) is not None, "大写兜底链必须仍能判"
    assert parse_limit_spec("位移表",
                            base.replace("OFFSET(F2,0,5)", "offset(f2,0,5)"), 6) is None
    assert _parse_mf("IF(ISNUMBER(offset(F2,0,5)),offset(F2,0,5),lz)", 2) is None
    assert _parse_mf("if(isnumber(OFFSET(F2,0,5)),OFFSET(F2,0,5),lz)", 2) is None


def test_n11_reference_regexes_share_one_case_policy() -> None:
    """三支引用正则**同口径**：都不忽略大小写。

    只改一支（洞还在）或反过来把 `_RE_REF` 也放宽（把「小写不判」变成「小写能判但
    列号由不归一的 `col_index` 算」）都算没修 ⇒ 三条一起钉。
    """
    for name, rx in (("_RE_REF", _RE_REF),
                     ("_RE_OFFSET", _RE_OFFSET),
                     ("_RE_ISNUM_OFFSET", _RE_ISNUM_OFFSET)):
        assert not rx.flags & re.IGNORECASE, "%s 又放宽成忽略大小写了" % name


def test_n11_col_index_still_does_not_normalize_case() -> None:
    """修法落在**识别侧**：`col_index` 保持不归一（`F`→6、`f`→38）。

    若有人在 `col_index` 里加 `upper()`（台账里的修法②），这条必红 ⇒ 强迫「换修法」
    同时改台账与全部调用方判据，不能顺手偷改（影响面：chart_rows / sampling / 判官）。
    """
    assert col_index("F") == 6 and col_index("f") == 38
    assert _resolve_ref_col("l2", 2) is None, "纯引用早就是只认大写的口径"
    assert _resolve_ref_col("L2", 2) == (12, None)


def _n11_as_chain(f: str) -> str:
    """把 ``mf`` 参数换成模板里**真实存在**的兜底链形态（走第二支正则）。

    ⚠ `_RE_OFFSET` 与 `_RE_ISNUM_OFFSET` 是**两个正则** ⇒ 端到端只测前者，等于
    「修了一半」那种改法在产物层没人管（变异实证 M2 就是这么暴露的）。
    """
    return f.replace("_xlpm.mf,OFFSET(F2,0,5)",
                     "_xlpm.mf,IF(ISNUMBER(OFFSET(F2,0,5)),"
                     "OFFSET(F2,0,5),_xlpm.lz)")


#: 三种**生产形态**的小写化各走哪支正则（``(用例 id, 大写基线改写, 小写改写, 走哪支)``）。
#: ⇒ 端到端这条通道对三支收紧的正则**逐个**有判别力。
_N11_E2E_SHAPES = (
    ("offset", lambda f: f,
     lambda f: f.replace("_xlpm.mf,OFFSET(F2,0,5)", "_xlpm.mf,offset($f$2,0,5)"),
     "函数名小写 + 绝对引用 ⇒ `_RE_OFFSET`"),
    ("isnum_chain", _n11_as_chain,
     lambda f: _n11_as_chain(f).replace("OFFSET(F2,0,5)", "offset(f2,0,5)"),
     "兜底链整体小写 ⇒ `_RE_ISNUM_OFFSET`（只修一支就是「修了一半」）"),
    ("plain_ref", lambda f: f,
     lambda f: f.replace("_xlpm.lz,L2,", "_xlpm.lz,l2,"),
     "纯引用小写 ⇒ `_RE_REF`（口径漂移的**反方向**：放宽它 = 小写能判但列号错）"),
)


@pytest.mark.parametrize("sid,base,lower,which", _N11_E2E_SHAPES,
                         ids=[s[0] for s in _N11_E2E_SHAPES])
def test_n11_lowercase_reference_workbook_falls_to_uncovered(
        tmp_path: Path, sid: str, base, lower, which: str) -> None:
    """端到端（判官**入口的产物**）：小写引用的表 ⇒ 判「未覆盖」，三种形态都要。

    ⚠ 为什么不只测 `parse_limit_spec` 返回 None：中间还隔着「表识别 / 随机格定位 /
      汇总」几层 ⇒ 只有**产物级**才证明「解析失败」没被下面几层读成「没问题」。
    ⚠ 每种形态都带**同形态的大写基线**（照旧判出 1 张表）写在同一条测试里 ⇒ 本条
      不是恒真：把 `IGNORECASE` 加回去 ⇒ 小写表会被判（对照值取到 38 那种错列）⇒ 红；
      把识别**整支删掉** ⇒ 大写基线也判不出 ⇒ 同样红（「删判据冒充修好」无处藏）。
    """
    rows = [{"lz": 6.6287, "mf": 6.6287, "noise": -0.8}]
    rep_base = judge_template_limits(str(
        _make_unit_book(tmp_path / ("n11_%s_upper.xlsx" % sid), rows, mutate=base)))
    assert len(rep_base.judged_sheets) == 1, \
        "大写基线（%s）必须照旧判得出（否则本条恒真）" % which

    low = _make_unit_book(tmp_path / ("n11_%s_lower.xlsx" % sid), rows, mutate=lower)
    rep = judge_template_limits(str(low))
    assert rep.judged_sheets == [], "小写引用（%s）必须**不判**，不能产出结论" % which
    assert any(s.status == "未覆盖" for s in rep.uncovered_sheets)
    assert "未覆盖" in "\n".join(rep.summary_lines())


# --------------------------------------------------------------------------- #
# 【2026-10-20】Excel 语义**单一真源**（本判官改为导入 A 层求值器的那份）
# --------------------------------------------------------------------------- #

def test_excel_semantics_come_from_the_single_source():
    """判官的 Excel 语义必须**就是** A 层求值器那一份（同一对象）。

    ⚠ 为什么钉这条：判官与 A 层若各有一份 ROUND/CEILING ⇒ 同一语义两处实现
      ⇒ 两边漂移后可能对**同一格**给出相反结论（切片②接线后必然撞上）。
      ⇒ 这里断言"是同一个对象"（不是"数值相同"）⇒ 任何一方另起一份实现都会红。
    """
    from monitor_tool.core import limit_judge as lj
    from monitor_tool.core import sampling as sp
    assert lj._excel_round is sp.excel_round
    assert lj._excel_ceiling is sp.excel_ceiling
    assert lj._excel_sign is sp.excel_sign


def test_excel_round_matches_wps_on_boundary_values():
    """ROUND 的边界值必须与 WPS 一致（真机对拍实测过的值）。

    ⚠ `-0.325` 的二进制尾数略小 ⇒ 不先做 15 位有效数字规整就会算成 -0.32
      （WPS 给 -0.33）⇒ 这条守卫钉的正是"与 WPS 对齐"这件事本身。
    """
    from monitor_tool.core import limit_judge as lj
    assert lj._excel_round(-0.325, 2) == -0.33
    assert lj._excel_round(2.675, 2) == 2.68
    assert lj._excel_round(2.345, 2) == 2.35
    assert lj._excel_round(1234.5, -2) == 1200.0


def test_excel_ceiling_uses_excel_semantics_without_epsilon():
    """CEILING 必须是 **Excel 原义**（无 -1e-9 保护）⇒ 与 WPS 同一套算术。"""
    from monitor_tool.core import limit_judge as lj
    assert lj._excel_ceiling(0.3, 0.5) == 0.5      # 0.6 → 1 个步长
    assert lj._excel_ceiling(4.0, 1) == 4.0
    assert lj._excel_ceiling(2.0000000001, 1) == 3.0  # Excel 不做"向下修一格"


# --------------------------------------------------------------------------- #
# W1-4 变异补测（2026-10-30）：按 `decision-ops-v1` 变异基线的存活性倒推缺口
# --------------------------------------------------------------------------- #
# 下面每条用例都对应一个**具体变异体**（变体编号见 `tools/_mutation_baseline.json`
# 的 ledger）。它们不是"多测点"，而是把原判官里**唯一**能区分该变异的观测补上。

def test_split_let_minimal_binding_and_malformed_parts() -> None:
    """``_split_let`` 的边界：**最少 3 段**合法，**偶数段**（缺最终表达式）拒绝。

    ⚠ 变体 ``cmp-005``（``len(parts) < 3`` → ``<=``）与 ``bool-003``
      （``or`` → ``and``）都只在这里可区分 —— 真实的畸形 LET 也正是这两种
      （``LET(a,1)`` 少最终式；``LET(a,1,b,2)`` 绑定不成对）。
    """
    assert _split_let("LET(a,1,a+1)") == ({"a": "1"}, "a+1")
    assert _split_let("LET(a,1,b,2)") is None
    assert _split_let("SUM(A1:A2)") is None


@pytest.mark.parametrize("digits, accepted", [(0, True), (8, True), (9, False)])
def test_round_digits_bounds_are_inclusive(digits: int, accepted: bool) -> None:
    """``ROUND`` 位数边界 **0 与 8 都合法**，9 超界 ⇒ 不解析（不猜）。

    ⚠ 变体 ``cmp-030``（``< 0`` → ``<= 0``）与 ``cmp-031``（``> 8`` → ``>= 8``）
      在"恰好在边界上"的模板里会静默改变可判性 ⇒ 必须用边界值钉住。
    """
    f = UNIT_FORMULA.format(r=2, **UNIT_PARAMS).replace(
        "ROUND(_xlpm.lz+_xlpm.noise_m-_xlpm.correction_mm/_xlpm.Unit_mm,4)",
        "ROUND(_xlpm.lz+_xlpm.noise_m-_xlpm.correction_mm/_xlpm.Unit_mm,%d)" % digits)
    spec = parse_limit_spec("位移表", f, 6)
    if accepted:
        assert spec is not None, "位数 %d 应当被接受" % digits
        assert spec.round_digits == digits
    else:
        assert spec is None, "位数 %d 应当被拒绝" % digits


def test_rule_correction_tie_takes_cumulative_sign() -> None:
    """两个维度**并列**时取**累计**符号（模板是严格大于才取本次符号）。

    ⚠ 变体 ``cmp-037``（``excess_now > excess_cum`` → ``>=``）只在"并列"
      这一格可区分：并列时取本次符号会得到 +1.0（正确是 -1.0）。
      ``-18.0 / 7.0`` 这组是本次**严格更大**，钉住正常分支不受牵连。
    """
    spec = parse_limit_spec("水平位移表", FLAT_FORMULA.format(r=2, **FLAT_PARAMS), 7)
    assert spec is not None
    assert spec.shape == "flat"
    assert _rule_correction(spec, -16.5, -16.5, 6.0) == -1.0   # 并列 ⇒ 累计符号
    assert _rule_correction(spec, -18.0, -18.0, 7.0) == 2.0    # 本次严格更大 ⇒ 本次符号


def test_clamp_ratio_unit_shape_uses_counterpart_base() -> None:
    """``unit`` 形的累计偏差基数必须是 ``(lz-mf)*unit``（米→毫米），不是 ``lz``。

    ⚠ 变体 ``cmp-040``（``spec.shape == "unit"`` → ``!=``）会把基数错拿成
      ``lz``（6.65 毫米级）⇒ 夹取概率从 0.77 掉到 0.5 ⇒ 配置事实判错。
    """
    spec = parse_limit_spec("位移表", UNIT_FORMULA.format(r=2, **WIDE_PARAMS), 6)
    assert spec is not None
    # base=(6.65-6.63)*1000=20mm ⇒ 累计补集区间 [-5,-0.4]（4.6mm）⇒ 1-4.6/20
    assert _clamp_ratio(spec, 6.65, 6.63) == pytest.approx(0.77, abs=1e-9)


def test_judge_row_degenerate_interval_is_still_consistent() -> None:
    """噪声区间退化为一个点且净变化**恰落在步长边界**时，仍判"自洽"。

    ⚠ 变体 ``cmp-042``（``if lo > hi`` → ``>=``）只在 ``lo == hi`` 这一格可区分：
      退化区间（NoiseMin == NoiseMax）时唯一候选的窗口**恰好是一个点**
      （``net+c == noise_min``）⇒ 翻成 ``>=`` 会把唯一自洽候选丢掉 ⇒ 误判"不自洽"。
      构造：lz=10、noise≡0、累计限差 9.5 ⇒ 模板修正 0.5、落盘 9.5。
    """
    spec = parse_limit_spec(
        "水平位移表", FLAT_FORMULA.format(r=2, **dict(FLAT_PARAMS, nmin=0.0, nmax=0.0)), 7)
    assert spec is not None and spec.noise_min == spec.noise_max == 0.0
    rv = _judge_row(spec, 10.0, 10.0, 9.5)
    assert rv.status == "自洽", "退化区间下唯一候选不该被丢弃（实际：%s）" % rv.detail
    assert rv.hypotheses == 1
    assert rv.effective_net == pytest.approx(-0.5, abs=1e-12)


def test_sheet_without_cached_values_is_marked_undecidable(tmp_path: Path) -> None:
    """有公式但**没有缓存值** ⇒ 整表标"不可判"，不得留成"已判 / 0 行"。

    ⚠ 变体 ``cmp-057`` 会把"三计数全 0"的条件翻掉 ⇒ 表停在"已判"，
      摘要就会把"一格都没读到"说成"判过了"（这正是本仓反复在治的假绿形态）。
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "位移表"
    ws["F2"] = UNIT_FORMULA.format(r=2, **UNIT_PARAMS)
    ws["K2"] = 6.6287
    ws["L2"] = 6.6287
    p = tmp_path / "no_cache.xlsx"
    wb.save(str(p))
    rep = judge_template_limits(str(p))
    assert rep.error is None
    assert rep.judged_sheets == []
    assert [s.status for s in rep.sheets] == ["不可判"]
    text = "\n".join(rep.summary_lines())
    assert "未覆盖" in text and "没有读到可判的数值行" in text


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 删掉这段 = 门禁静默失效。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
