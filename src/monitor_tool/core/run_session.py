# -*- coding: utf-8 -*-
"""会话生命周期：开簿 → 执行准备 → 保存前闸 → 收尾（S1–S16 + 看门狗）。

【行数债轮 · 2026-10-24】从 ``core/run_core.py`` 搬出（**纯搬移**）：判定、顺序、
回退条件、异常语义、**日志文案逐字未改**；``run_core`` 继续显式再导出同名 ⇒ 外部
``from monitor_tool.core.run_core import ...`` 零改动。

搬过来的是哪一组
----------------
* **会话生命周期 6 个**：``_open_session``（S1–S4 开簿）/ ``_prepare_execution``
  （S5–S9 执行准备）/ ``_pre_save_finish``（S11–S12 保存前的两道闸）/
  ``_finalize_session``（S13–S16 写前备份→保存→只关已保存的→结果装配）/
  ``_wind_down``（finally 收工）/ ``_start_watchdog``（看门狗启动，与
  ``_wind_down`` 成对：谁创建谁收尾）；
* **开簿助手 6 个**（``_norm_path`` / ``_collect_open_failure_evidence`` /
  ``_diagnose_open_failure`` / ``_find_same_basename_workbook`` /
  ``_find_open_workbook`` / ``_file_is_locked``）：**只被开簿链使用**
  ⇒ 必须同搬，否则本模块要反向 import ``run_core`` ⇒ 成环（ADR-3 破环）；
* ``_clamp_gen_ints``（执行准备里唯一的配置整数值钳制）与 ``_readback_target_names``
  （收尾对账的表名单）：各自只有一个调用点，且都在上面这组里 ⇒ 随主段同搬。

依赖方向
--------
``run_core → run_session``（单向）；本模块**不** import ``run_core`` ⇒ 无循环依赖
（已用 AST 双向闭合校验实证）。

⚠ **搬移不改行为**：真正的判据是**重构等价性工具**
``tools/_verify_refactor_equivalence.py``（逐行 stdout 对比 + AST print 实参多重集
对比，连**未触发分支**的文案都查）与真机 E2E，不是本文件的排版。
"""

from __future__ import annotations

import os

from monitor_tool.core import rerun_period

# 2026-12-31 A4w：诊断层与收尾层拆到 run_session_diag.py / run_session_finish.py（显式再导出）
from monitor_tool.core.constants import CONFIG_SHEET
from monitor_tool.core.macro_patch import (
    _backup_template_before_write as _backup_template_before_write,
)

# 【E1 · 2026-10-20】限差判官：判"落盘值还能不能由模板公式产生" +
# "抽样被模板夹取的概率"。⚠ **不判**"这一轮是否触发了修正"—— 回读侧
# 可证不可判定（修正是多对一映射，见 core/limit_judge.py 文件头 §三）。
# 2026-09-02（ADR-3）：macro_patch / sheet_sync 的符号原置于文件尾破环。二者均不再
# 反向 import run_core（环已解耦），Archi 已实测无真实环 → 按决策③前移至顶部。
from monitor_tool.core.run_session_diag import _c2_sleep as _c2_sleep
from monitor_tool.core.run_session_diag import _clamp_gen_ints as _clamp_gen_ints
from monitor_tool.core.run_session_diag import (
    _collect_open_failure_evidence as _collect_open_failure_evidence,
)
from monitor_tool.core.run_session_diag import _diagnose_open_failure as _diagnose_open_failure
from monitor_tool.core.run_session_diag import _file_is_locked as _file_is_locked
from monitor_tool.core.run_session_diag import _find_open_workbook as _find_open_workbook
from monitor_tool.core.run_session_diag import (
    _find_same_basename_workbook as _find_same_basename_workbook,
)
from monitor_tool.core.run_session_diag import _norm_path as _norm_path
from monitor_tool.core.run_session_finish import _finalize_session as _finalize_session
from monitor_tool.core.run_session_finish import _pre_save_finish as _pre_save_finish
from monitor_tool.core.run_session_finish import _readback_target_names as _readback_target_names
from monitor_tool.core.run_session_finish import _start_watchdog as _start_watchdog
from monitor_tool.core.run_session_finish import _wind_down as _wind_down
from monitor_tool.core.run_single import _drain_alerts
from monitor_tool.core.sheet_sync import (
    _ComSheet,
    _count_enabled_switches,
    _ensure_silent_mode,
    _sync_config,
    _write_sheet_switches,
)

# 【2026-10-23】模板契约（结构前置断言）：吸收外部经验「Templates are a contract」
#   ⇒ 跑之前把「这张模板还具备跑出完整产物的结构吗」断言一次。
from monitor_tool.core.template_contract import build_view, check_contract, contract_state

# 2026-10-19 P7-1②：模板体检（幻影 UsedRange 预检）。纯函数判据 + 两级筛，
# 只在宏之前读一次 UsedRange 列数；判定阈值与 tools/_verify_template_health.py 同源。
from monitor_tool.core.template_health import check_phantom_columns, check_scale_budget
from monitor_tool.core.template_recog import (
    detect_config_sheet,
    recognition_warnings,
    score_sheets,
)
from monitor_tool.core.template_recog import detect_data_sheets as detect_data_sheets
from monitor_tool.utils import perf_probe as _perf
from monitor_tool.utils.applog import app_logger
from monitor_tool.wps.wps_com import _safe_com_op
from monitor_tool.wps.wps_window import error_alerts as error_alerts
from monitor_tool.wps.wps_window import take_alert_log as take_alert_log
from monitor_tool.wps.wps_window import take_watchdog_exit as take_watchdog_exit

# 保留测试 patch 面所需的模块属性


def _open_session(ctx) -> None:
    """【ADR-6 · R2 步骤 B】打开/复用两份工作簿 + 取磁盘基线 + 来回激活重算（原 S1–S4）。

    原为 ``run_core`` 主体内的第一段，此处**纯搬运**：判据、文案、异常语义、
    sleep 时长一律逐字保留，不做任何"顺手清理"。唯一的改动是跨函数边界的产出
    （``wb`` / ``dwb`` / 磁盘基线）改为写回 ctx —— 步骤 C/D 之后 S5–S12 与
    收尾都在别的函数里，只能经 ctx 交换，绝不能再靠局部变量传递。

    守卫（均为**行为**断言，不看源码字面，故纯搬运不会假红）：
      tests/test_run_core_fake.py::test_s1_reuse_already_open_workbook
      tests/test_run_core_fake.py::test_s1_locked_template_raises_without_open
      tests/test_run_core_fake.py::test_s3_daily_opened_through_hooks_seam
      tests/test_run_core_fake.py::test_s3_template_opened_strictly_before_daily
      tests/test_run_core_fake.py::test_s3_activation_is_interleaved_round_trip
      tests/test_run_core_fake.py::test_s4_activate_calculate_before_macro
    """
    _perf.mark("session.begin")
    app = ctx.app
    hooks = ctx.hooks
    template_path = ctx.template_path
    daily_path = ctx.daily_path
    main_hwnd = ctx.main_hwnd
    pids = ctx.pids

    # ---- S1 打开/复用汇总表（占用即报错，绝不覆盖他人未保存修改）----
    # 重跑某一期：先恢复快照（并关掉 WPS 里已打开的汇总表）再打开——顺序不可颠倒。
    if ctx.restore_snapshot:
        rerun_period.restore_before_open(app, template_path, ctx.restore_snapshot,
                                         find_open=_find_open_workbook)
    try:
        # 【P0】先查重复用：已在本实例打开则绝不再次 Open（否则 WPS 会问
        # 「已打开，是否重新打开？」，看门狗会自动点「是」-> 丢弃用户未保存修改）。
        ctx.wb = _find_open_workbook(app, template_path)
        if ctx.wb is not None:
            app_logger.info("! 汇总表已在本 WPS 实例中打开，直接复用（保留未保存修改）。")
        else:
            # 【2026-10-23 · 同名冲突闸】实例里开着**另一个目录下的同名**汇总表
            # ⇒ WPS 认的是"同名文档" ⇒ 继续打开会触发同名冲突（实测形态：
            # RPC 服务器不可用 / 打开后 0 个已保存的工作簿 / 无法枚举工作表
            # —— **都与真实原因无关**）⇒ 这里给**可执行**的指引，而不是让它 cryptic 地炸。
            _same = _find_same_basename_workbook(app, template_path)
            if _same is not None:
                _same_name = _same[1]
                raise RuntimeError(
                    "WPS 里已打开**另一个同名**的汇总表：\n"
                    "  已打开：%s\n"
                    "  本次要打开：%s\n"
                    "两者**不是同一个文件**，但 WPS 认的是「同名文档」⇒ 继续打开会触发"
                    "同名冲突（可能表现为「RPC 服务器不可用」或「打开后没有已保存的工作簿」）。\n"
                    "处理办法：先在 WPS 里关闭那个文件（或把它改名），再重新运行。"
                    % (_same_name, template_path))
            if _file_is_locked(template_path):
                raise RuntimeError(
                    f"汇总表被其它进程占用（可能已在 WPS/Excel 中打开）：{template_path}\n"
                    "请先关闭该文件后重试，以免覆盖他人未保存的修改。")
            ctx.wb = hooks.open_workbook(app, template_path, trust_macros=True)
    except RuntimeError:
        raise
    except Exception as e:
        # 【O4 修复 · 2026-10-14】区分「文件真被占用」与「残留 WPS 实例劫持」。
        #
        # 实测（本轮全量测试）：环境里残留一个**无窗口** WPS 僵尸进程
        # （Hwnd=0、命令行 `/et /Automation -Embedding`，上一轮异常中断留下的）时，
        # 生产 `Dispatch` 会连到它，而它的 Workbooks 集合已损坏 ⇒
        # `_find_open_workbook` 里 `str(w.FullName)` 抛异常、`Workbooks.Open`
        # 以 `0x80010001 (RPC_E_CALL_REJECTED)` 失败。此前这里统一报
        # 「可能被 WPS/Excel 占用、文件损坏或无写入权限」——**与真实原因无关**，
        # 用户会去查文件权限/文件是否损坏，方向完全错，且无法自愈。
        #
        # 现在把「Workbooks 集合不可用」单独识别出来，给可执行指引。
        _hint = _diagnose_open_failure(app, template_path, e)
        raise RuntimeError(_hint or
                           f"无法打开汇总表（可能被 WPS/Excel 占用、文件损坏或无写入权限）：{e}")

    # ---- S2 记录会话起始的磁盘快照（S12 防覆盖闸门的唯一消费点）----
    # 【2026-09-02 P0-B】记录会话起始的磁盘快照，供保存前校验。
    # 场景：本会话期间文件被外部改动（用户手动编辑、另一实例保存、
    # 或 P0-B 的 openpyxl 写回），若仍无条件 wb.Save，会把外部改动
    # 连同用户未察觉的旧内存版本一起落盘——改动静默丢失。
    try:
        ctx.tpl_mtime0 = os.path.getmtime(template_path)
        ctx.tpl_size0 = os.path.getsize(template_path)
    except OSError:
        ctx.tpl_mtime0, ctx.tpl_size0 = None, None

    # ---- S3 打开日报表（同一实例内，保活链接）----
    # 若存在日报表，在同一实例内同时打开（同时打开两份 + 来回激活）
    if daily_path and os.path.exists(daily_path):
        try:
            ctx.dwb = _find_open_workbook(app, daily_path)
            if ctx.dwb is not None:
                app_logger.info("! 日报表已在本 WPS 实例中打开，直接复用。")
            else:
                # 【2026-10-23】同名另一路径的日报表 ⇒ **不阻断**（日报表是可选件），
                # 但必须**明说**（否则用户看到的会是后面一句没头没脑的「无法枚举工作表」）。
                _same_d = _find_same_basename_workbook(app, daily_path)
                if _same_d is not None:
                    app_logger.info("! WPS 里已打开另一个同名的日报表（%s）—— 本次**跳过**日报表"
                          "（避免 WPS 同名冲突）；如需联动刷新，请先关闭那个文件。"
                          % _same_d[1])
                    ctx.dwb = None
                elif _file_is_locked(daily_path):
                    app_logger.info(f"! 日报表被其它进程占用，跳过（仅处理汇总表）：{daily_path}")
                    ctx.dwb = None
                else:
                    ctx.dwb = hooks.open_workbook(app, daily_path)
        except Exception as e:
            app_logger.info(f"! 日报表打开失败（仅处理汇总表）：{e}")
            ctx.dwb = None

    # ---- S4 来回激活两份文件 + 重算 + 清弹窗（必须在宏之前）----
    # 来回激活两份文件，确保都完全加载（避免只显示未加载，链接不生效）
    #
    # 【W0-3 · 2026-10-30】Activate / Calculate 也走 `_safe_com_op`：
    # 大表刚打开时 WPS 仍在加载，这几步实测会长时间不返回；超时护栏让
    # 「WPS 一直忙」变成可行动报错，而不是无限等待。
    if ctx.dwb is not None:
        for _ in range(2):
            _safe_com_op(ctx.wb.Activate, main_hwnd=main_hwnd, pid_set=pids)
            _c2_sleep(hooks, 0.4)
            _safe_com_op(ctx.dwb.Activate, main_hwnd=main_hwnd, pid_set=pids)
            _c2_sleep(hooks, 0.4)
    _safe_com_op(ctx.wb.Activate, main_hwnd=main_hwnd, pid_set=pids)
    _c2_sleep(hooks, 0.8)
    _safe_com_op(app.Calculate, main_hwnd=main_hwnd, pid_set=pids)
    _c2_sleep(hooks, 0.5)

    _drain_alerts(main_hwnd, pids, hooks.sleep)


def _locate_and_check_template(ctx):
    """S5/S5b/S5c/S5d：按内容指纹定位配置表 + 模板体检/规模护栏/契约前置断言（后三者只告警）。

    返回配置表对象并写回 ``ctx.cfg_sheet``（S7 置静默与 S11 还原都用它）。
    """
    wb = ctx.wb
    # ---- S5 按内容指纹定位配置表 ----
    # 预置默认值：若 detect_config_sheet / recognition_warnings 自身抛错，
    # except 分支引用 _cfg_name 会触发 NameError，反而掩盖真实的定位失败原因。
    _cfg_name = CONFIG_SHEET
    try:
        # 一次遍历的分数供下面两处复用（S5 两探测 + S5d build_view）：
        # 同一工作簿此前在本函数内被全表枚举 6 遍；此处全程只读，快照可跨段复用。
        # failed 一并收集：build_view 传给 detect_data_sheets 后，S5d 那一次
        # 全表实算（10 表真模板实测 ≈303ms）也被省掉；打分抛错的表仍在 detect_data_sheets
        # 里抛错 ⇒ 契约照样标「未验证」。
        _scores_failed: list[str] = []
        _scores = score_sheets(wb, failed_out=_scores_failed)
        _cfg_name = detect_config_sheet(wb, scores=_scores) or CONFIG_SHEET
        for _w in recognition_warnings(wb, scores=_scores):
            app_logger.info("⚠ " + _w)
        cfg_sheet = wb.Worksheets(_cfg_name)
    except Exception as e:
        raise RuntimeError(f"未找到配置表（按内容指纹定位：{_cfg_name}）：{e}") from e

    # ---- S5b 模板体检预检（2026-10-19 P7-1②）----
    # 幻影 UsedRange（WPS 视角列数远超文件真实内容）会让宏全幅扫描，单表从 1.3s
    # 涨到 61.4s，且不报任何错 —— 只能等跑完才知道慢。这里在**宏之前**读一次
    # UsedRange 列数（每表一个属性读，便宜），把"跑一半才发现"变成"跑之前就知道"。
    # ⚠ 体检是诊断，**绝不能**因为它拦住主链路；但失败也**不许静默吞掉** ——
    #   吞掉之后「没体检」和「体检通过」长得一模一样，正是本仓反复在治的形态。
    try:
        for _w in check_phantom_columns(wb, ctx.template_path):
            app_logger.info("⚠ " + _w)
            if ctx.result is not None:
                ctx.result.template_warnings.append(_w)
    except Exception as _e:
        app_logger.info("⚠ 模板体检未执行（%r）—— 未验证，非正常" % (_e,))

    # ---- S5c 规模护栏（T3-a · 2026-10-20）----
    # 幻影列抓的是「列」这一维；「行数 × 轮数」同样能让运行慢到不可用
    # （P7-2 实测：auto-calc 开启时逐格写约 32ms/格 ⇒ 30 轮可到小时级）。
    # 这里在**宏之前**只读扫一次模板规模（实测 0.21s），把"跑一半才发现慢"
    # 变成"跑之前就知道"。⚠ 同上：只告警、不阻断、不改 outcome；
    #   读不到必须显式说"未验证"，不许静默吞掉。
    try:
        for _w in check_scale_budget(ctx.template_path, ctx.rounds):
            app_logger.info("⚠ " + _w)
            if ctx.result is not None:
                ctx.result.template_warnings.append(_w)
    except Exception as _e:
        app_logger.info("⚠ 规模护栏未执行（%r）—— 未验证，非正常" % (_e,))

    # ---- S5d 模板契约前置断言（2026-10-23 · 吸收外部经验）----
    # 幻影列/规模护栏管的是「跑起来慢不慢」；**契约**管的是「跑出来是不是完整的」：
    # 模板被改过 ⇒ 产出「看起来完整、实际空」，而宏对缺表/缺字段**不报错**（静默跳过）。
    # ⇒ 这里在宏之前把结构要求逐条断言一次，产出**可行动**的人话清单。
    # ⚠ 同上：只告警、不阻断（没天气表只是天气栏空，监测数据仍正确）。
    try:
        _daily_ok: bool | None = None
        if ctx.daily_path:
            _daily_ok = os.path.isfile(ctx.daily_path)
        _cview = build_view(wb, daily_provided=bool(ctx.daily_path),
                            daily_readable=_daily_ok, scores=_scores,
                            failed=set(_scores_failed))
        _cmsgs = check_contract(_cview)
        _cstate = contract_state(_cview, _cmsgs)
        if ctx.result is not None:
            ctx.result.contract_state = _cstate
        for _w in _cmsgs:
            app_logger.info("⚠ " + _w)
            if ctx.result is not None:
                ctx.result.template_warnings.append(_w)
    except Exception as _e:
        app_logger.info("⚠ 模板契约未执行（%r）—— 未验证，非正常" % (_e,))
        if ctx.result is not None:
            ctx.result.contract_state = "未验证"

    # S7 置静默与 S11 还原都要用它，故随 ctx 带走
    ctx.cfg_sheet = cfg_sheet
    return cfg_sheet


def _write_config_and_switches(ctx, cfg_sheet):
    """S6：写回面板配置 + 工作表开关，返回写回后的 (启用数, 区块条目数)。"""
    config_values = ctx.config_values
    sheet_values = ctx.sheet_values
    config_label_map = ctx.config_label_map
    hooks = ctx.hooks
    # ---- S6 配置/开关写回 ----
    # 1) 把面板全部配置写回（更新已有 + 补全缺失）
    # 【2026-10-18 D1】把生成类整数钳进合法区间（运行路径此前完全没有守门）。
    config_values = _clamp_gen_ints(dict(config_values or {}))
    # 【2026-10-18 D2】两个期数旋钮**互斥**，此前完全静默。
    # 实测核实（读 JSA）：逐轮用的是 `MF_AppendNextDateColumn`，它读 GEN_INTERVAL_DAYS
    # 但**不读 GEN_PERIODS**；单趟批量追加才走 `_mfReadGenParams`（读 GEN_PERIODS）。
    # ⇒ 两者不会相乘：逐轮模式下 GEN_PERIODS 被**忽略**（Tessa 实测 rounds=1+GEN_PERIODS=3
    # 出 3 期即单趟路径）；单趟模式下 rounds 恒为 1。
    # 因此这里只需要把"被忽略的那个旋钮"喊出来，不要编造叠加关系（初版误写成相乘，已更正）。
    try:
        _gp = int(str(config_values.get("GEN_PERIODS", "1")).strip() or 1)
    except (TypeError, ValueError):
        _gp = 1
    _rd = int(getattr(ctx, "rounds", 1) or 1)
    if _rd > 1 and _gp > 1:
        app_logger.info(f"! 逐轮模式下「连续生成期数」({_gp}) 不生效：逐轮宏每轮只追加 1 期，"
              f"本次共 {_rd} 期（间隔仍按「每期间隔天数」）。"
              "如需一次追加多期，请改用单趟模式（轮数=1）。")
    upd, appd = _sync_config(_ComSheet(cfg_sheet), config_values, config_label_map)
    app_logger.info("配置写回：更新 %d 项，新增 %d 项。" % (upd, appd))
    # 2) 工作表开关写回（传入完整 sheet_values，由 _plan_switch_writes 统一规划）
    ch = _write_sheet_switches(cfg_sheet, sheet_values)
    app_logger.info("已写入工作表开关 %d 项。" % len(ch))
    # 【2026-08-31 修复 · 与宏侧语义对齐】判据必须是**写回后的真实启用态**，
    # 而非"本次请求了多少启用"（传空 sheet_values 是合法场景，后者恒为 0）；
    # 且必须与宏侧 MF_IsSheetEnabled 的 fail-open 语义一致 ——
    # 开关区块不存在/为空时宏默认**全部启用**，此时绝不能告警。
    _enabled_n, _switch_entries = _count_enabled_switches(cfg_sheet)
    if _switch_entries == 0:
        app_logger.info("配置表无「工作表开关」区块：宏按默认对所有真实监测表启用"
              "（与宏侧 MF_IsSheetEnabled 的 fail-open 一致）。")
    elif _enabled_n == 0:
        # 纵深防御：区块内条条都是关闭时，宏不会追加任何数据，必须明示
        app_logger.info("⚠ 警告：工作表开关区块 %d 项全部为关闭，宏不会为任何表追加数据"
              "（请在「执行开关」页勾选需要添加数据的表）。" % _switch_entries)
    else:
        app_logger.info("工作表开关区块：%d 项中启用 %d 项。" % (_switch_entries, _enabled_n))
    hooks.sleep(0.3)
    return _enabled_n, _switch_entries


def _force_silent_mode(cfg_sheet):
    """S7：运行期强制 SILENT_MODE=true（缺键自动补建）；返回 (row, orig, created) 供 S11 还原。"""
    # ---- S7 静默模式（只置位；还原在 S11，必须晚于宏）----
    # 【静默执行】自动化运行抑制宏内弹窗：逐轮宏每轮会弹「变化速率修复」等
    # 诊断 MsgBox，成串阻塞 COM 流程。宏侧 MF_IsSilent 已修复为可读取
    # SILENT_MODE，此处运行期强制置 true（通知改写 _RunLog 表），结束前还原。
    # 防御性修复（[SILENT-KEY-AUTOBUILD-V1]）：若配置表缺 SILENT_MODE 键
    # （如用户从模板另存出的新汇总表），旧实现因“仅当键存在才强制”而静默永不起效，
    # 诊断框成串弹出。现由 _ensure_silent_mode 在缺失时自动补建（值 true），
    # 还原时整行清空回到“无此键”的等价态，运行结束不在用户文件留 dangling 键。
    _silent_row = None
    _silent_orig = None
    _silent_created = False
    try:
        _silent_row, _silent_orig, _silent_created = _ensure_silent_mode(cfg_sheet)
        app_logger.info("已启用宏静默模式（宏内通知改写 _RunLog 表，不弹窗）。"
              + ("（配置表原缺 SILENT_MODE 键，运行期已补建）" if _silent_created else ""))
    except Exception as e:
        app_logger.info(f"! 启用静默模式失败（继续执行，弹窗由看门狗消纳）：{e}")
    return _silent_row, _silent_orig, _silent_created

def _prepare_execution(ctx) -> bool:
    """【ADR-6 · R2】定位配置表 → 写回配置/开关 → 置静默 → 判逐轮 → 补齐 ctx（原 S5–S9）。

    **纯搬运**：判据、文案、异常语义一律逐字保留，不做顺手清理。返回 ``per_round``
    供 run_core 体内的分派行使用 —— 分派行**故意留在本体**（test_gui_logic.py
    的 4 条顺序断言按 ``_run_rounds(ctx)`` / ``_safe_com_op(wb.Save`` 的**位置**锚定，
    分派行一走就假红）。

    跨函数边界的产出写回 ctx（S11 静默还原与 _run_rounds 都要用）：
      · cfg_sheet / _silent_row / _silent_orig / _silent_created
      · switch_entries / enabled_n
      · result.mode / rounds_requested

    ⚠️ switch_entries / enabled_n **必须显式回写**：ctx 已在 S0 预装配，此处若漏写，
    _run_rounds 拿到的是初值 0/0，「开关全关闭」分支永不成立（用户会被误导成
    date_exhausted「数据用完了」）。守卫：
      tests/test_run_core_fake.py::test_s9_switch_counts_reach_rounds_context
      tests/test_run_core_fake.py::test_s9_zero_append_all_switches_off_is_named
    """
    dwb = ctx.dwb
    export_pdf = ctx.export_pdf
    rounds = ctx.rounds
    cfg_sheet = _locate_and_check_template(ctx)
    _enabled_n, _switch_entries = _write_config_and_switches(ctx, cfg_sheet)
    _silent_row, _silent_orig, _silent_created = _force_silent_mode(cfg_sheet)
    ctx._silent_row = _silent_row
    ctx._silent_orig = _silent_orig
    ctx._silent_created = _silent_created

    # ---- S8 逐轮判定 ----
    # ---------- 逐轮追加模式（基于宏自动续列，exe 不管理日期）----------
    # K≥2 且勾选 PDF 导出且提供日报表：循环 K 次调用宏 MF_AppendNextDateColumn
    # （基于各监测表已有最大日期 + 间隔自动续列，exe 不读取/改写任何日期生成配置），
    # 每轮联动刷新日报表并导出一份带当日日期的 PDF。彻底取代旧版
    # 「改写配置表日期参数 + 循环结束还原」的 hack——模板的生成配置自始至终未被改动。
    # 其余情况（K=1 或 未导出 PDF）：走单趟——宏一次批量追加所有列（保留已落地的批量性能优化）。
    per_round = bool(export_pdf and dwb is not None and rounds >= 2)
    # 注：`fatal_err = None` 的初始化不随本函数搬走 —— 宏失败时的 fatal_err 由
    # 分派行（仍在 run_core 体内）无条件赋值，本函数内声明反而会被 ruff F841 判为
    # 未使用。语义不变：分派行之后才可能读到非 None 的 fatal_err。

    # 【2026-09-01】逐轮模式要求「K≥2 **且** 勾选 PDF 导出 **且** 提供日报表」三者齐备，
    # 否则回退单趟。这是数据模型决定的（分析区只算最新一期，见需求规格 §13.2），
    # 但对用户是**静默意外**：面板上填了 rounds=5，实际只跑 1 趟，日志里却没有任何说明。
    # 补一条显式提示，把"为什么没逐轮"讲清楚，避免用户以为 5 期都追完了。
    if rounds >= 2 and not per_round:
        _why = []
        if not export_pdf:
            _why.append("未勾选「导出日报表 PDF」")
        if dwb is None:
            _why.append("未提供日报表路径")
        app_logger.info("! 注意：rounds=%d 但走的是**单趟**模式（原因：%s）。"
              "逐轮『追加→刷新→导出』需要 K≥2 且勾选 PDF 导出且提供日报表三者齐备；"
              "本次只执行一次批量追加。" % (rounds, "；".join(_why) or "条件不满足"))

    # ---- S9 ctx 补齐（阶段 2 · 装配的第二步）----
    # 执行上下文装配（阶段 2 · 补齐）：把两个执行分支共享的运行态收敛到一处，
    # 便于核对；分支本身已提升为模块级函数，不再内联在本函数内。
    # 分两处装配是 ADR-6 抽函数的直接代价：ctx 必须在 _open_session 之前存在，
    # 而下面这些值只有等 S5–S8 跑完才产生。
    # ⚠️ switch_entries / enabled_n **必须显式回写**：预装配处拿到的是 S0 的防御性
    # 初值（0, 0），而 _run_rounds 用它们区分「开关全关闭」与「日期清单耗尽」
    # （守卫见 test_s9_switch_counts_reach_rounds_context）。
    ctx.switch_entries = _switch_entries
    ctx.enabled_n = _enabled_n
    ctx.result.mode = "rounds" if per_round else "single"
    ctx.result.rounds_requested = rounds
    return per_round


