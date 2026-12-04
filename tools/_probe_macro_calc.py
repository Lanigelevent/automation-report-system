#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真机探针：**整块写 vs 逐格写，在 AUTO / MANUAL 两种计算模式下的宏耗时对照**。

问题（2026-10-21 批次 12）
--------------------------
宏侧整块化（``[FIXRATE-VEC-V1]``）在 **T1 MANUAL 模式**下实测 −33%（27.7s→18.4s），
但同批次里 **AUTO 计算模式**的路径出现了「宏耗时 5 倍（27.5s）+ 随后 WPS 崩溃」
（``RPC 服务器不可用``）⇒ 怀疑：**auto-calc 开着时，整块写会引发重算风暴**
（逐格写把重算摊开，整块写一次性触发 ⇒ 更慢，甚至把 WPS 冲崩）。

本探针做**受控 A/B**（同一夹具、同一宏、只换"整块写/逐格写"与"计算模式"）：

  变体 A：当前模板（**已整块化**）
  变体 B：改前模板（**逐格写**）—— 由备份还原（``repair_macro`` 改前自动备份）
  模式 M：T1 开启 ⇒ 宏期 **MANUAL**（`T1_MACRO_MANUAL_ENABLED=True`）
  模式 C：T1 关闭 ⇒ 宏期 **AUTO**

跑法（需真机 WPS，机器须空闲；每格 N 遍取中位数，约 10~20 分钟）::

    web/backend/.venv/Scripts/python.exe tools/_probe_macro_calc.py
    web/backend/.venv/Scripts/python.exe tools/_probe_macro_calc.py --repeat 1

退出码：0 = 观测完成（**结论在输出里**）；2 = 环境不具备（显式 SKIP）。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import shutil
import statistics
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
#: 整块化**之前**的模板备份（``repair_macro`` 改前自动备份；按 mtime 取最新）
BACKUP_DIR = os.path.join(_ROOT, "data", "templates", "backups")
MACRO = "一键合并执行"
_RE_PHASE = re.compile(r"追加\s*([\d.]+)s")


def _latest_backup() -> str | None:
    """取"整块化之前"的模板备份（备份文件名带时间戳 ⇒ 取最新那个）。"""
    if not os.path.isdir(BACKUP_DIR):
        return None
    cands = [os.path.join(BACKUP_DIR, f) for f in os.listdir(BACKUP_DIR)
              if f.endswith(".xlsm")]
    if not cands:
        return None
    return max(cands, key=os.path.getmtime)


def _run_once(path: str, t1: bool) -> tuple[bool, float | None]:
    """跑一遍单趟（rounds=1），返回 (是否成功, 追加阶段耗时秒)。"""
    import monitor_tool.core.run_core as rc

    buf = io.StringIO()
    ok = False
    old = rc.T1_MACRO_MANUAL_ENABLED
    try:
        rc.T1_MACRO_MANUAL_ENABLED = t1
        with contextlib.redirect_stdout(buf):
            res = rc.run_core(rc.RunConfig(
                template_path=path, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=None, export_pdf=False, pdf_append_date=False,
                rounds=1, sleep_scale=0.5))
        ok = bool(getattr(res, "macro_ok", False)) and bool(getattr(res, "saved_ok", False))
    except Exception as exc:  # noqa: BLE001 - 失败要留痕，不崩
        buf.write("\n! run_core 异常：%r\n" % (exc,))
    finally:
        rc.T1_MACRO_MANUAL_ENABLED = old
    m = _RE_PHASE.search(buf.getvalue())
    return ok, (float(m.group(1)) if m else None)


def _median(xs):
    vals = [x for x in xs if x is not None]
    return statistics.median(vals) if vals else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="整块写 vs 逐格写 × AUTO/MANUAL 的宏耗时对照")
    ap.add_argument("--repeat", type=int, default=3, help="每格跑几遍（默认 3）")
    args = ap.parse_args(argv)

    if not os.path.exists(STD):
        print("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2
    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    backup = _latest_backup()
    if not backup:
        print("  SKIP：找不到改前模板备份（%s）⇒ 无法做『逐格写』对照 —— 显式跳过" % BACKUP_DIR)
        return 2

    work = tempfile.mkdtemp(prefix="_macro_calc_")
    results: dict[tuple[str, str], list] = {}
    failures: list[str] = []
    try:
        variants = (("整块写(当前模板)", STD), ("逐格写(改前备份)", backup))
        modes = (("MANUAL(T1开)", True), ("AUTO(T1关)", False))
        for vname, vsrc in variants:
            for mname, t1 in modes:
                times: list[float | None] = []
                oks: list[bool] = []
                for i in range(max(1, args.repeat)):
                    copy = os.path.join(work, "v_%s_%s_%d.xlsm"
                                       % (str(vname)[:3], str(mname)[:3], i))
                    shutil.copy2(vsrc, copy)
                    t0 = time.time()
                    ok, append_s = _run_once(copy, t1)
                    wall = time.time() - t0
                    times.append(append_s)
                    oks.append(ok)
                    print("  %-18s %-14s 第 %d 遍：rc-ok=%s 追加=%ss 墙钟 %.1fs"
                          % (vname, mname, i + 1, ok, append_s, wall), flush=True)
                    if not ok:
                        failures.append("%s / %s / 第 %d 遍：run_core 未成功" % (vname, mname, i + 1))
                    try:
                        from _wps_quiesce import quiesce_wps
                        q = quiesce_wps(paths=[copy], timeout=90)
                        if not q.get("ok"):
                            failures.append("%s / %s / 第 %d 遍：WPS 未完全退出 %r"
                                            % (vname, mname, i + 1, q.get("remaining")))
                    except Exception as exc:  # noqa: BLE001
                        failures.append("%s / %s / 第 %d 遍：关闭 WPS 失败 %r"
                                        % (vname, mname, i + 1, exc))
                results[(vname, mname)] = times
        print("\n=== 中位数对照（追加阶段耗时）===")
        for vname, _ in variants:
            row = []
            for mname, _ in modes:
                row.append("%s=%s" % (mname, _median(results[(vname, mname)])))
            print("  %-18s %s" % (vname, " · ".join(row)))
        if failures:
            print("\n  ⚠ 有失败：")
            for f in failures:
                print("    - " + f)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            from _wps_quiesce import quiesce_wps
            q = quiesce_wps(paths=None, timeout=60)
            print("WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))
        except Exception as exc:  # noqa: BLE001
            print("WPS 收尾失败：%r" % (exc,))


if __name__ == "__main__":
    raise SystemExit(main())
