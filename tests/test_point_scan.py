# -*- coding: utf-8 -*-
"""`core/point_scan.py` 的行为级用例（离线 openpyxl 工作簿，不需要 WPS）。

为什么新建这一套（§417）
------------------------
`point_scan` 是**逐测点参数**的唯一扫描实现（CLI `tools/point_params_csv.py` 与
Web 接口共用）。此前它只有 4 个纯函数被 `test_sheet_profile.py` 顺手覆盖，
**扫描主干（`scan` / `sheet_level_params` / `scan_cached`）零判据** ——
算子级变异首跑 **10/41 = 0.2439**，缺口就在这里。

判错的后果都是**用户看得见却查不到**：界面少列一个测点、测斜的 N 行被拆成 N 个点、
LET 表的报警线/修正步长整列为空、模板存盘后界面仍用旧行号给测点套参数。

覆盖面
------
① 快照适配层（越界 / 合并区）；
② 副键与合并判据（深度 ⇒ 合并；埋深 ⇒ 不合并；副键其实是日期 ⇒ 当无副键）；
③ `scan` 的选表、最小行数、单位来源（kind 缺失时回退 LET）；
④ `sheet_level_params` 的「参数格优先、LET 补 alarm/step」合并口径；
⑤ `scan_cached` 的缓存命中与 mtime 失效。
"""
from __future__ import annotations

import datetime
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from monitor_tool.core import point_scan as ps  # noqa: E402

#: 单块表版式（点号在 A 列、日期段 H/I/J、分析列 K）：与真实模板同序的最小子集
_HDR_F1 = ["点号", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程",
           46000, 46001, 46002, "本次变量"]


def _f1_row(r: int, pid: str, init: float) -> list:
    return [pid, init, 46001, 1.0, "=J$1", "=OFFSET(G%d,0,2)" % r, 0.9, 0.91, 0.92, None]


def _wb(title: str, header: list, rows: list) -> openpyxl.Workbook:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    for c, v in enumerate(header, start=1):
        ws.cell(1, c).value = v
    for r, vals in enumerate(rows, start=2):
        for c, v in enumerate(vals, start=1):
            ws.cell(r, c).value = v
    return wb


def _f1_wb(count: int = 2) -> openpyxl.Workbook:
    rows = [_f1_row(r, "A%d" % (r - 1), 10.0 + r) for r in range(2, 2 + count)]
    return _wb("墙顶水平位移", _HDR_F1, rows)


def _depth_wb() -> openpyxl.Workbook:
    """测斜表：点号重复 + 副键「深度」 ⇒ 同一测点多行共享一套设置。"""
    hdr = ["点号", "深度", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程",
           46000, 46001, 46002, "本次变量"]
    rows = [
        ["ZK1", "0.5m", 1.0, 46001, 1.0, "=K$1", "=OFFSET(H2,0,2)", 0.9, 0.91, 0.92, None],
        ["ZK1", "1.0m", 1.1, 46001, 1.1, "=K$1", "=OFFSET(H3,0,2)", 0.9, 0.91, 0.92, None],
        ["ZK2", "0.5m", 2.0, 46001, 2.0, "=K$1", "=OFFSET(H4,0,2)", 0.9, 0.91, 0.92, None],
    ]
    return _wb("墙身测斜", hdr, rows)


def _date_subkey_wb() -> openpyxl.Workbook:
    """副键列其实是**日期列**（实测「立柱水平位移」的形态）⇒ 展示层当无副键。"""
    hdr = ["点号", datetime.datetime(2020, 8, 6), "初始高程", "上次时间", "上次高程",
           "本次时间", "本次高程", 46001, 46002, "本次变量"]
    rows = [
        ["P1", 46000, 1.0, 46001, 1.0, "=J$1", "=OFFSET(B2,0,2)", 0.9, 0.91, None],
        ["P1", 46000, 1.1, 46001, 1.1, "=J$1", "=OFFSET(B3,0,2)", 0.9, 0.91, None],
    ]
    return _wb("立柱水平位移", hdr, rows)


def test_snapshot_value_rejects_out_of_range_cells():
    """快照取值：行列都必须 **≥ 1 且 ≤ 上界**；越界返回 ``None``（不抛）。

    判别力：`r < 1` 写成 `<=` ⇒ 第 1 行整行读不到（表头全成空，画像直接崩）；
    `r > max_row` 写成 `>=` ⇒ 末行丢；四个条件的 `or` 写成 `and` ⇒ 只有"同时越界"才拒。
    """
    wb = _f1_wb(2)
    snap = ps.OpenpyxlSnapshot(wb["墙顶水平位移"])
    assert snap.value(1, 1) == "点号"
    assert snap.value(snap.max_row, 1) == "A2", "**末行**必须可读（`>` 写成 `>=` 会丢掉末行）"
    assert snap.value(1, snap.max_col) == "本次变量", "**末列**必须可读"
    assert snap.value(0, 1) is None
    assert snap.value(1, 0) is None
    assert snap.value(snap.max_row + 1, 1) is None
    assert snap.value(1, snap.max_col + 1) is None


def test_snapshot_is_merged_reads_openpyxl_ranges():
    """合并区成员判定：区域内每格为真，区域外为假。

    判别力：`(r, c) in self._merged` 写成 `not in` ⇒ 只有**非合并**格被判成合并，
    块头/方向标签的识别整体反转。
    """
    wb = _f1_wb(2)
    ws = wb["墙顶水平位移"]
    ws.merge_cells(start_row=1, start_column=1, end_row=2, end_column=1)
    snap = ps.OpenpyxlSnapshot(ws)
    assert snap.is_merged(1, 1) is True
    assert snap.is_merged(2, 1) is True
    assert snap.is_merged(3, 1) is False


def test_scan_reports_points_in_order_with_labels():
    """`scan` 的基本产出：每张表一组，组按行序，标签含表名/点号。

    判别力：`if name not in wb.sheetnames: continue` 写成 `in` ⇒ 存在的表全被跳过
    （扫描结果恒为空）；`only` 的那条 `is not None` 写反 ⇒ 传了 only 仍去全簿探测。
    """
    wb = _f1_wb(3)
    got = ps.scan(wb, only=["墙顶水平位移"])
    assert len(got) == 1
    s = got[0]
    assert (s.name, s.family) == ("墙顶水平位移", "F1_单块_点号在A列")
    assert [g.key.point_id for g in s.groups] == ["A1", "A2", "A3"]
    assert s.row_count() == 3
    assert s.groups[0].label() == "墙顶水平位移/A1"


def test_scan_merges_depth_rows_into_one_point():
    """副键含「深度」 ⇒ 同一点号的多行合成一个测点（合并组）。

    判别力：`should_merge_by_point(...) and bool(hdr)` 的 `and` 写成 `or` ⇒
    只要**有副键**就合并（埋深表被误并成 1 个点，7 个传感器变 1 个）。
    """
    wb = _depth_wb()
    s = ps.scan(wb, only=["墙身测斜"])[0]
    assert s.merge is True
    assert s.sub_key_header == "深度"
    assert [(g.key.point_id, g.rows) for g in s.groups] == [("ZK1", (2, 3)), ("ZK2", (4,))]
    assert s.groups[0].label() == "ZK1（2 行数据共享）"
    assert s.row_count() == 3, "行数按数据行算，不按组数"


def test_scan_keeps_buried_depth_points_separate():
    """「埋深」不是「深度」 ⇒ 逐埋深是不同传感器，**不得**合并。

    判别力：同上 `and`→`or`；另加 `sub_key_header` 里 `any(...)` 被判反时的对照。
    """
    hdr = ["点号", "埋深", "初始高程", "上次时间", "上次高程", "本次时间", "本次高程",
           46000, 46001, 46002, "本次变量"]
    rows = [
        ["SW1", "3m", 1.0, 46001, 1.0, "=K$1", "=OFFSET(H2,0,2)", 0.9, 0.91, 0.92, None],
        ["SW1", "6m", 1.1, 46001, 1.1, "=K$1", "=OFFSET(H3,0,2)", 0.9, 0.91, 0.92, None],
    ]
    s = ps.scan(_wb("坑外水位", hdr, rows), only=["坑外水位"])[0]
    assert s.merge is False
    assert s.sub_key_header == "埋深"
    assert [(g.key.point_id, g.sub_keys) for g in s.groups] == [
        ("SW1", ("3m",)), ("SW1", ("6m",))]


def test_scan_treats_date_sub_key_as_no_sub_key():
    """副键列其实是日期列 ⇒ **展示层**当无副键（否则界面显示「同一测点几十个日期子测点」）。

    判别力：`if hdr and normalize_date(hdr) is not None` 的 `and` 写成 `or` ⇒
    正常副键（「深度」「埋深」）也被清空（测斜合并整条失效）；
    `is not None` 写成 `is` ⇒ 日期副键反而不清（原 bug 复发）；
    行内的 `sub_key=""` 覆写掉了 ⇒ 组标签仍带日期。
    """
    wb = _date_subkey_wb()
    s = ps.scan(wb, only=["立柱水平位移"])[0]
    assert s.sub_key_header == "", "日期副键必须在展示层被清掉"
    assert {r.key.sub_key for r in s.point_rows} == {""}
    assert s.merge is False


def test_scan_min_rows_boundary_keeps_exactly_two():
    """最小行数：**恰好** ``min_rows`` 行要保留（"少于"才跳过）。

    判别力：`if len(rows) < min_rows` 写成 `<=` ⇒ 恰好 2 行的正常表整张消失。
    """
    wb = _f1_wb(2)
    assert len(ps.scan(wb, only=["墙顶水平位移"])) == 1
    assert len(ps.scan(wb, only=["墙顶水平位移"], min_rows=3)) == 0


def test_scan_skips_unknown_sheet_without_raising():
    """``only`` 里有工作簿中不存在的表 ⇒ 直接跳过，**不抛**。

    判别力：`if name not in wb.sheetnames: continue` 写成 `in` ⇒ 存在的表被跳过、
    不存在的表反而去取（`wb[name]` 抛 KeyError）。
    """
    wb = _f1_wb(2)
    assert ps.scan(wb, only=["不存在的表"]) == ()
    assert len(ps.scan(wb, only=["不存在", "墙顶水平位移"])) == 1


def test_scan_uses_let_unit_when_kind_missing(monkeypatch):
    """单位来源：``unit_for_kind(kind)`` 为空时回退 LET 公式里的单位。

    判别力：`unit_for_kind(...) or let_units.get(...)` 的 `or` 写成 `and` ⇒
    没有 kind 的表单位永远是空串（界面单位列整列空白）；
    `if formula_wb is not None` 写反 ⇒ 传了 formula_wb 反而不读 LET 单位；
    `name in formula_wb.sheetnames` 写反 ⇒ 一张表都读不到单位。
    """
    from monitor_tool.core import let_params

    monkeypatch.setattr(let_params, "unit_of_let", lambda _ws: "mm")
    monkeypatch.setattr(let_params, "read_let_spec", lambda _ws: {})

    wb = _f1_wb(2)
    fwb = _f1_wb(2)          # 结构相同即可（单位读取被打桩）
    s = ps.scan(wb, only=["墙顶水平位移"], formula_wb=fwb)[0]
    assert s.unit == "mm"


def test_sheet_level_params_param_cell_wins_and_let_fills_alarm(monkeypatch):
    """表级参数合并口径：**参数格优先**，LET 只补 `alarm` / `step`。

    判别力：`cur.get(...) is not None else got.get(...)` 的两处 `is not None`
    写成 `is` ⇒ 参数格的值被 LET 覆盖（用户面板显示的默认值与实际写入的不一致）；
    `if formula_wb is not None` / `if name not in formula_wb.sheetnames` /
    `if not got: continue` 任一处写反 ⇒ `alarm`/`step` 整列丢失。
    """
    from monitor_tool.core import let_params, random_inject

    monkeypatch.setattr(random_inject, "_read_random_values",
                        lambda _wb, **_k: {"表A": {"NoiseMin": 1.5, "NoiseMax": 2.5}})
    monkeypatch.setattr(let_params, "read_let_spec",
                        lambda _ws: {"noise_min": 3.0, "noise_max": 9.0,
                                     "alarm": 0.5, "step": 0.1})

    class _FakeWb:
        sheetnames = ["表A"]

        def __getitem__(self, name):
            return name

    got = ps.sheet_level_params(_FakeWb(), _FakeWb())
    assert got["表A"] == {"noise_min": 1.5, "noise_max": 2.5, "alarm": 0.5, "step": 0.1}


def test_scan_cached_hits_cache_and_invalidates_on_mtime(tmp_path, monkeypatch):
    """`scan_cached`：同一份文件（mtime_ns 未变）返回**同一个对象**；mtime 一变就重扫。

    判别力：两处 `== path` / `== stamp` 写成 `!=` ⇒ 缓存永不命中（每次请求重扫 10 张表）；
    三个条件之间的 `and` 写成 `or` ⇒ 换一个文件也复用旧结果（界面拿着旧行号套参数）。
    """
    p = tmp_path / "汇总表.xlsx"
    _f1_wb(2).save(str(p))
    monkeypatch.setattr(ps, "_SCAN_CACHE", [])

    first = ps.scan_cached(str(p))
    second = ps.scan_cached(str(p))
    assert first is second, "mtime 未变必须命中缓存"

    import os
    os.utime(str(p), (os.path.getatime(str(p)), os.path.getmtime(str(p)) + 5))
    third = ps.scan_cached(str(p))
    assert third is not first, "mtime 变了必须重扫"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
