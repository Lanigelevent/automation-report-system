# -*- coding: utf-8 -*-
"""生成值复算的真机判据：Python 复算 ⇄ WPS 求值，**逐格比对**。

为什么必须是真机（2026-11-08 §278）
-----------------------------------
`tools/_gen_value_oracle.py` 的复算器只能离线证明"机制对"（自检 4 条）。要证明
"Python 算的值 == 模板算的值"，必须让 WPS **真的求值一次**：

1. 用 `RANDOM_SEED` 把 `RAND()` 换成种子化伪随机（`run_core._apply_random_seed` 干这事），
   否则真随机不可复现、复算无从比对；
2. WPS 求值后把汇总表存盘 ⇒ 生成列是**种子化公式**、缓存值是**本次求值结果**；
3. 读缓存（`data_only`）+ 读公式（`data_only=False`）⇒ 用 `compute()` 独立算一遍 ⇒ 逐格比。

三条判据（缺一即失败）
----------------------
  ① **种子化真的生效**：生成列里找得到种子表达式（否则后面比的是随机 ⇒ 无意义）；
  ② **逐格全等**：每个生成格 Python 复算 == WPS 缓存（15 位有效数字口径，
     理由见 `_verify_derived_delta._same_15`）；
  ③ **非空护栏**：比到的格数必须 ≥ 阈值，否则"都没比"会假绿。

⚠ 本套件**未在真机上跑过**（维护者指令：真机与发版延后，等开发完成一次性跑）。
  首次执行请盯着输出，尤其是 `①` —— 若模板/宏路径变动导致种子化没生效，这里会明确报出来。

跑法：`py -3 tests/verify_gen_value_live.py`（约 1~2 分钟，需真机 WPS，必须串行）
"""
from __future__ import annotations

try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE, os.path.join(_ROOT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402
import openpyxl  # noqa: E402
from _gen_value_oracle import compute, parse_gen_spec  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core import template_patch as _tp  # noqa: E402
from monitor_tool.core.limit_judge import _find_value_columns  # noqa: E402
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

DEFAULT_TPL = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                           "一区二段缓冲区附属三号出入口汇总表.xlsm")
DEFAULT_DAILY = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                             "一区二段缓冲区附属三号出入口监测日报表.xlsm")
FALLBACK_TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
FALLBACK_DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")

#: 非空护栏：至少要核到这么多个生成格，否则判"没比"而不是"比过了"
MIN_CELLS = 50
#: 只核数据区前若干行（模板末尾常有大片空行）
MAX_ROWS = 200


def _same_15(a: float, b: float) -> bool:
    """按 **15 位有效数字**比较（与 `_verify_derived_delta._same_15` 同一口径）。"""
    if a == b:
        return True
    return ("%.15g" % a) == ("%.15g" % b)


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _pick(argv):
    tpl, daily = DEFAULT_TPL, DEFAULT_DAILY
    if "--tpl" in argv:
        tpl = argv[argv.index("--tpl") + 1]
    if "--daily" in argv:
        daily = argv[argv.index("--daily") + 1]
    if not (os.path.exists(tpl) and os.path.exists(daily)):
        tpl, daily = FALLBACK_TPL, FALLBACK_DAILY
    return tpl, daily


def _run_once(tpl_src: str, daily_src: str, seed: int) -> tuple[str, object]:
    """跑一次（带种子）⇒ 汇总表副本路径 + 运行结果。副本唯一命名（真机红线）。"""
    pair = fx.make_pair(tpl_src, daily_src, "genval")
    _tp.repair_macro(pair.tpl)
    res = run_core(RunConfig(template_path=pair.tpl, daily_path=pair.daily,
                             macro="一键添加任务",
                             config_values={"RANDOM_SEED": seed}, sheet_values={},
                             config_label_map={}, export_pdf=False, rounds=1,
                             sleep_scale=1.0))
    return pair.tpl, res


def _audit(path: str) -> tuple[int, int, list[str], int]:
    """逐格比对 ⇒ (核到的格数, 差异数, 差异样例, 种子化生成列数)。"""
    wf = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    wv = openpyxl.load_workbook(path, data_only=True, keep_vba=True)
    checked = 0
    diffs = 0
    samples: list[str] = []
    seeded_cols = 0
    for ws in wf.worksheets:
        if ws.title not in wv.sheetnames:
            continue
        wsv = wv[ws.title]
        try:
            cols = _find_value_columns(ws)
        except Exception:  # noqa: BLE001 - 读不到就当这张表没有生成列
            continue
        for col in cols:
            spec = parse_gen_spec(ws.title, ws.cell(2, col).value, col, 2)
            if spec is None or spec.seed is None:
                continue
            seeded_cols += 1
            lim = spec.limit
            for row in range(2, min(ws.max_row or 0, MAX_ROWS) + 1):
                lz_row = lim.lz_row_fixed or row
                lz = _num(wsv.cell(lz_row, lim.lz_col).value)
                mf = None
                if lim.mf_col:
                    mf_row = lim.mf_row_fixed or row
                    mf = _num(wsv.cell(mf_row, lim.mf_col).value)
                got = compute(spec, row, lz, mf)
                if got is None:
                    continue
                cached = _num(wsv.cell(row, col).value)
                if cached is None:
                    continue
                checked += 1
                if not _same_15(got, cached):
                    diffs += 1
                    if len(samples) < 6:
                        samples.append("%s 行%d 列%d：Python %r / WPS %r"
                                       % (ws.title, row, col, got, cached))
    wf.close()
    wv.close()
    return checked, diffs, samples, seeded_cols


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    _rc.T1_MACRO_MANUAL_ENABLED = False
    tpl_src, daily_src = _pick(argv)
    print("模板对：%s" % os.path.basename(tpl_src))

    seed = 7
    path, res = _run_once(tpl_src, daily_src, seed)
    print("运行：macro_ok=%s saved_ok=%s" % (res.macro_ok, res.saved_ok))
    if not (res.macro_ok and res.saved_ok):
        print("!! 运行未成功 ⇒ 判据不成立（rc=2）")
        return 2

    checked, diffs, samples, seeded_cols = _audit(path)

    ok = True
    # ① 种子化生效
    if seeded_cols == 0:
        print("!! 判据①失败：汇总表里没有种子化生成列 ⇒ 种子没写进公式，后面比的会是随机值")
        ok = False
    else:
        print("① 种子化生成列 %d 个 ✓" % seeded_cols)

    # ③ 非空护栏（先判，避免"都没比"被当成通过）
    if checked < MIN_CELLS:
        print("!! 判据③失败：只核到 %d 个格（阈值 %d）⇒ 非空护栏未过" % (checked, MIN_CELLS))
        ok = False
    else:
        print("③ 核到 %d 个生成格 ✓" % checked)

    # ② 逐格全等
    if diffs:
        print("② 逐格比对：%d / %d 个格不等" % (diffs, checked))
        for s in samples:
            print("   %s" % s)
        ok = False
    elif checked:
        print("② 逐格全等 ✓（15 位有效数字口径）")

    print("===== %s =====" % ("PASS（Python 复算与 WPS 求值一致）" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
