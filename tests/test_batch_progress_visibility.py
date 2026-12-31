# -*- coding: utf-8 -*-
"""编排器的**进度可见性**守卫（A-18 的根因修法 · 2026-11-05 §219）。

守什么
------
`tests/run_all_tests.py` 在**管道**上必须**逐行**把进度吐出去 ⇒ 让"批次跑到一半被砍"
这件事在日志里**留得下证据**。

为什么需要（不是推测，是量出来的）
--------------------------------
CI 的「发版门禁」那一步把编排器的 stdout 接进管道（runner 不是 TTY）。Python 的文本
stdout 在管道上是**块缓冲**（约 8KB）⇒ 真机批次被 45 分钟预算砍掉时（run 2011），
缓冲区里那几十条 `[OK] 套件名 …` 一个字都没落进日志 ⇒ **整批红却无从定性**（台账 **A-18**）。

§219 本机 A/B（同一条命令、同一个 59s 的套件）：

  · 改之前：`run_all_tests.py --only-scripts=test_run_core_fake.py > 文件`
    ⇒ 第 14/21/28 秒文件都是 **0 字节**，进程一退出跳到 35771 字节；
  · 改之后（`_enable_line_buffered_stdout()`）：第 14 秒已经是 **35265 字节**
    而进程还要跑到第 35 秒才退出 ⇒ 进度当场可见。

判别力（三格，全部走一次真实子进程）
------------------------------------
  ① **首条逐套件进度行严格早于子进程退出**（块缓冲时全部输出只能在退出之后读到 ⇒ 必红）；
     把 `main()` 里那句 `_enable_line_buffered_stdout()` 摘掉，这一格当场失败（§219 验过）。
     附带一条"窗口至少领先 0.5s"的**防漂安全带**——它不是判据目标（把 11s 的尾巴套件拿掉
     时它仍过：1.8s 的批次也能挤出 ~0.7s），只保证机器负载高时这条不会漂成假红；
  ② 编排器**自己的判定行**（`SCOPED PASS` / `总判定`）在流里 ⇒ 证明读的是真跑完的批次；
  ③ 流里**没有** `REFUSE` / `[FATAL]` ⇒ 防"注册被改坏 ⇒ 子进程秒退 ⇒ 恰好读到一行就判绿"
     （§219 第二头变异：把选跑清单换成一个不存在的套件名 ⇒ 编排器 `[FATAL]` + rc=2
      ⇒ ①③ 两格同时红）。

⚠ 两个坑（都是本轮自己踩到的）：
  · 第一版把"读到任何编排器行"当通过 ⇒ 新套件**没登记进 SUITES** 时子进程秒 REFUSE，
    头几行照样"在存活期间读到" ⇒ 恒真假绿。孤儿闸门替我抓了这一次，判据随之收紧成
    必须命中 `[OK]/[FAIL]` 那种逐套件进度行（REFUSE 路径里没有它），并加了第 ③ 格。
  · 选跑清单刻意排在本套件**之前**跑完一个轻套件、再挂一个 11s 的尾巴套件 ⇒ ① 的时间余量
    是十秒级而不是零点几秒，机器负载高时也不会漂成假红。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _ROOT / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

RUN_ALL = str(_HERE / "run_all_tests.py")
#: 轻套件先跑（首条进度行 ~1.5s 就出现）‖ 尾巴套件 11s ⇒ 存活窗口是十秒级。
ONLY_SCRIPTS = "test_pdf_target_guard.py,test_run_core_pdf_name.py,test_gui_logic.py"
#: 编排器的逐套件进度行（`run_one` 里那句 `print("  [%s] %-16s %s")`）。
PROGRESS_RE = re.compile(r"^\s{2}\[(OK |FAIL|SKIP)\b")
#: 只有编排器自己会打的判定行。
VERDICT_RE = re.compile(r"(SCOPED PASS|总判定|==== 判定)")
BAD_RE = re.compile(r"REFUSE|\[FATAL\]")
# 【A-37 · WP-11（2026-12-28）】CI 多 job 并发时子进程（三套件）实测可 >180s
# （round3 026 超时导致 gate-test 收集错误 3 条）；上限是防挂死护栏、不是通过阈值，
# 放宽到 360s；断言仍是「首条进度早于退出」本身。
_TIMEOUT = 360.0


@pytest.fixture(scope="module")
def streamed() -> dict:
    """跑一次真实编排器（stdout 走**管道**），记录「每行到达时刻」与「退出时刻」。

    ⚠ 刻意**不设** `PYTHONUNBUFFERED`：设了就等于把判据变成"环境变量兜住"，而 A-18 的
      修法要落在**编排器自己**身上（任何调用方都不该再操心这件事）。
    """
    env = dict(os.environ)
    env.pop("PYTHONUNBUFFERED", None)
    env["PYTHONPATH"] = ""
    proc = subprocess.Popen(
        [sys.executable, RUN_ALL, "--only-scripts=" + ONLY_SCRIPTS],
        cwd=str(_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env, bufsize=1)
    t0 = time.time()
    rows: list[tuple[float, str]] = []
    first_progress: float | None = None
    deadline = t0 + _TIMEOUT
    assert proc.stdout is not None
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        now = time.time() - t0
        rows.append((now, line))
        if first_progress is None and PROGRESS_RE.match(line):
            first_progress = now
    rc = proc.wait(timeout=max(1.0, deadline - time.time()))
    exit_at = time.time() - t0
    proc.stdout.close()
    return {"rows": rows, "rc": rc, "exit_at": exit_at,
            "first_progress": first_progress,
            "blob": "".join(l for _t, l in rows)}


def test_首条进度行必须早于子进程退出(streamed: dict) -> None:
    """A-18 的本体：进度**在存活期间**就可读（块缓冲时这一条必红）。"""
    first = streamed["first_progress"]
    assert first is not None, "整段输出里没有逐套件进度行 ⇒ 读到的不是真批次：%s" % \
        streamed["blob"][:400]
    assert first < streamed["exit_at"], (
        "首条进度行到达于 %.2fs，而子进程 %.2fs 就退出了 ⇒ 输出是**退出后一次性倒出来**的"
        "（块缓冲）⇒ 被砍的真机批次日志里不会有进度（run 2011 的形状，台账 A-18）。"
        "修法在 `run_all_tests._enable_line_buffered_stdout()`"
        % (first, streamed["exit_at"]))
    # 余量本身也要看得见：真缓冲时差值是负的，行缓冲时应至少领先 0.5s
    assert streamed["exit_at"] - first >= 0.5, (
        "首条进度行只比退出早 %.2fs ⇒ 窗口太窄，判据会随机器负载漂成假红"
        % (streamed["exit_at"] - first))


def test_编排器自己的判定行在流里(streamed: dict) -> None:
    """第 ② 格：批次**真跑完**了（不是被砍、不是提前退出）。"""
    assert VERDICT_RE.search(streamed["blob"]), (
        "没读到编排器自己的判定行 ⇒ 这一跑不算数：%s" % streamed["blob"][-400:])
    assert streamed["rc"] == 0, "选跑批次退出码 %d（非 0）⇒ 前置不成立" % streamed["rc"]


def test_流里不许出现REFUSE或FATAL(streamed: dict) -> None:
    """第 ③ 格：秒退路径（孤儿闸门 / 互斥锁）不能伪装成"进度可见"。"""
    bad = [l.strip() for _t, l in streamed["rows"] if BAD_RE.search(l)]
    assert not bad, "编排器走了拒绝路径 ⇒ 本套件的读数是 REFUSE 的输出，不是进度：%s" % bad[:3]


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
