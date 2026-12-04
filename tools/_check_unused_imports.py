# -*- coding: utf-8 -*-
"""静态检查包内未使用导入（AST 实现，零第三方依赖）。

相比朴素 grep，本检查器处理了三件会让结果严重虚高的事：

  1. ``from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass
`` —— 按设计"用不到"，必须豁免；
  2. **跨模块 re-export** —— 本项目是"行为中性拆分"产物，各模块保留了原巨型导入头，
     A 模块的很多名字是专门留给 B 模块 ``from A import X`` 的（例：run_core 末尾
     ``from monitor_tool.core.sheet_sync import _last_row, _safe_com_val``）。
     直接删会在导入期炸掉，因此本检查器先建"被别人 import 走的名字"集合再判定；
  3. ``from x import *`` —— 无法静态判定，单独列出不参与统计。

用法： py -3 tools/_check_unused_imports.py [包目录]
退出码：0（本工具只报告，不自动改；删除动作由人工按报告执行并跑测试验证）
"""
import ast
import os
import sys

PKG_ROOT_NAME = "monitor_tool"
# 标准布局重构后，包实际位于 src/monitor_tool（tools/ 是其兄弟目录）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG_DIR = os.path.join(PROJECT_ROOT, "src", "monitor_tool")


def find_py_files(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git")]
        for fn in sorted(filenames):
            if fn.endswith(".py"):
                out.append(os.path.join(dirpath, fn))
    return out


def dotted_of(path):
    """monitor_tool/core/sheet_sync.py -> monitor_tool.core.sheet_sync"""
    rel = os.path.relpath(path)
    parts = rel.replace("\\", "/").split("/")
    try:
        i = parts.index(PKG_ROOT_NAME)
    except ValueError:
        return None
    parts = parts[i:]
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
    else:
        parts[-1] = parts[-1][:-3]
    return ".".join(parts)


def build_reexport_map(files, dotted_to_file):
    """返回 {被导入方 dotted: set(名字)} —— 别人从该模块 import 走的本地名。"""
    reexport = {}
    for path in files:
        try:
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            tree = ast.parse(src, filename=path)
        except (SyntaxError, OSError):
            continue
        here_dir = os.path.dirname(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module and not node.level:
                continue
            # 解析目标模块 dotted
            if node.level:
                base_dir = here_dir
                for _ in range(node.level - 1):
                    base_dir = os.path.dirname(base_dir)
                mod_parts = (dotted_of(base_dir) or "").split(".") if base_dir else []
                if node.module:
                    mod_parts = mod_parts + node.module.split(".")
                target = ".".join(p for p in mod_parts if p)
            else:
                target = node.module or ""
            # 目标可能指向子模块（from pkg import sub_mod）
            cand = dotted_to_file.get(target)
            if cand is None and target.startswith(PKG_ROOT_NAME):
                # from monitor_tool.core.sheet_sync import X
                cand = dotted_to_file.get(target)
            if cand is None:
                continue
            target_dotted = dotted_of(cand)
            if not target_dotted:
                continue
            names = reexport.setdefault(target_dotted, set())
            for a in node.names:
                if a.name != "*":
                    names.add(a.asname or a.name)
    return reexport


def collect_bound(tree):
    bound, stars = {}, []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                local = a.asname.split(".")[0] if a.asname else a.name.split(".")[0]
                bound[local] = (node.lineno, "import %s" % a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue                      # 豁免：按设计不被"使用"
            for a in node.names:
                if a.name == "*":
                    stars.append((node.lineno, node.module or "." * (node.level or 1)))
                    continue
                local = a.asname or a.name
                bound[local.split(".")[0]] = (
                    node.lineno, "from %s import %s" % (node.module or "", a.name))
    return bound, stars


def collect_used(tree, skip):
    used = set()
    for node in ast.walk(tree):
        if node in skip:
            continue
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            cur = node
            while isinstance(cur, ast.Attribute):
                cur = cur.value
            if isinstance(cur, ast.Name):
                used.add(cur.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            used.add(node.value)          # 覆盖 __all__ 字符串
    return used


def check_file(path, reexport_for_this):
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    tree = ast.parse(src, filename=path)
    import_nodes = [n for n in ast.walk(tree)
                    if isinstance(n, (ast.Import, ast.ImportFrom))]
    bound, stars = collect_bound(tree)
    used = collect_used(tree, set(import_nodes)) | set(reexport_for_this)
    unused = sorted((v[0], k, v[1]) for k, v in bound.items() if k not in used)
    return unused, stars


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else PKG_DIR
    files = find_py_files(root)
    dotted_to_file = {}
    for p in files:
        d = dotted_of(p)
        if d:
            dotted_to_file[d] = p
    reexport = build_reexport_map(files, dotted_to_file)

    total = 0
    star_files = 0
    for p in files:
        d = dotted_of(p) or ""
        try:
            unused, stars = check_file(p, reexport.get(d, set()))
        except SyntaxError as e:
            print("  !! %s -> 语法错误: %s" % (p, e))
            continue
        if stars:
            star_files += 1
            print("  ~~ %s -> from %s import * （无法静态判定，已跳过统计）"
                  % (p, ", ".join(m for _, m in stars)))
        if unused:
            total += len(unused)
            print("  %s" % p)
            for lineno, name, stmt in unused:
                print("      L%-4d %-26s (%s)" % (lineno, name, stmt))
    print("-" * 62)
    print("文件数 %d，含 import * 的 %d 个" % (len(files), star_files))
    print("未使用导入合计：%d  （删除前务必重跑 tests/run_all_tests.py）" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
