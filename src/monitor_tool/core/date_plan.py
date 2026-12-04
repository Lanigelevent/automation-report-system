# -*- coding: utf-8 -*-
"""日期清单解析与规范化的**唯一实现**（Python 侧）。

为什么要它（2026-11-08 §273）
-----------------------------
同一件事此前有**三份**实现，口径各不同：

| 实现 | 抽取方式 | 真实日历校验 | 排序去重 |
|---|---|---|---|
| 宏 ``_mfParseDateList`` | 按 ``; , ， ； \\t \\n \\r`` 切段 + 整段前缀匹配 | **无**（``mo 1..12, d 1..31``，``2/30`` 被 ``new Date()`` 进位成 ``3/2``） | 都有 |
| ``config_validate._clean_str`` | ``_DATE_RE.findall`` 全局扫 | **有**（``2/30`` 报错拦下） | 都没有 |
| ``app_window._import_date_list`` | 同左 | 有（逐条跳过） | 都有 |

这些差异**不是 bug，是有意的策略**（配置校验要拦、UI 导入要宽容）；真正该收口的是
「**怎么切、怎么认、怎么归一、怎么判无效**」这四件事 —— 让策略变成调用方的参数，
而不是各自重写一遍解析。

两种抽取模式（**必须显式选**，因为宏与 Python 的边界不同）
--------------------------------------------------------
* ``tokens`` —— 按分隔符切段，再对**每段开头**匹配 ``YYYY-MM-DD`` 形态（**与宏同口径**）。
  ``"x2026-12-09"`` 这种前缀有杂字的**不认**。
* ``scan`` —— 在全文里找日期形态（``constants._DATE_RE``，**与配置校验/UI 导入同口径**）。
  ``"x2026-12-09"`` 里的日期**认**。

校验严格度
----------
* ``strict_calendar=True`` —— 用 ``date()`` 构造，``2/30`` 这类抛 ``ValueError`` ⇒ 记入
  ``invalid``（配置校验路径）。
* ``strict_calendar=False`` —— 按宏的做法放行 ``1..12 / 1..31``，并用
  ``date(y, mo, 1) + (d-1)天`` **复刻 JS ``new Date()`` 的进位**（``2/30`` ⇒ ``3/2``）。
  这条只在"要跟宏逐字对齐"时用，**不要**用它给用户输入开绿灯。
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass

from monitor_tool.core.constants import _DATE_RE

#: 宏 ``_mfParseDateList`` 用的分隔符集合（**逐字对齐**，别按需增删）。
_SEPS = re.compile(r"[;\n\r,，；\t]+")

#: 段内日期形态：宏先做 ``年/月/日`` 与 ``/``/``.`` 的替换，再用这个前缀匹配。
_TOKEN = re.compile(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?")

#: 宏的粗校验区间（不判真实日历）。
_MO_RANGE = (1, 12)
_DAY_RANGE = (1, 31)


@dataclass(frozen=True)
class DatePlan:
    """解析结果：**已去重 + 升序**的合法日期，加上被拒的原串与去重计数。"""

    valid: tuple[datetime.date, ...]
    invalid: tuple[str, ...]
    duplicates: int

    @property
    def normalized(self) -> tuple[str, ...]:
        """``YYYY-MM-DD`` 形态（写回输入框 / 比对用）。"""
        return tuple(d.strftime("%Y-%m-%d") for d in self.valid)

    def as_text(self, sep: str = "; ") -> str:
        """拼回一行（UI 导入后回填输入框用）。"""
        return sep.join(self.normalized)


def _build(y: int, mo: int, d: int, strict: bool) -> tuple[datetime.date | None, bool]:
    """构造日期；返回 ``(日期, 是否按宏的进位语义修正过)``。"""
    if not (_MO_RANGE[0] <= mo <= _MO_RANGE[1] and _DAY_RANGE[0] <= d <= _DAY_RANGE[1]):
        return None, False
    if strict:
        try:
            return datetime.date(y, mo, d), False
        except ValueError:
            return None, False
    # 非严格：复刻 JS `new Date(y, mo-1, d)` 的溢出进位（2/30 ⇒ 3/2）
    try:
        base = datetime.date(y, mo, 1) + datetime.timedelta(days=d - 1)
    except (ValueError, OverflowError):
        return None, False
    # 【§393 修根因】进位标志此前写成 `base != date(y, mo, min(d, 28))` —— 那个对照基准
    # 只在 d<=28 时才与"请求的日期"重合，于是 **所有 d>28 的合法日期都被报成"进位过"**
    # （实测 2026-12-31 / 2026-01-31 / 2026-06-30 全 True）。该标志当前被
    # `parse_date_list` 丢弃，所以从未被用户看见 —— 但它是"要不要提示用户『2/30 已进位』"
    # 的唯一判据源，留着错的比删掉更危险。正解：进位 = 落点与请求的年/月/日**不同**。
    return base, not (base.month == mo and base.day == d)


def _raw_tokens(text: str, mode: str) -> list[str]:
    """按模式取出「待解析的原始片段」。"""
    if not text:
        return []
    if mode == "tokens":
        return [t.strip() for t in _SEPS.split(str(text)) if t.strip()]
    if mode == "scan":
        return ["%s-%s-%s" % (y, mo, d) for y, mo, d in _DATE_RE.findall(str(text))]
    raise ValueError("mode 只接受 'tokens' 或 'scan'，收到 %r" % (mode,))


def _match(tok: str, mode: str) -> tuple[int, int, int] | None:
    """从片段里取出 (年,月,日)；``tokens`` 模式只认段首，``scan`` 模式直接解析。"""
    if mode == "scan":
        m = _TOKEN.match(tok)
    else:
        # 与宏一致：把 年/月/日 与 / . 统一成 '-'
        norm = tok.replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-").replace(".", "-")
        m = _TOKEN.match(norm)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def parse_date_list(text: str, *, mode: str = "scan",
                    strict_calendar: bool = True) -> DatePlan:
    """解析日期清单 ⇒ :class:`DatePlan`（去重 + 升序）。

    * ``mode="tokens"`` 与宏同口径；``mode="scan"`` 与配置校验 / UI 导入同口径。
    * ``strict_calendar`` 决定 ``2/30`` 这类是**判无效**还是**按 JS 进位**。
    """
    seen: set[datetime.date] = set()
    valid: list[datetime.date] = []
    invalid: list[str] = []
    dups = 0
    for tok in _raw_tokens(text, mode):
        parts = _match(tok, mode)
        if parts is None:
            invalid.append(tok)
            continue
        built, _carried = _build(parts[0], parts[1], parts[2], strict_calendar)
        if built is None:
            invalid.append(tok)
            continue
        if built in seen:
            dups += 1
            continue
        seen.add(built)
        valid.append(built)
    valid.sort()
    return DatePlan(valid=tuple(valid), invalid=tuple(invalid), duplicates=dups)


def next_date_after(plan: DatePlan, latest: datetime.date | None) -> datetime.date | None:
    """清单里**大于** ``latest`` 的最小日期（宏 ``[APPEND-NEXT-V2]`` 的取法）；没有 ⇒ ``None``。

    ``latest`` 为 ``None``（表里还没有日期列）时取清单第一个。
    """
    for d in plan.valid:
        if latest is None or d > latest:
            return d
    return None
