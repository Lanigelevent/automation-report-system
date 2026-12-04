# -*- coding: utf-8 -*-
"""确定性随机（RANDOM_SEED）双向判据：同种子逐格相同 / 不同种子必须不同。

为什么必须双向
--------------
只验"同种子两次相同"是不够的：如果种子根本没生效、或 RAND 被替成了常量，
两次也会相同 —— 那是**假绿**。所以必须再加一条：
**换一个种子，结果必须发生变化**，否则说明种子没有真正参与计算。

三条判据
--------
  ① 同种子跑两次 ⇒ 全部单元格**逐格相同**（这是"可复现"的定义）；
  ② 换种子 ⇒ 与 ① 的结果**必须有差异**（这是"种子真的起作用"的定义）；
  ③ 两次读回格数都要足够多（非空护栏），否则"都空"会假绿。

跑法：`py -3 tests/verify_seed_determinism.py`（约 1~2 分钟，需真机 WPS，必须串行）
可加 `--tpl <路径> --daily <路径>` 指定其他模板对；默认用用户项目的那一套。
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
from monitor_tool.core import template_patch as _tp  # noqa: E402
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

DEFAULT_TPL = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                           "一区二段缓冲区附属三号出入口汇总表.xlsm")
DEFAULT_DAILY = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                             "一区二段缓冲区附属三号出入口监测日报表.xlsm")
FALLBACK_TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
FALLBACK_DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")


def _pick(argv):
    tpl, daily = DEFAULT_TPL, DEFAULT_DAILY
    if "--tpl" in argv:
        tpl = argv[argv.index("--tpl") + 1]
    if "--daily" in argv:
        daily = argv[argv.index("--daily") + 1]
    if not (os.path.exists(tpl) and os.path.exists(daily)):
        tpl, daily = FALLBACK_TPL, FALLBACK_DAILY
    return tpl, daily


def _run_once(tpl_src, daily_src, seed, tag):
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**：本套件会**连跑两次**
    # （同种子 a / 换种子 b）⇒ 同名副本会撞名（真机红线：同名文件不能同时打开）。
    pair = fx.make_pair(tpl_src, daily_src, "seed_%s" % tag)
    tpl, daily = pair.tpl, pair.daily
    _tp.repair_macro(tpl)          # 旧世代会自动升级（幂等）
    res = run_core(RunConfig(template_path=tpl, daily_path=daily, macro="一键添加任务",
                             config_values={"RANDOM_SEED": seed}, sheet_values={},
                             config_label_map={}, export_pdf=False, rounds=1,
                             sleep_scale=1.0))
    return tpl, res


def _snap(path):
    wb = openpyxl.load_workbook(path, data_only=True)
    out = {}
    for sn in wb.sheetnames:
        # `_RunLog` 是宏的运行日志（记录本次执行的墙钟时间），**必然每次不同**，
        # 属"应当不同"的观测项，不是数据。把它算进等价判据会永久假红。
        if sn == "_RunLog":
            continue
        for row in wb[sn].iter_rows():
            for c in row:
                if c.value is not None:
                    out[(sn, c.coordinate)] = c.value
    wb.close()
    return out


def _diff(a, b):
    n = 0
    for k in set(a) | set(b):
        va, vb = a.get(k), b.get(k)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            if abs(float(va) - float(vb)) <= 1e-9:
                continue
        elif va == vb:
            continue
        n += 1
    return n


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    _rc.T1_MACRO_MANUAL_ENABLED = False
    tpl_src, daily_src = _pick(argv)
    print("模板对：%s" % os.path.basename(tpl_src))

    p1, r1 = _run_once(tpl_src, daily_src, 12345, "a")
    p2, r2 = _run_once(tpl_src, daily_src, 12345, "b")
    p3, r3 = _run_once(tpl_src, daily_src, 999, "c")
    for tag, r in (("A", r1), ("B", r2), ("C", r3)):
        print("  组%s: macro_ok=%s saved_ok=%s" % (tag, r.macro_ok, r.saved_ok))
    if not all(r.macro_ok and r.saved_ok for r in (r1, r2, r3)):
        print("!! 有运行未成功 ⇒ 判据不成立（rc=2）")
        return 2

    s1, s2, s3 = _snap(p1), _snap(p2), _snap(p3)
    if min(len(s1), len(s2), len(s3)) < 1000:
        print("!! 判据失效：读回格数过少（%d/%d/%d）⇒ 非空护栏未过（rc=2）"
              % (len(s1), len(s2), len(s3)))
        return 2

    # 先列出同种子的差异明细：用于区分「随机源没压住」与「时间函数/外部数据」。
    _d = []
    for k in set(s1) | set(s2):
        va, vb = s1.get(k), s2.get(k)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            if abs(float(va) - float(vb)) <= 1e-9:
                continue
        elif va == vb:
            continue
        _d.append((k, va, vb))
    if _d:
        print("同种子差异明细（前 6 条）：")
        for k, va, vb in _d[:6]:
            print("   %s!%s  A=%r  B=%r" % (k[0], k[1], va, vb))
    same = _diff(s1, s2)
    diff_seed = _diff(s1, s3)
    print("同种子(12345 vs 12345) 差异 = %d" % same)
    print("换种子(12345 vs 999)   差异 = %d" % diff_seed)

    ok = True
    if same != 0:
        print("!! 判据①失败：同种子两次仍不同 ⇒ 存在未被种子覆盖的随机源")
        ok = False
    else:
        print("① 同种子逐格相同 ✓")
    if diff_seed == 0:
        print("!! 判据②失败：换种子结果不变 ⇒ 种子没有真正参与计算（假绿）")
        ok = False
    else:
        print("② 换种子结果改变 ✓（种子确实生效）")
    print("===== %s =====" % ("PASS（确定性随机可用）" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
