# -*- coding: utf-8 -*-
"""真机 **A 层求值器对拍**（T2 阶段 1 · Python 轨自算抽样 vs WPS 真实求值）。

为什么需要这道闸（2026-10-20）
------------------------------
``src/monitor_tool/core/sampling.py`` 是"Python 自己求值模板抽样公式"的实现。
它是 **E1-b「本轮是否施加了修正」可判定的唯一本仓路径** ⇒ 一旦它算错，
就会把"正常数据"判成"被修正"（或反之）⇒ **比不判更坏**。

而"它算得对不对"**不能靠读源码判断**（ADR-6）也不能靠手算期望值单方面确认
⇒ 必须有一个**独立真源**做对拍：**WPS 自己算一遍**。

怎么对拍（把随机性按住）
------------------------
模板公式里是 ``RAND()`` ⇒ 两侧各算各的必然不同 ⇒ 逐格比对无意义。
本闸门的做法是：**把被测格公式里的 ``RAND()`` 换成常量**（``0.375``），
再让 WPS 重算 ⇒ WPS 的结果是**确定的** ⇒ 可以与 Python 求值器**逐格精确比对**。

  · 公式通过 **COM 读回**（不用 openpyxl 读）⇒ 共享公式也能拿到展开后的全文；
  · 只**改**被测格 ⇒ 其余格不动；
  · 输入格（基线/参数/对照列）的值**在同一次重算后从 WPS 读回** ⇒ 两侧输入一致；
  · 每组（形态 × 表 × 参数实例）取**若干格**（默认 5）⇒ 覆盖 13 组实例。

真机红线（与本仓既有真机套件同纪律）
------------------------------------
  · **不并发**驱动 WPS；本闸门独占一台机器；
  · 每段 COM 调用都走**子线程超时护栏**（超时即放弃并**如实留痕**，绝不挂死）；
  · ⚠ **一个文件的全部 COM 操作在同一个子线程内完成**（COM 对象不能跨线程用：
    跨线程调用会撞 ``RPC_E_WRONG_THREAD``）⇒ 该线程内先 ``CoInitialize``；
  · 结束前 ``quiesce_wps`` **完全关闭 WPS**（同名文件不得跨用例占用）。

跑法（需真机 WPS，约 2~5 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_sampling_eval.py
    web/backend/.venv/Scripts/python.exe tests/verify_sampling_eval.py --per-group 8
    web/backend/.venv/Scripts/python.exe tests/verify_sampling_eval.py --selftest   # 纯 CPU

退出码：0 = 全部逐格一致；1 = 有差异（判红）；2 = 环境不具备（显式 SKIP）。
"""

from __future__ import annotations

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，打印 "⇒/✓/✗"
# 会 UnicodeEncodeError ⇒ 脚本**崩在打印上**（与"判红"不可分，真机套件会死在
# 一个毫无信息量的位置）。只把"无法编码"降级为替换符（**不改编码本身**）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import argparse
import collections
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core.sampling import (  # noqa: E402
    EvalContext,
    UnsupportedShape,
    cell_addr,
    classify,
    evaluate,
    extract_refs,
    parse_ref,
    shape_id,
    shape_signature,
)
from _wps_quiesce import _TIMEOUT, _guarded, quiesce_wps  # noqa: E402

# 真实模板（用户业务数据 ⇒ **只读**、只操作副本）
TARGETS = [
    ("生产汇总表", os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")),
    ("标准模板", os.path.join(_ROOT, "data", "templates", "模板.xlsm")),
    # 【2026-10-23 新增】用户提供的**真实模板对**（logs/ 不入库 ⇒ 不在场时自动跳过）。
    #   它带三个「单段越限差」形态（少一个 MaxDeviationNow）⇒ 必须真机对拍过，
    #   否则那几个形态只是"夹具里的合成公式"，不是真实证据。
    ("用户模板", os.path.join(_ROOT, "logs", "_tpl_user", "汇总表模板.xlsm")),
]

#: 注入的随机值（把 ``RAND()`` 换成它 ⇒ WPS 与 Python 两侧输入完全相同）
RAND_CONST = 0.375

#: 相对容差（两侧都是 IEEE754 双精度 ⇒ 理论上一致；留一点余量给 Excel 的
#: "最后一位微调"，但**远小于**模板的 ROUND 位数（1e-4）⇒ 不会掩盖真差异）
REL_TOL = 1e-9
ABS_TOL = 1e-12

#: 每组取多少个格做对拍
DEFAULT_PER_GROUP = 5


def log(msg: str) -> None:
    """打印一条进度/结论（立即 flush ⇒ 中断时也能看到停在哪）。"""
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 扫描：把真实模板里的抽样式分组
# --------------------------------------------------------------------------- #

def _param_key(formula: str) -> str:
    """参数实例键 = 保留数字字面量的归一化（同一结构、不同参数 ⇒ 不同实例）。"""
    return re.sub(r"\$?[A-Z]{1,3}\$?\d+", "#", formula or "")


def scan_groups() -> list[dict]:
    """按（形态 × 表 × 参数实例）分组，每组给出若干代表格。"""
    import openpyxl

    groups: "collections.OrderedDict[tuple, dict]" = collections.OrderedDict()
    for label, path in TARGETS:
        if not os.path.exists(path):
            continue
        wb = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_vba=True)
        try:
            for ws in wb.worksheets:
                for row in ws.iter_rows():
                    for c in row:
                        v = c.value
                        if not (isinstance(v, str) and v.startswith("=")):
                            continue
                        if "RAND(" not in v.upper():
                            continue
                        try:
                            sid = shape_id(shape_signature(v))
                        except Exception:  # noqa: BLE001
                            continue
                        key = (label, path, sid, ws.title, _param_key(v))
                        g = groups.setdefault(key, {
                            "label": label, "path": path, "shape_id": sid,
                            "sheet": ws.title, "cells": [],
                        })
                        if len(g["cells"]) < 64:
                            g["cells"].append(c.coordinate)
        finally:
            wb.close()
    return list(groups.values())


# --------------------------------------------------------------------------- #
# COM：让 WPS 算一遍（全部在同一个子线程内完成）
# --------------------------------------------------------------------------- #

def _addr(row: int, col: int) -> str:
    """单元格地址（**单一真源**：``core/sampling.py::cell_addr``）。"""
    return cell_addr(row, col)


def _is_com_error(value: object) -> bool:
    """COM 返回的错误值是负整数（Excel 错误码）⇒ 识别出来，不当数字用。"""
    return isinstance(value, int) and not isinstance(value, bool) and value < -1


def _recalc(app) -> str:
    """全量重算（按可用性依次尝试，返回实际用的方法名）。"""
    for name in ("CalculateFullRebuild", "CalculateFull", "Calculate"):
        fn = getattr(app, name, None)
        if fn is None:
            continue
        try:
            fn()
            return name
        except Exception:  # noqa: BLE001 - 换下一种方式
            continue
    return "（无可用重算方法）"


def _compare_group(group: dict, cells: list[str], app, wb) -> dict:
    """对一组里的若干格做对拍，返回 ``{"same": n, "diffs": [...]}``。"""
    result = {"same": 0, "diffs": [], "skipped": 0}
    sheet = wb.Worksheets(group["sheet"])
    patched: list[str] = []
    for coord in cells:
        f = sheet.Range(coord).Formula
        if not isinstance(f, str) or "RAND" not in f.upper():
            result["skipped"] += 1
            continue
        f2 = re.sub(r"RAND\s*\(\s*\)", str(RAND_CONST), f, flags=re.IGNORECASE)
        if "RAND" in f2.upper():
            result["skipped"] += 1        # 别的随机函数形态 ⇒ 跳过，不猜
            continue
        sheet.Range(coord).Formula = f2
        patched.append(coord)
    if not patched:
        return result
    _recalc(app)
    for coord in patched:
        f = sheet.Range(coord).Formula
        wps_val = sheet.Range(coord).Value2
        if _is_com_error(wps_val):
            result["skipped"] += 1
            continue
        row, col = parse_ref(coord)

        def resolve(r: int, c: int, _sh=sheet) -> object:
            """从 WPS 读某个格的值（错误值 ⇒ None）。"""
            v = _sh.Range(_addr(r, c)).Value2
            if _is_com_error(v):
                return None
            return v

        ctx = EvalContext(sheet=group["sheet"], row=row, col=col,
                           rand_value=RAND_CONST, resolve=resolve)
        try:
            res = evaluate(f, ctx)
        except UnsupportedShape as exc:
            result["diffs"].append("%s!%s：形态不支持（%s）"
                                    % (group["sheet"], coord, exc))
            continue
        if res.error is not None:
            result["diffs"].append("%s!%s：Python 侧求值报错 %s（WPS=%r）"
                                    % (group["sheet"], coord, res.error, wps_val))
            continue
        if not isinstance(res.value, (int, float)) or isinstance(res.value, bool):
            result["skipped"] += 1
            continue
        mine = float(res.value)
        theirs = float(wps_val)
        tol = max(ABS_TOL, REL_TOL * abs(theirs))
        if abs(mine - theirs) <= tol:
            result["same"] += 1
        else:
            result["diffs"].append("%s!%s：Python=%r WPS=%r（差 %.3g）"
                                    % (group["sheet"], coord, mine, theirs,
                                       mine - theirs))
    return result


def _run_file(src: str, copy: str, groups: list[dict], per_group: int) -> dict:
    """在**同一个子线程**内完成一个文件的全部 COM 操作（开簿 → 对拍 → 收尾）。"""
    import pythoncom

    out = {"groups": [], "error": None, "recalc": None}
    try:
        pythoncom.CoInitialize()
    except Exception:  # noqa: BLE001
        pass
    app = None
    wb = None
    try:
        hooks = _rc.RunHooks()
        app = hooks.start_app()
        try:
            app.Visible = True          # 与生产一致（run_core 也置 True）
        except Exception:  # noqa: BLE001
            pass
        wb = hooks.open_workbook(app, copy, trust_macros=True)
        for g in groups:
            cells = g["cells"][:max(1, per_group)]
            r = _compare_group(g, cells, app, wb)
            out["recalc"] = out["recalc"] or _recalc.__name__
            out["groups"].append({
                "sheet": g["sheet"], "shape_id": g["shape_id"],
                "same": r["same"], "diffs": r["diffs"], "skipped": r["skipped"],
            })
    except Exception as exc:  # noqa: BLE001 - 失败要留痕，不能崩
        out["error"] = repr(exc)
    finally:
        try:
            if wb is not None:
                wb.Close(SaveChanges=False)
        except Exception:  # noqa: BLE001
            pass
        try:
            if app is not None:
                app.Quit()
        except Exception:  # noqa: BLE001
            pass
    return out


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    """对拍主流程：分组 → 真机逐格比对 → 汇总判定（0 通过 / 1 判红 / 2 跳过）。"""
    ap = argparse.ArgumentParser(description="A 层求值器真机对拍（vs WPS）")
    ap.add_argument("--per-group", type=int, default=DEFAULT_PER_GROUP,
                    help="每组取多少格（默认 %d）" % DEFAULT_PER_GROUP)
    ap.add_argument("--selftest", action="store_true", help="纯 CPU 自检（不需要 WPS）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    groups = scan_groups()
    if not groups:
        log("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2
    log("分组：%d 组（形态 × 表 × 参数实例）" % len(groups))

    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        log("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    work = tempfile.mkdtemp(prefix="_sampling_eval_")
    total_same = 0
    total_diff = 0
    total_skip = 0
    all_diffs: list[str] = []
    try:
        by_file: "collections.OrderedDict[str, list[dict]]" = collections.OrderedDict()
        for g in groups:
            by_file.setdefault(g["path"], []).append(g)
        for src, glist in by_file.items():
            copy = fx.copy_unique(src, work, "sampling_eval")
            log("=== %s（%d 组）===" % (os.path.basename(src), len(glist)))
            res = _guarded(
                lambda s=src, c=copy, g=glist: _run_file(s, c, g, args.per_group),
                900)
            if res is _TIMEOUT:
                log("  ! COM 整体超时 ⇒ 放弃并留痕（不当通过）")
                total_diff += 1
                all_diffs.append("%s：COM 超时" % os.path.basename(src))
            else:
                if res.get("error"):
                    log("  ! COM 异常：%s" % res["error"])
                    total_diff += 1
                    all_diffs.append("%s：%s" % (os.path.basename(src), res["error"]))
                for g in res.get("groups", []):
                    same = g["same"]
                    ndiff = len(g["diffs"])
                    total_same += same
                    total_diff += ndiff
                    total_skip += g["skipped"]
                    all_diffs.extend(g["diffs"])
                    log("  · %-12s 形态 %s：一致 %d，差异 %d，跳过 %d%s"
                        % (g["sheet"], g["shape_id"][:8], same, ndiff, g["skipped"],
                           ("  ⚠" if ndiff else "")))
            # 🔴 真机纪律：本文件用完必须**完全关闭 WPS**（同名文件不得跨用例占用）
            q = quiesce_wps(paths=[copy], timeout=60)
            if not q.get("ok"):
                log("  ! WPS 未完全退出（%r）⇒ 下一文件不得继续" % (q.get("remaining"),))
                total_diff += 1
                all_diffs.append("WPS 未完全退出：%r" % (q.get("remaining"),))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    log("对拍结果：一致 %d 格，差异 %d 处，跳过 %d 格" % (total_same, total_diff, total_skip))
    if total_same == 0:
        log("FAIL  一致数为 0 ⇒ 判据失效（不得当作通过）")
        return 1
    for d in all_diffs[:20]:
        log("  · %s" % d)
    if total_diff:
        log("FAIL  存在差异 ⇒ Python 求值器与 WPS 不等价")
        return 1
    log("PASS  Python 求值器与 WPS 逐格一致（%d 格）" % total_same)
    return 0


def _selftest() -> int:
    """纯 CPU 自检：形状/引用抽取/常量替换这三步必须是对的。"""
    import json

    problems: list[str] = []
    fixture = os.path.join(_HERE, "fixtures", "sampling_shapes.json")
    if not os.path.exists(fixture):
        log("  FAIL 夹具不在场：%s" % fixture)
        return 1
    with open(fixture, encoding="utf-8") as fh:
        shapes = json.load(fh)["shapes"]
    # ① 引用抽取：必须拿到公式引用到的**基线格**
    #    ⚠ ``OFFSET(F2,0,-2)`` 只**字面**引用 F2；目标格（D2）由求值器自己算
    #      ⇒ 引用数可以是 1（支撑轴力形态就是如此）⇒ 不许按"必须 ≥2"来判。
    for shape in shapes:
        refs = extract_refs(shape["formula"])
        if not refs:
            problems.append("引用抽取为空：%s" % shape["name"])
            continue
        if not all(re.fullmatch(r"[A-Z]{1,3}\d+", r) for r in refs):
            problems.append("引用抽取里混进了非单元格：%r（%s）" % (refs, shape["name"]))
    # ② 形态识别：夹具里的形态必须**认识**（否则对拍无从下手）
    for shape in shapes:
        if classify(shape["formula"]) != shape["name"]:
            problems.append("形态识别失败：%s（%s）" % (shape["name"], shape["shape_id"]))
    # ③ 常量替换：``RAND()`` 必须被换成常量且**不留 RAND**
    f = shapes[0]["formula"]
    f2 = re.sub(r"RAND\s*\(\s*\)", "0.375", f, flags=re.IGNORECASE)
    if "RAND" in f2.upper():
        problems.append("常量替换失败：%r" % f2)
    for p in problems:
        log("  FAIL %s" % p)
    if problems:
        log("----- 结果：FAIL -----")
        return 1
    log("  判别力自检：引用抽取 / 形态识别 / 常量替换 三类均符合预期 ✓")
    log("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
