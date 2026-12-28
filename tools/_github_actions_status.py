#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""**GitHub Actions 红绿**的脚本化核对通道（公开镜像的独立 CI 读数）。

为什么需要它
------------
主仓 CI 跑在自托管 Gitea（`tools/_gitea_ci_status.py`），公开镜像
`Lanigelevent/automation-report-system` 则由 GitHub Actions 跑一份不含 WPS 的
轻量 `ci` 工作流。此前核对镜像只靠 `git ls-remote` 比提交 sha；「Actions 到底
跑绿没有」在 `api.github.com` 不稳定时只能靠人工翻网页 ⇒ 本工具把这条读数
变成一条可复跑的命令，并与 Gitea 通道保持同一套退出码口径。

用法
----
::

    web/backend/.venv/Scripts/python.exe tools/_github_actions_status.py --sha <完整sha>
    web/backend/.venv/Scripts/python.exe tools/_github_actions_status.py --ref main
    web/backend/.venv/Scripts/python.exe tools/_github_actions_status.py --selftest

令牌取法（按优先级；只用于 Authorization 头，不打印、不落盘）：
  1. 环境变量 ``GITHUB_TOKEN`` / ``GH_TOKEN``；
  2. 环境变量 ``GITHUB_TOKEN_FILE`` 指向的文件；
  3. 默认文件：用户主目录下 ``.workbuddy`` 中 ``secrets`` 目录内的 ``github_token``。

退出码：
* ``0`` = 该 commit 的 Actions run 全部 completed/success（至少一条）；
* ``1`` = 存在失败/取消/error 的 run；
* ``2`` = 不可判定（无令牌 / API 不通 / 没有 run / 仍在跑 / 仅 skipped）——
  **绝不可把 2 读成「通过」**。

⚠ **NOT_IN_SUITES**：与 `_gitea_ci_status.py` 同族，是开发机只读查询工具；
依赖外网 API + 本机令牌，CI 环境没有它们，故不进主套件。
出口统一走 `netguard.open_guarded`（显式放行 `api.github.com`）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_APP_DIR = _ROOT / "web" / "backend" / "app"
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))
from netguard import open_guarded  # noqa: E402

DEFAULT_REPO = "Lanigelevent/automation-report-system"
DEFAULT_BRANCH = "main"
API_HOSTS = ("api.github.com",)
TIMEOUT = 20
FAIL_CONCLUSIONS = {
    "failure", "error", "cancelled", "canceled", "timed_out",
    "action_required", "startup_failure", "stale",
}

try:
    for _st in (sys.stdout, sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001
    pass


def find_token() -> tuple[str, str]:
    """返回 ``(token, 来源说明)``；找不到时 token 为空串（不打印令牌内容）。"""
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        val = (os.environ.get(name) or "").strip()
        if val:
            return val, "环境变量 %s" % name
    path = (os.environ.get("GITHUB_TOKEN_FILE") or "").strip()
    if not path:
        path = os.path.join(os.path.expanduser("~"), ".workbuddy", "secrets", "github_token")
    try:
        val = Path(path).read_text(encoding="utf-8").strip()
        if val:
            return val, "令牌文件 %s" % path
    except OSError:
        pass
    return "", "未找到 GitHub 令牌（GITHUB_TOKEN / 令牌文件）"


def verdict_of_runs(runs: list[dict]) -> tuple[int, str]:
    """纯函数：把 Actions run 列表归成 0/1/2（供 --selftest 直接注入）。"""
    if not runs:
        return 2, "没有该 commit 的 Actions run（未触发或尚未建 run）⇒ 不可判定"
    for r in runs:
        st = str(r.get("status") or "").lower()
        if st != "completed":
            return 2, "仍有 run 未完成（status=%s）⇒ 不可判定" % (st or "?")
    bad = [r for r in runs if str(r.get("conclusion") or "").lower() in FAIL_CONCLUSIONS]
    if bad:
        names = "、".join(str(r.get("name") or r.get("id")) for r in bad)
        return 1, "存在失败/取消的 run：%s" % names
    not_success = [r for r in runs if str(r.get("conclusion") or "").lower() != "success"]
    if not_success or not any(str(r.get("conclusion") or "").lower() == "success" for r in runs):
        names = "、".join("%s=%s" % (r.get("name") or r.get("id"), r.get("conclusion"))
                          for r in not_success) or "无 success run"
        return 2, "run 未达到 success（%s）⇒ skipped/neutral 不等于通过" % names
    return 0, "Actions run 全部 success（共 %d 条）" % len(runs)


def fetch_json(url: str, token: str, timeout: float) -> dict:
    """通过 netguard 单源出口读 GitHub API JSON（重试由调用方做）。"""
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "automation-report-system-gh-actions/1.0",
    })
    with open_guarded(req, timeout=timeout, allow_hosts=API_HOSTS) as resp:  # mimosa-ignore ssrf 目标=api.github.com（netguard 白名单）
        return json.loads(resp.read().decode("utf-8", "replace"))


def _get_with_retry(url: str, token: str, timeout: float, retries: int) -> dict:
    last: Exception | None = None
    for i in range(max(0, retries) + 1):
        try:
            return fetch_json(url, token, timeout)
        except urllib.error.HTTPError:
            raise
        except Exception as exc:  # noqa: BLE001 — 网络/解析异常稍后统一归入不可判定
            last = exc
            if i < retries:
                time.sleep(1.5 * (i + 1))
    assert last is not None
    raise last


def selftest() -> int:
    """纯内存判别力自检：success→0 / 失败或取消→1 / pending/空/skipped→2。"""
    cases = [
        ([{"status": "completed", "conclusion": "success"}], 0),
        ([{"status": "completed", "conclusion": "failure"}], 1),
        ([{"status": "completed", "conclusion": "cancelled"}], 1),
        ([{"status": "in_progress", "conclusion": None}], 2),
        ([], 2),
        ([{"status": "completed", "conclusion": "skipped"}], 2),
        ([{"status": "completed", "conclusion": "success"},
          {"status": "completed", "conclusion": "skipped"}], 2),
    ]
    problems = []
    for runs, want in cases:
        got, _why = verdict_of_runs(runs)
        if got != want:
            problems.append("%r ⇒ %d（期望 %d）" % (runs, got, want))
    if problems:
        for p in problems:
            print("  FAIL " + p)
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：success→0 / failure,cancelled→1 / pending,empty,skipped→2 ✓")
    print("----- 结果：PASS -----")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="查公开镜像 GitHub Actions 的红绿（只读令牌）")
    ap.add_argument("--repo", default=DEFAULT_REPO, help="owner/repo")
    ap.add_argument("--sha", default="", help="要查的完整 commit sha")
    ap.add_argument("--ref", default=DEFAULT_BRANCH, help="未给 --sha 时解析该分支远端 head")
    ap.add_argument("--timeout", type=float, default=TIMEOUT)
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--json", action="store_true", help="输出原始 runs JSON")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    token, where = find_token()
    if not token:
        print("  SKIP %s ⇒ **不可判定**，不是「通过」。" % where)
        return 2

    repo_path = "/repos/" + args.repo.strip("/")
    try:
        sha = args.sha.strip()
        if not sha:
            ref = urllib.parse.quote(args.ref, safe="")
            d = _get_with_retry("https://api.github.com%s/git/ref/heads/%s" % (repo_path, ref),
                                token, args.timeout, args.retries)
            sha = str((d.get("object") or {}).get("sha") or "")
            if not sha:
                print("  FAIL 远端分支 %s 未返回 sha" % args.ref)
                return 2
        runs_url = ("https://api.github.com%s/actions/runs?head_sha=%s&per_page=20"
                    % (repo_path, urllib.parse.quote(sha, safe="")))
        data = _get_with_retry(runs_url, token, args.timeout, args.retries)
    except urllib.error.HTTPError as exc:
        print("  FAIL GitHub API HTTP %s（%s）" % (exc.code, exc.reason))
        if exc.code in (401, 403):
            print("        ⇒ 令牌无效/权限不足或触发限流；不可判定。")
        elif exc.code == 404:
            print("        ⇒ 仓库或分支不存在（私有仓需令牌可见）。")
        return 2
    except Exception as exc:  # noqa: BLE001 — 网络不通 = 不可判定
        print("  SKIP 调 GitHub API 失败：%s: %s" % (type(exc).__name__, exc))
        print("        ⇒ **不可判定**，不是「通过」；网络恢复后重跑即可。")
        return 2

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return verdict_of_runs(list(data.get("workflow_runs") or []))[0]

    runs = list(data.get("workflow_runs") or [])
    code, why = verdict_of_runs(runs)
    print("===== GitHub Actions 状态 =====")
    print("  仓库   : %s" % args.repo)
    print("  commit : %s" % sha)
    print("  令牌   : %s（不打印内容）" % where)
    print("  runs   : %d 条" % len(runs))
    for r in runs[:20]:
        print("    · run %s | %s | %s | %s/%s | %s" % (
            r.get("id"), r.get("name"), r.get("event"),
            r.get("status"), r.get("conclusion"), r.get("html_url")))
    print("  结论   : %s" % why)
    if code == 2:
        print("  ⚠ **不可判定**，绝不可读成「通过」。")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
