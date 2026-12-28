"""API 域共用的助手与参数归一（各域路由模块从这里取；tests 可直接 patch 本模块）。

约定（沿用原 api.py 头注释）：出参直接 camelCase（store 层的键就是 camelCase，
Python 侧不另做转换层）；任何异常都回结构化 JSON。monkeypatch 接缝：
``_open_folder`` 是唯一有外部副作用的 seam，契约测试按 ``app.api.common._open_folder``
打桩；参数归一的 patch 接缝在 ``app.params``（见下）。

【2026-10-30 · W2-3 · §144】参数归一（``_clean_run_params`` / ``_clean_random_params``
/ ``BadRandomParams`` / 两个 token 映射）已**纯搬移**到 ``app/params.py``
（领域逻辑不该长在 API 层：服务层要用它，却只能反向 import ⇒ 分层倒置）。
本模块保留**同名再导出** ⇒ 既有导入方式（含 ``from app.api import _clean_run_params``）
零改动；warning：打桩请打 ``app.params._clean_random_params``。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

from flask import Response, current_app, jsonify, request

from .. import config

# 同名再导出（外部引用零改动；迁移去向与理由见模块 docstring）
from ..params import (  # noqa: F401
    _TOKEN_LABEL,
    _TOKEN_PTYPE,
    BadRandomParams,
    _clean_random_params,
    _clean_run_params,
    _safe_repr,
)


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _ctx() -> dict[str, Any]:
    return current_app.extensions["monitor"]


def _ok(data: Any = None) -> Response:
    body: dict[str, Any] = {"ok": True}
    if data is not None:
        body["data"] = data
    return jsonify(body)


def _err(message: str, code: int = 400) -> tuple[Response, int]:
    return jsonify({"ok": False, "error": {"message": message, "code": code}}), code


# 路由级 5xx 文案中的文件系统路径遮蔽（独立审查 M7 收口的可诊断性保留版）：
# 异常摘要对单机用户是可操作的诊断（如 "File is not a zip file"），但其中常带
# 完整文件路径（openpyxl 的 ZipFile 报错就带全路径）。遮蔽路径、保留其余文本，
# 同时满足契约测试的四条不变量（单行 / 动作前缀 / 无内部标记 / **无绝对路径**）。
_WIN_PATH = re.compile(r"[A-Za-z]:\\[^\s\"'，。）]+")
_POSIX_PATH = re.compile(r"(?<![\w.])/(?:Users|home|c)/[^\s\"'，。）]+")


def _mask_paths(text: str) -> str:
    out = _WIN_PATH.sub("（路径已略）", text)
    out = _POSIX_PATH.sub("（路径已略）", out)
    return out


def _inside_upload_dir(p: Any) -> bool:
    """路径解析后是否仍在本服务上传目录之内（删上传件前的唯一归属判据）。

    【2026-12-25 审查轮】原判据 ``config.UPLOAD_DIR in p.parents`` 是纯词法比较：
    storedPath 若含 ``..``（或目录联接）既可能命中父链比较、又实际指向外部文件。
    统一 ``resolve()`` 后 ``is_relative_to``；解析失败/越界一律 False（宁可不删）。
    """
    try:
        root = Path(config.UPLOAD_DIR).resolve()
        return Path(p).resolve().is_relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return False


# 集合端点的可选分页上限（独立审查 M8）。不传 limit = 全量（兼容现有前端）；
# 传了就截断并回 total —— 客户端可据 total 感知截断。硬上限防一次性全量导出。
_LIST_LIMIT_CAP = 2000


def _list_limit() -> int | None:
    """解析集合端点的 ``?limit=``。未提供 → None（全量）；非法/越界 → ValueError。"""
    raw = request.args.get("limit")
    if raw is None or raw == "":
        return None
    v = int(raw)  # ValueError 由调用方转 400
    if v < 1 or v > _LIST_LIMIT_CAP:
        raise ValueError(v)
    return v


def _paged(items: list) -> Response | tuple[Response, int]:
    """按 ``?limit=`` 截断并附 ``total``。用法：``return _paged(store.tasks())``。"""
    try:
        limit = _list_limit()
    except ValueError:
        return _err("limit 必须是 1~%d 的整数" % _LIST_LIMIT_CAP, 400)
    return _ok({"total": len(items),
                "items": items if limit is None else items[:limit]})


def _threshold_mm(store) -> float:
    """超限统计阈值（mm）的**唯一取值入口**：store.settings.validationRules.thresholdMm。

    2026-10-03 口径修复：此前 upload/remap/sample 三处 parse_uploaded 均未传阈值，
    统计恒按 parser 默认（30mm）计，而校验卡文案按设置值展示 —— 用户改阈值后
    两处数字互相矛盾。凡涉及超限统计/展示的地方一律经本函数取设置值；
    读不到/非法时回落 config.DEFAULT_THRESHOLD_MM（与 store 默认同一常量，
    设置 PATCH 侧另有 0~100000 合法域校验，这里只防旧库/hand-edit 的脏值）。

    ⚠ NaN / inf 必须一并回落（2026-10-03 由回归用例 test_hardening_p2 抓出）：
      `float("nan")` 与 `float("inf")` **转换不会抛异常**，try/except 拦不住；
      阈值为 NaN 时所有 `位移 > 阈值` 的比较**恒为 False** → 超限统计静默漏检。
    脏值守卫已于 2026-10-04 R1 下沉到 ``config.sane_threshold_mm``（validator 的
    展示面此前仍是裸 float —— 同一守卫两处实现会漂移），本函数改为委托之。
    """
    rules = (store.settings().get("validationRules") or {})
    return config.sane_threshold_mm(rules.get("thresholdMm"))


# --------------------------------------------------------------------------- #
# 打开本机目录（FR-16 运维动作）
#
# 本工具是**本机桌面程序**（服务只绑 127.0.0.1），"打开目录"就是在这台机器上开资源管理器。
# ⚠ **只认白名单语义键，绝不接受任意路径** —— 否则这就成了一个"让服务端打开任意位置"的
#   接口。需要指向某个汇总表的目录时，由 templateId 解析，仍不走调用方给的路径。
# --------------------------------------------------------------------------- #
def _open_folder(path: str) -> tuple[bool, str, int]:
    """在本机打开目录。返回 (成功, 说明, 建议状态码)。不谎报成功。

    状态码由**失败原因**决定（404=目录不存在 / 500=打开动作失败）——结构化
    返回而不是让路由层拿文案子串反推，文案措辞变化不再影响 HTTP 语义。
    """
    import subprocess
    if not os.path.isdir(path):
        return False, f"目录不存在：{path}", 404
    try:
        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True, path, 200
    except Exception as exc:
        return False, f"无法打开目录（{type(exc).__name__}）：{exc}", 500


# --------------------------------------------------------------------------- #
# 运行参数归一（需求规格 §6.1）
# --------------------------------------------------------------------------- #
# 【2026-07-20 架构评审】原这里还有 `_PDF_MODES` / `_RECALC_MODES` 两份常量，
#   与 `core/run_params.py` 的同名口径**逐字相同**、且**全仓零引用** ——
#   而 `core/run_params.py` 的存在理由正是"消灭两端各写一份"。⇒ 已删。
#   （`coerce_pdf_mode` / `coerce_recalc_mode` 是唯一真值源。）


def _json_body() -> tuple[dict[str, Any], tuple[Response, int] | None]:
    """取 JSON 请求体；**非对象一律 400**（绝不 500）。返回 `(body, err)`。

    【2026-10-06 · 审查#9 重开】为什么不能只写 `request.get_json(silent=True) or {}`：
    `or {}` 只兜得住 **falsy** 的体，而 JSON **数组 / 字符串 / 数字都是 truthy 的** ——
    它们会原样穿过 `or {}`，紧接着的 `.get()` 抛 AttributeError → 500，
    且全局 errorhandler 会把 `'list' object has no attribute 'get'` 这类
    **Python 内部文本原样回给客户端**。实测：`POST /api/tasks` 传 `[1,2]` 即 500。

    返回 `({}, None)` 而非报错，是为了保持"没带 body"的既有语义 ——
    多数路由对空体是走各自的"必填字段缺失"分支（如 `name 必填`），那才是对的归因；
    本函数只负责拦"带了一个根本不是对象的东西"。

    ⚠️ **调用契约（务必遵守）**：`err` 非空时 `body` 一定**不可用**（恒为 `{}`），
    调用方**必须**先 `if bad: return bad` 再用 body。返回类型刻意标成 `dict` 而非
    `dict | None`，是为了让 mypy 在 11 个调用点都通过 —— 代价是编译器不再帮你
    兜住"忘了判 err"。该 footgun 由两条守卫覆盖：
      · `test_no_endpoint_still_uses_the_falsy_fallback`（不许写回 `or {}`）
      · `test_every_json_body_call_guards_the_error`（每个调用点必须有判 err 并 return）
    """
    raw = request.get_json(silent=True)
    if raw is None:
        return {}, None
    if not isinstance(raw, dict):
        return {}, _err(
            "请求体必须是 JSON 对象（{...}），但收到的是 %s。"
            "请检查调用方：数组、字符串与数字都不是合法请求体。"
            % type(raw).__name__, 400)
    return raw, None


def _tpl_or_404(template_id: str):
    """按 templateId 取模板；取不到返回结构化 404（各模板域路由共用前置）。"""
    tpl = config.resolve_template(template_id or "")
    if not tpl:
        return None, _err("templateId 不存在或未选中（请先选择汇总表）", 404)
    return tpl, None
