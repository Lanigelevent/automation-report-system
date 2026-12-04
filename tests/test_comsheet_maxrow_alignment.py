# -*- coding: utf-8 -*-
"""_ComSheet.max_row() 末行口径对齐回归测试（F4 修复守卫）。

背景：2026-08-30 的 ``_last_row`` 修复统一了「A、B 两列末行取最大」的语义，消除了
COM 后端在「A 空、B 有值」的备注行之下误算末行、覆盖 B 列数据的问题。但该修复当时
漏了 ``_sync_config`` 的 COM 路径——它走适配器 ``_ComSheet.max_row()``，而该方法的
旧实现仍只按 A 列 End(xlUp) 取末行，与 openpyxl 端 ``_OpxSheet.max_row()``（全列）
口径不对称，导致 _sync_config 在 COM 路径下仍可能覆盖 B 列备注行。

本测试用一个无 WPS 依赖的 fake COM Worksheet 验证：
  * ``_ComSheet.max_row()`` 返回 A、B 两列末行的最大值（而非仅 A 列）；
  * ``_sync_config`` 经 _ComSheet 追加新键时，落在 B 列末行之下，不覆盖既有 B 值。
任一回归（改回 A 列-only）都会让 max_row() 退回 5 而使本测试判红。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。
4 条 base 保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...``。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


class _Rows:
    def __init__(self, n):
        self.Count = n


class _RowHolder:
    def __init__(self, row):
        self.Row = row


class _Cell:
    """fake 单元格：支持 .Value2 读写与 .End(XL_UP).Row（自底向上末行）。"""
    def __init__(self, ws, r, c):
        self._ws, self._r, self._c = ws, r, c

    @property
    def Value2(self):
        return self._ws._grid.get((self._r, self._c))

    @Value2.setter
    def Value2(self, v):
        self._ws._grid[(self._r, self._c)] = v

    def End(self, _direction):
        # 忽略方向参数，统一按「该列最后有数据行」返回
        return _RowHolder(self._ws._last_in_col(self._c))


class _FakeWS:
    """fake COM Worksheet：内存网格 + Rows.Count + Cells(r,c) 接口。"""
    def __init__(self, grid):
        self._grid = dict(grid)

    @property
    def Rows(self):
        return _Rows(1000)

    def Cells(self, r, c):
        return _Cell(self, r, c)

    def _last_in_col(self, c):
        rows = [r for (r, cc) in self._grid
                if cc == c and self._grid[(r, cc)] not in (None, "")]
        return max(rows) if rows else 0


def _build_grid():
    """A 列 1~5 行有键、B 列 1~5 行有值；第 10 行 B 列有「备注」而 A 列为空。"""
    grid = {}
    for r in range(1, 6):
        grid[(r, 1)] = "K%d" % r
        grid[(r, 2)] = "V%d" % r
    grid[(10, 2)] = "REMARK"  # A 空、B 有值，位于 A 列末行(5)之下
    return grid


def test_maxrow_uses_ab_columns():
    """_ComSheet.max_row() 必须取 A、B 两列末行最大值（=10），而非仅 A 列(=5)。

    PASS 文案（迁移前 `_ok` 记录）：_ComSheet.max_row() 对齐 A/B 两列末行(=10)
    """
    from monitor_tool.core.sheet_sync import _ComSheet
    ws = _FakeWS(_build_grid())
    got = _ComSheet(ws).max_row()
    assert got == 10, "_ComSheet.max_row() 对齐 A/B 两列末行"      # 局部 got 带实际值


def test_sync_config_no_overwrite():
    """_sync_config 经 _ComSheet 追加新键时，不覆盖第 10 行既有 B 值。

    PASS 文案（迁移前 `_ok` 记录）：_sync_config 在 B 列末行之下安全追加新键(行 11)
    """
    from monitor_tool.core.sheet_sync import _ComSheet, _sync_config
    ws = _FakeWS(_build_grid())
    sheet = _ComSheet(ws)
    _sync_config(sheet, {"NEW": "nv"}, {})
    # 关键断言：第 10 行 B 列「备注」必须原样保留
    assert ws._grid.get((10, 2)) == "REMARK", "_sync_config 不覆盖 B 列备注行"
    # 新键应落在第 10 行之下（APPEND_MARKER 占位 + 新键）
    new_row = None
    for r in range(11, 20):
        if ws._grid.get((r, 1)) == "NEW":
            new_row = r
            break
    assert new_row is not None and new_row > 10, "_sync_config 在 B 列末行之下安全追加新键"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))