"""自动更新域（W1-2 · F-1）：检查 / 下载双验 / 确认退出时安装 / 取消暂存。

边界（与 ``app/updates.py`` / ``app/updates_download.py`` 的分工一致）：
本模块只做**路由与错误翻译**，不实现任何校验逻辑 —— 版本比较、SHA256、签名
指纹都必须在服务层完成（界面/契约测试都走同一套判据，杜绝两处实现）。

安全前提：全部端点都在 ``/api`` 蓝图内 ⇒ 与其余 API 一样受 Host/Origin 白名单
与本地 token 保护；更新源地址/签名指纹**只来自环境变量**，不接受请求体覆盖
（否则界面被 XSS 后可以改信任锚）。
"""
from __future__ import annotations

from flask import Response

from .. import updates, updates_download
from .blueprint import bp
from .common import _err, _json_body, _ok


def _fail(exc: updates.UpdateError) -> tuple[Response, int]:
    """把服务层的可预期失败翻译成结构化错误（状态码由服务层给出）。"""
    return _err(str(exc), exc.status)


@bp.get("/update/status")
def update_status():
    """当前更新配置 + 暂存状态。**未配置不是错误** —— 返回可读原因，界面照实显示。"""
    cfg = updates.config_snapshot()
    return _ok({**updates.status_fields(cfg),
                "staged": updates_download.pending_state()})


@bp.post("/update/check")
def update_check():
    """拉取版本清单并比较版本（只读网络请求，不落盘）。"""
    cfg = updates.config_snapshot()
    try:
        manifest = updates.fetch_manifest(cfg)
    except updates.UpdateError as exc:
        return _fail(exc)
    return _ok(updates.check_result(cfg, manifest))


@bp.post("/update/download")
def update_download():
    """下载安装包 → SHA256 + Authenticode 双验 → 暂存（**不安装**）。

    每次都重新拉清单：界面展示的检查结论可能已过期，下载必须基于**当次**清单
    （否则用户点「下载」时拿到的可能是旧版本/旧哈希）。
    """
    cfg = updates.config_snapshot()
    if not cfg.get("installable"):
        # 先看配置再发请求：没有签名指纹时下载必然被拒，没必要先打一次网络。
        return _err(cfg.get("reason") or "更新源未配置或缺少签名指纹", 400)
    try:
        manifest = updates.fetch_manifest(cfg)
        staged = updates_download.download_and_stage(cfg, manifest)
    except updates.UpdateError as exc:
        return _fail(exc)
    return _ok(staged)


@bp.post("/update/install-on-exit")
def update_install_on_exit():
    """确认「退出时安装」（body: ``{"confirm": true}``）。

    刻意要求显式 confirm：下载 ≠ 同意安装。只有这里置真后，桌面外壳退出时
    才会拉起安装器（且启动前还会第三次复核）。
    """
    body, bad = _json_body()
    if bad:
        return bad
    try:
        return _ok(updates_download.confirm_install_on_exit(body.get("confirm")))
    except updates.UpdateError as exc:
        return _fail(exc)


@bp.post("/update/cancel")
def update_cancel():
    """取消暂存并删除安装包（未启动安装前都可反悔）。"""
    return _ok(updates_download.cancel_staged())
