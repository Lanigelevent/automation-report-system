# -*- coding: utf-8 -*-
"""运行钩子与运行上下文（从 run_core.py 抽出）"""
from __future__ import annotations

import contextlib
import os
import subprocess
import time
from collections.abc import Callable
from typing import Any

from monitor_tool.core.com_support import CO_E_NOTINITIALIZED, win32com
from monitor_tool.core.constants import PROG_IDS

# 【2026-10-03 工程化轮】归一化收进 core.run_params（单一权威源，桌面面板/Web API/
# 本入口三处共用）。保留原名再导出：PYZ 门禁按 `normalize_pdf_mode` 字节锚定本模块、
# test_gui_logic 源码守卫锚定 `normalize_pdf_mode(cfg.pdf_mode)` 调用点 ——
# 属 ADR-6「防误删锚点」式 import，删除前必须先迁移两处守卫。
# （另：本符号在下方 `pdf_mode = normalize_pdf_mode(...)` 处也有真实调用，
#   故 F401 并不成立 —— 2026-10-06 据此删除了早已失效的 pyflakes 抑制注释。）
# 【2026-10-23】运行记录（审计留痕）：每次运行落一份可导出的 JSON。
# 【行数债轮 · 2026-10-24】RunConfig / RunResult / T1 状态三态已搬到 run_result.py
#   （纯搬移：字段、默认值、outcome 判定、摘要文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `from ...run_core import RunResult` 零改动）
# ============================================================================
# 【行数债轮 · 2026-10-24】逐轮执行链已搬到 run_rounds.py
#   （纯搬移：判定/顺序/回退条件/日志文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `run_core.should_intermediate_save` 等引用零改动）
# ============================================================================
# ============================================================================
# 【行数债轮 · 2026-10-24】会话生命周期已搬到 run_session.py
#   （纯搬移：判定/顺序/回退条件/异常语义/日志文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `run_core._open_session` 等引用零改动）
# ============================================================================
# ============================================================================
# 【行数债轮 · 2026-10-24】T1 平移链已搬到 run_shift.py
#   （纯搬移：判定/顺序/回退条件逐字未改；本模块继续暴露同名 ⇒ 外部零改动）
# ============================================================================
# ============================================================================
# 【行数债轮 · 2026-10-24】单趟执行链已搬到 run_single.py
#   （纯搬移：判定/顺序/回退条件/日志文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `run_core._recalc_daily` 等引用零改动）
# ============================================================================
# 2026-10-17 P0-1：结构化日志上下文（utils 层叶模块，无反向依赖，符合 ADR-3）
# 【W0-3 · 2026-10-30】生产 COM 超时护栏：WPS 无响应时让任务干净失败（R-1）。
# 本模块接入两处：RunHooks.open_workbook（Workbooks.Open）与 run_core 入口的
# reset_guard（每个任务线程各有一份 wedged 状态，运行开始时必须清零）。
from monitor_tool.wps import com_guard
from monitor_tool.wps.wps_pdf import (
    export_pdf_via_com,
    export_pdf_via_wps_ui,
)

# 2026-09-02（ADR-3）：CONFIG_SHEET 纯常量单源在 core.constants（下行直连）。
# 2026-09-06 遗留③收口：运行时函数同样**直连具体子模块**、不再经 wps_automation
# 聚合层——聚合层是对外的兼容面，core 作为内部消费者没有任何理由依赖它。
# 属地：弹窗看门狗/PID → wps_window；PDF 导出 → wps_pdf；COM 安全包装/查询日期 → wps_com。
# ⚠ 【行数债轮 · 2026-10-24】看门狗时限/超时留痕/弹窗留痕三件套已随
#   ``_start_watchdog`` / ``_wind_down`` 搬到 core/run_session.py ⇒ 此处只留
#   ``_get_wps_pids``（run_core 主体 S0 装配里直接用）。

XL_CALC_AUTOMATIC = -4105      # xlCalculationAutomatic

# 【2026-10-18 立项 · 2026-10-20 启用】T1「宏期 MANUAL + Python 预平移」是否启用。
#
# 机制：宏前由 Python 把「本次/本期」列的值平移到「上次/上期」列（复刻宏的配对语义），
# 随后宏期切 `Calculation=MANUAL`（宏内数千次写入不再逐格重算），宏后一次显式重算 +
# 恢复原计算模式。实测墙钟 283s → 56s（5.1×）。
#
# 为什么 2026-10-18 曾默认 **False**：该优化要求 Python 的平移与宏的平移**逐表同源**，
# 而当时审查发现判据两条不同源（宏有三重跳过、Python 只按表名；漏 4 张「本期↔上期」表），
# 且预平移写入路径**零用例覆盖**、真机 oracle 缺失。任一情形都会让「上次」列永久停在
# 错值而**无任何报错** —— 速度必须让位于数据正确。
#
# 2026-10-20 重新启用前，四条前置**全部闭合**（证据在仓内，可复跑）：
#   ① 与宏同源：逐条比对模板 JSA 的 `_mfShiftCurrentToPrevious`（`template_patch._read_bin_js`
#      + `brace_extract`）⇒ 写路径改为「只写非空源行 / 头部连续段二维数组写 / 段后逐格 /
#      无『值相同跳过』捷径」，与宏逐条一致；
#   ② 表覆盖：宏按**表头**配对（与表名无关），生产模板 10 张监测表均有「本次↔上次」表头对
#      ⇒ 旧「按表名漏 4 张」的表述已过期；
#   ③ 写路径行为守卫：`tests/test_prefill_shift.py`（26 条假 COM 用例，13 项变异全部判红）；
#   ④ 真机双轨等价闸：`tests/verify_t1_dual_track.py`（已纳入 E2E 组）——
#      标准模板 A 115.2s / B 25.6s，A1 不变量 20 组 / 916 格 / 0 差异；
#      生产汇总表 A 14.3s / B 10.0s，A1 不变量 6 组 / 40 格 / 0 差异；
#      值级闸 `verify_dual_tolerance_live.py --t1`、`verify_data_correctness_live.py --t1` 全 PASS。
#
# ⚠ 仍未启用 T1 的路径：逐轮模式（`rounds>1`）**恒走 auto-calc**（宏末 `MF_FixRateFormula`
# 会改「上次」列指向，MANUAL 下不重算会污染下一轮基线）——见 `_run_single` 的分支注释。
# 回退开关：置 False 即回到改前那条长期 E2E 验证的 auto-calc 路径（行为逐字一致；
# `test_t1_flag_off_makes_zero_calculate_calls` 守着这一点）。回退**不是**零成本的：
# 每次运行会慢约 4~5 倍，但数据路径不变。
T1_MACRO_MANUAL_ENABLED = True
XL_CALC_MANUAL = -4135         # xlCalculationManual（【T1 · 2026-10-18】宏期计算模式治理）


# 竞品表格软件探针：Excel 核对真实 EXCEL.EXE 路径（防 WPS 抢注误报），
# LibreOffice 按 ProgID 存在性；只读注册表，不创建 COM、不启动进程。
_RIVAL_PROGIDS = {
    "excel": "Excel.Application",
    "libreoffice": "com.sun.star.ServiceManager",
}

# Excel 版本化 ProgID：Generic ProgID 可能被 WPS 抢注，但真实 Office 仍可能注册版本化项。
_EXCEL_PROGID_CANDIDATES = (
    _RIVAL_PROGIDS["excel"],
    "Excel.Application.16",
    "Excel.Application.15",
    "Excel.Application.14",
)




def _rc():
    """惰性取 run_core 模块（ADR-3-lazy：测试按模块属性 patch，需动态解析）。"""
    from monitor_tool.core import run_core  # ADR-3-lazy: 测试 patch 面在 run_core 命名空间
    return run_core


class RunHooks:
    """run_core 外部副作用的 seam（可注入，生产默认走真实 WPS COM）。

    背景：run_core 在重构前是 439 行的主链路编排函数，此前**零行为测试**——只能靠
    约 6 分钟/轮的 COM 端到端验证。本类把「启动 WPS」「打开工作簿」两个外部
    副作用点抽出来，测试时注入 fake 即可在无 WPS 环境下验证编排逻辑
    （轮次推进、日期处理、进度回调、错误处理、退出/清理铁律），获得秒级回归。

    生产调用不传 _hooks -> 使用本类默认实现 -> 行为与改造前完全一致。
    """

    def start_app(self) -> Any:
        """Dispatch 并返回 WPS 应用对象（按 ``PROG_IDS`` 顺序逐个尝试）。

        只允许 dispatch **表格类** ProgID：WPS 的文字/表格/演示三组件共用同一个
        ``wps.exe``，靠启动开关区分；误 dispatch 到文字或演示后，``app.Workbooks``
        等表格属性会报 ``AttributeError``（约束见 ``constants.PROG_IDS``）。

        全部 ProgID 失败时进入便携版兜底（探测本机 exe → 启动 → 自注册后重试一次）；
        仍失败则抛**带指引**的 ``RuntimeError``。刻意不返回半可用对象、不静默降级 ——
        上层据此如实报告，避免"看起来启动成功但什么也做不了"。
        """
        app = None
        last_err = None
        for prog in PROG_IDS:
            try:
                app = win32com.client.Dispatch(prog)
                break
            except Exception as e:
                last_err = e
        if app is None:
            # 2026-09-05 加强：Dispatch 全部失败（常见于便携版/未注册 ProgID 的 WPS）
            # 的最后兜底——探测本机 WPS exe 并启动使其自注册 ProgID 后重试一次。
            launched = _rc().RunHooks._try_launch_portable_wps()
            if launched is not None:
                return launched
            raise RuntimeError(self._start_failure_hint(last_err))
        return app

    @staticmethod
    def _try_launch_portable_wps() -> Any:
        """Dispatch 全部失败后的最后兜底：探测本机 WPS 安装/便携 exe 并启动，
        使其自注册 COM ProgID 后重试 Dispatch。仅失败路径触发，成功路径不进入。

        设计约束（不与主流程耦合、不掩盖失败）：
        - 全程最佳努力：探测/启动/重试任一步异常都静默回落，最终仍走原错误提示；
        - 启动用 Popen 非阻塞拉起，仅给 2.5s 自注册窗口期，不无限等待；
        - 非 Windows 或本机无 WPS exe 时返回 None（glob 命中为空），不误启动任何程序。"""
        for exe in _rc()._probe_wps_exe_candidates():
            # 拉不起来就跳这一个候选（**不**进入下面的自注册等待与重试，否则会为
            # 一个没启动的进程白等 2.5s）；全失败则返回 None，由 start_app 抛出
            # 带指引的 RuntimeError —— 失败全程由上层如实报告。
            launched = False
            with contextlib.suppress(Exception):
                subprocess.Popen([exe], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True)
                launched = True
            if not launched:
                continue
            time.sleep(2.5)  # 给 WPS 自注册 ProgID 的窗口期
            for prog in PROG_IDS:
                # 逐个 ProgID 尝试；全失败则落到循环外的 return None（→ 上层报错）。
                app = None
                with contextlib.suppress(Exception):
                    app = win32com.client.Dispatch(prog)
                if app is not None:
                    return app
        return None

    # 注入 seam：测试可替换为假探测结果，避免依赖本机真实安装的软件。
    _detect_rivals: Callable[[], list[str]] | None = None

    @staticmethod
    def _start_failure_hint(last_err: Any) -> str:
        """构建「启动 WPS 失败」的提示文案，按本机实际环境给出针对性归因。

        背景（2026-09-02 兼容性评估结论）：本工具的核心流程依赖**模板内嵌的 WPS 专有
        JSA 宏**（JavaScript，存于 ``xl/JDEData.bin``）。Microsoft Excel 使用 VBA、
        LibreOffice 使用 Basic/UNO，二者均**无法加载执行 JSA 宏**，因此本工具在
        Excel / LibreOffice 环境下**不可用**——这是脚本语言层面的硬阻断，不是 COM
        接口差异，无法通过兼容层绕过。

        此前失败提示一律为「请确认已安装 WPS Office」，若用户装了 Excel 会产生误导
        （以为装了 Excel 就能跑）。此处改为探测本机是否装有竞品，给出明确归因。
        探测只**读取注册表**（HKCR 下的 ProgID 是否存在），不启动任何进程、无副作用。
        """
        base = "无法启动 WPS 表格（已尝试：{}）。\n".format("/".join(PROG_IDS))

        # 归因顺序：**先看错误码本身，再看环境**（2026-09-17 真机教训）。
        # CO_E_NOTINITIALIZED 时本机 WPS 明明完全可用，旧文案却报
        # 「请安装 WPS Office」，把排查方向整个带偏到"环境没装"，
        # 而真因是**调用线程没有 CoInitialize**（Web 外壳的任务线程就漏了这一步）。
        if getattr(last_err, "args", None) and last_err.args and last_err.args[0] == CO_E_NOTINITIALIZED:
            return (base +
                    "根因是 **COM 单元未初始化**（CO_E_NOTINITIALIZED / "
                    "0x800401F0，即「尚未调用 CoInitialize」）：COM 调用发生在一个"
                    "没有做过 CoInitialize 的线程上。\n"
                    "正确做法：在该线程内用 "
                    "`from monitor_tool.core.com_support import com_initialized`，"
                    "以 `with com_initialized():` 包住 COM 调用。\n"
                    "**这与「有没有装 WPS」无关**，本机 WPS 可能完全正常。\n"
                    f"最后错误: {last_err}")

        rivals = (_rc().RunHooks._detect_rivals or _rc().detect_rival_spreadsheets)()

        reasons = []
        if "excel" in rivals:
            reasons.append(
                "检测到本机装有 Microsoft Excel，但**本工具不能在其上运行**：\n"
                "模板内嵌的是 WPS 专有的 JSA（JavaScript）宏（xl/JDEData.bin），"
                "Excel 使用 VBA，无法加载执行，追加日期列与预填数据的核心流程将完全失效。")
        if "libreoffice" in rivals:
            reasons.append(
                "检测到本机装有 LibreOffice，但**本工具不能在其上运行**：\n"
                "LibreOffice 走 UNO 接口（非 COM），且其宏体系不支持 WPS 的 JSA 宏。")
        if not reasons:
            reasons.append("未检测到 WPS 表格，请安装 WPS Office 后重试。")
        else:
            reasons.append("请安装 WPS Office 后重试。")
        return base + "\n".join(reasons) + f"\n最后错误: {last_err}"

    def sleep(self, sec: float) -> None:
        """可注入的时间等待。默认真实 sleep；测试可替换为 no-op 以获得秒级回归。

        主链路含 18 处 time.sleep，且 PDF 导出内部还有轮询等待（_wait_pdf_stable
        timeout=6s）——若不把"时间"做成 seam，fake 测试会被真实等待拖到分钟级。
        """
        time.sleep(sec)

    def pdf_exporter(self, pdf_mode: str) -> Any:
        """返回 PDF 导出函数（"dialog" 走原生对话框，其余走 COM 直出）。"""
        return export_pdf_via_wps_ui if pdf_mode == "dialog" else export_pdf_via_com

    def open_workbook(self, app: Any, path: str, *, trust_macros: bool = False) -> Any:
        """打开工作簿：按信任级别禁用宏/自动链接并设置 COM AutomationSecurity。"""
        # 【P0-4 修复】打开工作簿期间**禁用文档宏与自动链接**。
        # msoAutomationSecurityForceDisable = 3（WPS/Excel COM 常量）。
        # 原实现全仓从未设置 AutomationSecurity（grep 0 命中），且用
        # `UpdateLinks=1` + `AskToUpdateLinks=False`：攻击者投递一个含自动宏或
        # DDE 链接的第三方 xlsm（`dailyPath` 曾是任意绝对路径），经 /api/tasks
        # 即可以**运行本工具的登录用户身份**执行任意代码。
        #
        # 【2026-10-12 真机 E2E 实测修正】⚠ **不能对自家汇总表也用 3**。
        # AutomationSecurity 决定的是「该工作簿打开时其宏可否运行」，是**按工作簿**
        # 生效的，不是"仅打开瞬间"的开关：用 3 打开带宏的 .xlsm 之后，
        # 后续 ``Application.Run("MF_…")`` 一律失败。实测真机 WPS 12.1.0.28488：
        #   RuntimeError: 无法执行宏 MF_AppendNextDateColumn（第 1 轮）
        #   日期列增量不变 / PDF 产出 0 份 / 回读对账全错
        # —— 即整条"追加日期列"主功能被打断。而汇总表的宏**正是本工具的功能本体**，
        # 禁掉它等于把工具改成不可用。
        # 故按信任级别区分：
        #   · 汇总表（trust_macros=True）→ msoAutomationSecurityLow(1)，放行自家宏；
        #   · 日报表等第三方文件（默认）→ ForceDisable(3) + UpdateLinks=0，
        #     即原先要防的攻击面（外部投递的 xlsm 在打开时执行任意代码）。
        # 另外 UpdateLinks=0 对两者都保留：靠 Activate + 手动重算维持联动，
        # 不应静默跟随外部链接。
        prev = _rc()._set_automation_security(app, 1 if trust_macros else 3)
        try:
            # 【W0-3 · 2026-10-30】真实 COM 走超时护栏：网络盘/大文件卡住时
            # ``Workbooks.Open`` 同样可能**永久不返回**（实测 WPS 忙时整条打开链挂死）。
            # 返回的 Workbook 是 COM 对象 ⇒ 护栏以 ComRef 封送回本线程，必须 unwrap。
            if com_guard.is_com_object(app):
                return com_guard.unwrap(com_guard.guard_com_call(
                    app, ("Workbooks", "Open"),
                    Filename=path,
                    UpdateLinks=0, ReadOnly=False,
                    AddToMru=False, IgnoreReadOnlyRecommended=True,
                    timeout=com_guard.open_timeout(),
                    operation="打开工作簿 %s" % os.path.basename(path)))
            return app.Workbooks.Open(
                Filename=path,
                UpdateLinks=0, ReadOnly=False,
                AddToMru=False, IgnoreReadOnlyRecommended=True)
        finally:
            _rc()._set_automation_security(app, prev)


class _RunContext:
    """run_core 的执行上下文（阶段 2）。

    run_core 的「逐轮」与「单趟」两个分支依赖几乎相同的运行态变量（实测 18 个），
    说明二者共享同一套上下文。此前用嵌套函数 + 闭包（方案 B）虽然零传参风险，
    但主体行数不降（重构前实测 439 -> 432，因为嵌套函数仍计入主体）。

    本类把这些运行态收敛为一个对象，使两个分支可提升为**模块级函数**：
      · 主体行数真正下降（分支代码移出 run_core）
      · 分支逻辑可脱离原 439 行主函数独立理解与测试

    字段缺失一律为 None；装配点集中在 run_core 内一处，便于核对。
    """

    # 2026-09-02 阶段 3 追加 rounds / switch_entries / enabled_n：逐轮分支提升为
    # 模块级 _rc()._run_rounds 后，这三个原本的 run_core 局部变量需随上下文一同注入。
    #
    # 【ADR-6 · 2026-10-09】run_core 拆分（零行为变更）再追加 7 个字段：S5–S8 抽为
    # 模块级 _rc()._prepare_execution(ctx) 后，配置表对象与静默模式三元组、以及 S6 写回
    # 所需的三个面板入参都需跨函数边界随 ctx 走（config_values / sheet_values /
    # config_label_map 既不来自 cfg 也不来自任何已有字段，只能就近 slots 化；
    # 相比给 _rc()._prepare_execution 加参数，这是零行为变更且与既有风格一致的选择）。
    __slots__ = ("_calc_orig", "_calc_touched", "_cancelled", "_macro", "_pdf_export", "_pre_last_dates", "_silent_created", "_silent_orig", "_silent_row", "_t1_shift_plan", "_t2_pre_dates", "_t2_seeds", "app", "cfg_sheet", "config_label_map", "config_values", "daily_path", "dwb", "enabled_n", "export_pdf", "hooks", "intermediate_save_off", "last_save_at", "macro", "main_hwnd", "pdf_append_date", "pdf_path", "pids", "progress_cb", "random_notes", "random_seed", "random_values", "recalc_mode", "restore_snapshot", "result", "rounds", "rounds_saved", "sheet_values", "sleep_scale", "switch_entries", "template_path", "tpl_mtime0", "tpl_size0", "wb", "weather_fetch")

    # PEP 526 注解（与 __slots__ 一一对应、只注解不赋值故不冲突）：让 mypy 看见
    # setattr 形态 __init__ 写入的字段类型；result 的类型即两个分支累加事实的载体。
    _cancelled: Any
    #: 【A-29②】注入的天气取数回调（None ⇒ 不接管）。必须列进 __slots__，否则 setattr 抛错被吞。
    weather_fetch: Any
    _macro: Any
    _pdf_export: Any
    # S7 静默模式三元组：配置表行号 / 运行期前的值 / 是否为本会话补建。
    _silent_created: Any
    _silent_orig: Any
    _silent_row: Any
    # 【T1 · 2026-10-20】预平移的事后校正计划（每对列的平移前两侧快照）。
    # 宏跑完后由 _run_single 的 finally 消费；预平移失败时不挂（已当场回滚）。
    _t1_shift_plan: Any
    # 【T2 · 2026-10-21】A 层「宏前日期快照」：{表名: 行1首段连续日期列的最右列号}。
    # ⚠ **必须列进 __slots__**：漏列 ⇒ setattr 抛 AttributeError 被吞
    #   ⇒ 快照永远缺失 ⇒ 接线层按"缺快照"跳过**每一张表**（A 层静默不工作）。
    _t2_pre_dates: Any
    # 【F1-1′ · 2026-12-11】宏前**日期值**基线：{表名: YYYY-MM-DD}。
    # ⚠ 与 _t2_pre_dates 不同：那个存**列号**（A 层抽样用），这个存**日期值**（对账推进量用）。
    # ⚠ **必须列进 __slots__**：漏列 ⇒ setattr 抛 AttributeError 被吞 ⇒ 基线永远缺失
    #   ⇒ 对账按「无基线」跳过每一张表（F1-1′ 静默不工作）。同 _t2_pre_dates 的教训。
    _pre_last_dates: Any
    # 【2026-10-21】A 层抽样的「按轮次种子缓存」。⚠ **必须列进 __slots__**：
    # 漏列 ⇒ `setattr` 抛 AttributeError 被吞 ⇒ 缓存每次重建 ⇒ 「同一轮内固定」
    # 这条性质**静默失效**（2026-10-21 真机日志抓出：各表种子各不相同）。
    _t2_seeds: Any
    app: Any
    # S5 按内容指纹定位到的配置表对象。
    cfg_sheet: Any
    config_label_map: Any
    config_values: Any
    daily_path: Any
    dwb: Any
    enabled_n: Any
    export_pdf: Any
    hooks: Any
    macro: Any
    main_hwnd: Any
    pdf_append_date: Any
    pdf_path: Any
    pids: Any
    progress_cb: Any
    # ADR-1 决策①：随机参数与其归一留痕（随 ctx 跨到 _rc()._inject_random_values）。
    random_notes: Any
    random_values: Any
    # 【2026-10-18】确定性随机种子（0=真随机）；__slots__ 已同步，漏加会 AttributeError。
    random_seed: Any
    recalc_mode: Any
    result: Any
    rounds: Any
    # S6 工作表开关写回的入参（{工作表名: bool}），随 S6 一并下沉到 _rc()._prepare_execution。
    sheet_values: Any
    sleep_scale: Any
    switch_entries: Any
    template_path: Any
    # 会话起始的磁盘快照（mtime/size）。放在 ctx 上而非 run_core 局部的原因：
    # 中间保存（A1）会刷新磁盘快照，若基线仍留在局部变量里，中间保存后收尾的
    # 「外部改动校验」会拿陈旧基线比对**自己刚写的文件**，必然误判为"被外部修改"
    # 而中止保存 —— 那是 A1 直接引入的新数据丢失路径。单一来源在 ctx。
    tpl_mtime0: Any
    tpl_size0: Any
    # A1 中间保存状态：已落盘轮数 / 上次落盘时刻 / 熔断标志（失败一次后不再尝试）。
    rounds_saved: Any
    last_save_at: Any
    intermediate_save_off: Any
    wb: Any

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))
