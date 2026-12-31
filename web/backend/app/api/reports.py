"""报表域：列表/详情/下载。"""
from __future__ import annotations

import os
from pathlib import Path

from flask import request, send_file

from .. import config, pathguard
from .blueprint import bp
from .common import _ctx, _err, _ok, _paged


# --------------------------------------------------------------------------- #
# 报表
# --------------------------------------------------------------------------- #
@bp.get("/reports")
def reports():
    return _paged(_ctx()["store"].reports())


@bp.get("/reports/<report_id>")
def report_detail(report_id: str):
    rep = _ctx()["store"].report(report_id)
    if not rep:
        return _err(f"报表不存在：{report_id}", 404)
    return _ok(rep)


@bp.get("/reports/<report_id>/download")
def report_download(report_id: str):
    """按交付记录下载产物。

    同样**不造占位文件**（2026-09-17 根因整改）：记录里没有对应实体文件时如实 404。
    交付记录只是"这份报表已交付"的台账，产物本身应当由任务产出并登记；
    为了一个不存在的文件凭空生成一份文本，会让用户以为报表拿到了。

    **文件归属校验**（2026-10-07 独立审查低#5 收口）：与 ``tasks.py`` 的
    「文件必须登记在该任务下」同口径 —— ``?name=`` 只能取**本记录名下**的文件
    （记录登记的 path 或标题同名产物），不能再枚举 reports 目录里的任意文件。
    """
    store = _ctx()["store"]
    rep = store.report(report_id)
    if not rep:
        return _err(f"报表不存在：{report_id}", 404)
    name = os.path.basename(request.args.get("name") or ("{}.pdf".format(rep["title"])))
    allowed = set()
    if rep.get("path"):
        allowed.add(os.path.basename(rep["path"]))
    allowed.add("{}.pdf".format(rep["title"]))
    if name not in allowed:
        return _err(f"文件 {name} 不在该交付记录名下（本记录登记的是："
                    f"{'、'.join(sorted(allowed))}）", 404)
    path = Path(rep.get("path") or "") if rep.get("path") else (config.REPORTS_DIR / name)
    # SEC-08：下载前纵深复验允许根（记录路径可能被历史数据/未来写入点污染 ⇒ 防任意读）
    settings = _ctx()["store"].settings()
    roots = pathguard.output_roots(settings)
    resolved = pathguard.resolve_within(str(path), roots)
    if resolved is None:
        return _err("交付记录的产物路径不在允许的目录内：{}\n允许的目录：{}\n"
                    "若该目录确实是交付目录，请在「设置 · 允许的目录」登记后重试。"
                    .format(path, pathguard.describe_roots(roots)), 403)
    path = resolved
    if not path.is_file():
        return _err(f"该交付记录的产物文件不存在：{name}\n查找位置：{path}\n"
                    "（交付台账不携带文件本体；请到对应任务的「输出文件」下载）", 404)
    return send_file(str(path), as_attachment=True, download_name=path.name)
