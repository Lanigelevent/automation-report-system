# -*- coding: utf-8 -*-
"""天气缓存失败条目清理的**退化输入与 COM 失败**边界。

独立成文件（而不是塞进 ``test_weather_sync.py``）：后者是多个 src 模块的变异
目标测试集，往里面加用例会让既有变异分数失效（守卫会要求重跑整批基线）。
边界用例放这里，覆盖 ``weather_cache`` 的日期/形状/异常分支，不改动既有目标集。
"""
from __future__ import annotations

import datetime
import json
import os
import sys
from types import SimpleNamespace

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "src"), _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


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


def test_prune_failed_weather_cache_degenerate_inputs_are_explicit():
    """日期/形状/空上下文等退化输入必须显式留痕，不抛异常、不误删。"""
    from monitor_tool.core import weather_cache as wc

    assert wc._target_date(datetime.datetime(2026, 8, 9, 12, 30)) == datetime.date(2026, 8, 9)
    assert wc._target_date("not-a-date") is None
    assert wc._key_date("no-pipe") is None
    assert wc._block_rows(None, 3) == []
    assert wc._block_rows([[1]], 0) == []
    assert wc._block_rows("not-a-list", 3) == []
    assert wc._block_rows(["a", "b"], 2) == [["a"], ["b"]]

    res = wc.prune_failed_weather_cache(SimpleNamespace(wb=None), "bad-date")
    assert res["attempted"] is False and "目标日期" in res["skipped"][0]
    res = wc.prune_failed_weather_cache(SimpleNamespace(wb=None), datetime.date(2026, 8, 9))
    assert res["attempted"] is False and "没有工作簿对象" in res["skipped"][0]

    class _HeaderOnly(_CacheSheet):
        @property
        def UsedRange(self):
            return SimpleNamespace(Row=1, Rows=SimpleNamespace(Count=1))

    res = wc.prune_failed_weather_cache(
        SimpleNamespace(wb=_CacheBook(_HeaderOnly([("缓存键", "结果(JSON)")]))),
        datetime.date(2026, 8, 9))
    assert res["attempted"] is True and res["scanned"] == 0


def test_prune_failed_weather_cache_read_and_delete_failures_are_skipped():
    """读块/删行失败只进 skipped，绝不抛到主流程。"""
    from monitor_tool.core.weather_cache import prune_failed_weather_cache

    target = "32.0,118.0|2026-08-09"

    class _BadRange(_CacheSheet):
        def Range(self, _a, _b):
            raise RuntimeError("boom")

    res = prune_failed_weather_cache(
        SimpleNamespace(wb=_CacheBook(_BadRange([
            ("缓存键", "结果(JSON)"),
            (target, json.dumps({"data": {"log": "NO_DATA"}})),
        ]))), datetime.date(2026, 8, 9))
    assert res["removed"] == 0 and any("读取天气缓存块失败" in s for s in res["skipped"])

    class _BadDelete(_CacheSheet):
        def Rows(self, _row):
            raise RuntimeError("delboom")

    res = prune_failed_weather_cache(
        SimpleNamespace(wb=_CacheBook(_BadDelete([
            ("缓存键", "结果(JSON)"),
            (target, json.dumps({"data": {"log": "NO_DATA"}})),
        ]))), datetime.date(2026, 8, 9))
    assert res["removed"] == 0 and any("删除失败" in s for s in res["skipped"])

if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))


# --------------------------------------------------------------------------- #
# §554 · QA-05 变异基线补登：边界（Row=0 / 1 行缓存 / 短行）
# --------------------------------------------------------------------------- #
def test_prune_cache_row0_usedrange_treated_as_row1():
    """UsedRange.Row=0 按 1 处理（`x or 1` 写成 `x and 1` 会漏扫末行）。"""
    from monitor_tool.core.weather_cache import prune_failed_weather_cache

    target = "32.0,118.0|2026-08-09"

    class _Row0Sheet(_CacheSheet):
        @property
        def UsedRange(self):
            return SimpleNamespace(Row=0, Rows=SimpleNamespace(Count=3))

    sheet = _Row0Sheet([
        ("缓存键", "结果(JSON)"),
        ("other|x", json.dumps({"data": {"log": "NO_DATA"}})),
        (target, json.dumps({"data": {"log": "NO_DATA"}})),
    ])
    res = prune_failed_weather_cache(
        SimpleNamespace(wb=_CacheBook(sheet)), datetime.date(2026, 8, 9))
    assert res["removed"] == 1 and 3 in sheet.deleted, res


def test_header_only_sheet_does_not_call_range():
    """last_row < 2 ⇒ 直接返回，不得再调 Range 读块。"""
    from monitor_tool.core.weather_cache import prune_failed_weather_cache

    class _HeaderOnlyNoRange(_CacheSheet):
        @property
        def UsedRange(self):
            return SimpleNamespace(Row=1, Rows=SimpleNamespace(Count=1))

        def Range(self, _a, _b):
            raise AssertionError("header-only 表不应调用 Range")

    res = prune_failed_weather_cache(
        SimpleNamespace(wb=_CacheBook(_HeaderOnlyNoRange([("缓存键", "结果(JSON)")]))),
        datetime.date(2026, 8, 9))
    assert res["attempted"] is True and res["scanned"] == 0
    assert not any("读取天气缓存块失败" in s for s in res["skipped"]), res


def test_short_row_with_key_only_reports_bad_json_not_crash():
    """行只有缓存键没有 JSON 列（len(row)==1）⇒ 如实报 JSON 损坏，不得 IndexError。"""
    from monitor_tool.core.weather_cache import prune_failed_weather_cache

    target = "32.0,118.0|2026-08-09"
    sheet = _CacheSheet([("缓存键", "结果(JSON)"), (target,)])
    res = prune_failed_weather_cache(
        SimpleNamespace(wb=_CacheBook(sheet)), datetime.date(2026, 8, 9))
    assert res["removed"] == 0
    assert any("JSON 损坏" in s for s in res["skipped"]), res
