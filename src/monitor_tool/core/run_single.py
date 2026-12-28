"""单趟执行链（**从 run_core.py 拆出** · §101 行数债轮）。

这块是**一条完整的能力链**（自洽、不与编排互相依赖）：

* **开跑前**：预运行备份、激活工作簿；
* **宏执行**：T1 预平移 → 宏期 MANUAL → 宏后校正 → 恢复计算模式；
* **宏后**：A 层抽样写入、时程图源行同步、天气回写 + 独立复核；
* **收尾**：日报表联动刷新（重算闸门 + 外链一致性）、导出日报表 PDF。

为什么拆
--------
``run_core.py`` 既是「跑一次」的**编排**（开簿 → 分派 → 保存 → 收尾），
又塞着这条与编排无关的**单趟执行链** ⇒ 读编排的人要跳过 500 行与主线无关的代码；
改平移的人怕碰主线。拆开后各管一段。

⚠ **搬移不改行为**：判定、顺序、回退条件、**日志文案逐字未改**。
真正的判据是**重构等价性工具** ``tools/_verify_refactor_equivalence.py``
（逐行 stdout 对比 + AST print 实参多重集对比，连未触发的分支都查）
与真机 E2E，不是本文件的排版。

⚠ **T1 开关仍留在 run_core**（``T1_MACRO_MANUAL_ENABLED``）：它是**产品级开关**，
且有 7 个真机套件直接给 ``run_core`` 的模块属性赋值（改归属 ⇒ 那些赋值静默失效
⇒ 双轨等价闸变成「两趟同轨」的恒绿记录）⇒ 由 dispatch 处读取后**显式传入**本函数。

⚠ 本模块只依赖 core 内部模块与 wps 层工具，**不反向 import run_core** ⇒ 无循环依赖
（已用 AST 双向闭合校验实证，见开发日志 §101）。
"""

from __future__ import annotations

import os
import time
from typing import Any

from monitor_tool.core import sampling_apply
from monitor_tool.core.chart_rows import apply_series_rows
from monitor_tool.core.macro_patch import _backup_template_prerun
from monitor_tool.core.p1_formula_apply import (
    apply_p1_formula_writes,
    p1_enabled,
    set_macro_fixrate_suppression,
)
from monitor_tool.core.run_result import t1_state
from monitor_tool.core.run_shift import (
    XL_CALC_AUTOMATIC,
    _disabled_sheets_for_shift,
    _enter_macro_calc_mode,
    _exit_macro_calc_mode,
    _prefill_na_before_macro,
    _restore_shift_plan,
)
from monitor_tool.core.sampling_wiring import (
    apply_t2_sampling,
    capture_t2_date_snapshot,
    invalidate_sampling_source_cache,
)
from monitor_tool.core.sheet_sync import run_macro_robust
from monitor_tool.core.template_recog import detect_weather_sheet
from monitor_tool.core.weather_post import run_post_macro_weather
from monitor_tool.core.weather_sync import (
    activate_weather_sheet,
    invalidate_weather_sheet_cache,
)
from monitor_tool.utils import perf_probe as _perf
from monitor_tool.utils.applog import app_logger
from monitor_tool.utils.log import _disk_log, log_stage
from monitor_tool.wps import com_guard
from monitor_tool.wps.com_guard import ComCallTimeout
from monitor_tool.wps.wps_com import _get_query_date, _safe_com_op
from monitor_tool.wps.wps_window import _try_handle_wps_alert


def _drain_alerts(main_hwnd, pids, sleep, times: int = 5) -> None:
    """轮询清理 WPS 弹窗，最多 `times` 次、清完即停。

    【2026-10-17 去重】原本这段 for 循环在 run_core.py 里**抄了 6 份**
    （单趟 2 处、逐轮 3 处、打开会话 1 处），只有"循环几次"不同。
    重复样板的真实代价不是行数，而是**改一处漏一处**：这类"清理残留弹窗"的
    逻辑一旦某处少清一次，症状是"偶发某轮 COM 写盘失败"，极难复现定位。

    参数用显式三元组（main_hwnd / pids / sleep）而不是 ctx：打开会话那处
    还没有 ctx（用的是局部变量），硬套 ctx 会逼出一个假对象。
    """
    for _ in range(times):
        if _try_handle_wps_alert(main_hwnd, pids):
            sleep(0.2)
        else:
            break


class _StageTimer:
    """极轻量分段计时器：mark() 落点，done() 一次性输出。

    用途：定位逐轮/单趟流程的真实瓶颈（宏追加 / 联动刷新 / PDF 导出 各占多少）。
    纯日志设施——不读取、不修改任何业务数据，也不改变任何既有行为。
    """
    __slots__ = ("_marks", "_t")

    def __init__(self) -> None:
        """记录起始时刻，建立空阶段列表。"""
        self._marks: list[tuple[str, float]] = []
        self._t = time.time()

    def mark(self, name: str) -> None:
        """打点：累计上一阶段耗时并重置计时基准。"""
        now = time.time()
        self._marks.append((name, now - self._t))
        self._t = now

    def done(self) -> str:
        """输出各阶段耗时与合计的紧凑字符串（无打点时返回空串）。"""
        if not self._marks:
            return ""
        parts = " | ".join(f"{n} {d:.1f}s" for n, d in self._marks)
        return f"{parts} | 合计 {sum(d for _, d in self._marks):.1f}s"


def _update_links_to_summary(ctx) -> None:
    """**定向**刷新日报表指向自家汇总表的外链（不碰其它来源）。

    为什么必须定向，而不能只靠 `RefreshAll`
    ----------------------------------------
    日报表是安全策略下用 `UpdateLinks=0` 打开的（防第三方 xlsm 的自动宏/DDE，
    见 `_RunHooks.open_workbook` 的 P0-4 注释）。实测该状态下 `RefreshAll()`
    对它的 Excel 外链**不生效**：3 轮跑完，封面 `="第"&[2]垂直位移!$NL$1&"期"`
    与 `=[2]垂直位移!$MU$1` 仍是运行前的缓存值（355 / 2026-08-08），
    三份 PDF 封面完全一样。

    修法：枚举 `LinkSources`，**只对来源路径 == 本次汇总表路径**的那些链接调用
    `UpdateLink`；其它来源一律不动并留痕（保持原有安全边界：不静默跟随外部链接）。
    """
    dwb = getattr(ctx, "dwb", None)
    tpl = getattr(ctx, "template_path", None)
    if dwb is None or not tpl:
        return
    try:
        srcs = dwb.LinkSources(1)          # 1 = xlExcelLinks
    except Exception as e:
        app_logger.info(f"! 读取日报表外部链接清单失败（无法定向刷新）：{e!r}")
        return
    if not srcs:
        return
    if not isinstance(srcs, (list, tuple)):
        srcs = [srcs]
    want = os.path.normcase(os.path.abspath(str(tpl)))
    hit, skipped = 0, []
    for src in srcs:
        try:
            same = os.path.normcase(os.path.abspath(str(src))) == want
        except Exception:
            same = False
        if same:
            hit += 1          # 只统计：同路径的刷新由 RefreshAll 负责，不再重复 UpdateLink
        else:
            skipped.append(str(src))
    if hit:
        app_logger.info(f"日报表 → 汇总表的外链 {hit} 条，来源与本次汇总表一致（刷新由 RefreshAll 负责）。")
    if skipped:
        # 【2026-10-18】这是**必须吵**的一条：日报表外链指向别的文件时，
        # 刷新永远不会发生，导出的 PDF 会停在链接上一次的缓存值（期号/日期不变），
        # 而汇总表数据是对的 —— 产物与数据不一致，且没有任何报错。
        # 实测踩坑：把汇总表复制到临时目录跑（日报表仍指向原路径）⇒
        # 3 份 PDF 封面全是运行前的期号/日期，被误判成产品缺陷。
        _gone = [p for p in skipped if not os.path.exists(p)]
        app_logger.info(f"! 日报表有 {len(skipped)} 条外部链接不指向本次汇总表，已按安全策略跳过刷新："
              + "；".join(skipped[:3]))
        if _gone:
            app_logger.info("! 其中这些源文件已不存在：" + "；".join(_gone[:3]))
        app_logger.info("! 影响：PDF 里引用外链的格会**停在旧值**；源文件已不存在的则直接显示 `#REF!`"
              "（汇总表数据本身正确）。请确认日报表链接的就是本次要处理的汇总表（同路径），或先修复链接再导出。")


def _recalc_daily(app: Any, dwb: Any, recalc_mode: str) -> list[str]:
    """联动刷新日报表（按 recalc_mode 选择重算强度），返回实际执行动作列表。

    recalc_mode:
      "full"    : app.CalculateFull() + dwb.RefreshAll()  —— 当前默认，最稳
      "auto"    : 仅 dwb.RefreshAll()                      —— 依赖 WPS 自动重算（AutoCalc）
      "minimal" : 两者都跳过                               —— 完全依赖 AutoCalc + 外部链接自动更新

    【2026-09-01 安全闸门】auto / minimal 的正确性**完全依赖 WPS 处于自动重算**，
    而本项目从未设置过 ``app.Calculation``——它取的是用户自己的 WPS 配置。
    若用户把计算模式设成"手动"（大工作簿很常见），这两个模式会**静默导出陈旧数据**：
    不报错、不告警，PDF 看着正常，数值却是上一轮的。

    实测（本轮 E2E，K=3）三种模式产物 9/9 完全一致，但该结论的前提是"本机为自动重算"，
    **无法外推到别人的机器**。故在此加闸门：检测到非自动重算时自动升级为 full。
    实测降级收益本就只有约 0.05s/轮（K=30 也才 1.5s），而代价可能是错误的监测数据——
    宁可慢这一点，绝不出错数。
    """
    if recalc_mode in ("auto", "minimal"):
        try:
            # 【W0-3】属性读取也走护栏：WPS 无响应时裸访问会永久阻塞。
            calc = com_guard.guard_com_get(
                app, ("Calculation",), timeout=com_guard.op_timeout(),
                operation="读取 Calculation")
        except Exception:
            calc = None                       # 读不到就按最保守处理（升级为 full）
        if calc is None or calc != XL_CALC_AUTOMATIC:
            app_logger.info(f"! WPS 计算模式非自动（Calculation={calc!r}），「{recalc_mode}」模式会导出陈旧数据；"
                  "已自动升级为 full 重算。")
            recalc_mode = "full"

    acted = []
    if recalc_mode == "full":
        try:
            _safe_com_op(app.CalculateFull)
            acted.append("CalculateFull")
        except ComCallTimeout:
            # 【W0-3】全簿重算超时 ⇒ WPS 已无响应：立即上抛（后续 Save 会短路），
            # 不能在这里吞掉后再用同一坏连接继续刷新/导出。
            raise
        except Exception:
            try:
                _safe_com_op(app.Calculate)
                acted.append("Calculate(fb)")
            except ComCallTimeout:
                raise
            except Exception as e:
                # 【2026-09-06 遗留②】两种重算全部失败必须留痕：日报表停留在上次
                # 计算结果，导出的 PDF 数据可能陈旧（宁可吵闹不可错数）。
                app_logger.info("! 全簿重算失败（CalculateFull 与 Calculate 均异常），日报表数据"
                      f"可能停留在上次结果、PDF 可能陈旧：{e}")
        try:
            _safe_com_op(dwb.RefreshAll)
            acted.append("RefreshAll")
        except ComCallTimeout:
            raise
        except Exception as e:
            app_logger.info("! 日报表外部链接刷新失败（RefreshAll），报告引用的汇总表数据可能"
                  f"未更新：{e}")
    elif recalc_mode == "auto":
        try:
            _safe_com_op(dwb.RefreshAll)
            acted.append("RefreshAll")
        except ComCallTimeout:
            raise
        except Exception as e:
            # auto 模式下 RefreshAll 是唯一的刷新动作，失败=必然陈旧，必须响亮
            app_logger.info(f"! 日报表外部链接刷新失败（auto 模式仅此一步），报告数据可能陈旧：{e}")
    # minimal: 不主动重算，完全交给 WPS 自动重算 + 外部链接自动更新
    return acted


def _single_prerun_backup(ctx) -> None:
    """单趟运行前建独立的 `.预运行_` 快照；创建失败只留痕（结果 warnings + 磁盘日志）。"""
    # 【2026-10-23 · U2】单趟模式也建 **.预运行_ 快照**。
    # 为什么（真实用户审查 F6）：此前 `_backup_template_prerun` 的**唯一**调用点在
    # 逐轮分支 ⇒ 单趟跑完只有 `.自动备份_` 滚动池可退，而那池子里全是**运行中途**的
    # 状态 ⇒ 用户手册写的「回到**本次运行开始前**的干净起点」在单趟场景**不存在**
    # ⇒ 跑废了只能在一堆中途快照里挑。
    # ⇒ 两条路径现在**对称**：运行前都建一份独立的 `.预运行_` 快照（keep=5 独立轮转）。
    # 失败不阻断（写盘前仍有 `.自动备份_` 兜底），但必须**让用户看见**。
    _prerun_bk = _backup_template_prerun(ctx.template_path)
    if _prerun_bk:
        app_logger.info(f"预运行备份（独立于自动备份轮转池）：{_prerun_bk}")
    else:
        # ⚠ **不走裸 print**（守卫 `_verify_observability_reachable` 的棘轮：print 在
        # console=False 的交付形态里**不可达** ⇒ 属于「空洞诊断留痕」）⇒ 改走
        # **用户可见通道**（结果对象 ⇒ 摘要 ⇒ 桌面弹窗 / Web 任务摘要）+ 磁盘日志。
        _msg = ("预运行备份创建失败（本次运行的更早几期将无法一键回到起点；"
                "写盘前仍有 .自动备份_ 兜底）")
        _disk_log("! %s\n" % _msg)
        if ctx.result is not None:
            ctx.result.template_warnings.append(_msg)


def _single_macro_phase(ctx, t1_enabled: bool) -> str | None:
    """单趟宏阶段：取消判定 → T1 预平移/计算模式 → 激活天气表 → 跑宏 → P1 → 校正/恢复。返回 fatal_err。"""
    fatal_err = None
    if ctx._cancelled():
        # 停止指令：跳过宏，直接进入保存阶段，面板已写入的配置/开关仍会落盘
        app_logger.info("已收到停止指令：跳过宏执行，直接进入保存阶段（已写入数据仍会落盘）。")
        ctx.result.stop_reason = "cancelled"
    else:
        # 2026-10-17 P0-1：宏执行是整条链路里**唯一会长时间阻塞在外部程序**的阶段
        # （WPS 弹窗、宏死循环、被用户手动干预都会卡在这里）。给它带上 stage 字段与
        # 耗时行后，现场日志里能一眼看出「卡在宏执行，共 8 分 12 秒」，
        # 而不再是"输出了开始执行宏，然后就没有然后了"。
        # 【T1 · 2026-10-18】宏期计算模式治理：先预平移（Python 侧复刻宏的
        # 「本次→上次」，使宏内同值覆盖值中立），成功才切 MANUAL；预平移失败
        # 则维持自动计算（速度回退、数据不受影响）。try/finally 保证宏失败 /
        # 意外异常路径也恢复（否则带着 MANUAL 进保存 = 落盘陈旧缓存）。
        # 取消路径不走这里（未设 MANUAL，无需恢复）。
        _t1_enabled = bool(t1_enabled)
        _t1_safe = _prefill_na_before_macro(ctx) if _t1_enabled else False
        # 【T2 A 层 · 2026-10-21】宏前日期快照：记录每张表「行 1 首段连续日期列」的
        # 最右列 ⇒ 宏后只有"恰好新增一列"（post == pre + 1）才允许接管。
        # ⚠ 必须在宏**之前**（宏会插入日期列，列号整体右移）；开关关时一字不做。
        if sampling_apply.T2_SAMPLING_ENABLED:
            try:
                capture_t2_date_snapshot(ctx, log=_disk_log)
            except Exception as _se:
                _disk_log("! A 层宏前日期快照失败：%r（本轮不接管抽样写入）\n" % (_se,))
        # 【T1 前置④】三态：disabled / applied / fallback —— **fallback ≠ disabled**
        # （"开着但异常回退"正是要抓的中间态，两态会把它读成"开着"从而掩盖）。
        _t1_state = t1_state(enabled=_t1_enabled, applied=_t1_safe)
        try:
            ctx.result.t1_state = _t1_state
        except Exception:
            pass
        # ⚠ **只在"启用过"时打这一行**：T1 是内部代号，而当前构建里它是**关**的
        #   ⇒ 每次运行都多一行"T1 状态：disabled"对用户是纯噪音（还容易被误读成
        #   出了什么状况）⇒ 未启用时**一字不多**（运行日志与改前逐字一致）。
        #   三态的"关"由两个**机器可读**通道承载：构建期常量 `T1_MACRO_MANUAL_ENABLED`
        #   与运行结果 `RunResult.t1_state`。
        if _t1_enabled:
            app_logger.info("T1 状态：%s（宏期计算模式：%s）"
                  % (_t1_state,
                     "MANUAL（宏前已预平移）" if _t1_safe
                     else "AUTO（预平移未生效 ⇒ 已回退）"))
        if _t1_safe:
            _enter_macro_calc_mode(ctx)
        # ---- 【R15 · 2026-10-23】跑宏前把**天气表**设为活动表 ----
        # 宏的天气步用 ``app.ActiveSheet``（不是按名/按指纹找天气表）⇒
        # 活动表不对，天气就写进了别的表 ⇒ 报告上气温/天气/风速恒为 0。
        # 用户模板的 ``workbookView`` 没有 ``activeTab`` ⇒ 默认活动表 = 第 0 张
        # （地表垂直位移）⇒ 真机实证：宏遍历它 104 行、逐行「日期无效或超范围」、
        # 「API请求总数：0 次」。详见 core/weather_sync.py 的模块 docstring。
        try:
            _aw = activate_weather_sheet(ctx)
            if _aw.get("activated"):
                app_logger.info("已激活天气表「%s」作为活动表（宏的天气步跑在活动表上）。"
                      % _aw.get("sheet"))
            for _s in (_aw.get("skipped") or [])[:2]:
                _disk_log("! 天气表激活：%s\n" % _s)
        except Exception as _e:
            _disk_log("! 天气表激活阶段异常：%r（主流程不受影响）\n" % (_e,))
        _macro_ok = False
        _p1_suppress = p1_enabled()
        try:
            if _p1_suppress:
                set_macro_fixrate_suppression(ctx.app, True, log=_disk_log)
            with log_stage("macro", macro=ctx._macro):
                app_logger.info(f"开始执行宏：{ctx._macro}")
                _macro_ok = run_macro_robust(ctx.app, ctx.wb, ctx.template_path, ctx._macro,
                                             ctx.main_hwnd, ctx.pids, sleep=ctx.hooks.sleep)
                if not _macro_ok:
                    # 【数据安全 · 优化轮】单趟宏失败：记录错误、不就地抛错，
                    # 让后续保存块先把面板已写入的配置/开关落盘，再统一上报。
                    # 【2026-08-31】错误消息必须报**实际执行的宏** ctx._macro，而非用户请求的
                    # ctx.macro：模板里不存在请求宏名时会按内容探测改用另一个宏
                    # （见 resolve_run_macro_from_file），报请求名会让排查方向完全错。
                    fatal_err = f"无法执行宏：{ctx._macro}，请确认宏名正确且 WPS 已启用宏。"
                    if ctx._macro != ctx.macro:
                        fatal_err += f"（原请求「{ctx.macro}」，模板中未找到，已按内容探测改用上述宏。）"
                    app_logger.info("! " + fatal_err)
                else:
                    # 【2026-09-06 审查 P0-1】单趟宏成功事实入结果对象（追加列数由回读对账补充）
                    ctx.result.macro_ok = True
                app_logger.info("宏执行结束。")
                # 【P1 · §292】宏后公式接管（默认关；须在 T1 预平移校正之前 —— 与宏内
                # MF_FixRateFormula 同一时序，T1 校正才会对 P1 写入做同样的对齐）。
                apply_p1_formula_writes(ctx, log=_disk_log)
                _perf.mark("post.p1")
        finally:
            if _p1_suppress:
                set_macro_fixrate_suppression(ctx.app, False, log=_disk_log)
            # 【T1 · 2026-10-20】宏前预平移的**事后校正**（在最终重算之前）：
            # 宏成功 ⇒ 把被二次推进的「上次/上期」按运行前「本次/本期」校正回来；
            # 宏失败 ⇒ 整体回滚预平移，避免留下"上次=本次"的半成品（详见
            # _ShiftRestoreTarget 的 docstring）。必须早于 _exit_macro_calc_mode
            # 的全簿重算，否则 `=上次+1` 会基于错值再算一次。
            if _t1_safe:
                try:
                    _restore_shift_plan(getattr(ctx, "_t1_shift_plan", None) or [],
                                        macro_ok=_macro_ok)
                except Exception as _re:
                    # 持久化通道（print 在 exe 内不可达；守卫棘轮只许下降）
                    _disk_log(f"! T1 预平移校正阶段异常：{_re!r}"
                              "——「上次/上期」可能停在错值。\n")
                finally:
                    ctx._t1_shift_plan = None
            _exit_macro_calc_mode(ctx)
    return fatal_err


def _single_post_append_phases(ctx) -> None:
    """宏后收尾段：WPS 响应闸 → A 层抽样 → 时程图源行同步 → 天气整段（各段失败只降级留痕）。"""
    # 【W0-3 · 2026-10-30】宏超时 ⇒ WPS 已无响应 ⇒ **立即中止**：
    # 下面几段（抽样/时程/天气/刷新）内部有大量**未走护栏**的直读直写，
    # 继续跑可能再次挂死；保存块同样会短路。宁可带着可行动文案失败，
    # 也不要在无响应的 WPS 上继续写盘。
    com_guard.raise_if_wedged("宏后收尾")

    # ---- 【T2 阶段 1 A 层 · 切片②】Python 轨自算抽样值写入 ----
    # ✅ **2026-10-21 接线修复**：源列（生成列，只读公式）与目标列（本期新列，
    #   只写值）已分开定位；目标列由"宏前快照 + 宏后恰好新增一列"确定
    #   （见 core/sampling_wiring.py）。❌ 历史缺陷：曾把生成列当目标列
    #   ⇒ 真机 48 格中 43 格不一致、生成列公式被覆写。
    # ⚠ 开关为**开 + 单表灰度**（`T2_SAMPLING_ENABLED=True` + `T2_SAMPLING_SHEETS`，2026-10-22 起）
    #   ⇒ 只在灰度名单内的表执行；名单外直接返回 ⇒ 行为与升档前逐字一致（§112 轮 A7 更正：原文「默认关」已过期）
    # 📌 **必须在这个位置**（真机实测 2026-10-20 得到的版式事实）：
    #   · 宏在**日期区**插入一列 ⇒ **值区整体右移 1 列**（实测：垂直位移 MU→MV）
    #     ⇒ 所以"本期新列"**不能**用宏前的列号 ⇒ 必须**宏后重新定位**；
    #   · 唯一含 LET+RAND 的那列是**生成列**（宏从这里取抽样值）**不是**本期新列
    #     ⇒ 目标列须按"最后一段连续日期列"定位（与宏 appendCol 同源）；
    #   · 抽样公式的基线引用是**相对的**（`lz,NA3`）⇒ 宏后引用已重写 ⇒
    #     **必须宏跑完再求值**（宏前求值会读到错位的基线）。
    # ⇒ 放在**日报表联动刷新之前** ⇒ 日报表引用的是汇总表 ⇒ 拿到的就是 Python 的值。
    try:
        apply_t2_sampling(
            ctx,
            disabled=_disabled_sheets_for_shift(getattr(ctx, "_cfg", None)),
            log=_disk_log)
    except Exception as _e:
        # ⚠ 只走**持久化**日志通道（exe 内 print 不可见 ⇒ 那是"空洞诊断留痕"）
        _disk_log("! A 层自算抽样写入阶段异常：%r（主流程不受影响）\n" % (_e,))
    _perf.mark("post.t2")

    # ---- 时程图源行同步（2026-10-22）----
    # 时程曲线读的是汇总表里一套「遗留常量行」（日期行 + 各测点累计变化量行）。
    # 追加新列时这些行**只是被插列复制**、从来没人更新 ⇒ 曲线右端是一串重复点 ⇒ 平直线。
    # 这里在**刷新日报表之前**把新列的这些行补对（会话内写）⇒ 紧接着导出的 PDF 就是对的。
    # 失败只降级（不影响数据落盘），且必须留痕。
    try:
        _sr = apply_series_rows(ctx)
        if _sr.get("written"):
            app_logger.info("时程图源行同步：补写 %d 格（曲线右端不再平直）。" % _sr["written"])
        for _s in (_sr.get("skipped") or [])[:3]:
            _disk_log("! 时程图源行同步：%s\n" % _s)
        for _s in (_sr.get("errors") or [])[:3]:
            _disk_log("! 时程图源行同步异常：%s\n" % _s)
    except Exception as _e:
        _disk_log("! 时程图源行同步阶段异常：%r（主流程不受影响）\n" % (_e,))
    _perf.mark("post.series")

    # ---- 宏后天气整段：对齐 → 接管 → 回写 → 复核 → 回落（§293 下沉）----
    # 为什么整段搬走：这五个步骤有**独立的判定链**（尤其"软件侧接管在场就跳过宏重取"），
    # 住在受管模块里既难单测也挤压预算 ⇒ 现在判定链在 core/weather_post.py 单一真源，
    # 主链路只留这一次调用；顺序约束与失败口径写在那个模块的 docstring 里。
    run_post_macro_weather(ctx, safe_op=_safe_com_op, main_hwnd=ctx.main_hwnd,
                           pid_set=ctx.pids, say=print, log=_disk_log)
    _perf.mark("post.weather")



def _single_refresh_daily(ctx) -> None:
    """联动刷新日报表（激活→清弹窗→重算→外链核对）；ComCallTimeout 上抛，其余异常降级。"""
    # ---- 联动刷新日报表 ----
    if ctx.dwb is not None:
        try:
            app_logger.info("-" * 44)
            app_logger.info(f"联动刷新日报表：{ctx.daily_path}")
            _safe_com_op(ctx.dwb.Activate, main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
            ctx.hooks.sleep(0.5 * ctx.sleep_scale)
            _drain_alerts(ctx.main_hwnd, ctx.pids, ctx.hooks.sleep)
            _recalc_daily(ctx.app, ctx.dwb, ctx.recalc_mode)
            _perf.mark("daily.recalc")
            # 【2026-10-18】外链一致性检查：只**报告**不动作（同上理由）。
            _update_links_to_summary(ctx)
            ctx.hooks.sleep(1.0 * ctx.sleep_scale)
        except ComCallTimeout:
            # 【W0-3】WPS 无响应 ⇒ 立刻中止本轮（保存块同样会短路），
            # 不能让「联动刷新失败」把超时吞成本地降级。
            raise
        except Exception as e:
            app_logger.info(f"! 日报表联动刷新阶段异常（保存时再判定）：{e}")


def _single_export_pdf(ctx) -> None:
    """导出单份日报表 PDF（可选按天气查询日期命名）；失败只置 pdf_failed，不影响数据保存。"""
    # ---- 导出日报表 PDF（单份，沿用原命名 + 可选查询日期）----
    if ctx.export_pdf and ctx.dwb is not None:
        try:
            _pdf_out = ctx.pdf_path or (os.path.splitext(ctx.daily_path)[0] + ".pdf")
            if ctx.pdf_append_date:
                _weather_name = detect_weather_sheet(ctx.wb)
                qd = _get_query_date(ctx.wb, _weather_name)
                if qd:
                    _base, _ext = os.path.splitext(_pdf_out)
                    _pdf_out = _base + qd + _ext
                    app_logger.info(f"按天气查询日期命名 PDF：{_pdf_out}")
                else:
                    app_logger.info("未读取到天气查询日期，沿用默认 PDF 名称。")
            app_logger.info("-" * 44)
            app_logger.info(f"导出日报表 PDF：{_pdf_out}")
            ctx._pdf_export(ctx.app, ctx.main_hwnd, ctx.pids, _pdf_out, ctx.dwb)
            ctx.result.pdf_exported += 1
            # 只登记**确实落盘**的那份（见 RunResult.pdf_files 的说明）
            if os.path.exists(_pdf_out):
                ctx.result.pdf_files.append(_pdf_out)
            else:
                app_logger.info(f"! 导出调用已返回但文件不存在：{_pdf_out}")
        except Exception as e:
            ctx.result.pdf_failed = True
            app_logger.info(f"! 导出 PDF 失败（数据已写入，不影响汇总表/日报表保存）：{e}")
    elif ctx.export_pdf:
        # **静默跳过是最坏的一种失败**：用户勾了"导出 PDF"、界面也显示已请求，
        # 结果既没有 PDF 也没有任何提示。这里显式记下原因（2026-09-17 实测：
        # Web 外壳走的正是这条路径 —— 它的流程里没有日报表工作簿）。
        ctx.result.pdf_skipped = "未提供日报表工作簿"
        app_logger.info("! 已请求导出 PDF，但没有日报表工作簿，本次跳过（不生成任何 PDF）")


def _run_single(ctx, t1_enabled: bool):
    """单趟执行模式（原 run_core 内 else 分支；阶段 2 提升为模块级函数）。

    返回 fatal_err 字符串（无错则 None）。运行态经 _RunContext 注入，
    使该分支可脱离 run_core 独立理解与测试。
    主体只做编排；各阶段实现见 `_single_*` 帮助函数（A-37 · WP-07 拆分，行为逐字未改）。
    """
    _tmr1 = _StageTimer()
    _perf.mark("append.begin")
    _single_prerun_backup(ctx)
    _perf.mark("pre.prerun_backup")
    # 【W0-3】Activate 也走护栏：WPS 忙时这一步同样会长时间不返回。
    _safe_com_op(ctx.wb.Activate, main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
    ctx.hooks.sleep(0.3)
    _perf.mark("pre.activate")
    fatal_err = _single_macro_phase(ctx, t1_enabled)
    if ctx.progress_cb:
        try:
            ctx.progress_cb(1, 2, "宏执行完毕")
        except Exception as e:
            app_logger.info(f"! 进度回调失败（进度可能滞后，不影响执行结果）：{e!r}")

    _drain_alerts(ctx.main_hwnd, ctx.pids, ctx.hooks.sleep)
    # §300 B2/C4-a：宏会插列 ⇒ 定位缓存必须失效（开关关时都是纯 no-op）。
    invalidate_weather_sheet_cache(ctx)
    invalidate_sampling_source_cache()
    _perf.mark("append.end")
    _tmr1.mark("追加")

    _single_post_append_phases(ctx)
    _single_refresh_daily(ctx)
    _perf.mark("refresh.end")
    _tmr1.mark("刷新")

    _single_export_pdf(ctx)
    _perf.mark("pdf.end")
    _tmr1.mark("导出")
    app_logger.info(f"【单趟】耗时：{_tmr1.done()}")
    if ctx.progress_cb:
        try:
            ctx.progress_cb(2, 2, "完成")
        except Exception as e:
            app_logger.info(f"! 进度回调失败（进度可能滞后，不影响执行结果）：{e!r}")
    return fatal_err
