# -*- coding: utf-8 -*-
"""写入流水代理的单元测试（2026-10-17 P2-2 第二阶段）。

结论先说：**代理是好的，但当前 fake 场景产生不了写入** ——
`_make_files` 造的模板只是 `PK\\x03\\x04` 占位，`_sync_config` 从 MagicMock 读到的
"单元格值"全是 MagicMock，匹配不到任何模板键，于是走"新增 0 项"分支、一个格子都不写。
这不是代理的问题，是**夹具没有模板结构**。故：
  · 本文件证明代理在**有真实写入**时能准确记录（且不改行为）；
  · 快照**暂不接入** writes（否则空数组会给人"已覆盖"的错觉）；
  · 要让它有意义，需先重建夹具（FakeSheet + 真实模板结构），已登记 TODO。

代理的两条硬约束（都用例钉住）：
  ① **记录准确**：拦 `Value2` / `Value` 赋值，位置/值/种类都不错；
  ② **行为零变更**：Save 的 side_effect、未定义属性、wb 属性赋值全部原样透传 ——
     一旦代理改变了行为，快照就不再是"真机行为的替身"，而是"代理自身的行为"。
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _recording import CellLog, RecBook  # noqa: E402


def _book():
    inner = MagicMock(name="inner_book")
    log = CellLog()
    return inner, log, RecBook(inner, log, "汇总表")


def test_records_value2_and_value_writes():
    """两个写入属性都记；位置与值精确。"""
    _inner, log, book = _book()
    ws = book.Worksheets("配置")
    ws.Cells(3, 2).Value2 = "7"
    ws.Cells(4, 1).Value = "间隔天数"
    assert log.as_rows() == [
        ["汇总表/配置", 3, 2, "Value2", "7"],
        ["汇总表/配置", 4, 1, "Value", "间隔天数"],
    ]


def test_sheet_paths_via_sheets_alias_also_recorded():
    """`Sheets(name)` 与 `Worksheets(name)` 是同一张表 —— 两条路径都要记到。"""
    _inner, log, book = _book()
    book.Sheets("数据").Cells(1, 1).Value2 = "a"
    book.Worksheets("数据").Cells(2, 1).Value2 = "b"
    assert [r[:4] for r in log.as_rows()] == [
        ["汇总表/数据", 1, 1, "Value2"],
        ["汇总表/数据", 2, 1, "Value2"],
    ]


def test_reads_are_not_recorded():
    """**只记写入**：读单元格不该进流水（否则快照里九成是噪音，真写入被淹掉）。"""
    _inner, log, book = _book()
    _ = book.Worksheets("配置").Cells(1, 1).Value2
    _ = book.Worksheets("配置").Cells(1, 1).NumberFormat
    assert log.as_rows() == []


def test_number_format_assignment_is_not_a_value_write():
    """文本格式设置（NumberFormat）不算值写入，但必须真的透传到 inner。"""
    inner, log, book = _book()
    cell = book.Worksheets("配置").Cells(5, 2)
    cell.NumberFormat = "@"
    cell.Value2 = "=SUM(A1)"
    assert log.as_rows() == [["汇总表/配置", 5, 2, "Value2", "=SUM(A1)"]]
    # 透传证明：inner 上确实收到了 NumberFormat（不是被代理吞掉）
    assert inner.Worksheets.return_value.Cells.return_value.NumberFormat == "@"


def test_save_side_effect_still_works_through_proxy():
    """⚠ 关键：Save 的 side_effect 绑在 inner 上，代理必须让 it 照常触发。

    这条是"代理不改行为"的核心证据 —— 若代理自己截住了 Save（返回 MagicMock 了事），
    那 `hooks.saved` 计数就永远是 0，快照里 `saved` 字段会静默失去意义。
    """
    inner, _log, book = _book()
    calls = []
    inner.Save.side_effect = lambda: calls.append("saved")
    book.Save()
    assert calls == ["saved"]


def test_cache_reuses_cell_proxy_and_passes_through_unknown_attrs():
    """同一格多次取用复用包装对象；未定义属性透传（如 End/Row）。"""
    inner, log, book = _book()
    ws = book.Worksheets("配置")
    a = ws.Cells(2, 2)
    b = ws.Cells(2, 2)
    assert a is b
    a.Value2 = 1
    b.Value2 = 2
    assert [r[4] for r in log.as_rows()] == [1, 2]
    # 透传：End(-4162) 这类 COM 调用不得被代理拦断
    # ⚠ 原来断言 `... is not None`：inner 是 MagicMock，**永远不返 None** ⇒ 恒真
    #   （§499 逐条确认抓到）。改成断言**拿到的就是 inner 的那个返回对象** ——
    #   这才是「透传而不是另起替身」的真判据（注入「End 返回 None」即红）。
    assert ws.Cells(2, 2).End(-4162) is \
        inner.Worksheets.return_value.Cells.return_value.End.return_value
    assert inner.Worksheets.return_value.Cells.return_value.End.called


def test_book_setattr_passes_through():
    """对 wb 的属性赋值（Saved = True）必须落到 inner。"""
    inner, _log, book = _book()
    book.Saved = True
    assert inner.Saved is True


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
