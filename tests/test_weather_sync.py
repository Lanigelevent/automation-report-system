# -*- coding: utf-8 -*-
"""**天气表就位（激活）与天气回写** 的行为级守卫（2026-10-23）。

为什么要有这些守卫
------------------
2026-10-23 真机实证定位到「报告上气温/天气/风速恒为 0」的**根因**：

    宏的天气步 ``WeatherByHeader_Engineering_CrossValidator()`` 内部走
    ``createSheetContext(STATE, undefined)`` ⇒ 取的是 ``app.ActiveSheet``；
    而 ``RunAllMacros`` 的天气步会先**恢复「宏启动时的活动表」**。
    用户模板的 ``workbookView`` 没有 ``activeTab`` ⇒ 默认活动表 = 第 0 张
    （``地表垂直位移``）⇒ 宏遍历了**错误的表**：逐行「日期无效或超范围」
    共 104 行、「API请求总数：0 次」⇒ 天气一步没走。

⇒ 对策是「跑宏前把天气表**激活**」。这条修复的价值全在**行为**上，
故本文件一律用**产物/调用事实**断言，不看源码字面（ADR-6）。

另有两条历史踩坑的回归守卫：
  · COM ``Range.Value2`` 对 1 行 N 列返回 **1×N 二维数组** ⇒ 展平写错就
    永远认不出天气表（2026-10-22 实测：整行被压成 1 个值 ⇒ 指纹只命中 1 个词）；
  · 回写必须**按内容指纹**认表（用户把天气表改名也要认得出）。
"""
from __future__ import annotations

import datetime
import json
import os
import sys
from types import SimpleNamespace

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.weather_sync import (  # noqa: E402
    activate_weather_sheet,
    set_weather_date,
    sync_weather_row,
)


# --------------------------------------------------------------------------- #
# 最小 COM 替身（形状与 WPS 一致：**1 行 N 列 ⇒ 1×N 二维数组**）
# --------------------------------------------------------------------------- #
class _Cell:
    def __init__(self, sheet, r, c):
        self._s, self._r, self._c = sheet, r, c

    @property
    def Value2(self):  # noqa: N802 - 对齐 COM 命名
        return self._s._grid.get((self._r, self._c))

    @Value2.setter
    def Value2(self, v):  # noqa: N802
        self._s._grid[(self._r, self._c)] = v

    @property
    def Value(self):  # noqa: N802
        return self.Value2

    @Value.setter
    def Value(self, v):  # noqa: N802
        self.Value2 = v


    @property
    def NumberFormat(self):  # noqa: N802 - 对齐 COM 命名
        # 真 COM 里 `Cells(2,2)` 每次返回新对象而格式挂在**单元格本身** ⇒ 状态必须存到
        # sheet 上（夹具失真同 `_fake_book.py` 的 UsedRange 那笔账：修法是补夹具，不是改判据）
        return self._s._numfmt.get((self._r, self._c))

    @NumberFormat.setter
    def NumberFormat(self, v):  # noqa: N802
        self._s._numfmt[(self._r, self._c)] = v

    @property
    def Formula(self):  # noqa: N802 - 对齐 COM 命名
        return self._s._formulas.get((self._r, self._c), "")

    @Formula.setter
    def Formula(self, v):  # noqa: N802
        self._s._formulas[(self._r, self._c)] = v


class _Range:
    """``ws.Range(a, b)`` 的替身：**返回真实 COM 形状**。

    ⚠ 1 行 N 列时，COM 给的是 ``((v1..vN),)``（**1×N 二维数组**），
    不是一维列表，也不是 N×1 —— 这正是 2026-10-22 踩坑的形状。
    """

    def __init__(self, sheet, r1, c1, r2, c2):
        self._s, self._r1, self._c1, self._r2, self._c2 = sheet, r1, c1, r2, c2

    @property
    def Value2(self):  # noqa: N802
        s = self._s
        rows = tuple(tuple(s._grid.get((r, c)) for c in range(self._c1, self._c2 + 1))
                     for r in range(self._r1, self._r2 + 1))
        return rows


class _Rows:
    def __init__(self, count):
        self.Count = count


class _UsedRange:
    def __init__(self, r1, c1, r2, c2):
        self.Row, self.Column = r1, c1
        self.Rows = _Rows(r2 - r1 + 1)
        self.Columns = _Rows(c2 - c1 + 1)


class _Sheet:
    def __init__(self, name, grid=None):
        self.Name = name
        self._grid = dict(grid or {})
        self._numfmt = {}
        self._formulas = {}
        self.activations = 0

    def Cells(self, r, c):  # noqa: N802
        return _Cell(self, r, c)

    def Range(self, a, b):  # noqa: N802
        return _Range(self, a._r, a._c, b._r, b._c)

    @property
    def UsedRange(self):  # noqa: N802
        if not self._grid:
            return _UsedRange(1, 1, 1, 1)
        rs = [r for (r, _) in self._grid]
        cs = [c for (_, c) in self._grid]
        return _UsedRange(1, 1, max(rs), max(cs))

    def Activate(self):
        self.activations += 1

    def val(self, r, c):
        return self._grid.get((r, c))


class _Worksheets:
    def __init__(self, sheets):
        self._sheets = list(sheets)

    @property
    def Count(self):
        return len(self._sheets)

    def __call__(self, key):
        if isinstance(key, int):
            return self._sheets[key - 1]
        for s in self._sheets:
            if s.Name == key:
                return s
        raise KeyError(key)

    def __iter__(self):
        return iter(self._sheets)


class _Workbook:
    def __init__(self, sheets):
        self._ws = _Worksheets(sheets)

    @property
    def Worksheets(self):  # noqa: N802
        return self._ws


class _Ctx:
    def __init__(self, wb):
        self.wb = wb


def _weather_grid(row2=None, log=None):
    """天气表网格：行1 = 24 列表头；行2 = 城市/日期 + 天气值。

    ``log``：天气表**「日志」列**的值（2026-10-24 · U1 真机取证新增）。
    传值 ⇒ 表头末尾加一列「日志」并把它写进行 2 ⇒ 模拟宏自己写的取数结论
    （成功 = ``"OK"``；失败 = 如 ``"日期无效或超范围"``）。
    不传 ⇒ **没有日志列**（老模板/别的厂商表）⇒ 判据退回占位符口径。
    """
    hdr = ["城市", "日期", "天气", "气温", "风速", "阵风", "降水量", "降雨量",
           "降雪量", "日出", "日落", "日照时长"]
    if log is not None:
        hdr = hdr + ["日志"]
    grid = {(1, c + 1): v for c, v in enumerate(hdr)}
    row2 = row2 if row2 is not None else ["南京", 44051.0, "小雨", "26~30℃", "3.5"]
    for c, v in enumerate(row2):
        grid[(2, c + 1)] = v
    if log is not None:
        grid[(2, len(hdr))] = log
    return grid


def _plain_grid():
    """普通监测表网格（行1 无任何天气关键词）。"""
    return {(1, 1): "点号", (1, 2): "初始值", (2, 1): "D1-1", (2, 2): 6.6287}


# --------------------------------------------------------------------------- #
# 激活天气表
# --------------------------------------------------------------------------- #
def test_activate_picks_weather_table_by_content_not_name():
    """天气表叫「我的天气表」也能认出来并激活（**只认内容指纹**）。"""
    weather = _Sheet("我的天气表", _weather_grid())
    other = _Sheet("地表垂直位移", _plain_grid())
    wb = _Workbook([other, weather])
    res = activate_weather_sheet(_Ctx(wb))
    assert res["activated"] is True, res
    assert res["sheet"] == "我的天气表", res
    assert weather.activations == 1, "必须真的激活了那张天气表"
    assert other.activations == 0, "不该激活别的表"


def test_activate_reports_ambiguity_and_prefers_known_name():
    """两张同构天气表 ⇒ 确定性选「天气查询」并**如实告警**（不静默选错）。"""
    a = _Sheet("天气查询", _weather_grid())
    b = _Sheet("Sheet1", _weather_grid())
    wb = _Workbook([a, b])
    res = activate_weather_sheet(_Ctx(wb))
    assert res["activated"] is True, res
    assert res["sheet"] == "天气查询", res
    assert any("歧义" in s for s in res["skipped"]), res
    assert a.activations == 1 and b.activations == 0, res


def test_activate_reports_skip_when_no_weather_table():
    """没有天气表 ⇒ 如实留痕，**不激活任何表**（不猜）。"""
    other = _Sheet("地表垂直位移", _plain_grid())
    res = activate_weather_sheet(_Ctx(_Workbook([other])))
    assert res["activated"] is False, res
    assert res["skipped"], res
    assert other.activations == 0, res


def test_activate_handles_missing_workbook():
    """没有工作簿 ⇒ 留痕返回，**不抛异常**（不得影响主流程）。"""
    res = activate_weather_sheet(_Ctx(None))
    assert res["activated"] is False
    assert res["skipped"]


# --------------------------------------------------------------------------- #
# 回写（兜底：宏写的那张与用户读的那张不是同一张）
# --------------------------------------------------------------------------- #
def test_sync_weather_row_copies_from_macro_sheet_to_user_sheet():
    """宏写进「天气查询」、用户读的是「Sheet1」⇒ 把那一行**回写**过去。"""
    macro_sheet = _Sheet("天气查询", _weather_grid())
    user_sheet = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    wb = _Workbook([macro_sheet, user_sheet])
    res = sync_weather_row(_Ctx(wb))
    assert res["source"] == "天气查询", res
    assert res["target"] == "Sheet1", res
    assert res["written"] >= 3, res
    assert user_sheet.val(2, 3) == "小雨", "天气值必须落到用户读的那张表"
    assert user_sheet.val(2, 4) == "26~30℃"
    assert user_sheet.val(2, 2) == 44051.0, "日期也应同步"


def test_sync_weather_row_reports_empty_source_row():
    """源表那一行没有天气数据（宏没拉到）⇒ 如实留痕，**不写脏数据**。"""
    empty = _Sheet("天气查询", _weather_grid(row2=["南京", 44051.0, None, None, None]))
    user_sheet = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    wb = _Workbook([empty, user_sheet])
    res = sync_weather_row(_Ctx(wb))
    assert res["written"] == 0, res
    assert any("没有**真实**天气值" in s for s in res["skipped"]), res
    assert user_sheet.val(2, 3) is None, "没数据时不得写入任何值"


def test_sync_weather_row_rejects_na_placeholders():
    """🔴 **F1 回归**：宏只写到 ``N/A`` ⇒ **不得**把它当真数据回写。

    缺陷形态（2026-10-23 开发者视角审查实证）：旧口径用「非空」判有无数据，
    而 ``"N/A" not in (None, "")`` 为 True ⇒ N/A 被回写进用户天气表
    ⇒ 日报表封面显示 N/A，而运行结果报"完成"、日志无告警（静默假绿）。
    """
    na_sheet = _Sheet("天气查询", _weather_grid(
        row2=["南京", 44051.0, "N/A", "N/A", "N/A"]))
    user_sheet = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    wb = _Workbook([na_sheet, user_sheet])
    res = sync_weather_row(_Ctx(wb))
    assert res["written"] == 0, "N/A 不得被当成真实天气回写：%r" % res
    assert res.get("placeholders") is True, "必须标出「只取到占位符」：%r" % res
    assert res.get("checked") is True, "必须标出「已检查过」：%r" % res
    assert user_sheet.val(2, 3) is None, "N/A 不得落进用户读的那张表"
    assert any("N/A" in str(s) or "占位" in str(s) for s in res["skipped"]), res


# --------------------------------------------------------------------------- #
# 【U1 · 2026-10-24】日志列 = 本次取数的**权威结论**（真机取证）
# --------------------------------------------------------------------------- #
def test_weather_log_column_failure_blocks_stale_writeback():
    """【U1】失败态（日期超范围）三格里**留着上一期的旧值** ⇒ 不得回写（否则报告上是上一期的天气）。

    真机实测（2026-10-24）：日期超范围时宏不清空三格（仍是 '**小雨**' / '26°C~32°C' / '11.8 km/h'），
    但「日志」列写明「日期无效或超范围」。⇒ 判据必须看**日志列**，不能看三格「像不像真值」。
    """
    stale = _Sheet("天气查询", _weather_grid(
        row2=["南京", 44051.0, "小雨", "26°C~32°C", "11.8 km/h"],
        log="日期无效或超范围"))
    user = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    res = sync_weather_row(_Ctx(_Workbook([stale, user])))
    assert res.get("placeholders") is True, "日志列写明失败 ⇒ 必须判失败：%r" % res
    assert res.get("reason") == "日期无效或超范围", res
    assert res.get("stale") is True, "失败时三格留着旧值 ⇒ 必须标 stale：%r" % res
    assert res.get("written") == 0, "旧值不得被回写：%r" % res
    assert user.val(2, 3) is None, "上一期的天气不得落进用户读的那张表：%r" % (user.val(2, 3),)


def test_weather_log_column_ok_allows_writeback():
    """日志列写 'OK' ⇒ 天气真取到了 ⇒ 正常回写（不被无端地拒绝）。"""
    good = _Sheet("天气查询", _weather_grid(
        row2=["南京", 44051.0, "小雨", "26°C~32°C", "11.8 km/h"],
        log="OK"))
    user = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    res = sync_weather_row(_Ctx(_Workbook([good, user])))
    assert res.get("placeholders") is False, res
    # 6 格：城市/日期/天气/气温/风速 + 「日志」列（宏的结论也一并回写，无害）
    assert res.get("written") == 6, res
    assert user.val(2, 3) == "小雨", user.val(2, 3)


def test_weather_without_log_column_falls_back_to_placeholder_judgement():
    """没有「日志」列（老模板/别的厂商表）⇒ 退回占位符判据（**不猜**）。"""
    na = _Sheet("天气查询", _weather_grid(
        row2=["南京", 44051.0, "N/A", "N/A", "N/A"]))
    user = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    res = sync_weather_row(_Ctx(_Workbook([na, user])))
    assert res.get("logColumn") is False, res
    assert res.get("placeholders") is True, res
    assert res.get("written") == 0, res


def test_sync_weather_row_marks_ok_when_real_weather():
    """取到真实天气 ⇒ ``checked=True`` 且 **不**标 placeholders。"""
    macro_sheet = _Sheet("天气查询", _weather_grid())
    user_sheet = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    res = sync_weather_row(_Ctx(_Workbook([macro_sheet, user_sheet])))
    assert res.get("checked") is True, res
    assert res.get("placeholders") is False, res


def test_sync_weather_row_recognizes_1xN_com_shape():
    """回归：COM 的 1×N 形状必须被正确展平（否则**永远**认不出天气表）。

    2026-10-22 实测：旧的展平把 1×N 压成 1 个值 ⇒ 行1 只剩「城市」一个关键词
    ⇒ 指纹命中数 1 < 2 ⇒ 报「工作簿里没有天气表」。
    """
    weather = _Sheet("Sheet1", _weather_grid())
    wb = _Workbook([weather])
    res = sync_weather_row(_Ctx(wb))
    # 只找到一张 ⇒ 无需回写，但**必须认得出这张表**（而不是「没有天气表」）
    assert not any("没有天气表" in s for s in res["skipped"]), res
    assert res["source"] == "Sheet1", res


# --------------------------------------------------------------------------- #
# 逐轮：写本轮日期（宏按那一行查天气）
# --------------------------------------------------------------------------- #
def test_set_weather_date_writes_round_date_into_date_column():
    """逐轮每轮必须先把**本轮日期**写进天气表第 2 行的日期格。

    为什么必须 exe 写：宏的天气步**只读**日期格（``WRITE_FIELD_CONFIG`` 里没有
    DATE）⇒ 日期是**输入**；而逐轮宏只给监测表追加日期列（天气表是辅助表、
    被 ``MF_IsAuxSheet`` 跳过）⇒ 天气表日期不会自动前进 ⇒ 不写就永远是上一期的天气。

    ⚠ **2026-11-03 §186 改口径（行为变更，测试同步更新，理由如下）**：
    旧断言要求写 ``datetime``，因为当年撞上「pywin32 的 setter 拒 ``date``」——
    但那不等于「必须写 time-like」：**整数序列号一直是合法值**，而写 ``datetime``
    会被 WPS 按 UTC 存成「前一天 16:00」⇒ 宏取数日期偏移一天（宏里 ``[TZFIX-BATCH-V1]``
    记的就是这一族坑，§185 真机又踩一次）。⇒ 现在写 ``date_serial`` 的编号
    并补 ``NumberFormat``，界面上仍是日期。
    """
    from monitor_tool.core.column_insert import date_serial

    ws = _Sheet("天气查询", _weather_grid())
    wb = _Workbook([ws])
    res = set_weather_date(_Ctx(wb), "2026-10-22")
    assert res["written"] is True, res
    assert res["col"] == 2, "「日期」是行1 的第 2 列：%r" % res
    got = ws.val(2, 2)
    assert isinstance(got, int) and not isinstance(got, bool), \
        "必须写整数序列号（写 datetime 会被存成前一天 16:00）：实得 %r" % (got,)
    assert got == date_serial(__import__("datetime").date(2026, 10, 22)), got
    assert ws.Cells(2, 2).NumberFormat == "yyyy-mm-dd", "写了编号必须补日期格式"
    assert res["value"] == got, res


def test_set_weather_date_falls_back_to_iso_string_when_unparsable():
    """日期串解析不出来 ⇒ 退回**写原字符串**（宏的 parseExcelDate 认 ISO 串），并如实回报。"""
    ws = _Sheet("天气查询", _weather_grid())
    res = set_weather_date(_Ctx(_Workbook([ws])), "本期的那天")
    assert res["written"] is True, res
    assert res["value"] == "本期的那天", res
    assert ws.val(2, 2) == "本期的那天", ws.val(2, 2)


def test_set_weather_date_reports_skip_when_no_date_column():
    """天气表没有「日期」列 ⇒ 如实留痕，**不猜**列。"""
    grid = {(1, 1): "城市", (1, 2): "天气", (2, 1): "南京"}
    ws = _Sheet("天气查询", grid)
    res = set_weather_date(_Ctx(_Workbook([ws])), "2026-10-22")
    assert res["written"] is False, res
    assert any("日期列" in s for s in res["skipped"]), res


def test_set_weather_date_reports_skip_without_weather_table():
    """没有天气表 ⇒ 如实留痕，不抛错（不得影响主流程）。"""
    other = _Sheet("地表垂直位移", {(1, 1): "点号"})
    res = set_weather_date(_Ctx(_Workbook([other])), "2026-10-22")
    assert res["written"] is False, res
    assert res["skipped"], res


# --------------------------------------------------------------------------- #
# §189 · A-17 剩余②：直写把公式改成常量这件事必须**留下还原凭据**
# --------------------------------------------------------------------------- #
def test_set_weather_date_captures_the_formula_it_overwrites():
    """日期格原本是**公式** ⇒ 返回值必须带出那条公式原文与格子地址。

    为什么要有这条（不是装饰）：走到 `set_weather_date` 意味着 `weather_align` 的链
    **认不出来**（``mode="none"``），这一写会把公式**永久**换成常量 —— 普查里那 25 份
    化石（全在 `backups/` 与测试基准件里，活表 0 份）就是过去**无声**攒出来的。
    为什么不干脆"写完再还原"：``sync_weather_row`` 回写的是**整行**，日期格自己也在其中
    ⇒ 提前还原会让报告那一行的日期退回链上的旧值（保住模板、写错产出，更糟）。
    ⇒ 这一版的口径：**代价可以付，但必须看得见、可还原**（原公式进返回值 ⇒ 进日志）。
    """
    ws = _Sheet("天气查询", _weather_grid())
    ws._formulas[(2, 2)] = "=垂直位移!MU1"          # 真实模板的形态（§185/§186 钉的链）
    res = set_weather_date(_Ctx(_Workbook([ws])), "2026-10-22")
    assert res["written"] is True, res
    assert res["overwrote_formula"] == "=垂直位移!MU1", res
    assert res["overwrote_at"] == "天气查询!行2列2", res


def test_set_weather_date_on_constant_cell_reports_nothing_lost():
    """反向对照：日期格本来就是常量 ⇒ ``overwrote_formula`` 必须是**空串**。

    没有这一格，"报了一条被毁掉的公式"就可能是**恒真**的（那 25 份本来就是常量的表
    会被每轮误报一次"公式被毁"⇒ 告警活不过一轮就被忽略，比不告警更糟）。
    """
    ws = _Sheet("天气查询", _weather_grid())        # 夹具里 (2,2) 是值、没有公式
    res = set_weather_date(_Ctx(_Workbook([ws])), "2026-10-22")
    assert res["written"] is True, res
    assert res["overwrote_formula"] == "", res
    assert res["overwrote_at"] == "", res


# --------------------------------------------------------------------------- #
# §190 · CI 增量覆盖率抓出的那两格：取证读自己失败时的行为
# --------------------------------------------------------------------------- #

def test_set_weather_date_still_writes_when_the_forensic_read_fails():
    """**只为留凭据**的那次读取失败 ⇒ 不许挡住写值，也不许凭空报一条"被毁掉的公式"。

    为什么必须有这条（CI run 1953 的 `MISS weather_sync.py:246/247`）：真机上
    `Cells(2, col).Formula` 在 WPS 忙/弹窗未收时**会抛**（RPC 服务器不可用 -2147023170
    那一族）⇒ 若那个 except 分支没人测，"为了审计而加的读"就有能力把**整步天气**
    拖成失败 —— 而这正是 §189 立这条审计时明确不要的代价（审计是加法，不能变成新的断点）。
    反向对照是上面那格常量用例（正常读到的常量格 ⇒ 空串）；本格测的是**读不到**：
    两条加起来才把"过/不过都别误报"钉住。
    """
    class _BlindCell(_Cell):
        """形状对、但 `Formula` 一读就抛 —— 模拟 COM 忙期的取证读失败。"""

        @property
        def Formula(self):  # noqa: N802 - 对齐 COM 命名（故意覆盖成会抛的属性）
            raise RuntimeError("RPC 服务器不可用 (-2147023170)")

    class _BlindSheet(_Sheet):
        def Cells(self, r, c):  # noqa: N802
            return _BlindCell(self, r, c)

    ws = _BlindSheet("天气查询", _weather_grid())
    res = set_weather_date(_Ctx(_Workbook([ws])), "2026-10-22")
    assert res["written"] is True, res                       # 主动作没被取证读拖垮
    assert res["overwrote_formula"] == "", res               # 读不到 ⇒ 不许凭空报公式
    assert res["overwrote_at"] == "", res
    assert ws._grid[(2, 2)] == res["value"], ws._grid        # 值确实落进了那一格


# --------------------------------------------------------------------------- #
# 天气值判据（``N/A`` 即失败）—— 2026-10-23
#
# 为什么补
# --------
# 「天气栏有没有真值」的判据此前散落在一次性验收脚本里，且口径不一致：
# 有的把 ``N/A``（宏判「日期无效或超范围」时写的占位）当**可接受**
# ⇒ **等于放行了一个已修的缺陷** ——
# 「单趟首期天气 N/A」其实已被窗口放宽修好，却被误登记成「已知未修」
# （见 docs/开发日志.md §80）。
#
# ⇒ 收进 ``core.weather_sync`` 作**唯一事实源**，exe / 测试 / 验收脚本共用；
# 本组用例把它钉住（含**打坏必红**）。
# --------------------------------------------------------------------------- #
def test_weather_value_is_real_rejects_placeholders():
    """占位值（``N/A`` / 空 / 「无数据」…）**必须**被拒。

    【2026-10-24 · U1 行为变更 · 理由写在这里】
    --------------------------------------------------
    原清单还含 ``0`` / ``0.0``（数值与文本），依据是「宏的空/失败态写 0」。
    **真机取证证明这条假设不成立**：失败态写的是 ``N/A``（或保留旧值并在
    「日志」列写明原因），**从不写 0**；而合法天气里 0 是常态
    （降雪量 ``'0.0 cm'``、湿度 ``0.88``、降水概率 ``0.99`` — 实测值）⇒
    留着那条规则只会**误杀合法天气** ⇒ 天气栏写不进日报表（报告缺天气）。
    ⇒ 0 与 0.0 已从占位清单移除，并另立一条用例钉住「0 是合法值」。
    """
    from monitor_tool.core.weather_sync import weather_value_is_real
    for bad in ("N/A", "NA", "无数据", "未知", "无", "", None, "异常:xxx",
                "日期无效或超范围"):
        assert weather_value_is_real(bad) is False, \
            "占位值 %r 被当成了真实天气值" % (bad,)


def test_weather_value_is_real_accepts_zero_values():
    """【U1 · 2026-10-24】**0 是合法天气值**（0℃ / 0 km/h / 0.0 cm）。

    真机实测：降雪量 ``'0.0 cm'``、湿度 ``0.88``、降水概率 ``0.99`` ⇒
    把 0 判成占位符 ⇒ 极端天气被误判成「天气没取到」⇒ 报告缺天气。
    """
    from monitor_tool.core.weather_sync import weather_value_is_real
    for good in (0, 0.0, "0", "0.0", "0.0 cm", "0 km/h", "0°C~2°C"):
        assert weather_value_is_real(good) is True, \
            "合法天气值 %r 被误拒了（U1：0 不是失败态标记）" % (good,)


def test_weather_value_is_real_accepts_real_values():
    """真实天气值必须被认出来（真机实证的形态）。"""
    from monitor_tool.core.weather_sync import weather_value_is_real
    for good in ("小雨", "阴", "13°C~19°C", "18.7 km/h", "0.8 mm", 12.4, -1.1):
        assert weather_value_is_real(good) is True, \
            "真实天气值 %r 被误拒了" % (good,)


def test_weather_row_is_real_requires_two_of_three():
    """天气/气温/风速三格里**至少两格**真值 ⇒ 这一期算取到了天气。

    口径来源：archive 端点不含降水概率/UV ⇒ 允许某一格为空；
    但**三格全是占位** ⇒ 宏没取到数 ⇒ 判失败。

    ⚠ 入参是**天气三格**（天气、气温、风速），不含城市/日期。
    """
    from monitor_tool.core.weather_sync import weather_row_is_real
    assert weather_row_is_real(["小雨", "13°C~19°C", "18.7 km/h"])
    # 只有一格真值 ⇒ 不算取到（可能是残留）
    assert not weather_row_is_real(["小雨", None, None])
    # 全是 N/A ⇒ 宏判「日期无效或超范围」⇒ 必须判失败
    assert not weather_row_is_real(["N/A", "N/A", "N/A"])


# --------------------------------------------------------------------------- #
# 【2026-10-23 · F1】判据必须**被生产路径消费**（不能只活在测试里）
#
# 缺陷形态：2026-10-23 三方审查（开发者/测试者/用户视角）**独立地**抓到同一个问题 ——
#   「天气值判据」被提升为 core 的唯一事实源、发布说明还宣称「exe 共用同一口径」，
#   但**生产代码 0 个调用点** ⇒ 宏再写 N/A 时，全仓（1416 单测 + 18 真机套件）仍全绿。
#   ⇒ 判据只把**测试**守住了，**产品**照旧放行。
#
# ⇒ 本组用例把「生产接线」钉住：判据必须**真的被 run_core 调用**，
#    且**回写闸门不得退回「非空」口径**（那正是 F1 的原始形态）。
# --------------------------------------------------------------------------- #
def test_weather_criterion_is_consumed_by_production_path():
    """天气判据必须被**生产路径**（run_core）消费，且结论进 ``RunResult``。

    【2026-10-24 · U1 · 显式更新（理由写在这里）】
    ----------------------------------------------
    判据的**生产入口**从 ``weather_row_is_real`` 换成了 ``weather_conclusion``：
    前者只判「三格像不像真值」（**失败态保留旧值时会把上一期天气当真**），
    后者读天气表的**「日志」列**给权威结论 ⇒ 这才修得住静默错数据。
    ⇒ 本用例断言的「生产模块必须 import **判据的那一份**」这条**不变**，
    只是**被断言的名字**跟着入口一起更新 ⇒ 判别力（口径分叉会被抓住）保持原样。
    """
    from monitor_tool.core import run_core as rc
    from monitor_tool.core import run_single as rs
    from monitor_tool.core import weather_post as wp
    from monitor_tool.core import weather_sync as ws

    # ① 生产模块必须 import 判据函数（不是只有测试 import）
    # 【§293】**消费天气判据的那两段**（回写 + 独立复核）从 run_single 再下沉到
    #   core/weather_post.py（宏后天气收尾：对齐→接管→回写→复核→回落）
    #   ⇒ 「判据必须被生产路径消费」这条**不变**，只是**被断言的模块**跟着搬家；
    #   判别力靠下面「同一份判据对象」+「run_single 调的确实是这一份实现」两条一起守。
    assert hasattr(wp, "weather_conclusion"), \
        "weather_post（宏后天气收尾）未 import 天气判据 ⇒ 判据在生产侧没有消费者（F1）"
    assert wp.weather_conclusion is ws.weather_conclusion, \
        "weather_post 用的不是 core.weather_sync 的那份判据 ⇒ 口径会分叉"
    assert wp.weather_failure_message is ws.weather_failure_message, \
        "天气失败文案也必须同源（口径分叉 ⇒ 同一件事两种说法）"
    assert rs.run_post_macro_weather is wp.run_post_macro_weather, \
        "run_single 调的不是 weather_post 的同一份实现 ⇒ 判据可能被绕开"
    # ⚠ 旧的断言对象（run_core / run_single）**不再**持有这个名字 —— 它随两段一起搬走了
    #   ⇒ 断言必须跟着搬家，否则要么假红（名字不在）要么**变松**（断言对象名存实亡）。
    assert not hasattr(rs, "weather_conclusion"), \
        "run_single 仍持有 weather_conclusion ⇒ 搬家没做干净（两处判据可能分叉）"
    assert not hasattr(rc, "weather_conclusion"), \
        "run_core 仍持有 weather_conclusion ⇒ 搬家没做干净（两处判据可能分叉）"

    # ② RunResult 必须有「天气是否真取到」的事实字段 + 摘要行
    res = rc.RunResult()
    assert hasattr(res, "weather_ok"), "RunResult 缺 weather_ok（天气事实无处承载）"
    assert res.weather_ok is None, "未判定时必须是 None（三态），不能默认 False"
    assert hasattr(res, "weather_note"), "RunResult 缺 weather_note（无可执行说明）"

    # ③ 天气没到手 ⇒ outcome 降级为 warn（不得报"完成"）
    res.weather_ok = False
    res.saved_ok = True
    res.macro_ok = True
    assert res.outcome == "warn", \
        "天气只取到占位符时仍报 %r ⇒ 用户拿到封面写着 N/A 的日报表却被告知成功" % res.outcome
    lines = res.summary_lines()
    assert any("天气" in ln for ln in lines), \
        "摘要里必须明说天气没取到：%r" % (lines,)

    # ④ 天气真取到 ⇒ 不降级
    res2 = rc.RunResult(saved_ok=True, macro_ok=True, weather_ok=True)
    assert res2.outcome == "ok", res2.outcome


def test_sync_weather_row_does_not_use_legacy_nonempty_check():
    """回写闸门**不得**退回「非空」口径（F1 的原始形态）。

    判别力：``"N/A" not in (None, "")`` 为 True ⇒ 旧口径把 N/A 当真数据回写。
    ⇒ 本用例用**行为**（不是源码字面）证明：N/A 不会被回写。
    """
    na_sheet = _Sheet("天气查询", _weather_grid(
        row2=["南京", 44051.0, "N/A", "N/A", "N/A"]))
    user_sheet = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    res = sync_weather_row(_Ctx(_Workbook([na_sheet, user_sheet])))
    assert res["written"] == 0, \
        "N/A 被当成真实天气回写了（written=%r）⇒ 报告会显示 N/A 而程序说成功" % res.get("written")
    assert res.get("placeholders") is True, res


def test_weather_judgement_detects_na_regression():
    """**打坏必红**：若有人把 ``N/A`` 又放回「可接受」清单 ⇒ 本条判红。"""
    from monitor_tool.core import weather_sync
    assert "N/A" in weather_sync.WEATHER_PLACEHOLDERS, \
        "N/A 必须留在占位清单里（宏判「日期无效或超范围」时写的就是它）"
    # 自检：把 N/A 从清单里去掉 ⇒ 判据必须失效（⇒ 守卫能抓住）
    saved = weather_sync.WEATHER_PLACEHOLDERS
    try:
        weather_sync.WEATHER_PLACEHOLDERS = tuple(
            x for x in saved if x != "N/A")
        assert weather_sync.weather_value_is_real("N/A") is True, \
            "自检失败：去掉 N/A 后判据没有失效 ⇒ 守卫恒真"
    finally:
        weather_sync.WEATHER_PLACEHOLDERS = saved
    # 还原后必须重新判失败
    assert weather_sync.weather_value_is_real("N/A") is False


# --------------------------------------------------------------------------- #
# 【2026-10-23 · F2】老模板**运行前自动重打宏补丁**（兑现发布说明的承诺）
#
# 缺陷形态：发布说明写「宏会被自动重打补丁：老模板缺 [WEATHER-HISTORY-V1] ⇒
#   工具自检报… ⇒ **自动重打**（写前自动备份）」，而**运行路径从不调用**修补逻辑
#   （只有手动「修补宏…」按钮会调）⇒ 老用户升级后跑**回填历史期**时，
#   天气**仍是 N/A** 且界面**无任何提示** ⇒ 升级本身反而引入新坑。
#
# ⇒ 判据：① 判据函数能**认出**缺标记的老模板；
#        ② 运行路径**真的**调它（否则承诺仍是空的）。
# --------------------------------------------------------------------------- #
def test_check_macro_current_detects_missing_new_markers(tmp_path):
    """缺**新**标记（如 ``[WEATHER-HISTORY-V1]``）的老模板 ⇒ 判据必须认出。"""
    import zipfile

    from monitor_tool.core.template_recog import check_macro_current

    p = tmp_path / "不是zip.xlsm"
    p.write_bytes(b"not-a-zip")
    # 读不出宏文本 ⇒ 无法确证 ⇒ 放行（None），不误报
    assert check_macro_current(str(p)) is None, "读不出宏时不得误报（防误伤）"

    # 造一个**只有旧标记**的真 xlsm（zip 里带 xl/JDEData.bin）⇒ 缺新标记 ⇒ 必须认出
    from monitor_tool.core import template_patch as tp
    js = ("function _mfDateToSerial(d){return d;}\n// [TZFIX-BATCH-V1]\n"
          "hdrCell.Value2 = _mfDateToSerial(date);\n")
    p2 = tmp_path / "旧世代.xlsm"
    with zipfile.ZipFile(p2, "w") as z:
        z.writestr("xl/JDEData.bin", tp.encode_bin(js))
    msg = check_macro_current(str(p2))
    assert msg, "缺 [WEATHER-HISTORY-V1] 的老模板必须被认出"
    assert "不是当前世代" in msg, msg

    # 补上全部标记后 ⇒ 必须放行（判据不得恒红）
    from monitor_tool.core.common import MACRO_PATCH_MARKERS
    full = js + "".join("%s\n" % tok for tok, _d in MACRO_PATCH_MARKERS)
    p3 = tmp_path / "当前世代.xlsm"
    with zipfile.ZipFile(p3, "w") as z:
        z.writestr("xl/JDEData.bin", tp.encode_bin(full))
    assert check_macro_current(str(p3)) is None, \
        "已是当前世代的模板不得被误判（判据不得恒红）：%r" % check_macro_current(str(p3))


def test_run_path_calls_macro_current_check():
    """运行路径使用**同一份**宏世代判据（单一权威源）。

    【2026-12-11 · ADR-6 行为化】原实现 `inspect.getsource(run_core)` 找
    `check_macro_current(` / `patch_template|repair_macro` 字面 —— 调用点纯搬迁即假红。
    调用行为已由 tests/test_run_core_fake.py::test_f2_repatch_success_is_visible_to_user
    （已修：重打置位 + 摘要可见；对照：只有顶层 ok 不算成功）等行为判据覆盖；
    本用例只保留**运行时同一性**：两侧必须引用同一个函数对象（防各抄一份判据）。
    """
    from monitor_tool.core import run_core as rc
    from monitor_tool.core import template_recog as tr

    assert hasattr(rc, "check_macro_current"),         "run_core 未暴露 check_macro_current ⇒ 运行前不会自检宏世代（F2）"
    assert tr.check_macro_current is rc.check_macro_current,         "两侧必须用同一份判据（core.template_recog 是唯一权威源）"


# --------------------------------------------------------------------------- #
# 【§248 · A-29②③】天气行**文本格式**的软件侧复刻（真值源 = 厂商宏 `WRITE_FIELD_CONFIG`）
#
# 为什么两套都要：
#   · 合成用例钉「每一条规则的形状」——null 分支带不带单位、0 是不是有效值、平局往哪边舍入。
#     这些在干净检出与 CI 都要能跑（不依赖 `data/`）。
#   · 真夹具钉「我复刻的确实是宏的产物」——只有读回**宏亲手写过**的那张表才算；
#     夹具不在场就**显式 SKIP**（铁律②：不得把"没验"读成"通过"）。
# 出处：§246/§247/§248 三轮现读（宏源 220,496 字符 + 三份夹具的存后层 57 格全等）。
# --------------------------------------------------------------------------- #

from monitor_tool.core import weather_format as wf  # noqa: E402

_FIXTURES = ("data/_uat_user/汇总表.xlsm", "data/汇总表.xlsm",
             "data/fixtures/_测试基准/汇总表.xlsm")


def _full_entry():
    """一份覆盖全部 19 条规则的合成条目（字段名与宏缓存 `data` 那层逐字同形）。"""
    return {"log": "OK", "weather": "小雨", "tempMin": 26.05, "tempMax": 32.08,
            "wind": 11.81, "gust": 16.8, "precip": 3.4, "rain": 3.4, "snow": 0,
            "sunrise": "05:25", "sunset": "18:57", "sunshine": 44731.21, "uv": 11,
            "aqi": None, "pm25": None, "alert": "某预警", "humidity": 88,
            "pressure": 998, "visibility": 23, "windDir": "东北风", "pop": 99}


def test_format_row_reproduces_all_19_vendor_rules():
    """19 条规则逐格对回宏的 `fmt` —— 一张期望表就是整份规格，改错任一条即红在这一格。"""
    assert wf.format_row(_full_entry()) == {
        "天气": "小雨", "气温": "26°C~32°C", "风速": "11.8 km/h", "阵风": "16.8 km/h",
        "降水量": "3.4 mm", "降雨量": "3.4 mm", "降雪量": "0.0 cm", "日出": "05:25",
        "日落": "18:57", "日照时长": "12.4 h", "紫外线指数": "11", "AQI": "N/A",
        "PM2.5": "N/A", "湿度": "88%", "气压": "998 hPa", "能见度": "23 km",
        "风向": "东北风", "降水概率": "99%", "预警": "某预警"}


def test_format_null_branches_keep_vendor_unit_asymmetry():
    """宏的 null 分支**两种都有**：有的带单位（`N/A km/h`），有的不带（`N/A`）。

    统一成"都不带"或"都带"都会与宏不一致 ⇒ 这张期望表是这条不对称的在场证明。
    """
    empty = {k: None for k in ("weather", "tempMin", "tempMax", "wind", "gust", "precip",
                               "rain", "snow", "sunrise", "sunset", "sunshine", "uv",
                               "aqi", "pm25", "alert", "humidity", "pressure",
                               "visibility", "windDir", "pop")}
    assert wf.format_row(empty) == {
        "天气": "未知", "气温": "N/A", "风速": "N/A km/h", "阵风": "N/A km/h",
        "降水量": "N/A mm", "降雨量": "N/A mm", "降雪量": "N/A cm", "日出": "N/A",
        "日落": "N/A", "日照时长": "N/A", "紫外线指数": "N/A", "AQI": "N/A",
        "PM2.5": "N/A", "湿度": "N/A%", "气压": "N/A hPa", "能见度": "N/A km",
        "风向": "N/A", "降水概率": "N/A%", "预警": "无"}


def test_format_zero_is_a_value_not_na():
    """``0`` 必须当有效值：宏的条件是 ``v != null``，**不是** JS 真值判断。

    写成 ``if v:`` 会让"无降水"变成 `N/A mm`（真夹具里降水量就是 `0.0 mm`，§246 现读到）。
    """
    assert wf.format_field("PRECIP", {"precip": 0}) == "0.0 mm"
    assert wf.format_field("SNOW", {"snow": 0}) == "0.0 cm"
    assert wf.format_field("HUMIDITY", {"humidity": 0}) == "0%"
    assert wf.format_field("VISIBILITY", {"visibility": 0}) == "0 km"
    # 而空串/None 走的才是占位分支：
    assert wf.format_field("WEATHER", {"weather": ""}) == "未知"
    assert wf.format_field("ALERT", {"alert": ""}) == "无"


def test_number_to_string_matches_js_fixed_form():
    """``js_number_to_string``：整数值**不带小数点**，非整数走最短往返。

    ⚠ 判反的后果：宏里 ``998+" hPa"`` 走的是 ``String(998)`` = ``"998"``；
      把"整数"判反会写出 ``"998.0 hPa"`` —— 数值一样、**单元格文本不一样**
      ⇒ 与宏产物逐字不等（等价闸会抓到，但那是真机；这里先钉住）。
    """
    assert wf.js_number_to_string(88.0) == "88"
    assert wf.js_number_to_string(88) == "88"
    assert wf.js_number_to_string(0.0) == "0"
    assert wf.js_number_to_string(11.5) == "11.5"
    assert wf.js_number_to_string(True) == "true", "JS 侧同名，防 True 变成 '1'"
    # 非有限值必须**原样透出**，不许中途去取整（inf/nan 取整会抛 OverflowError/ValueError）
    assert wf.js_number_to_string(float("inf")) == "inf"
    assert wf.js_number_to_string(float("nan")) == "nan"


def test_null_and_empty_string_are_missing_but_zero_is_not():
    """`v != null` 的语义：``None`` 与``空串``是缺数，``0`` 是有效值。

    ⚠ 两个方向都会静默出错：
      · 空串被当有效 ⇒ ``float("")`` 抛异常（或写出 ``0.0 mm`` 这种假数据）；
      · ``None`` 被当有效 ⇒ ``float(None)`` 抛 TypeError。
    """
    assert wf.format_field("WIND", {"wind": None}) == "N/A km/h"
    assert wf.format_field("WIND", {"wind": ""}) == "N/A km/h"
    assert wf.format_field("UV", {"uv": None}) == "N/A"
    assert wf.format_field("PRESSURE", {"pressure": None}) == "N/A hPa"
    assert wf.format_field("HUMIDITY", {"humidity": None}) == "N/A%"


def test_temperature_needs_both_sides():
    """气温是**两端**拼出来的：任一端缺数 ⇒ 整格 ``N/A``（不许只写半边）。

    ⚠ 判成"任一端有值就拼"⇒ 缺的那端会变成 ``None`` 参与 ``Math.round``
      （JS 侧是 NaN，Python 侧直接抛）⇒ 报告里出现 ``N/A°C~26°C`` 或直接崩。
    """
    assert wf.format_field("TEMP", {"tempMin": 20.0}) == "N/A"
    assert wf.format_field("TEMP", {"tempMax": 20.0}) == "N/A"
    assert wf.format_field("TEMP", {"tempMin": None, "tempMax": 20.0}) == "N/A"
    assert wf.format_field("TEMP", {"tempMin": 20.0, "tempMax": 20.0}) == "20°C~20°C"


def test_temperature_rounding_is_math_round():
    """`Math.round(x)` = ``floor(x+0.5)``，**不是** Python 的"五成双"。

    现量依据：宏在真实表上把 ``20.91`` 写成 ``21``（截断会得 20）；
    而 ``round(0.5)`` 在 Python 里是 0 ⇒ 照抄 Python 内建就会与宏差一格。
    """
    assert wf.js_round(20.91) == 21
    assert wf.js_round(26.05) == 26
    assert wf.js_round(0.5) == 1
    assert wf.js_round(1.5) == 2
    assert wf.js_round(-0.5) == 0
    assert wf.format_field("TEMP", {"tempMin": 20.91, "tempMax": 26.05}) == "21°C~26°C"


def test_to_fixed_follows_binary_value_not_decimal_string():
    """`toFixed` 按**二进制真实值**舍入：平局远离零，而 ``8.85`` 的双真实值本来就小于 8.85。

    现量三例（§246/§248）：``8.85→"8.8"`` ‖ ``4.95→"5.0"`` ‖ 可精确表示的平局 ``0.25→"0.3"``
    （Python 的 ``f"{0.25:.1f}"`` 给 ``"0.2"`` ⇒ 用内建格式就会与宏分叉，这条就是那一格的凭据）。
    """
    assert wf.js_to_fixed(8.85, 1) == "8.8"
    assert wf.js_to_fixed(4.95, 1) == "5.0"
    assert wf.js_to_fixed(0.25, 1) == "0.3"
    assert wf.js_to_fixed(2.675, 2) == "2.67"
    assert wf.js_to_fixed(0, 1) == "0.0"


def test_formatter_hands_strings_never_preconverted():
    """🔴 交给 COM 的必须是**串**：不许在 Python 里先把 `88%` 归一成 `0.88`。

    为什么钉这一条（§247 现量 + §248 否证链）：宏交串，`0%` 是**模板列自带的格式**；
    软件若直接写数值 0.88，值对了但**不会带 `0%`** ⇒ 屏幕上不是 `88%`，而不报错、只有读回来才看得见。
    """
    row = wf.format_row(_full_entry())
    assert all(isinstance(v, str) for v in row.values()), \
        "formatter 输出了非串的值 ⇒ 有人在 Python 里做了 WPS 该做的输入解析"
    assert row["湿度"] == "88%" and row["降水概率"] == "99%", \
        "百分比那两格必须交串给 COM，由 WPS 解析成 0.88 / 0.99"


def test_expected_cell_models_wps_input_parsing():
    """比较口径：串交给 COM 之后**表里存的东西**（数 / 时间 / 分数 / 原样是串）。

    ⚠ 这里**不预测 `number_format`** —— 格式属于模板列，不在这次写入（§248 否证：
    同一列里 `N/A` 串也挂在 `h:mm`、`N/A%` 串也挂在 `0%`）。要比格式必须两臂实测。
    """
    import datetime

    assert wf.expected_cell("88%") == (0.88, True)
    assert wf.expected_cell("0.88%") == (0.0088, True)
    assert wf.expected_cell("05:25") == (datetime.time(5, 25), True)
    assert wf.expected_cell("11") == (11, True)
    assert wf.expected_cell("3.4") == (3.4, True)
    for txt in ("N/A", "N/A%", "3.4 mm", "26°C~32°C", "998 hPa", "东北风", "未知"):
        assert wf.expected_cell(txt) == (txt, False), "%r 不该被解析成非串" % txt


def test_format_row_matches_macro_written_fixtures():
    """**存后层**逐格对回宏亲手写的表（三份夹具 × 19 格）—— 复刻是不是真的，只有读回来才算。"""
    import datetime
    import re

    from openpyxl import load_workbook

    try:
        import verify_weather_live as v  # 复用套件自己的读法，不另写一份解析
    except Exception as exc:  # noqa: BLE001
        pytest.skip("取不到 `tests/verify_weather_live` 的读法 ⇒ 本条判不了：%r" % (exc,))
    checked = 0
    for rel in _FIXTURES:
        path = os.path.join(_ROOT, rel)
        if not os.path.isfile(path):
            continue                       # 干净检出没有 data/ ⇒ 这份只是缺席，不算通过也不算失败
        row = v.read_weather_row(path, "天气查询")
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", row.get("日期", ""))
        if not m:
            continue
        day = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        key, entry = v.entry_for_date(v.read_weather_cache(path), day)
        if not entry:
            continue
        checked += 1
        data = entry.get("data") or {}
        ours = wf.format_row(data)
        wb = load_workbook(path, data_only=False)
        ws = wb["天气查询"]
        hdr = {str(c.value): c.column for c in ws[1] if c.value}
        diffs = []
        for name, text in ours.items():
            col = hdr.get(name)
            if col is None:
                diffs.append("%s：表头里没有这一列（配置改过表头名？）" % name)
                continue
            cell = ws.cell(row=2, column=col)
            exp, _coerced = wf.expected_cell(text)
            if type(cell.value) is not type(exp) or cell.value != exp:
                diffs.append("%s：我们串=%r 预测存=%r(%s) ‖ 表里=%r(%s)"
                             % (name, text, exp, type(exp).__name__,
                                cell.value, type(cell.value).__name__))
        assert not diffs, "%s 与宏产物不符（键=%s）：\n  %s" % (rel, key, "\n  ".join(diffs))
    if checked == 0:
        pytest.skip("三份天气夹具都不在场（`data/` 不入库）⇒ 本条**未验证**，不是通过")


# --------------------------------------------------------------------------- #
# 【§249 · A-29② 写侧】软件算好的天气行**覆盖**宏写的那一行（`core/weather_takeover`）
#
# 这几条钉的是"不写就会出事"的四件事：按表头不猜位置、日期列绝不碰、
# 覆盖前把原值与原公式抄下来、交出去的是串不是算好的值（§247/§248 那条红线在写层的再现）。
# --------------------------------------------------------------------------- #

from monitor_tool.core import weather_takeover as tk  # noqa: E402

_TAKEOVER_HDRS = ["城市", "日期", "天气", "气温", "风速", "日照时长", "湿度", "降水概率", "预警"]
_TAKEOVER_TEXTS = {"天气": "小雨", "气温": "26°C~32°C", "风速": "11.8 km/h",
                   "日照时长": "12.4 h", "湿度": "88%", "降水概率": "99%",
                   "预警": "无", "AQI（表里没有这列）": "不该出现"}


def _takeover_sheet():
    grid = {(1, c + 1): h for c, h in enumerate(_TAKEOVER_HDRS)}
    for c, v in enumerate(["南京", 46327.0, "晴", "11°C~21°C", "5.0 km/h", "9.9 h",
                           0.77, 0.55, "无"]):
        grid[(2, c + 1)] = v
    sh = _Sheet("天气查询", grid)
    # 日期那一格在真实模板里是公式链（A30）⇒ 用假 Formula 复现，看接管会不会毁它
    sh._formulas[(2, 2)] = "=垂直位移!MU1"
    return sh


def _takeover_ctx(sheet):
    return _Ctx(_Workbook([sheet]))


def test_takeover_plan_maps_by_header_and_refuses_to_guess_position():
    """表头里认不出的键 ⇒ 进 `skipped` 并给原因，**不按位置猜一列**。"""
    sh = _takeover_sheet()
    plan = tk.plan_write(_takeover_ctx(sh), dict(_TAKEOVER_TEXTS))
    assert plan["ok"] is True, plan
    got = {i["header"]: i["col"] for i in plan["plan"]}
    assert got == {"天气": 3, "气温": 4, "风速": 5, "日照时长": 6,
                   "湿度": 7, "降水概率": 8, "预警": 9}, got
    assert any("AQI" in s for s in plan["skipped"]), plan["skipped"]


def test_takeover_never_touches_date_or_city_cells():
    """🔴 日期格是公式链（`B2 → 垂直位移!MU1`）⇒ 直写会把链**永久改成常量**（25 份化石的来历）。

    城市/日期都不许碰：写完之后读回原值与原公式必须**一字不变**。
    """
    sh = _takeover_ctx(_takeover_sheet())
    texts = dict(_TAKEOVER_TEXTS)
    texts["日期"] = "2026-08-08"
    texts["城市"] = "北京"
    plan = tk.plan_write(sh, texts)
    assert any("受保护" in s for s in plan["skipped"]), plan["skipped"]
    assert all(i["header"] not in ("日期", "城市") for i in plan["plan"]), plan["plan"]
    res = tk.apply_write(sh, plan)
    ws = sh.wb.Worksheets("天气查询")
    assert ws.Cells(2, 2).Value2 == 46327.0, "日期格被写了 ⇒ 宏的取数日期链被毁"
    assert ws.Cells(2, 1).Value2 == "南京", "城市是输入，不该被产出覆盖"
    assert res["written"] == 7, res


def test_takeover_records_what_it_overwrote():
    """覆盖前必须抄下原值；原来是公式的还要抄公式 ⇒ 出事能还原、可审计（A30 口径）。"""
    sh = _takeover_sheet()
    sh._formulas[(2, 4)] = "=宏留下的旧式"        # 被覆盖的格原本是公式 ⇒ 必须抄下来
    plan = tk.plan_write(_takeover_ctx(sh), dict(_TAKEOVER_TEXTS))
    by_head = {i["header"]: i for i in plan["plan"]}
    assert by_head["气温"]["before"] == "11°C~21°C", by_head["气温"]
    assert by_head["气温"]["before_formula"] == "=宏留下的旧式", by_head["气温"]
    assert by_head["湿度"]["before"] == 0.77, by_head["湿度"]
    assert all(i["before_formula"] == "" for k, i in by_head.items() if k != "气温"), "非公式格不该报毁公式"
    res = tk.apply_write(_takeover_ctx(sh), plan)
    assert len(res["overwrote_formulas"]) == 1 and "气温" not in res["overwrote_formulas"][0].split("!")[-1], res


def test_takeover_writes_strings_not_preconverted_numbers():
    """落盘的必须是我们交出去的**串**（含 `88%`）—— 数值归一是 WPS 的活，不是我们的。

    与 §248 那条同族：Python 里先 `/100` 会丢掉 `0%` 格式 ⇒ 屏幕上不是 `88%`，还不报错。
    """
    sh = _takeover_ctx(_takeover_sheet())
    plan = tk.plan_write(sh, dict(_TAKEOVER_TEXTS))
    tk.apply_write(sh, plan)
    ws = sh.wb.Worksheets("天气查询")
    assert ws.Cells(2, 7).Value2 == "88%", ws.Cells(2, 7).Value2
    assert ws.Cells(2, 8).Value2 == "99%", ws.Cells(2, 8).Value2
    assert ws.Cells(2, 4).Value2 == "26°C~32°C"


def test_takeover_refuses_entirely_without_weather_sheet():
    """认不出天气表 ⇒ 整轮不接管（`ok=False` + reason），而不是"写点什么算了"。"""
    ctx = _Ctx(_Workbook([_Sheet("地表垂直位移", _plain_grid())]))
    plan = tk.plan_write(ctx, dict(_TAKEOVER_TEXTS))
    assert plan["ok"] is False and plan["plan"] == [], plan
    res = tk.apply_write(ctx, plan)
    assert res["written"] == 0 and res["reason"], res


def test_takeover_single_cell_failure_does_not_stop_the_rest():
    """一格写挂 ⇒ 其余照写，但那一格必须进 `skipped`（宏也是逐格写；静默吞掉就是假绿）。"""
    class _BrokenSheet(_Sheet):
        def Cells(self, r, c):  # noqa: N802
            if c == 4:
                raise RuntimeError("COM 拒写该格")
            return _Cell(self, r, c)

    sh = _BrokenSheet("天气查询", _takeover_sheet()._grid)
    ctx = _takeover_ctx(sh)
    plan = tk.plan_write(ctx, dict(_TAKEOVER_TEXTS))
    res = tk.apply_write(ctx, plan)
    assert res["written"] == 6, res
    assert any("气温" in s for s in res["skipped"]), res["skipped"]
    assert sh.val(2, 5) == "11.8 km/h", "后面的格不该因为前面一格失败而不写"


# --------------------------------------------------------------------------- #
# 【§256 · A-29② 前置】拆掉「接管写了值却不回写」那颗地雷（§251 读实：判据要日志格恰为 OK）
# --------------------------------------------------------------------------- #
def test_verdict_accepts_software_success_note():
    """软件接管写的 `OK(SOFTWARE)` 必须算成功 —— 否则接管写了真值也**整行不回写**（静默空转）。"""
    from monitor_tool.core.weather_sync import SOFTWARE_OK_NOTE, weather_fetch_verdict

    hdr = ["城市", "日期", "天气", "气温", "风速", "日志"]
    row = ["南京", 46327.0, "小雨", "26°C~32°C", "11.8 km/h", SOFTWARE_OK_NOTE]
    v = weather_fetch_verdict(hdr, row)
    assert v["available"] is True and v["ok"] is True and v["stale"] is False, v


def test_verdict_still_rejects_macro_no_data_note():
    """反向对照：宏那条「全字段无数据」的结论**仍判失败** ⇒ 证明没放宽成「含 OK 就算」（A-28 病根）。"""
    from monitor_tool.core.weather_sync import weather_fetch_verdict

    hdr = ["城市", "日期", "天气", "气温", "风速", "日志"]
    for bad in ("SYSTEM:weather:无数据+NO_DATA; tempMin:异常", "日期无效或超范围", "OK-ish", ""):
        row = ["南京", 46327.0, "小雨", "26°C~32°C", "11.8 km/h", bad]
        v = weather_fetch_verdict(hdr, row)
        if bad == "":
            assert v["ok"] is None, (bad, v)      # 空 = 宏没写结论 ⇒ 判不了，不猜
        else:
            assert v["ok"] is False and v["stale"] is True, (bad, v)


def test_takeover_without_log_note_really_blocks_writeback():
    """**地雷的行为证明**（不是读码推断）：值写好了但日志格还是宏的失败结论 ⇒ `sync_weather_row` 一格都不回写；
    把日志格改成软件成功结论 ⇒ 同一份工作簿立刻回写。两条读数差就是那颗地雷的在场证明。
    """
    from monitor_tool.core.weather_sync import SOFTWARE_OK_NOTE, weather_log_column

    src = _Sheet("天气查询", _weather_grid(log="SYSTEM:weather:无数据+NO_DATA"))
    tgt = _Sheet("用户天气表", _weather_grid())
    ctx = _Ctx(_Workbook([src, tgt]))
    before = sync_weather_row(ctx)
    assert before["written"] == 0 and before["placeholders"] is True, before

    hdr = [src.val(1, c) for c in range(1, 14)]
    col = weather_log_column(hdr)
    assert col, "假夹具里应当有日志列"
    src._grid[(2, col)] = SOFTWARE_OK_NOTE
    after = sync_weather_row(ctx)
    assert after["written"] > 0, after
    assert tgt.val(2, 3) == src.val(2, 3), "回写应当把源表的天气值搬到用户表"



# --------------------------------------------------------------------------- #
# 宏后天气整段（`core/weather_post.py`）的三条**用户可见**行为（§418）
#
# 为什么补：`weather_post` 纳入算子级变异首跑 21/24，三条存活体恰好都在
# 「用户能不能看见」这一层 —— 判定本身对、但消息被丢掉 / 计数说成 0 / 文案里
# 冒出 `None`。这类缺陷不会让任何数值错，只会让人**以为没事**。
# --------------------------------------------------------------------------- #
def _post_ctx(*, with_fetch: bool = True):
    """`run_post_macro_weather` 需要的最小 ctx（其余外部依赖全部打桩）。"""
    from types import SimpleNamespace

    ctx = SimpleNamespace(
        app=object(), wb=object(), template_path="X:/汇总表.xlsm",
        main_hwnd=0, pids=set(),
        hooks=SimpleNamespace(sleep=lambda _s: None),
        result=SimpleNamespace(weather_ok=None, weather_note=None),
    )
    ctx.weather_fetch = (lambda day: ({"天气": "小雨"}, "取数 OK")) if with_fetch else None
    return ctx


def test_post_macro_weather_keeps_the_user_message_channel(monkeypatch):
    """用户消息通道必须**原样透传**到接管/回写各段，不得被换成空壳。

    判别力：`_say = say if say is not None else (lambda _m: None)` 的 `is not None`
    写成 `is` ⇒ 调用方传了 say 反而拿到空壳（「天气接管：已写 3 格」这类提示永远不出现，
    用户只看到"运行完成"）。
    """
    from monitor_tool.core import weather_post as wp

    monkeypatch.setattr(wp, "apply_after_macro",
                        lambda *a, **k: {"aligned": False, "refreshed": False})
    monkeypatch.setattr(wp, "newest_column_date", lambda _ctx: "2026-11-26")
    monkeypatch.setattr(wp, "_weather_plan_write", lambda _ctx, _t: {"skipped": []})
    monkeypatch.setattr(wp, "_weather_apply_write",
                        lambda _ctx, _p, *, say, log: (say("天气接管：已写 3 格"),
                                                       {"written": 3})[1])
    monkeypatch.setattr(wp, "read_weather_verdict", lambda *a, **k: (True, None))
    monkeypatch.setattr(wp, "_sync_back", lambda *a, **k: None)

    said: list[str] = []
    wp.run_post_macro_weather(_post_ctx(), say=said.append, log=lambda _m: None)
    assert "天气接管：已写 3 格" in said, "用户消息通道被换成了空壳：%r" % (said,)


def test_takeover_log_reports_skipped_count(monkeypatch):
    """接管日志必须报**真实跳过条数**（不是恒 0），且逐条列出前 3 条原因。

    判别力：`len(res.get("skipped") or [])` 与 `(plan.get("skipped") or [])[:3]`
    的 `or` 写成 `and` ⇒ 有跳过时反而算成 0 条、逐条原因一条都不打
    （用户看到「跳过 0 条」，实际有 2 格没写）。
    """
    from monitor_tool.core import weather_post as wp

    monkeypatch.setattr(wp, "newest_column_date", lambda _ctx: "2026-11-26")
    monkeypatch.setattr(wp, "_weather_plan_write",
                        lambda _ctx, _t: {"skipped": ["甲格超出范围", "乙格无数据"]})
    monkeypatch.setattr(wp, "_weather_apply_write",
                        lambda _ctx, _p, *, say, log: {"written": 3,
                                                       "skipped": ["甲格超出范围", "乙格无数据"]})
    logged: list[str] = []
    wp._takeover(_post_ctx(), say=lambda _m: None, log=logged.append)
    body = "".join(logged)
    assert "跳过 2 条" in body, "跳过条数必须如实：%r" % body
    assert "天气接管计划：甲格超出范围" in body, "逐条原因必须打到日志：%r" % body


def test_sync_back_note_never_prints_none(monkeypatch):
    """兜底回写的失败说明不得把 `None` 当原因印给用户。

    判别力：`str(ws.get("reason") or "")` 的 `or` 写成 `and` ⇒ 无原因时
    `str(None)` 得到 "None" ⇒ 用户看到「天气未取到（天气表日志列写明「None」）」。
    """
    from monitor_tool.core import weather_post as wp
    from monitor_tool.core.weather_sync import weather_failure_message

    monkeypatch.setattr(wp, "sync_weather_row",
                        lambda _ctx: {"written": 1, "placeholders": ["N/A"],
                                      "reason": None, "stale": False,
                                      "source": "宏表", "target": "用户表",
                                      "checked": True})
    said: list[str] = []
    ctx = _post_ctx()
    wp._sync_back(ctx, say=said.append, log=lambda _m: None)
    note = ctx.result.weather_note
    assert note and "None" not in note, "原因缺失时不得印 None：%r" % (note,)
    assert note == weather_failure_message("", stale=False), (
        "无原因时必须走「宏只写到占位符」那条文案：%r" % (note,))
    assert ctx.result.weather_ok is False


def test_post_macro_weather_prunes_failed_cache_and_logs_skips(monkeypatch):
    """宏后必须清理目标日失败缓存，并把删除量与跳过原因写进日志。"""
    from monitor_tool.core import weather_post as wp

    calls = []
    logs: list[str] = []
    monkeypatch.setattr(wp, "apply_after_macro",
                        lambda *a, **k: {"aligned": False, "refreshed": False})
    monkeypatch.setattr(wp, "newest_column_date", lambda _ctx: "2026-11-26")
    monkeypatch.setattr(wp, "weather_row_date", lambda _ctx: None)
    monkeypatch.setattr(wp, "_takeover", lambda *a, **k: None)
    monkeypatch.setattr(wp, "_sync_back", lambda *a, **k: None)
    monkeypatch.setattr(wp, "read_weather_verdict", lambda *a, **k: (True, None))

    def _cleanup(ctx, day, **kwargs):
        calls.append((day, kwargs))
        return {"removed": 1, "target": "2026-11-26", "skipped": ["坏 JSON 保留"]}

    monkeypatch.setattr(wp, "prune_failed_weather_cache", _cleanup)
    wp.run_post_macro_weather(_post_ctx(with_fetch=False), log=logs.append)
    assert calls and calls[0][0] == "2026-11-26", "必须用本期新增列日期清理缓存"
    assert calls[0][1]["safe_op"] is None
    joined = "".join(logs)
    assert "天气缓存清理：删除目标日期 2026-11-26 的失败条目 1 条" in joined
    assert "天气缓存清理：坏 JSON 保留" in joined


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# --------------------------------------------------------------------------- #
# §399：天气判据的四处边界（变异试点首跑 44/57，存活体集中在这些格）
# --------------------------------------------------------------------------- #
def test_weather_row_is_real_two_of_three_boundary():
    """「至少两格真值」的**恰好两格**这一侧必须有判据。

    缺陷背景（§399 存活体 cmp-017）：``return len(picked) >= 2`` 写成 ``>`` ⇒
    恰好两格（第三方字段缺失的**最常见**形态，如 archive 端点缺降水/UV）被判成"没取到"，
    于是整期天气被丢弃、报告天气栏空白 —— 而日志列写着 OK，两处结论互相矛盾。
    """
    from monitor_tool.core.weather_sync import weather_row_is_real

    assert weather_row_is_real(["小雨", "26~30℃", None]) is True, "恰好两格必须算取到"
    assert weather_row_is_real(["小雨", None, "3.5"]) is True
    assert weather_row_is_real([None, "26~30℃", "3.5"]) is True
    assert weather_row_is_real(["小雨", None, None]) is False, "一格真值不算取到"


def test_weather_conclusion_without_log_column_uses_placeholder_judgement():
    """**没有日志列**（``ok=None``）时，结论必须由三格占位符判据给出，不得被三态判据吞掉。

    缺陷背景（§399 存活体 cmp-015 / cmp-016）：``if out["ok"] is False:`` 与
    ``if out["ok"] is True:`` 两处 ``is`` 写成 ``is not`` ⇒ ``ok=None``（老模板没有日志列）
    会掉进错误分支：要么被当成"失败"直接给失败文案，要么被当成"成功"却不做占位符复核
    ⇒ 用户的报告里出现"天气没取到"或"天气 OK 但三格是 N/A"这种自相矛盾结论。
    """
    from monitor_tool.core.weather_sync import weather_conclusion

    hdr = ["城市", "日期", "天气", "气温", "风速"]          # 无「日志」列 ⇒ ok 为 None
    real_row = ["南京", 44051.0, "小雨", "26~30℃", "3.5"]
    out = weather_conclusion(hdr, real_row)
    assert out["ok"] is True, "三格都是真值 ⇒ 结论应为「取到了」；实际=%r" % (out,)
    assert out["message"] == "", "取到天气时不该有任何失败文案；实际=%r" % (out["message"],)

    na_row = ["南京", 44051.0, "N/A", "N/A", "N/A"]
    out2 = weather_conclusion(hdr, na_row)
    assert out2["ok"] is False, "三格全是占位符 ⇒ 必须判失败；实际=%r" % (out2,)
    assert out2["message"], "判失败必须给用户一句说明"


def test_weather_conclusion_false_propagates_log_reason():
    """日志列判失败时，给用户的话必须**带上日志里的原因**（不是泛泛一句"没取到"）。

    缺陷背景（§399 存活体 bool-016）：``verdict.get("note") or ""`` 写成 ``and`` ⇒
    note 被吞成空串 ⇒ 文案退化成无原因版本，用户看不到「日期无效或超范围」这类可操作信息。
    """
    from monitor_tool.core.weather_sync import weather_conclusion

    hdr = ["城市", "日期", "天气", "气温", "风速", "日志"]
    row = ["南京", 44051.0, "小雨", "26~30℃", "3.5", "日期无效或超范围"]
    out = weather_conclusion(hdr, row)
    assert out["ok"] is False, "日志列写明失败 ⇒ 判失败；实际=%r" % (out,)
    assert "日期无效或超范围" in out["message"], (
        "文案必须点名日志里的原因；实际=%r" % (out["message"],))


def test_date_column_index_handles_none_cells_and_partial_header():
    """日期列的两种口径（**精确**优先、**包含**兜底），且表头里的 ``None`` 不许崩。

    缺陷背景（§399 存活体 bool-007 / bool-008）：两处 ``str(h or "")`` 的 ``or`` 写成 ``and`` ⇒
    表头非空时反而变成空串 ⇒ **精确命中永远失败、包含兜底也永远失败** ⇒
    ``date_column_index`` 恒返回 0 ⇒ 天气日期写不进去（本轮日期没落到天气表，宏按旧日期取数）。
    """
    from monitor_tool.core.weather_sync import date_column_index

    assert date_column_index(["城市", "日期", "天气"]) == 2, "精确命中"
    assert date_column_index([None, "日期"]) == 2, "表头有 None 也要能找到日期列"
    assert date_column_index(["城市", "观测日期时间", "天气"]) == 2, "包含口径兜底"
    assert date_column_index(["城市", "天气"]) == 0, "没有日期列 ⇒ 0（不猜）"


def test_sync_weather_row_names_log_reason_when_refusing_writeback():
    """日志列判失败时，**逐条留痕**里必须写出日志里的原因（不是「（无说明）」）。

    缺陷背景（§399 存活体 bool-020）：``_verdict.get("note") or "（无说明）"`` 写成 ``and`` ⇒
    note 非空时反而变成空串 ⇒ 留痕退化成「（无说明）」—— 用户与排障者都看不到
    「日期无效或超范围」这类关键信息，只能当成"宏坏了"去查。
    """
    weather = _Sheet("天气查询", _weather_grid(log="日期无效或超范围"))
    user = _Sheet("Sheet1", _weather_grid(row2=["南京", 44050.0, None, None, None]))
    wb = _Workbook([weather, user])
    res = sync_weather_row(_Ctx(wb))
    assert res["written"] == 0, "日志判失败 ⇒ 不回写；实际=%r" % (res,)
    joined = " ".join(res["skipped"])
    assert "日期无效或超范围" in joined, (
        "留痕必须带日志里的原因；实际=%r" % (res["skipped"],))


def test_activate_single_candidate_lists_it_and_reports_no_ambiguity():
    """只有一张天气表时：候选清单必须列出它，且**不得**报"指纹歧义"。

    缺陷背景（§399 存活体 bool-005 / cmp-008）：
      · ``[nm for nm, _ in (candidates or [])]`` 的 ``or`` 写成 ``and`` ⇒ **候选清单恒为空**
        （下方"歧义"留痕与用户提示都拿不到表名，只剩一句"已选用「X」"对不上号）；
      · ``if len(candidates or []) > 1:`` 写成 ``>=`` ⇒ 单表场景也刷一条"天气表指纹歧义"，
        把正常配置说成有问题 —— 而已有用例只覆盖了"两张表"的那一侧。
    """
    from monitor_tool.core.weather_sync import activate_weather_sheet

    weather = _Sheet("天气查询", _weather_grid())
    other = _Sheet("地表垂直位移", _plain_grid())
    act = activate_weather_sheet(_Ctx(_Workbook([other, weather])))
    assert act["activated"] is True, act
    assert act["candidates"] == ["天气查询"], (
        "候选清单必须列出认出的那张表；实际=%r" % (act["candidates"],))
    assert not any("歧义" in s for s in act["skipped"]), (
        "单表时不得报指纹歧义；实际=%r" % (act["skipped"],))


def test_date_column_index_prefers_exact_over_partial():
    """「精确等于日期」必须**优先于**「包含日期」—— 即使包含的那列更靠左。

    缺陷背景（§399 存活体 bool-007，单独存活）：只把**精确**那段写成 ``and`` 时，
    精确永远命中不了，于是落到"包含"兜底 —— 对 `["日期时间", "日期"]` 这种表
    会返回 **1**（"日期时间"）而不是 **2**（真日期列）⇒ 本轮日期写进了错误的列，
    宏按那一列去查天气 ⇒ 取到的是另一个时间点的天气（且没有任何报错）。
    """
    from monitor_tool.core.weather_sync import date_column_index

    assert date_column_index(["日期时间", "日期"]) == 2, (
        "精确命中优先（否则会返回 1，日期写到「日期时间」列）")
    assert date_column_index(["观测日期", "日期"]) == 2
    assert date_column_index(["日期时间", "另一列"]) == 1, "没有精确命中时才用包含兜底"


def test_weather_conclusion_downgrades_ok_when_cells_are_placeholders():
    """日志列说 OK、但三格仍是占位符（厂商字段缺失形态）⇒ 必须**降级判失败**并给文案。

    缺陷背景（§399 存活体 not-009）：``if not weather_row_is_real(...)`` 删掉 ``not`` ⇒
    这条复核变成"三格是真值时才降级"（恒不成立）⇒ **日志说 OK 就一路放行**，
    三格的 ``N/A`` 被当成真实天气回写进用户表。
    """
    from monitor_tool.core.weather_sync import weather_conclusion

    hdr = ["城市", "日期", "天气", "气温", "风速", "日志"]
    row = ["南京", 44051.0, "N/A", "N/A", "N/A", "OK"]
    out = weather_conclusion(hdr, row)
    assert out["ok"] is False, "日志 OK 但三格是占位符 ⇒ 必须降级判失败；实际=%r" % (out,)
    assert out["message"], "降级时必须给用户一句说明"

    # 对照：日志 OK 且三格真值 ⇒ 保持成功（防"一律降级"的恒真）
    ok_row = ["南京", 44051.0, "小雨", "26~30℃", "3.5", "OK"]
    out2 = weather_conclusion(hdr, ok_row)
    assert out2["ok"] is True and out2["message"] == "", out2


# ============================================================================
# §442 天气上游纯计算半边（此前 audit 0/32：weather_sync 测试没触达）
# ============================================================================

def _wu():
    from monitor_tool.core import weather_upstream as wu
    return wu


def test_upstream_build_url_forecast_archive_and_full_daily():
    """URL 唯一拼法：端点/时区/end 默认/全量 daily 才补 forecast-only 两项。"""
    wu = _wu()
    start = "2026-08-09"
    f = wu.build_url("forecast", lat="32.0", lon="118.6", start=start)
    assert f.startswith("https://api.open-meteo.com/v1/forecast?")
    assert "timezone=Asia/Shanghai" in f and "end_date=" + start in f
    a = wu.build_url("archive", lat="32.0", lon="118.6", start=start, end="2026-08-10")
    assert a.startswith("https://archive-api.open-meteo.com/v1/archive?")
    assert "end_date=2026-08-10" in a

    full = wu.build_url("forecast", lat="1", lon="2", start=start, daily=wu.DAILY_FULL)
    assert wu.DAILY_FORECAST_ONLY in full
    arch_full = wu.build_url("archive", lat="1", lon="2", start=start, daily=wu.DAILY_FULL)
    assert wu.DAILY_FORECAST_ONLY not in arch_full


def test_upstream_urls_pairs_forecast_then_archive():
    wu = _wu()
    got = wu.urls("32.0", "118.6", "2026-08-09", "2026-08-10")
    assert [name for name, _ in got] == ["forecast", "archive"]
    assert all("latitude=32.0" in url for _, url in got)


def test_upstream_daily_value_by_date_not_index_zero():
    """必须按 time 找下标；多日区间不能拿第 0 个；缺日/长度不足 ⇒ None。"""
    import datetime as _dt
    wu = _wu()
    daily = {"time": ["2026-08-08", "2026-08-09"], "temperature_2m_max": [28.0, 29.5]}
    assert wu.daily_value(daily, "temperature_2m_max", _dt.date(2026, 8, 9)) == 29.5
    assert wu.daily_value(daily, "temperature_2m_max", _dt.date(2026, 8, 10)) is None
    assert wu.daily_value({"time": ["d"], "k": []}, "k", _dt.date(2020, 1, 1)) is None
    assert wu.daily_value({}, "k", _dt.date(2020, 1, 1)) is None


def test_upstream_coords_from_key_rejects_bad_shapes():
    wu = _wu()
    assert wu.coords_from_key("32.059796, 118.627165|2026-08-09") == ("32.059796", "118.627165")
    assert wu.coords_from_key("32.0,118.6") == ("32.0", "118.6")
    assert wu.coords_from_key("32.0|2026-08-09") is None
    assert wu.coords_from_key("a,b|d") is None
    assert wu.coords_from_key("") is None


def test_upstream_primary_for_seven_day_boundary():
    """>7 天才走 archive；恰好 7 天仍走 forecast（等号侧不能滑）。"""
    import datetime as _dt
    wu = _wu()
    today = _dt.date.today()
    assert wu.primary_for((today - _dt.timedelta(days=7)).isoformat()) == "forecast"
    assert wu.primary_for((today - _dt.timedelta(days=8)).isoformat()) == "archive"


def test_upstream_classify_requires_non_null_daily_value():
    """200 且 daily 至少一个非 null 才算 OK；全 null / 缺 daily / 非 JSON 都 DEGRADED。"""
    wu = _wu()
    assert wu.classify(200, {"daily": {"time": ["d"], "k": [1.0]}})[0] == "OK"
    assert wu.classify(200, {"daily": {"time": ["d"], "k": [None]}})[0] == "DEGRADED"
    assert wu.classify(200, {"daily": {}})[0] == "DEGRADED"
    assert wu.classify(200, [1, 2])[0] == "DEGRADED"
    assert wu.classify(503, {"daily": {"k": [1.0]}})[0] == "DEGRADED"


def test_upstream_entry_usability_only_accepts_exact_ok():
    """只有 log 恰为 OK 才可用；NO_DATA/空/非对象都判"没查过"（保守向）。"""
    wu = _wu()
    assert wu.entry_usability({"data": {"log": "OK"}}) == (True, "log=OK ⇒ 可用")
    assert wu.entry_usability({"data": {"log": " ok "}})[0] is True
    assert wu.entry_usability({"data": {"log": "NO_DATA"}})[0] is False
    assert wu.entry_usability({"data": {}})[0] is False
    assert wu.entry_usability({"data": []})[0] is False
    assert wu.entry_usability({})[0] is False


def test_upstream_daily_value_short_values_returns_none():
    """time 命中但值数组短一截 ⇒ None；`<` 写成 `<=` 会越界。"""
    import datetime as _dt
    wu = _wu()
    day = _dt.date(2026, 8, 9)
    assert wu.daily_value({"time": [day.isoformat()], "k": []}, "k", day) is None


def test_upstream_build_url_empty_daily_falls_back_to_default():
    """daily 传空串 ⇒ 必须回落 DAILY（不能拼出 `daily=` 空参数）。"""
    wu = _wu()
    url = wu.build_url("forecast", lat="1", lon="2", start="2026-08-09", daily="")
    assert "daily=" + wu.DAILY in url


def test_upstream_daily_value_non_list_types_return_none():
    """time/值任一不是 list ⇒ None（不能拿 dict.index / list 下标去猜）。"""
    import datetime as _dt
    wu = _wu()
    day = _dt.date(2026, 8, 9)
    assert wu.daily_value({"time": {"x": 1}, "k": [1.0]}, "k", day) is None
    assert wu.daily_value({"time": [day.isoformat()], "k": "x"}, "k", day) is None


def test_upstream_classify_ok_message_counts_only_value_series():
    """OK 文案的「非空序列」只数值序列，不能把 `time` 也算进去。"""
    wu = _wu()
    status, msg = wu.classify(200, {"daily": {"time": ["d"], "a": [1.0], "b": [2.0]}})
    assert status == "OK"
    assert "非空序列 2 个" in msg, msg


# ============================================================================
# §450 天气接管写回的纯函数边界（审计 11/18）
# ============================================================================

def _wt():
    from monitor_tool.core import weather_takeover as wt
    return wt


def test_takeover_map_plan_protected_reasons_are_distinct():
    """日期/城市都跳过，但原因不同（`== "日期"` 写反会让归因互换）。"""
    wt = _wt()
    plan, skipped = wt.map_plan(["日期", "城市", "气温"],
                                {"日期": "d", "城市": "c", "气温": "28"})
    assert plan == [(3, "气温", "28")]
    reasons = " ".join(skipped)
    assert "weather_align" in reasons and "输入不是产出" in reasons


def test_takeover_map_plan_duplicate_header_takes_first_column():
    """重名表头取第一列（与宏一致），不能改成最后一列。"""
    wt = _wt()
    plan, skipped = wt.map_plan(["气温", "气温"], {"气温": "28"})
    assert plan == [(1, "气温", "28")] and skipped == []


def test_takeover_apply_write_uses_explicit_empty_reason_fallback():
    """计划失败且 reason 为空 ⇒ 必须报"没有可写的计划"，不能静默空串。"""
    wt = _wt()
    res = wt.apply_write(None, {"ok": False, "reason": ""})
    assert res["written"] == 0 and "没有可写的计划" in res["reason"]


def test_takeover_apply_write_row_zero_falls_back_to_two(monkeypatch):
    """row=0 是非法值 ⇒ 按第 2 行写（`or 2` 写成 `and 2` 会写到第 0 行）。"""
    wt = _wt()
    written = []

    class _Cell:
        Value = None

    class _Ws:
        def Cells(self, row, col):
            written.append((row, col))
            return _Cell()

    monkeypatch.setattr(wt, "_find_weather_sheet", lambda _ctx: ("天气", _Ws(), 3))
    res = wt.apply_write(None, {"ok": True, "sheet": "天气", "row": 0,
                                "plan": [{"col": 2, "header": "气温", "value": "28"}]})
    assert res["written"] == 1 and written == [(2, 2)]


def test_takeover_apply_write_calls_say_and_log_when_provided(monkeypatch):
    """注入了 say/log 就必须被用上（`is not None` 写反会让用户完全无提示）。"""
    wt = _wt()

    class _Cell:
        Value = None

    class _Ws:
        def Cells(self, row, col):
            return _Cell()

    monkeypatch.setattr(wt, "_find_weather_sheet", lambda _ctx: ("天气", _Ws(), 3))
    said, logged = [], []

    def _raise():
        raise RuntimeError("boom")

    class _BadCell:
        @property
        def Value(self):
            raise RuntimeError("写失败")

    class _BadWs:
        def Cells(self, row, col):
            return _BadCell()

    monkeypatch.setattr(wt, "_find_weather_sheet", lambda _ctx: ("天气", _BadWs(), 3))
    wt.apply_write(None, {"ok": True, "sheet": "天气", "row": 2,
                          "plan": [{"col": 1, "header": "气温", "value": "28"}]},
                   say=lambda m: said.append(m), log=lambda m: logged.append(m))
    assert logged and "天气接管" in logged[0]


def test_takeover_apply_write_does_not_say_when_nothing_written(monkeypatch):
    """0 格落盘时不许弹"已覆盖"成功提示（And 写成 Or 会假报成功）。"""
    wt = _wt()
    monkeypatch.setattr(wt, "_find_weather_sheet", lambda _ctx: ("天气", None, 3))
    said = []
    res = wt.apply_write(None, {"ok": True, "sheet": "天气", "row": 2, "plan": []},
                         say=lambda m: said.append(m))
    assert res["written"] == 0 and said == []


def test_takeover_protected_reason_matches_its_header():
    """日期与城市各自的原因要一一对应，不能整体互换。"""
    wt = _wt()
    _plan, skipped = wt.map_plan(["日期", "城市"], {"日期": "d", "城市": "c"})
    assert any("日期" in s and "weather_align" in s for s in skipped), skipped
    assert any("城市" in s and "输入不是产出" in s for s in skipped), skipped


def test_takeover_apply_write_calls_say_on_success(monkeypatch):
    """有落盘且注入 say ⇒ 必须回报"已覆盖"（`is not None` 写反会静默）。"""
    wt = _wt()

    class _Cell:
        Value = None

    class _Ws:
        def Cells(self, row, col):
            return _Cell()

    monkeypatch.setattr(wt, "_find_weather_sheet", lambda _ctx: ("天气", _Ws(), 3))
    said = []
    res = wt.apply_write(None, {"ok": True, "sheet": "天气", "row": 2,
                                "plan": [{"col": 1, "header": "气温", "value": "28"}]},
                         say=lambda m: said.append(m))
    assert res["written"] == 1 and said and "已由软件侧覆盖" in said[0]


# ============================================================================
# A-28 剩余边界：宏路径失败缓存不得挡住同一天重试
# ============================================================================

class _CacheSheet:
    """最小 ``_WeatherCache`` COM 替身；记录真实删除行号。"""

    def __init__(self, rows):
        self.rows = list(rows)
        self.deleted = []

    @property
    def UsedRange(self):
        return SimpleNamespace(Row=1, Rows=SimpleNamespace(Count=len(self.rows)))

    def Cells(self, _row, _col):
        return SimpleNamespace()

    def Range(self, _a, _b):
        return SimpleNamespace(Value2=tuple(tuple(r) for r in self.rows[1:]))

    def Rows(self, row):
        sheet = self

        class _Row:
            def Delete(self):
                sheet.deleted.append(row)

        return _Row()


class _CacheBook:
    def __init__(self, sheet=None):
        self.sheet = sheet

    def Worksheets(self, name):
        if name != "_WeatherCache" or self.sheet is None:
            raise KeyError(name)
        return self.sheet


def test_prune_failed_weather_cache_removes_only_target_failure():
    """目标日 NO_DATA 删除；OK、其它日期、坏 JSON 与形状不明条目保留。"""
    from monitor_tool.core.weather_cache import prune_failed_weather_cache

    target = "32.0,118.0|2026-08-09"
    rows = [
        ("缓存键", "结果(JSON)"),
        (target, json.dumps({"data": {"log": "NO_DATA"}})),
        (target, json.dumps({"data": {"log": "OK"}})),
        ("32.0,118.0|2026-08-10", json.dumps({"data": {"log": "NO_DATA"}})),
        (target, "{broken"),
        (target, json.dumps(["not", "an", "object"])),
        (target, json.dumps({"log": "NO_DATA"})),
        (target, json.dumps({"data": ["not", "an", "object"]})),
    ]
    sheet = _CacheSheet(rows)
    res = prune_failed_weather_cache(SimpleNamespace(wb=_CacheBook(sheet)),
                                     datetime.date(2026, 8, 9))
    assert res["removed"] == 1 and sheet.deleted == [2]
    assert res["scanned"] == 7 and res["target"] == "2026-08-09"
    assert any("JSON 损坏" in s for s in res["skipped"])
    assert any("不是 JSON 对象" in s for s in res["skipped"])
    assert sum("缺少 data 对象或形状不明" in s for s in res["skipped"]) == 2


def test_prune_failed_weather_cache_missing_sheet_is_explicit():
    """没有缓存表不抛异常，也不能被读成“已清理成功”。"""
    from monitor_tool.core.weather_cache import prune_failed_weather_cache

    res = prune_failed_weather_cache(SimpleNamespace(wb=_CacheBook()), "2026-08-09")
    assert res["attempted"] is True and res["removed"] == 0
    assert res["skipped"] and "_WeatherCache" in res["skipped"][0]


def test_prune_failed_weather_cache_uses_safe_op_for_every_com_call():
    """生产侧每段 COM 都必须经过同一个超时护栏。"""
    from monitor_tool.core.weather_cache import prune_failed_weather_cache

    target = "32.0,118.0|2026-08-09"
    sheet = _CacheSheet([
        ("缓存键", "结果(JSON)"),
        (target, json.dumps({"data": {"log": "NO_DATA"}})),
    ])
    calls = []

    def safe_op(fn, **_kwargs):
        calls.append(fn)
        return fn()

    res = prune_failed_weather_cache(SimpleNamespace(wb=_CacheBook(sheet)),
                                     "2026-08-09", safe_op=safe_op)
    assert res["removed"] == 1 and len(calls) >= 4
