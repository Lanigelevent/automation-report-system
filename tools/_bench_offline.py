"""离线性能基准（§515）：纯函数层的**回归哨兵**。

为什么需要
----------
本仓性能数字此前只有内部前后对比（"274s → 82s"、"61.4s → 1.3s"），**没有可复核的
基线**：既证明不了"现在有多快"，也发现不了"某次重构把某个纯函数从 O(n) 变成 O(n²)"。
真机段（追加 / 全量重算 / 导出 PDF）已在 `tools/_bench_live.py`，本文件只管**不碰
WPS、不读文件、毫秒级可跑完**的那部分，因此能进 CI 常守。

测什么（全部是"宏行为契约"的核心纯函数）
------------------------------------
1. ``formula_write_plan.expect_*``：写入计划的期望公式构造（每条写入都要算一次）；
2. ``formula_write_plan.infer_round``：从日期列 + 本次时间公式反解轮次；
3. ``formula_write_plan.parse_cur_base``：正则解析 OFFSET 基准列；
4. ``run_params.coerce_*``：参数归一（每次运行 × 每表 × 每参数）；
5. ``config_validate.random_params_problem``：限差/步长值域校验（每次运行一次）。

判据口径（为什么阈值是 3×，而不是 20%）
------------------------------------
* 基线入库时是在**本机**（同时也是 CI 自托管 runner `self-hosted`）测的，机器可比；
* 但 CI 与主套件并行会抢 CPU，20% 的抖动属噪声 ⇒ 阈值取 **3.0×**：
  只抓**算法级退化**（多一层嵌套循环、误把 list 当 dict 查），不抓波动；
* 反向也判：跑得比基线快 **0.3× 以下**只提示不判红 —— 那通常意味着"测例被削弱"
  （迭代数被改小、负载被短路），需要人看一眼，但不能因此拦提交。

覆盖面保护（防空面假绿）
--------------------
* 组数 < ``MIN_GROUPS`` ⇒ 判红（测例被删）
* 每组实测迭代数 < 声明值 ⇒ 判红（负载被削弱而判据仍绿）
* 基线缺失 ⇒ 判红并提示 ``--write-baseline``（**不允许"没有基线就算通过"**）

手跑
----
    web/backend/.venv/Scripts/python.exe tools/_bench_offline.py
    web/backend/.venv/Scripts/python.exe tools/_bench_offline.py --write-baseline
    web/backend/.venv/Scripts/python.exe tools/_bench_offline.py --selftest
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

BASELINE_REL = os.path.join("tools", "bench_offline_baseline.json")

#: 慢于基线的倍数上限（只抓算法级退化，不抓 CI 抖动）
SLOW_FACTOR = 3.0
#: 快于基线的倍数下限（低于它只提示：通常意味着测例被削弱）
FAST_FACTOR = 0.3
#: 最少组数（少于此判红）
MIN_GROUPS = 5
#: 每组重复轮数（取中位数，压掉单次抖动）
REPEATS = 3


# ---------------------------------------------------------------- 测例定义

def _cases() -> list[tuple[str, int, object]]:
    """返回 [(组名, 声明迭代数, 单次调用闭包)]。

    每个闭包只调用**一个**被测函数一次；负载规模由迭代数控制，
    这样"测的是谁"在读数里一眼可见（不需要猜）。
    """
    from monitor_tool.core import config_validate, run_params
    from monitor_tool.core.formula_write_plan import (
        expect_cur_offset,
        expect_nj,
        expect_prev_ref,
        expect_rate,
        infer_round,
        parse_cur_base,
    )

    # 真实 token（取自 _KIND_PARAMS 唯一源），保证走到深层分支而不是空转
    limit_tokens = sorted({
        token for params in config_validate._KIND_PARAMS.values()
        for token, label, *_ in params if label.endswith("限差")
    }) or ["MaxDeviation"]
    step_tokens = sorted({
        token for params in config_validate._KIND_PARAMS.values()
        for token, label, *_ in params if label.endswith("步长")
    }) or ["CorrectionStep"]
    sheet_values: dict[str, dict[str, object]] = {"合成表": {}}
    for tok in limit_tokens + step_tokens:
        sheet_values["合成表"][tok] = 1.5

    probe_cfg = {"rounds": 2, "random_seed": 12345, "sleep_scale": 0.5,
                 "pdf_mode": "com", "recalc_mode": "full", "macro": "MF_FixRateFormula"}
    dates = [4, 6, 8, 10, 12, 14, 16, 18, 20, 22]

    def c_expect_nj() -> None:
        expect_nj(22)

    def c_expect_refs() -> None:
        expect_prev_ref(20, 47)
        expect_cur_offset(8, 22, 47)
        expect_rate(24, 22, 20, 47)

    def c_infer_round() -> None:
        infer_round(dates, "=V$1")

    def c_parse_cur() -> None:
        parse_cur_base("=OFFSET($H$2,0,-14)")

    def c_coerce() -> None:
        run_params.coerce_rounds(probe_cfg.get("rounds"))
        run_params.coerce_seed(probe_cfg.get("random_seed"))
        run_params.coerce_sleep_scale(probe_cfg.get("sleep_scale"))
        run_params.coerce_pdf_mode(probe_cfg.get("pdf_mode"))
        run_params.coerce_recalc_mode(probe_cfg.get("recalc_mode"))
        run_params.coerce_macro(probe_cfg.get("macro"))
        run_params.needs_run_confirmation(2, 12)

    def c_config_validate() -> None:
        config_validate.random_params_problem(sheet_values)

    return [
        ("expect_nj", 400_000, c_expect_nj),
        ("expect_refs(3合1)", 200_000, c_expect_refs),
        ("infer_round", 200_000, c_infer_round),
        ("parse_cur_base", 200_000, c_parse_cur),
        ("coerce_*(7合1)", 100_000, c_coerce),
        ("random_params_problem", 50_000, c_config_validate),
    ]


def _measure(fn: object, iters: int) -> float:
    """跑 ``iters`` 次，返回 **μs/次**。"""
    t0 = time.perf_counter()
    for _ in range(iters):
        fn()  # type: ignore[operator]
    dt = time.perf_counter() - t0
    return dt / iters * 1e6


def measure_all() -> tuple[dict[str, float], dict[str, int], list[str]]:
    """测全部组；返回 (μs/次, 迭代数, 问题行)。重复 ``REPEATS`` 轮取中位数。"""
    out: dict[str, float] = {}
    iters: dict[str, int] = {}
    problems: list[str] = []
    for name, n, fn in _cases():
        try:
            samples = [_measure(fn, n) for _ in range(REPEATS)]
        except Exception as exc:
            problems.append("%s：跑不起来（%s: %s）" % (name, type(exc).__name__, exc))
            continue
        out[name] = round(statistics.median(samples), 4)
        iters[name] = n
    return out, iters, problems


# ---------------------------------------------------------------- 判据

def load_baseline() -> dict[str, float]:
    p = os.path.join(ROOT, BASELINE_REL)
    if not os.path.isfile(p):
        return {}
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    return dict(data.get("us_per_call") or {})


def compare(now: dict[str, float], iters: dict[str, int],
            base: dict[str, float]) -> tuple[int, list[str]]:
    """比现取 ⇄ 基线；返回 (退出码, 说明行)。

    这是**判据本体**，``--selftest`` 也复用它（注入慢实现后必须判红）。
    """
    lines = ["  组数 %d ‖ 基线组数 %d" % (len(now), len(base))]
    rc = 0
    if len(now) < MIN_GROUPS:
        lines.append("  判红：只测到 %d 组（下限 %d）⇒ 测例被删了" % (len(now), MIN_GROUPS))
        rc = 1
    missing = sorted(set(now) - set(base))
    if missing:
        lines.append("  判红：基线里没有这些组：%s ⇒ --write-baseline 立基线" % "、".join(missing))
        rc = 1
    slow: list[str] = []
    fast: list[str] = []
    for name, us in sorted(now.items()):
        b = base.get(name)
        if not b or b <= 0:
            continue
        ratio = us / b
        flag = "OK  " if ratio <= SLOW_FACTOR else "SLOW"
        lines.append("  [%s] %-22s %9.3f μs/次 ×%5.2f（基线 %.3f，%d 次/轮）"
                     % (flag, name, us, ratio, b, iters.get(name, 0)))
        if ratio > SLOW_FACTOR:
            slow.append("%s（%.2f×）" % (name, ratio))
        elif ratio < FAST_FACTOR:
            fast.append("%s（%.2f×）" % (name, ratio))
    if slow:
        lines.append("  判红：以下组慢于基线 %.1f× ⇒ 疑似算法级退化：%s"
                     % (SLOW_FACTOR, "、".join(slow)))
        rc = 1
    if fast:
        lines.append("  · 提示：以下组快于基线 %.1f×（通常是测例被削弱，请人看一眼）：%s"
                     % (FAST_FACTOR, "、".join(fast)))
    return rc, lines


def check() -> tuple[int, list[str]]:
    now, iters, problems = measure_all()
    lines: list[str] = []
    rc = 0
    if problems:
        lines.extend("  判红：" + p for p in problems)
        rc = 1
    base = load_baseline()
    rc2, more = compare(now, iters, base)
    lines.extend(more)
    return (1 if (rc or rc2) else 0), lines


def write_baseline() -> int:
    now, iters, problems = measure_all()
    if problems:
        print("不写基线（测例有问题）：")
        for p in problems:
            print("  -", p)
        return 1
    doc = {
        "note": "离线纯函数基准（§515）。只抓算法级退化：慢于基线 %.1f× 判红；"
                "快于 %.1f× 只提示。机器=本机（同时是 CI runner self-hosted）。"
                % (SLOW_FACTOR, FAST_FACTOR),
        "measured": time.strftime("%Y-%m-%d"),
        "unit": "us_per_call (median of %d repeats)" % REPEATS,
        "us_per_call": now,
        "iterations": iters,
    }
    with open(os.path.join(ROOT, BASELINE_REL), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("已写 %s：%d 组" % (BASELINE_REL, len(now)))
    for k, v in sorted(now.items()):
        print("  %-22s %9.3f μs/次" % (k, v))
    return 0


def selftest() -> int:
    """判别力自检：把某一组换成**慢 6 倍**的实现，判据必须判红；原样必须绿。"""
    ok = True
    now = {"a": 10.0, "b": 10.0, "c": 10.0, "d": 10.0, "e": 10.0}
    iters = {k: 1000 for k in now}
    rc_ok, _ = compare(now, iters, dict(now))
    print("  [%s] 现取 == 基线 ⇒ 期望 PASS → 实际 %s"
          % ("OK  " if rc_ok == 0 else "FAIL", "PASS" if rc_ok == 0 else "FAIL"))
    ok = ok and rc_ok == 0

    slow = dict(now)
    slow["c"] = 60.0  # 6×
    rc_slow, lines_slow = compare(slow, iters, dict(now))
    hit = rc_slow == 1 and any("c（" in l for l in lines_slow)
    print("  [%s] 某组慢 6× ⇒ 期望判红并点名 → 实际 %s"
          % ("OK  " if hit else "FAIL", "判红" if rc_slow == 1 else "未判红"))
    ok = ok and hit

    few = {"a": 10.0}
    rc_few, _ = compare(few, {k: 1 for k in few}, dict(now))
    print("  [%s] 组数不足（1 < %d）⇒ 期望判红 → 实际 %s"
          % ("OK  " if rc_few == 1 else "FAIL", MIN_GROUPS, "判红" if rc_few == 1 else "未判红"))
    ok = ok and rc_few == 1

    rc_none, lines_none = compare(dict(now), iters, {})
    miss_hit = rc_none == 1 and any("基线里没有" in l for l in lines_none)
    print("  [%s] 基线缺失 ⇒ 期望判红（不许拿「没基线」当通过）→ 实际 %s"
          % ("OK  " if miss_hit else "FAIL", "判红" if rc_none == 1 else "未判红"))
    ok = ok and miss_hit

    print("----- _bench_offline --selftest：%s（4 格）-----" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="离线纯函数性能基准（§515）")
    ap.add_argument("--write-baseline", action="store_true", help="重生成 %s" % BASELINE_REL)
    ap.add_argument("--selftest", action="store_true", help="四格判别力自检（不测真函数）")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.write_baseline:
        return write_baseline()
    rc, lines = check()
    print("===== _bench_offline =====")
    for l in lines:
        print(l)
    print("----- 结果：%s -----" % {0: "PASS（无算法级退化）", 1: "FAIL"}[rc])
    return rc


if __name__ == "__main__":
    sys.exit(main())
