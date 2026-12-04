# -*- coding: utf-8 -*-
"""Runbook 代码锚点守卫（2026-10-16，方案 G3）。

为什么需要它
------------
Runbook 的价值全在「照着做就能定位」——如果里面的代码锚点（文件名 / 符号名）
在重构后失效，排障者会照着一条**不存在的路**走，比没有 Runbook 更糟。

本守卫把「每条排障条目都必须能 grep 到代码」变成机制：
Runbook 里每条故障用 ``<!-- CODE: <相对路径> :: <文件中必然出现的子串> -->``
自述其代码依据；守卫逐条校验：

  ① **锚点文件存在**；
  ② **锚点子串确实在该文件里**（改了符号名/挪了模块即判红）；
  ③ **覆盖度**：§四「Web 服务与并发」下**每个** ``### 4.x`` 条目至少带一条锚点
     （防新增条目忘了写依据）。

判别力自检（``--selftest``）：三类注入（路径不存在 / 子串不存在 / 条目缺锚点）
都必须判红，且真仓必须判绿。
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
RUNBOOK = os.path.join("records", "archive-2026-12-03-doc-restructure", "故障排查Runbook.md")

# <!-- CODE: path :: needle -->
RE_ANCHOR = re.compile(r"<!--\s*CODE:\s*(?P<path>[^:]+?)\s*::\s*(?P<needle>.+?)\s*-->")

SECTION_START = "## 四、Web 服务与并发"
SECTION_END = "## 五、测试门禁异常"


# 读文本单源（§128 轮 · 台账 N5）：本守卫的 `_read(root, rel)` 与另三个守卫**逐字相同**
# ⇒ 别名转发到 `tools/_lib.read_rel`（口径逐字不变：缺文件返回空串）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

_read = _lib.read_rel


def _section(text: str) -> str:
    i = text.find(SECTION_START)
    if i < 0:
        return ""
    j = text.find(SECTION_END, i)
    return text[i:j if j >= 0 else len(text)]


def anchors(text: str) -> list[tuple[str, str]]:
    return [(m.group("path"), m.group("needle")) for m in RE_ANCHOR.finditer(text)]


def check_text(text: str, root: str) -> list[str]:
    """对给定的 Runbook 文本做全部判据（便于 selftest 内存注入）。"""
    problems: list[str] = []
    found = anchors(text)
    if not found:
        problems.append("Runbook 里一个 CODE 锚点都找不到 —— 判据已失效（%s）" % RUNBOOK)
        return problems

    for path, needle in found:
        rel = path.strip()
        full = os.path.join(root, rel.replace("/", os.sep))
        if not os.path.isfile(full):
            problems.append("锚点文件不存在：%s（条目指向了不存在的代码路径）" % rel)
            continue
        content = _read(root, rel)
        if needle not in content:
            problems.append("锚点子串在文件中找不到：%s :: `%s`"
                            % (rel, needle[:60]))

    # ③ 覆盖度：§四 下每个 ### 条目至少一条锚点
    sec = _section(text)
    if not sec:
        problems.append("读不到 §四「Web 服务与并发」段落 —— 结构判据已失效")
    else:
        blocks = re.split(r"^### ", sec, flags=re.M)[1:]
        for b in blocks:
            title = b.splitlines()[0].strip() if b.strip() else "（空标题）"
            if not RE_ANCHOR.search(b):
                problems.append("条目「%s」没有代码锚点（每条排障都须能 grep 到代码）"
                                % title[:40])
    return problems


def check(root: str) -> list[str]:
    return check_text(_read(root, RUNBOOK), root)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Runbook 代码锚点守卫（G3）")
    ap.add_argument("--root", default=PROJECT_ROOT)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_runbook_anchors =====")
    text = _read(root, RUNBOOK)
    found = anchors(text)
    print("  Runbook CODE 锚点：%d 条" % len(found))

    problems = check(root)

    if args.selftest:
        probes: list[tuple[str, object]] = []

        def probe_bad_path() -> bool:
            # 把一个锚点的路径改成不存在的文件
            bad = text.replace("web/backend/run.py :: add_argument",
                               "web/backend/nope_not_here.py :: add_argument", 1)
            return bool(check_text(bad, root))

        def probe_bad_needle() -> bool:
            bad = text.replace(':: add_argument("--port"', ":: __no_such_symbol__", 1)
            return bool(check_text(bad, root))

        def probe_missing_anchor() -> bool:
            # 删掉首个 4.x 条目里的**全部** CODE 锚点（只删一条不作数：4.1 有两条）
            sec = _section(text)
            m = re.search(r"### 4\.1.*?(?=^### |\Z)", sec, re.M | re.S)
            if not m:
                return False
            block = m.group(0)
            stripped_block = re.sub(r"<!--\s*CODE:.*?-->", "", block)
            bad = text.replace(block, stripped_block, 1)
            return bool(check_text(bad, root))

        probes = [
            ("锚点路径不存在", probe_bad_path),
            ("锚点子串不存在", probe_bad_needle),
            ("条目缺锚点", probe_missing_anchor),
        ]
        if problems:
            problems.append("判别力自检失败：真仓本应零发现，实得 %d 条" % len(problems))
        bad_cnt = 0
        for label, fn in probes:
            try:
                r = bool(fn())
            except Exception as exc:                       # noqa: BLE001
                problems.append("判别力自检失败：探针「%s」异常 %r" % (label, exc))
                continue
            if r:
                bad_cnt += 1
            else:
                problems.append("判别力自检失败：探针「%s」未判红（判据恒真）" % label)
        if not problems:
            bad_cnt += 1                                   # 反向：真仓不误报
        else:
            problems.append("判别力自检失败：反向探针（真仓不应报警）未通过")
        print("  判别力自检：%d/%d 条注入均判红（含 1 条反向不误报）"
              % (bad_cnt, len(probes) + 1))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（锚点文件存在 · 子串命中 · §四 每条目均有锚点）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
