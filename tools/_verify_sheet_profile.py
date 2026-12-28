# -*- coding: utf-8 -*-
"""表结构画像探针：用 openpyxl 读真实模板 → 跑 `core.sheet_profile` → 与已知事实对账。

为什么不需要 WPS：`data_only=True` 读的是**缓存值**，与宏 `Range.Value2` 的读数同一语义
（公式格给求值结果，不是公式文本）。因此这条探针可以离线跑，用来证明「Python 侧的画像
与真实表结构一致」；真机侧的等价由 `tests/verify_*_live` 一族覆盖。

用法::

    py -3 -X utf8 tools/_verify_sheet_profile.py --selftest
    py -3 -X utf8 tools/_verify_sheet_profile.py --file data/templates/模板.xlsm

判据（`--selftest`，全部纯内存）：
  S1 日期归一：序列号/字符串/真日期都认，普通编号与文本不认
  S2 四族判定：F1/F2/F3/F4 各一例，且**判定顺序**与宏一致
  S3 连续段裁剪：隔断后的派生日期必须被排除（否则追加会跳过中间日期）
  S4 追加列退化：目标格被占用/合并 ⇒ 退到整表最右列 + 1（绝不覆盖）
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）

from monitor_tool.core.sheet_profile import (  # noqa: E402
    SheetProfile,
    detect_sheet,
    normalize_date,
)

DATE_BASE = 46000  # 2025-12-09


class _BookSnapshot:
    """openpyxl 工作表 → :class:`SheetSnapshot` 适配器。"""

    def __init__(self, ws) -> None:
        self._ws = ws
        self.max_row = ws.max_row or 1
        self.max_col = ws.max_column or 1
        self._merged = set()
        for rng in ws.merged_cells.ranges:
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    self._merged.add((r, c))
            self._merged.discard((rng.min_row, rng.min_col))

    def row_values(self, r: int):
        cells = next(self._ws.iter_rows(min_row=r, max_row=r, max_col=self.max_col), ())
        return [c.value for c in cells]

    def value(self, r: int, c: int):
        try:
            return self._ws.cell(row=r, column=c).value
        except Exception:  # noqa: BLE001 — 越界/异常一律当空，与宏 _mfVal 同义
            return None

    def is_merged(self, r: int, c: int) -> bool:
        return (r, c) in self._merged

    def merged_value(self, r: int, c: int):
        for rng in self._ws.merged_cells.ranges:
            if rng.min_row <= r <= rng.max_row and rng.min_col <= c <= rng.max_col:
                return self._ws.cell(row=rng.min_row, column=rng.min_col).value
        return self.value(r, c)


class _DictSnapshot:
    """内存假快照（自检用）。"""

    def __init__(self, grid, merges=None) -> None:
        self._g = grid
        self._m = merges or set()
        self.max_row = len(grid)
        self.max_col = max((len(r) for r in grid), default=0)

    def row_values(self, r: int):
        return self._g[r - 1] if 1 <= r <= self.max_row else []

    def value(self, r: int, c: int):
        if 1 <= r <= self.max_row and 1 <= c <= len(self._g[r - 1]):
            return self._g[r - 1][c - 1]
        return None

    def is_merged(self, r: int, c: int) -> bool:
        return (r, c) in self._m

    def merged_value(self, r: int, c: int):
        if (r, c) not in self._m:
            return self.value(r, c)
        rr = r
        while (rr - 1, c) in self._m:
            rr -= 1
        return self.value(rr, c)


def _grid_f1():
    return [["点号", "初始", "", "", "编号", DATE_BASE, DATE_BASE + 1],
            ["A1", 10.0, 1.0, 1.1, 1, 0.9, 0.91]]


def _grid_f2():
    return [["", "点号", "", "", "编号", DATE_BASE, DATE_BASE + 1],
            ["", "B1", "", "", 1, 0.5, 0.6]]


def _grid_f3():
    return [["测点", "", "", "", "编号", DATE_BASE, DATE_BASE + 1],
            ["北方向", "", "", "", "", DATE_BASE, DATE_BASE + 1],
            ["N1", 1.0, 1.1, 1.2, 1, 0.5, 0.6],
            ["东方向", "", "", "", "", DATE_BASE + 2, DATE_BASE + 3],
            ["E1", 2.0, 2.1, 2.2, 1, 0.7, 0.8]]


def _grid_f4():
    return [["点号", "深度", "", "", "编号", DATE_BASE, DATE_BASE + 1],
            ["A1", 0.5, 1.0, 1.1, 1, 0.5, 0.6],
            ["A1", 1.0, 1.0, 1.1, 2, 0.5, 0.6]]


def _selftest() -> int:
    fails: list[str] = []
    checks = 0

    def _check(cond: bool, label: str) -> None:
        """接  的单源脚手架（N5：不另造 ok/bad）。"""
        nonlocal checks
        checks += 1
        if not cond:
            fails.append(label)
            _lib.bad(label)
        else:
            _lib.ok(label)

    # S1 日期归一
    _check(normalize_date(DATE_BASE) == "2025-12-09", "S1 序列号→日期")
    _check(normalize_date("2025/12/09") == "2025-12-09", "S1 斜杠字符串")
    _check(normalize_date(1234) is None, "S1 普通编号不算日期")
    _check(normalize_date("点号") is None, "S1 文本不算日期")

    # S2 四族（判定顺序：F3 > F2 > F4 > F1）
    p1 = detect_sheet(_DictSnapshot(_grid_f1()))
    _check(p1.family == "F1_单块_点号在A列", "S2 F1：%s" % p1.family)
    _check(p1.point_id_col == 1, "S2 F1 点号在 A 列")
    p2 = detect_sheet(_DictSnapshot(_grid_f2()))
    _check(p2.family == "F2_单块_点号在B列", "S2 F2：%s" % p2.family)
    p3 = detect_sheet(_DictSnapshot(_grid_f3()))
    _check(p3.family == "F3_双块_北东方向", "S2 F3：%s" % p3.family)
    _check(len(p3.blocks) == 2, "S2 F3 双块")
    p4 = detect_sheet(_DictSnapshot(_grid_f4()))
    _check(p4.family == "F4_点号深度多行", "S2 F4：%s" % p4.family)
    _check(p4.secondary_key_col == 2, "S2 F4 二次键在点号右侧")

    # S3 连续段裁剪
    g = [["点号", "", "", DATE_BASE, DATE_BASE + 1, "", DATE_BASE + 3],
         ["A1", "", "", 0.9, 0.91, "", 0.93]]
    _check([d.col for d in detect_sheet(_DictSnapshot(g)).date_cols] == [4, 5],
       "S3 隔断后的日期必须被排除")

    # S4 追加列退化
    g2 = [["点号", "", "", DATE_BASE, DATE_BASE + 1, "占位", "", ""],
          ["A1", "", "", 0.9, 0.91, "x", "", ""]]
    _check(detect_sheet(_DictSnapshot(g2)).append_col == 9, "S4 目标被占用 ⇒ 退最右+1")
    g3 = [["点号", "", "", DATE_BASE, DATE_BASE + 1, None, None],
          ["A1", "", "", 0.9, 0.91, None, None]]
    _check(detect_sheet(_DictSnapshot(g3, merges={(1, 6)})).append_col == 8,
       "S4 目标处于合并 ⇒ 退最右+1")

    print("  %d 格检查，%d 失败" % (checks, len(fails)))
    for f in fails:
        print("  ✗ %s" % f)
    print("===== %s =====" % ("SELFTEST PASS" if not fails else "SELFTEST FAIL"))
    return 0 if not fails else 1


def _describe(name: str, p: SheetProfile) -> str:
    return ("%-10s %-22s 点号列=%-2d 二次键=%-2d 合并=%-5s 首日期列=%-3d 追加列=%-4d "
            "分析界=%-4d 块=%-2d 日期列=%d"
            % (name, p.family, p.point_id_col, p.secondary_key_col, p.merged_point,
               p.first_date_col, p.append_col, p.analysis_boundary,
               len(p.blocks), len(p.date_cols)))


def _inspect(path: str) -> int:
    try:
        import openpyxl
    except ImportError:
        print("需要 openpyxl（用 web/backend/.venv 的解释器跑）")
        return 2
    wb = openpyxl.load_workbook(path, data_only=True, keep_vba=True)
    bad = 0
    for ws in wb.worksheets:
        try:
            p = detect_sheet(_BookSnapshot(ws))
        except Exception as exc:  # noqa: BLE001 — 单表失败不该中断整簿
            print("  ✗ %-10s 画像失败：%s: %s" % (ws.title, type(exc).__name__, exc))
            bad += 1
            continue
        # 结构性自洽：这些不成立就说明画像与真实表不符
        if p.first_date_col > p.max_col + 1:
            print("  ✗ %s 首日期列越界" % ws.title)
            bad += 1
        if p.append_col <= p.max_col and p.append_col < p.first_date_col:
            print("  ✗ %s 追加列落在日期列左侧" % ws.title)
            bad += 1
        print("  " + _describe(ws.title, p))
    print("\n%d 张表，%d 张结构自相矛盾" % (len(wb.worksheets), bad))
    return 0 if bad == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="表结构画像探针")
    ap.add_argument("--selftest", action="store_true", help="纯内存自检（默认动作）")
    ap.add_argument("--file", default="", help="真实模板路径（读缓存值跑画像）")
    args = ap.parse_args(argv)
    if args.file:
        return _inspect(args.file)
    return _selftest()


if __name__ == "__main__":
    raise SystemExit(main())
