"""延迟删除排程（W2-2）：把「删除」推迟到一个可撤销窗口之后真正执行。

为什么是**服务端**排程，而不是前端 ``setTimeout``
------------------------------------------------
撤销窗口要成为一条**真实契约**（契约测试可以把它压到几十毫秒来验证），
它就不能只活在某一个页面的内存里：换页、刷新、多标签页都不该让窗口凭空消失
或提前执行。前端只负责把「已排程」如实展示给用户，并提供一个撤销按钮。

两条安全默认（比"删干净"更重要）
--------------------------------
1. **排程持久化、关闭程序后待删除仍执行**：排程状态原子落盘到 store 同目录的
   ``pending_deletes.json``（token / ids / kind / delayMs / executeAt）。进程重启时：
   未到期的条目按剩余时间恢复计时（原 token 仍可撤销）；已过期的条目立即补执行。
   若状态文件损坏/形状不合法 ⇒ **不执行任何删除**（宁可保留记录也不响应坏文件），
   并打可达留痕；不做"文件坏了就当没待删项"的静默假绿。
2. **先摘条目、再执行**：到期线程与撤销请求靠同一个锁抢占条目，谁先摘到谁赢。
   撤销晚于到期 ⇒ 410（前端据此提示「撤销窗口已结束」并刷新列表），
   绝不允许出现"界面说撤销成功、后台却已经删了"。
"""
from __future__ import annotations

import contextlib
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .undo_state import STATE_NAME, load_pending, report_state_failure, save_pending


class UndoQueue:
    """按 token 管理的延迟执行队列（当前用于数据批次的批量删除）。

    ``execute(ids)`` 在窗口到期后于 **Timer 线程**里调用，且**不持本队列的锁**
    —— 执行体可能碰磁盘（删上传件），不能阻塞撤销请求。
    """

    #: 界面默认的撤销窗口（秒级窗口是产品口径，契约测试可显式覆盖）
    DEFAULT_DELAY_MS = 5000
    #: 上限：超过一分钟就不再是"误操作撤销"，而是定时任务了（见 W2-6 的边界）
    MAX_DELAY_MS = 60_000

    def __init__(self, state_path: str | Path | None = None) -> None:
        self._lock = threading.Lock()
        self._state_path = Path(state_path) if state_path is not None else None
        # token → {ids, kind, delayMs, executeAt(epoch), timer, execute}
        self._pending: dict[str, dict[str, Any]] = {}

    # ---------- 持久化（调用方必须持 self._lock） ----------
    def _persist_locked(self) -> None:
        """把当前待执行条目原子落盘；失败留痕但不抛进请求/Timer 线程。"""
        if self._state_path is None:
            return
        entries = [
            {
                "token": e["token"],
                "ids": list(e["ids"]),
                "kind": e["kind"],
                "delayMs": e["delayMs"],
                "executeAt": e["executeAt"],
            }
            for e in self._pending.values()
        ]
        save_pending(self._state_path, entries)

    @classmethod
    def for_store(cls, store: Any) -> UndoQueue:
        """按 store 创建队列并从 ``pending_deletes.json`` 恢复（dataset 执行器懒导入）。"""
        # ADR-3-lazy: 避免 undo 与 api.datasets_batch 模块级循环导入（仅恢复时需要执行器）
        from .api.datasets_batch import _purge_datasets_now

        undo = cls(store.path.parent / STATE_NAME)
        undo.restore({"dataset": lambda ids: _purge_datasets_now(store, ids)})
        return undo

    # ---------- 排程 / 撤销 ----------
    def schedule(self, token: str, ids: list[str], delay_ms: int,
                 execute: Callable[[list[str]], Any], kind: str = "dataset") -> dict[str, Any]:
        """登记一次延迟执行，返回可下发的公开视图（不含可调用对象与 Timer）。"""
        delay_ms = max(0, int(delay_ms))
        execute_at = time.time() + delay_ms / 1000.0
        timer = threading.Timer(delay_ms / 1000.0, self._expire, args=(token,))
        timer.daemon = True
        entry = {
            "token": token,
            "ids": list(ids),
            "kind": kind,
            "delayMs": delay_ms,
            "executeAt": execute_at,
            "timer": timer,
            "execute": execute,
        }
        with self._lock:
            self._pending[token] = entry
            self._persist_locked()
        timer.start()
        return self._public(entry)

    def cancel(self, token: str) -> dict[str, Any] | None:
        """撤销一次尚未到期的执行；窗口已过 / token 不存在一律返回 ``None``。"""
        with self._lock:
            entry = self._pending.pop(token, None)
            if entry is not None:
                self._persist_locked()
        if entry is None:
            return None
        entry["timer"].cancel()
        return self._public(entry)

    def _expire(self, token: str) -> None:
        """窗口到期：原子摘除条目并落盘后在锁外执行真实删除。"""
        with self._lock:
            entry = self._pending.pop(token, None)
            if entry is not None:
                self._persist_locked()
        if entry is None:
            # 已被 cancel 抢先摘走：撤销成功，绝不补删
            return
        try:
            entry["execute"](entry["ids"])
        except Exception as exc:  # noqa: BLE001 — Timer 线程里的异常不能静默蒸发
            _report_failure(token, exc)

    def restore(self, executors: dict[str, Callable[[list[str]], Any]]) -> int:
        """启动时从持久化文件恢复待删除条目；返回恢复条数。

        未到期条目按剩余时间继续计时（保留原 token 供撤销）；已到期条目以 0 延迟
        立即补执行。损坏/形状不合法/无执行器的条目一律跳过并留痕（**不删除任何数据**）。
        """
        if self._state_path is None:
            return 0
        entries = load_pending(self._state_path)
        if entries is None:
            return 0
        now = time.time()
        restored: list[threading.Timer] = []
        with self._lock:
            for item in entries:
                if not isinstance(item, dict):
                    continue
                token = item.get("token")
                if not isinstance(token, str) or not token or token in self._pending:
                    continue
                ids = item.get("ids")
                if (not isinstance(ids, list) or not ids
                        or not all(isinstance(x, str) and x for x in ids)):
                    continue
                kind = item.get("kind")
                if not isinstance(kind, str) or not kind:
                    continue
                execute_at = item.get("executeAt")
                if isinstance(execute_at, bool) or not isinstance(execute_at, (int, float)):
                    continue
                delay_ms = item.get("delayMs")
                if isinstance(delay_ms, bool) or not isinstance(delay_ms, (int, float)):
                    continue
                execute = executors.get(kind)
                if execute is None:
                    report_state_failure("恢复失败（%s 无执行器）" % kind, ValueError(kind))
                    continue
                remaining = max(0.0, float(execute_at) - now)
                timer = threading.Timer(remaining, self._expire, args=(token,))
                timer.daemon = True
                self._pending[token] = {
                    "token": token,
                    "ids": list(ids),
                    "kind": kind,
                    "delayMs": int(max(0, delay_ms)),
                    "executeAt": float(execute_at),
                    "timer": timer,
                    "execute": execute,
                }
                restored.append(timer)
            self._persist_locked()
        for timer in restored:
            timer.start()
        return len(restored)

    # ---------- 只读视图（接口层 / 契约测试 / 诊断用） ----------
    def pending_ids(self) -> set[str]:
        """当前处于窗口内的全部 id（批量删除接口据此避免同一批次被排程两次）。"""
        with self._lock:
            out: set[str] = set()
            for entry in self._pending.values():
                out.update(entry["ids"])
            return out

    def pending(self) -> list[dict[str, Any]]:
        """当前窗口内的全部条目（公开视图，按登记顺序）。"""
        with self._lock:
            return [self._public(e) for e in self._pending.values()]

    def cancel_all(self) -> int:
        """撤销全部待执行条目（仅供进程内收尾/测试隔离），返回撤销数量。"""
        with self._lock:
            entries = list(self._pending.values())
            self._pending.clear()
            self._persist_locked()
        for entry in entries:
            entry["timer"].cancel()
        return len(entries)

    @staticmethod
    def _public(entry: dict[str, Any]) -> dict[str, Any]:
        """抹掉 Timer / 可调用对象，只留可 JSON 化的字段。"""
        return {
            "token": entry["token"],
            "ids": list(entry["ids"]),
            "kind": entry["kind"],
            "delayMs": entry["delayMs"],
            "executeAt": entry["executeAt"],
            "remainingMs": max(0, int((entry["executeAt"] - time.time()) * 1000)),
        }


def _report_failure(token: str, exc: BaseException) -> None:
    """延迟删除执行失败的**可达**留痕（Timer 线程无 app context ⇒ 直接落盘）。

    ⚠ 不能用 ``print``：本模块跑在 Flask 进程的**非任务**后台线程里，exe 的
    stdout 已指向 devnull，任务期的 stdout tee（``engine._RunLogTee``）也不覆盖
    这种线程 ⇒ print 等于静默蒸发（``tools/_verify_observability_reachable.py``
    正是拦这个）。落盘不可用再退 stderr —— 两条通道都断时也不得反过来抛进
    Timer 线程，否则「负责清理」的错误路径会把进程带崩。
    """
    line = ("! 延迟删除执行失败（token=%r，%s: %s）——记录仍在库中，可再次删除"
            % (token, type(exc).__name__, exc))
    try:
        # ADR-3-lazy: 惰性导入 + 失败可兜底（与 app/api/__init__.py::_on_error 同口径）；
        # 导入失败本身就是这条错误路径要兜的情形 ⇒ 不进白名单。
        from monitor_tool.utils.log import _disk_log
        _disk_log(line)
    except Exception:  # noqa: BLE001 — 落盘不可用不得盖掉原始失败
        with contextlib.suppress(Exception):
            sys.stderr.write(line + "\n")
