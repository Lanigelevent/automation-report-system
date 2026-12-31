# -*- coding: utf-8 -*-
"""A 层抽样内核实现：形态签名/分类、Excel 语义求值、修正判定与确定性抽样（自 ``sampling.py`` 抽出）。"""
from __future__ import annotations

import decimal
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# 列号 ↔ 列字母：收敛到 `core/column_ref.py`（单一事实源，本模块只转发）。
# 别名沿用既有私有名（`_col_index` / `_col_letters`）⇒ 本模块内的调用点与
# 既有「非法引用 ⇒ #REF!」的容错行为都不变。
from monitor_tool.core.sampling_parser import (
    _CMP_OPS,
    ExcelError,
    UnsupportedShape,
    _parse_ref,
)

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #

#: 本模块**认识**的函数（其余一律拒绝求值 ⇒ 不猜）。
#: ⚠ 这个子集是按 2026-10-20 实测的 9 种形态的函数并集定的：
#:   LET / RAND / IF / AND / OR / ABS / MAX / MIN / CEILING / SIGN / ROUND /
#:   OFFSET / ISNUMBER / EXP。

#: 形态签名 → 形态名（**来自真机实测**；键是签名的 blake2b-64 摘要）。
#:
#: ⚠ **这份清单是"启用许可"**：工作簿里的抽样公式若出现**未登记**的形态
#:   ⇒ A 层**拒绝启用**（形态变了就得重新对拍，不能静默算错）。
#: ⚠ 变更方式：先跑 `tools/_scan_let_formulas.py --full` 拿到新形态，
#:   再用 `tests/test_sampling.py::test_known_shapes_cover_real_templates`
#:   的报错信息里的摘要登记进来（**必须同时**补真机对拍证据）。
#:
#: 📌 **11 条 = 12 种实测形态的 11 种结构**（2026-10-20 实测 + 2026-10-23 补登）：
#:   探针按"数字保留"得标准模板 **6 种**形态；本模块按"数字也归一"得 **5 种结构**
#:   ⇒ 差别只有一处：**墙顶垂直位移（79 条）与地表垂直位移（48 条）结构完全相同**，
#:   只是限差/噪声参数不同（-0.5/0.3/2 vs -1.6/0.5/5）⇒ 同一个求值器可覆盖两者。
#:   覆盖数校验：12（生产）+ 1386（标准）+ 286（用户模板）= **1684 条含 RAND 的公式**，
#:   全部落在这 11 种结构内（`tests/test_sampling.py` 会对真模板复核）。
#:
#: 📌 **2026-10-23 补登 3 条「用户模板」形态**（真机实证 · 用户提供的真实模板对）：
#:   那套模板的抽样公式**少了 `MaxDeviationNow`** ⇒ 越限差只有**单段**
#:   （``excess = MAX(0, |dev| - MaxDeviation)``），而标准模板是
#:   ``excess = MAX(excessNow, excessCum)`` 两段 ⇒ **结构不同、签名不同、必须单列**。
#:   ⇒ 未登记时 A 层「拒绝算、不猜」是对的（契约正确行为），但用户这套模板就永远
#:   拿不到自算抽样 ⇒ 本轮补登（求值器本身是通用的，按 LET 变量名求值 ⇒ 不用改代码）。
KNOWN_SHAPES: dict[str, str] = {
    # —— 生产汇总表（data/_uat_user/汇总表.xlsm）· 12 条 ——
    "24392b9353935233": "生产·垂直位移",
    "063f55eff770e467": "生产·水平位移",
    "ebc5b10eed90b27d": "生产·坑外水位",
    # —— 标准模板（data/templates/模板.xlsm）· 1386 条 ——
    "d18ac4cbd1cbda60": "标准·垂直位移（mm 单位族 · 墙顶/地表）",
    "f3ce2b7887f38766": "标准·水平位移（flat 族）",
    "56b1962816279e81": "标准·坑外水位（mm 单位族）",
    "445e6642a7038ba5": "标准·墙身测斜（高斯累计）",
    "18e06a7129c4b8d3": "标准·支撑轴力（最简线性）",
    # —— 用户模板（logs/_tpl_user/汇总表模板.xlsm）· 286 条 · 2026-10-23 补登 ——
    #   ⚠ 这三个形态**都比标准模板少一个 `MaxDeviationNow`** ⇒ 越限差是**单段**的。
    "f0401152d6512491": "用户模板·垂直位移（mm 单位族 · 单段越限差）",
    "f6cc92ccb93cb14f": "用户模板·坑外水位（mm 单位族 · mf 带兜底 · 单段越限差）",
    "19a55cf7a243a129": "用户模板·水平位移（flat 族 · 单段越限差）",
    #   ⚠ 墙身测斜是**裸式**（只有 raw、无 LET/cum/dev/over/corr 修正链）⇒ 登记只为求值器算得对；
    #     2026-11-10 修了 `EXP` 负号优先级（原式被算成 `EXP(+x^2)`，虚高 800 倍）⇒ 新旧都登记。
    "0e6304b732ca5119": "用户模板·墙身测斜（高斯裸式 · 无修正链）",
    "d3e6df8e8921bab4": "用户模板·墙身测斜（高斯裸式 · 负号已修正）",
}

#: 修正量在 LET 绑定里的**候选变量名**（按优先级）。
#:
#: ⚠ 三种家族的形态各有各的写法：
#:   · ``correction`` / ``correction_mm`` —— 标准模板的"越限差修正"家族；
#:   · ``corr`` —— 墙身测斜（累计偏差夹取）；
#:   · ``adj`` —— 生产汇总表（"步数 × 步长"的折回）。
_CORRECTION_VARS = ("correction", "correction_mm", "corr", "adj")

#: 越限差量（excess）在 LET 绑定里的候选变量名。
_EXCESS_NOW_VARS = ("excessNow", "excessNow_mm")
_EXCESS_CUM_VARS = ("excessCum", "excessCum_mm")



# --------------------------------------------------------------------------- #
# Excel 语义（与 WPS 对齐）
# --------------------------------------------------------------------------- #

def excel_round(x: float, digits: int) -> float:
    """Excel ``ROUND``（四舍五入、**远离零**）。

    ⚠ 不能用 Python 内建 ``round()``（银行家舍入），否则恰好 ``.5`` 时与
      WPS 差一格 ⇒ 落盘值复算不出来。
    ⚠⚠ **必须先做 15 位有效数字规整**（Excel 的"显示精度"规则）——
      这是 2026-10-20 真机对拍（``tests/verify_sampling_eval.py``）**实测抓到的**：
      ``ROUND(-0.325, 2)`` 在 WPS 上是 **-0.33**，而按"最短十进制"
      （``repr``）算是 **-0.32** ⇒ 差一格。
      根因：``-0.325`` 的二进制值是 ``-0.32499999999999996``（尾数略小），
      而 Excel 先把它按 **15 位有效数字**显示成 ``-0.325``（于是成了"恰好 .5"
      ⇒ 远离零 ⇒ -0.33）⇒ **对齐 Excel 就必须先规整**。
    """
    # ① Excel 的 15 位有效数字规整（ROUND_HALF_EVEN，与 Excel 显示口径一致）
    d = decimal.Context(prec=15, rounding=decimal.ROUND_HALF_EVEN).plus(
        decimal.Decimal(float(x)))
    # ② 再按"远离零"取到指定位数
    q = decimal.Decimal(1).scaleb(-int(digits))
    return float(d.quantize(q, rounding=decimal.ROUND_HALF_UP))


def excel_ceiling(x: float, significance: float) -> float:
    """Excel ``CEILING(number, significance)``（**向 +∞ 取整**到 significance 的倍数）。

    📌 **本模块是 Excel 语义的单一真源**（2026-10-20）⇒
      ``core/limit_judge.py`` 已改为**导入**这里（此前两边各一份实现、且那边
      带 ``-1e-9`` 浮点保护 ⇒ 同一语义两处实现 ⇒ 已收敛）。
    ⇒ 影响面已量化：真实落盘件逐行对比**结论零差异**（标准模板 286 行全自洽）。
    """
    if significance == 0:
        raise ExcelError("#DIV/0!")
    if x > 0 and significance < 0:
        raise ExcelError("#NUM!")
    return math.ceil(x / significance) * significance


def excel_sign(x: float) -> int:
    """Excel ``SIGN``：正→1 / 负→-1 / 0→0。"""
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


# --------------------------------------------------------------------------- #
# **Excel 语义的单一真源**（2026-10-20 起）
#
# 为什么提升为公开：``core/limit_judge.py`` 此前**自己**实现了一份 ROUND/CEILING
# ⇒ 同一语义两处实现（本仓最高危模式）⇒ 且两边浮点口径**不同**（那边无 15 位
# 有效数字规整、``CEILING`` 还带 -1e-9 保护）⇒ 判官与 A 层可能对同一格给出
# **相反**的结论（切片②接线后必然撞上）。
#
# ⇒ 真相源定在**本模块**（它的本职就是"按 Excel 语义算"）⇒ 判官改为**导入**这里。
# ⇒ 影响面已量化（2026-10-20，真实落盘件逐行对比）：标准模板 286 行，两种口径
#   **结论完全相同**（全自洽，0 行差异）；生产汇总表 0 行可判（形态不受本判官
#   支持）⇒ **换口径不改变任何真机结论**。
#
# ⚠ 私有别名保留：既有调用点/测试用 ``_excel_*`` 名 ⇒ 改公开名不应打断它们
#   （别名指向**同一个对象** ⇒ 不构成第二份实现）。
# --------------------------------------------------------------------------- #
_excel_round = excel_round
_excel_ceiling = excel_ceiling
_excel_sign = excel_sign


def _truthy(v: Any) -> bool:
    """Excel 的真值判定：数值非零为真；空串为假；其它文本为真。"""
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.upper() != ""
    return True


def _as_number(v: Any) -> float:
    """把值转成 float；文本按 Excel 规则解析；空 → 0；错误值 → 传播。"""
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            raise ExcelError("#NUM!")
        return f
    if isinstance(v, str):
        t = v.strip()
        if not t:
            return 0.0
        try:
            return float(t)
        except ValueError:
            raise ExcelError("#VALUE!") from None
    raise ExcelError("#VALUE!")


@dataclass
class EvalContext:
    """一次求值的上下文。

    ⚠ ``rand_value`` **必须由调用方注入**（本模块**从不**自己随机）：
       抽样所有权是本层存在的全部理由（E1-b）⇒ 随机源必须**可复算**。
    """

    sheet: str
    row: int
    col: int
    rand_value: float
    resolve: Callable[[int, int], Any]
    #: 求值过程中**顺手收集**的 LET 绑定值（单次求值 ⇒ 不重复算一遍）
    bindings_out: dict[str, Any] = field(default_factory=dict)

    def cell_value(self, row: int, col: int) -> Any:
        """读某个格的值（缺格 ⇒ ``None``，Excel 语义：空参与运算按 0）。"""
        return self.resolve(row, col)


def _clone_ctx(ctx: EvalContext) -> EvalContext:
    """复制一个上下文（**绑定收集器另起一个** ⇒ 互不污染）。"""
    return EvalContext(sheet=ctx.sheet, row=ctx.row, col=ctx.col,
                       rand_value=ctx.rand_value, resolve=ctx.resolve,
                       bindings_out={})


@dataclass
class EvalResult:
    """一次求值的结果。"""

    value: Any = None
    bindings: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    correction: "CorrectionInfo | None" = None


@dataclass
class CorrectionInfo:
    """"本行是否被模板施加了修正"的结论（E1-b 的可判定内核）。

    ⚠ ``applied is None`` 表示**该形态不暴露修正量** ⇒ **不可判定**
      （不得读成"没被修正"）。
    """

    applied: bool | None = None
    amount: float | None = None          # 修正量（**绑定变量自身的单位**）
    amount_in_output: float | None = None  # 修正量（**落盘单位**）= 修正后 - 未修正
    excess_now: float | None = None      # 本次越限差量
    excess_cum: float | None = None      # 累计越限差量
    basis: str = ""                      # 依据（哪个 LET 变量）


def _eval_node(node: tuple, ctx: EvalContext, env: dict[str, Any]) -> Any:
    """求值一个 AST 节点。"""
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "str":
        return node[1]
    if kind == "bool":
        return node[1]
    if kind == "ref":
        row, col = _parse_ref(node[1])
        return ctx.cell_value(row, col)
    if kind == "var":
        if node[1] in env:
            return env[node[1]]
        raise ExcelError("#NAME?")
    if kind == "un":
        v = _as_number(_eval_node(node[2], ctx, env))
        return -v if node[1] == "-" else v
    if kind == "bin":
        return _eval_bin(node, ctx, env)
    if kind == "call":
        return _eval_call(node, ctx, env)
    raise UnsupportedShape("未知节点：%r" % (kind,))


def _eval_bin(node: tuple, ctx: EvalContext, env: dict[str, Any]) -> Any:
    """二元运算（含比较）。"""
    op = node[1]
    left = _eval_node(node[2], ctx, env)
    right = _eval_node(node[3], ctx, env)
    if op in _CMP_OPS:
        # ⚠ Excel 比较：数值 vs 文本 ⇒ 文本恒大于数值；此处只处理数值/文本同型，
        #   跨型按 Excel 规则（文本 > 数字）处理，不猜。
        if isinstance(left, str) != isinstance(right, str):
            if op == "=":
                return False
            if op == "<>":
                return True
            return isinstance(left, str)
        if isinstance(left, str):
            c = (left > right) - (left < right)
        else:
            a, b = _as_number(left), _as_number(right)
            c = (a > b) - (a < b)
        if op == "=":
            return c == 0
        if op == "<>":
            return c != 0
        if op == ">":
            return c > 0
        if op == ">=":
            return c >= 0
        if op == "<":
            return c < 0
        return c <= 0
    if op == "&":
        # ⚠ 文本拼接**不走数值转换**（"a"&"b" 里的 "a" 不是数字 ⇒ 转换会报 #VALUE!）
        return _as_text(left) + _as_text(right)
    a = _as_number(left)
    b = _as_number(right)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        if b == 0:
            raise ExcelError("#DIV/0!")
        return a / b
    if op == "^":
        try:
            r = a ** b
        except (OverflowError, ValueError):
            raise ExcelError("#NUM!") from None
        if isinstance(r, complex):
            raise ExcelError("#NUM!")
        return float(r)
    raise UnsupportedShape("不支持的运算符：%r" % (op,))


def _as_text(v: Any) -> str:
    """值 → Excel 文本（数值去掉多余的 ``.0``）。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _eval_call(node: tuple, ctx: EvalContext, env: dict[str, Any]) -> Any:
    """函数调用。"""
    name = node[1]
    args = node[2]
    if name == "IF":
        if len(args) not in (2, 3):
            raise UnsupportedShape("IF 参数个数非法")
        cond = _eval_node(args[0], ctx, env)
        if _truthy(cond):
            return _eval_node(args[1], ctx, env)
        if len(args) == 3:
            return _eval_node(args[2], ctx, env)
        return False
    if name == "AND":
        return all(_truthy(_eval_node(a, ctx, env)) for a in args)
    if name == "OR":
        return any(_truthy(_eval_node(a, ctx, env)) for a in args)
    if name == "ISNUMBER":
        # ⚠ Excel：ISNUMBER(错误值) = FALSE（**不传播**错误）——这正是模板里
        #   "IF(ISNUMBER(OFFSET(...)),OFFSET(...),lz)" 的用意。
        try:
            v = _eval_node(args[0], ctx, env)
        except ExcelError:
            return False
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if name == "ABS":
        return abs(_as_number(_eval_node(args[0], ctx, env)))
    if name == "EXP":
        try:
            return math.exp(_as_number(_eval_node(args[0], ctx, env)))
        except OverflowError:
            raise ExcelError("#NUM!") from None
    if name == "SIGN":
        return excel_sign(_as_number(_eval_node(args[0], ctx, env)))
    if name == "ROUND":
        x = _as_number(_eval_node(args[0], ctx, env))
        digits = int(_as_number(_eval_node(args[1], ctx, env)))
        return excel_round(x, digits)
    if name == "CEILING":
        x = _as_number(_eval_node(args[0], ctx, env))
        sig = _as_number(_eval_node(args[1], ctx, env))
        return excel_ceiling(x, sig)
    if name in ("MAX", "MIN"):
        vals = [_as_number(_eval_node(a, ctx, env)) for a in args]
        if not vals:
            raise UnsupportedShape("%s 无参数" % name)
        return max(vals) if name == "MAX" else min(vals)
    if name == "OFFSET":
        if len(args) < 3:
            raise UnsupportedShape("OFFSET 参数不足")
        ref = args[0]
        if ref[0] != "ref":
            raise UnsupportedShape("OFFSET 的第一个参数必须是单元格引用")
        row, col = _parse_ref(ref[1])
        drow = int(_as_number(_eval_node(args[1], ctx, env)))
        dcol = int(_as_number(_eval_node(args[2], ctx, env)))
        if row + drow < 1 or col + dcol < 1:
            raise ExcelError("#REF!")
        return ctx.cell_value(row + drow, col + dcol)
    if name == "RAND":
        if ctx.rand_value is None:
            raise ExcelError("#RAND!")
        return float(ctx.rand_value)
    if name == "LET":
        return _eval_let(args, ctx, env)
    if name == "%":
        return _as_number(_eval_node(args[0], ctx, env)) / 100.0
    raise UnsupportedShape("不支持的函数：%s" % name)


def _eval_let(args: list[tuple], ctx: EvalContext, env: dict[str, Any]) -> Any:
    """``LET(name1, expr1, ..., nameN, exprN, final)``：顺序绑定 + 返回末项。

    ⚠ 绑定值**顺手写进** ``ctx.bindings_out`` ⇒ 修正判定不用再算一遍
      （单次求值 ⇒ 既省时间，也不会出现"两遍算出的值不一致"）。
    """
    if len(args) < 3 or len(args) % 2 == 0:
        raise UnsupportedShape("LET 参数个数非法（须为奇数）")
    local = dict(env)
    for i in range(0, len(args) - 1, 2):
        name_node = args[i]
        if name_node[0] != "var":
            raise UnsupportedShape("LET 的绑定名必须是标识符")
        value = _eval_node(args[i + 1], ctx, local)
        local[name_node[1]] = value
        ctx.bindings_out[name_node[1]] = value
    return _eval_node(args[-1], ctx, local)


# --------------------------------------------------------------------------- #
# 形态识别
# --------------------------------------------------------------------------- #

