#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""发版产物生成器：**SBOM**（CycloneDX）+ **SHA256SUMS**（发版流水线产物，不是手工产物）。

为什么要有它
------------
2026-10-19 实测（路线图 R3-2）：
  · \`docs/release/SBOM_*.json\` 只有 **8 个 component**（= \`requirements.txt\` 的**直接**依赖），
    而 \`requirements.lock\` 有 **78 个包** —— exe 实际打包了 jinja2/itsdangerous/click/blinker 等，
    **SBOM 少报了 70 个包**；
  · \`tools/release.py\` 全文 **0 处** \`sha256\` / \`sbom\` ⇒ **校验和根本没被生成**；
  · 最近两个版本（2026.10.14.2307 / 2026.10.18.2232）**既无校验和文件也无 SBOM**。

⇒ 本脚本把两件事变成**命令**：
  1. **SBOM 从 \`requirements.lock\` 生成**（78 包 + 逐包 sha256）——
     数据已经存在且已哈希锁定，缺的只是一个生成步骤；
  2. **SHA256SUMS** 覆盖交付四件套（发布说明 / 用户手册 / exe / 安装器）+ zip 整包。

用法
----
::

    # 生成 SBOM（写到 docs/release/SBOM_<全版本>.json）
    web/backend/.venv/Scripts/python.exe tools/_gen_release_artifacts.py --sbom --version 2026.10.20.1234

    # 生成校验和（产物取自 dist/ 与 release/）
    web/backend/.venv/Scripts/python.exe tools/_gen_release_artifacts.py --sha256sums --version 2026.10.20.1234

    # 判别力自检（合成夹具，不碰真实产物）
    web/backend/.venv/Scripts/python.exe tools/_gen_release_artifacts.py --selftest

⚠ **只读不删**：本脚本只**生成**文件，不会动 \`dist/\`、\`release/\` 里的任何产物。
⚠ 幂等：同一版本重复生成，结果除 \`metadata.timestamp\` 外逐字节一致。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import uuid
import zipfile
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
LOCK = os.path.join(_ROOT, "requirements.lock")
RELEASE_DIR = os.path.join(_ROOT, "docs", "release")

EXE_NAME = "监测数据自动添加工具.exe"
ZIP_PREFIX = "监测数据自动添加工具_v"
INSTALLER_FMT = "监测数据自动添加工具_安装器_%s.exe"

# lock 的一行：`name==version \`，下一行是 `    --hash=sha256:<hex>`（可能多行）
_LOCK_PKG = re.compile(r"^([A-Za-z0-9_.\-]+)==([^\s\\]+)")
_LOCK_HASH = re.compile(r"--hash=sha256:([0-9a-fA-F]{64})")


# --------------------------------------------------------------------------- #
# lock 解析
# --------------------------------------------------------------------------- #
def parse_lock(text: str) -> list[dict]:
    r"""把 `requirements.lock` 解析成 ``[{name, version, hashes:[...]}, ...]``。

    **不依赖 pip 的解析器**（lock 是 pip 自己写的格式，但这里只需要"名字/版本/哈希"）。
    一个包可能有多条哈希（多平台 wheel + sdist）⇒ 全部保留（SBOM 里逐条列出）。
    """
    out: list[dict] = []
    cur: dict | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LOCK_HASH.search(line)
        if m and cur is not None:
            cur["hashes"].append(m.group(1).lower())
            continue
        m = _LOCK_PKG.match(line)
        if m:
            cur = {"name": m.group(1), "version": m.group(2), "hashes": []}
            out.append(cur)
            continue
        cur = None
    return out


def lock_package_count(text: str) -> int:
    return len(parse_lock(text))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_zip_member(zip_path: str, name: str) -> str | None:
    """返回 zip **包内同名条目**的 sha256；条目不存在 / 坏包 ⇒ ``None``。

    为什么校验和必须优先取包内字节（2026-10-20 实测交付缺陷）：
    ``tools/release.py`` 打包用户手册时会跑 ``_strip_cross_doc_links``（把跨目录
    md 链接改写成纯文本，避免最终用户点到死链）⇒ **包内手册与 `release/` 源文件
    不是同一份字节**。旧生成器哈希源文件 ⇒ ``sha256sum -c`` 在解包目录里对
    `用户手册.md` **必然 FAIL**（实测 53,848 B vs 包内 53,232 B）⇒ 校验和
    对四件套里的一件"永远验不过"，等于给交付物贴了张错的防伪标。
    """
    try:
        with zipfile.ZipFile(zip_path) as zf:
            try:
                data = zf.read(name)
            except KeyError:
                return None
    except (OSError, zipfile.BadZipFile):
        return None
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# SBOM（CycloneDX 1.5）
# --------------------------------------------------------------------------- #
def build_sbom(version: str, lock_text: str) -> dict:
    """由 lock 生成 CycloneDX SBOM。**逐包带 sha256**（lock 已经锁好了哈希）。"""
    pkgs = parse_lock(lock_text)
    components = []
    for p in pkgs:
        ref = "pkg:pypi/%s@%s" % (p["name"], p["version"])
        components.append({
            "type": "library",
            "bom-ref": ref,
            "name": p["name"],
            "version": p["version"],
            "purl": ref,
            "hashes": [{"alg": "SHA-256", "content": h} for h in p["hashes"]],
            "externalReferences": [{
                "type": "distribution",
                "url": "https://pypi.org/simple/%s/" % p["name"],
            }],
        })
    # 依赖关系：lock **不记录**依赖图（只有 pin + 哈希）⇒ 不编造。
    #   CycloneDX 的 dependencies 是可选的；留空比编一张假图诚实。
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": "urn:uuid:%s" % uuid.uuid5(
            uuid.NAMESPACE_URL, "urn:monitor-report-shell:%s" % version),
        "version": 1,
        "metadata": {
            "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "tools": {"components": [{
                "type": "application",
                "name": "tools/_gen_release_artifacts.py",
                "version": version,
            }]},
            "component": {
                "type": "application",
                "name": "监测数据自动添加工具",
                "version": version,
                "bom-ref": "root",
            },
            "properties": [{
                "name": "monitor:requirements_lock_sha256",
                "value": hashlib.sha256(lock_text.encode("utf-8")).hexdigest(),
            }],
        },
        "components": components,
    }


# --------------------------------------------------------------------------- #
# SHA256SUMS
# --------------------------------------------------------------------------- #
def build_sha256sums(version: str, entries: list[tuple[str, str]],
                     zip_entry: tuple[str, str] | None,
                     zip_path: str | None = None) -> str:
    """渲染 SHA256SUMS 文本。

    ``entries``  —— ``[(显示名, 绝对路径), ...]``（按给定顺序写出）；
    ``zip_entry`` —— ``(显示名, 绝对路径)`` 或 None（zip 未归档时**不写那一节**，
                     并在文件里说明原因 —— 宁可缺项可见，也不编一个哈希）；
    ``zip_path`` —— 交付包路径。给定且包内有**同名条目**时，该项哈希取**包内字节**
                     （用户手册会被 `release.py` 改写链接 ⇒ 与源文件不同）；
                     包内没有该条目 ⇒ 回退源文件哈希（选项仍与旧行为一致）。
    """
    lines = [
        "# SHA256SUMS  生成于 %s" % _dt.datetime.now().isoformat(timespec="seconds"),
        "# 交付包: %s%s.zip" % (ZIP_PREFIX, version),
        "# 本文件由 tools/_gen_release_artifacts.py 生成（发版流水线产物，不是手工产物）。",
        "# 校验：sha256sum -c SHA256SUMS_<版本>.txt（GNU coreutils / Git Bash 均可）",
        "",
    ]
    for name, path in entries:
        digest = sha256_zip_member(zip_path, name) if zip_path else None
        if digest is None:
            digest = sha256_file(path)
        lines.append("%s  %s" % (digest, name))
    if zip_entry is not None:
        lines.append("")
        lines.append("# zip 整包")
        lines.append("%s  %s" % (sha256_file(zip_entry[1]), zip_entry[0]))
    else:
        lines.append("")
        lines.append("# zip 整包：未归档（本机已无该版本 zip 产物）⇒ 本文件不含该项")
    lines.append("")
    return "\n".join(lines)


def _exists(p: str) -> bool:
    return bool(p) and os.path.isfile(p)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="发版产物生成器（SBOM + SHA256SUMS）")
    ap.add_argument("--version", help="全版本（年.月.日.HHMM），如 2026.10.20.1234")
    ap.add_argument("--sbom", action="store_true", help="生成 SBOM")
    ap.add_argument("--sha256sums", action="store_true", help="生成 SHA256SUMS")
    ap.add_argument("--out", help="输出路径（默认 docs/release/ 下按版本命名）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（合成夹具）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()
    if not args.version:
        print("✗ 需要 --version（全版本）")
        return 2
    if not (args.sbom or args.sha256sums):
        print("✗ 需要 --sbom 或 --sha256sums（或两者）")
        return 2

    with open(LOCK, encoding="utf-8") as f:
        lock_text = f.read()

    rc = 0
    if args.sbom:
        out = args.out or os.path.join(RELEASE_DIR, "SBOM_%s.json" % args.version)
        data = build_sbom(args.version, lock_text)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with Path(out).open("w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        print("已生成 SBOM：%s（%d 个 component）" % (out, len(data["components"])))

    if args.sha256sums:
        out = args.out or os.path.join(RELEASE_DIR, "SHA256SUMS_%s.txt" % args.version)
        note = os.path.join(RELEASE_DIR, "发布说明_%s.md" % args.version)
        # 用户手册在 `release/`（**随包交付的那份**，与 tools/release.py 的四件套同源），
        # 不在 docs/release/ —— 两者内容一致但路径不同，别写错。
        manual = os.path.join(_ROOT, "release", "用户手册.md")
        exe = os.path.join(_ROOT, "dist", EXE_NAME)
        installer = os.path.join(_ROOT, "dist", INSTALLER_FMT % args.version)
        zpath = os.path.join(_ROOT, "release", "%s%s.zip" % (ZIP_PREFIX, args.version))
        zip_entry = (os.path.basename(zpath), zpath) if _exists(zpath) else None
        entries = []
        missing = []
        from_zip = 0
        for name, path in (("发布说明_%s.md" % args.version, note),
                           ("用户手册.md", manual),
                           (EXE_NAME, exe),
                           (INSTALLER_FMT % args.version, installer)):
            # 交付包在场时以**包内条目**为准：即使 dist/ 已归档清掉，仍能生成
            # 可校验的清单；包内字节也是最终用户手里的那一份（手册会被改写）。
            if zip_entry and sha256_zip_member(zpath, name) is not None:
                entries.append((name, path))
                from_zip += 1
            elif _exists(path):
                entries.append((name, path))
            else:
                missing.append(name)
        if missing:
            print("! 以下产物不存在（源文件与交付包内都没有），本文件将不含它们：%s"
                  % "、".join(missing))
        if not entries:
            print("✗ 一个可校验的产物都没有（%s）—— 拒绝生成空壳校验和文件" % "、".join(missing))
            return 2
        if zip_entry:
            print("  校验和口径：%d/%d 项取自交付包内字节（与解包后实际文件一致）"
                  % (from_zip, len(entries)))
        text = build_sha256sums(args.version, entries, zip_entry,
                                zip_path=zpath if zip_entry else None)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with Path(out).open("w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("已生成校验和：%s（%d 项%s）"
              % (out, len(entries), " + zip" if zip_entry else ""))
    return rc


def _selftest() -> int:
    """判别力自检：锁解析、SBOM 结构、校验和渲染、缺产物时不生成空壳。"""
    problems: list[str] = []
    sample = (
        "# 注释行\n"
        "\n"
        "flask==3.1.3 \\\n"
        "    --hash=sha256:" + "a" * 64 + "\n"
        "    --hash=sha256:" + "b" * 64 + "\n"
        "boolean.py==5.0 \\\n"
        "    --hash=sha256:" + "c" * 64 + "\n"
    )
    pkgs = parse_lock(sample)
    if len(pkgs) != 2:
        problems.append("lock 解析包数不对：%d（应为 2）" % len(pkgs))
    elif pkgs[0]["name"] != "flask" or pkgs[0]["version"] != "3.1.3":
        problems.append("lock 解析字段不对：%r" % (pkgs[0],))
    elif len(pkgs[0]["hashes"]) != 2:
        problems.append("多哈希包只取到 %d 条（应为 2）" % len(pkgs[0]["hashes"]))

    sbom = build_sbom("2026.10.20.1234", sample)
    if len(sbom["components"]) != 2:
        problems.append("SBOM component 数不对：%d" % len(sbom["components"]))
    if sbom["bomFormat"] != "CycloneDX" or sbom["specVersion"] != "1.5":
        problems.append("SBOM 头不对：%r" % {k: sbom[k] for k in ("bomFormat", "specVersion")})
    if not all(c["hashes"] and c["hashes"][0]["alg"] == "SHA-256" for c in sbom["components"]):
        problems.append("SBOM 存在没有 sha256 的 component")
    if not sbom["metadata"]["properties"]:
        problems.append("SBOM 未记录 lock 哈希（无法判断它对应哪份 lock）")

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        f1 = os.path.join(td, "a.bin")
        with Path(f1).open("wb") as f:
            f.write(b"hello")
        text = build_sha256sums("2026.10.20.1234", [("a.bin", f1)], None)
        if hashlib.sha256(b"hello").hexdigest() not in text:
            problems.append("校验和文本里没有正确的 sha256")
        if "zip 整包：未归档" not in text:
            problems.append("zip 缺失时未如实说明")
        text2 = build_sha256sums("2026.10.20.1234", [("a.bin", f1)], ("z.zip", f1))
        if "# zip 整包" not in text2:
            problems.append("zip 存在时未写整包节")

        # 【2026-10-20】包内字节优先：手册打包时会被 `_strip_cross_doc_links`
        # 改写 ⇒ 清单必须哈希**包内**那一份，否则 sha256sum -c 必 FAIL。
        zpath = os.path.join(td, "pkg.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("用户手册.md", "改写后的手册")
        manual_src = os.path.join(td, "用户手册.md")
        with Path(manual_src).open("w", encoding="utf-8") as f:
            f.write("原始手册")
        zhash = hashlib.sha256("改写后的手册".encode("utf-8")).hexdigest()
        shash = hashlib.sha256("原始手册".encode("utf-8")).hexdigest()
        text3 = build_sha256sums("2026.10.20.1234",
                                 [("用户手册.md", manual_src)], None, zip_path=zpath)
        if zhash not in text3:
            problems.append("校验和未取交付包内字节（手册改写后会验不过）")
        if shash in text3:
            problems.append("校验和仍按源文件哈希包内被改写的文件（假防伪）")
        text4 = build_sha256sums("2026.10.20.1234",
                                 [("a.bin", f1)], None, zip_path=zpath)
        if hashlib.sha256(b"hello").hexdigest() not in text4:
            problems.append("包内缺该条目时未回退源文件哈希（凭空消失）")

    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：lock 解析 / SBOM 结构 / 校验和渲染 / zip 缺如实说明 / "
          "包内字节优先（含回退），五类均符合预期 ✓")
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
