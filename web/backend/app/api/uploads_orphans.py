"""**无人引用的上传件**（孤儿）扫描与一键清理（§152 · 维护者拍板「界面可见 + 一键清理」）。

为什么单独成模块
----------------
`api/maintenance.py` 的行数预算已顶格（373 = 实测），而本域的判据与它已有的
``POST /maintenance/uploads/prune`` **不是同一件事**，不能塞进去共用一段代码：

* ``uploads/prune``（P2-8）= 「**有记录**但已处理完毕（validated/failed 且超过 N 天）的批次，
  其上传件算原料，可清」⇒ 由记录驱动；
* 本域 = 「**已经没有记录**指向这个文件」⇒ 由目录驱动，正好补上 prune 看不见的那一类。
  两者互补、判据不同，硬合并必然出现「一个条件改了另一个跟着错」的耦合。

C-9 的来龙去脉：批量删除的真实删除发生在 ``UndoQueue`` 的 Timer 线程里，次序是**先摘记录、
后删文件**；若 ``unlink`` 失败（Windows 上文件被别的程序占用），记录已经没了 ⇒ 这个文件
既不在任何批次记录里（prune 认不到），也没人再提它。§151 已经让它**不再静默**
（失败经 ``_disk_log`` 留痕，见 ``api/datasets_batch.py``），本模块负责另一半：**让人看见并可一键清掉**。

三条安全默认（比"清干净"更重要）
--------------------------------
1. **只读扫描与删除是两个端点**：``GET`` 不删任何东西，界面先显示"N 个 / 约 xx MB"，
   删除必须显式 ``confirm: true``（与「下载 ≠ 同意安装」同一口径）。
2. **在途宽限期**：上传件在"落盘 → 解析 → 落库"这段路上**先于记录存在**（``datasets.py``
   的 ``O_CREAT|O_EXCL`` 原子占位），所以"暂时没有记录"完全可能是**正在处理**而非孤儿。
   mtime 距今不足 ``ORPHAN_GRACE_SECONDS`` 的文件一律不算孤儿，只在响应里报 ``inFlight`` 计数。
3. **动手前重新判定**：``POST`` 在删每一个文件**之前**重算一次"是否仍无记录引用"
   （扫描与确认之间可能有新批次落库、或撤销窗口刚到期）；只删 ``UPLOAD_DIR`` 直接子层的
   普通文件，**不跟符号链接**、不进子目录、路径不在允许根内就跳过并计入 ``skipped``。
"""
from __future__ import annotations

import os
import time
from typing import Any

from flask import request

from .. import audit, config
from .blueprint import bp
from .common import _ctx, _err, _json_body, _ok
from .datasets_batch import _report_purge_file_errors

#: 在途宽限期（秒）：mtime 距今不足这个时长的文件**不当作孤儿**（见模块 docstring 第 2 条）。
#: 取 10 分钟：本仓最大的真实夹具解析 + 落库在秒级，10 分钟已留出一个数量级的余量。
ORPHAN_GRACE_SECONDS = 600
#: 界面只列前 N 个文件名（计数与释放空间仍是全量口径；列全量只会淹没设置页）。
ORPHAN_LIST_LIMIT = 50


def _norm(path: Any) -> str:
    """把路径归一成可比较的绝对形态（大小写与分隔符都归一，Windows 判同必需）。"""
    text = str(path or "").strip()
    if not text:
        return ""
    return os.path.normcase(os.path.abspath(text))


def scan_upload_orphans(store: Any, *, now: float | None = None) -> dict[str, Any]:
    """扫描上传目录里**已无任何批次记录引用**的文件（单一判据，GET/POST 共用）。

    ``now`` 仅为可注入时钟（测试用确定性时间戳，不靠 ``sleep`` 猜宽限期）；
    返回 ``files``（按 mtime 升序、最多 ``ORPHAN_LIST_LIMIT`` 条，只给文件名不给路径）。
    """
    upload_dir = config.UPLOAD_DIR
    referenced = {_norm(ds.get("storedPath")) for ds in store.datasets()}
    referenced.discard("")
    cutoff = (time.time() if now is None else now) - ORPHAN_GRACE_SECONDS
    files: list[dict[str, Any]] = []
    in_flight = 0
    skipped = 0
    scanned = 0
    if not upload_dir.is_dir():
        return {"count": 0, "totalBytes": 0, "files": [], "inFlight": 0,
                "skipped": 0, "scanned": 0, "referencedCount": len(referenced),
                "graceSeconds": ORPHAN_GRACE_SECONDS}
    for entry in sorted(upload_dir.iterdir(), key=lambda p: p.name):
        scanned += 1
        try:
            if entry.is_symlink() or not entry.is_file():
                # 子目录 / 链接一律不碰：本域只处理上传目录直接子层的普通文件。
                skipped += 1
                continue
            stat = entry.stat()
        except OSError:
            skipped += 1
            continue
        if _norm(entry) in referenced:
            continue
        if stat.st_mtime > cutoff:
            # 可能是"正在落库"的在途件，不是孤儿（安全默认第 2 条）。
            in_flight += 1
            continue
        files.append({"name": entry.name, "size": stat.st_size,
                      "mtime": int(stat.st_mtime)})
    files.sort(key=lambda f: f["mtime"])
    return {"count": len(files), "totalBytes": sum(f["size"] for f in files),
            "files": files[:ORPHAN_LIST_LIMIT], "truncated": len(files) > ORPHAN_LIST_LIMIT,
            "inFlight": in_flight, "skipped": skipped, "scanned": scanned,
            "referencedCount": len(referenced), "graceSeconds": ORPHAN_GRACE_SECONDS}


@bp.get("/maintenance/uploads/orphans")
def maintenance_uploads_orphans():
    """**只读**：列出无人引用的上传件（数量 / 占用 / 文件名），一个字节都不删。"""
    return _ok(scan_upload_orphans(_ctx()["store"]))


@bp.post("/maintenance/uploads/orphans/clean")
def maintenance_uploads_orphans_clean():
    """删除无人引用的上传件（必须显式 ``confirm: true``；删前逐个重新判定）。

    返回 ``{"removed", "freedBytes", "failed": [...], "skipped"}``；删不掉的（仍被占用）
    **不静默**：经 ``_report_purge_file_errors`` 落运行日志，并原样回在 ``failed`` 里。
    """
    body, bad = _json_body()
    if bad:
        return bad
    if body.get("confirm") is not True:
        return _err("需要显式确认（confirm: true）后才清理上传件", 400)
    ctx = _ctx()
    store = ctx["store"]
    snapshot = scan_upload_orphans(store)
    upload_dir = config.UPLOAD_DIR
    removed, freed, failed, skipped = 0, 0, [], 0
    for item in snapshot["files"]:
        path = upload_dir / str(item["name"])
        # 删除前重新判定（扫描与确认之间可能有新记录引用它，或它已被撤销窗口删掉）。
        norm = _norm(path)
        if not norm or any(norm == _norm(ds.get("storedPath")) for ds in store.datasets()):
            skipped += 1
            continue
        try:
            if path.is_symlink() or not path.is_file():
                skipped += 1
                continue
            size = path.stat().st_size
            path.unlink()
            removed += 1
            freed += size
        except OSError as exc:
            failed.append("%s（%s: %s）" % (path.name, type(exc).__name__, exc))
    if failed:
        _report_purge_file_errors(failed)
    audit.record("uploads_orphans_clean", actor=audit.actor_from_request(request),
                 detail={"removed": removed, "freedBytes": freed,
                         "failed": len(failed), "skipped": skipped})
    return _ok({"removed": removed, "freedBytes": freed, "failed": failed,
                "skipped": skipped, "wasCount": snapshot["count"]})
