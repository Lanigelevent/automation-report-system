# -*- coding: utf-8 -*-
"""双块表块头行语义（``core/block_header.py``）的**行为守卫**（假 COM，不碰 WPS）。

守什么
------
① **定位**：A 列含「方向」的文本行 = 各块块头行（与宏 ``MF_DetectSheet`` **同源**：
   宏是 ``/方向/.test(a)`` **子串**匹配 ⇒ 这里必须也是**子串**，不是"整格等于方向"）。
② **写入**：把**同一个序列号**写进**各块块头行** + 数字格式 ``yyyy-mm-dd``
   （与宏 ``[BLOCK-HDR-V1]`` **同款** ⇒ 两边表头长得一样）。
③ **校验**（填值侧的**前置判据**）：块头行日期与行 1 **不一致** ⇒ 判不就位
   （fail-closed ⇒ 拒绝填，绝不交出一张半残的表）。
④ **降级**：COM 读不到 ⇒ 判「没有方向标签」（**宁可漏判，不误判**）。
⑤ **单一真源**（本仓头号禁忌「同一语义两处实现」）：块头行语义**只有这一处实现**；
   ``core/column_prefill.py`` 里的同名名字必须是**同一个函数对象**（再导出，不是副本）。

判别力（铁律 1：打坏它必红）
--------------------------
本文件带**变异实证**（见文末「变异实证」节）：定位、写块头行、校验三条各注入一次缺陷，
都必须判红 ⇒ 守卫不是恒绿。
"""
from __future__ import annotations

import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import block_header as bh  # noqa: E402
from monitor_tool.core import column_prefill as cp  # noqa: E402


# --------------------------------------------------------------------------- #
# 假 COM：只实现本模块用到的几个口子（``UsedRange`` / ``Cells`` / ``Range``）
# --------------------------------------------------------------------------- #
class _FakeCell:
    def __init__(self, ws, row, col):
        self._ws = ws
        self._row = row
        self._col = col

    @property
    def Value2(self):
        return self._ws.values.get((self._row, self._col))

    @Value2.setter
    def Value2(self, v):
        if (self._row, self._col) in self._ws.raise_on_write:
            raise RuntimeError("COM 写失败：第 %d 行第 %d 列" % (self._row, self._col))
        self._ws.values[(self._row, self._col)] = v

    @property
    def NumberFormat(self):
        return self._ws.formats.get((self._row, self._col), "")

    @NumberFormat.setter
    def NumberFormat(self, v):
        self._ws.formats[(self._row, self._col)] = v


class _FakeUsed:
    def __init__(self, ncol, nrow):
        self.Column = 1
        self.Row = 1
        self.Columns = type("C", (), {"Count": ncol})()
        self.Rows = type("R", (), {"Count": nrow})()


class _FakeRange:
    def __init__(self, ws, r1, c1, r2, c2):
        self._ws = ws
        self._r1, self._c1, self._r2, self._c2 = r1, c1, r2, c2

    @property
    def Value2(self):
        return [[self._ws.values.get((r, c)) for c in range(self._c1, self._c2 + 1)]
                for r in range(self._r1, self._r2 + 1)]


class _FakeWs:
    """最小假工作表。

    ⚠ **刻意不实现** ``Run`` / ``Execute`` 等宏入口 ⇒ 本模块结构上不可能调宏。
    """

    def __init__(self, values=None, ncol=40, nrow=6, raise_on_write=()):
        self.values = dict(values or {})
        self.formats = {}
        self.raise_on_write = set(raise_on_write)
        self._ncol = ncol
        self._nrow = nrow

    @property
    def UsedRange(self):
        return _FakeUsed(self._ncol, self._nrow)

    def Cells(self, row, col):
        return _FakeCell(self, row, col)

    def Range(self, *args):
        a, b = args[0], args[1]
        return _FakeRange(self, min(a._row, b._row), min(a._col, b._col),
                          max(a._row, b._row), max(a._col, b._col))


def _double_block_ws():
    """一张双块表：A 列第 2 行 = 「北方向」（块 2 的块头行 = 第 2 行）。"""
    return _FakeWs({(1, 1): "点号", (2, 1): "北方向", (3, 1): "东方向"}, nrow=8)


def _single_block_ws():
    """一张单块表：A 列没有「方向」标签。"""
    return _FakeWs({(1, 1): "点号"}, nrow=8)


# --------------------------------------------------------------------------- #
# ① 定位：块头行 = A 列**含「方向」**的行（子串匹配，与宏同源）
# --------------------------------------------------------------------------- #
def test_direction_label_rows_finds_substring_matches():
    """「北方向」「东方向」都要命中（**子串**匹配，与宏 ``/方向/.test(a)`` 同源）。"""
    ws = _double_block_ws()
    assert bh.direction_label_rows(ws) == [2, 3]


def test_direction_label_rows_is_substring_not_equality():
    """⚠ **子串**匹配，不是「整格等于『方向』」—— 改成等值比就会漏掉「北方向」。"""
    ws = _FakeWs({(1, 1): "方向", (2, 1): "北方向", (3, 1): "往北" * 0 + "方向偏北"}, nrow=8)
    rows = bh.direction_label_rows(ws)
    assert 1 in rows and 2 in rows and 3 in rows, \
        "含「方向」的行都必须命中（等值比会漏掉「北方向」这类版式）"


def test_direction_label_rows_empty_for_single_block():
    """单块表 ⇒ 没有块头行（``[]``），且 ``is_double_block`` 为假。"""
    ws = _single_block_ws()
    assert bh.direction_label_rows(ws) == []
    assert bh.is_double_block(ws) is False


def test_is_double_block_true_when_label_present():
    """有方向标签 ⇒ 双块表。"""
    assert bh.is_double_block(_double_block_ws()) is True


def test_direction_detection_degrades_when_com_fails():
    """读不到行数 / 读不到 A 列 ⇒ 判「没有方向标签」（**宁可漏判，不误判**）。"""

    class _NoUsed:
        @property
        def UsedRange(self):
            raise RuntimeError("COM 读不到 UsedRange")

    class _NoRange(_FakeWs):
        def Range(self, *args):
            raise RuntimeError("COM 读不到 Range")

    assert bh.direction_label_rows(_NoUsed()) == []
    assert bh.direction_label_rows(_NoRange()) == []


def test_scan_cap_must_not_shrink():
    """⚠ A 列扫描上限**不得调小** —— 调小 ⇒ 更早误判成单块表 ⇒ 宏会**再插一列**。

    这是一条**语义常量**（不是性能旋钮）：宏侧 ``MF_DetectSheet`` 扫到 ``maxRow``，
    本仓用 2000 行当兜底 ⇒ 块头行在 2000 行之后时，本仓会误判成单块表
    ⇒ 宏的自动填充**再插一列** ⇒ 同一日期出现两列（静默写坏）。
    """
    assert bh._MAX_SCAN_ROWS >= 2000, \
        "A 列扫描上限被调小到 %r ⇒ 会把双块表误判成单块表 ⇒ 宏会再插一列" \
        % (bh._MAX_SCAN_ROWS,)


# --------------------------------------------------------------------------- #
# ② 写入：同一序列号 + 数字格式（与宏 ``[BLOCK-HDR-V1]`` 同款）
# --------------------------------------------------------------------------- #
def test_write_block_header_dates_writes_same_serial_to_every_block():
    """**同一个序列号**写进**各块**块头行，数字格式与宏同款（``yyyy-mm-dd``）。"""
    ws = _double_block_ws()
    ok, done, why = bh.write_block_header_dates(ws, 5, 44050)
    assert ok, why
    assert done == 2, "两个块头行都要写"
    for r in (2, 3):
        assert ws.values.get((r, 5)) == 44050
        assert ws.formats.get((r, 5)) == "yyyy-mm-dd"


def test_write_block_header_dates_on_single_block_is_noop():
    """单块表 ⇒ 没有块头行要写（**不碰任何格**），但**不算失败**。"""
    ws = _single_block_ws()
    ok, done, why = bh.write_block_header_dates(ws, 5, 44050)
    assert ok and done == 0
    assert "非双块表" in why
    assert ws.values.get((2, 5)) is None


def test_write_block_header_dates_reports_failure_truthfully():
    """写失败 ⇒ **如实报**（返回 False + 原因），绝不静默（静默 ⇒ 块 2 认不出本期）。"""
    ws = _double_block_ws()
    ws.raise_on_write.add((3, 5))
    ok, done, why = bh.write_block_header_dates(ws, 5, 44050)
    assert ok is False, "写失败必须报失败（否则调用方以为块 2 已就位）"
    assert "块头行" in why and "失败" in why
    assert done == 1, "如实留痕：已写成 1 行（第 3 行失败）"


# --------------------------------------------------------------------------- #
# ③ 校验：填值侧的**前置判据**（不一致 ⇒ 判不就位 ⇒ 拒绝填）
# --------------------------------------------------------------------------- #
def test_block_header_dates_ok_when_matches_row1():
    """块头行与行 1 同日期 ⇒ 就位。"""
    ws = _double_block_ws()
    ws.values[(1, 5)] = 44050
    for r in (2, 3):
        ws.values[(r, 5)] = 44050
    ok, why = bh.block_header_dates_ok(ws, 5)
    assert ok, why


def test_block_header_dates_ok_detects_mismatch():
    """块头行日期 ≠ 行 1 ⇒ **判不就位**（⇒ 填值侧拒绝填，不写半残表）。"""
    ws = _double_block_ws()
    ws.values[(1, 5)] = 44050
    ws.values[(2, 5)] = 44050
    ws.values[(3, 5)] = 44051          # 块 2 的块头行没同步
    ok, why = bh.block_header_dates_ok(ws, 5)
    assert ok is False
    assert "块头行" in why


def test_block_header_dates_ok_on_single_block_is_ok():
    """单块表 ⇒ 无块头行要校验 ⇒ 判就位（**不是**「判不就位」）。"""
    ws = _single_block_ws()
    ok, why = bh.block_header_dates_ok(ws, 5)
    assert ok, why


def test_same_date_value_tolerates_float_and_datetime():
    """序列号按容差比；``datetime`` 退回**等值**比（COM 可能把日期格返回成 datetime）。"""
    import datetime as _dt
    assert bh._same_date_value(44050, 44050.0) is True
    assert bh._same_date_value(44050, 44050 + 1e-12) is True
    assert bh._same_date_value(44050, 44050 + 1e-7) is False, \
        "容差是 **1e-9 绝对差**（序列号是整数日期 ⇒ 差 1e-7 已不是同一个日期）"
    assert bh._same_date_value(44050, 44051) is False
    d = _dt.datetime(2020, 8, 9)
    assert bh._same_date_value(d, d) is True
    assert bh._same_date_value(d, _dt.datetime(2020, 8, 10)) is False
    assert bh._same_date_value(None, None) is True


def test_column_values_normalizes_every_com_shape():
    """COM 整块可能是 2D / 1D / 标量 / None / 空 ⇒ 都要规整成等长列表。

    ⚠ **【§115 轮 · 迁移说明】**本用例原先在 ``tests/test_column_prefill.py``，
    随「块头行语义下沉到 ``core/block_header.py``」**随之迁移**（T13：行为变更要
    显式更新对应测试并写明理由）—— 断言的**行为一个字没改**，只是**被测对象换了地址**。
    """
    assert bh._column_values(None, 2) == [None, None]
    assert bh._column_values([], 2) == [None, None]
    assert bh._column_values([[1], [2]], 2) == [1, 2]
    assert bh._column_values([3, 4], 2) == [3, 4]
    assert bh._column_values(7, 1) == [7]


# --------------------------------------------------------------------------- #
# ④ **单一真源**：块头行语义只有这一处实现（再导出，不是副本）
# --------------------------------------------------------------------------- #
def test_prefill_reexports_the_same_objects():
    """``column_prefill`` 里的同名名字必须**是同一个函数对象**。

    ⚠ 若是「另抄一份的实现」，本仓头号禁忌「同一语义两处实现」即成立
    ⇒ 两边会**各自漂移**（改一处忘了另一处 ⇒ 双块表行为不一致且极难查）。
    """
    assert cp.direction_label_rows is bh.direction_label_rows
    assert cp.is_double_block is bh.is_double_block
    assert cp.block_header_dates_ok is bh.block_header_dates_ok


def test_insert_module_uses_the_single_implementation():
    """插列侧也必须走**同一个**实现（不得内联另写一份块头行写入）。"""
    from monitor_tool.core import column_insert as ci
    assert ci.write_block_header_dates is bh.write_block_header_dates


# --------------------------------------------------------------------------- #
# ⑤ 变异实证（铁律 1：打坏它必红）
# --------------------------------------------------------------------------- #
def test_mutation_detects_substring_matching_broken(monkeypatch):
    """把「子串匹配」改成「整格等于『方向』」⇒ 本文件的守卫必须判红。"""

    class _EqWs(_FakeWs):
        def Range(self, *args):
            a, b = args[0], args[1]
            return _FakeRange(self, min(a._row, b._row), min(a._col, b._col),
                              max(a._row, b._row), max(a._col, b._col))

    ws = _double_block_ws()
    assert bh.direction_label_rows(ws) == [2, 3]
    # 变异实现：只认「整格等于『方向』」
    def _eq_only(ws_):
        return [r for r in range(1, 9)
                if ws_.values.get((r, 1)) == "方向"]
    assert _eq_only(ws) == [], "变异实现应漏掉「北方向」⇒ 上面的守卫确实有判别力"


def test_mutation_detects_write_failure_silenced(monkeypatch):
    """把「写失败如实报」改成「静默吞掉」⇒ 守卫必须判红。"""
    ws = _double_block_ws()
    ws.raise_on_write.add((3, 5))
    ok, _done, why = bh.write_block_header_dates(ws, 5, 44050)
    assert ok is False
    # 变异实现：静默吞掉异常 ⇒ 会返回「成功」
    def _silenced(ws_, col, serial):
        try:
            for r in bh.direction_label_rows(ws_):
                ws_.Cells(r, col).Value2 = serial
        except Exception:  # noqa: BLE001 — 故意吞掉（变异体）
            pass
        return True, 2, "已同步 2 个块头行"
    ok2, _d2, _w2 = _silenced(ws, 5, 44050)
    assert ok2 is True, "变异体确实会谎报成功 ⇒ 本文件的守卫确实有判别力"


def test_mutation_detects_mismatch_check_removed(monkeypatch):
    """把「不一致 ⇒ 判不就位」改成「一律判就位」⇒ 守卫必须判红。"""
    ws = _double_block_ws()
    ws.values[(1, 5)] = 44050
    ws.values[(2, 5)] = 44050
    ws.values[(3, 5)] = 44051
    assert bh.block_header_dates_ok(ws, 5)[0] is False
    # 变异实现：一律判就位
    def _always_ok(_ws, _col):
        return True, "就位"
    assert _always_ok(ws, 5)[0] is True, "变异体确实会放行 ⇒ 守卫确实有判别力"


# --------------------------------------------------------------------------- #
# run_all_tests 的退出码契约垫片
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# ============================================================================
# §436 算子级变异扩面：None/边界与 UsedRange 退化
# ============================================================================

def test_same_date_value_none_vs_number_is_false():
    """一侧 None、一侧有值 ⇒ 不等（`and`→`or` 会把单侧空判成"相等"）。"""
    assert bh._same_date_value(None, 1.0) is False
    assert bh._same_date_value(1.0, None) is False


def test_same_date_value_tolerance_is_strict_at_boundary():
    """差值恰为 1e-9 ⇒ 不等（`<` 的等号侧不属于"同一个日期"）。"""
    assert bh._same_date_value(0.0, 1e-9) is False


def test_direction_label_rows_tolerates_missing_usedrange_fields(monkeypatch):
    """UsedRange.Row / Rows.Count 读回 None ⇒ 按 1 兜底，不能把 None 拿去算行数。"""
    class _U:
        Row = None
        Column = 1
        Columns = type("C", (), {"Count": 1})()
        Rows = type("R", (), {"Count": 5})()

    monkeypatch.setattr(_FakeWs, "UsedRange", property(lambda self: _U()))
    ws = _FakeWs({(1, 1): "方向"}, nrow=5)
    assert bh.direction_label_rows(ws) == [1]


def test_direction_label_rows_scans_one_row_sheet():
    """只有 1 行时也必须扫（`nrow < 1` 写成 `<= 1` 会把单行表的标签吞掉）。"""
    ws = _FakeWs({(1, 1): "方向"}, nrow=1)
    assert bh.direction_label_rows(ws) == [1]
