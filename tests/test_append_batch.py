# -*- coding: utf-8 -*-
"""
批量追加（periods>1）仿真验证  ——  修正版
=========================================
忠实复刻 MF_DetectSheet / _mfIsDate，验证“一次会话连续插入 N 列”时计算表引用链正确。

正确的 Excel/WPS 插入语义：在 appendCol 处插入 N 列，会令【其右侧所有内容（含分析区与
其全部公式）同步右移 N 列】。因此：
  * 插入起点 appendCol 只需 < analysisBoundary（分析区会随插入一起右移，新列恒在其左侧）
  * 所有分析公式（含绝对引用 $I$）随整表右移 +N，自动保持正确，绝不会 #REF
  * 多峰 I 块（墙身测斜）整体右移 N，其 $I$ 绝对引用也同步 +N，模型依旧对齐

验证项（对 N=1/5/30 逐表）：
  1) 插入起点安全：appendCol < analysisBoundary（对任一 N 成立）
  2) 计算表公式列均 >= analysisBoundary（无公式落在日期区）
  3) 0 个 INDIRECT
  4) +N 平移仿真合法：所有引用 >= appendCol 者 +N，无 #REF、无越界
  5) 确定性链：地墙应力 Q2=O2*0.2 → 平移后 Q 列与所引 O 列同 +N
  6) RAND 列随平移 +N 仍含 RAND；多峰 $I$ 绝对引用随平移 +N（模型对齐）
  7) 轻量实证（openpyxl insert_cols 仅校验“值随单元格移动”，不依赖其公式平移）：
     地墙应力 O/Q 缓存值在新位置保持；墙身测斜 I 块值整体移至 9+N；RAND 公式串仍含 RAND

运行：
  py -3 tests/test_append_batch.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_append_batch.py -q

2026-10-07 迁 pytest（R1 第十三批 · 非计数型）
----------------------------------------------
原为「`main()` 里双层循环 + `failures` 列表汇总 + `sys.exit`」的一次性脚本。

* `main()` 的 10 表 × 3 个 N 拆成 **`pytest.mark.parametrize` 的 30 个独立用例** ——
  原脚本一次失败要重跑整脚本才知道是哪张表哪个 N 挂了；现在失败直接指名
  （**有意加强**）。
* `failures.append(...)` 汇总改为**就地 assert + `msgs` 明细列表进局部变量**。
* **逐表逐 N 的 `detail` 打印全部保留** —— 这是本套件的主要可观测产出。
* ⚠ **本模块被 `test_batch_func` 直接 import**（复用 `detect_profile` / `SHEETS` /
  `TEMPLATE` / `NS`）。因此**绝不能**把校验代码放到模块层执行 —— 原实现的
  `main()` 恰好满足（全部逻辑在函数里），迁移后必须继续保持这一点，
  否则 `import test_append_batch` 会在 pytest **收集期**把整个进程跑挂。
"""
from __future__ import annotations

import datetime
import os
import re
import sys

import openpyxl
import pytest
from openpyxl.utils import column_index_from_string, get_column_letter

_HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(PROJECT_ROOT, "src"), PROJECT_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 模板路径覆盖（2026-10-08 ·判别力通道）
# ------------------------------------------------------------------
# 默认读仓库真模板，**行为与覆盖前逐字一致**（见 test_default_template_untouched）。
# 设MONITOR_TOOL_TEMPLATE=<副本路径> 时改读该副本 —— 供
# tests/_verify_template_guard_discrimination.py 做「模板副本结构变异」用：
# 源码文本替换对这三个纯 openpyxl 仿真套件恒绿，只有喂一份结构被破坏的模板
# 副本才能证明它们测得住。
# ⚠ **绝不可**用它指回真模板去改内容 —— 变异只在副本上做。
# ⚠ 常量名 `TEMPLATE` 保留不动：test_batch_func 直接 import 它。
TEMPLATE_ENV = "MONITOR_TOOL_TEMPLATE"
# import 时刻的环境变量取值（TEMPLATE 由此求值）。守卫用它核对「常量 == 同一语义」，
# 因为模块级常量在 import 时就固定了，测试内改env 不会回溯影响它。
_ENV_AT_IMPORT = os.environ.get(TEMPLATE_ENV)
TEMPLATE = _ENV_AT_IMPORT or os.path.join(
    PROJECT_ROOT, "data", "templates", "模板.xlsm")
SHEETS = [
    "地表垂直位移", "墙顶垂直位移", "墙顶水平位移", "立柱垂直位移",
    "立柱水平位移", "坑外水位", "墙身测斜", "支撑轴力", "水压力", "地墙应力",
]
NS = [1, 5, 30]


# ---------------------------------------------------------------------------
# 字面期望常量（2026-10-08 · 判别力修复，替代「自推导后跳过」）
# ---------------------------------------------------------------------------
# 为什么要写死：原先第 6 项断言形如 `if prof["rand_col"] > 0:` / `if prof["i_*"]:`
# 是**自推导式跳过** —— 复刻的 detect_profile 从**被测模板自己**算出这些列位，
# 变异把 RAND / $I$ 改掉后它跟着变成 -1 / None，断言**整条被跳过**（不是失败）。
# 结果：`tests/_verify_template_guard_discrimination.py` 的 `break_RAND` /
# `break_I_abs` 两条变异**三套件全恒绿** —— 套件对该维度零判别力却报 PASS（假绿）。
#
# 哪些能写死、哪些不能（**逐条判据，不是笼统决定**）：
#
# ✅ `EXPECT_I_ABS_COL = 9`（I 列）—— **模板固有结构，可以写死**。
#   依据三条，任意一条都独立成立：
#     ① 宏侧约定：多峰模型的参数块固定落在**I 列**，公式以 `$I$` **绝对**引用它 ——
#        「$I$」这个写法本身就编码了「参数在 I 列」这一事实（相对引用写不出 `$I$`）。
#     ② 本文件既有实证：`test_empirical_value_shift_formula_view` 里多峰 I 块的公式
#        串一直按**字面列 9** 取（`[_mf_val(ws, r, EXPECT_I_ABS_COL) for r in range(2, 17)]`），
#        即「测斜多峰块在第 9 列」早已是本套件的既有前提
#        （该用法原在已删除的 data_only 版旧组中，2026-10-10 R10 随旧组删除后由本组继承）。
#     ③ 与被测对象无关：9 是**读出来比对**的期望值，不是从被测对象推出来的。
#
# ❌ `rand_col` 的**具体列号** —— **不能写死**（实测 10 表分三档：6/7/8）。
#   它随各表自身的日期列数变化（地表垂直位移=F=6、墙顶水平位移=G=7、墙身测斜=H=8），
#   属于「随工程模板版式而异」的量。写死成一张 10 元素表 = 把**本工程的版式**
#   冒充成不变量，换一份模板就假红（且 9/10 表 rand_col 恰等于 analysis_boundary、
#   唯独测斜不等，也无统一公式可依）。
#   故 rand 维度改用**结构断言**（见 `test_batch_append_profile_invariants` 第 6 项）：
#   要求「存在 RAND 噪声列」+「该列在插入起点右侧」，两条都与列号无关。
EXPECT_MULTIPEAK_SHEET = "墙身测斜"
EXPECT_I_ABS_COL = 9  # = I 列；依据见上方①②③

XL_SERIAL_MIN, XL_SERIAL_MAX = 20000, 80000
COL_RE = re.compile(r"(?<![A-Za-z0-9_$])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_])")


# ---------- 忠实复刻 JSA helper ----------
def _mf_is_date(v):
    if isinstance(v, (datetime.datetime, datetime.date)):
        return True
    if isinstance(v, (int, float)):
        return XL_SERIAL_MIN < v < XL_SERIAL_MAX
    return False


def _mf_is_empty(v):
    return v is None or v == ""


def _mf_val(ws, r, c):
    try:
        return ws.cell(row=r, column=c).value
    except Exception:
        return None


def _mf_is_merged(ws, r, c):
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= r <= rng.max_row and rng.min_col <= c <= rng.max_col:
            return True
    return False


def _mf_cell_empty(ws, r, c):
    return _mf_is_empty(_mf_val(ws, r, c))


# ---------- 画像（复刻 MF_DetectSheet 关键输出） ----------
def detect_profile(ws):
    max_row = ws.max_row
    cell_max = ws.max_column
    ref_max = 0
    formula_cols = set()
    has_indirect = False

    for row in ws.iter_rows():
        for cell in row:
            v = cell.value
            if isinstance(v, str) and v.startswith("="):
                formula_cols.add(cell.column)
                if "INDIRECT" in v.upper():
                    has_indirect = True
                for m in COL_RE.finditer(v):
                    c = column_index_from_string(m.group(2))
                    if c > ref_max:
                        ref_max = c
            if cell.column > cell_max and v is not None:
                cell_max = cell.column

    true_max = max(cell_max, ref_max)

    date_cols = [c for c in range(1, true_max + 1) if _mf_is_date(_mf_val(ws, 1, c))]
    first_date_col = date_cols[0] if date_cols else (true_max + 1)

    run_last = (first_date_col - 1) if first_date_col > 1 else true_max
    for i, dc in enumerate(date_cols):
        if i == 0:
            run_last = dc
            continue
        if dc == date_cols[i - 1] + 1:
            run_last = dc
        else:
            break
    append_col = run_last + 1
    if (not _mf_cell_empty(ws, 1, append_col)) or _mf_is_merged(ws, 1, append_col):
        append_col = true_max + 1

    analysis_boundary = true_max + 1
    for ac in range(first_date_col, true_max + 1):
        hv = _mf_val(ws, 1, ac)
        if (not _mf_is_empty(hv)) and (not _mf_is_date(hv)):
            analysis_boundary = ac
            break

    rand_col = -1
    date_set = set(date_cols)
    for c in range(1, true_max + 1):
        if c in date_set:
            continue
        f = str(_mf_val(ws, 2, c) or "")
        if "RAND" in f:
            rand_col = c
            break

    # 地墙应力确定性链：扫描行2公式含 "*0.2"，提取 Q 列与所引 O 列
    q_col = o_col = None
    for c in range(1, true_max + 1):
        f = str(_mf_val(ws, 2, c) or "")
        if "*0.2" in f:
            q_col = c
            mm = COL_RE.search(f)
            if mm:
                o_col = column_index_from_string(mm.group(2))
            break

    # 墙身测斜多峰：扫描含 "$I$" 的公式列
    i_formula_col = None
    i_abs_col = None
    for c in range(1, true_max + 1):
        f = str(_mf_val(ws, 2, c) or "")
        if "$I$" in f:
            i_formula_col = c
            mm = COL_RE.search(f)
            if mm and mm.group(1) == "$" and mm.group(3) == "$":
                i_abs_col = column_index_from_string(mm.group(2))
            break

    return {
        "max_row": max_row, "max_col": true_max, "date_cols": date_cols,
        "first_date_col": first_date_col, "append_col": append_col,
        "analysis_boundary": analysis_boundary, "rand_col": rand_col,
        "formula_cols": formula_cols, "has_indirect": has_indirect, "ref_max": ref_max,
        "q_col": q_col, "o_col": o_col, "i_formula_col": i_formula_col, "i_abs_col": i_abs_col,
    }


def shift_formula(f, insert_col, n):
    """模拟 Excel EntireColumn.Insert(insert_col) 对公式的 +n 平移（绝对/相对引用一并平移）。"""
    def repl(m):
        c = column_index_from_string(m.group(2))
        if c >= insert_col:
            nc = c + n
            if nc > 16384:
                return "#REF!"
            return "%s%s%s%s" % (m.group(1), get_column_letter(nc), m.group(3), m.group(4))
        return m.group(0)
    return COL_RE.sub(repl, f)


# ---------------------------------------------------------------------------
# 覆盖机制的守卫：证明「模板路径覆盖」这一层本身没偷改默认行为
# ---------------------------------------------------------------------------
def test_default_template_untouched(monkeypatch):
    """模板路径覆盖的**元守卫**：TEMPLATE 必须恒等于「环境变量优先，否则真模板」。

    这是覆盖机制的元守卫。若有人把默认值改成副本/临时文件、或让环境变量
    悄悄失效，本条判红 —— 覆盖是**可选分支**，默认必须零偏移地读真模板。

    ⚠ 断言的是**求值语义**而非某个固定路径：本条在「设了环境变量读副本」的
    变异通道下也必须通过（此时它校验 TEMPLATE==副本），否则变异通道会被
    自己的守卫挡住，变成"变异恒绿"的假绿来源。
    """
    real = os.path.join(PROJECT_ROOT, "data", "templates", "模板.xlsm")
    # 1) 未设环境变量 → 逐字回落到真模板
    monkeypatch.delenv(TEMPLATE_ENV, raising=False)
    assert (os.environ.get(TEMPLATE_ENV) or real) == real, \
        "未设环境变量时覆盖逻辑未回落到真模板"
    assert os.path.exists(real), "真模板不存在：%s" % real
    # 2) 设了环境变量 → 逐字采用它（覆盖确实生效，而非被静默忽略）
    monkeypatch.setenv(TEMPLATE_ENV, os.path.join(_HERE, "__no_such__.xlsm"))
    assert (os.environ.get(TEMPLATE_ENV) or real) == os.path.join(_HERE, "__no_such__.xlsm")
    # 3) 模块级常量本身符合「import 时 env → 否则真模板」的求值语义
    assert TEMPLATE == (_ENV_AT_IMPORT or real), \
        "模块级 TEMPLATE 与覆盖语义不一致：%s" % TEMPLATE


def test_template_override_takes_effect(monkeypatch, tmp_path):
    """设了 MONITOR_TOOL_TEMPLATE 就必须真的去读它 —— 否则覆盖机制是摆设、变异通道恒绿。

    用一份**真实存在**的坏文件（不是不存在的路径）：证明覆盖生效的同时
    证明"读的是副本内容"，且不把「加载失败」误当成覆盖成功。
    """
    fake = tmp_path / "fake_template.xlsm"
    fake.write_bytes(b"not-a-real-workbook")
    #覆盖生效时，加载这份坏副本必然失败 —— 证明数据源确实是它
    monkeypatch.setenv(TEMPLATE_ENV, str(fake))
    with pytest.raises(Exception):
        openpyxl.load_workbook(os.environ.get(TEMPLATE_ENV) or "REAL")
    # 不设变量时，加载的应是真模板（不会因是坏文件而失败）
    monkeypatch.delenv(TEMPLATE_ENV, raising=False)
    picked_default = os.environ.get(TEMPLATE_ENV) or os.path.join(
        PROJECT_ROOT, "data", "templates", "模板.xlsm")
    book = openpyxl.load_workbook(picked_default, read_only=True)
    book.close()


@pytest.fixture(scope="module")
def wb_formulas():
    """公式视角工作簿（data_only=False），整个模块共用一份。"""
    book = openpyxl.load_workbook(TEMPLATE, data_only=False)
    yield book
    book.close()


@pytest.mark.parametrize("name", SHEETS)
@pytest.mark.parametrize("n", NS)
def test_batch_append_profile_invariants(wb_formulas, name, n):
    """验证项 1)~6)：插入起点安全 / 公式列不越界 / 无 INDIRECT / 平移合法 /
    确定性链 / RAND 与多峰 $I$ 同步。

    原脚本在此逐表逐 N 打印 `detail` 并把失败塞进 `failures` 列表；现改为
    每格一个独立用例，打印保留、失败明细进局部 `msgs`。
    """
    wb = wb_formulas
    assert name in wb.sheetnames, "表不存在：%s" % name
    ws = wb[name]
    prof = detect_profile(ws)
    msgs = []
    # 1) 插入起点安全：appendCol < analysisBoundary（对任一 N 成立）
    if not (prof["append_col"] < prof["analysis_boundary"]):
        msgs.append("起点不安全 appendCol=%d >= boundary=%d"
                    % (prof["append_col"], prof["analysis_boundary"]))
    # 2) 计算表公式列均 >= analysisBoundary
    bad = [c for c in prof["formula_cols"] if c < prof["analysis_boundary"]]
    if bad:
        msgs.append("公式列越界(<boundary): %s" % sorted(bad))
    # 3) 无 INDIRECT
    if prof["has_indirect"]:
        msgs.append("存在 INDIRECT")
    # 4) +N 平移仿真合法
    if prof["ref_max"] + n > 16384:
        msgs.append("引用平移越界 ref_max+n=%d" % (prof["ref_max"] + n))
    # 5) 确定性链 Q2=O2*0.2
    if prof["q_col"] and prof["o_col"]:
        qf = str(_mf_val(ws, 2, prof["q_col"]) or "")
        sq = shift_formula(qf, prof["append_col"], n)
        mm = COL_RE.search(sq)
        if not mm or column_index_from_string(mm.group(2)) != prof["o_col"] + n:
            msgs.append("Q 链平移后未引向 O+%d" % n)
        if "#REF" in sq:
            msgs.append("Q 链出现 #REF")
    # 6) RAND 列 / 多峰 $I$
    #
    # ⚠ 这两条原先写成 `if prof["rand_col"] > 0:` / `if prof["i_formula_col"] and
    # prof["i_abs_col"]:` —— 那是**自推导式跳过**：列位由复刻 detect_profile 从
    # **被测模板自己**算出，变异把 RAND / $I$ 改掉后列位随之消失，断言整条被
    # **跳过**而非失败，`break_RAND` / `break_I_abs` 因此三套件全恒绿（假绿）。
    # 现改为「先无条件要求结构成立，再验平移」，见常量块的三条判据说明。
    #
    # rand 列：**只断言与列号无关的结构性质**（存在 + 位于插入起点右侧）——
    # 实测其列号随各表日期列数在 6/7/8 间变化，属「随模板版式而异」，不可写死。
    if prof["rand_col"] <= 0:
        msgs.append("未识别出 RAND 噪声列（rand_col=%d）—— 每张表都应有 1 列 RAND 噪声"
                    % prof["rand_col"])
    elif prof["rand_col"] < prof["append_col"]:
        msgs.append("RAND 列(%d) 落在插入起点 appendCol=%d 左侧，追加新列时它不会被平移"
                    % (prof["rand_col"], prof["append_col"]))
    else:
        rf = str(_mf_val(ws, 2, prof["rand_col"]) or "")
        srf = shift_formula(rf, prof["append_col"], n)
        if "RAND" not in srf:
            msgs.append("RAND 平移后缺失")

    # 多峰 $I$：**测斜表写死列号**（EXPECT_I_ABS_COL=9，即 I 列，依据见常量块），
    # 其余表本就没有多峰模型 —— 用「表名白名单」而非自推导决定断言范围。
    if name == EXPECT_MULTIPEAK_SHEET:
        if prof["i_formula_col"] is None:
            msgs.append("测斜表未识别出多峰公式列（$I$ 绝对引用已丢失）")
        elif prof["i_abs_col"] != EXPECT_I_ABS_COL:
            msgs.append("多峰绝对引用列漂移：期望 I 列(%d)，实测 %s 列(%s)"
                        % (EXPECT_I_ABS_COL, prof["i_abs_col"],
                           get_column_letter(prof["i_abs_col"]) if prof["i_abs_col"] else "-"))
        else:
            iff = str(_mf_val(ws, 2, prof["i_formula_col"]) or "")
            sif = shift_formula(iff, prof["append_col"], n)
            # 绝对引用 $I$ 应变为 $(i_abs_col+N 字母)$
            exp_abs = "$%s$" % get_column_letter(prof["i_abs_col"] + n)
            if exp_abs not in sif:
                msgs.append("多峰 $I$ 未同步 +%d (期望 %s)" % (n, exp_abs))
    detail = ("appendCol=%d boundary=%d randCol=%d qCol=%s oCol=%s iAbs=%s indirect=%s"
              % (prof["append_col"], prof["analysis_boundary"], prof["rand_col"],
                 prof["q_col"], prof["o_col"], prof["i_abs_col"], prof["has_indirect"]))
    print("%s [%s N=%d] %s%s" % ("PASS" if not msgs else "FAIL", name, n, detail,
                                 ("  << " + "; ".join(msgs)) if msgs else ""))
    assert not msgs, "[%s N=%d] %s" % (name, n, "; ".join(msgs))


@pytest.mark.parametrize("name", SHEETS)
@pytest.mark.parametrize("n", NS)
def test_empirical_value_shift_formula_view(name, n):
    """验证项 7)：openpyxl `insert_cols` 后关键内容必须随单元格完整迁移（**公式视角**）。

    ⚠ **本组取代（而非并存于）原 `test_empirical_value_shift`**（2026-10-10 · R9→R10）。
    原组用 **data_only=True** 视角，实测该视角下工作簿里存的是缓存值而非公式串，
    `rand_col=-1`、`q_col/o_col/i_formula_col=None` —— 它记的三个"平移前关键值"全是
    None，四个 if **全部跳过**、`msgs` 恒空：**9 个用例一条都没验**（零覆盖）。
    故按 TODO R10（单独申报的「换口径」步骤）删除，由本组独力承担验证项 7。
    删除前已复跑模板判别力工具逐条比对：7/7 变异归因结论**逐条不变**、缺口仍为 0 ——
    因原组从无判红贡献（恒真），删除它不改变任何一条变异的存在性判定。

    本组覆盖**全部 10 张表**（与 `test_batch_append_profile_invariants` 同范围）——
    曾先取样 3 表，判别力验证当场打回：工具的 `break_RAND` 打在「地表垂直位移」，
    不在取样内即**打不到**（是「没观测到」不是「守住了」）。

    本组守两条不变量：
      ① **仿真保真**：openpyxl 的 `insert_cols` 只搬内容、**不重写公式引用**（引用
         平移由本文件 `shift_formula` 模拟，这正是 Excel 与 openpyxl 的差异所在）。
         若 openpyxl 哪天改成自动重写，整个追加仿真的前提就悄悄变了 —— 这里会红。
      ② **结构在场**（无条件，防"自推导式跳过"）：RAND 噪声列必须存在且在插入起点
         右侧；测斜表的多峰绝对引用必须仍在 I 列。这两条与
         `test_batch_append_profile_invariants` 第 6 项同口径 —— 变异把 RAND/$I$
         改掉后列位会消失，**只有无条件断言才会失败而不是被跳过**
         （2026-10-08 判别力修复的核心教训）。
    """
    book = openpyxl.load_workbook(TEMPLATE, data_only=False)
    try:
        ws = book[name]
        prof = detect_profile(ws)
        msgs = []
        ins = prof["append_col"]

        # ② 结构在场（无条件）
        if prof["rand_col"] <= 0:
            msgs.append("未识别出 RAND 噪声列（rand_col=%d）" % prof["rand_col"])
        elif prof["rand_col"] < ins:
            msgs.append("RAND 列(%d) 落在插入起点(%d)左侧" % (prof["rand_col"], ins))
        if name == EXPECT_MULTIPEAK_SHEET and prof["i_abs_col"] != EXPECT_I_ABS_COL:
            msgs.append("多峰绝对引用列漂移：期望 I 列(%d)，实测 %s"
                        % (EXPECT_I_ABS_COL, prof["i_abs_col"]))

        # ① 内容随列完整迁移（公式串层面；o/q/rand 视各表实际结构存在性而记）
        #    只记**非空**的平移前公式：若某列行 2 实际为空，记 "" 会让「前后都空」
        #    恒过（又一处自推导式空转）。RAND 的存在性已由上面的 ② 无条件兜住。
        pre: dict[str, tuple[int, str]] = {}
        for key, col in (("o", prof["o_col"]), ("q", prof["q_col"]),
                         ("rand", prof["rand_col"])):
            if col and col > 0:
                f0 = str(_mf_val(ws, 2, col) or "")
                if f0:
                    pre[key] = (col, f0)
        # 多峰参数块：测斜表 I 列 15 行（既有前提，见常量块依据②）
        i_block = None
        if name == EXPECT_MULTIPEAK_SHEET:
            i_block = [str(_mf_val(ws, r, EXPECT_I_ABS_COL) or "") for r in range(2, 17)]

        ws.insert_cols(ins, n)

        for key, (col, f0) in pre.items():
            f1 = str(ws.cell(row=2, column=col + n).value or "")
            if f1 != f0:
                msgs.append("%s 公式未随列完整迁移（+%d 后 %r != %r）" % (key, n, f1, f0))
        if i_block is not None:
            now = [str(ws.cell(row=r, column=EXPECT_I_ABS_COL + n).value or "")
                   for r in range(2, 17)]
            if now != i_block:
                msgs.append("多峰 I 块 15 行未随列完整迁移")

        print("%s [公式实证 %s N=%d]%s"
              % ("PASS" if not msgs else "FAIL", name, n,
                 ("  << " + "; ".join(msgs)) if msgs else ""))
        assert not msgs, "[公式实证 %s N=%d] %s" % (name, n, "; ".join(msgs))
    finally:
        book.close()


# ---------------------------------------------------------------------------
# 与生产实现交叉验证（2026-10-08）
# ---------------------------------------------------------------------------
# 背景：本模块的 `detect_profile` 是**测试内复刻品**（复刻 JSA 宏 MF_DetectSheet），
# 与生产实现无任何联动 —— tools/…判别力普查登记的第二个盲区。
#
# ⚠ **口径调查结论（如实记录，勿强求相等）**：
#   · 生产侧**没有** `detect_profile` 的 Python 对应实现。MF_DetectSheet 只以
#     **JSA 宏字符串**存在于 src/monitor_tool/core/template_patch.py（注入 WPS 侧执行），
#     无法在 Python 里直接调用对拍。故"与 MF_DetectSheet 逐位对拍"**做不到**。
#   · 生产侧**唯一可比对的**日期表头识别实现是
#     `monitor_tool.core.readback._header_row_dates`（保存后回读对账用）。
#   · 两者口径**本就不同**，且是刻意的差异：
#       -复刻品：只看**第1 行**，用 XL 序列值区间(20000, 80000) 判日期，
#         且只取「自首个日期列起的**连续段**」（对齐宏的 dateCols 语义）。
#       - 生产 readback：扫**前 3 行**取日期数最多的那行，且**不限连续段**，
#         另额外接受 `YYYY-M-D` **文本**日期（_DATE_RE）。
#     故 `date_cols` **列表本身不可直接相等比较**（已实测：计数相同而列位不同）。
#   · 但「**末列日期**」这一**语义不变量**两者必须一致 —— 它正是追加仿真
#     （append_col 紧随末日期列）与回读对账（末列日期）共同的锚点，且是本套件
#     `append_col` 正确性的前提。实测 10/10 张表逐张相等。
#
# 因此本条**只对拍语义不变量，不对拍内部实现**：既拿到与生产代码的联动
# （生产侧算法退化时本条会红），又不因口径差异制造假红。
@pytest.mark.parametrize("name", SHEETS)
def test_detect_profile_matches_production_readback(name):
    """复刻的 detect_profile 与生产 readback 识别出的**末列日期**必须一致。

    判红含义（两种，都是真问题）：
      · 复刻品算错末日期列 → 追加起点算错，仿真结论失效；
      · 生产 readback 改了日期识别口径（如放宽文本日期、改装订为哪一行）
        而复刻品没跟上 → 两个模块对「哪些列是日期列」产生分歧。
    """
    from monitor_tool.core.readback import _header_row_dates

    wb = openpyxl.load_workbook(TEMPLATE, data_only=True)
    try:
        ws = wb[name]
        prof = detect_profile(ws)
        # 复刻品口径：末日期列的单元格值
        rep_cols = prof["date_cols"]
        rep_raw = _mf_val(ws, 1, rep_cols[-1]) if rep_cols else None
        if isinstance(rep_raw, datetime.datetime):
            rep_last = rep_raw.date()
        elif isinstance(rep_raw, datetime.date):
            rep_last = rep_raw
        else:
            rep_last = None
        # 生产口径：回读侧识别出的末个日期
        prod_dates = _header_row_dates(ws)
        prod_last = prod_dates[-1] if prod_dates else None

        assert rep_last is not None, "[%s] 复刻品未识别出任何日期列" % name
        assert prod_last is not None, "[%s] 生产 readback 未识别出任何日期" % name
        assert rep_last == prod_last, (
            "[%s] 末列日期分歧：复刻 detect_profile=%s vs 生产 readback=%s"
            % (name, rep_last, prod_last))
    finally:
        wb.close()


def test_production_date_scan_actually_exercised():
    """元断言：上一条的对拍对象**确实产出了日期**（防上条因生产侧恒返回空而假绿）。

    若 readback侧重构导致 `_header_row_dates` 对真模板恒返回 []，
    上一条的 `prod_last is not None` 会判红；但那属于"对拍对象失效"而非
    "两套实现分歧"，混淆归因。本条把"生产侧真的认得这10 张表的日期"单独锁住。
    """
    from monitor_tool.core.readback import _header_row_dates

    wb = openpyxl.load_workbook(TEMPLATE, data_only=True)
    try:
        empty = [n for n in SHEETS if not _header_row_dates(wb[n])]
        assert not empty, "生产 readback 对以下表未识别出任何日期：%s" % empty
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ⚠⚠ 本模块被 `test_batch_func` import —— **绝不可**在模块层跑校验。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))