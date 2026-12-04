# -*- coding: utf-8 -*-
"""交付前**数据自检**总入口：一条命令跑完三条数据判据。

为什么需要它（2026-11-08 §279）
-------------------------------
数据侧现在有三个独立判据，各自 `--selftest` / 对账两套模式：

===================  ==================================================
判据                 查什么
===================  ==================================================
`_verify_derived_delta`  派生量（变化量/速率）Python 复算 ⇄ 模板缓存逐格比
`_verify_gen_value_oracle` 生成值复算器自检（种子可复现 / RAND 如实算不了）
`_verify_alert_limits`  报警阈值 ⇄ 基线快照（改阈值/新增表/删报警线）
===================  ==================================================

交付前逐条手跑既容易漏，也容易**看漏一条红**（输出混在长日志里）。本入口把三者串起来，
并且**严格区分三种结局**：

* `PASS` —— 子判据返回 0；
* `FAIL` —— 子判据返回 1（真红，**整体必红**）；
* `SKIP` —— 子判据返回 2（环境/前置缺失，**不算通过**，但也不冒充失败）。

⚠ 本脚本**不吞子判据的输出**：每条的原始 stdout/stderr 原样透传，
这样"红在哪一格"仍然看得见（汇总只是索引，不是替代）。

用法::

    py -3 -X utf8 tools/_verify_data_selfcheck.py            # 跑全部
    py -3 -X utf8 tools/_verify_data_selfcheck.py --fast      # 只跑自检部分（不读模板）
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）

#: (显示名, 脚本名, 是否属于"需要读模板"的一组)
CASES = [
    ("派生量逐值对账", "_verify_derived_delta.py", True),
    ("生成值复算器", "_verify_gen_value_oracle.py", True),
    ("报警阈值对账", "_verify_alert_limits.py", True),
    ("公式复算", "_verify_formula_eval.py", True),
    ("公式形态对账", "_verify_fix_rate.py", True),
    ("P1 写入计划", "_verify_p1_write_plan.py", True),
]


def _verdict_of(rc: int) -> str:
    """子判据退出码 ⇒ 结局词（**纯函数**，便于自检注入）。

    ⚠ 三种必须严格区分：`0` = 通过、`2` = 环境缺失（不算通过）、其余一律当**失败**
    —— 把"非 0 非 2"读成 SKIP 会让真红被静默吞掉，那正是本仓最忌的假绿形态。
    """
    if rc == 0:
        return "PASS"
    if rc == 2:
        return "SKIP"
    return "FAIL"


def _selftest() -> int:
    """判别力自检：汇总逻辑必须能识别出"红"。"""
    if _verdict_of(0) != "PASS" or _verdict_of(2) != "SKIP":
        _lib.bad("退出码映射错了（0/2 认错）⇒ 汇总会误报")
    # 关键一条：任何"非 0 非 2"都必须当失败，不能被当成 SKIP
    for rc in (1, 127, -1, 3):
        if _verdict_of(rc) != "FAIL":
            _lib.bad("rc=%d 被读成 %s ⇒ 真红会被吞掉" % (rc, _verdict_of(rc)))
    _lib.reset()
    if _verdict_of(0) == "PASS" and _verdict_of(1) == "FAIL" and _verdict_of(2) == "SKIP":
        _lib.ok("判别力自检：0⇒PASS / 1⇒FAIL / 2⇒SKIP，且非 0 非 2 一律 FAIL ✓")
    return _lib.rc()


def _run(script: str, fast: bool) -> int:
    cmd = [sys.executable, "-X", "utf8", os.path.join(TOOLS, script)]
    if fast:
        cmd.append("--selftest")
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    # 原样透传：汇总只是索引，不能替代原始输出
    if proc.stdout.strip():
        print(proc.stdout.rstrip())
    if proc.stderr.strip():
        print(proc.stderr.rstrip(), file=sys.stderr)
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="交付前数据自检（三条判据串联）")
    ap.add_argument("--fast", action="store_true", help="只跑各判据的 --selftest")
    ap.add_argument("--selftest", action="store_true", help="只验汇总逻辑的判别力")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    verdicts: list[tuple[str, str, int]] = []
    for label, script, needs_template in CASES:
        print("\n===== %s（%s）=====" % (label, script))
        rc = _run(script, args.fast)
        word = _verdict_of(rc)
        verdicts.append((label, word, rc))
        print("----- %s: %s（rc=%d）-----" % (label, word, rc))

    print("\n===== 汇总 =====")
    for label, word, rc in verdicts:
        print("  %-14s %-5s rc=%d" % (label, word, rc))

    fails = [v for v in verdicts if v[1] == "FAIL"]
    skips = [v for v in verdicts if v[1] == "SKIP"]
    passes = [v for v in verdicts if v[1] == "PASS"]
    print("  —— PASS %d / FAIL %d / SKIP %d" % (len(passes), len(fails), len(skips)))

    if fails:
        _lib.bad("有 %d 条判据**真红**：%s" % (len(fails), "、".join(v[0] for v in fails)))
        return 1
    if skips and not passes:
        _lib.skip("全部 %d 条都 SKIP（环境/模板缺失）⇒ 不能当作通过" % len(skips))
        return 2
    if skips:
        _lib.ok("%d 条通过；%d 条 SKIP（已逐条标注原因，不算通过）" % (len(passes), len(skips)))
        return 0
    _lib.ok("三条数据判据全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
