# -*- coding: utf-8 -*-
"""宽捕获「有没有说明理由」的守卫（§514 · 承接 §513 审查 P1-2）。

为什么需要
----------
`src/**` 里有 480 处 `except Exception`/bare 捕获：COM 会永久阻塞、Tk 回调会冒泡、
Windows 文件替换会被安全软件占用 —— 宽捕获在这些边界**是必要的**。
问题不在宽捕获本身，而在**新增一处静默吞错没有任何判据能抓**：线上表现是
「跑着跑着不动了」「结果少了一期」，日志里什么都没有（本仓 F-01 类故障）。

判据（只看结构与注释，不读措辞 ⇒ 合 ADR-6）
-------------------------------------------
宽捕获（`Exception` / `BaseException` / bare）的**分支体**必须满足任一：
  ① 内有 `raise`（向上传播，有痕迹）；
  ② 内有日志族调用（函数名含 log/warn/error/exception/critical/info/debug/emit/print/trace）；
  ③ `except` 行到分支末之间**有注释**（本仓惯例：`# noqa: S110 - 理由` / `# noqa: BLE001` / 中文说明）。
三条都无 ⇒ 记「未说明」，与基线比对：

* **新增未说明** ⇒ 判红并点名（这是本守卫的主职：不许再添静默）；
* **基线里已消失** ⇒ 只提示（可用 `--write-baseline` 收敛，不改判据强弱）；
* **覆盖面下限**：扫描 py 文件数 ≥ 90、宽捕获总数 ≥ 300 ⇒ 阈值被改宽/扫描面塌时判红
  （空面 / 窄面不许读成「没有静默」）。

基线口径
--------
`tools/_except_trace_baseline.json` 记录**已存在的**未说明位置（2026-12-05 实测 111 处）。
它是**棘轮**不是豁免清单：只许变小；补了注释/日志就 `--write-baseline` 收敛，
`git diff` 里的删除行就是收敛证据。**不要**为了让判据变绿往里加行。

手跑
----
    web/backend/.venv/Scripts/python.exe tools/_verify_except_trace.py
    web/backend/.venv/Scripts/python.exe tools/_verify_except_trace.py --write-baseline
    web/backend/.venv/Scripts/python.exe tools/_verify_except_trace.py --selftest
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE_REL = os.path.join("tools", "_except_trace_baseline.json")
SCAN_DIRS = ("src",)
MIN_FILES = 90
MIN_CATCHES = 300

#: 函数名里出现这些词就算「留痕」（覆盖本仓 logger / _disk_log / emit / print）
LOG_WORDS = ("log", "warn", "error", "exception", "critical", "info", "debug",
             "emit", "print", "trace")


def _wide(handler: ast.ExceptHandler) -> bool:
    """是否宽捕获（Exception / BaseException / bare）。"""
    t = handler.type
    if t is None:
        return True
    if isinstance(t, ast.Name):
        return t.id in ("Exception", "BaseException")
    if isinstance(t, ast.Tuple):
        return any(isinstance(x, ast.Name) and x.id in ("Exception", "BaseException") for x in t.elts)
    return False


def _callee_name(node: ast.AST) -> str:
    """调用/属性访问的可读名字（用于判定日志族）。"""
    if isinstance(node, ast.Call):
        f = node.func
        if isinstance(f, ast.Attribute):
            return f.attr
        if isinstance(f, ast.Name):
            return f.id
    return ""


def explained(handler: ast.ExceptHandler, lines: list[str]) -> bool:
    """分支体是否「有说明」：raise / 日志族 / 注释（三条任一）。"""
    for n in ast.walk(handler):
        if isinstance(n, ast.Raise):
            return True
        if isinstance(n, ast.Call):
            name = _callee_name(n)
            if name and any(w in name.lower() for w in LOG_WORDS):
                return True
    end = handler.body[-1].end_lineno or handler.body[-1].lineno
    seg = "\n".join(lines[handler.lineno - 1:end])
    return "#" in seg and len(seg.split("#", 1)[1].strip()) >= 1


def scan(paths: list[str]) -> tuple[list[tuple[str, str]], int, int, list[str]]:
    """返回 ([(指纹, 位置)], 扫描文件数, 宽捕获总数, 语法错误文件)。

    ⚠ 语法错误的文件**必须**回给调用方判红：本仓 `except SyntaxError: continue` 的写法
    会让「文件写坏 / 半保存」变成"少扫一个文件"而读数只从 106 掉到 105（§514 变异实测：
    一个 `
` 被转成 `/n` 就把整个文件从扫描面摘掉了，判据却仍是绿的）。

    指纹 = `文件|sha1(该 handler 的源码片段)[:12]` —— **故意不含行号**：文件里上方
    插入几行就会让"按行号记"的基线整体错位 ⇒ 同一处既报新增又报收敛（§514 实测踩到）。
    """
    bad: list[tuple[str, str]] = []
    parse_errors: list[str] = []
    n_files = n_catch = 0
    for rel in paths:
        p = os.path.join(ROOT, rel.replace("/", os.sep))
        try:
            src = io.open(p, encoding="utf-8", errors="replace").read()
            tree = ast.parse(src)
        except OSError:
            parse_errors.append("%s：读不出" % rel)
            continue
        except SyntaxError as exc:
            parse_errors.append("%s:%s：语法错误（%s）" % (rel, exc.lineno, exc.msg))
            continue
        n_files += 1
        lines = src.split("\n")
        for n in ast.walk(tree):
            if isinstance(n, ast.ExceptHandler) and _wide(n):
                n_catch += 1
                if not explained(n, lines):
                    seg = ast.get_source_segment(src, n) or ""
                    fp = "%s|%s" % (rel, hashlib.sha256(
                        (seg + "|" + lines[n.lineno - 1]).encode("utf-8")).hexdigest()[:12])
                    bad.append((fp, "%s:%d" % (rel, n.lineno)))
    bad.sort()
    return bad, n_files, n_catch, parse_errors


def _py_files() -> list[str]:
    out: list[str] = []
    for d in SCAN_DIRS:
        for base, _dirs, files in os.walk(os.path.join(ROOT, d)):
            for f in files:
                if f.endswith(".py"):
                    rel = os.path.relpath(os.path.join(base, f), ROOT).replace(os.sep, "/")
                    out.append(rel)
    return sorted(out)


def load_baseline() -> list[str]:
    """读基线**指纹表**（多重集语义：同一文件里两段相同代码会各占一条）。"""
    p = os.path.join(ROOT, BASELINE_REL)
    if not os.path.isfile(p):
        return []
    with io.open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    return list(data.get("fingerprints") or [])


def check() -> tuple[int, list[str]]:
    """现取 ⇄ 基线（多重集差）；返回 (退出码, 说明行)。"""
    bad, n_files, n_catch, parse_errors = scan(_py_files())
    base = load_baseline()
    now_fp = Counter(fp for fp, _loc in bad)
    base_fp = Counter(base)
    new_fp = now_fp - base_fp
    gone_fp = base_fp - now_fp
    loc_of: dict[str, str] = {}
    for fp, loc in bad:
        loc_of.setdefault(fp, loc)
    lines = ["  扫描 %d 个文件 ‖ 宽捕获 %d 处 ‖ 未说明 %d ‖ 基线 %d ‖ 新增 %d ‖ 已收敛 %d"
             % (n_files, n_catch, len(bad), len(base), sum(new_fp.values()), sum(gone_fp.values()))]
    if parse_errors:
        lines.append("  判红：%d 个文件解析失败 ⇒ 它们**根本没进扫描面**（少扫的部分永不会命中）：%s"
                     % (len(parse_errors), "；".join(parse_errors[:5])))
        return 1, lines
    lines = [lines[0]]
    if n_files < MIN_FILES:
        lines.append("  判红：只扫到 %d 个文件（下限 %d）⇒ 扫描面塌了，不许读成「没有静默」" % (n_files, MIN_FILES))
        return 1, lines
    if n_catch < MIN_CATCHES:
        lines.append("  判红：宽捕获只数到 %d 处（下限 %d）⇒ 判定式或扫描面变了" % (n_catch, MIN_CATCHES))
        return 1, lines
    if new_fp:
        lines.append("  🔴 新增的未说明宽捕获（补注释/日志后 --write-baseline）：")
        for fp in list(new_fp)[:20]:
            lines.append("     %s" % loc_of.get(fp, fp))
        if sum(new_fp.values()) > 20:
            lines.append("     ……共 %d 处" % sum(new_fp.values()))
    if gone_fp:
        lines.append("  · 基线里 %d 处已说明（收敛）⇒ --write-baseline 让 git diff 记录这笔债的减少"
                     % sum(gone_fp.values()))
    return (1 if new_fp else 0), lines


def write_baseline() -> int:
    """把当前「未说明」写成基线（只在**收敛**或**首次立规**时用）。"""
    bad, n_files, n_catch, parse_errors = scan(_py_files())
    doc = {
        "note": "宽捕获『未说明』棘轮基线（§514）。只许变小：补注释/日志后重跑 --write-baseline。"
                "键是**分支代码指纹**（文件 + 源码片段 sha1），不含行号 ⇒ 上方插行不会误判。",
        "measured": "2026-12-05",
        "scan_dirs": list(SCAN_DIRS),
        "files": n_files,
        "wide_catches": n_catch,
        "count": len(bad),
        "fingerprints": sorted(fp for fp, _ in bad),
        "locations": {fp: loc for fp, loc in bad},
    }
    with io.open(os.path.join(ROOT, BASELINE_REL), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("已写 %s：%d 处（%d 文件 / %d 宽捕获）" % (BASELINE_REL, len(bad), n_files, n_catch))
    return 0


def selftest() -> int:
    """四格注入：无注释放行？有注释？有日志？raise？（每格都要能判红/判绿）。"""
    cases = [
        ("无注释 pass ⇒ 未说明", "def f():\n    try:\n        g()\n    except Exception:\n        pass\n", False),
        ("带理由注释 ⇒ 已说明", "def f():\n    try:\n        g()\n    except Exception:  # noqa: S110 - 关闭窗口失败无所谓\n        pass\n", True),
        ("日志调用 ⇒ 已说明", "def f():\n    try:\n        g()\n    except Exception as exc:\n        log.warning('x', exc)\n", True),
        ("raise ⇒ 已说明", "def f():\n    try:\n        g()\n    except Exception:\n        raise\n", True),
    ]
    ok = True
    for label, code, want in cases:
        tree = ast.parse(code)
        h = [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)][0]
        got = explained(h, code.split("\n"))
        print("  [%s] %s（期望 %s → 实际 %s）" % ("OK " if got == want else "FAIL", label,
                                                 "已说明" if want else "未说明",
                                                 "已说明" if got else "未说明"))
        ok = ok and got == want
    # 判据自身：宽/窄捕获的识别
    narrow = ast.parse("def f():\n    try:\n        g()\n    except ValueError:\n        pass\n")
    hn = [n for n in ast.walk(narrow) if isinstance(n, ast.ExceptHandler)][0]
    print("  [%s] 窄捕获（ValueError）不算宽捕获" % ("OK " if not _wide(hn) else "FAIL"))
    ok = ok and not _wide(hn)
    print("----- _verify_except_trace --selftest：%s（5 格）-----" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    """命令行入口：默认校验；`--write-baseline` 收敛；`--selftest` 判别力自检。"""
    ap = argparse.ArgumentParser(description="宽捕获「是否有说明」的棘轮守卫（§514）")
    ap.add_argument("--write-baseline", action="store_true", help="重生成 %s" % BASELINE_REL)
    ap.add_argument("--selftest", action="store_true", help="四格注入 + 宽/窄识别自检")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.write_baseline:
        return write_baseline()
    rc, lines = check()
    print("===== _verify_except_trace =====")
    for l in lines:
        print(l)
    print("----- 结果：%s -----" % {0: "PASS（没有新增的静默宽捕获）", 1: "FAIL"}[rc])
    return rc


if __name__ == "__main__":
    sys.exit(main())
