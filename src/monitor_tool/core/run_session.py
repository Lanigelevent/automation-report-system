# -*- coding: utf-8 -*-
"""会话生命周期：开簿 → 执行准备 → 保存前闸 → 收尾（S1–S16 + 看门狗）。

【§103 行数债轮 · 2026-10-24】从 ``core/run_core.py`` 搬出（**纯搬移**）：判定、顺序、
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
（已用 AST 双向闭合校验实证，见开发日志 §103）。

⚠ **搬移不改行为**：真正的判据是**重构等价性工具**
``tools/_verify_refactor_equivalence.py``（逐行 stdout 对比 + AST print 实参多重集
对比，连**未触发分支**的文案都查）与真机 E2E，不是本文件的排版。
"""

from __future__ import annotations

import contextlib
import os
import threading
from typing import Any

from monitor_tool.core import rerun_period
from monitor_tool.core.common import file_is_locked
from monitor_tool.core.config_validate import INT_BOUNDS
from monitor_tool.core.constants import CONFIG_SHEET

# 【E1 · 2026-10-20】限差判官：判"落盘值还能不能由模板公式产生" +
# "抽样被模板夹取的概率"。⚠ **不判**"这一轮是否触发了修正"—— 回读侧
# 可证不可判定（修正是多对一映射，见 core/limit_judge.py 文件头 §三）。
from monitor_tool.core.limit_judge import LimitJudgeReport, judge_template_limits

# 2026-09-02（ADR-3）：macro_patch / sheet_sync 的符号原置于文件尾破环。二者均不再
# 反向 import run_core（环已解耦），Archi 已实测无真实环 → 按决策③前移至顶部。
from monitor_tool.core.macro_patch import _backup_template_before_write
from monitor_tool.core.readback import (
    ReadbackReport,
    ValueReadbackReport,
    verify_append_readback,
    verify_values_readback,
)
from monitor_tool.core.run_result import RunResult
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
    detect_data_sheets,
    recognition_warnings,
    score_sheets,
)
from monitor_tool.utils import perf_probe as _perf
from monitor_tool.utils import perf_switches
from monitor_tool.utils.applog import app_logger
from monitor_tool.utils.log import _disk_log
from monitor_tool.wps import com_guard
from monitor_tool.wps.wps_com import _safe_com_op
from monitor_tool.wps.wps_window import (
    _watcher,
    # 2026-10-06（A3）：看门狗时限按轮数动态计算 + 超时退出留痕。
    compute_watchdog_deadline,
    error_alerts,
    estimate_round_seconds,
    # 2026-09-02（K8）：弹窗消纳留痕的读取端，见 _wind_down 收尾里的告警逻辑。
    take_alert_log,
    take_watchdog_exit,
)


def _norm_path(p: str) -> str:
    """规范化路径（大小写 + 分隔符统一），用于「工作簿是否已打开」的比对。"""
    try:
        return os.path.normcase(os.path.abspath(p))
    except Exception:
        return p


def _collect_open_failure_evidence(app: Any, path: str) -> list[str]:
    """采集「开簿失败」的**现场信息**（每条都尽量不抛异常）。

    为什么需要（2026-10-23）
    ----------------------
    「单趟首期偶发无法打开汇总表」（``-2147352567`` / DISP_E_EXCEPTION）
    自 v2026.10.23.2330 起登记、**至今未复现** ⇒ 没有现场证据就**无法定位**。
    ⇒ 把它变成「**一旦发生就自动留证**」：诊断文案里带上这些事实，
    用户把报错贴回来时，证据已经在里面了（不必再复现一次）。
    """
    out: list[str] = []
    # ① 文件是否被独占锁住
    try:
        out.append("文件被独占锁住：%s" % ("是" if _file_is_locked(path) else "否"))
    except Exception as exc:  # noqa: BLE001 - 取不到就如实说取不到
        out.append("文件锁状态：取不到（%r）" % (exc,))
    # ② 自动化实例的窗口句柄（0 = 无窗口 ⇒ 僵尸实例的典型特征）
    try:
        out.append("WPS 实例窗口句柄：%s" % (int(getattr(app, "Hwnd", 0) or 0),))
    except Exception as exc:  # noqa: BLE001
        out.append("WPS 实例窗口句柄：取不到（%r）" % (exc,))
    # ③ 工作簿集合状态（Count / 能否遍历）
    try:
        wbs = app.Workbooks
        n = int(wbs.Count)
        out.append("当前实例已打开工作簿数：%d" % n)
        broken = []
        for i in range(n):
            try:
                _ = str(wbs.Item(i + 1).FullName)
            except Exception as exc:  # noqa: BLE001
                broken.append("#%d 读 FullName 失败(%r)" % (i + 1, exc))
        if broken:
            out.append("工作簿集合**已损坏**：" + "；".join(broken))
        else:
            out.append("工作簿集合可正常遍历")
    except Exception as exc:  # noqa: BLE001
        out.append("工作簿集合**不可用**（%r）" % (exc,))
    # ④ 目标文件是否存在/可读（区分「文件没了」）
    try:
        out.append("目标文件存在：%s（大小 %d 字节）"
                   % (os.path.exists(path),
                      os.path.getsize(path) if os.path.exists(path) else -1))
    except Exception as exc:  # noqa: BLE001
        out.append("目标文件状态：取不到（%r）" % (exc,))
    return out


def _diagnose_open_failure(app: Any, path: str, err: Exception) -> str | None:
    """开簿失败归因：识别「残留 WPS 实例劫持」并给可执行指引，否则 None。

    【O4 修复 · 2026-10-14】见 run_core 中 S1 处的调用点注释。
    判据（三者同时成立才判定为僵尸劫持，宁可不判也不误报）：
      ① 文件**未被**独占锁住（`_file_is_locked` 为假 ⇒ 不是文件占用问题）；
      ② 本实例的 ``Workbooks`` 集合不可用（遍历/取FullName 抛异常，
         这是被中断实例的典型症状：集合已损坏）；
      ③ 该 WPS 进程**没有可见主窗口**（``Hwnd`` 为 0，即无头僵尸）。
    三者都满足时给「关闭残留 WPS 后重试」的指引；否则返回 None 让上层
    沿用通用报错（避免把真实原因——文件占用/权限/损坏——误导成僵尸问题）。

    【2026-10-23 新增】``-2147352567``（DISP_E_EXCEPTION）类故障**自动取证**：
      该错误码自 v2026.10.23.2330 起登记为「单趟首期偶发无法打开汇总表」，
      至今**未复现** ⇒ 没有现场证据就无法定位。
      ⇒ 命中该码时**无条件**返回一段带**现场信息**的诊断
      （实例窗口句柄 / 已打开工作簿数 / 集合是否损坏 / 文件锁 / 文件大小），
      用户把报错贴回来时证据已在其中 ⇒ 下次复现即可定位，不必再复现一次。
    """
    # 【2026-10-23】DISP_E_EXCEPTION（-2147352567）/ RPC_E_CALL_REJECTED（-2147418111）
    #   这两个码都表示「COM 调用被中断」，但**原因不明** ⇒ 先留证再给通用指引。
    _text = str(err)
    if "-2147352567" in _text or "-2147418111" in _text:
        _ev = _collect_open_failure_evidence(app, path)
        return (
            "打不开汇总表：WPS 自动化调用被中断（%s）。\n"
            "这是一次**偶发**故障（自 2026-10-23 起多次登记，至今未能复现定位）。\n"
            "下面的**现场信息**请连同报错一起反馈（拿到它才能定位，不必再复现）：\n"
            "  - %s\n"
            "  - 目标文件：%s\n"
            "处理办法：关掉所有 WPS 窗口后在任务管理器结束残留的 wps.exe / et.exe，"
            "再重新运行；若仍失败，请把上面的现场信息一并反馈。"
            % ("-2147352567" if "-2147352567" in _text else "-2147418111",
               "\n  - ".join(_ev), path))
    # 判据①②：文件未被独占锁住 + Workbooks 集合可正常遍历。
    # 任一环节抛异常都不硬判，一律按「无法确认正常」处理、继续走判据③
    # （宁可不判也不误报，见本函数 docstring）。
    healthy = False
    with contextlib.suppress(Exception):
        if _file_is_locked(path):
            return None                                   # 真是文件占用
        wbs = app.Workbooks
        n = wbs.Count
        for i in range(int(n)):
            _ = str(wbs.Item(i + 1).FullName)             # 僵尸实例在此抛异常
        healthy = True
    if healthy:
        return None                                       # 集合正常，不是劫持
    # 取 Hwnd 失败（如连属性访问都抛）⇒ **无法确认无窗口**，按「宁可不判不误报」放行。
    # 判据 ③ 必须是「确证无窗口」，不能是「取不到窗口句柄」。
    try:
        hwnd = int(getattr(app, "Hwnd", 0) or 0)
    except Exception:
        return None
    if hwnd:
        return None                                       # 有可见窗口 ⇒ 正常实例
    return (
        "打不开汇总表，原因不是文件本身：当前连到的是一个**残留的 WPS 进程**"
        "（无窗口的自动化实例，多为上一次运行异常中断留下的），"
        "它的工作簿集合已损坏，故拒绝服务。\n"
        f"目标文件：{path}\n"
        "处理办法：关掉所有 WPS 窗口后，在任务管理器「进程」里结束 "
        "残留的 wps.exe / et.exe（无窗口的那些），再重新运行。"
        "若你确认没有残留进程，再检查文件是否被 Excel 或其它程序占用。")


def _find_same_basename_workbook(app: Any, path: str) -> tuple[Any, str] | None:
    """在当前 WPS 实例里找**同名但不同路径**的工作簿；找到返回 ``(簿, 全名)``。

    为什么必须查（2026-10-23 · AGENTS.md 明文红线「同名文件不能同时打开」）
    --------------------------------------------------------------------
    :func:`_find_open_workbook` 按**规范化全路径**比对 ⇒ 只认"同一个文件"；
    而 WPS 认的是"**同名文档**" ⇒ 当实例里开着另一个目录下的同名簿
    （典型：上一轮运行/另一个项目留下的 `汇总表.xlsm`），再打开本次的文件就会
    触发 WPS 的同名冲突（实测形态：RPC 服务器不可用 / 打开后 0 个已保存的工作簿 /
    无法枚举工作表 —— **都与真实原因无关**，用户会去查文件权限，方向全错）。

    ⇒ 这里把"同名另一路径"**显式认出来**，让调用方给出**可执行**的指引，
    而不是让 WPS 弹一个模态框（看门狗会自动点「是」⇒ 可能丢掉用户未保存的修改）。

    :return: ``None`` = 实例里没有同名簿；否则 ``(工作簿对象, 全名)``。
    """
    try:
        base = os.path.basename(_norm_path(path))
    except Exception:  # noqa: BLE001
        return None
    if not base:
        return None
    target = _norm_path(path)
    with contextlib.suppress(Exception):
        for w in app.Workbooks:
            name = None
            with contextlib.suppress(Exception):
                name = str(w.FullName)
            if not name:
                continue
            try:
                same_base = os.path.basename(_norm_path(name)) == base
            except Exception:  # noqa: BLE001
                continue
            if same_base and _norm_path(name) != target:
                return (w, name)
    return None


def _find_open_workbook(app: Any, path: str) -> Any:
    """在当前 WPS 实例中查找已打开的目标工作簿（按规范化 FullName 比对）。

    【P0 · 2026-08-30】若文件已在本实例打开而代码仍调用 Workbooks.Open，WPS 会弹出
    「已打开，是否重新打开？」模态框；看门狗的 AFFIRMATIVE 关键词含「是」，会自动点击
    -> 丢弃用户尚未保存的修改。因此打开前必须先查重并复用，绝不可重复 Open。
    """
    target = _norm_path(path)
    found = None
    # 集合本身遍历不了（实例正在拆卸/已损坏）时 found 保持 None，由调用方的占用检查
    # 与 open_workbook 失败分支如实报错，不会静默当作「确定未打开」。
    with contextlib.suppress(Exception):
        for w in app.Workbooks:
            # 逐个工作簿比对：FullName 取不到只跳这一个（O4 已实证这在残留 WPS 实例
            # 上是常态）。目标簿若恰好取不到 FullName，本函数会误报「未打开」，
            # 但调用方紧接着的 _file_is_locked 会给出明确的「被占用」报错。
            name = None
            with contextlib.suppress(Exception):
                name = str(w.FullName)
            if name is not None and _norm_path(name) == target:
                found = w
                break
    return found


def _file_is_locked(path: str) -> bool:
    """目标文件是否被其它进程独占（WPS/Excel 打开后通常持有独占句柄）。

    提前探测可在 WPS 弹出「文件已锁定 / 只读」提示之前给出明确错误，避免弹窗被看门狗误点。

    【2026-09-02 P0-B】实现已下沉到 ``core.common.file_is_locked``，供
    openpyxl 写回路径（random_inject / config_io）共用——此前只有本模块有
    占用检查，两套写后端因此可能同时对同一文件生效。此处保留同名包装，
    以免牵动既有调用点。
    """
    return file_is_locked(path)


def _c2_sleep(hooks, seconds: float) -> None:
    """§300 C2（默认关）：开册段固定等待按已验证的 0.3 系数缩短。

    ⚠ **不改成零等待/纯条件轮询**：`app.Ready` 为真不代表版面已重排，
    直接取消等待的历史症状是「偶发数据未加载完 ⇒ 宏写错表」。保留一个真实的
    等待（0.3×），让真机 A/B 去判定生产大模板上够不够；开关关时逐字等价。
    """
    hooks.sleep(seconds * (0.3 if perf_switches.on("c2") else 1.0))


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
    # 【§96】重跑某一期：先恢复快照（并关掉 WPS 里已打开的汇总表）再打开——顺序不可颠倒。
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


def _clamp_gen_ints(values: dict[str, str]) -> dict[str, str]:
    """把生成类整数字段钳进合法区间（**运行路径**的唯一守门）。

    为什么必须在这里做：`config_validate.INT_BOUNDS` 只被"保存配置"路径使用，
    而 `run_core` 是把面板给的 `config_values` **直接写进配置表**的。
    实测缺陷（Tessa 2026-10-18）：`GEN_INTERVAL_DAYS=99999` 从未被拦，
    宏里只判 `iv >= 1` ⇒ 相邻两期被算到同一天（如 2300-05-23），
    只产出 1 份 PDF 却仍报 ok —— 属"跳过不可见"，违反本仓红线。

    这里做**钳制 + 响亮提示**（不是静默丢弃）：值仍可用，但用户看得到它被改过。
    """
    out = dict(values)
    for key in ("GEN_PERIODS", "GEN_INTERVAL_DAYS"):
        if key not in out:
            continue
        raw = str(out[key]).strip()
        try:
            iv = int(raw)
        except (TypeError, ValueError):
            # 【2026-10-18】非数字/空串**不能静默放行**：宏里 `parseInt` 会回落成 1，
            # 结果"设了却按 1 跑"且没有任何提示。这里显式改成合法默认值并喊出来。
            out[key] = "1"
            app_logger.info(f"! {key}={raw!r} 不是整数，已按 1 处理（否则宏会静默停用该设置）。")
            continue
        lo, hi = INT_BOUNDS.get(key, (None, None))
        if lo is None or hi is None:
            continue
        if not (lo <= iv <= hi):
            fixed = max(lo, min(hi, iv))
            out[key] = str(fixed)
            app_logger.info(f"! {key}={iv} 超出合法范围 {lo}~{hi}，已钳到 {fixed}"
                  "（否则会生成错误日期/期数）")
    return out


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
        # 【§317】一次遍历的分数供下面两处复用（S5 两探测 + S5d build_view）：
        # 同一工作簿此前在本函数内被全表枚举 6 遍；此处全程只读，快照可跨段复用。
        # 【§337】failed 一并收集：build_view 传给 detect_data_sheets 后，S5d 那一次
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


def _pre_save_finish(ctx) -> None:
    """【ADR-6 · R2】保存前的两道闸门：还原静默模式（S11）+ 外部改动中止（S12）。

    **纯搬运**：判据、文案、异常语义一律逐字保留。两件事都必须发生在保存**之前**：
      · S11 还原 SILENT_MODE —— 落盘必须保持用户原值，不能把运行期的 true 写进文件；
      · S12 外部改动校验 —— 命中即**抛错中止**（宁可吵闹，不可静默覆盖）。

    ⚠️ S12 的基线必须读 ``ctx.tpl_mtime0 / ctx.tpl_size0``，不能用会话起始的局部
    快照：中间保存（A1）会刷新基线，拿旧值去比对**本进程刚写过的文件**必然误判为
    「被外部修改」而中止保存 —— 那正是 A1 会亲手引入的新丢数据路径。

    守卫（行为断言）：
      tests/test_run_core_fake.py::test_s7_silent_mode_forced_then_restored
      tests/test_run_core_fake.py::test_s7_silent_mode_autocreated_row_is_cleared
      tests/test_run_core_fake.py::test_s12_external_change_aborts_before_save
    """
    cfg_sheet = ctx.cfg_sheet
    _silent_row = ctx._silent_row
    _silent_orig = ctx._silent_orig
    _silent_created = ctx._silent_created
    template_path = ctx.template_path

    # 【W0-3 · 2026-10-30】WPS 已无响应 ⇒ 保存前收尾**不得**再碰它：
    # S11 的 Cells().Value2 写入未走护栏，在 wedged 状态下会永久阻塞。
    # 这里直接上抛（文案含可行动指引），让本轮以「干净失败」结束。
    com_guard.raise_if_wedged("保存前收尾")

    # ---- S11 还原用户的静默模式设置（运行期覆盖结束；先于保存，落盘保持用户原值）----
    try:
        if _silent_row is not None:
            if _silent_created:
                # 运行期补建的键 → 整行清空，还原为「无此键」的等价态（不留 dangling 键）
                cfg_sheet.Cells(_silent_row, 1).Value2 = ""
                cfg_sheet.Cells(_silent_row, 2).Value2 = ""
            else:
                cfg_sheet.Cells(_silent_row, 2).Value2 = (_silent_orig if _silent_orig is not None else "")
    except Exception as e:
        # 【2026-09-06 遗留②】还原失败会把你文件里的 SILENT_MODE 停在运行期值，
        # 影响之后的手动操作体验，必须留痕而非静默。
        app_logger.info("! 静默模式设置还原失败（SILENT_MODE 可能停留在运行期值 true，"
              f"如需恢复请在配置表中手动改回）：{e}")

    # ---- S12 外部改动校验（S2 磁盘基线的唯一消费点）----
    # 【2026-09-02 P0-B】保存前校验：磁盘文件在本会话期间是否被外部改动。
    # 命中的典型场景：用户在工具运行期间于 WPS 中手动改了表，或另一实例保存过。
    # 此时若仍覆写，用户以为「没保存」的改动会被静默落盘（或反之被静默丢弃）。
    # 这里选择**中止并明确提示**，让用户决定，而不是替用户做选择。
    #
    # 【2026-10-06 A1】基线改读 ctx：中间保存会刷新基线（_refresh_disk_baseline），
    # 若仍用会话起始的局部值，拿它去比对**本进程刚写过的文件**必然误判为
    # 「被外部修改」而中止保存 —— 那正是 A1 会亲手引入的新丢数据路径。
    _tpl_mtime0 = ctx.tpl_mtime0
    _tpl_size0 = ctx.tpl_size0
    if _tpl_mtime0 is not None and _tpl_size0 is not None:
        try:
            _mtime = os.path.getmtime(template_path)
            _size = os.path.getsize(template_path)
            if abs(_mtime - _tpl_mtime0) > 0.001 or _size != _tpl_size0:
                # 宁可吵闹，不可静默覆盖——本项目的一贯取舍（参见 _recalc_daily
                # 的「宁可慢不可错数」）。已知的可能来源：
                #   ① 用户在工具运行期间于 WPS 中手动编辑并保存；
                #   ② 另一个 WPS/Excel 实例保存过该文件；
                #   ③ WPS 的「自动保存/备份」功能触发过一次落盘。
                # 三者都无法从外部区分，故一律中止并给出指引——误报会立刻被
                # 发现（因为中止且有提示），而静默覆盖永远不会。
                raise RuntimeError(
                    "汇总表在运行期间被外部修改（大小 %d → %d 字节），已中止自动保存，"
                    "以避免覆盖您或他人的改动。\n"
                    "可能原因：您在运行期间手动保存过该文件、另一 WPS/Excel 实例"
                    "保存过它，或 WPS 自动保存被触发。\n"
                    "注意：本次宏追加的数据仍在 WPS 内存中、尚未落盘。请检查当前"
                    "打开的汇总表：确认无误可手动保存保留；如需放弃，关闭该文件时"
                    "选择「不保存」，然后重新运行本工具。" % (_tpl_size0, _size))
        except RuntimeError:
            raise
        except OSError as e:
            # 2026-10-04 R1 留痕：防覆盖闸门被无声跳过必须可见（stat 失败即
            # 无法判定外部改动），否则用户失去「校验到底做没做」的知情权
            app_logger.info(f"! 保存前外部改动校验失败（已跳过该检查，直接继续保存）：{e!r}")


def _readback_target_names(template_path: str,
                           sheet_values: dict[str, bool] | None) -> list[str] | None:
    """回读对账要核对的表名 —— **以工作簿里真实存在的数据表为准**。

    【2026-10-11 表名单一事实源 · 实测缺陷】
    此前直接用 ``ctx.sheet_values`` 的键当名单（``[n for n, v in ... if v]``）。
    那是「面板/配置里的开关名」，是**快照**：用户在工作簿里改名或删表后，快照里的
    旧名在工作簿中已不存在。而 ``readback.verify_append_readback`` 会把传入名单
    与自动识别出的真实表集合**取交集**，旧名全部落选 → 核对 0 张表 →
    ``no_dates`` 为空 → ``ok=True``，对账**假绿** —— 恰恰掩盖了「某表静默漏写」
    这一最该被发现的场景（该对账本就是为它而加的，见 readback.py:193）。

    【为何按 fail-open 取启用态】
    宏侧 ``MF_IsSheetEnabled`` 是刻意 fail-open：开关表里没有该名 → 默认启用
    （core/sheet_sync.py:84-90）。所以「宏实际会写入哪些表」=
    ``{真实数据表 n : sheet_values.get(n, True) 为真}``。照此取名单，三种情形都准：
      · 新增表（开关区块还没它）→ get 默认 True → 纳入核对（此前被整批漏掉）；
      · 改名表（旧名在开关里、新名不在）→ 新名默认 True → 纳入核对；
      · 用户显式关掉的表 → 在开关里为 False → 不核对（不会误报"漏写"）。

    返回 ``None`` 表示「本次没有开关信息」，沿用原语义交给对账侧自动识别全部数据表。
    只读、软着陆：任何失败都退回 ``None``，绝不冒泡影响收尾。
    """
    try:
        import openpyxl  # lazy：openpyxl 加载较重，仅收尾对账路径需要（ADR-3 延迟导入）

        wb = openpyxl.load_workbook(template_path, read_only=True, keep_vba=True)
    except Exception:
        return None
    try:
        real = detect_data_sheets(wb)
    except Exception:
        return None
    finally:
        # 只读工作簿句柄释放：real 已拿到（或已按 None 软着陆返回），失败最多留个
        # 句柄到进程退出，故抑制即可。
        with contextlib.suppress(Exception):
            wb.close()
    if not sheet_values:
        # 「只跑宏、不改开关」是合法场景（GUI 未动开关时也走这条），沿用原语义。
        return None
    # 【P3 修复 2026-10-11】末尾补 `or None` 归一。去掉它（本轮改动前是
    # `[n for n, v in sheet_values.items() if v] or None`）后，**用户把检测到的
    # 全部表都显式关掉**这一边界会返回 `[]` 而不是 `None`：`readback.verify_append_readback`
    # 里 `sheet_names=[]` → names=[] → sheets=[] → no_dates=[] → `ok` 只判
    # `not behind and not no_dates` ⇒ 在「宏未产出日期」时（expected=None，
    # expected_match 也为 None）**一张表都没核对却报全绿**。旧写法此时退化为 None
    # → 自动识别全部数据表 → 能报出 behind。
    # ⚠ 注意：非"全关"场景下补 or None 无影响（列表非空），故这是纯边界加固。
    return [n for n in real if sheet_values.get(n, True)] or None


def _finalize_session(ctx, fatal_err) -> RunResult:
    """【ADR-6 · R2 第二阶段】S13–S16：写前备份 → 保存 → 只关已保存的 → 结果装配与摘要。

    原为 ``run_core`` 主体内的最后一大段，此处**纯搬运**：判据、文案、异常语义、
    try/except 边界一律逐字保留，不做任何顺手清理。唯一的改动是跨函数边界的量
    改从 ctx 取（``wb``/``dwb``/``template_path``/``daily_path``/``sheet_values``/
    ``main_hwnd``/``pids``），以及把返回的 ``result`` 交回主体做 fatal 上报。

    **为什么不把 fatal  raise 也搬进来**：主体 finally 的看门狗/弹窗留痕必须写进
    **同一个** result 对象，而 ``result = _finalize_session(...)`` 这一赋值点留在
    主体才能保证抛异常时它已就位（若函数内部先 raise，主体的 result 还是 None，
    finally 会整段跳过留痕）。另：S16 之前抛出的异常仍不带 run_result 载荷，
    这是 D3 已登记的缺口，本函数不改变它。

    守卫（均为**行为**断言，不看源码字面，故纯搬运不会假红）：
      tests/test_run_core_fake.py::test_s13_s14_s15_backup_save_close_causality
      tests/test_run_core_fake.py::test_s16_saved_ok_false_when_save_fails
      tests/test_run_core_fake.py::test_s16_result_fields_and_summary
      tests/test_run_core_fake.py::test_case9_daily_not_closed_when_its_save_fails
    """
    _perf.mark("finish.begin")
    template_path = ctx.template_path
    daily_path = ctx.daily_path
    main_hwnd = ctx.main_hwnd
    pids = ctx.pids
    wb = ctx.wb
    dwb = ctx.dwb

    wb_saved = False
    dwb_saved = False
    try:
        bk = _backup_template_before_write(template_path)
        if bk:
            app_logger.info(f"写前自动备份：{bk}")
        else:
            # 【2026-12-11 · F1-5′】备份失败必须进摘要（只 print 时用户看不到）。
            _msg = "写前自动备份失败（不影响保存）"
            app_logger.info("! %s" % _msg)            # 保留 stdout（Web 实时日志要能看到）
            _disk_log("! %s\n" % _msg)
            if ctx.result is not None:
                ctx.result.backup_warnings.append(_msg)
        _safe_com_op(wb.Save, main_hwnd=main_hwnd, pid_set=pids)
        wb_saved = True
        app_logger.info("汇总表已保存。")
        # 【2026-10-06 A1】收尾保存成功 = 全部已完成轮次都已在盘上，
        # 落盘进度与内存进度对齐（否则摘要会误报"还有 N 轮未落盘"）。
        if ctx.result.mode == "rounds":
            ctx.result.rounds_saved = ctx.result.rounds_done
    except Exception as e:
        app_logger.info(f"! 汇总表保存失败：{e}（已保留该文件在 WPS 中，请手动保存）")
    if dwb is not None:
        try:
            # 【2026-09-02 全检 P1-5 衍生】日报表此前是**唯一没有回滚点**的写盘路径：
            # 汇总表在 Save 前有自动备份，日报表却是「刷新外部链接 → 直接 Save」，
            # 一旦刷新把跨簿公式写坏，用户无从回退。补上同款写前备份
            # （落在日报表自身所在目录的 backups/ 下，与汇总表备份互不干扰）。
            _dbk = _backup_template_before_write(daily_path) if daily_path else None
            if _dbk:
                app_logger.info(f"写前自动备份（日报表）：{_dbk}")
            _safe_com_op(dwb.Save, main_hwnd=main_hwnd, pid_set=pids)
            dwb_saved = True
            app_logger.info("日报表已刷新外部链接并保存。")
        except Exception as e:
            app_logger.info(f"! 日报表保存失败：{e}（已保留该文件在 WPS 中，请手动保存）")

    # 仅关闭已成功保存的工作簿（SaveChanges=False，不再二次写盘）
    if wb_saved:
        try:
            _safe_com_op(wb.Close, SaveChanges=False, main_hwnd=main_hwnd, pid_set=pids)
        except Exception as e:
            app_logger.info(f"! 汇总表关闭失败（WPS 可能仍需手动关闭）：{e}")
    if dwb is not None and dwb_saved:
        try:
            _safe_com_op(dwb.Close, SaveChanges=False, main_hwnd=main_hwnd, pid_set=pids)
        except Exception as e:
            app_logger.info(f"! 日报表关闭失败（WPS 可能仍需手动关闭）：{e}")

    # 【2026-09-06 审查 P0-2】保存成功后回读对账：逐张启用监测表核对末列日期
    # 表头。宏「调用成功」不代表宏逻辑写对了表（宏内逐表 catch{continue} 可能
    # 静默漏写单表），此前这里没有任何回读校验——对账是校验闭环的最后一块。
    # 只读、软着陆：任何失败只降级为一行告警，绝不影响收尾。
    result = ctx.result
    result.fatal_err = fatal_err
    result.saved_ok = bool(wb_saved)
    if wb_saved:
        # 【2026-10-11】名单取**工作簿真实表名**（按宏 fail-open 语义取启用态），
        # 不再直接拿 sheet_values 的键（那是快照，改名/删表后会整批落选 → 对账假绿）。
        _rb_names = _readback_target_names(template_path, ctx.sheet_values)
        _rb_expected = result.appended_dates[-1] if result.appended_dates else None
        try:
            result.readback = verify_append_readback(
                template_path, sheet_names=_rb_names, expected_last_date=_rb_expected,
                pre_last_dates=getattr(ctx, "_pre_last_dates", None))
        except Exception as e:  # 双保险（verify 内部已软着陆，防未来重构引入抛点）
            result.readback = ReadbackReport(error="对账过程异常（%s: %s）" % (type(e).__name__, e))
        # 【R2-1 · 2026-10-19】值级回读（**2026-10-20 升半开档**：V1/V2 进 outcome=warn）。
        # 与上面的日期级对账**互补**：日期级只核对"表头最末日期"这一个结构事实，
        # 值级核对"新一期列里的值"（漏写 / Excel 错误值 / 平推拷贝）。
        # ⚠ **必须与日期级同在 `if wb_saved:` 内**（实测教训）：
        #   ① `_rb_names` 在此块内定义 ⇒ 块外用会 UnboundLocalError（保存失败路径必炸）；
        #   ② 保存失败时磁盘上是**旧内容** ⇒ 去读它只会得到"没有新列/与上期逐格相同"
        #      这类**误导性**结论（比不读更糟）。
        try:
            result.value_readback = verify_values_readback(
                template_path, sheet_names=_rb_names)
        except Exception as e:  # noqa: BLE001  双保险：值级校验失败**不得**影响主流程收尾
            result.value_readback = ValueReadbackReport(
                error="值级回读异常（%s: %s）" % (type(e).__name__, e))
        # 【E1 · 2026-10-20】限差判定：逐表逐行核对"落盘值还能不能由模板公式产生"，
        # 并给出"抽样被模板夹取的概率"。⚠ 与值级回读同在 `if wb_saved:` 内：
        #   保存失败时磁盘上是旧内容 ⇒ 判出来的结论会误导（比不判更糟）。
        try:
            result.limit_judge = judge_template_limits(
                template_path, sheet_names=_rb_names)
        except Exception as e:  # noqa: BLE001  双保险：限差判定失败**不得**影响主流程收尾
            result.limit_judge = LimitJudgeReport(
                error="限差判定异常（%s: %s）" % (type(e).__name__, e))
    # 摘要无论保存成败都打印：失败时用户也要能一眼看到「已到哪一步」（P0-1）
    app_logger.info("―" * 52)
    for _ln in result.summary_lines():
        app_logger.info(_ln)
    _perf.mark("finish.end")
    return result


def _wind_down(app, result, stop_all, watch_all) -> None:
    """【ADR-6 · R2 第二阶段】会话收尾：停看门狗 → 两道留痕 → 退出铁律。

    原为 ``run_core`` 的 ``finally`` 块整体（约 75 行），此处**纯搬运**：四段的
    判据、文案、try/except 边界一律逐字保留。由主体 finally 调用，正常结束与异常
    退出两条路径都覆盖（与原语义一致）。
    【W0-3 · 2026-10-30】唯一的行为增量在**退出铁律**一段（见文末注释）：
    wedged 时跳过 Count/Quit，否则二者走 cleanup 超时预算 —— 收尾不得成为新的
    挂死点；其余判据、文案不变。

    为什么整块都在函数内各自 try/except：本函数从 ``finally`` 调用，任何逃逸的异常
    都会**顶替**正在传播的原异常（KeyboardInterrupt 也会被换掉），因此收尾必须
    "只告警、不抛"。原代码正是这个结构，搬运时不收紧也不放宽。

    **不搬进 ctx 的两个量**：``stop_all`` / ``watch_all`` 是 S0 创建的线程句柄，
    只被本函数与主体 finally 用到，入 ctx 会给每个阶段都添一对无人读的字段；
    显式传参让"谁创建、谁收尾"一眼可见（S0 创建 → finally 收尾）。

    守卫（均为**行为**断言）：
      tests/test_run_core_fake.py::test_quit_only_when_no_workbook_remains
      （残留工作簿时不退出 / 无残留才 Quit，两种注入各自判红）
      tests/test_run_core_resilience.py::test_a3_runresult_flags_watchdog_exit
      （RunResult.watchdog_exit 字段与摘要口径）
    """
    # 停止全程看门狗（无论正常结束还是异常退出）
    try:
        stop_all.set()
        watch_all.join(timeout=3)
    except Exception as exc:
        # 【P3 修复 2026-10-11】原为裸 pass（本仓铁律“失败必须留痕”在 store/engine 各处都已逐条加 print，
        # 而这里恰好是“假成功检测器”的前援）。更重要的是：join 失败时下面两段留痕读取
        # 依赖“看门狗已 join”这一前提，采读会有线程竞争 —— 故降级为安全边界（不读就不会错）。
        app_logger.info(f"! 停止看门狗失败（{exc!r}）——后续留痕读取已降级为不读取（避免线程竞争）")
        _watchdog_stopped = False
    else:
        _watchdog_stopped = True

    # 【2026-10-06 A3】看门狗超时退出留痕（看门狗已 join，此时读取无线程竞争）。
    # 为什么必须在收尾处读：超时发生在运行途中，那时无人能报告；等到用户发现
    # "任务卡住不动"时，日志里若没有这条就只能靠猜。此处把它写进结构化结果，
    # 由 GUI/引擎透出到摘要与界面事件 —— 此前该情况是**完全无声**的。
    try:
        _wd_exit = take_watchdog_exit() if _watchdog_stopped else None
        if not _watchdog_stopped:
            app_logger.info("! 看门狗未能确认停止，跳过其超时留痕读取（避免与守护线程竞争）")
        if _wd_exit:
            _msg = ("看门狗已于运行第 %.0f 秒超时退出（时限 %.0f 秒）。"
                    "此后 WPS 弹窗无人消纳，若宏当时正等待某个对话框就会永久挂起。"
                    % (_wd_exit.get("elapsedSeconds") or 0.0,
                       _wd_exit.get("deadlineSeconds") or 0.0))
            if result is not None:
                result.watchdog_exit = _msg
            app_logger.info("!" * 64)
            app_logger.info("! 警告：" + _msg)
            app_logger.info("! " + str(_wd_exit.get("hint") or ""))
            app_logger.info("!" * 64)
    except Exception as exc:
        # 【P3 修复】原为裸 pass。这段正是为了杀死「日志里其实失败了、界面却报完成」
        # 的 K8 假成功而存在的——它一失效，假成功就会原形状恢复，且更难归因。故降级为保留完成并打印。
        app_logger.info(f"! 看门狗超时留痕读取失败（{exc!r}）——假成功检测器降级，请人工核对日期列与 PDF 结果")

    # 【2026-09-02 · K8】弹窗消纳留痕检查（看门狗已 join，此时读取无线程竞争）。
    # 背景：看门狗必须消纳「错误/失败」弹窗，否则 WPS 模态框不关闭、app.Run 永久阻塞。
    # 但消纳会抹掉宏报错的痕迹，形成「日志里其实失败了、界面却报完成」的假成功。
    # 折中：照常消纳（保不挂死）+ 此处读取留痕并显式告警（保可观测）。
    try:
        _alerts = take_alert_log()
        _errs = error_alerts(_alerts)
        if _errs:
            # 【2026-09-06 双向验证补强】错误类弹窗计数并入结构化结果：
            # 此前本告警只进日志，GUI 摘要弹窗仍按 outcome=ok 弹「运行完成」，
            # 等于把"不要仅凭完成判断成功"的责任继续留给用户（K8 的初衷失效）。
            if result is not None:
                result.alert_errors = len(_errs)
            _titles = "；".join(sorted({str(a.get("title")) for a in _errs}))
            app_logger.info("")
            app_logger.info("!" * 64)
            app_logger.info("! 警告：运行期间 WPS 弹出并被自动确认了 %d 次【异常/失败】类对话框：" % len(_errs))
            app_logger.info(f"!   {_titles}")
            app_logger.info("! 这说明宏可能并未完整成功执行。为避免流程挂起，工具照常确认了这些弹窗，")
            app_logger.info("! 但请务必核对上面的日期列与 PDF 结果，不要仅凭「完成」二字判断成功。")
            app_logger.info("!" * 64)
            app_logger.info("")
    except Exception as exc:
        # 留痕读取属增强可观测性，任何异常都不得影响主流程收尾
        # 【P3 修复 2026-10-11】保留“不影响收尾”的判据，但不再静默：
        # 这正是 K8 假成功检测器本身的取数位置。
        app_logger.info(f"! 弹窗消纳留痕读取失败（{exc!r}）——假成功检测器降级，请人工核对日期列与 PDF 结果")
    # 【数据安全约定 · 审查第3轮】win32com Dispatch 会复用用户已运行的 WPS 实例，
    # 无条件 app.Quit() 会连带关闭用户自己打开的其它文档（未保存即丢失）。
    # 改为：仅当实例中已无残留工作簿时才退出应用。
    #
    # 【W0-3 · 2026-10-30】收尾自身也必须防挂（R-1）：
    #   · 本轮已因 COM 超时 wedged ⇒ **完全跳过** Count/Quit —— 一个无响应的 WPS
    #     会让这两步各自再挂一遍，收尾就成了新的挂死点；也不谎称"已退出"。
    #   · 未 wedged ⇒ Count/Quit 走 cleanup 预算（默认 90s），超时按原语义降级为
    #     "保留应用不退出"（宁可留下孤立进程，也不误杀用户文档）。
    should_quit = True
    remaining = 0
    _wedged = com_guard.is_wedged()
    if _wedged is not None:
        should_quit = False
        app_logger.info("! WPS 已在「%s」上无响应，跳过收尾的实例探查与退出"
              "（避免收尾再挂一遍；不会误关您的文档，请手动保存/关闭 WPS）。"
              % (_wedged.operation,))
    else:
        try:
            remaining = int(com_guard.guard_com_get(
                app, ("Workbooks", "Count"),
                timeout=com_guard.cleanup_timeout(),
                operation="读取 Workbooks.Count"))
        except Exception:
            # 【数据安全 · 优化轮】无法判定实例中是否还有工作簿时，默认"保留应用不退出"。
            # 旧实现默认 remaining=0 → should_quit=True → 误退用户自行打开的文档（未保存即丢失）。
            # 改为默认 remaining>0：宁可留下孤立 WPS 进程，也不误杀用户文档。
            remaining = 1
    if remaining > 0:
        should_quit = False
        app_logger.info("! WPS 实例中仍有 %d 个未关闭的工作簿（含您自行打开的文档），"
              "已保留应用不退出，请手动处理。" % remaining)
    if should_quit:
        try:
            com_guard.guard_com_call(app, ("Quit",),
                                     timeout=com_guard.cleanup_timeout(),
                                     operation="退出 WPS")
        except com_guard.ComCallTimeout as e:
            app_logger.info("! WPS 未能确认退出：%s" % e)
        except Exception as e:
            app_logger.info(f"! WPS 退出失败（可手动关闭）：{e}")


def _start_watchdog(pids, main_hwnd, rounds, pdf_mode, recalc_mode):
    """【ADR-6 · R2 第二阶段】启动全程看门狗，返回 (stop_event, thread)。

    原为 ``run_core`` S0 装配里的一段（约 20 行），**纯搬运**：deadline 计算、
    时限打印、线程创建参数一律逐字保留。与 ``_wind_down`` 成对：
    本函数创建句柄、``_wind_down`` 负责 stop+join，"谁创建谁收尾"一眼可见。

    为什么不入 ctx：句柄只被这两个函数用到，入 ctx 等于给每个阶段都添一对
    无人读的字段；显式传参还能让 run_core 的 S0 少一段与 orchestration 无关的
    线程细节。

    判定用到的 per_round_seconds 由本函数内部现算（不外部传入）——它与 deadline
    是同一次估算的两个消费点，拆开传必然漂移。
    """
    # 【P1-2 根因修复】看门狗提前到打开工作簿之前，并贯穿整个会话（覆盖
    # Open / Activate / Calculate / 宏调用 / 保存 / 关闭 全部阶段）。
    # 原实现只在宏调用前才启动看门狗，导致 Open/Activate/Calculate 阶段弹出模态框时
    # 无人处理 —— Workbooks.Open / app.Run 会永久阻塞（实测挂起 5 分钟以上无返回）。
    # 全程仅此一条看门狗线程：既避免弹窗漏处理，也避免多狗并发误点。
    #
    # 【2026-10-06 A3】deadline 按轮数动态计算（此前固定 4h，与 K=365 正面冲突：
    # dialog 导出实测 19.8s/份 + 大表 CalculateFull 极易超 4h；超限后看门狗**静默
    # break**，此后任何弹窗都会让 app.Run 永久阻塞 —— 正是 2026-08-30 修掉的故障
    # 模式被重新打开）。estimate_round_seconds 用本函数已记录的实测耗时，
    # DEADLINE_FLOOR_SECONDS 保证"不比改之前更差"，CAP 防"永不超时"。
    _wd_deadline = compute_watchdog_deadline(
        rounds, per_round_seconds=estimate_round_seconds(pdf_mode, recalc_mode))
    app_logger.info("看门狗时限：%.0f 秒（约 %.1f 小时，%d 轮 × 单轮预估 %.0f 秒）"
          % (_wd_deadline, _wd_deadline / 3600.0, rounds,
             estimate_round_seconds(pdf_mode, recalc_mode)))
    _stop_all = threading.Event()
    _watch_all = threading.Thread(target=_watcher,
                                  args=(pids, main_hwnd, _stop_all, _wd_deadline), daemon=True)
    _watch_all.start()
    return _stop_all, _watch_all
