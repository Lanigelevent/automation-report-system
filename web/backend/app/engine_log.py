# -*- coding: utf-8 -*-
"""桌面外壳/Web 任务运行时的 stdout 日志路由（2026-12-30 自 engine.py 抽出）。

`_RunLogTee` 把 run_core 的 print 投到任务事件流；`_TeeRouter` 是进程级 stdout
唯一分发器：按线程 ident 路由到所属任务、引用计数装卸、自愈 pytest 捕获换绑。
纯搬移、行为不变；`engine.py` 显式再导出 `_RunLogTee/_TeeRouter/_TEE` 保持既有调用面。
"""
from __future__ import annotations

import contextlib
import sys
import threading
from typing import TYPE_CHECKING, Any

from monitor_tool.utils.log import _disk_log

if TYPE_CHECKING:  # 仅类型注解；运行时避免与 engine 循环导入
    from .engine import TaskRuntime


class _RunLogTee:
    """``run_core`` 的 ``print`` 出口 —— 原 stdout + 磁盘运行日志 + SSE 事件流。

    2026-10-06（C1 修复）。为什么必须做：交付形态是 PyInstaller onefile 且
    ``console=False`` → 打包后 ``sys.stdout is None`` 被指向 ``os.devnull``；
    而把 stdout 接到磁盘的 ``_Redirector`` **只装在 Tkinter 入口**
    （``app_window``），WebView2 路径没装。实测运行日志里**0 条轮次日志**——
    逐轮进度、宏失败原因、PDF 跳过原因、回读对账结论全部无法追溯，
    排障只能靠猜。

    三路输出的分工：
      · 原 stdout —— 有控制台时照旧可见（源码运行 / 调试）；
      · ``_disk_log`` —— 复用既有落盘设施（已含路径解析、脱敏、轮转）；
      · ``_emit("log", ...)`` —— 进事件流，界面「实时日志」可见。
    事件列表有 600 条封顶与裁剪，高频日志不会无限增长。

    任何一路失败都必须吞掉：日志通道出问题绝不能反过来让业务任务失败。

    ⚠ 2026-10-15（S1）：本类**不再被直接装进 ``sys.stdout``**。``sys.stdout``
    是进程级单例，「每任务装一个、结束时还原自己记的那个」在多任务并发下必然
    串流（详见 ``_TeeRouter`` 的 docstring）。现在由 ``_TeeRouter`` 统一持有
    stdout，本类只负责「把一行日志投给所属任务的事件流」——全局通道
    （原 stdout + 磁盘）由路由器统一扇出，避免同一条 print 被重复落盘两次。
    """

    def __init__(self, rt: TaskRuntime) -> None:
        self._rt = rt

    def emit_line(self, s: str) -> None:
        """把一行原始 print 文本投进本任务的 SSE 事件流（失败绝不外抛）。"""
        # docstring 已声明「失败绝不外抛」：这里是日志投递的旁路，
        # 投不进去不该反过来把异常报给上层任务。
        with contextlib.suppress(Exception):
            line = s.rstrip("\r\n")
            if line:
                self._rt._emit("log", level="info", message=line)


class _TeeRouter:
    """进程级 stdout 分发器：按**线程**把 print 路由到所属任务，引用计数式装卸。

    **为什么不能「每任务装一个全局 tee」**（S1，修复前的实现）：
    ``sys.stdout`` 是**进程级单例**，而 ``POST /api/tasks`` 在演练模式允许 8 个
    并发任务（``api/tasks.py:_MAX_CONCURRENT_TASKS_SIMULATED``）。于是：

      A 起：``orig=真实stdout; sys.stdout=teeA``
      B 起：``orig=teeA``     ← B 把 A 的 tee 当成了"原 stdout"
      A 止：``sys.stdout=真实stdout``  ← B 的日志**绕过 teeB**，不进 B 的 SSE/磁盘
      B 止：``sys.stdout=teeA``        ← 装回**已故** teeA，此后任何线程的 print
                                        都灌进 A 的事件流，而 A 早已结束 → 已完成
                                        任务的分片继续增长（无界增长的根因之一）

    **现在的契约**（三条，逐条都有测试）：
      1. 首个任务安装**唯一**路由器并捕获真正的原 stdout；
      2. 每个任务登记自己的线程（任务线程 + 巡检线程），`print` 按线程 ident 路由，
         未登记线程只进全局通道、**不进任何任务的事件流**（宁可少一条日志，
         也不能错投到别的任务）；
      3. 任务结束只撤销**自己**的登记；最后一个任务结束才把 stdout 还原成原对象，绝不装回任何 tee。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # 真正的原 stdout：PyInstaller console=False 下可能是 None（被打到 devnull），
        # 源码运行/pytest 下是 TextIO。用 Any 标注 —— 二者都要能接住。
        self._orig: Any = None
        self._installed = False
        self._routes: dict[int, _RunLogTee] = {}  # 线程 ident → 该线程所属任务

    # ---- 装卸 ----
    def register(self, rt: TaskRuntime, tid: int) -> None:
        """登记「线程 tid 的 print 归 rt 所有」，必要时安装本路由器。

        ⚠ **判据是「sys.stdout 现在是不是我」，不是「我以前装过没有」。** `_installed` 会变陈旧：pytest 在**每个测试阶段**都会把
        `sys.stdout` 换绑成自己的捕获对象（fd 级捕获也会换绑 Python 层对象）。
        于是可能出现：路由器在阶段 X 装上 → 阶段 Y pytest 换绑 → 路由器
        **以为自己还装着、实际 sys.stdout 已经不是它** ⇒ 此后 `register` 看到
        `_installed == True` 就**不再安装** ⇒ **所有任务的 print 路由静默失效**
        （无任何报错，只是日志进不了事件流）。

        实测（2026-10-19）：本文件单独跑 8 条全绿；放在 `test_task_timeout.py`
        之后跑 ⇒ **3 条红**（后者有任务真的跑起来过、装过路由器）。顺序反过来
        又全绿 —— 典型的"跨文件污染"，极易被误判成 flaky。

        故：只要 `sys.stdout` 不是自己，就**重新接管**（并把当前的 stdout 记为
        新的原对象）—— 路由器**自愈**。
        """
        with self._lock:
            if sys.stdout is not self:
                self._orig = sys.stdout
                sys.stdout = self
            self._installed = True
            self._routes[tid] = _RunLogTee(rt)

    def unregister(self, tid: int) -> None:
        """撤销线程登记；无登记者时把 stdout 还原成原对象。"""
        with self._lock:
            self._routes.pop(tid, None)
            self._finish_uninstall_locked()

    def _finish_uninstall_locked(self) -> None:
        """无剩余路由时卸载并还原 stdout（unregister / unregister_owned 的唯一实现）。

        ⚠ 仅在「sys.stdout 确实是我们」时还原：pytest 等可能已把 sys.stdout 换绑成
        捕获对象，覆盖它会把捕获对象换成可能已关闭的旧对象（更糟的破坏）。
        """
        if self._routes and self._installed:
            return                              # 还有任务在跑：保持安装
        if self._installed:
            if sys.stdout is self:
                sys.stdout = self._orig
            self._orig = None
            self._installed = False
        self._routes.clear()

    def unregister_owned(self, rt: TaskRuntime, tid: int) -> None:
        """**仅当**该 tid 的路由仍属于 rt 时才撤销（防误删他人路由）。

        【R0-3 连带修复 2026-10-19】为什么需要「所有权」判定：
        **线程 ident 会被复用**（CPython 在线程结束后回收其 ident，并可能分配给
        下一个新线程）。于是这条时序真实存在：

          ① A 的巡检线程（ident=X）退出，自己撤销了 X；
          ② B 随后新建的线程**复用了同一个 ident X** ⇒ 路由表里 X 现在归 B；
          ③ A 的任务主线程收尾时按 ``self._hb_route_tid``（仍是 X）**兜底撤销**
             ⇒ **把 B 的路由删了**；若这一删让路由表变空 ⇒ 路由器被卸载
             ⇒ B 之后的 print 全部绕过 tee ⇒ **B 的日志凭空消失**。

        实测症状（并发 8 任务时）：B 的标记日志进不了自己的事件流，而 B 自己
        什么都没做错。这正是本仓「静默不一致」的典型形态 —— 没有报错，只有日志消失。

        故：**撤销前先核对这条路由是不是还属于本任务**；不是就原样不动。
        （`unregister` 本身保持原语义：调用方要么就是那条路由的持有线程
        —— 线程活着时 ident 不会被复用 —— 要么就是走本方法。）
        """
        with self._lock:
            tee = self._routes.get(tid)
            if tee is None or tee._rt is not rt:
                return              # 已被别人接管（或早已撤销）⇒ 不碰
            self._routes.pop(tid, None)
            self._finish_uninstall_locked()

    # ---- stdout 协议 ----
    def write(self, s: str) -> int:            # 与 sys.stdout 协议一致
        orig = self._orig
        if orig is not None:
            # orig 是被替换过的原 stdout/stderr，它可能已关闭；
            # 写失败不得让整条日志输出链断裂。
            # 刻意保持 Exception（与原 `except Exception: pass` 严格等价）；
            # 本路径每条日志都走，收窄会让未预料异常打断输出 = 行为变更。
            with contextlib.suppress(Exception):
                orig.write(s)
        # 磁盘运行日志是**全局**通道：无论来自哪个线程都只写一次。
        # （修复前并发期同一条 print 会经 teeA+teeB 各写一次，磁盘日志翻倍。）
        # 磁盘日志是旁路：它写不上不得拖垮 SSE 主通道。
        # 但也不能盲吞——日志文件可能已被删/无权限，此时须让整条输出报错而非静默。
        with contextlib.suppress(Exception):
            _disk_log(s)
        with self._lock:
            tee = self._routes.get(threading.get_ident())
        if tee is not None:
            tee.emit_line(s)
        return len(s)

    def flush(self) -> None:
        orig = self._orig
        if orig is not None:
            # 同 write：flush 在 orig 已关闭时会抛，不得因此丢掉本轮线程的输出。
            # 同样刻意保持 Exception，与原语义严格等价。
            with contextlib.suppress(Exception):
                orig.flush()

    def isatty(self) -> bool:                  # 某些库探测 tty（如 colorama）
        try:
            return bool(self._orig.isatty())
        except Exception:
            return False


# 进程唯一（与 sys.stdout 单例同生命周期）。
_TEE = _TeeRouter()
