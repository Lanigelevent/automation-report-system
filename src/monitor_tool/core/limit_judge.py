"""限差判官（R2-1 · V3/V4 的**注入侧**落点）。

本模块给出两条**可判定**的结论，外加一条**已证不可判定**的结论。

一、可判定 ①：模板的限差能不能约束住本轮注入的噪声
---------------------------------------------------------
限差（``MaxDeviationNow`` / ``MaxDeviation``）是**模板公式**在判，判完会把
越限差的值**自动修正**再落盘（路线图 §十七.6 已查实）。因此：

    噪声 n ~ 均匀分布于 [NoiseMin, NoiseMax]
    excessNow = max(0, |n| - MaxDeviationNow)      ← 本次限差
    excessCum = max(0, |dev| - MaxDeviation)        ← 累计限差
    抽样被"夹取"（触发修正） ⟺ excessNow > 0 或 excessCum > 0

⇒ **夹取概率可以精确算出来**（两个条件都是区间的并 ⇒ 补集是区间）：

    P(夹取) = 1 - |[nmin,nmax] ∩ [-tolNow,tolNow] ∩ [-tolCum-base, tolCum-base]| / |[nmin,nmax]|

这是**关于配置的事实**（不是"这一轮有没有被夹取"），可判定、可复算、
直接可执行："你把噪声区间设得比限差还宽 ⇒ 模板会替你夹数据"。

二、可判定 ②：落盘值还能不能由模板公式产生（自洽性）
-----------------------------------------------------
把模板自己的修正规则搬过来，**反解**落盘值：

    落盘值 = 上次值 + 噪声 - 修正量，修正量 = k * CorrectionStep

给定落盘值，候选修正量只有 ``k * CorrectionStep`` 若干个，每个候选唯一确定
一个候选噪声。把每个候选**代回模板规则**重算：

  · 规则给出的修正量与候选一致 ⇒ 该候选**自洽**；
  · 一个自洽候选都没有 ⇒ **不自洽**：这个落盘值**不可能**由模板公式产生
    （宏写坏 / 公式被改 / 缓存值与参数不匹配）—— 这才是真能判红的那一类；
  · 有自洽候选 ⇒ 自洽（并给出反解出的净变化）。

三、**已证不可判定**：这一轮模板到底有没有施加修正
---------------------------------------------------
这是 E1 原始验收（"本次是否触发了模板的修正量"）。**在回读侧不可判定**，
原因是**信息论层面**的，不是"还没写"：

模板的修正是**多对一映射** —— 修正量恰好把越限差的抽样折回容差带内：

    |n| > tolNow 时，correction = sign(n)*CEILING(|n|-tolNow, step)
    ⇒ |落盘净变化| = |n - correction| <= tolNow     （与"没被修正"的结果**落在同一带内**）

⚠ **口径订正（2026-10-20 · T2 阶段 1 A 层切片①实测）**：上面这行曾经写成
  ``CEILING(|n|-tolNow, step)*step`` —— **多乘了一个 step**。
  Excel 的 ``CEILING(x, 步长)`` 返回的是**步长的倍数**（不是步数）⇒ 模板原式
  ``sign*CEILING(excess, CorrectionStep)`` **不再乘步长**。
  ⇒ **代码一直是对的**（本模块 `_correction_for` 用的是 ``sign * _excel_ceiling(excess, step)``，
  而 `_excel_ceiling` 返回 k*step）⇒ 错的只是**这段文案** ⇒ 本次只改文案、
  **不改任何行为**。踩坑记录见 `docs/analysis/T2阶段1可行性探针_20261020.md`。

于是"净变化 = d"这一个观测值，同时兼容两种解释：

    (a) 抽样恰好等于 d，模板没修正；
    (b) 抽样是别的值（|n| > tolNow），模板修正后折回到 d。

两条解释**观测上不可区分**（真机实测：反解出的噪声值全部落在配置区间内，
且无一能唯一确定"是否被修正"）⇒ **任何"回读判修正"的判官都是假绿**。

⇒ 想拿到"这一轮有没有被夹取"的**事实**，只有两条路，都不在本工具单方面可控：

  1. **模板侧留痕**：模板把 ``correction`` 写进某个格（属模板改动，需与模板
     维护方对齐）；
  2. **工具自己拥有抽样**（自己求值 LET 并写值 ⇒ 知道本次抽样 ⇒ 可逐行精确判定）。
     ⚠ **【2026-10-20 事实更正】T1 不是这条路**：T1「宏期 MANUAL + Python 预平移」
     只把「本次」列的值**搬到**「上次」列（平移），**新列的抽样仍由 WPS 的
     `RAND()` 求值** ⇒ 工具**依然不知道**本次抽样 ⇒ T1 已启用**不解除**本项；
     T1 的真机 oracle 闸门（`tests/verify_t1_dual_track.py`）保证的是「上次」列
     **不错值**，不是「知道抽样」。⇒ 真正能解除的是 **T2 阶段 1 A 层**
     （Python 轨自算 + 自己拥有确定性抽样）。

⇒ 本模块据此**不产出**"是否触发修正"的结论（宁可不判，也不猜）。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

# 列字母→列号：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本模块只转发）。
# ✅ 【§129 · N11 已闭合】`_RE_OFFSET` / `_RE_ISNUM_OFFSET` 的 `re.IGNORECASE` **已去掉**，
#   与本模块 `_RE_REF` 同口径：**只认大写**。此前小写引用（`offset($f$2,…)`）会被
#   `_col_index("f")` 算成 `102-64=38`（应为 6）⇒ **静默错列**（比报错更坏：判官拿着
#   一个错列号给出"看起来正常"的结论）。修法取**收紧识别**而非 `letters.upper()`：
#   小写形态从此**明确不判**（`parse_limit_spec` 返回 None ⇒ 该表进"未覆盖"清单），
#   而不是继续产出一个错值。取证（2026-10-29 实测）：仓内 **295 份**工作簿、
#   **49676** 次大写 `OFFSET(`、小写 `offset(` **0** 次 ⇒ 收紧不影响任何真实模板。
#   ⚠ 改这里是**行为变更** ⇒ 发版前须重建 exe + 安装器（铁律⑤ / T6）。
from monitor_tool.core.column_ref import col_index as _col_index
from monitor_tool.core.random_inject import _let_parts
from monitor_tool.core.sampling import (
    excel_ceiling as _excel_ceiling,
)
from monitor_tool.core.sampling import (
    excel_round as _excel_round,
)
from monitor_tool.core.sampling import (
    excel_sign as _excel_sign,
)

# --------------------------------------------------------------------------- #
# **Excel 语义：导入 A 层的单一真源**（2026-10-20）
#
# 为什么不再自己实现一份（原来三份都在本文件里）：
#   · 同一语义两处实现 = 本仓最高危模式；且两边的浮点口径**不同** ——
#     本文件原先的 ``_excel_round`` **没有** Excel 的 15 位有效数字规整
#     （⇒ 落在取整边界的行会差 0.01），``_excel_ceiling`` 还带 ``-1e-9``
#     的"宁可少算一格"保护（⇒ 与 WPS 实际算术差一格）。
#   · A 层（``core/sampling.py``）的 Excel 语义**已与 WPS 逐格对拍一致**
#     （``tests/verify_sampling_eval.py``：13 组形态 / 38 格 / 0 差异）
#     ⇒ 判官要回答"这个落盘值**是不是**模板算出来的"，就必须用**模板那套**
#     算术 ⇒ 真相源必须在求值器那边。
#   · 影响面已量化（2026-10-20，真实落盘件逐行对比）：标准模板 **286 行**，
#     两种口径**结论完全相同**（全自洽，0 行差异）；生产汇总表 0 行可判
#     （形态不受本判官支持）⇒ **换口径不改变任何真机结论**。
#
# ⚠ 私有名保留（``_excel_*``）：本文件的调用点/既有测试用这个名字 ⇒
#   改公开名不应打断它们（别名指向**同一个对象** ⇒ 不是第二份实现）。
# --------------------------------------------------------------------------- #


# 扫描上限：模板曾出现"幻影 UsedRange"（WPS 视角 15511 列）⇒ 必须封顶。
_MAX_SCAN_ROWS = 3000
_MAX_SCAN_COLS = 60

# 升档开关：判官的结论**是否进入 outcome**。
# ⚠ 默认 **False**（观察期 · 只报告）：新判官必须先有真机零误报证据，
#   才能压基调（沿用 R2-4 的分档纪律）。**开关状态必须跟随摘要文案** ——
#   写死一个档位就是在说谎。
LIMIT_JUDGE_JUDGE = False

# LET 绑定名的"基名"（允许带 ``_mm`` 之类后缀）。
_PARAM_BASES = ("NoiseMin", "NoiseMax", "MaxDeviationNow", "MaxDeviation",
                "CorrectionStep", "Unit")
_VALUE_BASES = ("lz", "mf", "noise", "dev", "new", "excessNow", "excessCum",
                "excess", "correction")

_RE_PARAM_NAME = re.compile(r"^(" + "|".join(_PARAM_BASES) + r")(_[A-Za-z0-9]+)?$")
_RE_VALUE_NAME = re.compile(r"^(" + "|".join(_VALUE_BASES) + r")(_[A-Za-z0-9]+)?$")
_RE_NUM = re.compile(r"^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")
_RE_REF = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")
# ⚠ 【N11】这两支**刻意不带** `re.IGNORECASE`（与 `_RE_REF` 同口径 ⇒ 只认大写）。
#   加了回去 = 小写引用静默算出错列号（`ord('f')-64=38`），而不是报错。
_RE_OFFSET = re.compile(
    r"^OFFSET\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*\)$")
_RE_ISNUM_OFFSET = re.compile(
    r"^IF\(\s*ISNUMBER\(\s*OFFSET\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*,\s*(-?\d+)\s*,"
    r"\s*(-?\d+)\s*\)\s*\)\s*,\s*OFFSET\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*,\s*(-?\d+)\s*,"
    r"\s*(-?\d+)\s*\)\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)$")


def _num(text: str) -> float | None:
    """把绑定值解析成 float；不是纯数字字面量则返回 None（不猜）。"""
    t = (text or "").strip()
    if not _RE_NUM.match(t):
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None




@dataclass(frozen=True)
class LimitSpec:
    """一张表"模板侧限差结构"的解析结果（**只含本模块完全理解的形态**）。

    ``shape`` 取值：

      * ``"unit"`` —— 噪声以**毫米**为单位、落盘值以**米**为单位，
        含 ``Unit`` 换算与"对照值列"（``mf``）；
      * ``"flat"`` —— 噪声与落盘值同单位，无换算、无对照列。
    """

    sheet: str
    shape: str
    noise_min: float
    noise_max: float
    tol_now: float
    tol_cum: float
    step: float
    unit: float                  # shape="unit" 的换算系数；shape="flat" 恒为 1.0
    value_col: int               # 公式所在列（1-based）
    lz_col: int                  # "上次值"所在列（1-based）
    mf_col: int | None           # "对照值"所在列（shape="flat" 为 None）
    mf_fallback_to_lz: bool      # 对照值非数字时是否退回"上次值"
    round_digits: int            # 模板落盘时的 ROUND 位数
    lz_row_fixed: int | None = None   # "上次值"引用行固定（非同行）时记录该行
    mf_row_fixed: int | None = None

    @property
    def to_value(self) -> float:
        """容差空间（毫米）→ 落盘空间（米）的换算系数。"""
        return 1.0 / self.unit if self.shape == "unit" else 1.0


@dataclass
class RowVerdict:
    """单行的判定结论。"""

    row: int
    status: str                  # "自洽" | "不自洽" | "不确定"
    effective_net: float | None = None   # 反解出的净变化（容差空间单位）
    clamp_ratio: float = 0.0     # 本行抽样被模板夹取的概率（0~1）
    hypotheses: int = 0          # 自洽假设个数（>1 ⇒ 是否夹取不可判定）
    detail: str = ""


@dataclass
class SheetVerdict:
    """单张表的判定结论。"""

    sheet: str
    status: str                  # "已判" | "未覆盖" | "不可判"
    reason: str = ""
    rows_judged: int = 0          # 得出确定结论的行数
    rows_inconsistent: int = 0    # **不自洽**（落盘值不可能由模板公式产生）
    rows_ambiguous: int = 0       # 多个自洽假设（是否夹取不可判定）
    rows_clampable: int = 0       # 抽样**可能**被模板夹取的行数
    max_clamp_ratio: float = 0.0  # 最大的夹取概率
    rows: list[RowVerdict] = field(default_factory=list)


@dataclass
class LimitJudgeReport:
    """一次限差判定的完整结论。"""

    sheets: list[SheetVerdict] = field(default_factory=list)
    error: str | None = None

    @property
    def judged_sheets(self) -> list[SheetVerdict]:
        """真正判过的表（"已判"）。"""
        return [s for s in self.sheets if s.status == "已判"]

    @property
    def uncovered_sheets(self) -> list[SheetVerdict]:
        """**未覆盖**的表：模板形态本模块不认识 ⇒ 如实列出，不得读成"没问题"。"""
        return [s for s in self.sheets if s.status in ("未覆盖", "不可判")]

    @property
    def total_inconsistent(self) -> int:
        """**不自洽**的行数合计（真能判红的那一类）。"""
        return sum(s.rows_inconsistent for s in self.judged_sheets)

    @property
    def total_clampable(self) -> int:
        """抽样**可能**被模板夹取的行数合计。"""
        return sum(s.rows_clampable for s in self.judged_sheets)

    @property
    def max_clamp_ratio(self) -> float:
        """最大的夹取概率。"""
        return max((s.max_clamp_ratio for s in self.judged_sheets), default=0.0)

    def summary_lines(self) -> list[str]:
        """生成可读结论（纯函数，供日志/摘要共用）。

        ⚠ 文案**必须区分三态**：「自洽」≠「不自洽」≠「未覆盖/未能定论」。
        把"没验"写成"没问题"就是本仓反复在治的形态。
        ⚠ **档位标记跟随开关**（``LIMIT_JUDGE_JUDGE``）：关着就只说"只报告"，
        不能让用户以为它会影响结果。
        """
        lines: list[str] = []
        if self.error:
            return ["限差判定：未完成（%s）—— 未验证，非正常" % self.error]
        if not self.sheets:
            return ["限差判定：未识别到可判的随机表（跳过）"]
        judged = self.judged_sheets
        stage = "判红" if LIMIT_JUDGE_JUDGE else "观察期·只报告（不影响结果）"
        lines.append("限差判定（%s）：%d 张表可判，%d 行落盘值与模板公式不自洽，"
                     "%d 行抽样可能被模板夹取（最高 %g%%）。"
                     % (stage, len(judged), self.total_inconsistent,
                        self.total_clampable, self.max_clamp_ratio * 100))
        for s in self.sheets:
            if s.status != "已判":
                lines.append("  · %s：**未覆盖**（%s）" % (s.sheet, s.reason))
                continue
            if s.rows_inconsistent:
                lines.append("  · %s：%d/%d 行**不自洽**（落盘值不可能由模板公式产生）"
                             % (s.sheet, s.rows_inconsistent, s.rows_judged))
            else:
                lines.append("  · %s：%d 行落盘值均自洽" % (s.sheet, s.rows_judged))
            if s.rows_clampable:
                lines.append("    （其中 %d 行的抽样可能被模板夹取，最高 %g%%）"
                             % (s.rows_clampable, s.max_clamp_ratio * 100))
            if s.rows_ambiguous:
                lines.append("    （%d 行存在多个自洽假设 ⇒ 模板是否夹取**不可判定**）"
                             % s.rows_ambiguous)
        lines.append("  （模板是否施加了修正：回读侧**不可判定**——"
                     "修正是多对一映射，抽样与修正的拆分信息在落盘时已丢失）")
        return lines


# --------------------------------------------------------------------------- #
# 公式解析
# --------------------------------------------------------------------------- #

def _split_let(formula: str) -> tuple[dict[str, str], str] | None:
    """把 ``LET(...)`` 拆成 ``{绑定名: 绑定表达式}`` + 最终表达式。

    非 LET 公式、或绑定数为奇数（畸形）⇒ 返回 None。
    """
    parts = _let_parts(formula or "")
    if len(parts) < 3 or len(parts) % 2 == 0:
        return None
    body = parts[-1]
    bindings: dict[str, str] = {}
    for i in range(0, len(parts) - 1, 2):
        bindings[parts[i]] = parts[i + 1]
    return bindings, body


def _classify(bindings: dict[str, str]) -> dict[str, str] | None:
    """把绑定名映射到"基名"（``NoiseMin_mm`` → ``NoiseMin``）。

    同名基名出现两次（如同时有 ``dev`` 与 ``dev_mm``）⇒ 视为不认识（None）。
    """
    out: dict[str, str] = {}
    for name in bindings:
        m = _RE_PARAM_NAME.match(name) or _RE_VALUE_NAME.match(name)
        if not m:
            return None
        base = m.group(1)
        if base in out:
            return None
        out[base] = name
    return out


def _resolve_ref_col(expr: str, anchor_row: int) -> tuple[int, int | None] | None:
    """解析一个"同引用"表达式 → ``(列号, 固定行或 None)``。

    支持 ``L2``（同行引用）与 ``OFFSET(F2,0,5)``（同行 + 列偏移）。
    """
    t = (expr or "").strip()
    m = _RE_REF.match(t)
    if m:
        col = _col_index(m.group(1))
        row = int(m.group(2))
        return col, (None if row == anchor_row else row)
    m = _RE_OFFSET.match(t)
    if m:
        col = _col_index(m.group(1))
        row = int(m.group(2)) + int(m.group(3))
        return col + int(m.group(4)), (None if row == anchor_row else row)
    return None


def _parse_mf(expr: str, anchor_row: int) -> tuple[int, int | None, bool] | None:
    """解析"对照值"绑定 → ``(列号, 固定行或 None, 非数字时是否退回上次值)``。

    形如 ``OFFSET(F2,0,5)``（直取）或
    ``IF(ISNUMBER(OFFSET(F2,0,5)),OFFSET(F2,0,5),lz)``（非数字则退回）。
    """
    t = (expr or "").strip()
    got = _resolve_ref_col(t, anchor_row)
    if got is not None:
        return got[0], got[1], False
    m = _RE_ISNUM_OFFSET.match(t)
    if not m:
        return None
    if (m.group(1), m.group(2), m.group(3), m.group(4)) != \
            (m.group(5), m.group(6), m.group(7), m.group(8)):
        return None                      # 两处 OFFSET 指向不同格 ⇒ 理解不了
    col = _col_index(m.group(1))
    row = int(m.group(2)) + int(m.group(3))
    return col + int(m.group(4)), (None if row == anchor_row else row), True


def _re_full(pattern: str, text: str) -> bool:
    """正则整串匹配（忽略大小写）。"""
    return re.fullmatch(pattern, (text or "").strip(), re.IGNORECASE) is not None


def parse_limit_spec(sheet: str, formula: str, value_col: int,
                     anchor_row: int = 2) -> LimitSpec | None:
    """把一张表的限差公式解析成 :class:`LimitSpec`。

    **只认完全理解的两种形态**（其余一律 None ⇒ "未覆盖"，绝不猜）：

    ``unit`` 形（噪声以毫米、落盘以米）::

        LET(NoiseMin_mm, nmin, NoiseMax_mm, nmax, MaxDeviation_mm, tolCum,
            MaxDeviationNow_mm, tolNow, CorrectionStep_mm, step, Unit_mm, unit,
            lz, <上次值>, mf, <对照值>,
            noise_m, (RAND()*(nmax-nmin)+nmin)/unit,
            dev_mm, (lz+noise_m-mf)*unit,
            excessNow_mm, MAX(0,ABS(noise_m)*unit-tolNow),
            excessCum_mm, MAX(0,ABS(dev_mm)-tolCum),
            excess_mm, MAX(excessNow_mm,excessCum_mm),
            correction_mm, IF(excessNow_mm>excessCum_mm,SIGN(noise_m),SIGN(dev_mm))
                           *CEILING(excess_mm,step),
            ROUND(lz+noise_m-correction_mm/unit, digits))

    ``flat`` 形（噪声与落盘同单位、无对照列）::

        LET(NoiseMin, nmin, NoiseMax, nmax, MaxDeviation, tolCum,
            MaxDeviationNow, tolNow, CorrectionStep, step,
            lz, <上次值>, noise, RAND()*(nmax-nmin)+nmin, new, lz+noise,
            excessNow, MAX(0,ABS(noise)-tolNow),
            excessCum, MAX(0,ABS(new)-tolCum),
            excess, MAX(excessNow,excessCum),
            correction, IF(excessNow>excessCum,SIGN(noise),SIGN(new))
                         *CEILING(excess,step),
            ROUND(lz+noise-correction, digits))
    """
    split = _split_let(formula or "")
    if split is None:
        return None
    bindings, body = split
    names = _classify(bindings)
    if names is None:
        return None

    need = ("NoiseMin", "NoiseMax", "MaxDeviationNow", "MaxDeviation",
            "CorrectionStep", "lz", "noise", "excessNow", "excessCum", "excess",
            "correction")
    if any(k not in names for k in need):
        return None

    # ⚠ 只有**数值参数**能按字面量解析；结构绑定（excess/correction/…）是表达式，
    #   下面单独按结构校验。把它们混进数值校验会让整张表永远解析失败（实测踩过）。
    num_keys = ("NoiseMin", "NoiseMax", "MaxDeviationNow", "MaxDeviation",
                "CorrectionStep")
    vals: dict[str, float] = {}
    for k in num_keys:
        v = _num(bindings[names[k]])
        if v is None:
            return None
        vals[k] = v
    noise_min = vals["NoiseMin"]
    noise_max = vals["NoiseMax"]
    tol_now = vals["MaxDeviationNow"]
    tol_cum = vals["MaxDeviation"]
    step = vals["CorrectionStep"]
    if step <= 0 or tol_now < 0 or tol_cum < 0 or noise_min > noise_max:
        return None

    has_unit = "Unit" in names
    unit = 1.0
    if has_unit:
        u = _num(bindings[names["Unit"]])
        if u is None or u <= 0:
            return None
        unit = u
    shape = "unit" if has_unit else "flat"

    # ── 内部结构必须与实现一致（否则本模块"理解"错了模板） ──────────────
    n_lz, n_noise, n_corr = names["lz"], names["noise"], names["correction"]
    n_exnow, n_excum, n_ex = names["excessNow"], names["excessCum"], names["excess"]
    if shape == "unit":
        if "mf" not in names or "dev" not in names:
            return None
        n_mf, n_dev = names["mf"], names["dev"]
        if not _re_full(r"^\(\s*%s\s*\+\s*%s\s*-\s*%s\s*\)\s*\*\s*%s\s*$"
                        % (re.escape(n_lz), re.escape(n_noise), re.escape(n_mf),
                           re.escape(names["Unit"])), bindings[n_dev]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)\*%s-%s\)$"
                        % (re.escape(n_noise), re.escape(names["Unit"]),
                           re.escape(names["MaxDeviationNow"])), bindings[n_exnow]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)-%s\)$"
                        % (re.escape(n_dev), re.escape(names["MaxDeviation"])),
                        bindings[n_excum]):
            return None
        body_re = (r"^ROUND\(\s*%s\s*\+\s*%s\s*-\s*%s/%s\s*,\s*(\d+)\s*\)$"
                   % (re.escape(n_lz), re.escape(n_noise), re.escape(n_corr),
                      re.escape(names["Unit"])))
    else:
        if "new" not in names:
            return None
        n_new = names["new"]
        if not _re_full(r"^%s\s*\+\s*%s\s*$"
                        % (re.escape(n_lz), re.escape(n_noise)), bindings[n_new]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)-%s\)$"
                        % (re.escape(n_noise), re.escape(names["MaxDeviationNow"])),
                        bindings[n_exnow]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)-%s\)$"
                        % (re.escape(n_new), re.escape(names["MaxDeviation"])),
                        bindings[n_excum]):
            return None
        body_re = (r"^ROUND\(\s*%s\s*\+\s*%s\s*-\s*%s\s*,\s*(\d+)\s*\)$"
                   % (re.escape(n_lz), re.escape(n_noise), re.escape(n_corr)))
    if not _re_full(r"^MAX\(%s,%s\)$" % (re.escape(n_exnow), re.escape(n_excum)),
                    bindings[n_ex]):
        return None
    if not _re_full(r"^IF\(%s>%s,SIGN\(%s\),SIGN\(%s\)\)\*CEILING\(%s,%s\)$"
                    % (re.escape(n_exnow), re.escape(n_excum), re.escape(n_noise),
                       re.escape(n_dev if shape == "unit" else names["new"]),
                       re.escape(n_ex), re.escape(names["CorrectionStep"])),
                    bindings[n_corr]):
        return None

    m = re.match(body_re, body.strip())
    if not m:
        return None
    digits = int(m.group(1))
    if digits < 0 or digits > 8:
        return None

    lz_ref = _resolve_ref_col(bindings[n_lz], anchor_row)
    if lz_ref is None:
        return None
    lz_col, lz_row_fixed = lz_ref
    mf_col = mf_row_fixed = None
    mf_fallback = False
    if shape == "unit":
        got = _parse_mf(bindings[n_mf], anchor_row)
        if got is None:
            return None
        mf_col, mf_row_fixed, mf_fallback = got

    return LimitSpec(
        sheet=sheet, shape=shape,
        noise_min=noise_min, noise_max=noise_max,
        tol_now=tol_now, tol_cum=tol_cum, step=step, unit=unit,
        value_col=value_col, lz_col=lz_col, mf_col=mf_col,
        mf_fallback_to_lz=mf_fallback, round_digits=digits,
        lz_row_fixed=lz_row_fixed, mf_row_fixed=mf_row_fixed)


# --------------------------------------------------------------------------- #
# 判定
# --------------------------------------------------------------------------- #

def _rule_correction(spec: LimitSpec, lz: float, mf: float, noise: float) -> float:
    """按**模板自己的规则**算修正量（容差空间单位）。

    ⚠ 与模板公式逐项对应（含"本次维度严格大于累计维度才取本次符号"、
    ``CEILING`` 的上取整、``SIGN`` 的三态）—— 这里错一位，判官就失真，
    故实现与 :func:`parse_limit_spec` 的结构校验**互为镜像**。
    """
    if spec.shape == "unit":
        dev = (lz + noise / spec.unit - mf) * spec.unit
    else:
        dev = lz + noise
    excess_now = max(0.0, abs(noise) - spec.tol_now)
    excess_cum = max(0.0, abs(dev) - spec.tol_cum)
    excess = max(excess_now, excess_cum)
    if excess <= 0:
        return 0.0
    sign = _excel_sign(noise) if excess_now > excess_cum else _excel_sign(dev)
    if sign == 0:
        return 0.0
    return sign * _excel_ceiling(excess, spec.step)


def _predict_landed(spec: LimitSpec, lz: float, noise: float, correction: float) -> float:
    """按模板规则复算落盘值（落盘空间单位）。"""
    raw = lz + (noise - correction) * spec.to_value
    return _excel_round(raw, spec.round_digits)


def _clamp_ratio(spec: LimitSpec, lz: float, mf: float) -> float:
    """本行抽样**被模板夹取**的概率（0~1）。

    夹取条件 = ``|噪声| > 本次限差`` 或 ``|累计偏差| > 累计限差``；
    两者的补集都是**区间** ⇒ 概率可精确算出（不需要抽样模拟）。

    ⚠ 这是**关于配置**的概率（"以这组参数，多大比例的抽样会被夹"），
    **不是**"这一轮有没有被夹"—— 后者回读侧不可判定（见文件头 §三）。
    """
    width = spec.noise_max - spec.noise_min
    if width <= 0:
        return 0.0
    lo, hi = spec.noise_min, spec.noise_max
    lo = max(lo, -spec.tol_now)
    hi = min(hi, spec.tol_now)
    if spec.shape == "unit":
        base = (lz - mf) * spec.unit
    else:
        base = lz
    lo = max(lo, -spec.tol_cum - base)
    hi = min(hi, spec.tol_cum - base)
    ok = max(0.0, hi - lo)
    return max(0.0, min(1.0, 1.0 - ok / width))


def _judge_row(spec: LimitSpec, lz: float, mf: float, observed: float) -> RowVerdict:
    """判定一格：落盘值还能不能由模板公式产生。"""
    scale = spec.unit if spec.shape == "unit" else 1.0
    net = (observed - lz) * scale                    # 观测到的净变化（容差空间）
    half = 0.5 * (10.0 ** (-spec.round_digits)) * scale   # ROUND 的半格不确定度

    lo_k = math.ceil((spec.noise_min - net) / spec.step - 1e-9)
    hi_k = math.floor((spec.noise_max - net) / spec.step + 1e-9)
    accepted: list[float] = []
    ambiguous = 0
    for k in range(lo_k, hi_k + 1):
        c = k * spec.step
        lo = max(spec.noise_min, net + c - half)
        hi = min(spec.noise_max, net + c + half)
        if lo > hi:
            continue
        # 该候选对应的噪声是一个**区间**（落盘值被 ROUND 量化过）：
        # 模板规则在整个区间上必须给出同一个修正量。
        got = {_rule_correction(spec, lz, mf, n)
               for n in (lo, hi, (lo + hi) / 2.0)}
        if len(got) != 1:
            # 区间内规则会变（量化区间跨过了修正步长的边界）⇒ 该候选**无法定论**，
            # 但**不等于"不自洽"**（它完全可能是模板真算出来的值）。
            ambiguous += 1
            continue
        calc = got.pop()
        if abs(calc - c) > 1e-9:
            continue                                    # 规则给出的修正量不是 c
        pred = _predict_landed(spec, lz, net + c, c)
        if abs(pred - observed) > 0.5 * (10.0 ** (-spec.round_digits)) + 1e-12:
            continue                                    # 复算落盘值对不上 ⇒ 不成立
        accepted.append(c)

    ratio = _clamp_ratio(spec, lz, mf)
    if len(accepted) == 1 and not ambiguous:
        return RowVerdict(row=0, status="自洽", effective_net=net,
                          clamp_ratio=ratio, hypotheses=1,
                          detail="反解净变化 %g" % net)
    if accepted or ambiguous:
        return RowVerdict(row=0, status="不确定", effective_net=net,
                          clamp_ratio=ratio, hypotheses=len(accepted) + ambiguous,
                          detail="有 %d 个自洽/待定假设（模板是否夹取不可判定）"
                                 % (len(accepted) + ambiguous))
    return RowVerdict(row=0, status="不自洽", clamp_ratio=ratio, hypotheses=0,
                      detail="落盘值不可能由模板公式产生（公式被改写 / 缓存值与参数不匹配）")


def _cell_number(ws: Any, col: int, row: int) -> float | None:
    """读一个单元格的数值（非数值/空 ⇒ None）。"""
    try:
        v = ws.cell(row=row, column=col).value
    except Exception:  # noqa: BLE001 - 读不到就当"不可判"，不得抛
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _find_value_columns(ws: Any) -> list[int]:
    """找出**含 LET+RAND 公式**的列（1-based，按列号升序）。

    模板的"本次值"列因表而异（F/G/H…）⇒ 只能靠**公式内容**定位，
    不得硬编码列布局（路线图 §十七.5 的硬要求）。
    """
    hits: dict[int, int] = {}
    max_row = min(getattr(ws, "max_row", 0) or 0, _MAX_SCAN_ROWS)
    max_col = min(getattr(ws, "max_column", 0) or 0, _MAX_SCAN_COLS)
    for r in range(1, max_row + 1):
        for c in range(1, max_col + 1):
            v = ws.cell(row=r, column=c).value
            # ⚠ 兼容 openpyxl 的 `ArrayFormula`（2026-11-08 真机实测）：WPS 保存后的
            #   `.xlsm` 里 `LET` 一类公式被存成**数组公式**，读回来是带 `.text` 的对象、
            #   **不是 `str`** ⇒ `isinstance(v, str)` 会把生成列整个漏掉。
            #   模板原始文件里是 `str`，所以离线测不出来，只有跑过 WPS 才现形。
            v = getattr(v, "text", v)
            # ⚠ 只认 `LET`，**不能再要求含 `RAND`**（同轮实测）：开了 `RANDOM_SEED` 后
            #   公式里是种子化表达式，**没有 `RAND`** ⇒ 旧判据一列都找不到。
            #   `LET` 才是"这是生成列"的充分特征：随机写法会变，LET 不变。
            if isinstance(v, str) and v.startswith("=") and "LET" in v:
                hits[c] = hits.get(c, 0) + 1
    return [c for c, _ in sorted(hits.items())]


def judge_template_limits(template_path: str,
                           sheet_names: list[str] | None = None) -> LimitJudgeReport:
    """逐表逐行判定限差相关事实（**只读**落盘后的文件）。

    产出两条可判定的结论：

      ① **落盘值与模板公式是否自洽**（不自洽 ⇒ 数据/公式被改坏，可判红）；
      ② **抽样被模板夹取的概率**（关于配置的事实；>0 ⇒ 限差约束不住噪声）。

    ⚠ **不产出**"这一轮模板是否施加了修正"—— 回读侧**不可判定**
    （修正是多对一映射，见文件头 §三）。
    """
    try:
        import openpyxl  # ADR-3-lazy: openpyxl 较重，延迟导入避免拖慢模块导入
    except Exception as exc:  # noqa: BLE001
        return LimitJudgeReport(error="openpyxl 不可用（%s）" % exc)
    try:
        wbf = openpyxl.load_workbook(template_path, data_only=False, read_only=False)
        wbv = openpyxl.load_workbook(template_path, data_only=True, read_only=False)
    except Exception as exc:  # noqa: BLE001
        return LimitJudgeReport(error="打开失败（%s: %s）" % (type(exc).__name__, exc))

    report = LimitJudgeReport()
    try:
        for sheet in wbf.sheetnames:
            if sheet_names is not None and sheet not in sheet_names:
                continue
            if sheet not in wbv.sheetnames:
                continue
            verdict = _judge_sheet(sheet, wbf[sheet], wbv[sheet])
            if verdict is not None:
                report.sheets.append(verdict)
    finally:
        try:
            wbf.close()
            wbv.close()
        except Exception:  # noqa: BLE001
            pass
    return report


def _judge_sheet(sheet: str, ws_f: Any, ws_v: Any) -> SheetVerdict | None:
    """判定单张表（找不到可判的公式列 ⇒ None，表示"不是随机表"）。

    ⚠ **按限差参数分组**：同一张表里可能有**多个 LET 块**（各块参数不同）
    ⇒ 必须各判各的（各自的限差各自的夹取概率）；混在一起算就是错的。
    """
    cols = _find_value_columns(ws_f)
    if not cols:
        return None
    groups: dict[tuple, list[int]] = {}
    for col in cols:
        max_row = min(getattr(ws_f, "max_row", 0) or 0, _MAX_SCAN_ROWS)
        for r in range(1, max_row + 1):
            raw = ws_f.cell(row=r, column=col).value
            if not (isinstance(raw, str) and raw.startswith("=")):
                continue
            spec = parse_limit_spec(sheet, raw, col, r)
            if spec is None:
                continue                              # 不是限差形态（派生式/其它写法）
            key = (spec.shape, spec.noise_min, spec.noise_max, spec.tol_now,
                   spec.tol_cum, spec.step, spec.unit, spec.value_col)
            groups.setdefault(key, []).append(r)
    if not groups:
        # 有随机公式列，但形态本模块不认识 ⇒ 如实报"未覆盖"
        return SheetVerdict(sheet=sheet, status="未覆盖",
                            reason="模板限差形态本判官尚不支持（只支持 "
                                   "「噪声-毫米/落盘-米」与「同单位」两种 LET 形态）")
    out = SheetVerdict(sheet=sheet, status="已判")
    for key, rows in sorted(groups.items()):
        _judge_group(sheet, key, rows, ws_f, ws_v, out)
    if (out.rows_judged == 0 and out.rows_inconsistent == 0
            and out.rows_ambiguous == 0 and out.status == "已判"):
        out.status = "不可判"
        out.reason = "本表没有读到可判的数值行"
    return out


def _judge_group(sheet: str, key: tuple, rows: list[int],
                 ws_f: Any, ws_v: Any, out: SheetVerdict) -> None:
    """判定**一个 LET 块**（同参数）里的所有行，结果并入 ``out``。"""
    for r in rows:
        raw = ws_f.cell(row=r, column=key[-1]).value
        spec = parse_limit_spec(sheet, raw, key[-1], r)
        if spec is None:
            continue
        observed = _cell_number(ws_v, spec.value_col, r)
        if observed is None:
            continue
        lz_row = spec.lz_row_fixed if spec.lz_row_fixed is not None else r
        lz = _cell_number(ws_v, spec.lz_col, lz_row)
        if lz is None:
            continue
        mf = lz
        if spec.mf_col is not None:
            mf_row = spec.mf_row_fixed if spec.mf_row_fixed is not None else r
            got = _cell_number(ws_v, spec.mf_col, mf_row)
            if got is None:
                if not spec.mf_fallback_to_lz:
                    continue
                mf = lz
            else:
                mf = got
        rv = _judge_row(spec, lz, mf, observed)
        rv.row = r
        out.rows.append(rv)
        if rv.status == "自洽":
            out.rows_judged += 1
        elif rv.status == "不自洽":
            out.rows_inconsistent += 1
        else:
            out.rows_ambiguous += 1
        if rv.clamp_ratio > 0:
            out.rows_clampable += 1
            out.max_clamp_ratio = max(out.max_clamp_ratio, rv.clamp_ratio)
