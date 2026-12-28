"""本机 HTTP 接口的 Origin/Host 归一化与同源判定。

浏览器边界只在这里定义，API 包初始化与开发 CORS 共用同一套判定，避免
「安全闸严格、CORS 仍按主机名放行」形成两套口径。
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit


def _dev_cors_enabled() -> bool:
    """是否显式放开本机 Vite 开发/预览端口（``MONITOR_DEV_CORS=1``；默认关）。

    交付形态不需要它；默认关可防「无 token / 匿名 LAN 模式下，被本机 5173/4173
    端口上的页面跨源读取 API」。本地开发联调时显式设置即可。
    """
    return (os.environ.get("MONITOR_DEV_CORS", "") or "").strip().lower() in (
        "1", "true", "on", "yes")


def _hostname_of(netloc: str) -> str:
    """从 ``Host``/``Origin`` 的 netloc 里取纯主机名（去端口、去 IPv6 括号）。"""
    if not netloc:
        return ""
    return (urlsplit("//" + netloc if "//" not in netloc else netloc).hostname
            or "").lower()


def _normalized_origin(value: str) -> tuple[str, str, int] | None:
    """把 URL 归一化为 ``(scheme, host, port)``；非法值返回 ``None``。"""
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or not host:
            return None
        port = parts.port or (443 if parts.scheme == "https" else 80)
        return parts.scheme, host, port
    except (TypeError, ValueError):
        return None


def _origin_allowed(origin: str, request_url: str) -> bool:
    """浏览器来源是否可信：同源，或本机 Vite 开发/预览端口。

    旧实现只比较主机名，``http://localhost:9999`` 与 ``https://localhost:8770``
    都会被放行；本机任意 Web 服务因此可向 API 投递 simple request。现在把
    scheme 与端口一并纳入比较，只额外允许固定的本机开发端口。
    """
    candidate = _normalized_origin(origin)
    same = _normalized_origin(request_url)
    if candidate is None or same is None:
        return False
    if candidate == same:
        return True
    if not _dev_cors_enabled():
        return False
    return (
        same[1] in {"localhost", "127.0.0.1", "::1"}
        and candidate[0] == "http"
        and candidate[1] in {"localhost", "127.0.0.1", "::1"}
        and candidate[2] in {5173, 4173}
    )
