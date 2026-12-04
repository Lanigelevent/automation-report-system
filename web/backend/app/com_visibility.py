# -*- coding: utf-8 -*-
"""把 COM 护栏的**降级**从"只写盘"接到**任务事件流**（路线图 S4 / 审查 F3）。

为什么单独成模块
----------------
降级原因（非普通 STA、封送失败、pywin32 缺失）产生在 ``monitor_tool.wps.com_guard``
里，而"任务事件流"是 Web 后端的概念（``engine._emit``）。让 ``com_guard`` 直接知道
Web 层等于倒转依赖方向（ADR-3）；让 ``engine`` 自己去探测 COM 单元又要把
``ctypes``/``ole32`` 的细节抄一遍（同一语义两处实现 —— 本仓明令禁止）。

⇒ 这里只做**一根线**：引擎在任务线程上 ``attach`` 一个出口，com_guard 降级时
把同一句告警送进**该任务**的事件流（按线程登记 ⇒ 并发任务不串台）。

诚实边界
--------
* 这里**不改变**降级决策本身（决策在 ``com_guard``）；本模块只负责"让它可见"。
* 出口抛异常一律吞掉：降级已经是退让，通知失败不得再炸一次业务。
"""
from __future__ import annotations

import threading
from typing import Callable

from monitor_tool.wps import com_guard

_Emit = Callable[..., None]


def attach(emit: _Emit, *, ident: int | None = None) -> int:
    """在当前（或指定）线程登记降级出口，返回**线程 ident**（注销时用它）。

    ``emit`` 的签名与 ``engine._emit`` 一致：``emit("log", level="warn", message=...)``。
    """
    tid = threading.get_ident() if ident is None else ident

    def _sink(message: str) -> None:
        emit("log", level="warn", message=message)

    com_guard.set_degrade_sink(_sink, ident=tid)
    return tid


def detach(tid: int) -> None:
    """注销该线程的出口（任务收尾必调；否则线程 ident 复用后会串到新任务）。"""
    com_guard.set_degrade_sink(None, ident=tid)


def probe_and_warn(emit: _Emit) -> str:
    """**任务起点**自检：生产线程的 COM 单元必须能支撑跨线程封送。

    为什么要在**第一次**护栏调用之前查：降级告警只在真正发生一次守卫调用时才触发，
    而"这一整轮都不可超时"这件事应当**开跑就可见**（用户看到告警还能选择等 WPS
    空闲后重跑，而不是在一次卡死后才发现没有超时保护）。

    返回单元标签（``STA`` / ``MAIN-STA`` / ``MTA`` / ``NA`` / ``UNKNOWN``）。
    只有普通 ``STA`` 才算就绪；其它一律 ``warn``（``UNKNOWN`` 也 warn：
    取不到类型就**不能**声称"没问题"）。
    """
    label = com_guard.apartment_label()
    if label == "STA":
        return label
    emit("log", level="warn",
         message=("本次任务所在线程的 COM 单元是 %s（需普通 STA）⇒ COM 调用将退回"
                  "**无超时**直调：WPS 若卡死，程序会一直等到它返回（不会自动中断）。"
                  "预期形态是「任务线程先 com_initialized() 再建 WPS 对象」；"
                  "出现本提示说明该前提不成立，请把这一条随日志一起反馈。" % label))
    return label
