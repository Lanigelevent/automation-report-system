# -*- coding: utf-8 -*-
"""抽样公式的词法/语法解析与单元格引用（自 ``sampling_eval.py`` 抽出）。"""
from __future__ import annotations

import re

from monitor_tool.core.column_ref import col_index as _col_index
from monitor_tool.core.column_ref import col_letter as _col_letters

_SUPPORTED_FUNCS = frozenset({
    "LET", "RAND", "IF", "AND", "OR", "ABS", "MAX", "MIN", "CEILING",
    "SIGN", "ROUND", "OFFSET", "ISNUMBER", "EXP",
})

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

        ⚠ **为什么不是 `while self.accept_op("%") is not None`**（由变异试点查出）：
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

