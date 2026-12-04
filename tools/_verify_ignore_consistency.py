#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""「不入库」声明 ⇄ `.gitignore` ⇄ 版本库实际状态 的三方对账守卫（§156 轮 · 路线外自加）。

为什么要有它
------------
本仓有一批**用户业务数据与产物**必须永不入库（`data/` 里是客户汇总表、`logs/` 里有脱敏前
路径、`dist/`/`build/` 是产物）。这个口径散落在三处，而**三处会各说一套**：

| 面 | 谁写 | 漂了的后果 |
|---|---|---|
| ① 声明 | `AGENTS.md` 的「不入库」条目（维护者读它） | 声明了却没规则 ⇒ 一次 `git add -A` 就把业务数据吞进版本库 |
| ② 规则 | `.gitignore` | 规则写了却没声明 ⇒ 维护者不知道该忽略；更糟的是**规则误伤已跟踪文件** |
| ③ 实际 | `git ls-files` / `git check-ignore` | 上面两处都写了，但仓库里其实已经跟踪着这些文件 ⇒ "忽略"是假的 |

两类事故本仓**都有记录**：`docs/archive/` 曾被嵌套的 `archive/` 规则误伤（`.gitignore` 里
那段注释就是当时的整改说明，`git ls-files -i -c` 能列出"已跟踪却被忽略"的文件）；
`deliverables/` 则是 §155 发现的"以 `??` 长期挂在 `git status`、污染凭据工具的工作树判定"。
⇒ 两处都靠人写注释提醒 ⇒ **注释会过期，判据不会**。

三条通道（判据都是**行为级**：真跑 git，不看源码字面）
----------------------------------------------------
* **A 幽灵跟踪** —— `git ls-files -i -c --exclude-standard` 必须为空：
  出现任何"已跟踪却被忽略"的文件即红（这类文件最阴：改了它 `git status` 不显示，
  删了它守卫也不报，直到别人换台机器 clone 才发现两边不一致）。
* **B 声明⇒已忽略** —— 从 `AGENTS.md` 抽出「不入库」声明的每个目录，用
  `git check-ignore --no-index <目录>/.probe` 真问一次 git ⇒ 没被忽略即红。
* **C 声明⇒无跟踪** —— 同一批目录逐个 `git ls-files -- <目录>/` ⇒ 只要有一个被跟踪文件就红
  （规则写了但历史上已经进过库 ⇒ "不入库"是假的）。

⚠ 刻意**不做**的（别读成已封死）
--------------------------------
* 不判"`.gitignore` 里每条规则都有对应声明" —— 规则面远大于声明面（`*.log`、`__pycache__/`、
  `.venv`、`*.自动备份_*.xlsm` …），反向对账只会逼人把 AGENTS 写成规则复读机。
* 不判"目录在磁盘上是否存在" —— 不存在不代表口径错（换台机器就没有 `dist/`）。

用法::

    py -3 -X utf8 tools/_verify_ignore_consistency.py [--selftest]

退出码：0 = 三方一致 · 1 = 有漂移（判红）· 2 = 环境缺失（git 不可用 ⇒ **显式 SKIP，不假绿**）。
"""
from __future__ import annotations

try:  # 控制台编码兜底：中文 Windows 默认 cp936，打印 ⇒/✗ 会 UnicodeEncodeError
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import argparse
import os
import re
import subprocess
import sys

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import _lib  # noqa: E402 - 守卫脚手架单源（台账 N5）

PROJECT_ROOT = os.path.dirname(_TOOLS_DIR)
MODULE_NAME = "_verify_ignore_consistency"
AGENTS_REL = "AGENTS.md"
#: 探测用的假文件名：任何真实文件都不叫这个，避免"恰好存在"造成误判。
PROBE_NAME = ".ignore-consistency-probe"
#: 声明句里认这两个关键词（AGENTS 现有两条都含「不入库」；留「勿提交」作前瞻）。
DECLARE_KEYS = ("不入库", "勿提交", "不要提交")


def parse_declared(agents_text: str) -> list[str]:
    """从 AGENTS 文本里抽出「不入库」声明的目录条目（形如 ``data/``）。

    口径：**按子句切**（中文分号 / 句号），只取**含关键词的那个子句**里的反引号条目
    ⇒ 同一行前半段那些"要入库"的目录（`docs/`、`packaging/`）不会被误收。
    """
    out: list[str] = []
    for line in agents_text.splitlines():
        if not any(k in line for k in DECLARE_KEYS):
            continue
        for clause in re.split(r"[；。]", line):
            if not any(k in clause for k in DECLARE_KEYS):
                continue
            for token in re.findall(r"`([^`]+)`", clause):
                t = token.strip()
                if t.endswith("/") and " " not in t:
                    out.append(t)
    # 去重保序（同一目录可能在两条里都出现）
    seen: set[str] = set()
    uniq = [x for x in out if not (x in seen or seen.add(x))]
    return uniq


def ghost_verdict(ghost_paths: list[str]) -> list[str]:
    """A 通道：已跟踪却被忽略的文件 ⇒ 逐个点名。"""
    return ["以下文件**已被 git 跟踪、却又被忽略规则命中**（改它 `git status` 不显示 ⇒ 双机必然分叉）："
            "  " + ", ".join(ghost_paths)] if ghost_paths else []


def coverage_verdict(declared: list[str], not_ignored: list[str]) -> list[str]:
    """B 通道：声明了「不入库」但 git 实际没忽略。"""
    if not_ignored:
        return ["AGENTS 声明不入库、但 `.gitignore` **没有覆盖**的条目：" + "、".join(not_ignored)
                + " ⇒ 一次 `git add -A` 就会把它们吞进版本库"]
    if not declared:
        return ['从 AGENTS.md 抽到的「不入库」条目为 0 —— 声明面塌了（改写了措辞？），'
                '本守卫随之失去意义 ⇒ 判红而不是「没发现问题」']
    return []


def tracked_verdict(declared: list[str], tracked_map: dict[str, int]) -> list[str]:
    """C 通道：声明不入库的目录下仍有任何被跟踪文件。"""
    bad = ["%s/ 下仍有 %d 个**被跟踪**文件 ⇒ 「不入库」是假的（历史上已进过库，需显式 `git rm --cached`）"
           % (d.rstrip("/"), n) for d, n in sorted(tracked_map.items()) if n > 0]
    return bad


def _git(args: list[str], root: str) -> tuple[int, str]:
    """跑一条 git 子命令；返回 (退出码, stdout)。git 不可用时抛 FileNotFoundError。"""
    p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=120)
    return p.returncode, p.stdout


def collect(root: str) -> tuple[list[str], list[str], dict[str, int], list[str]]:
    """真问 git，取四样：声明条目 / 幽灵跟踪文件 / 各条目已跟踪数 / 未被忽略的条目。"""
    agents = _lib.read_text(os.path.join(root, AGENTS_REL))
    declared = parse_declared(agents)
    rc, out = _git(["ls-files", "-i", "-c", "--exclude-standard"], root)
    ghost = [ln.strip() for ln in out.splitlines() if ln.strip()] if rc == 0 else []
    tracked_map: dict[str, int] = {}
    not_ignored: list[str] = []
    for entry in declared:
        rc2, out2 = _git(["ls-files", "--", entry], root)
        tracked_map[entry] = len([x for x in out2.splitlines() if x.strip()])
        probe = entry + PROBE_NAME
        if _git(["check-ignore", "-q", "--no-index", probe], root)[0] != 0:
            not_ignored.append(entry)
    return declared, ghost, tracked_map, not_ignored


def selftest() -> int:
    """注入表：每条都跑**生产判据函数**（不在自检里另抄一遍比较 ⇒ 抄一遍就会判错）。"""
    _lib.reset()
    cases = [
        ("三方一致", ghost_verdict([]) + coverage_verdict(["data/"], [])
         + tracked_verdict(["data/"], {"data/": 0}), False),
        ("幽灵跟踪非空", ghost_verdict(["docs/archive/x.md"]), True),
        ("声明未被规则覆盖", coverage_verdict(["data/"], ["data/"]), True),
        ("声明面塌成 0", coverage_verdict([], []), True),
        ("声明目录仍有跟踪", tracked_verdict(["data/"], {"data/": 3}), True),
        ("声明目录无跟踪", tracked_verdict(["data/"], {"data/": 0}), False),
    ]
    bad = 0
    for name, got, want_red in cases:
        red = bool(got)
        if red != want_red:
            bad += 1
            print("  ✗ 自检格「%s」：期望%s，实得%s" % (name, "红" if want_red else "绿",
                                                        "红" if red else "绿"))
    # 解析器单独两格：同一行里"要入库"的目录不能被误收
    sample = ("- `docs/` — 手册；`packaging/` — spec；`data/`、`archive/` — **用户业务数据，不入库**\n"
              "- 不要提交密钥；`data/`、`logs/`、`dist/`、`build/` 均不入库。\n")
    got = parse_declared(sample)
    want = ["data/", "archive/", "logs/", "dist/", "build/"]
    if got != want:
        bad += 1
        print("  ✗ 解析格：期望 %s，实得 %s" % (want, got))
    if parse_declared("- `src/` — 业务实现\n") != []:
        bad += 1
        print("  ✗ 解析格：无关键词的行不该收任何东西")
    print("  判别力自检：%d 格%s" % (len(cases) + 2, "全部符合预期 ✓" if not bad else "有 %d 格 BAD" % bad))
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    """跑三条通道并汇总。"""
    ap = argparse.ArgumentParser(description=MODULE_NAME)
    ap.add_argument("--selftest", action="store_true", help="跑注入表（判别力自检）")
    ap.add_argument("--root", default=PROJECT_ROOT)
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    _lib.reset()
    print("===== %s =====" % MODULE_NAME)
    try:
        declared, ghost, tracked_map, not_ignored = collect(args.root)
    except FileNotFoundError:
        _lib.skip("git 不可用 ⇒ 无法判定忽略规则与实际状态（**显式 SKIP，不等于通过**）")
        return _lib.rc()
    except subprocess.TimeoutExpired:
        _lib.skip("git 查询超时 ⇒ 同上，显式 SKIP")
        return _lib.rc()
    print("  AGENTS 声明不入库：%s" % ("、".join(d.rstrip("/") for d in declared) or "（抽不到）"))
    for name, problems in (
            ("A 幽灵跟踪（已跟踪却被忽略）", ghost_verdict(ghost)),
            ("B 声明⇒已忽略（真问 git）", coverage_verdict(declared, not_ignored)),
            ("C 声明⇒无跟踪", tracked_verdict(declared, tracked_map))):
        if problems:
            for msg in problems:
                _lib.bad(name + " —— " + msg)
        else:
            _lib.ok(name)
    p, f, s = _lib.counts()
    print("----- 结果：%d PASS / %d FAIL / %d SKIP -----" % (p, f, s))
    return _lib.rc()


if __name__ == "__main__":
    sys.exit(main())
