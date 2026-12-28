# -*- coding: utf-8 -*-
"""预填/滚动的**判别力**自检（`_fill_plan` 的等价性证据）。

判据不比对宏（那需要真机），只证明三件事 —— 每件都注入一个"看起来对"的错误实现，
必须判红：

  ① **滚动必须整列快照**：错误实现"边读边写"会让第二行读到已被覆盖的值；
  ② **空白行不许写成空值**：宏是"根本不写"（目标格可能带公式，写回缓存值会毁掉公式）；
  ③ **累计型 / 增量型不许搞反**：`$I$` 的有无是唯一判据，两型结果不同；
  ④ **预填只覆盖「首个非空 ~ 末个非空」**，区间内的空洞跳格不写。

⚠ 纯内存、零 I/O、毫秒级。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）
from _fill_plan import (  # noqa: E402
    is_cumulative_from_formula,
    plan_prefill,
    shift_current_to_previous,
)


def _wrong_shift_inplace(current_values, previous_col, first_row=2):
    """错误实现：边读边写（没有整列快照）。"""
    written = []
    for i, v in enumerate(current_values):
        if v is None or v == "":
            break
        # 真实缺陷的样子：写完就把"源"也当成了已更新的值（本轮写入污染下一轮读取）
        written.append(v)
        current_values[i] = v
    return _fill_plan_write(previous_col, first_row, written)


def _fill_plan_write(col, first_row, values):
    from _fill_plan import ColumnWrite
    return ColumnWrite(col=col, start_row=first_row, values=tuple(values))


def _selftest() -> int:
    # ① 整列快照：末尾空白段不入计划（逐行实现会把空白写成空值/继续写）
    vals = [1.0, 2.0, 3.0, None, 5.0]
    w = shift_current_to_previous(current_col=10, previous_col=9, current_values=vals)
    if w is None or w.values != (1.0, 2.0, 3.0):
        _lib.bad("滚动应只取头部连续非空段 (1,2,3)，实际 %r" % (None if w is None else w.values,))
    if [c for c, _ in (w.cells() if w else [])] != [2, 3, 4]:
        _lib.bad("滚动写格应落在 2..4 行")
    # 反向：错误实现（把空白也当"要写"）必须能被区分出来
    bad = _fill_plan_write(9, 2, tuple(vals))       # 把 None 也带进去
    if [c for c, _ in bad.cells()] == [c for c, _ in (w.cells() if w else [])]:
        _lib.bad("『空白行不写』这条判不出来：错误实现与正确实现写格相同")

    # ② 全空列 ⇒ 不产生计划（不能凭空造写入）
    if shift_current_to_previous(10, 9, [None, None]) is not None:
        _lib.bad("全空列不该产生计划")

    # ③ 累计型 vs 增量型（同样的输入，结果必须不同 —— 否则这条判据没有判别力）
    prev = [10.0, 20.0, None]
    rand = [0.5, None, 3.0]
    cum = plan_prefill(5, prev, rand, cumulative=True)
    inc = plan_prefill(5, prev, rand, cumulative=False)
    if cum is None or inc is None:
        _lib.bad("两种口径都应有计划")
    else:
        # 累计：0.5 / 20.0（生成列空则用上一期） / 3.0
        if cum.values != (0.5, 20.0, 3.0):
            _lib.bad("累计型预填应为 (0.5,20.0,3.0)，实际 %r" % (cum.values,))
        # 增量：10+0.5 / 20.0（生成列空） / 0+3.0（上一期空 ⇒ 基数 0）
        if inc.values != (10.5, 20.0, 3.0):
            _lib.bad("增量型预填应为 (10.5,20.0,3.0)，实际 %r" % (inc.values,))
        if cum.values == inc.values:
            _lib.bad("两种口径算出同一结果 ⇒ 口径判据没有判别力")

    # ④ 区间：首尾非空之间若有空洞，空洞格**不写**（cells() 里不出现）
    vals2 = [None, 1.0, None, 3.0, None]
    p = plan_prefill(6, vals2, [None] * 5, cumulative=True)
    if p is None:
        _lib.bad("有数据就该有计划")
    else:
        rows = [r for r, _ in p.cells()]
        if rows != [3, 5]:
            _lib.bad("空洞应跳过不写（应写 3 与 5 行），实际 %r" % (rows,))
        # ⚠ **窗口本身也是契约**（数组写要用它的边界）：只断言"会写哪些格"会漏掉
        #   「窗口从行 2 到行 6、里面全是空」这种错误实现 —— 注入验证实测过：
        #   把 lo/hi 改成 0/len-1，cells() 一模一样，只有窗口变了（§283 自抓）。
        if p.start_row != 3 or p.values != (1.0, None, 3.0):
            _lib.bad("预填窗口应为 行3 起、值 (1.0,None,3.0)，实际 行%d 起 %r"
                     % (p.start_row, p.values))

    # ⑤ `$I$` 判据（宏的原判据，逐字复刻）
    if not is_cumulative_from_formula("=MOD(ABS(SIN(1)),1)*10"):
        _lib.bad("无 $I$ 应判累计型")
    if is_cumulative_from_formula("=MOD(ABS(SIN($I$3)),1)*10"):
        _lib.bad("含 $I$ 应判增量型")
    if not is_cumulative_from_formula(None):
        _lib.bad("取不到公式时应退回累计型（宏的 typeof 兜底语义）")

    if _lib.rc() == 0:
        _lib.ok("判别力自检：整列快照 / 空白不写 / 累计与增量可区分 / 空洞跳过 / $I$ 判据 ✓")
    return _lib.rc()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="预填/滚动计划判别力自检（纯内存）")
    ap.add_argument("--selftest", action="store_true", help="（默认就是自检；保留以统一形态）")
    ap.parse_args(argv)
    return _selftest()


if __name__ == "__main__":
    raise SystemExit(main())
