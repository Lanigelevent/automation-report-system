#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""前端依赖漏洞扫描（A-37 · WP-09）：gate-frontend 的 npm audit 步骤落点。

为什么要有它
------------
审查 R2-14：CI 有 pip-audit + bandit 阻断，但**没有 npm audit**；前端 lock 里 299 个包
长期没人扫。WP-09 拍板「npm audit，**high 级阻断**」。

三条口径
--------
1. **high / critical 阻断**（退出码 1 并逐包点名）；moderate / low 只报告不阻断。
2. **网络 / 镜像不可用 = 显式 SKIP(2)**，不是 PASS、也不是 FAIL —— 本仓默认 registry
   是 npmmirror，而它的 audit 端点返回 404（`NOT_IMPLEMENTED`）⇒ 本工具默认强制
   `--registry=https://registry.npmjs.org`（可用环境变量 `NPM_AUDIT_REGISTRY` 覆盖）。
   若 npm 输出是「网络/镜像错误」形态 ⇒ rc=2，CI 步打印 `NPM_AUDIT=SKIPPED` 而不是假装通过。
3. **判据失效与漏洞分开报**：npm 退出非 0/1、或输出不是可识别的 audit JSON（且不是网络形态）
   ⇒ rc=1（判据失效也是红，不读成「无漏洞」）。退出码只看数据里的 `metadata.vulnerabilities`，
   不单信 npm 退出码（`--audit-level` 是另一层，不是唯一判据）。

用法
----
    py -3 tools/npm_audit.py             # 真扫 web/frontend
    py -3 tools/npm_audit.py --selftest  # 判别力自检（纯内存，不联网）
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 默认 cp936，打印状态行可能 UnicodeEncodeError）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响主逻辑
    pass

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "web" / "frontend"
DEFAULT_REGISTRY = "https://registry.npmjs.org"
HIGH_SEVERITIES = ("high", "critical")

# 这些字样出现在 npm 的输出里 ⇒ 归因为网络/镜像不可用（显式 SKIP(2)），不是漏洞结论。
_NETWORK_SIGNS = (
    re.compile(r"EAI_AGAIN|ENOTFOUND|ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENETUNREACH|EHOSTUNREACH", re.I),
    re.compile(r"getaddrinfo|network\s+(?:error|timeout)|fetch failed|socket hang up|service unavailable", re.I),
    re.compile(r"404\s+Not\s+Found|audit endpoint returned an error|NOT_IMPLEMENTED", re.I),
)


def _find_node_dir() -> str | None:
    """定位 Node 目录（NODE_DIR 优先，其次便携目录，再次 PATH 上的 node）。"""
    env = os.environ.get("NODE_DIR")
    if env and os.path.isfile(os.path.join(env, "node.exe")):
        return env
    home = os.path.expanduser("~")
    cands = [
        os.path.join(home, "AppData", "Local", "node-portable", "node-v26.13.1-win-x64", "node.exe"),
    ]
    cands += sorted(glob.glob(os.path.join(
        home, "AppData", "Local", "node-portable", "node-v*", "node.exe")))
    for exe in cands:
        if os.path.isfile(exe):
            return os.path.dirname(exe)
    node = shutil.which("node") or shutil.which("node.exe")
    return os.path.dirname(node) if node else None


def resolve_invocation() -> tuple[list[str] | None, str]:
    """返回 npm 调用前缀（argv 列表）与说明；找不到返回 (None, 原因)。

    顺序：显式 ``NPM_BIN`` → PATH 上的 npm → 便携 Node 目录里的 ``npm-cli.js``。
    """
    env_bin = os.environ.get("NPM_BIN")
    if env_bin and os.path.isfile(env_bin):
        if env_bin.lower().endswith(".js"):
            node = shutil.which("node") or shutil.which("node.exe")
            return ([node, env_bin], env_bin) if node else (None, "NPM_BIN 是 .js 但 PATH 上找不到 node")
        return [env_bin], env_bin
    npm_on_path = shutil.which("npm") or shutil.which("npm.cmd")
    if npm_on_path:
        return [npm_on_path], npm_on_path
    node_dir = _find_node_dir()
    if node_dir:
        node_exe = os.path.join(node_dir, "node.exe")
        npm_cli = os.path.join(node_dir, "node_modules", "npm", "bin", "npm-cli.js")
        if os.path.isfile(node_exe) and os.path.isfile(npm_cli):
            return [node_exe, npm_cli], npm_cli
    return None, "找不到 npm/node —— 设 NODE_DIR 或 NPM_BIN（不静默当通过）"


def _extract_json(text: str) -> object | None:
    """从 npm 输出里取 JSON：整段先试；失败则取第一个 '{' 到最后一个 '}'。"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except ValueError:
            return None
    return None


def _looks_network_error(text: str) -> bool:
    """输出片段是否命中「网络/镜像不可用」的签名。"""
    return any(rx.search(text or "") for rx in _NETWORK_SIGNS)


def judge(rc: int, stdout: str, stderr: str) -> tuple[int, str]:
    """把一次 npm audit 的原始输出判成 ``(退出码, 说明)``。

    退出码：0 = 无 high/critical；1 = 有 high/critical 或判据失效；
    2 = 网络/镜像/工具不可用（显式 SKIP，什么都不证明）。
    """
    combined = (stdout or "") + "\n" + (stderr or "")
    data = _extract_json(stdout or "")
    meta = data.get("metadata") if isinstance(data, dict) else None
    vulns = meta.get("vulnerabilities") if isinstance(meta, dict) else None
    if isinstance(vulns, dict):
        try:
            high = int(vulns.get("high") or 0) + int(vulns.get("critical") or 0)
        except (TypeError, ValueError):
            return 1, "NPM_AUDIT=FAIL 判据失效：metadata.vulnerabilities 计数不是整数（%r）" % (vulns,)
        if high > 0:
            items = []
            raw = data.get("vulnerabilities") if isinstance(data, dict) else {}
            if isinstance(raw, dict):
                for name, info in sorted(raw.items()):
                    if isinstance(info, dict) and info.get("severity") in HIGH_SEVERITIES:
                        items.append("%s[%s]" % (name, info.get("severity")))
            detail = "、".join(items) if items else "（有 high/critical 但未点名到包）"
            return 1, ("NPM_AUDIT=FAIL high/critical=%d（%s）—— 请升级 lock 依赖后用 "
                       "`npm audit --registry=%s` 复验" % (high, detail, DEFAULT_REGISTRY))
        if rc not in (0, 1):
            return 1, "NPM_AUDIT=FAIL 判据失效：报告有 metadata 但 npm 退出码=%r" % (rc,)
        return 0, ("NPM_AUDIT=EXECUTED PASS（high=0 critical=0; moderate=%s low=%s）"
                   % (vulns.get("moderate", 0), vulns.get("low", 0)))
    # 没有 metadata：可能是网络/镜像错误、工具报错或输出损坏 —— 分开报。
    if data is not None:
        msg = ""
        if isinstance(data, dict):
            msg = str(data.get("message") or data.get("error") or "")
        if _looks_network_error(combined) or _looks_network_error(msg):
            return 2, "NPM_AUDIT=SKIPPED 网络/镜像不可用：%s" % (msg or combined.strip().splitlines()[-1:] or "")[:300]
    if _looks_network_error(combined):
        return 2, "NPM_AUDIT=SKIPPED 网络/镜像不可用：%s" % (combined.strip()[:300],)
    tail = "\n".join(combined.strip().splitlines()[-3:])
    return 1, ("NPM_AUDIT=FAIL 判据失效：npm 输出不是可识别的 audit JSON（不是网络形态，"
               "不得读成无漏洞）rc=%r 尾部=%s" % (rc, tail[:300]))


def audit(registry: str, *, invocation: tuple[list[str] | None, str] | None = None,
          runner=None, cwd: Path | None = None) -> tuple[int, str]:
    """执行一次 npm audit 并判定；参数可注入（供 --selftest 使用）。"""
    if invocation is None:
        invocation = resolve_invocation()
    cmd, why = invocation
    if not cmd:
        return 2, "NPM_AUDIT=SKIPPED 环境缺失：%s" % why
    argv = list(cmd) + ["audit", "--json", "--audit-level=high", "--registry=%s" % registry]
    if runner is None:
        def runner(a, c, t):
            proc = subprocess.run(a, cwd=str(c), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=t)
            return proc.returncode, proc.stdout or "", proc.stderr or ""
    try:
        rc, out, err = runner(argv, cwd or FRONTEND, 120)
    except subprocess.TimeoutExpired:
        return 2, "NPM_AUDIT=SKIPPED npm audit 超时（120s，网络不可用）"
    except OSError as exc:
        return 2, "NPM_AUDIT=SKIPPED 无法执行 npm：%r" % (exc,)
    return judge(rc, out, err)


def _selftest() -> int:
    """判别力自检：判据的每种输入形态必须得到预期结论（纯内存，不联网）。"""
    clean = json.dumps({"metadata": {"vulnerabilities": {
        "info": 0, "low": 0, "moderate": 0, "high": 0, "critical": 0, "total": 0}},
        "vulnerabilities": {}})
    moderate = json.dumps({"metadata": {"vulnerabilities": {
        "info": 0, "low": 0, "moderate": 2, "high": 0, "critical": 0, "total": 2}},
        "vulnerabilities": {"a": {"severity": "moderate"}}})
    high_json = json.dumps({"metadata": {"vulnerabilities": {
        "info": 0, "low": 0, "moderate": 0, "high": 1, "critical": 0, "total": 1}},
        "vulnerabilities": {"zod": {"severity": "high"}}})
    crit_json = json.dumps({"metadata": {"vulnerabilities": {
        "info": 0, "low": 0, "moderate": 0, "high": 0, "critical": 1, "total": 1}},
        "vulnerabilities": {"cross-spawn": {"severity": "critical"}}})
    mirror_404 = json.dumps({"message": "404 Not Found - POST https://registry.npmmirror.com/"
                                         "-/npm/v1/security/advisories/bulk - [NOT_IMPLEMENTED]",
                             "statusCode": 404})
    cases = [
        ("clean", 0, clean, "", 0, None),
        ("moderate-only", 0, moderate, "", 0, None),
        ("high", 1, high_json, "", 1, "zod[high]"),
        ("critical", 1, crit_json, "", 1, "cross-spawn[critical]"),
        ("rc-lies-zero", 0, high_json, "", 1, "zod[high]"),
        ("network-stderr", 1, "", "npm error code EAI_AGAIN\nnpm error network request failed", 2, None),
        ("mirror-404", 1, mirror_404, "", 2, None),
        ("garbage", 1, "not json at all", "", 1, "判据失效"),
        ("empty", 1, "", "", 1, "判据失效"),
        ("bad-count", 0, json.dumps({"metadata": {"vulnerabilities": {"high": "x"}}}), "", 1, "判据失效"),
    ]
    bad = []
    for name, rc, out, err, want, token in cases:
        got, msg = judge(rc, out, err)
        if got != want or (token and token not in msg):
            bad.append("%s: got=(%d, %r) want=(%d, %r)" % (name, got, msg[:120], want, token))
    # 工具缺失 → SKIP(2)（不是通过，也不是判据失效）
    got, msg = audit(DEFAULT_REGISTRY, invocation=(None, "no npm"), runner=None)
    if got != 2 or "SKIPPED" not in msg:
        bad.append("missing-npm: got=(%d, %r)" % (got, msg))
    # 注入 runner 干净报告 → PASS(0)（证明 runner 接线通）
    got, msg = audit(DEFAULT_REGISTRY, invocation=(["npm"], "npm"), runner=lambda a, c, t: (0, clean, ""))
    if got != 0 or "EXECUTED PASS" not in msg:
        bad.append("injected-runner: got=(%d, %r)" % (got, msg))
    # 注入 runner 断网 → SKIP(2)（网络错误不当失败、也不当通过）
    got, msg = audit(DEFAULT_REGISTRY, invocation=(["npm"], "npm"),
                     runner=lambda a, c, t: (1, "", "npm error code ECONNREFUSED"))
    if got != 2 or "SKIPPED" not in msg:
        bad.append("injected-network: got=(%d, %r)" % (got, msg))
    total = len(cases) + 3
    if bad:
        for b in bad:
            print("  FAIL", b)
        print("npm_audit selftest: %d/%d FAIL" % (total - len(bad), total))
        return 1
    print("npm_audit selftest: %d/%d PASS" % (total, total))
    return 0


def main(argv: list[str] | None = None) -> int:
    """命令行入口：--selftest 只跑自检；否则执行真实 npm audit。"""
    ap = argparse.ArgumentParser(description="前端依赖漏洞扫描（npm audit，high/critical 阻断）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（不联网）")
    ap.add_argument("--registry", default=os.environ.get("NPM_AUDIT_REGISTRY", DEFAULT_REGISTRY),
                    help="npm registry（默认 %s）" % DEFAULT_REGISTRY)
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    rc, msg = audit(args.registry)
    print(msg)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
