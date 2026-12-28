# -*- coding: utf-8 -*-
"""双限差**判据**的 CPU 级守卫（`verify_dual_tolerance_live.judge_limits`）。

为什么要有这一层（2026-10-23 · §91 轮）
--------------------------------------
真机套件 `verify_dual_tolerance_live` 的判据原先是"某列是否存在 |值| > 阈值的样本"
⇒ **概率性**（实测批次 2/4 概率性判红：失败时累计 max 恰好 0.500、阈值 0.52）。
⇒ §91 轮把判据换成**确定性**版本：**退化噪声** ⇒ 两次运行的落盘值**逐行可比**
⇒ ⇒ "两个限差各作用在各自的列上"可被**跨配置逐行差异**直接证明。

⇒ 但判据住在**真机套件**里 ⇒ 只有真机才能验 ⇒ 一次判据写错要等一整轮真机批次
⇒ ⇒ 故把判据抽成**纯函数**（不碰 WPS、不碰磁盘）⇒ 本守卫在主套件里就能
**逐条**验它的判别力。

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 正常数据 ⇒ 通过
  ② A 的「本次列」有一行未被夹 ⇒ 判红（本次限差没作用在本次列）
  ③ B 的「累计列」有一行未被夹 ⇒ 判红（累计限差没作用在累计列）
  ④ 跨配置该列**完全相同** ⇒ 判红（该限差没作用在该列上）
     ⚠ 只在**退化噪声**下成立：噪声确定 ⇒ 两次运行逐行可比 ⇒ 差异行数确定
     ⇒ 真实运行里"完全相同"确实意味着"限差没起作用"，不是误红。
  ⑤ 样本不足 ⇒ 判红（不得"没数据就当通过"）
  ⑥ ⚠ **老口径的"擦边红"场景必须判绿**（累计 max 落在容差带内 ⇒ 属"未被夹"的
     正常情形 ⇒ 新判据**不**该红）—— 这条是本轮的核心回归防护
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _ROOT / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from verify_dual_tolerance_live import judge_limits, observe_limits  # noqa: E402

from monitor_tool.core.limit_judge import parse_limit_spec  # noqa: E402
from monitor_tool.core.random_inject import param_reachability  # noqa: E402

#: 一份**合成的 unit 形 LET 公式**（结构照 `core/limit_judge.py` 文档里的 unit 形）。
#: 为什么用**合成**而不是真模板：真模板在 `data/`（**不入库**）⇒ CI 上没有 ⇒
#: 用真模板做守卫 ⇒ CI 上恒跳过 ⇒ 等于没有守卫。
#: ⇒ 合成公式必须与真模板**同构**（下面的形态逐条对照 limit_judge 文档）。
_UNIT_LET = (
    '=LET(NoiseMin_mm,-1.6,NoiseMax_mm,0.5,MaxDeviation_mm,1000,'
    'MaxDeviationNow_mm,0,CorrectionStep_mm,0.5,Unit_mm,1000,'
    'lz,D2,mf,E2,'
    'noise_m,(RAND()*(NoiseMax_mm-NoiseMin_mm)+NoiseMin_mm)/Unit_mm,'
    'dev_mm,(lz+noise_m-mf)*Unit_mm,'
    'excessNow_mm,MAX(0,ABS(noise_m)*Unit_mm-MaxDeviationNow_mm),'
    'excessCum_mm,MAX(0,ABS(dev_mm)-MaxDeviation_mm),'
    'excess_mm,MAX(excessNow_mm,excessCum_mm),'
    'correction_mm,IF(excessNow_mm>excessCum_mm,SIGN(noise_m),SIGN(dev_mm))'
    '*CEILING(excess_mm,CorrectionStep_mm),'
    'ROUND(lz+noise_m-correction_mm/Unit_mm,2))'
)

#: **串味形态**：把「本次限差」的消费者改成累计限差 ⇒ 本次限差**不可达**
#: ⇒ 结构层必须能抓到（这正是内容级不可判定、必须下沉到结构层的那条覆盖）。
_CROSSWIRED_LET = _UNIT_LET.replace(
    "excessNow_mm,MAX(0,ABS(noise_m)*Unit_mm-MaxDeviationNow_mm)",
    "excessNow_mm,MAX(0,ABS(noise_m)*Unit_mm-MaxDeviation_mm)")

#: **死参数形态**：两个限差都**定义**了，但**没有任何消费者**引用它们
#: （消费者改成常量 0）⇒ 两个限差都不可达 ⇒ 结构层必须抓得到。
_DEAD_LET = _UNIT_LET.replace(
    "excessNow_mm,MAX(0,ABS(noise_m)*Unit_mm-MaxDeviationNow_mm)",
    "excessNow_mm,MAX(0,ABS(noise_m)*Unit_mm-0)").replace(
    "excessCum_mm,MAX(0,ABS(dev_mm)-MaxDeviation_mm)",
    "excessCum_mm,MAX(0,ABS(dev_mm)-0)")


def test_structure_sees_both_limits_reachable() -> None:
    """结构层：两个限差参数**各自可达**（正常形态 ⇒ 都 True）。

    这是内容级判据**补不上**的那条覆盖（"两限差没串味、没死"）。
    """
    reach = param_reachability(_UNIT_LET, ["MaxDeviation_mm", "MaxDeviationNow_mm"])
    assert reach["MaxDeviationNow_mm"] is True, reach
    assert reach["MaxDeviation_mm"] is True, reach


def test_structure_catches_crosswired_limits() -> None:
    """结构层：**串味**（本次限差被累计限差顶替）⇒ 本次限差不可达 ⇒ 抓得到。"""
    reach = param_reachability(_CROSSWIRED_LET,
                               ["MaxDeviation_mm", "MaxDeviationNow_mm"])
    assert reach["MaxDeviationNow_mm"] is False, \
        "本次限差被累计限差顶替（串味）却仍判可达 ⇒ 结构层没有分辨力：%r" % (reach,)
    assert reach["MaxDeviation_mm"] is True, reach


def test_structure_catches_dead_parameters() -> None:
    """结构层：**死参数**（定义了却没被最终表达式引用）⇒ 抓得到。"""
    reach = param_reachability(_DEAD_LET, ["MaxDeviation_mm", "MaxDeviationNow_mm"])
    assert reach["MaxDeviationNow_mm"] is False, reach
    assert reach["MaxDeviation_mm"] is False, reach


def test_parse_limit_spec_reads_two_limits_separately() -> None:
    """``parse_limit_spec`` 能**分别**解出两个限差（tolNow / tolCum）⇒ 各接各的。

    ⚠ 它只认**完全理解的两种形态** ⇒ 解析不出 ⇒ 返回 ``None``（"未覆盖"，不猜）。
    """
    spec = parse_limit_spec("地表垂直位移", _UNIT_LET, 10, 2)
    assert spec is not None, "合成公式没能解析出限差结构"
    assert spec.tol_now == 0.0, spec
    assert spec.tol_cum == 1000.0, spec
    assert spec.tol_now != spec.tol_cum, "两个限差解成了同一个值 ⇒ 分不开"


def test_parse_limit_spec_does_not_swap_the_two_limits() -> None:
    """⚠ 两个限差**不能搞反**（tol_now 取到累计的值 / 反之）⇒ 判红。

    这是"分别解出"这条判据的**判别力来源**：光断言"正常形态解对了"没有分辨力
    （把断言删掉，其余用例照样通过 —— 变异 M33 实测踩到）⇒ ⇒ 必须有一条
    **反例**：把公式里两个限差的**值互换** ⇒ 解析结果必须**跟着互换**。
    若解析器把两者搞反 ⇒ 这里必红。
    """
    spec = parse_limit_spec("地表垂直位移", _UNIT_LET, 10, 2)
    assert spec is not None, "合成公式没能解析出限差结构"
    swapped = (_UNIT_LET
               .replace("MaxDeviation_mm,1000,", "MaxDeviation_mm,0,")
               .replace("MaxDeviationNow_mm,0,", "MaxDeviationNow_mm,1000,"))
    spec2 = parse_limit_spec("地表垂直位移", swapped, 10, 2)
    assert spec2 is not None, "互换后没能解析出限差结构"
    assert spec2.tol_now == 1000.0 and spec2.tol_cum == 0.0, \
        "两个限差互换后解析结果没跟着互换 ⇒ 解析器把两者**搞反**了：%r" % (spec2,)
    assert (spec.tol_now, spec.tol_cum) != (spec2.tol_now, spec2.tol_cum), \
        "互换前后解出的两个限差完全一样 ⇒ 解析器分不清谁是谁"


def test_parse_limit_spec_gives_up_on_crosswired_formula() -> None:
    """串味形态 ⇒ ``parse_limit_spec`` **解析不出**（⇒ "未覆盖"，绝不猜）。"""
    spec = parse_limit_spec("地表垂直位移", _CROSSWIRED_LET, 10, 2)
    assert spec is None, "串味形态却解析出了限差结构 ⇒ 解析器分辨力不足：%r" % (spec,)


def _mk(now_a: list[float], cum_a: list[float],
        now_b: list[float], cum_b: list[float]) -> dict:
    return {"a_now": now_a, "a_cum": cum_a, "b_now": now_b, "b_cum": cum_b}


#: 一份**正常**数据（照 §91 轮真机实测的形态）：
#: A 配置（本次限差=0、累计限差=极大）⇒ 本次列全被夹；
#: B 配置（反之）⇒ 累计列全被夹；
#: 且两配置的同一行上**两列都有差异**（退化噪声 ⇒ 逐行可比 ⇒ 差异确定）。
_N = 48
GOOD = _mk(
    now_a=[0.30] * _N,                                  # A：本次全被夹（≤0.52）
    cum_a=[0.80] + [0.10] * (_N - 1),                    # A：累计未被夹（有 0.80）
    now_b=[0.80] + [0.10] * (_N - 1),                    # B：本次未被夹
    cum_b=[0.50] * _N,                                   # B：累计全被夹
)


def _judge(d: dict) -> list[str]:
    return judge_limits(d["a_now"], d["a_cum"], d["b_now"], d["b_cum"])


def test_normal_data_passes() -> None:
    """① 正常数据 ⇒ 通过。"""
    assert _judge(GOOD) == [], "正常数据被判红：%r" % (_judge(GOOD),)


def test_a_now_not_clamped_is_red() -> None:
    """② A 的「本次列」有一行未被夹 ⇒ 判红（本次限差没作用在本次列）。"""
    d = _mk(list(GOOD["a_now"]), list(GOOD["a_cum"]),
            list(GOOD["b_now"]), list(GOOD["b_cum"]))
    d["a_now"][0] = 0.90                       # 越过了容差 ⇒ 没被夹
    bad = _judge(d)
    assert bad, "本次限差没起作用却判绿"
    assert any("本次限差没作用在本次列" in m for m in bad), bad


def test_b_cum_not_clamped_is_red() -> None:
    """③ B 的「累计列」有一行未被夹 ⇒ 判红（累计限差没作用在累计列）。"""
    d = _mk(list(GOOD["a_now"]), list(GOOD["a_cum"]),
            list(GOOD["b_now"]), list(GOOD["b_cum"]))
    d["b_cum"][0] = 0.90
    bad = _judge(d)
    assert bad, "累计限差没起作用却判绿"
    assert any("累计限差没作用在累计列" in m for m in bad), bad


def test_identical_now_column_is_red() -> None:
    """④a 跨配置「**本次列**」完全相同 ⇒ 判红（本次限差没作用在该列上）。

    ⚠ 数据取"**只可能由这一条判据触发**"的形态：累计列刻意留一个未被夹的
    0.80（这样②不会先红）⇒ ⇒ 判红**只能**来自"本次列完全相同"这条 ⇒
    ⇒ 若该判据被削弱/删掉，本守卫**必红**（覆盖缺口就补上了）。
    """
    d = _mk(list(GOOD["a_now"]), list(GOOD["a_cum"]),      # a_cum 含 0.80（② 不触发）
            list(GOOD["a_now"]), [0.50] * _N)               # b_cum 全被夹（② 满足）
    bad = _judge(d)
    assert bad, "本次列两配置完全相同却判绿（本次限差没作用在该列上）"
    assert any("本次列" in m and "完全相同" in m for m in bad), bad
    obs = observe_limits(d["a_now"], d["a_cum"], d["b_now"], d["b_cum"])
    assert obs["now_diff_rows"] == 0, obs


def test_identical_cum_column_is_red() -> None:
    """④b 跨配置「**累计列**」完全相同 ⇒ 判红（累计限差没作用在该列上）。

    ⚠ 同上：数据取"**只可能由这一条判据触发**"的形态（本次列全被夹 ⇒ ① 不触发；
    本次列两配置相同 ⇒ ③ 也不触发）⇒ ⇒ 判红只能来自"累计列完全相同"。
    """
    d = _mk([0.30] * _N, [0.48] * _N,                       # a_now 全被夹（① 满足）
            [0.30] * _N, [0.48] * _N)                        # b_now 与 a_now 相同（③ 不触发）
    bad = _judge(d)
    assert bad, "累计列两配置完全相同却判绿（累计限差没作用在该列上）"
    assert any("累计列" in m and "完全相同" in m for m in bad), bad
    obs = observe_limits(d["a_now"], d["a_cum"], d["b_now"], d["b_cum"])
    assert obs["cum_diff_rows"] == 0, obs


def test_insufficient_samples_is_red() -> None:
    """⑤ 样本不足 ⇒ 判红（不得"没数据就当通过"）。"""
    bad = judge_limits([0.1], [0.1], [0.1], [0.1])
    assert bad, "样本不足却判绿"
    assert any("数值不足" in m for m in bad), bad


def test_knife_edge_case_is_green() -> None:
    """⑥ ⚠ **老口径的"擦边红"场景必须判绿**。

    老判据：`累计列必须存在 |值| > 0.52 的样本` ⇒ 累计 max 落在容差带内时判红
    （实测批次 2/4 概率性红的就是这一格：累计 max 恰好 0.500、阈值 0.52）。
    ⇒ 新判据不靠"有没有超界样本"⇒ 这种"原值本来就小"的情形**不该红**。

    ⚠ 合成数据取**真实形态**：A 的累计列（原值）与 B 的累计列（修正后）**不同**
    （否则就变成"限差没起作用"了 ⇒ 该红），但**都落在容差带内**
    （即"原值本来就小"的那几行）⇒ ⇒ 这正是老口径会红、新口径不该红的场景。
    """
    n = _N
    d = _mk(
        now_a=[0.30] * n,                       # A：本次全被夹
        cum_a=[0.48] * n,                       # A：累计 max 0.48（老口径：没有 >0.52 的样本 ⇒ 红）
        now_b=[0.80] + [0.10] * (n - 1),       # B：本次未被夹
        cum_b=[0.50] * n,                       # B：累计全被夹（与 A 不同 ⇒ ④ 成立）
    )
    bad = _judge(d)
    assert not bad, (
        "老口径的擦边场景被新判据判红（那正是本轮要消除的概率性红）：%r" % (bad,))


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
