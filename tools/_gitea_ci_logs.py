#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""**读 Gitea CI 那一班到底为什么红**（§192 由 §191 的一次性取证脚本正式化）。

为什么需要它
------------
`tools/_gitea_ci_status.py` 答的是「红还是绿」（commit-status 那一个合并值），
答不了「哪一格红、红在哪一步」。而本轮（§191）两次被这个缺口挡住：

* `6180df1` 合并状态 failure ⇒ 真相是 `_verify_diff_coverage` 判红（基线 `b21714d`、
  `MISS weather_sync.py:246/247`、81.82% < 90%）—— 这行原文**只在 job 日志里**；
* `06f5c34` 合并状态 failure ⇒ 三条真判据其实**全绿**，红的是两格 `quick-gate` /
  `release-gate` 被下一次 push 的**并发组取消**（Gitea 把 cancelled 折算进 failure）。

没有这条通道时只有两条笨路：翻 runner 本机 joblogs（只在这台机有效，且要人逐个看），
或新鲜 clone 逐字重放（≈5 分钟一次，且只能事后）。

四条端点形状的坑（**全部是本轮实测踩出来的，不是推测**）
--------------------------------------------------------
1. **列表里的 sha 字段名是 `head_sha`，`sha` 是空的**（§191 那版临时探针只查了 `sha`，
   于是把「字段名不同」读成「该端点不返回 sha」；本轮正式版两个都查 ⇒ sha 命中是能用的主路）；
2. job 日志只有 `/actions/jobs/<id>/logs` 有效，**run 级那条路径 404**
   （`/actions/runs/<id>/jobs/<id>/logs` 不存在）；
3. **被取消的 job 连日志都不留** ⇒ 该端点 404 ⇒ 必须报「那边真没有日志」，
   绝不能把「取不到日志」读成「日志里没有错误」；
4. 合并状态会把 `cancelled` 混进 `failure` ⇒ 判红必须**逐 job 看结论**（本工具就是干这个的）；
5. 日志端点返回 **text/plain**，按 JSON 解必然抛 ⇒ 被兜底成「取不到」⇒ 工具会对着一份
   250+ 行的日志说「404 / 无日志」。**读失败与没有内容必须分两格说**（本轮实跑抓到，见 selftest ⑨）。

⚠ 与 `_gitea_ci_status.py` 一样是 **NOT_IN_SUITES** 的开发机查询工具：
   它依赖外网 API + 本机令牌（CI 环境两者都没有 ⇒ 恒不可判定），且不进门禁、不进主套件。
   退出码口径与「跳过 ≠ 通过」一致：

* ``0`` = 取到了（已列出逐 job 结论与所需日志尾巴）
* ``1`` = 用法错（参数不合法 / 目标那班连 jobs 都取不到）
* ``2`` = **显式 SKIP**：没有令牌 / API 不通 / 那班不在列表里 ⇒ 绝不可读成「CI 没问题」

用法
----
::

    py -3 tools/_gitea_ci_logs.py --sha 6180df1                 # 按 sha 找那一班
    py -3 tools/_gitea_ci_logs.py "docs: §190 发版"             # 按标题前缀（位置参数）
    py -3 tools/_gitea_ci_logs.py run=1953                      # 直接指 run id
    py -3 tools/_gitea_ci_logs.py --sha 6180df1 --tail 80       # 日志尾巴行数
    py -3 tools/_gitea_ci_logs.py --selftest                    # 判别力自检（纯内存，不需令牌）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

# 令牌与出口口径**复用**同目录那把尺子（_gitea_ci_status.py：四级令牌取法 + netguard 白名单）
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _gitea_ci_status import (  # noqa: E402
    DEFAULT_BASE,
    DEFAULT_REPO,
    TIMEOUT,
    fetch_status,
    find_token,
)
from netguard import open_guarded  # noqa: E402

try:
    for _st in (sys.stdout, sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响判定本身
    pass

#: 结论三分类（本工具的全部价值就在这张表上：**别把没跑完读成判据红**）
RED_STATES = ("failure", "error")
CANCELLED_STATES = ("cancelled", "canceled", "aborted", "timed_out", "action_failure")
PENDING_STATES = ("pending", "queued", "in_progress", "requested", "waiting", "block")


def classify(state: str, conclusion: str = "") -> str:
    """把 Gitea 的 run/job 状态归成四类之一：``red`` / ``cancelled`` / ``green`` / ``pending``。

    ⚠ `cancelled` 单独成类（而不是并进 `red`）是这条通道的**存在理由**：
      并发组取消旧 run 时，commit-status 会显示 failure，而实际上**一条判据都没红**。
    """
    s = str(state or "").lower()
    c = str(conclusion or "").lower()
    if c in CANCELLED_STATES or s in CANCELLED_STATES:
        return "cancelled"
    if c in RED_STATES or s in RED_STATES:
        return "red"
    if s in PENDING_STATES or c in PENDING_STATES:
        return "pending"
    if s in ("completed", "success") or c == "success":
        return "green"
    return "pending"


def pick_run(runs: list[dict], key: str) -> tuple[dict | None, str]:
    """在 runs 列表里认出「哪一班是本次要读的」。

    :param key: ``run=<id>`` / commit sha（全或前缀）/ 标题前缀
    :return: ``(命中的 run 或 None, 命中方式或失败原因)``

    ⚠ sha 命中的字段是 **`head_sha`**（`sha` 恒空 —— §191 的临时探针只查 `sha`，于是把
      「字段名不同」读成「端点不返回 sha」并退回标题前缀）。这里两个都查；两条都不中
      就返回原因，**绝不猜"最近那一班"**。
    """
    key = (key or "").strip()
    if not key:
        return None, "没有给目标（--sha / run=<id> / 标题前缀 三选一）"
    if key.startswith("run="):
        want = key.split("=", 1)[1].strip()
        for r in runs:
            if str(r.get("id")) == want:
                return r, "run id"
        return None, "列表里没有 run id=%s（可能已滚出窗口）" % want
    for r in runs:
        if str(r.get("head_sha") or r.get("sha") or "").startswith(key):
            return r, "sha"
    for r in runs:
        if str(r.get("display_title") or "").startswith(key):
            return r, "标题前缀"
    return None, ("列表里没有 sha=%s 的那班（该端点不返回 sha ⇒ 请改用 run=<id> 或标题前缀）" % key)


def job_rows(jobs: list[dict]) -> list[dict]:
    """把 job 列表归一化成 ``{id, name, verdict, state}``，按「判据红 → 取消 → 未完 → 通过」排序。"""
    rows = [{"id": j.get("id"), "name": str(j.get("name") or ""),
             "verdict": classify(str(j.get("status") or ""), str(j.get("conclusion") or "")),
             "state": "%s/%s" % (j.get("status"), j.get("conclusion"))} for j in jobs]
    order = {"red": 0, "cancelled": 1, "pending": 2, "green": 3}
    rows.sort(key=lambda x: (order.get(x["verdict"], 4), x["name"]))
    return rows


def pick_jobs(rows: list[dict], name: str) -> list[dict]:
    """按名字选 job，**不看颜色**（§232 后半加的：绿的一班也要能读它自己吐的读数）。

    为什么需要它：默认这条路只对 `verdict == "red"` 的 job 取日志 —— 那对"看红因"够用，
    但「绿班攒落锁分布」这类读数**恰好只在绿班才产生** ⇒ 只取红 job 的工具永远读不到它，
    于是那条"接线"在工具层就断了（不是 pytest 层）。名字按**大小写不敏感**比；空名字选不到
    任何东西（防止手滑把整班日志都倒出来）。
    """
    want = (name or "").strip().lower()
    if not want:
        return []
    return [r for r in rows if str(r.get("name") or "").lower() == want]


def summary(rows: list[dict], status_payload: dict | None = None) -> str:
    """一句可直接引用的总结：**有没有一条真判据红**。"""
    red = [r["name"] for r in rows if r["verdict"] == "red"]
    cancelled = [r["name"] for r in rows if r["verdict"] == "cancelled"]
    pending = [r["name"] for r in rows if r["verdict"] == "pending"]
    if red:
        return "判据红：%s（去取这些 job 的日志尾巴）" % "、".join(red)
    if cancelled:
        return ("一条判据都没红；红的是被取消/超时的 %s ⇒ 那是**没跑完**"
                "（并发组取消旧 run 属正常），被取消的 job 通常不留日志" % "、".join(cancelled))
    if pending:
        return "仍在跑：%s ⇒ 不可判定，不是通过" % "、".join(pending)
    if status_payload:
        st = str(((status_payload.get("status") or {}).get("state")) or "")
        if st == "success":
            return "合并状态 success（逐 job 全绿）"
    return "逐 job 全绿"


def _get_json(path: str, token: str) -> Any:
    """GET 一个 API 路径并解析 JSON；任何失败都**如实返回 None**（不抛，由调用侧给原因）。"""
    req = urllib.request.Request(DEFAULT_BASE + path, headers={
        "Authorization": "token %s" % token,
        "Accept": "application/json",
        "User-Agent": "automation-report-system-ci-logs/1.0",
    })
    try:
        with open_guarded(req, timeout=TIMEOUT,
                          allow_hosts=(urlsplit(DEFAULT_BASE).hostname or "",)) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - 读数工具：取不到就说取不到，绝不编造
        return None


def decode_payload(raw: bytes, content_type: str) -> str:
    """把响应体**按文本**取回来 —— 日志端点返回的是 text/plain，不是 JSON。

    ⚠ 这条是本轮实跑抓出来的自身缺陷（坑⑤）：上一版直接 `json.loads` 日志体 ⇒ 解析必抛 ⇒
      被兜底成「取不到」⇒ 工具打印「404 / 无日志」，而那班其实有 250+ 行日志。
      「没有日志」与「没按对方给的格式读」在屏幕上长得一模一样 ⇒ 判据面必须分开。
    """
    if not raw:
        return ""
    return raw.decode("utf-8", "replace")


def _get_raw(path: str, token: str) -> tuple[bytes, int]:
    """GET 原始字节 + HTTP 状态码（日志这类**非 JSON** 响应必须走这条）。

    失败一律如实返回 ``(b"", code)``：404（真没有）与 0（网络/白名单/异常）分开，
    否则工具会把「我没按对方格式读」说成「那里没有日志」。
    """
    req = urllib.request.Request(DEFAULT_BASE + path, headers={
        "Authorization": "token %s" % token,
        "User-Agent": "automation-report-system-ci-logs/1.0",
    })
    try:
        with open_guarded(req, timeout=TIMEOUT,
                          allow_hosts=(urlsplit(DEFAULT_BASE).hostname or "",)) as resp:
            return resp.read(), int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as exc:
        return b"", int(getattr(exc, "code", 0) or 0)
    except Exception:  # noqa: BLE001
        return b"", 0


def fetch_log(job_id: Any, token: str) -> tuple[str, int]:
    """取一个 job 的日志文本（只有 job 级端点有效，坑②），返回 ``(文本, HTTP 状态码)``。

    取不到时**如实带状态码**（404 ⇒ 真没有；0 ⇒ 网络/白名单层失败），调用侧分开说。
    """
    data, code = _get_raw("/api/v1/repos/%s/actions/jobs/%s/logs" % (DEFAULT_REPO, job_id), token)
    if code != 200 or not data:
        return "", code
    head = data.lstrip()[:1]
    if head in (b"{", b"["):
        try:
            parsed = json.loads(data.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 - 解不开就按文本用，绝不降级成「没有日志」
            return decode_payload(data, "text/plain"), code
        urls = parsed.get("urls") if isinstance(parsed, dict) else None
        if urls and isinstance(urls[0], str):
            tail = urls[0].split(DEFAULT_BASE)[-1] if DEFAULT_BASE in urls[0] else urls[0]
            data2, code2 = _get_raw(tail, token)
            return decode_payload(data2, "text/plain"), code2
        return "", code
    return decode_payload(data, "text/plain"), code


def reconcile_note(merged_state: str, rows: list[dict]) -> str:
    """两条通道对账的一句话：合并状态是**一个**值，逐 job 结论是**一组**值。

    ⚠ 为什么单列成函数（§192）：第一版把它写成 main 里的内联表达式，还取错了键
      （`payload["status"]["state"]` —— 该 API 的合并状态在**顶层** `state`）⇒ 那句话
      **永远不会打印**，而静态看代码"接线是有的"。抽成纯函数才能拿合成数据证明它真会响。
    """
    m = str(merged_state or "").lower()
    has_red = any(r["verdict"] == "red" for r in rows)
    if m in RED_STATES and not has_red:
        return ("[ci-logs] 对账：合并状态=%s 但逐 job 里没有一格判据红 ⇒ 那是 cancelled 被折算成"
                " failure（**别当成回归**）" % m)
    if m == "success" and has_red:
        return ("[ci-logs] 对账：合并状态=success 却有判据红 ⇒ commit-status 比 job 旧，"
                "以逐 job 为准（别等它自己追上）")
    return ""


def _selftest() -> int:
    """判别力自检（纯内存、不联网）：四类注入都要有正确反应。"""
    ok = True
    runs = [{"id": 10, "display_title": "fix: 甲", "status": "completed"},
            {"id": 11, "display_title": "docs: 乙 发版", "status": "completed"}]

    def chk(label: str, cond: bool) -> None:
        nonlocal ok
        print("  %-58s %s" % (label, "PASS" if cond else "FAIL"))
        ok = ok and cond

    r, how = pick_run(runs, "run=11")
    chk("① run=<id> 命中（该端点不返回 sha 时的主路）", bool(r) and how == "run id")
    r2, how2 = pick_run(runs, "docs: 乙")
    chk("② 标题前缀命中", bool(r2) and how2 == "标题前缀")
    r3, why3 = pick_run(runs, "deadbeef")
    chk("③ sha 取不到 ⇒ 明确失败原因，不猜最近一班", r3 is None and "不返回 sha" in why3)
    rows = job_rows([{"id": 1, "name": "gate-test", "status": "completed", "conclusion": "success"},
                     {"id": 2, "name": "release-gate", "status": "completed", "conclusion": "cancelled"},
                     {"id": 3, "name": "quick-gate", "status": "in_progress", "conclusion": None}])
    by = {x["name"]: x["verdict"] for x in rows}
    chk("④ cancelled 与 red 分类不同（合并状态会把它们混成一个词）",
        by["gate-test"] == "green" and by["release-gate"] == "cancelled"
        and by["quick-gate"] == "pending")
    s = summary(rows)
    chk("⑤ 无真判据红 ⇒ 总结说「一条判据都没红 + 没跑完」",
        "一条判据都没红" in s and "release-gate" in s)
    red_rows = job_rows([{"id": 9, "name": "gate-test", "status": "completed", "conclusion": "failure"}])
    chk("⑥ 真有判据红 ⇒ 总结必须点名那格（不许被绿格冲淡）",
        "判据红" in summary(red_rows) and "gate-test" in summary(red_rows))
    mixed = job_rows([{"id": 9, "name": "gate-test", "status": "completed", "conclusion": "failure"},
                      {"id": 8, "name": "gate-static", "status": "completed", "conclusion": "cancelled"}])
    chk("⑦ 红与取消并存 ⇒ 只报判据红（取消不能盖住真红）",
        "判据红" in summary(mixed) and summary(mixed).startswith("判据红：gate-test"))
    chk("⑧ 排序把判据红放最前", [x["name"] for x in mixed][0] == "gate-test")
    chk("⑨ 日志体是 text/plain 时必须**按文本**返回（上一版按 JSON 解 ⇒ 把有日志说成没日志）",
        decode_payload(b"2026-11-04T02:08:56Z ===== _verify_diff_coverage =====\n",
                       "text/plain").startswith("2026-11-04"))
    chk("⑩ 空响应体仍是空串（不把「没有」编成「有」）", decode_payload(b"", "text/plain") == "")
    chk("⑪ pick_run 对空列表给原因而不是崩", pick_run([], "run=1")[0] is None)
    chk("⑫ 对账：合并 failure + 逐 job 无判据红 ⇒ 必须打印那句「别当成回归」",
        "折算" in reconcile_note("failure", rows))
    chk("⑬ 对账反向：合并 success + 有判据红 ⇒ 也必须报（状态比 job 旧）",
        bool(reconcile_note("success", red_rows)))
    chk("⑭ 对账不许多话：合并 success 且逐 job 全绿 ⇒ 空串",
        reconcile_note("success", job_rows([{"id": 1, "name": "a", "status": "completed",
                                             "conclusion": "success"}])) == "")
    # —— §232 后半：绿 job 也要能取日志（「绿班攒读数」这条接线在工具层的缺口）——
    green1 = pick_jobs(rows, "gate-test")
    chk("⑮ 绿 job 也选得中（颜色不参与选择）",
        len(green1) == 1 and green1[0]["verdict"] == "green")
    chk("⑯ 名字大小写不敏感", pick_jobs(rows, "GATE-TEST") == green1)
    chk("⑰ 选不到 / 空名字 ⇒ 空列表（不把整班日志倒出来，也不静默取第一格）",
        pick_jobs(rows, "nope") == [] and pick_jobs(rows, "  ") == [])
    return 0 if ok else 1


def main(argv=None) -> int:
    """入口：认班 → 列逐 job 三态 → 对判红的那格取日志尾巴。"""
    ap = argparse.ArgumentParser(description="读 Gitea CI 某一班的逐 job 结论与失败日志")
    ap.add_argument("target", nargs="?", default="",
                    help="run=<id> / 标题前缀（与 --sha 二选一）")
    ap.add_argument("--sha", default="", help="按 commit sha 找那一班（短或全）")
    ap.add_argument("--job", default="", help="取这个 job 的日志（**绿 job 也取**；缺省只取红 job）")
    ap.add_argument("--tail", type=int, default=60, help="日志尾巴行数（默认 60）")
    ap.add_argument("--selftest", action="store_true", help="只跑判别力自检（纯内存）")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()

    key = (args.sha or args.target).strip()
    if not key:
        print("用法：_gitea_ci_logs.py (--sha <短sha> | run=<id> | \"标题前缀\") [--tail N]"
              "（或 --selftest）", file=sys.stderr)
        return 1
    token, whence = find_token()
    if not token:
        print("[SKIP] 没有可用令牌 ⇒ 不可判定（不是「CI 没问题」）。来源说明：%s" % whence,
              file=sys.stderr)
        return 2
    data = _get_json("/api/v1/repos/%s/actions/runs?branch=master&per_page=30" % DEFAULT_REPO, token)
    runs = (data or {}).get("workflow_runs") if isinstance(data, dict) else None
    if not runs:
        print("[SKIP] runs 列表取不到（Actions API 不可用或权限不足）⇒ 不可判定", file=sys.stderr)
        return 2
    run, how = pick_run(runs, key)
    if not run:
        print("[SKIP] %s" % how, file=sys.stderr)
        return 2
    print("[ci-logs] 那一班：run %s（命中方式=%s）标题=%s 状态=%s"
          % (run.get("id"), how, str(run.get("display_title") or "")[:48], run.get("status")))
    jobs = _get_json("/api/v1/repos/%s/actions/runs/%s/jobs" % (DEFAULT_REPO, run.get("id")), token)
    jlist = (jobs or {}).get("jobs") if isinstance(jobs, dict) else None
    if not jlist:
        print("✗ 那班的 job 列表取不到（run=%s）" % run.get("id"), file=sys.stderr)
        return 1
    rows = job_rows(jlist)
    for r in rows:
        print("  · %-16s %-10s (%s)" % (r["verdict"], r["name"], r["state"]))
    print("[ci-logs] 结论：%s" % summary(rows))
    if args.sha:
        # 两条通道对账（合并状态只有一个值，把 cancelled 折进 failure）
        try:
            payload = fetch_status(DEFAULT_BASE, DEFAULT_REPO, args.sha, token)
        except Exception:  # noqa: BLE001 - 对账失败不影响上面的逐 job 结论
            payload = None
        merged = str((payload or {}).get("state") or "")      # 顶层键，不是 payload["status"]
        note = reconcile_note(merged, rows)
        if note:
            print(note)
    targets = [r for r in rows if r["verdict"] == "red"]
    if args.job:
        picked = pick_jobs(rows, args.job)
        if not picked:
            print("✗ 没有名为 %r 的 job；可选：%s"
                  % (args.job, "、".join(r["name"] for r in rows)), file=sys.stderr)
            return 1
        targets = picked
    for r in targets:
        text, code = fetch_log(r["id"], token)
        if not text:
            why = ("那边真的没有日志（404 —— 被取消的 job 就是这个形状）" if code == 404
                   else "日志取不到（HTTP %s / 网络或白名单层）⇒ 这是**读数通道**的失败，"
                        "不是「那格没有错误」" % code)
            print("  ! %s：%s" % (r["name"], why), file=sys.stderr)
            continue
        lines = [x for x in text.splitlines() if x.strip()]
        print("\n===== %s 日志尾巴（共 %d 行，取尾 %d 行）=====" % (r["name"], len(lines), args.tail))
        for x in lines[-args.tail:]:
            print("  " + x[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
