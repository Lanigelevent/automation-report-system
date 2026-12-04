#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真机探针：**WPS JSA 宏引擎的"整块写"能力矩阵**。

问题（2026-10-21）
-----------------
生产主路径的宏 ``一键添加任务`` 要 **43~61 秒**（真机日志实测），
热点是**逐格写**（每行一次 COM 级赋值）：

  · ``MF_AppendDateColumn``      —— 新列占位：逐格写
  · ``_mfPrefillFromPreviousDate`` —— 预填：逐格读 + 逐格写
  · ``MF_FixRateFormula``        —— 速率/本次变量公式：逐格写
  · ``_mfShiftCurrentToPrevious`` —— 本次→上次：逐格读 + 逐格写

⇒ 若宏引擎支持**整块赋值**（Range.Value2 = 二维数组 / Range.Formula = 相对公式），
这四处都能改成"一次读、一次算、一次写" ⇒ 逐格写塌缩成 O(1) 次 COM 调用。

本探针回答的就是这个前提：**到底支持不支持**（支持什么形状、有什么坑）。

测什么
------
在一张**临时表**（副本里的 ``_BulkProbe``）上逐项试：

  1. ``Range.Value2 = [[...],[...]]``  —— 二维数组整块赋值（值）
  2. 数组里有**空位**（``null`` / ``undefined``）⇒ 目标格是否**保持原值**
     （这是"源空不写"契约能否用整块写保住的关键）
  3. ``Range.Formula = "=B2*2"``      —— 整块赋公式 ⇒ 是否**相对填充**
     （Excel 语义：左上角公式按相对引用下推）
  4. ``Range.Formula = "=B$1"``      —— 绝对行整块赋（对照）
  5. ``Range.Value2`` 读多格        —— 返回值形状（数组的数组？）
  6. ``Range.Formula`` 读多格       —— 同上

⚠ **本探针只观测、不改任何产品代码**（注入只发生在**副本**上，跑完即弃）；
    跑完正规关闭 WPS。

跑法（需真机 WPS，机器须空闲；约 30 秒）::

    web/backend/.venv/Scripts/python.exe tools/_probe_bulk_write.py

退出码：0 = 观测完成（**结论在输出里**）；2 = 环境不具备（显式 SKIP）。
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import sys
import tempfile
import time
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import template_patch as tp  # noqa: E402

PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
BIN = "xl/JDEData.bin"

# 探针函数：在宏工程里注入，跑完由 Python 读回结果表
PROBE_FN = '''function MF_BulkProbe() {
    var out = [];
    function rec(k, v) { out.push(k + "=" + String(v)); }
    var wb = Application.ActiveWorkbook;
    var ws = null;
    try { ws = wb.Worksheets("_BulkProbe"); } catch (e) { }
    if (!ws) { ws = wb.Worksheets.Add(); try { ws.Name = "_BulkProbe"; } catch (e2) { } }
    try { ws.Range("A1:H20").Clear(); } catch (e3) { }

    // 底数：A2:A5 = 1..4，B2:B5 = 10,20,30,40
    try {
        ws.Range("A1").Value2 = "A"; ws.Range("B1").Value2 = "B";
        ws.Range("A2:A5").Value2 = [[1], [2], [3], [4]];
        ws.Range("B2:B5").Value2 = [[10], [20], [30], [40]];
        rec("seed_ok", 1);
    } catch (e) { rec("seed_err", e && e.message ? e.message : String(e)); }

    // ① 整块赋值（二维数组）
    try {
        ws.Range("C2:C5").Value2 = [[100], [200], [300], [400]];
        rec("bulk_val_c2", ws.Range("C2").Value2);
        rec("bulk_val_c5", ws.Range("C5").Value2);
        rec("bulk_val_shape", ws.Range("C2:C5").Value2.length);
    } catch (e) { rec("bulk_val_err", e && e.message ? e.message : String(e)); }

    // ② 空位：先给 D2:D5 写满，再整块赋 [1, null, 3, undefined] ⇒ 看空位是否保持原值
    try {
        ws.Range("D2:D5").Value2 = [[7], [7], [7], [7]];
        ws.Range("D2:D5").Value2 = [[1], [null], [3], [undefined]];
        rec("hole_d2", ws.Range("D2").Value2);
        rec("hole_d3", ws.Range("D3").Value2);
        rec("hole_d4", ws.Range("D4").Value2);
        rec("hole_d5", ws.Range("D5").Value2);
    } catch (e) { rec("hole_err", e && e.message ? e.message : String(e)); }

    // ③ 整块赋公式（相对引用 ⇒ 应逐行下推）
    try {
        ws.Range("E2:E5").Formula = "=B2*2";
        rec("fml_e2", ws.Range("E2").Formula);
        rec("fml_e5", ws.Range("E5").Formula);
    } catch (e) { rec("fml_err", e && e.message ? e.message : String(e)); }

    // ④ 整块赋公式（绝对行 ⇒ 每格相同）
    try {
        ws.Range("F2:F5").Formula = "=B$1";
        rec("fmlabs_f2", ws.Range("F2").Formula);
        rec("fmlabs_f5", ws.Range("F5").Formula);
    } catch (e) { rec("fmlabs_err", e && e.message ? e.message : String(e)); }

    // ⑤ 读多格：形状与内容
    try {
        var v = ws.Range("A2:B3").Value2;
        rec("read_shape_len", v.length);
        rec("read_row0_len", v[0] ? v[0].length : -1);
        rec("read_00", v[0] ? v[0][0] : "NA");
        rec("read_11", v[1] ? v[1][1] : "NA");
    } catch (e) { rec("read_err", e && e.message ? e.message : String(e)); }

    // ⑥ 单列读（退化成一维数组？）
    try {
        var c = ws.Range("A2:A5").Value2;
        rec("col_shape_len", c.length);
        rec("col_0_isarr", c[0] ? (typeof c[0]) : "undef");
    } catch (e) { rec("col_err", e && e.message ? e.message : String(e)); }

    // ⑦ 读公式（多格）
    try {
        var f = ws.Range("E2:E5").Formula;
        rec("fmlread_len", f.length);
        rec("fmlread_0", f[0]);
    } catch (e) { rec("fmlread_err", e && e.message ? e.message : String(e)); }

    // ⑧ 整块赋**标量**（不是二维数组）⇒ 会不会填满整段？
    try {
        ws.Range("H2:H4").Value2 = 7;
        rec("scalar_h2", ws.Range("H2").Value2);
        rec("scalar_h4", ws.Range("H4").Value2);
    } catch (e) { rec("scalar_err", e && e.message ? e.message : String(e)); }

    // ⑨ 区间的 MergeCells 属性（判断"整段是否含合并格"）
    //    ⚠ 这是**向量化写值的安全性前提**：区间含合并格时整块写会落到**合并锚点**
    //    （写错格！）⇒ 必须能一次性判出"这段有没有合并格"。
    try {
        ws.Range("J1:J2").Merge();
        rec("merge_range_merged", ws.Range("J1:J5").MergeCells);
        rec("merge_range_clean", ws.Range("K1:K5").MergeCells);
        rec("merge_cell", ws.Range("J2").MergeCells);
        try { ws.Range("J1:J2").UnMerge(); rec("unmerge_ok", 1); } catch (eU) { rec("unmerge_err", 1); }
    } catch (e) { rec("merge_err", e && e.message ? e.message : String(e)); }

    // ⑩ 区间含合并格时，整块赋公式会怎样（抛错？写锚点？）
    try {
        ws.Range("L1:L2").Merge();
        ws.Range("L1:L3").Formula = "=A1";
        rec("merge_bulk_formula_L1", ws.Range("L1").Formula);
        rec("merge_bulk_formula_L2", ws.Range("L2").Formula);
        rec("merge_bulk_formula_L3", ws.Range("L3").Formula);
        try { ws.Range("L1:L2").UnMerge(); } catch (eU2) {}
    } catch (e) { rec("merge_bulk_formula_err", e && e.message ? e.message : String(e)); }

    // ⑪ 合并区**非锚点格**的值：逐格读 vs 整块读 ⇒ 值是否一致？
    //    ⚠ 这是"占位填充改整块读"的**等价性前提**：原逻辑逐格读点号列判空，
    //    整块读必须给出**同样的空/非空判定**，否则合格行集合会变 ⇒ 写错行。
    try {
        ws.Range("N1:N2").Merge();
        ws.Range("N1").Value2 = 5;
        rec("merge_anchor_val", ws.Range("N1").Value2);
        rec("merge_nonanchor_cell_val", ws.Range("N2").Value2);
        var _mv = ws.Range("N1:N3").Value2;
        rec("merge_bulk_len", _mv.length);
        rec("merge_bulk_0", _mv[0]);
        rec("merge_bulk_1", _mv[1]);
        rec("merge_bulk_2", _mv[2]);
        rec("merge_bulk_1_isfirst", _mv[1] && _mv[1][0]);
        try { ws.Range("N1:N2").UnMerge(); } catch (eU3) {}
    } catch (e) { rec("merge_val_err", e && e.message ? e.message : String(e)); }

    // ⑫ 空单元格在整块读里长什么样（判空口径）
    try {
        var _ev = ws.Range("P1:P3").Value2;
        rec("empty_bulk_len", _ev.length);
        rec("empty_bulk_0", _ev[0]);
        rec("empty_bulk_1_isnull", _ev[1] === null);
        rec("empty_bulk_1_isundef", _ev[1] === undefined);
        rec("empty_bulk_1_isfirst", _ev[1] && _ev[1][0]);
    } catch (e) { rec("empty_bulk_err", e && e.message ? e.message : String(e)); }

    _mfRunLog("[BULK] " + out.join(" | "));
}
'''


def _write_patched(src: str, dst: str) -> None:
    """产出**带探针函数的副本**（只动 xl/JDEData.bin）。"""
    with zipfile.ZipFile(src) as z:
        raw = z.read(BIN)
        js = tp.decode_bin(raw)
        anchor = "function MF_DetectSheet("
        if anchor not in js:
            raise RuntimeError("宏工程里找不到 MF_DetectSheet —— 探针锚点失效")
        js = js.replace(anchor, PROBE_FN + "\n" + anchor, 1)
        new_bin = tp.encode_bin(js)
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
            for item in z.infolist():
                data = z.read(item.filename)
                if item.filename == BIN:
                    data = new_bin
                out.writestr(item, data)


def _read_bulk(path: str) -> str:
    """从产物里读回 [BULK] 结果行。"""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        if "_RunLog" not in wb.sheetnames:
            return ""
        ws = wb["_RunLog"]
        for row in ws.iter_rows(min_col=2, max_col=2, values_only=True):
            v = row[0]
            if isinstance(v, str) and v.startswith("[BULK] "):
                return v[len("[BULK] "):]
        return ""
    finally:
        wb.close()


def _run_probe(path: str) -> tuple[bool, str]:
    """在副本上跑探针宏（不走 run_core —— 它太重，只要宏能跑起来）。"""
    from monitor_tool.core.run_core import RunHooks

    app = None
    wb = None
    err = ""
    try:
        app = RunHooks().start_app()
        app.Visible = False
        app.DisplayAlerts = False
        wb = app.Workbooks.Open(path)
        app.Run("MF_BulkProbe")
        wb.Save()
        return True, ""
    except Exception as exc:  # noqa: BLE001 - 失败要留痕
        err = repr(exc)
        return False, err
    finally:
        if wb is not None:
            with contextlib.suppress(Exception):
                wb.Close(SaveChanges=False)
        if app is not None:
            with contextlib.suppress(Exception):
                app.Quit()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="WPS JSA 整块写能力探针")
    ap.add_argument("--std", action="store_true", help="用标准模板（默认用生产汇总表）")
    args = ap.parse_args(argv)

    src = STD if args.std else PROD
    if not os.path.exists(src):
        print("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2
    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    work = tempfile.mkdtemp(prefix="_bulk_probe_")
    copy = os.path.join(work, "探测_" + os.path.basename(src))
    try:
        try:
            _write_patched(src, copy)
        except Exception as exc:  # noqa: BLE001
            print("  SKIP：宏注入失败（%r）—— 显式跳过，不是『通过』" % exc)
            return 2
        t0 = time.time()
        ok, err = _run_probe(copy)
        print("  探针宏 rc-ok=%s 用时 %.1fs %s" % (ok, time.time() - t0, err))
        raw = _read_bulk(copy)
        if not raw:
            print("  ! 没读到 [BULK] 结果（宏没跑到，或 _RunLog 表没落盘）")
            return 1
        print("\n=== 能力矩阵 ===")
        for item in raw.split(" | "):
            print("  " + item)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            from _wps_quiesce import quiesce_wps
            q = quiesce_wps(paths=None, timeout=60)
            print("WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))
        except Exception as exc:  # noqa: BLE001
            print("WPS 收尾失败：%r" % (exc,))


if __name__ == "__main__":
    raise SystemExit(main())
