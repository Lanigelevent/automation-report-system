# -*- coding: utf-8 -*-
"""双轨等价闸的**命令行入口**（判定本体在 ``core/dual_track.py``）。

用法
----
    py -3 tools/_verify_dual_track_equivalence.py 产物A.xlsm 产物B.xlsm
    # 退出码：0 = 等价；1 = 不等价；2 = 未完成（读不到 / 不可比）

⚠ 两条产物**必须来自同一基线**（同一份底表各追加一期）⇒ 否则「上一期」列本身
就不一样，确定性格会判红 —— 那是**用法错误**，不是产物缺陷。

为什么 CLI 在 ``tools/``、判定本体在 ``core/``
--------------------------------------------
判定本体（``monitor_tool.core.dual_track``）是**可复用的判据**，故进 ``core/``
⇒ 被 PYZ 门禁（``tests/verify_exe_pyz.py``）要求出现在交付 exe 的 PYZ 里
（spec 的 hiddenimports 由源码树派生 ⇒ 必然在包里 ⇒ 门禁自然满足）。
本脚本只做**命令行薄壳**，并按本仓约定登记在 ``run_all_tests.py::_TOOLS_DECLARED``
（"登记 ≠ 跑过"：主闸门不执行它，发版前手跑）。
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.dual_track import (  # noqa: E402
    EquivalenceReport,
    SheetEquivalence,
    StatProfile,
    compare_runs,
)

__all__ = ["EquivalenceReport", "SheetEquivalence", "StatProfile", "compare_runs"]


def main(argv: list[str] | None = None) -> int:
    """命令行入口：比较两份产物 ⇒ 0 等价 / 1 不等价 / 2 未完成。"""
    import argparse

    ap = argparse.ArgumentParser(
        description="双轨等价闸：比较两条产出路径的产品（T2 阶段 0）")
    ap.add_argument("path_a", help="产物 A（xlsm/xlsx）")
    ap.add_argument("path_b", help="产物 B（xlsm/xlsx）")
    ap.add_argument("--sheet", action="append", default=None,
                    help="只比这些表（可重复）")
    args = ap.parse_args(argv)
    print("===== 双轨等价闸 =====")
    print("A: %s" % args.path_a)
    print("B: %s" % args.path_b)
    rep = compare_runs(args.path_a, args.path_b, args.sheet)
    for ln in rep.summary_lines():
        print("  " + ln)
    if rep.error:
        print("----- 结果：未完成（未验证）-----")
        return 2
    if not rep.equivalent:
        print("----- 结果：不等价 -----")
        return 1
    print("----- 结果：等价 -----")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
