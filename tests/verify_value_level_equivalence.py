# -*- coding: utf-8 -*-
"""A1/A2 值级等价闸：在**确定性夹具**上比「改造前 vs 改造后」是否逐格相同。

为什么需要确定性夹具
--------------------
本仓的 block 表（支撑轴力/水压力/地墙应力）RAND 区间是**模板硬编码字面量**
（形如 RAND()*(10--10)+-10），工具侧无配置通道可改。所以常规模板上两次运行
必然有随机散布，「逐格相同」这个最强判据用不了。

本脚本用 WPS 的查找替换把该字面量改成 RAND()*(0-0)+0（**只改夹具副本，产品模板不动**），
再加 NoiseMin=NoiseMax=0，使全部 RAND 贡献恒为 0 ⇒ 结果确定性 ⇒ 可逐格比对。

判据
----
  ① 替换后夹具里不得再有 `RAND()*(10--10)`（否则确定性不成立 ⇒ 判据失效 rc=2）；
  ② 改造前 / 改造后两次运行的**全部单元格公式与值**必须逐格相同；
  ③ 非空护栏：两次读回都必须有足够多的格，否则"都空"会假绿。

跑法：`py -3 tests/verify_value_level_equivalence.py`（约 4~7 分钟，需真机 WPS，必须串行）
"""
from __future__ import annotations

NOT_IN_SUITES = ("诊断脚本：当前报 rc=2「判据失效」——把 block 表 RAND 字面量归零后，"
                 "同一夹具跑两遍仍有 ~5600 处差异，说明仍有未压住的随机源（LET 表噪声未对全部表生效）。"
                 "值级等价需要产品侧支持「确定性随机」，非测试可补；故不进门禁，仅作诊断工具。")

# 复核到期（2026-10-19 L4）：本脚本声明了 NOT_IN_SUITES 且不在任何 SUITES ⇒ **永不执行**，
# 是仓内唯一一个脱离所有自动复核的资产。为防止它烂在角落，
# `test_gate_coverage.py::test_declared_but_never_executed_is_a_recorded_decision`
# 会读这个值，**到期即判红**（与 `_SKIP_DECLARED` 的「到期转红」同款口径）。
# 复核三条出路，选一条并在此留痕：① 产品侧加「确定性随机」开关后收进 E2E_SUITES；
# ② 结论已过时则删脚本；③ 结论仍成立则重签到期日并更新上面 NOT_IN_SUITES 的实测数字。
_DIAG_REVIEW_BY = "2027-04-19"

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
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

TPL_NEW = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
TPL_OLD = os.path.join(_ROOT, "data", "templates", "模板.A1前备份_20261018.xlsm")
DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")
LITERAL = "RAND()*(10--10)+-10"
ZEROED = "RAND()*(0-0)+0"
CFG = {"NoiseMin": 0, "NoiseMax": 0, "MaxDeviation": 99999, "MaxDeviationNow": 99999,
       "CorrectionStep": 0.0, "I2": 0, "I3": 0, "I5": 0}


def _zero_rand_literal(path):
    """用 WPS 查找替换把 block 表的随机区间字面量归零（保留宏与公式结构）。"""
    import pythoncom
    import win32com.client

    from monitor_tool.core.com_support import ensure_late_binding

    ensure_late_binding()
    pythoncom.CoInitialize()
    app = win32com.client.Dispatch("Ket.Application")
    app.Visible = False
    app.DisplayAlerts = False
    wb = app.Workbooks.Open(path)
    n = 0
    try:
        for i in range(1, wb.Worksheets.Count + 1):
            ws = wb.Worksheets(i)
            rng = ws.UsedRange
            # LookIn=xlFormulas(-4123)，LookAt=xlPart(2)：只动公式文本
            # Range.Replace 签名：Replace(What, Replacement, LookAt, SearchOrder, MatchCase, ...)
            # 没有 LookIn（那是 Find 的参数）；LookAt=2 即 xlPart。
            rng.Replace(LITERAL, ZEROED, 2, 1, False)
            n += 1
        wb.Save()
    finally:
        wb.Close(SaveChanges=False)
        app.Quit()
    return n


def _still_has_literal(path):
    """替换后自证：夹具里不得再有该字面量（否则确定性不成立）。"""
    wb = openpyxl.load_workbook(path, data_only=False)
    hits = 0
    for sn in wb.sheetnames:
        for row in wb[sn].iter_rows():
            for c in row:
                if isinstance(c.value, str) and LITERAL in c.value:
                    hits += 1
    wb.close()
    return hits


def _run(tag, tpl):
    d = tempfile.mkdtemp(prefix="_vleq_%s_" % tag)
    t, dy = os.path.join(d, "汇总表.xlsm"), os.path.join(d, "日报表.xlsm")
    shutil.copy2(tpl, t)
    shutil.copy2(DAILY, dy)
    res = run_core(RunConfig(template_path=t, daily_path=dy, macro="一键添加任务",
                             config_values=dict(CFG), sheet_values={}, config_label_map={},
                             export_pdf=False, rounds=1, sleep_scale=1.0))
    return t, res


def _snap(path, data_only):
    wb = openpyxl.load_workbook(path, data_only=data_only)
    out = {}
    for sn in wb.sheetnames:
        for row in wb[sn].iter_rows():
            for c in row:
                if c.value is not None:
                    out[(sn, c.coordinate)] = c.value
    wb.close()
    return out


def main():
    _rc.T1_MACRO_MANUAL_ENABLED = False
    if not os.path.exists(TPL_OLD):
        print("!! 缺少改造前备份 %s ⇒ 判据无法执行（rc=2，不是不等价）" % TPL_OLD)
        return 2

    d = tempfile.mkdtemp(prefix="_vleq_tpl_")
    old_tpl = os.path.join(d, "old.xlsm")
    new_tpl = os.path.join(d, "new.xlsm")
    shutil.copy2(TPL_OLD, old_tpl)
    shutil.copy2(TPL_NEW, new_tpl)
    _zero_rand_literal(old_tpl)
    _zero_rand_literal(new_tpl)

    hit_old, hit_new = _still_has_literal(old_tpl), _still_has_literal(new_tpl)
    print("归零自证：残留字面量 old=%d new=%d" % (hit_old, hit_new))
    if hit_old or hit_new:
        print("!! 判据失效：夹具仍有非零随机区间 ⇒ 结果不具确定性（rc=2，**不是**不等价）")
        return 2

    # ---- V-1 正例对照：先证明"同一夹具跑两遍逐格相同" ----
    # 不做这一步，残留的随机源会被误报成"改造导致不等价"（本闸首版就是这样误报的）。
    p_old, r_old = _run("old", old_tpl)
    print("改造前：macro_ok=%s saved_ok=%s" % (r_old.macro_ok, r_old.saved_ok))
    p_old2, r_old2 = _run("old2", old_tpl)
    det = 0
    for do in (False, True):
        a1, a2 = _snap(p_old, do), _snap(p_old2, do)
        for k in set(a1) | set(a2):
            va, vb = a1.get(k), a2.get(k)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                if abs(float(va) - float(vb)) <= 1e-9:
                    continue
            elif va == vb:
                continue
            det += 1
    if det:
        print("!! 判据失效：同一夹具（改造前）连跑两遍仍有 %d 处差异 ⇒ 仍有未压住的随机源，"
              "本闸无法判断等价性（rc=2，**不是** NOT_EQUIVALENT）" % det)
        return 2
    print("确定性自证通过：同一夹具两遍逐格相同（正例对照有效）")
    p_new, r_new = _run("new", new_tpl)
    print("改造后：macro_ok=%s saved_ok=%s" % (r_new.macro_ok, r_new.saved_ok))
    if not (r_old.macro_ok and r_old.saved_ok and r_new.macro_ok and r_new.saved_ok):
        print("!! 有运行未成功 ⇒ 判据不成立（rc=2）")
        return 2

    diffs = []
    for kind, do in (("公式", False), ("值", True)):
        a, b = _snap(p_old, do), _snap(p_new, do)
        if len(a) < 1000 or len(b) < 1000:
            print("!! 判据失效：%s 读回格数过少（%d/%d）⇒ 非空护栏未过（rc=2）"
                  % (kind, len(a), len(b)))
            return 2
        for k in set(a) | set(b):
            va, vb = a.get(k), b.get(k)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                if abs(float(va) - float(vb)) <= 1e-9:
                    continue
            elif va == vb:
                continue
            diffs.append((kind, k, va, vb))
        print("%s：%d 格 / %d 格" % (kind, len(a), len(b)))

    print("差异 %d 处" % len(diffs))
    for kind, k, va, vb in diffs[:10]:
        print("   [差异] %s %s!%s old=%r new=%r" % (kind, k[0], k[1], va, vb))
    print("===== %s =====" % ("PASS（值级逐格相同）" if not diffs else "NOT_EQUIVALENT"))
    return 0 if not diffs else 1


if __name__ == "__main__":
    raise SystemExit(main())
