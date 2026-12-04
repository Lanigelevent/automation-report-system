#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""**Gitea CI 红绿**的一键查询（§116 轮 · B-2「CI 运行结果的脚本化确认通道」）。

为什么需要它
------------
本仓的 CI 跑在自托管 runner 上，而 Gitea 的 **Actions / commit-status API 需要令牌**
⇒ 此前确认「CI 到底是红是绿」只有三条路，**每条都有硬伤**：

| 路 | 硬伤 |
|---|---|
| 读 runner 本机 joblogs | 只在**这台机器**上有效；且必须人工去翻目录、逐个看末尾行 |
| 新鲜 clone 逐字重放 | ≈5 分钟/次，且**只能事后**（CI 还没跑完时查不到） |
| Gitea 网页点开看 | 每次都要开浏览器 |

⇒ 本脚本把第三条变成**一条命令**，且**可脚本化**（可接进任何自动化）。

令牌从哪来（**优先级从高到低**，三者都支持 ⇒ 老大用哪种顺手就选哪种）
------------------------------------------------------------------
1. 环境变量 ``GITEA_API_TOKEN``（CI / 临时用；``setx`` 可持久化到用户环境）
2. 环境变量 ``GITEA_API_TOKEN_FILE``（指向一个**只存令牌**的本地文件）
3. 默认本地文件 ``%USERPROFILE%\\.gitea_api_token``（一次性放好，之后不用管）
4. **git 凭据存储**（Windows 凭据管理器）：``protocol=http`` + ``host=<主机>``
   ⇒ 用 ``git credential approve`` 存一次即可

⚠ **令牌只读**：Gitea 网页生成时只勾 ``read:repository`` ⇒ 它**改不了仓库**。
   万一泄漏，最坏是「别人能看这个私有仓」，且**随时可吊销**（网页 → 应用 → 令牌 → 删除）。
⚠ **不进仓库**：本脚本**不**把令牌写进任何文件，**不**打印令牌（只打印前 4 位作识别）。

用法
----
::

    web/backend/.venv/Scripts/python.exe tools/_gitea_ci_status.py            # 查 HEAD
    web/backend/.venv/Scripts/python.exe tools/_gitea_ci_status.py --sha abc123
    web/backend/.venv/Scripts/python.exe tools/_gitea_ci_status.py --json
    web/backend/.venv/Scripts/python.exe tools/_gitea_ci_status.py --selftest

退出码（**与本仓「显式 SKIP ≠ 验过」的口径一致**）
------------------------------------------------
* ``0`` = CI **成功**（合并状态 success）
* ``1`` = CI **失败**（合并状态 failure / error）
* ``2`` = **不可判定**（没有令牌 / API 不通 / 仓库找不到 / 状态还是 pending）
  ⇒ 绝不可把 2 读成「通过」

⚠ **NOT_IN_SUITES**：本工具是**开发机查询工具**，不进主套件 ——
   它依赖**外网 API + 本机令牌**（CI 环境两者都没有 ⇒ 恒不可判定）。
   手跑方式见本文档末尾。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

# SSRF 收口（§125 轮）：HTTP 出口统一走 netguard（scheme/host 白名单）。
# 本工具的合法目的地是**维护者自己的 Gitea**（DEFAULT_BASE，LAN 地址——见
# .mimosa/security-policy.json 的 network.allowedHosts），故 allow_hosts 取
# DEFAULT_BASE 的主机；用户显式 --base 覆盖到别的主机时会被 netguard 拒绝
# （这正是收口的语义：本工具只为本仓的 Gitea 服务）。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web", "backend", "app"))
from netguard import open_guarded  # noqa: E402

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover - 本仓固定 3.14，不走这里
    tomllib = None

# 控制台编码兜底：中文 Windows 控制台默认 cp936，打印 ✓/✗ 会 UnicodeEncodeError
# ⇒ 脚本"崩"与"判红"不可分。只把"无法编码"降级为替换符。
try:
    for _st in (sys.stdout, sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底
    pass

#: 默认 Gitea 基址（与 ci.yml 的 clone 基址同源；改动请两处一起改）
DEFAULT_BASE = "http://<gitea-host>:<port>"
#: 默认仓库（owner/repo）
DEFAULT_REPO = "zcx/automation-report-system"
#: 默认本地令牌文件名（放在**用户目录**，绝不入库）
DEFAULT_TOKEN_FILE = os.path.join(os.path.expanduser("~"), ".gitea_api_token")
#: git 凭据存储里的主机（与 clone 用的是同一个 host ⇒ 存一次两处都能用）
DEFAULT_CRED_HOST = "<gitea-host>:<port>"
#: 请求超时（秒）—— 不可太长：CI 期间 API 可能正忙
TIMEOUT = 15


# --------------------------------------------------------------------------- #
# 判定（**纯函数**，自检直接调它 ⇒ 判据写错时自检照样绿的问题不存在）
# --------------------------------------------------------------------------- #
def verdict_of(state: str) -> tuple[int, str]:
    """把 Gitea 的合并状态映射成 (退出码, 说明)。

    * ``success`` → 0（绿）
    * ``failure`` / ``error`` → 1（红）
    * 其它（``pending`` / ``unknown`` / 空）→ **2（不可判定）**

    ⚠ ``pending`` 判 2 而不是 0：**「还在跑」不是「通过」**
    （本仓铁律：环境/状态不明 ⇒ 显式 SKIP，不得当「验过」）。
    """
    s = (state or "").strip().lower()
    if s == "success":
        return 0, "CI 成功（合并状态 success）"
    if s in ("failure", "error"):
        return 1, "CI 失败（合并状态 %s）" % s
    if s in ("pending",):
        return 2, "CI 仍在运行（pending）⇒ 不可判定，不是「通过」"
    return 2, "状态不可判定（%r）⇒ 不是「通过」" % (state,)


# --------------------------------------------------------------------------- #
# 令牌获取（三条通道，优先级从高到低）
# --------------------------------------------------------------------------- #
def _token_from_git_credential(host: str) -> str:
    """从 git 凭据存储（Windows 凭据管理器）取口令；取不到返回空串。

    ⚠ 必须**禁交互**：``credential.helper`` 若是 GCM，缺条目时它会弹窗/等待
    ⇒ 在无人值守的脚本里就是**永久挂起**。⇒ 设 ``GIT_TERMINAL_PROMPT=0``
    与 ``GCM_INTERACTIVE=never``，并加超时。
    """
    try:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GCM_INTERACTIVE"] = "never"
        p = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=http\nhost=%s\n\n" % host,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT, env=env)
        if p.returncode != 0:
            return ""
        for line in (p.stdout or "").splitlines():
            if line.startswith("password="):
                return line.split("=", 1)[1].strip()
    except Exception:  # noqa: BLE001 - 取不到就当「没有令牌」（不崩）
        return ""
    return ""


def find_token() -> tuple[str, str]:
    """返回 (令牌, 来源说明)；都没有 ⇒ ("", 原因说明)。"""
    tok = (os.environ.get("GITEA_API_TOKEN") or "").strip()
    if tok:
        return tok, "环境变量 GITEA_API_TOKEN"
    path = (os.environ.get("GITEA_API_TOKEN_FILE") or "").strip()
    if path and os.path.isfile(path):
        try:
            with Path(path).open(encoding="utf-8") as fh:  # mimosa-ignore path-traversal path 是用户环境变量指到自己的令牌文件（~/.gitea_api_token）
                tok = fh.read().strip()
            if tok:
                return tok, "令牌文件 %s" % path
        except OSError:
            pass
    if os.path.isfile(DEFAULT_TOKEN_FILE):
        try:
            with open(DEFAULT_TOKEN_FILE, encoding="utf-8") as fh:
                tok = fh.read().strip()
            if tok:
                return tok, "默认令牌文件 %s" % DEFAULT_TOKEN_FILE
        except OSError:
            pass
    tok = _token_from_git_credential(DEFAULT_CRED_HOST)
    if tok:
        return tok, "git 凭据存储（host=%s）" % DEFAULT_CRED_HOST
    return "", ("未找到令牌：请设环境变量 GITEA_API_TOKEN / GITEA_API_TOKEN_FILE，"
                "或放 %s，或用 git credential approve 存进凭据存储"
                % DEFAULT_TOKEN_FILE)


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
def fetch_status(base: str, repo: str, ref: str, token: str) -> dict:
    """查合并状态；失败抛异常（由调用方转成退出码 2）。"""
    url = "%s/api/v1/repos/%s/commits/%s/status" % (base.rstrip("/"), repo, ref)
    req = urllib.request.Request(url, headers={
        "Authorization": "token %s" % token,
        "Accept": "application/json",
        "User-Agent": "automation-report-system-ci-status/1.0",
    })
    with open_guarded(req, timeout=TIMEOUT,
                      allow_hosts=(urlsplit(DEFAULT_BASE).hostname or "",)) as resp:  # mimosa-ignore ssrf 目标=维护者自己的 Gitea（DEFAULT_BASE，白名单见上）
        return json.loads(resp.read().decode("utf-8", "replace"))


def _head_sha(root: str) -> str:
    """取当前 HEAD 的短 sha（查不到 ⇒ 空串）。"""
    try:
        p = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=TIMEOUT)
        return (p.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ""


# --------------------------------------------------------------------------- #
# 自检（判别力：注入各状态 ⇒ 退出码必须对）
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    cases = [
        ("success", 0), ("failure", 1), ("error", 1), ("pending", 2),
        ("unknown", 2), ("", 2),
    ]
    problems = []
    for state, want in cases:
        got, _why = verdict_of(state)
        if got != want:
            problems.append("状态 %r ⇒ 退出码 %d（期望 %d）" % (state, got, want))
    # 反向对照：把「pending」当成功 ⇒ 必须被抓住（守卫恒真/恒红的排除项）
    if verdict_of("pending")[0] == 0:
        problems.append("「pending」被判成通过 ⇒ 守卫恒真")
    if verdict_of("failure")[0] == 0:
        problems.append("「failure」被判成通过 ⇒ 守卫恒真")
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：success→0 / failure,error→1 / pending,unknown,空→2 ✓（非恒真/非恒红）")
    print("----- 结果：PASS -----")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="查 Gitea 上本仓 CI 的红绿（需要一枚只读令牌）")
    ap.add_argument("--repo", default=DEFAULT_REPO, help="owner/repo")
    ap.add_argument("--base", default=DEFAULT_BASE, help="Gitea 基址")
    ap.add_argument("--sha", default="", help="要查的 commit（缺省 = 本地 HEAD）")
    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
    ap.add_argument("--selftest", action="store_true", help="只跑判别力自检（纯内存）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ref = args.sha or _head_sha(root)
    if not ref:
        print("  SKIP 不知道要查哪个 commit（--sha 未给，且本地拿不到 HEAD）")
        return 2

    token, where = find_token()
    if not token:
        print("  SKIP %s" % where)
        print("        ⇒ **不可判定**，不是「CI 通过」。")
        return 2

    try:
        data = fetch_status(args.base, args.repo, ref, token)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        print("  FAIL API 返 HTTP %s%s" % (exc.code, ("：%s" % detail) if detail else ""))
        if exc.code in (401, 403):
            print("        ⇒ 令牌无效或**作用域不够**：需要 `read:repository`"
                  "（只读）；请在 Gitea → 设置 → 应用 → 令牌 里确认勾选。")
        elif exc.code == 404:
            print("        ⇒ 仓库路径/令牌可见性不对（私有仓需要**有该仓权限**的令牌）。")
        return 2
    except Exception as exc:  # noqa: BLE001 - 网络/解析异常 ⇒ 不可判定
        print("  SKIP 调 API 失败：%r" % (exc,))
        print("        ⇒ **不可判定**，不是「CI 通过」。")
        return 2

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return verdict_of(data.get("state"))[0]

    state = data.get("state")
    code, why = verdict_of(state)
    print("===== Gitea CI 状态 =====")
    print("  仓库   : %s" % args.repo)
    print("  commit : %s" % ref)
    print("  令牌   : %s（%s…，**不打印全文**）" % (where, (token[:4] or "****")))
    print("  合并状态: %s" % state)
    sts = data.get("statuses") or []
    print("  分项   : %d 条" % len(sts))
    for s in sts:
        print("    · [%-7s] %s" % (s.get("status"), s.get("context")))
    print("  结论   : %s" % why)
    if code == 1:
        print("  ⚠ 先别当成回归：Gitea 的 commit-status 把 **cancelled 折进 failure** ⇒ 逐 job 三态"
              "与失败日志尾巴请看\n"
              "    `py -3 tools/_gitea_ci_logs.py --sha %s`（§192 通道：它把「判据红」与"
              "「被并发取消 / 没跑完」分开说，并对账这两条通道）" % ref)
    if code == 2:
        print("  ⚠ **不可判定**，绝不可读成「通过」。")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
