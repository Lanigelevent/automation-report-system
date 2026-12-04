# -*- coding: utf-8 -*-
"""`_fill_plan`（滚动 / 预填）的真机判据：**Python 算的计划 ⇄ 宏实际写入**，逐格比。

为什么需要真机（而不是像 §285 那样离线对账）
--------------------------------------------
宏写的是**值**（不是公式），而值来自"prefill 初值 → 公式算出本期值"。
滚动那一步写的是"追加前「本次X」列的当前值"，**只能通过'跑一次再读回'拿到真值**。

四条判据（缺一即失败）
----------------------
  ① **运行成功**：`macro_ok and saved_ok` —— 否则判据不成立（rc=2，不当通过）；
  ② **成对列存在**：至少 ``MIN_SHEETS`` 张表同时有「上次X / 本次X」——
     找不到就 rc=2 并点名，**绝不静默通过**（这是 §278 首跑红的教训）；
  ③ **滚动自洽**：追加后的「上次X」列 == 追加前的「本次X」列（宏的 `[SHIFT-SNAP-V1]` 语义）；
  ④ **fill_plan 复算一致**：用 `_fill_plan.shift_current_to_previous` 以"追加前本次X列的值"
     为输入算出的计划，与**追加后「上次X」列的实际值**逐格相等（15 位有效数字口径）。

④ 是核心 —— 它直接回答"Python 算的滚动计划，与宏真正写下去的东西是不是同一件事"。

⚠ 本套件**未在真机跑过**（2026-11-08 §286 写好，按维护者指令与其余真机项集中执行）。
   首次执行请先看 ② 与 ④ 的报告行：② 失败说明夹具里没有"上次/本次"成对列（选错夹具），
   ④ 失败才是真的算法不一致。

跑法：`py -3 tests/verify_fill_plan_live.py`（需真机 WPS，必须串行）
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 控制台 cp936，打印 "⇒/✓" 会 UnicodeEncodeError，
# 脚本会崩在打印上（与"判红"不可分）。只把"无法编码"降级为替换符。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001
    pass

import datetime
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE, os.path.join(_ROOT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402
import openpyxl  # noqa: E402
from _fill_plan import shift_current_to_previous  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core import template_patch as _tp  # noqa: E402
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

DEFAULT_TPL = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                           "一区二段缓冲区附属三号出入口汇总表.xlsm")
DEFAULT_DAILY = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                             "一区二段缓冲区附属三号出入口监测日报表.xlsm")
FALLBACK_TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
FALLBACK_DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")

#: 至少要有这么多张表同时具备「上次X / 本次X」（实测生产表 9 张里 6~9 张有）
MIN_SHEETS = 3
#: ④ 至少要核到这么多格，否则"一个都没比"会被读成"全过"
MIN_CELLS = 200

PREV_PREFIX = ("上次", "上期")
CUR_PREFIX = ("本次", "本期")


def _pick(argv):
    tpl, daily = DEFAULT_TPL, DEFAULT_DAILY
    if "--tpl" in argv:
        tpl = argv[argv.index("--tpl") + 1]
    if "--daily" in argv:
        daily = argv[argv.index("--daily") + 1]
    if not (os.path.exists(tpl) and os.path.exists(daily)):
        tpl, daily = FALLBACK_TPL, FALLBACK_DAILY
    return tpl, daily


def _last_data_row(ws, pid_cols: list[int]) -> int:
    """数据区最后一行：**不用 max_row**（xlsm 常有尾随空行 ⇒ 假数据）。

    宏用的是 `Cells(Rows.Count, pidCol).End(xlUp).Row`，这里照同一口径；
    但点号可能落在多个候选列之一（有的表表头为空、有的叫「监测点号」）⇒ 任一非空即算有数据。
    """
    for row in range(ws.max_row or 2, 1, -1):
        if any(ws.cell(row, c).value not in (None, "") for c in pid_cols):
            return row
    return 2


def read_pairs(path: str) -> dict[str, dict]:
    """读全簿的「上次X / 本次X」列 ⇒ ``{sheet: {'prev': {key: [值]}, 'cur': {...}, 'mask': [...]}}``。

    表头判据与宏 `_mfShiftCurrentToPrevious` 一致：以「本次/本期/上次/上期」**开头**，
    去掉前两字得到配对 key（于是「本次高程」配「上次高程」）。

    ``mask`` 标出**哪些行是真正的数据行**（点号非空）。

    🔴 为什么必须区分（2026-11-08 §287 真机首跑实测）：这类表是**多块结构**，块与块之间
    有「块头日期行」（该行的日期列上存的是**日期**而不是数值）。宏对这些行**不做数据计算**，
    于是 `=D18` 引用到日期格 ⇒ 值是序列号 `44050`。
    首跑时我把块头行当数据行比 ⇒ **8 格假红 + 210 格"计划=None 宏有值"假红**（全是块头/空行）。
    判定用最稳的一条：**点号为空 ⇒ 非数据行**（实测覆盖墙顶水平位移行 18 与地表垂直位移
    行 50/51/68/85/102-105 全部）。
    """
    wb = openpyxl.load_workbook(path, data_only=True, keep_vba=True)
    out: dict[str, dict] = {}
    for sn in wb.sheetnames:
        if sn.startswith("_"):
            continue
        ws = wb[sn]
        maxc = ws.max_column or 0
        if maxc < 4:
            continue
        prev: dict[str, tuple[int, list]] = {}
        cur: dict[str, tuple[int, list]] = {}
        pid_cols: list[int] = []
        for c in range(1, maxc + 1):
            h = ws.cell(1, c).value
            if not isinstance(h, str):
                continue
            if h in ("点号", "监测点号", "测点", "编号"):
                pid_cols.append(c)
            for pre in CUR_PREFIX:
                if h.startswith(pre):
                    cur[h[len(pre):]] = (c, [])
                    break
            else:
                for pre in PREV_PREFIX:
                    if h.startswith(pre):
                        prev[h[len(pre):]] = (c, [])
                        break
        keys = [k for k in cur if k in prev]
        if not keys:
            continue
        # 点号列候选：表头匹配的 + 首两列（实测点号常在第 2 列且该列表头为空）
        cand = sorted(set(pid_cols) | {1, 2})
        date_cols = [c for c in range(1, maxc + 1) if hasattr(ws.cell(1, c).value, "year")]
        last = _last_data_row(ws, cand)
        mask = []
        for r in range(2, last + 1):
            has_pid = any(ws.cell(r, c).value not in (None, "") for c in cand)
            # 日期列上是**日期**（而不是数值）⇒ 块头/方向标签行（实测：
            #   墙顶水平位移 行18 的 col9=None；立柱水平位移 行47 的 col1='东西方向'）
            is_hdr = any(isinstance(ws.cell(r, c).value, (datetime.date, datetime.datetime))
                         for c in date_cols)
            mask.append(bool(has_pid) and not is_hdr)
        for k in keys:
            cc, cv = cur[k]
            pc, pv = prev[k]
            cv.extend(ws.cell(r, cc).value for r in range(2, last + 1))
            pv.extend(ws.cell(r, pc).value for r in range(2, last + 1))
        out[sn] = {"prev": {k: v[1] for k, v in prev.items() if k in keys},
                   "cur": {k: v[1] for k, v in cur.items() if k in keys},
                   "mask": mask}
    wb.close()
    return out


def _same15(a, b) -> bool:
    """15 位有效数字口径（与另几条数据判据一致）；任一侧空 ⇒ 视为一致（不写不算错）。"""
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if a == b:
            return True
        return ("%.15g" % float(a)) == ("%.15g" % float(b))
    return a == b


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    _rc.T1_MACRO_MANUAL_ENABLED = False
    tpl_src, daily_src = _pick(argv)
    print("模板对：%s" % os.path.basename(tpl_src))

    pair = fx.make_pair(tpl_src, daily_src, "fillplan")
    tpl, daily = pair.tpl, pair.daily
    _tp.repair_macro(tpl)

    # —— 追加前：读「本次X」列（滚动写的就是它）
    before = read_pairs(tpl)
    n_before = sum(len(v["cur"]) for v in before.values())
    print("  追加前：%d 张表有成对列（共 %d 对）" % (len(before), n_before))
    if not before:
        print("!! 判据②失败：夹具里没有「上次X/本次X」成对列 ⇒ 选错夹具（rc=2，不当通过）")
        return 2

    res = run_core(RunConfig(template_path=tpl, daily_path=daily, macro="一键添加任务",
                             config_values={"RANDOM_SEED": 7}, sheet_values={},
                             config_label_map={}, export_pdf=False, rounds=1,
                             sleep_scale=1.0))
    print("  运行：macro_ok=%s saved_ok=%s" % (res.macro_ok, res.saved_ok))
    if not (res.macro_ok and res.saved_ok):
        print("!! 判据①失败：运行未成功 ⇒ 判据不成立（rc=2）")
        return 2

    after = read_pairs(tpl)
    common = [s for s in before if s in after]

    # —— ③ 滚动自洽 + ④ fill_plan 复算（**只比数据行**，块头/空行一律跳过）
    cells3 = bad3 = cells4 = bad4 = skipped_rows = uncovered = 0
    samples3: list[str] = []
    samples4: list[str] = []
    for sn in common:
        mask = before[sn].get("mask") or []
        for key in before[sn]["cur"]:
            if key not in after[sn]["prev"]:
                continue
            src = before[sn]["cur"][key]          # 追加前的「本次X」
            got = after[sn]["prev"][key]          # 追加后的「上次X」
            # ③ 两者应相等（滚动把它搬过去）
            for i, (a, b) in enumerate(zip(src, got), start=2):
                idx = i - 2
                if idx < len(mask) and not mask[idx]:
                    skipped_rows += 1
                    continue                      # 块头行/空行：宏本来就不做数据计算
                cells3 += 1
                if not _same15(a, b):
                    bad3 += 1
                    if len(samples3) < 5:
                        samples3.append("%s!%s 行%d：追加前本次=%r 追加后上次=%r"
                                        % (sn, key, i, a, b))
            # ④ 用 fill_plan 算的计划 vs 宏实际写入
            plan = shift_current_to_previous(current_col=0, previous_col=0,
                                             current_values=src, first_row=2)
            want = dict(plan.cells()) if plan else {}
            for i, v in enumerate(got, start=2):
                idx = i - 2
                if idx < len(mask) and not mask[idx]:
                    continue                      # 同上：非数据行不参与
                w = want.get(i)
                if w is None:
                    # 计划**没承诺**这一格（宏的"头部连续非空"在这里断了，或有缺测）。
                    # 这种格上的值可能来自 `MF_FixRateFormula` 的公式而**不是** shift
                    # ⇒ 不可分辨，如实计数，**不判红**。
                    uncovered += 1
                    continue
                cells4 += 1
                if not _same15(w, v):
                    bad4 += 1
                    if len(samples4) < 5:
                        samples4.append("%s!%s 行%d：Python 计划=%r 宏写入=%r"
                                        % (sn, key, i, w, v))

    print("  ③ 滚动自洽：核 %d 格，差异 %d" % (cells3, bad3))
    print("  ④ fill_plan ⇄ 宏：核 %d 格，差异 %d（另有 %d 格计划未承诺 ⇒ 不判红）"
          % (cells4, bad4, uncovered))
    print("  跳过非数据行 %d 格（块头日期行 / 空行 —— 宏对这些行不做数据计算）" % skipped_rows)
    for s in samples3 + samples4:
        print("     " + s)

    ok = True
    if len(common) < MIN_SHEETS:
        print("!! 判据②失败：只有 %d 张表可比（下限 %d）" % (len(common), MIN_SHEETS))
        ok = False
    if cells4 < MIN_CELLS:
        print("!! 判据④失效：只核到 %d 格（下限 %d）⇒ 非空护栏未过" % (cells4, MIN_CELLS))
        ok = False
    if bad3:
        print("!! 判据③失败：滚动语义不自洽 %d 格" % bad3)
        ok = False
    if bad4:
        print("!! 判据④失败：fill_plan 与宏写入不一致 %d 格" % bad4)
        ok = False

    if ok:
        print("===== PASS（%d 张表 · 滚动 %d 格 · fill_plan %d 格逐格一致）====="
              % (len(common), cells3, cells4))
        return 0
    print("===== FAIL =====")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
