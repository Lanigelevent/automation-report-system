"""HTTP 层性能与缓存微调：gzip 协商压缩、静态资源缓存策略与响应安全头。

零第三方依赖：只用标准库 gzip 与 Werkzeug 的路径安全拼接。只改写响应头/响应体，
不改变任何 API 载荷、状态码或业务语义；SSE、文件下载、压缩后反而变大的响应原样放行。
"""
from __future__ import annotations

import gzip
import threading
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path
from typing import cast

from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.utils import safe_join

#: 小于该字节数的响应不压缩：省下的带宽抵不过协商与解压开销，还会给小响应加 Vary。
MIN_GZIP_BYTES = 1024
GZIP_LEVEL = 6
#: Vite 产物文件名带内容哈希 ⇒ 可长期强缓存；index.html 走 no-cache 每次校验。
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"
_COMPRESSIBLE_TYPES = frozenset({
    "application/json", "application/javascript", "application/xml",
    "application/xhtml+xml", "image/svg+xml", "application/manifest+json",
})
#: 静态文件 gzip 结果缓存（按 ETag 键控，最多 32 项/单项 2MB）：重复加载免重读+重压。
_GZIP_CACHE_MAX_ENTRIES = 32
_GZIP_CACHE_MAX_BYTES = 2 * 1024 * 1024
_gzip_cache: OrderedDict[str, bytes] = OrderedDict()
_gzip_cache_lock = threading.Lock()


def _cache_get(key: str) -> bytes | None:
    with _gzip_cache_lock:
        value = _gzip_cache.get(key)
        if value is not None:
            _gzip_cache.move_to_end(key)
        return value


def _cache_put(key: str, value: bytes) -> None:
    if len(value) > _GZIP_CACHE_MAX_BYTES:
        return
    with _gzip_cache_lock:
        _gzip_cache[key] = value
        _gzip_cache.move_to_end(key)
        while len(_gzip_cache) > _GZIP_CACHE_MAX_ENTRIES:
            _gzip_cache.popitem(last=False)


def safe_static_file(static_root: Path, asset: str) -> Path | None:
    """在 ``static_root`` 内定位静态文件；越界（``..``、绝对路径、符号链接逃逸）返回 None。"""
    joined = safe_join(str(static_root), asset)
    if not joined:
        return None
    try:
        root = static_root.resolve()
        cand = Path(joined).resolve()
        cand.relative_to(root)
    except (OSError, ValueError):
        return None
    return cand if cand.is_file() else None


def accepts_gzip(header_value: str | None) -> bool:
    """解析 ``Accept-Encoding``：显式 ``gzip`` 优先于通配 ``*``，``q=0`` 视为拒绝。"""
    explicit: float | None = None
    wildcard: float | None = None
    for raw in (header_value or "").split(","):
        parts = [p.strip() for p in raw.split(";")]
        token = parts[0].lower()
        if not token:
            continue
        q = 1.0
        for param in parts[1:]:
            if param.lower().startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
        if token == "gzip":
            explicit = q
        elif token == "*":
            wildcard = q
    chosen = explicit if explicit is not None else wildcard
    return chosen is not None and chosen > 0


def _is_compressible(content_type: str | None) -> bool:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime == "text/event-stream":
        return False
    return mime.startswith("text/") or mime in _COMPRESSIBLE_TYPES


def _add_vary(resp: Response, token: str) -> None:
    current = resp.headers.get("Vary")
    if not current:
        resp.headers["Vary"] = token
        return
    parts = [p.strip() for p in current.split(",") if p.strip()]
    if token.lower() not in {p.lower() for p in parts}:
        resp.headers["Vary"] = ", ".join([*parts, token])


def _apply_cache_policy(resp: Response, path: str, method: str) -> None:
    if (path.startswith("/assets/") and resp.status_code in (200, 304)
            and method in ("GET", "HEAD")):
        resp.headers["Cache-Control"] = ASSET_CACHE_CONTROL
        return
    if path.startswith("/api/") or path == "/healthz":
        resp.headers.setdefault("Cache-Control", "no-store")
        return
    if resp.status_code >= 400:
        resp.headers.setdefault("Cache-Control", "no-store")
    elif resp.mimetype == "text/html":
        resp.headers.setdefault("Cache-Control", "no-cache")


def _read_body(resp: Response) -> bytes:
    """取响应体；静态文件走 direct_passthrough 时先安全地读入内存（随后关闭文件句柄）。"""
    if not resp.direct_passthrough:
        return resp.get_data()
    stream = resp.response
    try:
        data = b"".join(cast(Iterable[bytes], stream))
    finally:
        close = getattr(stream, "close", None)
        if close is not None:
            close()
    resp.direct_passthrough = False
    resp.set_data(data)
    return data


def _apply_compressed(resp: Response, packed: bytes) -> None:
    resp.set_data(packed)
    resp.headers["Content-Encoding"] = "gzip"
    resp.headers["Content-Length"] = str(len(packed))
    resp.headers.pop("Accept-Ranges", None)
    etag = resp.headers.get("ETag")
    if etag and not etag.startswith("W/"):
        resp.headers["ETag"] = "W/" + etag


def _drop_stream(resp: Response) -> None:
    """命中压缩缓存时无需读取静态文件本体，直接释放 file wrapper。"""
    stream = resp.response
    close = getattr(stream, "close", None)
    if close is not None:
        close()
    resp.direct_passthrough = False


def _maybe_compress(resp: Response, method: str, accept_encoding: str | None) -> None:
    if method not in ("GET", "HEAD") or resp.status_code not in (200, 304):
        return
    if resp.headers.get("Content-Encoding") or not _is_compressible(resp.headers.get("Content-Type")):
        return
    _add_vary(resp, "Accept-Encoding")
    if resp.status_code != 200 or not accepts_gzip(accept_encoding):
        return
    try:
        declared = int(resp.headers.get("Content-Length") or -1)
    except ValueError:
        declared = -1
    if 0 <= declared < MIN_GZIP_BYTES:
        return
    etag = resp.headers.get("ETag")
    cache_key = etag if etag else None
    if cache_key:
        cached = _cache_get(cache_key)
        if cached is not None:
            if resp.direct_passthrough:
                _drop_stream(resp)
            _apply_compressed(resp, cached)
            return
    data = _read_body(resp)
    if len(data) < MIN_GZIP_BYTES:
        return
    packed = gzip.compress(data, compresslevel=GZIP_LEVEL)
    if len(packed) >= len(data):
        return
    if cache_key:
        _cache_put(cache_key, packed)
    _apply_compressed(resp, packed)


def serve_spa_asset(static_root: Path, asset: str, index_file: Path):
    """静态资源命中则直出；缺失的 /assets/* 必须 404（不能回落 HTML 冒充 JS）。

    其它未知路径回落 index.html（前端 hash 路由）；index 也不存在时返回 None
    由调用方给开发态提示。
    """
    if safe_static_file(static_root, asset) is not None:
        return send_from_directory(str(static_root), asset)
    if asset == "assets" or asset.startswith("assets/"):
        return jsonify({"ok": False, "error": {"message": "静态资源不存在", "code": 404}}), 404
    if index_file.exists():
        return send_from_directory(str(static_root), "index.html")
    return None


def register(app: Flask) -> None:
    """把响应微调挂到 app（每个 app 调用一次；按 app 隔离，不污染其它实例）。"""
    @app.after_request
    def _tune_http(resp: Response) -> Response:
        resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        _apply_cache_policy(resp, request.path, request.method)
        _maybe_compress(resp, request.method, request.headers.get("Accept-Encoding"))
        return resp
