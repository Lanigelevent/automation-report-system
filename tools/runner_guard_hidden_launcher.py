#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""计划任务 ``GiteaRunnerGuard`` 的**无控制台启动器**（2026-11-18）。

解决什么
--------
该计划任务原先直接跑 ``python.exe … runner_guard.py --once``。``python.exe`` 是
**控制台子系统**程序，任务每 5 分钟触发一次，任务计划程序就给它分配一个
**可见的黑色控制台窗口** —— 用户桌面每 5 分钟闪一次（2026-11-18 用户报告）。
任务计划程序自己的 ``Hidden`` 设置只隐藏**任务项**，藏不住进程的控制台。

``pythonw.exe`` 是 GUI 子系统，本身不分配控制台；由它启动本启动器，再由本启动器
以 ``CREATE_NO_WINDOW`` 调真守护，即可彻底消除黑窗。**守护的语义逐字不变**：
同一个解释器、同一条 argv、同一个退出码；本启动器只做两件附加事 ——
带 ``CREATE_NO_WINDOW`` 启动、把 stdout/stderr 并进日志文件（``pythonw`` 下
``sys.stdout`` 为 ``None``，不重定向会让守护的 ``print()`` 直接抛错）。

为什么不用 VBS 方案
-------------------
同批曾试过 ``runner_guard_hidden.vbs``（``WScript.Shell.Run(cmd, 0, False)``），
但 WSH 按 ANSI/GBK 读脚本，含中文的仓库路径在文件里变成乱码 ⇒ 路径失效；
且它多绕一层 ``cmd /c`` 与编码转换，判别更难。已弃用并删除。
本方案全程 UTF-8 + 绝对路径 argv，无编码面。

登记与判据
----------
本文件**不进门禁、不进 ``_TOOLS_DECLARED``**：``run_all_tests.py`` 的
``_TOOLS_SCAN_PREFIXES`` 只扫 ``_uat_`` / ``_smoke_`` / ``_verify_`` / ``_golden_``，
本文件名不在其内（与 ``runner_guard.py`` 一致）。它由计划任务每 5 分钟触发，
判据在自身的 ``--selftest`` 里，按需手跑。

用法：:

    py -3 tools/runner_guard_hidden_launcher.py             # 真跑一轮（计划任务走这条）
    py -3 tools/runner_guard_hidden_launcher.py --selftest  # 判别力自检（不碰真守护）

``--selftest`` 八格判据 + 四组变异对照：argv 逐字不变 / ``CREATE_NO_WINDOW``
在位 / stdout 进日志 / stderr 并入同一句柄 / 退出码透传 / 缺文件 fail-closed /
异常写进日志 / ``--instance-dir`` 透传；三个语义常量与 main 透传各被打坏一次，
对应判据必须判红，再按原值还原复绿。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PY = r"C:\Users\ZCX\AppData\Local\Python\pythoncore-3.14-64\python.exe"
SCRIPT = os.path.join(BASE, "runner_guard.py")
LOG = os.path.join(BASE, "runner_guard_task.log")
# 默认实例目录：无参调用（现行计划任务）走这个值。
# 安装器 -InstanceDir 可显式覆盖 —— 这样 $InstanceDir 参数语义完整，不会与 launcher 硬编码漂移。
INSTANCE_DIR = r"C:\Users\ZCX\toolchain\act_runner_global"

# 三个语义常量单源在此；--selftest 对它们做「改坏⇒判红⇒按原值还原」的判别力实证。
GUARD_MODE = "--once"
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STDERR_TARGET = subprocess.STDOUT

EXIT_MISSING_FILE = 3
EXIT_LAUNCH_ERROR = 1


def build_argv(py: str, script: str, instance_dir: str) -> list[str]:
    """构造交给真守护的 argv：语义与手工命令逐字一致，不新增/不删参数。"""
    return [py, script, GUARD_MODE, "--instance-dir", instance_dir]


def invoke(
    argv: list[str],
    log_path: str,
    *,
    runner=subprocess.run,
    stamp: str | None = None,
) -> int:
    """跑一轮守护并把它的 stdout/stderr 并进 ``log_path``，返回它的退出码。

    ``runner`` 仅为自检留的注入口（默认 = 真 ``subprocess.run``）；``stamp``
    同理（默认 = 当前时刻）。日志句柄由本函数持有，守护的每次 ``print()`` 都留痕。
    """
    with open(log_path, "a", encoding="utf-8", errors="replace") as fh:
        fh.write("\n=== %s ===\n" % (stamp or time.strftime("%Y-%m-%d %H:%M:%S")))
        fh.flush()
        proc = runner(
            argv,
            cwd=BASE,
            stdout=fh,
            stderr=STDERR_TARGET,
            creationflags=NO_WINDOW_FLAGS,
            check=False,
        )
    return int(proc.returncode)


def launch_once(
    *,
    py: str = PY,
    script: str = SCRIPT,
    log: str = LOG,
    instance_dir: str = INSTANCE_DIR,
    runner=subprocess.run,
) -> int:
    """真跑一轮：缺文件 fail-closed（3）；异常写进日志再返回 1，不静默吞。

    参数只为自检留注入口，缺省值即生产路径（计划任务无参调用走这条路）。
    """
    if not (os.path.isfile(py) and os.path.isfile(script)):
        return EXIT_MISSING_FILE
    try:
        return invoke(build_argv(py, script, instance_dir), log, runner=runner)
    except Exception as exc:  # noqa: BLE001 - pythonw 下 stdout 为 None，错误只能进日志
        try:
            with open(log, "a", encoding="utf-8", errors="replace") as fh:
                fh.write("\n[启动器异常] %s: %s\n" % (type(exc).__name__, exc))
        except OSError:
            pass
        return EXIT_LAUNCH_ERROR


class _SpyProc:
    """自检替身：只提供 ``returncode``，不启动任何进程。"""

    def __init__(self, rc: int) -> None:
        self.returncode = rc


class _SpyRunner:
    """自检替身：记录 argv/kwargs，可选写输出、返回码或抛异常。"""

    def __init__(
        self,
        rc: int = 0,
        *,
        write_output: bool = True,
        raise_exc: Exception | None = None,
    ) -> None:
        self.rc = rc
        self.write_output = write_output
        self.raise_exc = raise_exc
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv: list[str], **kwargs) -> _SpyProc:
        self.calls.append((list(argv), kwargs))
        if self.raise_exc is not None:
            raise self.raise_exc
        if self.write_output:
            kwargs["stdout"].write("SELFTEST-OUT\n")
            kwargs["stdout"].flush()
        return _SpyProc(self.rc)


def _selftest_cells() -> tuple[list[str], int]:
    """跑七格判据 + 三组变异对照，返回 ``(问题列表, 比过的格数)``。"""
    import tempfile

    problems: list[str] = []
    cells = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal cells
        cells += 1
        if not ok:
            problems.append(f"{name}：{detail or '判据未满足'}")

    want_argv = [PY, SCRIPT, "--once", "--instance-dir", INSTANCE_DIR]
    real_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    launch_real = launch_once  # 捕获真实现，供 monkeypatch 后按原值还原

    with tempfile.TemporaryDirectory() as td:
        log = os.path.join(td, "guard_task.log")

        # —— 正常路径：七格判据 ——
        got_argv = build_argv(PY, SCRIPT, INSTANCE_DIR)
        check("argv 逐字不变", got_argv == want_argv, f"得到 {got_argv}")

        spy = _SpyRunner(rc=7)
        rc = invoke(got_argv, log, runner=spy, stamp="SELFTEST")
        _, kw = spy.calls[0]
        check("CREATE_NO_WINDOW 在位",
              bool(kw["creationflags"] & real_no_window),
              f"flags={kw['creationflags']:#x} 期望含 {real_no_window:#x}")
        with open(log, encoding="utf-8") as fh:
            logged = fh.read()
        check("stdout 进日志", "SELFTEST-OUT" in logged, f"日志={logged!r}")
        check("stderr 并入同一句柄", kw["stderr"] is subprocess.STDOUT,
              f"stderr={kw['stderr']!r}")
        check("退出码透传", rc == 7, f"得到 {rc}")

        spy_missing = _SpyRunner()
        rc_missing = launch_once(py="no-such-py.exe", script="no-such.py",
                                 log=log, runner=spy_missing)
        check("缺文件 fail-closed", rc_missing == EXIT_MISSING_FILE and not spy_missing.calls,
              f"rc={rc_missing} 调用数={len(spy_missing.calls)}")

        spy_boom = _SpyRunner(raise_exc=RuntimeError("SELFTEST-BOOM"))
        log_boom = os.path.join(td, "guard_boom.log")
        rc_boom = launch_once(log=log_boom, runner=spy_boom)
        with open(log_boom, encoding="utf-8") as fh:
            boom_text = fh.read()
        check("异常写进日志", rc_boom == EXIT_LAUNCH_ERROR and "SELFTEST-BOOM" in boom_text,
              f"rc={rc_boom} 日志={boom_text!r}")

        # 透传探针：临时把 launch_once 换成只记录 instance_dir 的替身，返回 (rc, 捕获值)。
        # 正常态与变异态共用同一探针，才能证明"打坏透传⇒判据判红"。
        alt_dir = os.path.join(td, "alt_instance")

        def probe_passthrough() -> tuple[int, list[str]]:
            captured: list[str] = []

            def _spy_launch(*, instance_dir: str = INSTANCE_DIR, **_kw) -> int:
                captured.append(instance_dir)
                return 0

            globals()["launch_once"] = _spy_launch
            try:
                rc = main(["--instance-dir", alt_dir])
            finally:
                globals()["launch_once"] = launch_real
            return rc, captured

        rc_pass, got_pass = probe_passthrough()
        check("--instance-dir 透传", rc_pass == 0 and got_pass == [alt_dir],
              f"rc={rc_pass} 透传值={got_pass!r} 期望={alt_dir!r}")

        # —— 变异对照：语义常量 + main 透传各打坏一次，对应判据必须判红，再按原值还原 ——
        main_real = main
        saved = {
            "GUARD_MODE": GUARD_MODE,
            "NO_WINDOW_FLAGS": NO_WINDOW_FLAGS,
            "STDERR_TARGET": STDERR_TARGET,
        }
        try:
            globals()["GUARD_MODE"] = "--check"
            check("变异 M1 argv 必红", build_argv(PY, SCRIPT, INSTANCE_DIR) != want_argv,
                  "把 --once 改成 --check 后 argv 竟未变")
            globals()["GUARD_MODE"] = saved["GUARD_MODE"]

            globals()["NO_WINDOW_FLAGS"] = 0
            spy_m2 = _SpyRunner()
            invoke(want_argv, log, runner=spy_m2, stamp="M2")
            check("变异 M2 无窗口标志必红",
                  not (spy_m2.calls[0][1]["creationflags"] & real_no_window),
                  "flags 清零后判据竟仍说在位")
            globals()["NO_WINDOW_FLAGS"] = saved["NO_WINDOW_FLAGS"]

            globals()["STDERR_TARGET"] = subprocess.PIPE
            spy_m3 = _SpyRunner()
            invoke(want_argv, log, runner=spy_m3, stamp="M3")
            check("变异 M3 stderr 合并必红",
                  spy_m3.calls[0][1]["stderr"] is not subprocess.STDOUT,
                  "stderr 改成 PIPE 后判据竟仍说已合并")
            globals()["STDERR_TARGET"] = saved["STDERR_TARGET"]

            # M4：令 main 忽略 --instance-dir（恒传默认目录）——透传探针必须判红。
            def _main_no_passthrough(argv=None):
                return launch_real(instance_dir=INSTANCE_DIR)

            globals()["main"] = _main_no_passthrough
            rc_m4, got_m4 = probe_passthrough()
            check("变异 M4 透传必红", not (rc_m4 == 0 and got_m4 == [alt_dir]),
                  f"打坏透传后探针竟仍通过：rc={rc_m4} 值={got_m4!r}")
        finally:
            globals().update(saved)
            globals()["main"] = main_real

        for key, value in saved.items():
            check(f"还原 {key}", globals()[key] == value, f"得到 {globals()[key]!r}")
        check("还原 main", globals()["main"] is main_real, "main 未还原")

    return problems, cells


def selftest() -> int:
    """打印层：把 ``_selftest_cells()`` 的问题转成退出码。"""
    problems, cells = _selftest_cells()
    for p in problems:
        print(f"  ✗ {p}")
    if problems:
        print(f"SELFTEST FAIL（{len(problems)} 条 ‖ 本次比过 {cells} 格）")
        return 1
    print(f"SELFTEST PASS（{cells} 格：8 判据 + 4 变异 + 4 还原）")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """命令行：无参 = 真跑一轮（生产路径）；``--selftest`` = 自检。

    ``--instance-dir`` 由安装器显式传入覆盖默认目录；缺省值即现行计划任务的硬编码值，
    故无参调用的 argv 与行为与 §348 逐字一致。
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--selftest", action="store_true", help="判别力自检，不碰真守护")
    parser.add_argument("--instance-dir", default=INSTANCE_DIR,
                        help="runner 实例目录（安装器传入；缺省 = 内置默认值）")
    return parser


def main(argv: list[str] | None = None) -> int:
    """入口：见模块 docstring 的判据说明。"""
    args = build_parser().parse_args(argv)
    if args.selftest:
        return selftest()
    return launch_once(instance_dir=args.instance_dir)


if __name__ == "__main__":
    raise SystemExit(main())
