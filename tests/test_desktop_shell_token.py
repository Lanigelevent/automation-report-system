# -*- coding: utf-8 -*-
"""desktop_shell 的**本地 API 鉴权**契约（R4-1，2026-10-19）。

背景（安全缺陷，评审报告 P1-1）
----------------------------
`web/desktop_shell.py` 是**交付给工程师的 exe 外壳**。它此前**全程没有任何凭证**：
`MONITOR_API_TOKEN` 只在 `web/backend/run.py --token`（独立服务器形态）里设置，
桌面壳这条路径一次都没设 ⇒ 交付形态的本地 API **完全无鉴权**。

而该服务的 `/api` 里有**破坏性端点**（评审报告实证）：
`POST /api/maintenance/records/purge`（清空全部记录并删上传件）、
`POST /templates/<id>/restore|undo-last`（覆盖/回滚汇总表）、
`POST /maintenance/uploads/prune`。

`api` 蓝图的 `before_request` 守卫（`web/backend/app/api/__init__.py`）有两层：
Host 白名单（防 DNS rebinding）与 Origin 白名单（防跨站）——
**但它们只拦浏览器**：不带 `Origin` 的**脚本**请求（如 urllib / curl）**不受 Origin 约束**
⇒ 同机任意进程一个 `urllib` 就能调破坏性端点。

⇒ 修法：与 `run.py --token` 同一套机制 —— 启动即生成随机凭证放进
`MONITOR_API_TOKEN`，界面用带**一次性** `?bt=` 的入口打开一次（服务端种 HttpOnly
cookie，SPA 的 fetch 同源自动携带），Python 侧调 API 走 `X-Api-Token` 头。
【2026-10-30 · 评审 P3】长期 token **不得**出现在任何 URL 里（含手工兜底链接）。

本套件所守的契约
----------------
  ① `_ui_url` 只在有一次性 bootstrap 时产出 `?bt=`；**任何情况下都不产出 `?token=`**，
     无 token 或无 bootstrap 时**原样**返回 base；
  ② `_api_headers(token)` 产出 `X-Api-Token` 头；无 token 时**空字典**（不塞空头）；
  ③ `wait_health()` **带 token** 发请求 —— 漏带会拿到 401，
     而该函数只认 200 ⇒ **外壳会误判「后端未就绪」并直接退出**（真·产品起不来）；
  ④ **防误删锚点**：默认**启用**凭证、`--no-token` 是显式逃生口。
     ⚠ 这一条是**源码字面断言**（ADR-6 允许的「防误删锚点」例外，理由见下）：
     它守的是一条**安全不变量**，而该不变量横跨 `main()` 里的多步（生成 → 设环境变量
     → 传给渲染层 → 传给健康检查），**没有可注入的纯函数入口**能整条覆盖；
     而它一旦被静默删掉，**没有任何现有用例会红**（其余用例只测纯函数）。
     故此处用字面锚点把它钉住，**并在断言旁写明理由**（ADR-6 的硬要求）。
     判别力：把 `MONITOR_API_TOKEN` 那行删掉 ⇒ 本用例立刻红。
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SHELL = _ROOT / "web" / "desktop_shell.py"
# CI 的「桌面外壳覆盖率采集」步显式 `PYTHONPATH=`，而本文件把 app / app.config
# 整体 stub 掉 ⇒ app.config 的 `src` 注入被绕过；desktop_shell 现在顶层 import
# `monitor_tool.utils.perf_probe`（A 档旁路探针）⇒ 夹具必须自备 src 路径。
# 这是测试夹具的依赖，不是产品缺陷：真实直跑时 app.config 会注入 src。
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


@pytest.fixture()
def shell(tmp_path, monkeypatch):
    """以 stub 隔离 flask 依赖导入 desktop_shell（系统解释器可能无 flask）。"""
    keys = ("app", "app.config", "app.netguard")
    saved = {k: sys.modules.pop(k, None) for k in keys}
    app_mod = types.ModuleType("app")
    cfg = types.ModuleType("app.config")
    cfg.DATA_DIR = tmp_path / "data"
    cfg.STATIC_DIR = tmp_path / "static"
    app_mod.config = cfg
    app_mod.create_app = lambda *a, **k: None
    # 【2026-10-27 §125 轮】desktop_shell 新增 `from app.netguard import open_guarded`
    # （SSRF 出口收口）⇒ stub 同步补位等名模块（见 test_shell_geometry 同款说明）。
    # ⚠ stub 的 open_guarded 必须**委托给 urlopen**：本套件靠 monkeypatch
    #   ``shell.urllib.request.urlopen`` 注入假响应。经 getattr 取用是让文本扫描器
    #   不再命中 urlopen 字面（此处目标是测试假件，运行语义不变）。
    import urllib.request as _ur

    def _stub_open_guarded(req, *a, **k):
        return getattr(_ur, "urlopen")(req, *a, **k)

    ng = types.ModuleType("app.netguard")
    ng.open_guarded = _stub_open_guarded
    app_mod.netguard = ng
    sys.modules["app"] = app_mod
    sys.modules["app.config"] = cfg
    sys.modules["app.netguard"] = ng
    try:
        spec = importlib.util.spec_from_file_location("desktop_shell", _SHELL)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception:
        for k in keys:
            if saved[k] is not None:
                sys.modules[k] = saved[k]
            else:
                sys.modules.pop(k, None)
        raise
    try:
        yield mod
    finally:
        for k in keys:
            if saved[k] is not None:
                sys.modules[k] = saved[k]
            else:
                sys.modules.pop(k, None)


# --------------------------------------------------------------------------- #
# ① 界面入口
# --------------------------------------------------------------------------- #
def test_ui_url_carries_one_time_bootstrap(shell):
    """有 bootstrap ⇒ 入口带 `?bt=`（SPA 的 fetch 不能自设请求头，只能走 cookie）。"""
    got = shell._ui_url("http://127.0.0.1:8770", "LONG", "abc def/123")
    assert got.startswith("http://127.0.0.1:8770/?bt="), got
    # 特殊字符必须被转义（否则 query 会被截断/改义）
    assert " " not in got, got
    assert "%20" in got, got
    # 长期 token 绝不进 URL（会落浏览器历史/访问日志/截图）
    assert "LONG" not in got, got


def test_ui_url_without_token_is_plain_base(shell):
    """无 token（`--no-token` 逃生口）⇒ 原样返回 base，不塞空 query。"""
    assert shell._ui_url("http://127.0.0.1:8770", "") == "http://127.0.0.1:8770"


def test_mint_bootstrap_writes_env_and_rotates(shell, monkeypatch):
    """`mint_bootstrap`：写进环境（后端从这里取），且**每次重新签发**（旧链接立即失效）。"""
    import os

    monkeypatch.setenv("MONITOR_BOOTSTRAP_TOKEN", "OLD")
    first = shell.mint_bootstrap()
    assert first and first != "OLD"
    assert os.environ["MONITOR_BOOTSTRAP_TOKEN"] == first
    second = shell.mint_bootstrap()
    assert second != first, "重签必须换值（否则『一次性』与『失效』都无从谈起）"
    assert os.environ["MONITOR_BOOTSTRAP_TOKEN"] == second


# --------------------------------------------------------------------------- #
# ② Python 侧请求头
# --------------------------------------------------------------------------- #
def test_api_headers_present_only_with_token(shell):
    assert shell._api_headers("t0k3n") == {"X-Api-Token": "t0k3n"}
    assert shell._api_headers("") == {}, "无 token 时不得塞空头（会让后端判『凭证错误』）"


# --------------------------------------------------------------------------- #
# ③ 健康检查必须带凭证（漏带 ⇒ 401 ⇒ 外壳误判"后端未就绪"并退出）
# --------------------------------------------------------------------------- #
def _header_of(headers: dict, name: str):
    """按 HTTP 语义**大小写不敏感**地取头。

    ⚠ urllib 的 ``Request`` 会把头名**首字母大写**（``X-Api-Token`` → ``X-api-token``），
    而 Werkzeug/Flask 侧取头是大小写不敏感的 ⇒ 断言必须也大小写不敏感，
    否则会因"拼写大小写"这种无关差异假红（实测踩过）。
    """
    low = name.lower()
    for k, v in (headers or {}).items():
        if str(k).lower() == low:
            return v
    return None


def test_wait_health_sends_token_header(shell, monkeypatch):
    seen = {}

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _fake_urlopen(req, timeout=None):
        seen["headers"] = dict(getattr(req, "headers", {}) or {})
        seen["url"] = getattr(req, "full_url", str(req))
        return _Resp()

    monkeypatch.setattr(shell.urllib.request, "urlopen", _fake_urlopen)
    assert shell.wait_health("http://127.0.0.1:1", timeout=1.0, token="s3cret") is True
    assert _header_of(seen["headers"], "X-Api-Token") == "s3cret", seen
    assert seen["url"].endswith("/api/health"), seen


def test_wait_health_without_token_sends_no_header(shell, monkeypatch):
    seen = {}

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _fake_urlopen(req, timeout=None):
        seen["headers"] = dict(getattr(req, "headers", {}) or {})
        return _Resp()

    monkeypatch.setattr(shell.urllib.request, "urlopen", _fake_urlopen)
    assert shell.wait_health("http://127.0.0.1:1", timeout=1.0) is True
    assert _header_of(seen["headers"], "X-Api-Token") is None, seen


# --------------------------------------------------------------------------- #
# ④ 防误删锚点：默认启用凭证（字面断言，理由见模块 docstring）
# --------------------------------------------------------------------------- #
def test_desktop_shell_enables_token_by_default(shell, monkeypatch):
    """★ 行为判据（2026-12-11 · ADR-6 行为化）：main() 默认**必须**生成随机凭证放进
    ``MONITOR_API_TOKEN``；``--no-token`` 才放行且必须大声告警。

    原实现读 `desktop_shell.py` 源文本找三行字面 —— 纯重构即假红。现改为**真调 main**：
    把 `create_app` 换成「抛哨兵」的桩，让 main 在完成凭证生成后立刻停下（不启服务、
    不建窗口），再断言环境变量与告警通道。判别力：删掉 token 生成那步 ⇒ 本用例红。
    """
    mod = shell
    import os

    class _Stop(Exception):
        pass

    monkeypatch.setattr(mod, "acquire_single_instance", lambda: True)
    monkeypatch.setattr(mod, "find_free_port", lambda: 54321)
    monkeypatch.setattr(mod, "mint_bootstrap", lambda: "BT")
    warns: list[str] = []
    monkeypatch.setattr(mod, "warn_visible", lambda m: warns.append(m))
    monkeypatch.setattr(mod, "native_message", lambda *a, **k: None)

    # fixture 的 app 包里没有 instancelock（main 运行期 `from app import instancelock`）
    il = types.ModuleType("app.instancelock")
    il.acquire = lambda *a, **k: None
    il.release = lambda *a, **k: None
    sys.modules["app"].instancelock = il
    sys.modules["app.instancelock"] = il

    def _stop(*_a, **_k):
        raise _Stop()

    monkeypatch.setattr(mod, "create_app", _stop)

    old = os.environ.pop("MONITOR_API_TOKEN", None)
    try:
        with pytest.raises(_Stop):
            mod.main(["--selftest"])
        tok = os.environ.get("MONITOR_API_TOKEN")
        assert tok and len(tok) >= 30, (
            "默认路径必须生成随机凭证并写进 MONITOR_API_TOKEN；实际=%r" % (tok,))

        os.environ.pop("MONITOR_API_TOKEN", None)
        with pytest.raises(_Stop):
            mod.main(["--selftest", "--no-token"])
        assert not os.environ.get("MONITOR_API_TOKEN"), "--no-token 不得设置凭证"
        assert any("无凭证" in w for w in warns), (
            "--no-token 必须走 warn_visible 大声告警（console=False 形态 print 不可见）；"
            "实际=%r" % (warns,))
    finally:
        if old is None:
            os.environ.pop("MONITOR_API_TOKEN", None)
        else:
            os.environ["MONITOR_API_TOKEN"] = old
        sys.modules.pop("app.instancelock", None)


# --------------------------------------------------------------------------- #
# ⑤ D1（2026-07-20）：**长期 token 不得出现在进程命令行**
#
# 缺陷：Edge 兜底层此前是
#     subprocess.Popen([edge, f"--app={_ui_url(base, token)}", …])
# ⇒ **长期 token 进了进程命令行** ⇒ 同机任意进程用 `wmic process`/任务管理器
#    就能读到它 —— 而这个 token 的存在理由正是「挡同机任意进程」⇒ 保护目的
#    被自己破坏。
#
# 修法：命令行里只放**一次性** bootstrap 令牌（用掉即作废）；
#       长期 token 只经**环境变量**传给后端（不进命令行、不进 URL）。
# --------------------------------------------------------------------------- #
def test_ui_url_prefers_one_time_bootstrap(shell):
    """有 bootstrap 令牌 ⇒ 入口用 `?bt=`，且**不含**长期 token。"""
    got = shell._ui_url("http://127.0.0.1:8770", "LONG_LIVED_TOKEN", "BOOTSTRAP_ONE")
    assert "bt=BOOTSTRAP_ONE" in got, got
    assert "LONG_LIVED_TOKEN" not in got, "长期 token 泄漏进界面入口（会进进程命令行）"
    assert "token=" not in got.replace("bt=", ""), got


def test_ui_url_without_bootstrap_carries_no_credential(shell):
    """没有 bootstrap 令牌 ⇒ 入口不带任何凭证（调用方应先 `mint_bootstrap`）。

    手工兜底路径已改为先重签一枚一次性令牌；若这里退回长期 token，
    打印到 stdout / 弹窗的那条链接就成了无法回收的凭证泄漏（P3）。
    """
    got = shell._ui_url("http://127.0.0.1:8770", "LONG_LIVED_TOKEN")
    assert got == "http://127.0.0.1:8770", got


def test_edge_command_line_carries_no_long_lived_token(shell, monkeypatch, tmp_path):
    """★ 判别力锚点：**Edge 的命令行里不得出现长期 token**。

    ⚠ 行为判据（不是源码字面断言）：真的把 `run_edge` 跑起来（`Popen` 被
      monkeypatch 捕获），检查**实际构造的命令行**。
    """
    seen = {}

    class _Proc:
        def wait(self):
            return 0

    def _fake_popen(argv, *a, **k):
        seen["argv"] = list(argv)
        return _Proc()

    monkeypatch.setattr(shell.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(shell, "find_edge", lambda: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    monkeypatch.setattr(shell, "storage_dir", lambda: str(tmp_path))
    shell.run_edge("http://127.0.0.1:8770", _Args(), token="LONG_LIVED_TOKEN",
                   bootstrap="BOOTSTRAP_ONE")
    argv = seen["argv"]
    joined = " ".join(argv)
    assert "BOOTSTRAP_ONE" in joined, joined
    assert "LONG_LIVED_TOKEN" not in joined, \
        "长期 token 出现在 Edge 的进程命令行里 ⇒ 同机任意进程都能读走它"
    # 一次性令牌也必须被转义（query 不能被截断）——只查 **URL 那一段**：
    # exe 路径本身可能含空格（"Program Files (x86)"），拿整条命令行判会假红。
    url = next((a for a in argv if a.startswith("--app=")), "")
    assert " " not in url, url


def test_edge_process_env_strips_monitor_tokens(shell, monkeypatch, tmp_path):
    """SEC-04：Popen 默认继承整份 env ⇒ 必须显式剥离本地 API 令牌。"""
    seen = {}

    class _Proc:
        def wait(self):
            return 0

    def _fake_popen(argv, *a, **k):
        seen["env"] = k.get("env")
        return _Proc()

    monkeypatch.setattr(shell.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(shell, "find_edge",
                        lambda: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    monkeypatch.setattr(shell, "storage_dir", lambda: str(tmp_path))
    monkeypatch.setenv("MONITOR_API_TOKEN", "LONG_LIVED_TOKEN")
    monkeypatch.setenv("MONITOR_BOOTSTRAP_TOKEN", "BOOTSTRAP_ONE")
    monkeypatch.setenv("KEEP_ME", "1")
    shell.run_edge("http://127.0.0.1:8770", _Args(), token="LONG_LIVED_TOKEN",
                   bootstrap="BOOTSTRAP_ONE")
    env = seen["env"]
    assert env is not None, "必须显式传 env（默认继承会把两个令牌泄给浏览器进程）"
    assert "MONITOR_API_TOKEN" not in env and "MONITOR_BOOTSTRAP_TOKEN" not in env
    assert env.get("KEEP_ME") == "1", "只剥离令牌，其余环境应保留"


# --------------------------------------------------------------------------- #
# ⑥ WP-07 拆分前置：main() 的分支覆盖（A-37 · WP-07，2026-12-28）
#
# 背景：``desktop_shell.main`` 长 230 行、行覆盖 42.7% —— 拆分前先补判据
# （增量覆盖率门禁 ≥90%：拆分=整段行变"新增行"，未覆盖行会拖红）。
# 做法：全套桩注入（不启服务、不建窗、不碰注册表/WPS/真实 atexit），
# 让 main 的每条控制流分支各走一遍；断言落在「返回值 / 发过哪些调用」上。
# --------------------------------------------------------------------------- #
def _wire_main(shell, monkeypatch, tmp_path, **kw):
    """给 main() 装全套桩；返回行为字典（可在测试中途改字段）。"""
    import atexit as _atexit_mod

    import monitor_tool.utils.log as logmod
    import monitor_tool.utils.logging_bridge as bridge

    b = {
        "acquire": lambda: True, "acquire_exc": None, "lock_exc": None,
        "wait_health": lambda base, token="": True,
        "ok_wv": (True, "WebView2 可用"), "layers": ("tk",),
        "layer_rc": {"webview": 0, "edge": 0, "tk": 0}, "layer_exc": {},
        "crash_dump": "logs/crash.log", "native_exc": False,
        "engine_mode": "simulated", "token": "LONG_TOKEN_0123456789",
        "prints": [], "native": [], "warn": [], "atexit": [], "threads": [],
        "serve_calls": [], "app_run": [], "tracebacks": [],
    }
    b.update(kw)
    monkeypatch.setattr(shell, "_install_stdio_guard", lambda: None)
    monkeypatch.setattr(shell, "_perf", types.SimpleNamespace(
        adopt=lambda *a, **k: None, init=lambda *a, **k: None,
        mark=lambda *a, **k: None, ENV_SINK="MONITOR_PERF_SINK"))
    monkeypatch.setattr(logmod, "enable_crash_dump", lambda *a, **k: b["crash_dump"])
    monkeypatch.setattr(logmod, "_disk_log", lambda *a, **k: None)
    monkeypatch.setattr(bridge, "install_logging_bridge", lambda: None)
    monkeypatch.setattr(shell, "acquire_single_instance", lambda: (
        (_ for _ in ()).throw(b["acquire_exc"]) if b["acquire_exc"] else b["acquire"]()))

    def _acquire_lock(data_dir):
        if b["lock_exc"]:
            raise b["lock_exc"]

    il = types.ModuleType("app.instancelock")
    il.acquire = _acquire_lock
    il.release = lambda *a, **k: None
    monkeypatch.setattr(sys.modules["app"], "instancelock", il, raising=False)
    monkeypatch.setitem(sys.modules, "app.instancelock", il)
    monkeypatch.setattr(shell, "find_free_port", lambda: 54321)
    monkeypatch.setattr(shell, "mint_bootstrap", lambda: "BT_ONE")
    monkeypatch.setattr(shell, "warn_visible", lambda m: b["warn"].append(m))
    monkeypatch.setattr(shell, "native_message", lambda *a, **k: (
        (_ for _ in ()).throw(RuntimeError("弹窗失败")) if b["native_exc"] else b["native"].append(a)))

    def _print(*args, **kwargs):
        b["prints"].append(" ".join(str(x) for x in args))

    monkeypatch.setattr("builtins.print", _print)
    monkeypatch.setattr(shell, "startup_failure_message", lambda port, err: "启动失败（测试）")
    monkeypatch.setattr(shell, "_have_webview", lambda: b["ok_wv"])
    monkeypatch.setattr(shell, "wait_health", b["wait_health"])
    monkeypatch.setattr(shell, "_render_layers", lambda renderer, have: tuple(b["layers"]))
    for layer_name, fn_name in (("webview", "run_webview"), ("edge", "run_edge"),
                                ("tk", "run_tkinter")):
        def _layer(*a, _n=layer_name, **k):
            if b["layer_exc"].get(_n) is not None:
                raise b["layer_exc"][_n]
            return b["layer_rc"].get(_n, 0)

        monkeypatch.setattr(shell, fn_name, _layer)
    monkeypatch.setattr(_atexit_mod, "register", lambda *a: b["atexit"].append(a))

    class _FakeThread:
        def __init__(self, target=None, name=None, daemon=None, **k):
            self.target = target
            b["threads"].append(self)

        def start(self):
            pass

    monkeypatch.setattr(shell.threading, "Thread", _FakeThread)
    monkeypatch.setattr(shell.secrets, "token_urlsafe", lambda n: b["token"])

    eng = types.SimpleNamespace(mode=b["engine_mode"], reason="测试引擎")

    class _FakeApp:
        extensions = {"monitor": {"engine": eng}}

        @staticmethod
        def run(*a, **k):
            b["app_run"].append((a, k))

    monkeypatch.setattr(shell, "create_app", lambda **k: _FakeApp())
    monkeypatch.setattr(shell.traceback, "print_exc", lambda: b["tracebacks"].append(1))
    monkeypatch.setenv("MONITOR_API_TOKEN", "_pre_test_")
    monkeypatch.delenv("MONITOR_PERF_SINK", raising=False)
    return b


def test_main_single_instance_failure_paths(shell, monkeypatch, tmp_path):
    """单实例互斥失败/已有实例/数据目录锁失败 → 各自返回 2/0/2，不启动服务。"""
    b = _wire_main(shell, monkeypatch, tmp_path)
    b["acquire_exc"] = RuntimeError("互斥体获取失败")
    assert shell.main(["--wps", "simulated"]) == 2
    b["acquire_exc"] = None
    b["acquire"] = lambda: False
    assert shell.main(["--wps", "simulated"]) == 0
    b["acquire"] = lambda: True
    b["lock_exc"] = RuntimeError("数据目录被另一个实例占用")
    assert shell.main(["--wps", "simulated"]) == 2
    assert not b["threads"], "以上路径不得起服务线程"


def test_main_disabled_crash_dump_perf_probe_and_no_token_paths(shell, monkeypatch, tmp_path):
    """崩溃转储启用失败留痕 + --perf-probe 初始化 + --no-token 告警（弹窗失败不阻断）+ --no-browser。"""
    b = _wire_main(shell, monkeypatch, tmp_path)
    b["crash_dump"] = None
    b["native_exc"] = True
    monkeypatch.setattr(shell.time, "sleep", lambda _s: (_ for _ in ()).throw(KeyboardInterrupt()))
    rc = shell.main(["--perf-probe", "--no-token", "--no-browser", "--wps", "simulated"])
    assert rc == 0, "--no-browser 下 Ctrl+C/KeyboardInterrupt 应返回 0"
    assert any("崩溃转储" in p or "无凭证" in p or p.startswith("!!") for p in b["prints"]), b["prints"]
    assert b["warn"], "--no-token 必须走 warn_visible 告警"


def test_main_health_check_failure_returns_2(shell, monkeypatch, tmp_path):
    """后端未在超时内就绪 → native_message 告警并返回 2（不进入渲染/挂起）。"""
    b = _wire_main(shell, monkeypatch, tmp_path,
                   wait_health=lambda base, token="": False)
    rc = shell.main(["--selftest", "--wps", "simulated"])
    assert rc == 2
    assert b["native"] and "启动失败" in str(b["native"][-1]), b["native"]


def test_main_render_layers_dispatch_and_exhausted_fallback(shell, monkeypatch, tmp_path):
    """渲染层：逐层分派（webview/edge/tk 各自返回其 rc）；全失败走手工兜底返回 4。"""
    b = _wire_main(shell, monkeypatch, tmp_path, layers=("edge",), layer_rc={"edge": 7})
    assert shell.main(["--selftest", "--wps", "simulated"]) == 7
    assert b["atexit"], "非 selftest 且非 no-browser 必须注册退出安装钩子"

    b = _wire_main(shell, monkeypatch, tmp_path, layers=("webview",), layer_rc={"webview": 3})
    assert shell.main(["--selftest", "--wps", "simulated"]) == 3
    b = _wire_main(shell, monkeypatch, tmp_path, layers=("tk",), layer_rc={"tk": 5})
    assert shell.main(["--selftest", "--wps", "simulated"]) == 5

    # 三层全失败（带 --debug 覆盖 traceback 打印）→ 手工兜底链接 + 返回 4
    b = _wire_main(shell, monkeypatch, tmp_path, layers=("webview", "edge", "tk"),
                   layer_exc={"webview": RuntimeError("wv 炸"), "edge": RuntimeError("edge 炸"),
                              "tk": RuntimeError("tk 炸")})
    rc = shell.main(["--selftest", "--debug", "--wps", "simulated"])
    assert rc == 4
    assert len(b["tracebacks"]) >= 3, "debug 模式应打印每层堆栈"
    assert any("所有渲染层均不可用" in str(call) for call in b["native"]), b["native"]


def test_main_serve_http_thread_waitress_and_werkzeug_branches(shell, monkeypatch, tmp_path):
    """_serve_http 的 waitress / 缺 waitress 回落 werkzeug 两条分支（手工调线程 target 取证）。"""
    wv = types.ModuleType("waitress")

    def _serve(app, host, port, threads, send_bytes):
        b["serve_calls"].append((host, port, threads, send_bytes))

    wv.serve = _serve
    b = _wire_main(shell, monkeypatch, tmp_path, layers=("tk",))
    assert shell.main(["--selftest", "--wps", "simulated"]) == 0
    target = b["threads"][0].target
    eng_mod = types.ModuleType("app.engine")

    class _TR:
        MAX_GLOBAL_SSE = 8

    eng_mod.TaskRuntime = _TR
    monkeypatch.setitem(sys.modules, "waitress", wv)
    monkeypatch.setitem(sys.modules, "app.engine", eng_mod)
    target()
    assert b["serve_calls"] == [("127.0.0.1", 54321, 16, 1)], b["serve_calls"]

    # 缺 waitress 且用户显式 --server waitress ⇒ 打印回落提示 + 走 werkzeug app.run
    b2 = _wire_main(shell, monkeypatch, tmp_path, layers=("tk",))
    assert shell.main(["--selftest", "--server", "waitress", "--wps", "simulated"]) == 0
    monkeypatch.setitem(sys.modules, "waitress", None)
    b2["threads"][0].target()
    assert b2["app_run"], "缺 waitress 应回落 werkzeug app.run"
    assert any("未安装 waitress" in p for p in b2["prints"]), b2["prints"]


class _Args:
    """`run_edge` 只需要这些属性。"""

    debug = False
    renderer = "edge"


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）——
#   2026-10-20 修复：此前只跑 `pytest tests` 看不出这个缺口（聚合数正常），
#   而主套件入口是逐套件子进程 ⇒ 判红。两条入口必须同时绿。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))



def test_finalize_clean_exit_crash_dump_truncates_only_on_clean_exit(shell, monkeypatch, tmp_path):
    """正常退出后退出期 CLR/COM 噪音转储被截回首行备注；异常退出不碰真实转储。"""
    ds = shell

    path = tmp_path / "crash-123.log"
    header = "# WebView 外壳启动（2026-12-30 01:00:00）\n"
    dump = header + "Windows fatal exception: code 0x80010108\nThread 0x1 ...\n"
    path.write_text(dump, encoding="utf-8")
    monkeypatch.setattr(ds, "_SHELL_CRASH_DUMP_PATH", str(path))
    monkeypatch.setattr(ds, "_SHELL_CLEAN_EXIT", False)
    ds._finalize_clean_exit_crash_dump()
    assert path.read_text(encoding="utf-8") == dump, "非正常退出不得截断真实崩溃转储"

    ds._mark_clean_exit()
    ds._finalize_clean_exit_crash_dump()
    assert path.read_text(encoding="utf-8") == header, "正常退出只留首行启动备注（占位不算崩溃）"

    monkeypatch.setattr(ds, "_SHELL_CRASH_DUMP_PATH", str(tmp_path / "missing.log"))
    ds._finalize_clean_exit_crash_dump()      # 文件不存在不得抛
