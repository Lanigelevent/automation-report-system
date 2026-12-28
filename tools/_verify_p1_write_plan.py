# -*- coding: utf-8 -*-
"""P1 写入计划判据：**Python 生成的计划 ⇄ 宏已经写进表的公式/值**，逐格比。

判据六条（缺一即失败）
----------------------
  ① **不一致必须为 0**（公式文本逐字、静态值按日期/序列号两种形态兼容）；
  ② **覆盖下限**：核到 ≥ ``MIN_CELLS`` 格，否则"一个都没比"也是绿；
  ③ **表覆盖率下限**：≥ ``MIN_SHEETS`` 张表反解成功（反解不出 ⇒ 不算通过）；
  ④ **反解失败逐表点名**，如实计数；
  ⑤ **零例外**：严格模式下「表内为空」「块级差异」都必须是 0 —— §291 之前
     靠"单列不计红"放行 815 + 8 格，那是把行范围口径错当成了宏的复杂机制；
  ⑥ 🔴 **行范围判别力**（§291）：拿同一份样本再生成一次 ``strict=False`` 的宽口径
     计划，它必须**确实多写**、且撞出 ≥ ``MIN_RESIDUE`` 格历史残留
     （`地墙应力` 的 `=W$2`）。若样本被归一、两口径重合 ⇒ 判据恒真通过 ⇒ **判红**。
     这是"把样本性质绑成断言"，防止日后模板一变就静默失去判别力。

⚠ 只读，不写任何文件。
用法::

    py -3 -X utf8 tools/_verify_p1_write_plan.py                 # 对账
    py -3 -X utf8 tools/_verify_p1_write_plan.py --file <xlsm>
    py -3 -X utf8 tools/_verify_p1_write_plan.py --selftest      # 判别力自检
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）
from _fix_rate_plan import NJ_TITLE, _text  # noqa: E402
from _p1_write_plan import build_book_plan  # noqa: E402

DEFAULT = os.path.join(ROOT, "data", "汇总表_外壳E2E.xlsm")
MIN_CELLS = 1000
MIN_SHEETS = 6

_EPOCH = datetime.datetime(1899, 12, 30)


def _serial(v) -> float | None:
    """datetime/date → Excel 序列号；数字原样返回。"""
    if isinstance(v, datetime.datetime):
        return float((v - _EPOCH).days)
    if isinstance(v, datetime.date):
        return float((datetime.datetime(v.year, v.month, v.day) - _EPOCH).days)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return None


def _same_static(a, b) -> bool:
    """静态值比对：日期与序列号两种存储形态要能互认（WPS 存盘后常见）。

    ⚠ 实测：样本表「上次时间」是 `datetime(2020-08-07)`，真机产物里是数字 `44050`。
      两者是同一天，只是存储形态不同 ⇒ 不转序列号就会假红。
    """
    if a == b:
        return True
    sa, sb = _serial(a), _serial(b)
    if sa is not None and sb is not None and abs(sa - sb) < 1e-9:
        return True
    return False


def _audit(path: str, *, strict: bool = True) -> tuple[int, int, int, list[str], list[str]]:
    """⇒ (核对格数, 差异数, 反解成功表数, 差异样例, 反解失败表名)。"""
    import openpyxl

    wf = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    wv = openpyxl.load_workbook(path, data_only=True, keep_vba=True)
    plans = build_book_plan(path, strict=strict)
    cells = diffs = sheets_ok = 0
    samples: list[str] = []
    for name in wf.sheetnames:
        if name.startswith("_") or name not in wv.sheetnames:
            continue
        wsf, wsv = wf[name], wv[name]
        plan = plans.get(name)
        if plan is None:
            # 只点名"有本次/上次时间列却反解不出"的表（其余是辅助表，不算）
            hdr = [wsv.cell(1, c).value for c in range(1, (wsf.max_column or 0) + 1)]
            if "本次时间" in hdr and "上次时间" in hdr:
                yield_unsolved(name)
                continue
            continue
        sheets_ok += 1
        for cw in plan.cells:
            # ⚠ **表内该格为空 ⇒ 单列计数**（§290 曾靠它放行 815 格假红）。
            #   §291 查明真相：那些行是"宽口径比宏多覆盖"的行，宏根本不写；
            #   严格模式下计划不再生成它们 ⇒ 本计数应为 0。保留计数与护栏，
            #   是为了让"口径回退"立刻变成可见的红，而不是静默回到老样子。
            if cw.is_formula:
                got = _text(wsf.cell(cw.row, cw.col).value).strip()
                if not got:
                    _UNCOVERED.append(1)
                    continue
                want = _text(cw.value).strip()
                same = got == want
            else:
                got = wsv.cell(cw.row, cw.col).value
                if got is None or got == "":
                    _UNCOVERED.append(1)
                    continue
                want = cw.value
                same = _same_static(got, want)
            cells += 1
            if not same:
                # ⚠ **历史残留形态**（§291 纠正 §290 的错误归因）：
                #   `=W$2` 出现在 `地墙应力` 行 28..35，那里 col1（pointIdCol）为空，
                #   宏的 End(xlUp) 只到行 27 ⇒ 宏**根本没写**这 8 行，它们是模板旧内容。
                #   严格模式的计划不含这些行；一旦这里再出现，说明口径回退或样本变了，
                #   ⇒ 如实单列计数，并由 MAX_BLOCK_DIFF=0 判红。
                if (cw.kind == NJ_TITLE and isinstance(got, str)
                        and re.fullmatch(r"=[A-Z]{1,2}\$\d+", got)):
                    _BLOCK_DIFF.append("%s 行%d：%s（计划 %s）" % (name, cw.row, got, want))
                    continue
                diffs += 1
                if len(samples) < 6:
                    samples.append("%s 行%d 列%d（%s）：计划=%r / 表内=%r"
                                   % (name, cw.row, cw.col, cw.kind, want, got))
    return cells, diffs, sheets_ok, samples, list(_UNSOLVED)


_UNSOLVED: list[str] = []
_UNCOVERED: list[int] = []
_BLOCK_DIFF: list[str] = []
#: 严格模式下**不允许任何例外**（§291）：零表内为空、零历史残留
MAX_BLOCK_DIFF = 0
#: 行范围判别力下限：宽口径必须多写、且撞出 ≥ 8 格 `=W$2` 历史残留
MIN_GAP = 8
MIN_RESIDUE = 8


def yield_unsolved(name: str) -> None:
    _UNSOLVED.append(name)


def check_strict_contract() -> None:
    """§291 值级契约（主对账与 --selftest **两条路径都要调**）。

    把默认改回 ``strict=False`` 不会让任何一条「公式文本」断言变红，却会让
    P1 的 COM 执行器静默写宽口径、改写 8 格历史残留 ⇒ 属于 §2e 说的
    「常量翻转 / 只改默认值」类缺陷，必须有一条专门盯住它的断言。

    ⚠ 只放在 `--selftest` 里是不够的：数据自检总入口 / CI 跑的是**主对账**。
    """
    import inspect

    from _p1_write_plan import build_book_plan, build_sheet_plan, macro_rows

    for fn in (build_sheet_plan, build_book_plan):
        if inspect.signature(fn).parameters["strict"].default is not True:
            _lib.bad("%s 默认必须 strict=True（回退宽口径会改写历史残留）" % fn.__name__)
    if not callable(macro_rows):
        _lib.bad("macro_rows（宏同源行范围）不可用")


def _row_range_gap(path: str) -> tuple[int, int]:
    """§291 判别力：宽口径 vs 严格口径。

    ⇒ ``(宽口径多写的格数, 其中会改写历史残留公式的格数)``

    后者只数「宽口径独有的行」里「本次时间」列、且表内公式与计划不同的格。
    实测 ``地墙应力`` 行 28..35 的 `=W$2` 正好 8 格 —— 这是"宏用单一
    pointIdCol.End(xlUp)、我曾用多候选并集"这条归因的**活体证据**。
    样本一旦被归一，两口径重合 ⇒ 本函数返回 (0, 0) ⇒ 主判据判红。
    """
    import openpyxl

    strict = build_book_plan(path, strict=True)
    wide = build_book_plan(path, strict=False)
    gap = sum(len(p.cells) for p in wide.values()) - sum(len(p.cells) for p in strict.values())
    wf = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    residue = 0
    for name, plan in wide.items():
        srows = {c.row for c in strict[name].cells} if name in strict else set()
        ws = wf[name]
        for cw in plan.cells:
            if cw.row in srows or cw.kind != NJ_TITLE or not cw.is_formula:
                continue
            got = _text(ws.cell(cw.row, cw.col).value).strip()
            if got and got != _text(cw.value).strip():
                residue += 1
    wf.close()
    return gap, residue


def _selftest() -> int:
    """判别力：纯函数层的错法必须判出来。"""
    from _fix_rate_plan import Round, expect_cur_offset, expect_nj, expect_rate, infer_round

    check_strict_contract()

    r = Round(last_col=5, prev_col=4)
    if expect_nj(r.last_col) != "=E$1":
        _lib.bad("本次时间期望式错")
    if expect_cur_offset(8, 5, 2) != "=OFFSET(H2,0,-3)":
        _lib.bad("本次X 期望式错")
    if expect_rate(10, 22, 21, 2) != "=J2/(V2-U2)":
        _lib.bad("速率期望式错")
    if infer_round([3, 4, 5], "=F$1") is not None:
        _lib.bad("引用列不在日期列里必须返回 None")
    # 静态值的日期/序列号互认
    if not _same_static(datetime.datetime(2020, 8, 7), 44050):
        _lib.bad("datetime 与 Excel 序列号应判为同一天：%r" % (_serial(datetime.datetime(2020, 8, 7)),))
    if _same_static(datetime.datetime(2020, 8, 7), 44051):
        _lib.bad("差一天必须判不同 ⇒ 静态值比较失去判别力")

    if _lib.rc() == 0:
        _lib.ok("判别力自检：五类期望式 / 反解边界 / 日期互认且差一天必红 / strict 默认值契约 ✓")
    return _lib.rc()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P1 写入计划 ⇄ 表内公式逐格对账")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--file", default=DEFAULT)
    ap.add_argument("--min-cells", type=int, default=MIN_CELLS,
                    help="覆盖下限（默认 %d；小模板夹具可显式下调）" % MIN_CELLS)
    ap.add_argument("--min-sheets", type=int, default=MIN_SHEETS,
                    help="表覆盖下限（默认 %d）" % MIN_SHEETS)
    ap.add_argument("--min-gap", type=int, default=MIN_GAP,
                    help="宽/严格口径差异下限（默认 %d；无历史残留样本可设 0）" % MIN_GAP)
    ap.add_argument("--min-residue", type=int, default=MIN_RESIDUE,
                    help="历史残留下限（默认 %d）" % MIN_RESIDUE)
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()
    if not os.path.isfile(args.file):
        _lib.skip("读不到样本表（%s）—— data/ 不入仓" % args.file)
        return 2

    check_strict_contract()
    if _lib.rc() != 0:
        return _lib.rc()          # 契约不成立 ⇒ 不必再跑对账

    _UNSOLVED.clear()
    _UNCOVERED.clear()
    _BLOCK_DIFF.clear()
    cells, diffs, sheets_ok, samples, unsolved = _audit(args.file)
    gap, residue = _row_range_gap(args.file)
    print("  样本：%s" % os.path.basename(args.file))
    print("  核对 %d 格 / %d 张表；差异 %d；表内为空 %d；历史残留 %d；反解失败 %d 张"
          % (cells, sheets_ok, diffs, len(_UNCOVERED), len(_BLOCK_DIFF), len(unsolved)))
    print("  行范围判别力：宽口径多写 %d 格，其中会改写历史残留 %d 格（下限 %d）"
          % (gap, residue, args.min_residue))
    for d in _BLOCK_DIFF[:2]:
        print("     历史残留形态（如实列出）：%s" % d)
    for s in samples:
        _lib.bad(s)
    if diffs:
        _lib.bad("共 %d 格计划与表内公式不一致" % diffs)
    elif cells < args.min_cells:
        _lib.bad("只核到 %d 格（下限 %d）⇒ 判据形同虚设" % (cells, args.min_cells))
    elif sheets_ok < args.min_sheets:
        _lib.bad("只有 %d 张表反解成功（下限 %d）" % (sheets_ok, args.min_sheets))
    elif _UNCOVERED:
        _lib.bad("严格模式下仍有 %d 格表内为空 ⇒ 行范围口径回退到 §290 宽口径"
                 % len(_UNCOVERED))
    elif len(_BLOCK_DIFF) > MAX_BLOCK_DIFF:
        _lib.bad("历史残留 %d 格 > 上限 %d ⇒ 严格模式不该碰宏不写的行，请重新归因"
                 % (len(_BLOCK_DIFF), MAX_BLOCK_DIFF))
    elif gap < args.min_gap or residue < args.min_residue:
        _lib.bad("样本已归一（宽/严格口径差 %d 格、历史残留 %d 格）⇒ "
                 "行范围判别力失效，§291 的归因证据不再成立" % (gap, residue))
    else:
        note = ("；反解失败（如实列出，不算通过）：%s" % "、".join(unsolved[:4])) if unsolved else ""
        _lib.ok("%d 张表 %d 格写入计划与宏产物逐格一致；零例外；宽口径对照 %d 格 / 历史残留 %d 格%s"
                % (sheets_ok, cells, gap, residue, note))
    return _lib.rc()


if __name__ == "__main__":
    raise SystemExit(main())
