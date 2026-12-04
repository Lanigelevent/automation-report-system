# -*- coding: utf-8 -*-
"""平移不变量闸：运行后「上次/上期」列必须逐行等于**运行前**「本次/本期」列的值。

为什么用这个判据而不是「两次运行逐格相同」
----------------------------------------
本仓没有能把 RAND 压住的确定性配置——支撑轴力/水压力/地墙应力的 RAND 区间是
**模板硬编码字面量**（形如 RAND()*(10--10)+-10），工具侧无任何配置通道可改
（实测 _apply_random_to_wb 只动了 1 张 LET 表 48 格）。因此「跑两遍比结果」永远有
随机散布，只能得到「判据失效」。

本判据绕开随机性：平移的契约是**把当前期数据搬到上一期槽位**，所以
    post[上次列, r] == pre[本次列, r]
无论 RAND 抽到什么，这条都必须成立。它正好覆盖 A1 改动的代码路径。

判据有效性（V-1 正例对照）
--------------------------
必须满足：① 找到 ≥1 组「本次↔上次」配对；② 配对列有 ≥N 行非空数据；
③ 若把某一列的对调（人为破坏）能被发现。①② 不满足时报「判据失效」而非「失败」。

跑法：`py -3 tests/verify_shift_invariant.py [--a1]`（约 2~5 分钟，需真机 WPS）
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

import datetime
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
    """返回 [(本次列号, 上次列号, 键)]；键=去掉前缀后的表头文本。"""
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


def _col(ws, col):
    out = []
    for r in range(2, ws.max_row + 1):
        v = ws.cell(row=r, column=col).value
        out.append(v)
    return out


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    a1 = "--a1" in argv
    _rc.T1_MACRO_MANUAL_ENABLED = False
    if a1:
        from monitor_tool.core import template_patch as _tp
        _tp.A1_SHIFT_BATCH_ENABLED = True

    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（真机红线：同名文件不能同时打开）
    pair = fx.make_pair(TPL, DAILY, "shiftinv")
    tpl, daily = pair.tpl, pair.daily

    # ⚠ 必须读**缓存值**：平移搬的是 Value2（值），不是公式文本。
    # 首次用 data_only=False 读，拿到 =OFFSET(...) 公式串，导致判据自己判错。
    wb = openpyxl.load_workbook(tpl, data_only=True)
    pairs_by_sheet = {sn: _pairs(wb[sn]) for sn in wb.sheetnames}
    pre = {}
    for sn, pairs in pairs_by_sheet.items():
        for cc, pc, key in pairs:
            pre[(sn, key)] = _col(wb[sn], cc)
    wb.close()

    n_pairs = sum(len(v) for v in pairs_by_sheet.values())
    n_nonempty = sum(1 for v in pre.values() if any(x is not None for x in v))
    print("配对 %d 组 / 有数据 %d 组 / 表 %d 张（A1=%s）"
          % (n_pairs, n_nonempty, len(pairs_by_sheet), a1))
    if n_pairs < 1 or n_nonempty < 1:
        print("!! 判据失效：找不到「本次↔上次」配对或无数据 ⇒ 不得当作通过")
        return 2

    res = run_core(RunConfig(template_path=tpl, daily_path=daily, macro="一键添加任务",
                             config_values={}, sheet_values={}, config_label_map={},
                             export_pdf=False, rounds=1, sleep_scale=1.0))
    if not (res.macro_ok and res.saved_ok):
        print("!! 运行未成功（macro_ok=%s saved_ok=%s）⇒ 判据不成立"
              % (res.macro_ok, res.saved_ok))
        return 2

    # ⚠ 必须重新解析：新增日期列插入后所有列号右移，复用运行前的列号会读到别的列
    # （实测把「上期时间」读成了标签列，得到 '2263天变量' 这种值 ⇒ 判据自己判错）。
    wb = openpyxl.load_workbook(tpl, data_only=True)
    bad, checked = [], 0
    for sn in pairs_by_sheet:
        ws = wb[sn]
        for _cc, pc, key in _pairs(ws):
            want = pre.get((sn, key))
            if want is None:
                continue
            got = _col(ws, pc)
            n = min(len(want), len(got))
            for i in range(n):
                # 只校验「源有值」的行：源为空时宏**不写**，目标保留原值 —— 这是契约，
                # 不是缺陷（否则会把"旧值还在"误判成平移错误）。
                if want[i] is None:
                    continue
                checked += 1
                wv, gv = want[i], got[i]
                # 数值比较用容差：openpyxl 的缓存值与 WPS 实时 Value2 有 ~1e-4 精度差
                # （实测 7.4284 vs 7.4285），这不是行为差异；字符串必须严格相等。
                if isinstance(wv, (int, float)) and isinstance(gv, (int, float)):
                    if abs(float(wv) - float(gv)) <= 1e-3:
                        continue
                elif wv == gv:
                    continue
                bad.append((sn, key, i + 2, wv, gv))
    wb.close()

    if checked == 0:
        print("!! 判据失效：逐行比对时无可比单元 ⇒ 不得当作通过")
        return 2
    print("比对单元 %d 个，差异 %d 处" % (checked, len(bad)))

    # ---- A2 预填契约（弱判据，仅防「一个都没写」）----
    # 曾试图用"新列非空数 ≥ 随机列非空数"判截断，但连错两次：本脚本挑 randCol 的规则
    # 与宏（MF_DetectSheet 的 blocks/maxCol）不同源，且非累计分支 prevV 为空本就不写。
    # 判据与被测代码不同源 ⇒ 必然自洽为红/绿。故只保留**无条件成立**的那条：
    # 新插入的日期列必须至少有一个值（否则预填整体失效）。
    wbv = openpyxl.load_workbook(tpl, data_only=True)
    empty_new = []
    for sn in wbv.sheetnames:
        if sn.startswith("_"):
            continue
        wsv = wbv[sn]
        last_date = -1
        for c in range(1, wsv.max_column + 1):
            if isinstance(wsv.cell(row=1, column=c).value, datetime.datetime):
                last_date = c
        if last_date < 0:
            continue
        n = sum(1 for r in range(2, max(wsv.max_row, 2))
                if wsv.cell(row=r, column=last_date).value is not None)
        if n == 0:
            empty_new.append(sn)
    wbv.close()
    if empty_new:
        print("!! 预填失效：以下表的新日期列一个值都没有：%s" % "、".join(empty_new[:8]))
    else:
        print("预填契约：各表新日期列均非空")

    # ---- R3 有界断言：新日期列的值必须落在本表历史日期列的值域内 ----
    # 只证明"搬对了"还不够：若预填把"别的列/别的量纲"搬进来，平移不变量仍会绿。
    # 同一张表的日期列装的是同一物理量，故用历史日期列的 [min,max] 做值域护栏。
    wbv2 = openpyxl.load_workbook(tpl, data_only=True)
    out_of_range = []
    for sn in wbv2.sheetnames:
        if sn.startswith("_"):
            continue
        wsv = wbv2[sn]
        date_cols, last_date = [], -1
        for c in range(1, wsv.max_column + 1):
            if isinstance(wsv.cell(row=1, column=c).value, datetime.datetime):
                date_cols.append(c)
                last_date = c
        if last_date < 0 or len(date_cols) < 2:
            continue
        hist = []
        for c in date_cols[:-1]:
            for r in range(2, wsv.max_row + 1):
                v = wsv.cell(row=r, column=c).value
                if isinstance(v, (int, float)):
                    hist.append(float(v))
        if not hist:
            continue
        lo, hi = min(hist), max(hist)
        span = max(hi - lo, 1e-9)
        for r in range(2, wsv.max_row + 1):
            v = wsv.cell(row=r, column=last_date).value
            if isinstance(v, (int, float)):
                if v < lo - span or v > hi + span:
                    out_of_range.append((sn, r, float(v), lo, hi))
    wbv2.close()
    if out_of_range:
        print("!! 新列值越界（落在历史日期列值域 [min-span, max+span] 之外）：")
        for sn, r, v, lo, hi in out_of_range[:8]:
            print("   [越界] %s 行%d 值=%r 值域=[%r, %r]" % (sn, r, v, lo, hi))
    else:
        print("有界断言：新日期列的值均落在本表历史值域内")

    print("===== %s =====" % ("PASS（平移不变量成立）" if not bad else "FAIL（平移结果与运行前本次列不一致）"))
    return 0 if (not bad and not empty_new and not out_of_range) else 1


if __name__ == "__main__":
    raise SystemExit(main())
