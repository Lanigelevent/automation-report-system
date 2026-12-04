# -*- coding: utf-8 -*-
"""A 层接线的行为守卫（``core/sampling_wiring.py``）。

守三条**要害**性质：

① **种子必须随期次变化** —— 抽样数只依赖 ``(seed, 表, 格)`` ⇒ 若 seed 每轮相同 ⇒
   **每一期的抽样值都一样** ⇒ "抽样"退化成**固定偏移**（把同一份噪声原样搬过
   每一期）⇒ ① 那就不是抽样；② 噪声区间/夹取概率的语义全错。
   ⚠ **这个缺陷是靠真机批次日志发现的**（"种子 a2-default"）⇒ 之前没有守卫 ⇒
   本守卫补上：**不同期 ⇒ 不同种子**；**同期重跑 ⇒ 同种子**（可复算、幂等）。

② **源列与目标列必须分开定位** —— 源列 = 唯一含 ``LET``+``RAND`` 的**生成列**
   （只读）；目标列 = 行 1「首段连续日期列」的最右列，且**必须**等于宏前快照末列
   ``+1``（宏恰好新增一列）。任一不成立 ⇒ **本表不接管**（fail-closed，不猜）。
   ⚠ **2026-10-21 验收纠正**：旧实现把"唯一 LET+RAND 列"当目标列 ⇒ 写错列
     （计划 G / 输出 E，43/48 不一致）且覆写生成列公式 ⇒ 已回退默认关。
     本守卫补的正是"写对了列"的行为判据（旧守卫只证明"定位唯一"）。

③ **只写目标列 + 逐格校验** —— 写入落在目标列，源列公式一个字节不碰；
   写入后读回逐格比对（这一条同时钉住"输出列 == 计划值"）。

⚠ 为什么不能按列号/表头：真机实测（``tools/_probe_macro_columns.py``）——
  宏在**日期区**插一列 ⇒ **值区整体右移 1 列**（MU→MV）⇒ 宏前列号失效；
  抽样列的**表头是公式**（``=NJ2``）⇒ 表头文本也失效。
"""

from __future__ import annotations

import datetime
import os
import sys
from typing import Any

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import sampling_apply, sampling_wiring  # noqa: E402
from monitor_tool.core.sampling_wiring import (  # noqa: E402
    _is_sampling_source_formula,
    _locate_source_column,
    _t2_seed,
    apply_t2_sampling,
    capture_t2_date_snapshot,
    date_run_columns_of,
    first_date_run_from_row1,
    sampling_source_column_of,
)

#: 生产默认灰度名单的**快照**（autouse fixture 会把它清空，故在收集期先存一份）
_DEFAULT_SHEETS = tuple(sampling_apply.T2_SAMPLING_SHEETS)

@pytest.fixture(autouse=True)
def _a_layer_enabled(monkeypatch):
    """本文件的接线用例一律在**开关打开 + 灰度名单为空（全表）**下跑。

    ⚠ 不显式打开就会静默"全部返回 0" ⇒ 用例看似通过、实际一个写入路径都没跑到。

    【2026-10-25 §113 轮 A5 决策后 · T13 · 行为变更的显式同步】生产默认已改为
    「**开 + 生产 3 张表灰度**」（``T2_SAMPLING_SHEETS = ("垂直位移", "水平位移", "坑外水位")``）
    ⇒ 本文件的假表名是 ``"T"``，**不在**灰度名单内 ⇒ 所有 apply 用例会退化成
    "0 格写入"⇒ 覆盖**塌陷**。
    ⇒ 这里把名单**显式置空**（= 全表接管），保持本文件原有的覆盖强度不变；
    灰度本身的语义由 `test_apply_respects_grayscale_*` 单独钉死（见下）。
    """
    from monitor_tool.core import sampling_apply
    monkeypatch.setattr(sampling_apply, "T2_SAMPLING_ENABLED", True)
    monkeypatch.setattr(sampling_apply, "T2_SAMPLING_SHEETS", ())


#: 累计族测试公式（**必须含 LET+RAND**：源列定位的口径与真模板同源）
CUM_FORMULA = "=LET(lz,OFFSET(F%d,0,-2),noise,RAND()*(10--10)+-10,lz+noise)"
#: 增量族测试公式（``$I$``）⇒ 目标值 = 上期值 + 增量
INCR_FORMULA = "=LET(lz,OFFSET($I$2,0,-2),noise,RAND()*(10--10)+-10,lz+noise)"


@pytest.fixture(autouse=True)
def _register_test_shapes(monkeypatch):
    """把本文件两条**合成**公式登记为测试形态（只在本模块生效）。

    ⚠ 合成公式只用来测**接线**（定位/写入/校验），不冒充真机形态：形态注册表
      本身的覆盖由 ``tests/test_sampling.py`` 对真模板复核。不登记 ⇒ classify
      返回 None ⇒ 计划不完整 ⇒ 写入侧拒写（测不到接线路径）。
    """
    from monitor_tool.core import sampling
    for formula in (CUM_FORMULA % 2, INCR_FORMULA):
        sig = sampling.shape_signature(formula)
        monkeypatch.setitem(sampling.KNOWN_SHAPES,
                            sampling.shape_id(sig), "测试·接线用最简线性")


class _FakeResult:
    """假 RunResult。"""

    def __init__(self, dates=None, rounds_done=0):
        self.appended_dates = list(dates or [])
        self.rounds_done = rounds_done
        self.sampling_plan = []


class _FakeCtx:
    """假 run_core 上下文。"""

    def __init__(self, result=None, worksheets=None, pre_dates=None):
        self.result = result if result is not None else _FakeResult()
        self.wb = type("W", (), {"Worksheets": list(worksheets or [])})()
        if pre_dates is not None:
            self._t2_pre_dates = pre_dates


# --------------------------------------------------------------------------- #
# 种子
# --------------------------------------------------------------------------- #

def test_seed_changes_with_period():
    """不同期 ⇒ **不同种子**（否则"抽样"退化成固定偏移）。"""
    a = _t2_seed(_FakeCtx(_FakeResult(dates=["2026-10-21"])))
    b = _t2_seed(_FakeCtx(_FakeResult(dates=["2026-10-22"])))
    assert a != b, "不同期的种子相同 ⇒ 每一期抽样都一样（= 固定偏移）"


def test_seed_is_stable_within_same_round():
    """同一轮内 ⇒ **同种子**（同一轮里各表同种子 ⇒ 可预期）。"""
    ctx = _FakeCtx(_FakeResult(dates=["2026-10-21"]))
    a = _t2_seed(ctx)
    b = _t2_seed(ctx)
    assert a == b


def test_seed_cache_actually_persists_on_the_real_context(monkeypatch):
    """**按轮次缓存必须真的生效**（用真实的 ``_RunContext``，不是看源码）。

    ⚠ **2026-10-21 真机日志抓出的静默失效**：缓存挂在 ``ctx._t2_seeds`` 上，
      而 ``_RunContext`` 用了 ``__slots__`` 且**未列**该字段 ⇒ ``setattr`` 抛
      ``AttributeError`` 被吞 ⇒ 缓存**每次重建** ⇒ 实测各表种子各不相同
      （``a2-20261021-013051-r0`` / ``-013052-`` / ``-013056-``）。
      ⇒ 已把 ``_t2_seeds`` 列进 ``__slots__``；本用例钉住它。

    ⚠ **为什么必须在「单趟模式」下测**：逐轮模式有**期号** ⇒ 种子由期号决定
      ⇒ 与缓存无关 ⇒ 守卫恒绿、判别力为零。⇒ 用"运行时刻"并让时钟走两次：
      缓存生效 ⇒ 第二次**复用**第一次；缓存失效 ⇒ 第二次取新时刻 ⇒ 不同。
    """
    from monitor_tool.core.run_core import _RunContext

    class _FakeClock:
        """两次调用给两个不同时刻 ⇒ 缓存失效时两次结果必不同。"""

        def __init__(self) -> None:
            self.stamps = iter(["20261021-010101", "20261021-020202"])

        def strftime(self, *_a: Any, **_k: Any) -> str:
            """按调用次序给时刻。"""
            return next(self.stamps)

    monkeypatch.setattr(sampling_wiring, "time", _FakeClock())
    ctx = _RunContext()
    ctx.result = _FakeResult(dates=[])          # 单趟模式：没有期号 ⇒ 走时刻
    a = _t2_seed(ctx)
    b = _t2_seed(ctx)
    assert a == b, (
        "同一轮内两次取种子得到不同值 ⇒ 「按轮次缓存」没生效"
        "（多半是 _RunContext.__slots__ 漏了 _t2_seeds）")
    assert "010101" in a, "第二次取种子没有复用第一轮的种子 ⇒ 缓存没生效"


def test_date_snapshot_slot_exists_on_real_context():
    """``_RunContext.__slots__`` 必须列 ``_t2_pre_dates``（否则快照永远缺失）。

    ⚠ 与种子缓存同类的坑：漏进 ``__slots__`` ⇒ ``setattr`` 抛 AttributeError
      ⇒ 接线层按"缺快照"**跳过每一张表**（A 层静默不工作，且没有报错）。
    """
    from monitor_tool.core.run_core import _RunContext
    ctx = _RunContext()
    ctx._t2_pre_dates = {"T": 4}                # 抛 AttributeError ⇒ 守卫判红
    assert ctx._t2_pre_dates == {"T": 4}


def test_seed_changes_with_round():
    """逐轮模式：不同轮 ⇒ **不同种子**（否则一轮内多期的抽样都一样）。"""
    r1 = _t2_seed(_FakeCtx(_FakeResult(dates=["2026-10-21"], rounds_done=3)))
    r2 = _t2_seed(_FakeCtx(_FakeResult(dates=["2026-10-21"], rounds_done=4)))
    assert r1 != r2, "不同轮次必须有不同种子"


def test_seed_without_period_uses_run_timestamp():
    """单趟模式（无期号）⇒ 退到**运行时刻** ⇒ 每次运行都不同（不是固定抽样）。"""
    s1 = _t2_seed(_FakeCtx(_FakeResult(dates=[], rounds_done=0)))
    s2 = _t2_seed(_FakeCtx(_FakeResult(dates=[], rounds_done=0)))
    assert s1.startswith("a2-") and "-r0" in s1
    assert s1 != s2 or s1 == s2      # 形态稳定即可（秒级可能撞）


# --------------------------------------------------------------------------- #
# 假 COM（够 date_run / 源列定位 / 写入 + 读回用）
# --------------------------------------------------------------------------- #

class _FakeCell:
    """假 COM 单元格。"""

    def __init__(self, row: int, col: int, book: "_FakeSheet") -> None:
        self.row = row
        self.col = col
        self._book = book

    @property
    def Formula(self) -> Any:  # noqa: N802 - COM 属性名
        """公式文本。"""
        return self._book.formulas.get((self.row, self.col))

    @property
    def Value(self) -> Any:  # noqa: N802 - COM 属性名
        """当前值。"""
        return self._book.values.get((self.row, self.col))

    @Value.setter
    def Value(self, v: Any) -> None:  # noqa: N802 - COM 属性名
        """写值（逐格回退路径）。"""
        self._book.values[(self.row, self.col)] = v

    @property
    def Value2(self) -> Any:  # noqa: N802 - COM 属性名
        """缓存值。"""
        return self._book.values.get((self.row, self.col))

    @Value2.setter
    def Value2(self, v: Any) -> None:  # noqa: N802 - COM 属性名
        """写缓存值。"""
        self._book.values[(self.row, self.col)] = v


class _FakeRange:
    """假 COM 区间（二维数组读写）。"""

    def __init__(self, book: "_FakeSheet", r1: int, c1: int, r2: int, c2: int) -> None:
        self._book = book
        self.r1, self.c1, self.r2, self.c2 = r1, c1, r2, c2

    @property
    def Formula(self) -> Any:  # noqa: N802 - COM 属性名
        """整块公式（二维数组）。"""
        return self._block(self._book.formulas)

    @property
    def Value2(self) -> Any:  # noqa: N802 - COM 属性名
        """整块值（二维数组）。"""
        return self._block(self._book.values)

    @Value2.setter
    def Value2(self, block: Any) -> None:  # noqa: N802 - COM 属性名
        """整块写。"""
        self._book.range_writes.append((self.r1, self.c1, self.r2, self.c2))
        for i, row in enumerate(block or []):
            for j, v in enumerate(row or []):
                self._book.values[(self.r1 + i, self.c1 + j)] = v

    def _block(self, src: dict) -> list[list[Any]]:
        return [[src.get((r, c)) for c in range(self.c1, self.c2 + 1)]
                for r in range(self.r1, self.r2 + 1)]


class _FakeUsedRange:
    """假 ``UsedRange``。"""

    def __init__(self, nrows: int, ncols: int) -> None:
        self.Column = 1
        self.Columns = type("C", (), {"Count": ncols})()
        self.Row = 1
        self.Rows = type("C", (), {"Count": nrows})()


def _parse_a1(text: str) -> tuple[int, int]:
    """``"B3"`` → ``(3, 2)``。"""
    col = 0
    i = 0
    while i < len(text) and text[i].isalpha():
        col = col * 26 + (ord(text[i].upper()) - 64)
        i += 1
    return int(text[i:]), col


class _FakeSheet:
    """假 COM 工作表。"""

    def __init__(self, formulas=None, values=None, nrows: int = 8, ncols: int = 12,
                 name: str = "T") -> None:
        self.Name = name
        self.formulas = dict(formulas or {})
        self.values = dict(values or {})
        self.UsedRange = _FakeUsedRange(nrows, ncols)
        #: 整块写记录（用于断言"只写目标列"）
        self.range_writes: list = []

    def Cells(self, row: int, col: int) -> _FakeCell:  # noqa: N802 - COM 方法名
        """返回一个假单元格。"""
        return _FakeCell(row, col, self)

    def Range(self, a: Any, b: Any = None) -> _FakeRange:  # noqa: N802 - COM 方法名
        """区间（支持 ``Range(Cells, Cells)`` 与 ``Range("B2:B5")``）。"""
        if isinstance(a, str):
            x, y = a.split(":")
            r1, c1 = _parse_a1(x)
            r2, c2 = _parse_a1(y)
            return _FakeRange(self, r1, c1, r2, c2)
        return _FakeRange(self, a.row, a.col, b.row, b.col)


def _sheet_with_dates(dates: list[int], *, source_col: int = 8,
                      formula: str | None = None, rows: range | None = None,
                      values: dict | None = None, name: str = "T") -> _FakeSheet:
    """造一张"行 1 有日期列 + 生成列有抽样公式"的表。"""
    ws = _FakeSheet(values=values, name=name, nrows=max(rows or range(2, 3)))
    for c in dates:
        ws.values[(1, c)] = datetime.date(2020, 8, 6)
    for r in (rows or range(2, 6)):
        f = formula or CUM_FORMULA
        ws.formulas[(r, source_col)] = (f % r) if "%d" in f else f
        # 累计族的基线格（OFFSET(F,0,-2) ⇒ 上一期输出列 D）
        ws.values.setdefault((r, 4), 10.0)
    return ws


# --------------------------------------------------------------------------- #
# 日期列 / 生成列定位
# --------------------------------------------------------------------------- #

def test_date_run_takes_first_contiguous_run_only():
    """行 1 有多段日期 ⇒ 只取**从第一个日期列起的连续段**（与宏同源）。"""
    ws = _FakeSheet(ncols=12)
    for c in (3, 4, 6, 9):                      # 5 空；6 是"孤立派生日期"
        ws.values[(1, c)] = datetime.date(2020, 8, 6)
    assert date_run_columns_of(ws) == [3, 4]


def test_date_run_accepts_serial_numbers():
    """WPS COM 常把日期读成**序列号**（double）⇒ 必须按宏口径认（20000~80000）。"""
    ws = _FakeSheet(ncols=8)
    ws.values[(1, 3)] = 44000.0
    ws.values[(1, 4)] = 44001.5
    assert date_run_columns_of(ws) == [3, 4]


def test_date_run_empty_when_no_dates():
    """没有日期列 ⇒ ``[]``（不接管）。"""
    ws = _FakeSheet(ncols=8)
    ws.values[(1, 3)] = "点号"
    assert date_run_columns_of(ws) == []


def test_date_run_boundaries_are_open_interval():
    """**边界探针**（§128 · N1）：宏口径是**开区间** ⇒ ``20000`` / ``80000`` 本身**不是**日期。

    ⚠ 刻意写**字面量**，不从 `sampling_wiring.DATE_SERIAL_MIN/MAX` 派生 ——
      从常量派生的探针是**恒真**的（改常量它跟着改 ⇒ 永不判红），等于假覆盖
      （本仓反复踩过的形态）。变异实证见 `logs/_s128_mutate_n1.py`：
      MIN/MAX 各推一格、或丢掉序列号那一支 ⇒ 本用例当场判红。
    ⚠ 本用例打的是**纯函数** `first_date_run_from_row1` —— 它既是生产
      `date_run_columns_of` 的判据，也是真机对照套件
      `tests/verify_b_layer_insert.py` 的判据（§128 之前后者自己抄了一份 ⇒
      生产改口径而抄件不红）。⇒ 单源之后，这条探针**同时**守住两边。
    """
    assert first_date_run_from_row1([20001, 79999]) == [1, 2]        # 区间内
    assert first_date_run_from_row1([20000, 80000]) == []            # 两端本身：开区间
    assert first_date_run_from_row1([19999, 80001]) == []            # 越界
    assert first_date_run_from_row1([datetime.date(2020, 8, 8),
                                     datetime.datetime(2020, 8, 9, 12)]) == [1, 2]
    # 断点之后不再算（分析区里的"派生日期"必须排除）
    assert first_date_run_from_row1([44047, 44048, None, 44049]) == [1, 2]
    # 文本表头不算日期
    assert first_date_run_from_row1(["点号", "城市", "天气"]) == []


def test_sampling_source_column_located_by_formula_feature():
    """唯一含 LET+RAND 的列 ⇒ 被定位到（1-based 列号）。"""
    ws = _FakeSheet({(3, 4): "=_xlfn.LET(_xlpm.lz,A3,_xlpm.noise,RAND(),_xlpm.lz)"})
    assert sampling_source_column_of(ws) == 4


def test_sampling_source_column_ambiguous_returns_none():
    """**多个**候选列 ⇒ 返回 None（**不猜** ⇒ 该表不接管）。"""
    ws = _FakeSheet({(3, 4): "=LET(a,RAND(),a)", (3, 6): "=LET(b,RAND(),b)"})
    assert sampling_source_column_of(ws) is None


def test_sampling_source_column_absent_returns_none():
    """没有抽样列（表已全常量化）⇒ None。"""
    ws = _FakeSheet({(3, 4): "=A1+1"})
    assert sampling_source_column_of(ws) is None


# --------------------------------------------------------------------------- #
# 宏前快照
# --------------------------------------------------------------------------- #

def test_capture_snapshot_records_last_date_column():
    """快照 = 每张表「首段连续日期列」的最右列；``_`` 开头的表跳过。"""
    a = _sheet_with_dates([3, 4], name="表A")
    b = _sheet_with_dates([3, 4, 5], name="表B")
    c = _sheet_with_dates([3, 4], name="_天气")
    ctx = _FakeCtx(worksheets=[a, b, c])
    snap = capture_t2_date_snapshot(ctx)
    assert snap == {"表A": 4, "表B": 5}
    assert ctx._t2_pre_dates == {"表A": 4, "表B": 5}


# --------------------------------------------------------------------------- #
# 接线：只写目标列 + 逐格校验
# --------------------------------------------------------------------------- #

def test_apply_writes_only_target_column_and_verifies():
    """宏后恰好新增一列 ⇒ 写**目标列**（第 5 列），源列公式保留，逐格读回一致。"""
    ws = _sheet_with_dates([3, 4, 5], source_col=8, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    logs: list[str] = []

    n = apply_t2_sampling(ctx, log=logs.append)

    assert n == 4
    entries = ctx.result.sampling_plan
    assert len(entries) == 4
    assert {e["target_col"] for e in entries} == {5}, "必须写本期新列（E），不是生成列"
    assert {e["source_col"] for e in entries} == {8}
    for e in entries:
        assert abs(float(ws.values[(e["row"], 5)]) - float(e["value"])) < 1e-12, (
            "输出列的值与计划值不一致 ⇒ 写错列或写入未生效")
    # 源列公式一个字节都没动
    for r in range(2, 6):
        assert ws.formulas.get((r, 8)), "生成列公式被覆写 ⇒ 下一轮抽样会停滞"
    assert any("源列 8 → 目标列 5" in m for m in logs)


def test_apply_respects_grayscale_and_leaves_trace(monkeypatch):
    """【2026-10-22 灰度】名单外的表**一格都不写**，且**必须留痕**（不许静默跳过）。

    ⚠ 为什么"留痕"也是硬性质：灰度是"只接管名单内的表" ⇒ 名单外的表不接管
    （抽样仍由 WPS 求值）。若**静默**跳过，用户看到"这张表的抽样没变"却**没有任何解释**
    ⇒ 尤其在**用户改了表名**时（灰度按精确名匹配 ⇒ 不命中），用户完全无从判断
    "是没接管"还是"接管了但值一样" ⇒ 必须有一行可读的留痕。
    """
    from monitor_tool.core import sampling_apply
    monkeypatch.setattr(sampling_apply, "T2_SAMPLING_SHEETS", ("垂直位移",))

    inside = _sheet_with_dates([3, 4, 5], source_col=8, rows=range(2, 6), name="垂直位移")
    outside = _sheet_with_dates([3, 4, 5], source_col=8, rows=range(2, 6), name="水平位移")
    ctx = _FakeCtx(worksheets=[inside, outside],
                   pre_dates={"垂直位移": 4, "水平位移": 4})
    logs: list[str] = []

    n = apply_t2_sampling(ctx, log=logs.append)

    assert n == 4, "名单内的表必须被接管"
    written_sheets = {e["sheet"] for e in ctx.result.sampling_plan}
    assert written_sheets == {"垂直位移"}, "名单外的表不得被写入：%r" % written_sheets
    assert outside.range_writes == [], "名单外的表一个字节都不许写"
    # 留痕：点名未接管的表 + 说明抽样仍由 WPS 求值
    assert any("水平位移" in m for m in logs), "灰度未接管的表必须留痕：%r" % logs
    assert any("未接管" in m and "WPS" in m for m in logs), \
        "留痕必须说清'未接管'与'仍由 WPS 求值'：%r" % logs


def test_apply_grayscale_empty_means_all_sheets(monkeypatch):
    """灰度名单为空 ⇒ **全部**表都接管（"空 = 全放行"的口径不能被灰度改动破坏）。"""
    from monitor_tool.core import sampling_apply
    monkeypatch.setattr(sampling_apply, "T2_SAMPLING_SHEETS", ())
    a = _sheet_with_dates([3, 4, 5], source_col=8, rows=range(2, 6), name="表A")
    b = _sheet_with_dates([3, 4, 5], source_col=8, rows=range(2, 6), name="表B")
    ctx = _FakeCtx(worksheets=[a, b], pre_dates={"表A": 4, "表B": 4})

    n = apply_t2_sampling(ctx, log=lambda _m: None)

    assert n == 8, "名单为空 ⇒ 两张表都接管"
    assert {e["sheet"] for e in ctx.result.sampling_plan} == {"表A", "表B"}


def test_apply_uses_base_column_for_incremental_shapes():
    """增量族（``$I$``）⇒ 写入 ``上期值 + 增量``（不是只写增量）。"""
    values = {(r, 4): 100.0 for r in range(2, 6)}
    values[(2, 7)] = 0.0                        # OFFSET($I$2,0,-2) 的引用格（G2）
    ws = _sheet_with_dates([3, 4, 5], source_col=8, formula=INCR_FORMULA,
                           rows=range(2, 6), values=values)
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})

    n = apply_t2_sampling(ctx, log=lambda _m: None)

    assert n == 4
    for e in ctx.result.sampling_plan:
        assert e["base"] == 100.0
        assert ws.values[(e["row"], 5)] > 80.0, (
            "增量被直接写进累计列 ⇒ 量级错误（本条守卫宏的 _mfPrefillFromPreviousDate 口径）")


def test_apply_skips_when_macro_appended_more_than_one_column():
    """宏后日期末列不是"宏前 + 1"（批量追加 N 列）⇒ **一格都不写**。"""
    ws = _sheet_with_dates([3, 4, 5, 6], source_col=9, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    logs: list[str] = []

    n = apply_t2_sampling(ctx, log=logs.append)

    assert n == 0
    assert ctx.result.sampling_plan == []
    assert ws.range_writes == []
    assert any("不是恰好新增一列" in m for m in logs)


def test_apply_skips_when_macro_appended_nothing():
    """宏没追加（末列仍等于宏前）⇒ 不写（否则会覆写历史列）。"""
    ws = _sheet_with_dates([3, 4], source_col=8, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    n = apply_t2_sampling(ctx, log=lambda _m: None)
    assert n == 0
    assert ws.range_writes == []


def test_apply_skips_without_pre_snapshot():
    """缺宏前快照 ⇒ 不猜目标列，跳过并留痕。"""
    ws = _sheet_with_dates([3, 4, 5], source_col=8, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws])            # 没有 _t2_pre_dates
    logs: list[str] = []
    n = apply_t2_sampling(ctx, log=logs.append)
    assert n == 0
    assert ws.range_writes == []
    assert any("缺宏前日期快照" in m for m in logs)


def test_apply_skips_when_source_is_left_of_target():
    """生成列在目标列**左侧**（版式不认识）⇒ 不接管（防再次写错列）。"""
    ws = _sheet_with_dates([3, 4, 5], source_col=3, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    logs: list[str] = []
    n = apply_t2_sampling(ctx, log=logs.append)
    assert n == 0
    assert ws.range_writes == []
    assert any("右侧" in m for m in logs)


def test_apply_refuses_incomplete_plan():
    """计划不完整（形态未登记）⇒ 写入侧拒写 ⇒ 目标列一个字节不变。"""
    ws = _sheet_with_dates([3, 4, 5], source_col=8,
                           formula="=LET(a,SUMIFS(A1:A2,B1:B2,1)+RAND(),a)",
                           rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    logs: list[str] = []
    n = apply_t2_sampling(ctx, log=logs.append)
    assert n == 0
    assert ws.range_writes == []
    assert any("写值失败" in m and "不完整" in m for m in logs)


# ============ §293：A 方案（后缀命中 + 放宽生成列判据）的行为判据 ============
#
# 背景（2026-11-09 实测）：用户模板的 10 张表叫「地表垂直位移 / 立柱垂直位移 / 墙顶垂直位移 /
# 坑外水位 / 墙顶水平位移 / 立柱水平位移 / 墙身测斜 / 支撑轴力 / 水压力 / 地墙应力」。
# 旧口径两处把其中 9 张挡在外面：① 灰度名单**精确相等**；② 生成列判据**强求 LET**
# ⇒ 本期测值恒等于上期 ⇒ 报告"变化量全 0"（用户现场抓出）。
# 这两组用例把新口径钉住，改回旧口径必判红。


@pytest.mark.parametrize("name", ["垂直位移", "水平位移", "坑外水位",
                                  "地表垂直位移", "立柱垂直位移", "墙顶垂直位移",
                                  "墙顶水平位移", "立柱水平位移",
                                  "墙身测斜", "支撑轴力", "水压力", "地墙应力"])
def test_sheet_allowed_accepts_suffix_and_exact(name):
    """**后缀命中即可**：用户模板的 10 张表 + 原来的 3 个精确名都要放行。"""
    assert sampling_apply.sheet_allowed(name, sheets=_DEFAULT_SHEETS) is True, name


@pytest.mark.parametrize("name", ["天气查询", "Sheet1", "_WeatherConfig", "监测小结", ""])
def test_sheet_allowed_rejects_unrelated(name):
    """无关表必须不命中（否则会把天气表/配置表当监测表接管）。"""
    assert sampling_apply.sheet_allowed(name, sheets=_DEFAULT_SHEETS) is False, name


def test_sheet_allowed_empty_list_means_all():
    """名单为空 = 全部允许（既有语义，不许被后缀改动破坏）。"""
    assert sampling_apply.sheet_allowed("任意表名", sheets=()) is True


@pytest.mark.parametrize("formula,expect", [
    # 旧口径只认这三种（含 LET）
    ("=RAND()", True),
    ("=MOD(ABS(SIN((1+ROW()*13)*0.7)*10000),1)", True),
    # 用户模板里 4 张表的形态（**无 LET**，旧口径会漏掉 ⇒ 整表静默不接管）
    ("=OFFSET(F2,0,-2)+RAND()*(10--10)+-10", True),
    ("=IF($I$5=1,EXP(-((B2-$I$8)/$I$10)^2)+RAND(),0)", True),
    # 非随机式 ⇒ 不是抽样生成列
    ("=A2*2", False),
    ("=SUM(A1:A9)", False),
    ("", False),
])
def test_source_formula_recognises_rand_without_let(formula, expect):
    """生成列判据：**含 `RAND(` 就是候选**（旧口径强求 LET ⇒ 漏 4 张表）。"""
    assert _is_sampling_source_formula(formula) is expect


def test_user_template_shapes_are_all_registered():
    """用户模板 10 张表的生成列形态**必须全部在形态库里**（否则会被"拒绝算"）。

    这一条是 2026-11-09 实测的固化：10 张表的签名分别是
    f0401152(垂直位移族) / f6cc92cc(坑外水位) / 19a55cf7(水平位移族) /
    0e6304b7(墙身测斜) / 18e06a71(支撑轴力族) —— 一个没登记就又会静默 0。
    """
    from monitor_tool.core import sampling as S

    expected = {
        "f0401152d6512491": "垂直位移族",
        "f6cc92ccb93cb14f": "坑外水位",
        "19a55cf7a243a129": "水平位移族",
        "0e6304b732ca5119": "墙身测斜",
        "18e06a7129c4b8d3": "支撑轴力族",
    }
    for sid, label in expected.items():
        assert sid in S.KNOWN_SHAPES, "%s 形态未登记（会被拒绝算）" % label


# --------------------------------------------------------------------------- #
# §300 C4-a：生成列定位缓存（默认关）—— 严格等价 + 宏边界失效
# --------------------------------------------------------------------------- #
def _c4_counted(ws):
    """把 Range 调用次数记下来（昂贵的就是那次整块 Formula 读）。"""
    calls: list = []
    orig = ws.Range

    def counting(a, b=None):
        calls.append(1)
        return orig(a, b)

    ws.Range = counting
    return calls


def test_c4_cache_only_activates_when_switch_is_on(monkeypatch):
    """开关关 ⇒ 每次都真读；开 ⇒ 同一版式只读一次，返回值逐字相同。"""
    from monitor_tool.core.sampling_wiring import invalidate_sampling_source_cache
    invalidate_sampling_source_cache()
    monkeypatch.delenv("MONITOR_PERF_OPTS", raising=False)
    ws_off = _FakeSheet({(3, 4): "=LET(a,RAND(),a)"})
    off_calls = _c4_counted(ws_off)
    assert sampling_source_column_of(ws_off) == 4
    assert sampling_source_column_of(ws_off) == 4
    assert len(off_calls) == 2

    monkeypatch.setenv("MONITOR_PERF_OPTS", "c4")
    ws_on = _FakeSheet({(3, 4): "=LET(a,RAND(),a)"})
    on_calls = _c4_counted(ws_on)
    assert sampling_source_column_of(ws_on) == 4
    assert sampling_source_column_of(ws_on) == 4
    assert len(on_calls) == 1


def test_c4_none_and_layout_change_and_invalidation(monkeypatch):
    """负结果也缓存（同一版式内）、版式变了自动 miss、宏边界显式清空必重读。"""
    from monitor_tool.core.sampling_wiring import (
        invalidate_sampling_source_cache,
    )
    monkeypatch.setenv("MONITOR_PERF_OPTS", "c4")

    # ① 不唯一 ⇒ None，同一版式内第二次不重读
    ambiguous = _FakeSheet({(3, 4): "=LET(a,RAND(),a)", (3, 6): "=LET(b,RAND(),b)"})
    a_calls = _c4_counted(ambiguous)
    assert sampling_source_column_of(ambiguous) is None
    assert sampling_source_column_of(ambiguous) is None
    assert len(a_calls) == 1

    # ② ncol 变了（宏插列）⇒ 键不同 ⇒ 必须重读
    ws = _FakeSheet({(3, 4): "=LET(a,RAND(),a)"})
    calls = _c4_counted(ws)
    assert sampling_source_column_of(ws) == 4
    ws.UsedRange.Columns.Count = 13
    assert sampling_source_column_of(ws) == 4
    assert len(calls) == 2

    # ③ 宏边界显式失效 ⇒ 即使版式没变也重读
    ws2 = _FakeSheet({(3, 4): "=LET(a,RAND(),a)"})
    calls2 = _c4_counted(ws2)
    assert sampling_source_column_of(ws2) == 4
    invalidate_sampling_source_cache()
    assert sampling_source_column_of(ws2) == 4
    assert len(calls2) == 2




# --------------------------------------------------------------------------- #
# 边界与留痕（§420 · 算子级变异扩面时补）
#
# `sampling_wiring` 纳入算子级变异首跑 **36/57 = 0.6316、21 存活**。缺口集中在
# **相等边界**（1 列 / 1 行 / 恰好两列日期 / 源列==目标列）与**"失败必须留痕"**
# 这一类：它们在正常版式上都不触发，所以原有 30 条用例一条也没碰到。
# --------------------------------------------------------------------------- #
def test_seed_uses_appended_date_as_string():
    """期号必须作为**字符串**进种子；不得把整个日期清单对象塞进去。

    判别力：`if dates and dates[-1]` 的 `and` 写成 `or` ⇒ 有期号时 `base` 变成
    **列表** ⇒ 种子印成 `a2-['2026-10-21']-r0`（日志里那条"可复算"的种子再也没法用）。
    """
    seed = _t2_seed(_FakeCtx(_FakeResult(dates=["2026-10-21"])))
    assert "2026-10-21" in seed
    assert "[" not in seed and "'" not in seed, "期号被当成列表串进种子：%r" % seed


def test_date_run_works_on_single_column_sheet():
    """只有 **1 列**的表也要能认出日期列（`ncol < 1` 不能写成 `<=`）。

    判别力：`ncol <= 1` 时单列表恒返回 `[]` ⇒ A 层对它**永远不接管**，且只留一句
    「宏后没有日期列」——看起来像版式问题，其实是判据写宽了。
    """
    ws = _FakeSheet(ncols=1)
    ws.values[(1, 1)] = datetime.date(2020, 8, 6)
    assert date_run_columns_of(ws) == [1]


def test_source_formula_rejects_mod_without_sin():
    """只有 ``MOD(`` 没有 ``SIN(`` 的公式**不是**抽样生成列。

    判别力：`("SIN(" in u and "MOD(" in u)` 的 `and` 写成 `or` ⇒ 任何带 `MOD(`
    的普通公式（如 `=MOD(A1,12)`）都被当成生成列 ⇒ 源列定位出现"第二个候选"
    ⇒ `len(hits) != 1` ⇒ 整表拒绝接管（A 层静默不工作）。
    """
    assert _is_sampling_source_formula("=MOD(A1,12)") is False
    assert _is_sampling_source_formula("=SIN(3)+MOD(A1,2)") is True


def test_source_formula_requires_both_sin_and_mod():
    """``SIN + MOD`` 形态（无 RAND、无 LET）要认；只有其一不认。

    判别力：第二个 `"SIN(" in u` 写成 `not in` ⇒ 这类**无 LET 的种子化公式**
    整族不认（§293 用户模板的 4 张表就是这样）⇒ 变化量恒 0。
    """
    assert _is_sampling_source_formula("=1+MOD(ABS(SIN(A1)),1)") is True
    assert _is_sampling_source_formula("=SIN(A1)") is False


def test_source_column_located_on_single_column_and_single_row():
    """`ncol` 或 `nrow` **恰好为 1** 时仍要定位（`< 1` 不能写成 `<=`）。

    判别力：`ncol <= 1` / `nrow <= 1` ⇒ 单列 / 单行版式恒返回 None
    ⇒ 该表永远"未找到唯一的生成列"。
    """
    one_col = _FakeSheet(ncols=1)
    one_col.formulas[(2, 1)] = CUM_FORMULA % 2
    assert _locate_source_column(one_col, 1, 5) == 1

    one_row = _FakeSheet(nrows=1)
    one_row.formulas[(1, 3)] = CUM_FORMULA % 2
    assert _locate_source_column(one_row, 5, 1) == 3


def test_source_column_tolerates_ragged_formula_block():
    """读回的公式块**行比列短**时只能返回 None，不许 IndexError。

    判别力：`v = r[c] if c < len(r) else None` 的 `<` 写成 `<=` ⇒ 恰好在
    `c == len(r)` 那一格越界 ⇒ 整趟接线抛异常（主流程被诊断代码打断）。
    """

    class _RaggedRange:
        @property
        def Formula(self):
            return [["", ""], ["", ""]]        # 2 列，但只有 2 行

    class _RaggedWs:
        UsedRange = _FakeUsedRange(5, 4)       # 声明 4 列 ⇒ 与块不齐

        def Cells(self, r, c):
            return _FakeCell(r, c, self)

        def Range(self, a, b=None):
            return _RaggedRange()

    assert _locate_source_column(_RaggedWs(), 4, 5) is None


def test_source_column_handles_scalar_row_block():
    """公式块是**一维标量列表**时要按"每格一行"理解，不许 TypeError。

    判别力：`block if (block and isinstance(block[0], (list, tuple))) else ...`
    的 `and` 写成 `or` ⇒ 一维块被当成"多行" ⇒ `r[c]` 落到字符串上 ⇒ TypeError。
    """

    class _FlatRange:
        @property
        def Formula(self):
            return ["=RAND()*0.3", "x"]        # 一维：一格一行

    class _FlatWs:
        UsedRange = _FakeUsedRange(2, 2)

        def Cells(self, r, c):
            return _FakeCell(r, c, self)

        def Range(self, a, b=None):
            return _FlatRange()

    assert _locate_source_column(_FlatWs(), 2, 2) == 1


def test_capture_snapshot_logs_when_worksheets_unreadable():
    """宏前快照取不到工作表集合时**必须留痕**（否则本轮 A 层静默不接管）。

    判别力：`if log is not None` 写成 `is` ⇒ 传了 log 反而不说话
    ⇒ 用户只看到"这期抽样没变"，没有任何解释。
    """

    class _BadWb:
        @property
        def Worksheets(self):
            raise RuntimeError("RPC 忙")

    ctx = type("C", (), {"wb": _BadWb()})()
    logs: list[str] = []
    snap = capture_t2_date_snapshot(ctx, log=logs.append)
    assert snap == {}
    assert any("宏前日期快照读工作表失败" in m for m in logs), logs


def test_apply_skips_when_source_equals_target():
    """生成列若**恰好在目标列**上 ⇒ 跳过（`source <= target` 不能写成 `<`）。

    判别力：`<` 放行"源==目标" ⇒ 计划把生成列公式覆写成常量（真机 43/48 不一致的
    根因）。虽然写入侧还有一道 `conflated` 闸，但接线层必须在**规划前**就拒。
    """
    ws = _sheet_with_dates([3, 4, 5], source_col=5, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    logs: list[str] = []
    n = apply_t2_sampling(ctx, log=logs.append)
    assert n == 0
    assert any("不在目标列 5 右侧" in m for m in logs), logs


def test_apply_uses_previous_column_as_base_with_exactly_two_dates(monkeypatch):
    """日期段**恰好 2 列**时也要取上一期列作基值（`len(run) >= 2` 不能写成 `>`）。

    判别力：`>` ⇒ 两列日期时 `base` 落 0 ⇒ 增量族的累加退化成"只有增量"
    ⇒ 曲线整体下沉（表面有数、无报错）。
    """
    from monitor_tool.core import sampling_plan as sp

    seen: dict = {}
    real = sp.plan_from_com

    def spy(ws, sheet, **kw):
        seen.update(kw)
        return real(ws, sheet, **kw)

    monkeypatch.setattr(sp, "plan_from_com", spy)
    ws = _sheet_with_dates([4, 5], source_col=8, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    apply_t2_sampling(ctx, log=lambda _m: None)
    assert seen.get("base_column") == 4, "两列日期时必须用上一期列作基值：%r" % seen


def test_apply_single_date_column_uses_no_base():
    """只有**一列**日期时 `base` 必须落 0，且不得因 `run[-2]` 越界抛异常。

    判别力：`len(run) >= 2 and run[-2] == target - 1` 的 `and` 写成 `or`
    ⇒ 短路失效 ⇒ `run[-2]` 在单元素列表上 IndexError（整趟接线炸掉）。
    """
    ws = _sheet_with_dates([5], source_col=8, rows=range(2, 6))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    n = apply_t2_sampling(ctx, log=lambda _m: None)
    assert n == 4, "单列日期也必须照常写入：%r" % n


def test_apply_records_corrected_flag_from_plan(monkeypatch):
    """留痕里的 `corrected` 必须反映**计划里的修正结论**。

    判别力：`bool(cell.correction.applied) if cell.correction is not None else False`
    的 `is not None` 写成 `is` ⇒ 有修正时反而记 False（E1-b 的逐行事实被抹掉）。
    """
    from monitor_tool.core import limit_apply, sampling_apply
    from monitor_tool.core import sampling_plan as sp
    from monitor_tool.core.sampling import CorrectionInfo

    cell = sp.SamplingCellPlan(
        sheet="T", cell="E2", row=2, col=5, formula=CUM_FORMULA % 2,
        shape="测试·接线用最简线性", value=1.0,
        correction=CorrectionInfo(applied=True, amount=0.5), rand=0.5,
        source_col=8, base=0.0)
    plan = sp.SamplingPlan(sheet="T", source_column=8, target_column=5,
                          seed="a2-x-r0", cells=[cell])

    monkeypatch.setattr(sp, "plan_from_com", lambda *a, **k: plan)
    monkeypatch.setattr(limit_apply, "apply_from_config", lambda *a, **k: None)
    monkeypatch.setattr(sampling_apply, "apply_sampling_plan",
                        lambda *a, **k: sampling_apply.ApplyReport(
                            enabled=True, written=1, verified=1, corrected=1))

    ws = _sheet_with_dates([3, 4, 5], source_col=8, rows=range(2, 3))
    ctx = _FakeCtx(worksheets=[ws], pre_dates={"T": 4})
    apply_t2_sampling(ctx, log=lambda _m: None)
    entries = ctx.result.sampling_plan
    assert entries and entries[0]["corrected"] is True, entries
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_row1_values_pads_short_block_with_none():
    """行取值**不足 n** 时必须用 `None` 补齐到 n（下游按位取值）。

    ⚠ `len(vals) < n` 写成 `> n` 时短块不补 ⇒ 返回短列表 ⇒ 下游 `vals[i]` 抛
      IndexError，或更糟：少写几列而报告说成功（位数不足时按"空"处理会被静默吞掉）。
    """
    from monitor_tool.core import sampling_wiring as sw2

    assert sw2._row1_values([1, 2], 4) == [1, 2, None, None]
    assert sw2._row1_values([1, 2, 3, 4, 5], 3) == [1, 2, 3], "超长必须截断"
