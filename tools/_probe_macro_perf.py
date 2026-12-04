#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真机探针：**宏内分段耗时**（回答"那 46~61s 到底花在哪一步？"）。

问题（2026-10-21）
-----------------
真机运行日志里，生产主路径的宏 ``一键添加任务`` 要 **43~61 秒**
（``一键合并执行`` 只要 1.5~13 秒 ⇒ 差异来自"做事的多少"，不是宏本身慢）。
而此前的性能探针（``_probe_t2_perf.py``）测的是 ``一键合并执行`` 在
**夹具副本**上的耗时 ⇒ 测不到生产的重路径。

本探针把**计时器插进宏里**（行为中立：只加计时，不改任何写值逻辑），
按"逐函数累计耗时 + 调用次数"落进工作簿的 ``_RunLog`` 表，
跑完由 Python 读回 ⇒ 得到**哪一步**占掉了多少时间。

测什么
------
对下列函数逐个计时（累计耗时 / 调用次数）：

  · ``MF_DetectSheet``      —— 版式画像扫描（全幅扫描嫌疑）
  · ``_mfShiftCurrentToPrevious`` —— 本次→上次 平移（逐格读写嫌疑）
  · ``MF_AppendDateColumn`` / ``MF_AppendDateColumns`` —— 插列（逐格占位写入嫌疑）
  · ``_mfPrefillFromPreviousDate`` —— 预填（逐格读+写嫌疑）
  · ``MF_FixRateFormula``   —— 速率/本次变量公式修正（逐格写嫌疑）
  · ``MF_AddColumnsToSheets`` / ``RunAllMacros`` / ``AddObservationColumnsAll`` —— 汇总层

⚠ 为什么用"累计快照 + 差分"而不是"每次调用一条日志"：
  宏里写日志本身就是逐格 IO（会污染耗时）⇒ 只在**汇总层**打一行累计快照，
  Python 侧再按相邻两行做差分 ⇒ 得到"每一次调用"的净耗时。

⚠ **本探针只观测、不改任何产品代码**（注入只发生在**副本**上，跑完即弃）；
    跑完正规关闭 WPS。

跑法（需真机 WPS，机器须空闲；生产汇总表约 1~2 分钟）::

    web/backend/.venv/Scripts/python.exe tools/_probe_macro_perf.py
    web/backend/.venv/Scripts/python.exe tools/_probe_macro_perf.py --std   # 标准模板
    web/backend/.venv/Scripts/python.exe tools/_probe_macro_perf.py --macro 一键合并执行

退出码：0 = 观测完成（**结论在输出里**）；2 = 环境不具备（显式 SKIP）。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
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

# 被计时的宏函数（名字必须与宏工程里的定义完全一致）
TARGETS = (
    "MF_DetectSheet",
    "_mfShiftCurrentToPrevious",
    "MF_AppendDateColumn",
    "MF_AppendDateColumns",
    "_mfPrefillFromPreviousDate",
    "MF_FixRateFormula",
    "MF_AddColumnsToSheets",
    "RunAllMacros",
    "AddObservationColumnsAll",
)

# 在这些函数末尾打一行累计快照（Python 侧做差分 ⇒ 得到每次调用的净耗时）
DUMP_AT = (
    ("MF_AddColumnsToSheets", "addcols"),
    ("RunAllMacros", "runall"),
    ("AddObservationColumnsAll", "addall"),
)

_HELPERS = '''function _mfPerf() {
    if (!_mfPerf.cache) _mfPerf.cache = { t: {}, n: {} };
    return _mfPerf.cache;
}
function _mfPerfNow() { return new Date().getTime(); }
function _mfPerfAcc(name, dt) {
    var p = _mfPerf();
    p.t[name] = (p.t[name] || 0) + dt;
    p.n[name] = (p.n[name] || 0) + 1;
}
function _mfPerfDump(tag) {
    try { _mfRunLog("[PERF] " + tag + " " + JSON.stringify(_mfPerf())); } catch (e) {}
}
'''

#: **内层**计时块（把整块原文换成带计时的版本）⇒ 拆开"函数级"耗时，
#: 看清到底是哪几行逐格写占了大头。
#: ⚠ 锚点必须是**逐字唯一**的原文（否则会误替换）⇒ 找不到就如实跳过并报告。
INNER_BLOCKS = (
    # ① 插列占位填充（逐行：_mfCellEmpty + _mfIsMerged + 写）
    (
        """    if (opts.fillInitialAsEmpty !== false) {
        for (var r = 2; r <= prof.maxRow; r++) {
            if (!_mfCellEmpty(ws, r, prof.pointIdCol) || _mfIsMerged(ws, r, prof.pointIdCol)) {
                ws.Cells(r, insCol).Value2 = (opts.placeholder !== undefined ? opts.placeholder : "");
            }
        }
    }""",
        "append_placeholder",
    ),
    # ② 速率修正：NJ 公式 + NI 纯值（逐行）
    (
        """                    for (var r = r1; r <= r2; r++) {
                        ws.Cells(r, njCol).Formula = fNJ;
                        ws.Cells(r, niCol).Value2 = pv;
                    }""",
        "fixrate_nj_ni",
    ),
    # ③ 速率修正：NA 动态引用（逐行，每行公式不同）
    (
        """                    for (var r3 = r1; r3 <= r2; r3++) {
                        ws.Cells(r3, naCol).Formula = "=" + Lprev + r3;
                    }""",
        "fixrate_na",
    ),
)


def _wrap_inner(js: str, block: str, name: str) -> str:
    """把一段源码替换成"带计时"的版本（计时累加到 _mfPerf）。"""
    timed = (
        "var __pt0=_mfPerfNow(); try {\n"
        + block
        + "\n    } finally { _mfPerfAcc(\"%s\", _mfPerfNow()-__pt0); }" % name
    )
    return js.replace(block, timed, 1)


def _inject(js: str) -> tuple[str, list[str]]:
    """把计时器插进宏工程文本，返回 (新文本, 实际计时到的函数名)。"""
    # ① 辅助函数：插在第一个被计时函数之前
    anchor = "function MF_DetectSheet("
    if anchor not in js:
        raise RuntimeError("宏工程里找不到 MF_DetectSheet —— 探针锚点失效")
    js = js.replace(anchor, _HELPERS + "\n" + anchor, 1)

    # ①-2 内层块计时（拆开"函数级"耗时，看清哪几行逐格写是大头）
    inner_done: list[str] = []
    for block, name in INNER_BLOCKS:
        if block in js:
            js = _wrap_inner(js, block, name)
            inner_done.append(name)

    # ② 汇总层打快照（在计时包装**之前**插 ⇒ 快照行也计入本函数总耗时）
    for fn, tag in DUMP_AT:
        old = tp.brace_extract(js, "function %s(" % fn)
        if old is None:
            continue
        cut = old.rstrip().rfind("}")
        if cut < 0:
            continue
        new = old[:cut] + '    _mfPerfDump("%s");\n' % tag + old[cut:]
        js = js.replace(old, new, 1)

    # ③ 逐函数包一层 try/finally 计时
    done: list[str] = []
    for fn in TARGETS:
        old = tp.brace_extract(js, "function %s(" % fn)
        if old is None:
            continue
        brace = old.index("{")
        sig, body = old[:brace], old[brace:]
        wrapped = (sig + "{var __pt0=_mfPerfNow(); try " + body +
                   ' finally { _mfPerfAcc("%s", _mfPerfNow()-__pt0); } }' % fn)
        js = js.replace(old, wrapped, 1)
        done.append(fn)
    if inner_done:
        done = done + ["inner:" + n for n in inner_done]
    return js, done


def _write_patched(src: str, dst: str) -> list[str]:
    """产出**带计时器的副本**（只动 xl/JDEData.bin，其余部件原样复制）。"""
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
        if BIN not in names:
            raise RuntimeError("%s 里没有 %s（宏已丢失？）" % (src, BIN))
        raw = z.read(BIN)
        js = tp.decode_bin(raw)
        new_js, done = _inject(js)
        new_bin = tp.encode_bin(new_js)
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
            for item in z.infolist():
                data = z.read(item.filename)
                if item.filename == BIN:
                    data = new_bin
                out.writestr(item, data)
    return done


def _read_perf(path: str) -> list[tuple[str, dict]]:
    """从产物里读回 [PERF] 快照行。"""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        if "_RunLog" not in wb.sheetnames:
            return []
        ws = wb["_RunLog"]
        out: list[tuple[str, dict]] = []
        for row in ws.iter_rows(min_col=2, max_col=2, values_only=True):
            v = row[0]
            if not isinstance(v, str) or not v.startswith("[PERF] "):
                continue
            parts = v.split(" ", 2)
            if len(parts) < 3:
                continue
            try:
                out.append((parts[1], json.loads(parts[2])))
            except Exception:  # noqa: BLE001 - 快照坏了就跳过，不让探针崩
                continue
        return out
    finally:
        wb.close()


def _deltas(rows: list[tuple[str, dict]]) -> list[tuple[str, dict, dict]]:
    """相邻快照做差分 ⇒ 每次汇总层调用的净耗时/次数。"""
    out = []
    prev = {"t": {}, "n": {}}
    for tag, snap in rows:
        cur = {"t": snap.get("t", {}) or {}, "n": snap.get("n", {}) or {}}
        dt = {k: cur["t"].get(k, 0) - prev["t"].get(k, 0) for k in cur["t"]}
        dn = {k: cur["n"].get(k, 0) - prev["n"].get(k, 0) for k in cur["n"]}
        out.append((tag, dt, dn))
        prev = cur
    return out


def _run_once(path: str, macro: str) -> tuple[bool, str]:
    """在副本上跑一次 run_core，返回 (是否成功落盘, stdout)。"""
    import monitor_tool.core.run_core as rc

    buf = io.StringIO()
    ok = False
    try:
        with contextlib.redirect_stdout(buf):
            res = rc.run_core(rc.RunConfig(
                template_path=path, macro=macro,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=None, export_pdf=False, pdf_append_date=False,
                rounds=1, sleep_scale=0.5))
        ok = bool(getattr(res, "macro_ok", False)) and bool(getattr(res, "saved_ok", False))
    except Exception as exc:  # noqa: BLE001 - 失败要留痕，不能崩
        buf.write("\n! run_core 异常：%r\n" % (exc,))
    return ok, buf.getvalue()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="宏内分段耗时探针（真机）")
    ap.add_argument("--std", action="store_true", help="用标准模板（默认用生产汇总表）")
    ap.add_argument("--macro", default="一键添加任务", help="要剖析的宏名")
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

    work = tempfile.mkdtemp(prefix="_macro_perf_")
    copy = os.path.join(work, "剖析_" + os.path.basename(src))
    try:
        try:
            done = _write_patched(src, copy)
        except Exception as exc:  # noqa: BLE001
            print("  SKIP：宏注入失败（%r）—— 显式跳过，不是『通过』" % exc)
            return 2
        print("  已注入计时器：%d 个函数（%s）" % (len(done), "、".join(done)))

        t0 = time.time()
        ok, out = _run_once(copy, args.macro)
        wall = time.time() - t0
        stage = [ln.strip() for ln in out.splitlines() if "stage=macro" in ln or "耗时" in ln]
        print("  宏=%s rc-ok=%s 墙钟 %.1fs" % (args.macro, ok, wall))
        for ln in stage[-6:]:
            print("    %s" % ln[:200])

        rows = _read_perf(copy)
        if not rows:
            print("  ! 没读到 [PERF] 快照（宏里可能没跑到汇总层，或 _RunLog 表没落盘）")
            return 1
        print("\n=== 分段耗时（每次汇总层调用的净增量）===")
        for tag, dt, dn in _deltas(rows):
            print("  · %s" % tag)
            for fn in sorted(dt, key=lambda k: -dt[k]):
                if dt[fn] <= 0 and dn.get(fn, 0) == 0:
                    continue
                print("      %-30s %7d ms   ×%d" % (fn, dt[fn], dn.get(fn, 0)))
        print("\n=== 累计（整轮）===")
        last = rows[-1][1]
        for fn in sorted(last.get("t", {}), key=lambda k: -last["t"][k]):
            print("      %-30s %7d ms   ×%d"
                  % (fn, last["t"][fn], last.get("n", {}).get(fn, 0)))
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
