# -*- coding: utf-8 -*-
"""逐轮执行链（**从 run_core.py 拆出** · §102 行数债轮）。

这块是**一条完整的能力链**（自洽、与编排无关）：

* **每轮**：追加下一期日期列（宏）→ 刷新天气 → 联动刷新日报表 → 导出该轮 PDF；
* **轮间**：中间保存策略（按轮数 / 按秒数）→ 保存后刷新磁盘基线。

为什么拆
--------
``run_core.py`` 既是「跑一次」的**编排**（开簿 → 分派 → 保存 → 收尾），
又塞着这条与编排无关的**逐轮链** ⇒ 读编排的人要跳过 450 行与主线无关的代码；
改逐轮的人怕碰主线。拆开后各管一段（§101 已拆走单趟链，本轮拆走逐轮链）。

⚠ **搬移不改行为**：判定、顺序、回退条件、**日志文案逐字未改**。
真正的判据是**重构等价性工具** ``tools/_verify_refactor_equivalence.py``
（逐行 stdout 对比 + AST print 实参多重集对比，连未触发的分支都查）与真机 E2E。

⚠ 本模块**不碰 T1 开关**（逐轮模式恒走 auto-calc）⇒ T1 开关的归属不受本轮影响。

⚠ 本模块用到 4 个**共享公共件**（_StageTimer / _drain_alerts / _recalc_daily /
  _update_links_to_summary），它们现在住在 ``core/run_single.py``（§101 随单趟链搬走）
  ⇒ 从那里 import（依赖方向 **run_rounds → run_single**，单向 ⇒ 无环）。
  将来若把它们独立成 ``core/run_common.py``，两边各改一行 import 即可。
"""

from __future__ import annotations

import os
import time
from typing import Any

from monitor_tool.core import rerun_period, sampling_apply
from monitor_tool.core.chart_rows import apply_series_rows
from monitor_tool.core.constants import _DATE_RE
from monitor_tool.core.macro_patch import (
    _backup_template_before_write,
    _backup_template_prerun,
)
from monitor_tool.core.run_shift import _disabled_sheets_for_shift
from monitor_tool.core.run_single import (
    _drain_alerts,
    _recalc_daily,
    _StageTimer,
    _update_links_to_summary,
)
from monitor_tool.core.sampling_wiring import apply_t2_sampling, capture_t2_date_snapshot
from monitor_tool.core.sheet_sync import run_macro_robust
from monitor_tool.core.weather_align import align_weather_date
from monitor_tool.core.weather_cache import prune_failed_weather_cache
from monitor_tool.core.weather_sync import (
    WEATHER_REFRESH_MACRO,
    set_weather_date,
    sync_weather_row,
    weather_failure_message,
)
from monitor_tool.utils.applog import app_logger
from monitor_tool.utils.log import _disk_log
from monitor_tool.wps.com_guard import ComCallTimeout
from monitor_tool.wps.wps_com import _safe_com_op

# 逐轮追加专用宏：基于各监测表已有最大日期自动续一期（exe 不管理日期）。
# 原为 run_core 内的局部常量；2026-09-02 阶段 3 把逐轮分支提升为模块级
# _run_rounds 后，上提为模块常量，两个分支的执行路径共用同一份定义。
APPEND_NEXT_MACRO = "MF_AppendNextDateColumn"


def _round_pdf_name(pdf_path: str, daily_path: str,
                    appended_date: Any, idx: int) -> tuple[str, bool]:
    """逐轮 PDF 的目标文件名 + 「日期是否可用」标记。**纯函数，不碰 COM/磁盘**。

    三个刻意的口径（缺一即行为漂移）：

    ① **扩展名强制 ``.pdf``**（2026-09-02 全检 P1-6 ③）：逐轮名是在**用户给的路径**上
       拼后缀，用户若填了非 .pdf 路径，拼出来的仍是错扩展名 → 被后端
       ``_guard_pdf_target`` 拒掉（好结果是报错，坏结果是整轮静默跳过）。
    ② **日期串做文件名白名单校验**（2026-09-02 全检 F-2）：文件名直接拼**宏返回的
       字符串**，而日期清单来自用户单元格 —— 异常值若含 ``\\ / : ..`` 等字符，
       轻则写盘失败，**重则在非预期目录产生文件**。不匹配 ``_DATE_RE``（与日期清单
       解析同一权威源）即退化为 ``_第N轮`` 命名。数据追加不受影响，仅文件名不带日期。
    ③ 返回值第二项供调用方决定**要不要留痕**（日期非法时才提示，避免刷屏）。

    【2026-10-15】原为 ``_run_rounds`` 内联的 20 行（该函数 190 行 / cc 34，覆盖率
    仅 45%，这段字符串逻辑随之不可测）。下沉为纯函数后可直接断言 —— 特别是 ② 的
    路径穿越白名单，那是安全相关判据，不能只靠"E2E 没出事"来担保。
    """
    base = pdf_path or (os.path.splitext(daily_path)[0] + ".pdf")
    base_no_ext, ext = os.path.splitext(base)
    if ext.lower() != ".pdf":
        ext = ".pdf"
    date_ok = bool(appended_date
                   and _DATE_RE.fullmatch(str(appended_date).strip()))
    if date_ok:
        return base_no_ext + "_" + str(appended_date).strip() + ext, True
    return base_no_ext + "_第%d轮" % idx + ext, False


def _round_append(ctx, idx: int, rounds: int, tmr) -> "tuple[bool, str | None, str | None]":
    """逐轮模式的「追加下一期」阶段：取消检查 → 宏调用 → 失败/零追加判定。

    【2026-10-17 拆分】原为 `_run_rounds` 循环体的前 55 行（该函数 cc24）。
    提取动机不是"行数多"，而是这三个阶段**失败语义完全不同**：
      · 追加失败 → 必须让末尾保存块先跑（已追加的数据要落盘），不能就地抛错；
      · 刷新失败 → 只降级（保存时再判定），不能中断；
      · 导出失败 → 只标 `pdf_failed`，数据落盘不受影响。
    混在一个 138 行的循环体里时，读者很难看出"哪一步失败会要命、哪一步不会"。

    返回 ``(go_on, fatal_err, appended_date)``：
      · ``go_on=False`` —— 应结束逐轮（取消 / 宏失败 / 无可追加日期），
        此时 ``fatal_err`` 可能非空，由调用方在**保存块之后**统一上报；
      · ``go_on=True`` —— ``appended_date`` 是宏返回的本轮日期（**未 strip**，
        与 PDF 命名口径一致；strip 后的值另行记入 result.appended_dates）。
    """
    # 取消指令在轮间安全点生效：已追加的前 N 轮数据仍会在末尾保存块落盘
    if ctx._cancelled():
        app_logger.info("已收到停止指令：结束逐轮（第 %d 轮之前），"
              "已追加的 %d 轮数据将落盘。" % (idx, idx - 1))
        ctx.result.stop_reason = "cancelled"
        return False, None, None

    # 【W0-3】Activate 也走护栏：WPS 忙时这一步同样会长时间不返回。
    _safe_com_op(ctx.wb.Activate, main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
    ctx.hooks.sleep(0.3)
    app_logger.info("【第 %d/%d 轮】追加下一期日期列（宏 %s）" % (idx, rounds, APPEND_NEXT_MACRO))
    # 【§96】留「第 N 轮之前」的快照（重跑某一期的回退点；失败只降级）。
    rerun_period.capture_round_snapshot(ctx, idx)
    # 【T2 A 层 · 2026-10-22】**宏前**快照：逐轮路径此前**完全没接** A 层
    # （宏前快照 + 宏后写值两处都只在 `_run_single` 里）⇒ 连续导出时 A 层
    # 100% 静默失效 ⇒ 抽样值退化为「复制上一期」⇒ 报告「本次变化量恒 0」。
    # 逐轮每轮恰好新增一列 ⇒ 目标列定位条件（宏后末列 == 宏前末列 + 1）天然成立。
    if sampling_apply.T2_SAMPLING_ENABLED:
        try:
            capture_t2_date_snapshot(ctx, log=_disk_log)
        except Exception as _se:  # noqa: BLE001 - 快照失败不得影响主流程
            _disk_log("! A 层宏前日期快照失败：%r（本轮不接管抽样写入）\n" % (_se,))
    # 【T1 · 2026-10-18】逐轮模式**不启**计算模式治理（曾接入后撤回）：
    # 逐轮宏（MF_AppendNextDateColumn）不走「本次→上次」平移，但其末尾的
    # MF_FixRateFormula 会改「上次高程」列的指向——MANUAL 下这次改变不触发重算，
    # 下一轮预填就会读到旧基线（与改前行为不同，且现有 E2E 判据抓不到）。
    # 单趟模式的宏走平移，配 _prefill_na_before_macro 预平移后可安全 MANUAL。
    # 逐轮保持自动计算 ⇒ 行为与改前逐字一致（代价是逐轮享不到优化）。
    # capture_return=True：成功时返回宏本轮实际追加的日期字符串（供 PDF 命名）；
    # 仅在宏调用彻底失败（所有变体都抛错）时返回 False。
    _ret = run_macro_robust(ctx.app, ctx.wb, ctx.template_path, APPEND_NEXT_MACRO,
                            ctx.main_hwnd, ctx.pids, capture_return=True,
                            sleep=ctx.hooks.sleep)
    if _ret is False:
        # 【数据安全 · 优化轮】不就地 raise：就地抛错会跳过末尾保存块，
        # 使前若干轮已写入内存的追加列未落盘即丢失。返回 fatal_err 交调用方延后上报。
        fatal_err = "无法执行宏 %s（第 %d 轮），已追加的前 %d 轮数据已保存。" \
                    % (APPEND_NEXT_MACRO, idx, idx - 1)
        app_logger.info("! " + fatal_err)
        ctx.result.stop_reason = "macro_failed"
        return False, fatal_err, None

    # 【2026-09-30】逐轮分支补置 macro_ok。
    # 此前该字段**只在单趟分支置位**，逐轮下恒为 False —— 而界面日志
    # （RunResult 摘要）又按它显示「宏执行：完成」，形成**字段与日志语义不一致**。
    # 语义统一为「宏调用是否成功」：本轮宏调用成功即置 True
    # （注意：宏返回空 = 日期清单耗尽，属**调用成功、无可追加**，同样置 True，
    #   零追加的语义由 result.zero_append 单独承载，两者不可混同）。
    ctx.result.macro_ok = True
    # 【T2 A 层 · 2026-10-22】**宏后**写值（逐轮路径此前完全没有这一步 ⇒
    # 连续导出时 A 层 100% 静默失效 ⇒ 抽样退化为「复制上一期」）
    try:
        apply_t2_sampling(
            ctx,
            disabled=_disabled_sheets_for_shift(getattr(ctx, "_cfg", None)),
            log=_disk_log)
    except Exception as _e:  # noqa: BLE001 - A 层失败**不得**影响主流程
        _disk_log("! A 层自算抽样写入阶段异常：%r（主流程不受影响）\n" % (_e,))
    appended = _ret if isinstance(_ret, str) and _ret.strip() else None
    if appended is None:
        # 宏返回空 = 日期清单已耗尽（无可追加日期）：幂等停止，避免空转重复导出 PDF。
        # 对齐验收点"连续三轮返回同日期/空 = 数据添加未正确运行"——此处显式终止而非静默续轮。
        # 【2026-09-01】区分两种"零追加"：原因不同，处置完全不同。
        # 混为一谈会让用户在"所有开关都关着"时以为是数据用完了，
        # 从而去改日期清单——排查方向彻底跑偏。
        ctx.result.zero_append = True
        if ctx.switch_entries > 0 and ctx.enabled_n == 0:
            app_logger.info("【第 %d/%d 轮】宏未追加任何日期：工作表开关区块 %d 项"
                  "全部为关闭，宏按配置跳过了所有表。请在「执行开关」页"
                  "至少勾选一张表后重试。" % (idx, rounds, ctx.switch_entries))
            ctx.result.stop_reason = "all_switches_off"
        else:
            app_logger.info("【第 %d/%d 轮】宏未追加任何日期"
                  "（日期清单已耗尽或无可续日期），停止逐轮。" % (idx, rounds))
            ctx.result.stop_reason = "date_exhausted"
        return False, None, None

    # 【2026-09-06 审查 P0-1】宏返回的本轮日期计入结果（供摘要与回读对账比对）
    ctx.result.appended_dates.append(str(appended).strip())
    _drain_alerts(ctx.main_hwnd, ctx.pids, ctx.hooks.sleep)
    # ---- 【R16 · 2026-10-23】逐轮路径**刷新天气** ----
    # 逐轮宏（MF_AppendNextDateColumn）**不含天气步**；宏里的天气运行器带参 ⇒
    # app.Run 调不动 ⇒ 注入的**零参**入口 MF_RefreshWeather 才是 exe 侧唯一的调用面。
    # 顺序：先把**本轮日期**写进天气表的日期格（宏按那一行的日期去查），
    # 再调零参入口（它会激活天气表 ⇒ 宏把天气写回同一行）。
    _refresh_weather_for_round(ctx, str(appended).strip())
    tmr.mark("追加")
    return True, None, appended


def _refresh_weather_for_round(ctx, date_str: str) -> None:
    """逐轮路径**刷新天气**（2026-10-23 新增）。

    为什么需要
    ----------
    · 逐轮宏 ``MF_AppendNextDateColumn`` **不含天气步** ⇒ 逐轮产出的报告，
      天气栏永远是**上一期**的值（甚至空）；
    · 宏里的天气运行器 ``WeatherByHeader_Engineering_CrossValidator(sheetName)``
      **带参** ⇒ COM 的 ``app.Run``（**只认零参函数**）调不动
      ⇒ 模板侧注入了零参包装 ``MF_RefreshWeather``（见 ``core/template_patch.py``）
      才是 exe 侧唯一的调用面；
    · 宏的天气步**只读**日期格、从不写它 ⇒ 日期必须由 exe 写
      （否则天气是按旧日期查出来的）。

    ⚠ **怎么写**（A-17 · 2026-11-03 §186）：日期格在真实模板里是**公式链**
    （``B2`` → ``垂直位移!MU1`` → ``=NJ2`` → ``=NI2+1``）⇒ 直接写它会把公式毁掉
    （历史后果：普查 316 份里已有 25 份变成常量）。⇒ 现在**先试**
    :func:`monitor_tool.core.weather_align.align_weather_date`（改链尾的**上游输入格**、
    保住公式）；只有它认不出链时才退回 :func:`set_weather_date` 那一格直写
    （且已改成写**整数序列号**，不再写 datetime）。

    失败**只降级**：天气刷新失败不影响本轮数据落盘 ⇒ 仅留痕，不中断。
    """
    try:
        _al = align_weather_date(ctx, date_str, safe_op=_safe_com_op,
                                 main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
        _sheet = ""
        if _al.get("attempted") and (_al.get("changed") or _al.get("already")):
            _sheet = str(_al.get("label") or "")
            if _al.get("changed"):
                app_logger.info("天气取数日期已对齐：%s → %s（改上游输入格 %s，日期格公式未动）。"
                      % (_al.get("before"), _al.get("target"), _al.get("label")))
        else:
            _disk_log("! 天气日期对齐未接管：%s ⇒ 退回直接写日期格\n"
                      % (_al.get("reason") or _al.get("mode")))
            _wd = set_weather_date(ctx, date_str)
            if not _wd.get("written"):
                for _s in (_wd.get("skipped") or [])[:2]:
                    _disk_log("! 天气日期未写入：%s\n" % _s)
                return
            # 【§189 · A-17 剩余②】链认不出 ⇒ 这一写**把日期格的公式换成了常量**（不可逆）。
            # 不自动还原的理由见 `weather_sync.set_weather_date` 的 docstring：回写抄的是
            # **整行**（含日期格自己）⇒ 提前还原会让报告那一行的日期跟着退回旧值。
            # ⇒ 至少把还原凭据（原公式原文 + 格子地址）落到日志与屏幕，别让这事无声发生
            #   （普查里那 25 份化石就是过去**无声**攒出来的）。
            if _wd.get("overwrote_formula"):
                _disk_log("⚠ 天气表日期格 %s 原本是公式 %s ⇒ 本轮取数日期直写**已把它改成常量**"
                          "（这张表不再跟随分析区递推）。要还原：把该格改回 %s\n"
                          % (_wd.get("overwrote_at"), _wd.get("overwrote_formula"),
                             _wd.get("overwrote_formula")))
                app_logger.info("⚠ 天气表日期格那条公式本工具认不出 ⇒ 已按本期日期直写（原公式与格子地址"
                      "已记进日志，需要时可原样填回）。")
            _sheet = _wd.get("sheet") or ""
        _ok = run_macro_robust(ctx.app, ctx.wb, ctx.template_path,
                               WEATHER_REFRESH_MACRO,
                               ctx.main_hwnd, ctx.pids, sleep=ctx.hooks.sleep)
        if _ok:
            app_logger.info("已刷新天气（%s 日期=%s）。" % (_sheet or "天气表", date_str))
        else:
            _disk_log("! 天气刷新宏（%s）未成功（不影响本轮数据）\n" % WEATHER_REFRESH_MACRO)
        _cleaned = prune_failed_weather_cache(
            ctx, date_str, safe_op=_safe_com_op, main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
        if _cleaned.get("removed"):
            _disk_log("天气缓存清理：删除目标日期 %s 的不可用条目 %d 条（下次同一天可重试）。\n"
                      % (_cleaned.get("target"), _cleaned["removed"]))
        for _s in (_cleaned.get("skipped") or [])[:2]:
            _disk_log("! 天气缓存清理：%s\n" % _s)
    except Exception as _e:  # noqa: BLE001 - 天气刷新失败**不得**影响主流程
        _disk_log("! 天气刷新阶段异常：%r（主流程不受影响）\n" % (_e,))


def _round_refresh_daily(ctx, idx: int, tmr) -> None:
    """联动刷新日报表（本轮新列已写入汇总表，刷新后即可取到最新）。

    **失败只降级**：日报表刷新不了不影响汇总表数据落盘，故捕获后仅告警，
    最终由保存块的"日报表是否可保存"判定统一处置。
    """
    if ctx.dwb is not None:
        try:
            _safe_com_op(ctx.dwb.Activate, main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
            ctx.hooks.sleep(0.4 * ctx.sleep_scale)
            _drain_alerts(ctx.main_hwnd, ctx.pids, ctx.hooks.sleep)
            _recalc_daily(ctx.app, ctx.dwb, ctx.recalc_mode)
            # 【2026-10-18】外链一致性检查：只**报告**不动作（同上理由）。
            _update_links_to_summary(ctx)
            ctx.hooks.sleep(0.8 * ctx.sleep_scale)
        except ComCallTimeout:
            # 【W0-3】WPS 无响应 ⇒ 中止整轮链（后续轮次/保存都会短路）。
            raise
        except Exception as e:
            app_logger.info("! 第 %d 轮日报表刷新异常（保存时再判定）：%s" % (idx, e))
    tmr.mark("刷新")


def _round_export_pdf(ctx, idx: int, rounds: int, appended_date, exported: set[str]) -> None:
    """导出本轮 PDF（文件名带该轮追加日期；含重名保护与磁盘残留留痕）。

    三条口径都来自实测踩坑，改动前请先读：
      · **只按「本次运行内已导出」判重名**，不看磁盘是否存在 —— 磁盘残留通常来自
        上一次失败的运行，重跑时覆盖它正是用户想要的（2026-09-02 实测：用
        os.path.exists 判定会把正常重跑误拒）。
      · 覆盖磁盘残留时 **WARN 一行** —— 用户可能对旧 PDF 做过人工批注。
      · 导出失败只标 `pdf_failed`，**不中断**：数据落盘比 PDF 重要。
    """
    # 与单趟分支同一口径：请求了 PDF 但没有日报表工作簿 → 显式记下跳过原因，
    # 由 summary_lines 透出（不允许"勾了导出却什么都没有、还报成功"）。
    if ctx.export_pdf and ctx.dwb is None and not ctx.result.pdf_skipped:
        ctx.result.pdf_skipped = "未提供日报表工作簿"
        app_logger.info("! 已请求导出 PDF，但没有日报表工作簿，逐轮 PDF 将全部跳过")
    if not (ctx.export_pdf and ctx.dwb is not None):
        return
    try:
        _round_pdf, _date_ok = _round_pdf_name(
            ctx.pdf_path, ctx.daily_path, appended_date, idx)
        if appended_date and not _date_ok:
            app_logger.info(f"! 宏返回的日期「{appended_date}」不是合法日期格式，本轮 PDF 文件名"
                  "退化为轮次命名（数据追加不受影响）。")
        app_logger.info("【第 %d/%d 轮】导出日报表 PDF：%s" % (idx, rounds, _round_pdf))
        # 逐轮名按「本轮追加的日期」生成，正常应逐轮不同。若**本次运行内**
        # 出现重名，说明宏没有推进日期（重试/日期清单有重复），此时覆盖会
        # 悄悄吞掉刚刚那一轮的成果——宁可中止并报警，也不静默覆盖。
        if _round_pdf in exported:
            app_logger.info("! 第 %d 轮导出 PDF 中止：本次运行已导出过同名文件「%s」，"
                  "两轮不应落到同一文件——通常意味着宏未追加出新日期。"
                  "本轮不再覆盖，请检查日志。" % (idx, os.path.basename(_round_pdf)))
        else:
            # 【2026-09-02 全检 F-1】覆盖磁盘残留时必须留痕：残留通常来自
            # 上次失败的运行，覆盖重生成是用户想要的；但若用户对旧 PDF
            # 做过人工批注，静默覆盖会丢改动——WARN 一行，让日志可追溯。
            if os.path.exists(_round_pdf):
                app_logger.info("  [覆盖] 目标已存在（上次运行残留），将重新生成覆盖："
                      f"{os.path.basename(_round_pdf)}")
            ctx._pdf_export(ctx.app, ctx.main_hwnd, ctx.pids, _round_pdf, ctx.dwb)
            ctx.result.pdf_exported += 1
            exported.add(_round_pdf)
            # 每轮各自登记（见 RunResult.pdf_files 的说明）：
            # 逐轮的 PDF 名带该轮实际追加日期，引擎侧**推不出来**，必须由这里收。
            if os.path.exists(_round_pdf):
                ctx.result.pdf_files.append(_round_pdf)
            else:
                app_logger.info("! 第 %d 轮导出调用已返回但文件不存在：%s" % (idx, _round_pdf))
    except Exception as e:
        ctx.result.pdf_failed = True
        app_logger.info("! 第 %d 轮导出 PDF 失败（不影响数据落盘）：%s" % (idx, e))


def _run_rounds(ctx):
    """逐轮执行模式（原 run_core 内 ``if per_round:`` 分支；阶段 3 提升为模块级函数）。

    与 ``_run_single`` 对称：返回 fatal_err 字符串（无错则 None），运行态经
    ``_RunContext`` 注入，使该分支可脱离 run_core 独立理解与测试。

    【2026-10-17 拆分】主体从 171 行 / cc24 收窄为**纯编排**：循环体只剩
    「追加 → 刷新 → 导出 → 记账」四步，各阶段失败语义的差异（要不要落盘、
    要不要中断）下沉到各自函数里，读者不必在一屏 138 行的循环体里找。
    """
    fatal_err = None
    rounds = ctx.rounds
    # 本次运行内**已成功导出**的 PDF 路径。用于识别「两轮落到同一文件名」。
    # 只记成功项：失败的轮次没有产出，下一轮理应重试，不能算重名。
    # 【2026-10-17 类型标注】`add()` 已下沉进 `_round_export_pdf`，本函数只剩构造，
    # mypy 无法从使用处推断元素类型（拆分前 set()/add() 同函数内可推断）。显式标注。
    _exported: set[str] = set()
    app_logger.info("=" * 44)
    app_logger.info("逐轮模式：循环 %d 次『追加下一期 + 联动刷新 + 导出PDF』（宏 %s）。"
          % (rounds, APPEND_NEXT_MACRO))
    # 【2026-09-02 全检 P1-5 半项】首轮前另存 .预运行_ 快照：逐轮会多次写盘，
    # .自动备份_ 滚动池里全是运行中途的状态；预运行快照独立命名、独立轮转
    # （keep=5），保证「整轮跑废了回到运行前」永远有干净起点。失败不阻断
    # （写盘仍有 .自动备份_ 兜底），但必须响亮告警。
    _prerun_bk = _backup_template_prerun(ctx.template_path)
    if _prerun_bk:
        app_logger.info(f"预运行备份（独立于自动备份轮转池）：{_prerun_bk}")
    else:
        # 【2026-12-11 · F1-5′】与单趟同口径：必须进用户可见通道（结果对象 ⇒ 摘要），
        # 不能只 print（console=False 的交付形态里 print 不进摘要）。
        _msg = "预运行备份创建失败（继续运行；写盘前仍有 .自动备份_ 兜底）"
        app_logger.info("! %s。" % _msg)          # 保留 stdout（Web 实时日志要能看到）
        _disk_log("! %s\n" % _msg)      # 落盘留痕
        if ctx.result is not None:
            ctx.result.backup_warnings.append(_msg)
    for _idx in range(1, rounds + 1):
        try:
            _tmr = _StageTimer()
            _go_on, _fatal, _date = _round_append(ctx, _idx, rounds, _tmr)
            if not _go_on:
                # 三种停止源（取消 / 宏失败 / 无可追加日期）都已各自置好 stop_reason，
                # 宏失败额外带 fatal_err —— 交给末尾保存块把已有数据落盘后再上报。
                if _fatal:
                    fatal_err = _fatal
                break
            # 【2026-10-22】时程图源行同步（**刷新日报表之前**）⇒ 紧接着导出的 PDF 里
            # 曲线右端是新数据，而不是「插列复制」出来的重复点（平直线）。
            try:
                _sr = apply_series_rows(ctx)
                if _sr.get("written"):
                    app_logger.info("时程图源行同步：补写 %d 格（曲线右端不再平直）。" % _sr["written"])
                for _s in (_sr.get("errors") or [])[:3]:
                    _disk_log("! 时程图源行同步异常：%s\n" % _s)
            except Exception as _e:  # noqa: BLE001 - 不得影响主流程
                _disk_log("! 时程图源行同步阶段异常：%r（主流程不受影响）\n" % (_e,))
            # 【2026-10-22】天气回写（**刷新日报表之前**）⇒ 报告上天气不再是空的
            try:
                _ws = sync_weather_row(ctx)
                if _ws.get("written"):
                    app_logger.info("天气回写：「%s」→ 用户表「%s」%d 格。"
                          % (_ws.get("source"), _ws.get("target"), _ws["written"]))
                # 【2026-10-23 · F1】逐轮同样接入天气判据（与单趟同一口径）。
                if _ws.get("placeholders"):
                    ctx.result.weather_ok = False
                    ctx.result.weather_note = str(
                        _ws.get("message") or weather_failure_message(
                            str(_ws.get("reason") or ""), stale=bool(_ws.get("stale"))))
                    app_logger.info("! " + ctx.result.weather_note)
                elif _ws.get("checked"):
                    ctx.result.weather_ok = True
                for _s in (_ws.get("skipped") or [])[:2]:
                    _disk_log("! 天气回写：%s\n" % _s)
            except Exception as _e:  # noqa: BLE001 - 不得影响主流程
                _disk_log("! 天气回写阶段异常：%r（主流程不受影响）\n" % (_e,))
            _round_refresh_daily(ctx, _idx, _tmr)
            _round_export_pdf(ctx, _idx, rounds, _date, _exported)
            _tmr.mark("导出")
            app_logger.info("【第 %d/%d 轮】耗时：%s" % (_idx, rounds, _tmr.done()))
            # 轮间清理可能残留的弹窗，避免干扰下一轮 COM 写盘
            _drain_alerts(ctx.main_hwnd, ctx.pids, ctx.hooks.sleep, times=3)
            ctx.hooks.sleep(0.5 * ctx.sleep_scale)
            if ctx.progress_cb:
                # 已完成的轮数 = 当前 _idx（本轮已结束）；total = rounds
                try:
                    ctx.progress_cb(_idx, rounds, "第 %d/%d 轮完成" % (_idx, rounds))
                except Exception as e:
                    app_logger.info(f"! 进度回调失败（第 {_idx} 轮进度可能滞后，不影响执行结果）：{e!r}")
            # 【2026-09-06 审查 P0-1】本轮完整走完（追加+刷新+导出）才计为完成轮
            ctx.result.rounds_done = _idx
            # 【2026-10-06 A1】周期性中间落盘：放在"计入完成轮"之后、progress_cb 之前，
            # 使落盘轮数与完成轮数同源。此处**不 break、不改 stop_reason** ——
            # 取消/宏失败的 break 路径与末尾保存块行为保持完全不变。
            _maybe_intermediate_save(ctx)
        except ComCallTimeout:
            raise
        except Exception as _e:  # noqa: BLE001 - 非超时异常仍须走末尾保存块把已追加轮落盘
            fatal_err = ("第 %d 轮执行异常（%s）：%s；已尝试保存此前已完成的数据。"
                         % (_idx, type(_e).__name__, _e))
            ctx.result.stop_reason = "round_error"
            app_logger.info("! " + fatal_err)
            _disk_log("! %s\n" % fatal_err)
            break
    # 本分支从未改写配置表（续列由宏基于已有最大日期完成），无需还原。
    app_logger.info("逐轮追加完成（未改动模板日期生成配置）。")
    return fatal_err


# ---------------------------------------------------------------------------
# 【2026-10-06 A1】逐轮中间保存
#
# 为什么要中间保存：改动前 `wb.Save` 只在 `_run_rounds` 循环**结束之后**执行，
# 于是 K=365 时几百轮追加全部只存在于 WPS 内存里。运行期间一旦 WPS 崩溃 /
# 被杀 / 断电，整轮成果全丢，而 backups/ 里只有运行前那一版 —— 用户看到的
# 是"跑了一晚上，什么都没留下"。落盘从"结束时一次"变成"过程中周期性"，
# 是唯一能把崩溃损失从"全部"压到"最近一个间隔"的手段。
#
# 两个触发条件取"先到者"，缺一不可：
#   · 每 N 轮：轮数少但每轮很慢时（dialog 导出 19.8s/份），只按时间会隔太久；
#   · 每 T 秒：轮数多但每轮很快时，只按轮数会隔太久。
# 二者都由 should_intermediate_save() 这一纯函数判定，便于穷举守卫。
# ---------------------------------------------------------------------------
INTERMEDIATE_SAVE_EVERY_ROUNDS = 10
INTERMEDIATE_SAVE_EVERY_SECONDS = 300.0


def should_intermediate_save(done_rounds: int, last_saved_round: int,
                             elapsed_since_save: float,
                             every_rounds: int = INTERMEDIATE_SAVE_EVERY_ROUNDS,
                             every_seconds: float = INTERMEDIATE_SAVE_EVERY_SECONDS) -> bool:
    """是否该做一次中间保存（**纯函数**：无 IO、无 COM，可穷举）。

    判定口径（谁先到谁触发）：
      · 轮次间隔 = ``done_rounds - last_saved_round >= every_rounds``
      · 时间间隔 = ``elapsed_since_save >= every_seconds``

    非法输入一律**不触发**（回落 False）：保存是副作用，宁可少存也不要因
    一个算错的阈值把写盘打乱（多存一次只是慢，不存才是丢数据）。
    """
    try:
        done = int(done_rounds)
        last = int(last_saved_round or 0)
        every_r = int(every_rounds)
        elapsed = float(elapsed_since_save)
    except (TypeError, ValueError, OverflowError):
        return False
    if done <= 0 or every_r <= 0:
        return False
    if elapsed < 0:
        elapsed = 0.0
    return (done - last) >= every_r or elapsed >= float(every_seconds)


def _maybe_intermediate_save(ctx) -> bool:
    """在逐轮循环内做一次中间落盘；返回是否真的落盘了。

    纪律（每条都对应一种真实丢数据的方式）：
      · **绝不抛错、绝不中止运行**。中间保存失败只告警并熔断本轮运行的后续中间保存
        （``intermediate_save_off``）—— 末尾保存块仍会照常执行，真正的主路径不受影响。
        熔断而非重试：连续失败说明环境有问题（磁盘满/文件被外部锁住），每轮重试
        只会把失败刷屏并拖慢运行，不如一次说清。
      · **写前照旧备份**（复用 ``_backup_template_before_write``，与末尾保存同一套
        受管备份池）。中间落盘同样会覆盖磁盘上的文件，必须有回滚点。
      · **成功后刷新磁盘快照基线**。否则收尾的「外部改动校验」会拿会话起始的
        mtime/size 去比对**本函数刚写过的文件**，必然误判"被外部修改"而中止保存 ——
        这是 A1 若不处理基线就会亲手引入的新数据丢失路径。
    """
    if ctx.intermediate_save_off:
        return False
    done = int(ctx.result.rounds_done or 0)
    last = int(ctx.rounds_saved or 0)
    elapsed = time.time() - float(ctx.last_save_at if ctx.last_save_at else time.time())
    if not should_intermediate_save(done, last, elapsed):
        return False
    try:
        bk = _backup_template_before_write(ctx.template_path)
        if bk:
            app_logger.info("  [中间落盘] 写前自动备份：%s" % bk)
        else:
            # 【2026-12-11 · F1-5′】与收尾保存同口径进结果对象；循环里每轮都会走到
            # ⇒ 必须去重（否则摘要里重复 N 条同一告警）。
            _msg = "写前自动备份失败（不影响本次落盘）"
            app_logger.info("  [中间落盘] %s" % _msg)    # 保留 stdout（Web 实时日志要能看到）
            _disk_log("! [中间落盘] %s\n" % _msg)
            if ctx.result is not None and _msg not in ctx.result.backup_warnings:
                ctx.result.backup_warnings.append(_msg)
        # 【2026-12-25 审查轮】运行期 SILENT_MODE 被强制为 "true"；中间落盘会把 true
        # 写进用户文件（崩溃/最终保存中止后用户后续手动运行也永久静默）。落盘前暂还原
        # 用户原值（运行期补建的键整行置空），落盘后立刻恢复运行期 true（后续轮仍静默）。
        _si_row = getattr(ctx, "_silent_row", None)
        _si_orig = getattr(ctx, "_silent_orig", None)
        _si_created = bool(getattr(ctx, "_silent_created", False))
        if _si_row is not None:
            if _si_created:
                ctx.cfg_sheet.Cells(_si_row, 1).Value2 = ""
                ctx.cfg_sheet.Cells(_si_row, 2).Value2 = ""
            else:
                ctx.cfg_sheet.Cells(_si_row, 2).Value2 = (
                    _si_orig if _si_orig is not None else "")
        try:
            _safe_com_op(ctx.wb.Save, main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
        finally:
            if _si_row is not None:
                if _si_created:
                    ctx.cfg_sheet.Cells(_si_row, 1).Value2 = "SILENT_MODE"
                ctx.cfg_sheet.Cells(_si_row, 2).Value2 = "true"
        ctx.rounds_saved = done
        ctx.last_save_at = time.time()
        _refresh_disk_baseline(ctx)
        app_logger.info("  [中间落盘] 已保存到第 %d 轮（共 %d 轮）；此前各轮数据已在磁盘上。"
              % (done, ctx.rounds))
        if ctx.progress_cb:
            # 把「真实落盘进度」透给界面：进度事件此前只反映内存进度，
            # 崩溃后用户会以为"跑到 80% 就有 80% 的数据在盘上"——那是不成立的。
            try:
                ctx.progress_cb(done, ctx.rounds,
                                "第 %d/%d 轮完成（已落盘至第 %d 轮）"
                                % (done, ctx.rounds, done))
            except Exception as e:
                app_logger.info("! 进度回调失败（落盘信息可能未显示，不影响执行结果）：%r" % (e,))
        return True
    except Exception as e:
        ctx.intermediate_save_off = True
        app_logger.info("! 中间落盘失败（已熔断本次运行后续的中间保存，末尾保存仍会执行）：%s" % e)
        app_logger.info("  若此刻 WPS 崩溃/断电，本轮之后的数据将无法恢复——建议先手动保存汇总表。")
        return False


def _refresh_disk_baseline(ctx) -> None:
    """把 ctx 上的磁盘快照基线刷新为"当前磁盘状态"（中间保存成功后调用）。

    基线放在 ctx 而非 run_core 局部：中间保存与收尾保存必须共用同一份基线，
    否则收尾会拿会话起始值去比对自己刚写的文件（误判外部改动 → 中止保存）。
    """
    try:
        ctx.tpl_mtime0 = os.path.getmtime(ctx.template_path)
        ctx.tpl_size0 = os.path.getsize(ctx.template_path)
    except OSError as exc:
        # 2026-10-15（S14 留痕）：原先静默 pass——基线刷新失败会让后续
        # 「保存前外部改动校验」拿陈旧/空基线比对，误判外部改动 → 中止保存；
        # 无留痕时该误判无法归因。print 后保持原有语义（基线维持旧值）。
        app_logger.info(f"! 磁盘基线刷新失败（{ctx.template_path}）：{exc!r}"
              f"——外部改动校验可能误判，请留意保存告警")
