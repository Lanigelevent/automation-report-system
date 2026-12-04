# -*- coding: utf-8 -*-
"""真机 **宏整块化等价闸**（P7-3 方向②）：**同一个宏**开关整块写 ⇒ 产物逐格等价。

为什么需要这道闸（2026-10-21）
------------------------------
P7-3 方向② 把模板宏里的**逐格写**改成**整块写**（``MF_FixRateFormula`` 的
NJ/NI/NA 三处）⇒ 这是**改用户的汇总表**的写值路径 ⇒ 判据错一次就是**数据损坏**
⇒ 必须有**行为级**等价闸（ADR-6：不许只读源码断言）。

⚠ **两轨必须是"同一个宏"**（只差整块写开关）—— 否则两轨之间的差异里会混进
"补丁版本差异"，结论就不纯了 ⇒ 故用宏里的**运行时开关** ``_mfVecEnabled()``
造对照轨（``core/template_patch.py`` 注入）⇒ A 轨 = 关、B 轨 = 开。

判据（四条，缺一条都会漏掉一类缺陷）
------------------------------------
① **公式层逐格相等**（**强判据，且对 RAND 免疫**）：
   两个产物里**每一个公式单元格**的公式文本必须完全相同，且公式**数量**相同。
   ⇒ 整块写只改"怎么写"，不改"写什么" ⇒ 公式文本必须逐字不变。
   ⇒ 公式文本是确定性的 ⇒ **不受 ``RAND()`` 不可复现的影响**（这是本闸的核心）。
② **表头逐格相等**（结构层）：行 1 的全部单元格值必须相同
   （日期表头序列 + 分析区表头）⇒ 追加位置/表头写错立刻判红。
③ **开关与路径都被证实**：B 轨（开）必须出现 ``[VEC] 整块写 NJ≥1 或 NA≥1 且 fb=0``
   ⇒ **"整块写 ≥1 次且零异常回退"**；A 轨（关）必须**一次整块写都没有**
   ⇒ 证明开关真的生效（否则"等价"可能只是因为压根没走新路径）。
④ **日期表头序列相同**（从行 1 抽日期型单元格）⇒ 人可读的摘要。

⚠ **为什么不用** ``core/dual_track.py::compare_runs`` 的"上一期列逐格相等"：
  那条判据**只在两轨共享同一份抽样时成立**（其 docstring 已写明误用会假红）。
  本闸的两轨**不共享抽样**（``RAND()`` 各跑各的）⇒ 那条判据必假红 ⇒ 不用。
  本闸改用**公式层逐格相等**（对 RAND 免疫）⇒ 这也是本闸的判别力来源。

跑法（**需真机 WPS**，机器须空闲；标准模板约 2~4 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_macro_vectorize_equiv.py
    web/backend/.venv/Scripts/python.exe tests/verify_macro_vectorize_equiv.py --prod
    web/backend/.venv/Scripts/python.exe tests/verify_macro_vectorize_equiv.py --selftest

退出码：0 = 等价；1 = 判红；2 = 环境不具备（显式 SKIP，**不等于通过**）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-22）：中文 Windows 控制台默认 cp936，打印 "✅/⇒" 这类字符
# 会 UnicodeEncodeError ⇒ 脚本**崩在打印上**（与"判红"不可分）。
# ⚠ stdout 被重定向到管道/文件时（CI、本地跑批写日志）改用 locale 编码（cp936）
#   ⇒ 最容易踩到「本地能跑、跑批就崩」。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import argparse
import contextlib
import datetime
import io
import os
import re
import shutil
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
from _wps_quiesce import quiesce_wps  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
# 列号→列字母：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本文件只转发）。
# 名字保持 `_col_letters`（既有调用点引它）⇒ 别名指向**同一个对象**，不是第二份实现。
from monitor_tool.core.column_ref import col_letter as _col_letters  # noqa: E402
from monitor_tool.core.template_patch import repair_macro  # noqa: E402

MACRO = "一键合并执行"
STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")


def log(msg: str) -> None:
    """日志输出（flush ⇒ 被子进程/重定向时不丢）。"""
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 判据实现（纯函数，可离线自检）
# --------------------------------------------------------------------------- #

#: 宏里"整块写开关"的函数（由 `core/template_patch.py` 注入）。
#: ⚠ **为什么用运行时开关做对照**：两轨必须是**同一个宏**（只差开关），
#:   否则两轨之间的差异里会混进"补丁版本差异"，结论就不纯了。
_VEC_SWITCH_RE = re.compile(
    r"(function\s+_mfVecEnabled\s*\(\s*\)\s*\{[^}]*?return\s+)true(\s*;[^}]*?\})", re.S)


def _set_vec_switch(path: str, enabled: bool) -> bool:
    """把工作簿宏里的「整块写开关」设成开/关（改 ``xl/JDEData.bin``，其余部件原样）。

    :returns: 是否成功改到（False = 没找到开关 ⇒ 调用方必须判红，不能当成"关掉了"）
    """
    import zipfile

    from monitor_tool.core.constants import BIN_MACRO
    from monitor_tool.core.template_patch import decode_bin, encode_bin

    try:
        with zipfile.ZipFile(path) as z:
            items = [(i, z.read(i.filename)) for i in z.infolist()]
    except Exception:  # noqa: BLE001
        return False
    if not any(i.filename == BIN_MACRO for i, _ in items):
        return False
    out = []
    hit = False
    for info, data in items:
        if info.filename == BIN_MACRO:
            js = decode_bin(data)
            want = "true" if enabled else "false"
            js2, n = _VEC_SWITCH_RE.subn(lambda m: m.group(1) + want + m.group(2), js, count=1)
            hit = (n > 0)
            data = encode_bin(js2)
        out.append((info, data))
    if not hit:
        return False
    tmp = path + ".vecswap"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for info, data in out:
            zout.writestr(info, data)
    os.replace(tmp, path)
    return True


def formula_cells(path: str) -> tuple[dict[tuple[str, str], str], dict[str, list]]:
    """读出产物里**全部公式单元格**的公式文本 + 每张表的行 1 表头。

    :returns: ``({(表名, 单元格): 公式文本}, {表名: [行1的单元格值]})``

    ⚠ 用 ``data_only=False``：openpyxl 此时给出**公式文本**（确定性 ⇒ 对 RAND 免疫）。
    ⚠ 只收"以 = 开头的字符串"：**字面值**（含宏预填复制来的 RAND 值）不收
      ⇒ 两轨那些值天然不同（RAND 不可复现）⇒ 收进来必然假红。
    """
    out: dict[tuple[str, str], str] = {}
    headers: dict[str, list] = {}
    wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
    try:
        for ws in wb.worksheets:
            hdr: list = []
            for r_i, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if r_i == 1:
                    hdr = list(row)
                for c_i, v in enumerate(row, start=1):
                    if isinstance(v, str) and v.startswith("="):
                        out[(ws.title, "%s%d" % (_col_letters(c_i), r_i))] = v
            headers[ws.title] = hdr
        return out, headers
    finally:
        wb.close()


def date_headers(header_row: list) -> list:
    """从行 1 抽出日期型单元格（序列号/日期对象），保持顺序。"""
    out = []
    for v in header_row:
        if isinstance(v, datetime.datetime):
            out.append(v.date())
        elif isinstance(v, datetime.date):
            out.append(v)
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and 20000 < float(v) < 80000:
            out.append(float(v))
    return out


def compare_formulas(a_path: str, b_path: str) -> list[str]:
    """判据①：两产物的**公式单元格**必须逐格相同（且数量相同）。"""
    fa, ha = formula_cells(a_path)
    fb, hb = formula_cells(b_path)
    problems: list[str] = []
    only_a = sorted(set(fa) - set(fb))
    only_b = sorted(set(fb) - set(fa))
    if only_a:
        problems.append("旧宏有、新宏没有的公式格 %d 个（前 5：%r）"
                        % (len(only_a), only_a[:5]))
    if only_b:
        problems.append("新宏有、旧宏没有的公式格 %d 个（前 5：%r）"
                        % (len(only_b), only_b[:5]))
    diff = [(k, fa[k], fb[k]) for k in sorted(set(fa) & set(fb)) if fa[k] != fb[k]]
    if diff:
        problems.append("公式文本不一致 %d 处（前 5：%r）" % (len(diff), diff[:5]))
    # 判据②：行 1 表头逐格相等
    for sheet in sorted(set(ha) | set(hb)):
        ra, rb = ha.get(sheet) or [], hb.get(sheet) or []
        if len(ra) != len(rb):
            problems.append("表 %s 的行 1 长度不同：%d vs %d" % (sheet, len(ra), len(rb)))
            continue
        bad = [(i + 1, x, y) for i, (x, y) in enumerate(zip(ra, rb)) if x != y]
        if bad:
            problems.append("表 %s 的行 1 表头不一致 %d 处（前 3：%r）" % (sheet, len(bad), bad[:3]))
    return problems


def read_vec_log(path: str) -> dict[str, int]:
    """从产物的 ``_RunLog`` 表读出 ``[VEC] 整块写 …`` 计数（判据③）。"""
    try:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    except Exception:  # noqa: BLE001
        return {}
    try:
        if "_RunLog" not in wb.sheetnames:
            return {}
        ws = wb["_RunLog"]
        out: dict[str, int] = {}
        for row in ws.iter_rows(min_col=2, max_col=2, values_only=True):
            v = row[0]
            if not isinstance(v, str) or not v.startswith("[VEC]"):
                continue
            for part in v.replace("[VEC]", "").split():
                if "=" not in part:
                    continue
                k, _, val = part.partition("=")
                try:
                    out[k.strip().lower()] = int(val.strip())
                except ValueError:
                    continue
        return out
    finally:
        wb.close()


# --------------------------------------------------------------------------- #
# 真机执行
# --------------------------------------------------------------------------- #

def _run_one(path: str) -> tuple[bool, str]:
    """在产物上跑一次 run_core（A 层**关**，让宏自己的输出可见）。"""
    from monitor_tool.core import sampling_apply as _sa

    buf = io.StringIO()
    ok = False
    old = _sa.T2_SAMPLING_ENABLED
    try:
        _sa.T2_SAMPLING_ENABLED = False
        with contextlib.redirect_stdout(buf):
            res = _rc.run_core(_rc.RunConfig(
                template_path=path, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=None, export_pdf=False, pdf_append_date=False,
                rounds=1, sleep_scale=0.5))
        ok = bool(getattr(res, "macro_ok", False)) and bool(getattr(res, "saved_ok", False))
    except Exception as exc:  # noqa: BLE001 - 失败要留痕，不能崩
        buf.write("\n! run_core 异常：%r\n" % (exc,))
    finally:
        _sa.T2_SAMPLING_ENABLED = old
    return ok, buf.getvalue()


def _check_subject(label: str, src: str) -> list[str]:
    """跑完一个主体的等价比对，返回问题列表（空 = 通过）。"""
    problems: list[str] = []
    work = tempfile.mkdtemp(prefix="_vec_equiv_")
    # 【2026-10-23 · F4 预防层】两份副本用**唯一文件名**（真机红线：同名文件不能
    # 同时打开）⇒ 旧宏轨与新宏轨的副本名**互不相同**，跨套件也不会撞名
    a_path = fx.copy_unique(src, work, "vec_old")
    b_path = fx.copy_unique(src, work, "vec_new")
    try:
        # 两轨都先打上当前补丁（保证是同一个宏版本）
        for path in (a_path, b_path):
            rep = repair_macro(path, None)
            # ⚠ 补丁报告的"是否成功"在 `after.ok`（顶层 ok 对"仅打补丁"路径可能是 None）
            after = rep.get("after") if isinstance(rep.get("after"), dict) else {}
            if not bool(after.get("ok")):
                problems.append("%s：打补丁失败（%s）：%s" % (label, path, after))
        # A 轨：**关掉**整块写开关（同一个宏，只差这个开关 ⇒ 差异精确等于"整块写本身"）
        if not _set_vec_switch(a_path, False):
            problems.append("%s：没找到宏里的整块写开关（_mfVecEnabled）⇒ 无法造'关'对照轨" % label)
        # B 轨：开关保持默认（开）

        log("\n=== 主体：%s（%s）===" % (label, os.path.basename(src)))
        for tag, path in (("A 关整块写", a_path), ("B 开整块写", b_path)):
            t0 = time.time()
            ok, out = _run_one(path)
            log("  %-8s rc-ok=%s 用时 %.1fs" % (tag, ok, time.time() - t0))
            if not ok:
                problems.append("%s %s：run_core 未成功" % (label, tag))
                for ln in [x.strip() for x in out.splitlines() if x.strip()][-6:]:
                    problems.append("    " + ln)
            # 🔴 真机纪律：每个用例结束**完全关闭 WPS**（同名文件不得跨用例占用）
            try:
                q = quiesce_wps(paths=[path], timeout=90)
                if not q.get("ok"):
                    problems.append("%s %s：WPS 未完全退出（%r）" % (label, tag, q.get("remaining")))
            except Exception as exc:  # noqa: BLE001
                problems.append("%s %s：关闭 WPS 失败（%r）" % (label, tag, exc))

        # 判据①②
        problems.extend(compare_formulas(a_path, b_path))
        # 判据③：整块路径真被走到（B 轨有 / A 轨无 ⇒ 开关生效且新路径真被走到）
        vec_a = read_vec_log(a_path)
        vec_b = read_vec_log(b_path)
        log("  A 关整块写留痕：[VEC] %r" % vec_a)
        log("  B 开整块写留痕：[VEC] %r" % vec_b)
        if not vec_b:
            problems.append("%s：B 轨产物里没有 [VEC] 整块写留痕 ⇒ 无法证明整块路径被走到"
                            % label)
        else:
            if int(vec_b.get("nj", 0)) <= 0 and int(vec_b.get("na", 0)) <= 0:
                problems.append("%s：B 轨整块写次数为 0（nj=%s na=%s）⇒ 本轮没走新路径"
                                % (label, vec_b.get("nj"), vec_b.get("na")))
            if int(vec_b.get("fb", 0)) != 0:
                problems.append("%s：B 轨整块写出现 %s 次异常回退（应为 0）"
                                % (label, vec_b.get("fb")))
        if vec_a and (int(vec_a.get("nj", 0)) > 0 or int(vec_a.get("na", 0)) > 0):
            problems.append("%s：A 轨（开关关）却仍发生整块写（nj=%s na=%s）⇒ 开关没生效"
                            % (label, vec_a.get("nj"), vec_a.get("na")))
        # 判据④：日期表头序列
        _fa, ha = formula_cells(a_path)
        _fb, hb = formula_cells(b_path)
        for sheet in sorted(set(ha) | set(hb)):
            da = date_headers(ha.get(sheet) or [])
            db = date_headers(hb.get(sheet) or [])
            if da != db:
                problems.append("%s：表 %s 的日期表头序列不同：%r vs %r"
                                % (label, sheet, da[-3:], db[-3:]))
        return problems
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _selftest() -> int:
    """纯 CPU 判别力自检：喂已知好/坏产物，必须逐条判对。

    ⚠ 真机闸门也必须有自检：真机跑一趟数分钟，"判据恒绿"与"产品真好"
      在输出上**长得一样**。
    """
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="_vec_self_") as td:
        p = os.path.join(td, "self.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "T"
        ws.append(["点号", "本次时间", "上次时间"])
        ws.append([1, "=NM$1", 5])
        ws.append([2, "=NM$1", 6])
        wb.save(p)
        wb.close()

        # 好产物：公式与表头都相同
        good = os.path.join(td, "good.xlsx")
        shutil.copy2(p, good)
        if compare_formulas(p, good):
            problems.append("好产物被误判：%r" % compare_formulas(p, good))

        # 坏产物①：公式文本被改坏（整块写写错了相对引用）
        bad1 = os.path.join(td, "bad1.xlsx")
        wb = openpyxl.load_workbook(p)
        wb["T"]["B3"] = "=NM2"          # 本该是 "=NM$1"
        wb.save(bad1)
        wb.close()
        got = compare_formulas(p, bad1)
        if not any("公式文本不一致" in g for g in got):
            problems.append("坏产物①（公式被改坏）未判红：%r" % got)

        # 坏产物②：公式格数量不同（少了公式）
        bad2 = os.path.join(td, "bad2.xlsx")
        wb = openpyxl.load_workbook(p)
        wb["T"]["B3"] = 7               # 公式被抹成常量
        wb.save(bad2)
        wb.close()
        got = compare_formulas(p, bad2)
        if not any("公式格" in g for g in got):
            problems.append("坏产物②（公式格数量不同）未判红：%r" % got)

        # 坏产物③：表头不同
        bad3 = os.path.join(td, "bad3.xlsx")
        wb = openpyxl.load_workbook(p)
        wb["T"]["A1"] = "别的"
        wb.save(bad3)
        wb.close()
        got = compare_formulas(p, bad3)
        if not any("表头不一致" in g for g in got):
            problems.append("坏产物③（表头不同）未判红：%r" % got)

        # [VEC] 留痕解析
        rl = os.path.join(td, "runlog.xlsx")
        wb = openpyxl.Workbook()
        ws2 = wb.active
        ws2.title = "_RunLog"
        ws2.append(["时间", "[VEC] 整块写 NJ=3 NA=2 fb=0"])
        wb.save(rl)
        wb.close()
        got = read_vec_log(rl)
        if got.get("nj") != 3 or got.get("na") != 2 or got.get("fb") != 0:
            problems.append("[VEC] 留痕解析错：%r" % got)

    for p_ in problems:
        print("  FAIL " + p_)
    if problems:
        print("----- 结果：判别力自检失败 -----")
        return 1
    print("----- 结果：判别力自检通过（好产物不误报 / 三类坏产物均判红 / 留痕解析正确）-----")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="宏整块化等价闸（旧宏 vs 新宏）")
    ap.add_argument("--prod", action="store_true", help="用生产汇总表（默认用标准模板）")
    ap.add_argument("--selftest", action="store_true", help="只跑判别力自检（纯 CPU）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    src = PROD if args.prod else STD
    if not os.path.exists(src):
        print("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2
    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    problems = _check_subject("生产汇总表" if args.prod else "标准模板", src)
    if problems:
        print("\n===== 不等价 =====")
        for p in problems:
            print("  ! " + p)
        return 1
    print("\n===== 结果：等价（公式层逐格相等 + 表头一致 + 整块路径已走到且零回退）=====")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
