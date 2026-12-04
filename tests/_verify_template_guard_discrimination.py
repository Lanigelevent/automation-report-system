# -*- coding: utf-8 -*-
"""模板副本变异 · 判别力验证（2026-10-08）：给三个「模板仿真」套件补判别力通道。

NOT_IN_SUITES —— 本脚本**不可注册进 ``tests/run_all_tests.py`` 的 SUITES**。
原因与同族``tests/_verify_guard_discrimination.py`` 同：它会**临时改写被测对象**
（此处是``shutil.copy`` 出来的模板副本），若被总入口收录，则「跑套件」这个动作
本身会污染被测数据。手跑方式：

    PYTHONPATH= py -3 tests/_verify_template_guard_discrimination.py
    PYTHONPATH= py -3 tests/_verify_template_guard_discrimination.py --selftest
    PYTHONPATH= py -3 tests/_verify_template_guard_discrimination.py --only append_batch --list

为什么需要它（补的是哪个盲区）
--------------------------
``tests/_verify_guard_discrimination.py`` 的 docstring 登记过一个**结构性不覆盖**：
``test_append_batch`` / ``test_append_calc`` / ``test_batch_func`` 三个套件
**不import 任何生产模块**（纯 openpyxl 对模板数据文件做结构仿真，守的是
**模板文件**的不变量而非代码行为），所以源码文本替换对它们**恒绿** ——
判别力只能靠「模板副本结构变异」这条通道证明，而超出那个工具的范畴。

本脚本就是那条通道。三个套件现已支持 ``MONITOR_TOOL_TEMPLATE`` 环境变量
指向模板副本（不设时行为与覆盖前**逐字不变**，由各套件内的
``test_default_template_untouched`` 守卫锁住），于是可以：拷一份模板 →
在副本上做结构变异 → 让套件读副本 → 看是否判红。

判红因果链
----------
与同族工具同一条铁律：**判红必须是因为「被测模板结构真的坏了」**。
故本脚本在跑套件前会先**自检变异确已落盘**（``_verify_mutation_applied``），
否则拒绝给出结论 —— 杜绝「变异没注入却跑出一片GREEN」的假绿
（2026-09-01 教训）。变异一律做在``shutil.copy`` 出来的**副本**上，
**绝不触碰 ``data/templates/模板.xlsm``**（真实基准数据，由 runner 本机注入、
``data/`` 不入仓），并在收尾断言其哈希未变。

安全性
------
复用 ``tests/_mutation.py`` 的既有机制（项目铁律）：

  1) 注入前**断言锚点唯一命中**，否则抛 ``RuntimeError`` 中断；
  2) 变异副本写``MUTATION-TEST`` 标记（证明变异确已落盘的落盘证据），
     还原后断言**零残留**；
  3) 结束（正常 / 异常 / Ctrl-C）经 ``atexit`` 强制清理，绝不把变异副本
     或标记留在工作区。

⚠ 与同族工具的关键区别：同族工具改的是**源码文件**（故必须还原原文件）；
本脚本改的是**tmpdir里的模板副本**，不还原也不会污染仓库。``atexit``
在此负责的是「清 tmpdir + 断言真模板哈希未变」，而非还原源码。

实测结论（2026-10-08，如实记录，勿夸大）
------------------------------------
判红且**归因成立** = 该套件**真的守得住**这个维度；恒绿或「红而无归因」=
它**测不到**这个维度，按纪律**如实登记为「仍未覆盖」**，不硬凑判红。

⚠ **判红归因**（本工具最易自欺的地方，故做成硬机制）：三个套件都是纯
openpyxl 仿真，而 **openpyxl 的 load+save 往返会丢弃公式缓存值**
（``data_only=True`` 读出来全是 None）。于是「变异 = load+save 但内容零改动」
这条**空变异**也会让 ``test_append_calc::test_deterministic_chain_o2_q2`` 判红 ——
那时的红与被测不变量**无关**，是往返副作用。故本工具先跑空变异记下
``_NULL_RED``，判定「有效判红」要求**除空变异固有失败外还新增了失败用例**。
不扣掉这一步，任何 load+save 类变异都会被误记成判别力证据（违反选点纪律②）。

**能证的（判红且归因成立）**：

* ``test_append_batch`` —— 删表 / 日期表头被破坏 / 注入 INDIRECT / **合并打在appendCol**
  / **RAND 列** / **多峰 $I$ 绝对引用**；
* ``test_append_calc``  —— 删表 / 日期表头被破坏 / 注入 INDIRECT / O2Q链被改
  / **合并打在 appendCol**；
* ``test_batch_func``   —— 删表 / 日期表头被破坏 / **合并打在 appendCol**。

**仍未覆盖（如实登记，未夸大）**：

* ``inject_INDIRECT`` @ ``batch_func`` —— 该套件只验列运算几何，不看公式内容；
* ``break_RAND`` / ``break_I_abs`` @ ``append_calc``、@ ``batch_func`` —— 这两个套件
  不复用含 RAND/$I$ 推导的那份 ``detect_profile``（``append_calc`` 有自己的精简版，
  ``batch_func`` 只取 ``append_col``/``analysis_boundary``），故对这两个维度无判别力。

2026-10-08 修复记录：三条原恒绿维度**根因逐条不同**，处置也逐条不同
（**先判定能不能写死，再选做法**，不搞一刀切）：

1. ``merge_at_append`` —— 根因**不是**自推导，而是**变异没打到锚点**：原实现合并
   ``ws.max_column``（行1 **尾部**），而 appendCol 在日期区末尾、远在尾部之前，
   实测三表 appendCol/boundary **一位未动**。这违反本工具自己的选点纪律②。
   改为合并 **appendCol 本身**后，三套件分别新增失败 9/4/9 项。
2. ``break_I_abs`` —— **能写死**（做法 A）：多峰参数块固定在 **I 列**，依据是
   「``$I$`` 这个写法本身即编码『参数在 I 列』」（相对引用写不出 ``$I$``）
   + 本套件 ``test_empirical_value_shift_formula_view`` 早已按**字面列 9**
   （``EXPECT_I_ABS_COL``）取多峰块的值。
   故按 ``test_append_batch.EXPECT_I_ABS_COL`` 写死断言。
3. ``break_RAND`` —— **不能写死**（做法 B的变体）：实测 ``rand_col`` 随各表日期列数
   在 **6/7/8** 间变化（地表垂直位移=F、墙顶水平位移=G、墙身测斜=H），属
   「随工程模板版式而异」的量。写死成字面表 = 把本工程版式冒充不变量，换份模板就假红。
   改用**与列号无关的结构断言**：要求「存在 RAND 噪声列」且「该列位于 appendCol 右侧」
   —— 变异把 RAND 改掉后 ``rand_col`` 变 -1，结构断言**不再被跳过**而是**失败**。

⚠ 修 ``rand_col`` 时踩过一次**假红**并已回退，记录在此以免重犯：
当时的 ``test_empirical_value_shift`` 用的是 **data_only=True** 视角（工作簿里是**缓存值
而非公式串**），RAND 公式在该视角下**原理上不可见**，「模板没有 RAND 列」与
「本视角看不见 RAND 列」无法区分。把那里的 ``if rand_col > 0`` 也改成无条件断言后，
**基线就红 9 项**。已回退为条件断言。
【2026-10-10 后续 · TODO R9→R10】该 data_only 组最终被**实测确认零覆盖并删除**
（实测四个 if 全跳过、9 例恒真），验证项 7 由公式视角的
``test_empirical_value_shift_formula_view`` 独力承担；RAND 维度的判别力现由
``test_batch_append_profile_invariants`` 第 6 项 + 该新组**共同**承担。
本段保留作为「假红」教训记录 —— **在 data_only 视角谈 RAND 必然假红**。
2026-10-09 收口实测（本工具跑于 ac6d2c6 之后的树）：
判红维度 **7/7 条变异全部归因成立**、如实登记未覆盖 **5 条**、**判别力缺口 0**。
剩余 5 格均为**职责范围外**（该套件不断言这个维度），不是空转守卫：
  inject_INDIRECT / break_O2Q_chain / break_RAND / break_I_abs @ batch_func
  （该套件只验列运算几何，不读公式内容）、break_O2Q_chain @ append_batch。
各不变量均已由至少一个套件守住院：INDIRECT→append_batch+append_calc、
O2Q 链→append_calc、RAND/I_abs→append_batch。
另：break_RAND / break_I_abs @ append_calc 现为「红但无归因」——该套件没有
rand_col 推导，红全部来自 openpyxl 往返副作用（空变异对照已扣除），按纪律
不计判别力证据。_CASES 表的 expect 列逐条保留，不得为好看改判。

"""

from __future__ import annotations

import atexit
import datetime
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
if os.path.join(_ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "src"))

from _mutation import MARKER, precheck_no_residue  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

REAL_TEMPLATE = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
TEMPLATE_ENV = "MONITOR_TOOL_TEMPLATE"

SUITES = ("append_batch", "append_calc", "batch_func")

# _SKIP_FILES 机制：这些 harness 自身合法引用 MARKER，残留扫描须跳过。
# 本文件同样只引用标记、不注入标记，故一并登记（照tests/_verify_guard_discrimination.py 的做法）。
# ⚠ 本常量同时被 tests/_mutation._SKIP_FILES 引用 —— 见文末「残留扫描」说明。
_HARNESS_FILES = {"_mutation.py", "run_all_tests.py",
                  "_verify_guard_discrimination.py",
                  "_verify_template_guard_discrimination.py"}


# --------------------------------------------------------------------------- #
# 变异定义
#
# 每条 = (变异名, 适用套件, 变异函数, 变异前应观察到的不变量, 该套件是否应判红)
#
# 选点纪律（沿用项目既有三条，缺一则该条目无意义）：
#   ① 变异必须**确已落盘**（``_verify_mutation_applied`` 自检，否则拒绝给结论）；
#   ② 变异必须是**结构劣化**而非让文件打不开 —— 文件损坏会让套件崩在加载阶段，
#      那样"红"证明不了任何事（套件只是没跑起来，不是守住了判据）；
#   ③ 每条对应套件 docstring 里写明要守的不变量。
#
# ⚠ `expect_red=False` 的条目**不是 bug**，是**如实登记的未覆盖维度**：
#   这三个套件的断言多为「用复刻 detect_profile 从被测模板自推导 → 再断言」，
#   结构变异会被复刻品一并吸收（详见模块 docstring「实测结论」）。
#   按纪律**不得**为了让表格好看而把它们改成 expect_red=True。
# --------------------------------------------------------------------------- #
def _mut_del_sheet(path: str) -> str:
    """删掉一张被测表（地墙应力）—— 三套件都应判红（表不存在）。"""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        del wb["地墙应力"]
        wb.save(path)
    finally:
        wb.close()
    return "地墙应力"


def _mut_break_date_header(path: str) -> str:
    """把某表行 1 的日期表头改成非日期文本 —— 破坏日期列识别。

    选这一条而不是「改日期格式」：`_mf_is_date` 认的是 **XL 序列值区间**
    与 datetime 对象，改 number_format 不改变单元格**值**，openpyxl 读回
    仍是日期 → 改格式这条变异**恒绿且无意义**（详见 docs/TODO.md §四）。
    改**值**才是真正打到「日期表头识别」这个维度。
    """
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        ws = wb["地表垂直位移"]
        hit = 0
        for c in range(1, ws.max_column + 1):
            v = ws.cell(1, c).value
            if isinstance(v, (datetime.datetime, datetime.date)):
                ws.cell(1, c).value = "XXXX"
                hit += 1
        wb.save(path)
    finally:
        wb.close()
    assert hit, "未找到日期表头单元格，变异前提不成立"
    return "地表垂直位移!行1 的 %d 个日期表头改为文本" % hit


def _mut_inject_indirect(path: str) -> str:
    """注入 INDIRECT 公式 —— 破坏「计算表公式不含 INDIRECT」这条不变量。"""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        wb["地表垂直位移"].cell(2, 2).value = '=INDIRECT("A1")'
        wb.save(path)
    finally:
        wb.close()
    return "地表垂直位移!B2 注入 INDIRECT"


def _mut_merge_at_append(path: str) -> str:
    """在 **appendCol 本身**造合并单元格 —— 触发 appendCol 被推到 true_max+1 的降级判定。

    ⚠ **变异点已修正（2026-10-08）**：原实现合并的是 `ws.max_column`（行1 **尾部**），
    而 appendCol 位于日期区末尾、**远在尾部之前** —— 实测三表的 appendCol / boundary
    **一位都没动**（append E→E、boundary F→F），复刻 detect_profile 自然毫无反应，
    恒绿是「**变异没打到锚点**」而非「断言吸收」。这违反本工具自己的选点纪律②
    （变异必须**确已落盘且打到被测维度**），故改为合并 **appendCol 及其右侧一格**。
    实测修正后：三表 appendCol 均被推到 true_max+1（如地表垂直位移 E→AG），
    触发 `appendCol < analysisBoundary` 失败与 `batch_columns` 返回 None（降级）。
    """
    import openpyxl
    sys.path.insert(0, _HERE)
    from test_append_batch import detect_profile

    wb = openpyxl.load_workbook(path)
    hit = []
    try:
        for name in ("地表垂直位移", "地墙应力", "墙身测斜"):
            ws = wb[name]
            ac = detect_profile(ws)["append_col"]
            ws.merge_cells(start_row=1, start_column=ac,
                           end_row=1, end_column=ac + 1)
            hit.append("%s!%s:%s" % (name, get_column_letter(ac),
                                    get_column_letter(ac + 1)))
        wb.save(path)
    finally:
        wb.close()
    assert hit, "未找到任何 appendCol，变异前提不成立"
    return "三表行1 appendCol 处合并：%s" % "、".join(hit)


def _mut_break_o2q(path: str) -> str:
    """把地墙应力的 Q=O*0.2 确定性链系数改掉 —— 破坏确定性链不变量。"""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        ws = wb["地墙应力"]
        hit = 0
        for c in range(1, ws.max_column + 1):
            v = ws.cell(2, c).value
            if isinstance(v, str) and "*0.2" in v:
                ws.cell(2, c).value = v.replace("*0.2", "*0.9")
                hit += 1
        wb.save(path)
    finally:
        wb.close()
    assert hit, "未找到 O*0.2 链，变异前提不成立"
    return "地墙应力!行2 的 %d 处 *0.2 改为 *0.9" % hit


def _mut_break_rand(path: str) -> str:
    """改掉行 2 含 RAND 的公式 —— 破坏 RAND 列不变量。

    ✅ 2026-10-08 已判红（`append_batch`，新增失败 3 项）。原为恒绿，根因是断言
    `if rand_col > 0:` 属**自推导式跳过**：复刻 detect_profile 从被测模板自推导
    rand_col，改完它跟着变成 -1，断言整条被**跳过**而非失败。
    修法：`rand_col` 的**列号不可写死**（实测随各表日期列数在 6/7/8 间变化），
    故改为断言**与列号无关的结构性质** ——「存在 RAND 噪声列」且「该列在appendCol 右侧」。
    """
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        ws = wb["地表垂直位移"]
        hit = 0
        for c in range(1, ws.max_column + 1):
            v = ws.cell(2, c).value
            if isinstance(v, str) and "RAND" in v:
                ws.cell(2, c).value = "=A1+1"
                hit += 1
        wb.save(path)
    finally:
        wb.close()
    assert hit, "未找到 RAND 公式，变异前提不成立"
    return "地表垂直位移!行2 的 %d 处 RAND 改为 =A1+1" % hit


def _mut_break_i_abs(path: str) -> str:
    """把墙身测斜的 $I$ 绝对引用降为相对 —— 破坏多峰绝对引用不变量。

    ✅ 2026-10-08 已判红（`append_batch`，新增失败 3 项）。原为恒绿，根因是
    `if i_formula_col and i_abs_col:` 属自推导式跳过：两列由复刻品自推导，
    改完两者一起消失，断言跳过。
    修法（做法 A · **能写死**）：多峰参数块固定在 **I 列**，属模板固有结构 ——
    `$I$` 这个写法本身就编码了「参数在 I 列」（相对引用写不出 `$I$`），
    且本套件 `test_empirical_value_shift_formula_view` 早已按**字面列 9**
    （`EXPECT_I_ABS_COL`）取多峰块的值。
    故按 `EXPECT_I_ABS_COL=9` 写死断言（复刻品算出别的列号即判红）。
    """
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        ws = wb["墙身测斜"]
        hit = 0
        for c in range(1, ws.max_column + 1):
            v = ws.cell(2, c).value
            if isinstance(v, str) and "$I$" in v:
                ws.cell(2, c).value = v.replace("$I$", "I")
                hit += 1
        wb.save(path)
    finally:
        wb.close()
    assert hit, "未找到 $I$ 绝对引用，变异前提不成立"
    return "墙身测斜!行2 的 %d 处 $I$ 降为 I" % hit


# (变异名, 变异函数, 该维度期望判红的套件, 说明)
#
# ⚠ `expect` 记录的是**实测结论**（2026-10-08 逐条跑出来的，非推测），且已扣除
# 「空变异固有失败」（见 measure_null_reds：openpyxl load+save 会丢公式缓存值，
# 使 test_append_calc::test_deterministic_chain_o2_q2 在**任何** load+save 类变异下
# 都红。那种红与被测不变量无关，**不计判别力证据**）。
# 未列出的套件 = 实测恒绿或「红而无归因」= 如实登记的「仍未覆盖」，
# **不得**为让表格好看而改成期望判红。
_CASES = [
    ("del_sheet_地墙应力", _mut_del_sheet,
     ("append_batch", "append_calc", "batch_func"),
     "三套件均判红且**归因成立**（新增失败：profile 不变量 / 真实插入回读 / 列运算几何）"
     "—— 被测表不存在时必须发现，守「表存在」这条底线"),

    ("break_date_header", _mut_break_date_header,
     ("append_batch", "append_calc", "batch_func"),
     "日期表头是append_col 的锚；破坏它三套件均应判红"),

    ("inject_INDIRECT", _mut_inject_indirect,
     ("append_batch", "append_calc"),
     "「计算表公式不含 INDIRECT」是套件 docstring 明写的不变量；"
     "归因成立（新增 test_no_indirect_anywhere / profile 不变量失败）"),

    ("merge_at_append", _mut_merge_at_append,
     ("append_batch", "append_calc", "batch_func"),
     "合并打在 **appendCol 本身**（变异点已修正，原打在行1 尾部够不到锚点）"
     "→ appendCol 被推至 true_max+1；归因成立（三套件分别新增失败 9/4/9 项："
     "profile 不变量 + batch_columns 降级）"),

    ("break_O2Q_chain", _mut_break_o2q,
     ("append_calc",),
     "地墙应力 Q=O*0.2 确定性链；归因成立（新增 test_real_insert_and_shift_roundtrip）"),

    ("break_RAND", _mut_break_rand,
     ("append_batch",),
     "rand_col **列号不可写死**（实测随各表日期列数在 6/7/8 间变化，属「随模板版式而异」），"
     "故改用**与列号无关的结构断言**（存在 RAND 列 + 该列在插入起点右侧）；"
     "归因成立（新增失败 3 项 = test_batch_append_profile_invariants 的 N=1/5/30）。"
     "⚠ append_calc 仍「红而无归因」、batch_func 恒绿 —— 二者对RAND 维度**无判别力**，"
     "如实登记为未覆盖"),

    ("break_I_abs", _mut_break_i_abs,
     ("append_batch",),
     "多峰参数块固定在 **I 列（可写死**：`$I$` 这个写法本身即编码「参数在 I 列」，"
     "且本文件 test_empirical_value_shift_formula_view 早已按字面列 9（EXPECT_I_ABS_COL）取值**），故按EXPECT_I_ABS_COL 写死断言；"
     "归因成立（新增失败 3 项）。⚠ 同上，append_calc/batch_func 对该维度无判别力"),
]

_MUT_BY_NAME = {name: fn for name, fn, _e, _d in _CASES}
_EXPECT_BY_NAME = {name: exp for name, _f, exp, _d in _CASES}


# --------------------------------------------------------------------------- #
# 零残留：tmpdir 副本回收 + 真模板哈希守卫
# --------------------------------------------------------------------------- #
_TMPDIRS: list[str] = []


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _force_cleanup() -> None:
    while _TMPDIRS:
        d = _TMPDIRS.pop()
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_force_cleanup)


def _make_mutated_copy(mutator) -> tuple[str, str, str]:
    """拷贝真模板到 tmpdir 并施加变异，返回 (副本路径, 变异描述, 真模板哈希)。

    ⚠ **绝不原地修改真模板** —— 真模板是真实基准数据（``data/`` 不入仓，
    由 runner 本机注入）。所有变异只发生在副本上。
    """
    if not os.path.exists(REAL_TEMPLATE):
        raise RuntimeError("真模板不存在：%s" % REAL_TEMPLATE)
    before = _sha256(REAL_TEMPLATE)
    tmp = tempfile.mkdtemp(prefix="_tplmut_")
    _TMPDIRS.append(tmp)
    dst = os.path.join(tmp, "模板.xlsm")
    shutil.copy2(REAL_TEMPLATE, dst)
    desc = mutator(dst)
    # 落盘证据：副本上必须带MUTATION-TEST 标记（由调用方写入，见 stamp_marker）
    after = _sha256(REAL_TEMPLATE)
    if before != after:
        raise RuntimeError(
            "[FATAL] 真模板在变异过程中被修改（%s → %s）—— 这是绝不允许的，"
            "所有变异必须只发生在副本上" % (before, after))
    return dst, desc, before


def stamp_marker(path: str) -> None:
    """在**副本**上写 MUTATION-TEST 标记（证明变异确已落盘的落盘证据）。

    ⚠ 标记写在 tmpdir 里的二进制 .xlsm 中会被 openpyxl 忽略/丢弃，故此处
    写的是**同名旁证文件** ``<副本>.MUTATION-TEST``——它与副本同生共死，
    收尾随 tmpdir 一起被清理，同时能被 ``_verify_mutation_applied`` 自检到。
    """
    with Path(path + "." + MARKER).open("w", encoding="utf-8") as fh:
        fh.write("模板副本结构变异标记\n")


def _verify_mutation_applied(copy_path: str, desc: str) -> None:
    """自检：变异确已落盘，否则**拒绝给出判别力结论**。

    没有这一步，「变异没注入 → 套件全绿 → 误记为恒绿/无判别力」就是假绿
    （2026-09-01 教训）。三道关：
      ① 标记文件存在（落盘证据）；
      ② 副本能被 openpyxl 打开（排除「变异把文件改坏了」——那种红证明不了判据）；
      ③ 副本哈希与真模板**不同**（排除「变异其实没生效」）。
    """
    import openpyxl

    marker = copy_path + "." + MARKER
    if not os.path.exists(marker):
        raise RuntimeError("[FATAL] 变异标记不存在，变异未落盘：%s（%s）"
                           % (marker, desc))
    if _sha256(copy_path) == _sha256(REAL_TEMPLATE):
        raise RuntimeError("[FATAL] 副本与真模板哈希相同，变异实际未生效：%s" % desc)
    try:
        wb = openpyxl.load_workbook(copy_path)
        wb.close()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "[FATAL] 变异后的副本无法被 openpyxl 打开（%s）：%s\n"
            "       这会让套件崩在加载阶段 —— 那种红证明不了任何判据，拒绝计入。"
            % (desc, exc))


def run_suite(suite: str, template_path: str | None) -> tuple[bool, str]:
    """跑一个套件，返回 (是否判红, 详情)。退出码非 0 即红（与总入口同口径）。"""
    rc, detail, _failed = run_suite_verbose(suite, template_path)
    return rc, detail


def run_suite_verbose(suite: str, template_path: str | None) -> tuple[bool, str, set]:
    """同run_suite，但额外返回**失败用例名集合**。

    失败用例名是「判红归因」的唯一依据：光看退出码无法区分
    「因为这条不变量被破坏而红」与「因为别的原因（如下节缓存值丢失）而红」。
    """
    script = os.path.join(_HERE, "test_%s.py" % suite)
    if not os.path.exists(script):
        return False, "套件文件不存在", set()
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [os.path.join(_ROOT, "src"), _ROOT, env.get("PYTHONPATH", "")]).strip(os.pathsep)
    if template_path is None:
        env.pop(TEMPLATE_ENV, None)
    else:
        env[TEMPLATE_ENV] = template_path
    try:
        proc = subprocess.run([sys.executable, script], cwd=_ROOT,
                              capture_output=True, text=True, env=env,
                              timeout=300, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return False, "超时 300s", set()
    out = (proc.stdout or "") + (proc.stderr or "")
    failed = set()
    for ln in out.splitlines():
        s = ln.strip()
        if s.startswith("FAILED ") or s.startswith("ERROR "):
            # "FAILED tests/x.py::test_name[case] - msg" → 取 "test_name[case]"
            try:
                node = s.split("::", 1)[1].split(" - ", 1)[0].strip()
                failed.add(node)
            except IndexError:
                failed.add(s[:60])
    if proc.returncode != 0:
        tail = [ln for ln in out.splitlines() if ln.strip()][-2:]
        return True, "rc=%d | %s" % (proc.returncode, " / ".join(tail)[:150]), failed
    return False, "rc=0（未判红）", failed


# --------------------------------------------------------------------------- #
# 空变异对照（null control）—— 本工具最容易被自欺的地方
# --------------------------------------------------------------------------- #
# 为什么必须做：三个套件都是**纯 openpyxl** 仿真，而 openpyxl 的 `load+save`
# 往返**会丢弃公式的缓存值**（`data_only=True` 读出来全是 None）。
# 于是「变异 = load+save 但内容零改动」这条**空变异**也可能让套件判红 ——
# 那时的红与被测不变量**无关**，是往返副作用。
#
# 若不扣掉这部分，任何 `openpyxl.load+save` 类变异都可能被误记成
# 「该套件守住这条不变量」的判别力证据 —— 这正是选点纪律②
# （替换必须是语义劣化，红必须由判据本身触发）要求排除的。
#
# 做法：先跑一次空变异，记下它天然就红的那批用例（`_NULL_RED`），
# 判定某条变异「有效判红」时要求：**除空变异固有失败外，还新增了失败用例**。
# --------------------------------------------------------------------------- #
def _mut_null_resave(path: str) -> str:
    """空变异：只做 openpyxl load+save 往返，内容**零改动**。"""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        wb.save(path)
    finally:
        wb.close()
    return "空变异（load+save 往返，内容零改动）"


def measure_null_reds() -> dict[str, set]:
    """跑一遍空变异，返回 {套件: 空变异下天然就失败的用例名集合}。"""
    result: dict[str, set] = {}
    for suite in SUITES:
        try:
            copy_path, desc, _h = _make_mutated_copy(_mut_null_resave)
            stamp_marker(copy_path)
            _verify_mutation_applied(copy_path, desc)
            _red, _d, failed = run_suite_verbose(suite, copy_path)
            result[suite] = set(failed)
        except (RuntimeError, AssertionError) as exc:
            raise RuntimeError("空变异对照失败（%s）：%s" % (suite, exc))
    return result


# --------------------------------------------------------------------------- #
# 判定逻辑（抽成纯函数，供 --selftest 注入缺陷）
# --------------------------------------------------------------------------- #
def is_discrimination_gap(red: bool, should_red: bool) -> bool:
    """这一格是不是「判别力缺口」= 期望判红却恒绿。

    抽成纯函数是为了让 ``--selftest`` 能对它注入缺陷 —— 汇总的正确性完全
    建立在它之上，若它恒返回 False，所有缺口都会被静默吞掉（假绿）。
    """
    return bool(should_red) and not bool(red)


def summarize_gaps(rows) -> tuple[int, int, list]:
    """rows = [(name, suite, red, should, verdict, detail)] → (已证维度数, 缺口数, 缺口明细)。"""
    gaps = [r for r in rows if is_discrimination_gap(r[2], r[3])]
    proved = len({r[0] for r in rows if r[3] and r[2]})
    return proved, len(gaps), gaps


# --------------------------------------------------------------------------- #
# --selftest ：判别力自检
#
# 必须能发现两类假绿：**判定逻辑被改成永远判绿**、**被改成永远判红**，
# 外加「变异其实没落盘」这种「变异没注入却跑出结论」的假绿。
# 手法：把判定逻辑换成伪造实现（内存中，不改磁盘），看自检是否报警。
# --------------------------------------------------------------------------- #
def selftest() -> int:
    print("=" * 96)
    print("判别力自检 · 注入「判定逻辑」缺陷，确认自检本身能发现")
    print("=" * 96)
    failures = []

    # 供自检使用的**已知答案**样本：
    #   (变异名, 套件, 是否判红, 是否期望判红)
    # 含一条真缺口（期望判红却绿）、一条已证（期望判红且红）、一条恒绿（不期望）。
    sample = [
        ("del_sheet", "append_batch", True, True),    # 已证
        ("del_sheet", "append_calc", False, True),    # ← 真缺口
        ("inject_INDIRECT", "batch_func", False, False),  # 恒绿（未覆盖，不算缺口）
    ]
    n_proved, n_gaps, gaps = summarize_gaps(sample)
    print("  [%s] 基线判定：已证 %d / 缺口 %d（应为1）"
          % ("✔" if (n_proved, n_gaps) == (1, 1) else "✘", n_proved, n_gaps))
    if (n_proved, n_gaps) != (1, 1):
        failures.append("基线判定错误：期望 (已证1, 缺口1)，实得 (%d, %d)"
                        % (n_proved, n_gaps))

    # --- ① 注入「永远判绿」：缺口判定恒False → 漏报真缺口 ---
    real_is_gap = is_discrimination_gap
    try:
        globals()["is_discrimination_gap"] = lambda red, should: False
        _p, g, _d = summarize_gaps(sample)
        detected = (g != 1)
        print("  [%s] 注入「永远判绿」（缺口恒不报）→ 实得缺口 %d，%s"
              % ("✔ 发现" if detected else "✘ 漏过", g,
                 "自检必须发现" if detected else "**真缺口被静默吞掉= 假绿**"))
        if not detected:
            failures.append("注入「永远判绿」后自检仍漏报真缺口——汇总逻辑失效")
    finally:
        globals()["is_discrimination_gap"] = real_is_gap

    # --- ② 注入「永远判红」：缺口判定恒 True → 误报恒绿维度为缺口 ---
    try:
        globals()["is_discrimination_gap"] = lambda red, should: True
        _p, g, _d = summarize_gaps(sample)
        detected = (g == 3)          # 3 条全被误报成缺口
        print("  [%s] 注入「永远判红」（凡非绿即缺口）→ 实得缺口 %d，%s"
              % ("✔ 发现" if detected else "✘ 漏过", g,
                 "恒绿维度被误报" if detected else "**误报= 结论不可信**"))
        if not detected:
            failures.append("注入「永远判红」后自检未察觉误报——汇总逻辑失效")
    finally:
        globals()["is_discrimination_gap"] = real_is_gap

    # --- ③ 真实端到端：del_sheet 变异必须让套件真判红（证明通道本身有效）---
    copy_path, desc, _h = _make_mutated_copy(_mut_del_sheet)
    try:
        stamp_marker(copy_path)
        _verify_mutation_applied(copy_path, desc)
        red, detail = run_suite("append_batch", copy_path)
        print("  [%s] 端到端 del_sheet → append_batch %s"
              % ("✔ 判红" if red else "✘ 未判红", detail))
        if not red:
            failures.append("端到端基线未判红：del_sheet 变异下 append_batch 全绿，"
                            "说明覆盖通道或判定链路已失效")
    finally:
        pass  # tmpdir 由 _force_cleanup 统一回收

    # --- ④ 恒绿维度反证：实测仍恒绿的 inject_INDIRECT@batch_func 必须仍判绿---
    # ⚠ 2026-10-08：原先这条用的是 break_RAND@append_batch，而该维度**现已修好判红**，
    # 继续拿它当「必须恒绿」的样本会让自检**假失败**（把真判红当异常）。
    # 故换成实测仍恒绿的组合，并保持「恒绿维度不得虚报判红」的检查力不变。
    copy2, desc2, _h2 = _make_mutated_copy(_mut_inject_indirect)
    try:
        stamp_marker(copy2)
        _verify_mutation_applied(copy2, desc2)
        red, detail = run_suite("batch_func", copy2)
        print("  [%s] 恒绿维度反证 inject_INDIRECT → batch_func %s"
              % ("✔ 仍判绿（符合实测）" if not red else "✘ 竟判红", detail))
        if red:
            failures.append("实测恒绿维度 inject_INDIRECT@batch_func 竟判红，判定口径需复核")
    finally:
        pass

    # --- ④b 已修好维度必须仍然判红（防「修复被静默回退」）---
    copy2b, desc2b, _h2b = _make_mutated_copy(_mut_break_i_abs)
    try:
        stamp_marker(copy2b)
        _verify_mutation_applied(copy2b, desc2b)
        red, detail = run_suite("append_batch", copy2b)
        print("  [%s] 已修维度反证 break_I_abs → append_batch %s"
              % ("✔ 仍判红（修复未回退）" if red else "✘ 竟恒绿", detail))
        if not red:
            failures.append("2026-10-08 已判红的 break_I_abs 竟恒绿 —— "
                            "写死列位的修复被回退，或断言又退回自推导式跳过")
    finally:
        pass

    # --- ⑤ 空变异对照：openpyxl往返丢缓存值会造成的「无差别红」必须被识别出来 ---
    nulls = measure_null_reds()
    noisy = {s: sorted(v) for s, v in nulls.items() if v}
    print("  [%s] 空变异对照：%s"
          % ("✔ 已识别往返副作用" if noisy else "✔ 往返无损", noisy or "无固有失败"))
    if noisy:
        print("       → 上述用例在**任何** load+save 变异下都会红，判定时已扣除")

    # --- ⑥ 变异未落盘必须被拒（防「变异没注入 → 全绿」假绿）---
    try:
        _verify_mutation_applied(os.path.join(_HERE, "__definitely_missing__.xlsm"), "不存在")
        failures.append("变异未落盘时 _verify_mutation_applied 未拒绝")
        print("  [✘] 未落盘变异未被拒绝")
    except RuntimeError:
        print("  [✔] 未落盘变异被正确拒绝（防假绿）")

    # --- ⑦ 副本与真模板同哈希必须被拒（变异其实没生效）---
    same = os.path.join(tempfile.gettempdir(), "_tplmut_identical.xlsm")
    try:
        shutil.copy2(REAL_TEMPLATE, same)
        stamp_marker(same)
        _verify_mutation_applied(same, "与真模板完全相同")
        failures.append("副本与真模板同哈希时未拒绝（变异未生效却给了结论）")
        print("  [✘] 同哈希副本未被拒绝")
    except RuntimeError:
        print("  [✔] 同哈希副本被正确拒绝（变异未生效）")
    finally:
        for suffix in ("", "." + MARKER):
            try:
                os.remove(same + suffix)
            except OSError:
                pass

    _force_cleanup()
    print("-" * 96)
    if failures:
        print("自检失败 %d 项：" % len(failures))
        for f in failures:
            print("· %s" % f)
        return 1
    print("判别力自检全部通过 ✔（能发现永远判绿 / 永远判红 / 变异未落盘 / 同哈希）")
    return 0


# --------------------------------------------------------------------------- #
def main(argv: list[str]) -> int:
    args = list(argv)

    if "--selftest" in args:
        rc = selftest()
        _force_cleanup()
        return rc

    only = None
    if "--only" in args:
        i = args.index("--only")
        only = args[i + 1] if i + 1 < len(args) else args[i].split("=", 1)[-1]

    if "--list" in args:
        print("模板副本结构变异清单（%d 条）：" % len(_CASES))
        for name, _fn, expect, desc in _CASES:
            print("  %-22s 期望判红: %s" % (name, ", ".join(expect) or "（无 —— 全恒绿）"))
            print("      %s" % desc)
        return 0

    residue = precheck_no_residue([_HERE])
    if residue:
        print("[FATAL] 检测到变异残留 %s，拒绝执行：%s" % (MARKER, residue))
        return 2

    baseline_hash = _sha256(REAL_TEMPLATE)
    if not os.path.exists(REAL_TEMPLATE):
        print("[FATAL] 真模板不存在：%s" % REAL_TEMPLATE)
        return 2

    cases = [(n, f, e, d) for n, f, e, d in _CASES
             if only is None or only in n]

    print("=" * 100)
    print("模板副本结构变异 · 判别力验证（%d 条变异 × %d 套件）"
          % (len(cases), len(SUITES)))
    print("真模板（只读，绝不修改）：%s" % REAL_TEMPLATE)
    print("  sha256 = %s" % baseline_hash)
    print("=" * 100)

    # 基线：不设环境变量时三套件必须全绿 —— 证明「覆盖默认行为不变」这条前提成立。
    print("\n【前置基线】不设 %s，三套件应全绿：" % TEMPLATE_ENV)
    base_ok = True
    for suite in SUITES:
        red, detail = run_suite(suite, None)
        flag = "✔绿" if not red else "✘ 红"
        print("  [%s] %-14s %s" % (flag, suite, detail))
        if red:
            base_ok = False
    if not base_ok:
        print("\n[FATAL] 基线不绿：覆盖机制的「默认行为不变」前提不成立，"
              "后续判红结论不可信。中止。")
        _force_cleanup()
        return 2
    print("  → 基线全绿，覆盖机制默认行为不变 ✔")

    rows = []
    t0 = time.time()

    # ---- 空变异对照：扣掉 openpyxl往返副作用带来的「无差别红」----
    print("\n【空变异对照】load+save 往返、内容零改动 → 记录天然就红的用例：")
    null_reds = measure_null_reds()
    for suite in SUITES:
        hit = sorted(null_reds.get(suite, ()))
        print("  · %-14s %s" % (suite, ("、".join(hit) if hit else "（无 —— 往返无损）")))
    if any(null_reds.values()):
        print("  ⚠ openpyxl 往返会丢公式缓存值，故上述用例**任何** load+save 类变异都会红。")
        print("    判定「有效判红」时必须**新增**失败用例，否则不计判别力证据。")

    print()
    for name, mutator, expect, desc in cases:
        print("【变异】%s —— %s" % (name, desc))
        try:
            copy_path, mdesc, _h = _make_mutated_copy(mutator)
            stamp_marker(copy_path)
            # 关键：先自检变异确已落盘，否则拒绝给结论（防假绿）
            _verify_mutation_applied(copy_path, mdesc)
        except (RuntimeError, AssertionError) as exc:
            print("  [FATAL] 变异未确证落盘，拒绝计入判别力结论：%s" % str(exc)[:160])
            _force_cleanup()
            return 2
        for suite in SUITES:
            raw_red, detail, failed = run_suite_verbose(suite, copy_path)
            new_fail = failed - null_reds.get(suite, set())
            should = suite in expect
            if raw_red and new_fail:
                verdict = "✔ 判红（归因成立：新增失败 %d 项）" % len(new_fail)
                real_red = True
            elif raw_red and not new_fail:
                verdict = ("✘ 红但无归因（仅空变异固有失败 → 往返副作用，"
                           "不算判别力证据）")
                real_red = False
            elif not raw_red:
                verdict = "— 恒绿（已登记为未覆盖）"
                real_red = False
            else:  # pragma: no cover
                verdict, real_red = "—", False
            rows.append((name, suite, real_red, should, verdict, detail))
            print("  [%-4s] %-14s %s"
                  % ("红" if raw_red else "绿", suite, verdict[:110]))
        print()

    # ---- 汇总 ----
    print("=" * 100)
    print("%-22s %-14s %-8s %-8s %s"
          % ("变异", "套件", "退出码", "期望", "结论"))
    print("-" * 100)
    for name, suite, real_red, should, verdict, _d in rows:
        print("%-22s %-14s %-8s %-8s %s"
              % (name, suite, "红" if real_red else ("红*" if "无归因" in verdict else "绿"),
                 "判红" if should else "恒绿", verdict))
    print("-" * 100)

    # 判别力缺口 = 「期望判红却没红」，这是必须修的真问题
    proved, n_gaps, gaps = summarize_gaps(rows)
    uncovered = len({r[0] for r in rows if not r[3]})
    print("-" * 100)
    print("判红维度已证 %d/%d 条变异　｜　如实登记为未覆盖：%d 条　｜　判别力缺口：%d　｜　耗时 %.1fs"
          % (proved, len(cases), uncovered, n_gaps, time.time() - t0))
    print("「红*」= 退出码非 0 但**归因不成立**（仅空变异固有失败 = openpyxl 往返副作用）"
          "，按纪律**不计判别力证据**，如实登记为未覆盖。")

    if gaps:
        print()
        print("⚠ 以下「期望判红却恒绿」是**判别力缺口**（套件测不到该维度）：")
        for name, suite, _r, _s, _v, detail in gaps:
            print("· %-22s %-14s %s" % (name, suite, detail))
    print()
    print("恒绿维度说明：这些格不是「判别力缺口」（缺口 = 期望判红却恒绿），而是")
    print("**如实登记的未覆盖** —— 按 _CASES 的 expect 列逐条对照即可定位。")
    print("两类根因不同：① 该套件**根本不覆盖**这个维度（如 batch_func 不看公式内容）；")
    print("② 断言自推导致变异被吸收（2026-10-08 已对 break_RAND / break_I_abs 修掉，")
    print("   merge_at_append 则属「变异没打到锚点」，已把变异点改到appendCol 本身）。")

    # ---- 收尾：零残留 ----
    _force_cleanup()
    left = precheck_no_residue([_HERE])
    final_hash = _sha256(REAL_TEMPLATE)
    if left:
        print("\n[FATAL] 结束时仍有 %s 残留：%s" % (MARKER, left))
        return 2
    if final_hash != baseline_hash:
        print("\n[FATAL] 真模板哈希已变：%s → %s" % (baseline_hash, final_hash))
        return 2
    print("\n收尾检查：真模板 sha256 未变（%s）✔工作区零 %s 残留 ✔"
          % (final_hash[:16], MARKER))
    # 有判别力缺口 -> 非 0；有判红即证明通道有效
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))