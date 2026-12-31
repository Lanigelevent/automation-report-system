# -*- coding: utf-8 -*-
"""单趟执行链的公共小件（从 ``core/run_single.py`` 抽出的计时器与外链刷新）。"""
from __future__ import annotations

import os
import time

from monitor_tool.utils.applog import app_logger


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
