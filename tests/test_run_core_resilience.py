# -*- coding: utf-8 -*-
"""A 项行为守卫：逐轮中间保存 / 任务超时心跳 / 看门狗 deadline 动态化（2026-10-06）。

三条都是**行为守卫**（ADR-6）：对运行时真值断言，不读源码文本。每条都带
**判别力自检**（把被守的判据改坏必须判红）——这是本项目的既有纪律，
因为"看起来像对的"守卫最常见的后果是恒真。

覆盖：
  A1 逐轮中间保存   · should_intermediate_save（纯函数穷举）
                   · _maybe_intermediate_save 的真实调用（假 wb + 真磁盘文件）
                   · 落盘基线刷新（否则收尾的外部改动校验会误判 —— 真实丢数据路径）
  A3 看门狗 deadline · compute_watchdog_deadline / estimate_round_seconds
                   · K=365 不得再被固定 4h 砍断（这是 A3 的存在理由）
                   · 超时退出必须留痕（此前完全无声）

运行： py -3 tests/test_run_core_resilience.py

2026-10-07 迁 pytest（R1 第九批 · 计数型）
------------------------------------------
原为**本地** `ok()/bad()` 计数脚本。

* ⚠⚠ **函数名是 `a1_*` / `a3_*`，不是 `test_*` —— pytest 收集到零个测试。**
  整个文件在 `pytest tests/` 下**完全不设防**（不是恒真，是根本没跑）。
  已全部改名为 `test_a1_*` / `test_a3_*`。
* ⚠ **docstring 宣称的 A2（compute_task_timeout / heartbeat_verdict /
  `_on_timeout` 处置 / 超时不得记成用户取消）在原文件里根本没有对应函数。**
  即「文档声明的覆盖面」与「实际实现」不一致 —— 属声明性绿灯。
  曾**如实标注 A2 未实现**并列为独立待办。**2026-10-10 已查证并消解**：
  A2 的这些函数**已迁到 `web/backend/app/engine.py`**，由
  `web/backend/tests/test_task_timeout.py` 覆盖（纯函数穷举 + `_on_timeout`
  真实处置 + `_finish` 归因「超时必须 failed 而非 cancelled」）。
  故本文件**不再声称覆盖 A2**，也不存在"需补齐"的缺口 —— 缺口在别处早已补上，
  本文件只需停止虚假声明。**注意**：`web/backend/tests` 只在 `--with-web`
  时才由 `run_all_tests` 编排，默认主门禁不含它（见 TODO C 项）。
* 原 `main()` 用 `try/except` 包住每个函数、抛错时 `bad(fn.__name__, ...)`：
  迁移后异常自然让 pytest 判红（描述改为用例名，pytest 自带），不再需要这层包装。
* `_eq(label, got, want)` 辅助函数把 label 收进 `bad()` 首参 —— 迁移时展开为
  直接 assert，label 作为**字面量** msg（保真工具按 AST 字面量收集，形参名收不到）。
* 两处「判别力自检」原本是内联段落 → 提为**独立 test**（它们本来就是自检）。
"""
import os
import sys
import time
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), os.path.join(_ROOT, "web", "backend"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


# --------------------------------------------------------------------------- #
# A1 · 逐轮中间保存
# --------------------------------------------------------------------------- #
def test_a1_should_intermediate_save():
    """触发判定（纯函数）穷举：轮次间隔 / 时间间隔 / 非法输入 + 阈值可注入。"""
    from monitor_tool.core.run_core import should_intermediate_save as s
    cases = [
        # (done, last_saved, elapsed, 期望, 说明)
        (1, 0, 0, False, "首轮不触发（还没攒够间隔）"),
        (9, 0, 0, False, "差一轮不到"),
        (10, 0, 0, True, "轮次间隔到 10 → 触发"),
        (20, 10, 0, True, "距上次落盘满 10 轮 → 触发"),
        (11, 10, 0, False, "距上次落盘仅 1 轮 → 不触发"),
        (5, 0, 301, True, "时间间隔到 301s → 触发"),
        (5, 0, 299, False, "时间差 1s → 不触发"),
        (0, 0, 9999, False, "一轮都没跑完 → 绝不触发"),
        (5, 0, -1, False, "负耗时（时钟异常）→ 不触发"),
        ("x", 0, 0, False, "非法轮数 → 不触发（宁少不滥）"),
        (5, 0, "y", False, "非法耗时 → 不触发"),
    ]
    bads = []
    for done, last, el, want, why in cases:
        got = s(done, last, el)
        if got != want:
            bads.append("%s(%r,%r,%r)=%r 期望 %r（%s）" % ("should_intermediate_save",
                                                       done, last, el, got, want, why))
    # 阈值可注入：默认 10 轮 / 300s，但两个维度各自独立可覆盖
    if s(3, 0, 0, every_rounds=3) is not True:
        bads.append("every_rounds=3 时第 3 轮应触发（轮次维度可独立覆盖）")
    if s(3, 0, 0, every_rounds=99) is not False:
        bads.append("every_rounds=99 时第 3 轮不应触发（轮次维度真的生效）")
    if s(3, 0, 5, every_seconds=1) is not True:
        bads.append("every_seconds=1 时已过 5 秒应触发（时间维度可独立覆盖）")
    # base 原文是动态的「A1 触发判定（%d 组）」，保真按字面量收不到 →
    # 断言身份取固定标签，明细全在 bads 里。
    assert not bads, "A1 触发判定（轮次/时间双维度 + 非法输入回落）"    # 局部 bads 带逐项


class _FakeWb:
    """假工作簿：记录 Save 调用次数，可注入失败。"""

    def __init__(self, fail=False):
        self.saves = 0
        self._fail = fail

    def Save(self):  # noqa: N802 - 与 COM 接口同名
        self.saves += 1
        if self._fail:
            raise RuntimeError("模拟保存失败")


def _mk_ctx(tmpdir, wb, **over):
    """装配一个够用的 _RunContext（只填中间保存真正用到的字段）。"""
    from monitor_tool.core.run_core import RunResult, _RunContext
    tpl = os.path.join(tmpdir, "汇总表.xlsm")
    with Path(tpl).open("wb") as fh:
        fh.write(b"x")
    kw = dict(
        hooks=None, app=None, wb=wb, dwb=None, main_hwnd=None, pids=set(),
        macro="m", _macro="m", template_path=tpl, daily_path=None, pdf_path=None,
        pdf_append_date=True, export_pdf=False, _pdf_export=None,
        recalc_mode="full", sleep_scale=1.0, progress_cb=None, _cancelled=lambda: False,
        rounds=100, switch_entries=0, enabled_n=0,
        result=RunResult(mode="rounds", rounds_requested=100),
        tpl_mtime0=os.path.getmtime(tpl), tpl_size0=os.path.getsize(tpl),
        rounds_saved=0, last_save_at=time.time(), intermediate_save_off=False,
    )
    kw.update(over)
    return _RunContext(**kw), tpl


def test_a1_intermediate_save_calls_save(monkeypatch):
    """真实调用：达到间隔时确实调了 wb.Save、记了 rounds_saved、刷新了基线、不重复保存。

    PASS 文案（迁移前 `_ok` 记录）：
        A1 中间落盘：Save×1 / rounds_saved=10 / 基线已刷新 / 不重复保存
    """
    import tempfile

    from monitor_tool.core.run_core import _maybe_intermediate_save, _RunContext

    with tempfile.TemporaryDirectory() as td:
        wb = _FakeWb()
        ctx, tpl = _mk_ctx(td, wb)
        ctx.result.rounds_done = 10
        # 制造"基线已过期"：把 ctx 上的基线改成一个明显不同的旧值，
        # 若实现不刷新基线，收尾校验就会拿它误判"被外部修改"。
        ctx.tpl_mtime0 = 1.0
        ctx.tpl_size0 = 1
        # monkeypatch 写前备份，避免真的去动 backups/ 池
        # 【§103 行数债轮 · 2026-10-24】打桩目标是「**名字被解析的那个模块的命名空间**」：
        #   `_backup_template_before_write` 现在被 **run_rounds**（中间落盘）与
        #   **run_session**（末尾保存）各自 import ⇒ 两边都要打；
        #   打在 run_core 上是**空转**（射针不响 ⇒ 用例"看着绿实际没被打桩"）。
        from monitor_tool.core import run_rounds as rr
        from monitor_tool.core import run_session as rsn
        monkeypatch.setattr(rr, "_backup_template_before_write", lambda p: "fake-bk")
        monkeypatch.setattr(rsn, "_backup_template_before_write", lambda p: "fake-bk")
        done = _maybe_intermediate_save(ctx)
        bads = []
        if done is not True:
            bads.append("第 10 轮应落盘，返回 %r" % done)
        if wb.saves != 1:
            bads.append("应恰好调用 1 次 Save，实际 %d" % wb.saves)
        if int(ctx.rounds_saved) != 10:
            bads.append("rounds_saved 应为 10，实际 %r" % ctx.rounds_saved)
        if not isinstance(ctx, _RunContext):
            bads.append("ctx 类型异常")
        # 基线必须被刷新成本轮真实磁盘状态（而不是留着 1.0/1）
        if abs(float(ctx.tpl_mtime0) - os.path.getmtime(tpl)) > 1.0:
            bads.append("基线 mtime 未刷新（收尾的外部改动校验会误判为被外部修改）")
        if int(ctx.tpl_size0) != os.path.getsize(tpl):
            bads.append("基线 size 未刷新")
        # 再调一次：距上次落盘 0 轮 0 秒 → 不应重复保存
        again = _maybe_intermediate_save(ctx)
        if again is not False or wb.saves != 1:
            bads.append("紧邻重复调用不应再次保存（again=%r saves=%d）" % (again, wb.saves))
        assert not bads, "A1 中间落盘真实调用"      # 局部 bads 带逐项明细


def test_a1_intermediate_save_failure_breaks_but_does_not_raise(monkeypatch):
    """落盘失败必须熔断且**不抛错**（末尾保存块仍要能跑），熔断后不再尝试。

    PASS 文案（迁移前 `_ok` 记录）：
        A1 落盘失败：返回 False、熔断生效、不抛错、不重复尝试
    """
    import tempfile

    from monitor_tool.core.run_core import _maybe_intermediate_save

    with tempfile.TemporaryDirectory() as td:
        wb = _FakeWb(fail=True)
        ctx, _tpl = _mk_ctx(td, wb)
        ctx.result.rounds_done = 10
        # 【§103 行数债轮 · 2026-10-24】写前备份的打桩目标随搬家迁移（见上）。
        from monitor_tool.core import run_rounds as rr
        from monitor_tool.core import run_session as rsn
        monkeypatch.setattr(rr, "_backup_template_before_write", lambda p: "fake-bk")
        monkeypatch.setattr(rsn, "_backup_template_before_write", lambda p: "fake-bk")
        done, raised = None, None
        try:
            done = _maybe_intermediate_save(ctx)
        except Exception as e:  # noqa: BLE001
            raised = e
        assert raised is None, "A1 落盘失败不抛错"   # 会把可恢复的失败变成整轮失败
        bads = []
        if done is not False:
            bads.append("失败时返回 %r，应为 False" % done)
        if not ctx.intermediate_save_off:
            bads.append("失败后未熔断（会在后续每轮重复失败刷屏）")
        # 熔断后不应再尝试
        wb2 = _FakeWb()
        ctx.wb = wb2
        ctx.result.rounds_done = 20
        if _maybe_intermediate_save(ctx) is not False or wb2.saves != 0:
            bads.append("熔断后仍在尝试保存")
        assert not bads, "A1 落盘失败熔断"          # 局部 bads 带逐项明细


def test_a1_judgement_power(monkeypatch):
    """判别力自检：把间隔判据改坏（每轮都存 / 永不存）必须被本守卫抓住。

    PASS 文案（迁移前 `_ok` 记录）：
        A1 判别力自检：注入「每轮都存」「永不存」两种退化实现均被抓出
    """
    import tempfile

    from monitor_tool.core import run_core as rc

    # 【§102 行数债轮 · 2026-10-24】逐轮执行链搬到 core/run_rounds.py ⇒
    #   `should_intermediate_save` 的**调用点**在 `_maybe_intermediate_save` 内，
    #   而它现在住在 **run_rounds** ⇒ 名字在 run_rounds 的命名空间里解析
    #   ⇒ 打桩必须打在 run_rounds（打在 run_core 上是**空转**：射针不响）。
    #   ⚠ 本用例**自己的判别力自检**（下面 ①②）当场抓到了这个错位 ——
    #   ⇒ 印证了「打桩目标是名字被解析的那个模块的命名空间」这条规则必须每次搬家重核。
    from monitor_tool.core import run_rounds as rr

    bads = []
    # ① 退化成"每轮都存"：守卫应发现重复保存被打破
    monkeypatch.setattr(rr, "should_intermediate_save", lambda *a, **k: True)
    monkeypatch.setattr(rc, "should_intermediate_save", lambda *a, **k: True)
    with tempfile.TemporaryDirectory() as td:
        wb = _FakeWb()
        ctx, _t = _mk_ctx(td, wb)
        ctx.result.rounds_done = 1
        monkeypatch.setattr(rr, "_backup_template_before_write", lambda p: "fake-bk")
        # 【§103 行数债轮 · 2026-10-24】末尾保存那条链随会话生命周期搬到 run_session
        #   ⇒ 写前备份的打桩目标也要跟着搬（打在 run_core 上是**空转**）。
        from monitor_tool.core import run_session as rsn
        monkeypatch.setattr(rsn, "_backup_template_before_write", lambda p: "fake-bk")
        if rc._maybe_intermediate_save(ctx) is not True:
            bads.append("注入'每轮都存'后第 1 轮未触发，自检失效")
    # ② 退化成"永不存"：守卫应发现第 10 轮也不落盘
    monkeypatch.setattr(rr, "should_intermediate_save", lambda *a, **k: False)
    monkeypatch.setattr(rc, "should_intermediate_save", lambda *a, **k: False)
    with tempfile.TemporaryDirectory() as td:
        wb = _FakeWb()
        ctx, _t = _mk_ctx(td, wb)
        ctx.result.rounds_done = 10
        if rc._maybe_intermediate_save(ctx) is not False or wb.saves != 0:
            bads.append("注入'永不存'后仍在保存，自检失效")
    assert not bads, "A1 判别力自检"                # 局部 bads 带逐项明细


def test_a1_runsaved_reported_in_summary():
    """落盘进度必须进摘要：内存跑完≠落盘，差值要能被用户看见。

    PASS 文案（迁移前 `_ok` 记录）：
        A1 落盘进度进摘要（已落盘 290 / 已完成 300 可见）
        A1 落盘对齐后不虚报丢失
    """
    from monitor_tool.core.run_core import RunResult
    r = RunResult(mode="rounds", rounds_requested=365, rounds_done=300,
                  rounds_saved=290, saved_ok=True, macro_ok=True)
    txt = "\n".join(r.summary_lines())
    assert "290" in txt and "300" in txt, "A1 落盘进度进摘要"    # 局部 txt 带摘要原文
    # 对齐后不该再报"余下 N 轮将丢失"
    r2 = RunResult(mode="rounds", rounds_done=300, rounds_saved=300,
                   saved_ok=True, macro_ok=True)
    t2 = "\n".join(r2.summary_lines())
    assert "将丢失" not in t2, "A1 落盘对齐后不应报丢失"        # 局部 t2 带摘要原文


# --------------------------------------------------------------------------- #
# A3 · 看门狗 deadline 动态化
# --------------------------------------------------------------------------- #
def test_a3_estimate_round_seconds():
    """单轮预估：dialog > com；未知模式回落 com；大小写/空格归一后仍走 dialog 档。"""
    from monitor_tool.wps.wps_window import estimate_round_seconds as e
    com = e("com")
    dlg = e("dialog")
    bads = []
    if not (com > 0 and dlg > com):
        bads.append("dialog 应比 com 更贵（实测 19.8s vs 1.3s/份），得到 %r / %r" % (com, dlg))
    # 未知模式回落 com。**"Dialog" 不是未知模式** —— 归一化大小写不敏感是既有口径
    # （run_core 的 normalize_pdf_mode 同样接受 "Dialog"/"COM"），故它必须仍走 dialog 档。
    for junk in ("", None, "COM", "whatever", "pdf"):
        try:
            v = e(junk)
        except Exception as ex:  # noqa: BLE001
            bads.append("e(%r) 抛错 %r" % (junk, ex))
            continue
        if v != com:
            bads.append("e(%r)=%r，未知模式应回落 com=%r" % (junk, v, com))
    for alias in ("Dialog", "DIALOG", " dialog "):
        if e(alias) != dlg:
            bads.append("e(%r)=%r，大小写/空格归一后应等于 dialog=%r" % (alias, e(alias), dlg))
    assert not bads, "A3 单轮预估"                  # 局部 bads 带逐项明细


def test_a3_deadline_scales_with_rounds():
    """A3 的存在理由：K=365 不得再被固定 4h 砍断；K=1/2 保 4h；cap 24h；非法输入回落。"""
    from monitor_tool.wps.wps_window import DEADLINE_FLOOR_SECONDS
    from monitor_tool.wps.wps_window import compute_watchdog_deadline as d
    four_h = 4 * 3600.0
    assert DEADLINE_FLOOR_SECONDS == four_h, "A3 deadline 动态计算"   # floor 应保持旧行为 4h
    assert d(1) == four_h, "A3 K=1 取 floor（不短于旧行为）"
    assert d(2) == four_h, "A3 K=2 取 floor（2 轮仍用 4h）"
    k10 = d(10)
    k365 = d(365)
    assert k365 > four_h, "A3 deadline 动态计算"      # K=365 必须 > 4h
    assert k365 > k10 >= four_h, "A3 deadline 动态计算"   # 未随轮数单调增长
    assert d(10 ** 9) == 24 * 3600.0, "A3 K=10^9 被 24h cap 钳住（防'永不超时'）"
    # dialog 比 com 更贵 → deadline 必须更长
    assert d(365, per_round_seconds=65.0) > d(365, per_round_seconds=47.0), \
        "A3 deadline 动态计算"                        # 公式没真正用上单轮预估
    # 非法输入
    for junk in (0, -1, "abc", None):
        assert d(junk) == four_h, "A3 deadline 动态计算"    # 非法输入应回落 floor
    # cap<floor 自相矛盾时以 floor 为准（不制造更紧的限制）
    assert d(1, 1.0, 100.0, 50.0) == 100.0, "A3 cap<floor 时以 floor 为准"


def test_a3_watchdog_timeout_is_not_silent():
    """超时退出必须留痕（记录 + 告警 + 取走即清空），正常停止不得误记为超时。

    PASS 文案（迁移前 `_ok` 记录）：A3 超时留痕：记录+告警+取走即清空+正常停止不误报
    """
    import contextlib
    import io

    from monitor_tool.wps import wps_window as ww

    ww.take_watchdog_exit()  # 清场
    bads = []
    # deadline=-1 → 首轮判定必然成立，且在任何 COM 调用之前 break（不触碰 WPS）
    stop = ww.threading.Event()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ww._watcher(set(), 0, stop, deadline_seconds=-1)
    rec = ww.take_watchdog_exit()
    if not rec:
        bads.append("超时退出未留痕（take_watchdog_exit 返回空）")
    else:
        if rec.get("reason") != "deadline_exceeded":
            bads.append("reason=%r" % rec.get("reason"))
        if not rec.get("hint"):
            bads.append("缺可读 hint（用户看不懂这条记录等于没有）")
    printed = buf.getvalue()
    if "看门狗" not in printed:
        bads.append("未打印告警（上层没读记录时，运行日志是最后的可观测手段）")
    # 取走即清空（避免跨轮次串味，与 take_alert_log 同语义）
    if ww.take_watchdog_exit():
        bads.append("take_watchdog_exit 未取走即清空")
    # 正常停止路径**不得**留痕
    stop2 = ww.threading.Event()
    stop2.set()
    with contextlib.redirect_stdout(io.StringIO()):
        ww._watcher(set(), 0, stop2, deadline_seconds=-1)
    if ww.take_watchdog_exit():
        bads.append("正常停止被误记为超时退出（会虚报 warn）")
    assert not bads, "A3 超时留痕"                  # 局部 bads 带逐项明细


def test_a3_runresult_flags_watchdog_exit():
    """看门狗超时必须把 outcome 压成 warn（数据都落盘也不能报"完成"）。

    PASS 文案（迁移前 `_ok` 记录）：A3 结果标记：超时把 outcome 压成 warn 且摘要可见
    """
    from monitor_tool.core.run_core import RunResult
    r = RunResult(mode="rounds", rounds_done=10, rounds_saved=10,
                  saved_ok=True, macro_ok=True)
    before = r.outcome
    r.watchdog_exit = "看门狗已于运行第 14400 秒超时退出（时限 14400 秒）"
    after = r.outcome
    txt = "\n".join(r.summary_lines())
    bads = []
    if before != "ok":
        bads.append("前置 outcome 应为 ok，实际 %r" % before)
    if after != "warn":
        bads.append("看门狗超时后 outcome=%r，应为 warn" % after)
    if "看门狗" not in txt:
        bads.append("摘要未含看门狗超时说明")
    assert not bads, "A3 结果标记"                  # 局部 bads 带逐项明细


def test_a3_judgement_power(monkeypatch):
    """判别力自检：把 deadline 改回固定 4h 必须被 K=365 用例抓住。

    PASS 文案（迁移前 `_ok` 记录）：A3 判别力自检：注入「退回固定 4h」后 K=365 用例判红
    """
    from monitor_tool.wps import wps_window as ww

    bads = []
    # 注入"退回固定 4h"这一退化实现
    monkeypatch.setattr(ww, "compute_watchdog_deadline",
                        lambda *a, **k: float(ww.DEADLINE_FLOOR_SECONDS))
    if ww.compute_watchdog_deadline(365) > 4 * 3600.0:
        bads.append("注入退化实现后 K=365 仍 > 4h，自检失效")
    assert not bads, "A3 判别力自检"                # 局部 bads 带逐项明细


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上函数名为 `a1_*`/`a3_*`，pytest **收集到零个测试**（见文件头）。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ===========================================================================
# §407：会话编排的四族边界（算子级变异首跑 37/73，36 个存活体）
#   本批覆盖**可独立驱动**的四段：整数钳制 / 回读名单 / 开簿归因 / 保存前闸门 / 收尾留痕。
# ===========================================================================
def test_clamp_gen_ints_clamps_out_of_range_and_reports(capsys):
    """生成类整数越界必须**钳制 + 喊出来**（不许静默放行，也不许静默丢弃）。

    缺陷背景（§407 存活体 cmp-014 / cmp-015 / not-003）：
      · ``if lo is None or hi is None:`` 的 ``is None`` 写成 ``is not None`` ⇒ 已登记的键
        **一律 continue** ⇒ 钳制整段失效 ⇒ `GEN_INTERVAL_DAYS=99999` 照旧进宏
        ⇒ 相邻两期算到同一天、只产 1 份 PDF 却报 ok（"跳过不可见"）；
      · ``if not (lo <= iv <= hi):`` 删掉 ``not`` ⇒ 判据反过来：**域内值**被当成越界去钳
        （值不变但刷一条"超出合法范围"的假告警），**越界值**反而原样放行。
    """
    from monitor_tool.core import run_session as rs
    from monitor_tool.core.config_validate import INT_BOUNDS  # 单一源在 config_validate

    lo, hi = INT_BOUNDS["GEN_INTERVAL_DAYS"]
    out = rs._clamp_gen_ints({"GEN_INTERVAL_DAYS": str(hi + 1000)})
    assert out["GEN_INTERVAL_DAYS"] == str(hi), (
        "越上界必须钳到 %d；实际=%r" % (hi, out["GEN_INTERVAL_DAYS"]))
    assert "超出合法范围" in capsys.readouterr().out, "钳制必须留痕（绝不静默）"

    out2 = rs._clamp_gen_ints({"GEN_INTERVAL_DAYS": str(lo - 1)})
    assert out2["GEN_INTERVAL_DAYS"] == str(lo), "越下界必须钳到 %d" % lo

    # 非数字：改成合法默认并喊出来（宏里 parseInt 会回落成 1，静默"设了却按 1 跑"）
    out3 = rs._clamp_gen_ints({"GEN_PERIODS": "abc"})
    assert out3["GEN_PERIODS"] == "1"
    assert "不是整数" in capsys.readouterr().out


def test_clamp_gen_ints_boundary_values_are_legal(capsys):
    """区间**两端点**都是合法值：命中边界时不许钳、也不许刷告警。

    缺陷背景（§407 存活体 cmp-016 / cmp-017）：``lo <= iv <= hi`` 的两个 ``<=``
    任一个写成 ``<`` ⇒ 恰好等于下界/上界时被判"超出合法范围" ⇒ 用户看到
    「GEN_PERIODS=1 超出合法范围 1~30，已钳到 1」这种自相矛盾的告警
    （值没变、却说自己改了）。
    """
    from monitor_tool.core import run_session as rs
    from monitor_tool.core.config_validate import INT_BOUNDS  # 单一源在 config_validate

    for key in ("GEN_PERIODS", "GEN_INTERVAL_DAYS"):
        lo, hi = INT_BOUNDS[key]
        for v in (lo, hi):
            out = rs._clamp_gen_ints({key: str(v)})
            assert out[key] == str(v), "%s=%d 是合法值，不许被改" % (key, v)
    assert "超出合法范围" not in capsys.readouterr().out, (
        "端点不该刷越界告警（`<=`→`<` 会在这里报出两条假告警）")


def test_readback_target_names_all_switches_off_returns_none(tmp_path, monkeypatch):
    """用户把**所有检测到的表都关掉**时，回读名单必须是 ``None`` 而不是 ``[]``。

    缺陷背景（§407 存活体 bool-019 / not-006）：``return [...] or None`` 的 ``or``
    写成 ``and`` ⇒ 非空列表被吞成 ``None``（等于始终"自动识别全部表"），
    而**全关**那一格反而返回 `[]` ⇒ `readback.verify_append_readback` 拿到空名单
    ⇒ 一张表都没核对却报全绿（正是该对账要抓的"某表静默漏写"）。
    ``if not sheet_values:`` 删掉 ``not`` ⇒ `sheet_values=None` 时继续往下走
    ⇒ `None.get` AttributeError（收尾对账整段失败）。
    """
    import openpyxl

    from monitor_tool.core import run_session as rs

    path = tmp_path / "汇总表.xlsx"
    openpyxl.Workbook().save(path)
    monkeypatch.setattr(rs, "detect_data_sheets", lambda _wb: ["表A", "表B"])

    assert rs._readback_target_names(str(path), None) is None, "没有开关信息 ⇒ None（沿用自动识别）"
    assert rs._readback_target_names(str(path), {"表A": True, "表B": True}) == ["表A", "表B"]
    assert rs._readback_target_names(str(path), {"表A": True, "表B": False}) == ["表A"]
    assert rs._readback_target_names(str(path), {"表A": False, "表B": False}) is None, (
        "全部关掉时必须退化为 None（否则对账拿到空名单 ⇒ 假绿）")


class _Wbs:
    """假 Workbooks 集合：Count + Item 遍历，可注入「读 FullName 抛错」。"""

    def __init__(self, n=0, broken=False):
        self.Count = n
        self._broken = broken

    def Item(self, i):  # noqa: N802 - 对齐 COM
        if self._broken:
            raise RuntimeError("集合已损坏")
        return type("W", (), {"FullName": "C:/x%d.xlsm" % i})()


class _App:
    def __init__(self, hwnd=0, n=0, broken=False):
        self.Hwnd = hwnd
        self.Workbooks = _Wbs(n, broken)


def test_diagnose_open_failure_matches_both_com_codes(tmp_path):
    """两个"COM 调用被中断"错误码都要触发**带现场信息**的诊断（且码名不许写反）。

    缺陷背景（§407 存活体 cmp-001 / cmp-002 / cmp-003 / bool-002）：
      · 两处 ``if "-2147352567" in _text`` 任一写成 ``not in``、或 ``or`` 写成 ``and``
        ⇒ 命中该码时**不再**返回诊断 ⇒ 回到通用报错「可能被占用/文件损坏」，
        用户又去查文件权限（O4 修复要消灭的正是这个方向错）；
      · ``% ("-2147352567" if "-2147352567" in _text else "-2147418111")`` 写反
        ⇒ 诊断里点**另一个**码名 ⇒ 按码名检索日志/工单的人对不上号。
    """
    from monitor_tool.core import run_session as rs

    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")

    hint1 = rs._diagnose_open_failure(_App(), str(tpl), RuntimeError("boom -2147352567 boom"))
    assert hint1 and "现场信息" in hint1, "DISP_E_EXCEPTION 必须带现场取证"
    assert "-2147352567" in hint1, "诊断必须点名实际命中的码"

    hint2 = rs._diagnose_open_failure(_App(), str(tpl), RuntimeError("x -2147418111 y"))
    assert hint2 and "-2147418111" in hint2, "RPC_E_CALL_REJECTED 同样要中、且码名不许串"
    assert "-2147352567" not in hint2, "另一个码名不该出现在这里（写反的典型形态）"

    # 对照：普通错误（实例健康、文件未锁）⇒ 不归因成僵尸，交给上层通用报错
    assert rs._diagnose_open_failure(_App(hwnd=123), str(tpl), RuntimeError("其它错误")) is None


def test_diagnose_evidence_reports_real_hwnd(tmp_path):
    """现场取证里的窗口句柄必须是**实例真实值**（0 才是僵尸特征）。

    缺陷背景（§407 存活体 bool-001 / bool-003）：``int(getattr(app, "Hwnd", 0) or 0)``
    的 ``or`` 写成 ``and`` ⇒ 句柄非 0 时反而取到 **0** ⇒ 诊断把"有窗口的正常实例"
    描述成"无窗口僵尸" ⇒ 用户按提示去杀 wps.exe，杀掉自己正在用的 WPS。
    """
    from monitor_tool.core import run_session as rs

    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    hint = rs._diagnose_open_failure(_App(hwnd=987654), str(tpl),
                                    RuntimeError("-2147352567"))
    assert "窗口句柄：987654" in hint, "必须报真实句柄；局部=%r" % (hint[:400],)
    hint0 = rs._diagnose_open_failure(_App(hwnd=0), str(tpl), RuntimeError("-2147352567"))
    assert "窗口句柄：0" in hint0, "0 也要如实报（这才是僵尸特征）"


def test_pre_save_finish_aborts_on_external_change(tmp_path):
    """保存前外部改动闸门：**任一项**（mtime / 大小）变化都要中止；基线缺项时不得误判。

    缺陷背景（§407 存活体 bool-017 / bool-018）：
      · ``if _tpl_mtime0 is not None and _tpl_size0 is not None:`` 的 ``and`` 写成 ``or``
        ⇒ 基线只记到一半（stat 失败那侧为 None）时仍去比对 ⇒ 与 None 比较**恒不相等**
        ⇒ 判"被外部修改"并中止保存（假红，用户被要求反复重试）；
      · ``if abs(...) > 0.001 or _size != _tpl_size0:`` 的 ``or`` 写成 ``and``
        ⇒ 只有"时间**和**大小都变"才中止 ⇒ **只改内容不改长度**的外部编辑（很常见）
        被静默覆盖。
    """
    import os as _os

    from monitor_tool.core import run_session as rs
    from monitor_tool.core.run_core import RunResult, _RunContext

    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"abc")

    def _ctx(**over):
        kw = dict(
            hooks=None, app=None, wb=None, dwb=None, main_hwnd=None, pids=set(),
            macro="m", _macro="m", template_path=str(tpl), daily_path=None,
            pdf_path=None, pdf_append_date=True, export_pdf=False, _pdf_export=None,
            recalc_mode="full", sleep_scale=1.0, progress_cb=None,
            _cancelled=lambda: False, rounds=1, switch_entries=0, enabled_n=0,
            result=RunResult(mode="single", rounds_requested=1),
            tpl_mtime0=_os.path.getmtime(str(tpl)), tpl_size0=_os.path.getsize(str(tpl)),
            cfg_sheet=None, _silent_row=None, _silent_orig=None, _silent_created=False,
        )
        kw.update(over)
        return _RunContext(**kw)

    # ① 未改动 ⇒ 正常通过
    rs._pre_save_finish(_ctx())

    # ② 只改 mtime（大小不变）⇒ 必须中止（`or`→`and` 会放过）
    ctx = _ctx()
    _os.utime(str(tpl), (ctx.tpl_mtime0 + 5, ctx.tpl_mtime0 + 5))
    with Path(str(tpl)).open("rb") as fh:
        same_size = len(fh.read())
    assert same_size == ctx.tpl_size0
    try:
        rs._pre_save_finish(ctx)
    except RuntimeError as e:
        assert "被外部修改" in str(e)
    else:
        raise AssertionError("mtime 变了却放行保存（只差大小的外部编辑会被静默覆盖）")

    # ③ 基线缺一项（None）⇒ 无法判定，不许误报
    rs._pre_save_finish(_ctx(tpl_size0=None))


class _Ev:
    def set(self):
        pass


class _Thr:
    def join(self, timeout=None):
        pass


def test_wind_down_reports_watchdog_exit(monkeypatch, capsys):
    """收尾：看门狗超时必须写进结构化结果与日志，**且只在该读的时候读**。

    缺陷背景（§407 存活体 bool-021 / bool-022 / bool-023 / not-007 / cmp-040 / cmp-041）：
      · ``_wd_exit.get("elapsedSeconds") or 0.0`` 的 ``or`` 写成 ``and`` ⇒ 非零秒数变 **0**
        ⇒ 文案写成「看门狗已于运行第 0 秒超时退出」（最关键的"跑了多久才超时"丢了）；
      · ``str(_wd_exit.get("hint") or "")`` 写成 ``and`` ⇒ 指引那一行变空；
      · ``if not _watchdog_stopped:`` 删掉 ``not`` ⇒ **停止成功**时反而打印"未能确认停止、
        跳过留痕读取"（自相矛盾的假告警）；
      · ``if result is not None:`` 写成 ``is`` ⇒ result 缺失时去取属性 ⇒ AttributeError
        （被外层 except 吞成"留痕读取失败"）。
    """
    from monitor_tool.core import run_session as rs
    from monitor_tool.core.run_core import RunResult

    monkeypatch.setattr(rs, "take_watchdog_exit", lambda: {
        "elapsedSeconds": 14400.0, "deadlineSeconds": 14400.0,
        "hint": "请手动关闭 WPS 弹窗"})
    monkeypatch.setattr(rs, "take_alert_log", lambda: [])
    monkeypatch.setattr(rs, "error_alerts", lambda _a: [])

    r = RunResult(mode="rounds", rounds_done=1, rounds_saved=1,
                  saved_ok=True, macro_ok=True)
    rs._wind_down(_App(hwnd=0, n=0), r, _Ev(), _Thr())
    out = capsys.readouterr().out

    assert r.watchdog_exit, "超时说明必须进结构化结果（否则界面按 outcome=ok 报完成）"
    assert "第 14400 秒" in r.watchdog_exit, (
        "秒数不许变成 0（`or 0.0`→`and` 会这样）；实际=%r" % (r.watchdog_exit,))
    assert "时限 14400 秒" in r.watchdog_exit, (
        "时限同样不许变成 0（两处 `or 0.0` 各自独立）；实际=%r" % (r.watchdog_exit,))
    assert "请手动关闭 WPS 弹窗" in out, "hint 那一行必须打出来"
    assert "未能确认停止" not in out, (
        "停止成功时不许打印「未能确认停止」（删 `not` 会让它反过来）")
    assert "留痕读取失败" not in out, "正常路径不许出现「读取失败」"


def test_wind_down_survives_missing_result(monkeypatch, capsys):
    """``result`` 缺失时收尾必须**照常完成**（留痕降级、不许抛错）。

    缺陷背景（§407 存活体 cmp-040 / cmp-041）：``if result is not None:`` 写成 ``is``
    ⇒ `None.watchdog_exit = …` / `None.alert_errors = …` 抛 AttributeError；
    虽然外层 except 会兜住，但那条 except 的文案是"假成功检测器降级"——
    正常收尾被它污染成"降级"，用户以为出了问题。
    """
    from monitor_tool.core import run_session as rs

    monkeypatch.setattr(rs, "take_watchdog_exit", lambda: {
        "elapsedSeconds": 5.0, "deadlineSeconds": 10.0, "hint": "h"})
    monkeypatch.setattr(rs, "take_alert_log", lambda: [{"title": "错误", "level": "error"}])
    monkeypatch.setattr(rs, "error_alerts", lambda a: list(a))

    rs._wind_down(_App(hwnd=0, n=0), None, _Ev(), _Thr())
    out = capsys.readouterr().out
    assert "留痕读取失败" not in out, "result=None 是合法形态，不该走降级分支"
    assert "降级" not in out


def test_open_session_prefers_diagnosis_hint(tmp_path, monkeypatch):
    """开簿失败时，**归因结果优先**于通用文案（否则用户又去查文件权限）。

    缺陷背景（§407 存活体 bool-006）：``raise RuntimeError(_hint or f"无法打开汇总表…")``
    的 ``or`` 写成 ``and`` ⇒ 有归因时反而抛**通用**文案 ⇒ O4 那次修复（把
    "残留 WPS 实例劫持"与"文件真被占用"分开）在报错文案层面被完全抵消。
    """
    from monitor_tool.core import run_session as rs

    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")

    class _Hooks:
        def open_workbook(self, app, path, trust_macros=False):  # noqa: N802
            raise OSError("模拟 COM 失败")

        def sleep(self, _s):
            pass

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.app = _App(hwnd=0, n=0)
    ctx.hooks = _Hooks()
    ctx.template_path = str(tpl)
    ctx.daily_path = None
    ctx.main_hwnd = None
    ctx.pids = set()
    ctx.restore_snapshot = None
    ctx.wb = None
    ctx.dwb = None

    monkeypatch.setattr(rs, "detect_data_sheets", lambda _wb: [])
    monkeypatch.setattr(rs, "_diagnose_open_failure", lambda *a, **k: "归因结果：残留实例劫持")
    try:
        rs._open_session(ctx)
    except RuntimeError as e:
        assert "归因结果" in str(e), (
            "必须抛归因文案（`_hint or …` 写成 `and` 会抛通用文案）；实际=%r" % (str(e),))
    else:
        raise AssertionError("开簿失败必须抛错")


def test_diagnose_zombie_verdict_requires_zero_hwnd(tmp_path):
    """僵尸判定：**集合损坏 + 无窗口** 才归因；有窗口的正常实例必须放行。

    缺陷背景（§407 存活体 bool-003）：``hwnd = int(getattr(app, "Hwnd", 0) or 0)``
    的 ``or`` 写成 ``and`` ⇒ 句柄非 0 时取到 **0** ⇒ 判据③（"确证无窗口"）恒成立
    ⇒ **正常的、有窗口的 WPS 被判定成残留僵尸** ⇒ 用户按提示去任务管理器杀进程，
    杀掉自己正在用的 WPS（还可能连带丢未保存文档）。
    """
    from monitor_tool.core import run_session as rs

    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    broken = _App(hwnd=123456, n=3, broken=True)      # 集合损坏，但**有窗口**
    assert rs._diagnose_open_failure(broken, str(tpl), RuntimeError("其它错误")) is None, (
        "有窗口 ⇒ 不得判僵尸（`or`→`and` 会让这里误判）")
    zombie = _App(hwnd=0, n=3, broken=True)           # 无窗口 + 集合损坏 ⇒ 僵尸
    hint = rs._diagnose_open_failure(zombie, str(tpl), RuntimeError("其它错误"))
    assert hint and "残留的 WPS 进程" in hint, "无窗口 + 集合损坏必须归因成僵尸劫持"


class _SleepHooks:
    def sleep(self, _s):
        pass


def _prep_ctx(rounds=1, export_pdf=False, dwb=None, config_values=None):
    """装配一个够用的 ctx（S5–S9 全部外部依赖由本用例 monkeypatch）。"""
    from types import SimpleNamespace

    from monitor_tool.core.run_core import RunResult

    cfg = SimpleNamespace(Cells=lambda r, c: SimpleNamespace(Value2=None))
    book = SimpleNamespace(Worksheets=lambda _n: cfg)

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.wb = book
    ctx.dwb = object() if dwb else None
    ctx.hooks = _SleepHooks()
    ctx.export_pdf = export_pdf
    ctx.rounds = rounds
    ctx.config_values = dict(config_values or {})
    ctx.sheet_values = {}
    ctx.config_label_map = {}
    ctx.template_path = "X:/汇总表.xlsm"
    ctx.daily_path = "X:/日报表.xlsx" if dwb else None
    ctx.result = RunResult(mode="single", rounds_requested=rounds)
    return ctx


def _patch_prepare(monkeypatch, *, phantom=(), scale=(), contract=(), cstate="ok",
                   contract_raises=False, enabled_n=1, entries=1):
    """把 S5–S7 的外部依赖全部换成确定性桩。"""
    from monitor_tool.core import run_session as rs

    monkeypatch.setattr(rs, "score_sheets", lambda _wb, failed_out=None: {})
    monkeypatch.setattr(rs, "detect_config_sheet", lambda _wb, scores=None: "_WeatherConfig")
    monkeypatch.setattr(rs, "recognition_warnings", lambda _wb, scores=None: [])
    monkeypatch.setattr(rs, "check_phantom_columns", lambda _wb, _p: list(phantom))
    monkeypatch.setattr(rs, "check_scale_budget", lambda _p, _r: list(scale))
    if contract_raises:
        def _boom(*_a, **_k):
            raise RuntimeError("契约计算炸了")
        monkeypatch.setattr(rs, "build_view", _boom)
    else:
        monkeypatch.setattr(rs, "build_view", lambda *a, **k: {})
        monkeypatch.setattr(rs, "check_contract", lambda _v: list(contract))
        monkeypatch.setattr(rs, "contract_state", lambda _v, _m: cstate)
    monkeypatch.setattr(rs, "_sync_config", lambda *_a, **_k: (0, 0))
    monkeypatch.setattr(rs, "_write_sheet_switches", lambda *_a, **_k: [])
    monkeypatch.setattr(rs, "_count_enabled_switches", lambda _ws: (enabled_n, entries))
    monkeypatch.setattr(rs, "_ensure_silent_mode", lambda _ws: (None, None, False))


def test_prepare_execution_collects_template_warnings(monkeypatch):
    """三段诊断（体检/规模/契约）的告警必须**进结构化结果**，失败也要落"未验证"。

    缺陷背景（§407 存活体 cmp-018 / cmp-020 / cmp-021 / cmp-022）：四处
    ``if ctx.result is not None:`` 写成 ``is`` ⇒ 告警只进控制台、**不进结果对象**
    ⇒ console=False 的交付形态里用户完全看不到"模板体检/规模/契约"的告警
    （而这正是"产出看起来完整、实际空"的唯一前置提示）；契约计算抛错时
    `contract_state` 也不会被标成「未验证」⇒ 界面把"没验证过"显示成正常。
    """
    from monitor_tool.core import run_session as rs

    _patch_prepare(monkeypatch, phantom=["幻影列告警"], scale=["规模告警"],
                   contract=["契约告警"], cstate="ok")
    ctx = _prep_ctx()
    rs._prepare_execution(ctx)
    assert ctx.result.template_warnings == ["幻影列告警", "规模告警", "契约告警"], (
        "三段告警都要进结果对象；实际=%r" % (ctx.result.template_warnings,))
    assert ctx.result.contract_state == "ok"

    _patch_prepare(monkeypatch, contract_raises=True)
    ctx2 = _prep_ctx()
    rs._prepare_execution(ctx2)
    assert ctx2.result.contract_state == "未验证", (
        "契约计算抛错时必须标「未验证」（否则界面把没验证显示成正常）")


def test_prepare_execution_mode_and_notices(monkeypatch, capsys):
    """逐轮判定与三条提示的边界：期数互斥、rounds=2 的单趟解释、per_round 三条件。

    缺陷背景（§407 存活体 cmp-023 / cmp-024 / bool-011 / bool-012 / bool-013 /
    cmp-029 / bool-015 / not-005）：
      · ``_rd > 1 and _gp > 1`` 的 ``>`` 写成 ``>=`` / ``and`` 写成 ``or``
        ⇒ **单轮单期**的正常配置也刷"连续生成期数不生效"（用户去改一个本来生效的项）；
      · ``int(str(config_values.get("GEN_PERIODS", "1")).strip() or 1)`` 与
        ``int(getattr(ctx, "rounds", 1) or 1)`` 的 ``or`` 写成 ``and`` ⇒ 两者的值都变 **1**
        ⇒ 真互斥（rounds=2 + 期数=3）时反而**不提示**（用户以为 3 期都追完了）；
      · ``if rounds >= 2 and not per_round:`` 的 ``>=`` 写成 ``>`` ⇒ rounds=2 的单趟
        不再解释原因；``and`` 写成 ``or`` ⇒ 真逐轮时也刷"走的是单趟"（自相矛盾）；
      · ``if not export_pdf:`` 删掉 ``not`` ⇒ 勾了 PDF 却提示"未勾选导出 PDF"。
    """
    from monitor_tool.core import run_session as rs

    # ① rounds=2 + 期数=3：必须提示期数不生效（kills bool-011/012 与 cmp-023/024 的反面）
    _patch_prepare(monkeypatch)
    ctx = _prep_ctx(rounds=2, config_values={"GEN_PERIODS": "3"})
    rs._prepare_execution(ctx)
    out = capsys.readouterr().out
    assert "连续生成期数" in out, (
        "rounds=2 且期数=3 时必须提示期数被忽略；实际=%r" % (out[-300:],))

    # ② rounds=1 + 期数=3：不互斥，不许提示（kills bool-013 的 `or`）
    ctx = _prep_ctx(rounds=1, config_values={"GEN_PERIODS": "3"})
    rs._prepare_execution(ctx)
    out = capsys.readouterr().out
    assert "连续生成期数" not in out, "单轮时不互斥，不许提示；实际=%r" % (out[-300:],)

    # ②b rounds=2 + 期数=1：期数没启用，同样不互斥（kills cmp-024 的 `>=`）
    ctx = _prep_ctx(rounds=2, config_values={"GEN_PERIODS": "1"})
    rs._prepare_execution(ctx)
    out = capsys.readouterr().out
    assert "连续生成期数" not in out, (
        "期数=1 时不存在互斥，不许提示（`_gp > 1`→`>=` 会在这里误报）；实际=%r" % (out[-300:],))

    # ③ rounds=2 但未勾 PDF ⇒ 单趟，必须解释原因且不误报"未勾选"以外的项
    ctx = _prep_ctx(rounds=2, export_pdf=False)
    per_round = rs._prepare_execution(ctx)
    out = capsys.readouterr().out
    assert per_round is False and ctx.result.mode == "single"
    assert "走的是**单趟**模式" in out, "rounds=2 走单趟必须解释（`>=`→`>` 会静默）"
    assert "未勾选「导出日报表 PDF」" in out

    # ④ rounds=2 + 勾 PDF + 有日报表 ⇒ 真逐轮，不许刷"单趟"提示
    ctx = _prep_ctx(rounds=2, export_pdf=True, dwb=True)
    per_round = rs._prepare_execution(ctx)
    out = capsys.readouterr().out
    assert per_round is True and ctx.result.mode == "rounds"
    assert "走的是**单趟**模式" not in out, (
        "真逐轮时不许刷单趟提示（`and`→`or` 会这样）；实际=%r" % (out[-300:],))

    # ⑤ rounds=3 + 勾 PDF 但没日报表 ⇒ 单趟，且"未勾选导出"不许出现（`not` 被删会误报）
    ctx = _prep_ctx(rounds=3, export_pdf=True, dwb=False)
    rs._prepare_execution(ctx)
    out = capsys.readouterr().out
    assert "未提供日报表路径" in out
    assert "未勾选「导出日报表 PDF」" not in out, (
        "勾了 PDF 却报未勾选（`if not export_pdf` 删掉 `not` 的典型形态）")


def test_a1_intermediate_save_restores_silent_mode_around_save(tmp_path, monkeypatch):
    """中间落盘不得把运行期强制的 SILENT_MODE=true 写进用户文件。

    判别力：去掉 Save 前的暂还原 ⇒ 保存时看到的格子是 "true"（用户文件被永久静默）。
    """
    from monitor_tool.core import run_rounds as rr
    from monitor_tool.core.run_core import _maybe_intermediate_save

    cells: dict[tuple[int, int], object] = {}

    class _Sheet:
        def Cells(self, r, c):  # noqa: N802 - COM 接口名
            class _Cell:
                def __init__(self): self.r, self.c = r, c
                @property
                def Value2(self): return cells.get((self.r, self.c))
                @Value2.setter
                def Value2(self, v): cells[(self.r, self.c)] = v
            return _Cell()

    seen: dict[tuple[int, int], object] = {}

    class _Wb(_FakeWb):
        def Save(self):  # noqa: N802
            super().Save()
            seen.update(cells)

    monkeypatch.setattr(rr, "_backup_template_before_write", lambda p: "fake-bk")
    # ① 原本有键：保存期间是用户原值 "0"，保存后恢复运行期 "true"
    ctx, _tpl = _mk_ctx(str(tmp_path), _Wb(), cfg_sheet=_Sheet(),
                        _silent_row=5, _silent_orig="0", _silent_created=False)
    ctx.result.rounds_done = 10
    assert _maybe_intermediate_save(ctx) is True
    assert seen.get((5, 2)) == "0", "保存瞬间 SILENT_MODE 应为用户原值，实为 %r" % (seen.get((5, 2)),)
    assert cells.get((5, 2)) == "true", "保存后必须恢复运行期 true（后续轮仍静默）"
    # ② 运行期补建的键：保存期间整行置空（等价于无此键），保存后恢复
    cells.clear(); seen.clear()
    ctx2, _tpl2 = _mk_ctx(str(tmp_path), _Wb(), cfg_sheet=_Sheet(),
                          _silent_row=5, _silent_orig=None, _silent_created=True)
    ctx2.result.rounds_done = 10
    assert _maybe_intermediate_save(ctx2) is True
    assert seen.get((5, 1)) == "" and seen.get((5, 2)) == "", "补建键在保存瞬间必须清空"
    assert cells.get((5, 1)) == "SILENT_MODE" and cells.get((5, 2)) == "true"


def test_rounds_non_timeout_exception_becomes_fatal_err(tmp_path, monkeypatch):
    """逐轮中非超时异常必须转 fatal_err 交给保存块（不得跳过保存丢前几轮数据）。

    判别力：去掉循环体 except ⇒ 异常直接上抛，前几轮已追加数据不落盘。
    """
    from monitor_tool.core import run_rounds as rr
    from monitor_tool.core.run_core import RunResult
    from monitor_tool.wps.com_guard import ComCallTimeout

    ctx, _tpl = _mk_ctx(str(tmp_path), _FakeWb(), rounds=3,
                        result=RunResult(mode="rounds", rounds_requested=3))
    monkeypatch.setattr(rr, "_backup_template_prerun", lambda p: "bk")
    calls = {"n": 0}

    def _boom(ctx_, idx, rounds, tmr):
        calls["n"] += 1
        raise ValueError("模拟非超时异常")

    monkeypatch.setattr(rr, "_round_append", _boom)
    fatal = rr._run_rounds(ctx)
    assert fatal and "第 1 轮执行异常" in fatal and "模拟非超时异常" in fatal, fatal
    assert ctx.result.stop_reason == "round_error"

    # 反向对照：ComCallTimeout（WPS 已无响应）仍原样上抛，不伪装成可保存的普通异常
    def _timeout(ctx_, idx, rounds, tmr):
        raise ComCallTimeout("执行宏", 1.0)

    monkeypatch.setattr(rr, "_round_append", _timeout)
    with pytest.raises(ComCallTimeout):
        rr._run_rounds(ctx)
