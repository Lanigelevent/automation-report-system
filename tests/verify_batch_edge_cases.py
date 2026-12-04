# -*- coding: utf-8 -*-
"""A1/A2 批量化边缘用例闸：空洞 / 合并单元格 / 稀疏数据下的回退路径必须正确。

为什么必须单独做
----------------
A1（滚动量化）与 A2（预填量化）都只在**头部连续非空段**做数组写，其余情况回退逐格。
这两条回退路径在正常模板上**永远不会被触发**——所以主套件与常规 E2E 全绿，并不代表
它们是对的。本脚本故意构造三种会触发回退的结构，再跑同一条「平移不变量」判据：

  ① 空洞：某表数据行中间挖掉一段（本次/上次同时清空）⇒ 头部段在空洞处截断；
  ② 合并：某表「上次」列合并若干行 ⇒ 数组写必然抛异常 ⇒ 必须整段回退逐格；
  ③ 稀疏：只保留隔行数据 ⇒ 连续段极短。

判据（与 verify_shift_invariant.py 同源）：
  post[上次列, r] == pre[本次列, r] 的缓存值（源为空不校验，宏不写是契约）。

跑法：`py -3 tests/verify_batch_edge_cases.py`（约 3~6 分钟，需真机 WPS，必须串行）
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "⇒/✓/✗" 这类字符会 UnicodeEncodeError ⇒ 脚本**崩在打印上**
# （而"崩"与"判红"不可分，真机套件会死在一个毫无信息量的位置）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")
CUR_PREFIX = ("本次", "本期")
PREV_PREFIX = ("上次", "上期")


def _pairs(ws):
    cur, prev = {}, {}
    for c in range(1, ws.max_column + 1):
        h = ws.cell(row=1, column=c).value
        if not isinstance(h, str):
            continue
        for p in CUR_PREFIX:
            if h.startswith(p):
                cur.setdefault(h[len(p):], c)
        for p in PREV_PREFIX:
            if h.startswith(p):
                prev.setdefault(h[len(p):], c)
    return [(cur[k], prev[k], k) for k in cur if k in prev]


def _build_edge_fixture(path):
    """用 WPS COM 改造副本：挖空洞 + 合并单元格 + 隔行稀疏。必须保留宏部件。"""
    import pythoncom
    import win32com.client
    from monitor_tool.core.com_support import ensure_late_binding

    ensure_late_binding()
    pythoncom.CoInitialize()
    app = win32com.client.Dispatch("Ket.Application")
    app.Visible = False
    app.DisplayAlerts = False
    wb = app.Workbooks.Open(path)
    applied = []
    try:
        # ① 空洞：地表垂直位移 行 20..30 整段清空（含本次/上次/时间）
        ws = wb.Worksheets("地表垂直位移")
        ws.Range(ws.Cells(20, 2), ws.Cells(30, 8)).ClearContents()
        applied.append("空洞:地表垂直位移!20:30")
        # ② 合并：墙顶垂直位移 的「上次」列合并 5..6 行（数组写会抛 → 回退逐格）
        ws2 = wb.Worksheets("墙顶垂直位移")
        pr = _pairs_com(ws2)
        if pr:
            pc = pr[0][1]
            ws2.Range(ws2.Cells(5, pc), ws2.Cells(6, pc)).Merge()
            applied.append("合并:墙顶垂直位移!第%d列 5:6" % pc)
        # ③ 稀疏：墙顶水平位移 隔行清空 3..40
        ws3 = wb.Worksheets("墙顶水平位移")
        for r in range(3, 41, 2):
            ws3.Range(ws3.Cells(r, 2), ws3.Cells(r, 8)).ClearContents()
        applied.append("稀疏:墙顶水平位移!隔行3:40")
        wb.Save()
    finally:
        wb.Close(SaveChanges=False)
        app.Quit()
    return applied


def _pairs_com(ws):
    """COM 侧解析「本次↔上次」列（与 Python 侧同规则，用于定位合并目标列）。"""
    cur, prev = {}, {}
    n = ws.UsedRange.Column + ws.UsedRange.Columns.Count - 1
    for c in range(1, n + 1):
        h = ws.Cells(1, c).Value2
        if not isinstance(h, str):
            continue
        for p in CUR_PREFIX:
            if h.startswith(p):
                cur.setdefault(h[len(p):], c)
        for p in PREV_PREFIX:
            if h.startswith(p):
                prev.setdefault(h[len(p):], c)
    return [(cur[k], prev[k], k) for k in cur if k in prev]


def main():
    _rc.T1_MACRO_MANUAL_ENABLED = False
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（真机红线：同名文件不能同时打开）
    pair = fx.make_pair(TPL, DAILY, "edge")
    tpl, daily = pair.tpl, pair.daily

    applied = _build_edge_fixture(tpl)
    print("已构造边缘结构：")
    for a in applied:
        print("   ·", a)
    if len(applied) < 3:
        print("!! 夹具构造不全（<3 项）⇒ 判据覆盖不足，不得当作通过")
        return 2

    wb = openpyxl.load_workbook(tpl, data_only=True)
    pairs_by_sheet = {sn: _pairs(wb[sn]) for sn in wb.sheetnames}
    pre = {}
    for sn, pairs in pairs_by_sheet.items():
        for cc, _pc, key in pairs:
            pre[(sn, key)] = [wb[sn].cell(row=r, column=cc).value
                              for r in range(2, wb[sn].max_row + 1)]
    wb.close()

    res = run_core(RunConfig(template_path=tpl, daily_path=daily, macro="一键添加任务",
                             config_values={}, sheet_values={}, config_label_map={},
                             export_pdf=False, rounds=1, sleep_scale=1.0))
    if not (res.macro_ok and res.saved_ok):
        print("!! 运行未成功（macro_ok=%s saved_ok=%s）—— 边缘结构下宏报错本身就是缺陷"
              % (res.macro_ok, res.saved_ok))
        return 2

    wb = openpyxl.load_workbook(tpl, data_only=True)
    bad, checked = [], 0
    for sn in pairs_by_sheet:
        ws = wb[sn]
        for _cc, pc, key in _pairs(ws):
            want = pre.get((sn, key))
            if want is None:
                continue
            got = [ws.cell(row=r, column=pc).value for r in range(2, ws.max_row + 1)]
            # 合并单元格：只有左上角能存值，其余格读回 None 是**结构使然**，不是平移缺陷。
            # （本夹具故意造了 5:6 合并来触发数组写异常回退；若不排除，判据会自己判错。）
            merged_non_anchor = set()
            for rng in ws.merged_cells.ranges:
                for row in ws.iter_rows(min_row=rng.min_row, max_row=rng.max_row,
                                        min_col=rng.min_col, max_col=rng.max_col):
                    for cell in row:
                        if (cell.row, cell.column) != (rng.min_row, rng.min_col):
                            merged_non_anchor.add((cell.row, cell.column))
            for i in range(min(len(want), len(got))):
                if want[i] is None:
                    continue
                if (i + 2, pc) in merged_non_anchor:
                    continue
                checked += 1
                wv, gv = want[i], got[i]
                if isinstance(wv, (int, float)) and isinstance(gv, (int, float)):
                    if abs(float(wv) - float(gv)) <= 1e-3:
                        continue
                elif wv == gv:
                    continue
                bad.append((sn, key, i + 2, wv, gv))
    if checked == 0:
        print("!! 判据失效：无可比单元 ⇒ 不得当作通过")
        return 2
    print("边缘用例比对单元 %d 个，差异 %d 处" % (checked, len(bad)))
    for sn, key, r, a, b in bad[:10]:
        print("   [差异] %s!%s 行%d expected=%r got=%r" % (sn, key, r, a, b))
    wb.close()
    print("===== %s =====" % ("PASS（空洞/合并/稀疏下平移仍正确）" if not bad else "FAIL"))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
