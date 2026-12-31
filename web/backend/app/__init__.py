"""Flask 应用工厂。

生产形态：``vite build`` 的产物直接落在 ``web/backend/app/static``，由本服务同源托管
（前端 ``/api`` 请求与静态资源同域，因此线上不需要任何 CORS 配置）。
开发形态：``npm run dev`` 起 Vite（5173），通过 proxy 把 ``/api`` 转发到本服务。
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_from_directory

from . import api, config, http_tuning
from .engine import RuntimeRegistry, detect_engine
from .scheduler import Scheduler
from .status_labels import is_running
from .store import Store, now_iso
from .undo import UndoQueue

__all__ = ["create_app"]

# 【2026-10-11 O1（TODO 最优冲刺轮）】全局安全响应头 + CSP。
# 为什么挂在 app 级而不是 bp：SPA 静态资源（/、/assets/*、/healthz）注册在
# app 上而非 blueprint，bp 级 after_request 覆盖不到它们——而 CSP 恰恰最要
# 紧的是 HTML 文档面。各头语义：
#   · nosniff            —— 禁 MIME 嗅探（上传件/产物下载路径的兜底）
#   · X-Frame-Options    —— 同源才可嵌入（PDF 应用内预览是同源 iframe，不受影响；
#                            外站不得套壳本工具）
#   · Referrer-Policy    —— 本机地址不外泄
#   · CSP                —— script-src 只认 self + 首屏防闪脚本（FOUC）的
#                            sha256 白名单；外站脚本/内联事件一律拦。
# ⚠ CSP 里的首屏脚本白名单 hash **不再手写**：由 ``_build_csp`` 在启动时从构建产物
#   ``static/index.html`` 的内联脚本实时算出（2026-10-16 G7）。此前是硬编码常量，
#   改内联脚本忘了重算就白屏——CSP 的自伤模式（服务端毫无报错）。自动同步后
#   **结构上不可能漂移**。守卫：test_hardening_p2::test_csp_hash_matches_built_fouc_script。
_CSP_TEMPLATE = ("default-src 'self'; "
                 "script-src 'self'{fouc}; "
                 "style-src 'self' 'unsafe-inline'; "      # React style 属性 + 外链 CSS
                 "img-src 'self' data: blob:; "            # Tailwind mask data: URI + 图标
                 "font-src 'self' data:; "
                 "connect-src 'self'; "
                 "object-src 'none'; base-uri 'self'; "
                 "frame-ancestors 'self'; form-action 'self'")

# --token 模式（LAN 暴露）下把凭证种进 cookie 的名字见 ``api.TOKEN_COOKIE``
# （放在鉴权所在处，单一源）。种/校验逻辑见下方 ``/`` 路由与 ``api._guard``。


def _build_csp(static_root: Path, *, frozen: bool | None = None) -> str:
    """组装 CSP；首屏 FOUC 内联脚本的 sha256 白名单**从 index.html 实时算出**。

    为什么不在常量里写死：内联脚本一改（哪怕只加一行注释），写死的 hash 立刻失效，
    表现为**自家脚本被 CSP 拦截 → 白屏**，而服务端毫无报错。实时计算让二者不可能漂移。

    【A-37 · WP-15（2026-12-28）】退回 `'unsafe-inline'` 只在**开发形态**允许：
    读不到 index.html / 内联脚本（纯源码开发、尚未 ``npm run build``）时页面由 Vite dev
    server 提供（会注入多处内联脚本），严格白名单无从谈起。**冻结态（exe 交付面）绝不
    回退 `'unsafe-inline'`**：交付形态只跑构建产物；读不到 index.html 说明产物缺失或
    损坏，此时保持 ``script-src 'self'``（fail-closed）—— 不能因为"读不到"而把内联放行。
    ``frozen`` 可显式注入（自检/测试用）；缺省读 ``config.FROZEN``。
    """
    if frozen is None:
        frozen = bool(getattr(config, "FROZEN", False))
    fouc = "" if frozen else " 'unsafe-inline'"
    try:
        text = (static_root / "index.html").read_text(encoding="utf-8")
    except OSError:
        return _CSP_TEMPLATE.format(fouc=fouc)
    m = re.search(r"<script>(.*?)</script>", text, re.S)
    if m:
        digest = base64.b64encode(
            hashlib.sha256(m.group(1).encode("utf-8")).digest()).decode()
        fouc = " 'sha256-%s'" % digest
    return _CSP_TEMPLATE.format(fouc=fouc)


def _converge_orphan_tasks(store: Store) -> int:
    """启动时把 store 里遗留的 queued/running 任务收敛为 failed（2026-09-25 审查 🔴#1）。

    场景：任务执行中服务被杀（关机/崩溃/强关窗口）→ 重启后任务**永久卡在 running**：
    取消返回 409（重启后内存 runtime 为空）、「生成中报表」KPI 永久虚高、进度条冻结。
    启动时装载 store 的这一刻，进程内必然没有任何运行时 —— 遗留的非终态任务都是
    **中断**而非"执行中"，如实改判并给出可操作的结论，用户重新执行即可。
    """
    n = 0
    for t in store.tasks():
        if not is_running(t.get("status") or ""):
            continue
        # force=True（E6，2026-10-11）：中断收敛是不可丢的关键转换，落盘走 fsync
        store.update_task(t["id"], {
            "status": "failed",
            "finishedAt": t.get("finishedAt") or now_iso(),
            "result": {
                "outcome": "warn",
                "fatalErr": "执行中断：服务在任务运行期间退出（可能是关机、崩溃或强关窗口）。",
                "summary": ["执行中断：服务在任务运行期间退出（可能是关机、崩溃或强关窗口）。",
                            "本次运行没有产出交付物；同一数据批次可点「重新执行」再次生成。"],
            },
        }, force=True)
        n += 1
    return n


def create_app(store_path: Path | None = None,
               wps_mode: str | None = None,
               static_dir: Path | None = None,
               demo: bool = False) -> Flask:
    """应用工厂。

    ``demo=True`` 会种入演示数据（界面走查 / 截图 / 培训用）。
    **默认 False = 真实运行，首启零业务数据** —— 见 ``Store._empty`` 的说明：
    宁可让用户看到「还没有数据批次」，也不能让他面对一堆无法分辨真假的虚构项目。
    """
    app = Flask(__name__, static_folder=None)
    app.config["JSON_AS_ASCII"] = False
    # 实例是 DefaultJSONProvider（确有 ensure_ascii 类属性）；基类 JSONProvider 的
    # 注解未标，属 Flask 存根缺口
    app.json.ensure_ascii = False  # type: ignore[attr-defined]

    # 静态根 + CSP。CSP 的 FOUC 内联脚本 hash 从产物实时算（G7），故必须在
    # after_request 注册前算出。
    static_root = Path(static_dir or config.STATIC_DIR)
    csp = _build_csp(static_root)

    # O1：全局安全响应头（CSP 语义见模块级 _CSP_TEMPLATE 的完整说明）
    @app.after_request
    def _security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Permissions-Policy",
                                "camera=(), microphone=(), geolocation=()")
        resp.headers.setdefault("Content-Security-Policy", csp)
        return resp
    # 请求体总量上限（2026-10-03）：此前无上限 —— 超限检查在上传端点**落盘之后**才做，
    # 恶意/误用的超大请求体会先被 Werkzeug 整体 spool 到临时目录再被逐文件拒绝。
    # Flask 原生闸门在解析前拦下；413 转结构化 JSON，对齐「任何异常都回结构化 JSON」约定。
    app.config["MAX_CONTENT_LENGTH"] = int(config.MAX_REQUEST_MB * 1024 * 1024)

    # 【2026-07-20 D1】一次性 bootstrap 令牌的"已用"集合（**按 app 隔离**）。
    # 配套锁：并发两个请求带同一 `?bt=` 时，「查已用 → 加入」必须同锁完成，
    # 否则两个请求都能各兑换一次（一次性语义被并发打穿）。
    app.extensions["monitor_bootstrap_used"] = set()
    app.extensions["monitor_bootstrap_lock"] = threading.Lock()

    @app.errorhandler(413)
    def _request_too_large(_e):
        return jsonify({"ok": False, "error": {
            "message": f"请求体超过大小上限（{config.MAX_REQUEST_MB:g} MB）："
                       "单文件上限 50MB，批量上传请分批。",
            "code": 413}}), 413

    store = Store(store_path, demo=demo)
    _converge_orphan_tasks(store)
    # 【W2-2】延迟删除排程（按 app 隔离）：从 store 同目录 pending_deletes.json 恢复（到期补删/未到期可撤）。
    undo = UndoQueue.for_store(store)
    ctx = {
        "store": store,
        "registry": RuntimeRegistry(),
        "engine": detect_engine(wps_mode),
        "undo": undo,
    }
    # 【W2-6 · F-2】每日计划任务调度器（按 app 隔离）。**惰性起线程**：reload 仅在
    # schedule.enabled=True 时起 daemon tick 线程 ⇒ 默认关闭零额外线程（同
    # RuntimeRegistry 惰性巡检）；到点复用 services.tasks.create_task（继承忙闸/允许根）。
    scheduler = Scheduler(ctx)
    ctx["scheduler"] = scheduler
    app.extensions["monitor"] = ctx
    scheduler.reload(store.settings())

    app.register_blueprint(api.bp)
    http_tuning.register(app)

    index_file = static_root / "index.html"

    @app.get("/")
    def _index():
        # 【G8，2026-10-16】--token 模式（LAN 暴露）下 SPA 的 fetch 无法自动带
        # X-Api-Token（它不像桌面壳那样能自设请求头）。做法：用启动时打印的带
        # **一次性** `?bt=` 链接**打开一次**，这里把凭证种成 HttpOnly cookie
        # （同源 fetch 默认 credentials=same-origin，会自动携带），随后 303 跳到
        # 无任何凭证的干净 URL —— 凭证不留在浏览器历史/日志里。
        #
        # 【2026-07-20 D1】长期 token 不得进命令行：桌面外壳的 Edge 兜底层此前是
        # `--app=…?token=<长期 token>` ⇒ 同机任意进程都能从命令行读走它 —— 那正是
        # 这个 token 要挡的东西。⇒ 命令行/URL 里只放**一次性**令牌（用掉即作废），
        # 长期 token 只走**环境变量**。
        #
        # 【2026-10-30 · 评审 P3 收口】**删掉 `?token=` 分支**：查询串里的长期凭证
        # 会原样落进浏览器历史、访问日志、代理日志与截图，且没有回收手段。
        # 唯一合法的查询串凭证是**一次性** `?bt=`（重放即失效，`_consume_bootstrap`）。
        # 判别力：`GET /?token=<正确值>` 必须 401（旧实现返回 303 + 种 cookie）。
        token = os.environ.get("MONITOR_API_TOKEN", "")
        if token and not _token_ok(request.cookies.get(api.TOKEN_COOKIE), token):
            bt = request.args.get("bt") or ""
            # 【/F2】桌面外壳签发的引导令牌只接受**本机回环**兑换
            #   （浏览器就在本机，没有理由让局域网地址换到 cookie）。手工 `--serve`
            #   模式不设这个开关 ⇒ 局域网演示路径不受影响。
            if bt and _bootstrap_source_ok(request.remote_addr):
                with app.extensions["monitor_bootstrap_lock"]:
                    consumed = _consume_bootstrap(
                        bt, app.extensions["monitor_bootstrap_used"])
                if consumed:
                    resp = redirect("/", code=303)
                    resp.set_cookie(api.TOKEN_COOKIE, token, httponly=True,
                                    samesite="Strict", path="/")
                    return resp
            if index_file.exists():
                return _token_hint(), 401          # 未带凭证：给可照做的指引，不出白屏
        if index_file.exists():
            return send_from_directory(str(static_root), "index.html")
        return _dev_hint(), 200

    def _asset_authorized() -> bool:
        """SEC-06：token 模式下静态资源/healthz 也必须带凭证（cookie 或头）。

        否则无凭证者仍可拉 SPA 的 JS/CSS 与引擎模式信息；与「全站凭证」预期不一致。
        """
        token = os.environ.get("MONITOR_API_TOKEN", "")
        if not token:
            return True
        supplied = (request.headers.get("X-Api-Token")
                    or request.cookies.get(api.TOKEN_COOKIE))
        return _token_ok(supplied, token)

    @app.get("/<path:asset>")
    def _spa_asset(asset: str):
        # 未匹配的 /api 路径一律 404 JSON，绝不回落 HTML（2026-10-07 审查发现）：
        # 否则"方法不对"的 API 请求（如对 POST-only 端点发 GET）会拿到 200 的
        # index.html，客户端把 HTML 当 JSON 解析 → 诡异报错。
        if asset == "api" or asset.startswith("api/"):
            return jsonify({"ok": False,
                            "error": {"message": "API 路径不存在", "code": 404}}), 404
        if not _asset_authorized():
            return jsonify({"ok": False,
                            "error": {"message": "缺少或错误的 API token（访问静态资源同样需要凭证）",
                                      "code": 401}}), 401
        # 静态资源命中则直出，否则回落 index.html；缺失的 /assets/* 走 404（见 helper）。
        resp = http_tuning.serve_spa_asset(static_root, asset, index_file)
        if resp is not None:
            return resp
        return _dev_hint(), 200

    @app.get("/healthz")
    def _healthz():
        if not _asset_authorized():
            return jsonify({"ok": False,
                            "error": {"message": "缺少或错误的 API token", "code": 401}}), 401
        return jsonify({"ok": True, "engine": app.extensions["monitor"]["engine"].mode})

    return app


def _token_ok(supplied: str | None, expected: str) -> bool:
    """timing-safe 的凭证比对（与 ``api._token_matches`` 同口径，避免两处写法分叉）。"""
    if not isinstance(supplied, str) or not supplied:
        return False
    return secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


# 【2026-07-20 D1】一次性 bootstrap 令牌的**已用集合**。
# 为什么要有"一次性"：该令牌会出现在**进程命令行**（Edge 兜底层的 `--app=` URL）
# ⇒ 任何同机进程都能读到它 ⇒ 它必须是**用过即废**的，
# 否则"读命令行"就等于"拿到长期凭证"，token 的保护目的被自己破坏。
# 长期 token 只走环境变量（`MONITOR_API_TOKEN`），不进命令行、不进 URL。
def _bootstrap_source_ok(remote_addr: str | None) -> bool:
    """引导令牌的来源闸：只在 ``MONITOR_BOOTSTRAP_LOOPBACK_ONLY=1`` 时要求回环。

    为什么做成**开关**而不是一律回环：``web/backend/run.py --host 0.0.0.0 --token``
    是文档化的局域网演示路径，那条路径必须能从别的机器打开带凭据的入口；而桌面外壳
    （令牌会被放进子进程命令行的那条路径）只服务本机浏览器 ⇒ 由**签发方**决定收紧。
    未设开关 = 手工模式（行为与之前逐字一致）。
    """
    if os.environ.get("MONITOR_BOOTSTRAP_LOOPBACK_ONLY", "") != "1":
        return True
    addr = (remote_addr or "").strip()
    return addr in ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def _bootstrap_expired() -> bool:
    """引导令牌是否过期：``MONITOR_BOOTSTRAP_DEADLINE``（epoch 秒）是**绝对时刻**。

    未设时标 ⇒ 不过期（手工 ``--serve`` 模式打印的链接要能用一段时间，行为与旧版一致）；
    时标读不出来 ⇒ **当作过期**（fail-closed：读不出的东西不能被当成"还没过期"）。
    """
    raw = os.environ.get("MONITOR_BOOTSTRAP_DEADLINE", "")
    if not raw:
        return False
    try:
        return time.time() > float(raw)
    except (TypeError, ValueError):
        return True


def _consume_bootstrap(supplied: str, used: set) -> bool:
    """校验并**消费**一次性 bootstrap 令牌；成功返回 True（重复使用 ⇒ False）。

    令牌本体由桌面外壳经**环境变量** ``MONITOR_BOOTSTRAP_TOKEN`` 传入（不经命令行）。

    ⚠ "已用集合"**按 app 隔离**（``app.extensions["monitor_bootstrap_used"]``），
    不做成模块级全局：模块级会让**测试之间互相污染**（前一个用例消费掉令牌，
    后一个用例连第一次都 401 ⇒ 判据测不出差别）；而生产形态是**一个进程一个 app**
    ⇒ 按 app 隔离与按进程隔离**语义相同**。

    【/F2】再加一道**到期**闸（见 :func:`_bootstrap_expired`）：外壳签发时
    打上 60s 时标 ⇒ 即使令牌被同机进程从命令行读走，也只在很短窗口内可兑换。
    """
    expected = os.environ.get("MONITOR_BOOTSTRAP_TOKEN", "")
    if not expected or not supplied:
        return False
    if _bootstrap_expired():
        return False          # 过期：与"错令牌"同一条出口（不给"快过期了"这类可用信号）
    if not _token_ok(supplied, expected):
        return False
    if supplied in used:
        return False          # 重放：已用过 ⇒ 作废
    used.add(supplied)
    return True


def _token_hint() -> str:
    """--token 模式下未带凭证时的落地页：说明怎么拿到带**一次性**凭证的链接。"""
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<title>需要访问凭证</title></head>"
        "<body style=\"font-family:system-ui;padding:40px;line-height:1.7\">"
        "<h2>需要访问凭证（本服务启用了 --token）</h2>"
        "<p>请用**启动时终端打印的那条带 <code>?bt=</code> 的完整链接**打开本页"
        "（打开一次即可——凭证会写入本机 HttpOnly cookie，之后正常访问）。</p>"
        "<p>该链接是**一次性**的：已经打开过、或换了浏览器，请重启服务后使用"
        "新打印的链接。<b>不再支持</b>把长期 token 直接拼进网址"
        "（它会留在浏览器历史与访问日志里）。</p>"
        "<p>接口自检：<a href='/api/health'>/api/health</a>（同样需要凭证："
        "<code>X-Api-Token</code> 头或 cookie）。</p>"
        "</body></html>"
    )


def _dev_hint() -> str:
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<title>前端尚未构建</title></head><body style=\"font-family:system-ui;padding:40px;line-height:1.7\">"
        "<h2>前端产物尚未构建</h2>"
        "<p>接口服务已在运行。请任选一种方式访问界面：</p>"
        "<ol><li>开发模式：<code>cd web/frontend &amp;&amp; npm run dev</code>，浏览器打开 "
        "<code>http://127.0.0.1:5173</code></li>"
        "<li>生产模式：<code>cd web/frontend &amp;&amp; npm run build</code> 后用本服务访问根路径</li></ol>"
        "<p>接口自检：<a href='/api/health'>/api/health</a> · "
        "<a href='/api/system/info'>/api/system/info</a></p>"
        "</body></html>"
    )
