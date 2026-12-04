# -*- coding: utf-8 -*-
"""真机验收：**生产 COM 超时护栏**（W0-3 / R-1）—— WPS 忙时任务能否干净失败。

为什么必须真机（CPU 侧用例证明不了的事）
----------------------------------------
W0-3 的机制建立在三个**只有真机才能验证**的事实上：

  ① **跨线程封送**：COM 对象有单元线程亲和性。把主线程创建的 WPS 对象直接丢进
     子线程调用，真机实测 ``RPC_E_WRONG_THREAD (0x8001010E)``
     （"应用程序调用一个已为另一线程整理的接口"）⇒ 护栏必须先
     ``CoMarshalInterThreadInterfaceInStream`` 再在子线程
     ``CoGetInterfaceAndReleaseStream``。这条路径在假对象上**不可能**被覆盖
     （假对象没有 ``_oleobj_``，直接走同线程调用）。
  ② **只有普通 STA 能封送**：真机实测（2026-10-30，本轮两处真实缺陷）——
     * 在**主 STA**（进程主线程，pythoncom 导入时自动初始化）上把对象解回来，
       得到的是坏代理：``Workbook.Name`` 抛 ``AttributeError('<unknown>.Name')``，
       紧接着**整个 WPS 连接断开**；护栏检测到非普通 STA 会主动降级（见
       ``com_guard._apartment_type``）。
     * 因此**本套件必须把全部动作放进一个普通 STA 线程**——这与生产形态一致：
       Web 引擎的任务线程在 ``com_initialized()`` 里创建 WPS 对象（engine.py）。
  ③ **超时真的会到点**：WPS 被宏死循环占住时，``app.Run`` 可能**永久不返回**。
     只有真机才有一份"会卡住的 WPS"可用。

判据（任一不满足 ⇒ 判红 / 退出码 1）
------------------------------------
  ⓪ 执行线程是**普通 STA**（``APTTYPE_STA``）—— 与生产任务线程同形态；
  ① 护栏打开的**工作簿是真对象**（``unwrap`` 把封送的 Workbook 解回来了），
     且姓名等于本次副本 —— 证明「封送 → 调用 → 结果封送回调用线程」整条链可用；
  ② 普通护栏读取（``Version``）返回非空字符串 —— 证明日常调用走的是**封送后**的
     同一条路径，而不是退化直调；
  ③ 宏里跑 8 秒死循环、宏超时预算设 1 秒 ⇒ ``run_macro_robust`` 在忙等结束**之前**
     抛 ``ComCallTimeout``（**不许**变成 False、**不许**挂到宏自己结束）；
  ④ 超时后当前线程处于 wedged：下一次护栏调用**立即**失败（不再触达 WPS）；
  ⑤ ``reset_guard()`` + 等宏自然结束之后，WPS **恢复可用** —— 证明护栏只放弃调用、
     不破坏实例（这是"不杀进程、不误关用户文档"的另一面）。

⚠ 本套件**独占 WPS**（与其它真机套件同纪律：不得并发）。
⚠ 收尾一定会清掉本次副本并退出自己拉起的实例（``quiesce_test_copies``）。

跑法（需真机 WPS；约 20~40 秒）::

    web/backend/.venv/Scripts/python.exe tests/verify_com_guard.py
    web/backend/.venv/Scripts/python.exe tests/verify_com_guard.py --keep   # 排障用：不清场

退出码：0 = 全部判据成立；1 = 判红；2 = 环境不具备（显式 SKIP，**不是**通过）。
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印 "⇒/✓/✗" 会 UnicodeEncodeError
# ⇒ 脚本**崩在打印上**，与"判红"不可分）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import os
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402
from _wps_quiesce import quiesce_test_copies  # noqa: E402

import monitor_tool.wps.com_guard as cg  # noqa: E402
from monitor_tool.core.com_support import HAS_COM, com_initialized  # noqa: E402
from monitor_tool.core.sheet_sync import run_macro_robust  # noqa: E402
from monitor_tool.core.template_patch import (  # noqa: E402
    BIN,
    decode_bin,
    encode_bin,
    safe_rewrite_zip,
)

#: 标准模板（含 WPS JSA 宏容器；与生产同构，约 0.3 MB）。
SRC = os.path.join(_ROOT, "data", "templates", "模板.xlsm")

#: 注入的探针宏名。`MF_` 前缀与生产宏同族，便于 WPS 解析为全局函数。
PROBE = "MF__ComGuardHangProbe"

#: 探针宏的忙等时长（秒）。必须 > 宏超时预算，且不能太长（收尾要等它结束）。
BUSY_SECONDS = 8

#: 宏超时预算（秒）：远小于忙等时长 ⇒ 超时必须先到。
MACRO_TIMEOUT = 1.0

#: 执行线程的总预算（秒）：含忙等收尾与实例退出。
TASK_TIMEOUT = 420

#: 探针宏源码（纯 JS，无外部依赖）。
_PROBE_JS = """

// ===== W0-3 真机探针（注入到副本，绝不进生产模板） =====
function %s() {
    var t0 = (new Date()).getTime();
    while ((new Date()).getTime() - t0 < %d) { }
    return "probe-done";
}
""" % (PROBE, BUSY_SECONDS * 1000)


def log(msg: str = "") -> None:
    print(msg, flush=True)


def _inject_probe(path: str) -> None:
    """把忙等探针宏追加进副本的 JSA 宏容器（zip 原地改写，不动其它部件）。

    ⚠ 注入点必须在 ``</codetext>`` **之前**：``encode_bin`` 的 ``_normalize_shell``
    会按 codetext 重建外壳，**codetext 之外的代码被整体丢弃**（2026-08-30 的致命坑，
    见 ``template_patch_jsa`` 各注入步的注释）。❌ 首版本直接 ``js + _PROBE_JS``
    ⇒ 函数被静默丢弃 ⇒ 真机 ``app.Run`` 一路 ``0x800A03EC``（与"宏不存在"同码）。
    """
    import zipfile

    with zipfile.ZipFile(path) as z:
        raw = z.read(BIN)
    js = decode_bin(raw)
    if PROBE in js:
        return
    if "</codetext>" not in js:
        raise RuntimeError("夹具 JSA 容器缺少 </codetext>，无法注入探针宏")
    patched = js.replace("</codetext>", "\n" + _PROBE_JS + "\n</codetext>", 1)
    safe_rewrite_zip(path, {BIN: encode_bin(patched)})


class _Check:
    """极简判据收集器：逐条打印，最后统一决定退出码。"""

    def __init__(self):
        self.failed = []

    def record(self, name: str, cond: bool, detail: str = "") -> bool:
        mark = "✓" if cond else "✗"
        log("  %s %s%s" % (mark, name, ("  —— " + detail) if detail else ""))
        if not cond:
            self.failed.append(name)
        return cond


def _run_task(pair, checks: _Check) -> None:
    """全部判据（在**普通 STA 线程**里执行，= 生产任务线程的形态）。

    主线程在这里是**主 STA**（pythoncom 导入时自动初始化），在上面解封送对象会
    得到坏代理并断开 WPS 连接（真机实测）⇒ 一律不在主线程碰 COM。
    """
    app = None
    with com_initialized():
        apt = cg._apartment_type()
        checks.record("⓪ 任务线程是普通 STA（与生产 engine 线程同形态）",
                  apt == 0, "apartment=%r（0=普通STA）" % (apt,))

        from monitor_tool.core.run_core import RunHooks

        hooks = RunHooks()
        app = hooks.start_app()

        # ---- ① 护栏打开工作簿（封送 + 返回值回传）----
        wb = None
        try:
            wb = hooks.open_workbook(app, pair.tpl, trust_macros=True)
            try:
                name = cg.unwrap(cg.guard_com_get(wb, ("Name",), timeout=30,
                                                 operation="读取工作簿名"))
            except Exception as exc:  # noqa: BLE001 - 供判据展示
                name = "读取失败：%r" % (exc,)
            checks.record("① 护栏 Open 返回可用的 Workbook 对象", name == pair.tpl_name,
                      "Name=%r（期望 %r）" % (name, pair.tpl_name))
        except Exception as exc:  # noqa: BLE001
            checks.record("① 护栏 Open 返回可用的 Workbook 对象", False,
                      "Open 异常：%r" % (exc,))

        # ---- ② 日常护栏读取（证明走的是封送路径且能回来）----
        try:
            ver = cg.guard_com_get(app, ("Version",), timeout=30,
                                   operation="读取 Version")
        except Exception as exc:  # noqa: BLE001
            checks.record("② 护栏读取 Version", False, "异常：%r" % (exc,))
        else:
            checks.record("② 护栏读取 Version", isinstance(ver, str) and bool(ver),
                      "Version=%r" % (ver,))

        # ---- ③ 宏忙等 ⇒ 1 秒内抛 ComCallTimeout（不是 False、不是挂到 8 秒）----
        cg.reset_guard()
        t0 = time.monotonic()
        timed_out = None
        try:
            ret = run_macro_robust(app, wb, pair.tpl, PROBE, None,
                                   sleep=time.sleep)
            log("      run_macro_robust 返回 %r（未超时）" % (ret,))
        except cg.ComCallTimeout as exc:
            timed_out = exc
        elapsed = time.monotonic() - t0
        checks.record("③ 宏忙等 ⇒ 抛 ComCallTimeout 而非返回 False",
                  timed_out is not None, "耗时 %.2fs" % elapsed)
        checks.record("③ 超时在忙等结束之前到点（不是挂到宏自己结束）",
                  timed_out is not None and elapsed < BUSY_SECONDS,
                  "耗时 %.2fs（宏忙等 %ds）" % (elapsed, BUSY_SECONDS))
        checks.record("③ 文案可行动（含 et.exe 指引）",
                  timed_out is not None and "et.exe" in str(timed_out),
                  str(timed_out).splitlines()[0] if timed_out else "")

        # ---- ④ wedged 短路：下一次调用立即失败，不再触达 WPS ----
        if timed_out is not None:
            t1 = time.monotonic()
            short = None
            try:
                cg.guard_com_get(app, ("Version",), timeout=30,
                                 operation="短路探测")
            except cg.ComCallTimeout as exc:
                short = exc
            short_elapsed = time.monotonic() - t1
            checks.record("④ 超时后后续调用立即短路",
                      short is not None and short_elapsed < 1.0,
                      "耗时 %.2fs" % short_elapsed)
            checks.record("④ 短路异常带上一跳（previous=第一次超时）",
                      short is not None and short.previous is not None,
                      "previous=%r" % (short.previous.operation
                                       if short and short.previous else None))

        # ---- ⑤ 等宏自然结束 + reset ⇒ WPS 恢复可用（护栏不破坏实例）----
        time.sleep(BUSY_SECONDS + 2)
        cg.reset_guard()
        recovered = False
        last_err = None
        for _ in range(6):
            try:
                v2 = cg.guard_com_get(app, ("Version",), timeout=20,
                                      operation="恢复探测")
                if isinstance(v2, str) and v2:
                    recovered = True
                    break
            except Exception as exc:  # noqa: BLE001 - 忙错误重试
                last_err = exc
                cg.reset_guard()
            time.sleep(2)
        checks.record("⑤ 超时后 WPS 恢复可用（实例未被破坏）", recovered,
                  "最后错误：%r" % (last_err,) if not recovered else "")

        # ---- 收尾：正常关闭工作簿 + 退出实例（也走护栏）----
        if wb is not None:
            try:
                cg.guard_com_call(wb, ("Close",), SaveChanges=False, timeout=60,
                                  operation="关闭工作簿")
            except Exception as exc:  # noqa: BLE001 - 收尾失败由 quiesce 兜底
                log("  ! 关闭工作簿失败（由清场兜底）：%r" % (exc,))
        cg.reset_guard()
        try:
            cg.guard_com_call(app, ("Quit",), timeout=60, operation="退出 WPS")
        except Exception as exc:  # noqa: BLE001
            log("  ! 退出 WPS 失败（由清场兜底）：%r" % (exc,))


def main() -> int:
    keep = "--keep" in sys.argv
    if not HAS_COM:
        log("[verify_com_guard] SKIP：本机无 pywin32/COM（HAS_COM=False），无法验证真机护栏。")
        return 2
    if not os.path.isfile(SRC):
        log("[verify_com_guard] SKIP：标准模板不存在：%s" % SRC)
        return 2

    log("=" * 68)
    log("[verify_com_guard] 生产 COM 超时护栏 · 真机验收（W0-3）")
    log("  %s：宏忙等 %ds / 宏超时预算 %.1fs" % (PROBE, BUSY_SECONDS, MACRO_TIMEOUT))
    log("=" * 68)

    # 开跑前清掉上一套残留的测试副本（AGENTS 纪律；用户文档不在临时目录，不会被关）
    pre = quiesce_test_copies(timeout=30)
    log("  开工前清场：closed=%d quit=%s terminated=%r ok=%s"
        % (len(pre.get("closed") or []), pre.get("quit"),
           pre.get("terminated"), pre.get("ok")))

    old_env = os.environ.get("MONITOR_COM_MACRO_TIMEOUT")
    os.environ["MONITOR_COM_MACRO_TIMEOUT"] = str(MACRO_TIMEOUT)

    checks = _Check()
    try:
        pair = fx.make_pair(SRC, None, "comguard")
        log("  夹具副本：%s" % pair.tpl)
        _inject_probe(pair.tpl)

        th = threading.Thread(target=_run_task, args=(pair, checks),
                              name="verify-com-guard", daemon=True)
        th.start()
        th.join(TASK_TIMEOUT)
        if th.is_alive():
            # 执行线程没能在预算内结束：说明 COM 链某处真的挂死了 ⇒ 如实判红。
            checks.record("执行线程在 %d 秒内结束" % TASK_TIMEOUT, False,
                      "线程仍存活（COM 卡死；WPS 可能已无响应）")
    except Exception as exc:  # noqa: BLE001 - 顶层失败如实判红（不伪装成 SKIP）
        import traceback

        traceback.print_exc()
        checks.record("执行链未抛未预期异常", False, repr(exc))
    finally:
        if old_env is None:
            os.environ.pop("MONITOR_COM_MACRO_TIMEOUT", None)
        else:
            os.environ["MONITOR_COM_MACRO_TIMEOUT"] = old_env
        cg.reset_guard()
        if not keep:
            post = quiesce_test_copies(timeout=60)
            log("  收尾清场：closed=%d quit=%s terminated=%r ok=%s"
                % (len(post.get("closed") or []), post.get("quit"),
                   post.get("terminated"), post.get("ok")))
            if not post.get("ok"):
                log("  ! 清场未确认干净（可能有残留 et.exe；下一套件开跑前须 "
                    "py -3 tools/_verify_wps_idle.py 复核）")

    log("-" * 68)
    if checks.failed:
        log("[verify_com_guard] FAIL：%d 条判据不成立：%s"
            % (len(checks.failed), "；".join(checks.failed)))
        return 1
    log("[verify_com_guard] PASS：封送/超时/短路/恢复 四项真机事实均成立。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
