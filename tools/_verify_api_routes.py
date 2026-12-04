"""J3 · 前后端 **API 路由契约**守卫（2026-10-17）。

堵的是哪个盲区
--------------
前端测试（vitest）把 ``lib/api`` **整体 mock** 掉，后端契约（pytest）只测后端 ——
于是「后端改了路由路径 / 改了 HTTP 方法，前端没跟着改」这件事**没有任何测试会红**：
界面上表现为某个按钮点了没反应（404 / 405），而构建、单测、契约全绿。

这正是本项目最忌的那一族：**改动静默、运行期才炸，且无门禁拦截**。

判据
----
* 前端 ``request<T>(path)`` / ``requestForm<T>(path)`` / ``fetch(`${BASE}/...`)`` 里的
  每一条 (路径, 方法)，都必须在后端 ``@bp.<verb>("/...")`` 里真实存在。
  · 路径参数归一：后端 ``<task_id>`` 与前端 ``${encodeURIComponent(id)}`` 都算 ``*``；
  · 查询串（``?...``）不参与比对（同一路由可有可无）；
  · 方法缺省 = GET；``@bp.route(..., methods=[...])`` 按声明的方法集合。
* 反向（后端有、前端没调）**只列信息不判红**：``/health`` 之类的路由由外壳 /
  运维脚本调用，前端不调是正常的。判红会逼人去写"假调用"，那才是污染。

为什么路径参数要归一成 ``*``
----------------------------
不归一的话，``/datasets/<dataset_id>`` 与 ``/datasets/${encodeURIComponent(id)}``
永远不相等 —— 守卫会红成一片，然后被人整体关掉（守卫被关掉比没有更糟）。

运行： py -3 tools/_verify_api_routes.py [--selftest]
退出码：0 = 通过；1 = 有契约缺口；2 = 自检未全部判红（守卫自身失效）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_API = os.path.join(ROOT, "web", "backend", "app", "api")
FRONTEND_SRC = os.path.join(ROOT, "web", "frontend", "src")

# 计数脚手架单源（§128 轮 · 台账 N5）：本脚本原先自带一份 PASS/FAIL + ok/bad，
# 与另外三个守卫逐字相同 ⇒ 别名转发到 tools/_lib.py，调用点不改（零行为变化）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

ok = _lib.ok
bad = _lib.bad


# --------------------------------------------------------------------------- #
# 归一化
# --------------------------------------------------------------------------- #
def norm_path(p: str) -> str:
    """把路径参数统一成 ``*``，去掉查询串与末尾斜杠。

    后端 ``/datasets/<dataset_id>``  ·  前端 ``/datasets/${encodeURIComponent(id)}``
    → 都是 ``/datasets/*``
    """
    p = p.split("?", 1)[0]
    p = re.sub(r"<[^>]+>", "*", p)                 # Flask 变量 <id> / <path:_any>
    p = re.sub(r"\$\{[^}]*\}", "*", p)             # TS 模板插值（含 encodeURIComponent）
    p = re.sub(r"/+", "/", p)
    if len(p) > 1 and p.endswith("/"):
        p = p[:-1]
    return p


# --------------------------------------------------------------------------- #
# 后端：@bp.get("/x")  /  @bp.route("/x", methods=[...])
# --------------------------------------------------------------------------- #
_ROUTE_RE = re.compile(r'@bp\.(get|post|put|delete|patch|head|options)\(\s*([\'"])([^\'"]+)\2')
_ROUTE_ANY_RE = re.compile(
    r'@bp\.route\(\s*([\'"])([^\'"]+)\1.*?methods\s*=\s*\[([^\]]*)\]', re.DOTALL)
_VERBS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")


def backend_routes(text: str) -> set[tuple[str, str]]:
    """(路径, 方法) 集合。``@bp.route`` 未声明 methods 时按全部方法计入。"""
    out: set[tuple[str, str]] = set()
    for m in _ROUTE_RE.finditer(text):
        out.add((norm_path(m.group(3)), m.group(1).upper()))
    for m in _ROUTE_ANY_RE.finditer(text):
        verbs = [v.strip().strip("'\"").upper() for v in m.group(3).split(",")]
        verbs = [v for v in verbs if v in _VERBS] or list(_VERBS)
        for v in verbs:
            out.add((norm_path(m.group(2)), v))
    return out


def load_backend_routes(root: str = ROOT) -> set[tuple[str, str]]:
    d = os.path.join(root, "web", "backend", "app", "api")
    out: set[tuple[str, str]] = set()
    if not os.path.isdir(d):
        return out
    for f in sorted(os.listdir(d)):
        if f.endswith(".py"):
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                out |= backend_routes(fh.read())
    return out


# --------------------------------------------------------------------------- #
# 前端：request<T>(path, {method})  /  requestForm / fetch(`${BASE}/...`)
# --------------------------------------------------------------------------- #
_ID_RE = re.compile(r"\b(request|requestForm)\b")

# 前端调用条数的**下限**：解析逻辑一旦退化（例如泛型里出现 `{` 就整条漏掉），
# 守卫会"一条都不报"地假绿 —— 那是比误报更坏的失效形态，故显式设下限。
# 当前实测 24 条；低于本值即认为解析器坏了（而不是"调用变少了"）。
MIN_EXPECTED_CALLS = 20
_METHOD_RE = re.compile(r"method\s*:\s*['\"]([A-Z]+)['\"]")
_FETCH_RE = re.compile(r"\bfetch\(\s*(`) \$\{BASE\}".replace(" ", ""))   # group(1)=反引号


def _scan_string(text: str, i: int) -> tuple[str, int]:
    """从 i 处**引号**开始读一个字符串，返回 (内容, 结束下标)。

    支持模板串：`` `...${ ...?`...`:... }...` `` 里有嵌套反引号与花括号，
    朴素"找下一个同字符"会**提前截断**（实测把 `/datasets${qs ? ...}` 切成了
    ``/datasets${qs``），故插值部分按花括号配平跳过并归一成 ``*``。
    """
    q = text[i]
    j = i + 1
    buf: list[str] = []
    while j < len(text):
        c = text[j]
        if c == "\\":
            buf.append(text[j:j + 2])
            j += 2
            continue
        if c == q:
            return "".join(buf), j + 1
        if c == "$" and j + 1 < len(text) and text[j + 1] == "{":
            end = _skip_interp(text, j + 1)
            raw = text[j + 2:end - 1].strip()
            if raw == "BASE":                      # `${BASE}/x` 的前缀，不是路径参数
                j = end
                continue
            # 插值生成**查询串**时（含 '?' 且不引入路径段）不该占一个路径位：
            #   `/datasets${qs ? `?${qs}` : ''}`   → /datasets      （不是 /datasets*）
            #   `/datasets/${encodeURIComponent(id)}` → /datasets/*  （真路径参数）
            buf.append("" if ("?" in raw and "/" not in raw) else "*")
            j = end
            continue
        buf.append(c)
        j += 1
    return "".join(buf), j


def _skip_interp(text: str, i: int) -> int:
    """i 处为 ``{``（模板插值起点），返回插值结束后的下标。"""
    depth = 0
    j = i
    while j < len(text):
        c = text[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        elif c in "'\"`":
            _, j = _scan_string(text, j)
            continue
        j += 1
    return j


def _call_args(text: str, i: int) -> str:
    """i 处为 ``(``，返回该调用的**参数文本**（到配平的右括号，不含外层括号）。

    ⚠ 必须按调用边界取 method：此前用"从路径串往后 200 字符"取，
    会**读到下一个调用的** ``{ method: 'POST' }``（实测把 GET /system/info
    判成 POST）。括号配平 + 跳过字符串才是对的。
    """
    depth = 0
    j = i
    start = i + 1
    while j < len(text):
        c = text[j]
        if c in "'\"`":
            _, j = _scan_string(text, j)
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[start:j]
        j += 1
    return text[start:]


def _skip_angle(text: str, i: int) -> int:
    """i 处为 ``<``（泛型起点），返回泛型结束后的下标（尖括号配平）。

    为什么不能写 ``<[^{]*?>``：真实代码里有
    ``request<Dataset & { parse?: { notes?: string[] } }>(...)`` —— 泛型里带
    对象类型（含 ``{``）。按"泛型内不含 { 」的假设写正则会**整条漏掉**，
    守卫于是一条都不报（假绿）。实测正是这条让改后端路由没被抓出来。
    """
    depth = 0
    j = i
    while j < len(text):
        c = text[j]
        if c in "'\"`":
            _, j = _scan_string(text, j)
            continue
        if c == "<":
            depth += 1
        elif c == ">":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return j


def frontend_calls(text: str) -> list[tuple[str, str, int]]:
    """[(路径, 方法, 行号)]。"""
    out: list[tuple[str, str, int]] = []
    for m in _ID_RE.finditer(text):
        i = m.end()
        while i < len(text) and text[i] in " \t\r\n":
            i += 1
        if i < len(text) and text[i] == "<":
            i = _skip_angle(text, i)
        while i < len(text) and text[i] in " \t\r\n":
            i += 1
        if i >= len(text) or text[i] != "(":
            continue
        args = _call_args(text, i)
        k = 0
        while k < len(args) and args[k] not in "'\"`":
            k += 1
        if k >= len(args):
            continue
        s, _ = _scan_string(args, k)
        mm = _METHOD_RE.search(args)
        # requestForm 内部固定走 POST（multipart 出口），不写 method 也是 POST
        default = "POST" if m.group(1) == "requestForm" else "GET"
        out.append((norm_path(s), mm.group(1) if mm else default,
                    text[:m.start()].count("\n") + 1))
    # 直接的 fetch(`${BASE}/...`)（SSE / 导出等绕过 request 的出口）
    for m in _FETCH_RE.finditer(text):
        s, _ = _scan_string(text, m.start(1))      # group(1) 即模板串的反引号
        out.append((norm_path(s), "GET", text[:m.start()].count("\n") + 1))
    return out


def load_frontend_calls(root: str = ROOT) -> list[tuple[str, str, str]]:
    d = os.path.join(root, "web", "frontend", "src")
    out: list[tuple[str, str, str]] = []
    if not os.path.isdir(d):
        return out
    for dp, dn, fs in os.walk(d):
        dn[:] = [x for x in dn if x not in ("node_modules", "dist", "build")]
        for f in sorted(fs):
            if not f.endswith((".ts", ".tsx")):
                continue
            if ".test." in f:
                continue
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, d).replace(os.sep, "/")
            with open(p, encoding="utf-8") as fh:
                for path, method, line in frontend_calls(fh.read()):
                    out.append((path, method, "%s:%d" % (rel, line)))
    return out


def check(fe, be):
    """fe: [(path, method, where)]；be: {(path, method)}。"""
    if not be:
        bad("后端路由集合非空", "未解析到任何 @bp.* 路由 —— 解析逻辑可能已失效")
        return 1
    if not fe:
        bad("前端调用集合非空", "未解析到任何 request()/fetch 调用 —— 解析逻辑可能已失效")
        return 1
    missing = [(p, m, w) for (p, m, w) in fe if (p, m) not in be]
    if missing:
        for p, m, w in missing[:12]:
            bad("前端调用 %s %s" % (m, p), "后端无此路由（%s）" % w)
        if len(missing) > 12:
            print("  …… 另有 %d 条" % (len(missing) - 12))
    else:
        ok("前端 %d 条 API 调用全部能在后端找到（路径+方法）" % len(fe))
    # 反向只列信息
    used = {p for (p, _m, _w) in fe}
    unused = sorted({p for (p, _m) in be} - used)
    if unused:
        print("  [信息] 后端有、前端未调的路由 %d 条（由外壳/运维调用属正常，不判红）：%s%s"
              % (len(unused), "、".join(unused[:8]), " ……" if len(unused) > 8 else ""))
    return len(missing)


def main():
    print("===== verify_api_routes（J3 · 前后端 API 路由契约）=====")
    be = load_backend_routes(ROOT)
    fe = load_frontend_calls(ROOT)
    print("  [信息] 后端路由 %d 条 · 前端调用 %d 条" % (len(be), len(fe)))
    if len(fe) < MIN_EXPECTED_CALLS:
        bad("前端调用条数达到下限（防解析退化导致假绿）",
            "仅解析到 %d 条，低于下限 %d —— 解析器多半漏了某些写法（如泛型含对象类型）"
            % (len(fe), MIN_EXPECTED_CALLS))
    check(fe, be)
    passed, failed, _skipped = _lib.counts()
    print("----- 结果：%d PASS / %d FAIL -----" % (passed, failed))
    return 1 if failed else 0


# --------------------------------------------------------------------------- #
# 判别力自检：注入缺陷必须让**生产解析/判据**判红
# --------------------------------------------------------------------------- #
_BE = '''
@bp.get("/health")
@bp.get("/datasets")
@bp.get("/tasks/<task_id>/events")
@bp.post("/datasets/<dataset_id>/validate")
@bp.route("/legacy", methods=["POST"])
'''

_FE = '''
  datasets: () => request<Dataset>('/datasets'),
  validate: (id: string) => request<ValidationResult>(
    `/datasets/${encodeURIComponent(id)}/validate`, { method: 'POST' }),
  legacy: () => request<void>('/legacy', { method: 'POST' }),
  events: (id) => fetch(`${BASE}/tasks/${id}/events?since=0`),
'''


def selftest():
    print("===== _verify_api_routes · 判别力自检 =====")
    results = []

    def case(name, fn, should_fail):
        # 存快照 → 清零 → 静音跑 → 取增量 → 还原（收敛前这段在本脚本里手写，见 tools/_lib.py）
        _p, f = _lib.quiet(fn)
        good = ((f > 0) == should_fail)
        results.append(good)
        print("  %s  %-46s 期望%s / 实际%s"
              % ("PASS" if good else "FAIL", name,
                 "判红" if should_fail else "判绿",
                 "判红" if f > 0 else "判绿"))

    def run(fe_text, be_text):
        check(frontend_calls(fe_text), backend_routes(be_text))

    case("正常两端（不得误报）", lambda: run(_FE, _BE), False)
    case("后端改路由路径 → 判红",
         lambda: run(_FE, _BE.replace("/datasets/<dataset_id>/validate",
                                      "/datasets/<dataset_id>/check")), True)
    case("前端写了一条后端没有的路径 → 判红",
         lambda: run(_FE + "\n  ghost: () => request<void>('/ghost'),\n", _BE), True)
    # 方法不匹配：把 POST 去掉（退化为默认 GET），后端只有 POST ⇒ 应判红
    _NO_POST = _FE.replace("`/datasets/${encodeURIComponent(id)}/validate`, { method: 'POST' })",
                           "`/datasets/${encodeURIComponent(id)}/validate`)")
    assert _NO_POST != _FE, "自检夹具的替换未命中（源码文案变了，判据会退化为恒绿）"
    case("HTTP 方法不匹配 → 判红", lambda: run(_NO_POST, _BE), True)
    case("仅查询串不同 → 判绿（?a=1 不该红）",
         lambda: run(_FE + "\n  q: () => request<void>('/ping?status=ok'),\n",
                     _BE + '\n@bp.get("/ping")\n'), False)
    good = sum(1 for r in results if r)
    print("----- 自检：%d/%d 符合预期 -----" % (good, len(results)))
    return 0 if good == len(results) else 2


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    sys.exit(main())
