# -*- coding: utf-8 -*-
"""引擎模式**单源一致性守卫**（2026-10-16，方案 P1-4）。

为什么需要它
------------
项目有两个独立进程，各自持有一份引擎模式枚举，无法直接 import 共享：

* 后端：``web/backend/app/engine_modes.py`` 的 ``ENGINE_MODES``（**元数据的单源**）
* 前端：``web/frontend/src/constants/engine.ts`` 的 ``ENGINE_MODES``（**展示的单源**）

没有守卫时，「只改一边」不会被任何东西拦住 —— 于是又回到"改一处漏一处"。
本守卫做三件事（全部**双向**，不是单向检查）：

  ① **枚举集合一致**：后端注册表键集 == 前端数组元素集（多/少一个都判红）；
  ② **后端无绕过**：交付代码里不得出现硬编码的模式串比较（``== "com"`` 之类）——
     必须经注册表；否则新增引擎时那些地方会被漏掉；
  ③ **前端无重复定义**：``types.ts`` 不得再写 ``'com' | 'simulated'`` 字面量联合
     （必须从 ``constants/engine.ts`` 派生）。

判别力自检（``--selftest``）：三类注入（后端多一个模式 / 后端硬编码模式串 /
前端字面量联合）都必须判红，且干净输入必须判绿。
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
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BE_MODES = os.path.join("web", "backend", "app", "engine_modes.py")
FE_MODES = os.path.join("web", "frontend", "src", "constants", "engine.ts")
FE_TYPES = os.path.join("web", "frontend", "src", "types.ts")

# ② 的扫描范围：交付代码（不含单源文件自身、不含测试）
BE_SCAN_DIRS = ["web/backend/app", "src"]

# 硬编码模式串比较：`== "com"` / `!= "simulated"` / `"com" ==` 等
RE_HARDCODED = re.compile(r"""([=!]=\s*["'](?:com|simulated)["'])|"""
                          r"""(["'](?:com|simulated)["']\s*[=!]=)""")

# 常量定义（后端单源）：ENGINE_COM = "com"
RE_BE_CONST = re.compile(r"^(ENGINE_[A-Z_]+)\s*=\s*[\"']([a-z_]+)[\"']", re.M)


# 读文本单源（§128 轮 · 台账 N5）：本守卫的 `_read(root, rel)` 与另三个守卫**逐字相同**
# ⇒ 别名转发到 `tools/_lib.read_rel`（口径逐字不变：缺文件返回空串）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

_read = _lib.read_rel


def backend_modes(root: str) -> set[str]:
    """后端注册表的模式集（从模式常量的字面值取）。"""
    txt = _read(root, BE_MODES)
    return {m.group(2) for m in RE_BE_CONST.finditer(txt)}


def frontend_modes(root: str) -> set[str]:
    """前端单源数组里的模式集。"""
    txt = _read(root, FE_MODES)
    m = re.search(r"ENGINE_MODES\s*=\s*\[([^\]]*)\]", txt)
    if not m:
        return set()
    return set(re.findall(r"[\"']([a-z_]+)[\"']", m.group(1)))


def hardcoded_backend(root: str) -> list[str]:
    """交付代码里绕过注册表的硬编码模式串比较。"""
    hits: list[str] = []
    for d in BE_SCAN_DIRS:
        base = os.path.join(root, d.replace("/", os.sep))
        for dirpath, _dn, files in os.walk(base):
            for f in files:
                if not f.endswith(".py"):
                    continue
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, root).replace("\\", "/")
                if rel == BE_MODES.replace("\\", "/"):
                    continue                     # 单源文件自身当然有字面值
                with open(full, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh, 1):
                        s = line.strip()
                        if s.startswith("#"):
                            continue             # 注释里的举例不算
                        code = line.split("#", 1)[0]
                        if RE_HARDCODED.search(code):
                            hits.append("%s:%d  %s" % (rel, i, s[:80]))
    return hits


def frontend_literal_union(root: str) -> list[str]:
    """types.ts 里重复出现的字面量联合（应改为从单源派生）。"""
    hits: list[str] = []
    txt = _read(root, FE_TYPES)
    for i, line in enumerate(txt.splitlines(), 1):
        code = line.split("//", 1)[0]
        if re.search(r"['\"]com['\"]\s*\|\s*['\"]simulated['\"]", code):
            hits.append("types.ts:%d  %s" % (i, line.strip()[:80]))
    return hits


def check(root: str) -> list[str]:
    problems: list[str] = []
    be, fe = backend_modes(root), frontend_modes(root)
    if not be:
        problems.append("后端注册表读不到模式常量（%s）—— 判据已失效" % BE_MODES)
    if not fe:
        problems.append("前端单源读不到 ENGINE_MODES 数组（%s）—— 判据已失效" % FE_MODES)
    if be and fe and be != fe:
        missing_fe = sorted(be - fe)
        missing_be = sorted(fe - be)
        if missing_fe:
            problems.append("前端缺模式：%s（后端有而前端无 —— 界面将无法展示）"
                            % "、".join(missing_fe))
        if missing_be:
            problems.append("后端缺模式：%s（前端有而后端无 —— 界面会展示不存在的引擎）"
                            % "、".join(missing_be))
    for h in hardcoded_backend(root):
        problems.append("后端硬编码模式串（应经 engine_modes 注册表）：%s" % h)
    for h in frontend_literal_union(root):
        problems.append("前端字面量联合（应从 constants/engine 派生）：%s" % h)
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="引擎模式单源一致性守卫（P1-4）")
    ap.add_argument("--root", default=PROJECT_ROOT)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_engine_modes =====")
    be, fe = backend_modes(root), frontend_modes(root)
    print("  后端注册表：%s" % "、".join(sorted(be)) if be else "  后端注册表：读不到")
    print("  前端单源  ：%s" % "、".join(sorted(fe)) if fe else "  前端单源  ：读不到")

    problems = check(root)

    if args.selftest:
        # 三类注入必须判红；干净输入必须判绿
        probes = [
            ("后端多一个模式", lambda: backend_modes_delta(root, "extra")),
            ("后端硬编码模式串", lambda: bool(RE_HARDCODED.search('if mode == "com":'))),
            ("前端字面量联合", lambda: bool(
                re.search(r"['\"]com['\"]\s*\|\s*['\"]simulated['\"]",
                          "mode: 'com' | 'simulated'"))),
        ]
        if problems:
            problems.append("判别力自检失败：干净输入本应零发现，实得 %d 条" % len(problems))
        bad = 0
        for label, fn in probes:
            try:
                r = fn()
            except Exception as exc:                       # noqa: BLE001
                problems.append("判别力自检失败：探针「%s」异常 %r" % (label, exc))
                continue
            if r:
                bad += 1
            else:
                problems.append("判别力自检失败：探针「%s」未判红（判据恒真）" % label)
        # 反向：两个集合一致时不得报警
        if be == fe and be:
            bad += 1
        else:
            problems.append("判别力自检失败：反向探针（集合一致不应报警）未通过")
        print("  判别力自检：%d/%d 条注入均判红（含 1 条反向不误报）✓" % (bad, len(probes) + 1))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（前后端模式集合一致 · 无硬编码 · 无重复字面量联合）-----")
    return 0


def backend_modes_delta(root: str, kind: str) -> bool:
    """探针用：模拟"后端多一个模式"后，集合比较应能发现不一致。"""
    be = set(backend_modes(root))
    fe = set(frontend_modes(root))
    if kind == "extra":
        be = be | {"__probe__"}
    return be != fe


if __name__ == "__main__":
    sys.exit(main())
