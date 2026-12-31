# -*- coding: utf-8 -*-
"""TaskRuntime 的事件流 / SSE 名额 / 心跳超时方法（从 ``app/engine.py`` 抽出的混入）。"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, cast

from .engine_log import _TEE
from .store import now_iso


class RuntimeEventMixin:
    """事件发布/订阅、SSE 计数与心跳超时巡检（依赖宿主类提供事件与心跳状态字段）。"""

    store: Any
    task: dict[str, Any]
    task_id: str
    _cv: Any
    _seq: int
    _events: list[dict[str, Any]]
    _finished: bool
    _sse_count: int
    _hb_lock: Any
    _started_at: float
    _last_heartbeat: float
    _last_progress_at: float
    _timed_out: bool
    _timeout_reason: str | None
    _timeout_message: str
    _hb_stop: Any
    _cancelled: Any
    _thread: Any
    _run: Any
    _heartbeat_loop: Any
    _hb_route_tid: int | None
    MAX_CONCURRENT_SSE: int
    MAX_GLOBAL_SSE: int
    _sse_global_lock: Any
    _sse_global_count: int

    def _emit(self, kind: str, **payload: Any) -> None:
        with self._cv:
            self._seq += 1
            ev = {"seq": self._seq, "kind": kind, "at": now_iso(), **payload}
            self._events.append(ev)
            if len(self._events) > 600:
                del self._events[:200]
            self._cv.notify_all()
        self.store.append_event(self.task_id, ev)

    def events_since(self, since: int, timeout: float = 15.0) -> list[dict[str, Any]]:
        """等待直到有新事件或超时。超时返回空列表，用于发送心跳保活。

        等待与过滤都以 **seq** 为判据（seq 单调递增、不受裁剪影响）：
        ``_seq > since`` 即存在订阅者未见的新事件。

        ⚠ 2026-10-05 补：**游标来自未来（``since > _seq``）必须短路**。
          此时等待条件 ``_seq <= since`` **永远成立** → 会挂满 timeout（默认 15s）
          才返回空，且每个连接白占一个线程 —— 错误/过期的 ``Last-Event-ID``、
          跨任务复用游标都会触发。判为无效游标后**不等待**，改为重放保留窗口
          全部事件，让客户端自然收敛到最新 seq。
        """
        deadline = time.time() + timeout
        with self._cv:
            if since > self._seq:
                return list(self._events)
            while self._seq <= since and not self._finished:
                remain = deadline - time.time()
                if remain <= 0:
                    break
                self._cv.wait(remain)
            return [ev for ev in self._events if ev["seq"] > since]

    @property
    def finished(self) -> bool:
        return self._finished

    def sse_acquire(self) -> bool:
        """占用一个 SSE 订阅名额。False = 已达上限（调用方应回 429）。

        先查全局上限再查本任务上限，且两者在**同一把锁**下判据+自增，
        避免"检查通过后另一线程抢先占满"导致的超发。
        """
        with type(self)._sse_global_lock:
            if type(self)._sse_global_count >= type(self).MAX_GLOBAL_SSE:
                return False
            with self._cv:
                if self._sse_count >= self.MAX_CONCURRENT_SSE:
                    return False
                self._sse_count += 1
            type(self)._sse_global_count += 1
            return True

    def sse_release(self) -> None:
        """释放一个订阅名额（流结束/断开/异常都必须调；见 tasks.py 的 finally）。

        必须与 sse_acquire 成对；重复调用会让全局计数变负并**误减其它订阅的名额**
        —— 故用 if not > 0 兜底（路由侧另有一道一次性闸门，此处是第二道）。
        """
        with type(self)._sse_global_lock:
            with self._cv:
                self._sse_count = max(0, self._sse_count - 1)
            if type(self)._sse_global_count > 0:
                type(self)._sse_global_count -= 1

    # ---------- 心跳 / 超时（A2）----------
    def _note_progress(self) -> None:
        """进度推进时打点（无进展超时的计时基准）。"""
        with self._hb_lock:
            self._last_progress_at = time.time()
            self._last_heartbeat = time.time()

    def _hb_snapshot(self) -> dict[str, Any]:
        """当前遥测快照（供 /api/system/info 暴露；纯读取，不改变任何状态）。"""
        with self._hb_lock:
            now = time.time()
            return {
                "taskId": self.task_id,
                "title": self.task.get("title") or "",
                "status": (self.store.task(self.task_id) or {}).get("status") or "unknown",
                "startedAt": datetime.fromtimestamp(self._started_at).isoformat(timespec="seconds"),
                "elapsedSeconds": round(max(0.0, now - self._started_at), 1),
                "lastHeartbeatAt": datetime.fromtimestamp(
                    self._last_heartbeat).isoformat(timespec="seconds"),
                "idleSeconds": round(max(0.0, now - self._last_progress_at), 1),
                "timedOut": self._timed_out,
                "timeoutReason": self._timeout_reason,
            }

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"task-{self.task_id}", daemon=True)
        self._thread.start()

    def cancel(self) -> bool:
        """置位停止标记。返回 False 表示任务已到终态（调用方应回 409）。

        判据不只看 ``self._finished``：``_finish`` 会先把终态写进 store、再发
        终端事件，最后才置 ``_finished``——中间存在一个"事件已发完但标记未置"的
        窗口。以 **store 里的终态** 为准，才能让重复取消稳定地拿到 409。
        """
        with self._cv:
            if self._finished:
                return False
        snapshot = self.store.task(self.task_id) or {}
        if snapshot.get("status") in ("succeeded", "failed", "cancelled"):
            return False
        self._cancelled.set()
        self._emit("log", level="warn", message="已收到停止指令，将在最近的安全点结束")
        return True

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def _hb_loop_registered(self) -> None:
        """巡检线程入口：先按**本线程自己的 ident** 登记日志路由，再跑巡检，最后**自己**撤销。

        【R0-3 连带修复 2026-10-19】原实现登记/撤销的是**调用方传进来的** `tid`，
        而调用方传的是 `-(os.getpid() & 0x7FFFFFFF)`（旧 :661）——
        一个**全进程唯一、且与真实线程 ident 毫无关系**的常量。两个硬伤：

        ① **巡检日志根本路由不到任务**：`_TeeRouter.write()` 是按
           `self._routes.get(threading.get_ident())` 查的（即**当前线程的真实
           ident**，见 :336）⇒ 巡检线程的真实 ident 与 `-(pid)` 无关 ⇒
           巡检线程的 print（如「超时状态落盘失败」）**永远查不到自己的 tee**
           ⇒ 不进该任务的 SSE 事件流。本函数的 docstring 原本就写着
           "路由必须登记到巡检线程**自己的** ident 上" —— **代码与自述相反**。
        ② **并发任务互相覆盖路由键**：`-(pid)` 对同进程的所有任务**相同**
           （演练模式允许并发，api/tasks.py 的 max_concurrent 按模式给 1 或 2）⇒
           B 的巡检线程 register 会**覆盖** A 的同键条目；B 的巡检线程结束时
           unregister 又把 A 的条目**整个删掉** ⇒ A 的巡检路由丢失。

        修法：登记与撤销都用**本线程的真实 ident**（`threading.get_ident()`）——
        它天然唯一、天然与 `write()` 的查表口径一致。
        ⚠ 注意：**只把键改成"每个任务不同"是不够的**（如加自增计数器）——
          键必须**等于** write() 用来查表的那个 ident，否则照样查不到。

        同时把真实 ident 记到 ``self._hb_route_tid``：任务主线程收尾时要能
        **兜底**撤销这条路由（否则"已结束任务的事件流仍在增长"这条不变量
        会有一条极短窗口的破口）。
        """
        my_tid = threading.get_ident()
        self._hb_route_tid = my_tid
        _TEE.register(cast(Any, self), my_tid)
        try:
            self._heartbeat_loop()
        finally:
            # ⚠ 用 unregister_owned（带所有权判定）而非无条件 unregister：
            #   本线程退出时 ident 仍归本线程，但**另一个线程**可能已用同一个
            #   ident 登记了路由（ident 会被复用）⇒ 无条件撤销会**删掉别人的路由**
            #   ⇒ 路由表变空 ⇒ 路由器被卸载 ⇒ **别人的日志凭空消失**（实测可复现）。
            _TEE.unregister_owned(cast(Any, self), my_tid)

    def _on_timeout(self, verdict: str, elapsed: float, idle: float,
                    overall: float, idle_to: float) -> str:
        """超时处置：置位 cancel + 标记失败 + 落事件。返回可读说明（已处置则非空）。

        只**置位 cancel**而不去中断 COM：与 run_core 的"安全点生效"约定一致。
        同时把 store 状态直接改成 failed —— 因为真正的卡死场景下 `_finish`
        可能永远等不到（线程还阻塞在 COM 里），若只靠 `_finish` 上报状态，
        界面就会一直显示 running，这正是本次要消灭的现象。终态两条路径都是
        failed，故并发写不会产生"状态倒退"。
        """
        with self._hb_lock:
            if self._timed_out:
                return ""
            self._timed_out = True
            self._timeout_reason = verdict
            if verdict == "overall":
                self._timeout_message = (
                    "任务整体超时：已运行 %.0f 秒，超过上限 %.0f 秒。"
                    % (elapsed, overall))
            else:
                self._timeout_message = (
                    "任务无进展超时：距最后一次进度推进已 %.0f 秒，超过上限 %.0f 秒。"
                    "通常意味着 WPS 卡在某个未关闭的对话框上。"
                    % (idle, idle_to))
            self._timeout_reason = verdict
            message = self._timeout_message
        self._emit("log", level="error", message="[超时] " + message)
        # 置位取消：任务会在下一个安全点收尾并如实报失败（不中断进行中的 COM 调用）
        self._cancelled.set()
        try:
            # force=True（E6）：超时判失败是不可丢的关键转换，落盘走 fsync
            #
            # 【R0-3 修复 2026-10-19】落 ``timeout_pending`` 而**不是**终态 ``failed``：
            # 此刻**任务线程仍阻塞在 COM 里**（宏卡在未关闭的对话框上 —— 正是超时
            # 判据针对的场景），任务**确实还没结束**。落终态会造成两处硬伤：
            #   ① 「并发占位」判据若看持久化 status（api/tasks.py 的忙碌检查），
            #      ``failed`` 不在运行态里 ⇒ **WPS 单实例名额被释放** ⇒ 第二个任务
            #      开始驱动同一份汇总表 —— 直接违反红线「勿并发驱动 WPS」。
            #      （该判据现已改为「活对象优先」，本状态是**第二道**防线：服务重启
            #      后 runtime 缺失、只能看 status 时，它仍然占位。）
            #   ② 界面显示"执行失败"，而任务其实还在收尾 ⇒ 用户据此立刻重跑，
            #      同样撞上并发驱动。
            # 等任务线程**真正退出**后，由 ``_finish`` 落终态 ``failed``。
            self.store.update_task(self.task_id, {
                "status": "timeout_pending",
                "timedOut": True,
                "timeoutReason": verdict,
                "timeoutMessage": message,
            }, force=True)
        except Exception as exc:  # noqa: BLE001  超时路径不能因落盘失败而丢失失败事实
            # ⚠ 不再静默 pass：这条 force=True 的价值**全在 fsync 成功**，
            # 而 except 会把「fsync 失败 / 磁盘满」完全吞掉 —— 界面上用户看到的是
            # 一条正常的「任务超时失败」，磁盘上却仍是 running；重启后任务复活，
            # 现象与「超时判据失效」无法区分。留痕是最低要求。
            print(f"! 超时状态落盘失败（磁盘上可能仍显示运行中，请重启后核对）：{exc}")
        self._emit("status", status="timeout_pending", timedOut=True,
                   timeoutReason=verdict, timeoutMessage=message)
        return message
