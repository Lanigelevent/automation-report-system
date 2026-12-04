# -*- coding: utf-8 -*-
"""报警阈值基线对账：模板里的报警线 ⇄ 仓内基线快照。

为什么需要它（2026-11-08 §275）
-------------------------------
报警线是**业务规范值**（地表 ±40、围护墙 ±20、水位 ±1000），写在模板公式里。
它们**每张表不同**、且部分界限带**浮点补偿**（`-20.00001` / `+20.000001`）。

风险不是"现在不一致"，而是**将来被悄悄改掉**：有人把 `-20.00001` 规范化成 `-20`、
或把某表的 ±40 改成 ±50，报警会跟着变，而没有任何人会被通知到。

本判据把当前值钉成基线快照：模板变了 ⇒ 判红 ⇒ 必须显式 `--update` 并说明那是业务变更。

⚠ 模板读不到 ⇒ **显式 SKIP(rc=2)**，不冒充通过（本仓「禁静默假绿」）。

用法::

    py -3 -X utf8 tools/_verify_alert_limits.py              # 对账
    py -3 -X utf8 tools/_verify_alert_limits.py --selftest    # 判别力自检
    py -3 -X utf8 tools/_verify_alert_limits.py --update      # 显式接受当前模板（人会看到 diff）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）
from _alert_limits import as_baseline, parse_alert_formula, scan_workbook  # noqa: E402

TEMPLATE = os.path.join(ROOT, "data", "templates", "模板.xlsm")
BASELINE = os.path.join(ROOT, "tools", "_alert_limits_baseline.json")


def _load_baseline() -> dict:
    if not os.path.isfile(BASELINE):
        return {}
    try:
        with open(BASELINE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _compare(cur: dict, base: dict) -> list[str]:
    """逐表逐线比对，返回差异说明（参数化，便于自检注入）。"""
    problems: list[str] = []
    only_cur = sorted(set(cur) - set(base))
    only_base = sorted(set(base) - set(cur))
    if only_cur:
        problems.append("模板里新增了带报警线的表：%s ⇒ 基线未登记" % only_cur[:5])
    if only_base:
        problems.append("基线里的表在模板中已无报警线：%s ⇒ 报警线可能被删" % only_base[:5])
    for sheet in sorted(set(cur) & set(base)):
        for kind in sorted(set(cur[sheet]) | set(base[sheet])):
            want = base[sheet].get(kind)
            got = cur[sheet].get(kind)
            if want != got:
                problems.append("%s 的%s线：基线 %r / 模板 %r ⇒ 报警阈值被改"
                                % (sheet, kind, want, got))
    return problems


def _selftest() -> int:
    """判别力自检：解析器的形态判定 + 基线对账的三类差异，都必须判红/判对。"""
    # ① 解析器：认得标准形态（对称写 ±N）
    hit = parse_alert_formula("T", 16, '=IF(AND(J2>=-40,J2<=40),"正常","累计报警")')
    if hit is None or hit.display() != "±40" or hit.kind != "累计" or hit.ref != "J2":
        _lib.bad("解析器：标准形态解析失败（%r）" % (None if hit is None else hit.display()))
    # ② 解析器：**不对称**界限必须保留原文（浮点补偿不能被"规范化"掉）
    odd = parse_alert_formula("T", 16, '=IF(AND(K2>=-20.00001,K2<=20.000001),"正常","累计报警")')
    if odd is None or odd.symmetric or odd.display() != "-20.00001~20.000001":
        _lib.bad("解析器：不对称形态必须原样保留（%r）" % (None if odd is None else odd.display()))
    # ③ 解析器：形态不认识 ⇒ None（**绝不猜**；猜错会"以为有报警线，其实没有"）
    for bad in ('=IF(A1>0,1,0)', '=OFFSET(G2,0,-2)', 0, None, ''):
        if parse_alert_formula("T", 16, bad) is not None:
            _lib.bad("解析器：不认识的内容必须返回 None，却解析出了东西（%r）" % (bad,))
    # ④ 基线对账：三类差异
    base = {"A表": {"累计": "±40", "速率": "±3"}, "B表": {"累计": "±20"}}
    same = {"A表": {"累计": "±40", "速率": "±3"}, "B表": {"累计": "±20"}}
    if _compare(same, base):
        _lib.bad("基线自检失败：一致的输入被判红")

    changed = {"A表": {"累计": "±50", "速率": "±3"}, "B表": {"累计": "±20"}}
    hit_a = bool(_compare(changed, base))

    added = dict(same)
    added["C表"] = {"累计": "±10"}
    hit_b = bool(_compare(added, base))

    removed = {"A表": {"累计": "±40", "速率": "±3"}}
    hit_c = bool(_compare(removed, base))

    _lib.reset()
    if hit_a and hit_b and hit_c:
        _lib.ok("判别力自检：改阈值 / 新增表 / 删报警线 三类都判红 ✓")
    else:
        _lib.bad("判别力自检失败：a=%s b=%s c=%s" % (hit_a, hit_b, hit_c))
    return _lib.rc()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="报警阈值基线对账")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--update", action="store_true", help="显式接受当前模板（写基线）")
    ap.add_argument("--template", default=TEMPLATE)
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    if not os.path.isfile(args.template):
        _lib.skip("读不到模板（%s）⇒ 无法对账" % args.template)
        return 2
    try:
        cur = as_baseline(scan_workbook(args.template))
    except Exception as exc:  # noqa: BLE001 — 模板结构不认识也算"读不到"
        _lib.skip("模板打不开（%s: %s）" % (type(exc).__name__, exc))
        return 2

    if not cur:
        _lib.bad("模板里一条报警线都没解析到 ⇒ 判据本身失效（不是通过）")
        return _lib.rc()

    if args.update:
        with open(BASELINE, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cur, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        _lib.ok("基线已更新：%d 张表（请把 diff 与人确认后再提交）" % len(cur))
        return 0

    base = _load_baseline()
    if not base:
        _lib.bad("基线文件不存在或为空（%s）⇒ 先跑 --update 并提交" % BASELINE)
        return _lib.rc()

    problems = _compare(cur, base)
    for p in problems:
        _lib.bad(p)
    if not problems:
        _lib.ok("%d 张表的报警线与基线逐条一致（含浮点补偿原文）" % len(cur))
    return _lib.rc()


if __name__ == "__main__":
    raise SystemExit(main())
