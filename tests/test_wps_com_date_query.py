# -*- coding: utf-8 -*-
"""``wps_com`` 的日期解析 / 查询日期 / 重试耗尽语义（2026-10-22）。

背景（覆盖率口径诚实化轮）
--------------------------
2026-10-22 把 `wps_com.py` 从覆盖率**分母**里放回（它此前被 omit 掉 ⇒ 报出去的
覆盖率因此虚高约 9 个百分点）⇒ 实测该文件真实覆盖率只有 **48.86%**，
且缺口集中在**最要命的语义**上：

* ``_to_date``（Excel 日期值 → date）：此前**只测过字符串形态**；
  而 COM/WPS 读回来的日期列通常是**序列号**（int/float）⇒ 序列号分支、
  datetime 分支、None 分支、``s[:10]`` 兜底**全未测**。
  解析口径错了 ⇒ 期号判错 ⇒ 报表封面与数据对不上。
* ``_get_query_date``（天气表 → 查询日期）：**整个函数零覆盖** ——
  它决定 PDF 封面的期号。
* ``_safe_com_op`` 的**重试耗尽**路径（`break` → `raise last_exc`）
  与**防御分支**（重试循环异常退出但无异常对象）未测 —— 前者是"WPS 一直忙"的真实结局，
  后者一旦触发就是**静默吞掉**一次异常。

本套件用**假对象**（**不碰真机 WPS**）把这些语义钉死，每条用例都指名**期号**，
以免"测了但没测对口径"。
"""
from __future__ import annotations

import io
import os
import sys
from contextlib import redirect_stdout
from datetime import date, datetime

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

#: Excel 序列号基准日（与 ``wps_com._to_date`` 同口径）
_EXCEL_EPOCH = date(1899, 12, 30)


class _BusyError(Exception):
    """模拟 WPS 忙导致的 RPC_E_CALL_REJECTED（与既有套件同款 hresult）。"""

    hresult = -2147418111


class _FakeCell:
    """COM 的 ``Range.Value`` 是**属性**（不是方法）—— 这里必须照抄，否则读出来的是
    一个 bound method ⇒ 下游 ``str(hv)`` 永远不含「日期」⇒ 定位不到日期列。"""

    def __init__(self, grid: dict, r: int, c: int) -> None:
        self._grid = grid
        self._r = r
        self._c = c

    @property
    def Value(self):                 # noqa: N802 - 模拟 COM 的属性访问
        return self._grid.get((self._r, self._c))


class _FakeRange:
    def __init__(self, cols: int, rows: int) -> None:
        self.Columns = type("C", (), {"Count": cols})()
        self.Rows = type("R", (), {"Count": rows})()


class _FakeSheet:
    def __init__(self, grid: dict, cols: int, rows: int) -> None:
        self._grid = grid
        self.UsedRange = _FakeRange(cols, rows)

    def Cells(self, r: int, c: int):    # noqa: N802 - 模拟 COM 的方法
        return _FakeCell(self._grid, r, c)


class _FakeWorkbook:
    """``wb.Worksheets(name)`` 的最小替身。"""

    def __init__(self, sheets: dict, boom: bool = False) -> None:
        self._sheets = sheets
        self._boom = boom

    def Worksheets(self, name):          # noqa: N802 - 模拟 COM 的方法
        if self._boom:
            raise RuntimeError("COM 断了")
        return self._sheets[name]


# --------------------------------------------------------------------------- #
# _to_date：Excel 日期值 → date
# --------------------------------------------------------------------------- #

def test_to_date_none_is_none():
    """空值 → None（**不得**当成 1899-12-30 那个假日期）。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._to_date(None) is None


def test_to_date_datetime_object():
    """datetime 对象 → 其日期部分。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._to_date(datetime(2026, 10, 22, 13, 45)) == date(2026, 10, 22)


def test_to_date_excel_serial_number():
    """**序列号**（COM 读回来的真实形态）→ 对应日期。

    ⚠ 这是此前完全没测、却最常走的分支：WPS 的日期列读回来是 double 序列号。
    """
    import monitor_tool.wps.wps_com as wc

    serial = (date(2026, 10, 22) - _EXCEL_EPOCH).days
    assert wc._to_date(serial) == date(2026, 10, 22)
    assert wc._to_date(float(serial)) == date(2026, 10, 22)


def test_to_date_serial_out_of_range_is_none():
    """越界序列号 → None（不得抛异常打断调用链）。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._to_date(1e12) is None


@pytest.mark.parametrize("text,expect", [
    ("2026-10-22", date(2026, 10, 22)),
    ("2026/10/22", date(2026, 10, 22)),
    ("2026.10.22", date(2026, 10, 22)),
    ("2026年10月22日", date(2026, 10, 22)),
    ("2026-10-22 13:45:00", date(2026, 10, 22)),
    ("10/22/2026", date(2026, 10, 22)),
    ("22/10/2026", date(2026, 10, 22)),
])
def test_to_date_string_formats(text, expect):
    """七种字符串形态都要解析到**同一个期号**。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._to_date(text) == expect


def test_to_date_string_with_prefix_uses_first_ten():
    """带前后缀的串：按 ``s[:10]`` 兜底解析。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._to_date("2026-10-22 13:45:00 (北京时间)") == date(2026, 10, 22)


def test_to_date_garbage_is_none():
    """无法解析的串 → None（**不得**猜一个日期）。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._to_date("不是日期") is None
    assert wc._to_date("") is None


def test_to_date_unsupported_type_is_none():
    """其它类型 → None。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._to_date(object()) is None


# --------------------------------------------------------------------------- #
# _get_query_date：天气表 → 查询日期（PDF 封面的期号来源）
# --------------------------------------------------------------------------- #

def _weather_book(grid: dict, cols: int, rows: int) -> _FakeWorkbook:
    return _FakeWorkbook({"天气查询": _FakeSheet(grid, cols, rows)})


def test_get_query_date_reads_date_column():
    """表头有「日期」列 ⇒ 取该列**首个非空**单元格的期号。"""
    import monitor_tool.wps.wps_com as wc

    serial = (date(2026, 10, 22) - _EXCEL_EPOCH).days
    grid = {(1, 1): "监测日期", (1, 2): "天气", (2, 1): None, (3, 1): serial}
    got = wc._get_query_date(_weather_book(grid, 2, 3), weather_name="天气查询")
    assert got == "2026.10.22"


def test_get_query_date_auto_detects_renamed_sheet(monkeypatch):
    """用户改了天气表名 ⇒ 按内容指纹自动定位（改名的表也能拿到期号）。"""
    import monitor_tool.wps.wps_com as wc

    monkeypatch.setattr(wc, "detect_weather_sheet", lambda wb: "我的天气表")
    serial = (date(2026, 10, 22) - _EXCEL_EPOCH).days
    grid = {(1, 1): "日期", (2, 1): serial}
    book = _FakeWorkbook({"我的天气表": _FakeSheet(grid, 1, 2)})
    assert wc._get_query_date(book) == "2026.10.22"


def test_get_query_date_returns_none_without_date_column():
    """没有「日期」列 ⇒ None（**不得**瞎取一个格子当期号）。"""
    import monitor_tool.wps.wps_com as wc

    grid = {(1, 1): "天气", (2, 1): "晴"}
    assert wc._get_query_date(_weather_book(grid, 1, 2), weather_name="天气查询") is None


def test_get_query_date_returns_none_when_workbook_raises():
    """COM 抛异常 ⇒ None（异常不得打断主流程）。"""
    import monitor_tool.wps.wps_com as wc

    book = _FakeWorkbook({}, boom=True)
    assert wc._get_query_date(book, weather_name="天气查询") is None


def test_get_query_date_returns_none_when_no_weather_sheet(monkeypatch):
    """探测不到天气表 ⇒ None。"""
    import monitor_tool.wps.wps_com as wc

    monkeypatch.setattr(wc, "detect_weather_sheet", lambda wb: None)
    assert wc._get_query_date(_FakeWorkbook({})) is None


# --------------------------------------------------------------------------- #
# _safe_com_op：重试耗尽与防御分支
# --------------------------------------------------------------------------- #

def test_safe_com_op_raises_last_exception_after_retries_exhausted(monkeypatch):
    """WPS 一直忙 ⇒ 重试耗尽后**抛出最后一次异常**（不得静默吞掉）。"""
    import monitor_tool.wps.wps_com as wc
    import monitor_tool.wps.wps_pdf as wp

    calls = {"n": 0}

    def always_busy():
        calls["n"] += 1
        raise _BusyError("WPS 忙")

    monkeypatch.setattr(wc, "_ssleep", lambda *_a, **_k: None)
    monkeypatch.setattr(wc, "_try_handle_wps_alert", lambda *a, **k: None)
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", lambda *a, **k: None)

    raised = None
    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            wc._safe_com_op(always_busy)
        except Exception as exc:      # noqa: BLE001 - 这里就是要抓它
            raised = exc

    assert isinstance(raised, _BusyError), "重试耗尽必须抛出最后一次异常，实得：%r" % (raised,)
    assert calls["n"] == wc.COM_RETRY_MAX, (
        "应恰好重试 COM_RETRY_MAX=%d 次，实得 %d 次" % (wc.COM_RETRY_MAX, calls["n"]))
    assert buf.getvalue(), "重试过程必须留痕（不得静默）"


def test_safe_com_op_defensive_branch_when_no_exception_occurred(monkeypatch):
    """重试循环一次都没跑 ⇒ 抛"无异常对象"的防御异常（**不得**返回 None 蒙混过关）。"""
    import monitor_tool.wps.wps_com as wc

    monkeypatch.setattr(wc, "COM_RETRY_MAX", 0)

    raised = None
    try:
        wc._safe_com_op(lambda: "never called")
    except Exception as exc:          # noqa: BLE001 - 这里就是要抓它
        raised = exc

    assert isinstance(raised, RuntimeError), (
        "应抛 RuntimeError（重试循环异常退出但无异常对象），实得：%r" % (raised,))
    assert "无异常对象" in str(raised), str(raised)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_query_date_picks_the_header_cell_that_is_exactly_the_date_label():
    """只有**表头本身就是「日期」**的列才算日期列（空表头、日期样表头都不算）。

    ⚠ 两处判据的方向：
      · `hv is not None` 的 `and` 写成 `or` ⇒ **空表头**的列被判成日期列；
      · `str(hv).strip() == "日期"` 的 `==` 写成 `!=` ⇒ 任何"不等于「日期」"的表头
        （如「2026-10-01」这种记录起始日）都被判成日期列。
      两者都会让 PDF 封面的期号取自**错误的列**，而界面/日志一切正常。
    """
    import monitor_tool.wps.wps_com as wc

    serial_a = (date(2026, 1, 5) - _EXCEL_EPOCH).days
    serial_b = (date(2026, 10, 22) - _EXCEL_EPOCH).days

    # A：第一列表头为空，第二列表头才是「日期」
    grid_a = {(1, 1): None, (2, 1): serial_a, (1, 2): "日期", (2, 2): serial_b}
    assert wc._get_query_date(_weather_book(grid_a, 2, 2), weather_name="天气查询") == "2026.10.22"

    # B：第一列表头像日期（记录起始日），第二列表头才是「日期」
    grid_b = {(1, 1): "2026-01-05", (2, 1): serial_a, (1, 2): "日期", (2, 2): serial_b}
    assert wc._get_query_date(_weather_book(grid_b, 2, 2), weather_name="天气查询") == "2026.10.22"
