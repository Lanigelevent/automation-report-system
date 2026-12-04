"""readback 拆分出的纯函数单测（2026-10-17）。

背景：``verify_append_readback`` 原为 125 行 / cc 39（全仓生产代码最高热点），
已拆为五个纯函数。本文件测**被拆出的那几个**，与既有的
``test_readback_family_guard.py``（驱动生产入口 ``verify_append_readback`` 的
端到端守卫）互补：

  · 那边守的是「经生产入口走一遍，族归组/behind/expected 的**语义**对不对」；
  · 这边守的是「每个纯函数在**边界输入**下的返回值对不对」——尤其是
    ``_judge_expected`` 的五种分支，在生产入口上构造这些输入要真造 xlsx，
    代价高且断言被稀释。

⚠ 刻意**不复制生产逻辑到测试里**：全部直接调用被测函数，判据取返回值本身。
"""
from __future__ import annotations

import datetime
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from monitor_tool.core import readback                              # noqa: E402
from monitor_tool.core.readback import (                            # noqa: E402
    SheetReadback,
    _collect_sheet_readbacks,
    _group_families,
    _judge_expected,
    _open_workbook_readonly,
    _resolve_target_sheets,
)


# --------------------------------------------------------------------------- #
# 轻量的假工作簿：readback 只用到 sheetnames / wb[name] / iter_rows / close
# --------------------------------------------------------------------------- #
class _FakeWs:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def iter_rows(self, min_row=1, max_row=None, max_col=None, values_only=False):
        return list(self._rows)[min_row - 1:max_row]


class _FakeWb:
    def __init__(self, sheets: dict[str, _FakeWs]) -> None:
        self._sheets = sheets
        self.sheetnames = list(sheets)
        self.closed = False

    def __getitem__(self, name: str) -> _FakeWs:
        return self._sheets[name]

    def close(self) -> None:
        self.closed = True


def _wb_of(*specs: tuple[str, list[datetime.date]]) -> _FakeWb:
    """specs: (表名, [表头行日期...]) —— 表头行就是第 1 行。"""
    return _FakeWb({name: _FakeWs([tuple(dates)]) for name, dates in specs})


# --------------------------------------------------------------------------- #
# _open_workbook_readonly
# --------------------------------------------------------------------------- #
def test_open_missing_path_is_soft_error_not_exception():
    """空路径 / 不存在的文件 → (None, 文案)，**不抛错**（对账不得打断主流程）。"""
    wb, err = _open_workbook_readonly("")
    assert wb is None and "不存在" in (err or "")

    wb, err = _open_workbook_readonly(str(Path(__file__).parent / "__no_such__.xlsx"))
    assert wb is None and "不存在" in (err or "")


def test_open_bad_format_is_soft_error(tmp_path):
    """格式不被 openpyxl 认（这里是随手写的文本）→ 软失败，且**不抛**。"""
    p = tmp_path / "bad.xlsx"
    p.write_text("这不是一个工作簿", encoding="utf-8")
    wb, err = _open_workbook_readonly(str(p))
    assert wb is None and err and "打开失败" in err


# --------------------------------------------------------------------------- #
# _resolve_target_sheets
# --------------------------------------------------------------------------- #
def test_resolve_intersects_with_auto_detected(monkeypatch):
    """自动识别成功 → 与传入清单**取交集**（非数据表被排除，避免常态假告警）。"""
    monkeypatch.setattr(readback, "detect_data_sheets", lambda wb: ["数据表A", "数据表B"])
    wb = _wb_of(("数据表A", []), ("数据表B", []), ("天气查询", []))
    got = _resolve_target_sheets(wb, ["数据表A", "天气查询"])
    assert got == ["数据表A"]


def test_resolve_falls_back_to_existing_when_detection_fails(monkeypatch):
    """自动识别**失败** → 退回「存在即核对」（降级方向是宁可多看不误漏）。"""
    def boom(_wb):
        raise RuntimeError("识别炸了")

    monkeypatch.setattr(readback, "detect_data_sheets", boom)
    wb = _wb_of(("甲表", []), ("乙表", []))
    assert _resolve_target_sheets(wb, ["甲表", "不存在的表"]) == ["甲表"]


def test_resolve_none_uses_auto_detection(monkeypatch):
    """不传清单 → 用自动识别的**全部**数据表（且排序，保证输出稳定）。"""
    monkeypatch.setattr(readback, "detect_data_sheets", lambda wb: ["乙", "甲"])
    wb = _wb_of(("甲", []), ("乙", []))
    assert _resolve_target_sheets(wb, None) == ["乙", "甲"]


def test_resolve_none_with_detection_failure_is_empty(monkeypatch):
    """识别失败又不给清单 → 空清单（不知道该看哪些表，绝不瞎猜）。"""
    monkeypatch.setattr(readback, "detect_data_sheets", lambda wb: (_ for _ in ()).throw(RuntimeError()))
    assert _resolve_target_sheets(_wb_of(("甲", [])), None) == []


# --------------------------------------------------------------------------- #
# _collect_sheet_readbacks
# --------------------------------------------------------------------------- #
def test_collect_skips_deleted_sheet_that_still_in_config():
    """表名来自配置但表已被用户删 → **如实跳过**，不算漏写（不进 no_dates）。"""
    wb = _wb_of(("甲表", [datetime.date(2026, 1, 1)]))
    sheets, err = _collect_sheet_readbacks(wb, ["甲表", "已被删的表"])
    assert err is None and [s.name for s in sheets] == ["甲表"]


def test_collect_reports_failure_with_sheet_name():
    """取表失败（``wb[name]`` 本身抛错）→ 整体失败，错误文案**带表名**。"""
    class _BoomWb:
        sheetnames = ["甲表"]

        def __getitem__(self, _name):
            raise RuntimeError("表已损坏")

    sheets, err = _collect_sheet_readbacks(_BoomWb(), ["甲表"])
    assert err is not None and "甲表" in err and "表已损坏" in err


def test_collect_mid_read_failure_is_judged_as_no_dates_not_error():
    """**读取中途**失败不报错，而是「这张表读到的日期就是全部」→ 进 no_dates 判红。

    这是刻意设计（见 ``_header_row_dates`` 的注释）：失败方向必须是**判红**不是判绿。
    若把它当成软失败跳过，就会与「某表静默漏写」这一最需要被发现的场景无法区分。
    本条钉死这个方向，防止将来有人"顺手"把读失败改成跳过。
    """
    class _HalfBrokenWs:
        def iter_rows(self, **_kw):
            yield (datetime.date(2026, 1, 1),)      # 先给出一行
            raise RuntimeError("读到一半断了")        # 再炸

    wb = _FakeWb({"甲表": _HalfBrokenWs()})
    sheets, err = _collect_sheet_readbacks(wb, ["甲表"])
    assert err is None                          # 不是软失败
    assert sheets == [SheetReadback(name="甲表", last_date="2026-01-01",
                                    n_dates=1, first_date="2026-01-01")]

    class _AllBrokenWs:
        def iter_rows(self, **_kw):
            raise RuntimeError("一行都读不出来")

    wb = _FakeWb({"乙表": _AllBrokenWs()})
    sheets, err = _collect_sheet_readbacks(wb, ["乙表"])
    assert err is None
    assert sheets[0].last_date is None          # ⇒ 进 no_dates ⇒ ok=False（判红）


def test_collect_empty_sheet_has_no_dates_but_still_listed():
    """表里没有日期列 → 仍然登记（n_dates=0 / last_date=None），由 no_dates 去告警。"""
    wb = _wb_of(("空表", []))
    sheets, err = _collect_sheet_readbacks(wb, ["空表"])
    assert err is None
    assert sheets == [SheetReadback(name="空表", last_date=None, n_dates=0, first_date=None)]


def test_best_header_row_tie_takes_first_row():
    """两行日期数**并列**时取**靠前**那行（先到先得，不是后到覆盖）。

    W1-4 变异补测：把内部的 ``n > best_n`` 放宽成 ``>=`` 时，并列形态会改取
    **靠后**那行 ⇒ 表头下移一行 ⇒ 值级判官把真表头当数据行（多算一行），
    而两个视图（日期值 / 日期列号）仍"同源"，所以只看同源性的用例抓不到。
    真实模板里"重复表头行"就是并列形态，故这不是假想分支。
    """
    ws = _FakeWs([
        (datetime.date(2026, 1, 1), datetime.date(2026, 1, 2)),
        (datetime.date(2026, 2, 1), datetime.date(2026, 2, 2)),
    ])
    row, vals = readback._best_header_row(ws)
    assert row == 1, "并列时应取靠前那行；实际取到第 %d 行" % row
    assert vals == [datetime.date(2026, 1, 1), datetime.date(2026, 1, 2)]


# --------------------------------------------------------------------------- #
# _group_families
# --------------------------------------------------------------------------- #
def test_group_same_start_date_is_one_family():
    """起始日期相同 ⇒ 同族；族内最晚是共同基准。"""
    sheets = [
        SheetReadback("甲", last_date="2020-08-09", first_date="2020-08-01"),
        SheetReadback("乙", last_date="2020-08-07", first_date="2020-08-01"),
    ]
    family_of, family_max = _group_families(sheets)
    assert family_of == {"甲": "2020-08-01", "乙": "2020-08-01"}
    assert family_max == {"甲": "2020-08-09", "乙": "2020-08-09"}
    # 乙落后于族内最晚 ⇒ 调用方据此判 behind（这正是族内真落后必须判红的依据）
    assert sheets[1].last_date < family_max["乙"]


def test_group_different_start_dates_are_separate_families():
    """起始日期不同 ⇒ 分属不同族 ⇒ 跨族**不**比较（否则逐轮必然误报）。"""
    sheets = [
        SheetReadback("甲", last_date="2020-08-09", first_date="2020-08-01"),
        SheetReadback("乙", last_date="2021-12-20", first_date="2021-12-01"),
    ]
    _, family_max = _group_families(sheets)
    assert family_max == {"甲": "2020-08-09", "乙": "2021-12-20"}


def test_group_sheet_without_date_is_not_familiated():
    """无日期的表不参与归族（它的族基准无从谈起，由 no_dates 单独告警）。"""
    sheets = [SheetReadback("甲", last_date=None), SheetReadback("乙", last_date="2020-08-09",
                                                                 first_date="2020-08-01")]
    family_of, family_max = _group_families(sheets)
    assert "甲" not in family_of and family_max["乙"] == "2020-08-09"


# --------------------------------------------------------------------------- #
# _judge_expected —— 五种分支
# --------------------------------------------------------------------------- #
def test_judge_no_expected_gives_none():
    """没给预期 → None（表示「无预期可比」，不是「一致」也不是「不一致」）。"""
    assert _judge_expected(None, {}, None) == (None, None)


def test_judge_unparsable_expected_is_none_not_false():
    """预期值解析不了 → None：**宁可不判也不误报**（原值留给人工核对）。"""
    assert _judge_expected("不是日期", {}, "2026-01-01") == (None, None)


def test_judge_hits_any_family_counts_as_match():
    """任一族的族内最晚 == 预期 ⇒ 吻合（不同族落在不同日期上本就正常）。"""
    fam = {"甲": "2021-12-20", "乙": "2020-09-18"}
    assert _judge_expected("2020-09-18", fam, "2021-12-20") == ("2020-09-18", True)


def test_judge_no_family_matches_is_mismatch():
    """所有族的族内最晚都 ≠ 预期 ⇒ 真异常（宏报告了但表里没有）。"""
    fam = {"甲": "2021-12-20", "乙": "2020-09-18"}
    assert _judge_expected("2020-09-17", fam, "2021-12-20") == ("2020-09-17", False)


def test_judge_expected_but_no_dates_at_all_is_mismatch():
    """有预期但一张表都没读到日期 → False（宁可吵闹，让用户自己核对）。"""
    assert _judge_expected("2020-09-17", {}, None) == (None, False)


def test_judge_normalizes_slashed_expected():
    """宏返回 2026/9/1 这类未补零串 → 归一后比对（否则字符串比对会误报不一致）。"""
    assert _judge_expected("2026/9/1", {"甲": "2026-09-01"}, "2026-09-01") == ("2026-09-01", True)


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
