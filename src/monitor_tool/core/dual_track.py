# -*- coding: utf-8 -*-
"""双轨等价闸（**T2 阶段 0**）—— 比较"同一输入、两条产出路径"的产品。

为什么必须是**双模式**（这是 T2 最关键的一条设计约束）
------------------------------------------------------
``RAND()`` **不可复现** ⇒ 同一输入双跑，**抽样格必然不同** ⇒ 跨轨比对只有两种口径：

  · **确定性格**（日期表头 / **上一期**的值）⇒ 必须**逐格精确相等**
    —— 上一期是基线里的既有数据，两轨读的是同一份基线 ⇒ 逐格相等是**硬要求**；
  · **抽样格**（**本期新增列**的值）⇒ 只能**统计等价**（分布层面）。

⚠ 由此得到一条**必须写进 T2 设计**的结论：
   跨轨 oracle **证不了**"抽样格逐格相同" ⇒ 新路径里的**单格**错误在跨轨口径下
   **抓不到** ⇒ T2 阶段 1（Python 侧自算）必须让 Python 轨**自己拥有抽样**
   （确定性种子）⇒ 逐格等价才成立，而跨轨 oracle 退化为"分布一致"的守护。
   ⇒ 换言之：**逐格正确性只能靠"同一轨自比"，不能靠"跨轨互比"**。

仓内已有的 openpyxl↔COM 等价套件（``tests/verify_random_inject_equivalence.py``）
比的是**随机目标的参数**（参数级），**不是**"运行级产物" ⇒ 本模块补的正是后者。
本模块**只做比对，不跑任何生产路径**（T2 阶段 0 明确"不带生产切换"）。

为什么它是 **core/** 里的可复用判据
-----------------------------------
判定本体（比对口径 + 容差 + 结论结构）进 ``core/`` ⇒ 被 PYZ 门禁
（``tests/verify_exe_pyz.py``）要求出现在交付 exe 的 PYZ 里
（spec 的 hiddenimports 由源码树派生 ⇒ 必然在包里 ⇒ 门禁自然满足）。
**命令行薄壳**在 ``tools/_verify_dual_track_equivalence.py``（按本仓约定登记
``_TOOLS_DECLARED``，"登记 ≠ 跑过"：主闸门不执行它，发版前手跑）。
"""
from __future__ import annotations

import contextlib
import math
import statistics
from dataclasses import dataclass, field
from typing import Any

from monitor_tool.core.readback import (
    _best_header_row,
    _column_values,
    _to_date,
)

# ---- 比对容差（口径与 R2-1 的双容差思路同源：相对 + 绝对） ------------------
# 统计口径的容差由**抽样误差**决定：样本均值的标准误 ≈ std / √n ⇒
# 判"两轨均值一致"必须容忍 3 个标准误，否则 n 小的时候会**假红**
# （48 个测点时标准误已是均值的 ~14%）。
STAT_SIGMA_K = 3.0
# std 本身的相对容差（分布形状粗判：形状差一倍即视为不等价）
STAT_STD_RATIO = 2.0
# 极值（min/max）的相对容差
STAT_EXTREME_RTOL = 0.25
# 极值判据的**最小样本量**门槛（2026-10-25 · §111 轮「修判据自身的刻度盲区 + 假红」）
# ---------------------------------------------------------------------------
# ⚠ **为什么极值要按 n 分档**（推导，不是拍脑袋）：
#   极值是**次序统计量** ⇒ 两次独立抽样（同一分布）的极值之差的期望量级 ≈ 跨度/(n+1)；
#   而本判据的容差 = STAT_EXTREME_RTOL × 跨度 ⇒ **信噪比 ≈ 0.25×(n+1)**；
#   ⇒ n=5 时信噪比 ≈ 1.5 ⇒ **分不清「真离群」与「两次独立抽样的正常差异」**。
#   ⇒ 门槛取 **n ≥ 8**（信噪比 ≥ 2.25 ⇒ 判据才有判别力）。
# ⚠ **实证（同一输入、连续两跑，结论相反 ⇒ 判据本身在 n=5 上不可信）**：
#   2026-10-25 生产汇总表 · 水平位移（n=5）：第 1 跑「最大值相对差 0.571 > 0.25」判红，
#   第 2 跑通过 ⇒ **同一份输入、两个结论** ⇒ 判红的那次是**假红**（不是产品坏了）。
#   ⚠ 样本不足时**跳过**这条判据并**明说**（不静默）—— 恒红与恒绿同样有害。
STAT_EXTREME_MIN_N = 8
# 确定性格的浮点容差（上一期的值本应逐字相同；留一点浮点余量）
EXACT_ATOL = 1e-9


@dataclass
class StatProfile:
    """一列数值的统计画像（跨轨比对的抽样格口径）。"""

    count: int = 0
    mean: float = 0.0
    std: float = 0.0
    min: float = 0.0
    max: float = 0.0
    median: float = 0.0

    @classmethod
    def of(cls, values: list[Any]) -> "StatProfile":
        """从一列值算画像（**非数值**与空值一律排除）。"""
        nums = [float(v) for v in values
                if isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(float(v))]
        if not nums:
            return cls()
        return cls(count=len(nums), mean=statistics.fmean(nums),
                   std=(statistics.stdev(nums) if len(nums) > 1 else 0.0),
                   min=min(nums), max=max(nums), median=statistics.median(nums))


@dataclass
class SheetEquivalence:
    """单张表的等价结论。"""

    sheet: str
    status: str                      # "等价" | "不等价" | "不可比"
    reason: str = ""
    exact_checked: int = 0
    exact_mismatches: list[str] = field(default_factory=list)
    stat_checked: bool = False
    stat_mismatch: str = ""
    #: 抽样列统计判据的**人话留痕**（均值/标准差/n，或被跳过时的说明）
    stat_note: str = ""
    #: **被跳过的判据**（非空 ⇒ 该表只经过了部分判据 ⇒ 必须让人看见，禁静默）
    stat_skipped: str = ""


@dataclass
class EquivalenceReport:
    """一次双轨比对的完整结论。"""

    sheets: list[SheetEquivalence] = field(default_factory=list)
    error: str | None = None

    @property
    def equivalent(self) -> bool:
        """整体是否等价（任一表不等价/不可比 ⇒ 不等价）。"""
        if self.error:
            return False
        return bool(self.sheets) and all(s.status == "等价" for s in self.sheets)

    @property
    def mismatched(self) -> list[SheetEquivalence]:
        """不等价的表。"""
        return [s for s in self.sheets if s.status == "不等价"]

    def summary_lines(self) -> list[str]:
        """人话结论（纯函数，供日志/报告共用）。"""
        if self.error:
            return ["双轨等价：未完成（%s）—— 未验证，非正常" % self.error]
        if not self.sheets:
            return ["双轨等价：未识别到可比的表（跳过）"]
        lines = ["双轨等价：%d 张表可比，%d 张不等价。"
                 % (len(self.sheets), len(self.mismatched))]
        for s in self.sheets:
            if s.status == "等价":
                # ⚠ **被跳过的判据必须出现在结论里**（禁静默假绿：跳了一条判据的"等价"
                #   与跑完全部判据的"等价"**不是一回事**）。
                skip = ("；⚠ %s" % s.stat_skipped) if s.stat_skipped else ""
                lines.append("  · %s：等价（确定性格 %d 格 + 抽样列统计一致）%s"
                             % (s.sheet, s.exact_checked, skip))
            elif s.status == "不可比":
                lines.append("  · %s：**不可比**（%s）" % (s.sheet, s.reason))
            else:
                detail = s.stat_mismatch or "；".join(s.exact_mismatches[:3])
                lines.append("  · %s：**不等价**（%s）" % (s.sheet, detail))
        return lines


def _same_number(a: Any, b: Any, atol: float = EXACT_ATOL) -> bool:
    """两个"值"是否逐格相等（数字按容差比，其余按等值比）。"""
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if not (math.isfinite(float(a)) and math.isfinite(float(b))):
            return a == b
        return abs(float(a) - float(b)) <= atol
    return a == b


def _stat_equal(a: StatProfile, b: StatProfile) -> tuple[bool, str]:
    """抽样列的统计等价判定（**按抽样误差定容差**，不是拍脑袋的百分比）。

    返回 ``(等价, 说明)``。说明非空时给出**首个**不一致的量。

    ⚠ **极值判据的两处修正（2026-10-25 · §111 轮）** —— 修的是**判据自身**的缺陷：
    ① **分母用「合并跨度」而不是 ``|max|``**：原分母让判据的严格程度取决于数值
       **落在哪**（同样形状的分布，中心在 10 与在 0 会差一个数量级）⇒ 同一形状
       可能"过"也可能"不过" ⇒ **刻度盲区**。改用跨度后判据**与位置无关**。
    ② **样本不足时跳过极值判据**（``STAT_EXTREME_MIN_N``，推导见常量处注释）：
       极值是次序统计量 ⇒ n 小的时候它分不清"真离群"与"两次独立抽样的正常差异"
       ⇒ 实测**同一输入连续两跑结论相反** ⇒ 那样的判据**不是闸门**（恒红与恒绿同样有害）。
       跳过时**明说**（不静默）。
    """
    if a.count != b.count:
        return False, ("有效值个数不同：%d vs %d（漏写/多写）" % (a.count, b.count))
    if a.count == 0:
        return True, ""
    n = a.count
    # 均值：容忍 3 个标准误（样本均值的不确定度）
    se = max(a.std, b.std) / math.sqrt(n) if n > 0 else 0.0
    tol = STAT_SIGMA_K * se
    if abs(a.mean - b.mean) > tol:
        return False, ("均值不同：%.6g vs %.6g（容差 %.6g = %.1f×标准误）"
                       % (a.mean, b.mean, tol, STAT_SIGMA_K))
    # 标准差：形状粗判（差一倍即视为不等价）
    hi, lo = max(a.std, b.std), min(a.std, b.std)
    if lo > 0 and hi > lo * STAT_STD_RATIO:
        return False, "标准差形状不同：%.6g vs %.6g" % (a.std, b.std)
    # 极值：相对容差（分母 = **合并跨度** ⇒ 与数值位置无关）
    if n < STAT_EXTREME_MIN_N:
        return True, ""
    span = max(max(a.max, b.max) - min(a.min, b.min), 1e-12)
    for label, x, y in (("最小值", a.min, b.min), ("最大值", a.max, b.max)):
        if abs(x - y) > STAT_EXTREME_RTOL * span:
            return False, ("%s不同：%.6g vs %.6g（差 %.6g > 合并跨度 %.6g 的 %g%%）"
                           % (label, x, y, abs(x - y), span, STAT_EXTREME_RTOL * 100))
    return True, ""


@dataclass
class StatVerdict:
    """统计等价判定的结论（**含"跳过了哪条判据"的说明**，不静默）。"""

    ok: bool = True
    #: 不等价的原因（``ok`` 为真时为空）
    reason: str = ""
    #: 说明（无论等价与否都可非空：例如"极值判据因 n<8 跳过"）
    note: str = ""
    #: **被跳过的判据**（非空 ⇒ 只经过了部分判据 ⇒ 恒绿与恒红同样有害，必须明说）
    skipped: str = ""


def stat_equivalent(a_values: list[float], b_values: list[float]) -> StatVerdict:
    """两列抽样值是否**统计等价**（**本仓唯一实现** ⇒ 真机对照套件与双轨闸共用）。

    ⚠ 为什么要公开成函数（2026-10-25 · §111 轮）：此前真机对照套件
    ``tests/verify_sampling_dual_track.py`` **自己抄了一份**统计判定（用同一批容差常量）
    ⇒ 两处各写一份 ⇒ 口径会漂移（且已经漂移过一次：极值分母与 n 门槛的修正只改了一处
    就会让"闸门"与"对照套件"给出不同结论）⇒ **收口到这一份**。
    """
    pa, pb = StatProfile.of(a_values), StatProfile.of(b_values)
    ok, why = _stat_equal(pa, pb)
    skipped = ""
    if pa.count and pa.count < STAT_EXTREME_MIN_N:
        skipped = ("极值判据因 n=%d < %d 跳过（次序统计量在 n 小时无判别力）"
                   % (pa.count, STAT_EXTREME_MIN_N))
    parts: list[str] = []
    if ok:
        parts.append("均值 %.6g/%.6g · 标准差 %.6g/%.6g · n=%d/%d"
                     % (pa.mean, pb.mean, pa.std, pb.std, pa.count, pb.count))
    if skipped:
        parts.append(skipped)
    return StatVerdict(ok=ok, reason=why, note="；".join(parts), skipped=skipped)


@dataclass
class StabilityReport:
    """判据**自身**的稳定性自检结论（2026-10-25 · §112 轮 A6）。

    ⚠ **为什么要有这个**：§111 轮的真机事故是「同一份输入、连续两跑结论相反」
    ⇒ 根因在**判据**（小样本上不可信）⇒ 而当时**靠人眼**才发现。
    ⇒ 把「结论不得随抽样噪声翻转」变成**可执行**的自检项。
    """

    stable: bool = True
    #: 第一次（本次运行）的结论
    first_ok: bool = True
    #: **另一次真实抽样**的结论
    second_ok: bool = True
    note: str = ""


def stat_verdict_stability(a_values: list[float], b_values: list[float],
                            b_alt_values: list[float]) -> StabilityReport:
    """判据在**同一份输入**上是否**稳定**（结论不得随抽样噪声翻转）。

    为什么需要（§111 轮教训）
    ----------------------
    `RAND()` 不可复现 ⇒ 同一份输入**两次跑出来的抽样值不同** ⇒ 若判据在该样本量下
    处于临界状态，结论就会**一跑绿、一跑红** ⇒ 那种判据**不是闸门**（恒红与恒绿同样有害）。

    怎么测（⚠ **用真实抽样，不用重抽样**）
    --------------------------------------
    ⚠ 曾先用「对 B 列做自助重抽样（bootstrap）」实现 ⇒ **实测会误报**：
    连健康样本（n=10、均匀分布）都出现「30 次里 2 次判红」⇒ 重抽样的均值分布比
    真实抽样**更宽**（可重复抽到极值）⇒ 用它当判据 = 引入一个**新的假红源**
    ⇒ 与本轮的初衷正好相反。⇒ 改为**传入另一次真实抽样**（由真机跑批的第二次
    运行业务路径取得 ⇒ 与真实故障形态**同构**、无分布假设）。

    :param a_values: 参照列（本次运行的 A 轨抽样值）
    :param b_values: 第一次抽样（本次运行的 B 轨抽样值）
    :param b_alt_values: **另一次真实抽样**（同一份输入、同一条业务路径的第二次运行）
    """
    v1 = stat_equivalent(a_values, b_values)
    v2 = stat_equivalent(a_values, b_alt_values)
    stable = v1.ok == v2.ok
    note = ("第一次：%s；另一次抽样：%s%s"
            % ("绿" if v1.ok else "红", "绿" if v2.ok else "红",
               "" if stable else " ⇒ **结论随抽样翻转 ⇒ 判据在该样本量下不可信**"))
    return StabilityReport(stable=stable, first_ok=v1.ok, second_ok=v2.ok, note=note)


def _sheet_columns(ws: Any) -> tuple[int, list[tuple[int, Any]], int, int] | None:
    """定位一张表的表头行与「新/旧」两列（**复用 readback 的单一真源**）。

    返回 ``(表头行号, [(列号, 日期)], 新列, 旧列)``；不可定位时返回 None。
    """
    hdr_row, hdr_vals = _best_header_row(ws)
    cols: list[tuple[int, Any]] = []
    for i, v in enumerate(hdr_vals, start=1):
        d = _to_date(v)
        if d is not None:
            cols.append((i, d))
    if not cols:
        return None
    distinct = sorted({d for _, d in cols})
    if len(distinct) < 2:
        return None
    new_cols = [c for c, d in cols if d == distinct[-1]]
    prev_cols = [c for c, d in cols if d == distinct[-2]]
    if not new_cols or not prev_cols:
        return None
    # 同日期可能有多列（宏追加的是最右一列）⇒ 取最后一列
    return hdr_row, cols, new_cols[-1], prev_cols[-1]


def compare_runs(path_a: str, path_b: str,
                 sheet_names: list[str] | None = None) -> EquivalenceReport:
    """比较两条产出路径的**产品**（同一输入、同一基线 ⇒ 各自追加一期）。

    对每张可比的表：
      · **确定性格**：日期表头的日期集合 + **上一期列**的逐格值 ⇒ 必须**完全一致**；
      · **抽样格**（本期新增列）⇒ **统计等价**（均值按抽样误差定容差）。

    ⚠⚠ **前提（2026-10-20 真机实测补记，误用会假红）**："上一期列逐格相等"这条
    **只在两轨共享同一份抽样时成立** —— 也就是 **T2 阶段 1 的形态**（Python 轨自己
    拥有确定性抽样并写值 ⇒ 两轨的数据列都是确定值）。
    而在 **T1 双轨形态**下（Python 只搬「上次」列、**新列抽样仍由 WPS 的 `RAND()`
    求值** ⇒ 两轨抽样天然不同 ⇒ "上一期列"的值会在 auto-calc 重算后漂移）
    ⇒ **拿本函数当 T1 的等价判据会拿到假红**（实测：4 张表的上一期列差 1e-4 级）。
    ⇒ T1 的验收判据用 `tests/verify_t1_dual_track.py`（A1 平移不变量 + 结构
    + 值级闸），**不要**用本函数的"逐格相等"。

    ⚠ **永不抛错**：任何失败收敛成 ``report.error``（与 readback 同一契约）。
    """
    rpt = EquivalenceReport()
    try:
        import openpyxl  # ADR-3-lazy: openpyxl 较重，延迟导入避免拖慢模块导入
    except Exception as exc:  # noqa: BLE001
        rpt.error = "openpyxl 不可用（%s）" % exc
        return rpt
    try:
        wb_a = openpyxl.load_workbook(path_a, data_only=True, read_only=False)
        wb_b = openpyxl.load_workbook(path_b, data_only=True, read_only=False)
    except Exception as exc:  # noqa: BLE001
        rpt.error = "打开失败（%s: %s）" % (type(exc).__name__, exc)
        return rpt
    try:
        for name in wb_a.sheetnames:
            if name not in wb_b.sheetnames:
                rpt.sheets.append(SheetEquivalence(
                    sheet=name, status="不可比", reason="另一条轨里没有这张表"))
                continue
            if sheet_names is not None and name not in sheet_names:
                continue
            rpt.sheets.append(_compare_sheet(name, wb_a[name], wb_b[name]))
        return rpt
    finally:
        with contextlib.suppress(Exception):
            wb_a.close()
        with contextlib.suppress(Exception):
            wb_b.close()


def _compare_sheet(name: str, ws_a: Any, ws_b: Any) -> SheetEquivalence:
    """比对单张表（确定性格 + 抽样格两段）。"""
    out = SheetEquivalence(sheet=name, status="不可比")
    loc_a = _sheet_columns(ws_a)
    loc_b = _sheet_columns(ws_b)
    if loc_a is None or loc_b is None:
        out.reason = "表头里定位不到「新/旧」两列（可比性不足）"
        return out
    hdr_a, cols_a, new_a, prev_a = loc_a
    _hdr_b, cols_b, new_b, prev_b = loc_b
    # ---- 确定性格 ①：日期表头的日期集合必须一致 ----
    dates_a = sorted({d for _, d in cols_a})
    dates_b = sorted({d for _, d in cols_b})
    if dates_a != dates_b:
        out.status = "不等价"
        out.reason = "日期表头不同：%s vs %s" % (dates_a[-2:], dates_b[-2:])
        out.stat_mismatch = out.reason
        return out
    # ---- 确定性格 ②：上一期列逐格相等 ----
    prev_va = _column_values(ws_a, prev_a, hdr_a + 1)
    prev_vb = _column_values(ws_b, prev_b, hdr_a + 1)
    mismatches: list[str] = []
    checked = 0
    for i, (x, y) in enumerate(zip(prev_va, prev_vb)):
        if x is None and y is None:
            continue
        checked += 1
        if not _same_number(x, y):
            mismatches.append("上一期第 %d 行：%r vs %r" % (i + 1, x, y))
    out.exact_checked = checked
    out.exact_mismatches = mismatches
    if mismatches:
        out.status = "不等价"
        out.stat_mismatch = "上一期列有 %d 格不相等（首条：%s）" % (
            len(mismatches), mismatches[0])
        return out
    # ---- 抽样格：本期新增列的统计等价 ----
    new_va = _column_values(ws_a, new_a, hdr_a + 1)
    new_vb = _column_values(ws_b, new_b, hdr_a + 1)
    out.stat_checked = True
    # ⚠ **走单源**（``stat_equivalent``）—— 闸门与真机对照套件**同一份口径**
    #   ⇒ 判据修正只需改一处（§111 轮：极值分母 + n 门槛曾只改一处 ⇒ 口径漂移）。
    verdict = stat_equivalent(new_va, new_vb)
    out.stat_note = verdict.note
    out.stat_skipped = verdict.skipped
    if not verdict.ok:
        out.status = "不等价"
        out.stat_mismatch = "本期新增列统计不等价：%s" % verdict.reason
        return out
    out.status = "等价"
    return out


__all__ = [
    "EquivalenceReport",
    "SheetEquivalence",
    "StabilityReport",
    "StatProfile",
    "StatVerdict",
    "compare_runs",
    "stat_equivalent",
    "stat_verdict_stability",
]
