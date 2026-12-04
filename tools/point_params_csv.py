# -*- coding: utf-8 -*-
"""逐测点参数 CSV：导出 / 核对（§295 第一步「先配置 + CSV」，界面在后）。

为什么是 CSV 而不是先做界面
----------------------------
实测用户模板有 **305 个测点**（地表 48 / 测斜 65 / 水压力 56 / 立柱 44 …），
先在面板里画一张 305 行的表格，工时长且改一处要重建 exe。CSV 这条路径能让用户
**当场看到、当场改、改完导回核对**，而识别与校验口径（:mod:`monitor_tool.core.point_params`）
两种界面共用 —— 后续接界面时只是换输入源，判据不重写。

用法
----
  py -3 tools/point_params_csv.py --out logs/测点参数.csv              # 导出权威模板
  py -3 tools/point_params_csv.py --template <xlsm> --out <csv>       # 导出指定模板
  py -3 tools/point_params_csv.py --template <xlsm> --check <csv>     # 核对（行号漂移/点号错位）

判据
----
  H1 模板存在且 openpyxl 能打开（否则 **显式 SKIP(2)**，不当通过）
  H2 逐表 `detect_sheet` → `iter_points`（识别口径单源在 core，本工具不复制一份）
  H3 导出：表头固定、空单元格 = 不覆盖、单位随表族（let=mm / block=mm/m）
  H4 核对：`verify_against` 逐点比对 —— **行号漂了/点号变了/副键变了都判红并点名**
  H5 CSV 非法（缺列/未知列/非数值/区间反向）⇒ 判红（1），不静默跳过
"""

from __future__ import annotations

import argparse
import io
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_TEMPLATE = os.path.join(_ROOT, "data", "templates", "模板.xlsm")


from monitor_tool.core.point_scan import scan  # noqa: E402


def _load(path: str):
    import openpyxl

    return openpyxl.load_workbook(path, data_only=True)


def do_export(template: str, out_path: str) -> int:
    if not os.path.isfile(template):
        print("SKIP 模板不存在：%s" % template)
        return 2
    wb = _load(template)
    try:
        scanned = scan(wb)
    finally:
        try:
            wb.close()
        except Exception:                             # noqa: BLE001, S110
            pass
    if not scanned:
        print("判红：这张模板里一个测点都没识别到（不是「没有」而是「没识别」）")
        return 1

    from monitor_tool.core.point_params import CSV_HEADER, to_csv

    lines = [",".join(CSV_HEADER)]
    total = 0
    for sp in scanned:
        for r in sp.point_rows:
            r = type(r)(key=r.key, init_value=r.init_value, sheet_params=sp.sheet_params)
            lines.append(to_csv([r], unit=sp.unit).splitlines()[1])
            total += 1
    text = "\n".join(lines) + "\n"
    with io.open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(text)
    print("已导出 %d 个数据行（%d 张表）→ %s" % (total, len(scanned), out_path))
    for sp in scanned:
        print("   %-14s %3d 点  单位=%s" % (sp.name, len(sp.groups), sp.unit or "（未识别，导出留空）"))
    return 0


def do_check(template: str, csv_path: str) -> int:
    if not os.path.isfile(template):
        print("SKIP 模板不存在：%s" % template)
        return 2
    if not os.path.isfile(csv_path):
        print("SKIP CSV 不存在：%s" % csv_path)
        return 2
    from monitor_tool.core.point_params import PointParamsError, parse_csv, verify_against

    try:
        specs = parse_csv(io.open(csv_path, encoding="utf-8-sig").read())
    except PointParamsError as exc:
        print("判红：CSV 不合法 —— %s" % exc)
        return 1

    wb = _load(template)
    try:
        scanned = scan(wb)
    finally:
        try:
            wb.close()
        except Exception:                             # noqa: BLE001, S110
            pass
    inventory = [r for sp in scanned for r in sp.point_rows]
    problems = verify_against(inventory, specs)
    if problems:
        print("判红：%d 处配置与当前模板对不上 ——" % len(problems))
        for p in problems[:20]:
            print("   · " + p)
        return 1
    print("核对通过：%d 条覆盖配置全部落在当前模板的对应测点上（%d 个测点）"
          % (len(specs), len(inventory)))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="逐测点参数 CSV 导出 / 核对")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE, help="汇总表模板 (.xlsm)")
    ap.add_argument("--out", default=None, help="导出到该 CSV 路径")
    ap.add_argument("--check", default=None, help="核对这个 CSV 是否仍与模板对得上")
    args = ap.parse_args()
    if args.out:
        return do_export(args.template, args.out)
    if args.check:
        return do_check(args.template, args.check)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
