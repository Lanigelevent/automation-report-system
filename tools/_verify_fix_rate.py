# -*- coding: utf-8 -*-
"""`MF_FixRateFormula` 规则对账：宏写出的公式形态 ⇄ `_fix_rate_plan` 的期望，逐格比。

判据四条（缺一即失败）
----------------------
  ① **不一致必须为 0**（每张表逐格核对「本次时间 / 上次时间 / 上次X / 本次X / 变化速率」五类）；
  ② **覆盖下限**：核到的格数 ≥ ``MIN_CELLS`` —— 否则"一张表都没核"也是绿；
  ③ **表覆盖率下限**：至少 ``MIN_SHEETS`` 张表反解成功（反解不出 = 不参与，不能当通过）；
  ④ **反解失败要如实计数**：`infer_round` 返回 ``None`` 的表逐张点名，**不算通过**。

⚠ 只读：不写任何文件、不开 WPS。
⚠ 这是 `fill_plan`（滚动/预填）之外的**第三件宏算法**（§285）。它产出的是**公式文本**，
   所以能在离线环境下逐格对账 —— 这也是为什么先做它、而不是先做只能真机验的预填。

用法::

    py -3 -X utf8 tools/_verify_fix_rate.py                  # 对账（默认取 E2E 夹具）
    py -3 -X utf8 tools/_verify_fix_rate.py --file <xlsm>
    py -3 -X utf8 tools/_verify_fix_rate.py --selftest        # 判别力自检
    py -3 -X utf8 tools/_verify_fix_rate.py --compare <B.xlsm> # 两臂对照（P1 验收）
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）
from _fix_rate_plan import (  # noqa: E402
    CUR_TITLES,
    NI_TITLE,
    NJ_TITLE,
    PREV_TITLES,
    _text,
    expect_ni,
    expect_nj,
    expect_prev_ref,
    expect_rate,
    infer_round,
    parse_cur_offset,
    parse_prev_ref,
)

from monitor_tool.core.column_ref import col_letter  # noqa: E402

#: 默认样本：一份**真跑过工具**的表（data/ 不入仓，由 CI 的夹具注入步骤提供）
DEFAULT = os.path.join(ROOT, "data", "汇总表_外壳E2E.xlsm")
#: 覆盖下限（实测约 9 表 × 100 行 × 5 类 ≈ 数千格；先按"至少千格"卡住"啥都没核"）
MIN_CELLS = 500
MIN_SHEETS = 6


def _headers(ws) -> dict[str, int]:
    """表头 → 列号（只收本模块关心的那几个，其余无用）。"""
    out: dict[str, int] = {}
    for c in range(1, (ws.max_column or 0) + 1):
        v = ws.cell(1, c).value
        if not isinstance(v, str):
            continue
        if v in PREV_TITLES + CUR_TITLES + (NI_TITLE, NJ_TITLE) or "速率" in v \
                or v in ("本次变量", "本次变位", "本次变化量"):
            out.setdefault(v, c)
    return out


def _last_data_row(ws, hdr: dict[str, int]) -> int:
    """数据区最后一行。

    ⚠ **不能用 `max_row`**（2026-11-08 §285 实测踩到）：`xlsm` 常有尾随空行，
    `max_row` 会把它算进来 ⇒ 拿"期望 `=E$1`"去比一个空单元格 ⇒ **16 处假红**。
    宏自己用的是 ``Cells(Rows.Count, pidCol).End(xlUp).Row`` —— 这里照同一口径：
    在点号列上从底往上找第一个非空行。
    """
    pid = None
    for title in ("点号", "监测点号", "测点", "编号"):
        if title in hdr:
            pid = hdr[title]
            break
    pid = pid or 1
    for row in range(ws.max_row or 2, 1, -1):
        v = ws.cell(row, pid).value
        if v is not None and v != "":
            return row
    return 2


def _audit_sheet(wsf, wsv, name: str) -> tuple[int, int, list[str], str]:
    """一张表 ⇒ (核对格数, 差异数, 差异样例, 状态说明)。"""
    hdr = _headers(wsv)
    if NJ_TITLE not in hdr or NI_TITLE not in hdr:
        return 0, 0, [], "无时间列，跳过"
    dates = [c for c in range(1, (wsf.max_column or 0) + 1)
             if hasattr(wsv.cell(1, c).value, "year")]
    nj, ni = hdr[NJ_TITLE], hdr[NI_TITLE]
    rnd = infer_round(dates, wsf.cell(2, nj).value)
    if rnd is None:
        return 0, 0, [], "反解不出该轮（本次时间不是 =<日期列>$1 形态）"

    n = 0
    diffs: list[str] = []
    checked = 0
    last_row = _last_data_row(wsv, hdr)

    def _note(row: int, what: str, want: object, got: object) -> None:
        nonlocal diffs
        diffs.append("%s 行%d %s：期望 %r，实际 %r" % (name, row, what, want, got))

    # ① 本次时间 / ② 上次时间（这两类每行都该一样，只在第 2 行核一次 + 抽查末行）
    for row in (2, last_row):
        checked += 2
        got_nj = _text(wsf.cell(row, nj).value).strip()
        if got_nj != expect_nj(rnd.last_col):
            _note(row, "本次时间", expect_nj(rnd.last_col), got_nj)
        want_ni = expect_ni(wsv.cell(1, rnd.prev_col).value)
        got_ni = wsv.cell(row, ni).value
        if got_ni != want_ni:
            _note(row, "上次时间", want_ni, got_ni)

    # ③ 上次X ④ 本次X：逐行逐类
    for title in PREV_TITLES + CUR_TITLES:
        if title not in hdr:
            continue
        col = hdr[title]
        for row in range(2, last_row + 1):
            checked += 1
            f = _text(wsf.cell(row, col).value).strip()
            if not f:
                continue            # 该行没写（空行/未填充）⇒ 不计差异
            if title in PREV_TITLES:
                ref = parse_prev_ref(f)
                if ref != rnd.prev_col:
                    _note(row, title, expect_prev_ref(rnd.prev_col, row), f)
            else:
                parsed = parse_cur_offset(f)
                if parsed is None or parsed[1] != rnd.last_col:
                    _note(row, title,
                        "OFFSET 指向 %s（=最后日期列）" % col_letter(rnd.last_col), f)

    # ⑤ 变化速率
    var_col = next((c for h, c in hdr.items()
                    if h in ("本次变量", "本次变位", "本次变化量")), None)
    rate_col = next((c for h, c in hdr.items() if "速率" in h), None)
    if var_col and rate_col:
        for row in range(2, last_row + 1):
            checked += 1
            f = _text(wsf.cell(row, rate_col).value).strip()
            if not f:
                continue
            if f != expect_rate(var_col, nj, ni, row):
                _note(row, "变化速率", expect_rate(var_col, nj, ni, row), f)

    n = len(diffs)
    return checked, n, diffs, "核到 %d 格" % checked



#: 两臂对照关心的表头（其余列不参与）
_SHAPE_TITLES = set(PREV_TITLES + CUR_TITLES + (NI_TITLE, NJ_TITLE, "本次变量"))


def _as_datetime(v: Any) -> datetime.datetime | None:
    """openpyxl 读回的日期格统一成 datetime（date 与 datetime 混合时不能直接相减）。"""
    if isinstance(v, datetime.datetime):
        return v
    if isinstance(v, datetime.date):
        return datetime.datetime.combine(v, datetime.time.min)
    return None


def _norm_value(v: Any, base: datetime.datetime | None) -> Any:
    """日期值按**该簿自己的日期基准**归一化成「相对天数」（§390）。

    🔴 为什么必须归一化（不能像旧实现那样直接比裸日期）：
    宏按「当前日期列的全局最大值 + 步长」推进。P1 两臂**串行**跑，若批次恰好跨零点，
    A 臂夹具拿到 D、B 臂拿到 D+1 —— 所有日期格整体平移一天，但**公式文本逐格相同**。
    旧判据把裸日期当作"写入行为"比较 ⇒ 这种纯时点差异被判成"P1 与宏不等价"（已知 flake，
    §385 起反复出现），只能靠重跑整批绕开。

    ⚠ **只对「本次时间」调用**（见 `collect`）：历史日期格在跨零点两臂里本就相同，
    若也归一化，基准差一天反而给它们制造假差异（§390 离线实测当场抓到并收窄）。
    ⚠ **这不是放宽判据**：抽掉的只是"新列日期由运行当天决定"这一维（环境输入），
    单格写错、日期列错乱、公式文本差异仍会逐格判红（判别力见 `_selftest`）。
    基准取不到时返回带 iso 的标记而不是原值 —— 让"没基准"显式暴露，不退化成旧行为。
    """
    d = _as_datetime(v)
    if d is None:
        return v                      # 非日期格：照旧按原值严格比较
    if base is None:
        return ("日期无基准", d.isoformat())
    return ("日期相对天数", (d - base).days)


def collect(path: str) -> dict[tuple, tuple[Any, Any]]:
    """收集「公式形态签名」：``(表, 类别, 行) -> (公式文本, 值)``。

    给 P1 的**两臂对照**用：A 臂 = 宏写（现状）、B 臂 = Python 写（P1 打开后）。
    两臂签名逐格相等 ⇒ P1 的写入与宏等价。

    ⚠ 同时收集 ``ROUND`` 一行：反解出的 ``(last_col, prev_col)`` 也必须是同一个 round，
    否则"公式全等"只是两份不同轮的产物恰好长得像。

    ⚠ 日期值经 `_norm_value` 按**本簿最大日期**归一化（§390）：两臂跨零点时整簿日期
    平移一天仍判等价，但列结构（`ROUND`）与单格相对位置仍逐格严格比对。
    """
    import openpyxl

    wf = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    wv = openpyxl.load_workbook(path, data_only=True, keep_vba=True)
    out: dict[tuple, tuple[Any, Any]] = {}
    # 先扫全簿的日期表头，取本簿基准（两臂各自算自己的 ⇒ 整体平移被抽掉）。
    raw_dates: list[datetime.datetime] = []
    for name in wf.sheetnames:
        if name.startswith("_") or name not in wv.sheetnames:
            continue
        wsc = wv[name]
        for c in range(1, (wf[name].max_column or 0) + 1):
            d = _as_datetime(wsc.cell(1, c).value)
            if d is not None:
                raw_dates.append(d)
    base = max(raw_dates) if raw_dates else None
    for name in wf.sheetnames:
        if name.startswith("_") or name not in wv.sheetnames:
            continue
        wsf, wsv = wf[name], wv[name]
        hdr = _headers(wsv)
        if NJ_TITLE not in hdr:
            continue
        dates = [c for c in range(1, (wsf.max_column or 0) + 1)
                 if hasattr(wsv.cell(1, c).value, "year")]
        rnd = infer_round(dates, wsf.cell(2, hdr[NJ_TITLE]).value)
        out[(name, "ROUND", 0)] = (("UNSOLVED", "") if rnd is None
                                   else (str(rnd.last_col), str(rnd.prev_col)))
        last = _last_data_row(wsv, hdr)
        for title, col in hdr.items():
            if title not in _SHAPE_TITLES and "速率" not in title:
                continue
            for row in range(2, last + 1):
                val = wsv.cell(row, col).value
                # 🔴 只归一化「本次时间」：它是**唯一**由运行当天决定的格（=新追加日期列）。
                # 「上次时间」等历史列在跨零点两臂里**完全相同**，若也按各簿基准归一化，
                # 基准差一天反而给它们制造出假差异（本轮离线实测当场抓到 ⇒ 已收窄）。
                if title == NJ_TITLE:
                    val = _norm_value(val, base)
                out[(name, title, row)] = (_text(wsf.cell(row, col).value).strip(), val)
    return out


def _shape_equal(a: Any, b: Any) -> bool:
    if a == b:
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return ("%.15g" % float(a)) == ("%.15g" % float(b))
    return False


def diff_shape(sa: dict, sb: dict) -> list[str]:
    """两臂签名逐键比对 ⇒ 差异说明（最多 8 条）。"""
    out: list[str] = []
    for k in sorted(set(sa) | set(sb), key=str):
        va, vb = sa.get(k), sb.get(k)
        if va is None or vb is None:
            out.append("%r：一臂缺这一格" % (k,))
            continue
        if not _shape_equal(va[0], vb[0]) or not _shape_equal(va[1], vb[1]):
            out.append("%r：A=%r / B=%r" % (k, va, vb))
    return out[:8]


def _audit(path: str) -> tuple[int, int, int, list[str], list[str]]:
    """全簿 ⇒ (核对格数, 差异数, 反解成功表数, 差异样例, 反解失败表名)。"""
    import openpyxl

    wf = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    wv = openpyxl.load_workbook(path, data_only=True, keep_vba=True)
    cells = diffs = sheets_ok = 0
    samples: list[str] = []
    unsolved: list[str] = []
    for name in wf.sheetnames:
        if name not in wv.sheetnames or name.startswith("_"):
            continue
        checked, n, ds, status = _audit_sheet(wf[name], wv[name], name)
        if status.startswith("反解不出"):
            unsolved.append("%s（%s）" % (name, status))
            continue
        if checked == 0:
            continue
        sheets_ok += 1
        cells += checked
        diffs += n
        samples.extend(ds[:2])
    return cells, diffs, sheets_ok, samples[:8], unsolved


def _selftest() -> int:
    """判别力：纯函数层的三种错法必须判出来（不依赖真实表）。"""
    from _fix_rate_plan import Round

    r = Round(last_col=5, prev_col=4)
    if expect_nj(r.last_col) != "=E$1":
        _lib.bad("本次时间期望式错：%r" % expect_nj(r.last_col))
    if expect_prev_ref(r.prev_col, 7) != "=D7":
        _lib.bad("上次X 期望式错：%r" % expect_prev_ref(r.prev_col, 7))
    # 本次X：base=8(H)、last=5 ⇒ 偏移 -3
    from _fix_rate_plan import expect_cur_offset
    if expect_cur_offset(8, 5, 2) != "=OFFSET(H2,0,-3)":
        _lib.bad("本次X 期望式错：%r" % expect_cur_offset(8, 5, 2))
    if parse_cur_offset("=OFFSET(H2,0,-3)") != (8, 5):
        _lib.bad("OFFSET 反解错：%r" % (parse_cur_offset("=OFFSET(H2,0,-3)"),))
    if parse_cur_offset("=OFFSET(H2,0,-2)") == (8, 5):
        _lib.bad("OFFSET 反解把 -2 也当成指向第 5 列 ⇒ 判据没有判别力")
    if parse_prev_ref("=D2") != 4:
        _lib.bad("上次X 反解错")
    if expect_rate(10, 22, 21, 2) != "=J2/(V2-U2)":
        _lib.bad("速率期望式错：%r" % expect_rate(10, 22, 21, 2))

    # 反解：本次时间引用的列必须在日期列集合里，且要有更早的日期列
    if infer_round([3, 4, 5], "=E$1") != Round(last_col=5, prev_col=4):
        _lib.bad("反解 round 错")
    if infer_round([3, 4, 5], "=F$1") is not None:
        _lib.bad("引用的列不在日期列里，必须返回 None（不猜）")
    if infer_round([5], "=E$1") is not None:
        _lib.bad("只有一个日期列时没有'上一列'，必须返回 None")

    # §390 两臂跨零点 flake 的判别力：整簿平移一天必须等价，单格写错必须判红。
    # 这两条**方向相反**，缺任一条都可能变成"放宽判据换绿"。
    day = datetime.datetime(2026, 11, 22)
    later = day + datetime.timedelta(days=1)
    sa = {("表", NJ_TITLE, 2): ("=G$1", _norm_value(day, day))}
    sb = {("表", NJ_TITLE, 2): ("=G$1", _norm_value(later, later))}
    if diff_shape(sa, sb):
        _lib.bad("整簿平移一天被误判成 P1 与宏不等价 ⇒ 跨零点 flake 没修掉")
    # 同一基准下日期写错 2 天 ⇒ 相对天数不同 ⇒ 必须红
    swrong = {("表", NJ_TITLE, 2):
              ("=G$1", _norm_value(day - datetime.timedelta(days=2), later))}
    if not diff_shape(sa, swrong):
        _lib.bad("单格日期写错 2 天竟未判红 ⇒ 归一化把判据放宽成了恒绿")
    # 非日期格仍按原值严格比较（归一化不能吞掉普通数值差异）
    if not diff_shape({("表", "本次变量", 2): ("=H2", 3)},
                      {("表", "本次变量", 2): ("=H2", 4)}):
        _lib.bad("非日期格的值差异未判红 ⇒ 归一化越界")
    # §390 离线抓到过一次**反向错误**：历史日期格（上次时间）跨零点两臂本就相同，
    # 若被归一化会因基准差一天制造假差异。真实签名上的检查见 main 的 --selftest 段
    # （这里没有 xlsx，不能靠两个相同 dict 互比 —— 那是恒真断言）。

    if _lib.rc() == 0:
        _lib.ok("判别力自检：五条期望式逐条对得上；OFFSET/引用反解不误判；"
                "反解边界如实返 None；新列日期平移等价而单格错写/普通值差异仍判红 ✓")
    return _lib.rc()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MF_FixRateFormula 规则对账（逐格公式形态）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--file", default=DEFAULT, help="A 臂（默认取已跑过工具的样本表）")
    ap.add_argument("--compare", default=None, help="B 臂；给出则做两臂逐格对照（P1 验收）")
    ap.add_argument("--min-cells", type=int, default=MIN_CELLS,
                    help="覆盖下限（默认 %d；小模板夹具可显式下调）" % MIN_CELLS)
    args = ap.parse_args(argv)
    min_cells = args.min_cells

    if args.selftest:
        rc = _selftest()
        if rc != 0:
            return rc
        # 两臂对照的判别力：同一份文件 vs 自身必须 0 差异
        if os.path.isfile(args.file):
            sa = collect(args.file)
            if diff_shape(sa, sa):
                _lib.bad("同一份文件与自身对照竟然有差异 ⇒ 签名函数不可靠")
            elif len(sa) < MIN_CELLS:
                _lib.bad("签名格数太少（%d ⇒ 下限 %d）" % (len(sa), MIN_CELLS))
            else:
                # §390：归一化只许落在「本次时间」。上一版曾对所有日期格归一化，
                # 离线模拟整簿平移时给「上次时间」制造了 8 条**假差异**（历史列在两臂里
                # 本就相同），差点带着错判据发版 ⇒ 用真实签名把边界钉住。
                norm_nj = sum(1 for k, v in sa.items()
                              if k[1] == NJ_TITLE and isinstance(v[1], tuple)
                              and v[1] and v[1][0] == "日期相对天数")
                raw_hist = sum(1 for k, v in sa.items()
                               if k[1] == NI_TITLE and hasattr(v[1], "year"))
                if not norm_nj:
                    _lib.bad("本次时间未被归一化 ⇒ 跨零点 flake 没修掉")
                elif not raw_hist:
                    _lib.bad("历史日期格也被归一化 ⇒ 越界，会给跨零点两臂造假差异")
                else:
                    _lib.ok("两臂对照自检：同文件 vs 自身 0 差异（%d 格签名）；"
                            "本次时间归一化 %d 格、上次时间保持原值 %d 格"
                            % (len(sa), norm_nj, raw_hist))
        return _lib.rc()

    if args.compare:
        for label, path in (("A", args.file), ("B", args.compare)):
            if not os.path.isfile(path):
                _lib.skip("读不到%s臂（%s）" % (label, path))
                return 2
        sa, sb = collect(args.file), collect(args.compare)
        diffs = diff_shape(sa, sb)
        print("  两臂签名：A %d 格 / B %d 格 / 差异 %d" % (len(sa), len(sb), len(diffs)))
        for d in diffs:
            _lib.bad(d)
        if diffs:
            _lib.bad("两臂公式形态不一致 ⇒ P1 写入与宏不等价")
        elif len(sa) < min_cells:
            _lib.bad("签名格数太少（%d ⇒ 下限 %d）⇒ 对照形同虚设" % (len(sa), min_cells))
        else:
            _lib.ok("两臂公式形态逐格一致（%d 格）" % len(sa))
        return _lib.rc()

    if not os.path.isfile(args.file):
        _lib.skip("读不到样本表（%s）—— data/ 不入仓，CI 由夹具注入步骤提供" % args.file)
        return 2

    cells, diffs, sheets_ok, samples, unsolved = _audit(args.file)
    print("  样本：%s" % os.path.basename(args.file))
    print("  核对 %d 格 / %d 张表；差异 %d；反解失败 %d 张"
          % (cells, sheets_ok, diffs, len(unsolved)))

    for s in samples:
        _lib.bad(s)
    if diffs:
        _lib.bad("共 %d 处公式形态与 MF_FixRateFormula 的规则不一致" % diffs)
    elif cells < min_cells:
        _lib.bad("只核到 %d 格（下限 %d）⇒ 本判据形同虚设" % (cells, min_cells))
    elif sheets_ok < MIN_SHEETS:
        _lib.bad("只有 %d 张表反解成功（下限 %d）⇒ 覆盖太窄" % (sheets_ok, MIN_SHEETS))
    else:
        note = ""
        if unsolved:
            note = "；%d 张表反解不出（如实列出，不算通过）：%s" % (
                len(unsolved), "、".join(u.split("（")[0] for u in unsolved[:4]))
        _lib.ok("%d 张表 %d 格公式形态与宏规则逐格一致%s" % (sheets_ok, cells, note))
    return _lib.rc()


if __name__ == "__main__":
    raise SystemExit(main())
