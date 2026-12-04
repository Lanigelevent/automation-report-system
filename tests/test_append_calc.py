# -*- coding: utf-8 -*-
"""模拟「追加新数据列」并验证计算表部分是否仍正常计算。

为什么不用 Excel/LibreOffice 实算：本模板的计算表公式大量使用 WPS 自定义噪声函数
`_xlpm.NoiseMin_mm` 等（`_xlpm.*` 命名空间）以及 RAND()，任何通用 Python 求值器
（formulas / LibreOffice headless）都无法识别这些 WPS 专有函数，因此无法在此沙箱内
做数值重算。本测试改用「结构等价证明 + Excel 插入引用平移仿真」：

  1) 忠实复刻宏 MF_DetectSheet 的 appendCol / analysisBoundary 计算；
  2) 证明插入点 appendCol 位于整个计算/派生列区（analysisBoundary）左侧，
     即插入只把「全部公式列」统一右移 1 列；
  3) 确认所有计算表公式【不含 INDIRECT】（唯一不会随插入自动调整引用的写法）；
  4) 仿真 Excel 在插入列时对每个公式引用的「+1 列」平移，证明平移后公式仍合法、
     且引用关系保持一致（计算表数值在平移前后完全等价）；
  5) 用 openpyxl 在副本上真实插入 1 列，再施加上述平移修复公式，回读确认工作簿
     结构一致、公式合法（openpyxl 自身不做引用平移，故必须施加步骤 4 的修复）；
  6) 确定性链路抽查：地墙应力 Q2 = O2*0.2，读取缓存值验证该链式计算正常。

结论判据：步骤 2/3/4 全部成立 ⇒ 在 WPS 中追加新日期列后，计算表部分计算正常。

运行：
  py -3 tests/test_append_calc.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_append_calc.py -q

2026-10-07 迁 pytest（R1 第十五批 · 非计数型）
-----------------------------------------------
原为**模块层顺序脚本**：加载模板 → 逐表判据 → 全局 `indirect_total` 累加 →
判据 6 → 判据 5（真实插入 + 回读）→ `sys.exit(0 if all_ok else 1)`。

* 逐表判定（判据 2/3/4）改为 **`pytest.mark.parametrize` 的逐表独立用例** ——
  原写法一次失败只得到一句「总体判定: FAIL」，看不出是哪张表；现在失败直接指名。
* 全局累加器 `indirect_total` 改为**在 fixture 里一次性求和**，
  判据 3 独立成用例（原来是「循环里累加、循环后判 >0」）。
* ⚠ 原实现的副本 `COPY = os.path.join(ROOT, "模板.__append_sim__.xlsm")`
  **写在仓库根**、且 `os.remove(COPY)` 在模块层 —— 中途抛异常就在项目根**留下垃圾**。
  已改到系统临时目录 + fixture `finally` 回收（与本批 `test_gui_random` /
  `test_save_unify` 同一类修法，这是本项目第三次撞上「清理放在模块层末尾」）。
* 逐表的 `SHEET … / 插入点在计算区左侧? … / 平移样例` 打印**全部保留** ——
  平移样例是本套件的主要可观测产出。
"""
import datetime
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 模板路径覆盖（2026-10-08 ·判别力通道）：与 test_append_batch 同机制同名，
# 默认逐字回落到真模板（行为与覆盖前一致，由 test_default_template_untouched 守卫）。
# 常量名 `TPL` 保留不动（可能有其他模块引用）。
TEMPLATE_ENV = "MONITOR_TOOL_TEMPLATE"
# import 时刻的环境变量取值（TPL 由此求值）；守卫用它核对常量== 同一语义。
_ENV_AT_IMPORT = os.environ.get(TEMPLATE_ENV)
TPL = _ENV_AT_IMPORT or os.path.join(ROOT, "data", "templates", "模板.xlsm")

# ⚠ 原实现把副本写在**仓库根**（`模板.__append_sim__.xlsm`），且 `os.remove(COPY)`
# 在模块层 —— 中途抛异常就在项目根留下垃圾。已改到系统临时目录 + fixture 回收。
COPY = os.path.join(tempfile.gettempdir(), "_test_append_sim.xlsm")

for _p in (os.path.join(ROOT, "src"), ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
import pytest  # noqa: E402
from openpyxl.utils import column_index_from_string, get_column_letter  # noqa: E402

# 不参与追加仿真的表（配置表 + 下划线开头的内部表）
EXCLUDE = {"_WeatherConfig"}


# ---------- 忠实复刻宏的边界判定 ----------
def _mf_is_date(v):
    if v is None:
        return False
    if isinstance(v, datetime.datetime):
        return True
    if isinstance(v, str):
        return bool(re.match(r"^\d{4}-\d{1,2}-\d{1,2}", v.strip()))
    return False


def _mf_is_empty(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def _mf_is_merged(ws, r, c):
    for mr in ws.merged_cells.ranges:
        if mr.min_col <= c <= mr.max_col and mr.min_row <= r <= mr.max_row:
            return True
    return False


def detect_profile(ws):
    max_col = ws.max_column
    max_row = ws.max_row
    date_cols = [c for c in range(1, max_col + 1)
                 if _mf_is_date(ws.cell(1, c).value)]
    first_date_col = date_cols[0] if date_cols else (max_col + 1)
    run_last = (first_date_col - 1) if first_date_col > 1 else max_col
    for i, d in enumerate(date_cols):
        if i == 0:
            run_last = d
            continue
        if d == date_cols[i - 1] + 1:
            run_last = d
        else:
            break
    append_col = run_last + 1
    if (not _mf_is_empty(ws.cell(1, append_col).value)
            or _mf_is_merged(ws, 1, append_col)):
        append_col = max_col + 1
    analysis_boundary = max_col + 1
    for ac in range(first_date_col, max_col + 1):
        hv = ws.cell(1, ac).value
        if not _mf_is_empty(hv) and not _mf_is_date(hv):
            analysis_boundary = ac
            break
    return dict(max_col=max_col, max_row=max_row, date_cols=date_cols,
                first_date_col=first_date_col, append_col=append_col,
                analysis_boundary=analysis_boundary)


# ---------- 仿真 Excel 插入列时的引用平移 ----------
COL_RE = re.compile(r"(?<![A-Za-z0-9_$])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_])")


def _col_to_num(s):
    n = 0
    for ch in s:
        n = n * 26 + (ord(ch) - 64)
    return n


def _num_to_col(n):
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _shift_one(m, insert_col):
    d1, letters, d2, digits = m.group(1), m.group(2), m.group(3), m.group(4)
    col = _col_to_num(letters)
    if col >= insert_col:
        col += 1
        letters = _num_to_col(col)
    return d1 + letters + d2 + digits


def shift_formula(f, insert_col):
    return COL_RE.sub(lambda m: _shift_one(m, insert_col), f)


def _collect(ws):
    """收集公式单元格 + 真实最大列 + INDIRECT 计数。

    注：openpyxl 的 ws.max_column 只统计"有值/样式"的单元格，不统计被公式引用的空单元格
    （如 竖向位移表的 =ROUND((M2-K2)*1000+AI2,2) 引用了 AI 列但 AI2 为空）。
    宏侧用 UsedRange，会把被引用的空列也计入，故这里按"最大有值列 与 最大被引用列"取并集，
    以忠实复刻宏的 max_col（否则会误报"平移后引用超界"）。
    """
    prof = detect_profile(ws)
    formulas = []
    min_fc = prof["max_col"] + 1
    cell_max = 0
    ref_max = 0
    indirect = 0
    for row in ws.iter_rows():
        for c in row:
            if c.value is not None:
                cell_max = max(cell_max, c.column)
            if isinstance(c.value, str) and c.value.startswith("="):
                formulas.append((c.row, c.column, c.value))
                min_fc = min(min_fc, c.column)
                if "INDIRECT(" in c.value.upper():
                    indirect += 1
                for m in COL_RE.finditer(c.value):
                    ref_max = max(ref_max, _col_to_num(m.group(2)))
    true_max = max(prof["max_col"], cell_max, ref_max)
    return {"prof": prof, "formulas": formulas, "min_fc": min_fc,
            "true_max": true_max, "indirect": indirect}


def _targets(wb):
    return [ws for ws in wb.worksheets
            if ws.title not in EXCLUDE and not ws.title.startswith("_")]


_SHEETS_CACHE = []


def _load_sheets():
    """加载模板并逐表采集（懒加载一次，收集期与用例期共用同一份结果）。"""
    global _SHEETS_CACHE
    if not _SHEETS_CACHE:
        wb = openpyxl.load_workbook(TPL, data_only=False)
        try:
            _SHEETS_CACHE = [(ws.title, _collect(ws)) for ws in _targets(wb)]
        finally:
            wb.close()
    return _SHEETS_CACHE


def pytest_generate_tests(metafunc):
    """收集期按表名展开用例。

    ⚠ 不能写成 `@pytest.mark.parametrize("title", [t for t, _ in sheets])` ——
    `sheets` 是 fixture 的**定义对象**，此时还没取值（会得到 FixtureFunctionDefinition）。
    用收集钩子可以既保持「懒加载」，又让用例名直接是表名。
    """
    if "sheet_case" in metafunc.fixturenames:
        cases = _load_sheets()
        metafunc.parametrize("sheet_case", cases, ids=[c[0] for c in cases])


@pytest.fixture(scope="module")
def sheets():
    return _load_sheets()


def test_default_template_untouched(monkeypatch):
    """模板路径覆盖的**元守卫**：TPL 恒等于「环境变量优先，否则真模板」。

    与 test_append_batch 的同名守卫同构。断言**求值语义**而非固定路径，
    使本条在「设了环境变量读副本」的变异通道下同样通过 —— 否则本套件的
    守卫会把变异通道挡成假绿。
    """
    real = os.path.join(ROOT, "data", "templates", "模板.xlsm")
    monkeypatch.delenv(TEMPLATE_ENV, raising=False)
    assert (os.environ.get(TEMPLATE_ENV) or real) == real, \
        "未设环境变量时覆盖逻辑未回落到真模板"
    assert os.path.exists(real), "真模板不存在：%s" % real
    monkeypatch.setenv(TEMPLATE_ENV, os.path.join(HERE, "__no_such__.xlsm"))
    assert (os.environ.get(TEMPLATE_ENV) or real) == os.path.join(HERE, "__no_such__.xlsm")
    assert TPL == (_ENV_AT_IMPORT or real), \
        "模块级 TPL 与覆盖语义不一致：%s" % TPL


def test_sheet_invariants(sheets, sheet_case):
    """逐表判据 2)/3)/4)：插入点在计算区左侧 · 全部公式列 ≥ 分析边界 · 平移仿真合法。

    判据 2：插入点必须在计算区左侧（appendCol < analysisBoundary）
    判据 3：所有公式列必须 >= analysisBoundary（即全部在平移区内）
    判据 4：平移仿真——所有公式平移后仍合法（引用列 <= 真实最大列+1）
    """
    title, data = sheet_case
    prof, formulas = data["prof"], data["formulas"]
    ac, ab = prof["append_col"], prof["analysis_boundary"]
    true_max, min_fc = data["true_max"], data["min_fc"]

    ok_pos = ac < ab
    ok_all_right = (min_fc >= ab) if formulas else True
    shift_bad = []
    ex = None
    for (r, col, f) in formulas:
        sf = shift_formula(f, ac)
        # 校验平移后所有引用列均 <= 真实最大列+1（插入后最大列）
        for m in COL_RE.finditer(sf):
            if _col_to_num(m.group(2)) > true_max + 1:
                shift_bad.append(f)
        if ex is None and len(formulas) > 0:
            ex = (f, sf)

    print("\nSHEET %-12s max_col(报告)=%-4d 真实最大列=%-4d appendCol=%s analysisBoundary=%s"
          % (title, prof["max_col"], true_max, get_column_letter(ac),
             get_column_letter(ab)))
    print("  插入点在计算区左侧? %s | 全部公式列≥分析边界? %s | 平移仿真合法? %s"
          % (ok_pos, ok_all_right, not shift_bad))
    if ex:
        print("  平移样例(前80):\n    原: %s\n    后: %s" % (ex[0][:80], ex[1][:80]))

    assert ok_pos, "[%s] 插入点必须在计算区左侧" % title          # 判据 2
    assert ok_all_right, "[%s] 所有公式列必须 >= 分析边界" % title  # 判据 3
    assert not shift_bad, "[%s] 平移后引用越界：%r" % (title, shift_bad[:3])   # 判据 4


def test_no_indirect_anywhere(sheets):
    """判据 3)：INDIRECT 使用次数必须为 0（唯一不会随插入自动调整引用的写法）。"""
    indirect_total = sum(d["indirect"] for _t, d in sheets)
    print("\n" + "-" * 80)
    print("INDIRECT 使用次数（应为 0，否则插入不自动调整）: %d" % indirect_total)
    assert indirect_total == 0, "存在 INDIRECT（%d 处），插入不会自动调整引用" % indirect_total


def test_deterministic_chain_o2_q2():
    """判据 6)：确定性链路 地墙应力 Q2 = O2*0.2（读缓存值验证链式计算正常）。"""
    wb_d = openpyxl.load_workbook(TPL, data_only=True)
    try:
        wsd = wb_d["地墙应力"]
        o2 = wsd["O2"].value
        q2 = wsd["Q2"].value
        det_ok = (isinstance(o2, (int, float)) and isinstance(q2, (int, float))
                  and abs(q2 - o2 * 0.2) < 1e-6)
        print("\n地墙应力 确定性链路 Q2=O2*0.2： O2=%.4f Q2=%.4f 期望=%.4f -> %s"
              % (o2 if isinstance(o2, (int, float)) else 0,
                 q2 if isinstance(q2, (int, float)) else 0,
                 (o2 * 0.2) if isinstance(o2, (int, float)) else 0,
                 "OK" if det_ok else "CHECK"))
        # 平移后 O->P, Q->R，数值完全等价（仅列偏移）
        print("  -> 插入 1 列后：O2 变 P2、Q2 变 R2，等式变为 R2=P2*0.2，"
              "数值不变（已平移仿真覆盖）")
        assert det_ok, "确定性链路断裂：O2=%r Q2=%r" % (o2, q2)
    finally:
        wb_d.close()


def test_real_insert_and_shift_roundtrip():
    """判据 5)：openpyxl 真实插入 1 列 + 施加平移修复，回读验证结构一致。

    openpyxl 自身**不做**引用平移，故必须施加判据 4 的修复公式。
    原 Q2(=O2*0.2) 应平移到 R2(=P2*0.2)。
    """
    if os.path.exists(COPY):
        os.remove(COPY)
    shutil.copy(TPL, COPY)
    try:
        wb2 = openpyxl.load_workbook(COPY)
        # 取一张代表性表（地墙应力）做真实插入
        ws2 = wb2["地墙应力"]
        p2 = detect_profile(ws2)
        ins = p2["append_col"]
        ws2.insert_cols(ins, 1)
        # 对全表公式施加平移修复（仿真 Excel 自动调整）
        for row in ws2.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    c.value = shift_formula(c.value, ins)
        # 新列写一个占位日期表头，模拟宏写入
        ws2.cell(1, ins).value = "2099-01-01 00:00"
        wb2.save(COPY)
        wb2.close()

        wb3 = openpyxl.load_workbook(COPY)
        try:
            ws3 = wb3["地墙应力"]
            target_col = ins + (column_index_from_string("Q") - p2["append_col"]) + 1
            shifted_q = ws3.cell(2, target_col).value
            structural_ok = (isinstance(shifted_q, str)
                             and shifted_q.startswith("=") and "P2*0.2" in shifted_q)
            print("\n真实插入(openpyxl)+平移修复 回读校验：地墙应力 新列=%s，"
                  "原Q列公式已平移至 %s -> %s"
                  % (get_column_letter(ins), get_column_letter(target_col),
                     "OK" if structural_ok else "FAIL"))
            assert structural_ok, "回读校验失败：新列=%s 平移后=%r" % (
                get_column_letter(ins), shifted_q)
        finally:
            wb3.close()
    finally:
        # 原实现在模块层 os.remove(COPY)；中途抛异常就在仓库根留垃圾。改 fixture finally。
        try:
            os.remove(COPY)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 原实现是模块层顺序脚本 + `sys.exit(0 if all_ok else 1)`，无 pytest 入口。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))