# -*- coding: utf-8 -*-
"""``core/chart_rows.py`` **在线**路径（``apply_series_rows``）的判别力守卫。

背景（2026-10-23 · 三方审查 F3）
--------------------------------
测试者视角审查抓出：``chart_rows.apply_series_rows`` **在生产路径上，却零用例** ——
而它的**形状 bug 恰好在 2026-10-22 复发过一次**（行 1 的 ``Range.Value2`` 返回
**1×N 二维数组**，直接展平会把 N 个值压成 1 个 ⇒ 永远只认出第 1 列 ⇒
「真日期列不足 2 列」⇒ 时程源行同步**从来没真正生效过**）。

⇒ 本套件把「形状」与「旁路纪律」两类**与业务语义无关**的判据钉死：

  ① **形状**：行 1 必须读回**全部**列（1×N 二维数组要按形状展平）；
  ② **旁路**：缺工作簿 / 缺日报表 / 无图表引用 / 表不在工作簿 / 日期列不足 2 /
     无「累计变量」列 ⇒ 一律走 ``skipped``，**绝不抛异常**（诊断不得挡主链路）；
  ③ **写入计数**：横轴行写新列日期、数值行写分析区的值、``written`` 计数对得上；
  ④ **唯一解**：同一个分析区行**不得**被两个时程行复用（否则两个点会串到同一行）。

⚠ **刻意不固化**「基线列 ↔ 累计变量列」的**业务语义**（哪个值写进哪一列）：
那一层依赖真实模板的版式约定，尚未经真机复核 ⇒ 只固化**机械行为**，
避免把一个待复核的语义固化成"事实"（那会让后来的修复变成"改测试"）。
"""
from __future__ import annotations

import ast
import datetime
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from test_run_core_fake import FakeSheet  # noqa: E402

from monitor_tool.core import chart_rows as cr  # noqa: E402
from monitor_tool.core import sampling_wiring as sw  # noqa: E402

SHEET = "墙顶水平位移"


class _FakeWb:
    """最小 COM 工作簿替身：``Worksheets`` 可调用且有 ``Count``。

    ⚠ COM 集合**既能按序号取、也能按表名取**（``wb.Worksheets("表名")``），
    而生产代码两处都用了（识别层按序号、在线路径按表名）⇒ 替身必须两样都支持。
    """

    def __init__(self, sheets):
        self._sheets = list(sheets)

        class _S:
            def __init__(self, items):
                self._items = items
                self.Count = len(items)

            def __call__(self, key):
                if isinstance(key, int):
                    return self._items[key - 1]
                for it in self._items:
                    if str(it.Name) == str(key):
                        return it
                raise KeyError(key)

        self.Worksheets = _S(self._sheets)


class _Ctx:
    """``apply_series_rows`` 需要的最小 ctx。"""

    def __init__(self, wb, daily_path="C:/x/日报表.xlsm", template_path="C:/x/汇总表.xlsm"):
        self.wb = wb
        self.daily_path = daily_path
        self.template_path = template_path


def _grid_sheet() -> FakeSheet:
    """一张满足"在线路径"全部前置条件的表。

    版式（与真实模板同构的**最小子集**）::

        行1: 点号 | (空) | 2020-08-06 | 2020-08-07 | 累计变量
        行2: (横轴行)  基线列 = 日期      |            |
        行3:         基线列 = 1.5         |            | 累计变量列 = 1.5
        行4:         基线列 = 2.5         |            | 累计变量列 = 2.5
    """
    g = {
        (1, 1): "点号",
        (1, 3): datetime.datetime(2020, 8, 6),
        (1, 4): datetime.datetime(2020, 8, 7),
        (1, 5): "累计变量",
        # 横轴行：基线列里放日期（COM 里日期格读回就是 datetime）
        (2, 3): datetime.datetime(2020, 8, 6),
        (2, 5): -0.39,
        # 数据行
        (3, 3): 1.5, (3, 5): 1.5,
        (4, 3): 2.5, (4, 5): 2.5,
    }
    return FakeSheet(SHEET, g)


def _patch_refs(monkeypatch, rows):
    """打桩"日报表图表引用"读取（那一层有独立覆盖；本套件只验 COM 侧）。"""
    monkeypatch.setattr(cr, "chart_rows_of_summary",
                        lambda daily, tpl: {SHEET: set(rows)})


# --------------------------------------------------------------------------- #
# ① 形状（2026-10-22 复发过的那个坑）
# --------------------------------------------------------------------------- #
def test_header_row_reads_every_column_of_a_1xN_block() -> None:
    """行 1 的 ``Range.Value2`` 是 **1×N 二维数组** ⇒ 必须读回**全部**列。

    ⚠ 展平错了 ⇒ 永远只认出第 1 列 ⇒ 「真日期列不足 2 列」⇒
    时程源行同步**从来没真正生效过**（2026-10-22 实测）。
    """
    ws = _grid_sheet()
    vals, forms = cr._com_header_row(ws, 5, 4)
    assert vals.get(3) == datetime.datetime(2020, 8, 6), vals
    assert vals.get(4) == datetime.datetime(2020, 8, 7), vals
    assert vals.get(5) == "累计变量", vals
    assert len([v for v in vals.values() if v is not None]) >= 4, vals


# --------------------------------------------------------------------------- #
# ② 旁路（诊断不得挡主链路）
# --------------------------------------------------------------------------- #
def test_no_workbook_is_skipped_not_raised() -> None:
    """没有工作簿 ⇒ 走 ``skipped``，不抛异常。"""
    out = cr.apply_series_rows(_Ctx(None))
    assert out["written"] == 0
    assert out["skipped"], out


def test_no_daily_path_is_skipped_not_raised() -> None:
    """没有日报表路径 ⇒ 走 ``skipped``，不抛异常。"""
    out = cr.apply_series_rows(_Ctx(_FakeWb([_grid_sheet()]), daily_path=None))
    assert out["written"] == 0
    assert out["skipped"], out


def test_no_chart_reference_is_skipped_not_raised(monkeypatch) -> None:
    """日报表没有指向本汇总表的图表引用 ⇒ 走 ``skipped``。"""
    monkeypatch.setattr(cr, "chart_rows_of_summary", lambda daily, tpl: {})
    out = cr.apply_series_rows(_Ctx(_FakeWb([_grid_sheet()])))
    assert out["written"] == 0
    assert out["skipped"], out


def test_sheet_missing_in_workbook_is_skipped(monkeypatch) -> None:
    """工作簿里没有那张表 ⇒ 走 ``skipped``（不许抛 KeyError）。"""
    _patch_refs(monkeypatch, [2, 3, 4])
    out = cr.apply_series_rows(_Ctx(_FakeWb([FakeSheet("别的表", {(1, 1): "x"})])))
    assert out["written"] == 0
    assert any("没有表" in s for s in out["skipped"]), out


def test_fewer_than_two_date_columns_is_skipped(monkeypatch) -> None:
    """真日期列不足 2 列 ⇒ 走 ``skipped``（时程图至少要有基线列 + 新列）。"""
    _patch_refs(monkeypatch, [2, 3])
    ws = FakeSheet(SHEET, {(1, 1): "点号", (1, 3): datetime.datetime(2020, 8, 6),
                           (2, 3): 1.0})
    out = cr.apply_series_rows(_Ctx(_FakeWb([ws])))
    assert out["written"] == 0
    assert any("日期列不足 2 列" in s for s in out["skipped"]), out


def test_missing_accumulation_column_is_skipped(monkeypatch) -> None:
    """没有「累计变量」分析列 ⇒ 走 ``skipped``（分析区缺列 ⇒ 无从校准）。"""
    _patch_refs(monkeypatch, [2, 3])
    ws = FakeSheet(SHEET, {(1, 1): "点号",
                           (1, 3): datetime.datetime(2020, 8, 6),
                           (1, 4): datetime.datetime(2020, 8, 7),
                           (2, 3): 1.0, (3, 3): 2.0})
    out = cr.apply_series_rows(_Ctx(_FakeWb([ws])))
    assert out["written"] == 0
    assert any("累计变量" in s for s in out["skipped"]), out


# --------------------------------------------------------------------------- #
# ③ 写入计数
# --------------------------------------------------------------------------- #
def test_axis_row_and_series_rows_are_written(monkeypatch) -> None:
    """横轴行写新列日期、数值行写分析区的值，``written`` 计数对得上。"""
    _patch_refs(monkeypatch, [2, 3, 4])
    ws = _grid_sheet()
    out = cr.apply_series_rows(_Ctx(_FakeWb([ws])))
    assert not out["errors"], out
    assert out["written"] == 3, out
    # 横轴行（第 2 行）的新列 = 新列的表头日期
    assert ws.val(2, 4) == datetime.datetime(2020, 8, 7), ws.val(2, 4)
    # 数据行的列 = 分析区「累计变量」列的值
    assert ws.val(3, 4) == 1.5, ws.val(3, 4)
    assert ws.val(4, 4) == 2.5, ws.val(4, 4)


def test_same_analysis_row_is_not_reused(monkeypatch) -> None:
    """同一个分析区行**不得**被两个时程行复用（否则两个点会串到同一行）。"""
    _patch_refs(monkeypatch, [2, 3, 4, 5])
    ws = _grid_sheet()
    # 第 5 行的基线值与第 3 行相同 ⇒ 若不守"唯一解"，两行会写到同一分析区行
    ws._grid[(5, 3)] = 1.5
    ws._grid[(5, 5)] = 9.9
    out = cr.apply_series_rows(_Ctx(_FakeWb([ws])))
    assert not out["errors"], out
    # 3 个可写：横轴 + 行3 + 行4（行5 因分析区行已被占用而跳过）
    assert out["written"] == 3, out
    assert ws.val(5, 4) is None, "行5 不该被写（分析区行已被行3占用）"


def test_write_failure_is_recorded_not_raised(monkeypatch) -> None:
    """写入失败 ⇒ 进 ``errors``，**不抛异常**（旁路纪律）。

    ⚠ 注入点选在**单元格写值**上（不是读）—— 把 ``Cells`` 整个打掉的话，
    连读表头都会失败，测到的就是另一条分支 ⇒ 假绿。
    """
    _patch_refs(monkeypatch, [2, 3, 4])
    ws = _grid_sheet()
    orig_cells = ws.Cells

    class _BadCell:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            # 委托给内部单元格（``Range`` 需要 ``_r`` / ``_c`` 才能定位）
            return getattr(self._inner, name)

        @property
        def Value2(self):      # noqa: N802 - 对齐 COM 接口命名
            return self._inner.Value2

        @Value2.setter
        def Value2(self, v):   # noqa: N802
            raise RuntimeError("单元格不可写")

    def _cells(r, c):
        return _BadCell(orig_cells(r, c))

    monkeypatch.setattr(ws, "Cells", _cells)
    out = cr.apply_series_rows(_Ctx(_FakeWb([ws])))
    assert out["written"] == 0, out
    assert out["errors"], "写入失败必须进 errors（不许静默吞掉）"
    assert any("写入失败" in e for e in out["errors"]), out["errors"]


# --------------------------------------------------------------------------- #
# 【2026-10-23 · 开发者审查 F3】COM 二维数组展平：**单一事实源**
#
# 缺陷形态：这段"按实际形状展平"的逻辑此前有**两份逐字等价**的实现
# （``core/weather_sync.py::_com_row`` 与 ``core/chart_rows.py::_com_header_row``
# 里的嵌套 ``_flat``），各存一份"形状陷阱"说明 ⇒ **修一处、漏一处**不会有任何告警。
# ⇒ 现统一到 ``core/com_support.py::com_flat_block``，两处调用点都改为**委托**。
#
# 本组用例钉住：① 三种形状的展平口径；② 两个调用点**给同一个假簿读出的结果一致**；
# ③ 反面对照 —— 1×N 形状下**必须能认出第 2 列**（这正是 2026-10-22 复发过的 bug：
# 展平错了就永远只认第 1 列 ⇒ 报「真日期列不足 2 列」⇒ 时程源行同步从来没生效过）。
# --------------------------------------------------------------------------- #
def test_com_flat_block_handles_three_shapes() -> None:
    """展平口径：标量 / 1×N（行）/ N×1（列）三种形状都要认。"""
    from monitor_tool.core.com_support import com_flat_block
    assert com_flat_block(7) == [7], "标量"
    assert com_flat_block([(1, 2, 3)]) == [1, 2, 3], "1×N ⇒ 取第一行"
    assert com_flat_block([(1,), (2,), (3,)]) == [1, 2, 3], "N×1 ⇒ 逐项取首元素"
    assert com_flat_block([]) == [], "空"


def test_com_flat_block_keeps_flat_scalar_list_intact() -> None:
    """【2026-10-23 · 收口回归】一维标量列表必须**原样返回**（不得塌成 1 个）。

    ⚠ 这条是收口时**自己引入又当场揪出**的回归：统一实现若照抄"首元素不是序列
    ⇒ 取首行"的分支，会把 ``[1, 2, 3]`` 变成 ``[1]`` ⇒ **静默丢列**。
    ⇒ 旧口径（两份逐字等价的原实现）对 ``[1, 2, 3]`` 得 ``[1, 2, 3]``，
    收口后必须**行为等价**，否则就是"重构引入的功能倒退"。
    """
    from monitor_tool.core.com_support import com_flat_block
    assert com_flat_block([1, 2, 3]) == [1, 2, 3], "一维标量列表不得被压成 1 个"
    assert com_flat_block(["a", "b"]) == ["a", "b"], "一维字符串列表同理"


def test_both_call_sites_agree_and_see_column_two() -> None:
    """两个调用点读**同一个 1×N 假簿** ⇒ 结果一致，且**都能认出第 2 列**。

    ⚠ 「都能认出第 2 列」是关键：展平错成"只取第 1 个"时，
    日期列识别会退化成「真日期列不足 2 列」⇒ 时程源行同步**静默失效**。
    """
    from monitor_tool.core import chart_rows as cr2
    from monitor_tool.core import weather_sync as ws2

    class _Range:
        """假 Range：Value2 返回 **1×N**（真实 COM 的形状）。"""

        def __init__(self, cells):
            self._cells = cells

        @property
        def Value2(self):      # noqa: N802 - 对齐 COM 接口命名
            return (tuple(self._cells),)   # 1×N 二维数组

    class _Sheet:
        Name = "T"

        def Cells(self, r, c):   # noqa: N802 - 对齐 COM 接口命名
            return (r, c)

        def Range(self, a, b):   # noqa: N802 - 对齐 COM 接口命名
            return _Range([1, 2, 3, 4])

    sheet = _Sheet()
    row = ws2._com_row(sheet, 1, 4)
    assert row == [1, 2, 3, 4], "天气表读行必须拿到全部 4 列：%r" % (row,)
    vals, _forms = cr2._com_header_row(sheet, 4, 4)
    assert vals.get(2) == 2, "时程表读表头必须认得第 2 列：%r" % (vals,)
    assert vals.get(4) == 4, vals
    # 两个调用点对**同一个簿**给出一致的第一行内容（单一事实源 ⇒ 不会各说各话）
    assert list(vals.values())[:4] == row[:4], (vals, row)


# --------------------------------------------------------------------------- #
# ⑤ 【2026-10-29 · §129 N12】日期序列号区间**只有一个口径**（本模块不再自带 60000）
# --------------------------------------------------------------------------- #

def test_n12_date_header_interval_matches_the_single_source() -> None:
    """`chart_rows._is_date_header` 与**单源** `sampling_wiring._is_date_value` 逐点一致。

    ⚠ 判据是**行为**（同一批取值两边给同一个是/否），不是"读源码里的数字"（ADR-6）。
      N12 的事发形态是本模块自带 `_SERIAL_HI = 60000` 而单源是 80000 ⇒ 序列号落在
      60000~80000（约 **2064-06 之后**）那一段两边**结论相反**（宏认是日期、这里认不是
      ⇒ 「真日期列不足 2 列」⇒ 时程源行静默 skip）。下面的网格把那段整段覆盖住 ⇒
      把上界改回 60000 立刻红。
    """
    for v in (None, True, False, 0, -1, 19999, 20000, 20001, 44049, 59999,
              60000, 60001, 70000, 79999, 80000, 80001, 90000,
              datetime.datetime(2020, 8, 6), datetime.date(2020, 8, 6)):
        assert cr._is_date_header(v) is sw._is_date_value(v), \
            "第 %r 列两种口径给出相反结论（N12 就是这个洞）" % (v,)
    # 数字**字符串**是 `chart_rows` 独有的一支（openpyxl 读回 '44049'）⇒ 同区间
    for s in ("19999", "20000", "20001", "60001", "70000", "79999", "80000"):
        assert cr._is_date_header(s) is sw._is_date_value(int(s)), s
    # 公式表头（生成列 `=NT2`）永远不是日期列 —— 与区间无关的一条既有口径
    assert cr._is_date_header(70000, "=$NT$2") is False


def test_n12_serial_boundaries_are_literals_not_derived() -> None:
    """开区间边界用**字面量**写死：``20000`` / ``80000`` 本身**不是**日期。

    ⚠ 刻意**不**从 `sampling_wiring.DATE_SERIAL_MIN/MAX` 派生 —— 与 §128 · N1 同一手法：
      派生 ⇒ 单源被改成 80001 时这条照样绿（判据跟着一起动 = 没有判据）。
      写死 ⇒ 谁动单源那两个数，本条当场红 ⇒ 逼他把宏口径与三处消费者一起看。
    """
    assert cr._is_date_header(20000) is False
    assert cr._is_date_header(80000) is False
    assert cr._is_date_header(20001) is True
    assert cr._is_date_header(79999) is True
    assert cr._is_date_header("79999") is True
    assert cr._is_date_header("80000") is False
    assert cr._is_date_header(60000) is True, "60000 在开区间内 ⇒ 认（N12 前的旧口径不认）"
    assert cr._is_date_header(60001) is True, "2064-06 之后必须认（N12 的实效段）"


def test_n12_chart_rows_has_no_own_serial_literals() -> None:
    """结构判据（AST，不读源码字面）：区间来自单源，本模块**没有**第二处数字。

    ⚠ 为什么不能只靠上面的"逐点一致"：把 `_SERIAL_HI` 写成 `80000`（与单源**同值**的
      第二处定义）在行为上看不出来，但它就是 N12 的复发形态 —— 下次只改一处 ⇒ 又分叉。
      ⇒ 这里钉"来自 import"而不是"数值相等"。
    """
    tree = ast.parse(Path(cr.__file__).read_text(encoding="utf-8"))
    _MOD = "monitor_tool.core.sampling_wiring"
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == _MOD:
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.Import):
            names.update(a.name for a in node.names if a.name == _MOD)
    assert _MOD in names or {"DATE_SERIAL_MIN", "DATE_SERIAL_MAX"} <= names, \
        "区间不再是 import ⇒ 大概率又抄了一份字面量"
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if (isinstance(target, ast.Name)
                    and target.id in ("_SERIAL_LO", "_SERIAL_HI")
                    and isinstance(node.value, ast.Constant)):
                raise AssertionError(
                    "%s 被重新定义成字面量 %r ⇒ 第二处口径（N12 复发）"
                    % (target.id, node.value.value))


def _serial_grid(serial_lo: int, serial_hi: int) -> FakeSheet:
    """同 ``_grid_sheet``，但行 1 的日期表头是**序列号**（不是日期对象）。"""
    return FakeSheet(SHEET, {
        (1, 1): "点号",
        (1, 3): serial_lo, (1, 4): serial_hi,
        (1, 5): "累计变量",
        (2, 3): datetime.datetime(2020, 8, 6),
        (2, 5): -0.39,
        (3, 3): 1.5, (3, 5): 1.5,
        (4, 3): 2.5, (4, 5): 2.5,
    })


def test_n12_future_date_headers_reach_the_written_rows(monkeypatch) -> None:
    """端到端（**产物级**）：表头是 60000~80000 段序列号 ⇒ 源行照样写对。

    ⚠ 为什么单独一条：区间判错在单元级只是"是/否"，在产物级是**整条时程同步失效**
      （识别不到 2 个日期列 ⇒ `skipped` ⇒ 日报表图表引用停在旧行号）。
      同一条里带**区间外**的对照（90000 ⇒ 必须不认 ⇒ 走 skipped）⇒ 本条不是恒真：
      把区间写成"任何数字都算"也会红。
    """
    _patch_refs(monkeypatch, [2, 3, 4])
    ws = _serial_grid(75000, 75001)
    out = cr.apply_series_rows(_Ctx(_FakeWb([ws])))
    assert not out["errors"], out
    assert out["skipped"] == [], "2064 年后的日期表头必须认得出是日期列：%r" % (out,)
    assert out["written"] == 3, out
    assert ws.val(2, 4) == 75001, "横轴行写的是新列表头（序列号原样）"
    assert ws.val(3, 4) == 1.5 and ws.val(4, 4) == 2.5, out

    _patch_refs(monkeypatch, [2, 3, 4])
    ws_far = _serial_grid(90000, 90001)
    out_far = cr.apply_series_rows(_Ctx(_FakeWb([ws_far])))
    assert out_far["written"] == 0, out_far
    assert any("真日期列不足 2 列" in s for s in out_far["skipped"]), \
        "区间外的数字不该被当成日期列 ⇒ 对照必须成立"



# --------------------------------------------------------------------------- #
# ③ ``chart_rows_of_summary`` 本身（§416 · 算子级变异扩面时补）
#
# 此前整段逻辑**零判据**：本文件其余用例都把 `chart_rows_of_summary` 打桩掉，
# 因为它的输入是日报表 zip（外链 + 图表 XML）。而"读错行号"的后果是**曲线画到别的行**
# —— 用户看到的是"这期数据位置不对"，且没有任何报错。
#
# 夹具用**最小 zip**：`xl/externalLinks/_rels/externalLink<N>.xml.rels` 提供
# `[N]` 序号 → 目标文件名，`xl/charts/chart*.xml` 提供 `<c:f>` 里的引用串。
# --------------------------------------------------------------------------- #
def _daily_zip(tmp_path, *, links, charts, extra=None):
    """造一份只含"外链 + 图表"的最小日报表 zip。"""
    import zipfile

    p = tmp_path / "日报表.xlsm"
    with zipfile.ZipFile(str(p), "w") as z:
        for idx, target in links.items():
            z.writestr(
                "xl/externalLinks/_rels/externalLink%d.xml.rels" % idx,
                '<Relationships><Relationship Id="rId1" Target="%s"/></Relationships>'
                % target)
        for name, xml in charts.items():
            z.writestr(name, xml)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return str(p)


def _chart(*formulas):
    return ("<c:chartSpace><c:chart><c:plotArea>%s</c:plotArea></c:chart></c:chartSpace>"
            % "".join("<c:ser><c:val><c:numRef><c:f>%s</c:f></c:numRef></c:val></c:ser>"
                      % f for f in formulas))


def test_chart_rows_reads_rows_of_the_target_summary(tmp_path):
    """指向本汇总表的外链对应图表：把 ``$C$9:$NE$11`` 展开成 {9, 10, 11}，单格引用取 1 行。

    判别力：`target is None` 写成 `is not None` ⇒ 找到目标时反而返回空映射
    （整条时程修复静默不生效）；`if not mm: continue` 去掉 `not` ⇒ 非引用的
    `<c:f>`（命名区域）会让 `mm.group(1)` 抛 AttributeError，整张表报错。
    """
    daily = _daily_zip(
        tmp_path,
        links={1: "\\server\\工作\\汇总表.xlsm"},
        charts={"xl/charts/chart1.xml": _chart(
            "[1]墙顶水平位移!$C$9:$NE$11",
            "[1]墙顶水平位移!$C$20",
            "[1]命名区域",                      # 形态不符 ⇒ 必须跳过而不是崩
        )},
    )
    got = cr.chart_rows_of_summary(daily, "汇总表.xlsm")
    assert got == {"墙顶水平位移": {9, 10, 11, 20}}, got


def test_chart_rows_ignores_links_to_other_workbooks(tmp_path):
    """``[N]`` 序号必须**对上指向本汇总表的那一条外链**；别的簿的图表不得算进来。

    判别力：`int(mm.group(1)) != target` 写成 `==` ⇒ 恰好反过来 ——
    别的簿的行被写进来、本簿的行被丢掉（曲线画到完全不相关的行）。
    """
    daily = _daily_zip(
        tmp_path,
        links={1: "别的工作簿.xlsm", 2: "汇总表.xlsm"},
        charts={"xl/charts/chart1.xml": _chart(
            "[1]墙顶水平位移!$C$30",
            "[2]墙顶水平位移!$C$40",
        )},
    )
    got = cr.chart_rows_of_summary(daily, "汇总表.xlsm")
    assert got == {"墙顶水平位移": {40}}, got


def test_chart_rows_only_reads_chart_parts(tmp_path):
    """只有 ``xl/charts/chart*.xml`` 是图表部件；``style1.xml`` 里同形的 `<c:f>` 不算。

    判别力：`startswith(...) and endswith(".xml")` 写成 `or` ⇒ 任何
    ``xl/charts/`` 下的 XML（样式、colors、chart1.xml.rels）都被当图表解析
    ⇒ 把样式里偶然出现的引用串写进行集合。
    """
    daily = _daily_zip(
        tmp_path,
        links={1: "汇总表.xlsm"},
        charts={"xl/charts/chart1.xml": _chart("[1]墙顶水平位移!$C$9")},
        extra={"xl/charts/style1.xml": _chart("[1]墙顶水平位移!$C$77")},
    )
    got = cr.chart_rows_of_summary(daily, "汇总表.xlsm")
    assert got == {"墙顶水平位移": {9}}, got


# --------------------------------------------------------------------------- #
# 【§456】COM 适配层：错误归因 / 依赖可用性 / 晚期绑定 / 单元初始化
#
# 背景：`core/com_support.py` 是**所有** COM 调用的入口（晚期绑定、单元初始化、
# 错误码翻译、形状展平）。此前只有 `com_flat_block` 有判据，其余四条行为只被
# 「生产路径上偶然跑到」覆盖 ⇒ 变异审计 5/12。这里按**行为**钉住：
#   ① 错误归因优先取 `args[0]`（而不是 hresult），空 args 必须短路；
#   ② `HAS_COM` 两个方向都要给出**对的**语义（有 COM ⇒ 依赖不是 None / 晚期绑定真装上）；
#   ③ `com_initialized` 的 yield 值必须如实（有 COM ⇒ True）；
#   ④ 畸形（长短不齐）二维块按"取首行"回落，不得把列串起来。
# --------------------------------------------------------------------------- #
def _com_support():
    """取被测模块（延迟 import：本文件其它用例不依赖 pywin32）。"""
    from monitor_tool.core import com_support
    return com_support


def test_com_error_hint_prefers_args_code_over_hresult() -> None:
    """归因取 ``args[0]``；`hresult` 只在 **args 里没有码**时才用。

    ⚠ 判反的后果：同一个异常带两个码（args 里的真实码 + 属性 hresult）时，
      会把用户引到**另一条**处置建议上（例如把"WPS 正忙"报成"连接已断开"）。
    """
    cs = _com_support()
    codes = list(cs.COM_ERROR_HINTS)
    first, second = codes[0], codes[1]

    class _Exc(Exception):
        hresult = second

    assert cs.com_error_hint(_Exc(first)) == cs.COM_ERROR_HINTS[first], \
        "args[0] 是真实码 ⇒ 必须按它归因，不许被 hresult 覆盖"
    assert cs.com_error_hint(Exception()) == "", "args 为空必须短路，不得索引 args[0]"
    assert cs.com_error_hint(Exception(123456)) == "", "未知码不臆造"


def test_com_error_hint_falls_back_to_hresult() -> None:
    """args 里没有码时，`hresult` 属性仍要能命中（回退方向不能丢）。"""
    cs = _com_support()
    code = next(iter(cs.COM_ERROR_HINTS))

    class _Exc(Exception):
        hresult = code

    assert cs.com_error_hint(_Exc()) == cs.COM_ERROR_HINTS[code]


def test_com_support_dependency_flags_match_environment() -> None:
    """`HAS_COM` 两个方向都必须与**依赖实际可用性**一致，且行为随之分派。

    ⚠ 判反的后果（两个方向都是真事故）：
      · 有 COM 却把 `win32com` 置成 None ⇒ 运行功能整段失效，且报「未安装 pywin32」；
      · 无 COM 却认为可用 ⇒ 首次调用 COM 才崩，错误点离根因很远。
    """
    cs = _com_support()
    if cs.HAS_COM:
        assert cs.win32com is not None
        assert cs.pythoncom is not None
        assert cs.ensure_late_binding() is True, "有 COM ⇒ 晚期绑定必须真的装上"
        with cs.com_initialized() as ok:
            assert ok is True, "有 COM ⇒ 必须如实回报已就绪"
    else:
        assert cs.win32com is None
        assert cs.pythoncom is None
        assert cs.ensure_late_binding() is False, "无 COM ⇒ 静默 False，不得抛"
        with cs.com_initialized() as ok:
            assert ok is False, "无 COM ⇒ 如实回报未就绪（不许假装成功）"


def test_com_flat_block_ragged_rows_take_first_row() -> None:
    """长短不齐的畸形二维块 ⇒ 回落"取首行"，不得把各列串起来。

    ⚠ 判反的后果：`[[1,2],[3]]` 被当成 N×1 逐行取首 ⇒ `[1,3]` ⇒ 表头/数据错位。
    """
    cs = _com_support()
    assert cs.com_flat_block([[1, 2], [3]]) == [1, 2]


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    raise SystemExit(pytest.main([__file__, "-v"]))
