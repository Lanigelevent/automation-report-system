"""任务域：列表/创建/详情/取消/SSE 进度流/产物下载。

【2026-10-30 · W2-3 · 服务层正式化】创建任务的**领域编排**已下沉到
``app/services/tasks.py``（校验顺序 / 文案 / 状态码逐字未动）；本模块只留
HTTP 形状：解析请求体 → 调服务 → 把 ``TaskCreateError.status`` 映射成状态码，
成功回 202（受理时的资源快照）。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from flask import Response, request, send_file, stream_with_context

from .. import config, pathguard
from ..engine_modes import ENGINE_SIMULATED, max_concurrent
from ..services import tasks as task_service
from ..services.tasks import TaskCreateError
from ..status_labels import is_running
from .blueprint import bp
from .common import _ctx, _err, _json_body, _ok, _paged


# --------------------------------------------------------------------------- #
# 任务
# --------------------------------------------------------------------------- #
@bp.get("/tasks")
def tasks():
    return _paged(_ctx()["store"].tasks())


@bp.post("/tasks")
def create_task():
    """受理一次任务创建（HTTP 形状层；领域编排见 ``app.services.tasks.create_task``）。

    202 semantics：回「受理时」的资源快照（queued），不回已经被后台线程推进过的状态。
    """
    body, bad = _json_body()
    if bad:
        return bad
    try:
        task = task_service.create_task(_ctx(), body)
    except TaskCreateError as exc:
        return _err(str(exc), exc.status)
    return _ok(task), 202


@bp.get("/tasks/<task_id>")
def task_detail(task_id: str):
    """任务详情。

    ``stageTimes`` 从**已落盘的事件流回放**得出，而不是只在运行期才拿得到：
    否则终态任务的时间线只剩「已完成」三个字，用户永远问不出"哪一步最慢／几点完成的"。
    """
    ctx = _ctx()
    task = ctx["store"].task(task_id)
    if not task:
        return _err(f"任务不存在：{task_id}", 404)
    from ..engine import STAGES
    task["stages"] = STAGES
    stage_times: dict[str, str] = {}
    for ev in ctx["store"].events(task_id):
        if ev.get("kind") == "stage" and ev.get("index") is not None:
            stage_times[str(ev["index"])] = ev.get("at") or ""
    task["stageTimes"] = stage_times
    return _ok(task)


@bp.post("/tasks/<task_id>/cancel")
def cancel_task(task_id: str):
    ctx = _ctx()
    task = ctx["store"].task(task_id)
    if not task:
        return _err(f"任务不存在：{task_id}", 404)
    rt = ctx["registry"].get(task_id)
    if rt is None:
        # 2026-09-25 审查：启动时会话把遗留 queued/running 收敛为 failed（见 app 工厂），
        # 正常不再出现"状态 running 但无 runtime"的组合；万一遇到（如旧数据），
        # 给出可操作的指引而不是一句让用户摸不着头脑的 409。
        if is_running(task.get("status") or ""):
            return _err("该任务的服务进程已不存在（可能服务重启过），无法停止；"
                        "请在任务详情点「重新执行」重新生成", 409)
        return _err("任务不在运行中，无法停止", 409)
    if not rt.cancel():
        return _err("任务已结束，无法再停止", 409)
    return _ok({"cancelled": True, "taskId": task_id})


# 【2026-10-30】`_SPREADSHEET_EXTS` 随创建编排一并下沉到
# ``app/services/tasks.py``；本别名保留是因为契约测试直接引用它。
#
# 【P1-3 修复】演练（simulated）模式的任务并发上限。真实 WPS 模式硬编码为 1
# （项目红线「勿并发驱动 WPS」），演练模式不碰 WPS，允许并行预演但**必须有界**：
# 每个任务 = 1 个线程 + 1 个事件分片文件，无界创建会被非回环暴露下的脚本打爆。
# 取 8 而非更小的值：模拟任务通常秒级完成，取 2 会误伤"连续点几次生成"的
# 正常用法（实测既有契约用例连建 3 个即被 409）；8 同样把线程/分片完全兜住
# ——循环 POST 至多堆到 8 个线程 + 8 个分片文件，其余一律 409。
# 2026-10-16 P1-4：改为**从注册表派生**的别名（原为硬编码 8）。保留该名字是因为
# 契约测试（test_api_contract.py:399）直接引用它；语义与
# engine_modes.ENGINE_MODES["simulated"]["max_concurrent"] 严格同源，
# 不再存在「改了一处忘另一处」的窗口。
_MAX_CONCURRENT_TASKS_SIMULATED = max_concurrent(ENGINE_SIMULATED)

# 【2026-12-25 审查轮】终态任务历史重放（rt is None）虽然写完即返回、不挂线程，但
# 每条连接仍独占一个 waitress worker 直到写完（最多 600 条事件）——慢读客户端可
# 无上限并发占满线程池。给历史重放一个独立配额（全局长连接上限 16 的一半）。
_HISTORY_SSE_MAX = 8
_HISTORY_SSE_LOCK = threading.Lock()
_HISTORY_SSE_COUNT = 0


def _history_acquire() -> bool:
    global _HISTORY_SSE_COUNT
    with _HISTORY_SSE_LOCK:
        if _HISTORY_SSE_COUNT >= _HISTORY_SSE_MAX:
            return False
        _HISTORY_SSE_COUNT += 1
        return True


def _history_release() -> None:
    global _HISTORY_SSE_COUNT
    with _HISTORY_SSE_LOCK:
        _HISTORY_SSE_COUNT = max(0, _HISTORY_SSE_COUNT - 1)


@bp.get("/tasks/<task_id>/events")
def task_events(task_id: str):
    """SSE 进度流。带 since 游标，断线重连可精确续传（store 每任务保留 600 条事件，与进程内窗口 MAX_EVENTS 同源对齐；极长任务跨越窗口的断线从保留起点续传，可能收到少量已见事件）。"""
    ctx = _ctx()
    store = ctx["store"]
    if not store.task(task_id):
        return _err(f"任务不存在：{task_id}", 404)

    try:
        since = int(request.args.get("since") or 0)
    except (TypeError, ValueError):
        # 2026-10-03：此前非数字 since 直接 500（靠全局 errorhandler 兜底）；
        # 游标是前端断线重连时原样传回的 seq，明确 400 比笼统 500 可诊断。
        return _err("since 应为整数事件游标（断线重连时原样传回最后收到的 seq）", 400)
    rt = ctx["registry"].get(task_id)
    # 【2026-10-11 E4①】同任务并发订阅上限：每个 SSE 连接独占一个线程、15s 心跳，
    # 无上限时多开详情页 / 脚本泄漏订阅会让线程数无界。超限回 429（结构化 JSON）。
    # rt 为 None（终态任务历史重放）不占名额——该路径写完历史即返回，不挂线程。
    #
    # 【P1-2 修复 2026-10-11】HEAD 请求**完全不占名额**。Flask 对 GET 路由自动注册
    # HEAD，而 werkzeug ``Response.get_app_iter`` 对 ``REQUEST_METHOD == "HEAD"``
    # 返回空可迭代器 ⇒ 下面的 ``stream()`` 生成器**从未启动** ⇒ 原先挂在生成器
    # ``finally`` 上的 ``sse_release()`` 永不执行。实测：8 次 HEAD（客户端侧看
    # 全部 status=200、体为空、毫无异常）即把该任务的 SSE 端点在整个 600s 运行
    # 时保留窗内**永久锁死在 429**，正在跑的任务详情页再也收不到进度与心跳。
    # 语义上也应当跳过：名额的用途是给「独占线程的长连接」封顶，而 HEAD 请求
    # 既不产生响应体也不挂线程，占名额没有对应的资源可约束。
    _history_slot = False
    if request.method != "HEAD":
        if rt is not None:
            if not rt.sse_acquire():
                return _err("该任务的事件流并发订阅已达上限（8）。请关闭多余的详情页后重试。", 429)
        elif not _history_acquire():
            return _err("历史事件流并发订阅已达上限（8）。请稍后重试。", 429)
        else:
            _history_slot = True

    # 名额归还必须**幂等**：下面的生成器 finally 与 Response.call_on_close 在正常
    # GET 上会先后都触发（实测 gen-finally → on-close），而 sse_release() 是
    # `max(0, n-1)` 的递减——重复归还会把**别的订阅**的名额误减回去。用一次性闸门
    # 保证无论走哪条路径、无论触发几次，实际只归还一次。
    _released = threading.Event()

    def _release_once() -> None:
        if _released.is_set():
            return
        _released.set()
        if rt is not None:
            rt.sse_release()
        elif _history_slot:
            _history_release()

    def stream():
        try:
            cursor = since
            # 【2026-12-25 审查轮】按 seq 排序后再重放：并发线程写事件分片时磁盘顺序
            # 可能倒置，而 cursor 是单调推进的（seq<=cursor 会被跳过 ⇒ 永久漏事件）。
            for ev in sorted(store.events(task_id), key=lambda e: e.get("seq", 0)):
                if ev["seq"] > cursor:
                    cursor = ev["seq"]
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            if rt is None:
                yield "event: end\ndata: {}\n\n"
                return
            while True:
                batch = rt.events_since(cursor, timeout=15.0)
                if not batch:
                    if rt.finished:
                        break
                    yield ": keep-alive\n\n"           # 心跳，防中间代理掐断长连接
                    continue
                for ev in batch:
                    cursor = ev["seq"]
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if rt.finished:
                    break
            yield "event: end\ndata: {}\n\n".format(json.dumps({"taskId": task_id, "cursor": cursor}))
        finally:
            # 流结束 / 客户端断开（GeneratorExit）/ 异常，都必须归还名额
            _release_once()

    resp = Response(stream_with_context(stream()), mimetype="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })
    # 兜底归还：生成器**从未启动**的路径（HEAD、上游 WSGI 短路、Response 构造后
    # 响应体被丢弃）不会执行上面的 finally。WSGI 规范要求服务端在结束响应时调用
    # 返回可迭代对象的 close()，werkzeug 的 get_app_iter 用
    # ``ClosingIterator(iterable, self.close)`` 挂上了它 ⇒ 真实服务器下此处会兜住；
    # test_client 不迭代响应，故测试里靠显式 close()。与 finally 叠加由上面的
    # 一次性闸门去重。
    resp.call_on_close(_release_once)
    return resp


@bp.get("/tasks/<task_id>/files/<path:name>")
def task_file_download(task_id: str, name: str):
    """按任务下载产物。

    **归属校验**：只允许下载该任务 ``files`` 列表里**登记过**的文件，且强制 basename，
    避免 ``../`` 穿越到任意外部路径。

    **文件不存在时一律 404，绝不在服务端凭空造一个文件顶上**（2026-09-17 根因整改）。
    旧实现对缺失文件写一段"占位交付物"文本再发给用户 —— 用户拿到一份名为 `.xlsm` 的
    纯文本、WPS 打不开，且他无从分辨这份"报表"是假的。宁可如实告诉他文件丢了。

    产物路径以任务登记为准（`files[].path`）：真实模式下产物可能不在本服务的
    数据目录里（例如汇总表被原地保存、PDF 落在别处），登记时已记下真实路径。
    """
    ctx = _ctx()
    task = ctx["store"].task(task_id)
    if not task:
        return _err(f"任务不存在：{task_id}", 404)

    safe = os.path.basename(name)
    entry = next((f for f in (task.get("files") or []) if f.get("name") == safe), None)
    if entry is None:
        return _err(f"该文件不属于此任务：{safe}", 404)

    # 已登记的绝对路径优先；无 path 的历史记录回落到数据目录（两者都按 basename 定位）
    raw = entry.get("path") or ""
    path = Path(raw) if raw else (config.REPORTS_DIR / safe)
    # SEC-08：下载前纵深复验允许根（防记录路径被污染后任意读本地文件）
    roots = pathguard.output_roots(ctx["store"].settings())
    resolved = pathguard.resolve_within(str(path), roots)
    if resolved is None:
        return _err("产物路径不在允许的目录内：{}\n允许的目录：{}\n"
                    "若该目录确实是交付目录，请在「设置 · 允许的目录」登记后重试。"
                    .format(path, pathguard.describe_roots(roots)), 403)
    path = resolved
    if not path.is_file():
        return _err(f"产物文件不存在（可能已被移动或删除）：{safe}\n查找位置：{path}", 404)
    # 应用内预览（客户评审 P1-4）：PDF 可请求 inline 分发——as_attachment=True 会让
    # 浏览器强制下载，iframe 预览必然空白（2026-09-25 目视审查实测抓到）。
    # 仅对 PDF 开放 inline：任务产物类型受控（xlsm/png/pdf），不给任意 HTML 内联执行面。
    inline = request.args.get("inline") == "1" and safe.lower().endswith(".pdf")
    return send_file(str(path), as_attachment=not inline, download_name=safe)

