# -*- coding: utf-8 -*-
"""逐轮执行的纯/低耦合 helper（从 ``core/run_rounds.py`` 抽出的文件名/中间保存判定/刷新）。"""
from __future__ import annotations

import os
from typing import Any

from monitor_tool.core.constants import _DATE_RE
from monitor_tool.core.run_single import _drain_alerts, _update_links_to_summary
from monitor_tool.utils.applog import app_logger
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


def round_refresh_daily(ctx, idx: int, tmr, *, recalc_daily_fn) -> None:
    """联动刷新日报表（本轮新列已写入汇总表，刷新后即可取到最新）。

    **失败只降级**：日报表刷新不了不影响汇总表数据落盘，故捕获后仅告警，
    最终由保存块的"日报表是否可保存"判定统一处置。
    """
    if ctx.dwb is not None:
        try:
            _safe_com_op(ctx.dwb.Activate, main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
            ctx.hooks.sleep(0.4 * ctx.sleep_scale)
            _drain_alerts(ctx.main_hwnd, ctx.pids, ctx.hooks.sleep)
            recalc_daily_fn(ctx.app, ctx.dwb, ctx.recalc_mode)
            # 【2026-10-18】外链一致性检查：只**报告**不动作（同上理由）。
            _update_links_to_summary(ctx)
            ctx.hooks.sleep(0.8 * ctx.sleep_scale)
        except ComCallTimeout:
            # 【W0-3】WPS 无响应 ⇒ 中止整轮链（后续轮次/保存都会短路）。
            raise
        except Exception as e:
            app_logger.info("! 第 %d 轮日报表刷新异常（保存时再判定）：%s" % (idx, e))
    tmr.mark("刷新")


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
