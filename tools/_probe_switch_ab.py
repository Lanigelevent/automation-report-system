#!/usr/bin/env python
"""真机 A/B：**单个性能开关开/关**的配对测量（回答「这个优化到底快了多少」）。

为什么需要（§302 之后的性能待办）
----------------------------------
§300 把 B/C 档优化做成 `MONITOR_PERF_OPTS` 开关、**全部默认关**，约定「等真机
A/B 逐条打开」。但 `tools/_measure_perf.py` 只有 `startup` 子命令，`report` 也只比
**两侧中位数**——计划要求的「**5 对配对差值全部同号** + 降幅中位数 ≥ 批内极差的
**2 倍**」没有任何执行体。没有它，任何"优化有效"都只能靠推理。

测什么
------
同一份夹具（生产汇总表副本）上，同一代码、同一 `run_core` 配置，**只切换一个
环境变量开关**，成对交替跑 N 轮；首轮先跑一趟**预热并丢弃**（WPS 冷启动会多 2s
上下，计入会污染第 1 对），配对顺序逐对交替（关→开 / 开→关）以抵消线性漂移：

    warm-up（丢弃）→ for i in 1..N: 关（off_i） ⇄ 开（on_i）

每轮用**全新副本**（宏每次追加的期数相同 ⇒ 可比；`RAND()` 不可复现 ⇒ 只比结构与耗时，
不比数值）。记录：墙钟、`【单趟】耗时` 的追加/刷新/导出/合计，以及 `RunResult` 的
**结构签名**（`macro_ok` / `saved_ok` / 追加日期数 / 抽样计划格数 / PDF 份数），
任一签名不一致或任一轮失败 ⇒ **判测量无效**（rc=1），不看耗时。

判据（写死在本文件，避免"看哪个数顺眼用哪个"）
----------------------------------------------
① **5 对配对差值全部同号**（改善方向一致）；
② **降幅中位数 ≥ 批内极差 × 2**（极差 = **两臂各自** max−min 取大者；不能用两侧合并——
   合并会把两臂之间的降幅本身算进极差，降幅越大门槛越高，判据永远不成立）。
两条都满足才打印「证据成立」；任一对反向且 >1s ⇒ 「不确定」。
⚠ 本工具**只测量、不改默认值、不改任何产品代码**——把开关打开是另一个决策
（还要过产物等价与发版重建）。

**不能**用本工具判定的开关
--------------------------
* `b3` / `b5`：`perf_switches.KEYS` 里有登记，但**全仓零调用点**（§302 实测）⇒
  打开也不会有任何效果；本工具显式拒绝，避免读出"无差异 ⇒ 优化没用"的假结论。
* `c3`：改的是 PDF 轮询/稳定判据，必须走带日报表的 PDF 导出路径 ⇒ 必须显式加
  `--pdf`（用 `_e2e_fixture.make_pair(repoint=True)` 造链接兼容夹具对，`export_pdf=True`）；
  不加 `--pdf` 时显式拒绝，避免在"没有 PDF 的路径"上测出"无差异"。
* `c2`：实现是 `sleep × 0.3`，**等价性未在生产大模板上验证**（计划 §6 明写
  「不得拿 sleep_scale=0.3 当依据」）⇒ 本工具可以测出它快多少，但**不得**据此
  判"可以打开"；结论只作参考，必须另补等价证据。

跑法（需真机 WPS，机器须空闲；每轮约 20~40 秒）::

    web/backend/.venv/Scripts/python.exe tools/_probe_switch_ab.py --key c1 --repeat 5
    web/backend/.venv/Scripts/python.exe tools/_probe_switch_ab.py --key c4 --repeat 5
    web/backend/.venv/Scripts/python.exe tools/_probe_switch_ab.py --key c3 --repeat 5 --pdf
    web/backend/.venv/Scripts/python.exe tools/_probe_switch_ab.py --key c1 --repeat 2 --std
    web/backend/.venv/Scripts/python.exe tools/_probe_switch_ab.py --selftest

退出码：0 = 测量完成（结论在输出里）；1 = 测量无效（某轮失败/签名不一致）；
        2 = 环境或范围不具备（显式 SKIP，**不是**通过）。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
DAILY = os.path.join(_ROOT, "data", "_uat_user", "日报表.xlsm")
STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
MACRO = "一键合并执行"

_RE_PHASE = re.compile(
    r"【单趟】耗时：追加\s*([\d.]+)s\s*\|\s*刷新\s*([\d.]+)s\s*\|\s*导出\s*([\d.]+)s\s*\|\s*合计\s*([\d.]+)s")

#: 本工具能测的开关（有真实调用点、且不依赖日报表/PDF）。
MEASURABLE = ("b2", "c1", "c2", "c4", "c3")
#: 明确拒绝的开关 → 理由（打印给维护者，不当成"无差异"）。
REFUSED = {
    "b3": "KEYS 里有登记，但全仓零调用点（§302 实测）⇒ 打开无效果，测了会得出假结论",
    "b5": "KEYS 里有登记，但全仓零调用点（§302 实测）⇒ 打开无效果，测了会得出假结论",
}


def _wps_idle() -> bool:
    """WPS 是否空闲（复用既有探针，不另写一套占用判定）。"""
    try:
        r = subprocess.run([sys.executable, "-X", "utf8",
                            os.path.join(_HERE, "_verify_wps_idle.py")],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, check=False)
        return r.returncode == 0 and "EXECUTED" in (r.stdout or "")
    except Exception:
        return False


def _run_once(src: str, work: str, tag: str, key: str, enable: bool,
              pdf: bool = False) -> dict:
    """跑一遍（全新副本）⇒ 耗时 + 结构签名。异常也如实带回，不吞成"成功"。"""
    import monitor_tool.core.run_core as rc
    from monitor_tool.utils import perf_switches

    daily = None
    pdf_path = None
    if pdf:
        import _e2e_fixture as fx
        pair = fx.make_pair(src, DAILY, tag, work=os.path.join(work, tag), repoint=True)
        copy = pair.tpl
        daily = pair.daily
        pdf_path = os.path.join(work, "%s_%s.pdf" % (tag, key))
    else:
        copy = os.path.join(work, "%s_%s.xlsm" % (tag, os.path.basename(src)))
        shutil.copy2(src, copy)

    os.environ.pop(perf_switches.ENV_ALL, None)
    if enable:
        os.environ[perf_switches.ENV_OPTS] = key
    else:
        os.environ.pop(perf_switches.ENV_OPTS, None)
    # 环境是否真的生效：拿不准就当场判红，别把"没切过去"读成"没差异"。
    got = perf_switches.on(key)
    if got != enable:
        raise RuntimeError("开关未按预期切换：%s 期望 %s 实得 %s" % (key, enable, got))

    buf = io.StringIO()
    t0 = time.time()
    res = None
    err = None
    try:
        with contextlib.redirect_stdout(buf):
            res = rc.run_core(rc.RunConfig(
                template_path=copy, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=daily if pdf else None, export_pdf=bool(pdf),
                pdf_path=pdf_path, pdf_append_date=False, pdf_mode="com",
                rounds=1, sleep_scale=0.5))
    except Exception as exc:  # 失败要留证据，不能当"这轮没跑"
        err = "%s: %s" % (type(exc).__name__, exc)
        res = getattr(exc, "run_result", None)
    wall = time.time() - t0

    text = buf.getvalue()
    out = {
        "wall": wall,
        "append": None, "refresh": None, "export": None, "total": None,
        "error": err,
        "macro_ok": bool(getattr(res, "macro_ok", False)),
        "saved_ok": bool(getattr(res, "saved_ok", False)),
        "rounds_done": int(getattr(res, "rounds_done", 0) or 0),
        "dates": len(getattr(res, "appended_dates", []) or []),
        "plan_cells": len(getattr(res, "sampling_plan", []) or []),
        "pdf": len(getattr(res, "pdf_files", []) or []),
        "stop_reason": getattr(res, "stop_reason", None),
        "fatal_err": getattr(res, "fatal_err", None),
    }
    m = _RE_PHASE.search(text)
    if m:
        out["append"] = float(m.group(1))
        out["refresh"] = float(m.group(2))
        out["export"] = float(m.group(3))
        out["total"] = float(m.group(4))
    out["ok"] = (err is None and out["macro_ok"] and out["saved_ok"]
                 and out["total"] is not None)
    return out


def _outliers(runs: list[dict], factor: float = 3.0) -> list[str]:
    """臂内离群轮：某轮 ``total`` 超过该臂中位数的 ``factor`` 倍 ⇒ 本批不可信。

    实测（§302）：偶发一轮「追加」从 ~4s 跳到 27s（同一夹具、同一代码），会把批内
    极差撑到 25s，让任何判据都不可能成立。把它读成「优化没效果」是**用环境抖动
    冒充结论**；正确处置是判本批无效、重跑。
    """
    med = statistics.median([r["total"] for r in runs if r.get("total")]) if any(
        r.get("total") for r in runs) else 0.0
    if med <= 0:
        return ["该臂没有可用样本"]
    return ["合计 %.1fs 是该臂中位数 %.1fs 的 %.1f 倍（疑似 WPS 抖动）"
            % (r["total"], med, r["total"] / med)
            for r in runs if r.get("total") and r["total"] > factor * med]


def _signature(run: dict) -> tuple:
    """结构签名：只放**必须两臂一致**的字段（数值不比，RAND 不可复现）。"""
    return (run["rounds_done"], run["dates"], run["plan_cells"], run["pdf"])


def _verdict(off: list[dict], on: list[dict], metric: str) -> dict:
    """配对统计：同号 + 降幅中位数 vs 2×批内极差（两臂各自极差取大者）。"""
    pairs = [(a[metric], b[metric]) for a, b in zip(off, on)
             if a.get(metric) is not None and b.get(metric) is not None]
    if not pairs:
        return {"n": 0}
    deltas = [b - a for a, b in pairs]            # 负 = 开更快
    improved = [-d for d in deltas]               # 正 = 降幅
    # ⚠ 「批内极差」= **两臂各自**的 max−min 取大者，不是两侧合并。
    #   合并算会把"两臂之间的降幅"本身算进极差 ⇒ 降幅越大、门槛越高 ⇒ 判据永远不成立
    #   （§303 自检抓到：合成数据 on 恒比 off 快 2s，合并口径下 2.0 < 2×2.3 反而判不通过）。
    arms = ([a for a, _ in pairs], [b for _, b in pairs])
    batch_range = max(max(v) - min(v) for v in arms)
    same_sign = all(d <= 0 for d in deltas) or all(d >= 0 for d in deltas)
    med = statistics.median(improved)
    return {
        "n": len(pairs),
        "deltas": deltas,
        "same_sign": same_sign,
        "median_improve": med,
        "range": batch_range,
        "passes": same_sign and med > 0 and med >= 2 * batch_range,
        "reverse_gt_1s": any(d > 1.0 for d in deltas),
    }


def selftest() -> int:
    """纯内存判别力自检：判据该成立的成立、该拒绝的拒绝（不碰 WPS、不读夹具）。

    四格：① 同号且降幅 ≥2×极差 ⇒ passes；② 同号但降幅 <2×极差 ⇒ 不 passes；
    ③ 反向且 >1s ⇒ reverse 标记；④ 离群轮（>3× 中位）必须被识别。
    """
    def mk(vals: list[float]) -> list[dict]:
        return [{"total": v, "refresh": v * 0.5, "wall": v * 2.0} for v in vals]

    good_off = mk([10.0, 10.1, 9.9, 10.2, 10.0])
    good_on = mk([8.0, 8.1, 7.9, 8.2, 8.0])
    v = _verdict(good_off, good_on, "total")
    assert v["passes"] and v["same_sign"] and v["median_improve"] >= 2 * v["range"], v

    weak_off = mk([10.0, 11.0, 9.0, 10.5, 9.5])
    weak_on = mk([9.8, 10.8, 8.8, 10.3, 9.3])
    v2 = _verdict(weak_off, weak_on, "total")
    assert v2["same_sign"] and not v2["passes"], v2

    rev_off = mk([10.0, 10.0, 10.0, 10.0, 10.0])
    rev_on = mk([9.0, 9.0, 11.5, 9.0, 9.0])
    assert _verdict(rev_off, rev_on, "total")["reverse_gt_1s"]

    assert _outliers([{"total": 8.0}] * 4 + [{"total": 27.0}])
    assert not _outliers([{"total": 8.0}, {"total": 8.5}])
    print("selftest OK：4/4 格（通过 / 不通过 / 反向 / 离群）均按预期判定")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="单个性能开关的真机配对 A/B（只测量、不改默认值）")
    ap.add_argument("--key", default="", help="开关名：%s" % ",".join(MEASURABLE))
    ap.add_argument("--selftest", action="store_true", help="纯内存判别力自检（不碰 WPS）")
    ap.add_argument("--repeat", type=int, default=5, help="配对数（默认 5）")
    ap.add_argument("--std", action="store_true", help="用标准模板（慢，仅粗测）")
    ap.add_argument("--keep", action="store_true", help="保留临时工作副本（排障用）")
    ap.add_argument("--pdf", action="store_true",
                    help="带日报表走 PDF 导出路径（c3 必填；用链接兼容夹具对）")
    ap.add_argument("--allow-busy", action="store_true",
                    help="WPS 被占用时仍跑（默认拒绝：并发驱动会让两臂都不可信）")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()

    key = args.key.strip().lower()
    if not key:
        print("  SKIP：必须给 --key（或 --selftest）")
        return 2
    if key in REFUSED:
        print("  SKIP：%s 不可用本工具判定 —— %s" % (key, REFUSED[key]))
        return 2
    if key not in MEASURABLE:
        print("  SKIP：开关 %r 不在可测清单 %r 内（不是『无差异』）" % (key, MEASURABLE))
        return 2

    if key == "c3" and not args.pdf:
        print("  SKIP：c3 改的是 PDF 轮询/稳定判据 ⇒ 必须加 --pdf（否则测的是没有 PDF 的路径）")
        return 2
    if args.pdf and not os.path.exists(DAILY):
        print("  SKIP：日报表不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2

    src = STD if args.std else PROD
    if not os.path.exists(src):
        print("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2
    try:
        import win32com.client  # noqa: F401
    except Exception as exc:
        print("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2
    if not args.allow_busy and not _wps_idle():
        print("  SKIP：WPS 非空闲（并发驱动会让两臂都不可信）—— 先清场再来；不是『通过』")
        return 2

    n = max(1, args.repeat)
    work = tempfile.mkdtemp(prefix="_switch_ab_")
    off_runs: list[dict] = []
    on_runs: list[dict] = []
    invalid: list[str] = []
    print("=== 开关 %s 的真机配对 A/B：%d 对（夹具 %s）===" % (
        key, n, os.path.basename(src)))
    try:
        # 预热一趟并丢弃：首轮含 WPS 冷启动（实测可比正式轮多 2s 上下）⇒ 计入会污染第 1 对。
        warm = _run_once(src, work, "warmup", key, False, pdf=args.pdf)
        print("  预热（丢弃）：合计 %ss · 墙钟 %.1fs%s"
              % (warm["total"], warm["wall"], "" if warm["ok"] else "  ❌ %s" % (warm["error"] or "失败")))
        if not warm["ok"]:
            invalid.append("预热轮失败：环境不可测")
        for i in range(n):
            # 交替顺序：偶数对 关→开、奇数对 开→关（两臂受同一线性漂移影响，差值仍按 开−关 算）
            order = ((False, off_runs, "关"), (True, on_runs, "开")) if i % 2 == 0 else \
                    ((True, on_runs, "开"), (False, off_runs, "关"))
            for enable, bucket, label in order:
                r = _run_once(src, work, "%s%d" % ("on" if enable else "off", i), key, enable,
                              pdf=args.pdf)
                bucket.append(r)
                print("  第 %d 对 · 开关%s：追加 %ss · 刷新 %ss · 合计 %ss · 墙钟 %.1fs%s%s"
                      % (i + 1, label, r["append"], r["refresh"], r["total"], r["wall"],
                         " · PDF %d" % r["pdf"] if args.pdf else "",
                         "" if r["ok"] else "  ❌ %s" % (r["error"] or "签名不完整")))
        # 有效性：任一轮失败 / 两臂结构签名不同 ⇒ 测量无效，不看耗时
        for i, (a, b) in enumerate(zip(off_runs, on_runs), 1):
            if not a["ok"] or not b["ok"]:
                invalid.append("第 %d 对存在失败轮" % i)
            if _signature(a) != _signature(b):
                invalid.append("第 %d 对结构签名不同：关=%r / 开=%r"
                               % (i, _signature(a), _signature(b)))
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        else:
            print("  工作副本保留：%s" % work)
        from _wps_quiesce import quiesce_wps
        q = quiesce_wps(paths=None, timeout=60)
        print("  WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))

    # 离群轮先于统计判定：环境抖动下算出来的"差值"没有意义
    for label, runs in (("关", off_runs), ("开", on_runs)):
        for msg in _outliers(runs):
            invalid.append("开关%s臂出现离群轮：%s" % (label, msg))
    if invalid:
        print("\n!! 测量无效（不读成『无差异』）：")
        for msg in invalid:
            print("   - %s" % msg)
        print("   ⇒ 处置：清场后重跑本批；不要拿这批差值当结论。")
        return 1

    print("\n=== 配对差值（负 = 开关打开更快）===")
    any_pass = False
    for metric, name in (("refresh", "刷新段"), ("wall", "墙钟"), ("total", "run_core 合计")):
        v = _verdict(off_runs, on_runs, metric)
        if not v["n"]:
            continue
        print("  %s：" % name)
        print("    逐对 %s" % " / ".join("%+.2fs" % d for d in v["deltas"]))
        print("    同号=%s ‖ 降幅中位=%+.2fs ‖ 批内极差=%.2fs ‖ 判据(降幅≥2×极差)=%s"
              % (v["same_sign"], v["median_improve"], v["range"],
                 "成立" if v["passes"] else "不成立"))
        if v["passes"]:
            any_pass = True
        if v["reverse_gt_1s"]:
            print("    ⚠ 存在反向且 >1s 的配对 ⇒ 判『不确定』，不算通过")
    print("\n结论：%s" % ("至少一个指标满足两条判据（仍需产物等价证据才可改默认值）"
                          if any_pass else "未满足两条判据 ⇒ 不足以支撑打开该开关"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
