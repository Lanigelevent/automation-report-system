# -*- coding: utf-8 -*-
"""TaskRuntime 运行时注册表（2026-12-30 自 engine.py 抽出，纯搬移）。

职责：任务对象登记/查询/删除 + 终态清扫（双条件 + 惰性巡检线程）+ 在跑遥测。
``engine.py`` 显式再导出 ``RuntimeRegistry``，调用方与测试导入路径不变。
"""
from __future__ import annotations

import contextlib
import threading
import time
from typing import TYPE_CHECKING, Any

from .engine_probe import EngineInfo
from .store import Store

if TYPE_CHECKING:
    from .engine import TaskRuntime


# --------------------------------------------------------------------------- #
# 运行时注册表：让 HTTP 请求（取消 / 订阅）能拿到正在跑的任务对象
# --------------------------------------------------------------------------- #
class RuntimeRegistry:
    """运行时注册表：让 HTTP 请求（取消 / 订阅）能拿到正在跑的任务对象。

    【2026-10-11 E2】新增**终态清扫**：原先 `drop()` 定义后全仓零调用，已结束的
    TaskRuntime（各持有最多 600 条事件 + task 字典 + 引擎信息）永久留在 `_runtimes`，
    exe 常驻形态下随历史任务数线性涨内存。清扫判据取**双条件**（缺一不清）：
      · runtime 自身已 `_finished`，且距今超过 ``FINISHED_RETENTION_SECONDS``
        （保留窗口的存在理由：SSE 订阅者在终态后还要从 runtime 重放事件——
        ``events_since`` 对 finished 的 runtime 仍能返回保留窗口内的事件；
        10 分钟足以覆盖「任务跑完后人还停在详情页看日志」的场景）；
      · store 里该任务已是终态（store 是跨重启的事实源，以它为准防「内存说
        完了、磁盘说还在跑」的错删）。
    巡检线程**惰性启动**（首次 create 时才起，且只有一个）：无任务的常态零线程；
    契约测试的 app 工厂也不会凭空多出线程。清扫失败吞掉——清扫是内存卫生，
    绝不能反过来影响请求处理。
    """

    # 清扫周期与终态保留窗（类常量便于测试 monkeypatch；不支持经环境变量下发——
    # 这两个值只影响内存卫生节奏，不值得扩配置面）
    SWEEP_INTERVAL_SECONDS = 300.0
    FINISHED_RETENTION_SECONDS = 600.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runtimes: dict[str, TaskRuntime] = {}
        self._sweeper: threading.Thread | None = None
        self._sweep_stop = threading.Event()

    def create(self, store: Store, task: dict[str, Any], engine: EngineInfo) -> TaskRuntime:
        from .engine import (  # ADR-3-lazy: engine ⇄ engine_registry 循环，create 时按需导入
            TaskRuntime,
        )

        rt = TaskRuntime(store, task, engine)
        with self._lock:
            self._runtimes[task["id"]] = rt
            # 惰性启动巡检线程：首个任务出现才开始（daemon，随进程退出）
            if self._sweeper is None:
                self._sweeper = threading.Thread(
                    target=self._sweep_loop, name="runtime-sweeper", daemon=True)
                self._sweeper.start()
        return rt

    def get(self, task_id: str) -> TaskRuntime | None:
        with self._lock:
            return self._runtimes.get(task_id)

    def drop(self, task_id: str) -> None:
        with self._lock:
            self._runtimes.pop(task_id, None)

    def sweep_finished(self, max_age_seconds: float | None = None) -> int:
        """移除「已终态且超过保留窗」的运行时，返回移除数（**纯内存卫生**）。

        判据见类 docstring。max_age_seconds 供测试收紧窗口；None 用类默认。
        逐条 try：单条判据异常（如 store 读取失败）不影响其它条目。
        """
        limit = (float(max_age_seconds) if max_age_seconds is not None
                 else float(self.FINISHED_RETENTION_SECONDS))
        now = time.monotonic()
        dropped = 0
        with self._lock:
            candidates = list(self._runtimes.items())
        for task_id, rt in candidates:
            # 单个候选判定失败只跳过它（内存卫护不影响其它任务）。
            # 【2026-10-17 修】`drop` 必须在**同一作用域内**、且只在判定全部通过后执行。
            # 原写法把 `drop` 放在 `with suppress(...)` **之后**：一旦 `store.task()`
            # 抛异常（store 读失败 / 任务记录已被清），异常被吞 ⇒ 直接落到块外
            # ⇒ **仍然 drop** —— 把一个"无法确认已终态"的运行态硬清掉，
            # 后续 SSE 订阅与 stop 请求失去落点。注释写的是"只跳过它"，行为却相反。
            with contextlib.suppress(Exception):
                if not getattr(rt, "_finished", False):
                    continue
                finished_at = getattr(rt, "_finished_at", None)
                if finished_at is None or (now - finished_at) < limit:
                    continue
                snapshot = rt.store.task(task_id) or {}
                if snapshot.get("status") not in ("succeeded", "failed", "cancelled"):
                    continue
                self.drop(task_id)
                dropped += 1
        return dropped

    def _sweep_loop(self) -> None:
        """巡检线程：周期清扫终态运行时。失败吞掉（内存卫生绝不影响业务）。"""
        while not self._sweep_stop.wait(self.SWEEP_INTERVAL_SECONDS):
            # docstring 已声明「失败吞掉（内存卫护绝不影响业务）」；
            # 扫描失败不能让该线程退出（否则永久泄漏）。
            with contextlib.suppress(Exception):
                self.sweep_finished()

    def active_telemetry(self) -> list[dict[str, Any]]:
        """在跑任务的运行时遥测（2026-10-06 A2）。

        供 `/api/system/info` 暴露「已运行时长 / 最后心跳」—— 这正是本次要补的
        可观测性缺口：改动前任务卡死时，界面上**没有任何数字**能告诉用户
        "它已经 40 分钟没动过了"。返回空列表表示当前没有在跑的任务（常态）。

        刻意**只取未结束的**：已 finished 的任务留着只会让 /system/info 随历史
        无限增长。单个任务取遥测失败不影响其它任务，故逐个吞异常。
        """
        with self._lock:
            runtimes = list(self._runtimes.values())
        out: list[dict[str, Any]] = []
        for rt in runtimes:
            if getattr(rt, "_finished", False):
                continue
            # docstring 已声明「单个任务取遥测失败不影响其它任务，故逐个吞异常」。
            with contextlib.suppress(Exception):
                out.append(rt._hb_snapshot())
        return out
