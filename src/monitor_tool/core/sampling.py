"""T2 阶段 1 A 层 · 切片①：Python 轨自算抽样的**可判定内核**（形态识别 + 求值 + 修正判定）。

为什么要有这个模块（2026-10-20）
--------------------------------
E1-b「**这一轮模板是否施加了修正**」在**回读侧已被证明不可判定**
（`core/limit_judge.py` 顶部第三段：模板的修正是**多对一映射** ⇒ 抽样与修正的
拆分信息在落盘时已丢失）⇒ 唯一本仓路径是 **"工具自己拥有抽样"**：
Python 侧自己求值模板的抽样公式 ⇒ 知道本次抽样 ⇒ 可**逐行精确**判定。

本模块提供那个"内核"，**但尚未接线**（阶段 1 的 B/C 层）：
  · `shape_signature` / `shape_id` / `classify` —— 形态识别；
    **不认识 ⇒ 拒绝**（返回 None），绝不"按相似猜一个"；
  · `evaluate` —— 按 **Excel 语义**求值抽样公式（``RAND()`` 由调用方注入）；
  · `deterministic_uniform` —— 确定性抽样（同一 seed/格 ⇒ 同一值 ⇒ 可复算）；
  · `correction_verdict` —— 从 LET 绑定的**实算值**判定"本行是否被修正"
    （E1-b 的可判定内核）。

形态来源（**真机实测**，不是推测）
----------------------------------
2026-10-20 只读实测（``tools/_scan_let_formulas.py --full``）：
  · 生产汇总表：12 条含 ``RAND()`` 的公式 ⇒ **3 种形态**
    （垂直位移 / 水平位移 / 坑外水位）；
  · 标准模板：1386 条 ⇒ **6 种形态**（墙身测斜 / 支撑轴力 / 墙顶水平位移 /
    墙顶垂直位移 / 地表垂直位移 / 坑外水位）。
⇒ 共 **9 种形态**，每种都是**单表达式** ⇒ 求值器是"按这 9 种形态的语义"的一套
   小解释器，**不是**通用公式引擎：函数子集固定（见 `_SUPPORTED_FUNCS`），
   超出子集 ⇒ 明确报错，不猜。

⚠ **默认关**：本模块**不接入**任何生产写值路径 ⇒ 现有行为零变化。
   启用前必须先过**真机对拍**（``tests/verify_sampling_eval.py``：
   同一公式、同一输入，WPS 算出的值必须与本模块算出的值一致）。

📌 **Excel 语义的单一真源就在本模块**（``excel_round`` / ``excel_ceiling`` /
   ``excel_sign``）⇒ ``core/limit_judge.py`` 已改为**导入**这里（2026-10-20）。
   此前两处各有一份实现且口径不同（那边无 15 位有效数字规整、``CEILING`` 还带
   ``-1e-9`` 保护）⇒ 同一语义两处实现 ⇒ 已收敛；影响面已量化：真实落盘件
   逐行对比**结论零差异**（标准模板 286 行全自洽）。本模块按
   **Excel 原始语义**实现（无 epsilon），两者的差异**只在这一处**，
   其余函数语义完全一致。
"""

from __future__ import annotations

import decimal
import hashlib
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# 列号 ↔ 列字母：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本模块只转发）。
# 别名沿用既有私有名（`_col_index` / `_col_letters`）⇒ 本模块内的调用点与
# 既有「非法引用 ⇒ #REF!」的容错行为都不变。
from monitor_tool.core.column_ref import col_index as _col_index
from monitor_tool.core.column_ref import col_letter as _col_letters

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #

#: 本模块**认识**的函数（其余一律拒绝求值 ⇒ 不猜）。
#: ⚠ 这个子集是按 2026-10-20 实测的 9 种形态的函数并集定的：
#:   LET / RAND / IF / AND / OR / ABS / MAX / MIN / CEILING / SIGN / ROUND /
#:   OFFSET / ISNUMBER / EXP。
_SUPPORTED_FUNCS = frozenset({
    "LET", "RAND", "IF", "AND", "OR", "ABS", "MAX", "MIN", "CEILING",
    "SIGN", "ROUND", "OFFSET", "ISNUMBER", "EXP",
})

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

_CELL_RE = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")


class UnsupportedShape(Exception):
    """形态不认识 / 用到了不支持的语法 ⇒ **拒绝**（不得"按相似猜一个"）。"""


class ExcelError(Exception):
    """Excel 错误值（``#DIV/0!`` 等）。

    内部用异常实现"错误传播"，对外（``evaluate``）转成 ``EvalResult.error``。
    """

    def __init__(self, code: str = "#VALUE!") -> None:
        """建一个 Excel 错误值（默认 #VALUE!）。"""
        super().__init__(code)
        self.code = code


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


def _parse_ref(text: str) -> tuple[int, int]:
    """``"A1"`` / ``"$A$1"`` → ``(行, 列)``（均 1-based）。"""
    m = _CELL_RE.match((text or "").strip().upper())
    if not m:
        raise ExcelError("#REF!")
    return int(m.group(2)), _col_index(m.group(1))


def parse_ref(text: str) -> tuple[int, int]:
    """公开版：``"A1"`` / ``"$A$1"`` → ``(行, 列)``（均 1-based）。

    供调用方（夹具/测试/接线层）把"单元格名"换算成"行列号"，
    免得各处各写一份列号换算（同一语义两处实现）。
    """
    return _parse_ref(text)


def cell_addr(row: int, col: int) -> str:
    """公开版：``(行, 列)`` → ``"A1"``（行列均 1-based）。

    与 :func:`parse_ref` 互为逆运算 ⇒ 调用方不必自己写列号换算。
    """
    if row < 1 or col < 1:
        raise ExcelError("#REF!")
    return "%s%d" % (_col_letters(col), row)


# --------------------------------------------------------------------------- #
# 词法 / 语法
# --------------------------------------------------------------------------- #

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<number>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)
    | (?P<string>"(?:[^"]|"")*")
    | (?P<word>\$?[A-Za-z_][A-Za-z0-9_.]*(?:\$?\d+)?)
    | (?P<op><=|>=|<>|[-+*/^&<>=(),%])
    """,
    re.VERBOSE,
)

_CMP_OPS = ("=", "<>", ">", ">=", "<", "<=")


class _Tok:
    """词法单元。"""

    __slots__ = ("kind", "text", "pos")

    def __init__(self, kind: str, text: str, pos: int) -> None:
        """建一个词法单元（种类 / 文本 / 在原文中的位置）。"""
        self.kind = kind
        self.text = text
        self.pos = pos

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        """调试用表示（便于看解析过程）。"""
        return "_Tok(%s,%r)" % (self.kind, self.text)


def _tokenize(text: str) -> list[_Tok]:
    """把公式切成词法单元。"""
    out: list[_Tok] = []
    i = 0
    n = len(text)
    while i < n:
        m = _TOKEN_RE.match(text, i)
        if not m:
            raise UnsupportedShape("无法识别的字符 %r（位置 %d）" % (text[i], i))
        i = m.end()
        kind = m.lastgroup or ""
        if kind == "ws":
            continue
        out.append(_Tok(kind, m.group(), m.start()))
    return out


# AST 节点：("num", v) / ("str", s) / ("bool", b) / ("ref", "A1") / ("var", "lz")
#          / ("call", "OFFSET", [args]) / ("un", "-", node) / ("bin", "+", l, r)


class _Parser:
    """递归下降解析器（优先级：比较 < 加减 < 乘除 < 一元 < 幂 < 后缀）。"""

    def __init__(self, toks: list[_Tok]) -> None:
        """用词法单元序列建解析器（从第一个 token 开始）。"""
        self.toks = toks
        self.i = 0

    # -- 取 token ------------------------------------------------------------
    def peek(self) -> _Tok | None:
        """看下一个 token（不消费）；没有了返回 None。"""
        return self.toks[self.i] if self.i < len(self.toks) else None

    def next(self) -> _Tok:
        """取下一个 token 并前移（没有了 ⇒ 抛 UnsupportedShape）。"""
        t = self.peek()
        if t is None:
            raise UnsupportedShape("公式意外结束")
        self.i += 1
        return t

    def accept_op(self, *ops: str) -> str | None:
        """若下一个 token 是给定运算符之一 ⇒ 消费并返回它，否则返回 None。"""
        t = self.peek()
        if t is not None and t.kind == "op" and t.text in ops:
            self.i += 1
            return t.text
        return None

    def expect_op(self, op: str) -> None:
        """必须出现某个运算符，否则抛 UnsupportedShape。"""
        if self.accept_op(op) is None:
            t = self.peek()
            raise UnsupportedShape("期望 %r，实际 %r" % (op, t.text if t else "EOF"))

    # -- 文法 ---------------------------------------------------------------
    def parse(self) -> tuple:
        """解析整个公式 ⇒ AST（尾部有多余内容 ⇒ 报错）。"""
        node = self.expr()
        t = self.peek()
        if t is not None:
            raise UnsupportedShape("公式尾部有多余内容：%r" % (t.text,))
        return node

    def expr(self) -> tuple:
        """比较级（Excel 里 ``=``/``<>``/``>``/``>=``/``<``/``<=``）。"""
        node = self.concat()
        op = self.accept_op(*_CMP_OPS)
        if op is None:
            return node
        right = self.concat()
        return ("bin", op, node, right)

    def concat(self) -> tuple:
        """``&``（文本拼接）——优先级：高于比较、低于加减（与 Excel 一致）。"""
        node = self.additive()
        while True:
            op = self.accept_op("&")
            if op is None:
                return node
            node = ("bin", op, node, self.additive())

    def additive(self) -> tuple:
        """加减级（``+`` / ``-``，左结合）。"""
        node = self.multiplicative()
        while True:
            op = self.accept_op("+", "-")
            if op is None:
                return node
            node = ("bin", op, node, self.multiplicative())

    def multiplicative(self) -> tuple:
        """乘除级（``*`` / ``/``，左结合）。"""
        node = self.power()
        while True:
            op = self.accept_op("*", "/")
            if op is None:
                return node
            node = ("bin", op, node, self.power())

    def unary_operand(self) -> tuple:
        """一元正负号的**操作数**（``-x`` / ``+x``；可叠加）。

        ⚠ **Excel 的优先级：一元负号比 ``^`` 更紧**（``-2^2 = 4``，不是 ``-4``）
        ⇒ ``^`` 的**左**操作数必须允许带一元负号（见 :meth:`power`）。
        （2026-10-23 真机对拍抓到的真缺陷：本仓原实现把 ``^`` 放在一元负号**之上**
        ⇒ ``EXP(-((B2-$I$8)/$I$10)^2)`` 被算成 ``EXP(-(x^2))`` 而 WPS（=Excel）算的是
        ``EXP((-(x))^2)`` ⇒ 用户模板「墙身测斜」一行算出 -0.0748 而 WPS 是 19.4999。）
        """
        op = self.accept_op("+", "-")
        if op is not None:
            return ("un", op, self.unary_operand())
        return self.postfix()

    def power(self) -> tuple:
        """幂级（``^``，**右结合**）。

        左操作数走 :meth:`unary_operand`（可带一元负号 ⇒ 符合 Excel 优先级），
        右操作数也走 :meth:`power`（右结合 + 右操作数可带负号，如 ``2^-2``）。
        """
        node = self.unary_operand()
        if self.accept_op("^") is not None:
            return ("bin", "^", node, self.power())
        return node

    def postfix(self) -> tuple:
        """后缀级（百分号 ``%``，可连写：``=50%%`` ⇒ 除以 100 两次）。

        ⚠ **为什么不是 `while self.accept_op("%") is not None`**（§212 由变异试点查出）：
          那一形的退出判据被写反（`is not None`）时**既不消费 token 也不退出** ⇒ 死循环 ⇒
          测试套件只能撞 `runner` 的 180s 上限，被记成 ``timeout`` 而进不了分数
          ⇒ 这一行的判别力**永远量不到**（基线还要求 `error/timeout == 0` ⇒ 整个模块并不进来）。
          改成「以上一时剩余 token 数为上界」：每轮至多消费一个 token ⇒ 上界成立 ⇒
          同一头变异最坏是**多包几层**而必然退出 ⇒ 由断言杀掉，不靠超时上限。
          对合法输入两写法逐点同结果（有界循环只在"没有 % 了"时因 ``break`` 提前退出，
          而真值上那时也已经没有更多 % 可吃）。
        """
        node = self.primary()
        for _ in range(len(self.toks) - self.i):
            if self.accept_op("%") is None:
                break
            node = ("call", "%", [node])
        return node

    def primary(self) -> tuple:
        """基本项：数字 / 文本 / 布尔 / 单元格引用 / 变量 / 函数调用 / 括号组。"""
        t = self.next()
        if t.kind == "number":
            return ("num", float(t.text))
        if t.kind == "string":
            return ("str", t.text[1:-1].replace('""', '"'))
        if t.kind == "op" and t.text == "(":
            node = self.expr()
            self.expect_op(")")
            return node
        if t.kind == "word":
            name = t.text
            upper = name.upper().lstrip("$")
            nxt = self.peek()
            if nxt is not None and nxt.kind == "op" and nxt.text == "(":
                self.expect_op("(")
                args: list[tuple] = []
                closing = self.peek()
                if not (closing is not None and closing.kind == "op"
                        and closing.text == ")"):
                    while True:
                        args.append(self.expr())
                        if self.accept_op(",") is None:
                            break
                self.expect_op(")")
                if upper not in _SUPPORTED_FUNCS:
                    raise UnsupportedShape("不支持的函数：%s" % upper)
                return ("call", upper, args)
            if upper in ("TRUE", "FALSE"):
                return ("bool", upper == "TRUE")
            if _CELL_RE.match(name.upper()):
                return ("ref", name.replace("$", "").upper())
            return ("var", name)
        raise UnsupportedShape("无法解析的词法单元：%r" % (t.text,))


def _parse_formula(formula: str) -> tuple:
    """解析公式 → AST（失败抛 :class:`UnsupportedShape`）。"""
    text = (formula or "").strip()
    if text.startswith("="):
        text = text[1:]
    text = text.replace("_xlfn.", "").replace("_xlpm.", "")
    if not text:
        raise UnsupportedShape("空公式")
    return _Parser(_tokenize(text)).parse()


# --------------------------------------------------------------------------- #
# 求值
# --------------------------------------------------------------------------- #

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

def shape_signature(formula: str) -> str:
    """形态签名：把**列引用**与**数字字面量**都压成 ``#``，其余原样保留。

    为什么要压数字（2026-10-20）：
    同一形态的"限差/步长"等参数会随模板版本变（9.6 → 10、0.5 → 0.25）⇒
    若把数字算进签名，**换参数就换签名** ⇒ 形态清单会无休止地膨胀。
    ⇒ 签名只表达**结构**（函数、LET 变量名、运算符），参数由公式原文携带。

    ⚠ 保留 LET 变量名是**关键**：生产形态用 ``steps``/``adj``、标准形态用
      ``excessNow``/``correction`` ⇒ 结构不同，签名必不同。
    """
    text = (formula or "").strip()
    if text.startswith("="):
        text = text[1:]
    text = text.replace("_xlfn.", "").replace("_xlpm.", "")
    toks = _tokenize(text)
    parts: list[str] = []
    for idx, t in enumerate(toks):
        if t.kind == "number":
            parts.append("#")
        elif t.kind == "word":
            upper = t.text.upper().lstrip("$")
            nxt = toks[idx + 1] if idx + 1 < len(toks) else None
            is_call = nxt is not None and nxt.kind == "op" and nxt.text == "("
            if is_call:
                parts.append(upper)
            elif _CELL_RE.match(upper):
                parts.append("#")
            else:
                parts.append(t.text)
        elif t.kind == "string":
            parts.append('"…"')
        else:
            parts.append(t.text)
    return "".join(parts)


def shape_id(signature: str) -> str:
    """形态签名 → 短摘要（登记进 :data:`KNOWN_SHAPES` 的键）。"""
    h = hashlib.blake2b(signature.encode("utf-8"), digest_size=8).hexdigest()
    return h[:16]


def classify(formula: str) -> str | None:
    """形态识别：返回形态名；**不认识 ⇒ None**（拒绝启用，绝不猜）。"""
    try:
        sig = shape_signature(formula)
    except UnsupportedShape:
        return None
    return KNOWN_SHAPES.get(shape_id(sig))


def extract_refs(formula: str) -> list[str]:
    """抽出公式里引用的**单元格**（去重、保序）。

    供"把公式送进 WPS 求值"的差分对拍用：求值时需要把**被引用的格**
    （基线值、参数格、对照值列）逐个喂给求值器。
    ⚠ 解析失败时退化为正则扫描（宁可粗一点，也不要没有）。
    """
    try:
        ast = _parse_formula(formula)
    except UnsupportedShape:
        out: list[str] = []
        seen: set[str] = set()
        for m in re.finditer(r"\$?[A-Z]{1,3}\$?\d+", formula or ""):
            t = m.group().replace("$", "").upper()
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out
    out = []
    seen = set()

    def walk(node: tuple) -> None:
        """递归遍历 AST，把遇到的单元格引用按出现顺序收集起来。"""
        if node[0] == "ref":
            if node[1] not in seen:
                seen.add(node[1])
                out.append(node[1])
        elif node[0] == "call":
            for a in node[2]:
                walk(a)
        elif node[0] == "un":
            walk(node[2])
        elif node[0] == "bin":
            walk(node[2])
            walk(node[3])

    walk(ast)
    return out


# --------------------------------------------------------------------------- #
# 确定性抽样
# --------------------------------------------------------------------------- #

def deterministic_uniform(seed: str, sheet: str, cell: str) -> float:
    """确定性抽样：同一 ``(seed, sheet, cell)`` ⇒ 同一 ``[0,1)`` 均匀数。

    ⚠ **不用** Python 内建 ``hash()``（带随机盐 ⇒ 跨进程不一致 ⇒ 不可复算）。
      这里用 blake2b ⇒ 跨进程、跨机器、跨版本都稳定。
    """
    key = "%s|%s|%s" % (seed, sheet, cell)
    digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") / float(1 << 64)


# --------------------------------------------------------------------------- #
# 求值 + 修正判定
# --------------------------------------------------------------------------- #

def evaluate(formula: str, ctx: EvalContext) -> EvalResult:
    """求值一条抽样公式，返回**值 + LET 绑定表 + 修正判定**。

    ⚠ 形态不认识 ⇒ 抛 :class:`UnsupportedShape`（**不返回猜测值**）。
    ⚠ 求值出错（Excel 错误值）⇒ 返回 ``EvalResult(error=...)``，**不抛**。
    """
    ast = _parse_formula(formula)
    env: dict[str, Any] = {}
    ctx.bindings_out = {}
    try:
        value = _eval_node(ast, ctx, env)
    except ExcelError as exc:
        return EvalResult(error=exc.code)
    result = EvalResult(value=value, bindings=dict(ctx.bindings_out))
    result.correction = correction_verdict(result)
    # 修正量（**落盘单位**）：把修正变量置 0 重算一次 ⇒ 两者之差即为落盘口径的修正量。
    # ⚠ 这样算出来的单位自动对齐（不必猜 `adj` 是毫米还是米）。
    if result.correction is not None and result.correction.applied:
        unc = uncorrected_value(formula, ctx)
        if unc is not None and isinstance(value, (int, float)):
            result.correction.amount_in_output = float(value) - unc
    return result


def correction_verdict(result: EvalResult) -> CorrectionInfo:
    """从 LET 绑定表判定"本行是否被施加了修正"（E1-b 内核）。

    三条判定依据（按形态家族）：
      · ``correction`` / ``correction_mm`` —— 越限差修正家族；
      · ``corr`` —— 墙身测斜的累计偏差夹取；
      · ``adj`` —— 生产汇总表的"步数 × 步长"折回。

    ⚠ **该形态一个修正变量都没有 ⇒ ``applied = None``（不可判定）**，
      不得读成"没被修正"。
    """
    b = result.bindings or {}
    var = next((v for v in _CORRECTION_VARS if v in b), None)
    if var is None:
        return CorrectionInfo(applied=None, basis="该形态未暴露修正量")
    raw = b.get(var)
    if raw is None:
        return CorrectionInfo(applied=None, basis="修正量求值失败")
    try:
        amount_raw = float(raw)
    except (TypeError, ValueError):
        return CorrectionInfo(applied=None, basis="修正量不是数值")
    return CorrectionInfo(
        applied=amount_raw != 0.0,
        amount=amount_raw,
        excess_now=_first_number(b, _EXCESS_NOW_VARS),
        excess_cum=_first_number(b, _EXCESS_CUM_VARS),
        basis=var,
    )


def _first_number(b: dict[str, Any], names: tuple[str, ...]) -> float | None:
    """从绑定表里取第一个能转成数值的变量值。"""
    for n in names:
        if n in b and b[n] is not None:
            try:
                return float(b[n])
            except (TypeError, ValueError):
                return None
    return None


def uncorrected_value(formula: str, ctx: EvalContext) -> float | None:
    """把修正量置 0 后重算 ⇒ 得到"**未修正**"的落盘值（落盘单位）。

    ⇒ ``修正量(落盘单位) = 修正后的值 - 未修正的值``（单位自动对齐，
    不必猜 ``adj`` 是毫米还是米）。
    ⚠ 形态不暴露修正变量 ⇒ 返回 None（不可判定，不猜）。
    """
    ast = _parse_formula(formula)
    if ast[0] != "call" or ast[1] != "LET":
        return None
    args = ast[2]
    if len(args) < 3 or len(args) % 2 == 0:
        return None
    names = [a[1] for a in args[0:-1:2] if a[0] == "var"]
    var = next((v for v in _CORRECTION_VARS if v in names), None)
    if var is None:
        return None
    env: dict[str, Any] = {}
    local = _clone_ctx(ctx)
    # 先算出全部绑定，再把修正变量改成 0，最后求末项
    try:
        for i in range(0, len(args) - 1, 2):
            name_node = args[i]
            if name_node[0] != "var":
                return None
            env[name_node[1]] = _eval_node(args[i + 1], local, env)
    except ExcelError:
        return None
    env[var] = 0.0
    try:
        return float(_eval_node(args[-1], local, env))
    except ExcelError:
        return None
