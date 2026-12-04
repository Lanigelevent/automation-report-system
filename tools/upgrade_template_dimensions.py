"""把汇总表模板升级为**双限差维度**（本次变化量 / 累计变化量）。

背景（2026-10-17 用户口径）：
    地表垂直位移 / 墙顶垂直位移 / 立柱垂直位移 / 坑外水位 /
    墙顶水平位移 / 立柱水平位移 / 墙身测斜 —— 两个口径各自设限差：
        本次变化量 = 本次 − 上次（单期突变）
        累计变化量 = 本次 − 初始（缓慢累积）
    支撑轴力 / 水压力 / 地墙应力 —— 只有本次变化量限差（应力类只判单期）。

为什么需要这个工具（而不是改代码就行）：
    限差不是工具算的，是**模板公式**里判断的；工具只负责把面板上的数字写进去。
    用户手上的汇总表公式是升级前的单维度版本（只有 `MaxDeviation`），
    面板上因此不会出现"本次变化量限差"。要获得该能力，必须升级模板公式一次。

安全约定（与本项目红线一致）：
  · **显式执行**：绝不自动改用户文件；
  · 写前自动备份（同目录 `backups/`）；
  · 保宏保存（zip 原地替换，不用 `wb.save()`）；
  · 幂等：公式里已有 `MaxDeviationNow` / `_xlpm.cum` 的格跳过；
  · 升完用 WPS 全量重算一次，把 openpyxl 丢掉的公式缓存值补回来；
  · 最后用 `template_dimensions` 自检每张表两个维度都可用。

用法：
    py -3 tools/upgrade_template_dimensions.py "D:/项目/汇总表.xlsm" --dry-run
    py -3 tools/upgrade_template_dimensions.py "D:/项目/汇总表.xlsm"
    py -3 tools/upgrade_template_dimensions.py "…/汇总表.xlsm" --no-recalc --cum-tol 80
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import math
import os
import re
import shutil
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402

from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro  # noqa: E402
from monitor_tool.core.random_inject import (  # noqa: E402
    _detect_let_suffix,
    _resolve_spec,
    template_dimensions,
)

# ── let 表：两类公式形态的文本变换 ────────────────────────────────────────
A_OLD_EXCESS = "_xlpm.excess_mm,MAX(0,ABS(_xlpm.dev_mm)-_xlpm.MaxDeviation_mm),"
A_NEW_EXCESS = ("_xlpm.excessNow_mm,MAX(0,ABS(_xlpm.noise_m)*_xlpm.Unit_mm"
                "-_xlpm.MaxDeviationNow_mm),"
                "_xlpm.excessCum_mm,MAX(0,ABS(_xlpm.dev_mm)-_xlpm.MaxDeviation_mm),"
                "_xlpm.excess_mm,MAX(_xlpm.excessNow_mm,_xlpm.excessCum_mm),")
A_OLD_CORR = ("_xlpm.correction_mm,SIGN(_xlpm.dev_mm)"
              "*CEILING(_xlpm.excess_mm,_xlpm.CorrectionStep_mm),")
A_NEW_CORR = ("_xlpm.correction_mm,IF(_xlpm.excessNow_mm>_xlpm.excessCum_mm,"
              "SIGN(_xlpm.noise_m),SIGN(_xlpm.dev_mm))"
              "*CEILING(_xlpm.excess_mm,_xlpm.CorrectionStep_mm),")

B_OLD_EXCESS = "_xlpm.excess,MAX(0,ABS(_xlpm.new)-_xlpm.MaxDeviation),"
B_NEW_EXCESS = ("_xlpm.excessNow,MAX(0,ABS(_xlpm.noise)-_xlpm.MaxDeviationNow),"
                "_xlpm.excessCum,MAX(0,ABS(_xlpm.new)-_xlpm.MaxDeviation),"
                "_xlpm.excess,MAX(_xlpm.excessNow,_xlpm.excessCum),")
B_OLD_CORR = ("_xlpm.correction,SIGN(_xlpm.new)"
              "*CEILING(_xlpm.excess,_xlpm.CorrectionStep),")
B_NEW_CORR = ("_xlpm.correction,IF(_xlpm.excessNow>_xlpm.excessCum,"
              "SIGN(_xlpm.noise),SIGN(_xlpm.new))"
              "*CEILING(_xlpm.excess,_xlpm.CorrectionStep),")


def _nice(x: float) -> float:
    """把默认限差取到"好看"的量级（1/5/10/50/100/500/1000…）。"""
    if x <= 0:
        return 1.0
    for step in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000):
        if x <= step:
            return float(step)
    return float(math.ceil(x / 1000.0) * 1000)


def _default_now_tolerance(f: str, suffix: str) -> float:
    """本次限差默认值：取该表噪声带宽的 3 倍（⇒ 默认不触发，行为与升级前一致）。"""
    def grab(tok: str) -> float | None:
        m = re.search(r"_xlpm\." + re.escape(tok + suffix) + r"\s*,\s*([-+0-9.eE]+)", f)
        return float(m.group(1)) if m else None

    lo = grab("NoiseMin")
    hi = grab("NoiseMax")
    if lo is None or hi is None:
        return 5.0
    return _nice(max(abs(lo), abs(hi)) * 3.0)


def _transform_let(f: str, now_default: float) -> str | None:
    if "MaxDeviationNow" in f:
        return None                       # 已升级
    # ⚠ 插入点必须在 MaxDeviation 的**值之后**：写在参数名之后会把值变成另一个
    #   变量名，LET 参数错位（第一版就这么错过，被 param_reachability 抓到）。
    if A_OLD_EXCESS in f and A_OLD_CORR in f:
        m = re.search(r"_xlpm\.MaxDeviation_mm\s*,\s*[^,]+?,", f)
        if not m:
            return None
        f2 = f[:m.end()] + ("_xlpm.MaxDeviationNow_mm,%s," % _num(now_default)) + f[m.end():]
        return f2.replace(A_OLD_EXCESS, A_NEW_EXCESS).replace(A_OLD_CORR, A_NEW_CORR)
    if B_OLD_EXCESS in f and B_OLD_CORR in f:
        m = re.search(r"_xlpm\.MaxDeviation\s*,\s*[^,]+?,", f)
        if not m:
            return None
        f2 = f[:m.end()] + ("_xlpm.MaxDeviationNow,%s," % _num(now_default)) + f[m.end():]
        return f2.replace(B_OLD_EXCESS, B_NEW_EXCESS).replace(B_OLD_CORR, B_NEW_CORR)
    return None


def _num(v: float) -> str:
    """禁科学计数法（`1e+09` 会让 WPS 解析异常，本项目踩过）。"""
    return ("%d" % v) if float(v).is_integer() else ("%.10f" % v).rstrip("0").rstrip(".")


def _wrap_block(f: str, r: int) -> str:
    """block：在原"本次新增量"表达式外再套一层累计夹取。"""
    return ("=_xlfn.LET("
            "_xlpm.raw,%s,"
            "_xlpm.cum,$P%d+_xlpm.raw,"
            "_xlpm.dev,_xlpm.cum-$C%d,"
            "_xlpm.over,MAX(0,ABS(_xlpm.dev)-$I$17),"
            "_xlpm.corr,SIGN(_xlpm.dev)*CEILING(_xlpm.over,$I$18),"
            "_xlpm.raw-_xlpm.corr)" % (f[1:], r, r))


# 「伪高斯」：Excel/WPS 一元负号优先级**高于**幂运算，`-x^2` 实为 `(-x)^2 = x^2`，
# 于是 `EXP(-((B-$I$8)/$I$10)^2)` 被解析成 `EXP(+(...)^2)` —— 越远离峰值越大，
# 与"高斯峰"意图相反（实测峰顶 0.8、距峰 11m 处却是 23.06）。
# 正解：让负号作用在 `^2` 的结果上（多一层括号）。
_BAD_GAUSS = re.compile(r"EXP\(-\(\((B\d+)-(\$I\$\d+)\)/(\$I\$\d+)\)\^2\)")


def fix_gauss(f: str) -> str:
    """旧：`EXP(-((B2-$I$8)/$I$10)^2)`  新：`EXP(-(((B2-$I$8)/$I$10)^2))`。

    ⚠ 提取必须用**捕获组**：旧形态里峰深度在 `-` 之后、`)` 之前
      （`(B-$I$8)/$I$10`），不是 `$I$8-$I$` —— 第一版按后者写直接抛
      AttributeError（NoneType.group）。
    """
    return _BAD_GAUSS.sub(
        lambda m: "EXP(-(((%s-%s)/%s)^2))" % (m.group(1), m.group(2), m.group(3)), f)


def upgrade(path: str, cum_tol: float, cum_step: float, recalc: bool,
            dry_run: bool, fix_gauss_flag: bool) -> int:
    if not os.path.isfile(path):
        print("!! 文件不存在：%s" % path)
        return 2
    wb = openpyxl.load_workbook(path, data_only=False)
    before = template_dimensions(wb)
    print("升级前维度：")
    for s, d in before.items():
        print("  %-12s now=%-5s cum=%-5s" % (s, d["now"], d["cum"]))

    plan: list[tuple[str, str, int]] = []      # (sheet, kind, 待改格数)
    gauss_fixed = 0
    for sheet in wb.sheetnames:
        try:
            spec, _a, formula = _resolve_spec(sheet, wb)
        except Exception:  # noqa: BLE001
            continue
        if not spec:
            continue
        kind = spec["kind"]
        ws = wb[sheet]
        n = 0
        if kind == "let":
            suf = _detect_let_suffix(formula or "")
            nd = _default_now_tolerance(formula or "", suf)
            # 逐格改（每格公式的行号不同）
            for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
                for c in row:
                    if isinstance(c.value, str) and "RAND" in c.value:
                        out = _transform_let(c.value, nd)
                        if out:
                            n += 1
                            if not dry_run:
                                c.value = out
        elif kind == "block":
            # 伪高斯修复**独立于**双维度升级：即使已升级过，旧写法仍要修
            gn = 0
            for r in range(2, ws.max_row + 1):
                v = ws.cell(row=r, column=8).value
                if isinstance(v, str) and _BAD_GAUSS.search(v):
                    gn += 1
                    if not dry_run and fix_gauss_flag:
                        ws.cell(row=r, column=8).value = fix_gauss(v)
                        gauss_fixed += 1
            if gn:
                print("  ⚠ [block ] 墙身测斜 %d 行峰值项是**伪高斯**（越远离峰值越大）；%s"
                      % (gn, "已修复" if (not dry_run and fix_gauss_flag)
                         else "未修复（加 --fix-gauss 或缺省时默认修复）"))
            if "$I$17" in (formula or ""):
                continue                        # 已升级为双维度
            for r in range(2, ws.max_row + 1):
                v = ws.cell(row=r, column=8).value
                if isinstance(v, str) and v.startswith("=") and "_xlpm.cum" not in v:
                    n += 1
                    if not dry_run:
                        ws.cell(row=r, column=8).value = _wrap_block(v, r)
            if not dry_run:
                ws["I17"] = cum_tol
                ws["I18"] = cum_step
        if n:
            plan.append((sheet, kind, n))

    print("\n升级计划：")
    for sheet, kind, n in plan:
        print("  %-12s [%-6s] 改写 %d 格" % (sheet, kind, n))
    # 🔴 保存条件必须包含"只修了伪高斯"的情况：
    # 第一版把 return 挂在 `plan` 上，于是"已是双维度 + 仍有伪高斯"的模板
    # 会打印"已修复"却直接 close —— 改动全丢，还报告成功（最忌讳的形态）。
    if not plan and not gauss_fixed:
        print("  没有需要升级的表（可能已是双维度）")
        wb.close()
        return 0
    if dry_run:
        print("\n（--dry-run：未写入任何文件）")
        wb.close()
        return 0

    _save_xlsm_preserve_macro(wb, path)
    wb.close()

    wb2 = openpyxl.load_workbook(path, data_only=False)
    after = template_dimensions(wb2)
    wb2.close()
    print("\n升级后维度：")
    bad = []
    for s, d in after.items():
        print("  %-12s now=%-5s cum=%-5s" % (s, d["now"], d["cum"]))
        if s in before and before[s]["cum"] and not (d["now"] and d["cum"]):
            bad.append(s)
    if bad:
        print("!! 以下表升级后仍缺维度：%s" % bad)

    if recalc:
        _recalc(path)

    return 0 if not bad else 1


def _recalc(path: str) -> None:
    """WPS 全量重算 + 保存：补回 openpyxl 丢掉的公式缓存值。"""
    try:
        import win32com.client as w32  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        print("! 跳过重算（pywin32 不可用：%s）" % exc)
        return
    app = None
    book = None
    try:
        app = w32.DispatchEx("Ket.Application")
        app.Visible = False
        app.DisplayAlerts = False
        book = app.Workbooks.Open(os.path.abspath(path))
        app.CalculateFullRebuild()
        book.Save()
        print("已用 WPS 全量重算并回写缓存值")
    except Exception as exc:  # noqa: BLE001
        print("! 重算失败（文件本身已升级，可手动打开 WPS 重算一次）：%s" % exc)
    finally:
        try:
            if book is not None:
                book.Close(SaveChanges=False)
            if app is not None:
                app.Quit()
        except Exception:  # noqa: BLE001
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把汇总表模板升级为双限差维度")
    ap.add_argument("template", help="汇总表模板路径（.xlsm）")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不写入")
    ap.add_argument("--no-recalc", action="store_true", help="跳过 WPS 重算（不补缓存值）")
    ap.add_argument("--no-fix-gauss", action="store_true",
                    help="不修墙身测斜的伪高斯峰值项（默认会修；修复会改变该表数据分布）")
    ap.add_argument("--cum-tol", type=float, default=50.0,
                    help="墙身测斜累计变化量限差默认值（mm/m，默认 50）")
    ap.add_argument("--cum-step", type=float, default=1.0,
                    help="墙身测斜累计修正步长（默认 1）")
    a = ap.parse_args(argv)
    print("目标：%s" % a.template)
    if not a.dry_run:
        bk_dir = os.path.join(os.path.dirname(os.path.abspath(a.template)), "backups")
        os.makedirs(bk_dir, exist_ok=True)
        dst = os.path.join(bk_dir, "%s.升级双维度前%s"
                           % (os.path.splitext(os.path.basename(a.template))[0],
                              os.path.splitext(a.template)[1]))
        shutil.copy2(a.template, dst)
        print("已备份：%s" % dst)
    return upgrade(a.template, a.cum_tol, a.cum_step, not a.no_recalc, a.dry_run,
                   not a.no_fix_gauss)


if __name__ == "__main__":
    raise SystemExit(main())
