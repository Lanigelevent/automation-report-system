#!/usr/bin/env python
"""把 CI 绿班里 `runner_guard` 的**落锁实测**攒成分布（§304 · 台账 **A-26** 剩余半边）。

为什么需要它
------------
A-26 的原始现象是：CI 单进程段里 `tests/test_runner_guard.py` 同族四条红，红因统一是
「真子进程持锁探针在窗口里读到 `ABSENT`」，而本机四种形状（单跑 / 配对 / CI 同形全量 /
加载对照）全部复现不出来。§232 把取证四项装进 `lock_probe` / `classify_probe` /
`summarize_probe`，并把**绿路径的实测读数**用 `warnings.warn` 交给 pytest 的
warnings 摘要（`-q` 下绿班不打印 stdout，只有 warnings 摘要会进日志）。

于是「CI 上到底几秒落锁」这件从来没数据的事，**每绿一班就自动留一份**。缺的只是
把那些散在若干班日志里的读数收拢成一张表 —— 本工具就是那把尺子：

* 逐班取 `gate-test` 的 job 日志；
* 从 warnings 摘要里解析 `持锁桩 X.XXs 落锁（预算 Ys ‖ 持锁 Zs ‖ 轮询 N 次）`；
* 打印分布（n / min / 中位 / max / 占预算比）与**没有读数**的班数。

⚠ 三条口径（本仓最容易被读错的地方）
------------------------------------
1. **「没有读数」≠「读到 0 秒」**：通道掉线（warning 被摘掉 / 日志被截断）与「落锁很快」
   在屏幕上必须分得开 —— 解析失败一律记 `None`，单独计数，不参与统计。
2. **本工具不判定「是否该调预算」**：它只给分布。改预算照 §211 口径「先量实测再动数」。
3. **红班照收，但行内标 `conclusion`**：读数只出自「跑过并发出读数」的那一班 ——
   红班若也发了读数，说明红的是**别的格**，这类样本反而有用（同一台机、同一班负载下的落锁值）；
   真正不能混的是「等满还没落锁」的红形态，那种行没有 `落锁 X.XXs` ⇒ 解析为 `None`，单独计数。

用法
----
::

    py -3 tools/_ci_lock_census.py                  # 最近 8 班的 gate-test
    py -3 tools/_ci_lock_census.py --runs 20        # 多取几班
    py -3 tools/_ci_lock_census.py --selftest       # 判别力自检（纯内存，不需令牌）

退出码：``0`` = 至少拿到一份读数；``1`` = 用法错；``2`` = 显式 SKIP（无令牌 / API 不通）。
**SKIP 不是「CI 没问题」**，也不是「落锁 0 秒」。
"""
from __future__ import annotations

import argparse
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _gitea_ci_logs import (
    DEFAULT_REPO,
    _get_json,
    fetch_log,
    find_token,
    job_rows,
    pick_jobs,
)

#: 绿班那条实测读数（§232 的 `selftest_problems()` 第三个返回值，经 warnings 摘要落进日志）。
#: 形态：`真测：持锁桩 0.21s 落锁（预算 30.0s ‖ 持锁 45.0s ‖ 轮询 2 次）`
LOCK_RE = re.compile(
    r"持锁桩\s+(?P<waited>\d+(?:\.\d+)?)\s*s\s*落锁\s*[（(]\s*预算\s*(?P<budget>\d+(?:\.\d+)?)\s*s"
    r"\s*‖\s*持锁\s*(?P<hold>\d+(?:\.\d+)?)\s*s\s*‖\s*轮询\s*(?P<polls>\d+)\s*次"
)
#: 同一行里的第二个读数（句柄可删）—— 与落锁同源，缺了不影响落锁统计。
UNLINK_RE = re.compile(r"退出到句柄可删\s+(\d+(?:\.\d+)?)\s*s\s*[（(]")
#: 只有带这枚标记的行才是本工具的输入面（别把别处的「落锁」二字读成读数）。
MARK = "runner_guard 自检实测"


def parse_census(text: str) -> dict | None:
    """从一段 job 日志里取出落锁实测；**取不到就是 `None`，绝不返回 0**。

    :return: `{"waited_s", "budget_s", "hold_s", "polls", "unlink_s"|None}` 或 `None`
    """
    for line in (text or "").splitlines():
        if MARK not in line:
            continue
        hit = LOCK_RE.search(line)
        if not hit:
            continue
        out = {
            "waited_s": float(hit.group("waited")),
            "budget_s": float(hit.group("budget")),
            "hold_s": float(hit.group("hold")),
            "polls": int(hit.group("polls")),
            "unlink_s": None,
        }
        unlink = UNLINK_RE.search(line)
        if unlink:
            out["unlink_s"] = float(unlink.group(1))
        return out
    return None


def summarize(samples: list[dict], missing: int) -> list[str]:
    """把样本折成几行结论（纯函数：不打印、不取数，便于自检）。"""
    lines: list[str] = []
    if not samples:
        lines.append("!! 一份读数都没拿到（缺失 %d 班）⇒ 不可判定；这不是「落锁 0 秒」" % missing)
        return lines
    waits = sorted(s["waited_s"] for s in samples)
    budget = samples[0]["budget_s"]
    hold = samples[0]["hold_s"]
    lines.append("落锁实测：n=%d ‖ min=%.2fs ‖ 中位=%.2fs ‖ max=%.2fs ‖ 预算 %.1fs（占 %.1f%%）"
                 % (len(waits), waits[0], statistics.median(waits), waits[-1],
                    budget, waits[-1] / budget * 100 if budget else float("nan")))
    lines.append("持锁预算 %.1fs（必须 > 落锁等待：持锁 < 等待会让桩在两数之间起来时判出假红）" % hold)
    polls = sorted(s["polls"] for s in samples)
    lines.append("轮询次数：min=%d ‖ 中位=%d ‖ max=%d（次数暴涨 ⇒ 那一班机器被压着，不是判据变了）"
                 % (polls[0], int(statistics.median(polls)), polls[-1]))
    if missing:
        lines.append("⚠ 另有 %d 班**没有读数**（通道掉线 / 日志被截断 / 那班没跑 gate-test）"
                     "⇒ 通道健康度要盯着这个数，别当成 0 秒" % missing)
    # ⚠ 预算与持锁**分开**比：塞进同一个集合会让 30/45 永远"不一致"（本工具自查抓到）
    budgets = sorted({s["budget_s"] for s in samples})
    holds = sorted({s["hold_s"] for s in samples})
    if len(budgets) > 1:
        lines.append("⚠ 各班等待预算不一致：%s ⇒ 期间有人动过数，分布不能直接合并"
                     % "、".join("%.1fs" % v for v in budgets))
    if len(holds) > 1:
        lines.append("⚠ 各班持锁时长不一致：%s ⇒ 同上，先按班分段再看分布"
                     % "、".join("%.1fs" % v for v in holds))
    return lines


def _selftest() -> int:
    """纯内存判别力自检：五格（读到 / 缺失 / 变体写法 / 红班形态 / 多行只取本标记）。"""
    good = ("2026-11-12T12:20:06Z tests/test_runner_guard.py::test_selftest_passes\n"
            "2026-11-12T12:20:06Z   ...: UserWarning: runner_guard 自检实测：真测：持锁桩 0.21s 落锁"
            "（预算 30.0s ‖ 持锁 45.0s ‖ 轮询 2 次） ‖ 真测：退出到句柄可删 0.00s（预算 5.0s）\n")
    got = parse_census(good)
    assert got is not None and got == {"waited_s": 0.21, "budget_s": 30.0, "hold_s": 45.0,
                                       "polls": 2, "unlink_s": 0.0}, got

    # ② 通道掉线：绿班日志在，但那条 warning 没了 ⇒ None（不是 0.0，也不是「很快」）
    assert parse_census("3 passed, 12 warnings in 4.20s\n") is None

    # ③ 变体写法（整数秒、半角括号）也要读到 —— 否则改了打印格式就等于通道静默掉线
    alt = "UserWarning: runner_guard 自检实测：真测：持锁桩 12s 落锁(预算 30s ‖ 持锁 45s ‖ 轮询 13 次)"
    got_alt = parse_census(alt)
    assert got_alt and got_alt["waited_s"] == 12.0 and got_alt["polls"] == 13, got_alt

    # ④ 红班形态（等满还没落锁）：整行没有「落锁 X.XXs」读数 ⇒ None，不许当成 0
    red = "UserWarning: runner_guard 自检实测：② 桩活着而 10.0s 没建锁（state=FREE）\n"
    assert parse_census(red) is None

    # ⑤ 别处的「落锁」字样不得被误读（标记必须在本行里）
    assert parse_census("注释：落锁桩 0.21s 落锁（预算 30.0s ‖ 持锁 45.0s ‖ 轮询 2 次）\n") is None

    # ⑥ 汇总：缺失必须单独计数，不与样本合并
    s = summarize([{"waited_s": 0.21, "budget_s": 30.0, "hold_s": 45.0, "polls": 2,
                    "unlink_s": 0.0}] * 2, missing=3)
    assert any("没有读数" in x for x in s), s
    assert any("n=2" in x for x in s), s
    # ⑦ 全缺失时结论必须是「不可判定」，不能打印一条 n=0 的正常分布
    empty = summarize([], missing=4)
    assert any("不可判定" in x for x in empty), empty
    print("selftest OK：① 读到 / ② 缺失不冒充 0 / ③ 变体写法 / ④ 红班无读数 / ⑤ 他处不误读 / ⑥⑦ 汇总")
    return 0


def main(argv=None) -> int:
    """入口：逐班取 gate-test 日志 → 解析落锁实测 → 打印分布。"""
    ap = argparse.ArgumentParser(description="攒 CI 绿班里 runner_guard 的落锁实测分布")
    ap.add_argument("--runs", type=int, default=8, help="看最近几班（默认 8）")
    ap.add_argument("--job", default="gate-test", help="取哪个 job 的日志（默认 gate-test）")
    ap.add_argument("--selftest", action="store_true", help="只跑判别力自检（纯内存）")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    if args.runs <= 0:
        print("用法：--runs 必须为正整数", file=sys.stderr)
        return 1

    token, whence = find_token()
    if not token:
        print("[SKIP] 没有可用令牌 ⇒ 不可判定（不是「落锁 0 秒」）。来源说明：%s" % whence,
              file=sys.stderr)
        return 2
    data = _get_json("/api/v1/repos/%s/actions/runs?branch=master&per_page=%d"
                     % (DEFAULT_REPO, max(args.runs, 1)), token)
    runs = (data or {}).get("workflow_runs") if isinstance(data, dict) else None
    if not runs:
        print("[SKIP] runs 列表取不到（Actions API 不可用或权限不足）⇒ 不可判定", file=sys.stderr)
        return 2
    # 实测：`per_page` 会被服务端忽略（要 8 班回了 30 班）⇒ 本地按用户要求切，别"说 8 跑 30"
    runs = runs[:args.runs]

    samples: list[dict] = []
    missing = 0
    print("[census] 逐班读 %s 的落锁实测（共 %d 班）" % (args.job, len(runs)))
    for run in runs:
        rid = run.get("id")
        sha = str(run.get("head_sha") or "")[:8]
        state = str(run.get("status") or "")
        concl = str(run.get("conclusion") or "")
        jobs = _get_json("/api/v1/repos/%s/actions/runs/%s/jobs" % (DEFAULT_REPO, rid), token)
        jlist = (jobs or {}).get("jobs") if isinstance(jobs, dict) else None
        if not jlist:
            print("  · run %-6s %-8s %-9s  ! job 列表取不到（读数通道失败）" % (rid, sha, state))
            missing += 1
            continue
        picked = pick_jobs(job_rows(jlist), args.job)
        if not picked:
            print("  · run %-6s %-8s %-9s  ! 没有 %s 这个 job" % (rid, sha, state, args.job))
            missing += 1
            continue
        text, code = fetch_log(picked[0]["id"], token)
        got = parse_census(text)
        if got is None:
            if code == 404 and not text:
                why = "日志 404（被取消的 job 不留日志）"
            elif concl in ("cancelled", "canceled"):
                why = "那班被并发组取消、没跑到这一格（**不是**通道掉线，别记进健康度）"
            else:
                why = "日志在但**没有这条读数**（通道掉线 / 输出被截断）"
            print("  · run %-6s %-8s %-9s  ! %s" % (rid, sha, concl or state, why))
            missing += 1
            continue
        samples.append(got)
        print("  · run %-6s %-8s %-9s  落锁 %.2fs（预算 %.1fs ‖ 轮询 %d 次）"
              % (rid, sha, concl or state, got["waited_s"], got["budget_s"], got["polls"]))

    for line in summarize(samples, missing):
        print("[census] " + line)
    return 0 if samples else 2


if __name__ == "__main__":
    sys.exit(main())
