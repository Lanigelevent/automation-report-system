# -*- coding: utf-8 -*-
"""回读对账的日期表头解析与报告模型（2026-12-31 A4g 自 readback.py 抽出，纯搬移）。

``_best_header_row`` / ``_header_row_dates`` 等表头日期解析 helper 与
``SheetReadback`` / ``ReadbackReport`` 数据模型；``readback`` 再导出同名符号。
"""
from __future__ import annotations

import contextlib
import datetime
from dataclasses import dataclass, field
from typing import Any

from monitor_tool.core.constants import _DATE_RE
from monitor_tool.core.readback_advance import describe_not_advanced

# 日期表头扫描范围：宏侧 MF_DetectSheet 在表内定位日期表头行（通常为第 1 行，
# 双块表的块 2 表头另在别处）。回读取「前 3 行中日期单元格最多的那一行」作
# 近似——不追求与宏逐位一致，只要足以发现「某表落后/没写」即可。
_HEADER_ROWS = 3
_MAX_COLS = 2000     # 与 random_inject 的扫描封顶同量级，防异常大表拖垮回读


def _to_date(v: Any) -> datetime.date | None:
    """把单元格值解析为日期；解析不了返回 None。

    TZFIX 后表头是真日期序列号（openpyxl 读回 datetime/date）；
    文本日期（YYYY-MM-DD 等，_DATE_RE 同源）也兼容。

    ⚠ **与 `wps/wps_com.py::_to_date` 同名但不是重复，不要合并**（2026-10-15 复核）：
    本函数收 **openpyxl 对象**（真实日期列读回 datetime/date）+ `_DATE_RE` 文本，
    **刻意不认 Excel 序列号**；wps_com 那份收 **COM 值**（序列号 int/float）+
    7 种 strptime 格式，**刻意不用 `_DATE_RE`**。两者是不同数据源的适配器。
    取并集会让本函数开始把裸数字当日期 → 可能改判"哪一行是日期表头"（行为变更，
    且会让某些表凭空多出日期列），属扩权而非收敛。
    """
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, str):
        m = _DATE_RE.search(v)
        if m:
            try:
                return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
    return None


def _best_header_row(ws: Any) -> tuple[int, list[Any]]:
    """返回**(表头行号, 该行原始值列表)**；读不到返回 ``(0, [])``。

    判定规则与历史实现**逐字一致**：前 ``_HEADER_ROWS`` 行中，可解析日期数最多的那行。

    【R2-1 抽出来的理由】日期**值**与日期**列号**两个视图必须**同源**：
    若两处各自判一次"哪行是表头"，极端情况下（两行日期数相同）会判到**不同的行**
    ⇒ 拿到的列号与日期值对不上 ⇒ 值级判官拿着错的列去比，结论全是错的。
    故只判一次，两个视图都从它派生。

    ⚠ **必须连行号一起返回**：值级判官要把**表头行本身排除在数据行之外**
    （否则表头里的日期会被当成"这一期的数据值"参与计数与逐格比较）。
    """
    best_row = 0
    best: list[Any] = []
    best_n = 0
    # 【2026-10-16 S110 · B 类】读取中途失败按「这张表读到的日期就是全部」处理。
    # 失败方向是**判红**不是判绿：扫不出日期 → last_date=None → 该表进 no_dates
    # → ok 判假。这正是本模块 docstring 说的「不臆断、宁可吵闹」，故无需留痕。
    with contextlib.suppress(Exception):
        rows = ws.iter_rows(min_row=1, max_row=_HEADER_ROWS,
                            max_col=_MAX_COLS, values_only=True)
        for idx, row in enumerate(rows, start=1):
            dates = [_to_date(v) for v in row]
            n = sum(1 for d in dates if d is not None)
            if n > best_n:
                best_n = n
                best = list(row)
                best_row = idx
    return best_row, best


def _header_row_dates(ws: Any) -> list[datetime.date]:
    """返回判定出的日期表头行内（按列序）的全部可解析日期。

    判定规则：前 _HEADER_ROWS 行中，可解析日期数最多的行视为日期表头行；
    全都为 0 时返回空列表（该表可能还没有任何日期列）。
    用 iter_rows(values_only=True) 单趟流式读取——read_only 模式的规范用法
    （双向验证修复：原 ws.cell() 随机访问在 read_only 下逐调用重解析、
    版本敏感，且宽 except 会把读取失败伪装成"无日期"）。
    """
    return [d for d in (_to_date(v) for v in _best_header_row(ws)[1]) if d is not None]


def _header_row_date_cols(ws: Any) -> list[tuple[int, datetime.date]]:
    """日期表头行内「(列号, 日期)」列表（列号 **1-based**，与 openpyxl 一致）。

    与 :func:`_header_row_dates` **同源**（同一个 ``_best_header_row``）⇒
    不会两边判到不同的表头行。
    """
    out: list[tuple[int, datetime.date]] = []
    for i, v in enumerate(_best_header_row(ws)[1], start=1):
        d = _to_date(v)
        if d is not None:
            out.append((i, d))
    return out


def _norm_date_str(s: Any) -> str | None:
    """把任意可解析日期串（2026/8/1、2026年8月1日、datetime 等）归一为
    YYYY-MM-DD；解析失败返回 None（双向验证修复：宏返回日期未补零/带斜杠时
    直接字符串比对会误报"对账不一致"）。"""
    if isinstance(s, datetime.datetime):
        return s.strftime("%Y-%m-%d")
    if isinstance(s, datetime.date):
        return s.strftime("%Y-%m-%d")
    m = _DATE_RE.search(str(s)) if s is not None else None
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)),
                             int(m.group(3))).strftime("%Y-%m-%d")
    except ValueError:
        return None


@dataclass
class SheetReadback:
    """单张监测表的回读事实。"""
    name: str
    last_date: str | None = None   # YYYY-MM-DD；无任何日期列时为 None
    n_dates: int = 0                  # 日期表头行的可解析日期单元格数
    # 【O2 修复 · 2026-10-14】该表**首个**日期表头（起始日期），用于表族归组。
    # 真实模板各表起始日期本就不同，逐轮是「各表按自身最大日期续列」，
    # 故 behind 只能在同起始日期的表族内比较（否则跨族必误报）。
    first_date: str | None = None
    #: 【F1-1′ · 2026-12-11】运行前末次日期（None = 无基线可比）。
    pre_last_date: str | None = None


@dataclass
class ReadbackReport:
    """一次回读对账的完整结论。"""
    sheets: list[SheetReadback] = field(default_factory=list)
    max_date: str | None = None            # 所有表中最晚的末列日期
    behind: list[str] = field(default_factory=list)   # 落后于 max_date 的表名
    no_dates: list[str] = field(default_factory=list) # 整行无日期的表名
    expected_last_date: str | None = None  # 逐轮模式宏返回的最末追加日期
    expected_match: bool | None = None     # True/False=已比对；None=无预期可比
    error: str | None = None               # 回读自身失败的原因（软着陆）
    #: 【F1-1′ · 2026-12-11】未推进的表名（落盘末次日期 ≤ 运行前末次日期）。
    #: 只在**逐轮模式**（expected_last_date 非 None）判定 —— 见 verify_append_readback。
    not_advanced: list[str] = field(default_factory=list)
    # 【O2 修复 · 2026-10-14】表族基准（见 verify_append_readback 内注释）。
    # 真实模板各表**起始日期本就不同**（实测：支撑轴力 2021-12 系列、
    # 其余 2020-08 系列、地墙应力 2020-09 系列），宏按「各表自身最大日期」
    # 续列 ⇒ 末次日期天然不同。原实现拿**跨表最晚日期**当统一基准判behind，
    # 于是逐轮每次都判 warn（误报），把真告警的信噪比淹掉。
    # 现改为按**表族**（起始日期相同者归一族）取族内最晚作基准。
    # 判别力：族内真落后仍必须判红——见 tests/test_readback_family_guard.py。
    _family_of: dict[str, str] = field(default_factory=dict)     # 表名 → 族键
    _family_max: dict[str, str] = field(default_factory=dict)   # 表名 → 族内最晚日期

    @property
    def ok(self) -> bool:
        """对账是否全绿：自身无错、（有预期时）末日期吻合、无落后/无日期表。"""
        if self.error is not None:
            return False
        if self.expected_match is False:
            return False
        return not self.behind and not self.no_dates and not self.not_advanced

    def summary_lines(self) -> list[str]:
        """生成可直接进日志/弹窗的对账文案（纯函数，供测试断言）。"""
        if self.error is not None:
            return [f"! 回读对账未完成：{self.error}（不影响已保存的数据，请自行打开文件核对）"]
        lines: list[str] = []
        n = len(self.sheets)
        if n == 0:
            lines.append("回读对账：未识别到监测表（可能全部被开关排除），跳过逐表核对。")
            return lines
        lines.append("回读对账：%d 张监测表，最末日期表头 %s。"
                     % (n, self.max_date or "（无日期列）"))
        for s in self.sheets:
            lines.append("  · %-24s 末列日期 %s（日期表头 %d 格）"
                         % (s.name, s.last_date or "无", s.n_dates))
        if self.expected_match is False:
            lines.append(f"! 对账不一致：宏报告本轮追加了 {self.expected_last_date}，"
                         f"但各表族内最末日期里都找不到这一天"
                         f"（当前各族最末：{'、'.join(sorted(set(self._family_max.values()))) or '无'}）。"
                         "请打开文件核对（可能存在弹窗被自动确认导致的漏写）。")
        elif self.expected_match is True:
            lines.append("对账一致：实际最末日期与宏追加结果吻合。")
        for name in self.behind:
            s = next(x for x in self.sheets if x.name == name)
            lines.append(f"! 表「{name}」末列日期 {s.last_date} 落后于本表族最晚的 "
                         f"{self._family_max.get(name, self.max_date)}"
                         f"（表族={self._family_of.get(name, '?')}）——可能漏写该表，请核对。")
        for name in self.no_dates:
            lines.append(f"! 表「{name}」未读到任何日期表头——可能为空表或识别口径不同，请核对。")
        lines.extend(describe_not_advanced(self))
        return lines
