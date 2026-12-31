# -*- coding: utf-8 -*-
"""会话收尾：保存前闸门/回读/收尾保存/风控与看门狗（从 ``core/run_session.py`` 抽出的收尾层）。"""
from __future__ import annotations

import contextlib
import os
import threading

# 【E1 · 2026-10-20】限差判官：判"落盘值还能不能由模板公式产生" +
# "抽样被模板夹取的概率"。⚠ **不判**"这一轮是否触发了修正"—— 回读侧
# 可证不可判定（修正是多对一映射，见 core/limit_judge.py 文件头 §三）。
from monitor_tool.core.limit_judge import LimitJudgeReport, judge_template_limits

# 2026-09-02（ADR-3）：macro_patch / sheet_sync 的符号原置于文件尾破环。二者均不再
# 反向 import run_core（环已解耦），Archi 已实测无真实环 → 按决策③前移至顶部。
from monitor_tool.core.readback import (
    ReadbackReport,
    ValueReadbackReport,
    verify_append_readback,
    verify_values_readback,
)
from monitor_tool.core.run_result import RunResult

# 【2026-10-23】模板契约（结构前置断言）：吸收外部经验「Templates are a contract」
#   ⇒ 跑之前把「这张模板还具备跑出完整产物的结构吗」断言一次。
# 2026-10-19 P7-1②：模板体检（幻影 UsedRange 预检）。纯函数判据 + 两级筛，
# 只在宏之前读一次 UsedRange 列数；判定阈值与 tools/_verify_template_health.py 同源。
from monitor_tool.utils import perf_probe as _perf
from monitor_tool.utils.applog import app_logger
from monitor_tool.utils.log import _disk_log
from monitor_tool.wps import com_guard
from monitor_tool.wps.wps_com import _safe_com_op
from monitor_tool.wps.wps_window import (
    _watcher,
    # 2026-10-06（A3）：看门狗时限按轮数动态计算 + 超时退出留痕。
    compute_watchdog_deadline,
    estimate_round_seconds,
)


def _rs():
    """惰性取 run_session 模块（ADR-3-lazy：测试按模块属性 patch，需动态解析）。"""
    from monitor_tool.core import run_session  # ADR-3-lazy: 测试 patch 面在 run_session 命名空间
    return run_session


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
        real = _rs().detect_data_sheets(wb)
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
    **同一个** result 对象，而 ``result = _rs()._finalize_session(...)`` 这一赋值点留在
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
        bk = _rs()._backup_template_before_write(template_path)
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
            _dbk = _rs()._backup_template_before_write(daily_path) if daily_path else None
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
        _rb_names = _rs()._readback_target_names(template_path, ctx.sheet_values)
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
        _wd_exit = _rs().take_watchdog_exit() if _watchdog_stopped else None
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
        _alerts = _rs().take_alert_log()
        _errs = _rs().error_alerts(_alerts)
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
    时限打印、线程创建参数一律逐字保留。与 ``_rs()._wind_down`` 成对：
    本函数创建句柄、``_rs()._wind_down`` 负责 stop+join，"谁创建谁收尾"一眼可见。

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
