#!/usr/bin/env python
"""`c2` 的**等价性**取证：生成物内容指纹，而不是耗时（§305 · 台账 open 项 c2）。

为什么需要它
------------
`core/run_session.py::_c2_sleep` 把开册段的固定等待按 0.3 系数缩短
（有日报表时 0.4×4 + 0.8 + 0.5 = 2.9s ⇒ 0.87s）。它的风险不是"慢"，而是
**版面还没重排完就算 ⇒ 宏把新日期写到错的表/行**。所以：

* **耗时更快不能作为打开依据**（§303 已实测 c2 只快 ~1.0s，低于噪声）；
* 要打开它，必须证明**生成物逐格一致**。

判据（预登记，动手前写死）
--------------------------
1. 先跑 `--base` 次**基线**（c2 关），得到「基线共识」：
   * **公式面**：所有公式单元格的 `(表, 坐标) → 公式文本`，基线之间必须完全一致
     （公式是确定性的；出现不一致 ⇒ 环境本身不稳，本轮判无效，不下结论）；
   * **值面**：只有**基线之间逐格相同**的单元格才进「稳定集」——`=RAND()`、
     实时天气这类天然 volatile 的格子自动被排除（本仓红线：端到端数值不能当判据）。
2. 再跑 `--on` 次 c2 开，每轮都必须与基线共识**逐格相同**（公式面全量 + 值面稳定集）。
   任何一格不同 ⇒ 判 `VIOLATION`，并打印差异清单（有上限）。
3. 指纹为空 / 基线自身不等 ⇒ 判**测量无效**（不是"无差异"）。这三条分开报，绝不合并。

用法
----
::

    py -3 tools/_probe_c2_equivalence.py --base 3 --on 3       # 正式取证（独占 WPS）
    py -3 tools/_probe_c2_equivalence.py --selftest            # 纯内存判别力自检

退出码：``0`` = 等价（无差异且有样本）；``1`` = 有差异 / 测量无效；``2`` = 显式 SKIP（夹具不在场）。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
DAILY = os.path.join(_ROOT, "data", "_uat_user", "日报表.xlsm")
MACRO = "一键合并执行"

#: 打印差异清单的上限（多了会淹掉结论，但**计数**始终是全量）。
DIFF_SHOW = 12


def snapshot(path: str) -> dict[str, dict[tuple, str]]:
    """读一份产物，返回 `{"formula": {...}, "value": {...}}` 两个面的逐格快照。

    * `formula`：`data_only=False` 读出的、以 `=` 开头的单元格文本（确定性面）；
    * `value`：`data_only=True` 读出的缓存值，**且只取非公式格**——公式格的值会随
      重算漂移（`=RAND()`），放进来只会制造假差异。
    """
    from openpyxl import load_workbook

    formula: dict[tuple, str] = {}
    value: dict[tuple, str] = {}
    wb_f = load_workbook(path, data_only=False, read_only=True)
    try:
        for ws in wb_f.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    if isinstance(v, str) and v.startswith("="):
                        formula[(ws.title, cell.coordinate)] = v
    finally:
        wb_f.close()
    wb_v = load_workbook(path, data_only=True, read_only=True)
    try:
        for ws in wb_v.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    if v is None:
                        continue
                    coord = (ws.title, cell.coordinate)
                    if coord in formula:
                        continue          # 公式格的缓存值不参与（volatile）
                    value[coord] = repr(v)
    finally:
        wb_v.close()
    return {"formula": formula, "value": value}


def baseline_consensus(snaps: list[dict[str, dict[tuple, str]]]) -> tuple[dict, list[str]]:
    """把多份基线快照折成共识：公式面必须全同，值面只留「基线之间也相同」的格。

    :return: `({"formula": {...}, "value": {...}}, problems)`；problems 非空 = 基线自身不稳。
    """
    problems: list[str] = []
    if not snaps:
        return {"formula": {}, "value": {}}, ["没有基线样本"]
    first_f = snaps[0]["formula"]
    for i, s in enumerate(snaps[1:], 2):
        if s["formula"] != first_f:
            only_a = set(first_f) - set(s["formula"])
            only_b = set(s["formula"]) - set(first_f)
            changed = [k for k in set(first_f) & set(s["formula"]) if first_f[k] != s["formula"][k]]
            problems.append("基线 %d 的公式面与基线 1 不同：多 %d 格 / 少 %d 格 / 改了 %d 格"
                            % (i, len(only_a) + len(only_b), len(only_b), len(changed)))
    # 值面稳定集：所有基线都出现、且 repr 相同
    stable: dict[tuple, str] = {}
    keys = set(snaps[0]["value"])
    for s in snaps[1:]:
        keys &= set(s["value"])
    for k in keys:
        vals = {s["value"][k] for s in snaps}
        if len(vals) == 1:
            stable[k] = snaps[0]["value"][k]
    return {"formula": first_f, "value": stable}, problems


def compare(snap: dict[str, dict[tuple, str]], consensus: dict) -> list[str]:
    """拿一轮 c2 开的快照去比共识，返回差异清单（空 = 逐格相同）。"""
    diffs: list[str] = []
    got_f, want_f = snap["formula"], consensus["formula"]
    for k in sorted(set(want_f) - set(got_f)):
        diffs.append("公式缺失 %s!%s（基线有：%s）" % (k[0], k[1], want_f[k][:60]))
    for k in sorted(set(got_f) - set(want_f)):
        diffs.append("公式多出 %s!%s（c2 侧：%s）" % (k[0], k[1], got_f[k][:60]))
    for k in sorted(set(got_f) & set(want_f)):
        if got_f[k] != want_f[k]:
            diffs.append("公式变了 %s!%s：基线 %r ⇒ c2 %r" % (k[0], k[1], want_f[k][:60], got_f[k][:60]))
    for k, want in sorted(consensus["value"].items()):
        got = snap["value"].get(k, "<缺>")
        if got != want:
            diffs.append("稳定格变了 %s!%s：基线 %s ⇒ c2 %s" % (k[0], k[1], want[:40], got[:40]))
    return diffs


def _run_once(src: str, work: str, tag: str, enable: bool) -> dict[str, Any]:
    """跑一遍（全新夹具对副本 + 日表，走 c2 真实生效的开册段）⇒ 成果 + 快照。"""
    import _e2e_fixture as fx

    import monitor_tool.core.run_core as rc
    from monitor_tool.utils import perf_switches

    pair = fx.make_pair(src, DAILY, tag, work=os.path.join(work, tag), repoint=True)
    os.environ.pop(perf_switches.ENV_ALL, None)
    if enable:
        os.environ[perf_switches.ENV_OPTS] = "c2"
    else:
        os.environ.pop(perf_switches.ENV_OPTS, None)
    if perf_switches.on("c2") != enable:
        raise RuntimeError("开关未按预期切换：c2 期望 %s 实得 %s" % (enable, perf_switches.on("c2")))

    buf = io.StringIO()
    t0 = time.time()
    res = None
    err = None
    try:
        with contextlib.redirect_stdout(buf):
            res = rc.run_core(rc.RunConfig(
                template_path=pair.tpl, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=pair.daily, export_pdf=False,
                rounds=1, sleep_scale=0.5))
    except Exception as exc:  # 失败要留证据，不能当"这轮没跑"
        err = "%s: %s" % (type(exc).__name__, exc)
        res = getattr(exc, "run_result", None)
    wall = time.time() - t0
    out: dict[str, Any] = {
        "wall": wall, "error": err,
        "macro_ok": bool(getattr(res, "macro_ok", False)),
        "saved_ok": bool(getattr(res, "saved_ok", False)),
        "dates": len(getattr(res, "appended_dates", []) or []),
        "path": pair.tpl, "snap": None,
    }
    if not err and out["saved_ok"]:
        try:
            out["snap"] = snapshot(pair.tpl)
        except Exception as exc:  # 读不回来 = 本轮无证据
            out["error"] = "快照失败 %s: %s" % (type(exc).__name__, exc)
    return out


def selftest() -> int:
    """纯内存判别力：同 / 公式变动 / 稳定格变动 / volatile 变动不算差异 / 空样本不算通过。"""
    def snap(f: dict, v: dict) -> dict:
        return {"formula": dict(f), "value": dict(v)}

    base = [snap({("S", "A1"): "=B1+1"}, {("S", "C1"): "3", ("S", "D1"): "1"}),
            snap({("S", "A1"): "=B1+1"}, {("S", "C1"): "3", ("S", "D1"): "2"})]
    cons, problems = baseline_consensus(base)
    assert problems == [], problems
    assert cons["formula"] == {("S", "A1"): "=B1+1"}, cons
    # 值面：D1 在基线间不同（volatile）⇒ 不进稳定集；C1 进
    assert cons["value"] == {("S", "C1"): "3"}, cons

    # ① 完全一致 ⇒ 0 差异
    assert compare(snap({("S", "A1"): "=B1+1"}, {("S", "C1"): "3", ("S", "D1"): "99"}), cons) == []
    # ② volatile 变化不算差异（上面 D1 就是），但稳定格变了必须抓到
    assert compare(snap({("S", "A1"): "=B1+1"}, {("S", "C1"): "4"}), cons)
    # ③ 公式变了 / 少了 / 多出，三种形状各一条
    assert compare(snap({("S", "A1"): "=B1+2"}, {("S", "C1"): "3"}), cons)
    assert compare(snap({}, {("S", "C1"): "3"}), cons)
    assert compare(snap({("S", "A1"): "=B1+1", ("S", "Z9"): "=1"}, {("S", "C1"): "3"}), cons)
    # ④ 基线自身不稳 ⇒ 必须报问题（否则波动会被当成 c2 的差异）
    _cons_bad, probs = baseline_consensus([snap({("S", "A1"): "=1"}, {}), snap({("S", "A1"): "=2"}, {})])
    assert probs, probs
    # ⑤ 空样本 ⇒ 无共识、有问题（不可读成"无差异"）
    empty, probs2 = baseline_consensus([])
    assert probs2 and empty["formula"] == {}
    print("selftest OK：① 同 ② 稳定格变 ③ 公式变/缺/多 ④ 基线不稳 ⑤ 空样本 —— 五格按预期")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="c2 等价性取证（生成物逐格指纹）")
    ap.add_argument("--base", type=int, default=3, help="基线轮数（c2 关，默认 3）")
    ap.add_argument("--on", type=int, default=3, help="c2 开轮数（默认 3）")
    ap.add_argument("--std", action="store_true", help="用标准模板而不是生产副本")
    ap.add_argument("--keep", action="store_true", help="保留临时工作副本")
    ap.add_argument("--selftest", action="store_true", help="纯内存判别力自检")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.base < 2:
        print("用法：--base 至少 2 轮（1 轮无法区分「稳定」与「只有一份」）", file=sys.stderr)
        return 1

    src = os.path.join(_ROOT, "data", "templates", "模板.xlsm") if args.std else PROD
    for p, what in ((src, "汇总表"), (DAILY, "日报表")):
        if not os.path.exists(p):
            print("  SKIP：%s不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是「等价」" % what,
                  file=sys.stderr)
            return 2

    work = tempfile.mkdtemp(prefix="c2equiv_")
    print("[c2-equiv] 夹具=%s ‖ 基线 %d 轮 ‖ c2 开 %d 轮 ‖ 工作目录=%s"
          % (os.path.basename(src), args.base, args.on, work))
    base: list[dict] = []
    on: list[dict] = []
    try:
        for i in range(args.base):
            r = _run_once(src, work, "base%d" % i, False)
            base.append(r)
            print("  基线 %d：%s · %ss%s" % (i + 1, "OK" if r["saved_ok"] and not r["error"] else "失败",
                                          "%.1f" % r["wall"],
                                          "" if not r["error"] else "  ❌ %s" % r["error"]))
        for i in range(args.on):
            r = _run_once(src, work, "on%d" % i, True)
            on.append(r)
            print("  c2 开 %d：%s · %ss%s" % (i + 1, "OK" if r["saved_ok"] and not r["error"] else "失败",
                                          "%.1f" % r["wall"],
                                          "" if not r["error"] else "  ❌ %s" % r["error"]))
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)

    bad = [r for r in base + on if r["error"] or not r["saved_ok"] or not r["snap"]]
    if bad:
        print("\n!! 测量无效（不读成「等价」）：%d 轮没有可用产物 —— %s"
              % (len(bad), bad[0]["error"] or "saved_ok=False"))
        return 1
    cons, problems = baseline_consensus([r["snap"] for r in base])
    if problems or not cons["formula"]:
        print("\n!! 测量无效（不读成「等价」）：%s" % ("；".join(problems) or "公式面为空（指纹没抓到东西）"))
        return 1

    total = 0
    print("\n[c2-equiv] 基线共识：公式 %d 格 ‖ 稳定值 %d 格（volatile 已按基线方差排除）"
          % (len(cons["formula"]), len(cons["value"])))
    for i, r in enumerate(on, 1):
        diffs = compare(r["snap"], cons)
        total += len(diffs)
        print("  c2 开 %d：差异 %d 处" % (i, len(diffs)))
        for d in diffs[:DIFF_SHOW]:
            print("     · " + d)
        if len(diffs) > DIFF_SHOW:
            print("     · ……（另有 %d 处未列出）" % (len(diffs) - DIFF_SHOW))
    if total:
        print("\n----- 结果：VIOLATION ⇒ c2 改变了生成物 %d 处，**不得打开**；先查是否版面未重排就执行了 "
              "Calculate（0.3 系数不够）-----" % total)
        return 1
    print("\n----- 结果：EQUIVALENT ⇒ %d 轮 c2 开 × 公式 %d 格 + 稳定值 %d 格 逐格相同 "
          "（volatile 已排除；耗时差异不作为依据）-----"
          % (len(on), len(cons["formula"]), len(cons["value"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
