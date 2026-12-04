# -*- coding: utf-8 -*-
"""docstring 增量守卫：**本次提交新增**的函数/类是否按 CONTRIBUTING §6.3 写了 docstring。

为什么是「增量」而不是「覆盖率百分比」
------------------------------------
百分比门禁在这件事上是**坏判据**，三条理由（这就是本工具的立项评估结论）：

1. **可被无意义 docstring 刷绿**：一句「回调。」与认真写的 docstring 在覆盖率里
   权重相同。一个鼓励"为了数字而写"的门禁，产出的是噪音而不是信息 —— 本仓
   §6.3 明确写了「强制只会催生这类无信息噪音」。
2. **可被删代码刷绿**：删掉一个没写 docstring 的函数，覆盖率同样上升。
   百分比衡量的是分母与分子的比，不是"有没有新增欠账"。
3. **与 §6.3 的分级豁免直接冲突**：存量有 51 处缺失，其中大多是 dunder /
   单行 getter / `_cb` 回调等**规范明确免写**的对象。一刀切卡 100% 会逼人
   要么批量刷噪音、要么给这些对象硬凑一句 —— 两条都在破坏规范本身。

增量口径只问一件事：**你这次新加的函数，该写的写了吗？** 存量欠账另行三清点，
不在提交钩子里拦（否则"改一行"的提交会被 51 处历史欠账堵死，重演孤儿闸门
"全量搬进钩子堵死提交通道"那个坑）。

判定口径（逐字对齐 CONTRIBUTING §6.3）
--------------------------------------
强制：公开 API（名字不以 `_` 开头）**或** 函数体 ≥ 10 行。
免写：dunder（`__x__`）、测试函数（`test_` 开头）、`_cb` 后缀回调。

⚠ 判据**不覆盖** §6.3 里"含隐藏约束 / 顺序依赖 / 副作用 / 被跨模块调用"这几项 ——
它们无法机械判定，靠评审，不靠脚本。**别把"脚本没报"当成"规范满足了"**。

用法
----
  py -3 tools/_verify_docstring_new_defs.py --selftest     # 判据判别力自检
  py -3 tools/_verify_docstring_new_defs.py                # 查本次暂存区（pre-commit 口径）

退出码：0 = 通过（或无 src 文件被暂存）；2 = 新增定义缺 docstring；3 = 判据自检失败。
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
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 函数体达到这么多行即属 §6.3 的「强制」档（≥ 10 行）
LONG_BODY_LINES = 10


class _Def:
    """一个函数/类定义的可判定事实。"""

    def __init__(self, qualname: str, has_doc: bool, nlines: int):
        self.qualname = qualname
        self.has_doc = has_doc
        self.nlines = nlines

    @property
    def name(self) -> str:
        return self.qualname.rsplit(".", 1)[-1]

    def must_have_doc(self) -> bool:
        """按 §6.3 判定：是否属于**强制**档。

        只覆盖可机械判定的两条（公开 API / 长函数），其余靠评审。
        """
        n = self.name
        if n.startswith("__") and n.endswith("__"):
            return False                      # dunder：免写
        if n.startswith("test_"):
            return False                      # 测试用例：免写
        if n.endswith("_cb"):
            return False                      # wx 式回调：免写
        if not n.startswith("_"):
            return True                       # 公开 API：强制
        return self.nlines >= LONG_BODY_LINES  # 私有但够长：强制


def collect_defs(source: str) -> dict[str, _Def]:
    """解析源码，返回 ``{qualname: _Def}``。语法错误返回空 dict（由调用方处理）。"""
    tree = ast.parse(source)
    out: dict[str, _Def] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qn = prefix + child.name
                nlines = int(getattr(child, "end_lineno", child.lineno) or child.lineno) \
                    - child.lineno + 1
                out[qn] = _Def(qn, ast.get_docstring(child) is not None, nlines)
                walk(child, qn + ".")
            elif isinstance(child, (ast.Module,)):
                walk(child, prefix)
            else:
                # 只沿「不构成 qualname 前缀」的容器继续下钻（if/try/with 里的 def）
                walk(child, prefix)

    walk(tree, "")
    return out


def find_violations(index_src: str, head_src: str | None) -> list[str]:
    """对比「本次暂存的内容」与「HEAD 的内容」，只判**新增**定义。

    `head_src` 为 None 表示新文件 —— 此时文件内全部定义都算新增。
    """
    try:
        new_defs = collect_defs(index_src)
    except SyntaxError as exc:
        return ["暂存内容无法解析（%r）—— 不可判定，不得当作通过" % (exc,)]
    old_defs = collect_defs(head_src) if head_src else {}
    added = [d for qn, d in new_defs.items() if qn not in old_defs]
    return [d.qualname for d in added if d.must_have_doc() and not d.has_doc]


def _selftest() -> list[str]:
    """判据判别力自检：每条都必须落到预期分支。"""
    bad: list[str] = []

    def check(src: str, expect: list[str], why: str) -> None:
        got = find_violations(src, None)
        if sorted(got) != sorted(expect):
            bad.append("%s：期望 %s，实得 %s" % (why, expect, got))

    # 公开函数缺 docstring → 必须判红
    check("def foo():\n    return 1\n", ["foo"], "公开函数缺 docstring")
    # 公开函数有 docstring → 放行
    check('def foo():\n    """说明。"""\n    return 1\n', [], "公开函数有 docstring")
    # dunder → 免写
    check("def __str__(self):\n    return ''\n", [], "dunder 免写")
    # 测试函数 → 免写
    check("def test_x():\n    assert True\n", [], "测试函数免写")
    # _cb 回调 → 免写
    check("def on_click_cb():\n    pass\n", [], "_cb 回调免写")
    # 私有短函数 → 建议档，不拦
    check("def _helper():\n    return 1\n", [], "私有短函数属建议档")
    # 私有长函数（≥10 行）→ 强制
    long_body = "def _big():\n" + "".join("    x = %d\n" % i for i in range(12))
    check(long_body, ["_big"], "私有但 ≥10 行 → 强制")
    # 类同样适用
    check("class Foo:\n    pass\n", ["Foo"], "公开类缺 docstring")

    # 新增检测：HEAD 里**已经缺 docstring** 的存量欠账，不该被本次提交拦下。
    # ⚠ 这条必须让旧函数也缺 docstring —— 若旧函数带 docstring，「判全部定义」
    #   与「只判新增」会得到相同结果，本用例就失去判别力（实测过，确实恒绿）。
    head = "def foo():\n    return 1\n"
    idx = head + "\ndef bar():\n    return 2\n"
    got = find_violations(idx, head)
    if got != ["bar"]:
        bad.append("新增检测：存量欠账 foo 不该被拦，只应报新增的 bar，实得 %s" % got)

    # 语法错误必须"不可判定"，不得静默放行
    got = find_violations("def broken(:\n", None)
    if len(got) != 1 or "不可判定" not in got[0]:
        bad.append("语法错误应报不可判定，实得 %s" % got)

    return bad


def _staged_src_files() -> list[str] | None:
    """本次暂存的 src/**/*.py。返回 None 表示 git 读取失败（不可判定）。

    ⚠ **不要用 git 的 pathspec 去筛**（如 `-- "src/**/*.py"`）：git 默认 pathspec 里
    `*` 不跨越 `/`，`src/**/*.py` 实际只匹配到 `src/<一层>/<file>.py`，
    **直接放在 `src/` 下的文件会被整段漏掉**（实测 `src/_probe.py` 判成"无文件"⇒ SKIP）。
    这里改为取全量清单再在 Python 侧过滤 —— 过滤逻辑可见、可测、不受 pathspec 方言影响。
    """
    try:
        p = subprocess.run(["git", "diff", "--cached", "--name-only"],
                           cwd=_ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        if p.returncode != 0:
            return None
        return [ln.strip() for ln in (p.stdout or "").splitlines()
                if ln.strip().startswith("src/") and ln.strip().endswith(".py")]
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="docstring 增量守卫（CONTRIBUTING §6.3）")
    ap.add_argument("--selftest", action="store_true", help="只跑判据判别力自检")
    args = ap.parse_args()

    print("===== _verify_docstring_new_defs =====")
    bad = _selftest()
    if bad:
        print("  判据自检失败（判据本身失效，停止检查）：")
        for b in bad:
            print("    -", b)
        return 3
    print("  判据自检：11 类样本全部符合预期 ✓")
    if args.selftest:
        print("----- 结果：PASS（仅判据自检）-----")
        return 0

    files = _staged_src_files()
    if files is None:
        print("  不可判定：git 暂存区读不到 —— 拒绝静默放行")
        print("----- 结果：REFUSE（退出码 2）-----")
        return 2
    if not files:
        print("  本次暂存无 src/*.py ── SKIP")
        print("----- 结果：SKIP（退出码 0）-----")
        return 0

    violations: list[str] = []
    for rel in files:
        def _show(rev: str) -> tuple[str | None, bool]:
            p = subprocess.run(["git", "show", "%s:%s" % (rev, rel)], cwd=_ROOT,
                               capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
            return (p.stdout if p.returncode == 0 else None), p.returncode == 0

        idx_src, ok = _show("")
        if not ok or idx_src is None:
            # 与孤儿闸门同口径：索引内容读不到 ≠ 干净
            violations.append("%s：索引内容不可判定" % rel)
            continue
        head_src, _ = _show("HEAD")
        for qn in find_violations(idx_src, head_src if head_src else None):
            violations.append("%s :: %s" % (rel, qn))

    if violations:
        print("  本次提交新增的下列定义缺 docstring（CONTRIBUTING §6.3「强制」档）：")
        for v in violations:
            print("    -", v)
        print("  提示：只判**新增**定义；存量欠账不在本钩子范围内（见 TODO 的三清清单）。")
        print("----- 结果：FAIL（退出码 2）-----")
        return 2
    print("  本次暂存 %d 个 src 文件，新增定义均已按 §6.3 写 docstring ✓" % len(files))
    print("----- 结果：PASS（退出码 0）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
