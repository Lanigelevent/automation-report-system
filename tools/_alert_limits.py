# -*- coding: utf-8 -*-
"""报警阈值的**解析与呈现**（模板公式是唯一真值源）。

为什么是"解析"而不是"接管"（2026-11-08 §275）
----------------------------------------------
普查 10 张监测表后发现：报警线**每张表都不同**，而且是**业务规范值**：

| 表 | 累计报警 | 速率报警 |
|---|---|---|
| 地表垂直位移 | ±40 | ±3.00001 |
| 墙顶垂直位移 | -20.00001 / +20.000001 | ±2.00001 |
| 立柱垂直位移 | ±20.001 | ±2.001 |
| 坑外水位 | ±1000 | ±300 |

两个结论决定了做法：

1. **不能是"全局一个配置项"** —— 必须按表，否则就是把 10 套业务规范压成一个假单一源；
2. 界限写法**故意不对称**（`-20.00001` / `+20.000001`）—— 那是**浮点补偿**，绕开 `>=`/`<=`
   在边界上的抖动。**重新格式化它 = 改变报警边界行为**。

所以本模块只做两件事：把公式里的阈值**读出来**（保留原文）、给出人类可读的呈现。
**不写公式、不改阈值** —— 那需要逐表真机验证报警不误报，是独立一轮的事。

⚠ 本模块 `parse_alert_formula` 只认这一种形态：
``=IF(AND(<ref>>=<lo>,<ref><=<hi>),"正常","<kind>报警")``。
形态不认识就返回 ``None``（**不猜**）—— 猜错的代价是"以为这表有报警线，其实没有"。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

#: `=IF(AND(J2>=-40,J2<=40),"正常","累计报警")` —— 允许两边界限写法不对称（浮点补偿）
_ALERT = re.compile(
    r'^=IF\(AND\(\s*(?P<ref>[A-Z]{1,3}\d+)\s*>=\s*(?P<lo>-?[\d.]+)\s*,\s*'
    r'(?P=ref)\s*<=\s*(?P<hi>-?[\d.]+)\s*\)\s*,\s*"正常"\s*,\s*'
    r'"(?P<kind>累计|速率)报警"\s*\)$'
)

#: 报警列可能出现在这些列（普查实测 16/17，但不写死 —— 逐表扫更稳）
_SCAN_COLS = range(1, 40)


@dataclass(frozen=True)
class AlertLimit:
    """一条报警线：哪一列、看哪个值列、上下界（**保留公式里的原始写法**）。"""

    sheet: str
    col: int
    kind: str          # "累计" / "速率"
    ref: str           # 被比较的单元格引用，如 "J2"
    lo_raw: str        # 原文，如 "-20.00001"
    hi_raw: str        # 原文，如 "20.000001"
    lo: float
    hi: float

    @property
    def symmetric(self) -> bool:
        """上下界是否等值（不对称即说明有浮点补偿，改格式前必须知道）。"""
        return self.lo == -self.hi

    def display(self) -> str:
        """人类可读：对称写 `±40`，不对称写 `-20.00001~20.000001`。"""
        if self.symmetric:
            mag = self.hi
            return "±%s" % (("%g" % mag) if mag != int(mag) else str(int(mag)))
        return "%s~%s" % (self.lo_raw, self.hi_raw)


def parse_alert_formula(sheet: str, col: int, formula: Any) -> AlertLimit | None:
    """解析单条报警公式；形态不认识 ⇒ ``None``（不猜）。"""
    if not isinstance(formula, str):
        return None
    m = _ALERT.match(formula.strip())
    if not m:
        return None
    try:
        lo = float(m.group("lo"))
        hi = float(m.group("hi"))
    except (TypeError, ValueError):
        return None
    return AlertLimit(sheet=sheet, col=col, kind=m.group("kind"), ref=m.group("ref"),
                      lo_raw=m.group("lo"), hi_raw=m.group("hi"), lo=lo, hi=hi)


def scan_sheet(ws: Any) -> list[AlertLimit]:
    """扫一张表的**第 2 行**（数据首行）找报警公式（报警列位置因表而异，不写死列号）。"""
    found: list[AlertLimit] = []
    for c in _SCAN_COLS:
        try:
            v = ws.cell(2, c).value
        except Exception:  # noqa: BLE001 — 越界/读不到 ⇒ 跳过该列
            continue
        hit = parse_alert_formula(ws.title, c, v)
        if hit is not None:
            found.append(hit)
    return found


def scan_workbook(path: str) -> dict[str, list[AlertLimit]]:
    """扫整簿：``{工作表名: [累计线, 速率线]}``（只读公式，不求值）。"""
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    out: dict[str, list[AlertLimit]] = {}
    for ws in wb.worksheets:
        hits = scan_sheet(ws)
        if hits:
            out[ws.title] = hits
    return out


def as_baseline(found: dict[str, list[AlertLimit]]) -> dict[str, dict[str, str]]:
    """压成可入库的基线快照：``{表: {"累计": "±40", "速率": "±3.00001"}}``。

    ⚠ 存 ``display()`` 的字符串而不是浮点：基线要能**看出**浮点补偿有没有被人"顺手规范化"。
    """
    out: dict[str, dict[str, str]] = {}
    for sheet, limits in sorted(found.items()):
        out[sheet] = {lim.kind: lim.display() for lim in limits}
    return out
