# -*- coding: utf-8 -*-
"""P8-1 守卫：识别层批量读（`Range.Value2`）与逐格读（`.Cells`）**语义等价**。

为什么必须单独守这一条
----------------------
2026-10-18 性能治理把 `template_recog._make_cell_getter` 的 COM 分支从
「每格一次 `.Cells(r,c).Value2`」改成「一次 `Range.Value2` 读整块」。该改动是
**只读**的，但读错不会抛异常——它只会让指纹悄悄少几条，最终表现为"配置表没识别到"
或"数据表清单少一张"，而后者在本仓是**对账假绿**的直接来源（`detect_data_sheets`
的返回值是对账的权威集合）。所以等价性必须是**断言**，不能靠"跑起来没问题"。

本文件的判据结构（两层，互相不共享盲区）
----------------------------------------
1. `_norm_com_block` 的**形状矩阵**：直接喂各种 COM 返回形态，断言规范化结果。
   COM 的形状随区域尺寸变化（单格标量 / 1×N / N×1 / 扁平一维），这正是最容易读错的地方。
2. **生产入口等价**：同一份网格喂给两个 fake 工作表——
   `_SheetWithRange`（有 Range，走新批量化路径）与 `_SheetCellsOnly`（无 Range，走逐格回退），
   分别驱动 `_col_a_sig` / `_weather_hits` / `detect_config_sheet` /
   `detect_data_sheets` / `recognition_warnings`，要求**输出逐字相等**。
   ⚠ 断言对象是**生产函数**，不是测试内复刻的逻辑。

判别力自检（已实测，见 `tests/_verify_guard_discrimination.py` 同族做法）
------------------------------------------------------------------------
- 注入「把扁平 1×N 当单列处理」→ 形状矩阵用例判红；
- 注入「批量读失败不退回逐格（直接返回全 None）」→ 等价用例判红；
- 注入「`_read_com_block` 忽略异常后返回空矩阵」→ 等价用例判红。
"""
from __future__ import annotations

import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import template_contract as tc  # noqa: E402
from monitor_tool.core import template_fingerprint as tf  # noqa: E402
from monitor_tool.core import template_recog as tr  # noqa: E402

# ---------------------------------------------------------------------------
# 一、COM 返回形状 → 规范化矩阵（纯函数层）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("block,rows,cols,expect", [
    # 单格：COM 返回标量（不是 tuple）——最容易被当成"整块"误用
    (3.5, 1, 1, [[3.5]]),
    (None, 1, 1, [[None]]),
    # 单格但被包了一层（部分版本如此）
    ((3.5,), 1, 1, [[3.5]]),
    # M×N 标准二维
    ((("a", "b"), ("c", None)), 2, 2, [["a", "b"], ["c", None]]),
    # N×1 单列：标准形态
    ((("a",), ("b",), (None,)), 3, 1, [["a"], ["b"], [None]]),
    # N×1 单列：被扁平成一维（必须按声明尺寸还原成列）
    (("a", "b", None), 3, 1, [["a"], ["b"], [None]]),
    # 1×N 单行：标准形态
    ((("a", "b", "c"),), 1, 3, [["a", "b", "c"]]),
    # 1×N 单行：被扁平成一维（必须还原成**一行**，不是一列）
    (("a", "b", "c"), 1, 3, [["a", "b", "c"]]),
    # 空块 → 无法判定，交回逐格
    ((), 2, 2, None),
    # 形状与声明不符 → 无法判定，交回逐格（宁可慢不可读错）
    (("a", "b"), 3, 5, None),
    # 【Tessa 2026-10-18 补】二维分支也必须校验尺寸：声明 3×1 却给 1 行 3 列，
    # 原实现会返回 [[1,2,3]] ⇒ `_col_a_sig` 只取第 1 列时读到的是"整行第 1 个"，
    # 指纹集合静默跑偏。三条覆盖：行数不符 / 列数不符 / 尺寸恰好对调。
    (((1, 2, 3),), 3, 1, None),
    (((1,), (2,), (3,), (4,)), 3, 1, None),
    (((1, 2), (3, 4)), 1, 2, None),
    # 标量但声明是多格 → 形状不符
    (7, 2, 2, None),
])
def test_norm_com_block_shapes(block, rows, cols, expect):
    assert tr._norm_com_block(block, rows, cols) == expect


def test_norm_com_block_single_row_not_treated_as_column():
    """专项判别力：1×N 扁平必须还原成一行。若误当列，`_weather_hits` 会只看第 1 列。"""
    got = tr._norm_com_block(("天", "气", "温"), 1, 3)
    assert got == [["天", "气", "温"]], "1×N 扁平必须是一行（got %r）" % (got,)
    assert got != [["天"], ["气"], ["温"]], "不得把单行扁平当单列（这会让天气指纹只读 1 列）"


# ---------------------------------------------------------------------------
# 二、两套 fake：一个有 Range（新路径），一个只有 Cells（旧的逐格路径）
# ---------------------------------------------------------------------------

class _Cell:
    __slots__ = ("_s", "_r", "_c")

    def __init__(self, s, r, c):
        self._s, self._r, self._c = s, r, c

    @property
    def Value2(self):
        return self._s.grid.get((self._r, self._c))


class _Range:
    __slots__ = ("_s", "_r1", "_c1", "_r2", "_c2")

    def __init__(self, s, r1, c1, r2, c2):
        self._s, self._r1, self._c1, self._r2, self._c2 = s, r1, c1, r2, c2

    @property
    def Value2(self):
        """按 WPS 真实形态返回：M×N 二维；单行/单列可能扁平——由 fake 决定，供用例覆盖。"""
        s = self._s
        if s.flat_single_row and self._r1 == self._r2:
            return tuple(s.grid.get((self._r1, c)) for c in range(self._c1, self._c2 + 1))
        if s.flat_single_col and self._c1 == self._c2:
            return tuple(s.grid.get((r, self._c1)) for r in range(self._r1, self._r2 + 1))
        if self._r1 == self._r2 and self._c1 == self._c2:
            return s.grid.get((self._r1, self._c1))     # 单格返回标量（真实行为）
        return tuple(tuple(s.grid.get((r, c)) for c in range(self._c1, self._c2 + 1))
                     for r in range(self._r1, self._r2 + 1))


class _SheetBase:
    def __init__(self, name, grid, *, flat_single_row=False, flat_single_col=False,
                 range_raises=False):
        self.Name = name
        self.grid = grid
        self.flat_single_row = flat_single_row
        self.flat_single_col = flat_single_col
        self.range_raises = range_raises

    def Cells(self, r, c):
        return _Cell(self, r, c)


class _SheetCellsOnly(_SheetBase):
    """没有 Range —— `_make_cell_getter` 必须走逐格回退（旧行为，作为 oracle）。"""


class _SheetWithRange(_SheetBase):
    """有 Range —— 走新的批量读路径。"""

    def Range(self, c1, c2):
        if self.range_raises:
            raise RuntimeError("模拟 Range 读取失败")
        return _Range(self, c1._r, c1._c, c2._r, c2._c)


class _SheetsCollection:
    """COM 的 `wb.Worksheets`：既是集合（Count / 可迭代）又可调用（Worksheets(i) 1-based）。"""

    def __init__(self, items):
        self._items = list(items)

    @property
    def Count(self):
        return len(self._items)

    def __call__(self, i):
        return self._items[i - 1]

    def __iter__(self):
        return iter(self._items)


class _Book:
    def __init__(self, sheets):
        self._sheets = list(sheets)

    @property
    def Worksheets(self):
        return _SheetsCollection(self._sheets)


def _cfg_grid(prefix):
    """配置表网格：A 列含 ≥2 个强签名键（真实签名键取自常量，避免写死文案）。"""
    keys = sorted(tr._CONFIG_SIG)[:3]
    grid = {}
    for i, k in enumerate(keys, start=1):
        grid[(i, 1)] = k
    grid[(1, 2)] = prefix + "-备注"
    return grid


def _weather_grid():
    """天气表网格：行1 命中 ≥2 个天气关键词。"""
    hdr = list(tr._WEATHER_HDR)[:3]
    return {(1, c): h for c, h in enumerate(hdr, start=1)}


def _data_grid():
    grid = {}
    for r in range(1, 6):
        grid[(r, 1)] = "点号%d" % r
        grid[(r, 2)] = r * 1.5
    grid[(1, 3)] = "本次变量"
    return grid


def _build_pair(**kw):
    """同一份内容分别用「有 Range」和「只有 Cells」两种表构造，返回两个 book。"""
    cfg = _cfg_grid("配置")
    wx = _weather_grid()
    data = _data_grid()
    new = _Book([
        _SheetWithRange("配置表", dict(cfg), **kw),
        _SheetWithRange("天气查询", dict(wx), **kw),
        _SheetWithRange("地表垂直位移", dict(data), **kw),
    ])
    old = _Book([
        _SheetCellsOnly("配置表", dict(cfg)),
        _SheetCellsOnly("天气查询", dict(wx)),
        _SheetCellsOnly("地表垂直位移", dict(data)),
    ])
    return new, old


# ---------------------------------------------------------------------------
# 三、生产入口等价（批量路径 == 逐格回退路径）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["standard", "flat_both", "flat_row_only", "flat_col_only"])
def test_col_a_sig_bulk_equals_percell(mode):
    kw = {
        "standard": {},
        "flat_both": {"flat_single_row": True, "flat_single_col": True},
        "flat_row_only": {"flat_single_row": True},
        "flat_col_only": {"flat_single_col": True},
    }[mode]
    new, old = _build_pair(**kw)
    for name in ("配置表", "天气查询", "地表垂直位移"):
        a = tr._col_a_sig(_pick(new, name))
        b = tr._col_a_sig(_pick(old, name))
        assert a == b, "col A 签名不一致（%s / %s）：批量=%r 逐格=%r" % (mode, name, a, b)


@pytest.mark.parametrize("mode", ["standard", "flat_both"])
def test_weather_hits_bulk_equals_percell(mode):
    kw = {
        "standard": {},
        "flat_both": {"flat_single_row": True, "flat_single_col": True},
    }[mode]
    new, old = _build_pair(**kw)
    for name in ("配置表", "天气查询", "地表垂直位移"):
        assert tr._weather_hits(_pick(new, name)) == tr._weather_hits(_pick(old, name)), \
            "行1 天气指纹不一致（%s / %s）" % (mode, name)


def test_detect_config_sheet_bulk_equals_percell():
    new, old = _build_pair()
    assert tr.detect_config_sheet(new) == tr.detect_config_sheet(old)
    assert tr.detect_config_sheet(new) == "配置表", "内容指纹应命中「配置表」"


def test_recognize_data_sheets_bulk_equals_percell():
    """`detect_data_sheets` 的返回值是对账的权威集合——少一张 = 对账假绿。"""
    new, old = _build_pair()
    assert tr.detect_data_sheets(new) == tr.detect_data_sheets(old)
    assert tr.detect_data_sheets(new) == ["地表垂直位移"]


def test_recognition_warnings_bulk_equals_percell():
    new, old = _build_pair()
    assert tr.recognition_warnings(new) == tr.recognition_warnings(old)


# ---------------------------------------------------------------------------
# 四、回退路径：Range 读失败时行为必须与逐格读逐字一致（优化失败只损失速度）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["standard", "flat_both"])
def test_range_failure_falls_back_to_percell(mode):
    kw = {
        "standard": {},
        "flat_both": {"flat_single_row": True, "flat_single_col": True},
    }[mode]
    new, old = _build_pair(range_raises=True, **kw)
    for name in ("配置表", "天气查询", "地表垂直位移"):
        assert tr._col_a_sig(_pick(new, name)) == tr._col_a_sig(_pick(old, name)), \
            "Range 失败未正确回退逐格（%s / %s）" % (mode, name)
    assert tr.detect_data_sheets(new) == tr.detect_data_sheets(old)


def test_read_com_block_returns_none_on_bad_shape():
    """形状不符时必须返回 None（让调用方回退），不得返回"猜"的矩阵。"""
    ws = _SheetWithRange("x", {})
    assert tr._read_com_block(ws, 0, 5) is None, "越界尺寸应放弃批量读"
    assert tr._read_com_block(_SheetWithRange("y", {}, range_raises=True), 2, 2) is None


def _pick(book, name):
    for ws in book.Worksheets:
        if ws.Name == name:
            return ws
    raise AssertionError("fake 里没有表 %r" % name)


# ---------------------------------------------------------------------------
# 六、模板体检预检（TODO P7-1②，2026-10-19）
#
# 幻影 UsedRange 的代价是**耗时**（单表 1.3s → 61.4s），且不报任何错，只能等跑完
# 才知道慢。预检把它变成宏之前的一条人话告警。
#
# ⚠ 它必须经 **COM** 读 UsedRange 才能发现：幻影来自 WPS 内部状态，文件 XML 里
#   根本没有那些列（实测 4 张表带 `<col max="16384">` 也未被算进去）⇒ openpyxl
#   侧永远看不出问题。所以本组用例的 COM 侧一律用 fake，内容侧用**真 xlsx**。
# ---------------------------------------------------------------------------
from monitor_tool.core import template_health as th  # noqa: E402


class _FakeCols:
    def __init__(self, n):
        self.Count = n


class _FakeUsedRange:
    def __init__(self, n):
        self.Columns = _FakeCols(n)


class _FakeSheet:
    def __init__(self, name, cols):
        self.Name = name
        self.UsedRange = _FakeUsedRange(cols)


class _FakeSheetUnreadable:
    """UsedRange 读不到（COM 异常）—— 必须被**跳过**，不能记成 0。"""
    Name = "读不到的表"

    @property
    def UsedRange(self):
        raise RuntimeError("COM 无响应")


class _FakeWorksheets:
    def __init__(self, items):
        self._items = list(items)

    @property
    def Count(self):
        return len(self._items)

    def __call__(self, i):
        return self._items[i - 1]


class _FakeWb:
    def __init__(self, items):
        self.Worksheets = _FakeWorksheets(items)


def _make_xlsx(path, sheet_name, cols):
    """造一份真 xlsx（内容侧必须是真的，否则测不到 openpyxl 那一半）。"""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    for c in range(1, cols + 1):
        ws.cell(row=1, column=c, value="h%d" % c)
    wb.save(path)
    wb.close()


def test_cheap_floor_is_not_too_low():
    """守卫的守卫：便宜筛下限被调太低 ⇒ 每个模板都会做昂贵的 openpyxl 全文件读取。

    `check_phantom_columns` 的两级筛若把 `CHEAP_FLOOR` 调成 0，功能结果完全一样
    （都正确告警），只有成本差一个数量级 —— **结果正确测不出这件事**，只能钉常量。
    """
    assert th.CHEAP_FLOOR >= 100, (
        "CHEAP_FLOOR=%d 过低：openpyxl 全文件读取会对**每个**模板执行，体检本身变成新的性能问题"
        % th.CHEAP_FLOOR)


def test_judge_columns_unverifiable_is_not_pass():
    """判据判别力①：`False` 只是「不告警」，不等于「体检通过」。

    非正数时若文案写成「正常」，就退回了「读不到盘当校验通过」那个老坑。
    """
    for used, content in ((0, 0), (100, 0), (0, 401)):
        got, msg = th.judge_columns(used, content)
        assert got is False
        assert "无法判定" in msg, "非正数必须说明无法判定，不能说正常：%s" % msg
    # 真实形态两端：P7-1 实测必须判红；一致必须判正常且不误报
    assert th.judge_columns(15511, 401)[0] is True
    assert th.judge_columns(401, 401)[0] is False
    assert th.judge_columns(10, 3)[0] is False, "小表 3.3× 但只多 7 列 ⇒ 版式留白，不是幻影"


def test_cheap_screen_skips_expensive_read():
    """两级筛：便宜筛没命中 ⇒ 昂贵的内容读取**一次都不该发生**。"""
    calls = []

    def _reader(_path):
        calls.append(_path)
        return {}

    wb = _FakeWb([_FakeSheet("配置表", 12), _FakeSheet("汇总表", 40)])
    assert th.check_phantom_columns(wb, "任意路径", content_reader=_reader) == []
    assert calls == [], "便宜筛没命中却做了昂贵的 openpyxl 读取 —— 体检自己成了性能问题"


def test_phantom_sheet_warns_before_macro(tmp_path):
    """端到端：COM 侧 15511 列（fake）+ 内容侧真 xlsx 6 列 ⇒ 宏之前就能告警。"""
    p = tmp_path / "t.xlsx"
    _make_xlsx(str(p), "水压力表", 6)
    wb = _FakeWb([_FakeSheet("水压力表", 15511)])
    msgs = th.check_phantom_columns(wb, str(p))
    assert len(msgs) == 1, msgs
    assert "水压力表" in msgs[0] and "幻影列" in msgs[0], msgs[0]
    assert "15511" in msgs[0], "告警必须给出实测数字，否则用户无从判断严重性：%s" % msgs[0]


def test_normal_sheet_does_not_warn(tmp_path):
    """负向对照：正常模板（内容 6 列、UsedRange 8 列）不得告警。"""
    p = tmp_path / "n.xlsx"
    _make_xlsx(str(p), "汇总表", 6)
    wb = _FakeWb([_FakeSheet("汇总表", 8)])
    assert th.check_phantom_columns(wb, str(p)) == []


def test_content_read_failure_is_visible_not_silent(tmp_path):
    """openpyxl 读不出内容 ⇒ 必须显式说「未验证」，不得返回空列表当通过。"""
    def _boom(_path):
        raise OSError("磁盘不可读")

    wb = _FakeWb([_FakeSheet("水压力表", 15511)])
    msgs = th.check_phantom_columns(wb, "任意路径", content_reader=_boom)
    assert len(msgs) == 1
    assert "未验证" in msgs[0], "读不到必须说出来 —— 空列表会让「没体检」看起来像「体检通过」"


def test_unreadable_sheet_is_skipped_not_zero():
    """UsedRange 读不到的表**跳过**，不得记成 0（记 0 会让判据走「无法判定」而丢告警）。"""
    wb = _FakeWb([_FakeSheet("好表", 30), _FakeSheetUnreadable()])
    got = th.used_columns(wb)
    assert got == {"好表": 30}, got


# ---------------------------------------------------------------------------
# 六、§316 一次遍历打分：识别层重复全表扫描的基线读数
#
# 现状（改前实测）：config_io 读/存配置时连调 detect_config_sheet +
# recognition_warnings，后者内部又各跑一次 _score_all ⇒ 同一工作簿被
# _iter_sheets 枚举 3 遍（config 2 + weather 1）。这里先把这个数钉成断言，
# 优化后再补「组合路径只遍历 1 次」的对照判据。
# ---------------------------------------------------------------------------

class _ScoreSheet:
    """只需要 Name：两类 scorer 由用例 monkeypatch，按表名返回确定性命中数。"""

    def __init__(self, name):
        self.Name = name


class _ScoreCollection:
    def __init__(self, names):
        self._items = [_ScoreSheet(n) for n in names]

    @property
    def Count(self):
        return len(self._items)

    def __call__(self, i):
        return self._items[i - 1]

    def __iter__(self):
        return iter(self._items)


class _ScoreBook:
    def __init__(self, names):
        self._names = list(names)

    @property
    def Worksheets(self):
        return _ScoreCollection(self._names)


def _patch_scorers(monkeypatch):
    """两类指纹的确定性桩：配置表命中 3、天气表命中 2，其余 0。"""
    monkeypatch.setattr(tr, "_config_hits",
                        lambda ws: 3 if ws.Name == "配置表" else 0)
    monkeypatch.setattr(tr, "_weather_hits",
                        lambda ws: 2 if ws.Name == "天气查询" else 0)


def _count_passes(monkeypatch, fn):
    """数一次调用链里 _iter_sheets 被调了几次（不是数 _score_all 的内部循环）。"""
    calls = []
    orig = tr._iter_sheets

    def counting(wb):
        calls.append(1)
        return orig(wb)

    monkeypatch.setattr(tr, "_iter_sheets", counting)
    fn()
    return len(calls)


def test_legacy_recognition_path_traverses_three_times(monkeypatch):
    """改前基线：同一工作簿被全表枚举 3 遍（config 2 + weather 1）。"""
    _patch_scorers(monkeypatch)
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])
    n = _count_passes(monkeypatch, lambda: (
        tr.detect_config_sheet(wb),
        tr.recognition_warnings(wb),
    ))
    assert n == 3, "现状读数变了 ⇒ 先查是不是已有别的优化落地，别照抄 3"


def test_score_sheets_equivalent_to_separate_scorers(monkeypatch):
    """一次遍历的两类分数 ⇄ 分别 _score_all 逐项相等（含逐表异常兜底口径）。"""
    _patch_scorers(monkeypatch)
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])
    got = tr.score_sheets(wb)
    # 硬编码期望，防「两边都错却相等」的恒真
    assert got == {
        "config": [("配置表", 3), ("天气查询", 0), ("普通表", 0)],
        "weather": [("配置表", 0), ("天气查询", 2), ("普通表", 0)],
    }
    assert got["config"] == tr._score_all(wb, tr._config_hits)
    assert got["weather"] == tr._score_all(wb, tr._weather_hits)


def test_score_sheets_swallows_per_sheet_scorer_errors(monkeypatch):
    """单表打分抛错 ⇒ 该表记 0 且不冒泡，与 `_score_all` 同口径（覆盖异常分支）。

    CI 的增量覆盖率判据抓到这里原本是 4 行未覆盖（`score_sheets` 的两条
    except）：本仓所有指纹打分路径都必须**逐表吞异常记 0** —— 一张表读不出来
    不能连累整本工作簿的定位，但也不能把它静默当成「不是配置表/天气表」之外
    的东西（它仍在候选清单里，只是命中 0）。
    """
    def cfg(ws):
        if ws.Name == "坏表":
            raise RuntimeError("读表失败")
        return 3 if ws.Name == "配置表" else 0

    def wx(ws):
        if ws.Name == "坏表2":
            raise RuntimeError("读表失败")
        return 2 if ws.Name == "天气查询" else 0

    monkeypatch.setattr(tr, "_config_hits", cfg)
    monkeypatch.setattr(tr, "_weather_hits", wx)
    wb = _ScoreBook(["配置表", "坏表", "天气查询", "坏表2"])

    got = tr.score_sheets(wb)
    # 硬编码期望：坏表记 0 但仍在清单里（跳过 ≠ 消失）
    assert got == {
        "config": [("配置表", 3), ("坏表", 0), ("天气查询", 0), ("坏表2", 0)],
        "weather": [("配置表", 0), ("坏表", 0), ("天气查询", 2), ("坏表2", 0)],
    }
    # 与分别打分逐项相等 ⇒ 证明「吞异常」口径没被改宽或收窄
    assert got["config"] == tr._score_all(wb, tr._config_hits)
    assert got["weather"] == tr._score_all(wb, tr._weather_hits)


def test_scored_path_traverses_once_and_matches_legacy(monkeypatch):
    """组合路径只枚举 1 次，且五个探测 API 的输出与旧路径逐字一致。"""
    _patch_scorers(monkeypatch)
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])
    # 旧路径的权威输出先取（此时还没装计数器，不计入 passes）
    legacy = (
        tr.detect_config_sheet(wb),
        tr.detect_weather_sheet(wb),
        tr.recognition_warnings(wb),
        tr.detect_config_sheet_candidates(wb),
        tr.detect_weather_sheet_candidates(wb),
    )
    passes = []
    orig = tr._iter_sheets

    def counting(w):
        passes.append(1)
        return orig(w)

    monkeypatch.setattr(tr, "_iter_sheets", counting)
    scores = tr.score_sheets(wb)
    got = (
        tr.detect_config_sheet(wb, scores=scores),
        tr.detect_weather_sheet(wb, scores=scores),
        tr.recognition_warnings(wb, scores=scores),
        tr.detect_config_sheet_candidates(wb, scores=scores),
        tr.detect_weather_sheet_candidates(wb, scores=scores),
    )
    assert len(passes) == 1, "组合路径只允许一次全表枚举（实得 %d 次）" % len(passes)
    assert got == legacy, "复用分数不得改变任何输出（表名 / 候选清单 / 告警逐字一致）"


def test_scored_ambiguity_warnings_text_identical(monkeypatch):
    """歧义形态（两张配置表 + 两张天气表）下，告警文案仍逐字一致。"""
    monkeypatch.setattr(tr, "_config_hits",
                        lambda ws: 3 if ws.Name.startswith("配置表") else 0)
    monkeypatch.setattr(tr, "_weather_hits",
                        lambda ws: 2 if ws.Name.startswith("天气查询") else 0)
    wb = _ScoreBook(["配置表", "配置表副本", "天气查询", "天气查询副本", "普通表"])
    legacy = tr.recognition_warnings(wb)
    assert len(legacy) == 2, "两张配置表 + 两张天气表应各给一条歧义告警"
    scores = tr.score_sheets(wb)
    assert tr.recognition_warnings(wb, scores=scores) == legacy
    assert tr.detect_config_sheet(wb, scores=scores) == tr.detect_config_sheet(wb)
    assert tr.detect_weather_sheet(wb, scores=scores) == tr.detect_weather_sheet(wb)


# ---------------------------------------------------------------------------
# 六之二、§317 运行主链（_prepare_execution）内的同一份快照复用
#
# 改前实测：`_prepare_execution` 一个函数里同一工作簿被全表枚举 **6 遍**
# （S5 的 detect_config_sheet + recognition_warnings = 3 遍；S5d 的 build_view
#  = 配置 + 天气 + detect_data_sheets = 3 遍）。这段全是只读，故一份快照可跨段复用。
# 说明：`detect_data_sheets` 刻意**不**接受 scores —— 它靠 `_is_*` 冒泡来表达
# 「整表读不出来 ⇒ 契约未验证」，若换成「逐表记 0」会把未验证静默变成满足。
# ---------------------------------------------------------------------------

def test_prepare_chain_traverses_twice_with_shared_scores(monkeypatch):
    """S5 两探测 + S5d build_view 共用一份快照 ⇒ 整条链 6 遍降到 2 遍。"""
    _patch_scorers(monkeypatch)
    # 天气表头要走 COM Range，这里替换成空清单：本判据只关心定位结果与遍历次数
    monkeypatch.setattr(tc, "_read_headers", lambda wb, name, ncol=60: [])
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])

    def chain_legacy():
        tr.detect_config_sheet(wb)
        tr.recognition_warnings(wb)
        tc.build_view(wb)

    def chain_scored():
        s = tr.score_sheets(wb)
        tr.detect_config_sheet(wb, scores=s)
        tr.recognition_warnings(wb, scores=s)
        tc.build_view(wb, scores=s)

    n_legacy = _count_passes(monkeypatch, chain_legacy)
    n_scored = _count_passes(monkeypatch, chain_scored)
    assert n_legacy == 6, "改前基线变了（实得 %d 遍）⇒ 先查是不是又有人加了分叉路径" % n_legacy
    assert n_scored == 2, "共用快照后只允许 score_sheets + detect_data_sheets 各一遍（实得 %d）" % n_scored


def test_build_view_scores_path_equals_legacy(monkeypatch):
    """build_view 传 scores 与不传 ⇒ 契约快照逐字段相等，且定位结果非空。"""
    _patch_scorers(monkeypatch)
    monkeypatch.setattr(tc, "_read_headers", lambda wb, name, ncol=60: [])
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])

    legacy = tc.build_view(wb, daily_provided=True, daily_readable=True)
    scores = tr.score_sheets(wb)
    scored = tc.build_view(wb, daily_provided=True, daily_readable=True, scores=scores)

    # 先证明两边都真定位到了东西（防「两边都空却相等」的恒真）
    assert legacy.config_sheet == "配置表" and legacy.weather_sheet == "天气查询"
    assert legacy.data_sheets == ("普通表",)
    assert legacy.unverified is None
    assert scored == legacy


def test_build_view_exception_still_marks_unverified(monkeypatch):
    """单表打分抛错时，build_view **仍**要标「未验证」——不得被 scores 口径改成满足。

    `detect_data_sheets` 之所以不吃 scores：它靠 `_is_*` 冒泡把「读不出来」
    传给 build_view ⇒ 契约标未验证。若图省事让它也用分数（逐表记 0），
    读不出来的表就会被当成普通数据表 ⇒ 「没验」被渲染成「满足」（本仓头号形态）。
    """
    monkeypatch.setattr(tr, "_config_hits",
                        lambda ws: (_ for _ in ()).throw(RuntimeError("读表失败")))
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 0)
    wb = _ScoreBook(["配置表", "普通表"])

    scores = tr.score_sheets(wb)          # 逐表记 0，不冒泡
    view = tc.build_view(wb, scores=scores)
    assert view.unverified, "读不出来的表必须让契约显式「未验证」，不得静默当普通表"


# ---------------------------------------------------------------------------
# 六之三、§318 `None`（已探测、结论是没有）≠ `_UNSET`（没传）
#
# 缺陷形状：`detect_data_sheets` 原先把两者共用 `None` ⇒ 调用方明明已经探测过
# 「没有天气表」，函数还会**再探测一遍**；而「没有天气表」恰恰是最常见的模板形态。
# read_only 工作簿每遍枚举都要重新解析该表 XML（单次 _config_hits 实测 ≈44ms）。
# ---------------------------------------------------------------------------

def test_data_sheets_explicit_none_does_not_redetect(monkeypatch):
    """显式传 None（= 已探测、结论是没有）⇒ 只允许自身那 1 遍枚举。"""
    _patch_scorers(monkeypatch)
    wb = _ScoreBook(["配置表", "普通表"])
    base = tr.detect_data_sheets(wb)

    n = _count_passes(monkeypatch, lambda: tr.detect_data_sheets(wb, "配置表", None))
    assert n == 1, "显式 None 被当成「没传」又探测了一遍（实得 %d 遍枚举）" % n
    # 结果必须与自行探测逐字一致（省的是重复劳动，不是把探测跳过）
    assert tr.detect_data_sheets(wb, "配置表", None) == base == ["普通表"]

    # 对照：真·没传时才该自行探测（否则上面那条断言就恒真了）
    n_unset = _count_passes(monkeypatch, lambda: tr.detect_data_sheets(wb))
    assert n_unset >= 3, "不传参数时本应自行探测配置/天气（实得 %d 遍）" % n_unset


def test_weather_fallback_name_from_scores_without_extra_enumeration(monkeypatch):
    """有 scores 时回退取表名不得再枚举一遍（_names_from_scores 与 _all_names 等价）。"""
    monkeypatch.setattr(tr, "_config_hits", lambda ws: 0)
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 0)
    wb = _ScoreBook(["普通表", tr._WEATHER_FALLBACK])
    scores = tr.score_sheets(wb)

    n = _count_passes(monkeypatch, lambda: tr.detect_weather_sheet(wb, scores=scores))
    assert n == 0, "回退分支又枚举了一遍（实得 %d 遍）" % n
    assert tr.detect_weather_sheet(wb, scores=scores) == tr._WEATHER_FALLBACK

    # 对照：不传 scores 时必须自行枚举 —— 证明上一条不是「分支根本没进」
    assert _count_passes(monkeypatch, lambda: tr.detect_weather_sheet(wb)) >= 2


# ---------------------------------------------------------------------------
# 六之四、§320 结构拆分后仍须成立的**分层纪律**（行为判据，不测文件结构）
#
# 指纹读取层已下沉到 `core/template_fingerprint.py`；`_is_config_sheet` /
# `_is_weather_sheet` 薄壳与 `score_sheets` 留在 `template_recog`，并按**模块名**
# 解析 `_config_hits` / `_weather_hits`。这一条守的就是那个绑定：一旦有人把薄壳也
# 搬走，下面这个 patch 就打不中 —— 而**其它多条用例都靠同一个 patch 控制命中数**，
# 打不中时会「照常绿但测的不是被测物」（本仓头号假绿形态）。
# ---------------------------------------------------------------------------

def test_fingerprint_split_keeps_patch_seam(monkeypatch):
    """patch `template_recog._config_hits` ⇒ `_is_config_sheet` 与 `score_sheets` 必须跟着变。"""
    monkeypatch.setattr(tr, "_config_hits", lambda ws: 9)
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 0)

    assert tr._is_config_sheet(_ScoreSheet("任意表")) is True, \
        "薄壳没走 patch 后的绑定 ⇒ 拆分把判据的「控制点」搬丢了"
    assert tr._is_weather_sheet(_ScoreSheet("任意表")) is False

    got = tr.score_sheets(_ScoreBook(["任意表"]))
    assert got["config"] == [("任意表", 9)], got
    assert got["weather"] == [("任意表", 0)], got


def test_fingerprint_module_does_not_import_sheet_enumeration():
    """指纹层不得依赖工作簿枚举层（否则是环；枚举层要 patch 计数，环会打断它）。"""
    from monitor_tool.core import template_fingerprint as tf

    assert not hasattr(tf, "_iter_sheets"), "指纹层出现了 _iter_sheets ⇒ 分层被破坏"
    assert tf._config_hits is not None and tf._weather_hits is not None


# ---------------------------------------------------------------------------
# 七、§337 用分数快照判「是不是数据表」：省一次全表实算，但不得丢「没验过」的信号
#
# 背景（profile 实测，10 表真模板）：`_read_recognition` 全程 625ms 里
# S1 `score_sheets` 281ms + S4 `detect_data_sheets` 内部再实算一次 303ms = 93.4%，
# 即**同一批指纹被算了两遍**。改法 = 让 S4 吃 S1 的快照；代价是快照里「打分抛错」
# 与「命中 0」同形（都记 0），照用就会把「没验过」渲染成「这是一张正常数据表」
# ⇒ 因此 `score_sheets(failed_out=...)` 收集失败表名，`detect_data_sheets` 对它们**抛错**，
# 且**没给 failed 时一律回落实算**（fail-closed：没说清就不敢用快照）。
# ---------------------------------------------------------------------------

def _count_fingerprint_calls(monkeypatch, fn):
    """数一次调用链里 `_config_hits` / `_weather_hits` 各被调了几次。"""
    cfg_calls: list[int] = []
    wx_calls: list[int] = []
    cur_cfg = tr._config_hits
    cur_wx = tr._weather_hits

    def cnt_cfg(ws):
        cfg_calls.append(1)
        return cur_cfg(ws)

    def cnt_wx(ws):
        wx_calls.append(1)
        return cur_wx(ws)

    monkeypatch.setattr(tr, "_config_hits", cnt_cfg)
    monkeypatch.setattr(tr, "_weather_hits", cnt_wx)
    fn()
    return len(cfg_calls), len(wx_calls)


def test_data_sheets_scores_path_skips_fingerprint_recompute(monkeypatch):
    """传 scores + failed ⇒ 判定阶段**一次**指纹都不再实算，且结果与不传逐字相等。"""
    _patch_scorers(monkeypatch)
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])
    legacy = tr.detect_data_sheets(wb, "配置表", "天气查询")
    scores = tr.score_sheets(wb)

    cc, wc = _count_fingerprint_calls(monkeypatch, lambda: tr.detect_data_sheets(
        wb, "配置表", "天气查询", scores=scores, failed=set()))
    assert (cc, wc) == (0, 0), "传了快照仍在实算指纹（cfg=%d wx=%d）" % (cc, wc)
    assert tr.detect_data_sheets(
        wb, "配置表", "天气查询", scores=scores, failed=set()) == legacy == ["普通表"]

    # 对照：不传快照时本应实算 —— 否则上面那条「0 次」断言是恒真的
    cc2, wc2 = _count_fingerprint_calls(
        monkeypatch, lambda: tr.detect_data_sheets(wb, "配置表", "天气查询"))
    assert cc2 > 0 and wc2 > 0, "不传快照时本应实算（实得 cfg=%d wx=%d）" % (cc2, wc2)


def test_data_sheets_without_failed_falls_back_to_recompute(monkeypatch):
    """给了 scores 却**没**给 failed ⇒ 必须回落实算（fail-closed），结果仍等价。"""
    _patch_scorers(monkeypatch)
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])
    legacy = tr.detect_data_sheets(wb, "配置表", "天气查询")
    scores = tr.score_sheets(wb)

    cc, wc = _count_fingerprint_calls(monkeypatch, lambda: tr.detect_data_sheets(
        wb, "配置表", "天气查询", scores=scores))     # ← 刻意不给 failed
    assert cc > 0 and wc > 0, (
        "没给 failed 却直接用了快照 ⇒ 打分抛错的表会被当成命中 0（实得 cfg=%d wx=%d）"
        % (cc, wc))
    assert tr.detect_data_sheets(wb, "配置表", "天气查询", scores=scores) == legacy


def test_score_sheets_collects_failed_sheets_without_changing_contract(monkeypatch):
    """`failed_out` 收集抛错的表；**返回值契约零变化**（既有调用方不受影响）。"""
    def cfg(ws):
        if ws.Name == "坏表":
            raise RuntimeError("读表失败")
        return 3 if ws.Name == "配置表" else 0

    monkeypatch.setattr(tr, "_config_hits", cfg)
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 2 if ws.Name == "天气查询" else 0)
    wb = _ScoreBook(["配置表", "天气查询", "坏表"])

    failed: list[str] = []
    with_out = tr.score_sheets(wb, failed_out=failed)
    assert failed == ["坏表"], failed
    # 契约不变：仍然只有两个键，且分数口径与不带 failed_out 时逐字相同
    assert with_out == tr.score_sheets(wb)
    assert set(with_out) == {"config", "weather"}
    assert with_out["config"] == [("配置表", 3), ("天气查询", 0), ("坏表", 0)]


def test_data_sheets_raises_on_failed_sheet(monkeypatch):
    """`failed` 里的表必须**抛错**，不得静默当普通数据表（「没验」≠「满足」）。"""
    monkeypatch.setattr(tr, "_config_hits",
                        lambda ws: (_ for _ in ()).throw(RuntimeError("读表失败")))
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 0)
    wb = _ScoreBook(["配置表", "普通表"])

    failed: list[str] = []
    scores = tr.score_sheets(wb, failed_out=failed)
    assert failed == ["配置表", "普通表"], failed
    with pytest.raises(RuntimeError, match="指纹失败"):
        tr.detect_data_sheets(wb, None, None, scores=scores, failed=set(failed))


def test_build_view_with_failed_skips_recompute_and_stays_equivalent(monkeypatch):
    """`build_view(failed=...)` 省掉实算，且快照逐字段与旧路径相等（非空前提）。"""
    _patch_scorers(monkeypatch)
    monkeypatch.setattr(tc, "_read_headers", lambda wb, name, ncol=60: [])
    wb = _ScoreBook(["配置表", "天气查询", "普通表"])

    legacy = tc.build_view(wb, daily_provided=True, daily_readable=True)
    failed: list[str] = []
    scores = tr.score_sheets(wb, failed_out=failed)
    cc, wc = _count_fingerprint_calls(monkeypatch, lambda: tc.build_view(
        wb, daily_provided=True, daily_readable=True, scores=scores, failed=set(failed)))

    assert (cc, wc) == (0, 0), "build_view 传了快照仍在实算（cfg=%d wx=%d）" % (cc, wc)
    got = tc.build_view(wb, daily_provided=True, daily_readable=True,
                        scores=scores, failed=set(failed))
    assert got == legacy
    # 先证明两边都真定位到东西（防「两边都空却相等」的恒真）
    assert legacy.config_sheet == "配置表" and legacy.weather_sheet == "天气查询"
    assert legacy.data_sheets == ("普通表",)


def test_build_view_failed_sheet_still_marks_unverified(monkeypatch):
    """新路径（吃快照）也必须标「未验证」——冒泡语义不得因为省算而丢失。"""
    monkeypatch.setattr(tr, "_config_hits",
                        lambda ws: (_ for _ in ()).throw(RuntimeError("读表失败")))
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 0)
    wb = _ScoreBook(["配置表", "普通表"])

    failed: list[str] = []
    scores = tr.score_sheets(wb, failed_out=failed)
    view = tc.build_view(wb, scores=scores, failed=set(failed))
    assert view.unverified, "吃快照的路径把「读不出来」静默当成了普通数据表"


# ---------------------------------------------------------------------------
# 八、run_all_tests 的退出码契约垫片（本仓约定，勿删）
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# ============================================================================
# §438 算子级变异扩面：指纹读取层的形状/边界
# ============================================================================

def test_norm_com_block_single_cell_none_only_for_one_by_one():
    """全空单格只有 **1×1** 才能规范成 [[None]]；1×N / N×1 必须交回逐格。"""
    assert tf._norm_com_block(None, 1, 2) is None
    assert tf._norm_com_block(7, 1, 2) is None


def test_norm_com_block_flat_column_requires_exact_size():
    """扁平一维当单列时，长度必须**恰好**等于 max_row；短了要交回逐格。"""
    assert tf._norm_com_block((1, 2, 3), 3, 1) == [[1], [2], [3]]
    assert tf._norm_com_block((1, 2), 3, 1) is None


def test_read_com_block_handles_one_by_one():
    """1×1 也必须走批量读（`max_row < 1` 写成 `<= 1` 会让它退化成逐格兜底）。"""
    ws = _SheetWithRange("S", {(1, 1): "x"})
    assert tf._read_com_block(ws, 1, 1) == [["x"]]


def test_openpyxl_getter_bounds_include_first_row_and_col():
    """openpyxl 闭包的边界是 **1-based 含端点**；`<` 写反会让 (1,1) 读成 None。"""
    class _IterWs:
        def iter_rows(self, **_kw):
            return iter([[10, 20], [30, 40]])

    get = tf._make_cell_getter(_IterWs(), 2, 2)
    assert get(1, 1) == 10
    assert get(2, 2) == 40
    assert get(0, 1) is None and get(1, 0) is None


def test_weather_hits_counts_non_none_header():
    """行 1 有天气关键词必须计命中（`v is None` 写反会让命中恒 0）。"""
    ws = _SheetWithRange("S", {(1, 1): "天气"})
    assert tf._weather_hits(ws) >= 1


def test_norm_com_block_flat_row_requires_exact_width():
    """扁平一维当单行时，长度必须**恰好**等于 max_col；短了要交回逐格。"""
    assert tf._norm_com_block((1, 2), 1, 3) is None


def test_read_com_block_accepts_normal_shape():
    """正常尺寸（≥2 行/列）必须**真的批量读**，不许退化成逐格。

    ⚠ `max_row < 1 or max_col < 1` 写成 `max_row > 1 ...` 会让**所有常规尺寸**返回 None
      ⇒ 每次都回退逐格读（真机代价：每表每轮多几万次属性访问，正是批量化要解决的问题），
      而结果看起来完全正确 ⇒ 只有性能退回，没有报错。
    """
    ws = _SheetWithRange("normal", {(r, c): r * 10 + c for r in range(1, 4) for c in range(1, 4)})
    got = tr._read_com_block(ws, 3, 3)
    assert got is not None, "3×3 是常规尺寸，必须批量读"
    assert got[0][0] == 11, "第 1 行第 1 列的值必须读回来"
