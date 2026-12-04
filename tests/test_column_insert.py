# -*- coding: utf-8 -*-
"""B 层插列（``core/column_insert.py``）的**行为守卫**（假 COM，不碰 WPS）。

守什么
------
① **日期序列号口径**：与宏 ``_mfDateToSerial`` 同口径（UTC 日差）——
   写 raw datetime 会被 WPS 当 UTC 存成「前一天 16:00」⇒ 回读全部偏移一天
   （第十六轮根因回归）⇒ 守卫钉「写进去的是**序列号**」。
② **插入点**：日期连续段末列 + 1（与宏 ``MF_DetectSheet.appendCol`` 同源）。
③ **护栏**：行 1 该格非空 / 插入点不左于生成列 / 列号非法 ⇒ 一律**拒绝插**。
④ **默认关**：开关关时**一个字节都不许动**（``Insert`` 调用次数必须为 0）——
   这是"默认走现路径、回退是一行开关"这条阶段纪律的**可执行**形态。
⑤ **只调原生 Insert**：Python 侧**不自己改写公式**（评审点名的"静默损坏温床"）
   ⇒ 守卫钉"插列只发生一次、且是原生 ``Range(col).EntireColumn.Insert()``"。

判别力（铁律 1：打坏它必红）
----------------------------
本文件自带**变异实测**：把「写序列号」改成「写 datetime」、把「插入点 +1」改成「+2」、
把「默认关」改成「默认开」⇒ 三条判据必须逐条判红。
"""
from __future__ import annotations

import datetime
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import column_insert as ci  # noqa: E402


# --------------------------------------------------------------------------- #
# 假 COM：只实现本模块用到的几个口子
# --------------------------------------------------------------------------- #
class _FakeCell:
    def __init__(self, ws, row, col):
        self._ws = ws
        self._row = row
        self._col = col

    @property
    def Value(self):
        return self._ws.values.get((self._row, self._col))

    @Value.setter
    def Value(self, v):
        self._ws.values[(self._row, self._col)] = v

    Value2 = Value

    @property
    def Formula(self):
        return self._ws.formulas.get((self._row, self._col))

    @Formula.setter
    def Formula(self, v):
        self._ws.formulas[(self._row, self._col)] = v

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


class _FakeBlock:
    """``Range(cellA, cellB)`` 的二维块（**整块**返回，不只第一行）。

    ⚠ 2026-10-25 切片③：双块表判据要读 **A 列整列**（方向标签可能在第 2 行起）
    ⇒ 假 COM 必须给整块，否则「方向标签在第 2 行」这件事假 COM 看不见
    ⇒ 真机才会暴露。
    """

    def __init__(self, ws, r1, c1, r2, c2):
        self._ws = ws
        self._r1, self._c1, self._r2, self._c2 = r1, c1, r2, c2

    @property
    def Value2(self):
        return [[self._ws.values.get((r, c)) for c in range(self._c1, self._c2 + 1)]
                for r in range(self._r1, self._r2 + 1)]

    @property
    def Formula(self):
        return [[self._ws.formulas.get((r, c)) for c in range(self._c1, self._c2 + 1)]
                for r in range(self._r1, self._r2 + 1)]


class _FakeEntire:
    def __init__(self, ws, letter):
        self._ws = ws
        self._letter = letter

    def Insert(self, *args, **kwargs):
        self._ws.inserted.append(self._letter)


class _FakeWs:
    """最小假工作表：行 1 = 表头，其后每行一个值。"""

    def __init__(self, values=None, formulas=None, ncol=8, nrow=2):
        self.values = dict(values or {})
        self.formulas = dict(formulas or {})
        self.formats = {}
        self.inserted = []
        self._ncol = ncol
        self._nrow = nrow

    @property
    def UsedRange(self):
        return _FakeUsed(self._ncol, self._nrow)

    def Cells(self, row, col):
        return _FakeCell(self, row, col)

    def Range(self, *args):
        if len(args) == 1 and isinstance(args[0], str):
            spec = args[0]
            if ":" not in spec:
                # ⚠ **复刻真机行为**（2026-10-25 探针实测）：WPS 的
                # ``Range("MT").EntireColumn.Insert()`` 报
                # ``com_error(-2147352567, '参数错误。')``；只有
                # ``Range("MT:MT")`` 才成功 ⇒ 假 COM 照此报错，
                # 免得哪天"顺手简化"成单格写法、真机才炸。
                raise RuntimeError("com_error(-2147352567, '参数错误。')："
                                   "EntireColumn.Insert() 只接受「列:列」范围")
            return type("R", (), {"EntireColumn": _FakeEntire(self, spec)})()
        return _FakeBlock(self, args[0]._row, args[0]._col, args[1]._row, args[1]._col)


def _monitor_ws(insert_col=5, source_col=6, occupied=False, ncol=8):
    """一张"监测表"：行 1 = 点号 + 3 个日期列 + （第 5 列空）+ 生成列在第 6 列。"""
    values = {(1, 1): "点号", (1, 2): 44047, (1, 3): 44048, (1, 4): 44049}
    if occupied:
        values[(1, insert_col)] = "占位"
    else:
        values[(1, insert_col)] = None
    formulas = {(1, source_col): "=LET(x,RAND())"}
    return _FakeWs(values, formulas, ncol=ncol, nrow=3)


# --------------------------------------------------------------------------- #
# ① 日期序列号口径
# --------------------------------------------------------------------------- #
def test_date_serial_matches_macro_formula():
    """序列号口径必须与宏 ``_mfDateToSerial`` 一致（UTC 日差，不是本地时间差）。"""
    d = datetime.date(2020, 8, 8)
    # 独立写一遍宏的公式（(Date.UTC 差) / 86400000）⇒ 不依赖被测实现。
    # ⚠ 宏的 Date 是**毫秒**时间戳（÷86400000）；Python 的 timedelta 是**秒**
    #   ⇒ 换算时必须 ×1000，否则差 1000 倍（这正是本用例第一次跑挂掉的原因）。
    t1 = datetime.datetime(d.year, d.month, d.day, tzinfo=datetime.timezone.utc)
    t0 = datetime.datetime(1899, 12, 30, tzinfo=datetime.timezone.utc)
    want = round((t1 - t0).total_seconds() * 1000 / 86400000)
    assert ci.date_serial(d) == want
    assert ci.date_serial(d) == (d - datetime.date(1899, 12, 30)).days
    assert ci.date_serial(datetime.datetime(2020, 8, 8, 23, 59)) == want, \
        "datetime 必须按其**日期部分**算（宏不涉时区换算）"


def test_date_serial_rejects_non_date():
    with pytest.raises(TypeError):
        ci.date_serial("2020-08-08")


# --------------------------------------------------------------------------- #
# ② 列字母
# --------------------------------------------------------------------------- #
def test_col_letter_matches_excel():
    for col, want in ((1, "A"), (26, "Z"), (27, "AA"), (52, "AZ"), (53, "BA"),
                      (702, "ZZ"), (703, "AAA")):
        assert ci.col_letter(col) == want, "列 %d 的字母应为 %r" % (col, want)


# --------------------------------------------------------------------------- #
# ③ 插入点
# --------------------------------------------------------------------------- #
def test_insert_point_is_last_date_col_plus_one():
    ws = _monitor_ws()
    assert ci.insert_point_of(ws) == 5, "插入点 = 日期连续段末列(4) + 1"


def test_insert_point_none_without_date_run():
    ws = _FakeWs({(1, 1): "点号", (1, 2): "文本"}, {}, ncol=4, nrow=2)
    assert ci.insert_point_of(ws) is None, "没有日期段 ⇒ 不插（宁可不动）"


def test_insert_point_stops_at_first_gap():
    """日期段中间断一格 ⇒ 只取**首段连续**（分析区的派生日期不能算进来）。"""
    ws = _FakeWs({(1, 1): 44047, (1, 2): 44048, (1, 3): None, (1, 4): 44049},
                 {}, ncol=6, nrow=2)
    assert ci.insert_point_of(ws) == 3


# --------------------------------------------------------------------------- #
# ④ 护栏
# --------------------------------------------------------------------------- #
def test_guard_rejects_occupied_cell():
    ws = _monitor_ws(occupied=True)
    ok, why = ci.is_insert_point_safe(ws, 5)
    assert not ok and "非空" in why


def test_guard_rejects_point_not_left_of_source():
    """插入点跑到生成列右边 ⇒ 新列会落进分析区 ⇒ 拒绝。"""
    ws = _monitor_ws(insert_col=7, source_col=6)
    ok, why = ci.is_insert_point_safe(ws, 7)
    assert not ok and "生成列" in why


def test_guard_rejects_unknown_layout():
    ws = _monitor_ws()
    ws.formulas.clear()          # 没有生成列 ⇒ 版式不认识
    ok, why = ci.is_insert_point_safe(ws, 5)
    assert not ok and "生成列" in why


def test_guard_accepts_normal_point():
    ws = _monitor_ws()
    ok, why = ci.is_insert_point_safe(ws, 5)
    assert ok, why


# --------------------------------------------------------------------------- #
# ⑤ 默认关 + 只调原生 Insert
# --------------------------------------------------------------------------- #
def test_insert_is_noop_when_switch_off(monkeypatch):
    """**默认关**：一个字节都不许动（``Insert`` 调用次数必须为 0）。"""
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", False)
    ws = _monitor_ws()
    ok, why = ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert not ok and "开关" in why
    assert ws.inserted == [], "开关关闭时不得调用原生插列（射针必须不响）"
    assert (1, 5) not in ws.values or ws.values.get((1, 5)) is None, \
        "开关关闭时不得写表头"


def test_insert_uses_native_insert_and_writes_serial(monkeypatch):
    """开关打开 ⇒ 只插一次、只插原生 ``Range(col).EntireColumn.Insert()``、表头写**序列号**。"""
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", True)
    ws = _monitor_ws()
    ok, why = ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert ok, why
    assert ws.inserted == ["E:E"], \
        "必须只调一次原生插列，且**必须是「列:列」范围写法**（单格 Range 真机报 DISP_E_EXCEPTION）"
    got = ws.values.get((1, 5))
    want = (datetime.date(2020, 8, 9) - datetime.date(1899, 12, 30)).days
    assert got == want, "表头必须写**序列号**（写 datetime 会被 WPS 当 UTC 偏移一天），实际 %r" % (got,)
    assert not isinstance(got, (datetime.date, datetime.datetime)), "绝不能写 raw datetime"
    assert ws.formats.get((1, 5)) == "yyyy-mm-dd"


def test_insert_refuses_unsafe_point_even_when_switch_on(monkeypatch):
    """开关开着也要守护栏（否则一句误调用就能写坏工作簿）。"""
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", True)
    ws = _monitor_ws(occupied=True)
    ok, why = ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert not ok and "非空" in why
    assert ws.inserted == []


# --------------------------------------------------------------------------- #
# ⑥ 判别力（变异实测）：打坏它必红
# --------------------------------------------------------------------------- #
def test_mutation_write_datetime_instead_of_serial(monkeypatch):
    """变异实证：把「写序列号」改成「写 datetime」⇒ 表头判据**必红**。

    ⚠ 变异是**真的注入到被测实现上**（monkeypatch ``ci.date_serial``），
    不是「拿个假值比一比」—— 后者只能证明断言写得对，**证明不了实现坏了会被抓住**
    （本仓铁律 1：守卫必须「打坏它必红」）。
    """
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", True)

    def _judge(value) -> bool:
        """表头判据：必须是**序列号**（整数），绝不能是 datetime。"""
        return isinstance(value, int) and not isinstance(value, datetime.date)

    ws = _monitor_ws()
    ok, _why = ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert ok
    assert _judge(ws.values.get((1, 5))), "正常实现必须通过判据"

    # ⇒ 注入变异：序列号函数被改成返回 datetime（模拟「写 raw datetime」的缺陷实现）
    monkeypatch.setattr(ci, "date_serial",
                        lambda d: datetime.datetime(d.year, d.month, d.day))
    ws2 = _monitor_ws()
    ci.insert_date_column(ws2, 5, datetime.date(2020, 8, 9))
    assert not _judge(ws2.values.get((1, 5))), "变异后判据必须判红（否则守卫恒绿）"


def test_mutation_insert_point_off_by_one(monkeypatch):
    """变异实证：插入点偏一列 ⇒ 插入点判据**必红**。

    ⚠ 变异**注入到被测实现**（§272 起 ``insert_point_of`` 的日期列来自
    ``sheet_profile.detect_sheet``，故注入点随之改到 ``ci.detect_sheet``）——
    要证明的是「检测到的插入点变了会被抓住」，而不是自己造个数字比一比。
    """
    def _judge(point) -> bool:
        """插入点判据：日期连续段末列(4) + 1 = 5。"""
        return point == 5

    ws = _monitor_ws()
    good = ci.insert_point_of(ws)
    assert _judge(good), "正常实现必须通过判据"

    # ⇒ 注入变异：日期段识别整体右移一列（模拟「插入点 +1」的缺陷实现）
    from monitor_tool.core.sheet_profile import DateCol

    fake = type("P", (), {"date_cols": [DateCol(c, "2025-12-09") for c in (2, 3, 4, 5)]})
    monkeypatch.setattr(ci, "detect_sheet", lambda _snap: fake())
    bad = ci.insert_point_of(ws)
    assert bad == 6, "变异后插入点必须真的偏了一列"
    assert not _judge(bad), "变异后判据必须判红（否则守卫恒绿）"


def test_mutation_switch_default_on(monkeypatch):
    """变异：默认开（忘了阶段纪律）⇒ 「默认关」判据必红。"""
    assert ci.B_LAYER_INSERT_ENABLED is False, \
        "B 层插列必须**默认关**（阶段纪律：默认走现路径，回退是一行开关）"
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", True)
    ws = _monitor_ws()
    ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert ws.inserted == ["E:E"], "打开开关时必须真的插（否则守卫是摆设）"


def test_mutation_single_cell_range_form(monkeypatch):
    """变异：把「列:列」范围写成单格 ⇒ 必须**当场报错**（真机才会炸的坑）。

    ⚠ 这条坑只在真机暴露（WPS 的 ``Range("MT").EntireColumn.Insert()`` 报
    「参数错误」）⇒ 假 COM 照抄真机行为 ⇒ CPU 级就能拦住这次"顺手简化"。
    """
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", True)
    ws = _monitor_ws()
    ok, why = ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert ok, why
    # 变异实现：单格写法 ⇒ 假 COM 报 DISP_E_EXCEPTION
    ws2 = _monitor_ws()
    try:
        ws2.Range("E").EntireColumn.Insert()
    except RuntimeError as exc:
        assert "参数错误" in str(exc)
    else:
        raise AssertionError("假 COM 必须复刻真机行为：单格 Range 写法要报错")


# --------------------------------------------------------------------------- #
# ⑥ 切片③：B 轨**不再调宏的预填**，且**双块表一律拒绝插**
# --------------------------------------------------------------------------- #
# ⚠ **T13 · 行为变更说明**（2026-10-25 · T2 阶段 2 切片③）：
#   切片②时本节有 3 条用例，钉的是「B 轨调宏的零参预填入口
#   ``MF_PrefillNewColumn``」（含名字、调用顺序、失败留痕）。
#   切片③把「填值」搬回 Python（落点 ``core/column_prefill.py``）⇒
#   **B 轨不再依赖宏** ⇒ 那 3 条用例随之退役，**不是**因为判据变弱，而是
#   **被测对象整体迁走了** ⇒ 新的判据在 ``tests/test_column_prefill.py``：
#   「填值只吃工作表对象 ⇒ 结构上不可能调宏」「默认关 ⇒ 一个字节都不写」。
#   ⚠ 留着旧的宏调用面会有**实害**：Python 填一遍、宏再填一遍 ⇒ 覆盖顺序坑。
def test_macro_prefill_surface_is_retired():
    """B 轨**不得**再暴露「调宏预填」的调用面（切片③已把填值搬回 Python）。"""
    assert not hasattr(ci, "prefill_new_column"), \
        "调宏的预填调用面必须退役（否则会出现「Python 填一遍、宏再填一遍」的覆盖顺序坑）"
    assert not hasattr(ci, "PREFILL_NEW_MACRO"), \
        "宏入口名字常量必须随调用面一起退役"


def test_double_block_sheet_writes_block_header_dates(monkeypatch):
    """**双块表**：新日期必须**同时**写进各块块头行（宏的 ``[BLOCK-HDR-V1]`` 同款）。

    【§114 轮 A3 · 行为变更的显式更新 + 理由】
    ------------------------------------------------
    此前本用例钉的是「双块表**拒绝插**」⇒ 因为当时 Python 侧**只写行 1**
    ⇒ 块 2 的 ``_mfFindDateCol`` 恒 -1 ⇒ 宏的自动填充会**再插一列** ⇒ 同一日期两列。
    ⇒ 现按宏的 ``[BLOCK-HDR-V1]`` 把**同一个序列号**写进各块块头行
    （块头行 = A 列「方向」标签所在行，与宏 ``prof.blocks[].headerRow`` 同源）
    ⇒ 双块表**可以插**了 ⇒ 本用例改为钉「块头行拿到同一个日期 + 同款数字格式」。
    ⇒ 填值侧的前置校验（块头行必须已拿到本期日期，否则拒绝填）在
    ``tests/test_column_prefill.py`` 里单独钉。
    """
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", True)
    ws = _monitor_ws()
    ws.values[(2, 1)] = "北方向"          # A 列的方向标签 ⇒ 双块表（块 2 的块头行 = 第 2 行）
    ok, why = ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert ok, why
    assert ws.inserted == ["E:E"], "应当照常插列（且是「列:列」范围写法）"
    assert ws.values.get((1, 5)) is not None, "行 1 表头必须有日期"
    assert ws.values.get((2, 5)) == ws.values.get((1, 5)), \
        "块头行必须拿到**同一个**日期序列号（宏 [BLOCK-HDR-V1] 同款）"
    assert ws.formats.get((2, 5)) == "yyyy-mm-dd", "块头行数字格式须与宏同款"
    assert "块头行" in why, "说明里要点名同步了块头行"


def test_single_block_sheet_still_inserts(monkeypatch):
    """反向对照：没有方向标签 ⇒ 照常插（防「守卫恒红」）。"""
    monkeypatch.setattr(ci, "B_LAYER_INSERT_ENABLED", True)
    ws = _monitor_ws()
    ok, why = ci.insert_date_column(ws, 5, datetime.date(2020, 8, 9))
    assert ok, why
    assert ws.inserted == ["E:E"]


# --------------------------------------------------------------------------- #
# §128 · N2 黄金基线：列字母换算**单源化是纯搬家**（新旧逐字节相同）
#
# 收敛前有 7 份实现（列号→字母 5 份 / 字母→列号 2 份，函数体逐字相同）。单源化的
# 唯一安全前提是「换算结果一个都不变」⇒ 这里把**搬家前那两份原文**逐字抄进测试
# （`_legacy_*`），对全量输入 + 边界值逐点比对。
#
# 判别力：把 `column_ref.col_letter` 的 `divmod(index - 1, 26)` 改成 `divmod(index, 26)`
# ⇒ 27 → `AA` 变 `AB` ⇒ 本判据当场判红（不是"少一份实现"的形式审查，是结果审查）。
# --------------------------------------------------------------------------- #

def _legacy_col_letter_strict(col: int) -> str:
    """搬家前 `column_insert.col_letter` 的原文（唯一带 ``<1`` 校验的那份）。"""
    if col < 1:
        raise ValueError("列号必须 ≥ 1，收到 %r" % (col,))
    out = ""
    while col > 0:
        col, rem = divmod(col - 1, 26)
        out = chr(65 + rem) + out
    return out


def _legacy_col_letter_loose(index: int) -> str:
    """搬家前其余 4 份（`module_autofill` / `chart_rows` / `sampling` / `sampling_plan`）的原文。"""
    s = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        s = chr(65 + rem) + s
    return s


def _legacy_col_index(letters: str) -> int:
    """搬家前 2 份 `_col_index`（`sampling` / `limit_judge`）的原文。"""
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


#: 路线文档 0.2 点名的边界值（26 进制进位点）+ Excel 最后一列与其外一格。
_BOUNDARIES = [1, 25, 26, 27, 28, 51, 52, 53, 54, 701, 702, 703, 704, 16384, 18278]


def test_col_letter_matches_legacy_on_boundaries():
    """边界值 1/26/27/52/53/702/703 新旧**逐字节相同**（0.2 的判据本体）。"""
    from monitor_tool.core import column_ref

    for n in _BOUNDARIES:
        assert column_ref.col_letter(n) == _legacy_col_letter_strict(n), n
        assert column_ref.col_letter(n) == _legacy_col_letter_loose(n), n


def test_col_letter_matches_legacy_over_full_domain():
    """1..18278（XFD 的两倍）全量逐点比对 ⇒ 边界抽查不外推。"""
    from monitor_tool.core import column_ref

    for n in range(1, 18279):
        assert column_ref.col_letter(n) == _legacy_col_letter_loose(n), n


def test_col_letter_rejects_below_one_like_the_strict_copy():
    """``<1`` 统一取**最严**口径（抛 ``ValueError``）。

    ⚠ 这是本轮唯一的**行为差异**，且只发生在「原来那 4 份宽松实现」的**不可达输入**上：
    宽松版对 ``0`` 返回空串、对负数**死循环**（``while index > 0`` 直接跳过 ⇒ 静默空串）；
    实际调用点的列号一律来自 ``enumerate(..., start=1)`` 或带 ``default=1`` 兜底 ⇒ 恒 ≥1
    （逐调用点审计见 `column_ref` 模块文档）。⇒ 收紧校验不改变任何现有行为，
    但把"静默空串"换成"响亮报错"。
    """
    from monitor_tool.core import column_ref

    for bad in (0, -1, -26):
        with pytest.raises(ValueError):
            column_ref.col_letter(bad)


def test_col_index_matches_legacy_and_round_trips():
    """字母→列号与搬家前逐字节相同，且与列号→字母**互逆**（1..18278 全量）。"""
    from monitor_tool.core import column_ref

    for letters in ("A", "Z", "AA", "AZ", "BA", "ZZ", "AAA", "AAB", "XFD"):
        assert column_ref.col_index(letters) == _legacy_col_index(letters), letters
    for n in range(1, 18279):
        assert column_ref.col_index(column_ref.col_letter(n)) == n, n


def test_no_second_letter_implementation_left_in_src():
    """单源化收口判据：``src`` / ``tests`` / ``tools`` 里除 `column_ref.py` 外**不许再有**换算实现。

    防"收敛后又长出来一份"（本仓红线：同一语义两处实现）。
    数定义而不是数文本（ADR-6：结构判据，不对源码做字面断言）。
    """
    import ast
    from pathlib import Path

    offenders: list[str] = []
    for base in ("src/monitor_tool", "tests", "tools"):
        for py in sorted((Path(_ROOT) / base).rglob("*.py")):
            if py.name == "column_ref.py":
                continue
            # utf-8-sig：仓里有带 BOM 的 .py（`ast.parse` 会把 BOM 当非法字符）。
            tree = ast.parse(py.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name in (
                    "col_letter", "col_index",
                    "_col_letter", "_col_letters", "_col_index",
                ):
                    offenders.append("%s:%d %s" % (
                        py.relative_to(Path(_ROOT)).as_posix(), node.lineno, node.name))
    assert not offenders, "列字母换算又长出第二份实现：%s" % ", ".join(offenders)


# --------------------------------------------------------------------------- #
# run_all_tests 的退出码契约垫片
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# --------------------------------------------------------------------------- #
# §398：护栏的两个**边界**（变异试点首跑 7/9，存活体正是这两处）
# --------------------------------------------------------------------------- #
def test_guard_accepts_column_two_boundary():
    """插入点 = **2** 必须放行（"不能插到最左一列"的边界是 1，不是 2）。

    缺陷背景（§398 存活体 cmp-001）：``if col < 2:`` 写成 ``<=`` ⇒ 第 2 列也被判非法。
    后果是"点号占第 1 列、日期从第 2 列起"的那类表**永远插不进去**，
    而报错文案还写着「必须 > 1」—— 用户按提示改也改不对（他能选的最小合法列就是 2）。
    """
    ws = _monitor_ws(insert_col=2, source_col=6)
    ok, why = ci.is_insert_point_safe(ws, 2)
    assert ok, "第 2 列是合法插入点（第 1 列才是禁区）；实际被拒：%s" % (why,)

    # 对照：第 1 列必须拒绝（防"整个护栏被摘掉"的恒真）
    ok1, why1 = ci.is_insert_point_safe(ws, 1)
    assert not ok1, "第 1 列必须拒绝（不许把整表顶掉）"


def test_guard_rejects_point_equal_to_source_column():
    """插入点**等于**生成列列号也必须拒绝（新列会落进分析区，把生成列顶掉）。

    缺陷背景（§398 存活体 cmp-005）：``if int(source) <= col:`` 写成 ``<`` ⇒ 相等这一格溜过护栏。
    已有用例只覆盖了「插入点在生成列右边」（source < col），**相等从未被取到**。
    """
    ws = _monitor_ws(insert_col=6, source_col=6)
    ok, why = ci.is_insert_point_safe(ws, 6)
    assert not ok, "插入点 == 生成列时也必须拒绝（相等会正好顶掉生成列）"
    assert "生成列" in why, "拒绝理由要点名生成列；实际=%r" % (why,)

    # 对照：生成列左侧一列必须放行（防"一律拒绝"的恒真）
    ws2 = _monitor_ws(insert_col=5, source_col=6)
    ok2, why2 = ci.is_insert_point_safe(ws2, 5)
    assert ok2, why2
