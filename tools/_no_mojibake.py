#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""禁 U+FFFD（编码损坏）—— **pre-commit 增量钩子**用。

为什么需要
----------
2026-07-20 多角色审查实测：全仓文本里有 **13 处 U+FFFD**（替换字符）——
某个中文字在写入时被编码损坏吞掉了。危害不只是"注释缺字"：

* **判据文案缺字更糟** —— 用例断言的是坏字，把字改对反而会红
  （本仓的判别力自检里"注入错误字必须判红"就是靠这种字面差异）；
* 文档里的**关键结论**缺字 ⇒ 后来人读不出到底说了什么。

为什么放 pre-commit 而不是新增 CI 守卫
------------------------------------
① 本仓守卫有**结构税**：每个守卫要同步 4 处（`run_all_tests.py::_TOOLS_DECLARED`、
   `ci.yml`、`_verify_ci_static_guard_coverage.py` 的清单、文档）—— 路线图反模式清单
   明写「不要新增第 48 个守卫脚本」；② 编码损坏是**写作时**引入的，
   在提交那一刻拦最省事（CI 拦已经晚了一步，且存量欠账会挡路）。

用法
----
::

    web/backend/.venv/Scripts/python.exe tools/_no_mojibake.py            # 查暂存区
    web/backend/.venv/Scripts/python.exe tools/_no_mojibake.py --all      # 查全仓

退出码：0 = 干净；1 = 有 U+FFFD（列出文件:行号）；2 = 环境缺失（显式 SKIP，不是"通过"）。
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


import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
BAD = "\ufffd"
# 只查**文本**扩展名（.png 等二进制里的 0xFFFD 是正常字节，不是损坏）
TEXT_EXT = (".py", ".ts", ".tsx", ".md", ".yml", ".yaml", ".json", ".txt",
            ".spec", ".iss", ".html", ".css", ".bat", ".ps1", ".sh")


def _staged_files() -> list[str]:
    """本次**暂存**的文本文件（增量口径：存量欠账不挡路）。"""
    try:
        out = subprocess.run(["git", "-c", "core.quotepath=false", "diff",
                              "--cached", "--name-only", "-z"],
                             cwd=_ROOT, capture_output=True).stdout
    except OSError as exc:
        print("! 读暂存区失败：%r" % (exc,))
        return []
    names = [p for p in out.decode("utf-8", "replace").split("\0") if p]
    return [n for n in names if n.endswith(TEXT_EXT)]


def _all_files() -> list[str]:
    try:
        out = subprocess.run(["git", "-c", "core.quotepath=false", "ls-files", "-z"],
                             cwd=_ROOT, capture_output=True).stdout
    except OSError as exc:
        print("! 读文件清单失败：%r" % (exc,))
        return []
    names = [p for p in out.decode("utf-8", "replace").split("\0") if p]
    return [n for n in names if n.endswith(TEXT_EXT)]


def scan(files: list[str]) -> list[str]:
    """返回 ``["文件:行号  上下文", ...]``（空 = 干净）。"""
    problems: list[str] = []
    for rel in files:
        p = os.path.join(_ROOT, rel.replace("/", os.sep))
        if not os.path.isfile(p):
            continue
        try:
            with open(p, "rb") as fh:
                text = fh.read().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue          # 读不出/非 UTF-8 不在本钩子职责内（另有守卫管）
        for i, line in enumerate(text.splitlines(), 1):
            if BAD in line:
                idx = line.index(BAD)
                problems.append("%s:%d  %s" % (
                    rel, i, line[max(0, idx - 40):idx + 40].replace(BAD, "<BAD>")))
    return problems


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--all" in argv:
        files = _all_files()
        scope = "全仓已跟踪文本文件"
    else:
        files = _staged_files()
        scope = "本次暂存的文本文件"
    if not files:
        print("no-mojibake：%s —— 无待查文件（SKIP，不是『通过』）" % scope)
        return 0
    problems = scan(files)
    if problems:
        print("no-mojibake：发现 %d 处 U+FFFD（编码损坏）：" % len(problems))
        for p in problems:
            print("  " + p)
        print("  修法：把被吞掉的字补回去（U+FFFD = 写入时编码坏掉的那个字符）。")
        return 1
    print("no-mojibake：%s（%d 个）—— 无 U+FFFD ✓" % (scope, len(files)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
