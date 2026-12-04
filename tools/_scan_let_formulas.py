# -*- coding: utf-8 -*-
"""T2 阶段 1 可行性探针：把"Python 侧自算抽样"的**工作量**从推测变成实测事实。

为什么要有这个探针（2026-10-20）
--------------------------------
T2 阶段 1 = 让 **Python 轨自己拥有抽样**（自己求值 LET 公式并写值）⇒ 这是
E1-b「本轮是否施加了修正」可判的**唯一本仓路径**（T1 提速**不**掌握抽样）。
但"Python 要能求值模板公式"到底要覆盖**多少种形态**、**多少条公式**、依赖链
有多深，此前只有**定性**判断（P7-4：业务逻辑在模板公式里）⇒ 不可排期。

本探针**只读**（不改任何工作簿），回答三个可排期的问题：
  ① **规模**：每张表有多少条公式、其中多少条是**含 RAND 的 LET 抽样式**；
  ② **形态数**：把公式里的列引用**归一化**后，抽样式一共有多少种**不同形态**
     ⇒ 这就是 Python 求值器必须覆盖的"公式子集"的大小（也是它的测试矩阵大小）；
  ③ **依赖深度**：抽样式的"基线"（上期值）是**静态值**还是**公式**
     ⇒ 前者 ⇒ Python 一次求值即可；后者 ⇒ 需要**递归求值**（成本阶梯）。

跑法（纯 CPU，只读，秒级）::

    web/backend/.venv/Scripts/python.exe tools/_scan_let_formulas.py
    web/backend/.venv/Scripts/python.exe tools/_scan_let_formulas.py --out logs/_let_scan.txt
    web/backend/.venv/Scripts/python.exe tools/_scan_let_formulas.py --full   # 形态全文（不截断）

退出码：0 = 扫描完成（**无论是否找到抽样式**；"没找到"同样是结论）；1 = 读不出夹具。
"""
from __future__ import annotations

import argparse
import collections
import os
import re
from pathlib import Path
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 列字母→列号：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本工具只转发）。
from monitor_tool.core.column_ref import col_index as _col_index  # noqa: E402

# 目标夹具：生产汇总表（首选，含真实分析表）+ 仓库标准模板（10 张监测表）
TARGETS = [
    ("生产汇总表", os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")),
    ("标准模板", os.path.join(_ROOT, "data", "templates", "模板.xlsm")),
]

# 归一化：把列引用（$A$1 / A1 / 相对偏移）压成占位符 ⇒ 同一"形态"只剩一个
_CELL = re.compile(r"\$?[A-Z]{1,3}\$?\d+")
_FUNC = re.compile(r"\b([A-Z]{2,})\s*\(")


def _normalize(formula: str) -> str:
    """把公式归一化成"形态"：列引用 ⇒ #，数字保留（步长等参数有意义）。"""
    return _CELL.sub("#", formula or "").strip()


def _tokens(formula: str) -> list[str]:
    return [m.group(1).upper() for m in _FUNC.finditer(formula or "")]


def _base_kind(ws, row: int, col: int, formula: str) -> str:
    """基线格的性质：**公式** / **静态值** / **空**。

    为什么必须量它（2026-10-20 补）：抽样式公式的基线（上期值）若本身是**公式**，
    Python 侧就不能"再求值一次"（那是**整段历史**的链）⇒ 但可以**读它的缓存值**
    （openpyxl data_only=True）⇒ 只需**一次**求值（新列）⇒ 代价 = 读基线 + 算新值。
    ⇒ 代价的关键前提是"基线缓存值是**新鲜的**"（否则新值跟着错）⇒ 那由
    A1 平移不变量兜底（见 tests/verify_shift_invariant.py）。
    """
    refs = _CELL.findall(formula or "")
    if not refs:
        return "无引用"
    kinds = set()
    for ref in refs:
        m = re.match(r"\$?([A-Z]{1,3})\$?(\d+)", ref)
        if not m:
            continue
        c = _col_index(m.group(1))
        r = int(m.group(2))
        try:
            v = ws.cell(row=r, column=c).value
        except Exception:  # noqa: BLE001
            kinds.add("读不到")
            continue
        if v is None:
            kinds.add("空")
        elif isinstance(v, str) and v.startswith("="):
            kinds.add("公式")
        else:
            kinds.add("静态值")
    return "、".join(sorted(kinds)) or "无引用"


def scan(path: str) -> dict:
    import openpyxl

    out = {
        "sheets": {},
        "sheet_shapes": {},
        "total_formulas": 0,
        "total_rand": 0,
        "shapes": collections.Counter(),
        "shape_examples": {},
        "shape_full": {},
        "funcs": collections.Counter(),
    }
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_vba=True)
    cellmap: dict[str, dict[tuple[int, int], object]] = {}
    samples: list[tuple[str, str, str]] = []
    try:
        for ws in wb.worksheets:
            n_formula = 0
            n_rand = 0
            n_sample = 0
            shapes_here: set[str] = set()
            cmap = cellmap.setdefault(ws.title, {})
            for row in ws.iter_rows():
                for c in row:
                    v = c.value
                    if v is None:
                        continue
                    cmap[(c.row, c.column)] = v
                    if not (isinstance(v, str) and v.startswith("=")):
                        continue
                    n_formula += 1
                    for t in _tokens(v):
                        out["funcs"][t] += 1
                    if "RAND(" not in v.upper():
                        continue
                    n_rand += 1
                    shape = _normalize(v)
                    shapes_here.add(shape)
                    out["shapes"][shape] += 1
                    out["shape_examples"].setdefault(shape, "%s!%s" % (ws.title, c.coordinate))
                    # 形态**全文**（归一化）与**原文**（含真实列引用）——
                    # A 层求值器要按"真实列引用"读基线（如 OFFSET(#,0,5) = 右移 5 列），
                    # 只留归一化文本会丢掉这个信息 ⇒ 两个都存。
                    out["shape_full"].setdefault(shape, v)
                    samples.append((ws.title, c.coordinate, v))
                    n_sample += 1
            out["sheets"][ws.title] = (n_formula, n_rand, n_sample)
            out["sheet_shapes"][ws.title] = len(shapes_here)
            out["total_formulas"] += n_formula
            out["total_rand"] += n_rand
    finally:
        wb.close()
    # ---- 基线性质（静态值 / 公式）—— 决定 Python 侧要不要递归求值 ----
    kinds: collections.Counter = collections.Counter()
    for sheet, coord, formula in samples:
        cm = cellmap.get(sheet, {})
        refs = _CELL.findall(formula or "")
        found = []
        for ref in refs:
            m = re.match(r"\$?([A-Z]{1,3})\$?(\d+)", ref)
            if not m:
                continue
            key = (int(m.group(2)), _col_index(m.group(1)))
            v = cm.get(key)
            if v is None:
                found.append("空")
            elif isinstance(v, str) and v.startswith("="):
                found.append("公式")
            else:
                found.append("静态值")
        kinds["、".join(sorted(set(found))) or "无引用"] += 1
    out["base_kinds"] = kinds
    return out


def report(label: str, path: str, r: dict, full: bool = False) -> list[str]:
    lines = ["=== %s：%s ===" % (label, os.path.basename(path))]
    lines.append("  工作表 %d 张 · 公式 %d 条 · 含 RAND 的公式 %d 条"
                 % (len(r["sheets"]), r["total_formulas"], r["total_rand"]))
    lines.append("  %-14s %8s %8s %8s" % ("表", "公式", "含RAND", "形态数"))
    for sheet, (nf, nr, ns) in r["sheets"].items():
        if nf == 0:
            continue
        lines.append("  %-14s %8d %8d %8d"
                     % (sheet, nf, nr, r["sheet_shapes"].get(sheet, 0)))
    lines.append("  全部抽样式的**归一化形态**数：%d" % len(r["shapes"]))
    lines.append("  抽样式的**基线格性质**（静态值 / 公式 / 空）：%s"
                 % ("、".join("%s×%d" % (k, v) for k, v in r.get("base_kinds", {}).most_common())
                    or "（无）"))
    lines.append("  出现过的函数（按次数）：%s"
                 % ", ".join("%s×%d" % (k, v) for k, v in r["funcs"].most_common(14)))
    for shape, n in r["shapes"].most_common(6):
        lines.append("    形态×%d  例：%s" % (n, r["shape_examples"].get(shape, "")))
        if full:
            lines.append("      【归一化全文】%s" % (shape,))
            lines.append("      【原文全文】%s" % (r.get("shape_full", {}).get(shape, ""),))
        else:
            lines.append("      %s" % (shape[:150],))
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="T2 阶段 1 可行性探针（只读）")
    ap.add_argument("--out", default=None, help="同时写一份到该文件")
    ap.add_argument("--full", action="store_true",
                    help="打印形态**全文**（不截断；A 层求值器按原文取真实列引用）")
    args = ap.parse_args(argv)

    lines: list[str] = []
    found = 0
    for label, path in TARGETS:
        if not os.path.exists(path):
            lines.append("=== %s：不在场（跳过）===" % label)
            continue
        try:
            r = scan(path)
        except Exception as exc:  # noqa: BLE001
            lines.append("=== %s：读不出（%r）===" % (label, exc))
            continue
        found += 1
        lines.extend(report(label, path, r, full=args.full))
    text = "\n".join(lines)
    print(text)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with Path(args.out).open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
        print("\n已写入 %s" % args.out)
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main())
