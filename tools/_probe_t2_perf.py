#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真机探针：**A 层开关开/关**的运行耗时对照（能不能提升性能？）。

问题（2026-10-20 深夜）
------------------------
A 层切片②的接线已落地（默认关）。老大问：**"打开之后是否可以提升项目性能？"**
⇒ 本探针用**真机实测**回答，而不是靠推理。

测什么
------
在**同一份夹具**（生产汇总表副本）上，分别以「开关关」和「开关开」各跑 **N 遍**
（每遍用**全新副本** ⇒ 宏每次追加的期数相同 ⇒ 可比），记录：
  · 墙钟总耗时；
  · run_core 的分阶段耗时（**追加**（宏 + 平移）/ 刷新 / 导出 / 合计）；
  · 宏阶段耗时（从运行日志里抓）。

⚠ 为什么要多遍：``RAND()`` 不可复现 ⇒ 宏的耗时带随机噪声 ⇒ 单遍对比不可信
  ⇒ 取**中位数**（对单次异常值不敏感）。

⚠ **本探针只观测、不改任何产品代码**；跑完正规关闭 WPS。

跑法（需真机 WPS，机器须空闲；约 3~6 分钟）::

    web/backend/.venv/Scripts/python.exe tools/_probe_t2_perf.py
    web/backend/.venv/Scripts/python.exe tools/_probe_t2_perf.py --repeat 5
    web/backend/.venv/Scripts/python.exe tools/_probe_t2_perf.py --std   # 标准模板（慢）

退出码：0 = 观测完成（**结论在输出里**）；2 = 环境不具备（显式 SKIP）。
"""

from __future__ import annotations

import argparse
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

PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
MACRO = "一键合并执行"

_RE_PHASE = re.compile(r"【单趟】耗时：追加\s*([\d.]+)s\s*\|\s*刷新\s*([\d.]+)s\s*\|\s*导出\s*([\d.]+)s\s*\|\s*合计\s*([\d.]+)s")
_RE_MACRO = re.compile(r"stage=macro .*?耗时 (\d+) ms")


def _run_once(src: str, work: str, tag: str, enable: bool) -> dict:
    """跑一遍（**全新副本**）⇒ 返回耗时字典。"""
    import monitor_tool.core.run_core as rc
    from monitor_tool.core import sampling_apply

    copy = os.path.join(work, "%s_%s.xlsm" % (tag, os.path.basename(src)))
    shutil.copy2(src, copy)
    old = sampling_apply.T2_SAMPLING_ENABLED
    sampling_apply.T2_SAMPLING_ENABLED = enable
    buf = io.StringIO()
    t0 = time.time()
    try:
        import contextlib
        with contextlib.redirect_stdout(buf):
            rc.run_core(rc.RunConfig(
                template_path=copy, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=None, export_pdf=False, pdf_append_date=False,
                rounds=1, sleep_scale=0.5))
    finally:
        sampling_apply.T2_SAMPLING_ENABLED = old
    wall = time.time() - t0
    text = buf.getvalue()
    out = {"wall": wall, "append": None, "refresh": None, "export": None, "total": None}
    m = _RE_PHASE.search(text)
    if m:
        out["append"] = float(m.group(1))
        out["refresh"] = float(m.group(2))
        out["export"] = float(m.group(3))
        out["total"] = float(m.group(4))
    return out


def _median(xs):
    vals = [x for x in xs if x is not None]
    return statistics.median(vals) if vals else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A 层开关开/关的耗时对照（真机）")
    ap.add_argument("--repeat", type=int, default=3, help="每种配置跑几遍（默认 3）")
    ap.add_argument("--std", action="store_true", help="用标准模板（慢）")
    args = ap.parse_args(argv)

    src = STD if args.std else PROD
    if not os.path.exists(src):
        print("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2
    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    work = tempfile.mkdtemp(prefix="_t2_perf_")
    res: dict = {}
    try:
        for enable in (False, True):
            label = "开关开" if enable else "开关关"
            runs = []
            for i in range(max(1, args.repeat)):
                r = _run_once(src, work, "%s%d" % ("on" if enable else "off", i), enable)
                runs.append(r)
                print("  %s 第 %d 遍：追加 %ss · 合计 %ss · 墙钟 %.1fs"
                      % (label, i + 1, r["append"], r["total"], r["wall"]))
            res[label] = runs
    finally:
        shutil.rmtree(work, ignore_errors=True)
        from _wps_quiesce import quiesce_wps
        q = quiesce_wps(paths=None, timeout=60)
        print("WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))

    print("\n=== 中位数对照（同一夹具，各 %d 遍）===" % max(1, args.repeat))
    med = {}
    for label, runs in res.items():
        med[label] = {k: _median([r[k] for r in runs]) for k in ("append", "refresh", "export", "total", "wall")}
        print("  %s：追加 %ss · 刷新 %ss · 合计 %ss · 墙钟 %.1fs"
              % (label, med[label]["append"], med[label]["refresh"],
                 med[label]["total"], med[label]["wall"]))
    if "开关关" in med and "开关开" in med:
        a, b = med["开关关"], med["开关开"]
        print("\n=== 差值（开 - 关）===")
        for k, name in (("append", "追加阶段"), ("total", "run_core 合计"), ("wall", "墙钟")):
            if a[k] is None or b[k] is None:
                continue
            d = b[k] - a[k]
            print("  %s：%+.2fs（%+.1f%%）" % (name, d, (d / a[k] * 100.0) if a[k] else 0.0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
