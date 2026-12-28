"""撤销队列状态文件的原子读写与异常留痕（C-7 自 undo.py 拆出）。

状态文件与 store.json 同目录（``pending_deletes.json``），写入走
``file_io.atomic_write_json``；读取用 ``loads_strict``。任何损坏/形状不合法都返回
``None`` 交给调用方「不执行任何删除」，并在失败路径落盘留痕。
"""
from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any

from .file_io import atomic_write_json, loads_strict

#: store 同目录下的待删除状态文件名（与 store.json / events/ 同级）
STATE_NAME = "pending_deletes.json"


def report_state_failure(what: str, exc: BaseException) -> None:
    """待删除状态持久化/恢复异常的可达留痕（不抛进请求线程或 Timer 线程）。"""
    line = ("! 撤销队列状态%s（%s: %s）——待删除项可能未持久化或未恢复，请检查数据目录"
            % (what, type(exc).__name__, exc))
    try:
        # ADR-3-lazy: 同 undo._report_failure，仅失败路径按需引日志模块
        from monitor_tool.utils.log import _disk_log
        _disk_log(line)
    except Exception:  # noqa: BLE001
        with contextlib.suppress(Exception):
            sys.stderr.write(line + "\n")


def save_pending(path: Path, entries: list[dict[str, Any]]) -> None:
    """原子写待删除条目；失败留痕但不抛进请求/Timer 线程。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {"schema": 1, "entries": entries}, force=True)
    except Exception as exc:  # noqa: BLE001 - 持久化失败不能阻断已受理的删除窗口
        report_state_failure("写入失败", exc)


def load_pending(path: Path) -> list[Any] | None:
    """读取待删除条目列表；文件不存在/损坏/形状不合法均返回 None（调用方不删任何数据）。"""
    try:
        raw = loads_strict(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        report_state_failure("读取失败（已忽略，不执行任何删除）", exc)
        return None
    entries = raw.get("entries") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        report_state_failure("形状不合法（已忽略，不执行任何删除）",
                             ValueError("entries 不是列表"))
        return None
    return entries
