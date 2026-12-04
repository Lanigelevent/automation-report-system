#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""安装器兜底版本不得与版本单一源漂移（S18，2026-10-15，TODO §1.3 B3）。

守什么
------
`packaging/installer.iss` 在 `#ifndef AppVersion` 分支里有一个**写死的兜底版本**。
Inno Setup 读不了 Python 的 `version.py`，所以这个兜底只能手写 —— 于是它是个
**注定会漂移**的第二版本源：文件自己第 23-24 行就写着「版本单一源仍是
utils/version.py …**禁止**两处各自漂移」，而同一文件第 29 行正是一个漂移了的值。

实测（2026-10-15 建立本守卫时）：单一源 `2026.10.14`，`installer.iss` 兜底
`2026.9.25` —— **落后 19 天**。

为什么这条值得变成门禁
--------------------
忘传 `/DAppVersion` 时 ISCC 会**静默**用兜底值产出一个旧版本安装器
（文件名、文件属性、以及写进 Windows「程序和功能」的 `AppVersion` 全是旧版本）。
`tools/release.py` 事后能发现文件名对不上而中止，但那是在 zip 已产出之后，
且若安装器被单独分发就根本没人发现。

**为什么不改成"缺 /DAppVersion 直接编译失败"**（更彻底，但会破坏现有用法）：
`release/README.md` 明确把裸 `ISCC packaging/installer.iss` 列为可用命令，
而红色线之一是「不得破坏现有功能」。故本守卫采取**可执行判据**而非改行为：
兜底必须与单一源一致，漂移即 CI 阻断。

口径
----
· 单一源 = `src/monitor_tool/utils/version.py` 的 `__version__`（AST 字面量取值，
  **不执行**该文件 —— 与 release.py / 两个 .spec 同一口径，见 S16）；
· `.iss` 里取 `#ifndef AppVersion` 后的第一个 `#define AppVersion "…"`；
· 两者不等即判红，并直接给出应改成什么。

判别力自检（--selftest）
------------------------
把待比对值替换成 `<单源>-1` 必须判红 —— 否则本守卫恒真。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_installer_version.py [--selftest]``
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
import ast
import os
import re
import sys

ISS_REL = os.path.join("packaging", "installer.iss")
VERSION_REL = os.path.join("src", "monitor_tool", "utils", "version.py")

# #define AppVersion "2026.9.25"   （取 #ifndef AppVersion 之后的第一处）
_RE_DEFINE = re.compile(r'^\s*#define\s+AppVersion\s+"([^"]*)"', re.M)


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


def read_iss_fallback(root: str) -> str | None:
    """`.iss` 里 `#ifndef AppVersion` 兜底分支写的版本；没有则 None。

    只取 **#ifndef 之后**的那一处：构建时传入的 `/DAppVersion` 是另一回事，
    兜底才是会漂移的那份。
    """
    path = os.path.join(root, ISS_REL)
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    marker = text.find("#ifndef AppVersion")
    if marker < 0:
        return None
    tail = text[marker:]
    end = tail.find("#endif")
    if end > 0:
        tail = tail[:end]
    m = _RE_DEFINE.search(tail)
    return m.group(1) if m else None


def compare(root: str, source: str | None = None, iss: str | None = None) -> list[str]:
    """返回问题列表；空列表 = 一致。参数可注入（供 --selftest 用）。"""
    if source is None:
        source = read_source_version(root)
    if iss is None:
        iss = read_iss_fallback(root)
    problems: list[str] = []
    if iss is None:
        problems.append(
            "installer.iss 里找不到 `#ifndef AppVersion` 下的 `#define AppVersion \"…\"` 兜底；"
            "本守卫要求兜底存在且与单一源一致（否则 ISCC 缺参时会产出无名版本）")
        return problems
    if iss != source:
        problems.append(
            "安装器兜底版本 %r 与单一源 %s 的 %r 不一致（漂移）：\n"
            "      请把 packaging/installer.iss 的 `#define AppVersion` 改成 \"%s\"，"
            "或发版时用 ISCC /DAppVersion=%s 传入。" % (iss, VERSION_REL, source, source, source))
    return problems


def _selftest(root: str) -> list[str]:
    """判别力：把兜底值改成「单一源-1」，同一判据必须判红——否则本守卫恒真。"""
    try:
        source = read_source_version(root)
    except (OSError, SyntaxError, RuntimeError) as exc:
        return ["判别力自检无法执行：读单一源失败（%s）" % exc]
    parts = source.split(".")
    try:
        tail = str(int(parts[-1]) - 1) if int(parts[-1]) > 0 else "999"
    except ValueError:
        tail = "0"
    drifted = ".".join(parts[:-1] + [tail])
    if drifted == source:                       # 理论上不会发生，防御
        return ["判别力自检无法执行：构造出的漂移值与单一源相同"]
    if not compare(root, source=source, iss=drifted):
        return ["注入漂移值 %r 后未判红 —— 本守卫恒真" % drifted]
    return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="安装器兜底版本 vs 版本单一源（S18）")
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检（注入漂移值必须判红）")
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
        print("  判别力自检：注入漂移版本判红 ✓（漂移判红路径真实存在，非恒真）")
        print("----- 结果：PASS -----")
        return 0

    try:
        source = read_source_version(args.root)
    except (OSError, SyntaxError, RuntimeError) as exc:
        print("  FAIL 读版本单一源失败：%s" % exc)
        return 1
    try:
        iss = read_iss_fallback(args.root)
    except OSError as exc:
        print("  FAIL 读 %s 失败：%s" % (ISS_REL, exc))
        return 1

    print("  单一源 %s：%s" % (VERSION_REL, source))
    print("  %s 兜底：%s" % (ISS_REL, iss if iss else "（未找到兜底 #define）"))
    problems = compare(args.root, source=source, iss=iss)
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("----- 结果：PASS（兜底与单一源一致）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())