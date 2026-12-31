# -*- coding: utf-8 -*-
"""生产 COM 超时护栏（W0-3 / R-1）单元测试 —— **不需要真实 WPS**。

测什么（全部是行为断言）
------------------------
1. ``guard_call``：返回值透传 / 原异常重抛 / 超时抛 ``ComCallTimeout`` 并置 wedged；
2. wedged 语义：后续调用**短路**（不再执行回调）、``reset_guard`` 清零、
   状态**按线程隔离**（引擎每个任务一条线程）；
3. ``guard_com_get/set/call`` 对**非 COM 假对象**走直接路径（单测/无 WPS 机器可用）；
4. 接线点：
   · ``wps_com._safe_com_op`` 遇到超时**不重试**（重试只会再敲一次无响应的 WPS）；
   · ``sheet_sync.run_macro_robust`` 遇到超时**不落回 False**（否则收尾会去
     Save/Close 一个已无响应的 WPS）且**不再尝试其它变体**；
   · ``run_session._wind_down`` 在 wedged 时**完全不碰** app，Quit 超时如实留痕；
   · ``run_core`` 入口清零上一轮残留（同一线程连跑两次不会假红）；
   · ``_pre_save_finish`` 在 wedged 时立刻中止（S11 的 Cells 写入未走护栏）。

为什么这些用例必须有
--------------------
W0-3 的设计核心是「超时 ⇒ 放弃该调用 + 标记 wedged + 后续短路」。任何一环退化成
「重试」或「当成普通失败继续跑」，都会让 WPS 无响应时重新变成**挂死或静默写盘**。
判别力实证见开发日志 §136（去掉对应分支 ⇒ 本文件判红）。

运行：
  web/backend/.venv/Scripts/python.exe -m pytest tests/test_com_guard.py -q
"""
import os
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import monitor_tool.core.run_session as rs  # noqa: E402
import monitor_tool.core.sheet_sync as ss  # noqa: E402
import monitor_tool.wps.com_guard as cg  # noqa: E402
import monitor_tool.wps.wps_com as wc  # noqa: E402
from monitor_tool.wps.com_guard import (  # noqa: E402
    ComCallTimeout,
    guard_call,
    guard_com_call,
    guard_com_get,
    guard_com_set,
    is_wedged,
    raise_if_wedged,
    reset_guard,
)


@pytest.fixture(autouse=True)
def _clean_guard():
    """每个用例前后清零本线程的 wedged 状态（避免用例互相污染）。"""
    reset_guard()
    yield
    reset_guard()


class _Fake:
    """最简假对象：非 COM（无 ``_oleobj_``），走护栏的直接执行路径。"""

    def __init__(self):
        self.value = 1
        self.calls = []

    def add(self, a, b=0):
        self.calls.append((a, b))
        return a + b


class _ComIsh(_Fake):
    """带 ``_oleobj_`` 的假对象：让 ``is_com_object`` 判真（用于接线点测试）。

    ⚠ 真正的封送不会发生：接线点用例把 ``guard_com_call`` 整个 monkeypatch 掉了。
    """

    def __init__(self):
        super().__init__()
        self._oleobj_ = object()

    def Save(self):  # noqa: N802 - 模拟 COM 方法名
        self.calls.append("Save")
        return "saved"


# ---------------------------------------------------------------------------
# 1. guard_call 基本语义
# ---------------------------------------------------------------------------
def test_guard_call_returns_value():
    assert guard_call(lambda: 41 + 1, timeout=5, operation="加法") == 42


def test_guard_call_reraises_original_error():
    def boom():
        raise ValueError("原始错误")

    with pytest.raises(ValueError, match="原始错误"):
        guard_call(boom, timeout=5, operation="抛错")


def test_guard_call_timeout_marks_wedged_and_reports_actionable_message():
    release = threading.Event()

    def hang():
        release.wait(5)
        return "late"

    t0 = time.monotonic()
    with pytest.raises(ComCallTimeout) as ei:
        guard_call(hang, timeout=0.05, operation="慢操作")
    elapsed = time.monotonic() - t0
    release.set()

    exc = ei.value
    assert exc.operation == "慢操作"
    assert exc.timeout == 0.05
    assert exc.previous is None
    assert elapsed < 2.0, "join 超时没有生效（实际 %.2fs）" % elapsed
    # 文案必须可行动（界面直接展示）：关 WPS / 结束 et.exe / 重新执行
    assert "无响应" in str(exc) or "没有返回" in str(exc)
    assert "et.exe" in str(exc)
    assert is_wedged() is exc


def test_stuck_worker_is_registered_until_worker_exits():
    """超时后仍存活的工作线程须被**进程级**登记；线程退出后自动清理。

    判别力：去掉 guard_call 里的 _register_stuck 调用 ⇒ 本用例红（新任务将拿不到
    「旧 COM 线程还卡着」的信号，从而可与它并发驱动同一 WPS）。
    """
    release = threading.Event()
    started = threading.Event()

    def hang():
        started.set()
        release.wait(5)
        return "late"

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="卡住的保存")
    try:
        assert started.is_set()
        assert "卡住的保存" in cg.stuck_workers()
        assert cg.has_stuck_worker() is True
    finally:
        release.set()
    deadline = time.monotonic() + 3.0
    while cg.has_stuck_worker() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert cg.has_stuck_worker() is False, "worker 退出后登记必须自动清理"


def test_short_circuit_after_timeout_does_not_run_callback():
    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="第一次")
    release.set()

    touched = []

    def later():
        touched.append(1)
        return 0

    with pytest.raises(ComCallTimeout) as ei:
        guard_call(later, timeout=5, operation="第二次")
    assert touched == [], "wedged 后仍执行了回调 —— 短路失效"
    assert ei.value.previous is not None
    assert ei.value.previous.operation == "第一次"
    assert ei.value.timeout == 0.05, "短路时应沿用上一次超时的秒数"


def test_first_timeout_is_preserved():
    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout) as first:
        guard_call(hang, timeout=0.05, operation="第一次")
    release.set()
    with pytest.raises(ComCallTimeout):
        guard_call(lambda: 1, timeout=5, operation="第二次")
    assert is_wedged() is first.value, "后续短路不得覆盖第一次的超时对象"


def test_reset_guard_clears_state():
    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="慢操作")
    release.set()
    assert is_wedged() is not None
    reset_guard()
    assert is_wedged() is None
    assert guard_call(lambda: "ok", timeout=5, operation="恢复后") == "ok"


def test_wedged_state_is_per_thread():
    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="主线程超时")
    release.set()

    seen = {}

    def worker():
        seen["wedged"] = is_wedged()
        try:
            seen["value"] = guard_call(lambda: "ok", timeout=5, operation="子线程")
        except Exception as exc:  # noqa: BLE001 - 供断言展示
            seen["error"] = exc

    th = threading.Thread(target=worker)
    th.start()
    th.join(timeout=5)
    assert seen.get("wedged") is None, "wedged 状态跨线程泄漏 —— 新任务会被无故短路"
    assert seen.get("value") == "ok"
    assert "error" not in seen, "新线程被上一线程的超时污染：%r" % (seen.get("error"),)


def test_timeout_env_overrides(monkeypatch):
    assert cg.op_timeout() == cg.OP_TIMEOUT_DEFAULT
    monkeypatch.setenv("MONITOR_COM_OP_TIMEOUT", "2.5")
    assert cg.op_timeout() == 2.5
    monkeypatch.setenv("MONITOR_COM_MACRO_TIMEOUT", "7")
    assert cg.macro_timeout() == 7.0
    # 非法值一律回默认（0 不得被当成"永不超时"）
    for bad in ("abc", "0", "-3", ""):
        monkeypatch.setenv("MONITOR_COM_CLEANUP_TIMEOUT", bad)
        assert cg.cleanup_timeout() == cg.CLEANUP_TIMEOUT_DEFAULT


# ---------------------------------------------------------------------------
# 2. guard_com_* 的非 COM 直接路径
# ---------------------------------------------------------------------------
def test_guard_com_get_set_call_on_fake_object():
    obj = _Fake()
    assert cg.is_com_object(obj) is False
    assert guard_com_get(obj, ("value",), operation="读") == 1
    guard_com_set(obj, ("value",), 9, operation="写")
    assert obj.value == 9
    assert guard_com_call(obj, ("add",), 3, b=4, operation="调用") == 7
    assert obj.calls == [(3, 4)]


def test_non_sta_thread_degrades_to_direct(monkeypatch):
    """非**普通 STA** 的线程必须主动降级为同线程直调（不许尝试封送）。

    真机依据（2026-10-30，W0-3 实施中实测）：在进程**主 STA** 上
    ``CoGetInterfaceAndReleaseStream`` 解回来的 Workbook 是坏代理
    （``AttributeError('<unknown>.Name')``），紧接着**整个 WPS 连接断开**
    （``对象没有连接到服务器``）。MTA 同样不支持线程封送。
    ⇒ 护栏在非普通 STA 上一律退回直调：**没有超时，但绝不弄坏 WPS**。

    留痕通道（2026-10-30 收口）：必须走唯一落盘口 ``_disk_log``，**不是** print ——
    exe 里 stdout 为 None，print 出来的降级告警谁也看不到（可观测性守卫）。
    """
    monkeypatch.setattr(cg, "_pythoncom", lambda: object())
    monkeypatch.setattr(cg, "_win32_dynamic", lambda: object())
    monkeypatch.setattr(cg, "_apartment_type", lambda: 3)   # 主 STA
    monkeypatch.setattr(cg, "_WARNED", False)               # 允许本次留痕
    logs: list[str] = []
    monkeypatch.setattr(cg, "_disk_log", logs.append)

    obj = _ComIsh()
    assert guard_com_get(obj, ("value",), operation="读") == 1
    guard_com_set(obj, ("value",), 5, operation="写")
    assert obj.value == 5
    assert guard_com_call(obj, ("add",), 1, b=2, operation="调用") == 3

    text = "".join(logs)
    assert "不是普通 STA" in text, "降级原因未留痕"
    assert "无超时" in text, "降级到无超时调用必须明说"


def test_guard_com_short_circuits_when_wedged():
    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="先超时")
    release.set()

    obj = _Fake()
    with pytest.raises(ComCallTimeout) as ei:
        guard_com_get(obj, ("value",), operation="读")
    with pytest.raises(ComCallTimeout):
        guard_com_set(obj, ("value",), 5, operation="写")
    assert obj.value == 1, "wedged 后仍写了对象"
    assert obj.calls == [], "wedged 后仍调用了对象"
    assert ei.value.previous is not None


def test_raise_if_wedged_noop_when_clean():
    assert raise_if_wedged("随便什么") is None, "未 wedged 时必须直接返回"
    assert is_wedged() is None, "未 wedged 时不得留下状态"


# ---------------------------------------------------------------------------
# 3. 接线点：_safe_com_op / run_macro_robust / _wind_down / run_core / _pre_save_finish
# ---------------------------------------------------------------------------
def test_safe_com_op_does_not_retry_on_timeout(monkeypatch):
    """超时不是「忙」：必须一次即抛，不能走 5 次重试（每次重试都会再挂满一个周期）。"""
    obj = _ComIsh()
    calls = []

    def fake_guard(*args, **kwargs):
        calls.append(kwargs.get("operation"))
        raise ComCallTimeout("Save", 0.01)

    monkeypatch.setattr(wc, "guard_com_call", fake_guard)
    with pytest.raises(ComCallTimeout):
        wc._safe_com_op(obj.Save)
    assert len(calls) == 1, "超时后仍重试了 %d 次（应只调用 1 次）" % len(calls)
    assert obj.calls == [], "假对象被真实调用了 —— 接线点没走护栏"


def test_run_macro_robust_propagates_timeout_without_variant_retry():
    """宏执行超时 ⇒ 原样上抛，且**不再尝试其它宏名变体**（否则会对无响应的 WPS 反复挂）。"""
    tried = []

    class _App:
        def Run(self, name):  # noqa: N802
            tried.append(name)
            raise ComCallTimeout("执行宏 M", 0.01)

    with pytest.raises(ComCallTimeout):
        ss.run_macro_robust(_App(), None, "C:/tmp/汇总表.xlsm", "M",
                            main_hwnd=None, sleep=lambda _s: None)
    assert len(tried) == 1, "超时后仍尝试了 %d 个变体：%r" % (len(tried), tried)


def test_wind_down_skips_all_com_when_wedged(capsys):
    class _Exploding:
        def __getattr__(self, name):  # 任何属性访问都算失败
            raise AssertionError("wedged 时仍访问了 app.%s" % name)

    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="先超时")
    release.set()

    stop_all = threading.Event()
    watch_all = threading.Thread(target=lambda: None)
    watch_all.start()
    rs._wind_down(_Exploding(), None, stop_all, watch_all)

    out = capsys.readouterr().out
    assert "跳过收尾的实例探查与退出" in out
    assert "先超时" in out, "文案应说明是哪一次操作把 WPS 判成无响应"


def test_wind_down_quit_timeout_is_reported(capsys, monkeypatch):
    monkeypatch.setattr(cg, "guard_com_get", lambda *a, **k: 0)
    monkeypatch.setattr(cg, "guard_com_call",
                        lambda *a, **k: (_ for _ in ()).throw(
                            ComCallTimeout("退出 WPS", 0.01)))

    stop_all = threading.Event()
    watch_all = threading.Thread(target=lambda: None)
    watch_all.start()
    rs._wind_down(object(), None, stop_all, watch_all)

    out = capsys.readouterr().out
    assert "WPS 未能确认退出" in out


def test_run_core_entry_resets_wedged(tmp_path):
    """同一线程连跑两次：第二次不得被上一轮残留的 wedged 短路（否则是假红）。"""
    from monitor_tool.core.run_core import run_core
    from monitor_tool.core.run_result import RunConfig

    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="上一轮残留")
    release.set()
    assert is_wedged() is not None

    cfg = RunConfig(template_path=str(tmp_path / "不存在.xlsm"), macro="M",
                    config_values={}, sheet_values={}, config_label_map={})
    with pytest.raises(RuntimeError, match="模板文件不存在"):
        run_core(cfg)
    assert is_wedged() is None, "run_core 入口没有清零 wedged 状态"


def test_pre_save_finish_aborts_when_wedged():
    """S11 的 Cells 写入未走护栏 ⇒ wedged 时必须在触达 WPS 之前中止。"""

    class _Ctx:
        cfg_sheet = object()
        _silent_row = 1
        _silent_orig = None
        _silent_created = False
        template_path = "x.xlsm"
        tpl_mtime0 = None
        tpl_size0 = None

    release = threading.Event()

    def hang():
        release.wait(5)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="先超时")
    release.set()

    with pytest.raises(ComCallTimeout):
        rs._pre_save_finish(_Ctx())


def test_open_workbook_fake_app_keeps_direct_path():
    """非 COM 假 app（单测/无 WPS 环境）必须保持改前的直接调用语义。"""
    from monitor_tool.core.run_core import RunHooks

    opened = {}

    class _Wbs:
        def Open(self, **kwargs):  # noqa: N802
            opened.update(kwargs)
            return "WB"

    class _App:
        Workbooks = _Wbs()
        AutomationSecurity = 3

    wb = RunHooks().open_workbook(_App(), "C:/tmp/a.xlsm", trust_macros=True)
    assert wb == "WB"
    assert opened.get("Filename") == "C:/tmp/a.xlsm"
    assert opened.get("UpdateLinks") == 0


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片（逐套件以子进程跑本文件并取退出码）。
# ⚠ 删掉这段 = 门禁静默失效：进程退出 0 但零输出 ⇒ 主入口判 EMPTY。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_degrade_sink_receives_warning(monkeypatch):
    """【§369 · S4】降级告警必须能进**任务事件流**（不只是写盘）。

    缺口形态（审查 F3）：``_warn_degraded`` 只走 ``_disk_log`` ⇒ 界面上看不到
    "本轮没有超时保护"，用户在一次卡死之后才知道。修法是按线程登记的出口，
    由 Web 层挂到 ``engine._emit``（见 ``app/com_visibility.py``）。

    判别力：去掉 sink 调用，本用例当场红；sink 抛异常必须**不影响**降级路径。
    """
    monkeypatch.setattr(cg, "_pythoncom", lambda: object())
    monkeypatch.setattr(cg, "_win32_dynamic", lambda: object())
    monkeypatch.setattr(cg, "_apartment_type", lambda: 1)   # MTA
    monkeypatch.setattr(cg, "_WARNED", False)
    monkeypatch.setattr(cg, "_disk_log", lambda _m: None)

    seen: list[str] = []
    cg.set_degrade_sink(seen.append)
    try:
        obj = _ComIsh()
        assert guard_com_get(obj, ("value",), operation="读") == 1
    finally:
        cg.set_degrade_sink(None)

    assert seen, "降级告警没有进任务事件流（用户看不到『无超时保护』）"
    assert "不是普通 STA" in seen[0] and "无超时" in seen[0], seen

    # 出口自己抛异常 ⇒ 降级（直调）仍必须成功，不得把业务带崩
    monkeypatch.setattr(cg, "_WARNED", False)

    def _boom(_msg: str) -> None:
        raise RuntimeError("sink 炸了")

    cg.set_degrade_sink(_boom)
    try:
        obj2 = _ComIsh()
        assert guard_com_get(obj2, ("value",), operation="读") == 1
    finally:
        cg.set_degrade_sink(None)



def test_timeout_calls_kill_hook_and_still_raises(monkeypatch):
    """【§375 · M1-a】超时后按 flag 清场 WPS 进程树；清场不改变原超时语义。

    com_guard 用 lazy import（job_tree 依赖 win32，非 Windows 要能降级），
    因此注入的是 sys.modules 里的假模块。判别力：
      * 超时**必调** kill_wps_tree（去掉调用 ⇒ 本例红）；
      * kill 抛异常 ⇒ 仍抛 ComCallTimeout（清场失败不得吞掉原异常）；
      * on_kill 回调被传入（落盘留痕通道）。
    """
    import sys
    import types

    calls: list[dict] = []

    def fake_kill(*, on_kill=None, **kwargs):
        calls.append({"on_kill": on_kill})
        return True, "fake killed"

    fake_mod = types.ModuleType("monitor_tool.wps.job_tree")
    fake_mod.kill_wps_tree = fake_kill  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "monitor_tool.wps.job_tree", fake_mod)
    reset_guard()

    def hang():
        import time
        time.sleep(2)

    with pytest.raises(ComCallTimeout):
        guard_call(hang, timeout=0.05, operation="清场测试")
    assert len(calls) == 1, "超时没有触发 kill hook：%r" % calls
    assert callable(calls[0]["on_kill"]), "on_kill 落盘通道没传进去"


def test_timeout_kill_exception_does_not_mask_timeout(monkeypatch):
    """清场自身抛异常时，仍必须抛原本的 ComCallTimeout（不是清场的异常）。"""
    import sys
    import types

    def boom_kill(**kwargs):
        raise RuntimeError("清场炸了")

    fake_mod = types.ModuleType("monitor_tool.wps.job_tree")
    fake_mod.kill_wps_tree = boom_kill  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "monitor_tool.wps.job_tree", fake_mod)
    reset_guard()

    def hang():
        import time
        time.sleep(2)

    with pytest.raises(ComCallTimeout) as ei:
        guard_call(hang, timeout=0.05, operation="清场异常测试")
    assert "清场炸了" not in str(ei.value), "清场异常盖掉了原超时异常"


# ---------------------------------------------------------------------------
# 4. 判据补齐（§466）：封送 plumbing 与降级这两条"平时跑不到"的路径
#
# 为什么这批必须有：`com_guard` 的 35 个变异体里 16 个存活（0.5429），
# 全部落在「只有真机/只有封送路径才走」的分支上 —— 而它们的判错后果都不小：
#   · 封送分支把 set/get 认反 ⇒ 往错误的方向写值（或在只读属性上赋值）；
#   · `pywin32 不可用` 时仍去封送 ⇒ 该降级的地方不降级（随后一连串错误）；
#   · 超时参数取错 ⇒ **该有超时的地方变成无限等待**（正是本模块要消灭的挂死）。
# 这里用**替身 plumbing** 把封送路径在 CPU 级走通：不碰真 WPS，也不改生产代码。
# ---------------------------------------------------------------------------
class _PyStub:
    """够用的 pythoncom 替身：记录释放次数，CoInitialize/CoUninitialize 成对。"""

    def __init__(self):
        self.released: list = []
        self.inited = 0

    def CoInitialize(self):        # noqa: N802 - 模拟 pythoncom 接口
        self.inited += 1

    def CoUninitialize(self):      # noqa: N802 - 模拟 pythoncom 接口
        self.inited -= 1

    def CoReleaseMarshalData(self, stream):   # noqa: N802 - 模拟 pythoncom 接口
        self.released.append(stream)


def test_apartment_label_maps_each_known_type(monkeypatch):
    """每个单元类型都要有**自己的**标签（取不到才 UNKNOWN）。

    ⚠ `apt is not None` 写成 `apt is None` 时，**所有正常线程**都被标成 UNKNOWN
      ⇒ 降级告警里那句「apartment=UNKNOWN」失去意义，运维看不出到底是 STA 还是
      主 STA（而两者处置完全不同：主 STA 要换线程，STA 只是封送失败）。
    """
    for apt, want in ((0, "STA"), (1, "MTA"), (3, "MAIN-STA"), (2, "NA"), (99, "UNKNOWN")):
        monkeypatch.setattr(cg, "_apartment_type", lambda a=apt: a)
        assert cg.apartment_label() == want, "apartment=%r 应为 %s" % (apt, want)
    monkeypatch.setattr(cg, "_apartment_type", lambda: None)
    assert cg.apartment_label() == "UNKNOWN"


def test_comref_release_frees_marshaled_stream_once(monkeypatch):
    """未解包就丢弃时必须**真的**释放封送数据，且只释放一次。

    ⚠ `self._consumed or self._stream is None` 里的 `is None` 写反 ⇒ 有 stream 时
      直接 return ⇒ marshal stream **泄漏**（长时间运行会累积，最终表现为 WPS
      连接数暴涨 / 内存不降）。`py is not None` 写反 ⇒ 只有 pywin32 不在时才试图释放，
      等于永不放。
    """
    py = _PyStub()
    monkeypatch.setattr(cg, "_pythoncom", lambda: py)
    ref = cg.ComRef("stream-1")
    ref.release()
    assert py.released == ["stream-1"], "未解包丢弃必须释放封送数据"
    ref.release()
    assert py.released == ["stream-1"], "重复释放必须空转"
    cg.ComRef(None).release()
    assert py.released == ["stream-1"], "没有 stream 时不得调用释放"


def test_unwrap_passes_through_plain_values():
    """非 ComRef 必须**原样返回**（绝大多数返回值是数字/字符串）。

    ⚠ `if not isinstance(value, ComRef)` 去掉 `not` ⇒ 普通值全被当成 COM 引用去解包
      ⇒ 每个 `guard_com_get` 的返回值都要炸（或返回坏对象），而错误信息说的是
      "pywin32 不可用"，把人引到完全无关的方向。
    """
    assert cg.unwrap(123) == 123
    assert cg.unwrap("text") == "text"
    assert cg.unwrap(None) is None


def test_unwrap_requires_pywin32_and_dynamic(monkeypatch):
    """缺 pywin32 或缺 dynamic 都必须**响亮报错**，不许带病解包。

    ⚠ `py is None or dynamic is None` 改成 `and`：只缺一个时判据为 False ⇒ 继续
      调用 `py.CoGetInterfaceAndReleaseStream` ⇒ `AttributeError: 'NoneType'` ——
      报错说的是"对象没有属性"，而真正原因是依赖缺失。
      `is None` 写反更糟：两边都在时才报错，正常环境反而抛异常。
    """
    monkeypatch.setattr(cg, "_pythoncom", lambda: None)
    monkeypatch.setattr(cg, "_win32_dynamic", lambda: object())
    with pytest.raises(RuntimeError, match="pywin32"):
        cg.unwrap(cg.ComRef("s1"))

    monkeypatch.setattr(cg, "_pythoncom", lambda: object())
    monkeypatch.setattr(cg, "_win32_dynamic", lambda: None)
    with pytest.raises(RuntimeError, match="pywin32"):
        cg.unwrap(cg.ComRef("s2"))


def test_guard_com_degrades_before_marshaling_when_pywin32_missing(monkeypatch):
    """`pywin32 不可用` 时必须在**封送之前**降级，绝不能先试着封送。

    ⚠ 判据 `if py is None or dynamic is None` 被改成 `and` / `is not None` 后，
      这一判据在"只缺一个"时不再成立 ⇒ 代码去调 `_marshal_out(None, …)`。
      真机上那一步会抛 AttributeError 并被 `except` 兜住，**看起来仍然可用** ——
      但每次调用都在走"先炸一次再降级"，且真正的降级原因被替换成"封送失败"，
      留痕里写的不是根因。本用例用"封送函数根本没被调用"来钉住这条顺序。
    """
    logs: list[str] = []
    monkeypatch.setattr(cg, "_disk_log", logs.append)
    monkeypatch.setattr(cg, "_WARNED", False)
    monkeypatch.setattr(cg, "_apartment_type", lambda: 0)
    marshaled: list = []
    monkeypatch.setattr(cg, "_marshal_out", lambda py, obj: marshaled.append(obj) or "s")

    for py_val, dyn_val in ((None, object()), (object(), None)):
        monkeypatch.setattr(cg, "_pythoncom", lambda v=py_val: v)
        monkeypatch.setattr(cg, "_win32_dynamic", lambda v=dyn_val: v)
        obj = _ComIsh()
        assert guard_com_get(obj, ("value",), operation="读") == 1, "必须降级为直调"
        guard_com_set(obj, ("value",), 5, operation="写")
        assert obj.value == 5

    assert marshaled == [], "pywin32 不可用时不得尝试封送"
    assert any("pywin32" in t for t in logs), "降级原因必须留痕"


def test_guard_com_passes_through_explicit_timeout(monkeypatch):
    """显式超时要原样用；没给才取 `op_timeout()`。

    ⚠ `timeout if timeout is not None else op_timeout()` 的 `is not None` 写反 ⇒
      **给了超时反而被忽略**（改用默认值），而**没给**超时时传下去的是 `None`。
      `None` 在 `guard_call` 里意味着"不设超时" ⇒ 该保护的地方回到无限等待，
      正是本模块存在的理由。
    """
    seen: dict = {}

    def fake_guard(fn, *, timeout, operation):
        seen["timeout"] = timeout
        seen["operation"] = operation
        return "SENTINEL"

    monkeypatch.setattr(cg, "guard_call", fake_guard)
    monkeypatch.setattr(cg, "_pythoncom", lambda: object())
    monkeypatch.setattr(cg, "_win32_dynamic", lambda: object())
    monkeypatch.setattr(cg, "_apartment_type", lambda: 0)
    monkeypatch.setattr(cg, "_marshal_out", lambda py, obj: "s")

    obj = _ComIsh()
    assert guard_com_get(obj, ("value",), operation="读") == "SENTINEL"
    assert seen["timeout"] == cg.op_timeout(), "未指定超时 ⇒ 取默认值"

    guard_com_get(obj, ("value",), timeout=7.5, operation="读")
    assert seen["timeout"] == 7.5, "显式超时必须原样生效"


def test_wedged_message_keeps_caller_label_and_mode_verb():
    """wedged 后续调的文案：**调用方给的标签要保留**，没给才按 mode 生成动词。

    ⚠ `operation or _describe(...)` 改成 `and` ⇒ 只要调用方给了标签，反而丢掉它、
      退回通用描述（"调用 ComIsh.add"）；而 mode 的两个 `==` 写反会把 set 说成
      "读取"、get 说成"设置" —— 用户按文案去查错方向，永远查不到。
    """
    release = threading.Event()
    with pytest.raises(ComCallTimeout):
        guard_call(release.wait, timeout=0.05, operation="制造超时")
    release.set()

    obj = _Fake()
    with pytest.raises(ComCallTimeout) as e1:
        guard_com_get(obj, ("value",), operation="我的标签")
    assert "我的标签" in str(e1.value), str(e1.value)

    with pytest.raises(ComCallTimeout) as e2:
        guard_com_get(obj, ("value",))
    assert "读取" in str(e2.value), str(e2.value)

    with pytest.raises(ComCallTimeout) as e3:
        guard_com_set(obj, ("value",), 1)
    assert "设置" in str(e3.value), str(e3.value)

    with pytest.raises(ComCallTimeout) as e4:
        guard_com_call(obj, ("add",), 1)
    assert "调用" in str(e4.value), str(e4.value)


def test_apartment_type_returns_none_when_query_fails(monkeypatch):
    """`CoGetApartmentType` 失败必须返回 **None**（调用方按"不可用"降级）。

    ⚠ `hr != 0` 写成 `hr == 0` ⇒ 查询**失败**时反而把未初始化的 apt/qual 当成真实
      类型读出来，而查询**成功**时返回 None ⇒ 所有正常线程都走降级直调，
      护栏形同关闭（超时保护全没了），且报告里看不出异常。
    """
    import ctypes

    class _Ole32:
        def __init__(self, hr, apt):
            self.hr = hr
            self.apt = apt

        def CoGetApartmentType(self, p_apt, p_qual):   # noqa: N802 - 模拟 Win32 API
            p_apt._obj.value = self.apt
            p_qual._obj.value = 0
            return self.hr

    monkeypatch.setattr(ctypes, "windll",
                        type("_W", (), {"ole32": _Ole32(5, 0)})(), raising=False)
    assert cg._apartment_type() is None, "HRESULT 非 0 必须判不可用"

    monkeypatch.setattr(ctypes, "windll",
                        type("_W", (), {"ole32": _Ole32(0, 2)})(), raising=False)
    assert cg._apartment_type() == 2


def test_marshaled_branch_honours_set_get_call(monkeypatch):
    """封送分支里 set/get/call 三种模式各走各的路（这是**写值方向**的判据）。

    ⚠ `mode == "set"` / `mode == "get"` 两处 `==` 写反：set 会掉进去当"调用"执行
      （把属性当函数调 ⇒ TypeError，或更糟：属性恰好可调用 ⇒ 调错东西），
      get 会去 `setattr(root, 末段, args[0])` ⇒ `args[0]` 不存在时 IndexError。
      假对象走的是 `_direct_apply`，**这条分支只有替身 plumbing 才走得到**。
    """
    py = _PyStub()
    monkeypatch.setattr(cg, "_pythoncom", lambda: py)
    monkeypatch.setattr(cg, "_win32_dynamic", lambda: object())
    monkeypatch.setattr(cg, "_apartment_type", lambda: 0)
    monkeypatch.setattr(cg, "_marshal_out", lambda p, o: "stream")
    monkeypatch.setattr(cg, "_wrap_dispatch", lambda dynamic, obj: obj)
    monkeypatch.setattr(cg, "guard_call", lambda fn, *, timeout, operation: fn())

    obj = _ComIsh()
    monkeypatch.setattr(cg, "_marshal_in", lambda p, s: obj)

    assert guard_com_get(obj, ("value",)) == 1, "get 必须读值"
    guard_com_set(obj, ("value",), 9)
    assert obj.value == 9, "set 必须写值"
    assert guard_com_call(obj, ("add",), 2, b=3) == 5, "call 必须调用并回传结果"


def test_env_timeout_rejects_non_finite_and_non_positive(monkeypatch):
    """DEV-01：inf/nan/≤0 一律回默认（inf 曾被放行 ⇒ th.join 抛 OverflowError）。"""
    for bad in ("inf", "-inf", "nan", "0", "-1", "abc"):
        monkeypatch.setenv(cg._ENV_OP, bad)
        assert cg.op_timeout() == cg.OP_TIMEOUT_DEFAULT, bad
    monkeypatch.setenv(cg._ENV_OP, "2.5")
    assert cg.op_timeout() == 2.5


def test_env_finite_float_single_source_boundaries(monkeypatch):
    """env_finite_float 的边界：默认拒 0/负/非有限/超上限；allow_zero 放行 0。"""
    from monitor_tool.utils.envnum import env_finite_float

    monkeypatch.setenv("MONITOR_TEST_ENV", "inf")
    assert env_finite_float("MONITOR_TEST_ENV", 2.0) == 2.0
    monkeypatch.setenv("MONITOR_TEST_ENV", "nan")
    assert env_finite_float("MONITOR_TEST_ENV", 2.0) == 2.0
    monkeypatch.setenv("MONITOR_TEST_ENV", "0")
    assert env_finite_float("MONITOR_TEST_ENV", 2.0) == 2.0
    assert env_finite_float("MONITOR_TEST_ENV", 2.0, allow_zero=True) == 0.0
    monkeypatch.setenv("MONITOR_TEST_ENV", "-3")
    assert env_finite_float("MONITOR_TEST_ENV", 2.0, allow_zero=True) == 2.0
    monkeypatch.setenv("MONITOR_TEST_ENV", "9")
    assert env_finite_float("MONITOR_TEST_ENV", 2.0, maximum=5) == 2.0
    monkeypatch.setenv("MONITOR_TEST_ENV", "3.5")
    assert env_finite_float("MONITOR_TEST_ENV", 2.0) == 3.5
    monkeypatch.delenv("MONITOR_TEST_ENV", raising=False)
    assert env_finite_float("MONITOR_TEST_ENV", 2.0) == 2.0
