#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真机探针：观测**宏插入日期列时，抽样列（LET+RAND）怎么移动**。

为什么需要这个探针（2026-10-20）
--------------------------------
T2 阶段 1 A 层切片②要"把 Python 轨自算的抽样值写进**本期新列**"
⇒ 必须先知道**"本期新列"是哪一列**。而台账已查实：

  · 生产汇总表「垂直位移」：`MN..MS` 日期列 → `MT` 空 → **`MU` = LET 抽样列**
    → `MV` 点号 → `MW` 变化速率 → `MX` 本次变量；
  · 标准模板「墙顶水平位移」：`C/D` 日期列 → **`G` = LET 抽样列** → …

⇒ 「值区」在**日期区右侧**（宏在日期区插列 ⇒ **值区列号整体右移**）
⇒ 且抽样列的**表头是公式**（`MU1 = =NJ2`）**不是文本**
⇒ ⇒ 🔴 **"按表头文本定位本期新列"不成立**。

本探针**只观测、不接线**（不改任何产品代码、不改用户的原始文件）：
在**副本**上跑一次宏 ⇒ 记录宏前/后"含 RAND 的列"的列号与表头 ⇒ 给出
"本期新列"到底该怎么定位的**事实依据**。

跑法（需真机 WPS，机器须空闲）::

    web/backend/.venv/Scripts/python.exe tools/_probe_macro_columns.py
    web/backend/.venv/Scripts/python.exe tools/_probe_macro_columns.py --prod

退出码：0 = 观测完成；2 = 环境不具备（显式 SKIP）。
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
MACRO = "一键合并执行"


def _sampling_columns(path: str) -> dict:
    """扫出每张表"含 RAND 的公式"所在的列（列号 + 该列第 1 行的表头/公式）。"""
    import openpyxl
    from openpyxl.utils import get_column_letter as CL

    out: dict = {}
    wb = openpyxl.load_workbook(path, data_only=False, read_only=False)
    try:
        for ws in wb.worksheets:
            if ws.max_column > 2000 or ws.max_row > 3000:
                continue                       # 幻影 UsedRange ⇒ 跳过（不拖死）
            hits: dict[int, str] = {}
            for row in ws.iter_rows():
                for c in row:
                    v = c.value
                    if isinstance(v, str) and v.startswith("=") and "RAND(" in v.upper():
                        hits.setdefault(c.column, "")
            if not hits:
                continue
            hdr = {}
            for col in hits:
                h = ws.cell(row=1, column=col).value
                hdr[col] = "" if h is None else str(h)
            out[ws.title] = {
                "cols": sorted(hits),
                "letters": [CL(c) for c in sorted(hits)],
                "header": {CL(c): hdr[c] for c in sorted(hits)},
                "max_col": ws.max_column,
            }
    finally:
        wb.close()
    return out


def _observe(src: str, label: str) -> dict:
    """在副本上跑一次宏，返回宏前/后的列观测。"""
    import monitor_tool.core.run_core as rc

    work = tempfile.mkdtemp(prefix="_probe_cols_")
    copy = os.path.join(work, os.path.basename(src))
    shutil.copy2(src, copy)
    try:
        before = _sampling_columns(copy)
        with contextlib.suppress(Exception):
            rc.RunHooks()
        res = rc.run_core(rc.RunConfig(
            template_path=copy, macro=MACRO,
            config_values={}, sheet_values={}, config_label_map={},
            daily_path=None, export_pdf=False, pdf_append_date=False,
            rounds=1, sleep_scale=0.5))
        after = _sampling_columns(copy)
        print("=== %s（macro_ok=%s saved_ok=%s）==="
              % (label, getattr(res, "macro_ok", None), getattr(res, "saved_ok", None)))
        for sheet in sorted(set(before) | set(after)):
            b = before.get(sheet, {})
            a = after.get(sheet, {})
            print("  表 %s" % sheet)
            print("    宏前 抽样列：%s（max_col=%s）" % (b.get("letters"), b.get("max_col")))
            print("    宏后 抽样列：%s（max_col=%s）" % (a.get("letters"), a.get("max_col")))
            print("    宏前 表头    ：%s" % b.get("header"))
            print("    宏后 表头    ：%s" % a.get("header"))
        return {"before": before, "after": after}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真机探针：宏插入时抽样列怎么移动")
    ap.add_argument("--prod", action="store_true", help="只跑生产汇总表（更快）")
    args = ap.parse_args(argv)

    targets = [("生产汇总表", PROD)] if args.prod else [("标准模板", STD), ("生产汇总表", PROD)]
    targets = [(lab, p) for lab, p in targets if os.path.exists(p)]
    if not targets:
        print("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2

    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    for label, path in targets:
        _observe(path, label)

    # 真机纪律：结束前**完全关闭 WPS**（同名文件不得跨用例占用）
    from _wps_quiesce import quiesce_wps
    q = quiesce_wps(paths=None, timeout=60)
    print("WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
