"""原子文件 I/O 与严格 JSON：数据安全公共底座（供 Store 主库/事件分片/快照共用）。

- 写盘一律「同目录临时文件 + os.replace」，失败清理临时件；``force=True`` 时先 fsync。
- JSON 解析拒绝 NaN/Infinity：Python 默认接受，但它们不是合法 RFC JSON。
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any


def _reject_non_finite(token: str) -> None:
    """拒绝 NaN/Infinity 等非有限 JSON 字面量。"""
    raise ValueError("非有限数值不是合法 JSON：%s" % token)


def loads_strict(text: str) -> Any:
    """严格 JSON 解析：拒绝 NaN/Infinity（与落盘时的 allow_nan=False 同口径）。"""
    return json.loads(text, parse_constant=_reject_non_finite)


def atomic_write_json(path: Path, data: Any, *, force: bool = False) -> None:
    """原子写 JSON（UTF-8、保留缩进可读性、拒绝非有限值）。

    ``force=True`` 用于终态/清空/恢复等不可丢转换（fsync 后再替换）；常规更新不
    fsync —— 桌面工具每次写都 fsync 会拿 SSD 寿命与延迟换极低概率掉电保护。
    """
    # DEV-08：唯一临时名（旧实现固定 .tmp ⇒ 同路径并发写会互相截断/覆盖）
    tmp = path.with_name("%s.%d.%s.tmp" % (path.name, os.getpid(), uuid.uuid4().hex[:8]))
    try:
        with tmp.open("w", encoding="utf-8") as f:  # mimosa-ignore path-traversal tmp 由 path（任务实例自身的数据文件）派生，非用户输入
            f.write(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
            if force:
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def atomic_copy(src: Path, dst: Path) -> None:
    """原子拷贝：中途失败（如磁盘满）不留下截断的正式文件。"""
    tmp = dst.with_name(dst.name + ".__tmp__")
    try:
        shutil.copy2(str(src), str(tmp))
        os.replace(tmp, dst)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
