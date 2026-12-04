# -*- coding: utf-8 -*-
"""真机 **T1 双轨等价闸**（T1「宏期 MANUAL + Python 预平移」启用的**最后**一道闸）。

为什么需要这道闸（2026-10-20 实测背景）
--------------------------------------
T1 把「本次→上次」的平移**前移到 Python 侧**、并把宏期切到 `Calculation=MANUAL`
⇒ 墙钟 283s → 56s（5.1×）。但它把**宏期的平移换成了 Python 的平移** ⇒
一旦 Python 侧与宏**不同源**（配对规则不同、写的行不同、写的形态不同），
「上次」列会**永久停在错值**而**无任何报错**（本次变化量恒 0，用户看不出来）。

⚠ **验收口径（2026-10-20 首轮真机实测后更正，勿回退）**
------------------------------------------------------
最初想的"两轨逐格等价"**不是** T1 的正确判据 —— 实测与机理都否定了它：
  · `RAND()` 不可复现，且 auto-calc 轨在宏内写入时会连带重算「本次」列 ⇒
    **上一期列在两轨之间本就会变**（不是确定性格）；
  · T1 的**存在意义**就是修正 auto-calc 轨"预填复制旧基线"的值缺陷 ⇒
    **抽样列的值本来就应该不同**（T1 轨应更对）。
⇒ 正确判据（三条，本脚本验前两条；第三条由既有值级真机套件验）：
  ① **A1 平移不变量**（只查 T1 开的那一轨）：运行后「上次/上期」列 ==
     运行前「本次/本期」列（逐表逐格，源空行除外）—— **安全性**判据；
  ② **结构判据**：两轨的**日期表头**必须完全相同（与 RAND 无关，出现差异即异常）；
  ③ **值级判据**：T1 开的那一轨还必须通过既有的值级真机闸
     （`tests/verify_dual_tolerance_live.py` 双限差 + `verify_data_correctness_live.py`
     数据正确性分布）—— 见 TODO §1.4 P7-3 的启用清单。

跑法（**需真机 WPS**，约 2.5 分钟；生产汇总表另加约 7 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_t1_dual_track.py
    web/backend/.venv/Scripts/python.exe tests/verify_t1_dual_track.py --prod
    web/backend/.venv/Scripts/python.exe tests/verify_t1_dual_track.py --selftest  # 纯 CPU

退出码：0 = 不变量 + 结构均成立；1 = 判红；2 = 环境不具备（显式 SKIP）。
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

import contextlib
import datetime
import io
import os
import shutil
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
from _wps_quiesce import quiesce_wps  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core.readback import _to_date  # noqa: E402
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

MACRO = "一键合并执行"
CUR_PREFIX = ("本次", "本期")
PREV_PREFIX = ("上次", "上期")

# 主体：① 标准模板（默认，快）；② 生产汇总表（`--prod`，最真实但慢）
SUBJECT_STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
SUBJECT_PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")


def log(msg: str) -> None:
    print(msg, flush=True)


def _pairs(ws) -> list[tuple[int, int, str]]:
    """返回 [(本次列号, 上次列号, 键)]；键 = 去掉前缀后的表头文本（与宏同口径）。

    重复表头取**最后一列**（宏是 `cur[key] = i` 直接赋值，后者覆盖前者；
    用 ``setdefault`` 取第一列会与宏不同源 —— 虽然真实模板无重复表头，
    但判据必须与宏同口径，否则遇到重复列时闸门自己判错）。
    """
    cur: dict[str, int] = {}
    prev: dict[str, int] = {}
    for c in range(1, ws.max_column + 1):
        h = ws.cell(row=1, column=c).value
        if not isinstance(h, str):
            continue
        for p in CUR_PREFIX:
            if h.startswith(p):
                cur[h[len(p):]] = c
                break
        for p in PREV_PREFIX:
            if h.startswith(p):
                prev[h[len(p):]] = c
                break
    return [(cur[k], prev[k], k) for k in cur if k in prev]


def _col(ws, col: int) -> list:
    return [ws.cell(row=r, column=col).value for r in range(2, ws.max_row + 1)]


def _snapshot(tpl: str) -> dict[tuple[str, str], list]:
    """快照每张表「本次」列的**缓存值**（平移搬的是值，不是公式文本）。"""
    wb = openpyxl.load_workbook(tpl, data_only=True)
    try:
        out: dict[tuple[str, str], list] = {}
        for sn in wb.sheetnames:
            for cc, _pc, key in _pairs(wb[sn]):
                out[(sn, key)] = _col(wb[sn], cc)
        return out
    finally:
        wb.close()


def _same_value(a, b) -> bool:
    """两个值是否同值（**与 `verify_shift_invariant.py` 同口径**）。

    数值留 1e-3 容差：openpyxl 的缓存值与 WPS 实测 Value2 有 ~1e-4 精度差
    （实测 7.4284 vs 7.4285），那不是行为差异；字符串/日期必须严格相等。
    """
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-3
    return a == b


def _shift_invariant(tpl: str, before: dict[tuple[str, str], list]) -> tuple[int, int, int, list[str]]:
    """A1 不变量：运行后「上次」列 == 运行前「本次」列。

    返回 ``(配对数, 比对单元数, 差异数, 样例)``。

    ⚠ 三条口径（缺一条就会**假红**，口径与 `verify_shift_invariant.py` 同源）：
      · **源为空的行不比**：宏明确 `if (v !== null)` 才写 ⇒ 源空时目标保留原值，
        拿"运行前的 None"去比"运行后残留的旧值"必然不等，但那是契约不是缺陷；
      · 只比两列**重叠**的行：新增日期列可能把 max_row 撑大，列尾长度不同不等于错；
      · 数值留 1e-3 容差（见 ``_same_value``）。
    """
    wb = openpyxl.load_workbook(tpl, data_only=True)
    try:
        total = 0
        checked = 0
        diff = 0
        samples: list[str] = []
        for sn in wb.sheetnames:
            for _cc, pc, key in _pairs(wb[sn]):
                pre = before.get((sn, key))
                if pre is None:
                    continue
                now = _col(wb[sn], pc)
                total += 1
                n = min(len(now), len(pre))
                for i in range(n):
                    want = pre[i]
                    if want is None:      # 源空 ⇒ 宏不写，目标保留原值（契约）
                        continue
                    checked += 1
                    if not _same_value(want, now[i]):
                        diff += 1
                        if len(samples) < 5:
                            samples.append("%s/%s 行%d：运行前本次=%r 运行后上次=%r"
                                           % (sn, key, i + 2, want, now[i]))
        return total, checked, diff, samples
    finally:
        wb.close()


def _date_headers(path: str, sheets: set[str] | None = None) -> dict[str, list]:
    """每张监测表的**日期表头**（只取「首个日期列起的连续日期段」）。

    为什么必须过滤连续段（2026-10-20 首轮实测踩到）：分析区里的派生日期单元格
    （如 `本次时间 =NM2`）在 data_only 下也求值成日期，会被误算成日期列 ⇒
    两轨因计算模式不同读出不同值 ⇒ **假结构差异**。宏 `MF_DetectSheet` 的口径
    正是"从首个日期列起的连续段"，这里照抄，保证判据与被测宏同源。
    """
    out: dict[str, list] = {}
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        for ws in wb.worksheets:
            if sheets is not None and ws.title not in sheets:
                continue
            dates: list = []
            prev = None
            for c in range(1, ws.max_column + 1):
                d = _to_date(ws.cell(row=1, column=c).value)
                if d is None:
                    continue
                if prev is None or c == prev + 1:
                    dates.append(d)
                    prev = c
                else:
                    break          # 连续段结束 ⇒ 后面的派生日期列不参与
            if dates:
                out[ws.title] = dates
        return out
    finally:
        wb.close()


def _structural_diff(a: dict[str, list], b: dict[str, list],
                     before: dict[str, list]) -> list[str]:
    """两轨的日期表头差异（**结构级**，与 RAND 无关 ⇒ 出现即必须解释）。

    三条一起判（缺一条都会漏掉一类结构缺陷）：
      · 两轨日期表头必须**逐项相同**；
      · 运行后的历史日期必须仍以**运行前**为前缀（不得改动历史）；
      · 必须**每个表都追加了新日期**（len 增长；期数不写死，允许宏按配置追加多期）。
    """
    problems: list[str] = []
    for sheet in sorted(before):
        pre = before[sheet]
        da, db = a.get(sheet), b.get(sheet)
        if da is None or db is None:
            problems.append("表 %s 的日期表头在一条轨里丢失（A=%s B=%s）"
                            % (sheet, "有" if da is not None else "无",
                               "有" if db is not None else "无"))
            continue
        if da != db:
            problems.append("表 %s 的日期表头不同：A 末三项=%r，B 末三项=%r"
                            % (sheet, da[-3:], db[-3:]))
            continue
        if da[:len(pre)] != pre:
            problems.append("表 %s 的历史日期被改动（前 %d 项不再等于基线）"
                            % (sheet, len(pre)))
            continue
        if len(da) <= len(pre):
            problems.append("表 %s 未追加新日期（运行前 %d 项，运行后 %d 项）"
                            % (sheet, len(pre), len(da)))
    return problems


def _run_one(tpl: str, t1_on: bool) -> tuple[bool, str]:
    """在**副本**上跑一次 run_core（T1 开/关），返回 (运行是否成功, 抓到的 stdout)。

    "成功"取 ``macro_ok and saved_ok`` —— **不是** ``outcome == "ok"``：
    outcome=warn（值级回读的 V1/V2 观察档）仍然是一次成功落盘的真实运行，
    拿 warn 当失败会让闸门在"数据其实已写出"时误判（与既有真机套件同口径）。
    """
    buf = io.StringIO()
    ok = False
    orig = _rc.T1_MACRO_MANUAL_ENABLED
    try:
        _rc.T1_MACRO_MANUAL_ENABLED = t1_on
        with contextlib.redirect_stdout(buf):
            res = run_core(RunConfig(
                template_path=tpl, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=None, export_pdf=False, pdf_append_date=False,
                rounds=1, sleep_scale=0.5))
        ok = bool(getattr(res, "macro_ok", False)) and bool(getattr(res, "saved_ok", False))
    except Exception as exc:  # noqa: BLE001 - 失败要留痕，不能崩
        buf.write("\n! run_core 异常：%r\n" % (exc,))
    finally:
        _rc.T1_MACRO_MANUAL_ENABLED = orig   # ⚠ 必须还原（见 2026-10-19 审查 P2-3）
    return ok, buf.getvalue()


def _check_subject(label: str, src: str) -> list[str]:
    """跑完一个主体的双轨比对，返回问题列表（空 = 通过）。"""
    problems: list[str] = []
    work = tempfile.mkdtemp(prefix="_t1dual_")
    # 【2026-10-23 · F4 预防层】两份副本用**唯一文件名**（真机红线：同名文件不能
    # 同时打开）⇒ 两轨各自的副本名**互不相同**，跨套件也不会撞名
    tpl_a = fx.copy_unique(src, work, "t1_a")
    tpl_b = fx.copy_unique(src, work, "t1_b")
    try:
        before = _snapshot(tpl_a)
        monitor_sheets = sorted({sn for (sn, _key) in before})
        dates_before = _date_headers(tpl_a, set(monitor_sheets))

        log("\n=== 主体：%s（%s）===" % (label, os.path.basename(src)))
        for tag, path, t1 in (("A 关 T1（基线）", tpl_a, False), ("B 开 T1", tpl_b, True)):
            t0 = time.time()
            ok, out = _run_one(path, t1)
            state = [ln.strip() for ln in out.splitlines() if "T1 状态" in ln]
            log("  %-14s rc-ok=%s  用时 %.1fs  %s"
                % (tag, ok, time.time() - t0, state[0] if state else "（无 T1 状态行）"))
            if not ok:
                problems.append("%s %s：run_core 未成功" % (label, tag))
                tail = [ln for ln in out.splitlines() if ln.strip()][-6:]
                for ln in tail:
                    problems.append("    %s" % ln.strip())
            if t1 and state and "applied" not in state[0]:
                problems.append("%s：T1 开启但状态不是 applied ⇒ %s" % (label, state[0]))

        # ① 结构判据（日期表头两轨必须相同 + 历史不被改动 + 确有追加）。
        #    ⚠ **不比「上一期列」的跨轨值**：RAND 不可复现且 auto-calc 轨会在宏内
        #    重算 ⇒ 上一期列本就会变（2026-10-20 首轮实测证伪了"逐格等价"口径）。
        dates_a = _date_headers(tpl_a, set(monitor_sheets))
        dates_b = _date_headers(tpl_b, set(monitor_sheets))
        n0 = sum(len(v) for v in dates_before.values())
        n1 = sum(len(v) for v in dates_a.values())
        log("    结构判据：%d 张表，日期列 %d → %d（A）/ %d（B）"
            % (len(monitor_sheets), n0, n1, sum(len(v) for v in dates_b.values())))
        for pr in _structural_diff(dates_a, dates_b, dates_before):
            problems.append("%s：%s" % (label, pr))

        # ② A1 平移不变量（**只查 T1 开的那一轨** —— 这是安全性判据）。
        #    A 轨的「上次」列在 auto-calc 下会被重算改变，不满足该不变量是**预期**，
        #    只作参考打印，不判红（否则闸门恒红，等于没闸）。
        total_b, checked_b, diff_b, samples_b = _shift_invariant(tpl_b, before)
        log("    A1 不变量（B 开 T1）：配对 %d 组，比对 %d 格，差异 %d"
            % (total_b, checked_b, diff_b))
        if total_b == 0 or checked_b == 0:
            problems.append("%s：A1 判据失效（配对 %d / 比对单元 %d）⇒ 不得当作通过"
                            % (label, total_b, checked_b))
        elif diff_b:
            problems.append("%s：A1 平移不变量不成立（差异 %d 格 / 配对 %d 组）"
                            % (label, diff_b, total_b))
            for s in samples_b:
                problems.append("    %s" % s)
        total_a, checked_a, diff_a, _ = _shift_invariant(tpl_a, before)
        log("    （参考）A 关 T1：配对 %d 组，比对 %d 格，差异 %d —— auto-calc 下"
            "上一期列会被重算，差异属预期，不作判据"
            % (total_a, checked_a, diff_a))
        return problems
    finally:
        # 🔴 真机纪律：每个用例结束**完全关闭 WPS**（同名文件不得跨用例占用）。
        # 本用例的两个副本不同名，但 WPS 实例会跨用例存活 ⇒ 仍必须退出实例。
        try:
            _q = quiesce_wps(paths=[tpl_a, tpl_b])
            if not _q.get("ok"):
                problems.append("%s：WPS 未完全退出（%r）⇒ 下一用例不得继续"
                                % (label, _q.get("remaining")))
        except Exception as exc:  # noqa: BLE001 - 清理失败要留痕，不能吞
            problems.append("%s：关闭 WPS 失败（%r）" % (label, exc))
        shutil.rmtree(work, ignore_errors=True)


def _selftest() -> int:
    """纯 CPU 判别力自检：喂已知好/坏产物给本脚本自己的判据，必须逐条判对。

    ⚠ 为什么真机闸门也要有自检：真机跑一趟 1.5 分钟，"判据恒绿"与"产品真好"
    在输出上**长得一样**。这里把三个判据的判别力钉死：
      · `_pairs`：重复表头取**最后一列**（与宏的赋值语义同源）；
      · `_shift_invariant`：源空的行**不比**（契约）、数值 1e-3 容差、
        漏搬/搬错必须判红、无配对落到"判据失效"；
      · `_date_headers` / `_structural_diff`：分析区派生日期**不得**算进日期段、
        两轨日期不同 / 历史被改 / 没追加 必须逐条判红。
    """
    problems: list[str] = []
    import openpyxl

    with tempfile.TemporaryDirectory(prefix="_t1dual_self_") as td:
        p = os.path.join(td, "self.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "T"
        ws.append(["点号", "本次高程", "上次高程", "本次高程"])  # 重复表头：后者覆盖
        ws.append([1, 100.0, 9.0, 100.0])
        ws.append([2, None, 8.0, None])                        # 源空 ⇒ 宏不写
        ws.append([3, 3.0, 7.0, 3.0])
        wb.save(p)
        wb.close()

        wb = openpyxl.load_workbook(p)
        got = _pairs(wb["T"])
        wb.close()
        if got != [(4, 3, "高程")]:
            problems.append("_pairs 重复表头未取最后一列：%r" % (got,))
        before = _snapshot(p)

        # 好产物：C2/C4 == 运行前「本次」；C3 保留旧值（源空不写）
        good = os.path.join(td, "good.xlsx")
        wb = openpyxl.load_workbook(p)
        ws = wb["T"]
        ws["C2"] = 100.00005            # 容差内的缓存值精度差 ⇒ 不算差异
        ws["C4"] = 3.0
        wb.save(good)
        wb.close()
        total, checked, diff, _ = _shift_invariant(good, before)
        if (total, checked, diff) != (1, 2, 0):
            problems.append("好产物被误判：total=%d checked=%d diff=%d（应 1/2/0）"
                            % (total, checked, diff))

        # 坏产物①：源值没搬过去（C2 还是旧值 9）⇒ 必须判 1 处差异
        bad1 = os.path.join(td, "bad1.xlsx")
        wb = openpyxl.load_workbook(p)
        wb["T"]["C4"] = 3.0
        wb.save(bad1)
        wb.close()
        total, checked, diff, _ = _shift_invariant(bad1, before)
        if diff != 1 or checked != 2:
            problems.append("坏产物①（漏搬一行）未判红：checked=%d diff=%d" % (checked, diff))

        # 坏产物②：搬错了值 ⇒ 必须判差异（容差不能宽到吞掉真错）
        bad2 = os.path.join(td, "bad2.xlsx")
        wb = openpyxl.load_workbook(p)
        ws = wb["T"]
        ws["C2"] = 101.0
        ws["C4"] = 3.0
        wb.save(bad2)
        wb.close()
        total, checked, diff, _ = _shift_invariant(bad2, before)
        if diff != 1:
            problems.append("坏产物②（搬错值）未判红：diff=%d" % diff)

        # 无配对 ⇒ 判据失效（total=0，调用方判红）
        empty = os.path.join(td, "empty.xlsx")
        wb = openpyxl.Workbook()
        wb.active.title = "T"
        wb.active.append(["点号", "数值"])
        wb.save(empty)
        wb.close()
        total, checked, diff, _ = _shift_invariant(empty, before)
        if total != 0 or checked != 0:
            problems.append("无配对表未落到判据失效：total=%d checked=%d" % (total, checked))

        # ---- 结构判据：连续日期段 + 两轨一致 + 历史前缀 + 确有追加 ----
        d1, d2, d3, d4 = (datetime.date(2024, 1, 1), datetime.date(2024, 1, 2),
                          datetime.date(2024, 1, 3), datetime.date(2024, 1, 4))
        dates_p = os.path.join(td, "dates.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "D"
        ws.append([d1, d2, None, d4])   # 第 4 列与日期段之间有间隔 ⇒ 派生日期，不算
        wb.save(dates_p)
        wb.close()
        got = _date_headers(dates_p)
        if got.get("D") != [d1, d2]:
            problems.append("连续日期段过滤失效（派生日期被算进来）：%r" % (got,))

        base = {"D": [d1, d2]}
        ok_after = {"D": [d1, d2, d3]}
        if _structural_diff(ok_after, ok_after, base):
            problems.append("结构判据误判好产物：%r"
                            % (_structural_diff(ok_after, ok_after, base),))
        if not _structural_diff({"D": [d1, d2, d4]}, ok_after, base):
            problems.append("结构判据未判出两轨日期不同（恒绿）")
        if not _structural_diff({"D": [d1, d3, d4]}, {"D": [d1, d3, d4]}, base):
            problems.append("结构判据未判出历史日期被改动（恒绿）")
        if not _structural_diff({"D": [d1, d2]}, {"D": [d1, d2]}, base):
            problems.append("结构判据未判出未追加新日期（恒绿）")

    if problems:
        for pr in problems:
            log("  FAIL %s" % pr)
        log("==== 自检: FAIL（判据本身不可信）====")
        return 1
    log("==== 自检: ALL PASS（配对 / 平移不变量 / 结构判据的判别力成立）====")
    return 0


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if "--selftest" in argv:
        return _selftest()
    subjects = [("标准模板", SUBJECT_STD)]
    if "--prod" in argv:
        subjects.insert(0, ("生产汇总表", SUBJECT_PROD))
    missing = [lab for lab, p in subjects if not os.path.exists(p)]
    if missing:
        log("SKIP 夹具不在场：%s" % "、".join(missing))
        return 2
    try:
        import win32com.client  # noqa: F401

        from monitor_tool.core.com_support import ensure_late_binding
        ensure_late_binding()
    except Exception as exc:  # noqa: BLE001 - 环境不具备即显式 SKIP
        log("SKIP 环境不具备（%r）" % (exc,))
        return 2

    t0 = time.time()
    problems: list[str] = []
    for label, src in subjects:
        problems.extend(_check_subject(label, src))
    log("\n总耗时 %.1fs" % (time.time() - t0))
    if problems:
        log("==== 总判定: FAIL ====")
        for p in problems:
            log("  FAIL %s" % p)
        return 1
    log("==== 总判定: ALL PASS（结构判据 + A1 平移不变量成立）====")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
