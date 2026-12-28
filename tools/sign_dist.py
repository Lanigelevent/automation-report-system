# -*- coding: utf-8 -*-
"""发布产物代码签名（W1-1 · 内部 CA）：签 exe + 安装器，**验签不过即失败**。

为什么独立成脚本（而不是写在 ``ci.yml`` 的 shell 里）
----------------------------------------------------
* 本地发版与 CI 必须跑**同一份**逻辑（本仓头号禁忌：同一语义两处实现）；
* fail-closed 要在代码里可测：没产物 / 没证书 / 没密码 / signtool 缺失 /
  验签失败 / 指纹不符 ⇒ 各自有明确的退出码与消息；
* 旧签名步有两处**静默假绿**（W1-1 实测，见 records/archive-2026-12-03-doc-restructure/签名与根证书部署.md §四）：
  它挂在干净 clone 的 gate-static 上（没有 ``dist/*.exe`` ⇒ for 循环跑 0 次
  仍然 rc=0），且 ``SIGN_CERT_BASE64`` / ``SIGN_CERT_PASSWORD`` **从未从
  secrets 接线**（即使开了 ``SIGN_ENABLED=true`` 也只会"成功签 0 个文件"）。

签名与验签的语义（为什么 ``/pa`` 在未受信机器上必失败）
------------------------------------------------------
内部 CA 的证书链只有在**装了根证书**的机器上才能通过 ``signtool verify /pa``
（否则 **0x800B010A** = 证书链无法上溯到受信任根）。这是方案 C 的**部署前置**，
不是本脚本的缺陷：

* 生产 / CI：``/pa`` 必须通过 ⇒ 未部署根证书即**失败**（fail-closed）；
* 本地冒烟：``--allow-untrusted-root`` 显式放行**信任门槛**，但**仍要求结构校验**
  （签名存在 + 主体/指纹可读回），并把 ``trustVerified=false`` 写进报告 ——
  **绝不**把"没验"说成"验过"。CI 永不使用该开关。

安全边界
--------
* 密码只从环境变量读（默认 ``SIGN_CERT_PASSWORD``），**不落 argv**；PFX 可经
  ``--cert-b64-env`` 从 secrets 解码到进程临时文件，结束后删除；
* 只签 ``.exe``（产品 exe + 安装器）；显式传非 exe 会被拒绝（``--allow-non-exe``
  是逃生口，并打警告）；
* 时间戳默认开启（RFC3161）—— 证书到期后旧安装包的签名仍然有效；关掉必须
  显式 ``--no-timestamp`` 并承担后果。

用法
----
::

    # 本地发版（证书文件 + 环境变量密码）
    py -3 tools/sign_dist.py --cert C:/signing/signing.pfx
    # CI（PFX 走 base64 secret；密码走 secret）
    py -3 tools/sign_dist.py --cert-b64-env SIGN_CERT_BASE64
    # 只核对（不重签）
    py -3 tools/sign_dist.py --verify-only

退出码：0 = 全部签名且验签通过；1 = 任一失败（含指纹不符 / 验签不过）；
2 = 显式 SKIP（没有待签产物 —— 不是"通过"）。
"""
from __future__ import annotations

import argparse
import base64
import glob as _glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_HERE)

# 【2026-10-31 · W1-2】**Authenticode 读回/指纹归一化的单一实现**在
# ``src/monitor_tool/utils/authenticode.py``：客户机侧（更新包校验）也要回答
# 同一个问题，两处各写一份 PowerShell 脚本必然漂移（本仓头号禁忌）。
# 构建机跑本脚本时仓库就在旁边 ⇒ 直接导入；缺 src 属于异常检出，明确报错。
_SRC_DIR = os.path.join(_REPO_ROOT, "src")
if os.path.isdir(_SRC_DIR) and _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
from monitor_tool.utils import authenticode as _authenticode_mod  # noqa: E402

#: 默认待签产物：产品 exe + 安装器都在 dist/ 下（安装器文件名带版本号）。
DEFAULT_PATTERNS = ("dist/*.exe",)

#: RFC3161 时间戳服务。用 HTTP 会被 signtool 拒绝（RFC3161 要求 HTTP/HTTPS
#: 均可，但多数 CA 只保 HTTP 的兼容性；DigiCert 两端口都提供）。
DEFAULT_TIMESTAMP_URL = "http://timestamp.digicert.com"

#: SDK 里 signtool 的常见位置（PATH 上没有时兜底；取版本号最大的一份）。
_SDK_GLOBS = (
    r"C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe",
    r"C:\Program Files (x86)\Windows Kits\10\bin\*\x86\signtool.exe",
)

_EXE_SUFFIX = ".exe"

#: Authenticode 结构读回（PowerShell）。**实现在单一源**
#: ``monitor_tool.utils.authenticode``；此处保留别名只为兼容既有导入/排障习惯。
_PS_READ = _authenticode_mod.PS_READ


class SignError(RuntimeError):
    """可预期的签名失败（凭据缺失 / 工具缺失 / 签名或验签失败 / 指纹不符）。"""


def sha256_file(path: str) -> str:
    """流式计算文件 SHA256（签名后产物指纹，发布说明/SHA256SUMS 用）。"""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_thumbprint(value: str) -> str:
    """指纹归一化（**单一实现**在 ``monitor_tool.utils.authenticode``）。"""
    return _authenticode_mod.normalize_thumbprint(value)


def discover_signtool(explicit: str | None = None) -> str | None:
    """定位 signtool：显式路径 → 环境变量 → PATH → Windows SDK（取最高版本）。"""
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = os.environ.get("SIGNTOOL") or os.environ.get("SIGNTOOL_PATH")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("signtool") or shutil.which("signtool.exe")
    if found:
        return found
    candidates: list[str] = []
    for pattern in _SDK_GLOBS:
        candidates.extend(p for p in _glob.glob(pattern) if os.path.isfile(p))
    if not candidates:
        return None

    def _ver(path: str) -> tuple[int, ...]:
        """从 ``...\\10.0.22621.0\\x64\\signtool.exe`` 抽版本号并转成可比较元组。"""
        m = re.search(r"\\bin\\(\d+(?:\.\d+)+)\\", path)
        return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)

    return max(candidates, key=_ver)


def resolve_files(patterns: list[str], *, root: str = _REPO_ROOT) -> tuple[list[str], list[str]]:
    """展开待签文件并分类：返回 ``(exe 列表, 被拒的非 exe 列表)``。

    相对模式一律按**仓库根**解析（脚本可从任意 cwd 调用）；显式绝对路径照用。
    去重并排序（同一文件被两个模式命中只签一次）。
    """
    exes: list[str] = []
    rejected: list[str] = []
    for pattern in patterns:
        pat = pattern if os.path.isabs(pattern) else os.path.join(root, pattern)
        for path in sorted(_glob.glob(pat)):
            if not os.path.isfile(path):
                continue
            target = exes if path.lower().endswith(_EXE_SUFFIX) else rejected
            if path not in target:
                target.append(path)
    exes.sort()
    rejected.sort()
    return exes, rejected


def decode_cert_b64(value: str, dest_dir: str) -> str:
    """把 base64 的 PFX 解码到 ``dest_dir`` 下的临时文件，返回路径。

    只做解码与**最小合法性检查**（非空、以 PKCS#12 的 DER 头 0x30 起）。
    非法 base64 / 空值 / 非 PFX ⇒ :class:`SignError`（不静默用空文件去签）。
    """
    raw = (value or "").strip()
    if not raw:
        raise SignError("证书 base64 为空 —— 拒绝静默跳过签名")
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception as exc:  # noqa: BLE001 — 任何解码失败都同样处理
        raise SignError("证书 base64 无法解码：%s" % exc) from exc
    if not data:
        raise SignError("证书 base64 解码后为空")
    if data[0] != 0x30:
        raise SignError("证书 base64 解码后不是 DER/PFX（首字节 0x%02X）" % data[0])
    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.join(dest_dir, "signing.pfx")
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def _run_signtool(signtool: str, args: list[str]) -> subprocess.CompletedProcess:
    """执行 signtool 并捕获输出（**可注入**：测试用替身验证调参/失败路径）。"""
    return subprocess.run(
        [signtool, *args],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )


def _authenticode(path: str) -> dict[str, Any] | None:
    """读回 Authenticode 结构信息（**单一实现**在 ``monitor_tool.utils.authenticode``）。

    ``None`` 与"没签名"是两件事：前者是**无法判定**（PowerShell 不可用/输出
    不是 JSON），调用方必须按失败处理，不得当成"没有签名"或"通过"。
    保留本函数名是因为 ``tests/test_signing.py`` 以它为注入点（替身替换读回层）。
    """
    return _authenticode_mod.read_signature(path)


def _cert_in_store(thumbprint: str) -> bool:
    """当前身份的证书库里有没有这枚**可用**的签名证书（按 SHA1 指纹点名查）。

    为什么要问这个（§179 A-8 · 维护者已拍板「现在改」）：`signtool` 支持
    ``/sha1 <指纹>``——私钥在库里、由 ACL 决定谁能用 ⇒ **命令行里根本不出现口令**；
    而 ``/f <pfx> /p <口令>`` 形态会把口令留在子进程 argv 里，本机任意进程读
    ``Win32_Process.CommandLine`` 就能拿到（与 `web/desktop_shell.py` 为 API token
    修掉的是同一个攻击面）。

    只读、无副作用；指纹必须是 40 位十六进制（**不拼进命令**：不合法就直接 False，
    免得给 PowerShell 递参数 ⇒ 这也是本仓对"外部命令只吃固定 argv"的一致口径）。
    """
    if len(thumbprint) != 40 or any(c not in "0123456789ABCDEF" for c in thumbprint):
        return False
    ps = ("$ErrorActionPreference='SilentlyContinue';"
          "$c=Get-ChildItem Cert:\\CurrentUser\\My | "
          "Where-Object { $_.Thumbprint -eq '%s' }; "
          "if ($c) { 'YES' } else { 'NO' }" % thumbprint)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace")
    except Exception:       # noqa: BLE001 - 探不到就当"不在库里"，走可工作的降级形态
        return False
    return (r.stdout or "").strip().endswith("YES")


def _sign_one(signtool: str, cert: str, password: str, path: str,
              timestamp_url: str | None, sha1: str | None = None) -> None:
    """签一个文件：失败（rc≠0）即抛 :class:`SignError`，带 signtool 输出。

    两种凭据形态（§179 A-8）：
    * **库里形态**（`sha1` 非空，优先）：``sign /sha1 <指纹> /fd SHA256`` ⇒ argv 里没有口令；
    * **降级形态**（库里没有这枚证书，例如 runner 以另一身份跑）：保持 ``/f <pfx> /p <口令>``，
      但调用方必须打出 ``SIGN_CRED_FORM=ARGV`` ——**降级要可见**，不能悄悄用回旧形态，
      否则下一次没人会记得这里还欠一笔。
    """
    if sha1:
        args = ["sign", "/sha1", sha1, "/fd", "SHA256"]
    else:
        args = ["sign", "/f", cert, "/p", password, "/fd", "SHA256"]
    if timestamp_url:
        args += ["/tr", timestamp_url, "/td", "SHA256"]
    args.append(path)
    cp = _run_signtool(signtool, args)
    if cp.returncode != 0:
        raise SignError("签名失败（rc=%d）：%s\n%s"
                        % (cp.returncode, os.path.basename(path),
                           (cp.stdout or "").strip()))


def _verify_one(signtool: str, path: str) -> tuple[bool, str]:
    """``signtool verify /pa``：返回 ``(是否通过, 输出尾巴)``（不抛异常）。"""
    cp = _run_signtool(signtool, ["verify", "/pa", "/v", path])
    tail = "\n".join((cp.stdout or "").strip().splitlines()[-6:])
    return cp.returncode == 0, tail


def process(files: list[str], *, signtool: str, cert: str | None, password: str | None,
            timestamp_url: str | None, verify_only: bool,
            expect_thumbprint: str, allow_untrusted: bool,
            report_path: str | None, keystore: bool | None = None) -> int:
    """逐个签名 + 验签 + 结构读回；返回 0/1，并把逐文件证据写入报告。

    **聚合失败**：单个文件失败不立刻中止 —— 把所有失败都打出来再统一 rc=1
    （否则一次只能看到一个错误，发版现场要反复重跑）。

    `keystore=None` ⇒ **自动判**：当前身份的证书库里有这枚指纹就走 `/sha1`（口令不进 argv），
    否则退回 `/f + /p` 并打出 `SIGN_CRED_FORM=ARGV`。显式传 True/False 只用于测试与演练。
    """
    expected = normalize_thumbprint(expect_thumbprint)
    if keystore is None:
        keystore = bool(expected) and _cert_in_store(expected)
    cred_form = "KEYSTORE" if (keystore and expected) else "ARGV"
    if not verify_only:
        print("SIGN_CRED_FORM=%s（%s）" % (
            cred_form,
            "私钥在 CurrentUser\\My ⇒ 命令行不含口令" if cred_form == "KEYSTORE" else
            "降级：证书不在当前身份的库 ⇒ 口令进 argv（TODO A-8；"
            "runner 以另一身份跑时属预期，见陷阱 A19）"))
    failures: list[str] = []
    records: list[dict[str, Any]] = []
    trust_verified = True
    signer_meta: dict[str, str] = {}

    for path in files:
        name = os.path.basename(path)
        rec: dict[str, Any] = {"file": path, "name": name}
        try:
            if not verify_only:
                if (not cert or password is None) and cred_form != "KEYSTORE":
                    raise SignError("内部错误：签名模式缺少证书/密码（调用方未做前置检查）")
                # 库里形态（§179 A-8 的正解）：argv 只有 `/sha1 <指纹>` ⇒ **口令压根不进命令行**；
                # 降级形态才回落到 `/f + /p`，且上面已经大声打过 SIGN_CRED_FORM=ARGV。
                _sign_one(signtool, cert or "", password or "", path, timestamp_url,
                          sha1=expected if cred_form == "KEYSTORE" else None)
            ok, tail = _verify_one(signtool, path)
            rec["trustVerified"] = ok
            if not ok:
                if not allow_untrusted:
                    trust_verified = False
                    raise SignError(
                        "验签未通过（signtool verify /pa）：%s\n%s\n"
                        "内部 CA 需要先在**本机/runner** 部署根证书：\n"
                        "  powershell -ExecutionPolicy Bypass -File tools\\install_internal_ca.ps1 -CertPath <ca.cer>\n"
                        "若这是本地冒烟且你清楚风险，可显式 --allow-untrusted-root（CI 禁用）。"
                        % (name, tail))
                trust_verified = False
                print("! [WARN] %s 结构已签，但根证书未受信（0x800B010A）—— "
                      "本次仅本地冒烟，报告记 trustVerified=false" % name)
            info = _authenticode(path)
            if info is None:
                raise SignError("无法读回签名结构（PowerShell 不可用或输出不可解析）：%s" % name)
            if not info.get("Present"):
                raise SignError("签名结构缺失（文件里读不到 SignerCertificate）：%s" % name)
            thumb = normalize_thumbprint(str(info.get("Thumbprint") or ""))
            rec["signerSubject"] = info.get("Subject") or ""
            rec["signerThumbprint"] = thumb
            rec["status"] = info.get("Status") or ""
            if not thumb:
                raise SignError("读回不到签名证书指纹：%s" % name)
            if expected and thumb != expected:
                raise SignError(
                    "签名指纹不符：期望 %s，实际 %s（%s）\n"
                    "—— 用了错误的 PFX；拒绝把「不是这把证书」的产物发出去。"
                    % (expected, thumb, name))
            signer_meta.setdefault("subject", rec["signerSubject"])
            signer_meta.setdefault("thumbprint", thumb)
            rec["sha256"] = sha256_file(path)
            rec["ok"] = True
            print("%s %s sha256=%s thumbprint=%s"
                  % ("VERIFIED" if verify_only else "SIGNED",
                     name, rec["sha256"], thumb))
        except SignError as exc:
            rec["ok"] = False
            rec["error"] = str(exc)
            failures.append("%s: %s" % (name, exc))
            print("✗ %s" % failures[-1], file=sys.stderr)
        records.append(rec)

    report = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "signtool": signtool,
        "mode": "verify-only" if verify_only else "sign",
        "timestampUrl": timestamp_url,
        "allowUntrustedRoot": bool(allow_untrusted),
        "trustVerified": trust_verified and bool(records) and all(r.get("trustVerified") for r in records),
        "expectedThumbprint": expected,
        # 凭据形态留痕（§179 A-8）：KEYSTORE = argv 不含口令；ARGV = 降级（须看得见）
        "credForm": cred_form,
        "signer": signer_meta,
        "files": records,
    }
    if report_path:
        parent = os.path.dirname(os.path.abspath(report_path))
        os.makedirs(parent, exist_ok=True)
        tmp = report_path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(tmp, report_path)
        print("REPORT %s" % report_path)

    if failures:
        print("SIGN_RESULT=FAIL（%d/%d 失败）" % (len(failures), len(files)), file=sys.stderr)
        return 1
    print("SIGN_RESULT=PASS（%d 个文件；trustVerified=%s）"
          % (len(files), "true" if report["trustVerified"] else "false"))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：解析参数 → 前置检查（fail-closed）→ 签名/验签 → 报告。"""
    ap = argparse.ArgumentParser(description="发布产物代码签名（W1-1 · 内部 CA）")
    ap.add_argument("--files", nargs="*", default=None,
                    help="待签文件/通配（默认 dist/*.exe，相对仓库根）")
    ap.add_argument("--cert", default=os.environ.get("SIGN_CERT_FILE") or None,
                    help="PFX 文件路径（也可用环境变量 SIGN_CERT_FILE）")
    ap.add_argument("--cert-b64-env", default=None,
                    help="从该环境变量读 base64 PFX（CI：SIGN_CERT_BASE64）")
    ap.add_argument("--password-env", default="SIGN_CERT_PASSWORD",
                    help="PFX 密码所在环境变量名（默认 SIGN_CERT_PASSWORD；绝不落 argv）")
    ap.add_argument("--signtool", default=None, help="signtool.exe 路径（默认自动定位）")
    ap.add_argument("--timestamp-url", default=DEFAULT_TIMESTAMP_URL,
                    help="RFC3161 时间戳服务（默认 %s）" % DEFAULT_TIMESTAMP_URL)
    ap.add_argument("--no-timestamp", action="store_true",
                    help="不加时间戳（**证书到期后旧签名失效**；默认禁止）")
    ap.add_argument("--expect-thumbprint", default=os.environ.get("SIGN_EXPECT_THUMBPRINT") or "",
                    help="期望的签名证书 SHA1 指纹（防用错 PFX；也可用 SIGN_EXPECT_THUMBPRINT）")
    ap.add_argument("--allow-untrusted-root", action="store_true",
                    help="本地冒烟：放行 /pa 信任门槛（仍要求结构校验；CI 禁用）")
    ap.add_argument("--verify-only", action="store_true", help="只验签，不重签")
    ap.add_argument("--allow-non-exe", action="store_true",
                    help="允许签非 .exe（默认拒绝：数据文件不该签）")
    ap.add_argument("--report", default=os.path.join("logs", "sign_report.json"),
                    help="证据报告 JSON（默认 logs/sign_report.json；空串=不写）")
    ap.add_argument("--dry-run", action="store_true", help="只打印解析结果，不签名")
    args = ap.parse_args(argv)

    patterns = args.files if args.files else list(DEFAULT_PATTERNS)
    files, rejected = resolve_files(patterns)
    if rejected and not args.allow_non_exe:
        print("✗ 拒绝签名非 .exe 文件（数据文件不该签；确需请显式 --allow-non-exe）：\n  %s"
              % "\n  ".join(rejected), file=sys.stderr)
        return 1
    if rejected:
        print("! [WARN] 将签名非 .exe 文件（--allow-non-exe 显式开启）：%s"
              % "、".join(os.path.basename(p) for p in rejected), file=sys.stderr)
        files = sorted(files + rejected)

    signtool = discover_signtool(args.signtool)
    timestamp_url = None if args.no_timestamp else (args.timestamp_url or None)
    if args.no_timestamp:
        print("! [WARN] 未启用时间戳：签名将在证书到期后失效（发布产物不推荐）", file=sys.stderr)

    print("signtool  : %s" % (signtool or "（未找到）"))
    print("产物      : %d 个" % len(files))
    for path in files:
        print("  - %s" % path)
    if args.dry_run:
        return 0 if files else 2
    if not files:
        print("SIGN_RESULT=SKIPPED（没有待签产物 —— 显式 SKIP，不是通过）", file=sys.stderr)
        return 2
    if not signtool:
        print("✗ 找不到 signtool.exe（安装 Windows SDK 或经 --signtool / SIGNTOOL 指定）",
              file=sys.stderr)
        return 1

    cert_path = args.cert
    temp_dir: str | None = None
    keystore_preflight = False        # 只在非 verify_only 分支里被真正判定（mypy 也要这条路径）
    # 【2026-12-02 · T6】库里形态（`/sha1 <指纹>`）**只探测一次**：入口校验与 process() 必须
    #   拿到同一个答案（两次问库可能给两个答案，§192 的注释已写明这一点）。
    tp_pre = normalize_thumbprint(args.expect_thumbprint)
    in_store_pre = bool(tp_pre) and _cert_in_store(tp_pre)
    try:
        if not args.verify_only:
            if args.cert_b64_env:
                value = os.environ.get(args.cert_b64_env, "")
                if not value:
                    print("✗ %s 为空 —— 拒绝静默跳过签名" % args.cert_b64_env, file=sys.stderr)
                    return 1
                temp_dir = tempfile.mkdtemp(prefix="w11_sign_")
                cert_path = decode_cert_b64(value, temp_dir)
                print("证书      : 从 %s 解码到临时 PFX（结束即删）" % args.cert_b64_env)
            else:
                # 【2026-12-02 · T6】库里形态本就不需要 PFX 文件：私钥由 ACL 保护、
                #   命令行里只有 `/sha1 <指纹>`（§179 A-8 的正解形态）。原写法在入口强制
                #   "三选一"，把这条正解一起拦掉了 —— 而证书私钥可能**标记为不可导出**
                #   （实测 `certutil -exportPFX` ⇒ NTE_BAD_KEY_STATE 0x8009000b）⇒
                #   PFX 根本造不出来 ⇒ 整条签名链走不通、T6 债长期挂着。
                # ⚠ 语义**一格没放宽**：库里没有这枚证书、又没给 PFX ⇒ 照旧判红（见下）。
                if not cert_path and not in_store_pre:
                    print("✗ 未提供证书：--cert / SIGN_CERT_FILE / --cert-b64-env 三选一"
                          "（或 --expect-thumbprint 指向当前身份证书库里那枚可用证书）",
                          file=sys.stderr)
                    return 1
                if cert_path and not os.path.isfile(cert_path):
                    print("✗ 证书文件不存在：%s" % cert_path, file=sys.stderr)
                    return 1
            # 【§192 · A-8 第三格】库里形态本就不需要口令 ⇒ 前置检查**先问库**。
            # 原写法把"口令非空"放在凭证形态判定之前，于是私钥明明已在 CurrentUser\My，
            # 不设 SIGN_CERT_PASSWORD 仍旧 rc=1 —— 代价是每次本地签名都要先把口令读进环境
            # （多一次暴露），而这道闸门拦的风险（空密码签名）在库里形态里根本不存在。
            # ⚠ 「拒用空密码」这格语义**一格没放宽**：库里没有这枚证书时照旧判红。
            keystore_preflight = in_store_pre
            if not os.environ.get(args.password_env) and not keystore_preflight:
                print("✗ 环境变量 %s 为空 —— 拒绝用空密码签名"
                      "（且当前身份的库里没有这枚证书 ⇒ 只能走 /f + /p）" % args.password_env,
                      file=sys.stderr)
                return 1
        return process(
            files, signtool=signtool, cert=cert_path,
            password=os.environ.get(args.password_env) if not args.verify_only else None,
            # 单源：入口已经问过库 ⇒ 把结论带下去，别让 process() 再问一次（两次探测可能给两个答案）
            keystore=(keystore_preflight if not args.verify_only else None),
            timestamp_url=timestamp_url, verify_only=args.verify_only,
            expect_thumbprint=args.expect_thumbprint,
            allow_untrusted=args.allow_untrusted_root,
            report_path=(args.report or None),
        )
    except SignError as exc:
        print("✗ %s" % exc, file=sys.stderr)
        return 1
    finally:
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
