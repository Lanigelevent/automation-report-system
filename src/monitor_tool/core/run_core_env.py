# -*- coding: utf-8 -*-
"""运行环境/注册表/EXE 探测与 Excel 竞争检测（从 run_core.py 抽出）"""
from __future__ import annotations

import contextlib
import glob
import os
import re
from typing import Any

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
from monitor_tool.utils.applog import app_logger

# 2026-10-17 P0-1：结构化日志上下文（utils 层叶模块，无反向依赖，符合 ADR-3）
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
        for clsid in _rc()._registry_default_values(winreg_mod, progid + "\\CLSID"):
            for cmd in _rc()._registry_default_values(
                    winreg_mod, "CLSID\\" + clsid + "\\LocalServer32"):
                exe = _rc()._exe_from_local_server_command(cmd)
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
    for pat in _rc()._WPS_EXE_GLOBS:
        # 逐条 glob 容错：某条模式取不到只丢该模式，其余照常。**后果由上层如实
        # 承担** —— found 为空时 ``_rc()._try_launch_portable_wps`` 返回 None，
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
    if _rc()._is_real_excel_installed(winreg):
        found.append("excel")
    if _rc()._progid_exists(winreg, _RIVAL_PROGIDS["libreoffice"]):
        found.append("libreoffice")
    return found


def _set_automation_security(app: Any, level: int | None) -> int | None:
    """设置 COM 应用的 AutomationSecurity，返回**原值**（取不到返回 None）。

    【P0-4 修复】供 ``_rc().RunHooks.open_workbook`` 在打开工作簿期间临时收紧宏自动执行。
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
