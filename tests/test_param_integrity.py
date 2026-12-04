"""参数完整性守卫（TM-01a / TM-01b / TM-19）—— 「面板承诺的参数是否真的生效」。

来源：2026-10-17 工程保障团队审计（Tessa v6 判据冻结 / Cody 补丁），针对用户问题
「面板改每表限差与上下限后，运行后续步骤是否完美落实」。

三条判据互不替代（各自能抓对方抓不到的）：
  TM-01a 可达性 —— 参数是否沿引用链走到最终表达式（抓"死参数"）；
  TM-01b 形态   —— 公式里是否还有**同语义硬编码字面量**（抓"半参数化"，如限差参数化了
                  但修正步长仍写死 `CEILING(..,0.5)`）；
  TM-19  zone   —— **零变更重跑**后噪声区间必须不变（抓读侧与写侧口径不一致导致的
                   "用户什么都没改、数据却被平移"）。

⚠ TM-19 **必须用独立解析器**，不能复用 `_read_random_values`：
   后者正是被测对象之一，复用它会"同源自洽"——输入错、读回也错、比较相等 ⇒ 绿。
   这是"守卫与被测代码共享盲区"的第二次发作（第一次是 `_read_random_values`
   三份正则只修了两份）。

数据来源：`data/templates/模板.xlsm`（生产模板，10 张可参数化表）与
`data/汇总表.xlsm`（旧代遗留，未归一）。二者都**不入仓**，缺失时显式 skip。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from monitor_tool.core import param_shape  # noqa: E402
from monitor_tool.core.random_inject import (  # noqa: E402
    _apply_random_values_openpyxl,
    _detect_let_suffix,
    param_reachability,
)

TPL_PROD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
# ⚠ **必须是"未归一（偏移项 >= 2）"的样本**，否则 TM-19 会绿着而失去判别力。
# 2026-10-17 现场勘查后已把在用模板 `data/汇总表.xlsm` 归一为单偏移，
# 故这里指向专门保留的快照 `legacy_双偏移.xlsm`（污染态，`RAND()*(1.3--1.3)+-1.3+-1.3`）。
# 用例内还有一道前置断言把该性质**绑定到断言码**里 —— 不依赖"记得先做哪一步"。
TPL_LEGACY = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "legacy_双偏移.xlsm")
FIXTURE = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "随机注入等价夹具.xlsm")

LET_TOKENS = ["NoiseMin", "NoiseMax", "MaxDeviation", "MaxDeviationNow", "CorrectionStep"]


# ── 独立解析器（**不复用** random_inject 的读侧实现）──────────────────────
_RE_RAND = re.compile(
    r"RAND\(\)\*\s*\(\s*(-?[\d.]+)\s*-\s*(-?[\d.]+)\s*\)((?:\s*[+-]\s*-?[\d.]+)*)")


def zone_of(formula: str) -> tuple[float, float, int] | None:
    """独立解析 `RAND()*(a-b)+c1+c2...` 的取值区间 → (lo, hi, 偏移项个数)。

    刻意自己实现（含"累积**全部**偏移项"），因为 TM-19 要检验的正是读侧有没有漏项。
    """
    m = _RE_RAND.search(formula or "")
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    terms = re.findall(r"[+-]\s*-?[\d.]+", m.group(3) or "")
    c = 0.0
    for t in terms:
        c += float(t.replace(" ", "").replace("+-", "-").replace("++", "+"))
    lo, hi = sorted((c, c + (a - b)))
    return lo, hi, len(terms)


def _first_rand_formula(ws) -> str | None:
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row or 0, 40)):
        for cell in row:
            if isinstance(cell.value, str) and "RAND" in cell.value:
                return cell.value
    return None


# ── TM-01a：参数可达性 ────────────────────────────────────────────────────
def _reach_all(ws) -> tuple[bool, dict]:
    f = _first_rand_formula(ws)
    if not f:
        return False, {}
    suffix = _detect_let_suffix(f)
    return True, param_reachability(f, [t + suffix for t in LET_TOKENS])


@pytest.mark.skipif(not os.path.isfile(TPL_PROD), reason="生产模板不在场（data/ 不入仓）")
def test_tm01a_production_template_all_params_reachable():
    """生产模板的 6 张 let 表：四个参数（含限差/步长）都必须可达。

    这是"面板承诺了就一定生效"的正向证据。实测 6/6 全可达。
    """
    wb = openpyxl.load_workbook(TPL_PROD, read_only=False)
    try:
        from monitor_tool.core.random_inject import _resolve_spec

        checked, bad = [], []
        for name in wb.sheetnames:
            # ⚠ 必须按 kind 过滤：只有 let 表才有这 4 个命名参数；
            #   block（墙身测斜）/inline（轴力/应力）用的是别的参数集，
            #   拿 let 的 token 去问它们必然"全不可达"——那是判据用错表，不是缺陷。
            spec, _anchor, _f = _resolve_spec(name, wb)
            if not spec or spec.get("kind") != "let":
                continue
            ok, res = _reach_all(wb[name])
            if not ok:
                continue
            checked.append(name)
            miss = [k for k, v in res.items() if not v]
            if miss:
                bad.append((name, miss))
        assert checked, "未找到任何 let 表"
        assert not bad, "以下 let 表存在**不可达**参数（面板承诺了但公式不用）：%s" % bad
    finally:
        wb.close()


@pytest.mark.skipif(not os.path.isfile(FIXTURE), reason="等价夹具不在场")
def test_tm01a_detects_dead_params_in_equiv_fixture():
    """判别力：等价夹具的 let 表把 MaxDeviation/CorrectionStep 写成死参数，必须判红。

    该夹具的公式体只有 `RAND()*(NoiseMax-NoiseMin)+NoiseMin` —— 若这条用例变绿，
    说明可达性检查退化成"出现过就算"，那它就抓不到任何东西了。
    """
    wb = openpyxl.load_workbook(FIXTURE)
    try:
        ok, res = _reach_all(wb["竖向位移A"])
        assert ok, "夹具 let 表应有 RAND 公式"
        assert res["NoiseMin"] and res["NoiseMax"], "噪声上下限应可达"
        assert not res["MaxDeviation"], "MaxDeviation 是死参数，必须判为不可达"
        assert not res["CorrectionStep"], "CorrectionStep 是死参数，必须判为不可达"
    finally:
        wb.close()


def test_tm01a_catches_param_referenced_only_by_dead_variable():
    """判别力（第三档）：A 只被死变量 B 引用 ⇒ 不可达。

    这是"出现次数 >= 2"判别据抓不到、而可达性能抓到的形态。
    """
    f = ("=LET(NoiseMin,-1,NoiseMax,1,MaxDeviation,20,CorrectionStep,0.5,"
         "dead1,MaxDeviation*2,dead2,dead1+1,RAND()*(NoiseMax-NoiseMin)+NoiseMin)")
    res = param_reachability(f, LET_TOKENS)
    assert res["NoiseMin"] and res["NoiseMax"]
    assert not res["MaxDeviation"], "只被死变量引用的参数必须判不可达"
    assert not res["CorrectionStep"]


# ── 生成物禁科学计数法（一处覆盖三个格式化器）──────────────────────────
_RE_SCI = re.compile(r"[0-9][eE][-+]?[0-9]")


def test_no_scientific_notation_in_generated_formulas():
    """🔴 写入生成物里**不得出现科学计数法**（如 `1e-05`）。

    为什么用"输出形态"而不是"每个格式化器各写一条"：参数格式化在库里是**三处独立实现**
    （`_fmt_num` 管 let/block、`_plan_inline_writes` 的 `:g` 管 inline、读侧数值正则），
    2026-10-17 实测证明它们会各自演化 —— 我修了前两处、**漏了 inline 的 `:g`**，
    生成 `RAND()*(2e-05-1e-05)+1e-05`；用户随后改值会得到 `0.5e-07` 这类
    **不可恢复**的损坏（`1e-07` 读回 1.0，放大 1e7 倍）。

    断言"输出里没有指数形式"使三个实现**同时**被覆盖，新增格式化路径也自动受约束。
    """
    from monitor_tool.core.random_inject import _fmt_num, _plan_inline_writes

    class _C:
        def __init__(self, coord, value):
            self.coordinate, self.value = coord, value

    # ① 数值格式化器
    for v in (1e-05, 1e-07, 1e-13, 2.5e-06, -1e-05, 0.5, -1.6, 19.6):
        s = _fmt_num(v)
        assert not _RE_SCI.search(s), "_fmt_num(%r) 产出科学计数法：%r" % (v, s)

    # ② inline 公式生成器（第三处独立实现）
    spec = {"kind": "inline",
            "params": [("min", "扰动下限", -10, "float"), ("max", "扰动上限", 10, "float")]}
    plan = _plan_inline_writes("S", spec, {"min": 1e-05, "max": 2e-05},
                               [_C("X0", "=RAND()*(1--1)+-1")])
    assert plan, "inline 计划应为空则本用例无效"
    assert not _RE_SCI.search(plan[0][2]), "inline 生成物含科学计数法：%r" % plan[0][2]



@pytest.mark.skipif(not os.path.isfile(TPL_LEGACY), reason="旧代模板不在场")
def test_tm19_zero_change_rerun_keeps_noise_zone():
    """**不改任何参数**、只按面板预填值写一遍，噪声区间必须不变。

    旧代模板 `data/汇总表.xlsm` 的噪声项是未归一的 `RAND()*(1.3--1.3)+-1.3+-1.3`
    （真实区间 [-2.6, 0]）。修复前：读侧只吃第一个偏移项 ⇒ 面板显示 [-1.3, 1.3]
    ⇒ 写侧归一后区间变成 [-1.3, 1.3] ⇒ **用户什么都没改，分布就整体平移 +1.3**。

    判据分两档（Tessa v5 纠正：不能断言文本逐字相等，规范化本来就会改文本）：
      · 数值：zone 前后相等；
      · 形态：写后偏移项收敛为 1 个（规范化到位）。
    """
    tmp = tempfile.mkdtemp(prefix="_tm19_")
    dst = os.path.join(tmp, "汇总表_legacy.xlsm")
    shutil.copy2(TPL_LEGACY, dst)

    wb = openpyxl.load_workbook(dst)
    try:
        ws = wb["水平位移"]
        f0 = _first_rand_formula(ws)
        assert f0, "旧代模板应有 RAND 公式"
        z0 = zone_of(f0)
        assert z0 is not None
        # 🔴 前置条件必须**绑定在断言码里**：样本若不是"未归一"（偏移项 >= 2），
        # 本用例会因"输入本来就规范"而恒真通过 —— 那时它既不报错也测不出任何东西。
        assert z0[2] >= 2, (
            "TM-19 样本必须含多个偏移项（未归一），实际 %d 项 —— 样本已归一，"
            "本用例失去判别力。请改用 legacy_双偏移.xlsm 或重新构造污染样本。" % z0[2])
    finally:
        wb.close()

    # 模拟"面板预填 → 用户不改 → 运行"：用与面板同源的读侧值回写
    from monitor_tool.core.random_inject import _read_random_values
    cur = _read_random_values(openpyxl.load_workbook(dst))["水平位移"]
    _apply_random_values_openpyxl(dst, {"水平位移": dict(cur)})

    wb2 = openpyxl.load_workbook(dst)
    try:
        z1 = zone_of(_first_rand_formula(wb2["水平位移"]))
    finally:
        wb2.close()

    assert z1 is not None
    assert abs(z1[0] - z0[0]) < 1e-9 and abs(z1[1] - z0[1]) < 1e-9, (
        "零变更重跑改变了噪声区间：%s → %s（写侧归一与读侧口径不一致）" % (z0[:2], z1[:2]))
    assert z1[2] == 1, "写后偏移项应收敛为 1 个，实得 %d" % z1[2]


# ═══════════════════════════════════════════════════════════════════════════
# 双维度完整性（2026-10-17 用户口径）
#
# 「本次变化量」= 本次 − 上次；「累计变化量」= 本次 − 初始。两者计算口径不同，
# **不能用一个限差同时表达**：单期限差抓不住缓慢累积（每期都合格但累计早就超了），
# 累计限差抓不住单期突变（累计正常但本期一步跳到位）。
#
# 口径分工（用户明确指定）：
#   6 张 let + 墙身测斜(block) → **两个维度都要有**
#   支撑轴力 / 水压力 / 地墙应力(inline) → **只有本次变化量限差**
#
# 🔴 这些用例守的是"面板上那个框改了到底有没有用"，所以判据一律落在
#    **消费者是否可达**（param_reachability / 公式引用），不是"参数名出现过"。
# ═══════════════════════════════════════════════════════════════════════════

DUAL_DIM_LET = ["地表垂直位移", "墙顶垂直位移", "立柱垂直位移",
                "坑外水位", "墙顶水平位移", "立柱水平位移"]
DUAL_DIM_BLOCK = ["墙身测斜"]
NOW_ONLY_INLINE = ["支撑轴力", "水压力", "地墙应力"]


@pytest.mark.skipif(not os.path.isfile(TPL_PROD), reason="生产模板不在场（data/ 不入仓）")
def test_dimensions_let_tables_declare_and_consume_both():
    """6 张 let 表：本次 / 累计两个限差都必须**可达**（不是"出现"）。

    判别力：把公式里 `MaxDeviationNow` 的定义删掉（或把 excessNow 分支删掉）
    → `now` 变 False → 本用例判红。
    """
    from monitor_tool.core.random_inject import template_dimensions

    wb = openpyxl.load_workbook(TPL_PROD, read_only=False)
    try:
        dims = template_dimensions(wb)
        missing = [(s, dims.get(s)) for s in DUAL_DIM_LET
                   if not (dims.get(s, {}).get("now") and dims.get(s, {}).get("cum"))]
        assert not missing, (
            "以下 let 表缺少某个限差维度（面板会显示但改了不生效）：%s" % missing)
    finally:
        wb.close()


@pytest.mark.skipif(not os.path.isfile(TPL_PROD), reason="生产模板不在场（data/ 不入仓）")
def test_dimensions_block_table_has_both():
    """墙身测斜：本次区间（I2/I3）与累计限差（I17）都必须被 H 列公式引用。"""
    from monitor_tool.core.random_inject import template_dimensions

    wb = openpyxl.load_workbook(TPL_PROD, read_only=False)
    try:
        dims = template_dimensions(wb)
        for s in DUAL_DIM_BLOCK:
            d = dims.get(s, {})
            assert d.get("now"), "%s 缺少本次变化量维度（H 公式不引用 I2/I3）" % s
            assert d.get("cum"), "%s 缺少累计变化量维度（H 公式不引用 I17）" % s
    finally:
        wb.close()


@pytest.mark.skipif(not os.path.isfile(TPL_PROD), reason="生产模板不在场（data/ 不入仓）")
def test_dimensions_inline_tables_are_now_only():
    """inline 三表**只能**有本次变化量限差；出现累计限差即为口径错误。

    业务依据：应力/压力类只看单期应力变化，不设累计限差（用户明确指定）。
    """
    from monitor_tool.core.random_inject import template_dimensions

    wb = openpyxl.load_workbook(TPL_PROD, read_only=False)
    try:
        dims = template_dimensions(wb)
        for s in NOW_ONLY_INLINE:
            d = dims.get(s, {})
            assert d.get("now"), "%s 应有本次变化量限差" % s
            assert not d.get("cum"), (
                "%s 不应有累计变化量限差（inline 类只有本次维度），实得 %s" % (s, d))
    finally:
        wb.close()


def test_dimensions_single_dimension_template_is_detected():
    """判别力 + 兼容性：**单维度老模板**必须被识别为 `cum-only`，不能当成双维度。

    这条守的是"用户手上的历史模板"：它们的公式里没有 `MaxDeviationNow`，
    面板若照样显示该字段，用户改了不会生效。检测必须能区分，界面才能如实提示。

    样本用内存构造（不依赖仓内是否有老模板文件）。
    """
    from monitor_tool.core.random_inject import template_dimensions

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "旧表"
    ws["A1"] = "点号"
    ws["A2"] = "QD01"
    # 单维度公式：只有 MaxDeviation，没有 MaxDeviationNow（升级前的形态）
    ws["B2"] = ("=_xlfn.LET(_xlpm.NoiseMin,-1.3,_xlpm.NoiseMax,1.3,"
                "_xlpm.MaxDeviation,9.5,_xlpm.CorrectionStep,0.5,"
                "_xlpm.lz,L2,_xlpm.noise,RAND()*(_xlpm.NoiseMax-_xlpm.NoiseMin)"
                "+_xlpm.NoiseMin,_xlpm.new,_xlpm.lz+_xlpm.noise,"
                "_xlpm.excess,MAX(0,ABS(_xlpm.new)-_xlpm.MaxDeviation),"
                "_xlpm.correction,SIGN(_xlpm.new)*CEILING(_xlpm.excess,"
                "_xlpm.CorrectionStep),ROUND(_xlpm.lz+_xlpm.noise-_xlpm.correction,2))")
    try:
        dims = template_dimensions(wb)
        d = dims.get("旧表")
        assert d is not None, "旧模板未被识别为可参数化表：%s" % dims
        assert d["cum"] is True, "旧模板的 MaxDeviation（累计）应可达"
        assert d["now"] is False, "旧模板不应被误判为支持本次变化量限差"
    finally:
        wb.close()


@pytest.mark.skipif(not os.path.isfile(TPL_PROD), reason="生产模板不在场（data/ 不入仓）")
def test_dimensions_let_excess_compares_both_limits():
    """形态判据：`excessNow` 与 `excessCum` 两个分支必须**各自**引用对应限差。

    可达性只能证明两个参数都被引用过；若写成
    `excess, MAX(0, ABS(new)-MaxDeviation)` 而把 Now 用在别处（例如只用于显示），
    可达性仍然绿。这里直接锁**分支与参数的对应关系**：

        excessNow 的表达式必须含 MaxDeviationNow
        excessCum 的表达式必须含 MaxDeviation（且不能是 Now 那个）

    ⚠ 第一版用正则匹配 `ABS(..)-token`，但 A 类实际是
      `ABS(noise_m)*Unit_mm-MaxDeviationNow_mm`（多一个乘因子），
      且 token 带 `_xlpm.` 前缀 —— 正则两条分支都判 False，属**判据误伤**。
      改用 LET 切分后按变量对取值，与公式形态解耦。
    """
    from monitor_tool.core.random_inject import _detect_let_suffix, _let_parts

    wb = openpyxl.load_workbook(TPL_PROD, read_only=False)
    try:
        bad = []
        for s in DUAL_DIM_LET:
            f = _first_rand_formula(wb[s])
            if not f:
                bad.append((s, "无 RAND 公式"))
                continue
            suf = _detect_let_suffix(f)
            parts = _let_parts(f)
            pairs = dict(zip(parts[0:-1:2], parts[1:-1:2]))
            now_expr = pairs.get("excessNow" + suf, "")
            cum_expr = pairs.get("excessCum" + suf, "")
            now_ok = ("MaxDeviationNow" + suf) in now_expr
            cum_ok = (("MaxDeviation" + suf) in cum_expr
                      and ("MaxDeviationNow" + suf) not in cum_expr)
            if not (now_expr and cum_expr and now_ok and cum_ok):
                bad.append((s, {"now_expr": now_expr[:60], "cum_expr": cum_expr[:60],
                                "now_ok": now_ok, "cum_ok": cum_ok}))
        assert not bad, "以下 let 表的两个 excess 分支与限差不匹配：%s" % bad
    finally:
        wb.close()


# ── 墙身测斜峰值项：必须是"高斯衰减"，不能是指数增长 ──────────────────────
#
# Excel/WPS 中**一元负号优先级高于幂运算**：`-x^2` 解析为 `(-x)^2 = x^2`（正数）。
# 于是模板写作 `EXP(-((B2-$I$8)/$I$10)^2)` 时，实际算的是 `EXP(+((B-峰深)/半宽)^2)`
# —— 越远离峰值越大，与"高斯峰"的意图完全相反。
#
# 实测（修复前，峰1深度 12、半宽 6、幅度 0.8）：
#     深度  1（距峰 11）→ H = 23.06      ← 被放大 29 倍
#     深度 12（峰顶）    → H = 0.80
# 修复后（负号改为作用于 `^2` 的结果，即 `EXP(-(((B2-$I$8)/$I$10)^2))`）：
#     深度  1 → 0.0278；深度 12 → 0.8000（峰值不变，远处正确衰减）
_BAD_GAUSS = re.compile(r"EXP\(-\(\((?:B\d+)-\$I\$\d+\)/\$I\$\d+\)\^2\)")
_GOOD_GAUSS = re.compile(r"EXP\(-\(\(\((?:B\d+)-\$I\$\d+\)/\$I\$\d+\)\^2\)\)")


@pytest.mark.skipif(not os.path.isfile(TPL_PROD), reason="生产模板不在场（data/ 不入仓）")
def test_block_peak_is_gaussian_decay_not_growth():
    """墙身测斜的峰值项不得是"越远越大"的伪高斯。

    判据落在**公式形态**：旧写法把 `-` 放在 `^2` 之外（负号被幂运算吞掉），
    正解必须让负号作用在 `^2` 的结果上（多一层括号）。
    """
    wb = openpyxl.load_workbook(TPL_PROD, read_only=False)
    try:
        ws = wb["墙身测斜"]
        bad_rows, good_rows = [], 0
        for r in range(2, ws.max_row + 1):
            f = ws["H%d" % r].value
            if not isinstance(f, str) or "EXP" not in f:
                continue
            if _BAD_GAUSS.search(f):
                bad_rows.append(r)
            elif _GOOD_GAUSS.search(f):
                good_rows += 1
        assert not bad_rows, (
            "以下行的峰值项是**指数增长**（- 写在 ^2 之外，被幂运算吞掉符号）：%s%s"
            % (bad_rows[:5], " …" if len(bad_rows) > 5 else ""))
        assert good_rows, "未找到已修正的高斯衰减形态（公式结构可能又变了）"
    finally:
        wb.close()


def test_gauss_pattern_judges_forms_correctly():
    """判别力：判据本身必须能区分两种形态（否则就是恒真断言）。"""
    old = "=IF($I$5=1,$I$9*$I$7*IF(AND($I$5>0,ISNUMBER(B2)),EXP(-((B2-$I$8)/$I$10)^2),0),0)"
    new = "=IF($I$5=1,$I$9*$I$7*IF(AND($I$5>0,ISNUMBER(B2)),EXP(-(((B2-$I$8)/$I$10)^2)),0),0)"
    assert _BAD_GAUSS.search(old), "旧形态必须被判为坏"
    assert not _GOOD_GAUSS.search(old), "旧形态不得被判为好"
    assert _GOOD_GAUSS.search(new), "新形态必须被判为好"
    assert not _BAD_GAUSS.search(new), "新形态不得被判为坏"





# --------------------------------------------------------------------------- #
# 【§481 · G-4②】TM-01b 形态判据：抓"半参数化"
# --------------------------------------------------------------------------- #
# 真模板 6 张 LET 表全部参数化（RAND()*(_xlpm.NoiseMax-_xlpm.NoiseMin)、
# CEILING(_xlpm.excess,_xlpm.CorrectionStep)）⇒ 判据必须一条都不报；
# 专门保留的污染快照四种形态全中。两份都不入库，读不到时显式 skip。
def test_tm01b_production_template_has_no_half_parameterized_formula():
    if not os.path.exists(TPL_PROD):
        pytest.skip("生产模板不入库（data/），本机缺失")
    wb = openpyxl.load_workbook(TPL_PROD, keep_vba=True)
    try:
        bad = []
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and param_shape.half_parameterized(cell.value):
                        bad.append((ws.title, cell.coordinate))
    finally:
        wb.close()
    assert bad == [], "在用模板不应有半参数化公式（命中 %s）" % bad[:5]


def test_tm01b_legacy_fixture_hits_all_four_shapes():
    if not os.path.exists(TPL_LEGACY):
        pytest.skip("污染快照不入库（data/），本机缺失")
    wb = openpyxl.load_workbook(TPL_LEGACY, keep_vba=True)
    try:
        found = set()
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str):
                        found.update(param_shape.half_parameterized(cell.value))
    finally:
        wb.close()
    assert found == {"A1", "A2", "A3", "LIM"}, found


def test_tm01b_whole_argument_and_strip():
    """"整段实参为单元" + `strip()`：嵌套 IF/AND 里的另一段数字不许串到本绑定。"""
    formula = (
        "=_xlfn.LET(_xlpm.noise , IF(AND(1>0,2>1), RAND()*0.8-0.5, 0), "
        "_xlpm.steps , IF(ABS(_xlpm.new)>9.6,CEILING((ABS(_xlpm.new)-9.6)/0.5,1),0), "
        "_xlpm.out , _xlpm.new - _xlpm.steps)")
    assert param_shape.half_parameterized(formula) == ["A1", "A2", "A3", "LIM"]
    msg = param_shape.shape_message(formula)
    assert "/0.5" in msg, "步长必须点名真正的 /0.5，不是 CEILING 第二实参的 1"


def test_tm01b_full_parameterization_reports_nothing():
    """真模板的口径：RAND 两端与 CEILING 步长都引用绑定 ⇒ 不报。"""
    formula = (
        "=_xlfn.LET(_xlpm.NoiseMin,-1.3,_xlpm.NoiseMax,1.3,"
        "_xlpm.CorrectionStep,0.5,_xlpm.noise,RAND()*(_xlpm.NoiseMax-_xlpm.NoiseMin)"
        "+_xlpm.NoiseMin,_xlpm.excess,ABS(_xlpm.noise)-_xlpm.NoiseMin,"
        "_xlpm.correction,CEILING(_xlpm.excess,_xlpm.CorrectionStep))")
    assert param_shape.half_parameterized(formula) == []


def test_tm01b_no_binding_is_not_a_half_form():
    """一条 `_xlpm.` 绑定都没有 ⇒ 属"全硬编码"，不是半参数化（调用方自己记不适用）。"""
    assert param_shape.half_parameterized("=RAND()*0.8-0.5+CEILING(ABS(B2)-9.6,0.5)") == []


# 【§496】下面六条来自把 `param_shape` 纳入算子级变异（24 个变异体，首跑 20/24）：
#   每条都对应一个**真实的判据空洞**，不是为凑分补的边角。
def test_tm01b_hybrid_step_reports_the_literal_divisor():
    """只改一半的形态必须报：第二实参接了参数、除数仍写死 `/0.5`。

    旧实现"body 里出现 `_xlpm.CorrectionStep` 就 return None"⇒ 这一族被静默放过，
    而 TM-01b 的原始口径正是"同语义一边接参数、一边仍写死"。
    """
    formula = ("=_xlfn.LET(_xlpm.new,0.3,_xlpm.c,"
               "CEILING((ABS(_xlpm.new)-9.6)/0.5,_xlpm.CorrectionStep_mm))")
    assert param_shape.half_parameterized(formula) == ["LIM"]
    assert "/0.5" in param_shape.shape_message(formula)


def test_tm01b_literal_step_slot_with_parameterized_upper_bound():
    """参数用在**上限位**、步长位仍是裸数 ⇒ 必须报步长（不能因 body 里有 `_xlpm.` 就放过）。

    实测形态：`CEILING(_xlpm.CorrectionStep_mm*2,0.5)` —— 步长位 `0.5` 写死。
    """
    formula = "=_xlfn.LET(_xlpm.c,CEILING(_xlpm.CorrectionStep_mm*2,0.5),_xlpm.c)"
    assert param_shape.half_parameterized(formula) == ["LIM"]
    msg = param_shape.shape_message(formula)
    assert "0.5" in msg, "必须点名写死的 0.5，不能只报形态代码"


def test_tm01b_no_leading_equals_is_still_parsed():
    """不带 `=`（调用方已剥离）也要能切：`start < 0` 与 `<= 0` 的差别只在这一格。"""
    assert param_shape.half_parameterized("LET(_xlpm.n,RAND()*0.8-0.5,_xlpm.n)") == ["A1", "A2"]


def test_tm01b_unbalanced_formula_does_not_raise():
    """括号不配对（客户模板里的残句）⇒ 按"不适用"返回空，**不许抛异常**打断整次预检。"""
    assert param_shape.let_arguments("=_xlfn.LET(_xlpm.a,1") == []
    assert param_shape.half_parameterized("=_xlfn.LET(_xlpm.a,1") == []


def test_tm01b_non_string_cell_is_not_applicable():
    """格值可能是数字 / None / 布尔（openpyxl）⇒ 必须先判类型，不能直接对它做 `in`。"""
    for value in (None, 3.5, True, ["=LET(_xlpm.a,1)"]):
        assert param_shape.let_arguments(value) == []
        assert param_shape.half_parameterized(value) == []


def test_tm01b_single_argument_ceiling_uses_whole_body_as_step_slot():
    """只有一段实参时（非标准写法）把整段当步长位判 —— 分支边界必须有人取。"""
    assert param_shape.half_parameterized("=_xlfn.LET(_xlpm.x,CEILING(0.5),_xlpm.x)") == ["LIM"]


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
