# -*- coding: utf-8 -*-
"""desktop_shell 窗口几何记忆行为测试（2026-10-15）。

背景（真机实证缺陷）：save_geometry 旧实现在关闭期后台线程里读 ``win.x``
（pywebview 属性读取走 UI 线程 Invoke），窗口销毁期 Invoke 返回 None →
``TypeError: cannot unpack non-iterable NoneType object`` → 被裸 except
静默吞掉 → 窗口记忆自 2026-10-03 起实际死亡（mtime 停在 10-03，探针 marker 原文
同时给出 read_err 与 orig_ok=true —— 「故障发生、被吞、零留痕」的实锤，
取证结论的入库副本见 docs/reports/真机取证结论入库_20261028.md §三）。

修复后契约（本套件所守）：
  · ``save_geometry(geo)`` 只接受**已采集**的几何字典，永不触碰窗口对象；
  · 入参即落盘内容（旧实现收到 dict 会在 ``win.x`` 处 AttributeError →
    被吞 → 不落盘 → 用例 1 必红，判别力成立）；
  · x/y 为 None（窗口从未移动）合法落盘；
  · 非法入参吞掉且**不产生半截文件**；
  · ``load_geometry`` 缺文件 → 默认尺寸；屏幕外坐标回落 None（既有语义）。

真机接线（moved/resized 事件缓存 + 关闭落盘）由 E2E 档
``tests/verify_shell_real_machine.py`` C 段守，此处不重复造假窗口。
"""
from __future__ import annotations

import importlib.util
import json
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
    """以 stub 隔离 flask 依赖导入 desktop_shell（系统解释器无 flask）。

    yield 型 + 拆解后还原断言：注入的 `app`/`app.config` 必须在用例结束后从
    sys.modules 消失 —— 漏还原 = 同进程后续 import 拿到 stub（交叉污染，F4 实况）。
    判别力（已实测）：把 `keys` 收窄成 `("app",)` 模拟漏还原 app.config，
    teardown 断言立即报红。⚠ 断言键集**写死**不随 keys 走 —— 曾用 keys 循环，
    注入收窄 keys 时实现与判据同步缩小 = 恒真（本轮判别力自检当场抓获）。
    """
    keys = ("app", "app.config", "app.netguard")
    saved = {k: sys.modules.pop(k, None) for k in keys}
    app_mod = types.ModuleType("app")
    cfg = types.ModuleType("app.config")
    cfg.DATA_DIR = tmp_path / "data"
    cfg.STATIC_DIR = tmp_path / "static"
    app_mod.config = cfg
    app_mod.create_app = lambda *a, **k: None
    # 【2026-10-27 §125 轮】desktop_shell 新增 `from app.netguard import open_guarded`
    # （SSRF 出口收口）⇒ stub 同步补位：netguard 是纯 stdlib 模块，直接给真实现
    # 亦可，但本测试隔离的是 flask（app/__init__ 才是重的）⇒ stub 一个等名模块即可，
    # save_geometry 契约不触碰 HTTP 路径。
    ng = types.ModuleType("app.netguard")
    ng.open_guarded = lambda *a, **k: None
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
        geom_file = tmp_path / "window.json"
        monkeypatch.setattr(mod, "_geom_file", lambda: str(geom_file))
        yield mod, geom_file
    finally:
        # 还原全部注入键（含 app.config —— 漏还原 = 同进程后续 import 拿到 stub）
        for k in keys:
            if saved[k] is not None:
                sys.modules[k] = saved[k]
            else:
                sys.modules.pop(k, None)
        # ⚠ 断言用**写死键集**，不随上方 keys 变量走 —— 否则注入改 keys 时
        # 实现与判据同步缩小 = 恒真（判别力自检实测踩过，见 probe_fixture_discrim）。
        for k in ("app", "app.config"):
            assert k not in sys.modules or sys.modules[k] is saved.get(k), \
                f"fixture 拆解后 {k} 未还原（同进程交叉污染）"


def test_save_geometry_writes_dict_verbatim(shell):
    """入参即落盘内容 —— 旧实现（读 win.x）收到 dict 必不落盘，此用例必红。"""
    mod, geom_file = shell
    mod.save_geometry({"x": 10, "y": 20, "w": 300, "h": 200})
    assert geom_file.exists(), "save_geometry 未落盘（旧实现形态：异常被吞）"
    assert json.loads(geom_file.read_text(encoding="utf-8")) == {
        "x": 10, "y": 20, "w": 300, "h": 200}


def test_save_geometry_accepts_none_position(shell):
    mod, geom_file = shell
    mod.save_geometry({"x": None, "y": None, "w": 1280, "h": 860})
    assert json.loads(geom_file.read_text(encoding="utf-8"))["x"] is None


def test_save_geometry_bad_input_swallowed_no_partial_file(shell):
    mod, geom_file = shell
    mod.save_geometry({"x": "abc", "y": 0, "w": 0, "h": 0})   # int() 抛 → 吞
    assert not geom_file.exists(), "非法入参不得产生半截文件"
    mod.save_geometry({"x": 1, "y": 2, "w": 3, "h": 4})
    mod.save_geometry({"x": object(), "y": 2, "w": 3, "h": 4})
    assert json.loads(geom_file.read_text(encoding="utf-8")) == {
        "x": 1, "y": 2, "w": 3, "h": 4}, "失败写入不得破坏上次有效几何"


def test_load_geometry_missing_file_returns_default(shell):
    mod, _ = shell
    geo = mod.load_geometry()
    assert geo["w"] == mod.DEFAULT_W and geo["h"] == mod.DEFAULT_H
    assert geo["x"] is None and geo["y"] is None


def test_load_geometry_roundtrip(shell):
    mod, _ = shell
    mod.save_geometry({"x": 15, "y": 25, "w": 1100, "h": 700})
    assert mod.load_geometry() == {"x": 15, "y": 25, "w": 1100, "h": 700}


def test_load_geometry_offscreen_falls_back(shell):
    mod, _ = shell
    mod.save_geometry({"x": -5000, "y": -5000, "w": 1100, "h": 700})
    geo = mod.load_geometry()
    assert geo["x"] is None and geo["y"] is None, "屏幕外坐标必须回落（换显示器守则）"
    assert geo["w"] == 1100, "坐标回落不应连尺寸一起丢"


# --------------------------------------------------------------------------- #
# S12（2026-10-15）：后端绑定失败的根因必须**可达**，不得随守护线程静默死掉
# --------------------------------------------------------------------------- #
def test_serve_thread_failure_is_surfaced_not_swallowed(shell, monkeypatch):
    """🔴 核心判据：``_serve_http`` 绑定失败必须被捕获并走 ``warn_visible``。

    【2026-12-11 · ADR-6 行为化】原实现切片 `inspect.getsource(main)` 后找
    `try:`/`except`/`serve_error`/`warn_visible(` 字面。现改为**真调用** main 里
    内嵌的 `_serve_http`（从 `main.__code__` 取 code object，用假 app/端口/容器
    构造闭包）：让 `app.run` 抛「端口占用」，断言异常真的进了 ``serve_error``
    且 ``warn_visible`` 真的被调用。缺陷形态：异常随守护线程静默死掉 ⇒
    console=False 的交付形态里 stderr 是 devnull ⇒ 根因彻底不可达。
    """
    mod, _ = shell
    import types
    from types import SimpleNamespace

    # 【A-37 · WP-07（2026-12-28）】main 超长函数拆分：内嵌 `_serve_http` 随启动段下沉到
    # `_start_http_server`（行为逐字未改）；从两个入口的 code consts 里找它，锚点随实现迁移。
    code = None
    for _holder in (mod.main, getattr(mod, "_start_http_server", None)):
        if _holder is None:
            continue
        code = next((c for c in _holder.__code__.co_consts
                     if isinstance(c, types.CodeType) and c.co_name == "_serve_http"), None)
        if code is not None:
            break
    assert code is not None, "main/_start_http_server 里应保留内嵌 _serve_http（启动失败留痕的唯一落点）"

    warns: list[str] = []
    monkeypatch.setattr(mod, "warn_visible", lambda m: warns.append(m))

    class _App:
        def run(self, **kw):  # noqa: ANN001, ANN003 - 模拟 Flask app.run
            raise OSError("模拟端口占用（WinError 10048）")

    values = {
        "app": _App(),
        "args": SimpleNamespace(server="werkzeug"),
        "port": 1,
        "serve_error": [],
    }
    closure = tuple(types.CellType(values[n]) for n in code.co_freevars)
    fn = types.FunctionType(code, mod.__dict__, "_serve_http_probe", None, closure)
    fn()

    err_list = values["serve_error"]
    assert err_list and "端口占用" in str(err_list[0]),         "绑定失败必须存进 serve_error（供启动失败提示说出真因）"
    assert warns and "未监听" in warns[0],         "绑定失败必须走 warn_visible（exe 形态下 print 不可见）"


def test_startup_failure_message_names_the_real_cause(shell):
    """🔴 根因必须出现在**用户看得见**的启动失败提示里，并附可行动的下一步。

    【2026-10-19 R4-1 改造：从源码字面断言改为行为判据】
    原实现是 ``inspect.getsource(main)`` 找字面量 ``"if not wait_health(base):"`` ——
    那是 ADR-6 明禁的「读源码文本做字面断言」守卫：R4-1 把调用改成
    ``wait_health(base, token=token)`` 后该字面量消失，用例**当场判红**，
    而用户可见行为一点没变（这是**假红**，不是缺陷信号）。
    现改为直接调纯函数 ``startup_failure_message``，判据来自**行为**：
      · 有真因 ⇒ 点名异常类型与内容 + 点明「端口被占用」+ 指路诊断日志；
      · 无真因 ⇒ 只说「未在超时内就绪」，**不得编造**端口原因
        （无根因时给错误归因 = 把用户引向错误的排查方向）。
    """
    mod, _ = shell
    msg = mod.startup_failure_message(8770, [OSError("[Errno 10048] 地址已在使用")])
    # ⚠ 判据必须**绑定完整那一句**，不能只判 "端口" in msg：
    #   提示里还有「请关闭占用该端口的程序」一行同样含 "端口"/"占用" ——
    #   只判子串的话，把「最可能的原因：端口 N 已被占用」整句改坏**照样判绿**
    #   （实测踩到：这是**假绿**，已按 T1 判别力纪律当场抓住并收紧）。
    assert "最可能的原因：端口 8770 已被占用" in msg, (
        "启动失败提示未点明『端口 8770 已被占用』这一最可能原因：%r" % msg)
    assert "desktop_shell_warn.log" in msg, "启动失败提示未指路诊断日志位置：%r" % msg
    assert "OSError" in msg and "10048" in msg, (
        "真因必须带上异常类型与内容，否则用户仍得自己猜：%r" % msg)
    # 负向对照：没有真因时**不得**编造端口原因。
    timeout_msg = mod.startup_failure_message(8770, [])
    assert "端口" not in timeout_msg, (
        "无真因时编造『端口被占用』会把用户引向错误方向：%r" % timeout_msg)


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
