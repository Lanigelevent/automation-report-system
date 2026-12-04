# -*- coding: utf-8 -*-
"""受限 Excel 公式求值器：给**只读复算**用，不追求通用。

为什么受限（2026-11-08 §280）
----------------------------
工程计算列里混着物理公式、区间聚合与精度补偿：

* `=7.95*(K2*K2-J2*J2)*0.00001`（支撑轴力：圆环面积 × 系数）
* `=ABS(U2*(L2*L2-K2*K2)*V2)`（水压力）
* `=IF(L2:L5="\\","\\",(AVERAGE(L2:L5)))`（区间平均 + 特殊值）
* `=IF((ROUND(H2+P2,0)-ROUND(H2+P2,2))=0.01,ROUND(H2+P2,0),ROUND(H2+P2,2))`（精度补偿）

本模块只做**按字面求值**——不懂物理，也不需要懂；公式怎么写就怎么算。
**不支持的形态一律返回 `None`**（而非猜一个），由调用方如实 SKIP。

支持范围（超出即 `None`）
------------------------
* 数字、字符串字面量、单元格引用（`K2`）、区间引用（`L2:L5`，仅供 AVERAGE）
* 四则 `+ - * /`、幂 `^`、一元负号、括号
* 比较 `= <> > < >= <=`（用于 IF 条件）
* 函数：`ABS` / `ROUND` / `SIGN` / `CEILING` / `AVERAGE` / `IF` / `OFFSET`
* **日期差**：`=I2/(U2-T2)` 里 U/T 是日期列，Excel 里「日期 − 日期 = 天数」是数值语义，
  本模块照此返回 `(a-b).days`；日期 ± 数字不在此列（那要另立语义）⇒ `None`
* **空单元格在算术里当 0**（Excel 行为）：`=ROUND((M2-K2)*1000+AI2,2)` 的 `AI2` 常为空
* **不支持**：`LET` / `_xlfn.*` / 数组公式 / 交叉引用 / 其他函数

⚠ **`LET` 故意不支持**（2026-11-08 §280 补记）：`LET` 只出现在**生成列**（含 `RAND()` 或
种子化表达式），那条链路归 `_gen_value_oracle`（真机 286 格逐值全等），
在"公式复算"里算它等于**建立第二套真相**。判据侧把它单列成「生成列，由生成值判据覆盖」，
既不算通过也不算算不了。

⚠ 不用 `eval()`：既避免注入，也便于在"不认识的函数"上精确返回 `None`。
"""
from __future__ import annotations

import datetime
import math
import re
from dataclasses import dataclass
from typing import Any, Callable

#: 词法：数字 / 字符串 / 引用 / 区间 / 标识符 / 运算符 / 括号 / 逗号
_TOKEN = re.compile(
    r'\s*(?:'
    r'(?P<num>\d+(?:\.\d+)?)'
    r'|"(?P<str>[^"]*)"'
    r'|(?P<range>[A-Z]{1,2}\d+:[A-Z]{1,2}\d+)'
    r'|(?P<ref>[A-Z]{1,2}\d+)'
    r'|(?P<name>[A-Z_][A-Z0-9_.]*)'
    r'|(?P<op><>|>=|<=|[-+*/^=<>()%,])'
    r')'
)

#: 支持的函数（名字 ⇒ 元数上下限，None = 不限）
_FUNCS: dict[str, tuple[int, int | None]] = {
    "ABS": (1, 1), "ROUND": (2, 2), "SIGN": (1, 1),
    "CEILING": (2, 2), "AVERAGE": (1, None), "IF": (3, 3),
    "OFFSET": (3, 3),
}


class _Unsupported(Exception):
    """遇到不认识的形态（函数/引用/语法）⇒ 整式判"算不了"。"""


@dataclass(frozen=True)
class Token:
    kind: str
    text: str


def _tokenize(src: str) -> list[Token]:
    """切成 token 序列；有无法识别的字符 ⇒ `_Unsupported`。"""
    out: list[Token] = []
    pos = 0
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        if not m:
            raise _Unsupported("无法识别：%r" % src[pos:pos + 12])
        kind = m.lastgroup or ""
        out.append(Token(kind=kind, text=m.group(kind)))
        pos = m.end()
    return out


class _Parser:
    """递归下降：比较 < 加减 < 乘除 < 幂 < 一元 < 原子。"""

    def __init__(self, tokens: list[Token]) -> None:
        self._t = tokens
        self._i = 0

    def peek(self) -> Token | None:
        return self._t[self._i] if self._i < len(self._t) else None

    def take(self) -> Token:
        tok = self.peek()
        if tok is None:
            raise _Unsupported("表达式意外结束")
        self._i += 1
        return tok

    def parse(self) -> Any:
        node = self.compare()
        if self.peek() is not None:
            raise _Unsupported("尾部多余 token：%r" % (self.peek().text,))
        return node

    def compare(self) -> Any:
        node = self.add()
        while True:
            tok = self.peek()
            if tok is None or tok.kind != "op" or tok.text not in ("=", "<>", ">", "<", ">=", "<="):
                return node
            self.take()
            node = ("cmp", tok.text, node, self.add())

    def add(self) -> Any:
        node = self.mul()
        while True:
            tok = self.peek()
            if tok is None or tok.kind != "op" or tok.text not in ("+", "-"):
                return node
            self.take()
            node = ("bin", tok.text, node, self.mul())

    def mul(self) -> Any:
        node = self.pow_()
        while True:
            tok = self.peek()
            if tok is None or tok.kind != "op" or tok.text not in ("*", "/"):
                return node
            self.take()
            node = ("bin", tok.text, node, self.pow_())

    def pow_(self) -> Any:
        node = self.unary()
        tok = self.peek()
        if tok is not None and tok.kind == "op" and tok.text == "^":
            self.take()
            node = ("bin", "^", node, self.unary())
        return node

    def unary(self) -> Any:
        tok = self.peek()
        if tok is not None and tok.kind == "op" and tok.text in ("+", "-"):
            self.take()
            return ("neg", self.unary()) if tok.text == "-" else self.unary()
        return self.atom()

    def atom(self) -> Any:
        tok = self.take()
        if tok.kind == "num":
            return ("num", float(tok.text))
        if tok.kind == "str":
            return ("str", tok.text)
        if tok.kind == "ref":
            return ("ref", tok.text)
        if tok.kind == "range":
            return ("range", tok.text)
        if tok.kind == "op" and tok.text == "(":
            node = self.compare()
            close = self.take()
            if close.text != ")":
                raise _Unsupported("括号不配对")
            return node
        if tok.kind == "name":
            name = tok.text.upper()
            if name not in _FUNCS:
                raise _Unsupported("不支持的函数：%s" % name)
            open_tok = self.take()
            if open_tok.text != "(":
                raise _Unsupported("函数缺左括号：%s" % name)
            args: list[Any] = []
            if self.peek() is not None and self.peek().text == ")":
                self.take()
            else:
                while True:
                    args.append(self.compare())
                    sep = self.take()
                    if sep.text == ")":
                        break
                    if sep.text != ",":
                        raise _Unsupported("函数参数分隔符异常")
            lo, hi = _FUNCS[name]
            if len(args) < lo or (hi is not None and len(args) > hi):
                raise _Unsupported("函数参数个数不对：%s(%d)" % (name, len(args)))
            return ("call", name, args)
        raise _Unsupported("意外的 token：%r" % (tok.text,))


def formula_text(v: Any) -> Any:
    """取公式文本：**兼容 openpyxl 的 `ArrayFormula`**。

    ⚠ 真机实测（2026-11-08）：WPS 保存后的 `.xlsm` 里，`LET` 一类公式被存成**数组公式**，
    `openpyxl` 读回来是 `ArrayFormula` 对象（有 `.text`），**不是 `str`** ⇒
    所有 `isinstance(v, str)` 的解析器都会把它当"非公式"跳过（静默失效）。
    模板原始文件里读出来是 `str`，所以离线测不出来 —— 只有真机跑过才现形。
    """
    if v is None:
        return None
    return getattr(v, "text", v)


def _excel_round(v: float, digits: int) -> float:
    """Excel ``ROUND`` 是**四舍五入（远离零）**，Python 的 `round` 是银行家舍入 ⇒ 必须自算。"""
    from monitor_tool.core.limit_judge import _excel_round as _er  # 复用已有实现，避免第三份
    return _er(v, digits)


def _excel_ceiling(v: float, step: float) -> float:
    """Excel ``CEILING``（向上取到 step 的整数倍）；复用 `limit_judge` 的同一实现。"""
    from monitor_tool.core.limit_judge import _excel_ceiling as _ec
    return _ec(v, step)


def _cmp(op: str, a: Any, b: Any) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        if op != "=":
            raise _Unsupported("字符串只支持 = 比较")
        return a == b
    x, y = _as_num(a), _as_num(b)
    return {"=": x == y, "<>": x != y, ">": x > y, "<": x < y,
            ">=": x >= y, "<=": x <= y}[op]


def _is_date(v: Any) -> bool:
    """是不是日期/时间对象（Excel 里它们本质是序列号，相减有数值语义）。"""
    return isinstance(v, (datetime.date, datetime.datetime))


def _as_num(v: Any) -> float:
    """算术场景取数：**空引用当 0**（Excel 行为），日期不当数字（另走日期差分支）。"""
    if v is None:
        return 0.0
    if _is_date(v):
        raise _Unsupported("日期不能当普通数值参与运算（只支持 日期−日期）")
    if isinstance(v, str):
        raise _Unsupported("字符串不能参与算术")
    return float(v)


def _eval(node: Any, get: Callable[[str], Any], get_range: Callable[[str], list]) -> Any:
    kind = node[0]
    if kind == "num" or kind == "str":
        return node[1]
    if kind == "neg":
        return -_as_num(_eval(node[1], get, get_range))
    if kind == "ref":
        # ⚠ 空**不当异常**：Excel 里空单元格参与算术就是 0（实测 `=ROUND((M2-K2)*1000+AI2,2)`
        #   的 AI2 常年为空，模板缓存给的就是那个数）。是否算对由对账判据裁决，不靠这里猜。
        return get(node[1])
    if kind == "range":
        return ("rng", get_range(node[1]))
    if kind == "cmp":
        a, b = _eval(node[2], get, get_range), _eval(node[3], get, get_range)
        if _is_date(a) and _is_date(b):
            return _cmp(node[1], (a - b).days, 0)
        return _cmp(node[1], a, b)
    if kind == "bin":
        op = node[1]
        a, b = _eval(node[2], get, get_range), _eval(node[3], get, get_range)
        if op == "-" and _is_date(a) and _is_date(b):
            # Excel：日期 − 日期 = 天数（序列号相减）。**只认这一种**，日期 ± 数字不猜。
            return float((a - b).days)
        x, y = _as_num(a), _as_num(b)
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op == "/":
            if y == 0:
                raise _Unsupported("除零（Excel 给 #DIV/0!，不是数值）")
            return x / y
        return x ** y
    if kind == "call":
        return _call(node[1], node[2], get, get_range)
    raise _Unsupported("未知节点：%r" % (kind,))


def _call(name: str, args: list[Any], get, get_range) -> Any:
    if name == "OFFSET":
        # 首参是**引用本身**（不能被求值成数），所以在 vals 之前特判
        base = args[0]
        if not (isinstance(base, tuple) and base[0] == "ref"):
            raise _Unsupported("OFFSET 首参必须是单元格引用")
        rows = int(_as_num(_eval(args[1], get, get_range)))
        cols = int(_as_num(_eval(args[2], get, get_range)))
        # 列字母 ⇄ 列号只走 `core.column_ref`（台账 N2：全仓一份换算）
        from monitor_tool.core.column_ref import col_index, col_letter
        m = re.fullmatch(r"([A-Z]{1,2})(\d+)", base[1])
        if m is None:
            raise _Unsupported("OFFSET 首参不是 A1 形态：%s" % base[1])
        row = int(m.group(2)) + rows
        col = col_index(m.group(1)) + cols
        if row < 1 or col < 1:
            raise _Unsupported("OFFSET 越界 ⇒ Excel 给 #REF!，不是数值")
        return get(col_letter(col) + str(row))

    vals = [_eval(a, get, get_range) for a in args]
    if name == "IF":
        cond = vals[0]
        if not isinstance(cond, bool):
            cond = bool(cond)
        return vals[1] if cond else vals[2]
    if name == "AVERAGE":
        nums: list[float] = []
        for v in vals:
            if isinstance(v, tuple) and v and v[0] == "rng":
                for item in v[1]:
                    if isinstance(item, (int, float)) and not isinstance(item, bool):
                        nums.append(float(item))
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                nums.append(float(v))
            elif v is None:
                continue          # 空引用不参与平均（Excel 的 AVERAGE 会忽略空）
            else:
                raise _Unsupported("AVERAGE 只接受数值/区间")
        if not nums:
            raise _Unsupported("AVERAGE 没有可用数值")
        return math.fsum(nums) / len(nums)
    if any(isinstance(v, str) for v in vals):
        raise _Unsupported("%s 不接受字符串" % name)
    f = [_as_num(v) for v in vals]
    if name == "ABS":
        return abs(f[0])
    if name == "SIGN":
        return 0.0 if f[0] == 0 else (1.0 if f[0] > 0 else -1.0)
    if name == "ROUND":
        return _excel_round(f[0], int(f[1]))
    if name == "CEILING":
        return _excel_ceiling(f[0], f[1])
    raise _Unsupported("未实现的函数：%s" % name)


def evaluate(formula: Any, get: Callable[[str], Any],
             get_range: Callable[[str], list]) -> float | str | None:
    """对一条公式求值；**算不了就返回 ``None``**（绝不猜）。

    :param get: ``get("K2")`` ⇒ 该引用格的缓存值（取不到给 ``None``）
    :param get_range: ``get_range("L2:L5")`` ⇒ 该区间的值列表
    """
    formula = formula_text(formula)
    if not isinstance(formula, str) or not formula.startswith("="):
        return None
    src = formula[1:].strip()
    if not src:
        return None
    try:
        tokens = _tokenize(src)
        node = _Parser(tokens).parse()
        out = _eval(node, get, get_range)
    except (_Unsupported, RecursionError, ValueError, OverflowError,
            ZeroDivisionError, TypeError):
        # `TypeError` 是实测踩到的：`=U2/(X2-W2)` 里 U/X/W 是**日期列**，
        # 日期相减得 `timedelta` ⇒ `float()` 抛。Excel 里那是有意义的（天差），
        # 但"天差"要另立语义；本模块只做按字面数值求值 ⇒ 如实返回 None（SKIP）。
        return None
    if isinstance(out, tuple):          # 裸区间不是值
        return None
    return out
