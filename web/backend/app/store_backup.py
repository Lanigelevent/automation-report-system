# -*- coding: utf-8 -*-
"""Store 的数据完整性、滚动快照与恢复混入（2026-12-30 自 store.py 抽出，纯搬移）。

职责：损坏隔离（``.corrupt-*``）/ 滚动快照（``.snapshot-*``）/ ``store_health`` 视图 /
``restore_backup``。通过 ``StoreBackupMixin`` 混入 ``Store``；锁语义、文案与
事件缓存对齐（代际号自增防复活）逐字保留。
"""
from __future__ import annotations

import contextlib
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .file_io import atomic_copy, loads_strict
from .store_schema import _empty


class StoreBackupMixin:
    """Store 的备份/恢复/完整性视图混入（属性由 Store 提供）。"""

    path: Path
    _data: dict[str, Any]
    _lock: Any
    _flush: Any
    _read_cache: dict[str, str]
    PURGE_KEYS: tuple[str, ...]
    _events_cache: dict[str, list[dict[str, Any]]]
    _events_dir: Path
    _dirty_event_ids: set[str]
    _events_last_access: dict[str, float]
    _events_purge_generation: int
    _last_corrupt_backup: Path | None

    # ---------- S3-3：损坏隔离 + 可达备份 + 滚动快照 ----------

    #: 保留的历史快照份数（每次"低频高影响"写盘后滚动留存）
    SNAPSHOT_KEEP = 5
    #: 快照文件名前缀片段（拼成 ``<store>.snapshot-<ts>.json``）。
    #: ⚠ **不要**在这里带前导点：各处都是 ``f"{stem}.{SNAPSHOT_PREFIX}…"`` 拼接，
    #: 带了就会拼出 ``store..snapshot-…`` 的双点文件名。
    SNAPSHOT_PREFIX = "snapshot-"

    def _disk_log(self, msg: str) -> None:
        """把 store 的**数据完整性事件**同时落盘到运行日志。

        为什么不能只 ``print``：exe 打包后 stdout → devnull（见 desktop_shell
        ``_install_stdio_guard``），print 的内容在用户侧**不可达**。而"数据曾损坏
        并被隔离"恰恰是最需要事后能查到的信息之一。
        """
        line = f"[store] {msg}"
        print(line)
        # 日志系统不可用不能连带影响主流程（数据完整性优先）
        with contextlib.suppress(Exception):
            # ADR-3-lazy: 日志缺席时隔离/快照流程照常
            from monitor_tool.utils.log import _disk_log as _to_disk
            _to_disk(line)

    def _quarantine_corrupt(self, err: Exception) -> None:
        """把损坏的主库改名隔离成 ``.corrupt-*``，并把**位置**告知用户。

        改名而非删除：现场字节仍在，可人工抢救，也让 :meth:`store_health` /
        :meth:`restore_backup` 有东西可指。
        """
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{self.path.suffix}")
        # 同秒内二次损坏时不要覆盖上一份现场（Path.replace 会覆盖 → 丢证据）
        n = 1
        while bak.exists():
            bak = self.path.with_name(
                f"{self.path.stem}.corrupt-{stamp}-{n}{self.path.suffix}")
            n += 1
        try:
            self.path.replace(bak)
        except OSError as e:
            # 2026-10-04 R1 留痕：备份失败用户必须知道（原现场数据已不可读且未留档）
            self._disk_log(f"⚠ 损坏 store 的隔离备份失败（{e}）——损坏文件仍留在 "
                           f"{self.path.name}，下次写盘会被新库覆盖；如需抢救请立即"
                           f"停止使用并手工复制该文件。")
            return
        self._last_corrupt_backup = bak
        self._disk_log(
            f"⚠ 主库 {self.path.name} 已损坏（{type(err).__name__}: {err}），"
            f"已隔离为 {bak.name}，并以空库继续运行。"
            f"如该库存有业务记录，请到「系统信息 → 数据完整性」查看隔离文件并恢复；"
            f"在此之前请勿清空记录，否则现场无法找回。")

    @staticmethod
    def _safe_size(p) -> int:
        """文件字节数；文件在 ``stat`` 前被移走/改名时返回 0 而不是抛异常。

        【2026-10-15 S13】原先写的是 ``p.stat().st_size if p.exists() else 0``：
        ``exists()`` 与 ``stat()`` 之间存在 TOCTOU 窗口（外层还套了把 ``glob``
        结果物化成 list 的动作），文件在窗口内消失即抛 ``FileNotFoundError`` →
        「系统信息 → 数据完整性」整页 500，而页面本就是为了**排障**存在的——
        越需要它时越打不开。故判据只留 ``stat()`` 的异常这一道。
        """
        try:
            return p.stat().st_size
        except OSError:
            return 0

    def store_health(self) -> dict[str, Any]:
        """数据完整性视图：隔离备份清单 + 滚动快照清单 + 当前库概况。

        这是让备份**可达**的关键——原先 ``.corrupt-*`` 只存在于文件系统里，
        用户既不知道它存在，也没有界面能看到。
        """
        with self._lock:
            corrupt = sorted(self.path.parent.glob(f"{self.path.stem}.corrupt-*.json"))
            snaps = sorted(self.path.parent.glob(f"{self.path.stem}.{self.SNAPSHOT_PREFIX}*.json"))
            return {
                "storePath": str(self.path),
                "storeExists": self.path.exists(),
                "storeSize": self._safe_size(self.path),
                "counts": {k: len(self._data.get(k) or []) for k in self.PURGE_KEYS},
                "corruptBackups": [
                    {"name": p.name, "path": str(p), "size": self._safe_size(p),
                     "mtime": self._safe_mtime(p)}
                    for p in corrupt],
                "snapshots": [
                    {"name": p.name, "path": str(p), "size": self._safe_size(p),
                     "mtime": self._safe_mtime(p)}
                    for p in snaps],
                "lastCorruptBackup": getattr(self, "_last_corrupt_backup", None) and
                str(self._last_corrupt_backup),
            }

    @staticmethod
    def _safe_mtime(p) -> str:
        """mtime 的 ISO 串；文件已消失时返回空串（与 :attr:`_safe_size` 同源问题）。"""
        try:
            return datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
        except OSError:
            return ""

    def take_snapshot(self, reason: str = "") -> Path | None:
        """滚动留存一份当前主库副本（低频调用：清空记录 / 终态转换前）。

        用途：主库**能解析但内容错了**（误清空、误覆盖）时，``.corrupt-*`` 帮不上忙
        ——那份现场本身是好的、只是语义错了。这里留的是"已知良好"的历史副本。
        """
        with self._lock:
            if not self.path.exists():
                return None
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            snap = self.path.with_name(
                f"{self.path.stem}.{self.SNAPSHOT_PREFIX}{stamp}{self.path.suffix}")
            n = 1
            while snap.exists():
                snap = self.path.with_name(
                    f"{self.path.stem}.{self.SNAPSHOT_PREFIX}{stamp}-{n}{self.path.suffix}")
                n += 1
            try:
                atomic_copy(self.path, snap)
            except OSError as e:
                self._disk_log(f"⚠ 滚动快照写入失败（{e}）——本次不留存快照（主库不受影响）")
                return None
            self._prune_snapshots()
            self._disk_log(f"已留存数据快照 {snap.name}" + (f"（原因：{reason}）" if reason else ""))
            return snap

    def _prune_snapshots(self) -> None:
        """只保留最近 ``SNAPSHOT_KEEP`` 份快照，避免数据目录无限增长。"""
        snaps = sorted(self.path.parent.glob(f"{self.path.stem}.{self.SNAPSHOT_PREFIX}*.json"))
        for old in snaps[: max(0, len(snaps) - self.SNAPSHOT_KEEP)]:
            try:
                old.unlink()
            except OSError:
                pass

    def restore_backup(self, name: str) -> dict[str, Any]:
        """从隔离备份 / 快照恢复主库。**恢复前先给当前主库留快照**（可回退）。

        只接受同目录下的 ``.corrupt-*`` / ``.snapshot-*`` 文件名，拒绝任何路径
        成分（防目录穿越）：``name`` 必须是纯文件名。
        """
        with self._lock:
            if not name or os.path.basename(name) != name or any(
                    sep in name for sep in ("/", "\\", "..")):
                return {"ok": False, "error": "备份名非法（只接受纯文件名）"}
            src = self.path.parent / name
            allowed = (f"{self.path.stem}.corrupt-", f"{self.path.stem}.{self.SNAPSHOT_PREFIX}")
            if not name.startswith(allowed) or src.suffix != self.path.suffix:
                return {"ok": False, "error": "不是本工具的隔离备份/快照文件"}
            if not src.exists():
                return {"ok": False, "error": "备份文件不存在"}
            # 恢复出来的库必须能解析，否则会把坏数据写回主库
            try:
                probe = loads_strict(src.read_text(encoding="utf-8"))
                if not isinstance(probe, dict):
                    raise ValueError("顶层不是对象")
            except (OSError, ValueError) as e:
                return {"ok": False, "error": f"备份本身无法解析（{e}），已拒绝恢复"}
            self.take_snapshot(reason="恢复前自动留存")
            old_data = self._data
            # 归一化：旧快照可能缺顶层键或 settings 子键，补齐默认值后再落盘，
            # 否则恢复后 settings()/stats() 会 KeyError 500（与 _load 的补齐口径一致）。
            merged = dict(_empty())
            merged.update(probe)
            if isinstance(merged.get("settings"), dict):
                defaults = dict(_empty()["settings"])
                defaults.update(merged["settings"])
                merged["settings"] = defaults
            self._data = merged
            try:
                self._flush(force=True)
            except (OSError, ValueError, TypeError) as e:
                self._data = old_data
                self._read_cache.clear()
                self._disk_log(f"⚠ 恢复失败（{e}）——主库未被改动")
                return {"ok": False, "error": f"写入主库失败：{e}"}
            # 事件缓存与恢复后的库对齐；代际号自增让在飞的事件 flush 放弃写回旧桶
            self._events_cache.clear()
            self._dirty_event_ids.clear()
            self._events_last_access.clear()
            self._events_purge_generation += 1
            self._disk_log(f"已从 {name} 恢复主库（{len(merged)} 个顶层键），"
                           "进程内缓存已同步；重启后生效的界面状态请刷新一次。")
            return {"ok": True, "restoredFrom": name}
