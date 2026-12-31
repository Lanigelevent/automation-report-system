# -*- coding: utf-8 -*-
"""任务事件分片子系统的混入类（2026-12-30 自 store.py 抽出，A2 架构拆分）。

职责：事件桶内存缓存 + 原子分片落盘 + 去抖/终态 flush + 有界退避重试 +
``prune_event_cache`` 空闲卸载。``Store`` 继承 ``EventStoreMixin`` 并通过
``_init_event_store()`` 初始化状态；锁序（``_events_flush_lock → _lock``）与
原子替换/代际防复活语义与拆分前逐字一致，纯搬移不改行为。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .file_io import loads_strict


class _BucketPurged(Exception):
    """【P3-2 修复 2026-10-11】分片写盘途中该桶已被 ``purge_records`` 清空。

    刻意**不**继承 OSError/ValueError：调用方（``flush_pending_events`` 与
    legacy 迁移）据异常类型决定「重新标脏 + 退避重试」还是「放弃本桶」——
    被 purge 的桶数据本就该丢弃，重新标脏反而会把已清掉的记录写回内存并落盘。
    """

    def __init__(self, task_id: str) -> None:
        super().__init__(task_id)
        self.task_id = task_id


class EventStoreMixin:
    """Store 的事件分片混入（属性由 ``_init_event_store`` 初始化；锁由 Store 提供）。"""

    path: Path
    _lock: Any

    def _init_event_store(self) -> None:
        """初始化事件分片状态（由 ``Store.__init__`` 在持有 ``self._lock`` 后调用）。"""
        # ---- E1：事件分片状态（全部由 self._lock 保护）----
        self._events_dir = self.path.parent / "events"
        self._events_dir.mkdir(parents=True, exist_ok=True)
        self._events_cache: dict[str, list[dict[str, Any]]] = {}
        self._dirty_event_ids: set[str] = set()
        self._events_flush_timer: threading.Timer | None = None
        # 【2026-10-16 修复】并发 flush 串行化锁（详见 flush_pending_events 的说明）。
        # 锁序固定为 _events_flush_lock → _lock：全部调用点（Timer 到期 / 退避重试 /
        # TaskRuntime._finish）进入本函数时都不持 _lock，故不会反向嵌套。
        self._events_flush_lock = threading.Lock()
        # 【P3-1 修复 2026-10-11】落盘失败的退避重试排程（详见 EVENT_FLUSH_RETRY_*）
        self._events_retry_timer: threading.Timer | None = None
        self._events_retry_attempts = 0
        # 【P3-2 修复 2026-10-11】purge 代际号：`purge_records` 自增它，
        # `_write_events_bucket` 在 replace 前比对，从而识别「自己正在写的这个桶
        # 已被 purge 清空」。原实现 purge 在锁内删文件、_write_events_bucket 在
        # 锁外 replace，二者交错时 purge 删完、飞行中的 flush 随后把**旧内容**
        # os.replace 回磁盘 ⇒ 已清空的业务数据在磁盘上复活，且下次
        # purge_counts 会把它重新计数。
        self._events_purge_generation = 0
        # O2（2026-10-11）：桶最后访问时刻（monotonic）——空闲卸载的计时基准
        self._events_last_access: dict[str, float] = {}

    # ---------- 任务事件（供 SSE 重放；E1 后为独立分片文件） ----------
    # 2026-10-06 验收对齐：与 TaskRuntime 的进程内窗口（600）一致——store 侧若保留
    # 更少，断线跨越窗口的 SSE 重连会丢 runtime 仍持有的至多 200 条进度事件。
    MAX_EVENTS = 600
    # 去抖合并窗（秒）：窗口内多条事件只落盘一次（E1①）。1s 内的 SSE 日志突发
    # （_RunLogTee 逐行转发 print）从「每行一次全量重写」变为「每秒每任务一次小文件写」。
    # 终态不进窗口：TaskRuntime._finish 收尾时调 flush_pending_events() 立即同步落盘。
    EVENT_FLUSH_DEBOUNCE_SECONDS = 1.0
    # 【P3-1 修复 2026-10-11】落盘失败后的**有界退避重试**：磁盘满 / 杀软占用这类
    # 故障常是暂时的，原实现失败即放弃且不再标脏，任务终态后这 600 条事件永远只在
    # 内存里。重试间隔固定（无墙钟 deadline 的确定性设计），次数上限封顶防线程风暴。
    EVENT_FLUSH_RETRY_SECONDS = 5.0
    EVENT_FLUSH_RETRY_MAX = 12
    _EVENT_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")

    def _events_file(self, task_id: str) -> Path:
        """分片路径。任务 id 一律服务端生成（``t-``+hex），这里仍做白名单校验——
        分片路径由 id 拼出，绝不给调用方注入 ``../`` 的机会。"""
        if not task_id or not self._EVENT_ID_RE.fullmatch(task_id):
            raise ValueError("非法任务 id，拒绝事件分片读写：%r" % (task_id,))
        return self._events_dir / f"{task_id}.json"

    def _read_events_bucket(self, task_id: str) -> list[dict[str, Any]]:
        """读分片（锁内调用）。损坏/缺失一律空桶并留痕，绝不让历史坏文件挡住新事件。"""
        try:
            bucket = loads_strict(self._events_file(task_id).read_text(encoding="utf-8"))
            return bucket if isinstance(bucket, list) else []
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            print(f"! 事件分片读取失败（task={task_id!r}，{e}）——按空桶继续（旧分片保留在磁盘）")
            return []

    def _write_events_bucket(self, task_id: str) -> None:
        """单任务分片原子替换（只写这一桶，与主库无关）。

        ⚠ 必须先在**锁内取快照副本**再序列化：本函数的调用方 `flush_pending_events`
        在锁外逐桶写盘（否则单次 flush 会长时间持有全局锁，挡住所有请求），
        而另一线程可能正 `append_event` 同一桶——直接 json.dumps 活列表是
        「边遍历边变更」的竞态（轻则撕裂快照、重则 RuntimeError）。

        【P2-a 修复 2026-10-11】临时文件名带 **pid + 线程 ident**，不再用固定的
        ``<tid>.tmp``。原实现下两个 flush 线程可并发处理同一桶（flusher1 取走脏
        集合尚未 replace，append 又把同桶标脏并被 flusher2 取走），两者写同一个
        临时文件并并发 ``os.replace`` ⇒ 内容交错时磁盘上是**半截 JSON**，而
        ``_read_events_bucket`` 对它的处理是**静默降级为空桶**（仅一行 print），
        该任务 600 条 SSE 重放历史一次性归零且不可恢复；另一方还可能 FileNotFound。
        加唯一后缀后各写各的临时文件，replace 仍是原子覆盖，语义不变。
        """
        path = self._events_file(task_id)
        with self._lock:
            bucket = list(self._events_cache.get(task_id, []))
            generation = self._events_purge_generation
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(bucket, ensure_ascii=False, allow_nan=False),
                      encoding="utf-8")
            with self._lock:
                if generation != self._events_purge_generation:
                    # 【P3-2 修复】取快照之后发生过 purge_records ⇒ 本桶已被判"清空"，
                    # 此时落盘等于把已清掉的业务数据写回磁盘。放弃本次替换。
                    raise _BucketPurged(task_id)
                # 校验与 replace 必须同锁完成：否则 purge 可在「校验通过 → replace」之间
                # 删光分片并代际自增，随后这里的 replace 把已清空的桶复活回磁盘。
                os.replace(tmp, path)
        except BaseException:
            # 写/替换失败时不留垃圾临时文件（下次写会再生成新的唯一名）
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def append_event(self, task_id: str, ev: dict[str, Any]) -> None:
        """追加事件并**去抖落盘**（E1①）。

        事件先进进程内缓存（按任务分桶，懒加载自分片文件），标脏后交给 1s 合并窗；
        窗口到期由 daemon Timer 线程写盘。主库（store.json）自此**不含事件**。
        """
        with self._lock:
            bucket = self._events_cache.get(task_id)
            if bucket is None:
                bucket = self._read_events_bucket(task_id)
                self._events_cache[task_id] = bucket
            bucket.append(ev)
            if len(bucket) > self.MAX_EVENTS:
                del bucket[: len(bucket) - self.MAX_EVENTS]
            self._dirty_event_ids.add(task_id)
            self._events_last_access[task_id] = time.monotonic()
            if self._events_flush_timer is None:
                timer = threading.Timer(self.EVENT_FLUSH_DEBOUNCE_SECONDS,
                                        self._deferred_events_flush)
                timer.daemon = True
                self._events_flush_timer = timer
                timer.start()

    def _deferred_events_flush(self) -> None:
        """去抖窗口到期：同步写掉全部脏分片。失败留痕不重试（下次写入会再触发）。"""
        with self._lock:
            self._events_flush_timer = None
        self.flush_pending_events()

    def flush_pending_events(self) -> int:
        """立即同步落盘全部脏事件分片，返回成功写盘的分片数。

        调用方：去抖 Timer 到期（_deferred_events_flush）与 **任务终态**
        （TaskRuntime._finish 收尾时调用——终态事件绝不留在合并窗里过夜）。

        【2026-10-16 根因修复】**本函数可被并发调用**（去抖 Timer 线程与终态收尾
        可能同时进来）。原实现「取脏集合即清空 → 锁外写盘」，后到者会取到已被前者
        清空的集合而**空转返回 0**，此刻数据其实还没落盘 —— 调用方（`_finish`）
        据返回值认为「已落盘」，若进程随之退出，这至多 600 条事件静默丢失，
        E6「终态强制落盘」的承诺落空；测试侧则表现为偶发读到滞后文件（CI 假红）。
        现用 `_events_flush_lock` 把并发 flush **串行化**：后到者在前者写完之前
        不会取脏集合，故「返回即代表此前全部脏数据确已落盘」成为真语义。
        """
        with self._events_flush_lock:
            with self._lock:
                dirty = list(self._dirty_event_ids)
                self._dirty_event_ids.clear()
            written = 0
            for tid in dirty:
                try:
                    self._write_events_bucket(tid)
                    written += 1
                except _BucketPurged:
                    # 取快照后发生了 purge_records：该桶已被判"清空"，放弃写入是正确行为
                    # （既不算失败，也不重新标脏——否则等于把已清掉的记录写回磁盘）
                    continue
                except (OSError, ValueError) as e:
                    # 【P3-1 修复 2026-10-11】失败必须**重新标脏**，否则数据永远只活在内存：
                    # 原实现的注释写「后续事件/终态会再触发」，但任务已终态时
                    # ``_finish`` 已 flush 过并清脏，此后既无新事件也无新终态 ⇒ 这 600 条
                    # 事件在进程退出时静默丢失，E6「终态强制落盘」的承诺落空。
                    # 重新标脏后由有界退避重试线程兜底（磁盘满这类故障常是暂时的）。
                    print(f"! 事件分片落盘失败（task={tid!r}，{e}）——已重新标脏，进入退避重试")
                    with self._lock:
                        self._dirty_event_ids.add(tid)
                        self._schedule_events_retry_locked()
            if written:
                with self._lock:
                    # 本轮有分片成功落盘 ⇒ 之前的故障已恢复，重试计数归零
                    self._events_retry_attempts = 0
            return written

    def _schedule_events_retry_locked(self) -> None:
        """安排一次退避重试 flush（调用方须持 ``_lock``）。已在排程则不重复安排。"""
        if self._events_retry_timer is not None:
            return
        timer = threading.Timer(self.EVENT_FLUSH_RETRY_SECONDS, self._retry_events_flush)
        timer.daemon = True
        self._events_retry_timer = timer
        timer.start()

    def _retry_events_flush(self) -> None:
        """退避重试：把上次落盘失败的脏分片再写一次。连续失败达上限即停止重试，
        但**保持标脏**并在退出前由 ``flush_pending_events`` 的调用方再兜一次
        （宁可让调用方看到"未落盘"，也不静默宣告成功）。"""
        with self._lock:
            self._events_retry_timer = None
            self._events_retry_attempts += 1
            exhausted = self._events_retry_attempts >= self.EVENT_FLUSH_RETRY_MAX
        if exhausted:
            with self._lock:
                pending = len(self._dirty_event_ids)
            print(f"! 事件分片退避重试已达 {self.EVENT_FLUSH_RETRY_MAX} 次仍未成功"
                  f"（{pending} 个分片待落盘）——停止自动重试，数据仍在内存，"
                  "请检查磁盘空间/权限后重启服务")
            return
        self.flush_pending_events()
        with self._lock:
            if self._dirty_event_ids and not exhausted:
                self._schedule_events_retry_locked()

    def events(self, task_id: str) -> list[dict[str, Any]]:
        """读某任务的全部事件（缓存优先，懒加载分片文件；返回深拷贝快照）。"""
        with self._lock:
            bucket = self._events_cache.get(task_id)
            if bucket is None:
                bucket = self._read_events_bucket(task_id)
                self._events_cache[task_id] = bucket
            self._events_last_access[task_id] = time.monotonic()
            return json.loads(json.dumps(bucket, ensure_ascii=False))

    # ---------- O2（2026-10-11）：空闲事件桶卸载（内存卫生） ----------
    # 与 RuntimeRegistry 的终态运行时保留窗同量级：任务结束后详情页/SSE 重放
    # 还会读事件，超过空闲窗未访问的桶即可卸载——磁盘分片不动，读路径懒加载
    # 自动回装。接线点：TaskRuntime._finish（每个任务收尾时顺手清一轮）。
    EVENT_CACHE_IDLE_SECONDS = 600.0

    def prune_event_cache(self, idle_seconds: float | None = None) -> int:
        """卸载空闲超过阈值且**不脏**的事件桶，返回卸载数。纯内存卫生，绝不丢数据：
        只清缓存不清磁盘分片；脏桶（未落盘）永不清。"""
        limit = (float(idle_seconds) if idle_seconds is not None
                 else float(self.EVENT_CACHE_IDLE_SECONDS))
        now = time.monotonic()
        with self._lock:
            unloaded = 0
            for tid in list(self._events_cache.keys()):
                if tid in self._dirty_event_ids:
                    continue
                last = self._events_last_access.get(tid)
                if last is not None and (now - last) < limit:
                    continue
                self._events_cache.pop(tid, None)
                self._events_last_access.pop(tid, None)
                unloaded += 1
            return unloaded

