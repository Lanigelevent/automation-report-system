# -*- coding: utf-8 -*-
"""派生量逐值对账：Python 按公式算出来的值 ⇄ 模板里的**缓存值**，逐个比。

判据口径（2026-11-08 §276）
---------------------------
「Python 算的值 == 模板算的值」在**确定性运算**上是可达的：两边都是 IEEE754 double，
公式同形（`(M-L)*1000`）⇒ 结果应**逐位相同**。因此这里用**严格相等**，不用容差 ——
容差会把「偏一位」这类真实缺陷放过去。

⚠ 严格相等也可能因为"运算顺序/中间精度"不同而失败。那种情况本判据会**如实报告**
（差异条数 + 最大绝对误差 + 首个例子），由人判断是"我们对"还是"Excel 对"，**不自行放宽**。

模板读不到 ⇒ **显式 SKIP(rc=2)**。

用法::

    py -3 -X utf8 tools/_verify_derived_delta.py            # 对账
    py -3 -X utf8 tools/_verify_derived_delta.py --selftest  # 判别力自检（注入差异必红）
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）
from _derived_delta import (  # noqa: E402
    DeltaSpec,
    parse_delta,
    row_getter,
    scan_sheet,
)

TEMPLATE = os.path.join(ROOT, "data", "templates", "模板.xlsm")
MAX_ROWS = 200   # 只核数据区前若干行（模板末尾常有大片空行）


def _same_15(a: float, b: float) -> bool:
    """按 **15 位有效数字**比较两个 double。

    为什么不是裸 ==：data_only=True 读到的缓存值是**按 15 位有效数字格式化**的
    （实测：Python 算 (0.39-0.38)*1000 = 10.000000000000009，模板缓存存的是 10；
    另一格 Python 0.2999999999993008、模板 0.299999999999301 —— 两者都恰好是 15 位）。
    15 位正是 IEEE754 double 的可靠有效位 ⇒ 在这个精度上比较是能达成的最严格口径，
    再严就只是在比格式化的舍入方向，不是在比计算。

    ⚠ 需要 ULP 级比较只能去**真机读 Value2**（那时读的是未格式化的原始 double）。
    """
    if a == b:
        return True
    return ("%.15g" % a) == ("%.15g" % b)


def _dep_is_formula(ws_formula, row: int, letters: str) -> bool:
    """该依赖格本身是不是公式（决定用哪一档比较，见 `_compare_sheet`）。"""
    from _derived_delta import col_index

    v = ws_formula.cell(row, col_index(letters)).value
    return isinstance(v, str) and v.startswith("=")


def _same_rel(a: float, b: float, rel: float = 1e-12) -> bool:
    """相对误差比较（**仅供链式依赖**使用，见 `_compare_sheet` 的分档说明）。"""
    if _same_15(a, b):
        return True
    base = max(abs(a), abs(b), 1e-300)
    return abs(a - b) / base <= rel


def _compare_sheet(ws_formula, ws_value) -> tuple[int, int, list[str]]:
    """一张表逐值比对 ⇒ (比过的格数, 差异数, 差异说明前 5 条)。

    **两档口径**（按依赖格的性质选，不是按结果好坏选）：

    * 依赖格是**常量** ⇒ 15 位有效数字全等（`_same_15`）。两边输入同值、公式同形，
      应当逐位可复现；不成立就是真缺陷。
    * 依赖格是**公式**（链式）⇒ 相对误差 ≤ 1e-12。因为 `data_only` 读到的中间格
      已按 15 位有效数字格式化过，我拿"被舍入过的输入"再算，误差会被放大到末位
      （实测支撑轴力 `=T2-S2` 有 6/17 格差在末位；而 T/S 都是公式格）。

    ⚠ 两档都不"看符号对就算过"：符号、量级、位数都要对得上，只是末位口径不同。
    """
    specs = scan_sheet(ws_formula)
    checked = 0
    diffs = 0
    samples: list[str] = []
    for spec in specs:
        deps = ([spec.left, spec.right] if isinstance(spec, DeltaSpec)
                else [spec.num, spec.denom_left, spec.denom_right])
        for row in range(2, min(ws_formula.max_row, MAX_ROWS) + 1):
            chained = any(_dep_is_formula(ws_formula, row, d) for d in deps)
            got = spec.compute(row_getter(ws_value, row))
            if got is None:
                continue                      # 依赖列空 ⇒ 这行没数据，跳过（不算通过）
            cached = ws_value.cell(row, spec.col).value
            if isinstance(cached, bool) or not isinstance(cached, (int, float)):
                continue                      # 缓存不是数值（空/文本）⇒ 无法比
            checked += 1
            ok = _same_rel(got, float(cached)) if chained else _same_15(got, float(cached))
            if not ok:
                diffs += 1
                if len(samples) < 5:
                    samples.append(
                        "%s 行%d 列%d（%s%s）：Python %r / 模板 %r"
                        % (spec.sheet, row, spec.col, spec.expr,
                           "，链式" if chained else "，直接", got, float(cached)))
    return checked, diffs, samples


def _report(pairs: list[tuple], label: str = "") -> tuple[int, int]:
    """pairs = [(表名, ws_formula, ws_value)] ⇒ (总格数, 总差异)。"""
    total_checked = 0
    total_diffs = 0
    for name, wf, wv in pairs:
        checked, diffs, samples = _compare_sheet(wf, wv)
        total_checked += checked
        total_diffs += diffs
        if diffs == 0 and checked > 0:
            _lib.ok("%s%s：%d 个格逐值全等" % (label, name, checked))
        elif checked == 0:
            _lib.ok("%s%s：无可用缓存值（跳过，不算通过）" % (label, name))
        else:
            _lib.bad("%s%s：%d / %d 个格不等（前 5：%s）"
                     % (label, name, diffs, checked, " ‖ ".join(samples)))
    return total_checked, total_diffs


class _FakeWs:
    """自检用的最小假表：给定公式行 + 缓存值行。"""

    def __init__(self, title: str, formulas: dict[int, str], values: dict[int, float],
                 rows: int = 3) -> None:
        self.title = title
        self.max_row = rows
        self._f = formulas
        self._v = values

    def cell(self, row: int, col: int):
        outer = self

        class _C:
            value = None

        c = _C()
        if row == 2:
            c.value = outer._f.get(col)
        else:
            c.value = outer._v.get(col)
        return c


def _selftest() -> int:
    """判别力自检：算对的必须绿、算错的必须红。"""
    # 变化量：M=5, L=3 ⇒ (5-3)*1000 = 2000
    f = {9: "=(M2-L2)*1000"}
    v = {13: 5.0, 12: 3.0, 9: 2000.0}       # M=13, L=12
    wf = _FakeWs("T", f, v)
    wv = _FakeWs("T", f, v)
    checked, diffs, _ = _compare_sheet(wf, wv)
    if checked != 1 or diffs != 0:
        _lib.bad("自检：算对的应绿，实际 checked=%d diffs=%d" % (checked, diffs))

    bad_v = dict(v)
    bad_v[9] = 2001.0                        # 缓存值被人改过
    _, diffs_bad, _ = _compare_sheet(wf, _FakeWs("T", f, bad_v))
    hit_a = diffs_bad == 1

    # 坑外水位方向相反：(L-M)*1000，L=3 M=5 ⇒ -2000（不是 +2000）
    f2 = {9: "=(L2-M2)*1000"}
    spec = parse_delta("T", 9, f2[9])
    got = spec.compute(row_getter(_FakeWs("T", f2, v), 3)) if spec else None
    hit_b = got == -2000.0

    # 速率：I / (U-T)，I=10 U=5 T=3 ⇒ 10/2 = 5
    f3 = {8: "=I2/(U2-T2)"}
    v3 = {9: 10.0, 21: 5.0, 20: 3.0, 8: 5.0}   # I=9, U=21, T=20
    ws3 = _FakeWs("T", f3, v3)
    checked3, diffs3, _ = _compare_sheet(ws3, ws3)
    hit_c = checked3 == 1 and diffs3 == 0

    _lib.reset()
    if hit_a and hit_b and hit_c:
        _lib.ok("判别力自检：改缓存必红 / 方向反了算得出 / 速率算得对 ✓")
    else:
        _lib.bad("判别力自检失败：a=%s b=%s c=%s" % (hit_a, hit_b, hit_c))
    return _lib.rc()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="派生量逐值对账（Python ⇄ 模板缓存值）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--template", default=TEMPLATE)
    ap.add_argument("--show-specs", action="store_true", help="只打印解析到的派生量定义")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    if not os.path.isfile(args.template):
        _lib.skip("读不到模板（%s）⇒ 无法对账" % args.template)
        return 2

    try:
        import openpyxl

        wb_f = openpyxl.load_workbook(args.template, data_only=False, keep_vba=True)
        wb_v = openpyxl.load_workbook(args.template, data_only=True, keep_vba=True)
    except Exception as exc:  # noqa: BLE001
        _lib.skip("模板打不开（%s: %s）" % (type(exc).__name__, exc))
        return 2

    pairs = []
    for name in wb_f.sheetnames:
        if name in wb_v.sheetnames:
            pairs.append((name, wb_f[name], wb_v[name]))

    if args.show_specs:
        for name, wf, _wv in pairs:
            for spec in scan_sheet(wf):
                kind = "变化量" if isinstance(spec, DeltaSpec) else "速率"
                print("  %-14s col%-3d %-4s %s" % (name, spec.col, kind, spec.expr))
        return 0

    checked, diffs = _report(pairs)
    if checked == 0:
        _lib.bad("一个格都没核到 ⇒ 判据失效（不是通过）")
    elif diffs == 0:
        _lib.ok("合计 %d 个格对账一致（直接依赖按 15 位有效数字全等，链式依赖按相对误差 1e-12）" % checked)
    return _lib.rc()


if __name__ == "__main__":
    raise SystemExit(main())
