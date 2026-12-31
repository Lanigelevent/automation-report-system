"""核心运行逻辑：run_core（逐轮追加 + 日报表联动刷新 + PDF 导出）及其辅助（重算、计时）。"""

from __future__ import annotations

import datetime
import os
import time
from typing import Any

from monitor_tool.core.readback_pre import capture_pre_last_dates

# 【2026-10-03 工程化轮】归一化收进 core.run_params（单一权威源，桌面面板/Web API/
# 本入口三处共用）。保留原名再导出：PYZ 门禁按 `normalize_pdf_mode` 字节锚定本模块、
# test_gui_logic 源码守卫锚定 `normalize_pdf_mode(cfg.pdf_mode)` 调用点 ——
# 属 ADR-6「防误删锚点」式 import，删除前必须先迁移两处守卫。
# （另：本符号在下方 `pdf_mode = normalize_pdf_mode(...)` 处也有真实调用，
#   故 F401 并不成立 —— 2026-10-06 据此删除了早已失效的 pyflakes 抑制注释。）
from monitor_tool.core.run_params import (
    coerce_pdf_mode as normalize_pdf_mode,
)
from monitor_tool.core.run_params import (
    coerce_recalc_mode as normalize_recalc_mode,
)
from monitor_tool.core.run_params import resolve_random_seed as _resolve_seed

# 【2026-10-23】运行记录（审计留痕）：每次运行落一份可导出的 JSON。
from monitor_tool.core.run_record import build_run_record, write_run_record

# 【行数债轮 · 2026-10-24】RunConfig / RunResult / T1 状态三态已搬到 run_result.py
#   （纯搬移：字段、默认值、outcome 判定、摘要文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `from ...run_core import RunResult` 零改动）
from monitor_tool.core.run_result import (  # noqa: F401
    _STOP_REASON_TEXT,
    T1_STATE_APPLIED,
    T1_STATE_DISABLED,
    T1_STATE_FALLBACK,
    T1_STATES,
    RunConfig,
    RunResult,
    t1_state,
)

# ============================================================================
# 【行数债轮 · 2026-10-24】逐轮执行链已搬到 run_rounds.py
#   （纯搬移：判定/顺序/回退条件/日志文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `run_core.should_intermediate_save` 等引用零改动）
# ============================================================================
from monitor_tool.core.run_rounds import (  # noqa: F401
    APPEND_NEXT_MACRO,
    INTERMEDIATE_SAVE_EVERY_ROUNDS,
    INTERMEDIATE_SAVE_EVERY_SECONDS,
    _maybe_intermediate_save,
    _refresh_disk_baseline,
    _refresh_weather_for_round,
    _round_append,
    _round_export_pdf,
    _round_pdf_name,
    _round_refresh_daily,
    _run_rounds,
    should_intermediate_save,
)

# ============================================================================
# 【行数债轮 · 2026-10-24】会话生命周期已搬到 run_session.py
#   （纯搬移：判定/顺序/回退条件/异常语义/日志文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `run_core._open_session` 等引用零改动）
# ============================================================================
from monitor_tool.core.run_session import (  # noqa: F401
    _clamp_gen_ints,
    _diagnose_open_failure,
    _file_is_locked,
    _finalize_session,
    _find_open_workbook,
    _find_same_basename_workbook,
    _norm_path,
    _open_session,
    _pre_save_finish,
    _prepare_execution,
    _readback_target_names,
    _start_watchdog,
    _wind_down,
)

# ============================================================================
# 【行数债轮 · 2026-10-24】T1 平移链已搬到 run_shift.py
#   （纯搬移：判定/顺序/回退条件逐字未改；本模块继续暴露同名 ⇒ 外部零改动）
# ============================================================================
from monitor_tool.core.run_shift import (  # noqa: F401
    _GATE_KEYS,
    _MACRO_STEP_NAME_PATTERNS,
    _disabled_sheets_for_shift,
    _enter_macro_calc_mode,
    _exit_macro_calc_mode,
    _find_col_by_header,
    _macro_flag,
    _macro_gate_allows_shift,
    _prefill_na_before_macro,
    _prefill_shift_sheet,
    _read_col_block,
    _read_col_cells,
    _restore_calc_mode,
    _restore_one_target,
    _restore_shift_plan,
    _same_cell_value,
    _set_calc_manual,
    _ShiftRestoreTarget,
    _write_cell,
    _write_cell_runs,
    _write_col_block,
)

# ============================================================================
# 【行数债轮 · 2026-10-24】单趟执行链已搬到 run_single.py
#   （纯搬移：判定/顺序/回退条件/日志文案逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `run_core._recalc_daily` 等引用零改动）
# ============================================================================
from monitor_tool.core.run_single import (  # noqa: F401
    _drain_alerts,
    _recalc_daily,
    _run_single,
    _StageTimer,
    _update_links_to_summary,
)
from monitor_tool.utils.applog import app_logger

# 2026-10-17 P0-1：结构化日志上下文（utils 层叶模块，无反向依赖，符合 ADR-3）
from monitor_tool.utils.log import _disk_log
from monitor_tool.utils.timing import set_sleep_scale

# 【W0-3 · 2026-10-30】生产 COM 超时护栏：WPS 无响应时让任务干净失败（R-1）。
# 本模块接入两处：RunHooks.open_workbook（Workbooks.Open）与 run_core 入口的
# reset_guard（每个任务线程各有一份 wedged 状态，运行开始时必须清零）。
from monitor_tool.wps import com_guard

# 2026-09-02（ADR-3）：CONFIG_SHEET 纯常量单源在 core.constants（下行直连）。
# 2026-09-06 遗留③收口：运行时函数同样**直连具体子模块**、不再经 wps_automation
# 聚合层——聚合层是对外的兼容面，core 作为内部消费者没有任何理由依赖它。
# 属地：弹窗看门狗/PID → wps_window；PDF 导出 → wps_pdf；COM 安全包装/查询日期 → wps_com。
# ⚠ 【行数债轮 · 2026-10-24】看门狗时限/超时留痕/弹窗留痕三件套已随
#   ``_start_watchdog`` / ``_wind_down`` 搬到 core/run_session.py ⇒ 此处只留
#   ``_get_wps_pids``（run_core 主体 S0 装配里直接用）。
from monitor_tool.wps.wps_window import (
    _get_wps_pids,
)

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


# 2026-12-31 A4x：环境/上下文/准备层拆到 run_core_env.py / run_core_context.py / run_core_prep.py（显式再导出）
import glob as glob  # noqa: F401 - 测试 patch 面：run_core.glob.glob
import subprocess as subprocess  # noqa: F401 - 测试 patch 面：run_core.subprocess.Popen

from monitor_tool.core.com_support import (
    CO_E_NOTINITIALIZED as CO_E_NOTINITIALIZED,
)
from monitor_tool.core.com_support import (
    win32com as win32com,  # noqa: F401 - 测试 patch 面：run_core.win32com.client
)
from monitor_tool.core.constants import PROG_IDS as PROG_IDS
from monitor_tool.core.module_autofill import (
    autofill as _autofill_modules,  # noqa: F401 - 测试 patch 面
)
from monitor_tool.core.run_core_context import RunHooks as RunHooks
from monitor_tool.core.run_core_context import _RunContext as _RunContext
from monitor_tool.core.run_core_env import _WPS_EXE_GLOBS as _WPS_EXE_GLOBS
from monitor_tool.core.run_core_env import (
    _exe_from_local_server_command as _exe_from_local_server_command,
)
from monitor_tool.core.run_core_env import _is_real_excel_installed as _is_real_excel_installed
from monitor_tool.core.run_core_env import _probe_wps_exe_candidates as _probe_wps_exe_candidates
from monitor_tool.core.run_core_env import _progid_exists as _progid_exists
from monitor_tool.core.run_core_env import _registry_default_values as _registry_default_values
from monitor_tool.core.run_core_env import _set_automation_security as _set_automation_security
from monitor_tool.core.run_core_env import detect_rival_spreadsheets as detect_rival_spreadsheets
from monitor_tool.core.run_core_prep import _SEEDED_RAND as _SEEDED_RAND
from monitor_tool.core.run_core_prep import _SEEDED_RAND_RE as _SEEDED_RAND_RE
from monitor_tool.core.run_core_prep import (
    _announce_and_resolve_macro as _announce_and_resolve_macro,
)
from monitor_tool.core.run_core_prep import _apply_random_seed as _apply_random_seed
from monitor_tool.core.run_core_prep import _auto_repatch_macro as _auto_repatch_macro
from monitor_tool.core.run_core_prep import _autofill_modules_run as _autofill_modules_run
from monitor_tool.core.run_core_prep import _check_template_ready as _check_template_ready
from monitor_tool.core.run_core_prep import _find_seeded_expr as _find_seeded_expr
from monitor_tool.core.run_core_prep import _inject_random_values as _inject_random_values
from monitor_tool.core.run_core_prep import _validate_before_launch as _validate_before_launch
from monitor_tool.core.template_recog import check_macro_current as check_macro_current
from monitor_tool.core.template_recog import is_runnable_macro as is_runnable_macro
from monitor_tool.core.template_recog import (
    resolve_run_macro_from_file as resolve_run_macro_from_file,
)
from monitor_tool.wps.wps_pdf import export_pdf_via_com as export_pdf_via_com
from monitor_tool.wps.wps_pdf import export_pdf_via_wps_ui as export_pdf_via_wps_ui


def _start_session_and_context(
        hooks, cfg, template_path, macro, _macro, config_values, sheet_values,
        config_label_map, daily_path, export_pdf, pdf_path, pdf_append_date,
        rounds, progress_cb, cancel_event, sleep_scale, pdf_mode, recalc_mode,
        _pdf_export, _macro_repatch_done, _macro_repatch_error, _t_start):
    """启动 WPS → 句柄探查 → 看门狗 → 装配 _RunContext（原 run_core 的启动装配段）。"""
    app = hooks.start_app()
    _stop_all = None
    _watch_all = None
    try:

        app.Visible = True
        app.DisplayAlerts = True
        # 【P0-4 修复】`AskToUpdateLinks = False` 原注释说"已有文件都打开了，
        # 应该不需要更新外部链接"——但它与 open_workbook 的 `UpdateLinks=1` 组合起来
        # 才是完整隐患：打开时已静默跟过一轮外部链接。现 UpdateLinks 已改为 0，
        # 此处显式保留 False 作为第二道闸（打开之后也不再自动更新）。
        app.AskToUpdateLinks = False
        app.ScreenUpdating = True
        app.Interactive = True

        # 两份文件都交给同一 WPS 实例打开（若存在日报表）—— 同时打开 + 来回激活，
        # 保证两者都被完全加载并维持“实时外部链接”，从而日报表引用的汇总表数据随
        # 汇总表改动而正确联动刷新（避免“只显示未加载”或链接失效导致的偏移）。
        paths_arg = [template_path]
        if daily_path and os.path.exists(daily_path):
            paths_arg.append(daily_path)
        pids, main_hwnd = _get_wps_pids(app, paths_arg)
        app_logger.info(f"COM 窗口句柄：{app.Hwnd}，可见主窗口句柄：{main_hwnd}，进程 PID：{pids}")
        if not main_hwnd:
            raise RuntimeError("无法找到 WPS 可见主窗口，请确认 WPS 已正常启动。")

        # 【ADR-6 · R2 第二阶段】看门狗的 deadline 计算 + 线程创建下沉为
        # _start_watchdog；句柄显式回传，交给下方 finally 的 _wind_down 收尾。
        _stop_all, _watch_all = _start_watchdog(
            pids, main_hwnd, rounds, pdf_mode, recalc_mode)

        def _cancelled() -> bool:
            """是否收到用户停止指令（仅在安全点检查，不中断进行中的 COM 调用）。"""
            try:
                return bool(cancel_event is not None and cancel_event.is_set())
            except Exception:  # noqa: BLE001 — 取消事件对象异常按未取消处理，下一安全点仍会重查
                return False


        # 【ADR-6 · R2】执行上下文装配拆成两处：此处装**此刻已知**的静态运行态，
        # 剩下的（各阶段的产出）在下方 S9 处补齐。提前创建的原因：S1–S8 即将下沉为
        # 模块级 _open_session / _prepare_execution，它们只能经 ctx 交换 wb / dwb /
        # 磁盘基线 / 配置表对象等中间产物。
        #
        # ⚠️ 局部变量 `result` 的赋值点一字未动（仍是上面的 None、以及结果装配处的 ctx.result）
        # ——S16 之前抛出的异常本就不带 run_result 载荷（D3 已知缺口）；若在此处提前
        # `result = ctx.result`，会让 web 侧的产物登记多出新条目（行为变更，不在本次范围）。
        _rs_seed, _rs_note = _resolve_seed(cfg)
        ctx = _RunContext(
            hooks=hooks, app=app, main_hwnd=main_hwnd, pids=pids,
            macro=macro, _macro=_macro, template_path=template_path,
            daily_path=daily_path, pdf_path=pdf_path,
            pdf_append_date=pdf_append_date, export_pdf=export_pdf,
            _pdf_export=_pdf_export, recalc_mode=recalc_mode,
            sleep_scale=sleep_scale, progress_cb=progress_cb, _cancelled=_cancelled,
            # 逐轮分支 _run_rounds 所需的轮数；switch_entries / enabled_n 要等 S6
            # 产出后才能确定，见下方补齐处。
            rounds=rounds,
            # 【2026-10-06 A1】中间落盘状态：rounds_saved=0（尚未落盘）、last_save_at=
            # 运行起点（首轮即可触发时间维度的间隔计算）、intermediate_save_off=False。
            rounds_saved=0, last_save_at=_t_start, intermediate_save_off=False,
            # 【ADR-6】S6 写回所需的三个面板入参（原为 run_core 局部，随 S6 一起下沉）
            config_values=config_values, sheet_values=sheet_values,
            config_label_map=config_label_map,
            restore_snapshot=getattr(cfg, "restore_snapshot", None),
            # 【ADR-1 决策①】随机参数随 ctx 进会话内写入点（_inject_random_values）
            random_values=getattr(cfg, "random_values", None) or {},
            random_seed=_rs_seed,          # 归一 + 非法值留痕见 run_params.resolve_random_seed
            random_notes=getattr(cfg, "random_notes", None),
            # 【A-29②】默认不注入 ⇒ 接管整段不执行（拍板的「默认关」）
            weather_fetch=getattr(cfg, "weather_fetch", None),
            # 【2026-09-06 审查 P0-1】结构化结果对象：此处先挂空壳，mode / rounds_requested 在
            # per_round 判定之后补齐 —— 与改造前「装配处一次性构造」在任何观测点上等价（中间无人读）。
            result=RunResult())
        # 【F2】宏补丁自动重打的结论挂进结果对象 ⇒ 经 summary_lines() 进桌面弹窗 / Web 摘要（用户可见）。
        if _rs_note:                       # 种子被静默归 0 = 用户以为可复现却不可复现
            ctx.result.template_warnings.append(_rs_note)
        ctx.result.macro_repatch_done = _macro_repatch_done
        ctx.result.macro_repatch_error = _macro_repatch_error
        return app, ctx, _stop_all, _watch_all
    except BaseException:
        # 【2026-12-25 审查轮】启动装配段（WPS 属性/句柄探查/看门狗/上下文装配）异常
        # 也必须收尾：已启动的 WPS 不退出会残留，已起的看门狗线程会常驻轮询。
        # 看门狗未创建时句柄为 None，_wind_down 内部按异常降级为不读留痕。
        _wind_down(app, None, _stop_all, _watch_all)
        raise


def _attach_payload(_any_exc, result, ctx) -> None:
    """把 run_result 挂到离开 run_core 的每个异常上（统一出口；D3 收口口径）。

    · 用 BaseException：KeyboardInterrupt / SystemExit 也要带（桌面侧据此落盘/弹窗）；
    · 早失败（result 未装配且 pdf_files 为空）**不挂**：否则引擎会把输入模板登记成产物；
    · 已有载荷不覆盖。
    """
    _payload = result
    if _payload is None and getattr(ctx.result, "pdf_files", None):
        _payload = ctx.result
    if _payload is not None and not hasattr(_any_exc, "run_result"):
        setattr(_any_exc, "run_result", _payload)


def _write_run_record(result, ctx, _t_start, template_path, daily_path) -> None:
    """旁路写运行记录 JSON 到 logs/运行记录/（失败绝不影响主流程，只留痕）。"""
    try:
        _rec_payload = result if result is not None else ctx.result
        _rec = build_run_record(
            _rec_payload,
            started_at=datetime.datetime.fromtimestamp(_t_start),
            finished_at=datetime.datetime.now(),
            template_path=template_path,
            daily_path=daily_path,
            ok=bool(result is not None and not getattr(result, "fatal_err", None)))
        _rec_path = write_run_record(_rec)
        if _rec_path:
            ctx.result.run_record_path = _rec_path
    except Exception as _re:  # noqa: BLE001 - 记录失败不得影响主流程
        _disk_log("! 运行记录写入失败：%r（不影响本次运行）\n" % (_re,))


def _dispatch_run(ctx, per_round):
    """按 per_round 分派逐轮/单趟链，返回 fatal_err（单趟含开关全关前置守卫与 T1 显式传入）。"""
    if per_round:
        # 阶段 3：逐轮分支已提升为模块级 _run_rounds（与 _run_single 对称），
        # 此处仅剩分派。返回 fatal_err 交由下方保存块落盘后统一上报。
        return _run_rounds(ctx)
    else:
        # ---- 单趟：宏一次批量追加所有日期列，随后（可选）导出一份 PDF（保留批量性能）----
        # 【E12a · 2026-10-14】单趟模式对称补齐「开关全关」判定：逐轮分支在宏
        # 返回空时区分 all_switches_off / date_exhausted（_run_rounds 内，S9 守卫），
        # 单趟此前只打 ⚠ 警告就照常跑宏并报「完成」——全关时宏必然跳过所有表，
        # 跑一趟纯属空转（E12a 真机实测：单趟全关 → 报完成且零追加，与逐轮的
        # 显式终止行为分裂）。对称语义：区块有条目且全关 → **不调宏**，
        # stop_reason="all_switches_off" + zero_append=True（outcome 派生为中性
        # "zero"），走正常保存/回读收尾（数据零改动、结束原因进摘要）。
        # 守卫：tests/test_run_core_fake.py::test_s9b_single_all_switches_off_skips_macro
        if ctx.switch_entries > 0 and ctx.enabled_n == 0:
            app_logger.info("【单趟】工作表开关区块 %d 项全部为关闭，宏会跳过所有表——"
                  "按「全部关闭」停止（请在「执行开关」页至少勾选一张表后重试）。"
                  % ctx.switch_entries)
            ctx.result.zero_append = True
            ctx.result.stop_reason = "all_switches_off"
            return None
        else:
            # T1 开关**留在 run_core**（单一真源；7 个真机套件直接给
            #   它赋值）⇒ 在 dispatch 处读取后**显式传入**单趟链。
            return _run_single(ctx, t1_enabled=bool(T1_MACRO_MANUAL_ENABLED))


def run_core(cfg: RunConfig, _hooks: Any | None = None) -> RunResult:
    """执行一次完整运行，返回结构化结果 RunResult（失败时以异常携带 run_result 属性）。

    cfg 为 RunConfig（字段/默认值/含义见该类 docstring）；_hooks 为测试或宿主注入的
    RunHooks seam（None = 真实默认实现）。

    流程：入口校验 → 模板硬闸/自动重打 → 宏解析 → 启动 WPS 并装配 ctx →
    会话（S1–S12）→ 分派单趟/逐轮 → 保存/结果装配 → 统一挂载荷/收尾。
    各段细节与判定依据在各 `_*` 帮助函数的 docstring 里（本函数只做编排）。
    """
    com_guard.reset_guard()
    _t_start = time.time()
    # 从参数对象取出归一化后的执行期设置（原为函数参数，现集中在 RunConfig）
    template_path = cfg.template_path
    macro = cfg.macro
    config_values = cfg.config_values
    sheet_values = cfg.sheet_values
    config_label_map = cfg.config_label_map
    daily_path = cfg.daily_path
    export_pdf = cfg.export_pdf
    pdf_path = cfg.pdf_path
    pdf_append_date = cfg.pdf_append_date
    rounds = cfg.rounds
    progress_cb = cfg.progress_cb
    _validate_before_launch(cfg, template_path)
    cancel_event = cfg.cancel_event
    sleep_scale = cfg.sleep_scale
    # 导出方式归一化：未知/非法值一律回落为 com（无弹窗、快约 15×，实测像素等价）
    pdf_mode = normalize_pdf_mode(cfg.pdf_mode)
    # 重算模式归一化：未知/非法值回落 full（保守，保持既有行为）
    recalc_mode = normalize_recalc_mode(cfg.recalc_mode)
    # 【2026-09-06 P2-8】把执行期等待系数下发到 wps 层：旧实现只有本模块的 18 处
    # sleep 接了 sleep_scale，wps_window/wps_pdf/wps_com 的 45 处等待不随"加速模式"
    # 缩放（加速时白等）。按模块全局下发一次（本函数单线程串行执行，无并发覆盖）。
    # 【2026-10-07 M3 收口】三份逐字复制的 _SLEEP_SCALE 收敛为 utils.timing 单源，
    # 此处的 setattr 逐模块下发（「模块属性作隐藏传参通道」）退役为一次显式调用。
    # 旧注释（2026-09-06 P2-8 引入下发、B010 豁免论证）随之归档；同文件
    # 「往异常对象挂载荷」两处 setattr 保留（豁免理由见 pyproject.toml）。
    set_sleep_scale(sleep_scale)
    # 外部副作用 seam：必须在任何 hooks.* 调用之前完成绑定
    hooks = _hooks if _hooks is not None else RunHooks()
    _pdf_export = hooks.pdf_exporter(pdf_mode)
    _check_template_ready(template_path)
    _macro_repatch_done, _macro_repatch_error = _auto_repatch_macro(cfg, template_path)
    _macro = _announce_and_resolve_macro(template_path, macro, pdf_mode)
    app, ctx, _stop_all, _watch_all = _start_session_and_context(
        hooks, cfg, template_path, macro, _macro, config_values, sheet_values,
        config_label_map, daily_path, export_pdf, pdf_path, pdf_append_date,
        rounds, progress_cb, cancel_event, sleep_scale, pdf_mode, recalc_mode,
        _pdf_export, _macro_repatch_done, _macro_repatch_error, _t_start)
    result = None
    try:
        _autofill_modules_run(ctx)
        # 【F1-1′ · 2026-12-11】宏前日期值基线：必须在任何宏调用与 wb.Save 之前，
        # 且必须在 WPS 打开工作簿**之前**（WPS 持句柄时 openpyxl 只读可能失败；
        # 失败返回 {} ⇒ 对账自动跳过推进量判定，不误报）。
        ctx._pre_last_dates = capture_pre_last_dates(ctx.template_path)
        _open_session(ctx)
        # 【ADR-1 决策①】随机参数在**同一 COM 会话**内写入（S1 之后、宏之前）。
        # 零参数时立即返回 —— 既有 S1–S12 行为用例不受影响。
        _inject_random_values(ctx)
        # 【2026-10-18】确定性随机：必须在参数写入之后、宏之前（宏预填读 RAND 缓存）。
        _apply_random_seed(ctx)
        # 回绑（为了让仍在体内的 S13–S15 逐字不变）。S13–S16 已下沉为模块级
        # _finalize_session，主体不再直接引用 wb/dwb，两行随之删除——
        # 这正是「步骤 C/D 下沉后自然收敛」的预期形态，不是额外清理。
        per_round = _prepare_execution(ctx)
        fatal_err = _dispatch_run(ctx, per_round)

        # S11–S12：静默还原 + 外部改动中止（保存前的最后一道闸）
        _pre_save_finish(ctx)

        # 【ADR-6 · R2 第二阶段】S13–S16（写前备份 → 保存 → 只关已保存的 → 结果装配与
        # 摘要）整段下沉为 _finalize_session。此处保留 `result` 赋值点与 fatal 上报块
        # 原样：finally 的看门狗/弹窗留痕要写进**同一个** result 对象，且 S16 之前
        # 抛出的异常仍不带 run_result 载荷（D3 已登记缺口，不顺手改）。
        result = _finalize_session(ctx, fatal_err)

        # 【数据安全 · 优化轮】宏致命错误已先通过 break 让数据落盘；此处统一上报，
        # 既保证用户看到失败，又不丢失已追加/已改写的配置。
        if fatal_err:
            _exc = RuntimeError(fatal_err)
            # run_result 是本项目对异常的既定动态载荷（GUI/引擎/测试均按名取）。
            # 保持 setattr 而非 `_exc.run_result = ...`：后者会让 mypy 报
            # `"RuntimeError" has no attribute "run_result"`（B010 豁免理由见 pyproject.toml）。
            setattr(_exc, "run_result", result)
            raise _exc
    except BaseException as _any_exc:
        _attach_payload(_any_exc, result, ctx)
        raise
    finally:
        _wind_down(app, result, _stop_all, _watch_all)
        _write_run_record(result, ctx, _t_start, template_path, daily_path)
    app_logger.info("总耗时：%.1fs" % (time.time() - _t_start))
    app_logger.info("完成。")
    return result
