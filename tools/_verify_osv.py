# -*- coding: utf-8 -*-
"""离线依赖漏洞扫描（路线图 S6 / 手册 T06 / §373）。

为什么需要
----------
路线图 S6 要"完全离线也能扫依赖漏洞，取数失败判红"。osv-scanner 2.7.1 的离线链路：
`scan source --offline --offline-vulnerabilities -L <requirements.txt>`，本地 DB 经
`OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY` 指向 `tools/bin/osv-scalibr/PyPI/all.zip`。

三条硬口径
----------
1. **工具 / DB 缺失 = SKIP(2)**，不是 PASS 也不是 FAIL：两者都经 `_bootstrap_external_tools.ensure()`
   现取并双哈希校验；没扫绝不冒充"扫过且干净"。
2. **输入形态**：osv-scanner 2.7.1 不认 pip-compile 的 `requirements.lock`（`--hash` 续行），
   也不认 CycloneDX SBOM 直传；必须先归一化成**标准 requirements.txt**（去注释、去 `--hash`
   续行、保留 `pkg==ver`）落到临时目录。归一化函数在自检里被证明"真包一行不少、注释一行不留"。
3. **判定**：rc=0 且 `results=[]` ⇒ PASS；rc=1 且有 packages[].groups ⇒ FAIL 逐条点名；
   rc>1 ⇒ FAIL 并归因"调用失败"（不许读成漏洞）；JSON 形状不对 ⇒ 拒解读为通过。

退出码：0 = 无漏洞；1 = 有漏洞 / 调用失败；2 = 工具或 DB 未就绪（未核查）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import _bootstrap_external_tools as boot  # noqa: E402

LOCK_REL = Path("requirements.lock")
# 注入判据用的真实漏洞：pillow 10.0.0 在 2026-11-20 的 PyPI 快照里有多条 PYSEC/CVE。
PROBE_PKG = "pillow"
PROBE_VER = "10.0.0"

# Runner 可注入：返回 (rc, json报告文本)；真调用与自检共用同一判定链。
Runner = Callable[[list[str], dict[str, str]], tuple[int, str]]


def normalize_lock(text: str) -> str:
    """pip-compile lock → 标准 requirements.txt（去注释、去 --hash 续行、保留 pkg==ver）。

    判别力在 selftest 里钉死：真实 lock 的 81 行一个不少，注释/--hash 一行不留。
    """
    out: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("--hash"):
            continue
        s = re.sub(r"\s*\\\s*$", "", s)   # 去掉行尾续行反斜杠
        if s:
            out.append(s)
    return "\n".join(out) + ("\n" if out else "")


def judge(rc: int, payload: str) -> list[str]:
    """把 osv-scanner 的 rc + JSON 报告翻成判红项（与真实调用解耦，便于自检）。"""
    if rc == 0:
        return []
    if rc not in (1,):
        return ["osv-scanner 调用失败（rc=%d）⇒ 本次**未核查**，不是通过：%s"
                % (rc, payload[:300])]
    try:
        data = json.loads(payload or "{}")
    except ValueError:
        return ["osv-scanner 报 rc=1 但报告不是 JSON ⇒ 不能当成干净：%s" % payload[:300]]
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return ["osv-scanner 报告形状不对（%s），拒绝解读为通过" % type(data).__name__]
    out: list[str] = []
    for r in data["results"]:
        for p in (r.get("packages") or []):
            pkg = p.get("package") or {}
            ids: list[str] = []
            for g in (p.get("groups") or []):
                ids.extend(g.get("ids") or [])
                ids.extend(g.get("aliases") or [])
            if ids:
                out.append("漏洞：%s==%s 命中 %s"
                           % (pkg.get("name") or "?", pkg.get("version") or "?",
                              "、".join(dict.fromkeys(ids))[:160]))
    if not out:
        # rc=1 但报告里找不到任何漏洞条目 ⇒ 工具报错被吞，绝不解读为通过
        out.append("osv-scanner rc=1 却给不出漏洞条目 ⇒ 拒绝解读为通过")
    return out[:20]


def run_scan(exe: str, req_file: str, cache_dir: str,
             runner: Runner | None = None) -> tuple[int, str]:
    """真跑离线扫描；DB 缓存目录经环境变量传入，报告只取 stdout（不写盘）。"""
    argv = [exe, "scan", "source", "--offline", "--offline-vulnerabilities",
            "-L", req_file, "-f", "json"]
    env = dict(os.environ)
    env["OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY"] = cache_dir
    if runner is not None:
        return runner(argv, env)
    proc = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300, env=env)
    payload = proc.stdout or ""
    if proc.returncode > 1:
        payload = (payload + "\n" + (proc.stderr or ""))[-1000:]
    return proc.returncode, payload


def verify(lock_path: str | Path | None = None, runner: Runner | None = None
           ) -> tuple[int, list[str], str]:
    """三态判定：``(rc, 判红项, 说明)``；工具或 DB 没就绪一律 rc=2。"""
    st_exe = boot.ensure("osv-scanner")
    st_db = boot.ensure("osv-db-pypi")
    if st_exe["state"] != "READY" or st_db["state"] != "READY":
        return 2, [], ("扫描工具/DB 未就绪：exe=%s db=%s ⇒ 未核查（不是通过）；用 "
                       "`py -3 tools/_bootstrap_external_tools.py --apply`"
                       % (st_exe["state"], st_db["state"]))
    lock = Path(lock_path) if lock_path else ROOT / LOCK_REL
    text = lock.read_text(encoding="utf-8")
    req = normalize_lock(text)
    if not req.strip():
        return 2, [], "锁文件归一化后一行依赖都没有 ⇒ 未核查（不是通过）"
    with tempfile.TemporaryDirectory(prefix="osv_scan_") as td:
        req_file = str(Path(td) / "requirements.txt")   # 文件名必须是 requirements.txt
        Path(req_file).write_text(req, encoding="utf-8")
        rc, payload = run_scan(st_exe["path"], req_file, str(boot.bin_dir()),
                               runner=runner)
    bad = judge(rc, payload)
    return (1 if bad else 0), bad, ("扫 %d 行依赖，DB %s"
                                    % (len(req.splitlines()), st_db["path"]))


def selftest() -> list[str]:
    """合成判定 + 真链路判别力：干净/漏洞/调用失败/形状不对/归一化不漏包/注入判红。"""
    bad: list[str] = []
    if judge(0, '{"results": []}'):
        bad.append("干净报告被判红（恒红）")
    vuln = {"results": [{"source": {"type": "lockfile"}, "packages": [{
        "package": {"name": PROBE_PKG, "version": PROBE_VER, "ecosystem": "PyPI"},
        "groups": [{"ids": ["PYSEC-2023-175"], "aliases": ["CVE-2023-4863"]}]}]}]}
    # ⚠ 必须断言判红项里**含具体漏洞 ID**，不能只断言"非空"：
    # 兜底分支「rc=1 却给不出条目」也返回非空，若只查非空，摘掉真正的漏洞判定
    # （`if ids:` → `if False`）后自检仍绿 —— §373 实测的假绿。
    vuln_msgs = judge(1, json.dumps(vuln))
    if not any("PYSEC-2023-175" in m or "CVE-2023-4863" in m for m in vuln_msgs):
        bad.append("注入真实漏洞未点名具体 ID（判据恒绿/被兜底掩盖）：%r" % vuln_msgs)
    for _payload in ("tool crashed", '{"results": []}'):
        _msgs = judge(2, _payload)
        if not any("调用失败" in m for m in _msgs):
            bad.append("rc=2（%r）没归因成调用失败，会被当成漏洞：%r" % (_payload, _msgs))
    if not judge(1, "not-json"):
        bad.append("坏报告形状未判红（被当成空结果）")
    if not judge(1, '{"results": []}'):
        bad.append("rc=1 空结果竟被解读为通过（工具报错被吞）")

    # 归一化判别力：真 lock 一行不少，注释/--hash 一行不留
    real_lock = (ROOT / LOCK_REL).read_text(encoding="utf-8")
    norm = normalize_lock(real_lock)
    lines = [x for x in norm.splitlines() if x]
    if len(lines) != 81:
        bad.append("归一化后依赖数 %d ≠ 81（漏包或混入注释）" % len(lines))
    if any(x.startswith("#") or x.startswith("--hash") or x.endswith("\\") for x in lines):
        bad.append("归一化后仍有注释/--hash/续行反斜杠")

    # 真工具 + 真 DB 在场时：走同一条链，注入真漏洞必须判红、干净报告必须绿。
    st_exe = boot.status("osv-scanner")
    st_db = boot.status("osv-db-pypi")
    if st_exe["state"] == "READY" and st_db["state"] == "READY":
        rc1, reds1, _ = verify(runner=lambda _argv, _env: (1, json.dumps(vuln)))
        if (rc1 != 1 or not any("PYSEC-2023-175" in m or "CVE-2023-4863" in m
                                for m in reds1)):
            bad.append("真工具在场时注入漏洞未点名具体 ID：rc=%d reds=%r" % (rc1, reds1))
        rc0, reds0, _ = verify(runner=lambda _argv, _env: (0, '{"results": []}'))
        if rc0 != 0 or reds0:
            bad.append("真工具在场时干净报告被判红：rc=%d reds=%r" % (rc0, reds0))
        # 端到端：用真 DB 扫一个注入 pillow==10.0.0 的临时 lock，必须 rc=1。
        with tempfile.TemporaryDirectory(prefix="osv_probe_") as td:
            probe = str(Path(td) / "requirements.txt")
            Path(probe).write_text("%s==%s\n" % (PROBE_PKG, PROBE_VER), encoding="utf-8")
            rc_e2e, payload_e2e = run_scan(st_exe["path"], probe, str(boot.bin_dir()))
            e2e_bad = judge(rc_e2e, payload_e2e)
            if (rc_e2e != 1 or not any(PROBE_PKG in m for m in e2e_bad)):
                bad.append("端到端注入 %s==%s 未点名包：rc=%d reds=%r"
                           % (PROBE_PKG, PROBE_VER, rc_e2e, e2e_bad))
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="离线依赖漏洞扫描（未就绪显式 SKIP）")
    ap.add_argument("--lock", help="指定 lock 文件（默认 requirements.lock）")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        problems = selftest()
        for p in problems:
            print("  FAIL " + p)
        print("----- 结果：%s -----" % ("FAIL" if problems else "PASS（判别力全过）"))
        return 1 if problems else 0
    rc, bad, note = verify(args.lock)
    print("  " + note)
    for line in bad:
        print("  FAIL " + line)
    print("----- 结果：%s（rc=%d）-----" %
          ({0: "PASS", 1: "FAIL", 2: "SKIP 未核查"}[rc], rc))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
