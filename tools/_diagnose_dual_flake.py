# -*- coding: utf-8 -*-
r"""真机偶发失败的**逐格诊断**工具（手跑诊断，不进门禁）。

为什么需要它（2026-10-23 · §90 轮实测得出）
-------------------------------------------
真机套件偶发判红时，光看日志**不够**：要判断"是产品行为不同，还是判据本身
不可判定"，必须**逐格对比**「失败那次」与「成功那次」的**工作副本**。

⇒ 而真机套件的副本都落在**系统临时目录**（`%TEMP%\_e2e_*` / `_rounds_*` …）
⇒ 批次跑完后**副本还在**（没人清理）⇒ ⇒ 可以拿来做对比。

本工具做三件事：
  ① 列出候选工作目录（按时间倒序，可 `--grep` 过滤）；
  ② 打印某张表的关键列（本次变量 / 累计变量 / 上次高程 …）的**全量**值；
  ③ **逐格对比**两个目录：指出"哪些列、哪些行"不同（差异行数 + 样例）。

⚠ 只**读**临时目录里的副本 ⇒ 不碰源夹具、不写仓库。

用法
----
    py -3 tools/_diagnose_dual_flake.py --list
    py -3 tools/_diagnose_dual_flake.py --dir _e2e_dual_A_now_tight_dn90c6yn
    py -3 tools/_diagnose_dual_flake.py --a _e2e_dual_A_now_tight_dn90c6yn \
                                           --b _e2e_dual_A_now_tight_ayu3kyqb \
                                           --sheet 地表垂直位移
"""
from __future__ import annotations

import argparse
import os
import sys

# 默认关注的列（按优先级）。
DEFAULT_COLS = ("本次变量", "累计变量", "上次高程", "本次高程", "上次变量")


def _temp_root() -> str:
    import tempfile
    return tempfile.gettempdir()


def _work_dirs(pattern: str | None) -> list[tuple[str, str]]:
    """列出临时目录里的候选工作副本目录（按 mtime 倒序）。"""
    root = _temp_root()
    out = []
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for n in names:
        if pattern and pattern not in n:
            continue
        p = os.path.join(root, n)
        if os.path.isdir(p):
            out.append((n, p))
    out.sort(key=lambda kv: os.path.getmtime(kv[1]), reverse=True)
    return out


def _pick_summary(path: str) -> str | None:
    """挑出目录里的"汇总表副本"（排除日报表与备份）。"""
    try:
        for fn in sorted(os.listdir(path)):
            if fn.lower().endswith(".xlsm") and "报表" not in fn and "备份" not in fn:
                return os.path.join(path, fn)
    except OSError:
        pass
    return None


def _columns(ws, wanted) -> dict[str, int]:
    cols: dict[str, int] = {}
    for c in range(1, ws.max_column + 1):
        h = ws.cell(row=1, column=c).value
        if isinstance(h, str):
            cols.setdefault(h.strip(), c)
    if wanted:
        cols = {k: v for k, v in cols.items() if k in wanted}
    return cols


def _values(ws, col: int) -> list:
    out = []
    for r in range(2, ws.max_row + 1):
        v = ws.cell(row=r, column=col).value
        if v is not None:
            out.append((r, v))
    return out


def _fmt(v) -> str:
    if isinstance(v, float):
        return "%+.3f" % v
    return str(v)


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return a == b


def _dump(path: str, sheet: str, cols) -> None:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        if sheet not in wb.sheetnames:
            print("（表 %r 不存在；可用：%s）" % (sheet, "、".join(wb.sheetnames[:12])))
            return
        ws = wb[sheet]
        print("表 %s · 数据行 %d" % (sheet, ws.max_row - 1))
        for k, c in _columns(ws, cols).items():
            vals = _values(ws, c)
            at50 = [r for r, v in vals if isinstance(v, (int, float))
                    and abs(abs(float(v)) - 0.5) < 1e-9]
            zero = [r for r, v in vals if isinstance(v, (int, float))
                    and abs(float(v)) < 1e-9]
            print("  %-8s 样本=%-4d 恰好±0.5=%-3d 恰为0=%-3d 前8=%s"
                  % (k, len(vals), len(at50), len(zero),
                     ", ".join(_fmt(v) for _r, v in vals[:8])))
    finally:
        wb.close()


def _diff(path_a: str, path_b: str, sheet: str, cols) -> None:
    import openpyxl
    wba = openpyxl.load_workbook(path_a, data_only=True)
    wbb = openpyxl.load_workbook(path_b, data_only=True)
    try:
        if sheet not in wba.sheetnames or sheet not in wbb.sheetnames:
            print("（表 %r 在其中一份里不存在）" % sheet)
            return
        wsa, wsb = wba[sheet], wbb[sheet]
        ca, cb = _columns(wsa, cols), _columns(wsb, cols)
        for k in sorted(set(ca) | set(cb)):
            if k not in ca or k not in cb:
                print("  %-8s 列只在其中一份存在（A=%s B=%s）"
                      % (k, k in ca, k in cb))
                continue
            va = dict(_values(wsa, ca[k]))
            vb = dict(_values(wsb, cb[k]))
            diffs = [(r, va[r], vb.get(r)) for r in va if r not in vb or not _same(va[r], vb[r])]
            print("  %-8s A样本=%-4d B样本=%-4d 不同行=%d"
                  % (k, len(va), len(vb), len(diffs)))
            for r, x, y in diffs[:8]:
                print("      行%-4d A=%-10s B=%s" % (r, _fmt(x), _fmt(y)))
    finally:
        wba.close()
        wbb.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="真机偶发失败的逐格诊断")
    ap.add_argument("--list", action="store_true", help="列出候选工作目录")
    ap.add_argument("--grep", default=None, help="目录名过滤")
    ap.add_argument("--dir", default=None, help="只看某个目录")
    ap.add_argument("--a", default=None, help="对比 A 目录")
    ap.add_argument("--b", default=None, help="对比 B 目录")
    ap.add_argument("--sheet", default="地表垂直位移")
    ap.add_argument("--cols", default=",".join(DEFAULT_COLS))
    args = ap.parse_args(argv)
    cols = tuple(c.strip() for c in args.cols.split(",") if c.strip())

    if args.list or (not args.a and not args.dir):
        print("候选工作目录（%s 下，按时间倒序）：" % _temp_root())
        for name, p in _work_dirs(args.grep)[:40]:
            print("  %-52s %s" % (name, p))
        if not (args.list or args.a or args.dir):
            return 0
        if args.list:
            return 0

    if args.a and args.b:
        pa, pb = _pick_summary(os.path.join(_temp_root(), args.a)), \
            _pick_summary(os.path.join(_temp_root(), args.b))
        if not pa or not pb:
            print("!! 找不到汇总表副本：%r / %r" % (pa, pb))
            return 2
        print("A = %s" % os.path.basename(pa))
        print("B = %s" % os.path.basename(pb))
        print("--- 逐格差异 ---")
        _diff(pa, pb, args.sheet, cols)
        return 0

    if args.dir:
        p = _pick_summary(os.path.join(_temp_root(), args.dir))
        if not p:
            print("!! 该目录里找不到汇总表副本")
            return 2
        print("副本：%s" % p)
        _dump(p, args.sheet, cols)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
