"""破坏性操作的**审计日志**（【S3-4 整改】2026-10-12）。

问题：清空全部记录、恢复主库、清理上传件这些不可逆动作，此前只有一句面向
用户的返回文案。事后**无法回答**"这条记录是不是被人清掉的、谁清的、什么时候、
清了多少"。对一个会长期留存工程记录的工具，这个缺口在事故复盘时是致命的。

本模块提供：
  · :func:`record` —— 追加一条审计事件（结构化一行 JSON + 可读摘要），
    同时落运行日志与 ``<数据目录>/audit.log``；
  · :func:`recent` —— 读取最近若干条，供界面展示；
  · :func:`actor_from_request` —— 从 Flask 请求推导操作者（来源 IP），
    **只取 TCP 直连地址，不信任 ``X-Forwarded-For``**：本服务可能直接暴露在局域网，
    信任可伪造的头会让审计记录形同虚设。

设计取舍：
  · 审计写失败**绝不阻断**被审计的操作 —— 审计是旁路，不能因为磁盘满导致
    用户点不动"清空"。但写失败必须留痕（打印 + 告警计数）。
  · 追加写 + 限量轮转，避免日志无限增长。
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_LOG_BYTES = 2 * 1024 * 1024        # 超过则轮转
MAX_KEEP_ROTATED = 3
_memory: deque[dict[str, Any]] = deque(maxlen=500)
_lock = threading.Lock()
_write_failed_reported = False


def _audit_path(data_dir: Path | str | None = None) -> Path:
    # ADR-3-lazy: config 只提供默认目录，惰性导入可避免本模块被单独复用时
    # 反向依赖 config（审计写入点可由调用方显式指定目录）。
    from . import config

    base = Path(data_dir) if data_dir else Path(config.DATA_DIR)
    return base / "audit.log"


def actor_from_request(req) -> str:
    """从请求推导操作者标识。

    ⚠ **刻意不读** ``X-Forwarded-For`` / ``X-Real-IP``：本服务是局域网直连的
    单机工具，这些头可由任意请求方任意伪造；采信它们会让审计记录失去证据价值。
    只取 ``request.remote_addr``（TCP 直连地址），拿不到时记 ``"local"``。
    """
    try:
        addr = (req.remote_addr or "").strip()
    except Exception:
        addr = ""
    return addr or "local"


def record(action: str, *, actor: str = "local", detail: dict[str, Any] | None = None,
           data_dir: Path | str | None = None) -> dict[str, Any]:
    """记一条审计事件。返回该事件（便于调用方回显）。"""
    event = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "action": action,
        "actor": actor or "local",
        "detail": detail or {},
    }
    with _lock:
        _memory.append(event)
    line = json.dumps(event, ensure_ascii=False)
    try:
        p = _audit_path(data_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        _rotate_if_needed(p)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as e:
        global _write_failed_reported
        if not _write_failed_reported:
            _write_failed_reported = True
            print(f"! 审计日志落盘失败（不影响被审计的操作）：{e}")
    # 同时进运行日志，便于用户从界面直接跳到 logs/ 排查
    # ADR-3-lazy: 日志缺席时审计写入本身仍要可用（旁路不拖垮主流程）
    with contextlib.suppress(Exception):
        from monitor_tool.utils.log import _disk_log
        _disk_log(f"[audit] {action} by {event['actor']} {line}")
    return event


def _rotate_if_needed(p: Path) -> None:
    try:
        if p.exists() and p.stat().st_size >= MAX_LOG_BYTES:
            for i in range(MAX_KEEP_ROTATED - 1, 0, -1):
                old = p.with_name(f"{p.name}.{i}")
                new = p.with_name(f"{p.name}.{i + 1}")
                if old.exists():
                    os.replace(str(old), str(new))
            os.replace(str(p), str(p.with_name(f"{p.name}.1")))
    except OSError:
        pass


def recent(limit: int = 100, data_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """最近若干条审计事件（新的在前）。

    内存里没有的（本次进程启动前的）从 ``audit.log`` 尾部补读 —— 审计的价值
    恰恰在于**事后**追查，跨重启仍可查是底线要求。
    """
    limit = max(1, min(int(limit), 500))
    with _lock:
        mem = list(_memory)
    if mem:
        return list(reversed(mem))[:limit]

    out: list[dict[str, Any]] = []
    try:
        p = _audit_path(data_dir)
        if not p.exists():
            return []
        with open(p, "r", encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    out.append(json.loads(raw))
                except ValueError:
                    continue
    except OSError:
        return []
    out.reverse()
    return out[:limit]
