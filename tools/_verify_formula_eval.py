# -*- coding: utf-8 -*-
"""公式复算判据：受限求值器算出的值 ⇄ 模板缓存，逐格比。

判据四条（缺一即失败）
----------------------
  ① **不一致必须为 0**：算出来的值必须与模板缓存一致（15 位有效数字或相对误差 1e-12）；
  ② **覆盖下限**：算到的格数必须 ≥ ``MIN_COVERED`` —— 否则求值器退化成"什么都不算"
     也是全绿（这是本判据最容易被自己骗过去的地方）；
  ③ **算不了要如实计数**：不支持形态返回 ``None``，数量如实报出来，**不当通过**；
  ④ **生成列必须被看见**：`LET` 生成列必须 ≥ ``MIN_GEN_COLS`` 且**单独计数** ——
     它们归生成值判据（`_verify_gen_value_oracle` / 真机 286 格）管；
     若这里"看不见"它们（比如被 `isinstance(v, str)` 挡掉），④ 会红。

⚠ 本判据是**只读**的：不比、不写、不改模板。

⚠ ④ 为什么非有不可（2026-11-08 §282）：模板里 10 个生成列是 `LET`；
**WPS 保存过的文件里它们会变成 `ArrayFormula` 对象**，`isinstance(v, str)` 一挡就静默消失。
"看不见"与"算不了"在汇总数字上长得一模一样，所以必须让"看见的生成列数"成为独立判据。

用法::

    py -3 -X utf8 tools/_verify_formula_eval.py             # 对账
    py -3 -X utf8 tools/_verify_formula_eval.py --selftest   # 判别力自检
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）
from _formula_eval import evaluate, formula_text  # noqa: E402

from monitor_tool.core.column_ref import col_index  # noqa: E402 — 换算单源（台账 N2）

TEMPLATE = os.path.join(ROOT, "data", "templates", "模板.xlsm")
#: 覆盖下限（2026-11-08 §282 实测 **52**：补了 OFFSET / 日期差 / 空当 0 之后从 31 涨上来）。
#: 留 7 格余量，但**不能低于它太多**，否则等于没判。
MIN_COVERED = 45
#: 生成列期望数量（实测 **10**：地表/墙顶/立柱各 2 维 + 墙身测斜/支撑轴力/水压力/地墙应力/坑外水位）。
#: 它们不归本判据算，但**必须被看见** —— 见模块头 ④。
MIN_GEN_COLS = 9

#: 生成列的三种特征：`LET` 两种写法 + 裸 `RAND()`（宏的旧写法，`=OFFSET(F2,0,-2)+RAND()*(10--10)+-10`）
_LET_MARKS = ("LET(", "_xlfn.LET(", "RAND(")


def _same_15(a: float, b: float) -> bool:
    """15 位有效数字口径（与另两条数据判据一致）。"""
    if a == b:
        return True
    return ("%.15g" % a) == ("%.15g" % b)


def _same_rel(a: float, b: float, rel: float = 1e-12) -> bool:
    """相对误差比较（**只给链式依赖用**，见 `_audit` 的口径说明）。"""
    base = max(abs(a), abs(b), 1e-300)
    return abs(a - b) / base <= rel


def _split(ref: str) -> tuple[int, int]:
    """``"AB12"`` ⇒ ``(12, 28)``；列号换算走 `core.column_ref`（台账 N2）。"""
    letters = ref.rstrip("0123456789")
    return int(ref[len(letters):]), col_index(letters)


def _is_gen_col(text: str) -> bool:
    """是不是生成列（`LET` 两种写法，或含裸 `RAND()` 的旧写法）。"""
    return any(m in text for m in _LET_MARKS)


def _audit(wf, wv) -> tuple[int, int, int, int, int, list[str]]:
    """扫全表公式格 ⇒ (总格数, 15 位全等, 仅宽松口径通过, 算不了, 生成列数, 不一致样例)。

    **两档口径**（与 `_verify_derived_delta` 同源理由）：`data_only` 读到的缓存已按
    15 位有效数字格式化，若该格依赖别的**公式格**，我拿"被舍入过的输入"再算，
    误差会被放大到末位 ⇒ 这类只能用相对误差 1e-12 判。**仅靠宽松口径通过的格数如实报出来**，
    让它可见（不是静默放宽）。
    """
    total = ok_strict = ok_loose = skipped = gen_cols = 0
    samples: list[str] = []
    for name in wf.sheetnames:
        if name not in wv.sheetnames:
            continue
        ws, wsv = wf[name], wv[name]

        def get(ref: str, _w=wsv):
            try:
                r, c = _split(ref)
                return _w.cell(r, c).value
            except Exception:  # noqa: BLE001
                return None

        def get_range(rng: str, _w=wsv):
            try:
                a, b = rng.split(":")
                r1, c1 = _split(a)
                r2, c2 = _split(b)
                return [_w.cell(r, c).value for r in range(r1, r2 + 1)
                        for c in range(c1, c2 + 1)]
            except Exception:  # noqa: BLE001
                return []

        for col in range(2, min(ws.max_column or 0, 26) + 1):
            # ⚠ **必须过 formula_text**：WPS 存过的文件里 `LET` 是 `ArrayFormula` 对象，
            #   直接 `isinstance(v, str)` 会把它当"非公式"⇒ 静默从统计里消失（本判据 ④ 的来源）
            formula = formula_text(ws.cell(2, col).value)
            if not (isinstance(formula, str) and formula.startswith("=")):
                continue
            cached = wsv.cell(2, col).value
            if isinstance(cached, bool) or not isinstance(cached, (int, float)):
                continue          # 缓存不是数值 ⇒ 无法比
            total += 1
            if _is_gen_col(formula):
                # 生成列：归生成值判据，**只计数不参与本判据**（否则等于建第二套真相）
                gen_cols += 1
                skipped += 1
                continue
            got = evaluate(formula, get, get_range)
            if not isinstance(got, (int, float)):
                skipped += 1      # 不支持 ⇒ 如实计"算不了"
                continue
            if _same_15(float(got), float(cached)):
                ok_strict += 1
            elif _same_rel(float(got), float(cached)):
                ok_loose += 1
            elif len(samples) < 6:
                samples.append("%s col%d（%s）：Python %r / 模板 %r"
                               % (name, col, formula[:36], got, float(cached)))
    return total, ok_strict, ok_loose, skipped, gen_cols, samples


def _selftest() -> int:
    """判别力自检：能算对的必须判对，算错必须判错，不支持的必须返回 None。"""
    vals = {"K2": 2.0, "J2": 1.0, "G2": 5.0, "L2": 7.0, "U2": 5.0, "X2": 7.0, "W2": 2.0}
    get = lambda ref: vals.get(ref)          # noqa: E731
    getr = lambda rng: [1.0, 3.0]            # noqa: E731

    r = evaluate("=7.95*(K2*K2-J2*J2)*0.00001", get, getr)
    if not isinstance(r, float) or abs(r - 7.95 * (4.0 - 1.0) * 0.00001) > 1e-18:
        _lib.bad("圆环面积式算错：%r" % (r,))
    # Excel 的 ROUND 是四舍五入（远离零），Python 的 round 是银行家舍入 ⇒ 必须区分
    if evaluate("=ROUND(2.5,0)", get, getr) != 3.0:
        _lib.bad("ROUND(2.5) 应为 3（Excel 四舍五入），实际 %r"
                 % (evaluate("=ROUND(2.5,0)", get, getr),))
    if evaluate("=AVERAGE(A1:A2)", get, getr) != 2.0:
        _lib.bad("AVERAGE 区间算错")
    if evaluate('=IF(K2>J2,1,2)', get, getr) != 1:
        _lib.bad("IF 条件算错")

    # ① OFFSET：必须**真的算**（2026-11-08 §282 前它被判"不支持"，10 个格白白算不了）
    #    `OFFSET(G2,0,-3)` = G2 左边 3 列 = D2（本夹具没有 ⇒ None）；`OFFSET(K2,0,1)` = L2 = 7.0
    if evaluate("=OFFSET(K2,0,1)", get, getr) != 7.0:
        _lib.bad("OFFSET(K2,0,1) 应得 L2=7.0，实际 %r"
                 % (evaluate("=OFFSET(K2,0,1)", get, getr),))
    if evaluate("=OFFSET(K2,-1,0)", get, getr) is not None:
        _lib.bad("OFFSET 越界（第 1 行）应返回 None，不猜")

    # ② 日期差：Excel 里日期−日期 = 天数，这是数值语义（速率列 `=I2/(U2-T2)` 全靠它）
    d = {"I2": 3.0, "U2": datetime.date(2026, 11, 8), "T2": datetime.date(2026, 11, 5)}
    gd = lambda ref: d.get(ref)              # noqa: E731
    if evaluate("=I2/(U2-T2)", gd, getr) != 1.0:
        _lib.bad("日期差：I2/(U2-T2) 应为 3/3=1.0，实际 %r"
                 % (evaluate("=I2/(U2-T2)", gd, getr),))
    # 日期 ± 数字不猜（那要另立语义）
    if evaluate("=U2+1", gd, getr) is not None:
        _lib.bad("日期+数字应返回 None（不猜语义），实际 %r"
                 % (evaluate("=U2+1", gd, getr),))

    # ③ 空当 0（Excel 行为）：模板里 `=ROUND((M2-K2)*1000+AI2,2)` 的 AI2 常年为空
    if evaluate("=ROUND((K2-J2)*1000+ZZ9,2)", get, getr) != 1000.0:
        _lib.bad("空引用当 0 失败：应得 1000.0，实际 %r"
                 % (evaluate("=ROUND((K2-J2)*1000+ZZ9,2)", get, getr),))

    # ④ 真不支持的必须 None（不猜）
    for bad in ("=LET(a,1,a)", "=VLOOKUP(1,A:B,2,0)", "=_xlfn.LET(x,1,x)"):
        if evaluate(bad, get, getr) is not None:
            _lib.bad("不支持的形态必须返回 None：%s" % bad)

    if _lib.rc() == 0:
        _lib.ok("判别力自检：圆环式/ROUND/AVERAGE/IF 算对；OFFSET 真算且越界不猜；"
                "日期差=天数、日期+数字不猜；空引用当 0；LET/VLOOKUP 如实返回 None ✓")
    return _lib.rc()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="公式复算判据（受限求值器 ⇄ 模板缓存）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--template", default=TEMPLATE)
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    if not os.path.isfile(args.template):
        _lib.skip("读不到模板（%s）" % args.template)
        return 2
    try:
        import openpyxl

        wf = openpyxl.load_workbook(args.template, data_only=False, keep_vba=True)
        wv = openpyxl.load_workbook(args.template, data_only=True, keep_vba=True)
    except Exception as exc:  # noqa: BLE001
        _lib.skip("模板打不开（%s: %s）" % (type(exc).__name__, exc))
        return 2

    total, ok_strict, ok_loose, skipped, gen_cols, samples = _audit(wf, wv)
    ok = ok_strict + ok_loose
    print("  公式格 %d：15 位全等 %d / 仅宽松口径 %d / 生成列(LET) %d / 其余算不了 %d"
          % (total, ok_strict, ok_loose, gen_cols, skipped - gen_cols))

    for s in samples:
        _lib.bad(s)
    if samples:
        _lib.bad("共 %d 个格算出的值与模板不一致（见上，最多显示 6 条）" % len(samples))
    elif ok < MIN_COVERED:
        _lib.bad("只算对 %d 格（下限 %d）⇒ 求值器覆盖太窄，本判据形同虚设"
                 % (ok, MIN_COVERED))
    elif gen_cols < MIN_GEN_COLS:
        _lib.bad("只看见 %d 个 LET 生成列（下限 %d）⇒ 生成列被静默跳过（"
                 "多半是 ArrayFormula 被 isinstance(v, str) 挡掉）"
                 % (gen_cols, MIN_GEN_COLS))
    else:
        _lib.ok("%d 个格一致（其中 %d 格因链式依赖只能用相对误差 1e-12 判）；"
                "生成列 %d 个归生成值判据（只计数不算通过）；"
                "其余 %d 格算不了如实跳过" % (ok, ok_loose, gen_cols, skipped - gen_cols))
    return _lib.rc()


if __name__ == "__main__":
    raise SystemExit(main())
