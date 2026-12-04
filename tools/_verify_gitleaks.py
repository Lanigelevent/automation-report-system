# -*- coding: utf-8 -*-
"""密钥扫描补盲层：用 gitleaks 扫**未推送提交**（路线图 S7 / 手册 T08 / §372）。

为什么需要
----------
`tools/_verify_secret_baseline.py` 用的是 detect-secrets 基线，而两个通用高熵插件被显式
关掉 ⇒ "无具名格式的不透明随机串"不在它的能力内。gitleaks 的 `generic-api-key` 熵规则
正好补这一面，与本仓"零许可费 / 完全离线"约束相容。

三条硬口径
----------
1. **工具缺失 = SKIP(2)**，不是 PASS、也不是 FAIL：经 `_bootstrap_external_tools.ensure()`
   现取；任何哈希不符都拒用（见该模块）。
2. **只扫新提交**：`git --log-opts="origin/master..HEAD"`，与 pre-commit 的 staged 用法
   互补；重跑不重复报旧账。
3. **误报不靠放宽判据**：真命中要写进 `.gitleaksignore` 并附理由（与 `.secrets.baseline`
   同口径），不许改阈值让它悄悄消失。

退出码：0 = 无泄漏；1 = 有泄漏 / 工具调用失败；2 = 工具未就绪（未核查）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import _bootstrap_external_tools as boot  # noqa: E402

DEFAULT_RANGE = "origin/master..HEAD"
Runner = Callable[[str, list[str]], tuple[int, str]]


def judge(rc: int, payload: str) -> list[str]:
    """把 gitleaks 的退出码 + JSON 报告翻成人话判红项（与真实调用解耦，便于自检）。"""
    if rc == 0:
        return []
    if rc not in (1,):
        return ["gitleaks 调用失败（rc=%d）⇒ 本次**未核查**，不是通过：%s"
                % (rc, payload[:300])]
    try:
        findings = json.loads(payload or "[]")
    except ValueError:
        return ["gitleaks 报 rc=1 但报告不是 JSON ⇒ 不能当成干净：%s" % payload[:300]]
    if not isinstance(findings, list):
        return ["gitleaks 报告形状不对（%s），拒绝解读为通过" % type(findings).__name__]
    out = []
    for f in findings[:20]:
        out.append("泄漏：规则=%s 文件=%s:%s（提交 %s）"
                   % (f.get("RuleID") or "?", f.get("File") or "?",
                      f.get("StartLine"), str(f.get("Commit") or "")[:12]))
    if len(findings) > 20:
        out.append("……另有 %d 条未列全" % (len(findings) - 20))
    return out or ["gitleaks rc=1 却给不出条目 ⇒ 拒绝解读为通过"]


def run_scan(exe: str, log_range: str = DEFAULT_RANGE,
             runner: Runner | None = None) -> tuple[int, str]:
    """真跑 gitleaks；报告落临时目录，绝不污染 `logs/` 的凭据链文件。"""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="gitleaks_") as td:
        report = str(Path(td) / "report.json")
        argv = [exe, "git", "--log-opts=" + log_range, "--redact", "--no-banner",
                "--report-format", "json", "--report-path", report, "."]
        if runner is not None:
            rc, payload = runner(exe, argv)
        else:
            proc = subprocess.run(argv, cwd=str(ROOT), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=600)
            rc = proc.returncode
            payload = Path(report).read_text(encoding="utf-8") if Path(report).is_file() else ""
            if rc > 1:
                payload = (payload + "\n" + (proc.stderr or ""))[-1000:]
        return rc, payload


def verify(log_range: str = DEFAULT_RANGE, runner: Runner | None = None
           ) -> tuple[int, list[str], str]:
    """三态判定：``(rc, 判红项, 说明)``；工具没就绪一律 rc=2。"""
    st = boot.ensure("gitleaks")
    if st["state"] != "READY":
        return 2, [], "gitleaks 未就绪：%s ⇒ 未核查（不是通过）；用 " \
               "`py -3 tools/_bootstrap_external_tools.py --apply --only gitleaks`" % st["reason"]
    rc, payload = run_scan(st["path"], log_range, runner=runner)
    bad = judge(rc, payload)
    return (1 if bad else 0), bad, "扫描范围 %s，工具 %s" % (log_range, st["path"])


def selftest() -> list[str]:
    """合成 rc/payload 跑真判定链：干净 / 泄漏 / 工具失败 / 形状不对 / 误报不放宽。"""
    bad: list[str] = []
    if judge(0, "[]"):
        bad.append("干净报告被判红（恒红）")
    hits = [{"RuleID": "generic-api-key", "File": "tests/demo.py", "StartLine": 7,
             "Commit": "deadbeef"}]
    if not judge(1, json.dumps(hits)):
        bad.append("注入一条泄漏未判红（判据恒绿）")
    for _payload in ("tool crashed", "[]"):
        _msgs = judge(2, _payload)
        if not any("调用失败" in m for m in _msgs):
            bad.append("rc=2（%r）没被归因成调用失败，会被当成 gitleaks 泄漏：%r"
                       % (_payload, _msgs))
    if not judge(1, "not-json"):
        bad.append("坏报告形状未判红（被当成空 findings）")
    if not judge(1, "[]"):
        bad.append("rc=1 空报告竟被解读为通过（工具报错被吞成干净）")
    # 注入 runner：verify 走的是同一条链（工具已在场时）——不写盘到真实 logs
    try:
        st = boot.status("gitleaks")
    except Exception:  # noqa: BLE001
        st = {"state": "MISSING"}
    if st["state"] == "READY":
        rc, reds, _ = verify(DEFAULT_RANGE, runner=lambda _exe, _argv: (1, json.dumps(hits)))
        if rc != 1 or not reds:
            bad.append("真工具在场时注入泄漏未判红：rc=%d reds=%r" % (rc, reds))
        rc0, reds0, _ = verify(DEFAULT_RANGE, runner=lambda _exe, _argv: (0, "[]"))
        if rc0 != 0 or reds0:
            bad.append("真工具在场时干净报告被判红：rc=%d reds=%r" % (rc0, reds0))
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="gitleaks 补盲扫描（未就绪显式 SKIP）")
    ap.add_argument("--range", default=DEFAULT_RANGE, help="git log 范围")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        problems = selftest()
        for p in problems:
            print("  FAIL " + p)
        print("----- 结果：%s -----" % ("FAIL" if problems else "PASS（判别力全过）"))
        return 1 if problems else 0
    rc, bad, note = verify(args.range)
    print("  " + note)
    for line in bad:
        print("  FAIL " + line)
    print("----- 结果：%s（rc=%d）-----" %
          ({0: "PASS", 1: "FAIL", 2: "SKIP 未核查"}[rc], rc))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
