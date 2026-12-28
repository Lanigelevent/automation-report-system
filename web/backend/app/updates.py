"""自动更新的**检查侧**：更新源配置 / 版本清单 / 版本比较（W1-2 · F-1）。

分工（两个模块，一条边界）
--------------------------
  · 本模块：读环境变量配置、拉取并校验**版本清单**、版本比较 —— 只回答
    「有没有新版 / 新版在哪 / 它的 SHA256 与签名预期是什么」；
  · ``updates_download.py``：下载、SHA256 + Authenticode **双验**、暂存与
    退出时安装。
分开的理由是风险等级：本模块只发一次 GET（有大小上限、不落盘），下载与安装
会写文件并拉起进程 —— 让「检查并提示」这条低风险半步可以单独上线、单独测试。

安全口径（S-4：更新包 SHA256 白名单 + 签名双验，缺一不装）
-----------------------------------------------------------
* 清单 URL 与安装包 URL 都必须 **HTTPS**（本地开发可显式
  ``MONITOR_UPDATE_ALLOW_HTTP=1``，**交付形态 FROZEN 永不生效**）；
* 出口一律经 ``netguard.open_guarded``，主机白名单 = 清单主机 ∪
  ``MONITOR_UPDATE_HOSTS``（安装包可放 CDN，但必须显式登记）；
* 清单里声明的 SHA256 只用于**完整性**；「是不是我们签的」由**本地**配置的
  签名指纹（``MONITOR_UPDATE_SIGNER_THUMBPRINT``）判定 —— 不能拿清单自证；
* 未配置签名指纹 ⇒ 只能「检查」，下载/安装明确禁用（fail-closed）。

未配置更新源 = 功能**关闭且如实说明**，不是错误：本工具仍可完全离线使用。
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from . import config

# —— 环境变量名（单一源；运维手册与界面提示都按这些名字写）——
ENV_MANIFEST_URL = "MONITOR_UPDATE_MANIFEST_URL"
ENV_HOSTS = "MONITOR_UPDATE_HOSTS"
ENV_SIGNER = "MONITOR_UPDATE_SIGNER_THUMBPRINT"
ENV_ALLOW_HTTP = "MONITOR_UPDATE_ALLOW_HTTP"
ENV_DIR = "MONITOR_UPDATE_DIR"

#: 版本清单大小上限（正常几 KB；10 万倍的余量已足够，超限只可能是拿错了地址）。
MANIFEST_MAX_BYTES = 256 * 1024
#: 清单拉取超时（秒）。检查是交互动作，失败要快、错误要可读。
MANIFEST_TIMEOUT = 20.0
#: 安装包大小硬上限（与清单里的 ``installer.size`` 双重把关）。
MAX_INSTALLER_BYTES = 512 * 1024 * 1024

#: 版本号：年.月.日[.HHMM]（构建号第四段区分同日多次构建）。
_VERSION_RE = re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})(?:\.(\d{1,4}))?$")
#: SHA256：64 位十六进制（大小写不敏感）。
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class UpdateError(RuntimeError):
    """可预期的更新失败（配置缺失 / 清单非法 / 上游不可达 / 校验不通过）。

    ``status`` 是给 HTTP 层的建议状态码：4xx = 配置/输入问题，502 = 上游不可达，
    422 = 完整性/签名校验不通过。调用方不需要再翻译一遍错误类型。
    """

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _truthy(value: str | None) -> bool:
    """环境变量开关的宽松解析（1/true/yes/on）。"""
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _split_hosts(raw: str) -> list[str]:
    """逗号/空白分隔的主机名列表（去空、小写、去重，保持稳定顺序）。"""
    out: list[str] = []
    for item in re.split(r"[,;\s]+", raw or ""):
        host = item.strip().lower()
        if host and host not in out:
            out.append(host)
    return out


def _split_url(url: str, *, field: str, allow_http: bool) -> tuple[str, str]:
    """校验一个 http(s) URL 并返回 ``(scheme, hostname)``。

    拒绝：非 http(s) 协议（``javascript:`` / ``file:`` / UNC）、带用户名密码、
    无主机名、以及未显式放开的 http（交付形态永不放开）。
    """
    parts = urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https"):
        raise UpdateError("%s 必须是 http(s) 地址（实际：%r）" % (field, url), 400)
    if parts.username or parts.password:
        raise UpdateError("%s 不得包含用户名/密码" % field, 400)
    host = (parts.hostname or "").lower()
    if not host:
        raise UpdateError("%s 缺少主机名" % field, 400)
    if parts.scheme == "http" and not allow_http:
        raise UpdateError(
            "%s 必须使用 HTTPS（本地开发可设 %s=1；交付形态该开关不生效）"
            % (field, ENV_ALLOW_HTTP), 400)
    return parts.scheme, host


def config_snapshot() -> dict[str, Any]:
    """读取**当前**环境配置并给出可用性结论（每次调用现读，便于运维改完重启即生效）。

    返回两个不同层次的布尔值，界面必须分开显示：
      · ``sourceConfigured``：清单地址合法 ⇒ 可以「检查」；
      · ``installable``：另外还配置了签名指纹 ⇒ 才允许「下载/安装」。
    """
    manifest_url = os.environ.get(ENV_MANIFEST_URL, "").strip()
    signer = os.environ.get(ENV_SIGNER, "").strip()
    # 交付形态（PyInstaller）绝不允许明文 http —— 即使环境变量被误设。
    allow_http = _truthy(os.environ.get(ENV_ALLOW_HTTP)) and not config.FROZEN
    hosts = _split_hosts(os.environ.get(ENV_HOSTS, ""))
    problems: list[str] = []
    manifest_host = ""
    if not manifest_url:
        problems.append("未配置更新源（%s）" % ENV_MANIFEST_URL)
    else:
        try:
            _scheme, manifest_host = _split_url(
                manifest_url, field="更新源地址", allow_http=allow_http)
        except UpdateError as exc:
            problems.append(str(exc))
            manifest_host = ""
    signer_pinned = bool(signer)
    if not signer_pinned:
        problems.append("未配置更新包签名指纹（%s）：只能检查，下载与安装已禁用"
                        % ENV_SIGNER)
    elif not re.fullmatch(r"[0-9A-Fa-f]{40,}", re.sub(r"[^0-9A-Fa-f]", "", signer)):
        problems.append("签名指纹格式不合法（%s）：应为证书 SHA-1 指纹（40 位十六进制）"
                        % ENV_SIGNER)
        signer_pinned = False
    source_configured = bool(manifest_url and manifest_host)
    installable = source_configured and signer_pinned
    return {
        "manifestUrl": manifest_url,
        "manifestHost": manifest_host,
        "hosts": hosts,
        "allowHttp": allow_http,
        "signerThumbprint": signer if signer_pinned else "",
        "sourceConfigured": source_configured,
        "signerPinned": signer_pinned,
        "installable": installable,
        "reason": "；".join(problems) if problems else "更新源已配置",
    }


def allowed_hosts(cfg: dict[str, Any]) -> tuple[str, ...]:
    """清单与安装包允许的主机（清单主机 + 显式登记的 CDN 主机）。"""
    hosts = [cfg["manifestHost"], *cfg["hosts"]] if cfg.get("manifestHost") else list(cfg["hosts"])
    return tuple(dict.fromkeys(h for h in hosts if h))


def parse_version(text: Any) -> tuple[int, ...]:
    """解析 ``年.月.日[.HHMM]``；非法一律 :class:`UpdateError`（不猜、不回落）。"""
    raw = str(text or "").strip()
    m = _VERSION_RE.match(raw)
    if not m:
        raise UpdateError("版本号格式非法：%r（期望 年.月.日[.HHMM]）" % raw, 400)
    year, month, day, build = m.groups()
    if not (1 <= int(month) <= 12):
        raise UpdateError("版本号月份越界：%r" % raw, 400)
    if not (1 <= int(day) <= 31):
        raise UpdateError("版本号日期越界：%r" % raw, 400)
    parts = [int(year), int(month), int(day)]
    if build is not None:
        parts.append(int(build))
    return tuple(parts)


def compare_versions(a: str, b: str) -> int:
    """按**数值逐段**比较（缺段补 0）：返回 -1 / 0 / 1。

    第四段是构建号 HHMM ⇒ 同一天的两次构建也能排出先后（字符串比较会把
    ``2026.10.30.0151`` 排到 ``2026.10.30`` **之前**，而那正是历史「版本倒挂」）。
    """
    va, vb = parse_version(a), parse_version(b)
    width = max(len(va), len(vb))
    va += (0,) * (width - len(va))
    vb += (0,) * (width - len(vb))
    return (va > vb) - (va < vb)


def is_newer(candidate: str, current: str) -> bool:
    """``candidate`` 是否比 ``current`` 新（同版本 = False，不重复提示）。"""
    return compare_versions(candidate, current) > 0


def current_version() -> str:
    """本程序语义版本（单一源 ``monitor_tool.utils.version``）。"""
    from monitor_tool.utils.version import __version__  # ADR-3-lazy: 延迟导入，避免拖 WPS 链
    return __version__


def _str_field(data: dict[str, Any], key: str, *, required: bool = False) -> str:
    """取字符串字段（去空白）；``required`` 时缺失/空值即判非法。"""
    value = data.get(key)
    text = value.strip() if isinstance(value, str) else ""
    if required and not text:
        raise UpdateError("版本清单缺少字段 %s" % key, 502)
    return text


def _remote_version(value: Any, field: str) -> None:
    """校验清单里的版本号；**上游**给的坏值一律 502（不是客户端输入问题）。"""
    try:
        parse_version(value)
    except UpdateError as exc:
        raise UpdateError("版本清单 %s 非法：%s" % (field, exc), 502) from exc


def _remote_url(url: str, field: str, cfg: dict[str, Any]) -> tuple[str, str]:
    """校验清单里的 URL；上游坏值一律 502（沿用本地 URL 判据，单一实现）。"""
    try:
        return _split_url(url, field="版本清单 %s" % field, allow_http=cfg["allowHttp"])
    except UpdateError as exc:
        raise UpdateError(str(exc), 502) from exc


def parse_manifest(data: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    """校验并归一化版本清单（schema = 1）。

    清单来自网络 ⇒ 每个字段都要校验，**不得**把不认识的形状直接下发给界面。
    ``installer.signature.thumbprint`` 只是「发布方声明」，下载时仍以本地配置的
    指纹为准；两者不一致会在 ``warnings`` 里如实标出。
    """
    if not isinstance(data, dict):
        raise UpdateError("版本清单不是 JSON 对象", 502)
    schema = data.get("schema")
    if schema != 1:
        raise UpdateError("版本清单 schema 不受支持：期望 1，实际 %r" % (schema,), 502)
    latest = _str_field(data, "latest", required=True)
    _remote_version(latest, "latest")
    min_supported = _str_field(data, "minSupported")
    if min_supported:
        _remote_version(min_supported, "minSupported")
    notes_url = _str_field(data, "notesUrl", required=True)
    _scheme, notes_host = _remote_url(notes_url, "notesUrl", cfg)
    if notes_host not in allowed_hosts(cfg):
        raise UpdateError(
            "发布说明主机 %r 不在允许列表 %s（可设 %s 显式登记）"
            % (notes_host, list(allowed_hosts(cfg)), ENV_HOSTS), 502)

    installer = data.get("installer")
    if not isinstance(installer, dict):
        raise UpdateError("版本清单缺少 installer 对象", 502)
    installer_url = _str_field(installer, "url", required=True)
    _scheme, installer_host = _remote_url(installer_url, "installer.url", cfg)
    if installer_host not in allowed_hosts(cfg):
        raise UpdateError(
            "安装包主机 %r 不在允许列表 %s（可设 %s 显式登记）"
            % (installer_host, list(allowed_hosts(cfg)), ENV_HOSTS), 502)

    size = installer.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise UpdateError("版本清单 installer.size 必须是正整数", 502)
    if size > MAX_INSTALLER_BYTES:
        raise UpdateError("安装包声明大小超过上限（%d 字节）" % MAX_INSTALLER_BYTES, 502)

    sha256 = _str_field(installer, "sha256", required=True).lower()
    if not _SHA256_RE.match(sha256):
        raise UpdateError("版本清单 installer.sha256 不是 64 位十六进制", 502)

    # 缺省 = 没有「声明」，允许；**给了但不是对象**（如 [] / "x"）= 形状不对，判 502。
    # 不能用 ``or {}`` 兜底 —— 空列表/空串都是假值，会被静默当成「没给」，正是
    # 契约用例 bad-signature 抓到的漏判。
    signature = installer.get("signature")
    if signature is None:
        signature = {}
    if not isinstance(signature, dict):
        raise UpdateError("版本清单 installer.signature 必须是对象", 502)
    declared_thumbprint = str(signature.get("thumbprint") or "")
    warnings: list[str] = []
    if declared_thumbprint:
        from monitor_tool.utils import authenticode  # ADR-3-lazy: 仅声明指纹时用
        declared = authenticode.normalize_thumbprint(declared_thumbprint)
        pinned = authenticode.normalize_thumbprint(cfg.get("signerThumbprint") or "")
        if pinned and declared != pinned:
            warnings.append("清单声明的签名指纹与本地配置不一致（按本地配置核对，下载将拒绝）")

    published_at = _str_field(data, "publishedAt")
    return {
        "latest": latest,
        "minSupported": min_supported,
        "notesUrl": notes_url,
        "publishedAt": published_at,
        "installer": {
            "url": installer_url,
            "size": size,
            "sha256": sha256,
            "declaredThumbprint": declared_thumbprint,
        },
        "warnings": warnings,
    }


def fetch_manifest(cfg: dict[str, Any]) -> dict[str, Any]:
    """拉取并校验版本清单。网络/HTTP 失败统一 502，消息里保留根因摘要。"""
    from .netguard import open_guarded  # ADR-3-lazy: 仅发请求时导入

    if not cfg.get("sourceConfigured"):
        raise UpdateError(cfg.get("reason") or "更新源未配置", 400)
    req = urllib.request.Request(
        cfg["manifestUrl"],
        headers={"Accept": "application/json", "User-Agent": "MonitorReportUpdater/1"},
    )
    try:
        with open_guarded(req, timeout=MANIFEST_TIMEOUT,
                          allow_hosts=(cfg["manifestHost"],)) as resp:
            raw = resp.read(MANIFEST_MAX_BYTES + 1)
    except Exception as exc:  # noqa: BLE001 — 上游任何失败都归入「拉取失败」
        raise UpdateError("拉取版本清单失败：%s: %s" % (type(exc).__name__, exc), 502) from exc
    if len(raw) > MANIFEST_MAX_BYTES:
        raise UpdateError("版本清单超过 %d 字节上限" % MANIFEST_MAX_BYTES, 502)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("版本清单不是合法 UTF-8 JSON：%s" % exc, 502) from exc
    return parse_manifest(data, cfg)


def check_result(cfg: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    """把「清单 + 当前版本」归一成界面直接可用的检查结论。"""
    current = current_version()
    latest = manifest["latest"]
    min_supported = manifest.get("minSupported") or ""
    return {
        "currentVersion": current,
        "latest": latest,
        "updateAvailable": is_newer(latest, current),
        "required": bool(min_supported) and is_newer(min_supported, current),
        "minSupported": min_supported,
        "notesUrl": manifest["notesUrl"],
        "publishedAt": manifest.get("publishedAt") or "",
        "installerSize": manifest["installer"]["size"],
        "sha256": manifest["installer"]["sha256"],
        "manifestHost": cfg.get("manifestHost") or "",
        "signerPinned": bool(cfg.get("signerPinned")),
        "warnings": list(manifest.get("warnings") or []),
    }


def status_fields(cfg: dict[str, Any]) -> dict[str, Any]:
    """``GET /api/update/status`` 的配置/版本部分（暂存信息由下载侧补充）。"""
    return {
        "configured": bool(cfg.get("installable")),
        "sourceConfigured": bool(cfg.get("sourceConfigured")),
        "signerPinned": bool(cfg.get("signerPinned")),
        "reason": cfg.get("reason") or "",
        "currentVersion": current_version(),
        "manifestHost": cfg.get("manifestHost") or "",
        "allowedHosts": list(allowed_hosts(cfg)),
    }
