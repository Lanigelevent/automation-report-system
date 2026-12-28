# -*- coding: utf-8 -*-
"""批量化性能曲线：不同规模下「逐格写 vs 数组写」的成本比（真机 WPS，auto-calc 开）。

为什么要单独量
--------------
A1/A2 的收益来自"把 N 次写触发 N 次增量重算压成 1 次"。这个机制在小规模上已验证，
但**规模变大后是否仍然成立**没有数据：数组写可能在某些尺寸上出现退化（内存/合并解析）。

判据
----
对每个规模 N 分别测：逐格写 / 一次数组写。要求：
  ① 数组写随 N 增长保持**明显优势**（比值不塌缩）；
  ② 逐格写耗时随 N **近似线性**（说明测的是同一机制，不是噪声）；
  ③ 若某规模比值接近 1，说明该规模下批量化失效 —— 必须报出来，不得只报平均值。

跑法：`py -3 tests/bench_write_scaling.py`（约 30~60s，需真机 WPS，必须串行）
"""
from __future__ import annotations

NOT_IN_SUITES = ("基准脚本：量「逐格写 vs 数组写」随规模的成本比，用于确认批量化优势不随规模退化。"
                 "结论已记录（100/500/2000 格 ⇒ 98x/522x/1111x），无需每次回归重跑，故不进门禁。")

import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SIZES = (100, 500, 2000)


def main():
    import pythoncom
    import win32com.client

    from monitor_tool.core.com_support import ensure_late_binding

    ensure_late_binding()
    pythoncom.CoInitialize()
    app = win32com.client.Dispatch("Ket.Application")
    app.Visible = False
    app.DisplayAlerts = False
    wb = app.Workbooks.Add()
    ws = wb.Worksheets(1)
    ws.Name = "bench"
    # 造一列会触发重算的公式，模拟真实表的依赖关系（写值会带算依赖子树）
    ws.Range("B1:B2000").Formula = "=RAND()"
    app.Calculation = -4105  # xlCalculationAutomatic：真实运行就是这样

    print("=" * 74)
    print("规模   逐格写(ms)   数组写(ms)   比值   逐格 ms/千格   数组 ms/千格")
    print("=" * 74)
    ratios = []
    per_cell_per_k = []
    for n in SIZES:
        vals = [[float(i)] for i in range(1, n + 1)]

        t0 = time.time()
        for i, v in enumerate(vals):
            ws.Cells(2 + i, 1).Value2 = v[0]
        t_cell = (time.time() - t0) * 1000

        ws.Range("A2:A%d" % (n + 1)).ClearContents()
        t0 = time.time()
        ws.Range(ws.Cells(2, 1), ws.Cells(1 + n, 1)).Value2 = vals
        t_arr = (time.time() - t0) * 1000

        ratio = (t_cell / t_arr) if t_arr > 0 else float("inf")
        ratios.append(ratio)
        per_cell_per_k.append(t_cell / (n / 1000.0))
        print("%-5d  %10.0f   %10.0f   %5.1fx  %13.0f   %12.0f"
              % (n, t_cell, t_arr, ratio, t_cell / (n / 1000.0), t_arr / (n / 1000.0)))

    print("-" * 74)
    ok = True
    # ① 数组写必须保持明显优势（最小比值不低于 1.5，否则该规模批量化形同无效）
    worst = min(ratios)
    if worst < 1.5:
        print("!! 批量化在某规模上失效：最小比值 %.1fx < 1.5x" % worst)
        ok = False
    else:
        print("① 数组写优势保持：最小比值 %.1fx（规模 %d）" % (worst, SIZES[ratios.index(worst)]))
    # ② 逐格耗时近似线性：每千格成本随规模不应大幅下降（否则说明测量被缓存/预热污染）
    lo, hi = min(per_cell_per_k), max(per_cell_per_k)
    if hi / lo > 5:
        print("!! 逐格写成本随规模波动过大（%.0f~%.0f ms/千格）⇒ 测量不可比" % (lo, hi))
        ok = False
    else:
        print("② 逐格写成本基本稳定（%.0f~%.0f ms/千格）⇒ 同一机制、可比" % (lo, hi))

    wb.Close(SaveChanges=False)
    app.Quit()
    print("===== %s =====" % ("PASS（批量化随规模保持优势）" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
