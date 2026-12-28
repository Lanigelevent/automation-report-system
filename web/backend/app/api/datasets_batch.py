"""数据批次**批量删除**域（W2-2）：延迟执行 + 撤销窗口。

为什么单独成一个模块
--------------------
本域只需「排程 / 撤销」两件事，与 ``datasets.py`` 的上传解析、列映射、
校验没有共享状态；而 ``datasets.py`` 是行数预算闸（``_verify_big_module_budget.py``）
的受管模块 ⇒ 往里面再塞 90 余行会把「只减不增」的棘轮一次性顶穿。
拆开后本模块不足 250 行（自动登记线）⇒ 先按职责边界拆，再写实现。

契约要点
--------
* 界面上的「删除」不再当场抹掉记录，而是先排一次延迟执行（默认 5 秒），
  窗口内用户可以点 toast 上的「撤销」把整批取消。
* 这是**服务端**契约：换页/刷新不会让窗口消失或提前执行；排程状态持久化在
  store 同目录 ``pending_deletes.json``（``app/undo.py``）——进程重启后未到期项
  按剩余时间恢复计时（原 token 仍可撤销），已过期项立即补执行。
* 单条 ``DELETE /datasets/<id>`` 仍保留（内部/联调与既有契约在用），界面主路径
  改走本端点 ⇒「删除类操作都有 undo」是界面口径，而不是把旧能力删掉。
* **删不掉的上传件必须留痕**（§151）：真实删除发生在 Timer 线程里、``_expire`` 丢弃返回值
  ⇒ 只回 ``fileErrors`` 字段等于没人知道；``unlink`` 失败一律经 ``_disk_log`` 落盘。
  ⚠ 留痕 ≠ 修复：这些文件已不在批次记录里、``uploads`` 维护清理（prune）看不见它们。
  另一半由 **§152** 的「无人引用的上传件」端点承担（``api/uploads_orphans.py``：按**目录**
  驱动扫描 + 显式确认后一键清理，正好覆盖 prune 认不到的那一类）⇒ **C-9 已闭合**。
"""
from __future__ import annotations

import contextlib
import secrets
import sys
from pathlib import Path

from .blueprint import bp
from .common import _ctx, _err, _inside_upload_dir, _json_body, _ok

#: 一次批量删除的条数上限：防止误勾全库后一个请求把撤销窗口变成"大批量待删"
_MAX_BATCH_DELETE = 200


def _report_purge_file_errors(file_errors: list[str]) -> None:
    """记录已删、但上传件删不掉时的**可达留痕**（§151 补，与 ``app.undo._report_failure`` 同通道）。

    ⚠ 为什么必须落磁盘日志而不是"回个字段"：本函数由 ``UndoQueue`` 的 **Timer 线程**调用，
    而 ``_expire`` **丢弃** ``execute`` 的返回值（用户早就拿到 202 了）⇒ 计数回给谁都是静默；
    exe 的 stdout 又指向 devnull（``tools/_verify_observability_reachable.py`` 拦的就是这个）。
    ⚠ 留痕**不等于**修复：这些文件已不在任何批次记录里 ⇒ ``uploads`` 维护清理看不见它们，
    另一半由 ``api/uploads_orphans.py``（§152 · 目录驱动的孤儿扫描 + 一键清理）承担
    ⇒ **C-9 已闭合**。此处只保证"失败不再是无声的"。
    """
    line = ("! 批量删除：记录已摘，但 %d 个上传件删不掉（文件被占用或权限不足）——"
            "它们已不在批次记录里、维护清理看不到，需人工处理：%s"
            % (len(file_errors), "；".join(file_errors[:5])))
    try:
        # ADR-3-lazy: 惰性导入 + 失败可兜底（与 app/undo.py::_report_failure 同口径）；
        # 导入失败本身就是这条错误路径要兜的情形 ⇒ 不进白名单。
        from monitor_tool.utils.log import _disk_log
        _disk_log(line)
    except Exception:  # noqa: BLE001 — 落盘不可用不得盖掉删除本身，也不得抛进 Timer 线程
        with contextlib.suppress(Exception):
            sys.stderr.write(line + "\n")


def _purge_datasets_now(store, ids: list[str]) -> dict:
    """窗口到期后的**真实删除**：删记录 + 清理落在上传目录内的源文件。

    上传件只删“属于本服务上传目录”的文件，判定与单条 DELETE 完全同源
    （``config.UPLOAD_DIR in p.parents``）——历史记录里的异常路径绝不误删
    用户其它目录里的文件。
    """
    removed = store.delete_datasets(ids)
    files_removed = 0
    file_errors: list[str] = []
    for ds in removed:
        sp = str(ds.get("storedPath") or "")
        try:
            p = Path(sp)
            if sp and p.is_file() and _inside_upload_dir(p):
                p.unlink()
                files_removed += 1
        except OSError as exc:
            # 删不掉不得当成"没这回事"：记下文件名与错误，出口统一留痕。
            file_errors.append("%s（%s: %s）" % (p.name, type(exc).__name__, exc))
    if file_errors:
        _report_purge_file_errors(file_errors)
    return {"deleted": [d["id"] for d in removed], "filesRemoved": files_removed,
            "fileErrors": file_errors}


@bp.post("/datasets/batch-delete")
def batch_delete_datasets():
    """批量删除（延迟执行）：窗口内可用返回的 token 撤销。"""
    ctx = _ctx()
    store, undo = ctx["store"], ctx["undo"]
    body, bad = _json_body()
    if bad:
        return bad

    raw_ids = body.get("ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return _err("ids 必填，且必须是非空数组（数据批次 id）", 400)
    ids: list[str] = []
    for item in raw_ids:
        if not isinstance(item, str) or not item.strip():
            return _err("ids 里每一项都必须是非空字符串（数据批次 id）", 400)
        if item not in ids:
            ids.append(item)
    if len(ids) > _MAX_BATCH_DELETE:
        return _err(f"一次最多删除 {_MAX_BATCH_DELETE} 个批次，请分批操作", 400)

    delay = body.get("delayMs", undo.DEFAULT_DELAY_MS)
    # bool 是 int 的子类：不显式排除的话 true 会被当成 1ms，用户意图完全变味
    if isinstance(delay, bool) or not isinstance(delay, int):
        return _err("delayMs 必须是整数（毫秒）", 400)
    if delay < 0 or delay > undo.MAX_DELAY_MS:
        return _err(f"delayMs 必须在 0~{undo.MAX_DELAY_MS} 毫秒之间", 400)

    pending = undo.pending_ids()
    valid: list[str] = []
    skipped: list[dict] = []
    for did in ids:
        if did in pending:
            skipped.append({"id": did, "reason": "已在待删除窗口内"})
        elif store.dataset(did) is None:
            skipped.append({"id": did, "reason": "批次不存在"})
        else:
            valid.append(did)
    if not valid:
        return _err("没有可删除的数据批次（可能已被删除，或已在撤销窗口内）", 404)

    token = secrets.token_urlsafe(12)
    view = undo.schedule(token, valid, delay,
                         lambda batch: _purge_datasets_now(store, batch),
                         kind="dataset")
    return _ok({**view, "skipped": skipped}), 202


@bp.post("/datasets/batch-delete/<token>/cancel")
def cancel_batch_delete(token: str):
    """撤销窗口内的批量删除。窗口已过 / token 不存在 ⇒ 410（不是静默成功）。"""
    undo = _ctx()["undo"]
    view = undo.cancel(token)
    if view is None:
        return _err("撤销窗口已结束（批次已删除或 token 不存在），请刷新列表", 410)
    return _ok({"cancelled": True, "token": view["token"], "ids": view["ids"]})
