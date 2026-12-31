# -*- coding: utf-8 -*-
"""真机对照：**宏插列** vs **Python 插列 + Python 填值**（T2 阶段 2 · B 层 切片①/③）。

为什么要有这个套件
------------------
阶段 2 的提案口径是「**优先用 WPS 的原生 Insert**（它把引用平移做对了）⇒ 新路径只负责
'检测 + 填值'」。本套件就是那句口径的**可执行**验证：

* **A 轨（现状）**：宏 ``MF_AppendNextDateColumn`` 自己插列**并**自己填值；
* **B 轨（新路径）**：
  - 切片①（§105）：``core/column_insert.py`` —— **Python 检测**插入点 +
    **WPS 原生 ``Range(col).EntireColumn.Insert()``** + 写行 1 表头序列号；
  - 切片③（§110）：``core/column_prefill.py`` —— 新列的**值**由 **Python 侧**填
    （复用 A 层既有的 ``sampling_plan``/``sampling_apply`` ⇒ **一条新语义都不加**）
    ⇒ **B 轨不再调宏的预填**（切片②时它调的是宏的零参包装 ``MF_PrefillNewColumn``）；
* **比**：两轨的产物**逐格比** ⇒ ① 日期段序列（硬判据）② 公式逐格（结构等价）
  ③ 值逐格（只允许落在新插入列）④ 差集如实报告。

⚠ **值不可跨轨比对**（切片③起更要当心）：A 轨写的是 **WPS 自己 ``RAND()``** 的值，
B 轨写的是 **Python 侧确定性种子**的值 ⇒ 数值必然不同（**这不是缺陷**）
⇒ 可比的只有「**哪些行有值**」（覆盖范围）——该判据保持**严格相等**，
不因实现换了一套求值器就放水（放水 = 假绿）。

⚠ **差集只报告、不判红**：差集里"宏多做的事"（逐格预填、块头行日期、
速率公式修正）正是阶段 2 的活儿 ⇒ 它们是**预期**的，不是缺陷。
⇒ 硬判据共**三条**（口径见 ``compare_products`` 的 docstring）：
① **日期段序列必须逐项一致**（不一致 = 两轨插到了不同位置 ⇒ Python 的检测与宏
**不同源**）② **公式逐格一致** ③ **字面值差异只允许落在新插入列**
④ **新列「有值的行集合」两轨一致** + **B 轨新列非空**（预填覆盖范围一致）。
⚠ 判据 ② 的前提是**两轨跑同一条后处理链**（B 轨补调 ``MF_FixRateFormula``）：
补调前公式差 12~14 格/表，**差点被误读成「结构不等价」** ⇒ 那是"后处理不同"
⇒ 补调后归零，② 才成立。
⚠ B 轨**仍依赖宏的后处理**（速率修正）⇒ 阶段 2 终局（完全脱离宏）**未达成**
（那是阶段 3 的事）；本套件证明的是「**插列 + 填值**这两步可由 Python 承担」。

⚠ **本层不带来性能收益**（真机实测：宏里 ``EntireColumn.Insert()`` 只占 ~34ms，
   慢的是插列之后的逐格占位填充 889ms）⇒ 本层的价值是**让新路径不依赖 JSA 宏的插列
   与预填**（为阶段 3「脱离 WPS 宏」铺路），**不是**提速。

跑法（需真机 WPS，机器须空闲；约 2~4 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_b_layer_insert.py
    web/backend/.venv/Scripts/python.exe tests/verify_b_layer_insert.py --selftest  # 纯 CPU

退出码：0 = 通过；1 = 判红；2 = 环境不具备（显式 SKIP，**不是**通过）。
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印 "⇒/✓/✗" 会 UnicodeEncodeError
# ⇒ 脚本**崩在打印上**（与"判红"不可分）。
try:
    import sys as _sys
    for _s in (_sys.stdout, _sys.stderr):
        getattr(_s, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402
import openpyxl  # noqa: E402
from _wps_quiesce import quiesce_wps  # noqa: E402

from monitor_tool.core import column_insert as ci  # noqa: E402
from monitor_tool.core import column_prefill as cp  # noqa: E402
from monitor_tool.core import sampling_wiring as sw  # noqa: E402

#: 日期段判据**一律取生产单源**（§128 · N1）。
#: 本套件此前自己抄了一份 `_is_date_value` + `_date_run_from_row1`（与
#: `core/sampling_wiring.py` 的函数体**逐字相同**）⇒ 生产改了口径（如日期序列号
#: 边界 20000/80000）对照测试**不会红** —— 那是「测试与生产不同源」的假绿形态。
#: 现在两轨比对用的就是生产那份 ⇒ 判别力由 `tests/test_sampling_wiring.py` 的
#: 边界探针 + 本套件的 `--selftest` 共同钉住。
_first_date_run = sw.first_date_run_from_row1

#: 生产汇总表（与 A 层真机验收同主体：灰度名单里的「垂直位移」在这张表上）。
SUBJECT_PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
SUBJECT_STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")

#: 逐轮宏名（与 ``core/run_rounds.py::APPEND_NEXT_MACRO`` 同名）。
APPEND_MACRO = "MF_AppendNextDateColumn"

#: 参与比较的行（行 1 = 表头/块头，其后是数据行）。
COMPARE_ROWS = 8


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 读盘：日期段 + 逐格内容
#   日期段的判据不在这里 —— 见上方 `_first_date_run`（生产单源）。
# --------------------------------------------------------------------------- #
def _sheet_grid(path: str, sheet: str) -> tuple[list, list, int]:
    """读某张表的 (行 1 文本, 前 N 行文本块, 最大列号)。

    ⚠ **用 ``data_only=False``**（拿公式文本而非缓存值）⇒ 公式格在两轨里都是
    **文本** ⇒ 可逐字比；只有"宏写了字面值、Python 没写"的格（预填/块头）
    才会出现值差异 ⇒ 差集因此是**可分类**的。
    """
    wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
    try:
        if sheet not in wb.sheetnames:
            return [], [], 0
        ws = wb[sheet]
        row1: list = []
        block: list = []
        ncol = 0
        for i, row in enumerate(ws.iter_rows(min_row=1, max_row=COMPARE_ROWS, values_only=True)):
            vals = list(row)
            ncol = max(ncol, len(vals))
            if i == 0:
                row1 = vals
            else:
                block.append(vals)
        return row1, block, ncol
    finally:
        wb.close()


def _cell_text(v) -> str:
    if v is None:
        return ""
    return str(v)


# --------------------------------------------------------------------------- #
# 两轨
# --------------------------------------------------------------------------- #
def _run_macro_track(path: str) -> tuple[str | None, str]:
    """A 轨：跑逐轮宏（宏自己插列）。返回 (宏追加的日期, 说明)。"""
    import win32com.client

    from monitor_tool.core.com_support import ensure_late_binding

    ensure_late_binding()
    app = None
    wb = None
    try:
        app = win32com.client.DispatchEx("Ket.Application")
        app.Visible = False
        app.DisplayAlerts = False
        wb = app.Workbooks.Open(path)
        wb.Activate()
        ret = app.Run(APPEND_MACRO)
        try:
            wb.Save()
        except Exception as exc:  # noqa: BLE001
            return None, "保存失败：%r" % (exc,)
        return (str(ret) if ret is not None else None), "宏轨完成（宏返回 %r）" % (ret,)
    except Exception as exc:  # noqa: BLE001 - 失败要留痕，不能崩
        return None, "宏轨异常：%r" % (exc,)
    finally:
        # ⚠ 显式分开写：原先写成 `closer is wb.Close` 判分支 —— **绑方法每次取都是
        #   新对象** ⇒ 该比较恒为假 ⇒ Close 走了「默认保存」分支（真机红线：可能
        #   把未预期的改动落盘）。改成显式两步，与 B 轨同款。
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


def _run_python_track(path: str, date_str: str) -> tuple[list, str, dict]:
    """B 轨：Python 检测 + WPS 原生 Insert + 写表头 + **Python 侧填值**。

    返回 (插入清单, 说明, **按护栏拒绝的表 {表名: 原因}**)。

    ⚠ 插列后**照旧调一次宏的 ``MF_FixRateFormula``**（与宏轨同样的后处理）⇒
    两轨的**公式**才能逐格比较（速率修正会改写「变化速率/本次变量/上次时间」那几列，
    不补这一步就没有可比性）。⚠ 这意味着 B 轨**仍依赖宏的后处理**
    （阶段 2 的终局是"脱离宏"，那是阶段 3 的事）—— 本切片要证明的是
    「**插列 + 填值**这两步可以由 Python 自己做」（切片③起，填值也不再调宏）。

    ⚠ **填值的值与宏轨不可逐格比**：宏轨写的是 **WPS 自己 ``RAND()``** 算出的值，
    B 轨写的是 **Python 侧确定性种子**算出的值 ⇒ 数值必然不同（这不是缺陷）
    ⇒ 可比的只有「**哪些行有值**」（预填覆盖范围）。
    """
    import win32com.client

    from monitor_tool.core.com_support import ensure_late_binding

    try:
        d = datetime.date.fromisoformat(date_str)
    except Exception:  # noqa: BLE001
        return [], "日期解析失败：%r" % (date_str,)

    ensure_late_binding()
    app = None
    wb = None
    done: list = []
    sheets: dict = {}
    refused: dict = {}
    try:
        app = win32com.client.DispatchEx("Ket.Application")
        app.Visible = False
        app.DisplayAlerts = False
        wb = app.Workbooks.Open(path)
        wb.Activate()
        for ws in wb.Worksheets:
            name = str(getattr(ws, "Name", "") or "")
            if name.startswith("_"):
                continue
            col = ci.insert_point_of(ws)
            if col is None:
                continue
            ok, why = ci.insert_date_column(ws, col, d)
            if ok:
                done.append({"sheet": name, "col": col})
                sheets[name] = ws
            else:
                refused[name] = why
                log("    B 轨跳过 %s 第 %d 列：%s" % (name, col, why))
        # ---- 切片③：新列的**值**由 **Python 侧**填（不再调宏的零参预填）----
        # ⚠ 顺序与宏的追加路径同款：插列 → 填值 → 速率修正。
        # ⚠ 种子固定 ⇒ 同一次运行的 B 轨结果**可复算**（RAND 不可复现 ⇒ 值不可跨轨比）。
        seed = "b3-e2e-%s" % date_str
        for item in done:
            rep = cp.fill_new_column(sheets[item["sheet"]], item["sheet"],
                                     item["col"], seed=seed)
            log("    B 轨填值 %s 第 %d 列：%s"
                % (item["sheet"], item["col"], rep.summary()))
            if not rep.ok:
                log("    ⚠ %s 填值未成功 ⇒ 该表新列将没有值" % item["sheet"])
        # 与宏轨同样的后处理：速率公式按实际间隔天数修正（否则两轨公式不可比）
        try:
            msg = app.Run("MF_FixRateFormula")
            log("    B 轨补调 MF_FixRateFormula：%r" % (msg,))
        except Exception as exc:  # noqa: BLE001
            log("    B 轨调 MF_FixRateFormula 失败：%r（公式将不可比）" % (exc,))
        wb.Save()
        return done, "Python 轨完成（插入 %d 张表，按护栏拒绝 %d 张）" % (
            len(done), len(refused)), refused
    except Exception as exc:  # noqa: BLE001
        return done, "Python 轨异常：%r" % (exc,), refused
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


# --------------------------------------------------------------------------- #
# 比对
# --------------------------------------------------------------------------- #
def compare_products(path_a: str, path_b: str,
                     b_refused: dict | None = None) -> dict:
    """比两轨产物。返回 ``{硬判据, 差集清单, 逐表明细}``。

    **比对范围 = 监测表**（两轨里**有日期段**的表）⇒ 辅助表（天气/配置）与
    ``_RunLog``（运行日志表，内容是时间戳，天然不同）**不参与逐格比**。

    三条硬判据（缺一即判红）：
    ① **日期段序列**逐项一致（⇒ Python 的检测与宏的 ``appendCol`` 同源）；
    ② **公式**逐格一致（⇒ 引用平移结果与宏**完全一样** —— 这是"原生 Insert 够用"的证明；
       前提是两轨都跑过同一个后处理（速率修正），否则这几列必然不同）；
    ③ **字面值**差异**只允许落在新插入列**（⇒ 那是「新列的值」本身；
       落在别处 = 结构性差异 ⇒ 判红）。

    :param b_refused: ``{表名: 原因}`` —— **B 轨按护栏拒绝**的表（切片③起有
       「双块表拒绝」：块 2 的块头行日期本轮未实现 ⇒ 拒绝而不是写半残表）。
       ⇒ 这些表**不参与逐格比**，但**必须如实报告**（不是静默跳过）：
       两轨在这些表上的产物**本来就不该一样**（宏插了、B 轨没插）。
       ⚠ 其余表**一条硬判据都不放宽**。
    """
    refused = dict(b_refused or {})
    wb_a = openpyxl.load_workbook(path_a, data_only=False, read_only=True)
    wb_b = openpyxl.load_workbook(path_b, data_only=False, read_only=True)
    out: dict = {"hard": [], "diff": [], "sheets": {}, "refused": refused}
    try:
        common = [s for s in wb_a.sheetnames if s in wb_b.sheetnames]
        for sheet in common:
            if sheet in refused:
                out["diff"].append({"sheet": sheet, "formula_diffs": 0,
                                    "value_diffs": 0, "refused": refused[sheet]})
                continue
            a1, ablock, ancol = _sheet_grid(path_a, sheet)
            b1, bblock, bncol = _sheet_grid(path_b, sheet)
            run_a = _first_date_run(a1)
            run_b = _first_date_run(b1)
            if not run_a and not run_b:
                continue          # 辅助表 / 日志表 ⇒ 不参与逐格比
            new_col_a = run_a[-1] if run_a else 0
            new_col_b = run_b[-1] if run_b else 0
            sheet_diff = {"new_col_a": new_col_a, "new_col_b": new_col_b,
                          "formula_diffs": 0, "value_diffs": 0,
                          "value_diffs_outside_new_col": 0,
                          "new_col_value_diffs": 0,
                          "samples": []}
            # ① 硬判据：日期段序列必须逐项一致
            if run_a != run_b:
                out["hard"].append("%s：日期段序列不一致（A 末三项 %r / B 末三项 %r）"
                                   % (sheet, run_a[-3:], run_b[-3:]))
            # ②③ 逐格比（前 COMPARE_ROWS 行）
            ncol = max(ancol, bncol)
            rows_a = [a1] + list(ablock)
            rows_b = [b1] + list(bblock)
            for r in range(len(rows_a)):
                ra = rows_a[r] if r < len(rows_a) else []
                rb = rows_b[r] if r < len(rows_b) else []
                for c in range(ncol):
                    va = ra[c] if c < len(ra) else None
                    vb = rb[c] if c < len(rb) else None
                    if _cell_text(va) == _cell_text(vb):
                        continue
                    col_no = c + 1
                    is_formula = (isinstance(va, str) and va.startswith("=")) or \
                                (isinstance(vb, str) and str(vb).startswith("="))
                    if is_formula:
                        sheet_diff["formula_diffs"] += 1
                    else:
                        sheet_diff["value_diffs"] += 1
                        if abs(col_no - new_col_a) > 1:
                            sheet_diff["value_diffs_outside_new_col"] += 1
                        else:
                            # 新列自身的**字面值**差异（切片③起**必然 > 0**：
                            # A 轨写 WPS 的 RAND 当期值、B 轨写 Python 种子值
                            # ⇒ 不是缺陷 ⇒ 只统计、只报告，**不判红**）
                            sheet_diff["new_col_value_diffs"] += 1
                    if len(sheet_diff["samples"]) < 8:
                        sheet_diff["samples"].append(
                            "行%d 列%d：A=%r B=%r%s"
                            % (r + 1, col_no, va, vb,
                               "（A 的新列 %d 附近）" % new_col_a
                               if abs(col_no - new_col_a) <= 1 else ""))
            out["sheets"][sheet] = sheet_diff
            # ④ 新列的**有值行集合**两轨必须一致（预填覆盖范围一致）
            #    ⚠ 值本身**不可跨轨比对**：A 轨写的是 WPS 的 ``RAND()`` 当期值、
            #      B 轨写的是 Python 侧确定性种子的值 ⇒ 数值必然不同（不是缺陷）
            #      ⇒ 只比「哪些行有值」。
            def _rows_with_value(rows, col_no):
                got = set()
                if col_no <= 0:
                    return got
                for r in range(1, len(rows)):          # r=0 是表头行（表头是日期，不是数据）
                    vals = rows[r]
                    v = vals[col_no - 1] if col_no - 1 < len(vals) else None
                    if v is not None and str(v).strip() != "":
                        got.add(r + 1)
                return got

            rows_val_a = _rows_with_value(rows_a, new_col_a)
            rows_val_b = _rows_with_value(rows_b, new_col_b)
            sheet_diff["rows_with_value_a"] = sorted(rows_val_a)
            sheet_diff["rows_with_value_b"] = sorted(rows_val_b)
            if new_col_a > 0 and rows_val_b != rows_val_a:
                out["hard"].append(
                    "%s：新列「有值的行集合」不一致（A=%s / B=%s）⇒ 预填覆盖范围不同"
                    % (sheet, sorted(rows_val_a), sorted(rows_val_b)))
            if new_col_b > 0 and not rows_val_b:
                out["hard"].append("%s：B 轨新列**一个值都没有** ⇒ 预填没执行" % sheet)
            # ② 硬判据：公式必须逐格一致
            if sheet_diff["formula_diffs"]:
                out["hard"].append("%s：公式差异 %d 格（⇒ 引用平移结果与宏不同源）"
                                   % (sheet, sheet_diff["formula_diffs"]))
            # ③ 硬判据：字面值差异只允许落在新插入列
            if sheet_diff["value_diffs_outside_new_col"]:
                out["hard"].append("%s：新插入列之外还有 %d 格字面值差异（结构性差异）"
                                   % (sheet, sheet_diff["value_diffs_outside_new_col"]))
            # 差集汇总（**不判红**）：宏多做的事 = 阶段 2 其余切片/后处理的活儿清单
            if sheet_diff["formula_diffs"] or sheet_diff["value_diffs"]:
                out["diff"].append({
                    "sheet": sheet,
                    "formula_diffs": sheet_diff["formula_diffs"],
                    "value_diffs": sheet_diff["value_diffs"],
                    "new_col_value_diffs": sheet_diff["new_col_value_diffs"],
                    "samples": sheet_diff["samples"],
                })
    finally:
        wb_a.close()
        wb_b.close()
    return out


def _check_subject(label: str, src: str) -> tuple[list, dict]:
    """跑完一个主体的两轨比对，返回 (问题列表, 比对结果)。"""
    problems: list[str] = []
    work = tempfile.mkdtemp(prefix="_blayer_")
    # 【F4 预防层】两份副本用**唯一文件名**（真机红线：同名文件不能同时打开）
    path_a = fx.copy_unique(src, work, "blayer_macro")
    path_b = fx.copy_unique(src, work, "blayer_python")
    try:
        # B 层开关：**只在 Python 轨打开**（A 轨是现状，不受影响）
        # ⚠ 切片③起有**两个**开关：插列（column_insert）与填值（column_prefill）
        #   ⇒ 两个都开才是一条完整的 B 轨（只开一个 ⇒ 新列空着 ⇒ 硬判据会判红）。
        ci.B_LAYER_INSERT_ENABLED = True
        cp.B_LAYER_PREFILL_ENABLED = True
        try:
            date_str, why = _run_macro_track(path_a)
            log("  A 轨（宏插列）：%s" % why)
            if not date_str:
                problems.append("%s：宏轨没返回追加日期（%s）⇒ 没法两轨对照" % (label, why))
                return problems, {}
            done, why2, refused = _run_python_track(path_b, date_str)
            log("  B 轨（Python 插列 + Python 填值）：%s" % why2)
            if not done:
                problems.append("%s：Python 轨一列都没插（%s）" % (label, why2))
                return problems, {}
        finally:
            ci.B_LAYER_INSERT_ENABLED = False
            cp.B_LAYER_PREFILL_ENABLED = False

        rep = compare_products(path_a, path_b, refused)
        for p in rep["hard"]:
            problems.append("%s：%s" % (label, p))
        log("    比对：%d 张表，差集 %d 张表" % (len(rep["sheets"]), len(rep["diff"])))
        for d in rep["diff"]:
            if d.get("refused"):
                log("      · %s：**B 轨按护栏拒绝**（%s）⇒ 不参与逐格比"
                    % (d["sheet"], d["refused"]))
                continue
            log("      · %s：公式差异 %d 格 / 字面值差异 %d 格（其中**新列内** %d 格）"
                % (d["sheet"], d["formula_diffs"], d["value_diffs"],
                   d.get("new_col_value_diffs", 0)))
            for s in d["samples"][:4]:
                log("          %s" % s)
        return problems, rep
    finally:
        # 🔴 真机纪律：完全关闭 WPS（实例会跨用例存活）
        try:
            q = quiesce_wps(paths=[path_a, path_b])
            if not q.get("ok"):
                problems.append("%s：WPS 未完全退出（%r）" % (label, q.get("remaining")))
        except Exception as exc:  # noqa: BLE001
            problems.append("%s：关闭 WPS 失败（%r）" % (label, exc))
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 纯 CPU 自检
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    """纯 CPU 判别力自检：比对面（``_first_date_run``）必须能分辨
    「日期段一致 / 不一致」与「公式差异 / 字面值差异」。

    ⚠ 真机闸门也要有自检：真机跑一趟要几分钟，"判据恒绿"与"产品真好"在输出上
    **长得一样**。
    """
    problems: list[str] = []
    import datetime as _dt

    # 日期段：连续段 + 断点
    vals = [44047, 44048, 44049, None, 44050]
    if _first_date_run(vals) != [1, 2, 3]:
        problems.append("日期段识别失效（连续段）: %r" % (_first_date_run(vals),))
    # 断点后不再算（分析区派生日期不能进来）
    if _first_date_run([44047, 44048, None, 44049]) != [1, 2]:
        problems.append("日期段识别失效（断点）: %r"
                        % (_first_date_run([44047, 44048, None, 44049]),))
    # 文本表头不算日期
    if _first_date_run(["点号", "城市", "天气"]) != []:
        problems.append("文本表头被误判成日期列")
    # 日期对象也算
    if _first_date_run([_dt.date(2020, 8, 8)]) != [1]:
        problems.append("date 对象未被认成日期列")
    # 序列号在 20000~80000 之外不算（与宏同口径）
    if _first_date_run([19999, 80001]) != []:
        problems.append("序列号边界判定与宏不一致")
    if _first_date_run([20001, 79999]) != [1, 2]:
        problems.append("序列号合法区间判定失效")
    # 边界是**开区间** ⇒ MIN/MAX 本身不算日期（宏 ``(20000 < v < 80000)`` 同口径）。
    # ⚠ 这里刻意写**字面量**、不从生产常量 `sw.DATE_SERIAL_MIN/MAX` 派生：
    #   从常量派生的探针是**恒真**的（改常量它跟着改 ⇒ 永不判红），等于假覆盖。
    #   §128 · N1 的变异实证就靠这两条 —— 把生产 `DATE_SERIAL_MAX` 80000 改成 80001，
    #   本自检当场判红（改 `DATE_SERIAL_MIN` 同理）。
    if _first_date_run([20000, 80000]) != []:
        problems.append("序列号边界开区间失效（20000/80000 本身被当成日期列）")

    # A-1 目标形态「生成列为空且上期有值」：合成双轨工作簿，验证判据能抓到
    # B 轨未沿用上期值（有值行集合不一致），补齐后放行。
    tmpd = tempfile.mkdtemp(prefix="_blayer_selftest_")
    try:
        def _write(path, new_value):
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "位移"
            ws.append(["点号", 44047, 44048, 44049, 44050])
            ws.append(["A1", 1.0, 1.0, 1.0, 1.0])
            ws.append(["A2", 7.5, 7.5, 7.5, new_value])
            wb.save(path)
            wb.close()

        pa = os.path.join(tmpd, "a.xlsx")
        pb_miss = os.path.join(tmpd, "b_miss.xlsx")
        pb_fill = os.path.join(tmpd, "b_fill.xlsx")
        _write(pa, 7.5)
        _write(pb_miss, None)
        _write(pb_fill, 7.5)
        rep_miss = compare_products(pa, pb_miss)
        if not any("有值的行集合" in h for h in rep_miss.get("hard", [])):
            problems.append("A-1 目标形态：B 轨未沿用上期值时未判红（覆盖范围判据失效）")
        rep_fill = compare_products(pa, pb_fill)
        if rep_fill.get("hard"):
            problems.append("A-1 目标形态：补齐沿用上期值后竟判红：%r"
                            % (rep_fill.get("hard"),))
    finally:
        import shutil
        shutil.rmtree(tmpd, ignore_errors=True)

    if problems:
        for p in problems:
            log("  FAIL %s" % p)
        log("==== 自检: FAIL（判据本身不可信）====")
        return 1
    log("==== 自检: ALL PASS（日期段/日期值判据的判别力成立）====")
    return 0


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        description="真机对照：宏插列 vs Python 插列+填值（B 层切片①/③）")
    ap.add_argument("--std", action="store_true", help="用标准模板（默认用生产汇总表）")
    ap.add_argument("--selftest", action="store_true", help="纯 CPU 判别力自检")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    src = SUBJECT_STD if args.std else SUBJECT_PROD
    if not os.path.isfile(src):
        log("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2

    problems: list[str] = []
    log("=== B 层对照：宏插列 vs Python 插列（%s）===" % os.path.basename(src))
    problems, rep = _check_subject("标准模板" if args.std else "生产汇总表", src)

    log("")
    if problems:
        log("==== 总判定: FAIL ====")
        for p in problems:
            log("  · %s" % p)
        return 1
    log("==== 总判定: ALL PASS ====")
    log("  · 硬判据：两轨的**日期段序列逐项一致**（⇒ Python 的检测与宏的 appendCol 同源）")
    if rep.get("diff"):
        log("  · 差集（**如实报告、不判红** —— 这些正是阶段 2 其余切片/后处理要补的活儿）：")
        for d in rep["diff"]:
            log("      %s：公式差异 %d 格 / 字面值差异 %d 格"
                % (d["sheet"], d["formula_diffs"], d["value_diffs"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
