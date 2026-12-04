# -*- coding: utf-8 -*-
"""真机 **双块表块头行同步闸**（批量入口）：多日期批量追加后，块2 的表头行必须拿到新日期。

为什么需要这道闸（2026-10-21）
------------------------------
标准模板里 ``立柱水平位移`` 是**双块表**：块1 表头行 1（南北方向）、块2 表头行 47
（东西方向）⇒ 宏 ``MF_DetectSheet`` 按 A 列「方向」标签把 sheet 划成两个 block，
**每个 block 的 dateCols 取自其块头行**。

而追加日期列的两个入口行为**不一致**（修复前的实测）：

  · 单列入口 ``MF_AppendDateColumn``  —— 有 ``[BLOCK-HDR-V1]`` 块头同步块 ✅
  · 批量入口 ``MF_AppendDateColumns`` —— **没有** ❌（只写行 1）

⇒ 凡是 ``GEN_PERIODS ≥ 2`` 的运行（**含逐轮模式**，因为 rounds × GEN_PERIODS 是乘积）
都走批量入口 ⇒ **块2 的表头行拿不到新日期**
⇒ ``_mfFindDateCol(块2, 新日期)`` 恒 -1
⇒ 自动填充路径（``MF_AutoFill``）会**再插一列** ⇒ 同一日期出现两列。

判据（三条，缺一条都会漏掉一类缺陷）
------------------------------------
① **块2 的表头行在新列上等于新日期**（行 47 × 新增两列）⇒ 直击缺陷本体；
② ``_mfFindDateCol(块2, 新日期) > 0`` ⇒ 块2 **认得**新日期 ⇒ 自动填充不会重复插列；
③ **只多了 2 列**（maxCol 增量 == 2）⇒ 没有多插。

⚠ **反向对照（判别力自检，本闸内建）**：同一探针跑在**故意删掉块头同步块**的宏上
（= 修复前的宏）⇒ 必须**判出缺口**（① 不成立）⇒ 否则本闸恒真、等于没写。

跑法（**需真机 WPS**，机器须空闲；标准模板约 1~2 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_block_hdr_sync.py
    web/backend/.venv/Scripts/python.exe tests/verify_block_hdr_sync.py --selftest

退出码：0 = 通过；1 = 判红；2 = 环境不具备（显式 SKIP，**不等于通过**）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-22）：中文 Windows 控制台默认 cp936，打印 "✅/⇒" 这类字符
# 会 UnicodeEncodeError ⇒ 脚本**崩在打印上**（与"判红"不可分）。
# ⚠ 本脚本在 **stdout 被重定向到管道/文件**（CI、本地跑批写日志）时最容易踩到：
#   管道下 Python 改用 locale 编码（cp936）⇒ 而连到控制台时用的是 UTF-8 ⇒
#   「本地能跑、跑批就崩」的诡异差异。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import argparse
import contextlib
import io
import os
import shutil
import sys
import tempfile
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _wps_quiesce import quiesce_wps  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core.template_patch import (  # noqa: E402
    _BLOCK_HDR_BATCH_SNIPPET,
    _BLOCK_HDR_RESTORE_JS,
    BIN,
    decode_bin,
    encode_bin,
)

STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
SHEET = "立柱水平位移"
PROBE_MACRO = "_mfProbeBlockHdr"

# 探针：在副本上跑「批量追加两个日期」，然后把块2 的表头行状态与
# _mfFindDateCol(块2, 新日期) 的结果写进 _RunLog。
_PROBE_JS = '''
function _mfProbeBlockHdr() {
    try {
        var wb = Application.ActiveWorkbook;
        var ws = openSheet(wb, "%(sheet)s");
        var prof = MF_DetectSheet(ws);
        var MSx = getExcelConsts().MS_PER_DAY;
        var n = prof.dateCols.length;
        var base = _mfDateFromStr(prof.dateCols[n - 1].date);
        var maxColBefore = prof.maxCol;
        var d1 = new Date(base.getTime() + 3 * MSx);
        var d2 = new Date(base.getTime() + 6 * MSx);
        MF_AppendDateColumns(ws, [d1, d2]);
        ws._mfProfile = null;
        var prof2 = MF_DetectSheet(ws);
        var b2 = null;
        for (var i = 0; i < prof2.blocks.length; i++) {
            if (prof2.blocks[i].headerRow !== 1) { b2 = prof2.blocks[i]; break; }
        }
        var b2hr = b2 ? b2.headerRow : -1;
        var b1 = prof2.blocks[0];
        var dc = b1.dateCols;
        var c1 = dc[dc.length - 2].col, c2 = dc[dc.length - 1].col;
        var row1 = "" + _mfVal(ws, 1, c1) + "," + _mfVal(ws, 1, c2);
        var rowb = (b2hr > 0) ? ("" + _mfVal(ws, b2hr, c1) + "," + _mfVal(ws, b2hr, c2)) : "NA";
        var find2 = b2 ? _mfFindDateCol(b2, _mfNormDate(d1)) : -999;
        _mfRunLog("[BHS] exp1=" + _mfDateToSerial(d1) + " exp2=" + _mfDateToSerial(d2)
                  + " b2hr=" + b2hr + " row1=" + row1 + " rowb=" + rowb
                  + " find2=" + find2 + " maxColDelta=" + (prof2.maxCol - maxColBefore));
    } catch (e) {
        _mfRunLog("[BHS] ERROR " + e);
    }
}
''' % {"sheet": SHEET}


def log(msg: str) -> None:
    print(msg, flush=True)


def _write_variant(src: str, dst: str, *, break_block: bool) -> None:
    """产出副本：注入探针；``break_block=True`` 时**故意删掉块头行同步的两处机制**
    （= 修复前的宏，用作本闸的反向对照）：
      · 批量入口里的 ``[BLOCK-HDR-V1]`` 同步块；
      · 预填收尾的 ``[BLOCK-HDR-RESTORE-V1]`` 回写块（**真正起作用的那一处** ——
        预填是两条追加路径共同的最后一写，同步块写完的日期会被它覆盖）。
    """
    with zipfile.ZipFile(src) as z:
        js = decode_bin(z.read(BIN))
        if "function %s(" % PROBE_MACRO in js:
            raise RuntimeError("副本里已有探针 —— 拒绝重复注入")
        js = js.replace("function MF_DetectSheet(",
                        _PROBE_JS + "\nfunction MF_DetectSheet(", 1)
        if break_block:
            for name, snippet in (("批量入口同步块", _BLOCK_HDR_BATCH_SNIPPET),
                                  ("预填回写块", _BLOCK_HDR_RESTORE_JS)):
                if snippet not in js:
                    raise RuntimeError("宏里找不到%s（对照构造失败）" % name)
                js = js.replace(snippet, "", 1)
        new_bin = encode_bin(js)
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
            for item in z.infolist():
                data = z.read(item.filename)
                if item.filename == BIN:
                    data = new_bin
                out.writestr(item, data)


def _run_probe(path: str) -> str:
    """在副本上跑探针宏，返回 _RunLog 里的 [BHS] 行（没有则空串）。

    ⚠ **必须关掉「老模板宏补丁自动重打」**（``auto_repatch_macro=False``）——
    2026-10-23 实测的真机回归：反面对照副本是**故意删掉**块头行同步机制做出来的，
    而那两段机制里就带着 ``[BLOCK-HDR-V1]`` / ``[BLOCK-HDR-RESTORE-V1]`` 标记
    ⇒ 自动重打看到"缺标记"就把机制**补了回去** ⇒ **反面对照被中和**
    ⇒ 本闸报「反向对照没有判出缺口 ⇒ 本闸无分辨力」。
    ⇒ 本闸要测的是宏**按原样**跑出来的行为 ⇒ 自动重打必须关掉。
    """
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            _rc.run_core(_rc.RunConfig(
                template_path=path, macro=PROBE_MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=None, export_pdf=False, pdf_append_date=False,
                rounds=1, sleep_scale=0.5, auto_repatch_macro=False))
        except Exception as exc:  # noqa: BLE001 - 失败要留痕，不能崩
            log("  ! run_core 异常：%r" % (exc,))
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        if "_RunLog" not in wb.sheetnames:
            return ""
        ws = wb["_RunLog"]
        out = []
        for row in ws.iter_rows(min_col=2, max_col=2, values_only=True):
            v = row[0]
            if isinstance(v, str) and v.startswith("[BHS]"):
                out.append(v)
        return out[-1] if out else ""
    finally:
        wb.close()


def _parse(line: str) -> dict:
    kv = {}
    for part in line.replace("[BHS]", "").split():
        if "=" in part:
            k, v = part.split("=", 1)
            kv[k] = v
    return kv


def _judge(kv: dict) -> list[str]:
    """按三条判据返回问题列表（空 = 通过）。"""
    bad: list[str] = []
    if "ERROR" in kv.get("row1", "") or not kv:
        return ["探针没有给出有效读数（%r）" % kv]
    exp1 = kv.get("exp1")
    exp2 = kv.get("exp2")
    row1 = kv.get("row1", "").split(",")
    rowb = kv.get("rowb", "").split(",")
    if len(row1) != 2 or row1[0] != exp1 or row1[1] != exp2:
        bad.append("行1 的新列日期不对：row1=%r 期望 %r,%r" % (row1, exp1, exp2))
    if len(rowb) != 2 or rowb[0] != exp1 or rowb[1] != exp2:
        bad.append("**块2 表头行（行%s）没拿到新日期**：rowb=%r 期望 %r,%r"
                   % (kv.get("b2hr"), rowb, exp1, exp2))
    try:
        if int(kv.get("find2", "-999")) <= 0:
            bad.append("_mfFindDateCol(块2, 新日期)=%s ⇒ 块2 认不出新日期"
                       "（自动填充路径会再插一列 ⇒ 同日期两列）" % kv.get("find2"))
    except ValueError:
        bad.append("find2 不是数字：%r" % kv.get("find2"))
    try:
        if int(kv.get("maxColDelta", "-1")) != 2:
            bad.append("追加列数不是 2（maxCol 增量=%s）⇒ 疑似多插列"
                       % kv.get("maxColDelta"))
    except ValueError:
        bad.append("maxColDelta 不是数字：%r" % kv.get("maxColDelta"))
    return bad


def _case(src: str, work: str, name: str, *, break_block: bool) -> tuple[list[str], str]:
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（真机红线：同名文件不能同时打开）
    copy = os.path.join(work, fx.unique_filename(name + ".xlsm", "blockhdr"))
    _write_variant(src, copy, break_block=break_block)
    line = _run_probe(copy)
    kv = _parse(line)
    log("  [%s] %s" % (name, line or "(无 [BHS] 行)"))
    return _judge(kv), line


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真机：双块表块头行同步闸（批量入口）")
    ap.add_argument("--selftest", action="store_true",
                    help="只跑判据的纯 CPU 自检（合成读数，不碰 WPS）")
    args = ap.parse_args(argv)

    if args.selftest:
        print("===== verify_block_hdr_sync --selftest =====")
        good = {"exp1": "44056", "exp2": "44059", "b2hr": "47",
                "row1": "44056,44059", "rowb": "44056,44059",
                "find2": "7", "maxColDelta": "2"}
        bad = dict(good)
        bad["rowb"] = "44051,44051"
        bad["find2"] = "-1"
        p1 = _judge(good)
        p2 = _judge(bad)
        ok = (not p1) and bool(p2)
        print("  好读数判据数（期望 0）：%d" % len(p1))
        print("  坏读数判据数（期望 >0）：%d" % len(p2))
        for p in p2:
            print("    - " + p)
        print("----- 结果：%s -----" % ("PASS" if ok else "FAIL"))
        return 0 if ok else 1

    if not os.path.exists(STD):
        log("  SKIP：标准模板不在场（data/ 不入库）—— 显式跳过，不是『通过』")
        return 2
    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        log("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    work = tempfile.mkdtemp(prefix="_block_hdr_gate_")
    try:
        log("=== 真机：双块表块头行同步闸（%s）===" % SHEET)
        bad_cur, line_cur = _case(STD, work, "当前宏", break_block=False)
        bad_ctl, line_ctl = _case(STD, work, "对照_删掉块头同步", break_block=True)

        problems: list[str] = []
        if bad_cur:
            problems.append("当前宏未同步块2 表头行：%s" % "；".join(bad_cur))
        if not bad_ctl:
            problems.append(
                "反向对照**没有**判出缺口 ⇒ 本闸无分辨力（删掉块头同步块后仍判通过）")
        for p in problems:
            log("  FAIL " + p)
        if problems:
            log("----- 结果：FAIL -----")
            return 1
        log("  当前宏：块2 表头行拿到新日期且 _mfFindDateCol>0 ✅")
        log("  反向对照：删掉块头同步块后判出缺口 ✅（判别力成立）")
        log("----- 结果：PASS -----")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            q = quiesce_wps(paths=None, timeout=60)
            log("WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))
        except Exception as exc:  # noqa: BLE001
            log("WPS 收尾失败：%r" % (exc,))


if __name__ == "__main__":
    raise SystemExit(main())
