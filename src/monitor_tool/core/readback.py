"""写入后回读对账（2026-09-06 全量审查 P0-2）。

背景：run_core 中宏「执行成功」只代表 COM 调用未抛异常；宏内部逐表
``catch(e){continue}`` 可能某张表静默漏写，exe 侧却照常报「完成」。
保存/关闭之后用 openpyxl 只读回读磁盘文件，逐张监测表核对「日期表头
最末列」是否一致——这是校验闭环此前缺失的一环（对齐 verify_dup_e2e.py
的断言思路，生产化为运行期对账）。

设计约束：
  · **纯只读**：openpyxl read_only 模式打开，绝不写盘、绝不改文件；
  · **绝不抛错**：对账是增强可观测性，任何失败（文件被锁、openpyxl
    不认该格式等）都收敛为 report.error 的一行告警，不得影响主流程收尾；
  · **不臆断**：无法确证的数据（如随机扫描行、分析区公式）一律不碰，
    只核对「日期表头行的最末日期」这一个事实。
"""
from __future__ import annotations

import contextlib
import math
import os
from dataclasses import dataclass, field
from typing import Any

from monitor_tool.core.readback_advance import (
    find_not_advanced,
)

# 2026-12-31 A4g：日期表头解析与读回报告模型抽到 readback_models.py（纯搬移，显式再导出）
from monitor_tool.core.readback_models import _HEADER_ROWS as _HEADER_ROWS
from monitor_tool.core.readback_models import _MAX_COLS as _MAX_COLS
from monitor_tool.core.readback_models import ReadbackReport as ReadbackReport
from monitor_tool.core.readback_models import SheetReadback as SheetReadback
from monitor_tool.core.readback_models import _best_header_row as _best_header_row
from monitor_tool.core.readback_models import _header_row_date_cols as _header_row_date_cols
from monitor_tool.core.readback_models import _header_row_dates as _header_row_dates
from monitor_tool.core.readback_models import _norm_date_str as _norm_date_str
from monitor_tool.core.readback_models import _to_date as _to_date
from monitor_tool.core.template_recog import detect_data_sheets


def _open_workbook_readonly(template_path: str) -> tuple[Any, str | None]:
    """只读打开汇总表；失败返回 ``(None, 错误文案)``。

    绝不抛错——对账是增强可观测性，打开失败（文件被锁 / 格式不认）只应收敛成
    一行告警，不得影响主流程收尾。
    """
    if not template_path or not os.path.exists(template_path):
        return None, "文件不存在，无法回读"
    try:
        import openpyxl
        return openpyxl.load_workbook(template_path, read_only=True, data_only=True), None
    except Exception as e:
        return None, f"打开失败（{type(e).__name__}: {e}）"


def _resolve_target_sheets(wb: Any, sheet_names: list[str] | None) -> list[str]:
    """决定本次要核对哪些表。

    ``sheet_names`` 与**自动识别的数据表集合取交集**——开关区块可能覆盖天气查询等
    非数据表（行 1 无日期表头），不排除会常态触发"无日期"假告警（双向验证修复）；
    不在清单内或识别不出的表名一律跳过。

    ⚠ 自动识别**失败**时退回「存在即核对」（宁可多看不误漏），与成功时的交集口径
    不同——这是刻意的降级方向：识别不了 ⇒ 不知道哪些是数据表 ⇒ 只能都看。
    """
    try:
        auto = set(detect_data_sheets(wb))
    except Exception:
        auto = None
    existing = set(wb.sheetnames)
    if sheet_names is None:
        return sorted(auto) if auto is not None else []
    if auto is None:
        return [n for n in sheet_names if n in existing]
    return [n for n in sheet_names if n in auto]


def _collect_sheet_readbacks(wb: Any, names: list[str]) -> tuple[list[SheetReadback], str | None]:
    """逐表读日期表头，装配事实清单；任一张表读取失败即整体失败（返回错误文案）。

    表名来自配置区块而表可能已被用户删 ⇒ 不存在就**如实跳过**，不算漏写。
    """
    existing = set(wb.sheetnames)
    sheets: list[SheetReadback] = []
    for name in names:
        if name not in existing:
            continue
        try:
            dates = _header_row_dates(wb[name])
        except Exception as e:
            return sheets, f"读取表「{name}」失败（{type(e).__name__}: {e}）"
        last = max(dates).strftime("%Y-%m-%d") if dates else None
        first = min(dates).strftime("%Y-%m-%d") if dates else None
        sheets.append(SheetReadback(name=name, last_date=last,
                                    n_dates=len(dates), first_date=first))
    return sheets, None


def _group_families(sheets: list[SheetReadback]) -> tuple[dict[str, str], dict[str, str]]:
    """按**表族**归组，返回 ``(表名→族键, 表名→族内最晚日期)``。

    【O2 修复 · 2026-10-14】原实现拿跨表最晚日期当统一基准判 behind，于是「起始
    日期本就不同」的模板（实测支撑轴力 2021-12 系列 / 其余 2020-08 / 地墙应力
    2020-09）每次逐轮都被判 behind → outcome=warn，而 10/10 表其实各恰好 +2 期
    （误报）。修法：按每表**自己的首个日期**归族（起始日期相同 ⇒ 同族，它们本就
    该同步推进），behind 只在**族内**比较。

    判别力（防"改成永远不报"）：族内真落后仍判红——同族两表末日期
    2020-08-09 / 2020-08-07 → 后者仍进 behind；分属不同族 → **不**判 behind。
    见 ``tests/test_readback_family_guard.py`` 的注入缺陷用例。
    """
    families: dict[str, list[SheetReadback]] = {}
    for s in sheets:
        if s.last_date is None:
            continue
        key = s.first_date or s.last_date      # 起始日期优先，退化用末次
        families.setdefault(key, []).append(s)
    family_of: dict[str, str] = {}
    family_max: dict[str, str] = {}
    for key, members in families.items():
        fam_max = max(m.last_date for m in members if m.last_date)
        for m in members:
            family_of[m.name] = key
            family_max[m.name] = fam_max
    return family_of, family_max


def _judge_expected(expected_last_date: str | None,
                    family_max: dict[str, str],
                    max_date: str | None) -> tuple[str | None, bool | None]:
    """判定「宏报告的追加日期，表内确实写进去了吗」。

    返回 ``(归一化后的预期日期, expected_match)``；``match=None`` 表示**无预期可比**。

    【O2 修复 · 2026-10-14】与 behind 同病根：原实现拿宏返回的**单张表**的追加日期
    去比对**跨表最晚日期** max_date。对「各表起始日期不同」的模板必然不等 —— 真机
    K=2 实测：宏 appended_dates=['2020-09-17','2020-09-18']、表内 max_date=2021-12-20
    （支撑轴力族）⇒ expected_match=False，而 10/10 表其实各恰好 +2 期（误报）。

    修法：只要**任一族**的族内最晚日期等于它就算吻合（宏每轮对每张表都按各自基准
    续列，不同族落在不同日期上本就正常）；所有族的族内最晚都 ≠它，才是真异常。
    """
    if not expected_last_date:
        return None, None
    if not max_date:
        # 有预期但一张表都没读到日期：按不一致处理（除非确实全表为空——
        # 这种极端场景由用户按告警自行核对，宁可吵闹）。
        # 注：max_date 为空 ⟺ 一张表都没读到日期（调用方只在 dated 非空时设它）。
        return None, False
    expected_norm = _norm_date_str(expected_last_date)
    if expected_norm is None:
        # 预期值解析不了：不硬比（宁可不判也不误报），仅保留原值供人工核对
        return None, None
    return expected_norm, any(fam == expected_norm for fam in family_max.values())


def verify_append_readback(template_path: str,
                           sheet_names: list[str] | None = None,
                           expected_last_date: str | None = None,
                           pre_last_dates: dict[str, str] | None = None) -> ReadbackReport:
    """保存后回读汇总表，逐表核对末列日期表头。

    template_path:      已保存的汇总表路径（只读打开）。
    sheet_names:        要核对的表名清单（通常为本次启用的监测表）。None 时自动识别。
    expected_last_date: 宏本轮实际追加的最末日期（逐轮模式由宏返回值提供）。
    pre_last_dates:     宏前**日期值**基线（``readback_pre.capture_pre_last_dates``）。

    永不抛错：所有失败进入 report.error。

    【2026-10-17 拆分】主体 125 行 / cc 39（全仓生产代码最高）拆为五个纯函数：
    ``_open_workbook_readonly`` / ``_resolve_target_sheets`` / ``_collect_sheet_readbacks``
    / ``_group_families`` / ``_judge_expected``。本函数只留编排（装配 → 判定 → 收尾），
    **行为零变更**（87% 覆盖 + 族归组/假绿两组特征化守卫在拆分前后均全绿）。
    """
    rpt = ReadbackReport(expected_last_date=expected_last_date)
    wb, err = _open_workbook_readonly(template_path)
    if wb is None:
        rpt.error = err
        return rpt
    try:
        sheets, err = _collect_sheet_readbacks(wb, _resolve_target_sheets(wb, sheet_names))
        rpt.sheets = sheets
        if err is not None:
            rpt.error = err
            return rpt

        # 【2026-09-17 修复 · 对账假绿】no_dates 必须**无条件**计算。
        # 原实现把 behind / no_dates 一并写在 ``if dated:`` 内，于是当**一张表都
        # 没读到日期**时（dated 为空）两个清单都保持默认空列表，而 ok 属性只检查
        # ``not behind and not no_dates`` → 对账报「全绿」。
        # 实测复现：2 张监测表 n_dates 全 0 → no_dates=[] → ok=True，
        # 摘要里一行告警都没有，与"某表静默漏写"这一最需要被发现的场景无法区分。
        rpt.no_dates = [s.name for s in rpt.sheets if s.last_date is None]
        dated = [s.last_date for s in rpt.sheets if s.last_date]
        if dated:
            rpt.max_date = max(dated)
        rpt._family_of, rpt._family_max = _group_families(rpt.sheets)
        if dated:
            rpt.behind = [s.name for s in rpt.sheets
                          if s.last_date is not None
                          and s.last_date < rpt._family_max.get(s.name, s.last_date)]
        norm, match = _judge_expected(expected_last_date, rpt._family_max, rpt.max_date)
        if norm is not None:
            rpt.expected_last_date = norm
        if match is not None:
            rpt.expected_match = match
        # 【F1-1′】推进量：口径与"只在逐轮判"的理由见 core/readback_advance.py。
        rpt.not_advanced = find_not_advanced(
            rpt.sheets, pre_last_dates, expected_last_date)
        return rpt
    finally:
        # 只读工作簿句柄释放：rpt 已装配完毕并 return，失败最多留个句柄到进程退出。
        with contextlib.suppress(Exception):
            wb.close()


# --------------------------------------------------------------------------- #
# 值级回读（R2-1 · **观察期**）
# --------------------------------------------------------------------------- #
#
# 背景：本模块原有的对账只核对「日期表头行的最末日期」这一个**结构**事实
# （见文件头 docstring「不臆断」段）。于是**一个把新列写成 0 / 写成陈旧值 /
# 整个没写的宏，对账照样判绿** —— 而本工具的交付物就是一张**数据报表**。
#
# 为什么**不在这里**直接判红（而是先"观察期"只报告）：
#   值级判据依赖两件**尚未被真机数据验证过**的前提 ——
#     ① 「上一期」是否就是表头里**次大日期**那一列（表头可能有重复日期 /
#        右侧残留旧日期，见 docs/开发日志.md 2026-10-10 的取证）；
#     ② 新列与上一列的**测点集合是否恒等**（测斜类深度结构会变行数）。
#   这两条若错了，判红就是**误报**；而一个会误报的判官会被加豁免，然后整体失效
#   —— 这正是本仓反复吃过的亏（见 docs/质量流程手册_20261018.md 的"噪音守卫"）。
#   故：**先只报告、不改 outcome**，用真机跑出来的数据把这两条前提**测实**，
#   再决定哪几条够格升为判红。
#
_MAX_ROWS = 5000        # 值级回读的行数上限（防异常大表拖垮回读）


@dataclass
class SheetValueReadback:
    """单张监测表的**值级**回读事实（观察期：只报告，不据此判红）。"""

    name: str
    judged: bool = False           # False = 不可判（定位不到列 / 只有一个日期）
    new_col: int | None = None     # 新一期（最大日期）所在列，1-based
    prev_col: int | None = None    # 上一期（次大日期）所在列，1-based
    n_new: int = 0                 # 新列非空单元格数
    n_prev: int = 0                # 上一列非空单元格数
    missing_rows: int = 0          # 上一列有值而新列没有的行数（疑似漏写）
    nonfinite: int = 0             # 新列里的 NaN / ±inf（防御性兜底：xlsx 实际装不下）
    error_cells: int = 0           # 新列里的 **Excel 错误值**（#REF!/#N/A…）—— 本域真实的"脏值"
    identical_to_prev: bool = False  # 新列与上一列逐格相同（疑似"平推拷贝"）
    note: str = ""                 # 不可判 / 异常的原因


# --------------------------------------------------------------------------- #
# 【R2-1 · 半开档开关】
# --------------------------------------------------------------------------- #
# 值级判官分三档放量（路线图 §R2-4）：观察期（只报告）→ 半开（V1/V2 判红进 outcome=warn）
# → 全开（V1-V5 全判）。**每档的退出条件都是硬门槛**，不靠"感觉差不多"。
#
# ⚠ **半开档的开启条件**是「**连续 30 次真机运行零误报**」
#   （台账：logs/uat_value_readback_batch.json，由 tools/_uat_value_readback_batch.py 累计）。
#   实测：2026-10-20 凌晨**连跑 30 轮全干净**（10 张表可判、0 迹象）⇒ **判据达成**
#   ⇒ 开关**已开启**（V1/V2 自此进 outcome=warn）。
#   ⚠ 中途被中断过两次（批次进程被运行时取消），台账**连续数归零**后重跑补齐 ——
#     刻意**不**把"跑失败的轮次"当成"不算失败"来凑数：那是"改判据来消红"，
#     正是本仓反复吃亏的形态。跑不成 ⇒ 不构成证据 ⇒ 不计入连续数。
#   ⇒ 再次开启的条件：重跑满 30 轮连续零误报，并在提交信息里写明台账轮次。
VALUE_READBACK_V1V2_JUDGE = True


@dataclass
class ValueReadbackReport:
    """一次值级回读的完整结论（观察期）。"""

    sheets: list[SheetValueReadback] = field(default_factory=list)
    error: str | None = None

    @property
    def judged_sheets(self) -> list[SheetValueReadback]:
        """本次**可判**的表（定位到了新旧两列、读到了值）。

        不可判的表不在此列 —— 它们走 ``summary_lines`` 的"不可判"分支单独报出，
        避免被"可判表全绿"淹没。
        """
        return [s for s in self.sheets if s.judged]

    @property
    def findings(self) -> list[SheetValueReadback]:
        """有"值得看一眼"的迹象的表（观察期只报告，**不据此改 outcome**）。"""
        return [s for s in self.sheets
                if s.judged and (s.missing_rows or s.nonfinite or s.error_cells
                                 or s.identical_to_prev)]

    @property
    def v1_v2_findings(self) -> list[SheetValueReadback]:
        """**半开档**的判红口径：**V1（漏写）+ V2（错误值 / 非有限值）**。

        【R2-1 · 2026-10-20 升第 ② 档】
        路线图 §R2-4 的分档表：「半开 = 全部表启用，但**只判 V1/V2**（填充完备 + 数值健全）
        ⇒ 判红进 ``outcome=warn``」；退出条件是「连续 30 次真机运行零误报」
        —— 实测**连续 30 轮零误报**（真模板 + 真 WPS，10 张表可判、0 迹象），
        故 V1/V2 自此**进 outcome**。

        ⚠ **`identical_to_prev`（平推拷贝）属 V3 类（限差），**不进**本档**：
        它要判断"新列与上期的差是否在容差内"，而"哪一列是累计量"**因表而异**
        （位移 F/G、轴力 OFFSET+RAND、测斜 H 列高斯）⇒ 尚未能判。
        ⚠ V1/V2 只把基调压到 **warn**（不是 fail）：数据仍然落盘，UI 仍显示"完成（带告警）"。
        """
        return [s for s in self.sheets
                if s.judged and (s.missing_rows or s.error_cells or s.nonfinite)]

    @property
    def ok(self) -> bool:
        """观察期语义：只表示"**没有发现迹象**"，**不是**"值一定对"。

        ⚠ 不可判（judged=False）**不算** ok —— 不可判必须被看见，不能当"没问题"。
        """
        if self.error is not None:
            return False
        if any(not s.judged for s in self.sheets):
            return False
        return not self.findings

    def summary_lines(self) -> list[str]:
        """生成值级回读的可读结论（纯函数，供日志/摘要共用）。

        ⚠ 文案**刻意**带"不等于数值正确"字样：读者不得把
        "未发现异常迹象"读成"数值已校验通过"（本模块是**增量**证据，不是全量证明）。
        ⚠ **档位标记跟随开关**：开着说"V1/V2 判红"、关着说"观察期·只报告"。
        写死一个档位就是在**说谎**（关着的时候还说"判红"，用户会以为它会影响结果）。
        """
        lines: list[str] = []
        if self.error is not None:
            return ["! 值级回读未完成：%s（未做任何数值校验，不等于数值正确）" % self.error]
        if not self.sheets:
            return ["值级回读：未识别到监测表（跳过数值校验）"]
        judged = self.judged_sheets
        stage = ("V1/V2 判红，V3 类只报告" if VALUE_READBACK_V1V2_JUDGE
                 else "观察期·只报告（不影响结果）")
        lines.append("值级回读（%s）：%d/%d 张表可判。" % (stage, len(judged), len(self.sheets)))
        for s in self.sheets:
            if not s.judged:
                lines.append("  · %-24s 不可判：%s" % (s.name, s.note or "未知原因"))
        for s in self.findings:
            bits = []
            if s.missing_rows:
                bits.append("疑似漏写 %d 行" % s.missing_rows)
            if s.error_cells:
                bits.append("Excel 错误值 %d 处" % s.error_cells)
            if s.nonfinite:
                bits.append("非有限值 %d 处" % s.nonfinite)
            if s.identical_to_prev:
                bits.append("与上一期逐格相同（疑似平推拷贝）")
            lines.append("  ! %-24s %s（新列 %s 格 / 上一列 %s 格）"
                         % (s.name, "、".join(bits), s.n_new, s.n_prev))
        if not self.findings and judged:
            lines.append("  未发现异常迹象（**不等于**数值一定正确）。")
        return lines


def _column_values(ws: Any, col: int, min_row: int) -> list[Any]:
    """读某一列的**数据行**值（1-based 列号；**从 min_row 起**，即表头行之后）。

    ⚠ **必须排除表头行**：表头格里是**日期**，若把它当"这一期的数据值"，
    则计数会多 1、且"逐格相同"比较必然不等（两个日期不同）⇒
    「平推拷贝」这条最有价值的判据会被表头**系统性打歪**。

    **永不抛**；读失败返回空列表。
    """
    out: list[Any] = []
    with contextlib.suppress(Exception):
        for row in ws.iter_rows(min_row=min_row, max_row=_MAX_ROWS,
                                min_col=col, max_col=col, values_only=True):
            out.append(row[0] if row else None)
    return out


def _is_nonfinite(v: Any) -> bool:
    """是否是 NaN / ±inf（整数与布尔不算）。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return not math.isfinite(float(v))
    except (TypeError, ValueError, OverflowError):
        return False


# Excel / WPS 的**公式错误值**。本域真正的"脏值"形态是它们，而不是 inf/NaN：
# xlsx 的数值格**根本装不下** inf/NaN（openpyxl/WPS 都会写成空或错误），
# 但**错误值会以字符串形态落盘并被原样读回**。
# 实证出处：docs/用户手册.md K1（地墙应力计算表 175 处 `#REF!`）、
# K1b（水压力计算表 2 处 `#N/A`）—— 这两类才是本项目真实发生过的脏值。
_EXCEL_ERRORS = ("#REF!", "#DIV/0!", "#N/A", "#VALUE!", "#NAME?", "#NULL!", "#NUM!")


def _is_excel_error(v: Any) -> bool:
    """是否是 Excel 公式错误值（``#REF!`` / ``#N/A`` …）。

    ⚠ **这才是本域的"脏值"判据**（``_is_nonfinite`` 只是防御性兜底）：
    xlsx 装不下 inf/NaN，所以"宏写了 NaN"在这条链路上**不可能发生**；
    而"宏写了 #REF!"**真实发生过**（见用户手册 K1/K1b）。
    """
    if not isinstance(v, str):
        return False
    s = v.strip().upper()
    return any(s.startswith(e) for e in _EXCEL_ERRORS)


def verify_values_readback(template_path: str,
                            sheet_names: list[str] | None = None) -> ValueReadbackReport:
    """值级回读（**观察期**）：逐表比对「新一期列」与「上一期列」。

    产出三类**迹象**（都只是迹象，不等于缺陷）：

      · ``missing_rows`` —— 上一期有值、新一期没有的行数（疑似逐点 ``catch(e){continue}`` 漏写）
      · ``nonfinite``    —— 新一期里的 NaN / ±inf（脏值）
      · ``identical_to_prev`` —— 新一期与上一期**逐格相同**（疑似"平推拷贝"：
        用户手册 §4.1 记载的历史宏缺陷就是把上一列的值原样拷到新列）

    **永不抛错**：任何失败都收敛成 ``report.error``（本模块的既有契约）。
    """
    rpt = ValueReadbackReport()
    wb, err = _open_workbook_readonly(template_path)
    if wb is None:
        rpt.error = err
        return rpt
    try:
        names = _resolve_target_sheets(wb, sheet_names)
        for name in names:
            s = SheetValueReadback(name=name)
            rpt.sheets.append(s)
            try:
                hdr_row, hdr_vals = _best_header_row(wb[name])
                cols = []
                for i, v in enumerate(hdr_vals, start=1):
                    d = _to_date(v)
                    if d is not None:
                        cols.append((i, d))
            except Exception as e:  # noqa: BLE001  单表失败不影响其它表
                s.note = "读表头失败（%s: %s）" % (type(e).__name__, e)
                continue
            if not cols:
                s.note = "表头行没有可解析的日期列"
                continue
            distinct = sorted({d for _, d in cols})
            if len(distinct) < 2:
                s.note = "只有 1 个日期列，缺「上一期」可比列"
                continue
            new_date = distinct[-1]
            prev_date = distinct[-2]
            new_cols = [c for c, d in cols if d == new_date]
            prev_cols = [c for c, d in cols if d == prev_date]
            if not new_cols or not prev_cols:
                s.note = "日期列定位失败"
                continue
            # 同日期可能有多列（重复表头行 / 点号行）：取**最后一列**（宏追加的是最右）
            s.new_col = new_cols[-1]
            s.prev_col = prev_cols[-1]
            try:
                new_vals = _column_values(wb[name], s.new_col, hdr_row + 1)
                prev_vals = _column_values(wb[name], s.prev_col, hdr_row + 1)
            except Exception as e:  # noqa: BLE001
                s.note = "读列值失败（%s: %s）" % (type(e).__name__, e)
                continue
            s.n_new = sum(1 for v in new_vals if v is not None)
            s.n_prev = sum(1 for v in prev_vals if v is not None)
            s.nonfinite = sum(1 for v in new_vals if _is_nonfinite(v))
            s.error_cells = sum(1 for v in new_vals if _is_excel_error(v))
            same = 0
            for a, b in zip(new_vals, prev_vals):
                if b is None:
                    continue
                if a is None:
                    s.missing_rows += 1
                    continue
                if a == b:
                    same += 1
            # 逐格全同 ⇒ 疑似平推拷贝（但"全 0"可能是合法的静默值，故排除）
            compared = sum(1 for b in prev_vals if b is not None)
            if compared and same == compared:
                nonzero = any(isinstance(v, (int, float)) and v != 0 for v in new_vals)
                s.identical_to_prev = bool(nonzero)
            s.judged = True
        return rpt
    finally:
        with contextlib.suppress(Exception):
            wb.close()


__all__ = [
    "ReadbackReport",
    "SheetReadback",
    "ValueReadbackReport",
    "SheetValueReadback",
    "verify_append_readback",
    "verify_values_readback",
]
