"""核心运行逻辑：run_core（逐轮追加 + 日报表联动刷新 + PDF 导出）及其辅助（重算、计时）。"""

from __future__ import annotations

import contextlib
import datetime
import glob
import os
import re
import subprocess
import time
from collections.abc import Callable
from typing import Any

import openpyxl

from monitor_tool.core.com_support import CO_E_NOTINITIALIZED, win32com
from monitor_tool.core.constants import PROG_IDS
from monitor_tool.core.module_autofill import autofill as _autofill_modules  # noqa: E402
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

# 【§98 行数债轮 · 2026-10-24】RunConfig / RunResult / T1 状态三态已搬到 run_result.py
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
# 【§102 行数债轮 · 2026-10-24】逐轮执行链已搬到 run_rounds.py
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
# 【§103 行数债轮 · 2026-10-24】会话生命周期已搬到 run_session.py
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
# 【§99 行数债轮 · 2026-10-24】T1 平移链已搬到 run_shift.py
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
# 【§101 行数债轮 · 2026-10-24】单趟执行链已搬到 run_single.py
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
from monitor_tool.core.template_recog import (  # noqa: E402
    check_macro_current,
    check_macro_lost,
    check_tzfix_patch,
    is_runnable_macro,
    resolve_run_macro_from_file,
)
from monitor_tool.utils.applog import app_logger

# 2026-10-17 P0-1：结构化日志上下文（utils 层叶模块，无反向依赖，符合 ADR-3）
from monitor_tool.utils.log import _disk_log
from monitor_tool.utils.timing import set_sleep_scale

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
# ⚠ 【§103 行数债轮 · 2026-10-24】看门狗时限/超时留痕/弹窗留痕三件套已随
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


def _registry_default_values(winreg_mod: Any, key_path: str) -> list[str]:
    """从 HKCR 与 HKLM/HKCU 显式 Classes 视图读取默认值（HKCU 覆盖时仍见机器级注册）。"""
    values: list[str] = []
    candidates = (
        (winreg_mod.HKEY_CLASSES_ROOT, key_path),
        (winreg_mod.HKEY_LOCAL_MACHINE, "SOFTWARE\\Classes\\" + key_path),
        (winreg_mod.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\Classes\\" + key_path),
        (winreg_mod.HKEY_CURRENT_USER, "Software\\Classes\\" + key_path),
    )
    for root, path in candidates:
        try:
            key = winreg_mod.OpenKey(root, path)
        except OSError:
            continue
        try:
            value = winreg_mod.QueryValue(key, "")
            value = str(value).strip() if value is not None else ""
            if value and value not in values:
                values.append(value)
        except Exception:
            # 单个视图读值异常（权限/类型/句柄）按该视图未注册处理，不阻断其余视图。
            continue
        finally:
            with contextlib.suppress(Exception):
                winreg_mod.CloseKey(key)
    return values


def _progid_exists(winreg_mod: Any, progid: str) -> bool:
    """HKCR 下该 ProgID 是否存在（仅存在性，不启动任何进程）。"""
    try:
        key = winreg_mod.OpenKey(winreg_mod.HKEY_CLASSES_ROOT, progid)
    except OSError:
        return False
    with contextlib.suppress(Exception):
        winreg_mod.CloseKey(key)
    return True


def _exe_from_local_server_command(cmd: str) -> str:
    """从 COM LocalServer32 命令行提取 exe 路径（支持引号包裹与附加参数）。"""
    text = (cmd or "").strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        if end == -1:
            return ""
        return text[1:end].strip()
    match = re.match(r"(?i)^(.+?\.exe)(?:\s|$)", text)
    if match:
        return match.group(1).strip()
    parts = text.split()
    return parts[0] if parts else ""


def _is_real_excel_installed(winreg_mod: Any) -> bool:
    """核对 Excel ProgID 的 LocalServer32 是否指向真实存在的 EXCEL.EXE。

    WPS 会抢注 ``Excel.Application`` 并指向 ``et.exe``，仅看 ProgID 存在会把它
    误报为 Microsoft Excel；这里要求 CLSID 服务路径的 basename 为 ``excel.exe``
    且文件实际存在，才认定真 Excel 已安装（同时兼容带版本的 ProgID）。
    """
    for progid in _EXCEL_PROGID_CANDIDATES:
        for clsid in _registry_default_values(winreg_mod, progid + "\\CLSID"):
            for cmd in _registry_default_values(
                    winreg_mod, "CLSID\\" + clsid + "\\LocalServer32"):
                exe = _exe_from_local_server_command(cmd)
                if os.path.basename(exe).lower() == "excel.exe" and os.path.isfile(exe):
                    return True
    return False


# 便携版 / 未注册 ProgID 的 WPS 启动兜底探测（2026-09-05 加强）：
# 标准安装路径下 Kingsoft 会把 ksoqing.exe / et.exe 放在版本号子目录的 office/ 下。
# 这些 exe 在首次启动时自注册 COM ProgID；若本机装了 WPS 但 ProgID 因故未注册
# （便携版/绿色版常见），Dispatch 会失败，此处探测 exe 并启动使其自注册后重试。
_WPS_EXE_GLOBS = [
    r"C:\Program Files\Kingsoft\WPS Office\*\office\ksoqing.exe",
    r"C:\Program Files (x86)\Kingsoft\WPS Office\*\office\ksoqing.exe",
    r"C:\Program Files\Kingsoft\WPS Office\*\office\et.exe",
    r"C:\Program Files (x86)\Kingsoft\WPS Office\*\office\et.exe",
    r"C:\Program Files\Kingsoft\WPS Office\*\office11\ksoqing.exe",
    r"C:\Program Files (x86)\Kingsoft\WPS Office\*\office11\ksoqing.exe",
]


def _probe_wps_exe_candidates() -> list[str]:
    """返回本机探测到的 WPS 主程序 exe 路径（去重、保序）。

    仅做文件系统 glob，不启动任何进程、无副作用。探测失败一律返回空列表，
    绝不因探测本身抛出而阻断主流程。"""
    found: list[str] = []
    for pat in _WPS_EXE_GLOBS:
        # 逐条 glob 容错：某条模式取不到只丢该模式，其余照常。**后果由上层如实
        # 承担** —— found 为空时 ``_try_launch_portable_wps`` 返回 None，
        # ``start_app`` 随即抛出带指引的 RuntimeError，不会静默放过。
        with contextlib.suppress(Exception):
            for p in glob.glob(pat):
                if os.path.isfile(p) and p not in found:
                    found.append(p)
    return found


def detect_rival_spreadsheets() -> list[str]:
    """探测本机是否装有**无法运行本工具**的竞品表格软件。

    返回子集 ``["excel", "libreoffice"]``（按此顺序）。探测失败一律按"未安装"处理，
    绝不因探测本身抛出而阻断主流程——本函数只用于改善错误文案，不参与业务判定。

    【为什么竞品一定跑不了】本工具的核心流程依赖模板内嵌的 **WPS 专有 JSA 宏**
    （JavaScript，存于 ``xl/JDEData.bin``）：Excel 用 VBA、LibreOffice 用 UNO/Basic，
    均无法加载执行 JSA。这是脚本语言层面的硬阻断，与 COM 接口是否相似无关。
    Excel 还须核对 ``CLSID\\LocalServer32`` 指向真实存在的 ``EXCEL.EXE``，
    拒绝 WPS 抢注 ``Excel.Application`` 指向 ``et.exe`` 的兼容别名。
    """
    found: list[str] = []
    try:
        import winreg
    except Exception:
        return found  # 非 Windows（理论上不会走到）
    if _is_real_excel_installed(winreg):
        found.append("excel")
    if _progid_exists(winreg, _RIVAL_PROGIDS["libreoffice"]):
        found.append("libreoffice")
    return found


def _set_automation_security(app: Any, level: int | None) -> int | None:
    """设置 COM 应用的 AutomationSecurity，返回**原值**（取不到返回 None）。

    【P0-4 修复】供 ``RunHooks.open_workbook`` 在打开工作簿期间临时收紧宏自动执行。
    常量：1=msoAutomationSecurityLow（用当前安全级）、
          2=msoAutomationSecurityByUI（提示用户）、
          3=msoAutomationSecurityForceDisable（强制禁用）。

    取原值失败一律**不抛错**（老版本 WPS 可能没有该属性），但设置失败会打印留痕：
    "以为已收紧其实没收紧"比不收紧更危险。

    【W0-3】真实 COM 对象走超时护栏（与 Open 同一口径）：WPS 无响应时这里也会
    按 ``MONITOR_COM_OP_TIMEOUT`` 放弃，而不是在 finally 里再挂一次。
    """
    guarded = com_guard.is_com_object(app)
    try:
        prev = (com_guard.guard_com_get(
                    app, ("AutomationSecurity",), timeout=com_guard.op_timeout(),
                    operation="读取 AutomationSecurity")
                if guarded else app.AutomationSecurity)
    except Exception:
        prev = None
    if level is not None:
        try:
            if guarded:
                com_guard.guard_com_set(
                    app, ("AutomationSecurity",), level,
                    timeout=com_guard.op_timeout(),
                    operation="设置 AutomationSecurity")
            else:
                app.AutomationSecurity = level
        except Exception as exc:
            app_logger.info(f"! 无法设置 AutomationSecurity={level}（{exc}）—— 打开第三方文件时"
                  "其宏/自动链接可能被执行；请勿对不可信文件运行本工具")
    return prev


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
            launched = RunHooks._try_launch_portable_wps()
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
        for exe in _probe_wps_exe_candidates():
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

        rivals = (RunHooks._detect_rivals or detect_rival_spreadsheets)()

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
        prev = _set_automation_security(app, 1 if trust_macros else 3)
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
            _set_automation_security(app, prev)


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
    # 模块级 _run_rounds 后，这三个原本的 run_core 局部变量需随上下文一同注入。
    #
    # 【ADR-6 · 2026-10-09】run_core 拆分（零行为变更）再追加 7 个字段：S5–S8 抽为
    # 模块级 _prepare_execution(ctx) 后，配置表对象与静默模式三元组、以及 S6 写回
    # 所需的三个面板入参都需跨函数边界随 ctx 走（config_values / sheet_values /
    # config_label_map 既不来自 cfg 也不来自任何已有字段，只能就近 slots 化；
    # 相比给 _prepare_execution 加参数，这是零行为变更且与既有风格一致的选择）。
    __slots__ = ("_calc_orig", "_calc_touched", "_cancelled", "_macro", "_pdf_export", "_pre_last_dates", "_silent_created", "_silent_orig", "_silent_row", "_t1_shift_plan", "_t2_pre_dates", "_t2_seeds", "app", "cfg_sheet", "config_label_map", "config_values", "daily_path", "dwb", "enabled_n", "export_pdf", "hooks", "intermediate_save_off", "last_save_at", "macro", "main_hwnd", "pdf_append_date", "pdf_path", "pids", "progress_cb", "random_notes", "random_seed", "random_values", "recalc_mode", "restore_snapshot", "result", "rounds", "rounds_saved", "sheet_values", "sleep_scale", "switch_entries", "template_path", "tpl_mtime0", "tpl_size0", "wb", "weather_fetch")

    # PEP 526 注解（与 __slots__ 一一对应、只注解不赋值故不冲突）：让 mypy 看见
    # setattr 形态 __init__ 写入的字段类型；result 的类型即两个分支累加事实的载体。
    _cancelled: Any
    #: 【A-29② · §257】注入的天气取数回调（None ⇒ 不接管）。必须列进 __slots__，否则 setattr 抛错被吞。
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
    # ADR-1 决策①：随机参数与其归一留痕（随 ctx 跨到 _inject_random_values）。
    random_notes: Any
    random_values: Any
    # 【2026-10-18】确定性随机种子（0=真随机）；__slots__ 已同步，漏加会 AttributeError。
    random_seed: Any
    recalc_mode: Any
    result: RunResult
    rounds: Any
    # S6 工作表开关写回的入参（{工作表名: bool}），随 S6 一并下沉到 _prepare_execution。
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


def _autofill_modules_run(ctx) -> None:
    """**模板模块体检 + 自动补全**（离线；跑之前、S1 打开工作簿之前）。

    为什么必须在这里（2026-10-22）
    ------------------------------
    * 补全是**文件级写盘**（zip 手术）⇒ 必须在工作簿被 WPS 打开**之前**做
      （S1 之后磁盘上的文件已被 WPS 占用/内存态覆盖，改了也不生效）；
    * 补全的产物（天气表/天气配置/缓存表）必须**在宏跑之前**就位 ⇒ 宏才能拉到天气
      ⇒ 否则报告上气温/天气/风速永远是空的（用户模板的真实症状）。

    失败**不阻断**主流程（模板缺模块不该让整次运行失败）⇒ 只留痕。
    """
    tpl = getattr(ctx, "template_path", None)
    daily = getattr(ctx, "daily_path", None)
    if not tpl or not os.path.isfile(tpl):
        return
    # 【2026-12-25 审查轮】模板若已在当前 WPS 实例打开（S1 将复用其含未保存修改的
    # 内存态），开簿前 zip 写盘会被随后 wb.Save 用旧内存态覆盖 ⇒ 补全静默丢失。
    # 此时跳过补全并如实留痕（不改磁盘），请用户关闭后重跑以应用补全。
    _opened = None
    try:
        _opened = _find_open_workbook(getattr(ctx, "app", None), tpl)
    except Exception:  # noqa: BLE001 - 探测失败按"未打开"走原路径（不阻断主线）
        _opened = None
    if _opened is not None:
        _msg = ("模板已在 WPS 中打开，跳过开簿前模块自动补全"
                "（避免磁盘写入被 WPS 内存旧态覆盖）；请关闭该文件后重试以应用补全")
        app_logger.info("!" + _msg)
        _disk_log("!" + _msg + "\n")
        if getattr(ctx, "result", None) is not None:
            ctx.result.template_warnings.append(_msg)
        return
    try:
        res = _autofill_modules(tpl, daily if daily and os.path.isfile(daily) else None)
    except Exception as exc:  # noqa: BLE001 - 补全失败不得影响主流程
        _disk_log("! 模板模块自动补全异常：%r（不影响本次运行）\n" % (exc,))
        return
    for item in (res.get("created") or []) + (res.get("appended") or []) + (res.get("renamed") or []):
        app_logger.info("模板模块补全：%s" % item)
        _disk_log("模板模块补全：%s\n" % item)
    for f in (res.get("written_formulas") or []):
        app_logger.info("模板模块补全：日报表 %s" % f)
    for item in (res.get("skipped") or []):
        _disk_log("! 模板模块自动补全跳过：%s\n" % item)
    for item in (res.get("errors") or []):
        _disk_log("! 模板模块自动补全失败：%s\n" % item)


# 确定性随机表达式（RANDOM_SEED 非 0 时替换 RAND()）。
# 取值落在 [0,1)，由「种子 + 行号 + 列号」唯一决定 ⇒ 同种子同位置必得同值；
# 用 SIN 做散列（经典写法），ABS+MOD 保证非负。
# 附带收益：SIN/ROW/COLUMN 都不是 volatile ⇒ 换掉 RAND 后不再每次重算都变，
# 这既让结果可复现，也让重算成本下降。
_SEEDED_RAND = "MOD(ABS(SIN((%d+ROW()*13+COLUMN()*7)*0.7391)*10000),1)"

# 已种子化表达式的识别模式（用于**自愈**：上次运行把它写进了汇总表，本次要能认出来）。
# 为什么必须能认出来：种子替换是作用在**工作簿公式**上的，而运行结束会保存汇总表 ⇒
# `RAND()` 被永久替换掉。若下次以 seed=0 运行却不还原，用户会得到**静默复现的同一份数据**
# （每期数值都一样，且没有任何提示）——这是会毁掉报告可信度的形态（Cody 2026-10-18 审查）。
_SEEDED_RAND_RE = re.compile(r"MOD\(ABS\(SIN\(\(\d+\+ROW\(\)\*13\+COLUMN\(\)\*7\)\*0\.7391\)\*10000\),1\)")


def _find_seeded_expr(path: str | None) -> str | None:
    """在磁盘上的汇总表里找上一次写入的种子表达式（找不到返回 None）。

    读磁盘而不是读 WPS 内存：种子表达式是**上一次运行保存下来的**，磁盘一定有；
    而内存副本可能已被本次参数写入改动，用它判断会漏。
    """
    if not path or not os.path.exists(path):
        return None
    try:
        wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
        try:
            for sn in wb.sheetnames:
                for row in wb[sn].iter_rows():
                    for c in row:
                        v = c.value
                        if isinstance(v, str) and "0.7391" in v:
                            m = _SEEDED_RAND_RE.search(v)
                            if m:
                                return m.group(0)
        finally:
            wb.close()
    except Exception:  # noqa: BLE001 - 探测失败按"没有"处理，不影响正常运行
        return None
    return None


def _apply_random_seed(ctx) -> bool:
    """按 `RANDOM_SEED` 把 `RAND()` 换成确定性伪随机（0 = 保持真随机），供等价判据逐格对拍。

    · 一次 `Range.Replace` 改整表；必须在参数写入之后、宏之前；
    · ⚠ **A 层接管的表跳过**（随机由 Python 的 `deterministic_uniform` 确定性给出）——
      种子化会把公式改成 `MOD(ABS(SIN(row,col)))`，而求值器不支持 ROW/COLUMN/MOD/SIN
      ⇒ 形态签名全变、`classify` 认不出 ⇒ A 层拒绝算（静默 0，2026-11-09 实测）；
    · 失败不中断（复现手段、非正确性依赖）但必须响亮留痕。
    """
    try:
        seed = int(getattr(ctx, "random_seed", 0) or 0)   # §294：已在 ctx 构造处归一（含配置表来源）
    except Exception:  # noqa: BLE001 - 非法值按"不启用"处理并留痕
        app_logger.info("! RANDOM_SEED 不是整数，已忽略（本次按真随机运行）")
        return False
    # 【自愈】上次运行若把种子表达式写进了汇总表，本次必须能认出来并处理：
    #   · seed=0 ⇒ 还原成 RAND()（否则会静默复现上一次的数据，每期都一样）；
    #   · seed!=0 ⇒ 先把旧表达式整体换成本次的新表达式（避免嵌套叠加）。
    old_expr = _find_seeded_expr(getattr(ctx, "template_path", None))

    if not seed:
        if not old_expr:
            return False
        hit = 0
        for ws in ctx.wb.Worksheets:
            try:
                if ws.UsedRange.Replace(old_expr, "RAND()", 2, 1, False):
                    hit += 1
            except Exception as e:  # noqa: BLE001 - 单表失败不拖垮整趟
                app_logger.info(f"! 还原真随机：表 {getattr(ws, 'Name', '?')} 失败：{e!r}")
        app_logger.info(f"维护：检测到上次的确定性随机，已把 {hit} 张表还原为 RAND()（真随机）。")
        return False

    expr = _SEEDED_RAND % seed
    n = 0
    for ws in ctx.wb.Worksheets:
        try:
            if old_expr:
                ws.UsedRange.Replace(old_expr, expr, 2, 1, False)
            # 用 Replace 的返回值判断"是否真的替换过"（原写法只要不抛异常就 +1，
            # 会把"这张表根本没有 RAND()"也算成成功，日志上的表数因此虚高）。
            if ws.UsedRange.Replace("RAND()", expr, 2, 1, False):
                n += 1
        except Exception as e:  # noqa: BLE001 - 单表失败不拖垮整趟
            app_logger.info(f"! 确定性随机：表 {getattr(ws, 'Name', '?')} 改写失败（该表仍是真随机）：{e!r}")
    app_logger.info(f"确定性随机已启用：seed={seed}，实际改写 {n} 张表（同种子可逐格复现）。")
    return True


def _inject_random_values(ctx) -> None:
    """【ADR-1 决策① · 2026-10-17】在**已打开的 wb** 上写每表随机参数（宏执行前）。

    为什么必须在这里（而不是编排层先写盘）：
      S1 会**复用**用户已打开的汇总表（`_find_open_workbook`）。编排层若先用
      `DispatchEx` 另起实例写盘，run_core 随后复用的是 WPS 内存里的**旧副本**
      ⇒ 参数"写成功了"但宏跑的是旧参数 —— 静默错数据（2026-10-17 引入 1a
      放开"文件开着也能跑"之后，这条路径才真正可达）。

    两道闸：
      ① **一致性**：逐格比对磁盘值与会话内存值。不一致说明用户在 WPS 里改过且
         未保存 —— 按磁盘地址写会写错格，故拒绝并要求先保存（`mismatched_cells`）。
      ② **零参数直接返回**：不写、不读、不打印，既有 S1–S12 行为用例完全不受影响。

    生命周期：写入后**不 Save** —— 随后宏执行时会一并落盘（见 `write_in_session`）。
    """
    values = getattr(ctx, "random_values", None) or {}
    if not values:
        return

    # ADR-3-lazy: core 同级模块成对引用（random_inject 亦 import constants），
    # 放顶层会让导入顺序参与初始化时序；且仅"有每表参数"时才需要它。
    from monitor_tool.core import random_inject as ri

    template_path = ctx.template_path
    notes = getattr(ctx, "random_notes", None)

    # 【2026-11-16 产品拍板】运行页每表开关决定参数写不写：关掉的表一个字节都不写。
    # 口径与 _readback_target_names 的 sheet_values.get(n, True) 一致（未登记 = on）。
    switches = getattr(ctx, "sheet_values", None) or None
    if switches is None:
        plan = ri._plan_random_writes_from_disk(template_path, values, notes)
    else:
        plan = ri._plan_random_writes_from_disk(template_path, values, notes, switches)
    if not plan:
        app_logger.info("随机参数：本次没有可写入的单元格（参数为空或模板无随机参数块"
              "、或所有目标表都被关闭）。")
        return

    bad = ri.mismatched_cells(ctx.wb, template_path, plan)
    if bad:
        raise RuntimeError(
            "汇总表在 WPS 中已被修改但尚未保存，随机参数无法安全写入"
            "（按磁盘地址写会写到错误的单元格）：%s\n"
            "请先在 WPS 中保存该表后再运行。" % "、".join(bad))

    if switches is None:
        changed_sheets, changed_cells = ri.write_in_session(
            ctx.wb, template_path, values, notes)
    else:
        changed_sheets, changed_cells = ri.write_in_session(
            ctx.wb, template_path, values, notes, switches)
    app_logger.info("运行前已在当前 WPS 会话内写入随机参数 %d 张表、%d 处（随后随宏一并保存）。"
          % (changed_sheets, changed_cells))
    for _n in (notes or []):
        app_logger.info("! 随机参数已按规则归一：%s" % _n)


def _validate_before_launch(cfg, template_path) -> None:
    """启动 WPS 前的入口校验：每表参数 + 限差预检 + 逐测点参数（非法即拒，不启动 WPS）。"""
    # 【ADR-1 · 2026-10-17】**入口即校验**：必须在打开 WPS **之前**拒掉非法值。
    # 实测（矩阵 nan 用例）NaN 能进到 COM 内部 ⇒ WPS 卡死 15 分钟需强杀；min>max 产出方向相反的数据。
    # 【§294】限差同规：留到运行期才抛会被 A 层兜底 except 吞掉 ⇒ 该表及其后所有表都不写 ⇒ 退化「复制上一期」。
    if getattr(cfg, "random_values", None):
        # ADR-3-lazy: 仅"有每表参数"时才需要，避免无谓的 core 内互引
        from monitor_tool.core.config_validate import random_params_problem
        _bad_params = random_params_problem(cfg.random_values)
        if _bad_params:
            raise RuntimeError(
                "每表参数不合法，已在启动 WPS 前中止：" + "；".join(_bad_params))
    from monitor_tool.core import limit_apply as _la, template_precheck as _tp   # noqa: I001 - ADR-3-lazy，仅本路径需要
    _tp.enforce(str(template_path), _la.preflight(getattr(cfg, "config_values", None)), log=_disk_log)  # G-4① 预检
    from monitor_tool.core import point_effect as _peff   # noqa: I001 - ADR-3-lazy
    _po_bad = _peff.preflight(_peff.active())  # §295 逐测点参数：行号非法/结构变了就拒
    if _po_bad:
        raise RuntimeError("逐测点参数不合法，已在启动 WPS 前中止：" + "；".join(_po_bad))


def _check_template_ready(template_path) -> None:
    """运行前模板硬闸：文件存在 → 宏未丢失（K12）→ 宏补丁世代齐全（E13）。

    全部放在 start_app 之前：宏丢失/未打补丁直接跑会令 WPS 静默崩溃/退出（COM 永久阻塞）；
    路径不存在则避免 WPS 白启动后给出错误归因（「被其它进程占用」）。
    """
    # 【K12】运行前宏存在性硬校验（放在 start_app 之前：宏丢失时不必白启动 WPS）。
    # 宏被 Excel 另存剥离后，_read_bin_text 静默返回空串、宏名解析兜底为默认名，
    # 若无此闸门，用户会在一轮无效重试后收到与「宏丢失」无关的报错，无从定位。
    # 注意：check_macro_lost 只在能确证是 xlsm 时才下断言，非 xlsm 一律放行。
    #
    # 【C21 · P2】模板路径存在性预检：不存在的路径必须在 start_app 之前拦下。
    # 缺陷背景（全功能回归实测复现）：传入不存在的模板路径时，check_macro_lost 对
    # 「文件不存在 / 非 zip / 打不开」**刻意放行**（防误报设计，见 template_recog.py
    # 该函数注释），路径顺利通过；占用检查又发生在 _open_session——已在 start_app
    # 之后，且 file_is_locked 对不存在的文件返回 True（open("r+b") 抛
    # FileNotFoundError，落在 OSError 分支）。结果是 WPS 被白启动，用户最终看到
    # 「汇总表被其它进程占用」这一**错误归因**——真实原因只是文件不存在。故在 K12
    # 同区、start_app 之前先行拦截：文案如实反映原因，也省下白启一个 WPS 进程的代价。
    # 守卫：tests/test_run_core_fake.py::test_s0_missing_template_raises_before_start_app
    if not os.path.isfile(template_path):
        raise RuntimeError(
            f"模板文件不存在：{template_path}\n"
            "请检查路径是否正确（文件被移动、重命名或删除时会出现此提示）。")
    _macro_lost = check_macro_lost(template_path)
    if _macro_lost:
        raise RuntimeError(_macro_lost)
    # 【2026-09-06 审查 P0-5 →【E13 · P1 · 2026-10-14】升级为硬闸】未打补丁的宏
    # 直接跑会在真实模板上令 WPS **崩溃/静默退出**，COM 调用永久阻塞——faulthandler
    # 真机取证：主线程卡 app.Run 4 分钟、期间零可见窗口/零弹窗、WPS 进程随后消失
    # （2026-08 代 汇总表模板.xlsm，未打补丁直跑复现）。旧注释「单趟批量路径在旧宏
    # 下仍可工作、此处只告警不阻断」的假设被本轮证伪，删除该撒谎说法。
    # 两闸分工：上方 K12 管「宏在不在」，本闸管「宏新不新」——check_tzfix_patch
    # 两级判定（缺标记 / 标记在但单列·滚动未归一）非空即拦，文案自带「修复模板宏」
    # 指引（重打幂等自愈）。假文件/纯数据簿（读不到宏文本）返回 None 不拦；
    # 宏被剥离（合法 xlsm 无 bin）由上方 K12 硬闸负责。
    # 守卫：tests/test_run_core_fake.py::test_s0b_unpatched_macro_rejected_before_start_app
    _tzfix_warn = check_tzfix_patch(template_path)
    if _tzfix_warn:
        raise RuntimeError(_tzfix_warn)


def _auto_repatch_macro(cfg, template_path) -> tuple[bool, str | None]:
    """老模板宏补丁自动重打（按 MACRO_PATCH_MARKERS 全清单；幂等、自带写前备份）。

    返回 ``(done, error)``；失败不阻断但必须留痕（结果字段 + 运行日志两个用户可见通道）。
    模板被占用时跳过（避免磁盘补丁被 WPS 内存旧态覆盖）。
    """
    # 【2026-10-23 · F2】老模板宏补丁自动重打的结果（在 ctx 建立前先算出来，
    #   稍后挂进 ctx.result ⇒ 进 summary_lines() ⇒ 用户在弹窗里看得见）。
    _macro_repatch_done = False
    _macro_repatch_error: str | None = None
    # 【2026-10-23 · F2】**老模板自动重打补丁**（兑现发布说明的承诺）。
    #
    # 缺陷形态：发布说明写「宏会被自动重打补丁：老模板缺 [WEATHER-HISTORY-V1]
    # ⇒ 工具自检报… ⇒ 自动重打（写前自动备份）」，而**运行路径从不调用**修补逻辑
    # （只有手动「修补宏…」按钮会调）⇒ 老用户升级后跑**回填历史期**时，
    # 天气**仍是 N/A**，且界面**无任何提示** ⇒ 升级本身反而引入新坑。
    # 处置：按**唯一权威源** ``common.MACRO_PATCH_MARKERS`` 全清单判一次；
    #   缺项 ⇒ 运行前**自动重打**（幂等、自带写前备份）⇒ 兑现承诺。
    #   重打失败 ⇒ **不阻断**（老模板也能跑，只是个别功能不生效），
    #   但**必须留痕并提示**（不能让"没修好"长得像"没问题"）。
    # ⚠ 诊断**一律不走 print**：exe 是 console=False，stdout→devnull ⇒ print 在
    #   用户机器上**看不见**（守卫 tools/_verify_observability_reachable.py 的
    #   棘轮只许下降，也不许新增）。这里把结论写进两个**用户可见**通道：
    #     ① ``RunResult.macro_repatch_*`` ⇒ summary_lines() ⇒ 桌面弹窗 / Web 摘要；
    #     ② ``_disk_log`` ⇒ 运行日志（事后可查）。
    _stale = None
    if getattr(cfg, "auto_repatch_macro", True):
        _stale = check_macro_current(template_path)
    if _stale:
        # 【2026-12-25 审查轮】模板已被占用/已在 WPS 中打开 ⇒ 开簿前写盘会被随后
        # wb.Save 用内存旧态覆盖（补丁静默丢失）⇒ 跳过并如实告知（不阻断本次运行）。
        if _file_is_locked(template_path):
            _macro_repatch_error = (
                "汇总表正被占用或已在 WPS 中打开，已跳过开簿前宏自动重打"
                "（避免磁盘写入被 WPS 内存旧态覆盖）；请关闭该文件后重新运行以应用补丁。")
            _disk_log("! %s\n" % _macro_repatch_error)
        else:
            _disk_log("! 汇总表宏不是当前世代，正在自动重打补丁：%s\n" % _stale)
            try:
                # ⚠ 成功判据是 ``after.ok``（repair_macro 的契约）——report **无顶层 ok**。
                #   曾判 `_rep.get("ok")` ⇒ 恒 None ⇒ 老模板每次都谎报「未成功：未知原因」。
                # ADR-3-lazy: 补丁模块近 20 万字符、只在"老模板"冷路径用 ⇒ 不提为模块级（否则每次启动付 import 成本）。
                from monitor_tool.core.template_patch import patch_template
                _rep = patch_template(template_path)
                if isinstance(_rep.get("after"), dict) and _rep["after"].get("ok"):
                    _macro_repatch_done = True
                    _disk_log("已自动重打宏补丁（重打前已自动备份）：%s\n" % template_path)
                else:
                    _up = _rep.get("upgrade") or {}
                    _macro_repatch_error = str(_rep.get("error") or _up.get("error") or "未知原因")
                    _disk_log("! 自动重打宏补丁未完全成功：%s（运行继续；个别功能可能不生效）\n"
                              % _macro_repatch_error)
            except Exception as _pe:  # noqa: BLE001 - 重打失败不得阻断运行
                _macro_repatch_error = repr(_pe)
                _disk_log("! 自动重打宏补丁失败：%r（运行继续；个别功能可能不生效）\n" % (_pe,))
    return _macro_repatch_done, _macro_repatch_error


def _announce_and_resolve_macro(template_path, macro, pdf_mode) -> str:
    """打印运行头（模板/宏/PDF 方式），解析并硬校验可执行宏名；返回实际执行宏名。"""
    app_logger.info("=" * 52)
    app_logger.info(f"模板文件：{template_path}")
    # 执行宏名解析：模板改名后用户可能未同步改 MACRO_DEFAULT；若请求宏名在模板
    # JSA 中不存在，则按指纹探测实际入口宏（resolve_run_macro_from_file），保证仍能运行。
    _macro = resolve_run_macro_from_file(template_path, macro)
    if _macro != macro:
        app_logger.info(f"执行宏  ：{_macro}（模板中未找到「{macro}」，按内容探测改用）")
    else:
        app_logger.info(f"执行宏  ：{macro}")
    # 【O3 修复 · 2026-10-14】可编程性硬校验：`app.Run` 只能调用**零参**函数。
    # 传入带参的内部 API（如 MF_AddColumnsToSheets(sheetList, label)）时，
    # `app.Run` **静默无效**——不抛异常、不报错，于是 macro_ok=True 而实际
    # 零产出（真机实测 0/10 表追加、日期序列号未变）。这里在**启动 WPS 之前**
    # 拦住，避免白启动一个 WPS 进程并给用户一句"完成"。
    if not is_runnable_macro(template_path, _macro):
        raise RuntimeError(
            "执行宏「%s」不是可编程入口（宏中未定义零参同名函数）。\n"
            "WPS 的 Application.Run 只能调用**无参**函数；带参的内部 API "
            "被调用时会静默无效 —— 表现为「显示完成但一列数据都没加」。\n"
            "处理办法：面板「运行参数」里把宏名改为该模板的零参入口，"
            "常用为「一键合并执行」/「RunAllMacros」/「一键添加任务」。" % _macro)
    app_logger.info("PDF 导出：%s" % ("WPS 原生对话框" if pdf_mode == "dialog" else "COM 直出（无弹窗）"))
    app_logger.info("=" * 52)

    return _macro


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
            random_seed=_rs_seed,          # 【§429】归一 + 非法值留痕见 run_params.resolve_random_seed
            random_notes=getattr(cfg, "random_notes", None),
            # 【A-29② · §257】默认不注入 ⇒ 接管整段不执行（拍板的「默认关」）
            weather_fetch=getattr(cfg, "weather_fetch", None),
            # 【2026-09-06 审查 P0-1】结构化结果对象：此处先挂空壳，mode / rounds_requested 在
            # per_round 判定之后补齐 —— 与改造前「装配处一次性构造」在任何观测点上等价（中间无人读）。
            result=RunResult())
        # 【F2】宏补丁自动重打的结论挂进结果对象 ⇒ 经 summary_lines() 进桌面弹窗 / Web 摘要（用户可见）。
        if _rs_note:                       # 【§429】种子被静默归 0 = 用户以为可复现却不可复现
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
            # 【§101】T1 开关**留在 run_core**（单一真源；7 个真机套件直接给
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
