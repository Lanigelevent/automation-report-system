"""HTTP 接口层（Flask Blueprint，按域拆分的路由包）。

约定：
  · 全部业务能力都从 ``app.extensions['monitor']`` 取（store / registry / engine），
    以便测试用临时目录注入独立实例，互不污染。
  · 出参直接 camelCase（由 store 层保证，见 store.py 的键名），前端零转换。
  · 任何异常都回结构化 JSON，不让前端拿到 HTML 错误页。
  · 本机服务的浏览器侧边界由 ``_same_origin_guard`` 统一把守（Host 白名单 +
    Origin 校验，见其 docstring）。

域模块（import 即注册）：system（+ 维护 maintenance、台账 ledger）/
templates / datasets（+ 批量删除 datasets_batch）/ tasks / reports /
update（自动更新，W1-2）；
共用助手在 common.py（tests 的 patch 点）；bp 在 blueprint.py。
2026-10-03 工程化轮由 1521 行单文件拆分而来，URL 规则逐条不变。
【2026-10-30】maintenance / ledger 从 system.py 按职责再拆
（纯搬移，URL 规则仍逐条不变）。
"""
from __future__ import annotations

import contextlib
import os
import secrets
import sys
import traceback

from flask import Response, current_app, request

# 域路由模块 —— import 即把路由挂到上面的 bp
from . import (  # noqa: F401
    crash,
    datasets,
    datasets_batch,
    ledger,
    maintenance,
    points,
    reports,
    system,
    tasks,
    templates,
    update,
    uploads_orphans,
)
from .blueprint import bp
from .common import (  # noqa: F401  再导出：tests/tools 仍可 ``from app.api import _x``
    _clean_random_params,
    _clean_run_params,
    _ctx,
    _err,
    _json_body,
    _ok,
    _open_folder,
    _threshold_mm,
    _tpl_or_404,
)
from .origin import _hostname_of, _normalized_origin, _origin_allowed  # noqa: F401 — 兼容旧导入

# 本机服务的默认信任主机名（回环）。LAN 访问须显式放行：
# 设环境变量 MONITOR_TRUSTED_HOSTS="host1,host2"（逗号分隔主机名，不含端口）。
_LOOPBACK_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "[::1]"}

# --token 模式下的凭证 cookie 名（单一源）。种它的地方在 app/__init__.py 的 ``/``
# 路由（用带**一次性** ``?bt=`` 的链接打开一次即种下，见 G8）；校验它的地方即下方
# _same_origin_guard。⚠ 长期 token 绝不经查询串（2026-10-30 · 评审 P3 收口）。
TOKEN_COOKIE = "monitor_token"


def _trusted_hostnames() -> set[str]:
    extra = {
        h.strip().lower()
        for h in os.environ.get("MONITOR_TRUSTED_HOSTS", "").split(",")
        if h.strip()
    }
    return _LOOPBACK_HOSTNAMES | extra


@bp.before_request
def _same_origin_guard() -> Response | tuple[Response, int] | None:
    """浏览器侧边界：Host 白名单（防 DNS rebinding）+ Origin 白名单（防跨站）。

    为什么需要：服务默认只绑 127.0.0.1，但浏览器发起的请求不受这层约束——
    恶意网页可以向 ``http://127.0.0.1:<port>`` 直接投递 simple request
    （multipart 的 ``POST /api/datasets/upload`` 就不带预检），DNS rebinding
    还能把内网服务映射成攻击者域名。两层校验把「谁能从浏览器打到 API」收敛为
    「运行在本机的可信页面」：

      · ``Host`` 必须是回环主机名（或 MONITOR_TRUSTED_HOSTS 显式放行）——
        否则 403。curl / 桌面外壳的请求不受影响（它们不带伪造 Host）。
      · 带 ``Origin`` 头的请求（浏览器跨站/同源 POST 都会带）其主机名同样
        必须可信——非可信来源直接 403。无 Origin 的非浏览器请求不拦。
      · 若启动时设置了 ``MONITOR_API_TOKEN``（run.py --token），则还要求
        ``X-Api-Token`` 头**或** ``monitor_token`` cookie 匹配——用于显式
        LAN 暴露的场景。

    【2026-10-30 · 评审 P3 收口】**不再接受 ``?token=``**：查询串会原样落进
    浏览器历史、访问日志、代理日志与截图，长期凭证一旦进去就无法回收。
    浏览器侧的入口只有**一次性** ``?bt=``（仅 ``/`` 路由消费，换 cookie 后
    303 跳干净 URL，见 ``app/__init__.py``）；API 侧只认头与 cookie。
    判别力：``GET /api/health?token=<正确值>`` 必须 401（旧实现返回 200）。
    """
    if _hostname_of(request.host) not in _trusted_hostnames():
        return _err("Host 不在信任列表内（本服务仅接受本机访问；"
                    "LAN 访问请设 MONITOR_TRUSTED_HOSTS 后重启）", 403)
    origin = request.headers.get("Origin", "")
    # 合并嵌套 if（SIM102）：`and` 短路语义与原两段等价 —— origin 为空时右侧
    # 不求值，故不会拿 urlsplit("") 的空 netloc 去比信任列表（那会把「无 Origin
    # 的非浏览器请求」误判为不可信）。契约由 test_api_contract.py 的三条
    # same_origin_guard 用例锁定（拒伪造 Host / 拒外来 Origin / 放行回环与无 Origin）。
    if origin and not _origin_allowed(origin, request.host_url):
        return _err("Origin 不在信任列表内（拒绝跨站请求）", 403)
    # SEC-05：--allow-anonymous 的非回环形态由 run.py 置 MONITOR_READONLY=1 ⇒
    # 只读演示，写操作（POST/PATCH/DELETE）一律拒绝（含 pathRoots 修改与破坏性端点）。
    if os.environ.get("MONITOR_READONLY") == "1" and request.method not in ("GET", "HEAD", "OPTIONS"):
        return _err("当前为匿名只读演示模式（--allow-anonymous）：写操作一律拒绝", 403)
    token = os.environ.get("MONITOR_API_TOKEN", "")
    # ⚠ 只有**头**与**cookie**两条通道（查询串 token 已按 P3 收口移除，见 docstring）
    if token and not _token_matches(request.headers.get("X-Api-Token"), token) \
            and not _token_matches(request.cookies.get(TOKEN_COOKIE), token):
        return _err("缺少或错误的 API token（启动时启用了 --token）", 401)
    return None


def _token_matches(supplied: str | None, expected: str) -> bool:
    """timing-safe 比较（2026-10-11 O1）：``==`` 对字符串是逐字符短路比较，
    理论上可被逐字节计时侧信道逐位爆破；``secrets.compare_digest`` 恒时。
    （本服务绑回环 + Host/Origin 白名单在前，实际可利用性极低——纵深防御，
    成本一行。）supplied 非 str（如 JSON 数组、数字）按不匹配处理。"""
    if not isinstance(supplied, str) or not supplied:
        return False
    return secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


@bp.errorhandler(Exception)
def _on_error(exc: Exception):
    """未捕获异常 → **服务端日志留完整 traceback，客户端只拿关联 id**。

    【2026-10-06 · 500 文案收紧】此前是 `f"服务内部错误：{exc}"` —— 把
    `str(exc)` **原样回给客户端**，于是 `'list' object has no attribute 'get'`、
    内部文件路径、异常类名、栈帧片段都会出现在响应体里。客户端只需要知道
    "服务端出错了、拿这个 id 去查日志"，不需要知道**为什么**。

    为什么不是"简化成不带原因的『出错了』"（team-lead 批准的折中）：
      · 排障路径从"看文案"变成"拿 id 查日志"—— 可接受；
      · **前提是日志真的落盘且不被截断**。所以下面用 `traceback.format_exc()`
        全文落盘（不是 `logger.exception` 那种依赖 logging 配置的路径），
        且**落盘失败必须兜底到 stderr**：把问题藏起来比暴露文案更糟。
      · 关联 id 取异常对象 id 的后 8 位十六进制：同一次异常在日志与响应里
        能对上，又不泄漏任何信息量（不是 hash、不含时间戳以外的内容）。

    ⚠ 只收紧**未捕获**异常。各路由自己 `return _err(...)` 的 4xx/5xx 文案
      是给人看的（如 stamp 闸门的「请先点重新读取配置」），不在本条范围。

    【2026-10-06 · 路由级 500 的统一表态（循环审查验收 P2-2 闭环）】
      templates.py 等处 5 个 `except Exception → _err(f"…{exc}", 500)` 站点
      **刻意保留** `str(exc)` 摘要：本工具面向单机单用户，异常摘要（如
      "File is not a zip file"）本身就是用户可操作的诊断，全面改 ref 会把
      可诊断性换成一层日志查询。**不变量**（由契约测试锁定，见
      test_route_level_500_single_line_and_actionable）：
        ① 响应必须**单行**——traceback / 多行栈不得进入响应体；
        ② 必须以动作前缀开头（「读取配置失败」等），不得以异常类名开头；
        ③ 不得包含内部标记（Traceback / _MEI / .venv 路径）。
      新增路由级 500 时照此办理；若将来要全面改 ref，先改测试再改实现。
    """
    ref = format(id(exc) & 0xFFFFFFFF, "08x")
    detail = traceback.format_exc()
    line = ("\n===== API 未捕获异常 ref=%s =====\n%s\n"
            "===== 客户端收到：服务内部错误（ref=%s）=====\n" % (ref, detail, ref))
    _logged = False
    try:
        # 与本包其它路由一致：app/config.py 负责把 src 注入 sys.path，本模块导入期
        # 就 import core/utils 会依赖"谁先被导入"的脆弱顺序；且此处还多一层理由 ——
        # _disk_log 本身也可能抛（磁盘满/路径不可写），放进 try 才能落到 stderr 兜底。
        # ADR-3-lazy: 惰性导入 + 失败可兜底，故不登记白名单
        from monitor_tool.utils.log import _disk_log
        _disk_log(line)
        _logged = True
    except Exception:
        # 落盘失败不阻断响应（响应仍要给出 ref），但必须**另有出处**：
        # 兜底写 stderr，否则这次异常就真的没人看得见了。
        # 落盘失败不阻断响应（仍要给出 ref），但必须另有出处：兜底写 stderr。
        # stderr 可能已被关闭/重定向（pytest 捕获、GUI 无控制台等）——写不进去
        # 只丢一条回显，不能反过来盖掉正在上报的原始异常。
        # 刻意保持 Exception（与原 `except Exception: pass` 严格等价）：收窄成
        # (OSError, ValueError) 属于行为变更——未预料的异常类型会改为外抛，
        # 而这在异常处理器里就意味着「上报失败」被二次异常顶掉。收窄需另开一轮论证。
        with contextlib.suppress(Exception):
            sys.stderr.write(line)
            sys.stderr.flush()
    # 本来就在异常处理器里：记日志再失败不得再抛出去——否则本来要返回的 500
    # 会被日志异常盖掉，变成 500 的内部异常。
    with contextlib.suppress(Exception):
        current_app.logger.error(
            "API 未捕获异常 ref=%s（日志已落盘=%s）", ref, _logged)
    return _err("服务内部错误（ref=%s）。已记录完整错误信息，请把该 ref 反馈给维护者。"
                % ref, 500)


@bp.after_request
def _dev_cors(resp: Response) -> Response:
    """仅为本地前端开发服务器放开跨域；只回显 localhost 来源，不做 ``*``。"""
    origin = request.headers.get("Origin", "")
    if origin and _origin_allowed(origin, request.host_url):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET,POST,PATCH,OPTIONS"
    return resp


@bp.route("/<path:_any>", methods=["OPTIONS"])
def _preflight(_any: str):
    return ("", 204)

