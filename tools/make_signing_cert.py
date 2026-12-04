# -*- coding: utf-8 -*-
"""内部 CA + 代码签名叶证书生成（W1-1 · 拍板方案 C：内部 CA 自签）。

为什么用 openssl 而不是 ``New-SelfSignedCertificate``
-----------------------------------------------------
* 跨机器一致：Git for Windows / CI runner 都自带 openssl；结果不依赖本机证书存储，
  也不要求管理员；
* 能分别生成「根 CA」与「叶证书」，并用 ``openssl verify`` 做**行为自检**
  （链验不过就 rc=1，而不是"看起来生成了"）；
* 生成 ≠ 授信：把根证书装进客户端信任库是**单独一步**（见
  ``tools/install_internal_ca.ps1``）。本工具**不碰**本机证书存储。

产物与保管（默认输出在仓库外 ``~/monitor-signing``）
----------------------------------------------------
==========================  ==================================================
``ca.key``                  根 CA 私钥 —— **离线保管**；泄漏 = 可伪造任意签名
``ca.cer``                  根 CA 自签证书 —— 发给客户端部署（公钥，可分发）
``signing.key`` / ``.cer``  叶证书（代码签名）私钥与证书
``signing.csr``             证书请求（留档，便于同一 CA 再签发）
``signing.pfx``             给 CI 用的签名文件（**密码保护**，密码只走 secrets）
==========================  ==================================================

**安全边界**（与本仓凭据纪律一致）：

* 产物目录若落在**仓库内**直接拒绝 —— 私钥绝不入库（``.gitignore`` 另有兜底）；
* 不打印密码；密码只从环境变量读（默认 ``SIGN_CERT_PASSWORD``），非交互环境
  缺失即 rc=1，不静默用空密码；
* 覆盖已有证书必须 ``--force``（默认拒绝，避免把在用的证书冲掉 —— 冲掉 CA
  意味着所有客户端要重新部署根证书）；
* 生成后打印 **SHA256 指纹**：叶证书指纹进发布说明；CA 指纹用于客户端核对。

有效期与轮换
------------
CA 默认 10 年、叶证书默认 3 年。叶证书到期前 60 天用**同一 CA** 重签新叶证书
（根不变 ⇒ 客户端无需重新部署）；只有 CA 私钥泄漏 / 公司主体变更才换根。

用法
----
::

    py -3 tools/make_signing_cert.py --out C:/Users/you/monitor-signing
    py -3 tools/make_signing_cert.py --check --out C:/Users/you/monitor-signing
    py -3 tools/make_signing_cert.py --selftest        # 抛掷证书 + 链校验（临时目录）

退出码：0 = 成功；1 = 失败（覆盖保护 / 链校验不过 / 参数错误）；
2 = 环境缺失（找不到 openssl）。
"""
from __future__ import annotations

import argparse
import getpass
import os
import shutil
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_HERE)

#: 传给 openssl 的临时密码环境变量名。用 ``env:`` 而不是 argv：
#: 命令行参数会出现在进程列表里（同机其它进程可读），环境变量不会。
_PASS_ENV = "MONITOR_SIGN_TMP_PASS"

#: 默认证书主体。CN 就是 Windows UAC「发布者」栏显示的名字；
#: 首次签发前可按公司要求用 ``--ca-subject`` / ``--leaf-subject`` 改。
DEFAULT_CA_SUBJECT = "/CN=MonitorTool Internal Root CA/O=MonitorTool"
DEFAULT_LEAF_SUBJECT = "/CN=MonitorTool Internal Code Signing/O=MonitorTool"

#: 叶证书扩展（代码签名）。``extendedKeyUsage=codeSigning`` 是 Authenticode
#: 能否用于签 exe 的关键 —— 少了它 signtool 会报 "certificate is not valid for
#: the requested usage"，且该报错在签名**之后**的验签步才出现，很难查。
_LEAF_EXT = """basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=critical,codeSigning
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
"""


class SigningCertError(RuntimeError):
    """生成/核对证书过程中的**可预期**失败（参数、覆盖保护、链校验）。"""


def find_openssl() -> str | None:
    """定位 openssl：PATH 优先，其次 Git for Windows 的常见安装位。"""
    found = shutil.which("openssl")
    if found:
        return found
    for cand in (
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files (x86)\Git\mingw64\bin\openssl.exe",
    ):
        if os.path.isfile(cand):
            return cand
    return None


def _run(openssl: str, args: list[str], *, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    """跑一条 openssl 命令（列表传参，绝不拼 shell 字符串）。"""
    env = None
    if env_extra:
        env = {**os.environ, **env_extra}
    return subprocess.run(
        [openssl, *args],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env,
    )


def _must(openssl: str, args: list[str], *, what: str,
          env_extra: dict | None = None) -> str:
    """执行且**必须成功**的 openssl 调用；失败时带上输出抛 SigningCertError。"""
    cp = _run(openssl, args, env_extra=env_extra)
    out = (cp.stdout or "").strip()
    if cp.returncode != 0:
        raise SigningCertError("%s 失败（rc=%d）：\n%s" % (what, cp.returncode, out))
    return out


def cert_info(openssl: str, path: str) -> dict[str, str]:
    """读证书的 subject / issuer / SHA256 指纹 / 有效期（只读，不校验链）。

    返回 ``{"subject","issuer","sha256","not_before","not_after"}``；
    解析不到的键为空串（不伪造值 —— 展示层会显式打「?」）。
    """
    out = _must(openssl, ["x509", "-in", path, "-noout", "-subject", "-issuer",
                          "-fingerprint", "-sha256", "-startdate", "-enddate"],
                what="读取证书 %s" % os.path.basename(path))
    info = {"subject": "", "issuer": "", "sha256": "",
            "not_before": "", "not_after": ""}
    for raw in out.splitlines():
        line = raw.strip()
        low = line.lower()
        if low.startswith("subject="):
            info["subject"] = line.split("=", 1)[1].strip()
        elif low.startswith("issuer="):
            info["issuer"] = line.split("=", 1)[1].strip()
        elif "fingerprint=" in low:
            info["sha256"] = line.split("=", 1)[1].strip()
        elif low.startswith("notbefore="):
            info["not_before"] = line.split("=", 1)[1].strip()
        elif low.startswith("notafter="):
            info["not_after"] = line.split("=", 1)[1].strip()
    return info


def _inside_repo(path: str) -> bool:
    """判断路径是否落在本仓库内（私有材料绝不允许入库，连误放也拒绝）。"""
    try:
        target = os.path.realpath(os.path.abspath(path))
        root = os.path.realpath(_REPO_ROOT)
        return os.path.commonpath([target, root]) == root
    except ValueError:  # 不同盘符 ⇒ 必然不在仓库内
        return False


def _targets(out_dir: str) -> dict[str, str]:
    """产物的绝对路径表（单一出处，避免文件名字面量散落）。"""
    return {
        "ca_key": os.path.join(out_dir, "ca.key"),
        "ca_cert": os.path.join(out_dir, "ca.cer"),
        "leaf_key": os.path.join(out_dir, "signing.key"),
        "leaf_csr": os.path.join(out_dir, "signing.csr"),
        "leaf_cert": os.path.join(out_dir, "signing.cer"),
        "leaf_pfx": os.path.join(out_dir, "signing.pfx"),
    }


def generate(out_dir: str, password: str, *, openssl: str | None = None,
             ca_subject: str = DEFAULT_CA_SUBJECT,
             leaf_subject: str = DEFAULT_LEAF_SUBJECT,
             days_ca: int = 3650, days_leaf: int = 1095,
             force: bool = False) -> dict:
    """生成根 CA + 代码签名叶证书 + 密码保护的 PFX，并做链校验行为自检。

    参数 ``password`` 只用于 PFX 导出（经环境变量传给 openssl，不落 argv）。
    返回 ``{"out_dir","paths","ca","leaf"}``（``ca``/``leaf`` 是 ``cert_info`` 视图）。

    失败语义：目录在仓库内 / 已有产物且未 ``--force`` / 任一 openssl 步失败 /
    链校验不通过 ⇒ 抛 :class:`SigningCertError`，**不会**留下"看起来成功"的半套。
    """
    if not password:
        raise SigningCertError("PFX 密码为空 —— 拒绝生成无密码的签名私钥包")
    out_abs = os.path.abspath(out_dir)
    if _inside_repo(out_abs):
        raise SigningCertError(
            "拒绝把签名材料生成到仓库内：%s\n"
            "私钥绝不入库（.gitignore 只是兜底）；请换到仓库外目录，"
            "例如 %%USERPROFILE%%\\monitor-signing。" % out_abs)
    openssl = openssl or find_openssl()
    if not openssl:
        raise SigningCertError("找不到 openssl（PATH 与 Git for Windows 常见位置都没有）")
    paths = _targets(out_abs)
    existing = [p for p in paths.values() if os.path.exists(p)]
    if existing and not force:
        raise SigningCertError(
            "目标目录已有签名材料（%d 个文件）；覆盖会把在用的证书冲掉 —— "
            "确认要重新生成请显式 --force：\n  %s"
            % (len(existing), "\n  ".join(existing)))
    os.makedirs(out_abs, exist_ok=True)

    ext_path = os.path.join(out_abs, "signing_ext.cnf")
    with open(ext_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_LEAF_EXT)
    try:
        # ① 根 CA：自签、CA:TRUE、pathlen:0（不再签发下级 CA）
        _must(openssl, ["req", "-x509", "-newkey", "rsa:3072", "-sha256",
                        "-days", str(days_ca), "-nodes",
                        "-keyout", paths["ca_key"], "-out", paths["ca_cert"],
                        "-subj", ca_subject,
                        "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                        "-addext", "subjectKeyIdentifier=hash"],
              what="生成根 CA")
        # ② 叶证书请求（代码签名私钥）
        _must(openssl, ["req", "-newkey", "rsa:2048", "-sha256", "-nodes",
                        "-keyout", paths["leaf_key"], "-out", paths["leaf_csr"],
                        "-subj", leaf_subject],
              what="生成叶证书请求")
        # ③ 用 CA 签发叶证书（扩展必须含 codeSigning）
        _must(openssl, ["x509", "-req", "-in", paths["leaf_csr"],
                        "-CA", paths["ca_cert"], "-CAkey", paths["ca_key"],
                        "-CAcreateserial", "-days", str(days_leaf), "-sha256",
                        "-extfile", ext_path, "-out", paths["leaf_cert"]],
              what="签发叶证书")
        # ④ **行为自检**：链必须验过；验不过则整套材料不可用
        chain = _must(openssl, ["verify", "-CAfile", paths["ca_cert"], paths["leaf_cert"]],
                      what="证书链校验")
        if ": OK" not in chain:
            raise SigningCertError("证书链校验未返回 OK：%s" % chain)
        # ⑤ 导出 PFX（含根证书链）：密码走环境变量，不落 argv
        _must(openssl, ["pkcs12", "-export", "-out", paths["leaf_pfx"],
                        "-inkey", paths["leaf_key"], "-in", paths["leaf_cert"],
                        "-certfile", paths["ca_cert"], "-passout", "env:" + _PASS_ENV],
              what="导出 PFX", env_extra={_PASS_ENV: password})
    finally:
        # 扩展文件不是产物，且它只描述叶证书结构，无保留价值
        try:
            os.remove(ext_path)
        except OSError:
            pass

    if not os.path.getsize(paths["leaf_pfx"]):
        raise SigningCertError("PFX 导出后为空文件：%s" % paths["leaf_pfx"])
    return {
        "out_dir": out_abs,
        "paths": paths,
        "ca": cert_info(openssl, paths["ca_cert"]),
        "leaf": cert_info(openssl, paths["leaf_cert"]),
        "chain": chain,
    }


def check(out_dir: str, *, openssl: str | None = None) -> dict:
    """只读核对现有材料：文件齐全 + 链能验过 + 打印指纹/有效期。

    不读 PFX 密码（核对不需要解密 PFX）；PFX 只检查存在且非空。
    """
    out_abs = os.path.abspath(out_dir)
    openssl = openssl or find_openssl()
    if not openssl:
        raise SigningCertError("找不到 openssl（PATH 与 Git for Windows 常见位置都没有）")
    paths = _targets(out_abs)
    missing = [p for p in paths.values() if not os.path.isfile(p)]
    if missing:
        raise SigningCertError("材料不齐，缺少：\n  %s" % "\n  ".join(missing))
    chain = _must(openssl, ["verify", "-CAfile", paths["ca_cert"], paths["leaf_cert"]],
                  what="证书链校验")
    if ": OK" not in chain:
        raise SigningCertError("证书链校验未返回 OK：%s" % chain)
    if not os.path.getsize(paths["leaf_pfx"]):
        raise SigningCertError("PFX 为空文件：%s" % paths["leaf_pfx"])
    return {
        "out_dir": out_abs,
        "paths": paths,
        "ca": cert_info(openssl, paths["ca_cert"]),
        "leaf": cert_info(openssl, paths["leaf_cert"]),
        "chain": chain,
    }


def _print_report(result: dict) -> None:
    """把材料清单与指纹打到 stdout（发布说明直接抄叶证书指纹）。"""
    print("=== 内部 CA 签名材料 ===")
    print("目录：%s" % result["out_dir"])
    for key in ("ca_key", "ca_cert", "leaf_key", "leaf_cert", "leaf_pfx"):
        print("  %-12s %s" % (key, result["paths"][key]))
    for label, info in (("根 CA", result["ca"]), ("叶证书", result["leaf"])):
        print("\n[%s]" % label)
        print("  subject   : %s" % (info["subject"] or "?"))
        print("  有效期至  : %s" % (info["not_after"] or "?"))
        print("  SHA256    : %s" % (info["sha256"] or "?"))
    print("\n下一步：")
    print("  1) 把 signing.pfx 经 base64 存入 Gitea secret SIGN_CERT_BASE64，")
    print("     密码存入 SIGN_CERT_PASSWORD，并置仓库变量 SIGN_ENABLED=true。")
    print("  2) 客户端部署根证书：tools/install_internal_ca.ps1 -CertPath ca.cer")
    print("     （或经 GPO 下发；部署后 signtool verify /pa 才会通过）。")
    print("  3) ca.key 离线保管；发布说明记录上面**叶证书**的 SHA256 指纹。")


def _self_test() -> int:
    """判别力自检：真生成一套抛掷证书，断言链/扩展/覆盖保护/仓库内拒绝四条。"""
    problems: list[str] = []
    openssl = find_openssl()
    if not openssl:
        print("! SKIP：找不到 openssl，无法自检", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="w11_cert_") as tmp:
        target = os.path.join(tmp, "materials")
        try:
            res = generate(target, "selftest-pass", openssl=openssl)
            if ": OK" not in res["chain"]:
                problems.append("链校验结果不含 OK：%r" % res["chain"])
            leaf_text = _must(openssl, ["x509", "-in", res["paths"]["leaf_cert"],
                                        "-noout", "-text"], what="读叶证书扩展")
            if "Code Signing" not in leaf_text:
                problems.append("叶证书缺少 Code Signing EKU")
            ca_text = _must(openssl, ["x509", "-in", res["paths"]["ca_cert"],
                                      "-noout", "-text"], what="读 CA 扩展")
            if "CA:TRUE" not in ca_text:
                problems.append("CA 证书缺少 CA:TRUE")
            if not res["leaf"]["sha256"]:
                problems.append("叶证书指纹为空")
            # 覆盖保护：第二次不带 force 必须拒绝
            try:
                generate(target, "selftest-pass", openssl=openssl)
            except SigningCertError as exc:
                if "已有签名材料" not in str(exc):
                    problems.append("覆盖保护命中了，但原因不对：%s" % exc)
            else:
                problems.append("覆盖保护失效：第二次生成没有拒绝")
            # 仓库内拒绝
            inside = os.path.join(_REPO_ROOT, "_selftest_signing_materials")
            try:
                generate(inside, "x", openssl=openssl)
            except SigningCertError as exc:
                if "仓库内" not in str(exc):
                    problems.append("仓库内拒绝命中了，但原因不对：%s" % exc)
            else:
                problems.append("仓库内路径没有被拒绝（私钥可能入库）")
            if os.path.isdir(inside):
                problems.append("仓库内目录被创建了（拒绝应当发生在写盘之前）")
        except SigningCertError as exc:
            problems.append("生成抛掷证书失败：%s" % exc)
    for p in problems:
        print("  ✗ %s" % p)
    if problems:
        print("SELF-TEST: FAIL（%d 项）" % len(problems))
        return 1
    print("SELF-TEST: PASS（4 条：链 OK / EKU / 覆盖保护 / 仓库内拒绝）")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：生成 / 核对 / 自检；密码只从环境变量或交互终端读取。"""
    ap = argparse.ArgumentParser(description="内部 CA + 代码签名证书生成（W1-1）")
    ap.add_argument("--out", default=os.path.join(os.path.expanduser("~"), "monitor-signing"),
                    help="输出目录（默认 ~/monitor-signing；**必须在仓库外**）")
    ap.add_argument("--password-env", default="SIGN_CERT_PASSWORD",
                    help="读取 PFX 密码的环境变量名（默认 SIGN_CERT_PASSWORD）")
    ap.add_argument("--ca-subject", default=DEFAULT_CA_SUBJECT)
    ap.add_argument("--leaf-subject", default=DEFAULT_LEAF_SUBJECT)
    ap.add_argument("--days-ca", type=int, default=3650)
    ap.add_argument("--days-leaf", type=int, default=1095)
    ap.add_argument("--force", action="store_true", help="覆盖已有材料（默认拒绝）")
    ap.add_argument("--check", action="store_true", help="只读核对现有材料")
    ap.add_argument("--selftest", action="store_true", help="抛掷证书自检（临时目录）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _self_test()

    try:
        if args.check:
            result = check(args.out)
        else:
            password = os.environ.get(args.password_env) or ""
            if not password:
                if sys.stdin.isatty():
                    password = getpass.getpass("PFX 密码（不回显）：")
                if not password:
                    print("! 未提供 PFX 密码：请设环境变量 %s 或在交互终端输入\n"
                          "  （拒绝生成无密码的签名私钥包）" % args.password_env,
                          file=sys.stderr)
                    return 1
            result = generate(args.out, password,
                              ca_subject=args.ca_subject,
                              leaf_subject=args.leaf_subject,
                              days_ca=args.days_ca, days_leaf=args.days_leaf,
                              force=args.force)
    except SigningCertError as exc:
        print("✗ %s" % exc, file=sys.stderr)
        return 1
    _print_report(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
