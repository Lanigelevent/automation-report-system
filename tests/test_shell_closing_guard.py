# -*- coding: utf-8 -*-
"""运行中关闭保护的三态判定（2026-11-22 §389）。

背景（本轮取证的**真缺陷**，fail-open）：``desktop_shell._on_closing`` 原本这样写 ——

    try:
        items = json.loads(...)["data"]["items"]
        running = [t for t in items if t.get("status") in ("queued", "running")]
    except Exception:
        running = []          # ← 问不到就当"没有任务"

于是**后端崩了 / 卡住不回 / 响应形态变了**时，关闭保护**无声失效**：用户关窗
直接中断一小时的任务，而界面全程显示一切正常。本模块 docstring 自己写着
「运行中关闭保护……这是**数据安全项**，不是体验项」，`_on_closing` 的 docstring
也写着「只有后端知道真相」—— 可"问不到真相"时却按最不安全的假设处理。

修法 = 把判定提成纯函数并显式建三态：idle（明确没有）/ running（明确有）/
unknown（**没问到**）。unknown **必须确认**（与 `instancelock` 的
`GetExitCodeProcess` 失败 ⇒ unknown ⇒ 拒绝接管同一取向）。

本套件所守的契约：
  · `closing_decision(None)` ⇒ 必须 ask（**本轮修复的核心**，旧实现放行）；
  · `closing_decision([])` ⇒ 不 ask —— 空列表是"问到了、确实没任务"，
    与 None 语义**相反**；判据若写成 `if not items:` 就会被误读成空闲；
  · 有 queued / running ⇒ ask，且用户可见文案**逐字**不变（不得为改实现改文案）；
  · 终态（succeeded / failed / cancelled / timeout_pending）⇒ 不 ask；
  · 响应形态不对（dict / 字符串）⇒ 归 unknown（宁可多问一句）；
  · `query_task_items` 任何失败 ⇒ 返回 **None**，绝不返回 `[]`
    （返回 `[]` 等于把故障说成"确认无任务"，是本 bug 的另一种写法）。

真机接线（`window.events.closing += _on_closing`、无任务时不弹窗、WM_CLOSE 后
30s 内干净退出）由 `tests/verify_shell_real_machine.py` B/C 段守，此处不造假窗口。
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import sys
import threading
import types
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SHELL = _ROOT / "web" / "desktop_shell.py"
# 与 test_shell_geometry.py 同一理由：本夹具 stub 掉 app / app.config（隔离 flask），
# 于是 app.config 对 src 的注入被绕过 ⇒ 自备 src 路径（desktop_shell 顶层 import
# `monitor_tool.utils.perf_probe`）。
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


@contextlib.contextmanager
def _open_guarded_real(req, timeout=5):
    """生产 `app.netguard.open_guarded` 的最小等价物：校验后 urlopen。

    夹具只隔离 flask（`app/__init__` 才是重的），**不隔离 HTTP** ——
    否则 `query_task_items` 的解析与失败分支就测不到真东西了。
    """
    with urllib.request.urlopen(req, timeout=timeout) as r:
        yield r


@pytest.fixture()
def shell(tmp_path):
    """以 stub 隔离 flask 依赖导入 desktop_shell（系统解释器无 flask）。

    与 `tests/test_shell_geometry.py` 同款手法（那边已有还原断言的详细论证，
    此处不重复）；注入键**写死**并在 teardown 还原，避免污染同进程后续 import。
    """
    keys = ("app", "app.config", "app.netguard")
    saved = {k: sys.modules.pop(k, None) for k in keys}
    app_mod = types.ModuleType("app")
    cfg = types.ModuleType("app.config")
    cfg.DATA_DIR = tmp_path / "data"
    cfg.STATIC_DIR = tmp_path / "static"
    app_mod.config = cfg
    app_mod.create_app = lambda *a, **k: None
    ng = types.ModuleType("app.netguard")
    ng.open_guarded = _open_guarded_real
    app_mod.netguard = ng
    sys.modules["app"] = app_mod
    sys.modules["app.config"] = cfg
    sys.modules["app.netguard"] = ng
    try:
        spec = importlib.util.spec_from_file_location("desktop_shell_closing", _SHELL)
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
# 1. 三态判定的分界线：None（未知）与 []（空闲）**语义相反**
# --------------------------------------------------------------------------- #
def test_unknown_when_query_failed_must_ask(shell):
    """🔴 本轮修复的核心：问不到 ⇒ **必须**确认，不得当成"没有任务"。"""
    d = shell.closing_decision(None)
    assert d["kind"] == shell.CLOSING_UNKNOWN
    assert d["ask"] is True, "问不到任务状态时必须弹确认（旧实现放行 = 保护静默失效）"
    assert d["title"] == "无法确认任务状态"
    # 文案要让用户知道"为什么问我"以及"关了会怎样"，否则他只是盲点一下"是"
    assert "无法确认" in d["message"]
    assert "中断执行" in d["message"]
    assert "确定要关闭吗？" in d["message"]


def test_empty_list_is_idle_not_unknown(shell):
    """空列表 = 问到了、确实没任务 ⇒ 不打扰用户。

    判别力：把判据写成 `if not items:` 会把本用例判红（未知被读成空闲的那一半），
    而 `test_unknown_when_query_failed_must_ask` 判红另一半 —— 两条一起才钉住。
    """
    d = shell.closing_decision([])
    assert d["kind"] == shell.CLOSING_IDLE
    assert d["ask"] is False


def test_malformed_response_treated_as_unknown(shell):
    """响应形态变了（dict / 字符串）也属"说不清" ⇒ 归 unknown，宁可多问一句。"""
    for bad in ({"items": []}, "[]", 42):
        d = shell.closing_decision(bad)
        assert d["kind"] == shell.CLOSING_UNKNOWN, f"{bad!r} 应判未知"
        assert d["ask"] is True


# --------------------------------------------------------------------------- #
# 2. 有任务在跑：弹确认且**用户可见文案逐字不变**
# --------------------------------------------------------------------------- #
def test_running_asks_with_unchanged_wording(shell):
    """文案是 golden 断言 —— 用户可见文本不得为了改实现而变。

    这里刻意把整段抄下来：若将来有人顺手润色文案，本用例会红，逼他显式承认
    "这是用户可见变更"（而不是让文案悄悄漂移）。
    """
    items = [{"id": "t1", "status": "running"}, {"id": "t2", "status": "queued"}]
    d = shell.closing_decision(items)
    assert d["kind"] == shell.CLOSING_RUNNING
    assert d["ask"] is True
    assert d["title"] == "任务执行中"
    assert d["message"] == (
        "仍有 2 个报表任务在执行中。\n\n"
        "现在关闭会中断执行；已写入的数据不会丢失，"
        "但本次报表将不完整（可稍后在浏览器端重新发起）。\n\n"
        "确定要关闭吗？"
    )


def test_running_count_only_counts_queued_and_running(shell):
    """终态不算"在执行"，否则每次关窗都白弹一次（保护用滥 = 用户学会盲点"是"）。"""
    items = [
        {"status": "succeeded"}, {"status": "failed"}, {"status": "cancelled"},
        {"status": "timeout_pending"}, {"status": "running"},
    ]
    d = shell.closing_decision(items)
    assert d["ask"] is True
    assert "仍有 1 个" in d["message"]


def test_terminal_only_is_idle(shell):
    d = shell.closing_decision([{"status": "succeeded"}, {"status": "failed"}])
    assert d["ask"] is False


def test_non_dict_entries_do_not_crash(shell):
    """列表里混入非 dict（后端字段演化）⇒ 不崩，按状态照判。"""
    d = shell.closing_decision([None, "running", {"status": "running"}])
    assert d["ask"] is True
    assert "仍有 1 个" in d["message"]


# --------------------------------------------------------------------------- #
# 3. query_task_items：失败必须返回 None，不能返回 []
# --------------------------------------------------------------------------- #
class _Handler(BaseHTTPRequestHandler):
    payload: dict | None = None
    status: int = 200

    def do_GET(self):  # noqa: N802 —— BaseHTTPRequestHandler 的固定命名
        body = json.dumps(self.payload if self.payload is not None else {}).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):  # 静音：测试输出里不要 httplib 的访问日志
        pass


@contextlib.contextmanager
def _serve(payload, status=200):
    handler = type("_H", (_Handler,), {"payload": payload, "status": status})
    srv = HTTPServer(("127.0.0.1", 0), handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


def test_query_returns_items_on_success(shell):
    items = [{"id": "t1", "status": "running"}]
    with _serve({"data": {"items": items}}) as base:
        assert shell.query_task_items(base, "tok") == items


def test_query_returns_none_on_http_error(shell):
    """500 ⇒ None（未知），**不是** []（空闲）。这是本 bug 的关键分界。"""
    with _serve({"error": "boom"}, status=500) as base:
        assert shell.query_task_items(base, "tok") is None


def test_query_returns_none_on_missing_field(shell):
    """响应缺 `data.items` ⇒ None，不得抛、也不得当成空队列。"""
    with _serve({"data": {}}) as base:
        assert shell.query_task_items(base, "tok") is None


def test_query_returns_none_when_unreachable(shell):
    """连不上（端口 1 必拒）⇒ None。"""
    assert shell.query_task_items("http://127.0.0.1:1", "tok") is None


# --------------------------------------------------------------------------- #
# 3b. closing_guard：整条链（查后端 → 三态）**行为**验证
#
# 为什么单拉这一层：`_on_closing` 是 `main()` 里的闭包，测不到。若"查询 + 判定"
# 留在闭包里，就只能靠文本断言 —— 而文本断言查不出"接线在、但把失败当成空队列"
# 这一形状，**本轮的真缺陷正是这个形状**。所以把整条链提成函数并真跑 HTTP。
# --------------------------------------------------------------------------- #
def test_guard_unknown_when_backend_errors(shell):
    """🔴 端到端：后端 500 ⇒ 必须确认（旧实现这里直接放行）。"""
    with _serve({"error": "boom"}, status=500) as base:
        d = shell.closing_guard(base, "tok")
    assert d["kind"] == shell.CLOSING_UNKNOWN
    assert d["ask"] is True


def test_guard_unknown_when_backend_unreachable(shell):
    """连不上（后端崩了）⇒ 同样必须确认，而不是"没有任务"。"""
    d = shell.closing_guard("http://127.0.0.1:1", "tok")
    assert d["kind"] == shell.CLOSING_UNKNOWN
    assert d["ask"] is True


def test_guard_running_when_backend_reports_task(shell):
    with _serve({"data": {"items": [{"status": "running"}]}}) as base:
        d = shell.closing_guard(base, "tok")
    assert d["kind"] == shell.CLOSING_RUNNING
    assert "仍有 1 个" in d["message"]


def test_guard_idle_when_backend_reports_empty(shell):
    """后端正常且确实没任务 ⇒ 不打扰用户（防把保护用滥）。"""
    with _serve({"data": {"items": []}}) as base:
        d = shell.closing_guard(base, "tok")
    assert d["kind"] == shell.CLOSING_IDLE
    assert d["ask"] is False


# --------------------------------------------------------------------------- #
# 3c. confirm_keep_closing：真正弹窗那 4 行（此前只有真机 E2E 走得到）
# --------------------------------------------------------------------------- #
class _FakeWindow:
    """假窗口：只实现 `create_confirmation_dialog`，并记录被调用的次数。"""

    def __init__(self, answer=True, boom=False):
        self.answer, self.boom, self.calls = answer, boom, 0

    def create_confirmation_dialog(self, title, message):
        self.calls += 1
        if self.boom:
            raise RuntimeError("webview 已销毁")
        return self.answer


def test_confirm_skips_dialog_when_not_asking(shell):
    """不该问的时候**一次都不许弹**（弹了就白打扰用户）。"""
    win = _FakeWindow()
    assert shell.confirm_keep_closing(win, shell.closing_decision([])) is True
    assert win.calls == 0


def test_confirm_respects_user_cancel(shell):
    """用户点"取消"⇒ 必须拦下（返回 False），这是保护生效的唯一可见证据。"""
    win = _FakeWindow(answer=False)
    d = shell.closing_decision([{"status": "running"}])
    assert shell.confirm_keep_closing(win, d) is False
    assert win.calls == 1


def test_confirm_falls_back_to_native_when_webview_dialog_raises(shell, monkeypatch):
    """webview 弹窗抛异常（窗口销毁期常见）⇒ 回落原生 MessageBox，且**尊重它的答案**。

    这里必须双向验：只验"回落被调用"是恒真（返回 True 也算调用过）。
    """
    win = _FakeWindow(boom=True)
    d = shell.closing_decision(None)
    seen = {}

    def _native(title, message):
        seen["args"] = (title, message)
        return False          # 用户在原生框里点了"否"

    monkeypatch.setattr(shell, "native_message_yesno", _native)
    assert shell.confirm_keep_closing(win, d) is False
    assert seen["args"] == (d["title"], d["message"])

    monkeypatch.setattr(shell, "native_message_yesno", lambda t, m: True)
    assert shell.confirm_keep_closing(win, d) is True


# --------------------------------------------------------------------------- #
# 4. 接线回归：`_on_closing` 不许再出现"失败即空闲"的写法
# --------------------------------------------------------------------------- #
def test_on_closing_has_no_fail_open_fallback(shell):
    """结构断言（防回退）：`_on_closing` 必须走 `closing_guard` + `confirm_keep_closing`。

    这一条是**接线**判据（行为判据在上面 3b/3c）；本仓既有做法同
    `test_execution_layer_uniqueness` 的接线三连。
    """
    src = _SHELL.read_text(encoding="utf-8")
    assert "confirm_keep_closing(window, closing_guard(base, token))" in src
    # ⚠ 只查**代码行**：本文件注释里引用过旧写法（`running = []`）作反例说明，
    #   直接 `in src` 会被自己的注释命中（本轮实测当场踩到，与"检索栏不足 8 批次"
    #   同型：先想清楚"命中意味着什么"，再写断言）。
    code_lines = [ln.strip() for ln in src.splitlines()
                  if not ln.strip().startswith("#")]
    assert "running = []" not in code_lines, (
        "`except Exception: running = []` 会把「问不到」读成「没有任务」⇒ 关闭保护失效")


if __name__ == "__main__":
    # 脚本通道入口（同 test_shell_geometry.py）：run_all_tests 以
    # `py -3 tests/<f>.py` 逐套件调用。缺这一段 ⇒ 只定义函数就退出 0、零输出，
    # 总入口会把 rc=0 读成 PASS（**假绿**）。走 pytest.main 后"零收集"由 pytest
    # 自己返回 5，结构上不可能空转。⚠ 本轮真机批次就是这么被发现漏写的
    # （detail: `EMPTY（进程退出 0 但零输出）`）—— 单独 pytest 跑全绿也挡不住。
    import os as _os
    import sys as _sys

    import pytest as _pytest

    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
