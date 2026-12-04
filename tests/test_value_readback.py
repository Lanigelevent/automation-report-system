# -*- coding: utf-8 -*-
"""值级回读判官（【R2-1】2026-10-19）—— **观察期**。

背景
----
``core/readback.py`` 原有的对账只核对「日期表头行的最末日期」这一个**结构**事实
（见该模块文件头 docstring「不臆断」段）。于是**一个把新列写成 0 / 写成陈旧值 /
整个没写的宏，对账照样判绿** —— 而本工具的交付物就是一张**数据报表**。

本文件给值级判官 ``verify_values_readback`` 立**判别力**守卫。

为什么是「观察期」而不是直接判红
------------------------------
值级判据依赖两件**尚未被真机数据验证过**的前提：

  ① 「上一期」是否就是表头里**次大日期**那一列（表头可能有重复日期 / 右侧残留旧日期）；
  ② 新列与上一列的**测点集合是否恒等**（测斜类深度结构会变行数）。

这两条若错了，判红就是**误报**；而一个会误报的判官会被加豁免、然后整体失效
—— 这正是本仓反复吃过的亏（"噪音守卫被加豁免"）。故**先只报告、不改 outcome**，
用真机数据把前提测实后，再决定哪几条够格升为判红。

判别力（每条都必须能"打坏它必红"）
--------------------------------
  ① 新列漏写若干行（上一列有值、新列为空） ⇒ missing_rows 命中
  ② 新列写入 NaN / ±inf                     ⇒ nonfinite 命中
  ③ 新列与上一列**逐格相同**（历史宏缺陷"平推拷贝"）⇒ identical_to_prev 命中
  ④ 新列**全 0**（合法静默值）               ⇒ **不得**报 identical_to_prev（防误报）
  ⑤ 只有一个日期列（缺"上一期"）            ⇒ **不可判**（judged=False），且 ok=False
  ⑥ 文件不存在 / 读不出                    ⇒ error 非空、**不抛**
  ⑦ 表头有两行日期数相同                    ⇒ 列号与日期值必须**来自同一行**（同源）

用合成工作簿而非真机模板：判官只依赖"表头行 + 列值"这一层结构，
用 openpyxl 造最小工作簿即可覆盖全部形态，且**不依赖真机 WPS / 基准夹具**。
"""
from __future__ import annotations

import datetime
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.core.readback import (  # noqa: E402
    ValueReadbackReport,
    _header_row_date_cols,
    _header_row_dates,
    _is_nonfinite,
    verify_values_readback,
)

D1 = datetime.date(2020, 8, 8)
D2 = datetime.date(2020, 9, 9)


def _make_wb(path: Path, *, prev_vals, new_vals, header_row=2,
             prev_date=D1, new_date=D2, extra_header=None):
    """造一个最小工作簿：一个数据表，列布局 = [占位列, 上一期列, 新一期列]。

    写**字面值**而非公式：判官用 ``data_only=True`` 读缓存值，而 openpyxl 写出的
    公式**没有缓存值**（读出来是 None）⇒ 那样测的就不是"值"而是"公式没算"。
    真机路径上这些值由 WPS 算好并写入缓存（本工具的既有读法）。
    """
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "监测表"
    # 表头行：列 2 = 上一期日期，列 3 = 新一期日期
    ws.cell(row=header_row, column=2, value=prev_date)
    ws.cell(row=header_row, column=3, value=new_date)
    if extra_header:
        for col, val in extra_header.items():
            ws.cell(row=header_row, column=col, value=val)
    for i, (p, n) in enumerate(zip(prev_vals, new_vals)):
        r = header_row + 1 + i
        ws.cell(row=r, column=1, value="点%d" % (i + 1))
        ws.cell(row=r, column=2, value=p)
        ws.cell(row=r, column=3, value=n)
    wb.save(path)
    return path


# --------------------------------------------------------------------------- #
# ① 正常样本：可判、无迹象
# --------------------------------------------------------------------------- #
def test_normal_sample_is_judged_and_clean(tmp_path):
    """正常样本：可判、三个迹象全为 0 ⇒ 不进 findings。"""
    p = _make_wb(tmp_path / "wb.xlsx",
                 prev_vals=[10.0, 20.0, 30.0], new_vals=[11.0, 21.0, 31.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    assert rpt.error is None, rpt.error
    assert len(rpt.sheets) == 1
    s = rpt.sheets[0]
    assert s.judged is True, s.note
    assert s.new_col == 3 and s.prev_col == 2, (s.new_col, s.prev_col)
    assert s.n_new == 3 and s.n_prev == 3
    assert s.missing_rows == 0 and s.nonfinite == 0
    assert s.identical_to_prev is False
    assert rpt.findings == []
    assert rpt.ok is True
    # 【2026-10-20 半开档开关 · 行为变更，理由写明】
    # 摘要里的档位标记**跟随开关**：开关开 → "V1/V2 判红"；开关关（当前）→ "观察期"。
    # 写死一个档位就是在**说谎**（关着的时候还说"判红"，用户会以为它会影响结果）。
    # 开关两个状态的行为各由 `test_summary_stage_marker_follows_the_switch` 钉住；
    # "不等于数值正确"一句**不变**（本模块仍是增量证据，不是全量证明）。
    from monitor_tool.core import readback
    _stage = "判红" if readback.VALUE_READBACK_V1V2_JUDGE else "观察期"
    assert any(_stage in ln for ln in rpt.summary_lines())
    assert any("不等于" in ln for ln in rpt.summary_lines())


# --------------------------------------------------------------------------- #
# ② 漏写：上一列有值、新列为空 ⇒ missing_rows 命中
# --------------------------------------------------------------------------- #
def test_missing_rows_are_detected(tmp_path):
    p = _make_wb(tmp_path / "wb.xlsx",
                 prev_vals=[10.0, 20.0, 30.0], new_vals=[11.0, None, 31.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    s = rpt.sheets[0]
    assert s.judged is True, s.note
    assert s.missing_rows == 1, s
    assert s.n_new == 2 and s.n_prev == 3
    assert rpt.findings and rpt.findings[0] is s
    assert rpt.ok is False
    assert any("漏写" in ln for ln in rpt.summary_lines())
    # W1-4 变异补测：有迹象时**不得**同时输出「未发现异常迹象」——两句话自相矛盾。
    # 原判据只断言"漏写行存在"，把 `not findings and judged` 改成 `or` 也照样绿。
    assert not any("未发现异常迹象" in ln for ln in rpt.summary_lines()), \
        "有迹象却输出『未发现异常迹象』：%r" % rpt.summary_lines()


# --------------------------------------------------------------------------- #
# ③ 脏值：NaN / ±inf ⇒ nonfinite 命中
# --------------------------------------------------------------------------- #
def test_excel_error_values_are_detected(tmp_path):
    """★ 本域**真实**的"脏值"形态：Excel 公式错误值（`#REF!` / `#N/A` …）。

    为什么不是 inf/NaN：**xlsx 的数值格根本装不下 inf/NaN**（openpyxl 与 WPS
    都会写成空/错误）⇒ 读回来是 None（"漏写"）而不是脏值 ⇒ 那条判据在文件路径上
    **几乎不可能触发**。
    而**错误值会以字符串形态落盘并被原样读回** —— 且本项目**真实发生过**
    （docs/用户手册.md K1：地墙应力计算表 175 处 `#REF!`；K1b：水压力 2 处 `#N/A`）。
    ⇒ 脏值判据必须查**错误值**，不是查 inf/NaN。
    """
    p = _make_wb(tmp_path / "wb.xlsx",
                 prev_vals=[10.0, 20.0, 30.0],
                 new_vals=[11.0, "#REF!", "#N/A"])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    s = rpt.sheets[0]
    assert s.judged is True, s.note
    assert s.error_cells == 2, s
    assert s.n_new == 3 and s.n_prev == 3, (s.n_new, s.n_prev)
    assert rpt.ok is False
    assert any("Excel 错误值" in ln for ln in rpt.summary_lines())


def test_nonfinite_is_defense_in_depth_only(tmp_path):
    """inf/NaN 在 xlsx 里存不下 ⇒ 该判据在文件路径上**不会**被触发（兜底而已）。"""
    p = _make_wb(tmp_path / "wb.xlsx",
                 prev_vals=[10.0, 20.0], new_vals=[11.0, float("inf")])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    s = rpt.sheets[0]
    assert s.judged is True, s.note
    # inf 落盘后变成空 ⇒ 读回来是 None ⇒ 表现为"漏写"而不是"非有限值"
    assert s.nonfinite == 0, "xlsx 装不下 inf ⇒ 这条判据在文件路径上不会触发"
    assert s.missing_rows == 1, s


# --------------------------------------------------------------------------- #
# ④ 平推拷贝：新列与上一列逐格相同 ⇒ identical_to_prev 命中
#    （用户手册 §4.1 记载的历史宏缺陷：把上一列的值原样拷到新列）
# --------------------------------------------------------------------------- #
def test_identical_to_previous_is_detected(tmp_path):
    p = _make_wb(tmp_path / "wb.xlsx",
                 prev_vals=[10.0, 20.0, 30.0], new_vals=[10.0, 20.0, 30.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    s = rpt.sheets[0]
    assert s.judged is True, s.note
    assert s.identical_to_prev is True, s
    assert any("平推拷贝" in ln for ln in rpt.summary_lines())


# --------------------------------------------------------------------------- #
# ⑤ 负向对照：新列**全 0**（合法的静默值）⇒ 不得报"平推拷贝"（防误报）
# --------------------------------------------------------------------------- #
def test_all_zero_new_column_is_not_flagged_as_copy(tmp_path):
    """全 0 的新列是合法情形（本期无变化）⇒ 不得误报"平推拷贝"。"""
    p = _make_wb(tmp_path / "wb.xlsx",
                 prev_vals=[0.0, 0.0, 0.0], new_vals=[0.0, 0.0, 0.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    s = rpt.sheets[0]
    assert s.judged is True, s.note
    assert s.identical_to_prev is False, "全 0 被误判成平推拷贝 —— 会把合法静默值骂成缺陷"
    assert rpt.findings == []


# --------------------------------------------------------------------------- #
# ⑥ 不可判（只有一个日期列）⇒ judged=False，且 ok=False（不可判 ≠ 没问题）
# --------------------------------------------------------------------------- #
def test_single_date_column_is_unjudged_and_not_ok(tmp_path):
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0], new_vals=[11.0])
    # 把表头的新日期抹掉 ⇒ 只剩 1 个日期列
    # ⚠ 必须「取出来再赋值」：`ws.cell(row, col, value=None)` 里的 value=None
    #   与「不传 value」无法区分（openpyxl 的签名默认值就是 None）⇒ 那只是**取**了
    #   单元格，值根本没被清掉（实测：日期仍在，表头仍是 2 个日期列）。
    from openpyxl import load_workbook
    wb = load_workbook(p)
    wb.active.cell(row=2, column=3).value = None
    wb.save(p)
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    s = rpt.sheets[0]
    assert s.judged is False, "只有一个日期列时**不得**判为已判"
    assert s.note, "不可判必须给出原因"
    assert rpt.ok is False, "不可判**不得**被当成『没问题』"
    assert any("不可判" in ln for ln in rpt.summary_lines())
    # W1-4 变异补测：不可判行必须引用**本表的原因**，不能退化成「未知原因」。
    assert any("缺「上一期」可比列" in ln for ln in rpt.summary_lines()), \
        "不可判原因未进摘要：%r" % rpt.summary_lines()


# --------------------------------------------------------------------------- #
# ⑦ 读不出 ⇒ error 非空、**不抛**（本模块的既有契约：永不抛错）
# --------------------------------------------------------------------------- #
def test_missing_file_yields_error_not_exception(tmp_path):
    rpt = verify_values_readback(str(tmp_path / "不存在.xlsx"), sheet_names=["监测表"])
    assert isinstance(rpt, ValueReadbackReport)
    assert rpt.error, "读不出必须有 error（不得静默当成『没有迹象』）"
    assert rpt.ok is False
    assert any("不等于数值正确" in ln for ln in rpt.summary_lines())


# --------------------------------------------------------------------------- #
# ⑧ 同源性：表头有两行、日期数相同 ⇒ 列号与日期值必须来自**同一行**
# --------------------------------------------------------------------------- #
def test_header_col_positions_and_dates_come_from_the_same_row():
    """两行日期数相同时，最容易"日期取一行、列号取另一行" ⇒ 值级判官会拿错列比。"""

    class FakeWS:
        def __init__(self, rows):
            self.rows = rows

        def iter_rows(self, **kw):
            for r in self.rows:
                yield r

    ws = FakeWS([
        (None, D1, D2),          # 第 1 行：两个日期
        (None, D1, D2),          # 第 2 行：同样两个日期（**并列**）
    ])
    cols = _header_row_date_cols(ws)
    dates = _header_row_dates(ws)
    # 两者必须**同源**：同一行的列号 ↔ 同一行的日期
    assert cols == [(2, D1), (3, D2)], cols
    assert dates == [D1, D2], dates
    # 再验：判定行若换成第 2 行，结论也必须自洽（列号/日期仍同源）
    ws2 = FakeWS([(None, D1), (None, D1, D2)])
    cols2 = _header_row_date_cols(ws2)
    dates2 = _header_row_dates(ws2)
    assert len(cols2) == len(dates2) == 2
    assert [d for _, d in cols2] == dates2, (cols2, dates2)


# --------------------------------------------------------------------------- #
# ⑨ 非有限值判定的边界：bool 不是数值、None 不是脏值
# --------------------------------------------------------------------------- #
def test_is_nonfinite_boundaries():
    assert _is_nonfinite(float("nan")) is True
    assert _is_nonfinite(float("inf")) is True
    assert _is_nonfinite(float("-inf")) is True
    assert _is_nonfinite(1e999) is True
    assert _is_nonfinite(0) is False
    assert _is_nonfinite(0.0) is False
    assert _is_nonfinite(None) is False
    assert _is_nonfinite(True) is False, "bool 是 int 的子类，但**不是**数值脏值"
    assert _is_nonfinite("x") is False


# --------------------------------------------------------------------------- #
# ⑩ 半开档开关：V1/V2 进 outcome=warn；V3 类**不进**；无迹象不改基调
#
# 开关 `readback.VALUE_READBACK_V1V2_JUDGE` 默认 **False（观察期）**：
# 开启条件是「连续 30 次真机运行零误报」（路线图 §R2-4；台账
# logs/uat_value_readback_batch.json）。2026-10-20 实测连跑 28 轮全干净后批次被中断、
# 续跑 2 轮未跑成 ⇒ 连续数归零 ⇒ **判据未达成 ⇒ 开关保持关闭**。
# ⚠ 刻意**不**把"跑失败的轮次"当成"不算失败"来凑数 —— 那是"改判据来消红"。
#
# 判别力要求：**每条都能"打坏它必红"** ——
#   ① 开关开 + V1（漏写）⇒ warn；② 开关开 + V2（错误值）⇒ warn；
#   ③ 开关开 + V3 类（平推拷贝）**不得**升级 warn；④ 开关开 + 无迹象 ⇒ 仍是 ok；
#   ⑤ **开关关 ⇒ V1/V2 也不升级**（当前生效口径，必须被钉住）；
#   ⑥ 失败类信号仍压过值级告警。
# --------------------------------------------------------------------------- #
def _result_with(rpt, *, saved_ok=True):
    """造一个只带值级结论的 RunResult（不跑 COM，纯派生口径）。

    ⚠ 必须显式给 ``saved_ok=True``：RunResult 的默认值是 **False**（"还没保存"），
    而 outcome 派生里「``not saved_ok`` ⇒ warn」是**失败类信号**、优先级最高
    —— 不设它的话每条用例都会拿到 warn，判据就测不出差别了。
    """
    from monitor_tool.core.run_core import RunResult
    r = RunResult()
    r.saved_ok = saved_ok
    r.value_readback = rpt
    return r


@pytest.fixture()
def judge_on(monkeypatch):
    """把半开档开关**打开**（用完自动还原）。"""
    from monitor_tool.core import readback
    monkeypatch.setattr(readback, "VALUE_READBACK_V1V2_JUDGE", True)


def test_switch_state_matches_documented_stage():
    """⚠ 档位开关与**路线图记载的档位**必须一致（路线图 §十七.1）。

    半开档的开启条件是「连续 30 次真机运行零误报」（台账
    logs/uat_value_readback_batch.json）。2026-10-20 达成并**已开启**。

    这条用例的作用：**档位是有门槛的，不是随手可拨的**。任何人想动它，
    必须同步更新路线图并写明理由（否则这里判红）——
    这正是"改判据必须显式申报"那条纪律的落地形式。
    """
    from monitor_tool.core import readback
    assert readback.VALUE_READBACK_V1V2_JUDGE is True, (
        "半开档开关被关上了：除非要**降档**（并同步改路线图 §十七.1 写明理由），"
        "否则应保持开启（连续 30 次真机零误报已于 2026-10-20 达成）")


def test_v1_missing_rows_downgrades_outcome_to_warn(tmp_path, judge_on):
    """V1（新列漏写）⇒ outcome=warn（开关开时）。"""
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0, 20.0, 30.0], new_vals=[11.0, None, 31.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    assert rpt.sheets[0].missing_rows == 1, rpt.sheets[0]
    assert _result_with(rpt).outcome == "warn", "V1 漏写必须把基调压到 warn"


def test_v2_error_cells_downgrade_outcome_to_warn(tmp_path, judge_on):
    """V2（新列里有 Excel 错误值）⇒ outcome=warn（开关开时）。"""
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0, 20.0], new_vals=[11.0, "#REF!"])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    assert rpt.sheets[0].error_cells == 1, rpt.sheets[0]
    assert _result_with(rpt).outcome == "warn", "V2 错误值必须把基调压到 warn"


def test_v3_identical_to_prev_does_not_downgrade_outcome(tmp_path, judge_on):
    """V3 类（平推拷贝）**不进**半开档：只报告，不改 outcome。

    理由：它要判"新列与上期的差是否在容差内"，而"哪一列是累计量"**因表而异**
    ⇒ 尚未能判。若把它也升成 warn，就是拿一条**判据本身还没成立**的信号去压基调。
    """
    p = _make_wb(tmp_path / "wb.xlsx",
                 prev_vals=[10.0, 20.0, 30.0], new_vals=[10.0, 20.0, 30.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    assert rpt.sheets[0].identical_to_prev is True, rpt.sheets[0]
    assert rpt.v1_v2_findings == [], "平推拷贝不属于 V1/V2 口径"
    assert _result_with(rpt).outcome == "ok", "V3 类不得升级为 warn"


def test_clean_values_keep_outcome_ok(tmp_path, judge_on):
    """无迹象 ⇒ 仍是 ok（升档**不得**把正常出数打成告警 —— 那是"守卫变噪音"）。"""
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0, 20.0], new_vals=[11.0, 21.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    assert rpt.v1_v2_findings == [], rpt.sheets[0]
    assert _result_with(rpt).outcome == "ok"


def test_switch_off_keeps_value_findings_out_of_outcome(tmp_path, monkeypatch):
    """⚠ **开关关** ⇒ V1/V2 **不**影响 outcome。

    这条钉住"观察期"语义：值级结论照常产出（摘要里能看到），但**不**改结果基调。
    ⚠ 显式把开关关掉再测 —— 默认档位由证据决定（当前是"开"），
    但"关"这个分支**必须**有人守着（降档时它就是生效口径）。
    """
    from monitor_tool.core import readback
    monkeypatch.setattr(readback, "VALUE_READBACK_V1V2_JUDGE", False)
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0, 20.0, 30.0], new_vals=[11.0, None, 31.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    assert rpt.sheets[0].missing_rows == 1, rpt.sheets[0]
    assert rpt.v1_v2_findings, "V1 迹象必须仍然被**发现**（只是不改 outcome）"
    assert _result_with(rpt).outcome == "ok", "开关关时 V1/V2 不得改变 outcome"


def test_summary_stage_marker_follows_the_switch(tmp_path, monkeypatch):
    """摘要的档位标记必须**跟随开关** —— 写死就是在说谎。

    开着说"判红"、关着说"观察期"：读者据此才知道它到底影不影响结果。
    ⚠ 两个分支都**显式**设置开关（默认档位由证据决定，不该被这条用例依赖）。
    """
    from monitor_tool.core import readback
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0, 20.0], new_vals=[11.0, 21.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    monkeypatch.setattr(readback, "VALUE_READBACK_V1V2_JUDGE", False)
    off_lines = rpt.summary_lines()
    assert any("观察期" in ln for ln in off_lines), off_lines
    assert not any("判红" in ln for ln in off_lines), off_lines
    monkeypatch.setattr(readback, "VALUE_READBACK_V1V2_JUDGE", True)
    on_lines = rpt.summary_lines()
    assert any("判红" in ln for ln in on_lines), on_lines
    assert not any("观察期" in ln for ln in on_lines), on_lines


def test_failure_signals_still_dominate_value_warnings(tmp_path, judge_on):
    """失败类信号（保存失败）仍压过值级告警 —— 标题不能比正文更乐观。"""
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0, 20.0, 30.0], new_vals=[11.0, None, 31.0])
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    res = _result_with(rpt)
    res.saved_ok = False
    assert res.outcome == "warn"
    # 反向：值级无迹象但保存失败 ⇒ 依然 warn（不得因升档而放松）
    p2 = _make_wb(tmp_path / "wb2.xlsx", prev_vals=[10.0], new_vals=[11.0])
    res2 = _result_with(verify_values_readback(str(p2), sheet_names=["监测表"]))
    res2.saved_ok = False
    assert res2.outcome == "warn", "保存失败必须判 warn（升档不得放松既有判据）"


def test_unjudged_sheet_does_not_downgrade_outcome(tmp_path, judge_on):
    """**不可判**（judged=False）不得升级为 warn。

    它不是"有问题"，是"没验" —— 但摘要里会逐表如实列出，不得被读成"没问题"。
    """
    p = _make_wb(tmp_path / "wb.xlsx", prev_vals=[10.0], new_vals=[11.0])
    from openpyxl import load_workbook
    wb = load_workbook(p)
    wb.active.cell(row=2, column=3).value = None
    wb.save(p)
    rpt = verify_values_readback(str(p), sheet_names=["监测表"])
    assert rpt.sheets[0].judged is False
    assert rpt.v1_v2_findings == []
    assert _result_with(rpt).outcome == "ok"


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）——
#   2026-10-20 修复：此前只跑 `pytest tests` 看不出这个缺口（聚合数正常），
#   而主套件入口是逐套件子进程 ⇒ 判红。两条入口必须同时绿。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


