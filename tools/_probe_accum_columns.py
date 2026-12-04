# -*- coding: utf-8 -*-
"""R2-1 V3-V5 限差类判据的**前置勘察**：每张表"哪一列是累计量"。

为什么必须先勘察
----------------
路线图 §R2-3 的 V3/V4/V5 三条限差类判据都要求知道**哪一列是累计量**：

  · V3：`|本次 − 上次累计| ≤ MaxDeviationNow`
  · V4：`|本次 − 初始累计| ≤ MaxDeviation`
  · V5：`累计_new ≈ 累计_prev + 增量`

而**随机列因表而异**（位移 F/G、轴力 OFFSET+RAND、测斜 H 列高斯）⇒
**不得硬编码列布局**。正确做法是像宏那样"**先定位含随机函数的公式列**"再推导。

本脚本做的是**只读勘察**（openpyxl 读公式，不跑 WPS、不改任何文件）：
  ① 逐表列出**数据行**（表头行之后）里哪些列是**公式列**、哪些是**常量列**；
  ② 标出公式里**引用了随机函数**的列（宏写值的落点 ⇒ "本次值"列）；
  ③ 标出公式形如 `=X + Y` / `=SUM(...)` 的**跨列引用**列（⇒ 候选"累计列"），
     并给出它引用了哪几列（增量列 / 上期列）。
输出用于**人工确认**"累计量 = 哪一列"，再决定 V3-V5 的实现口径。

跑法：``web/backend/.venv/Scripts/python.exe tools/_probe_accum_columns.py``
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


import datetime as _dt
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 列号→列字母：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本工具只转发）。
from monitor_tool.core.column_ref import col_letter as _col_letter  # noqa: E402

TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")

# 宏写值时用到的随机函数（与 core/random_inject.py 的口径一致：RAND / RANDint 风格）
_RAND = re.compile(r"\b(RAND|RANDBETWEEN|RANDint|RND)\b", re.IGNORECASE)
# 跨列引用：=B5+C5 / =SUM(B5:C5) / =B5-C5
_ADD = re.compile(r"=\s*\$?([A-Z]{1,2})\$?\d+\s*([+\-])\s*\$?([A-Z]{1,2})\$?\d+")
_SUM = re.compile(r"=\s*SUM\(", re.IGNORECASE)
_REF = re.compile(r"\$?([A-Z]{1,2})\$?\d+")


def analyze(path: str) -> None:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=False, read_only=False)
    try:
        print("模板：%s" % path)
        print("工作表：%d 张\n" % len(wb.sheetnames))
        for name in wb.sheetnames:
            ws = wb[name]
            # 表头行 = 第一行里出现 ≥2 个日期的行（与 core/readback.py 的判据同思路）
            hdr = None
            for r in range(1, min(ws.max_row, 12) + 1):
                dates = 0
                for c in range(1, min(ws.max_column, 40) + 1):
                    v = ws.cell(row=r, column=c).value
                    if isinstance(v, (_dt.date, _dt.datetime)):
                        dates += 1
                    elif isinstance(v, str) and re.search(r"\d{4}-\d{1,2}-\d{1,2}", v):
                        dates += 1
                if dates >= 2:
                    hdr = r
                    break
            if hdr is None:
                print("  %-22s （未找到日期表头行，跳过）" % name)
                continue
            cols: dict[int, dict] = {}
            for r in range(hdr + 1, min(ws.max_row, hdr + 60) + 1):
                for c in range(1, min(ws.max_column, 40) + 1):
                    v = ws.cell(row=r, column=c).value
                    if v is None:
                        continue
                    d = cols.setdefault(c, {"formula": 0, "const": 0, "rand": False,
                                            "add": [], "refs": set(),
                                            "tol_now": False, "tol_cum": False, "corr": False})
                    if isinstance(v, str) and v.startswith("="):
                        d["formula"] += 1
                        if _RAND.search(v):
                            d["rand"] = True
                        # 【2026-10-20】限差相关的三个标记 —— 用来查实
                        #   「限差是模板公式在判、且会把越限差的值自动修正掉」
                        #   （路线图 §十七.6 的依据）。
                        if "MaxDeviationNow" in v:
                            d["tol_now"] = True
                        if re.search(r"MaxDeviation(?!Now)", v):
                            d["tol_cum"] = True
                        if "CorrectionStep" in v:
                            d["corr"] = True
                        m = _ADD.match(v.strip())
                        if m:
                            d["add"].append((m.group(1), m.group(3)))
                        for mm in _REF.finditer(v):
                            d["refs"].add(mm.group(1))
                    elif not isinstance(v, str) or not v.startswith("="):
                        # 文本型表头/说明行不计入常量
                        if not isinstance(v, str):
                            d["const"] += 1
            if not cols:
                print("  %-22s （数据行无内容）" % name)
                continue
            print("  %-22s 表头行=%d" % (name, hdr))
            for c in sorted(cols):
                d = cols[c]
                if not (d["formula"] or d["const"]):
                    continue
                letter = _col_letter(c)
                tags = []
                if d["rand"]:
                    tags.append("含随机")
                if d["tol_now"]:
                    tags.append("限差MaxDeviationNow")
                if d["tol_cum"]:
                    tags.append("限差MaxDeviation")
                if d["corr"]:
                    tags.append("自动修正CorrectionStep")
                if d["add"]:
                    pairs = sorted(set(d["add"]))
                    tags.append("跨列加减=" + ",".join("%s%s%s" % (a, op, b) for a, op, b in pairs))
                if _SUM.search(""):
                    pass
                if d["formula"] and d["const"]:
                    kind = "公式%d/常量%d" % (d["formula"], d["const"])
                elif d["formula"]:
                    kind = "公式%d" % d["formula"]
                else:
                    kind = "常量%d" % d["const"]
                print("      %-3s %-12s %s"
                      % (letter, kind, "；".join(tags) if tags else ""))
            print()
    finally:
        wb.close()


if __name__ == "__main__":
    if not os.path.isfile(TPL):
        print("SKIP 缺少模板：%s" % TPL)
        sys.exit(2)
    analyze(TPL)
