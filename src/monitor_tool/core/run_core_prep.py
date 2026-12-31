# -*- coding: utf-8 -*-
"""自动填充/随机参数/宏解析等运行前准备（从 run_core.py 抽出）"""
from __future__ import annotations

import os
import re

import openpyxl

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
from monitor_tool.core.template_recog import (
    check_macro_lost,
    check_tzfix_patch,
)
from monitor_tool.utils.applog import app_logger

# 2026-10-17 P0-1：结构化日志上下文（utils 层叶模块，无反向依赖，符合 ADR-3）

# 【W0-3 · 2026-10-30】生产 COM 超时护栏：WPS 无响应时让任务干净失败（R-1）。
# 本模块接入两处：RunHooks.open_workbook（Workbooks.Open）与 run_core 入口的
# reset_guard（每个任务线程各有一份 wedged 状态，运行开始时必须清零）。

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
        _opened = _rc()._find_open_workbook(getattr(ctx, "app", None), tpl)
    except Exception:  # noqa: BLE001 - 探测失败按"未打开"走原路径（不阻断主线）
        _opened = None
    if _opened is not None:
        _msg = ("模板已在 WPS 中打开，跳过开簿前模块自动补全"
                "（避免磁盘写入被 WPS 内存旧态覆盖）；请关闭该文件后重试以应用补全")
        app_logger.info("!" + _msg)
        _rc()._disk_log("!" + _msg + "\n")
        if getattr(ctx, "result", None) is not None:
            ctx.result.template_warnings.append(_msg)
        return
    try:
        res = _rc()._autofill_modules(tpl, daily if daily and os.path.isfile(daily) else None)
    except Exception as exc:  # noqa: BLE001 - 补全失败不得影响主流程
        _rc()._disk_log("! 模板模块自动补全异常：%r（不影响本次运行）\n" % (exc,))
        return
    for item in (res.get("created") or []) + (res.get("appended") or []) + (res.get("renamed") or []):
        app_logger.info("模板模块补全：%s" % item)
        _rc()._disk_log("模板模块补全：%s\n" % item)
    for f in (res.get("written_formulas") or []):
        app_logger.info("模板模块补全：日报表 %s" % f)
    for item in (res.get("skipped") or []):
        _rc()._disk_log("! 模板模块自动补全跳过：%s\n" % item)
    for item in (res.get("errors") or []):
        _rc()._disk_log("! 模板模块自动补全失败：%s\n" % item)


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
        seed = int(getattr(ctx, "random_seed", 0) or 0)   # 已在 ctx 构造处归一（含配置表来源）
    except Exception:  # noqa: BLE001 - 非法值按"不启用"处理并留痕
        app_logger.info("! RANDOM_SEED 不是整数，已忽略（本次按真随机运行）")
        return False
    # 【自愈】上次运行若把种子表达式写进了汇总表，本次必须能认出来并处理：
    #   · seed=0 ⇒ 还原成 RAND()（否则会静默复现上一次的数据，每期都一样）；
    #   · seed!=0 ⇒ 先把旧表达式整体换成本次的新表达式（避免嵌套叠加）。
    old_expr = _rc()._find_seeded_expr(getattr(ctx, "template_path", None))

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
      S1 会**复用**用户已打开的汇总表（`_rc()._find_open_workbook`）。编排层若先用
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
    # 口径与 _rc()._readback_target_names 的 sheet_values.get(n, True) 一致（未登记 = on）。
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
    # 限差同规：留到运行期才抛会被 A 层兜底 except 吞掉 ⇒ 该表及其后所有表都不写 ⇒ 退化「复制上一期」。
    if getattr(cfg, "random_values", None):
        # ADR-3-lazy: 仅"有每表参数"时才需要，避免无谓的 core 内互引
        from monitor_tool.core.config_validate import random_params_problem
        _bad_params = random_params_problem(cfg.random_values)
        if _bad_params:
            raise RuntimeError(
                "每表参数不合法，已在启动 WPS 前中止：" + "；".join(_bad_params))
    from monitor_tool.core import limit_apply as _la, template_precheck as _tp   # noqa: I001 - ADR-3-lazy，仅本路径需要
    _tp.enforce(str(template_path), _la.preflight(getattr(cfg, "config_values", None)), log=_rc()._disk_log)  # G-4① 预检
    from monitor_tool.core import point_effect as _peff   # noqa: I001 - ADR-3-lazy
    _po_bad = _peff.preflight(_peff.active())  # 逐测点参数：行号非法/结构变了就拒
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
    # 该函数注释），路径顺利通过；占用检查又发生在 _rc()._open_session——已在 start_app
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
    #     ① ``_rc().RunResult.macro_repatch_*`` ⇒ summary_lines() ⇒ 桌面弹窗 / Web 摘要；
    #     ② ``_rc()._disk_log`` ⇒ 运行日志（事后可查）。
    _stale = None
    if getattr(cfg, "auto_repatch_macro", True):
        _stale = _rc().check_macro_current(template_path)
    if _stale:
        # 【2026-12-25 审查轮】模板已被占用/已在 WPS 中打开 ⇒ 开簿前写盘会被随后
        # wb.Save 用内存旧态覆盖（补丁静默丢失）⇒ 跳过并如实告知（不阻断本次运行）。
        if _rc()._file_is_locked(template_path):
            _macro_repatch_error = (
                "汇总表正被占用或已在 WPS 中打开，已跳过开簿前宏自动重打"
                "（避免磁盘写入被 WPS 内存旧态覆盖）；请关闭该文件后重新运行以应用补丁。")
            _rc()._disk_log("! %s\n" % _macro_repatch_error)
        else:
            _rc()._disk_log("! 汇总表宏不是当前世代，正在自动重打补丁：%s\n" % _stale)
            try:
                # ⚠ 成功判据是 ``after.ok``（repair_macro 的契约）——report **无顶层 ok**。
                #   曾判 `_rep.get("ok")` ⇒ 恒 None ⇒ 老模板每次都谎报「未成功：未知原因」。
                # ADR-3-lazy: 补丁模块近 20 万字符、只在"老模板"冷路径用 ⇒ 不提为模块级（否则每次启动付 import 成本）。
                from monitor_tool.core.template_patch import patch_template
                _rep = patch_template(template_path)
                if isinstance(_rep.get("after"), dict) and _rep["after"].get("ok"):
                    _macro_repatch_done = True
                    _rc()._disk_log("已自动重打宏补丁（重打前已自动备份）：%s\n" % template_path)
                else:
                    _up = _rep.get("upgrade") or {}
                    _macro_repatch_error = str(_rep.get("error") or _up.get("error") or "未知原因")
                    _rc()._disk_log("! 自动重打宏补丁未完全成功：%s（运行继续；个别功能可能不生效）\n"
                              % _macro_repatch_error)
            except Exception as _pe:  # noqa: BLE001 - 重打失败不得阻断运行
                _macro_repatch_error = repr(_pe)
                _rc()._disk_log("! 自动重打宏补丁失败：%r（运行继续；个别功能可能不生效）\n" % (_pe,))
    return _macro_repatch_done, _macro_repatch_error


def _announce_and_resolve_macro(template_path, macro, pdf_mode) -> str:
    """打印运行头（模板/宏/PDF 方式），解析并硬校验可执行宏名；返回实际执行宏名。"""
    app_logger.info("=" * 52)
    app_logger.info(f"模板文件：{template_path}")
    # 执行宏名解析：模板改名后用户可能未同步改 MACRO_DEFAULT；若请求宏名在模板
    # JSA 中不存在，则按指纹探测实际入口宏（_rc().resolve_run_macro_from_file），保证仍能运行。
    _macro = _rc().resolve_run_macro_from_file(template_path, macro)
    if _macro != macro:
        app_logger.info(f"执行宏  ：{_macro}（模板中未找到「{macro}」，按内容探测改用）")
    else:
        app_logger.info(f"执行宏  ：{macro}")
    # 【O3 修复 · 2026-10-14】可编程性硬校验：`app.Run` 只能调用**零参**函数。
    # 传入带参的内部 API（如 MF_AddColumnsToSheets(sheetList, label)）时，
    # `app.Run` **静默无效**——不抛异常、不报错，于是 macro_ok=True 而实际
    # 零产出（真机实测 0/10 表追加、日期序列号未变）。这里在**启动 WPS 之前**
    # 拦住，避免白启动一个 WPS 进程并给用户一句"完成"。
    if not _rc().is_runnable_macro(template_path, _macro):
        raise RuntimeError(
            "执行宏「%s」不是可编程入口（宏中未定义零参同名函数）。\n"
            "WPS 的 Application.Run 只能调用**无参**函数；带参的内部 API "
            "被调用时会静默无效 —— 表现为「显示完成但一列数据都没加」。\n"
            "处理办法：面板「运行参数」里把宏名改为该模板的零参入口，"
            "常用为「一键合并执行」/「RunAllMacros」/「一键添加任务」。" % _macro)
    app_logger.info("PDF 导出：%s" % ("WPS 原生对话框" if pdf_mode == "dialog" else "COM 直出（无弹窗）"))
    app_logger.info("=" * 52)

    return _macro
