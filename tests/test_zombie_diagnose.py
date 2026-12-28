# -*- coding: utf-8 -*-
"""O4 · 残留 WPS 实例（僵尸）归因守卫。

缺陷形态（本轮全量测试 P2-2 真机实测）：
    生产 ``run_core`` 走 ``Dispatch``（复用用户已开的 WPS 是产品语义，ADR-9）。
    环境里残留一个**无窗口** WPS 僵尸（``Hwnd=0``、命令行
    ``/et /Automation -Embedding``，上一轮运行异常中断留下的）时，
    ``Dispatch`` 会连到它，而它的 ``Workbooks`` 集合已损坏 ⇒
    ``Workbooks.Open`` 以 ``0x80010001 (RPC_E_CALL_REJECTED)`` 失败。
    此前统一报「可能被 WPS/Excel 占用、文件损坏或无写入权限」——
    **与真实原因无关**：用户会去查文件权限/是否损坏，方向完全错且无法自愈。

本守卫用假 app 对象复现三种情形，验证归因分支选得对：
  ① 僵尸（无窗口 + Workbooks 损坏 + 文件未锁）→ 必须给出「残留 WPS」指引；
  ② 文件真被占用（_file_is_locked 为真）→ **不得**误判为僵尸；
  ③ Workbooks 正常 / 实例有可见窗口 → **不得**误判为僵尸。

判别力：把 ``_diagnose_open_failure`` 恒返回 None → 用例 ① 立即判红。
"""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from monitor_tool.core import run_core as rc  # noqa: E402

# 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 core/run_session.py ⇒
#   `_file_is_locked` / `_diagnose_open_failure` 的**调用方**住在 run_session，
#   名字在**它**的命名空间里解析 ⇒ 打桩必须打在 run_session（打在 run_core 上是**空转**：
#   射针不响 ⇒ 用例"看着绿实际没被打桩"）。``rc._diagnose_open_failure`` 仍可调用
#   （run_core 显式再导出同名 ⇒ 外部引用零改动）。
from monitor_tool.core import run_session as rsn  # noqa: E402


class _BrokenWorkbook:
    """Workbooks.Item(i) 取 FullName 抛异常 —— 僵尸实例的典型症状。"""
    FullName = property(lambda self: (_ for _ in ()).throw(RuntimeError("集合已损坏")))


class _GoodWorkbook:
    def __init__(self, name):
        self.FullName = name


class _BrokenWorkbooks:
    Count = 1
    Hwnd = 0

    def Item(self, _i):
        return _BrokenWorkbook()


class _GoodWorkbooks:
    def __init__(self, path, hwnd=0):
        self.Count = 1
        self.Hwnd = hwnd
        self._path = path

    def Item(self, _i):
        return _GoodWorkbook(self._path)


class _App:
    def __init__(self, wbs):
        self.Workbooks = wbs
        self.Hwnd = wbs.Hwnd


@pytest.fixture
def unlocked(tmp_path, monkeypatch):
    """让 _file_is_locked 恒为 False（文件未被占用）。"""
    p = tmp_path / "tpl.xlsm"
    p.write_bytes(b"x")
    monkeypatch.setattr(rsn, "_file_is_locked", lambda _p: False)
    return str(p)


@pytest.fixture
def locked(tmp_path, monkeypatch):
    p = tmp_path / "tpl.xlsm"
    p.write_bytes(b"x")
    monkeypatch.setattr(rsn, "_file_is_locked", lambda _p: True)
    return str(p)


# ---------------------------------------------------------------- ① 僵尸
def test_zombie_instance_get_actionable_hint(unlocked):
    """★ 核心守卫：无窗口 + Workbooks 损坏 + 文件未锁 → 必须识别为残留实例。"""
    msg = rc._diagnose_open_failure(_App(_BrokenWorkbooks()), unlocked, RuntimeError("E_FAIL"))
    assert msg is not None, "僵尸实例必须给出专门提示，不得沿用通用报错"
    assert "残留" in msg and "WPS" in msg, "提示应点明是残留 WPS 进程；实际=%r" % msg[:120]
    assert "wps.exe" in msg or "et.exe" in msg, \
        "提示应给出可操作的处理办法（结束进程）；实际=%r" % msg[:200]


# ---------------------------------------------------------------- ② 真占用不误判
def test_locked_file_not_misjudged_as_zombie(locked):
    """文件真被占用 → 不得误报为僵尸（否则会把用户引向错误方向）。"""
    msg = rc._diagnose_open_failure(_App(_BrokenWorkbooks()), locked, RuntimeError("E_FAIL"))
    assert msg is None, "文件确实被占用时必须沿用通用占用报错；实际=%r" % msg


# ---------------------------------------------------------------- ③ 正常实例不误判
def test_healthy_instance_not_flagged(unlocked):
    """Workbooks 正常 → 即便无窗口也不判僵尸（宁可不判不误报）。"""
    app = _App(_GoodWorkbooks(unlocked, hwnd=0))
    assert rc._diagnose_open_failure(app, unlocked, RuntimeError("x")) is None


def test_visible_window_instance_not_flagged(unlocked):
    """有可见窗口的实例 ⇒ 是正常 WPS，会弹窗等人处理，不该判僵尸。"""
    app = _App(_GoodWorkbooks(unlocked, hwnd=123456))
    assert rc._diagnose_open_failure(app, unlocked, RuntimeError("x")) is None


# ---------------------------------------------------------------- 守卫健壮性
def test_diagnose_never_raises(tmp_path, monkeypatch):
    """诊断函数本身绝不能抛异常（它在错误处理路径上）。"""
    monkeypatch.setattr(rsn, "_file_is_locked", lambda _p: False)

    class _Hostile:
        @property
        def Workbooks(self):
            raise RuntimeError("boom")

        Hwnd = property(lambda self: (_ for _ in ()).throw(RuntimeError("boom2")))

    assert rc._diagnose_open_failure(_Hostile(), str(tmp_path / "x"), RuntimeError("e")) is None


# --------------------------------------------------------------------------- #
# 【2026-10-23】DISP_E_EXCEPTION（-2147352567）**自动取证**
#
# 为什么补
# --------
# 「单趟首期偶发无法打开汇总表」（``-2147352567``）自 v2026.10.23.2330 起登记，
# 至今**未复现** ⇒ 没有现场证据就**无法定位** ⇒ 任何"修复"都是猜。
# ⇒ 改成「**一旦发生就自动留证**」：诊断文案里带上现场信息
# （实例窗口句柄 / 已打开工作簿数 / 集合是否损坏 / 文件锁 / 文件大小），
# 用户把报错贴回来时证据已在其中 ⇒ 下次复现即可定位，不必再复现一次。
#
# 判别力：把 DISP_E_EXCEPTION 分支删掉 ⇒ 下面两条立即判红。
# --------------------------------------------------------------------------- #
def test_disp_e_exception_reports_evidence(unlocked):
    """``-2147352567`` ⇒ 必须返回带**现场信息**的诊断（不是泛化报错）。"""
    err = RuntimeError("com_error (-2147352567, '发生意外。', (0, None, None, None, 0, -2146827284), None)")
    msg = rc._diagnose_open_failure(_App(_GoodWorkbooks(unlocked, hwnd=0)), unlocked, err)
    assert msg is not None, "DISP_E_EXCEPTION 必须给出专门诊断（否则拿不到现场证据）"
    assert "-2147352567" in msg, "诊断文案应写明错误码，便于对号入座；实际=%r" % msg[:200]
    # 现场信息四要素
    assert "窗口句柄" in msg, "缺「窗口句柄」⇒ 无法判断是否僵尸实例；实际=%r" % msg[:300]
    assert "已打开工作簿数" in msg, "缺「已打开工作簿数」；实际=%r" % msg[:300]
    assert "文件被独占锁住" in msg, "缺「文件锁状态」；实际=%r" % msg[:300]
    assert "目标文件存在" in msg, "缺「目标文件状态」；实际=%r" % msg[:300]
    assert "反馈" in msg, "应提示用户把现场信息反馈回来；实际=%r" % msg[:200]


def test_disp_e_exception_evidence_survives_hostile_app(tmp_path, monkeypatch):
    """现场信息采集**绝不能抛异常**（取证失败也不能盖掉原始报错）。"""
    monkeypatch.setattr(rsn, "_file_is_locked", lambda _p: False)

    class _Hostile:
        @property
        def Workbooks(self):
            raise RuntimeError("boom")

        Hwnd = property(lambda self: (_ for _ in ()).throw(RuntimeError("boom2")))

    err = RuntimeError("com_error (-2147352567)")
    msg = rc._diagnose_open_failure(_Hostile(), str(tmp_path / "x"), err)
    assert msg is not None
    assert "-2147352567" in msg
    # 取不到的信息必须**如实写出来**，而不是消失
    assert "取不到" in msg, "取不到的现场信息应如实标注；实际=%r" % msg[:300]


def test_other_errors_keep_generic_diagnosis(unlocked):
    """**不误报**：非 DISP_E_EXCEPTION 的错误不得被套上「自动取证」文案。"""
    assert rc._diagnose_open_failure(_App(_GoodWorkbooks(unlocked, hwnd=0)),
                                      unlocked, RuntimeError("E_FAIL")) is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([os.path.abspath(__file__), "-v"]))

def test_runhooks_start_app_uses_portable_fallback_when_dispatch_all_fail(monkeypatch):
    """Dispatch 全失败时走便携 WPS 兜底；成功则直接返回，不许重复启动。

    缺陷背景（§410 存活体 bool-002 / cmp-003 / cmp-004 / bool-003 / bool-004）：
      · `if app is None:` 写成 `is not` ⇒ Dispatch 成功时反而去起便携版（多开）；
      · `if launched is not None:` 写反 ⇒ 兜底启动成功却不用它、继续抛"无法启动"；
      · `if not launched:` 写反 ⇒ 没拉起来时仍白等 2.5s 并重试（假成功路径）；
      · `if app is not None:` 写反 ⇒ 重试拿到 app 却返回 None。
    """
    import monitor_tool.core.run_core as rc

    monkeypatch.setattr(rc.win32com.client, "Dispatch", lambda _p: (_ for _ in ()).throw(OSError("no progid")))
    calls: list = []

    class _App:
        pass

    def _launch():
        calls.append("launch")
        return _App()

    monkeypatch.setattr(rc.RunHooks, "_try_launch_portable_wps", staticmethod(_launch))
    got = rc.RunHooks().start_app()
    assert isinstance(got, _App), "兜底拉起的 app 必须被返回；实际=%r" % (got,)
    assert calls == ["launch"], "只兜底一次"

    # 对照：Dispatch 成功时不许走兜底
    monkeypatch.setattr(rc.win32com.client, "Dispatch", lambda _p: _App())
    calls.clear()
    got2 = rc.RunHooks().start_app()
    assert isinstance(got2, _App) and calls == [], "Dispatch 成功时不得启动便携版"



def test_start_app_retry_uses_dispatched_app_not_none(monkeypatch):
    """便携兜底里重试 Dispatch 成功必须**返回那个 app**，不许丢成 None。

    缺陷背景（§410 存活体 cmp-005）：``if app is not None: return app`` 写成 `is`
    ⇒ 重试拿到 app 却继续循环、最终 return None ⇒ 上层抛"无法启动 WPS"，
    而进程其实已经拉起来（用户机器上残留一个孤儿 WPS）。
    """
    import monitor_tool.core.run_core as rc

    monkeypatch.setattr(rc, "_probe_wps_exe_candidates", lambda: ["C:/fake-wps.exe"])
    monkeypatch.setattr(rc.subprocess, "Popen", lambda *_a, **_k: None)
    monkeypatch.setattr(rc.time, "sleep", lambda _s: None)
    # 首次 Dispatch（start_app 主循环）全失败；兜底里的重试第一次成功
    seq = [OSError("no progid"), OSError("no progid"), "RETRIED"]

    def _dispatch(_p):
        v = seq.pop(0)
        if isinstance(v, Exception):
            raise v
        return v

    monkeypatch.setattr(rc.win32com.client, "Dispatch", _dispatch)
    app = rc.RunHooks().start_app()
    assert app == "RETRIED", "兜底重试拿到的 app 必须被返回；实际=%r" % (app,)


def test_portable_fallback_skips_unlaunched_candidate(monkeypatch):
    """便携兜底：拉不起来的候选要 `continue`，不许白等 2.5s 还去重试。

    缺陷背景（§410 存活体 not-001）：``if not launched: continue`` 删掉 `not`
    ⇒ Popen 失败时反而进入等待+重试，而 Popen 成功的那次被跳过 ⇒
    兜底永远拿不到 app，还多花 2.5s（失败路径被拖慢且行为完全反过来）。
    """
    import monitor_tool.core.run_core as rc

    monkeypatch.setattr(rc, "_probe_wps_exe_candidates", lambda: ["C:/bad.exe", "C:/good.exe"])
    slept: list = []

    def _popen(exe, *_a, **_k):
        if "bad" in exe:
            raise OSError("cannot start")
        return True

    monkeypatch.setattr(rc.subprocess, "Popen", _popen)
    monkeypatch.setattr(rc.time, "sleep", lambda s: slept.append(s))
    dispatched: list = []

    def _dispatch(_p):
        dispatched.append(_p)
        return "APP"

    monkeypatch.setattr(rc.win32com.client, "Dispatch", _dispatch)
    app = rc.RunHooks._try_launch_portable_wps()
    assert app == "APP", "应跳过拉不起来的 bad.exe 后用 good.exe 成功；实际=%r" % (app,)
    assert len(slept) == 1, "只有一个成功启动的候选值得等；实际等待 %d 次" % (len(slept),)
