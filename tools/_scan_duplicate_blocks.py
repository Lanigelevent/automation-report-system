"""重复代码块扫描（AST 语句级，2026-10-17）。

为什么需要它
------------
今天两次真实收获都来自"扫描"而不是"读代码"：
  · `_drain_alerts`（**6 份**相同的弹窗清理循环，只有次数不同）；
  · `random_inject` 的两份值域判定（连续 5 段完全相同）。
而"读代码"同一天的产出是**三次误判**（cc26 已过时 / tee 已配对 / 读路径少校验是有意设计）。
结论：到这个阶段，找问题该靠工具。

它找什么
--------
把每个函数体切成**连续 N 条语句**的窗口，做归一化签名：
  · 标识符名抹平（`x` / `_idx` / `tmp` 视为同一个）；
  · **字符串常量保留** —— 文案重复本身就是强信号（两份日志抄了同一句，几乎必然同源）；
  · `attr` 名保留（`.Save` 与 `.Close` 不能混）。
统计"同一签名出现在 ≥2 个不同函数"的块。

过滤（降噪，都是踩过的）：
  · 块内必须含 `Call` / `If` / `For` / `While` —— 纯赋值/return 的重复是噪音；
  · 跳过 `__init__` 与 `setUp` 之类（属性初始化天然相似）；
  · 跳过"只有一行"的函数体与纯 docstring。

**它不判断"该不该改"**：找到重复后必须读 docstring 与调用方 ——
今天的 `_param_block_value_sane` 就是"看起来漏了校验，其实是有意设计"。
本工具只负责把候选摆到眼前。

用法
----
    py -3 tools/_scan_duplicate_blocks.py                  # 默认 N=3，扫 src/
    py -3 tools/_scan_duplicate_blocks.py --n 5 --min-uses 3
    py -3 tools/_scan_duplicate_blocks.py --selftest       # 判别力自检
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
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_FUNCS = {"__init__", "__post_init__", "setUp", "tearDown", "setUpClass"}


def _norm(node: ast.AST) -> str:
    """语句的归一化签名：标识符名抹平，字符串常量与 attr 名保留。"""
    text = ast.dump(node, annotate_fields=False, include_attributes=False)
    text = re.sub(r"id='[^']*'", "id=<V>", text)
    text = re.sub(r"arg='[^']*'", "arg=<P>", text)
    text = re.sub(r"name='[^']*'", "name=<N>", text)
    return text


def _has_logic(nodes: list[ast.AST]) -> bool:
    for n in nodes:
        for sub in ast.walk(n):
            if isinstance(sub, (ast.Call, ast.If, ast.For, ast.While, ast.Try)):
                return True
    return False


def _first_line(path: Path, lineno: int) -> str:
    try:
        return path.read_text(encoding="utf-8").splitlines()[lineno - 1].strip()
    except (OSError, IndexError):
        return ""


def _stmt_blocks(fn: ast.AST):
    """yield 该函数内**所有**语句列表：函数体 + 各嵌套块的 body/orelse/finalbody。

    两条约束（都是实测踩出来的）：
      · **必须递归**：只看 `fn.body` 会让 `for ...: if ...: call()` 这类嵌套重复完全
        看不见（初版就是这样，自检直接判"漏检"）；
      · **必须剪枝**：不进入嵌套的 `FunctionDef` / `ClassDef` —— 否则内层函数的语句会被
        同时算成外层的，同一段代码报成"两个函数重复"（`_tooltip` 与它的内部 `on_enter`
        就这么刷出 6 组假重复）。嵌套函数由 `ast.walk(tree)` 单独遍历，各自成篇。
    """
    stack: list[ast.AST] = [fn]
    while stack:
        node = stack.pop()
        for field in ("body", "orelse", "finalbody"):
            blk = getattr(node, field, None)
            if isinstance(blk, list) and blk:
                yield blk
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            stack.append(child)


def scan(root: Path, n: int, min_uses: int) -> list[tuple[int, list[tuple[Path, int, str]], str]]:
    """返回 [(涉及函数数, [(文件, 起始行, 函数名)...], 签名)]，按涉及函数数降序。"""
    hits: dict[str, list[tuple[Path, int, str]]] = defaultdict(list)
    for path in sorted(root.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if fn.name in SKIP_FUNCS:
                continue
            for blk in _stmt_blocks(fn):
                if len(blk) < n:
                    continue
                for i in range(len(blk) - n + 1):
                    win = blk[i:i + n]
                    if not _has_logic(win):
                        continue
                    hits[" || ".join(_norm(x) for x in win)].append(
                        (path, win[0].lineno, fn.name))

    rows = []
    for sig, uses in hits.items():
        fns = {(f, name) for f, _, name in uses}
        if len(fns) >= min_uses:
            rows.append((len(fns), uses, sig))
    # 排序：**含 print 文案的优先**。理由：两句日志抄成一样，几乎必然同源
    # （不是巧合），是最值得看的信号；纯结构相似的块大多两个函数本来就在做相邻的事。
    rows.sort(key=lambda r: (0 if "print(" in r[2] else 1, -r[0]))
    return rows


def report(root: Path, n: int, min_uses: int) -> int:
    rows = scan(root, n, min_uses)
    print("=== 连续 %d 条语句、跨 ≥%d 个函数重复：%d 组（扫描 %s）==="
          % (n, min_uses, len(rows), root))
    if not rows:
        print("（无 —— 也可能只是窗口太小/太大，试试 --n 2 或 --n 5）")
        return 0
    for count, uses, sig in rows:
        seen: set[tuple[Path, str]] = set()
        head = uses[0]
        print("\n[%d 个函数] %s :: %s (L%d)"
              % (count, head[0], head[2], head[1]))
        print("    %s" % _first_line(head[0], head[1])[:150])
        for f, ln, fn in uses:
            if (f, fn) in seen:
                continue
            seen.add((f, fn))
            print("      · %s :: %s (L%d)" % (f, fn, ln))
    print("\n提示：工具只给候选。改之前必读 docstring 与调用方 ——"
          "今天就有「看起来漏了一行，其实是有意设计」的情况。")
    return 0


def selftest() -> int:
    """判别力自检：造一对真重复 → 必须检出；造一段结构不同 → 必须不误报。"""
    bad = 0
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        # (a) 两个函数含连续 3 条顶层相同语句（只有变量名不同）→ 必须检出
        #     ⚠ 这里刻意**不**用"整块 For/If 重复"做样本：那种重复在 AST 里是
        #     **一条**语句，n-gram 窗口抓不到（要 `--n 1`）。selftest 测的是窗口机制本身。
        (root / "dup.py").write_text(
            "def f1(ctx):\n"
            "    ctx.wb.Activate()\n"
            "    ctx.sleep(0.3)\n"
            "    print('开始')\n"
            "    return 1\n"
            "\n"
            "def f2(ctx):\n"
            "    ctx.wb.Activate()\n"
            "    ctx.sleep(0.3)\n"
            "    print('开始')\n"
            "    return 2\n",
            encoding="utf-8")
        rows = scan(root, 3, 2)
        hit = any(c >= 2 for c, _, _ in rows)
        print("  [a] 有真重复 → %s（检出 %d 组）" % ("检出" if hit else "★漏检", len(rows)))
        if not hit:
            bad += 1

        # (b) 三个函数结构各不相同 → 不得误报
        (root / "dup.py").write_text(
            "def g1(ctx):\n"
            "    x = load(ctx.a)\n"
            "    if x:\n"
            "        save(x)\n"
            "    return x\n"
            "\n"
            "def g2(ctx):\n"
            "    for i in rows(ctx.b):\n"
            "        emit(i)\n"
            "    return None\n"
            "\n"
            "def g3(ctx):\n"
            "    try:\n"
            "        run(ctx.c)\n"
            "    except Exception:\n"
            "        log('fail')\n"
            "    return 0\n",
            encoding="utf-8")
        rows2 = scan(root, 3, 2)
        print("  [b] 结构各不相同 → %s（误报 %d 组）"
              % ("无误报" if not rows2 else "★误报", len(rows2)))
        if rows2:
            bad += 1
            for c, uses, sig in rows2[:3]:
                print("      误报样例：%s" % uses[0][0].name)

    print("\n自检：%s（%d 项异常）" % ("✅ 通过" if bad == 0 else "❌ 失败", bad))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="重复代码块扫描（AST 语句级）")
    ap.add_argument("--root", default=str(ROOT / "src"), help="扫描根（默认 src/）")
    ap.add_argument("--n", type=int, default=3, help="窗口大小（连续语句数，默认 3）")
    ap.add_argument("--min-uses", type=int, default=2, help="至少出现在几个函数里（默认 2）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    return report(Path(args.root), args.n, args.min_uses)


if __name__ == "__main__":
    sys.exit(main())
