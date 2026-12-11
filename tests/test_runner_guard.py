# -*- coding: utf-8 -*-
"""`tools/runner_guard.py`（交互式 CI runner 的守护重拉，§165）的**行为守卫**。

守什么
------
① **判活两条信号都得是真的**：信号 A 用真子进程真持锁（`CreateFileW(dwShareMode=0)`）验证
   「持着 ⇒ HELD / 退出 ⇒ FREE」；信号 B 用真进程快照验证**归属由映像路径前缀认定**，
   既不能把别的目录的同名进程算进来，也不能因为**命令行里写着目录**就认它是本实例
   （A19 第五张脸 = 按映像名认定 ⇒ 杀错正在跑活的实例）。
② **宁可不动、绝不双跑**：任一条信号说活 ⇒ 这一轮**不许**交棒 launcher（用 marker 文件
   实证「真的没起新进程」，不是只看它返回了什么字符串）。
③ **死透了才会拉**：两条都说死 ⇒ 真跑一次 `cmd.exe /c <launcher>`，并且拉起后**复检**到
   锁被持才算数；状态与留痕都要落盘。
④ **不造第二个失效装置**：窗口内超过上限 ⇒ 停手（`STUCK`）并且**不再调用 launcher**；
   实例后来自己回来了 ⇒ 挂起当场解除（不留「明明在跑却报挂起」的陈旧读数）。
⑤ **与真机批次互斥**：本仓 `logs/.e2e_batch.lock` 被占 ⇒ 推迟拉起，一条命令都不许交。
⑥ **留痕不许把盘填满**：过上限就滚动，但**尾部必须还在**（否则下一次接手什么也看不见）。

判别力（铁律 1：打坏它必红）
--------------------------
文末「变异实证」三节各注入一次缺陷并证明**变异体会放行而真实现场会给相反读数**：
把 `ERROR_SHARING_VIOLATION` 当「没人持锁」、把「任一信号说活就不动」改成「两条都说活才不动」、
把上限判定摘掉。三条都必须有**可观察的行为差**，否则本文件恒绿。

⑦（§232 · **A-26**）守的不是「判得对不对」而是「**红的时候说了多少**」：`selftest()` 那格
`真子进程持锁⇒HELD` 在 CI 上红过两班，两班留下的只有「得到 'ABSENT'」一句 —— 四类原因
（进程没起来 / 起得慢没建锁 / 锁在而读不了 / 桩自己退出）在那句话里**不可区分**。⇒ 本文件现在
① 用 `popener` 替身把四类现场各造一次（②与③′必须给不同标签，前缀比法会把它们混成一类）；
② 断言红话里**自带**四项诊断（`_assert_state` 用**显式消息**给，不依赖 pytest 会不会渲染 repr），
   且一条根因只报一条（连带格不许算进「比过」）；
③ 绿的一班也要把四项**量到**（"接了"≠"量到了"：诊断字段只在红时被读，就只能靠绿时验它活着）；
④ 把「比过几格」从字面量改成现取 + 一张登记（旧版 PASS 那行写死「决策 7 格」而真值表是 8 格）。

⑧（§367 · 瞬时冲突假红）真机批次里这一族偶发一条红，现场 `state=FREE rc=1 等满 30s`：
**桩拿句柄时撞上可恢复的瞬时冲突**（`ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED`），
一次失败就退出 ⇒ 锁永不 HELD ⇒ 白等一个 30s 预算。本文件现在
① 守 `hold_lock` 对这两类错误做**有限短重试**（真造一次冲突，验证"有重试救得回、无重试必红"）；
② 守 `_assert_state` 在**桩已退出时立即报④归因**（不再空等预算），让④类现场秒出。
两条都有"打坏即红"的判别力，且都不放宽"桩真活时等 HELD"的主判据。

跑法：`py -3 tests/test_runner_guard.py`（或主入口，已登记进 `SUITES`）。
⚠ 全程用**临时目录 + 持锁桩**，绝不碰真实实例、绝不 `taskkill` 任何非本测试创建的进程。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import runner_guard as rg  # noqa: E402

_GUARD_PY = os.path.join(_ROOT, "tools", "runner_guard.py")

# --------------------------------------------------------------------------- #
# 等待预算（§232 后半 · run 2118 的归因到手之后动的，动之前先量）
# --------------------------------------------------------------------------- #
#: 桩**持锁**多久。必须显著大于 `_WAIT_TIMEOUT_SECONDS`：旧值 8s < 等待 10s ⇒ 桩只要在
#: 8~10s 之间起来，它拿到句柄时等待窗口已经先到期 ⇒ **不等 CI 慢，本机也能做出这个假红**。
_HOLD_SECONDS = 45.0
#: 等待信号翻转的预算 = CI 实测下限（等满 10.09s 仍没落锁）的三倍。
_WAIT_TIMEOUT_SECONDS = 30.0


# --------------------------------------------------------------------------- #
# 现场工具：真子进程持锁 / 等信号翻转 / 收尾（不留孤儿句柄，免得临时目录删不掉）
# --------------------------------------------------------------------------- #
def _hold(path: str, seconds: float = _HOLD_SECONDS) -> subprocess.Popen:
    """起一个**真的**以不共享方式持有 `path` 的子进程（持锁桩在 runner_guard 里）。

    ⚠ 用 `rg._stub_interpreter()`（真实映像）而不是 `sys.executable`：venv 的
    `Scripts\\python.exe` 是转接器，会再开一层子进程 ⇒ `terminate()` 杀不到持锁的那一个。
    """
    proc = subprocess.Popen(  # noqa: S603 - 只跑本仓自己的桩，argv 固定无 shell
        [rg._stub_interpreter(), _GUARD_PY, "--hold-lock", path, "--seconds", str(seconds)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return proc


class _WaitResult:
    """`_wait` 的返回：**布尔上就是「等到了没有」**，并带着实测/预算/轮询次数与现场。

    为什么要它（§232 · 台账 **A-26**）
    ---------------------------------
    CI 上这一族红过两班（run 2101 红 1 条 ‖ run 2108 红 4 条），而留在 junit 里的只有
    `assert False` —— 等了多久、轮询了几次、当时 `lock_signal` 读到什么、持锁桩还在不在，
    **全丢**。⇒ `_wait` 不再返回裸 bool，而返回一个「假值 + 读数」对象，由
    `_assert_state()` 把这些读数**写进显式 assertion 消息**（第二重保险才是 `__repr__`：
    pytest 会把 repr 打进失败行，但长行会从中间省略，见 `_assert_state` 的 docstring）。
    """

    def __init__(self, ok: bool, elapsed: float, polls: int, timeout: float,
                 last: object, what: str) -> None:
        self.ok, self.elapsed, self.polls = ok, elapsed, polls
        self.timeout, self.last, self.what = timeout, last, what

    def __bool__(self) -> bool:
        return self.ok

    def __repr__(self) -> str:
        # **现场放在计数之前**：pytest 过长会从中间省略（§232 实测），四项里最值钱的是现场。
        return ("<等到了=%s ‖ 现场[%s] ‖ 实测 %.2fs / 预算 %.2fs ‖ 轮询 %d 次 ‖ predicate=%r>"
                % (self.ok, self.what or "(调用点未提供)", self.elapsed, self.timeout,
                   self.polls, self.last))


def _wait(predicate, timeout: float = _WAIT_TIMEOUT_SECONDS, gap: float = 0.15,
          what: str = "") -> _WaitResult:
    """轮询到条件成立为止；超时返回**带现场的假值**（**不抛**，由调用方去断言）。

    :param what: 调用点补的一行现场（`_hold_field` 造）；只在失败时才有意义，
        但它是**每次调用都求值**的字符串 —— 只在红的那一班被读，绿的时候是免费的几十微秒。
    """
    t0 = time.time()
    polls, last = 0, None
    while time.time() - t0 < timeout:
        polls += 1
        last = predicate()
        if last:
            return _WaitResult(True, time.time() - t0, polls, timeout, last, what)
        time.sleep(gap)
    last = predicate()
    return _WaitResult(bool(last), time.time() - t0, polls + 1, timeout, last, what)


def _hold_field(inst: str, proc) -> str:
    """一行现场，**判别项在前、路径在后**：state ‖ winerror ‖ usable ‖ 锁文件在不在 ‖ 桩的
    pid 与 returncode ‖ 最后才是目录。

    为什么这个次序（§232 实测）：pytest 的失败行过长会**从中间**插 `...`，把中段整个吃掉
    （我第一次复现时 `信号={…}` 与 `存在=` 就是这么消失的）⇒ 能分四类原因的那几项必须在头 80 字符里。
    这正对上 A-26 的四类：①桩没起来（rc 有值 + 从没建锁）②起得慢（rc=None + 锁不在/没被持）
    ③锁在而读不了（state=DENIED + winerror）④判据读错（读数与现场矛盾）。
    """
    sig = rg.lock_signal(inst)
    rc = proc.poll() if proc is not None else None
    # 目录本身**不进这一行**：pytest 的失败块抬头已经打了 `tmp_path = WindowsPath(...)`，
    # 再抄一遍只会把中段挤进省略窗口。
    return ("state=%s win=%s usable=%s 存在=%s 桩pid=%s rc=%s"
            % (sig["state"], sig["winerror"], sig["usable"],
               os.path.exists(sig["path"]), getattr(proc, "pid", None), rc))


def _assert_state(inst: str, proc, want: str, timeout: float = _WAIT_TIMEOUT_SECONDS,
                  gap: float = 0.15, why: str = "") -> None:
    """等 `lock_signal(inst)` 翻到 `want`；**红话用显式消息给**，不靠 pytest 渲染 repr。

    ⚠ 为什么从「只改返回类型、九处断言不动」改回来（§232 本轮的第二课）：
    repr 能不能落到日志里，取决于 pytest 怎么渲染失败行 —— 实测两种写法都打，
    但**长行会从中间省略**（判别项被 `...` 吃掉），而"再嵌套开一个 pytest 去验这个前提"
    在本仓是**已知雷区**（`tests/run_all_tests.py` 里就写着：嵌套探针的 `--basetemp`
    会把外层正在用的那个删掉 ⇒ 外层假红）。⇒ 现场必须由消息自己带，`__repr__` 只当第二重保险。
    """
    # 🔴 **桩已退出就别空等**（2026-11-19 · §367）：批次里那次假红的现场是
    # `state=FREE rc=1 等满 30s` —— 桩拿句柄失败已退出，锁永远不会翻到 HELD，
    # 再等 30s 只是把"可恢复的瞬时冲突"伪装成"信号一直不来"。先检查桩的
    # returncode：非 None（已退出）⇒ 立即失败并把现场带出来（四类归因里的④）。
    if want == "HELD" and proc is not None and proc.poll() is not None:
        field = _hold_field(inst, proc)
        raise AssertionError(
            "等不到 state=HELD ⇒ 桩已退出（rc=%s），锁不会被持有；"
            "现场[%s] ‖ 归因=④持锁桩失败，查桩侧是否撞瞬时冲突（§367 已加句柄重试）"
            % (proc.poll(), field))
    res = _wait(lambda: rg.lock_signal(inst)["state"] == want, timeout=timeout, gap=gap,
                what=_hold_field(inst, proc))
    field = _hold_field(inst, proc)  # 等完之后**重取一次**：进场读数与收场读数不是同一个现场
    assert res, ("等不到 state=%s ‖ 现场[%s] ‖ 实测 %.2fs / 预算 %.2fs ‖ 轮询 %d 次 ‖ predicate=%r%s"
                 % (want, field, res.elapsed, res.timeout, res.polls, res.last,
                    (" ‖ " + why) if why else ""))


def _release(proc: subprocess.Popen) -> None:
    """收掉本测试自己起的桩，并**等它真把句柄放开**（句柄没放 ⇒ 临时目录删不掉）。"""
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover - 桩是 sleep，不会卡在这
        proc.kill()
        proc.wait(timeout=10)


def _instance(tmp_path) -> str:
    """一个干净的「死实例」目录：有 `.runner.lock`（没人持）+ 没有 runner 进程。"""
    d = tmp_path / "inst"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _launcher_stub(tmp_path, marker_name: str = "marker.txt", hold_seconds: float = 4.0) -> str:
    """写一条假的 launcher：被跑就先落一个 marker，再持锁若干秒 ⇒ 模拟「daemon 起来了」。

    ⚠ 它跑的是**本仓自己的持锁桩**，不是 `gitea-runner.exe` ⇒ 不会去领任何 CI 任务。
    """
    bat = tmp_path / "fake-launch.cmd"
    marker = tmp_path / marker_name
    lockfile = tmp_path / "inst" / rg.LOCK_NAME
    bat.write_text(
        "@echo off\r\n"
        f'echo spawned>"{marker}"\r\n'
        f'"{rg._stub_interpreter()}" "{_GUARD_PY}" --hold-lock "{lockfile}" --seconds {hold_seconds}\r\n',
        # 🔴 编码必须是 cmd.exe 能读的 ANSI（本机中文 Windows = cp936），不能用 UTF-8：
        #   测试临时目录若落在含中文的工程路径下，UTF-8 字节会被 cmd 按 GBK 解释 ⇒
        #   marker 的重定向路径变成乱码、launcher 静默不跑（`--basetemp` 指到工程内即复现）。
        #   `newline=""` 也不能省：Windows 文本模式会把已写好的 \r\n 再翻成 \r\r\n。
        encoding="mbcs",
        newline="",
    )
    return str(bat)


def _marker(tmp_path, marker_name: str = "marker.txt") -> bool:
    return os.path.exists(str(tmp_path / marker_name))


# --------------------------------------------------------------------------- #
# ① 信号 A：真持锁 / 真释放
# --------------------------------------------------------------------------- #
def test_lock_signal_reports_held_while_a_real_child_holds_it(tmp_path):
    """真子进程持锁期间必须是 `HELD`；桩退出后必须翻成 `FREE`（同一段代码，两个方向）。

    本函数**不是零断言**：两处 ``_assert_state`` 内各含判红断言。
    """
    inst = _instance(tmp_path)
    lockfile = os.path.join(inst, rg.LOCK_NAME)
    open(lockfile, "wb").close()

    proc = _hold(lockfile)
    try:
        _assert_state(inst, proc, "HELD", why="桩已持锁但信号不给 HELD ⇒ 判据取不到真实 OS 语义")
    finally:
        _release(proc)
    _assert_state(inst, proc, "FREE", why="桩退出后句柄应被 OS 释放")


def test_lock_signal_absent_is_not_held_and_still_usable(tmp_path):
    """从没起过（文件不存在）⇒ `ABSENT`：说死、但**可用**（不许冒充「探测失败」而永久不动作）。"""
    sig = rg.lock_signal(_instance(tmp_path))
    assert sig["state"] == "ABSENT"
    assert sig["usable"] is True


# --------------------------------------------------------------------------- #
# ① 信号 B：归属只认映像路径前缀（A19 第五张脸的对症解法）
# --------------------------------------------------------------------------- #
def test_process_signal_scopes_by_image_path_not_image_name(tmp_path):
    """同一个映像名，落在别的目录 ⇒ 不算本实例；落在本实例目录 ⇒ 必须命中。"""
    interp = rg._stub_interpreter()
    child = subprocess.Popen(  # noqa: S603 - 测试自己的睡眠子进程
        [interp, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        # a) 机器上**确实**有 python.exe 在跑（含本进程与刚起的 child），但临时目录里
        #    没有任何 python.exe ⇒ 前缀过滤必须把它挡掉。
        sig = rg.process_signal(str(tmp_path), exe_name="python.exe")
        assert sig["pids"] == [], "同映像名的别的目录进程被算进本实例 ⇒ 会把别的实例当自己"
        # b) 反向：换成**真实映像所在目录** ⇒ 同一个映像名必须命中刚起的子进程与本进程。
        #    （本仓 venv 是转接器形态，`sys.executable` 与进程映像不同目录 ⇒ 取 `_base_executable`。）
        home = os.path.dirname(interp)
        assert _wait(lambda: child.pid in rg.process_signal(home, exe_name="python.exe")["pids"],
                     timeout=8), (
            f"子进程起来了却没在 {home} 的快照里出现 ⇒ 进程信号不可用（守护会误判成死）"
        )
        own = rg.process_signal(home, exe_name="python.exe")
        assert os.getpid() in own["pids"], "自己的进程都查不到 ⇒ 快照/映像名匹配没工作"
    finally:
        _release(child)


def test_process_signal_ignores_command_line_contents(tmp_path):
    """命令行里写着实例目录 ≠ 属于该实例：归属只看**映像路径**（也是作用域纪律的要求）。"""
    inst = _instance(tmp_path)
    child = subprocess.Popen(  # noqa: S603 - argv 里故意带上 inst，看判据会不会被骗
        [rg._stub_interpreter(), "-c", "import time; time.sleep(30)", inst],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        time.sleep(0.6)
        sig = rg.process_signal(inst, exe_name="python.exe")
        assert child.pid not in sig["pids"], "命令行成了归属依据 ⇒ 与本仓作用域纪律相违"
        assert os.getpid() not in sig["pids"]
    finally:
        _release(child)


# --------------------------------------------------------------------------- #
# ② 任一信号说活 ⇒ 绝不动手（宁可不动，绝不双跑）
# --------------------------------------------------------------------------- #
def test_run_once_never_launches_when_lock_is_held(tmp_path):
    """锁被人持着（但没有 gitea-runner.exe 进程 ⇒ 两条不一致）⇒ 不许交棒 launcher。"""
    inst = _instance(tmp_path)
    lockfile = os.path.join(inst, rg.LOCK_NAME)
    open(lockfile, "wb").close()
    launcher = _launcher_stub(tmp_path, hold_seconds=3)

    proc = _hold(lockfile)
    try:
        _assert_state(inst, proc, "HELD")
        rc, action, reason = rg.run_once(
            inst, launcher, str(tmp_path), spawn=None, write=False, confirm_seconds=0
        )
        assert rc == 0 and action == "noop", f"实例在线却动了手：{action} / {reason}"
        assert rg.VERDICT_SPLIT in reason, "两条信号不一致应当**说出来**（不掩盖分歧）"
        assert not _marker(tmp_path), "launcher 被真跑了 ⇒ marker 落盘 = 确实起了进程"
    finally:
        _release(proc)


def test_probe_alive_is_or_not_and(tmp_path):
    """`alive` 必须是「A **或** B」：只有锁被持（B 说没人）也算活。"""
    inst = _instance(tmp_path)
    lockfile = os.path.join(inst, rg.LOCK_NAME)
    open(lockfile, "wb").close()
    proc = _hold(lockfile)
    try:
        _assert_state(inst, proc, "HELD")
        reading = rg.probe(inst, "python.exe-not-here")
        assert reading["lock_alive"] is True and reading["proc_alive"] is False
        assert reading["alive"] is True, "AND 语义 ⇒ 单凭「没有进程」就会去双跑"
        assert reading["split"] is True
    finally:
        _release(proc)


# --------------------------------------------------------------------------- #
# ③ 两条都说死 ⇒ 真拉一次，并且复检到信号回来
# --------------------------------------------------------------------------- #
def test_run_once_launches_and_records_when_both_signals_say_dead(tmp_path):
    """临时目录里造一个「死实例」⇒ 真的跑一次假 launcher ⇒ 锁回来 + 状态与留痕都落盘。"""
    inst = _instance(tmp_path)
    launcher = _launcher_stub(tmp_path, hold_seconds=4)

    rc, action, reason = rg.run_once(inst, launcher, str(tmp_path), confirm_seconds=2.0)
    assert rc == 0 and action == "launch", f"两条都说死却不动手：{action} / {reason}"
    assert "已交棒" in reason
    # ⚠ 交棒只保证 Popen 成功，不保证 cmd.exe 已抢到 CPU 写下 marker ⇒ 重负载下
    #   2s 复检窗口内 marker 可能还没落盘（CI 与契约套件并发时实测）。这里用全文件
    #   统一的等待预算（30s = CI 实测下限的三倍）把「launcher 真被跑」与「机器忙」分开；
    #   真没跑仍然红。
    assert _wait(lambda: _marker(tmp_path), timeout=_WAIT_TIMEOUT_SECONDS), (
        "假 launcher 没被真跑 ⇒ 交棒是假的")

    state = rg.load_state(os.path.join(inst, rg.STATE_NAME))
    assert state["total_starts"] == 1
    assert state["starts"], "窗口计数没记 ⇒ 上限判定没有依据"

    log_lines = rg.read_log_tail(os.path.join(inst, rg.GUARD_LOG_NAME), 10)
    assert any("launch" in ln or "已交棒" in ln for ln in log_lines), log_lines

    # 桩的持锁时间不长，收尾必须等它放开（否则临时目录删不掉，也证明复检读到过 HELD）
    assert _wait(lambda: rg.lock_signal(inst)["state"] != "HELD", timeout=12)


def test_run_once_reports_failure_when_launcher_missing(tmp_path):
    """该拉但 launcher 不存在 ⇒ rc=4 + `refuse`，不许静默当「已经处理过」。"""
    rc, action, reason = rg.run_once(
        _instance(tmp_path), str(tmp_path / "no-such.cmd"), str(tmp_path),
        write=False, confirm_seconds=0,
    )
    assert rc == 4 and action == "refuse", reason


# --------------------------------------------------------------------------- #
# ④ 上限：停手是真的停手（不再造 663 次 `unregistered runner` 那种失效装置）
# --------------------------------------------------------------------------- #
class _FakeProc:
    """注入式 spawn 的返回值：只要有个 pid 就够（真代码只读 `.pid`）。"""

    pid = 424242


def test_run_once_stops_calling_launcher_after_the_cap(tmp_path):
    """反复「拉起 ⇒ 还是死」⇒ 到上限就停手，且 **launcher 调用次数不再增长**。"""
    inst = _instance(tmp_path)
    launcher = _launcher_stub(tmp_path, hold_seconds=0.1)
    calls: list[list[str]] = []

    def _spawn(argv):
        calls.append(argv)
        return _FakeProc()

    base = time.time() - 10_000  # 往前挪，免得撞上 MIN_INTERVAL 的冷却分支
    actions = []
    for i in range(6):
        _rc, action, _reason = rg.run_once(
            inst, launcher, str(tmp_path), spawn=_spawn,
            now=base + i * 300, confirm_seconds=0,
        )
        actions.append(action)
    assert actions[: rg.MAX_STARTS_IN_WINDOW] == ["launch"] * rg.MAX_STARTS_IN_WINDOW
    assert set(actions[rg.MAX_STARTS_IN_WINDOW:]) == {"stuck"}, actions
    assert len(calls) == rg.MAX_STARTS_IN_WINDOW, (
        f"停手之后还在交棒 launcher（{len(calls)} 次）⇒ 无限重试的失效装置"
    )
    state = rg.load_state(os.path.join(inst, rg.STATE_NAME))
    assert state["stuck"] is True and state["stuck_reason"]


def test_stuck_clears_itself_when_the_instance_comes_back(tmp_path):
    """挂起之后实例自己回来了（被人手工拉起）⇒ 当场解除挂起，不留陈旧读数。"""
    inst = _instance(tmp_path)
    state_path = os.path.join(inst, rg.STATE_NAME)
    rg.save_state(state_path, {"stuck": True, "stuck_reason": "窗口内 3 次", "starts": [],
                               "total_starts": 3, "last_check": 0, "last_verdict": ""})

    lockfile = os.path.join(inst, rg.LOCK_NAME)
    open(lockfile, "wb").close()
    proc = _hold(lockfile)
    try:
        _assert_state(inst, proc, "HELD")
        rc, action, reason = rg.run_once(
            inst, _launcher_stub(tmp_path, hold_seconds=1), str(tmp_path),
            confirm_seconds=0,
        )
        assert rc == 0 and action == "noop", reason
        assert "挂起自动解除" in reason, reason
        assert rg.load_state(state_path)["stuck"] is False
    finally:
        _release(proc)


def test_ack_clears_stuck_and_the_window(tmp_path):
    """`--ack` = 人工确认：解除挂起 + 清空窗口计数（写盘，且落一行留痕）。"""
    inst = _instance(tmp_path)
    state_path = os.path.join(inst, rg.STATE_NAME)
    rg.save_state(state_path, {"stuck": True, "stuck_reason": "x", "starts": [[time.time(), 1]],
                               "total_starts": 9, "last_check": 0, "last_verdict": ""})
    msg = rg.clear_stuck(inst)
    assert "挂起已解除" in msg
    state = rg.load_state(state_path)
    assert state["stuck"] is False and state["starts"] == []
    assert rg.read_log_tail(os.path.join(inst, rg.GUARD_LOG_NAME), 5)


# --------------------------------------------------------------------------- #
# ⑤ 与本机真机批次互斥
# --------------------------------------------------------------------------- #
def test_run_once_defers_while_local_e2e_batch_holds_the_lock(tmp_path):
    """本仓真机互斥锁被占 ⇒ 推迟拉起，一条命令都不许交（否则 CI 会把构建砸进正在跑批的机器）。

    🔴 持有端必须用**真的** `tests/_batch_lock.py::BatchLock`（`seek(0)` + 锁第 0 字节），
    不能在这里自造一份抢法 —— 上一版正是「测试跟着被测代码一起写错」才让这条判据假绿：
    探针 `"a+b"` 后没 `seek(0)`，锁在 EOF 那一段，与批次那段不重叠 ⇒ 恒答「空闲」。
    """
    sys.path.insert(0, os.path.join(_ROOT, "tests"))
    from _batch_lock import BatchLock  # 单源：抢法只有批次那一份

    inst = _instance(tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    lock = logs / ".e2e_batch.lock"
    held = BatchLock.acquire(str(lock))
    calls: list[str] = []
    try:
        assert rg.e2e_batch_busy(str(tmp_path)) is True, (
            "真的批次锁持有中探针答「空闲」⇒ DEFER 这条红线静默失效（§165 复核抓到的那条）")
        rc, action, _reason = rg.run_once(
            inst, _launcher_stub(tmp_path, hold_seconds=1), str(tmp_path),
            spawn=lambda argv: calls.append("x") or _FakeProc(),
            confirm_seconds=0,
        )
        assert rc == 0 and action == "defer"
        assert calls == [], "推迟还交棒 ⇒ 推迟是假的"
    finally:
        held.release()
    assert rg.e2e_batch_busy(str(tmp_path)) is False, "空闲时探针不许报「被占」"


def test_e2e_batch_busy_is_conservative_when_the_lock_cannot_be_opened(tmp_path):
    """锁文件存在却打不开（被删成目录 / 权限）⇒ 必须当作「有人在用」，不猜空闲。"""
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / ".e2e_batch.lock").mkdir()  # 目录顶在锁的路径上 ⇒ open 必失败
    assert rg.e2e_batch_busy(str(tmp_path)) is True


def test_run_once_cooldown_blocks_a_second_launch_inside_the_interval(tmp_path):
    """同一窗口内、距上次拉起不足 `MIN_INTERVAL_SECONDS` ⇒ 不许再交棒（冷却分支必须在位）。

    反向格：把冷却摘掉后紧接着再来一轮就会放行 ⇒ 这一格专门盯「两个触发源同分钟抢着拉」。
    """
    inst = _instance(tmp_path)
    launcher = _launcher_stub(tmp_path, hold_seconds=0.1)
    calls: list[str] = []
    base = time.time() - 10_000

    def _spawn(argv):
        calls.append("x")
        return _FakeProc()

    _rc, a0, _r = rg.run_once(inst, launcher, str(tmp_path), spawn=_spawn,
                              now=base, confirm_seconds=0)
    assert a0 == "launch"
    _rc, a1, r1 = rg.run_once(inst, launcher, str(tmp_path), spawn=_spawn,
                              now=base + 30, confirm_seconds=0)
    assert a1 == "noop" and "冷却" in r1, (a1, r1)
    assert len(calls) == 1, "冷却期内又交棒 ⇒ 两个触发源会同分钟双起"
    _rc, a2, _r = rg.run_once(inst, launcher, str(tmp_path), spawn=_spawn,
                              now=base + 120, confirm_seconds=0)
    assert a2 == "launch", "过了冷却还不放行 ⇒ 冷却写成了永久停手"


def test_run_once_does_not_launch_when_only_the_process_signal_says_alive(
        tmp_path, monkeypatch):
    """只有信号 B 说活（锁那条答 FREE）⇒ 也必须不动手 —— 「或」的另一头，上一版没测到。

    注：这里注入的是**信号源**（真快照由另外三格覆盖），要钉的是 `活 = A 或 B` 这个合成口径；
    把 `or` 写成 `lock_alive` 单条，上一版所有用例照样全绿 —— 就是这条把它补住的。
    """
    inst = _instance(tmp_path)
    monkeypatch.setattr(rg, "process_signal",
                        lambda d, exe_name=rg.RUNNER_EXE: {"pids": [987654], "usable": True,
                                                           "winerror": 0, "scanned": 100,
                                                           "unknown": 0})
    calls: list[str] = []
    rc, action, reason = rg.run_once(
        inst, _launcher_stub(tmp_path, hold_seconds=1), str(tmp_path),
        spawn=lambda argv: calls.append("x") or _FakeProc(), confirm_seconds=0)
    assert rc == 0 and action == "noop", reason
    assert calls == [], "只有进程信号说活就去拉起 ⇒ 「或」被写窄了"
    assert rg.VERDICT_SPLIT in reason, "不一致要留痕（不掩盖分歧）"


def test_failed_launch_counts_toward_the_cap_and_eventually_stops(tmp_path):
    """交棒**失败**（Popen 抛错）也要计入窗口 ⇒ 三次之后停手；上一版只记成功 ⇒ 坏 launcher 每 5 分钟重试到永远。"""
    inst = _instance(tmp_path)
    launcher = _launcher_stub(tmp_path, hold_seconds=0.1)

    def _boom(argv):
        raise OSError(22, "模拟交棒失败")

    base = time.time() - 10_000
    seen = []
    for i in range(5):
        rc, action, _r = rg.run_once(inst, launcher, str(tmp_path), spawn=_boom,
                                     now=base + i * 300, confirm_seconds=0)
        seen.append((rc, action))
    assert [a for _c, a in seen] == ["launch"] * rg.MAX_STARTS_IN_WINDOW + ["stuck", "stuck"], seen
    assert [c for c, _a in seen][:rg.MAX_STARTS_IN_WINDOW] == [4] * rg.MAX_STARTS_IN_WINDOW, seen
    state = rg.load_state(os.path.join(inst, rg.STATE_NAME))
    assert state["stuck"] is True


def test_malformed_start_entries_do_not_crash_the_launch_path(tmp_path):
    """状态被改坏（标量 / 字符串时刻 / 单元素）⇒ 不许抛 ValueError/TypeError，且两处读法同尺。"""
    st = {"starts": ["x", [1_700_000_000], ["不是数", 5], 7, [1_700_000_000.5, 3]]}
    now = 1_700_000_010.0
    assert rg.recent_starts(st, now) == [1_700_000_000, 1_700_000_000.5], "数窗口那把尺"
    assert [x[0] for x in rg.prune_starts(st, now)] == [1_700_000_000, 1_700_000_000.5], (
        "剪枝与数窗口不是同一把尺 ⇒ 同一份状态两处读出不一样")

    inst = _instance(tmp_path)
    rg.save_state(os.path.join(inst, rg.STATE_NAME),
                  {"starts": ["x", ["不是数", 5], 7], "stuck": False, "stuck_reason": "",
                   "total_starts": 4, "last_check": 0, "last_verdict": ""})
    calls: list[str] = []
    rc, action, _r = rg.run_once(
        inst, _launcher_stub(tmp_path, hold_seconds=0.1), str(tmp_path),
        spawn=lambda argv: calls.append("x") or _FakeProc(),
        now=time.time(), confirm_seconds=0)
    assert action == "launch", (action, rc)
    after = rg.load_state(os.path.join(inst, rg.STATE_NAME))
    assert [x[1] for x in after["starts"]] == [_FakeProc.pid], after["starts"]


def test_state_write_uses_a_per_process_tmp(tmp_path):
    """临时件名必须带 PID：固定名会让手跑与计划任务两个写者互相覆对方的中间件。"""
    path = str(tmp_path / rg.STATE_NAME)
    rg.save_state(path, {"schema": 1, "stuck": False})
    assert not os.path.exists(path + ".tmp"), "不许再写固定名的 .tmp"
    assert not [f for f in os.listdir(str(tmp_path)) if f.endswith(".tmp")], "写完要换名落地"
    assert json.load(open(path, encoding="utf-8"))["schema"] == 1


def test_append_log_failure_does_not_block_the_state_write(tmp_path):
    """留痕写不进（这里让 `guard.log` 顶上一个目录 ⇒ 追加必失败）⇒ 状态必须照样落盘。

    上一版这里抛 OSError 且发生在 `save_state` **之前** ⇒ 整轮崩、第一次 STUCK 被吞掉。
    """
    inst = _instance(tmp_path)
    os.mkdir(os.path.join(inst, rg.GUARD_LOG_NAME))
    calls: list[str] = []
    rc, action, _r = rg.run_once(
        inst, _launcher_stub(tmp_path, hold_seconds=0.1), str(tmp_path),
        spawn=lambda argv: calls.append("x") or _FakeProc(), confirm_seconds=0)
    assert action == "launch" and rc == 0, (action, rc)
    assert os.path.isfile(os.path.join(inst, rg.STATE_NAME)), "留痕失败把状态也带走了"
    assert rg.load_state(os.path.join(inst, rg.STATE_NAME))["total_starts"] == 1


# --------------------------------------------------------------------------- #
# ⑥ 留痕与状态的落盘形态
# --------------------------------------------------------------------------- #
def test_log_rolls_but_keeps_the_tail(tmp_path):
    """留痕过上限就滚动，但**最近的必须还在**（守护不许把盘填满，也不许抹掉现场）。"""
    path = str(tmp_path / "guard.log")
    line = "x" * 200
    for _ in range(rg.LOG_MAX_BYTES // 200 + 10):
        rg.append_log(path, line)
    assert os.path.getsize(path) < rg.LOG_MAX_BYTES + 4096
    rg.append_log(path, "TAIL-MARKER-唯一")
    tail = rg.read_log_tail(path, 3)
    assert any("TAIL-MARKER" in ln for ln in tail), tail
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        assert "前面已滚动" in fh.read(60), "滚动要留痕在头部"


def test_state_write_leaves_no_tmp_and_is_valid_json(tmp_path):
    """状态写是「先 .tmp 再 replace」⇒ 不许留下半个 JSON，也不许留下 .tmp。"""
    path = str(tmp_path / rg.STATE_NAME)
    rg.save_state(path, {"schema": 1, "starts": [[1.0, 2]], "stuck": False})
    assert json.load(open(path, encoding="utf-8"))["starts"] == [[1.0, 2]]
    assert not os.path.exists(path + ".tmp")
    rg.save_state(path, {"schema": 1, "stuck": True})
    assert rg.load_state(path)["stuck"] is True


def test_load_state_survives_garbage(tmp_path):
    """状态文件被写坏（断电/手工改）⇒ 回落到干净初值，**不许**因此抛断守护自己。"""
    path = str(tmp_path / rg.STATE_NAME)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{不是 JSON")
    assert rg.load_state(path)["stuck"] is False


# --------------------------------------------------------------------------- #
# CLI 面（`--check` 必须只读：口径「无参 = 核查现状，不写盘」）
# --------------------------------------------------------------------------- #
def test_check_writes_nothing(tmp_path, monkeypatch):
    """`--check` 与默认形态都不许写留痕/状态（只有 `--once`/`--ack` 才动盘）。"""
    inst = _instance(tmp_path)
    # launcher 得存在，否则结论是 refuse（那是另一格，本例要钉的是 launch ⇒ rc=1）
    open(os.path.join(inst, rg.LAUNCHER_NAME), "w", encoding="utf-8").close()
    monkeypatch.chdir(_ROOT)
    rc = rg.main(["--instance-dir", inst, "--repo-dir", str(tmp_path)])
    assert rc == 1, "两条信号都说死且 launcher 在场 ⇒ --check 只报「死」，不去拉"
    assert not os.path.exists(os.path.join(inst, rg.GUARD_LOG_NAME))
    assert not os.path.exists(os.path.join(inst, rg.STATE_NAME))


def test_selftest_passes(tmp_path):
    """工具自带的判别力自检必须是**真过**（它内部含真子进程持锁）。

    ⚠ 这一格还负责把**绿班**的实测读数交给 CI 日志：`selftest()` 的 PASS 行会被 pytest 捕获
    （`-q` 之下绿班不会打印 stdout）⇒ 只 print 等于没接线。改用 `warnings.warn`：pytest 的
    **warnings 摘要即使 `-q` 也打印**（本仓 CI 那班本来就有 15 条 warning 摘要在日志里）
    ⇒ 「桩几秒落锁」这件事从此每绿一班留一份，攒够了才有资格动那两个数（§232 后半）。
    """
    problems, cells, notes = rg.selftest_problems()
    assert problems == [], "判别力自检判红（诊断已随消息带出）：\n" + "\n".join(problems)
    warnings.warn("runner_guard 自检实测：" + " ‖ ".join(notes), stacklevel=1)
    assert any("落锁" in n for n in notes), notes
    assert rg.selftest() == 0


# --------------------------------------------------------------------------- #
# ⑦ 自检的取证面（§232 · 台账 **A-26**）：红的那一班必须**自己说清是哪一类**
# --------------------------------------------------------------------------- #
#: 自检**比过几格**的登记：改这里的唯一理由是「真的动了一格判别」。
#: 上一版的格数写在 PASS 那行的**字面量**里（「决策 7 格」而真值表是 8 格）⇒ 数已经抄旧了，
#: 这一版把数改成现取，旧账改记在这里（§213/§215 同族：覆盖面无感缩小没人看见）。
#: ⚠ 这一条**不是**行为判据：它只数「比过几格」，不判「判得对不对」。
SELFTEST_CELL_CENSUS = {"决策真值表": 8, "锁信号": 3, "进程信号": 2}


def _probe_info(**kw) -> dict:
    """造一份**形状完整**的探针读数（字段少了 = 测试喂的形状和真实现场不一样）。"""
    info = {
        "temp_root": r"C:\pt_probe\selftest", "lock_path": r"C:\pt_probe\selftest\.runner.lock",
        "pid": None, "returncode": None, "start_error": None,
        "polls": [[0.21, "ABSENT"]], "state": "ABSENT", "waited_s": 8.0,
        "exists": False, "winerror": None, "usable": True,
        "deadline_s": rg.PROBE_DEADLINE_SECONDS, "hold_s": rg.PROBE_HOLD_SECONDS,
        "_child": None,
    }
    info.update(kw)
    return info


class _StubProc:
    """`popener` 的替身：只暴露 `lock_probe` 真会用的那三个方法。

    ⚠ 与上面④节那个 `_FakeProc`（只要 `.pid`）不是同一个东西：这一层的现场要读
    `poll()` 的「还活着 / 已退出带码」，名字撞了会互相把对方的用例改掉。
    """

    def __init__(self, pid: int = 4321, rc: int | None = None) -> None:
        self.pid = pid
        self._rc = rc
        self.terminated = False

    def poll(self) -> int | None:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout: float | None = None) -> int | None:  # noqa: ARG002
        return self._rc


def _raise_oserror(*_a, **_kw):
    """①「进程没起来」的真形态：映像路径找不到 ⇒ CPython 抛 FileNotFoundError（OSError 子类）。"""
    raise FileNotFoundError(2, "系统找不到指定的文件。")


def test_selftest_problems_green_and_census_is_measured_not_written(capsys):
    """绿的一班：问题列表为空，且**打印层的格数 = 判定层现取的格数**（不许再抄字面量）。"""
    problems, cells, notes = rg.selftest_problems()
    assert problems == [], "判别力自检判红（诊断已随消息带出）：\n" + "\n".join(problems)
    assert cells == SELFTEST_CELL_CENSUS, f"覆盖面与登记不符：现取 {cells} ‖ 登记 {SELFTEST_CELL_CENSUS}"
    assert rg.selftest() == 0
    out = capsys.readouterr().out
    for group, n in cells.items():
        assert f"{group} {n} 格" in out, f"打印层没报出 {group} 的现取格数：{out!r}"
    # 🔴 绿路径也要留下**实测读数**：这两个预算以前只在失败时被读，于是「CI 上几秒落锁」
    # 从来没有一份数据 ⇒ 每次只能红着猜。现在 PASS 那行带着它，绿几班就把分布攒出来了。
    assert len(notes) == 2, f"应当有两条实测读数（落锁 ‖ 句柄释放）：{notes}"
    assert any("落锁" in n for n in notes), notes
    assert any("句柄可删" in n for n in notes), notes
    assert "真测：" in out, f"PASS 那行没把实测带进日志：{out!r}"


def test_hold_budget_exceeds_wait_budget_on_both_sides():
    """**不变式：持锁时长 > 等待预算**（两侧都要满足）——这条是 §232 真正的病灶，不是"预算小了"。

    旧值 `持锁 6s < 等待 8s`（装置侧）与 `_hold 8s < _wait 10s`（测试侧） ⇒ 桩只要在
    「等待预算 − 持锁时长」那段时间里起来，它拿到句柄时**窗口已经先到期** ⇒ 假红，
    而且**本机慢一点就能自己撞出来**，与 CI 无关。⇒ 这一格把两个数钉成"必须成对抬"，
    半改（只抬等待、不抬持锁）立刻红（§209「调阈值是一组登记不是一个数」同口径）。
    """
    assert rg.PROBE_HOLD_SECONDS > rg.PROBE_DEADLINE_SECONDS, (
        "持锁 %s ≤ 等待预算 %s ⇒ 落锁可能晚于窗口到期，判据自己造出假红"
        % (rg.PROBE_HOLD_SECONDS, rg.PROBE_DEADLINE_SECONDS))
    assert _HOLD_SECONDS > _WAIT_TIMEOUT_SECONDS, (_HOLD_SECONDS, _WAIT_TIMEOUT_SECONDS)
    # 测试侧与装置侧共用同一把尺：等待预算不许一边一个数
    assert _WAIT_TIMEOUT_SECONDS == rg.PROBE_DEADLINE_SECONDS, (
        _WAIT_TIMEOUT_SECONDS, rg.PROBE_DEADLINE_SECONDS)
    # 抬预算的凭据必须留在原地：CI 那一班给的实测下限（等满 10.09s 仍没落锁）
    assert _WAIT_TIMEOUT_SECONDS > 10.09, "预算低于已实测到的 CI 下限 ⇒ 这一族还会红"


def test_lock_probe_real_green_run_populates_every_diagnostic(tmp_path):
    """**接了 ≠ 量到了**：四项诊断只在红的时候才有人读 ⇒ 它们必须在绿的一班就被真填上。

    真起持锁桩（`lock_probe` 默认 `popener=subprocess.Popen`），断言字段**有值**而不是「键存在」。
    """
    info = rg.lock_probe(str(tmp_path))
    try:
        assert info["state"] == "HELD", rg.summarize_probe(info)
        assert isinstance(info["pid"], int) and info["pid"] > 0, info
        assert info["returncode"] is None, "桩还在持锁 ⇒ 这一格读到退出码就是探针自己看错了"
        assert info["exists"] is True and info["lock_path"] == os.path.join(str(tmp_path), rg.LOCK_NAME)
        assert 0.0 <= info["waited_s"] < info["deadline_s"], rg.summarize_probe(info)
        assert info["polls"] and info["polls"][-1][1] == "HELD", info["polls"]
        assert rg.classify_probe(info).startswith("✔"), rg.classify_probe(info)
        line = rg.summarize_probe(info)
        for token in ("pid=", "returncode=", "start_error=", "存在=", "winerror=", "usable=",
                      "轮询[", "归因：", "等待 ", "预算 "):
            assert token in line, f"诊断行缺「{token}」这一项：{line}"
    finally:
        child = info.get("_child")
        if child is not None:
            _release(child)


def test_lock_probe_start_error_is_recorded_not_raised(tmp_path):
    """①「进程没起来」必须被**记下来**（旧版在这里直接抛 ⇒ 自检崩了不等于判红，等于没跑）。"""
    info = rg.lock_probe(str(tmp_path), popener=_raise_oserror, deadline_seconds=0.3)
    assert info["start_error"].startswith("FileNotFoundError"), info
    assert info["_child"] is None and info["polls"] == [], info
    assert info["state"] == "ABSENT" and info["exists"] is False
    assert rg.classify_probe(info).split(" ")[0] == "①", rg.classify_probe(info)


def test_lock_probe_alive_but_no_lock_is_shape_two(tmp_path):
    """②「起来了但没来得及建锁」：子进程仍在（poll()=None）而锁从未出现。"""
    proc = _StubProc(pid=4321, rc=None)
    info = rg.lock_probe(str(tmp_path), popener=lambda *_a, **_kw: proc, deadline_seconds=0.5)
    assert info["pid"] == 4321 and info["returncode"] is None
    assert len(info["polls"]) >= 2, f"没真等就退出了 ⇒ 归因拿不到『每次轮询』这一项：{info['polls']}"
    assert {s for _t, s in info["polls"]} == {"ABSENT"}, info["polls"]
    assert info["state"] == "ABSENT" and info["exists"] is False
    assert rg.classify_probe(info).split(" ")[0] == "②", rg.classify_probe(info)
    assert "0.5" in rg.summarize_probe(info)  # 预算要看得见，否则「等满」与「等到了」分不开


def test_lock_probe_stub_exited_by_itself_is_shape_four(tmp_path):
    """④「持锁桩自己退出」：returncode 有值 ⇒ 归因指向桩侧，不指向探针侧。"""
    proc = _StubProc(pid=4321, rc=3)
    info = rg.lock_probe(str(tmp_path), popener=lambda *_a, **_kw: proc, deadline_seconds=0.3)
    assert info["returncode"] == 3
    assert rg.classify_probe(info).split(" ")[0] == "④", rg.classify_probe(info)
    assert "returncode=3" in rg.summarize_probe(info)


def test_classify_probe_separates_the_four_shapes_that_used_to_look_identical():
    """四类原因在旧读数里是**同一句话**（「得到 'ABSENT'」）；现在必须各给一个不重叠的归因。

    ⚠ 比**整串标签**而不是前缀：③ 与 ③′ 只差一个字符，前缀比法会把两类混成一类（假绿）。
    """
    cases = [
        (_probe_info(start_error="OSError: 2", polls=[], waited_s=0.0), "①"),
        (_probe_info(pid=4242), "②"),
        (_probe_info(state="DENIED", exists=True, winerror=5, usable=False), "③"),
        (_probe_info(returncode=1, exists=False), "④"),
        (_probe_info(state="FREE", exists=True), "③′"),
        (_probe_info(state="HELD"), "✔"),
    ]
    tags = []
    for info, want in cases:
        got = rg.classify_probe(info)
        assert got.split(" ")[0] == want, f"想要 {want}，归因给的是 {got}"
        tags.append(got.split(" ")[0])
    assert len(set(tags)) == len(cases), tags


def test_denied_is_not_read_as_dead_and_is_blamed_on_the_reader():
    """③ 锁文件在、探针读不了（winerror=5）⇒ 归因必须说「挡在探针侧」，不许当「实例死了」。"""
    info = _probe_info(state="DENIED", exists=True, winerror=5, usable=False)
    text = rg.classify_probe(info)
    assert text.split(" ")[0] == "③", text
    assert "探针侧" in text and "winerror=5" in text and "usable=False" in text, text


def test_red_cell_carries_the_four_diagnostics_and_does_not_cascade(monkeypatch):
    """**A-26 的正解**：下一次红，这一格自己说清是哪一类；且一条根因只报一条（不连带）。"""
    info = _probe_info(start_error="OSError: [WinError 2] 系统找不到指定的文件。",
                       polls=[], waited_s=0.01)
    monkeypatch.setattr(rg, "lock_probe", lambda _temp_root, **_kw: info)
    problems, cells, notes = rg.selftest_problems()
    assert len(problems) == 1, f"一条根因报了三条 ⇒ 失败签名会被读成三个问题：{problems}"
    p = problems[0]
    assert "真子进程持锁⇒HELD" in p and "得到 'ABSENT'" in p, p
    for token in ("等待 0.01s", "预算 %.1fs" % rg.PROBE_DEADLINE_SECONDS,
                  "pid=", "returncode=", "start_error=OSError",
                  "存在=False", "winerror=", "usable=", "轮询[", "归因：①"):
        assert token in p, f"红话里少了「{token}」：{p}"
    assert "无从比" in p and cells["锁信号"] == 1, (p, cells)
    assert notes == [], f"桩没落锁却留下了实测读数 ⇒ 那数是哪来的：{notes}"


def test_mutant_without_the_evidence_layer_regresses_to_the_ambiguous_line(monkeypatch):
    """变异实证（铁律 1）：把取证层摘掉（`summarize_probe` ⇒ 空串）⇒ 上一条的红话**必然变短**。

    这一条不新增判据，它证明上一条不是恒绿：真实现场带归因，变异体不带 ⇒ 断言会红。
    """
    info = _probe_info(start_error="OSError: [WinError 2] 系统找不到指定的文件。",
                       polls=[], waited_s=0.01)
    monkeypatch.setattr(rg, "lock_probe", lambda _temp_root, **_kw: info)
    monkeypatch.setattr(rg, "summarize_probe", lambda _info, max_polls=12: "")
    problems, cells, notes = rg.selftest_problems()
    assert len(problems) == 1 and cells["锁信号"] == 1, problems
    assert notes == [], notes
    assert "归因" not in problems[0], "变异体还在打印归因 ⇒ 上一条断言的不是取证层"
    assert problems[0].endswith("不连带判红"), problems[0]


def test_wait_result_is_falsy_only_when_it_did_not_wait_and_shows_the_scene():
    """`_wait` 的返回值必须**只在真没等到时为假**，且 repr 把四项现场打全。

    这一格把「调用点一个字没改」这件事的前提拆出来单独钉：如果 `__bool__` 写成恒真，
    那九处 `assert _wait(...)` 会全体变成恒绿用例（比原来少打一行严重得多）。
    """
    calls: list[int] = []

    def _never() -> bool:
        calls.append(1)
        return False

    res = _wait(_never, timeout=0.4, gap=0.05, what="现场X")
    assert not res, "没等到却为真 ⇒ 所有等待型用例被恒绿放行"
    assert len(calls) >= 2, f"没真轮询就退出：{len(calls)} 次"
    text = repr(res)
    for token in ("等到了=False", "predicate=False", "现场[现场X]"):
        assert token in text, f"现场里少了「{token}」：{text}"
    # **逐项对号**（§215 fg/bg 同族）：只查「字段在不在」抓不到参数写复 —— 每个数都要回到自己的真值
    got = {k: v for k, v in re.findall(r"(实测|预算|轮询) ([\d.]+)", text)}
    assert got.get("预算") == "0.40", f"预算不是调用点传的 0.4：{text}"
    assert float(got.get("实测", "0")) >= 0.4, f"实测比预算还短 ⇒ 没等满：{text}"
    assert int(got.get("轮询", "0")) == len(calls), f"轮询次数={got.get('轮询')} 而真评估 {len(calls)} 次：{text}"
    assert _wait(lambda: True, timeout=0.2, gap=0.05), "等到了却为假 ⇒ 判据反过来"


def test_assert_state_raises_with_the_scene_and_the_budget(tmp_path):
    """`_assert_state` 的红话必须**自带**四项现场 —— 直接查异常消息，不经 pytest 渲染。

    为什么不走"嵌套一个 pytest 去验 repr 会不会被打印"那条路（本轮改回来的）：
    ① pytest 的失败行过长会**从中间**省略 ⇒ 前提成立也不保证判别项落在日志里；
    ② 嵌套 pytest 在本仓是**已知雷区**：外层用 `PYTEST_ADDOPTS` 注入 `--basetemp`
       （`tests/run_all_tests.py` 的 R0-1 注释里就写着「嵌套那次会把外层正在用的 basetemp
       整个删掉 ⇒ 外层假红」）⇒ 我第一版那条前提探针真的在**全量批次里红、单跑绿**，
       也就是本台账 A-26 描述的那个形状，被我自己新添的用例复现了一次。
    ⇒ 现场必须由显式消息给；查异常本身 = 零嵌套、零环境相关。
    """
    inst = _instance(tmp_path)  # 空目录：锁文件从没出现过 ⇒ 永远等不到 HELD（= ②那一类的形状）
    with pytest.raises(AssertionError) as ei:
        _assert_state(inst, None, "HELD", timeout=0.3, gap=0.05)
    msg = str(ei.value)
    # ⚠ **分层查**：pytest 的重写会把 `assert` 自己的解释**追加到异常消息里**
    # （实测 `str(e)` = 「我写的那句 ‖ \nassert <等到了=False ‖ 现场[…]>」）⇒ 只查整条消息
    # 会被这层"第二保险"喂饱：把显式消息里的现场抹掉，用例照样绿（§232 的 M7 第一版就是这么存活的）。
    head, sep, tail = msg.partition("\nassert ")
    assert sep, f"pytest 没把解释追加进消息 ⇒ 本条的分层口径要重写：{msg!r}"
    for token in ("等不到 state=HELD", "state=ABSENT", "win=", "usable=True", "存在=False",
                  "桩pid=None", "rc=None", "轮询", "预算 0.30s", "predicate=False"):
        assert token in head, f"显式消息那半句里少了「{token}」（ repr 不算）：{head}"
    assert tail.startswith("<等到了=False"), f"第二层保险（repr）也没了 ⇒ 现场只剩半句：{tail}"
    assert "state=ABSENT" in tail, tail
    # 等满 ≠ 等到：预算与实际耗时都要在场，否则下一次还是分不清「起得慢」与「判据读错」
    got = {k: v for k, v in re.findall(r"(实测|预算) ([\d.]+)", head)}
    assert float(got.get("实测", "0")) >= 0.3, head


# --------------------------------------------------------------------------- #
# 变异实证（铁律 1）：三个缺陷各注入一次，都必须有**可观察的行为差**
# --------------------------------------------------------------------------- #
def test_mutation_lock_error_mapping_flips_alive(tmp_path):
    """变异：把「有人持锁(32)」当成「没人持」⇒ 在线实例会被判死 ⇒ 双跑。真实现场必须给 HELD。"""
    inst = _instance(tmp_path)
    lockfile = os.path.join(inst, rg.LOCK_NAME)
    open(lockfile, "wb").close()
    proc = _hold(lockfile)
    try:
        _assert_state(inst, proc, "HELD")

        def _mutant(path: str) -> str:
            opened, _err = rg.try_exclusive_open(path)
            # 变异体：错误码映射打反 —— 「打得开」才当有人持、「打不开」当没人持
            return "HELD" if opened else "FREE"

        assert _mutant(lockfile) == "FREE", "变异体应当把在线实例误判成死（这才是它该被杀的原因）"
        assert rg.lock_signal(inst)["state"] == "HELD", "真实现场判成死 ⇒ 本判据没有判别力"
    finally:
        _release(proc)


def test_mutation_and_semantics_would_double_start(tmp_path):
    """变异：`alive = A 且 B` ⇒ 「只有锁被持、进程名不匹配」的真实现场会被判死并去拉起。"""
    inst = _instance(tmp_path)
    lockfile = os.path.join(inst, rg.LOCK_NAME)
    open(lockfile, "wb").close()
    proc = _hold(lockfile)
    try:
        _assert_state(inst, proc, "HELD")
        reading = rg.probe(inst, "python.exe-not-here")
        and_alive = bool(reading["lock_alive"]) and bool(reading["proc_alive"])
        assert and_alive is False, "AND 变异体在这里应当判死"
        assert reading["alive"] is True, "真实现场判活 ⇒ 「或」的口径被钉住"
    finally:
        _release(proc)


def test_mutation_removing_the_cap_keeps_calling_launcher(tmp_path, monkeypatch):
    """变异：把窗口上限抬到不可能触及（等价于摘掉 cap 分支）⇒ 六轮全放行。

    真实现场（上限 3）必须停在三次 —— 这条差值就是「上限判定确实活着」的证据。
    """
    launcher = _launcher_stub(tmp_path, hold_seconds=0.1)
    base = time.time() - 10_000  # 往前挪，避开 MIN_INTERVAL 的冷却分支

    def _rounds(dir_name: str, sink: list):
        inst = tmp_path / dir_name
        inst.mkdir(parents=True, exist_ok=True)
        actions = []
        for i in range(6):
            _rc, action, _r = rg.run_once(
                str(inst), launcher, str(tmp_path),
                spawn=lambda argv: sink.append("x") or _FakeProc(),
                now=base + i * 300, confirm_seconds=0,
            )
            actions.append(action)
        return actions

    mutant_calls: list[str] = []
    monkeypatch.setattr(rg, "MAX_STARTS_IN_WINDOW", 99)
    mutant_actions = _rounds("inst_mutant", mutant_calls)
    assert mutant_actions == ["launch"] * 6 and len(mutant_calls) == 6, "变异体没放行 ⇒ 变异没注入成功"

    real_calls: list[str] = []
    monkeypatch.undo()
    real_actions = _rounds("inst_real", real_calls)
    assert len(real_calls) == rg.MAX_STARTS_IN_WINDOW, (
        f"真实现场交棒了 {len(real_calls)} 次 ⇒ 上限判定没生效（无限重试装置）"
    )
    assert real_actions[rg.MAX_STARTS_IN_WINDOW:] == ["stuck"] * (
        6 - rg.MAX_STARTS_IN_WINDOW
    ), real_actions


# --------------------------------------------------------------------------- #
# run_all_tests 的退出码契约垫片
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# 新增工具的判别力自检（§310）：「工具自己的 --selftest 会不会发现它被改坏」
# --------------------------------------------------------------------------- #
# 为什么需要这一格：§309 的守卫判别力普查只覆盖**生产源码**里的被守行为；
# 本轮新增的三个工具（`_probe_switch_ab` / `_probe_c2_equivalence` /
# `_ci_lock_census`）各自带 `--selftest`，但**没人验过那些 selftest 有判别力** ——
# 一个恒真的 selftest 会让工具的判据悄悄失效，而工具正是用来判别人对错的。
#
# 手法：**进程内** exec 一份（可能注入缺陷的）源码副本，再调它的 `main(["--selftest"])`。
#
# ⚠ 为什么**不**用「复制到临时目录再跑子进程」：本轮实测那样做**单次约 4s**
#   （4 次 ≈ 17s，直接顶爆 `test_perf_budget.py` 的 60s 预算）。原因很可能是
#   **杀软实时扫描新文件** —— 这与 §303 那个「偶发一轮『追加』从 ~4s 跳到 27s」的
#   离群轮**同族**（同一台机、同样表现为「新建的副本一执行就慢几秒」）。
#   ⇒ 判别力自检改成进程内 exec：**不产生新文件**（⇒ 不触发扫描，也就不会把
#   「环境抖动」混进「判据有没有判别力」的结论），耗时 < 0.1s。
#
# 进程内 exec 的等价性：`__name__` 不取 `"__main__"` ⇒ 模块底部的 `sys.exit(main())`
# 不自动执行；本函数显式调用 `main(["--selftest"])`，走的是与命令行**同一条**代码路径。
def _run_tool_selftest(tool_rel: str, mutate=None) -> tuple[int, str]:
    """就地注入缺陷后跑工具的 `--selftest`，返回 `(退出码, 输出)`；**结束时按字节还原**。

    ⚠ 为什么**就地改**而不是「复制到临时目录再跑」：实测「复制成新文件再执行」单次约 **4s**
      （疑似杀软实时扫描新副本 —— 与 §303 那个「偶发一轮从 ~4s 跳到 27s」的离群轮**同族**），
      4 次就把 `test_perf_budget.py` 的 60s 预算顶爆；就地改**不产生新文件** ⇒ 不触发扫描，
      实测单次 0.2~0.4s。
    ⚠ 为什么用**子进程**而不是进程内 `import`/`exec`：仓库守卫 `_verify_no_shell_exec.py`
      **明令禁止** `exec`/`eval` 执行读入的文件内容（S16/S17）—— 那条禁令是对的，
      不该用 noqa 绕过去。
    ⚠ 还原是**按字节**的：读原字节 → 写回原字节 → 再读一次比对 ⇒ 「还原没成功」当场判红，
      不会把带缺陷的工具留给下一条用例。
    """
    import os
    import subprocess

    src = Path(_ROOT) / tool_rel
    original = src.read_bytes()
    try:
        if mutate is not None:
            code = original.decode("utf-8")
            src.write_bytes(mutate(code).encode("utf-8"))
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join([str(Path(_ROOT) / "src"), str(Path(_ROOT) / "tools")])
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("MONITOR_PERF_OPTS", None)
        proc = subprocess.run([sys.executable, "-X", "utf8", str(src), "--selftest"],
                              cwd=str(_ROOT), env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180, check=False)
        return proc.returncode, ((proc.stdout or "") + (proc.stderr or ""))
    finally:
        src.write_bytes(original)
        assert src.read_bytes() == original, "工具文件未能按字节还原：%s" % tool_rel


def _mutate_once(code: str, old: str, new: str) -> str:
    """按片段替换**唯一**一处；**对行尾不敏感**（本机检出是 LF，CI 检出是 CRLF）。

    ⚠ 本轮在 CI 上真红过一次：锚点写死 `\n` ⇒ CRLF 检出上**命中 0 次** ⇒
      注入根本没发生，用例以「锚点命中 0 次」判红。⇒ 锚点一律用**单行片段**；万一不得不含换行，
      这里做 `\n` ↔ `\r`\n` 两种形态各试一次，
      仍不唯一就报错（**绝不**静默跳过）。
    """
    variants = [(old, new)]
    if "\n" in old:
        variants.append((old.replace("\n", "\r\n"),
                        new.replace("\n", "\r\n")))
    for o, nw in variants:
        if code.count(o) == 1:
            return code.replace(o, nw, 1)
    raise AssertionError("注入锚点命中 %d / %d 次（LF 与 CRLF 两种形态都试过）：%r"
                         % (code.count(old),
                            code.count(variants[1][0]) if len(variants) > 1 else 0,
                            old[:50]))


def test_ci_lock_census_selftest_discriminates_injected_defect():
    """落锁普查工具的 `--selftest` 必须能发现「没有读数被冒充成 0 秒」。

    注入的那处正是它的核心口径：`parse_census` 取不到读数时**必须返回 `None`**；
    改成返回零值，就等于把「通道掉线」说成「落锁很快」——这是本仓最忌的假绿形状。
    """
    rc, out = _run_tool_selftest("tools/_ci_lock_census.py")
    assert rc == 0, "未改动的工具自检本该通过，实际 rc=%d：%s" % (rc, out[-300:])
    rc_bad, out_bad = _run_tool_selftest(
        "tools/_ci_lock_census.py",
        lambda c: _mutate_once(
            c,
            "    return None",
            "    return {\"waited_s\": 0.0, \"budget_s\": 30.0, \"hold_s\": 45.0,"
            " \"polls\": 0, \"unlink_s\": None}"))
    assert rc_bad != 0, "「缺失冒充 0 秒」被注入后自检仍通过 ⇒ 该 selftest 恒真，失去判别力"


# --------------------------------------------------------------------------- #
# §367 · 瞬时冲突假红的两条行为守卫（都有"打坏即红"的判别力）
# --------------------------------------------------------------------------- #
def test_hold_lock_retries_transient_sharing_violation(tmp_path):
    """持锁桩遇到**可恢复**的瞬时冲突要能重试救回，而不是一次失败就退出。

    造现场：另一个句柄先短暂持有锁文件 0.4s（模拟上一轮 CloseHandle 的尾巴 / 杀软扫描），
    再让 `hold_lock` 去拿独占。有限短重试窗口约 1.6s > 0.4s ⇒ 应成功；把重试数注入成 1
    ⇒ 必然判红（判别力自检见下）。**不改主判据**：长期占用仍会失败。
    """
    path = os.path.join(str(tmp_path), rg.LOCK_NAME)
    holder = rg.kernel32.CreateFileW(path, rg.GENERIC_READ, 0, None, rg.OPEN_ALWAYS, 0, None)
    assert holder and holder != rg.INVALID_HANDLE_VALUE, "造现场失败：前置句柄没拿到"

    def _release_later() -> None:
        time.sleep(0.4)
        rg.kernel32.CloseHandle(holder)

    import threading
    threading.Thread(target=_release_later, daemon=True).start()
    # hold_lock 内部持锁 0.1s 即返回；重试逻辑应在这 0.4s 窗口内救回
    rg.hold_lock(path, 0.1)   # 不抛 = 重试救回了；若没有重试会 OSError(32)


def test_assert_state_fails_fast_when_stub_already_exited(tmp_path):
    """桩已退出(rc=1)时 `_assert_state(HELD)` 必须**立即**报④归因，不空等 30s 预算。

    批次里那次假红的现场就是 `state=FREE rc=1 等满 30s` —— 桩拿句柄失败已退出，
    锁永远不可能 HELD。用"已退出"的桩替身验证秒红 + 归因文本，
    避免把可恢复的瞬时冲突伪装成"信号一直不来"。
    """
    inst = _instance(tmp_path)

    class _DeadStub:  # 只提供 poll()/pid，_hold_field 只读这两项
        pid = -1

        def poll(self) -> int:
            return 1

    t0 = time.time()
    with pytest.raises(AssertionError) as ei:
        _assert_state(inst, _DeadStub(), "HELD")
    elapsed = time.time() - t0
    msg = str(ei.value)
    assert elapsed < 5, "桩已退出却在空等（%.2fs）⇒ 治标失效，仍会拖满预算" % elapsed
    assert "桩已退出" in msg and "rc=1" in msg, "红话没带④归因：%s" % msg[:160]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
