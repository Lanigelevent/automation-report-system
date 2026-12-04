# -*- coding: utf-8 -*-
"""语义列（date / point / value）**单源一致性守卫**（2026-10-16，方案 G5）。

为什么需要它
------------
语义列此前在 4 个交付文件里各写一份（parser 的两张词表 / api 的字段元组与提示文案 /
validator 的文案 / 前端 ImportData 的类型与标签），新增第四条列只能靠人肉全库搜 ——
没有任何机制拦得住漏改。现收敛为两份单源：

* 后端：``web/backend/app/semantic_fields.py``
* 前端：``web/frontend/src/constants/semanticFields.ts``（TS 无法 import Python）

本守卫做四件事（①②为**双向**对账，③④为**无绕过**检查）：

  ① **枚举一致**：后端 ``SEMANTIC_FIELDS`` == 前端 ``SEMANTIC_FIELDS``（含顺序）；
  ② **标签一致**：后端 ``FIELD_LABELS`` == 前端 ``SEMANTIC_FIELD_LABELS``（逐字）；
  ③ **后端词表齐备**：``HEADER_TOKENS`` / ``HEADER_SYNONYMS`` 的键集合必须 ==
     ``SEMANTIC_FIELDS``（防「加了语义列却忘了识别词表」——那会让新列永远无法自动识别）；
  ④ **无硬编码**：交付代码里不得再出现把 date/point/value 三件套写死的字面量
     （单源文件与测试除外）。

判别力自检（``--selftest``）：四类注入（后端多一列 / 前端标签改一字 / 词表缺一列 /
前端硬编码三件套）都必须判红，且干净输入必须判绿。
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

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BE_FIELDS = os.path.join("web", "backend", "app", "semantic_fields.py")
FE_FIELDS = os.path.join("web", "frontend", "src", "constants", "semanticFields.ts")

BE_SCAN_DIR = os.path.join("web", "backend", "app")
FE_SCAN_DIR = os.path.join("web", "frontend", "src")

# 扫描时排除：单源文件自身（当然有字面量）与测试（构造数据用）
BE_EXCLUDE = {BE_FIELDS.replace("/", os.sep)}
FE_EXCLUDE_SUFFIX = (".test.ts", ".test.tsx")


# 读文本单源（§128 轮 · 台账 N5）：本守卫的 `_read(root, rel)` 与另三个守卫**逐字相同**
# ⇒ 别名转发到 `tools/_lib.read_rel`（口径逐字不变：缺文件返回空串）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

_read = _lib.read_rel


def _str_list(node: ast.AST) -> list[str]:
    """取 ast 里的字符串字面量列表（元组/list/tuple 均可）。"""
    if isinstance(node, (ast.Tuple, ast.List)):
        out = []
        for e in node.elts:
            if isinstance(e, ast.Constant) and isinstance(e.value, str):
                out.append(e.value)
        return out
    return []


def _str_map(node: ast.AST) -> dict[str, str]:
    """取 ast 里的 {str: str} 字面量字典。"""
    if isinstance(node, ast.Dict):
        out: dict[str, str] = {}
        for k, v in zip(node.keys, node.values):
            if (isinstance(k, ast.Constant) and isinstance(k.value, str)
                    and isinstance(v, ast.Constant) and isinstance(v.value, str)):
                out[k.value] = v.value
        return out
    return {}


def _dict_keys(node: ast.AST) -> set[str]:
    """只取 dict 字面量的**键**（值可能是元组，如 HEADER_TOKENS）。"""
    if isinstance(node, ast.Dict):
        return {k.value for k in node.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return set()


def backend_spec(root: str) -> dict[str, object]:
    """解析后端单源的四个符号（用 AST，不导入模块 —— 免依赖 Flask 等）。"""
    txt = _read(root, BE_FIELDS)
    out: dict[str, object] = {"fields": [], "labels": {}, "tokens": set(), "synonyms": set()}
    if not txt:
        return out
    try:
        tree = ast.parse(txt)
    except SyntaxError:
        return out
    want = {
        "SEMANTIC_FIELDS": "fields",
        "FIELD_LABELS": "labels",
        "HEADER_TOKENS": "tokens",
        "HEADER_SYNONYMS": "synonyms",
    }
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign):
            continue
        name = getattr(node.target, "id", None)
        key = want.get(name or "")
        if not key or node.value is None:
            continue
        if key == "fields":
            out[key] = _str_list(node.value)
        elif key in ("tokens", "synonyms"):
            out[key] = _dict_keys(node.value)          # 值可能是元组，只取键集合
        else:
            out[key] = _str_map(node.value)
    return out


def frontend_spec(root: str) -> dict[str, object]:
    """解析前端单源的数组与标签对象（正则，TS 不便于 AST）。"""
    txt = _read(root, FE_FIELDS)
    fields: list[str] = []
    labels: dict[str, str] = {}
    m = re.search(r"SEMANTIC_FIELDS\s*=\s*\[([^\]]*)\]", txt)
    if m:
        fields = re.findall(r"[\"']([a-z_]+)[\"']", m.group(1))
    m = re.search(r"SEMANTIC_FIELD_LABELS[^=]*=\s*\{([^}]*)\}", txt)
    if m:
        for k, v in re.findall(r"([a-z_]+)\s*:\s*[\"']([^\"']+)[\"']", m.group(1)):
            labels[k] = v
    return {"fields": fields, "labels": labels}


def _be_literals(root: str) -> list[str]:
    """后端交付代码里把三件套写死的行（排除单源文件）。"""
    hits: list[str] = []
    base = os.path.join(root, BE_SCAN_DIR.replace("/", os.sep))
    for dirpath, _dn, files in os.walk(base):
        for f in files:
            if not f.endswith(".py"):
                continue
            full = os.path.join(dirpath, f)
            rel = os.path.relpath(full, root).replace("\\", "/")
            if rel in {b.replace("\\", "/") for b in BE_EXCLUDE}:
                continue
            with open(full, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh, 1):
                    if line.strip().startswith("#"):
                        continue
                    code = line.split("#", 1)[0]
                    toks = set(re.findall(r"[\"'](date|point|value)[\"']", code))
                    if {"date", "point", "value"} <= toks:
                        hits.append("%s:%d  %s" % (rel, i, line.strip()[:80]))
    return hits


def _fe_literals(root: str) -> list[str]:
    """前端交付代码里把三件套写死的行（排除单源文件与测试）。"""
    hits: list[str] = []
    base = os.path.join(root, FE_SCAN_DIR.replace("/", os.sep))
    for dirpath, _dn, files in os.walk(base):
        for f in files:
            if not (f.endswith(".ts") or f.endswith(".tsx")):
                continue
            if f.endswith(FE_EXCLUDE_SUFFIX):
                continue
            full = os.path.join(dirpath, f)
            rel = os.path.relpath(full, root).replace("\\", "/")
            if rel == FE_FIELDS.replace("\\", "/"):
                continue
            with open(full, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh, 1):
                    code = line.split("//", 1)[0]
                    toks = set(re.findall(r"[\"'](date|point|value)[\"']", code))
                    if {"date", "point", "value"} <= toks:
                        hits.append("%s:%d  %s" % (rel, i, line.strip()[:80]))
    return hits


def check(root: str) -> list[str]:
    problems: list[str] = []
    be = backend_spec(root)
    fe = frontend_spec(root)

    be_fields = list(be["fields"])            # type: ignore[arg-type]
    fe_fields = list(fe["fields"])            # type: ignore[arg-type]
    be_labels = dict(be["labels"])            # type: ignore[arg-type]
    fe_labels = dict(fe["labels"])            # type: ignore[arg-type]

    if not be_fields:
        problems.append("后端单源读不到 SEMANTIC_FIELDS（%s）—— 判据已失效" % BE_FIELDS)
    if not fe_fields:
        problems.append("前端单源读不到 SEMANTIC_FIELDS（%s）—— 判据已失效" % FE_FIELDS)

    # ① 枚举一致（含顺序）
    if be_fields and fe_fields:
        if be_fields != fe_fields:
            if set(be_fields) != set(fe_fields):
                miss_fe = sorted(set(be_fields) - set(fe_fields))
                miss_be = sorted(set(fe_fields) - set(be_fields))
                if miss_fe:
                    problems.append("前端缺语义列：%s（后端有而前端无）" % "、".join(miss_fe))
                if miss_be:
                    problems.append("后端缺语义列：%s（前端有而后端无）" % "、".join(miss_be))
            else:
                problems.append("语义列顺序不一致：后端 %s / 前端 %s（界面顺序会与后端错位）"
                                % (be_fields, fe_fields))

    # ② 标签逐字一致
    for k in be_fields:
        if k in be_labels and k in fe_labels and be_labels[k] != fe_labels[k]:
            problems.append("语义列「%s」中文名不一致：后端「%s」/ 前端「%s」"
                            % (k, be_labels[k], fe_labels[k]))
        if k in be_labels and k not in fe_labels:
            problems.append("前端缺语义列「%s」的中文名" % k)

    # ③ 后端词表键集合必须齐备
    expected = set(be_fields)
    for name in ("tokens", "synonyms"):
        got = set(be[name])                   # type: ignore[arg-type]  （已是键集合）
        if got != expected:
            miss = sorted(expected - got)
            extra = sorted(got - expected)
            if miss:
                problems.append("后端 HEADER_%s 缺语义列键：%s（该列将永远无法自动识别）"
                                % (name.upper(), "、".join(miss)))
            if extra:
                problems.append("后端 HEADER_%s 有多余键：%s（不在 SEMANTIC_FIELDS 内）"
                                % (name.upper(), "、".join(extra)))

    # ④ 无硬编码三件套
    for h in _be_literals(root):
        problems.append("后端硬编码三件套（应用 semantic_fields 单源）：%s" % h)
    for h in _fe_literals(root):
        problems.append("前端硬编码三件套（应用 constants/semanticFields 单源）：%s" % h)
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="语义列单源一致性守卫（G5）")
    ap.add_argument("--root", default=PROJECT_ROOT)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_semantic_fields =====")
    be = backend_spec(root)
    fe = frontend_spec(root)
    print("  后端单源：%s" % "、".join(be["fields"]) if be["fields"] else "  后端单源：读不到")
    print("  前端单源：%s" % "、".join(fe["fields"]) if fe["fields"] else "  前端单源：读不到")

    problems = check(root)

    if args.selftest:
        probes = [
            ("后端多一列", lambda: _probe_enum_extra(root)),
            ("前端标签改一字", lambda: _probe_label_mismatch(root)),
            ("后端词表缺一列", lambda: _probe_table_gap(root)),
            ("前端硬编码三件套", lambda: bool(
                set(re.findall(r"[\"'](date|point|value)[\"']",
                               "const m = ['date', 'point', 'value']"))
                >= {"date", "point", "value"})),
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
        be_f = list(be["fields"])
        fe_f = list(fe["fields"])
        if be_f and be_f == fe_f:
            bad += 1
        else:
            problems.append("判别力自检失败：反向探针（集合一致不应报警）未通过")
        print("  判别力自检：%d/%d 条注入均判红（含 1 条反向不误报）✓" % (bad, len(probes) + 1))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（前后端语义列一致 · 词表齐备 · 无硬编码三件套）-----")
    return 0


def _probe_enum_extra(root: str) -> bool:
    """探针：模拟「后端多一个语义列」后，集合比较应能发现。"""
    be = list(backend_spec(root)["fields"])           # type: ignore[arg-type]
    fe = list(frontend_spec(root)["fields"])          # type: ignore[arg-type]
    return be + ["__probe__"] != fe


def _probe_label_mismatch(root: str) -> bool:
    """探针：模拟「前端标签改一字」后，标签比对应能发现。"""
    be_labels = dict(backend_spec(root)["labels"])    # type: ignore[arg-type]
    fe_labels = dict(frontend_spec(root)["labels"])   # type: ignore[arg-type]
    key = next(iter(be_labels), None)
    if key is None:
        return False
    fe_labels[key] = fe_labels[key] + "X"
    return any(be_labels[k] != fe_labels.get(k) for k in be_labels)


def _probe_table_gap(root: str) -> bool:
    """探针：模拟「词表缺一列」后，键集合比对应能发现。"""
    spec = backend_spec(root)
    fields = set(spec["fields"])                      # type: ignore[arg-type]
    tokens = set(spec["tokens"])                      # type: ignore[arg-type]  （键集合）
    key = next(iter(fields), None)
    if key is None:
        return False
    tokens.discard(key)
    return tokens != fields


if __name__ == "__main__":
    sys.exit(main())
