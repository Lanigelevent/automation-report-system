#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""安装器版本必须显式传参、不得写死兜底（S18 重写 · A-37 · WP-12，2026-12-28）。

背景（为什么改口径）
--------------------
旧守卫要求 `packaging/installer.iss` 的 `#ifndef AppVersion` 分支里有一个**写死的兜底版本**，
并与 `src/monitor_tool/utils/version.py` 的 `__version__` 逐字比对（S18，2026-10-15）。
兜底是注定会漂移的第二版本源（建守卫时兜底落后 19 天），忘传 `/DAppVersion` 时 ISCC 会
**静默**用兜底值产出一个旧版本安装器。

A-37 · WP-12（维护者拍板 §九·9「接受「漏传版本即构建失败」」）：删掉兜底，改成
`#ifndef AppVersion` 分支内 `#error …` ⇒ **漏传 `/DAppVersion` 时 ISCC 在预处理期直接失败**
（实测 Inno Setup 6.7.3：rc=2，「Error on line … Compile aborted.」）。版本单一源只剩
`utils/version.py` 一处。

本守卫守四条（纯静态、秒级，不依赖 ISCC/venv）
--------------------------------------------
1. 存在 `#ifndef AppVersion` 防护段（防止有人把整段删了 ⇒ 漏传时变成空宏）；
2. **不得**再有 `#define AppVersion "…"` 写死的兜底版本；
3. `#ifndef AppVersion` 段内必须有 `#error` 指令（漏传时真的会失败，而不是产空版本）；
4. `[Setup]` 里仍然用 `AppVersion={#AppVersion}`（证明传入值真的被用到）。

判别力自检（``--selftest``）：用内存合成样本逐条注入——
删 `#error` / 加回写死兜底 / 删 `#ifndef` 段 / 把 `{#AppVersion}` 换成字面量——都必须判红；
干净样本与真实文件必须判绿。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_installer_version.py [--selftest]``
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 控制台默认 cp936，打印状态符号可能 UnicodeEncodeError。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import ast
import os
import re
import sys

ISS_REL = os.path.join("packaging", "installer.iss")
VERSION_REL = os.path.join("src", "monitor_tool", "utils", "version.py")

_RE_DEFINE = re.compile(r'^\s*#define\s+AppVersion\b', re.M)
_RE_IFNDEF = re.compile(r'^\s*#ifndef\s+AppVersion\b', re.M)
_RE_ERROR = re.compile(r'^\s*#error\b', re.M)
_RE_SETUP_APPVERSION = re.compile(r'^\s*AppVersion\s*=\s*\{#AppVersion\}\s*$', re.M)


def read_source_version(root: str) -> str:
    """单一源 `version.py` 的 ``__version__``（AST 字面量，不执行文件）。"""
    path = os.path.join(root, VERSION_REL)
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "__version__":
                return str(ast.literal_eval(node.value))
    raise RuntimeError("version.py 里找不到 __version__ 字面量赋值：%s" % path)


def _ifndef_block(text: str) -> str | None:
    """取 `#ifndef AppVersion` 到配对 `#endif` 之间的文本；没有防护段返回 None。"""
    m = _RE_IFNDEF.search(text)
    if not m:
        return None
    tail = text[m.end():]
    end = re.search(r'^\s*#endif\b', tail, re.M)
    return tail[:end.start()] if end else tail


def compare(root: str, source: str | None = None, iss_text: str | None = None) -> list[str]:
    """返回问题清单；空列表 = 安装器版本口径符合 WP-12（无兜底 + #error + 引用 {#AppVersion}）。"""
    if source is None:
        source = read_source_version(root)
    if iss_text is None:
        with open(os.path.join(root, ISS_REL), encoding="utf-8", errors="replace") as fh:
            iss_text = fh.read()
    problems: list[str] = []
    if _RE_DEFINE.search(iss_text):
        problems.append(
            "packaging/installer.iss 里仍存在写死的 `#define AppVersion \"…\"` 兜底版本 —— "
            "A-37 · WP-12 已拍板删除兜底（版本单一源只有 %s 的 %r），漏传 /DAppVersion 必须失败"
            % (VERSION_REL, source))
    block = _ifndef_block(iss_text)
    if block is None:
        problems.append(
            "packaging/installer.iss 缺少 `#ifndef AppVersion` 防护段 —— "
            "漏传 /DAppVersion 时不会明确失败（可能产出空版本安装器）")
    elif not _RE_ERROR.search(block):
        problems.append(
            "packaging/installer.iss 的 `#ifndef AppVersion` 段内没有 `#error` —— "
            "漏传 /DAppVersion 时必须预处理期直接失败（A-37 · WP-12 验收口径）")
    if not _RE_SETUP_APPVERSION.search(iss_text):
        problems.append(
            "packaging/installer.iss 的 [Setup] 里找不到 `AppVersion={#AppVersion}` —— "
            "传入值没有被使用（版本号源可能被换成别的字面量）")
    return problems


def _selftest(root: str) -> list[str]:
    """判别力自检：合成样本逐类注入必须判红；干净样本与真实 .iss 必须判绿。"""
    problems: list[str] = []
    good = (
        "#ifndef AppVersion\n"
        "  #error AppVersion 未定义：请用 ISCC /DAppVersion=<版本> 构建\n"
        "#endif\n"
        "[Setup]\n"
        "AppVersion={#AppVersion}\n"
    )
    if compare(root, source="2026.1.1", iss_text=good):
        return ["判别力自检失败：干净样本被误判红：%r" % compare(root, source="2026.1.1", iss_text=good)[0]]
    mutated = {
        "写死兜底版本": good.replace(
            "#ifndef AppVersion\n", '#ifndef AppVersion\n#define AppVersion "2026.1.1"\n'),
        "删掉 #error": good.replace(
            "  #error AppVersion 未定义：请用 ISCC /DAppVersion=<版本> 构建\n", ""),
        "删掉 #ifndef 防护段": "#define AppVersion_x 1\n[Setup]\nAppVersion={#AppVersion}\n",
        "字面量替代 {#AppVersion}": good.replace("AppVersion={#AppVersion}", 'AppVersion="2026.1.1"'),
    }
    for name, text in mutated.items():
        if not compare(root, source="2026.1.1", iss_text=text):
            problems.append("判别力自检失败：注入「%s」后未判红 —— 本守卫恒真" % name)
    # 真实文件必须判绿（先确保环境/文件本身没坏）
    try:
        real = compare(root)
    except (OSError, SyntaxError, RuntimeError) as exc:
        return problems + ["判别力自检无法读取真实文件：%s" % exc]
    if real:
        problems.append("判别力自检失败：真实 packaging/installer.iss 判红：%s" % real[0])
    return problems


def main(argv=None) -> int:
    """命令行入口：--selftest 只跑判别力自检；否则检查真实 installer.iss。"""
    ap = argparse.ArgumentParser(description="安装器版本口径守卫（无兜底 / 漏传 #error 失败 · WP-12）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args(argv)

    print("===== _verify_installer_version =====")
    if args.selftest:
        problems = _selftest(args.root)
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：四类注入全部判红、干净样本与真实 .iss 判绿 ✓")
        print("----- 结果：PASS -----")
        return 0

    try:
        source = read_source_version(args.root)
    except (OSError, SyntaxError, RuntimeError) as exc:
        print("  FAIL 读版本单一源失败：%s" % exc)
        return 1
    try:
        problems = compare(args.root, source=source)
    except OSError as exc:
        print("  FAIL 读 %s 失败：%s" % (ISS_REL, exc))
        return 1
    print("  单一源 %s：%s" % (VERSION_REL, source))
    print("  %s：无兜底版本 + #ifndef 段含 #error + 引用 {#AppVersion}" % ISS_REL)
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("----- 结果：PASS（漏传 /DAppVersion 时 ISCC 预处理期失败，版本只有单一源）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
