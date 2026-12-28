# -*- coding: utf-8 -*-
"""模板契约（``core/template_contract.py``）的判据与**接线**守卫。

为什么要有这个套件
------------------
2026-10-23 的三方独立审查（开发者 / 测试者 / 真实用户）**独立地**指向同一类缺陷：
**判据只接进了测试、没接进产品**（F1：天气判据零消费者 —— 判据写得对，
1416 个单测 + 18 个真机套件照样全绿，而 exe 里没人消费它）。

本模块是"吸收外部经验（Templates are a contract）"新增的前置断言
⇒ 必须防它重蹈覆辙。因此本套件覆盖四层：

  ① **判据本身**：每条契约该报必报、该不报不报；
  ② **未验证 ≠ 满足**：不许把"没验"渲染成"通过"（本仓反复在治的形态）；
  ③ **接线**：契约结论必须进 ``RunResult.template_warnings``；
  ④ **产品接线**：``template_warnings`` 必须出现在 ``summary_lines()`` 里 ——
     否则界面看不见 ⇒ 又一次"只接到测试"。

⚠ ③④ 才是本套件的核心：**判据单测全绿 ≠ 用户看得见**。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 core/run_session.py ⇒ 契约检查的
#   **接线点**（`_prepare_execution`）在 run_session，名字在**它**的命名空间里解析
#   ⇒ 打桩必须打在 run_session（打在 run_core 上是**空转**：射针不响）。
from monitor_tool.core import run_session as _rsn  # noqa: E402
from monitor_tool.core.run_core import RunResult  # noqa: E402
from monitor_tool.core.template_contract import (  # noqa: E402
    ContractView,
    build_view,
    check_contract,
    contract_state,
)


# --------------------------------------------------------------------------- #
# ① 判据本身
# --------------------------------------------------------------------------- #
def _ok_view(**kw) -> ContractView:
    """一份**满足契约**的视图（各用例只改自己关心的那一项）。"""
    base = dict(
        config_sheet="_WeatherConfig",
        weather_sheet="Sheet1",
        data_sheets=("地表垂直位移",),
        weather_headers=("城市", "日期", "天气", "气温", "风速"),
        daily_provided=False,
        daily_readable=None,
    )
    base.update(kw)
    return ContractView(**base)


def test_satisfied_contract_reports_nothing() -> None:
    """契约满足 ⇒ **空列表**（没有告警就别制造噪音）。"""
    assert check_contract(_ok_view()) == []


def test_missing_weather_sheet_is_reported() -> None:
    """没有天气表 ⇒ 必须报（否则天气栏静默为空，用户以为"没天气"）。"""
    msgs = check_contract(_ok_view(weather_sheet=None))
    assert any("没有天气表" in m for m in msgs), msgs


def test_missing_weather_header_is_reported() -> None:
    """天气表缺表头（如"风速"）⇒ 必须报（封面读不到那一项）。"""
    msgs = check_contract(_ok_view(weather_headers=("城市", "日期", "天气", "气温")))
    assert any("风速" in m for m in msgs), msgs


def test_missing_date_column_is_reported() -> None:
    """天气表没有日期列 ⇒ 必须报（宏的天气步只读它，缺了整列天气不生效）。"""
    msgs = check_contract(_ok_view(weather_headers=("城市", "天气", "气温", "风速")))
    assert any("日期" in m for m in msgs), msgs


def test_no_data_sheet_is_reported() -> None:
    """没有监测数据表 ⇒ 必须报（产出会是"看起来完整、实际空"）。"""
    msgs = check_contract(_ok_view(data_sheets=()))
    assert any("没有监测数据表" in m for m in msgs), msgs


def test_missing_config_sheet_is_reported() -> None:
    """定位不到配置表 ⇒ 必须报（面板设置无处写入）。"""
    msgs = check_contract(_ok_view(config_sheet=None))
    assert any("配置表" in m for m in msgs), msgs


def test_unreadable_daily_is_reported() -> None:
    """提供了日报表却读不到 ⇒ 必须报（联动刷新与 PDF 导出都会落空）。"""
    msgs = check_contract(_ok_view(daily_provided=True, daily_readable=False))
    assert any("日报表" in m for m in msgs), msgs


# --------------------------------------------------------------------------- #
# ② 未验证 ≠ 满足
# --------------------------------------------------------------------------- #
def test_unverified_is_not_reported_as_satisfied() -> None:
    """**读不到模板** ⇒ 结论必须是"未验证"，绝不能是"满足"。

    ⚠ 这是本仓反复在治的形态：「读不到盘当校验通过」。
    """
    view = ContractView(unverified="读文件失败")
    msgs = check_contract(view)
    assert msgs, "未验证时不得返回空列表（空列表会被读成『一切正常』）"
    assert any("未验证" in m for m in msgs), msgs
    assert contract_state(view, msgs) == "未验证"


def test_contract_state_has_three_states() -> None:
    """契约结论是**三态**（满足 / 未满足 / 未验证）——两态会把"没验"读成"满足"。"""
    assert contract_state(_ok_view(), []) == "满足"
    bad = _ok_view(weather_sheet=None)
    assert contract_state(bad, check_contract(bad)) == "未满足"


# --------------------------------------------------------------------------- #
# ③④ 接线（判据 ⇒ 结果对象 ⇒ 用户可见的摘要）
# --------------------------------------------------------------------------- #
def test_template_warnings_reach_summary_lines() -> None:
    """``template_warnings`` 必须出现在 ``summary_lines()`` 里。

    ⚠ 这是 2026-10-23 发现的**第二类"只接到测试"缺陷**：``template_warnings``
    被写进 ``RunResult``，却**全仓没有任何消费者**（只有测试在读）⇒
    幻影列 / 规模护栏 / 模板契约的告警止于内存，用户在弹窗里永远看不到。
    """
    r = RunResult()
    r.template_warnings.append("模板契约未满足：伪告警（接线自检）")
    text = "\n".join(r.summary_lines())
    assert "伪告警（接线自检）" in text, (
        "模板告警必须进摘要（用户可见）：%r" % (r.summary_lines(),))


def test_contract_is_wired_into_run_core(tmp_path, monkeypatch) -> None:
    """契约结论必须**真的**跑在生产路径上，并进 ``RunResult.template_warnings``。

    ⚠ 这里**打桩判据函数**（``check_contract``）是故意的：本用例要验的是**接线**
    （判完有没有送到用户眼前），判据本身由上面的用例独立覆盖。
    若不在这里造一份"真模板"，反而要拆掉宏保全 / TZFIX 两道真闸门才能跑通。
    """
    from test_run_core_fake import _no_exception, _rich_setup, _run_quiet_res

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    _fake = "模板契约（接线自检）：伪告警"
    monkeypatch.setattr(_rsn, "check_contract", lambda view: [_fake])
    err, _hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None, "run_core 必须回传 RunResult（告警才有挂载点）"
    assert _fake in res.template_warnings, (
        "模板契约结论必须进 RunResult.template_warnings：%r" % (res.template_warnings,))
    assert _fake in "\n".join(res.summary_lines()), (
        "模板契约结论必须进摘要（用户看得见）：%r" % (res.summary_lines(),))


def test_contract_state_reaches_result(tmp_path, monkeypatch) -> None:
    """契约的**三态结论**必须进结果对象（"未验证"不能被读成"满足"）。"""
    from test_run_core_fake import _no_exception, _rich_setup, _run_quiet_res

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    monkeypatch.setattr(_rsn, "check_contract", lambda view: [])
    monkeypatch.setattr(_rsn, "contract_state", lambda view, msgs: "未满足")
    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None
    assert res.contract_state == "未满足", res.contract_state
    assert "模板契约：未满足" in "\n".join(res.summary_lines())


# --------------------------------------------------------------------------- #
# build_view：读不到必须显式说"未验证"（不许静默当"满足"）
# --------------------------------------------------------------------------- #
class _Boom:
    """任何访问都抛异常的工作簿替身。"""

    def __getattr__(self, name):
        raise RuntimeError("炸了")


def test_build_view_reports_unverified_when_workbook_breaks() -> None:
    """工作簿读不出 ⇒ ``build_view`` 必须标"未验证"，不许假装"没有天气表"。

    ⚠ 二者都产出"一条告警"，但**语义完全不同**：前者是"没验"，
    后者会被用户读成"你的模板没有天气表"（错误归因）⇒ 必须区分。
    """
    view = build_view(_Boom())
    assert view.unverified, "工作簿读不出时必须标未验证：%r" % (view,)
    assert contract_state(view, check_contract(view)) == "未验证"


def test_build_view_on_empty_workbook_is_verified_but_unsatisfied(tmp_path) -> None:
    """工作簿能读、但**结构不满足** ⇒ 是"未满足"（不是"未验证"）。

    ⚠ 与上一条的区别就是本套件的核心：两者都产出"一条告警"，
    但语义完全不同 —— "未验证"= 没查；"未满足"= 查了，确实不合契约。
    """
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    wb.create_sheet(title="随便一张表")
    p = tmp_path / "空模板.xlsx"
    wb.save(str(p))
    wb.close()

    view = build_view(openpyxl.load_workbook(str(p)))
    assert not view.unverified, "能读的工作簿不该标未验证：%r" % (view,)
    assert contract_state(view, check_contract(view)) == "未满足"
    msgs = check_contract(view)
    assert any("没有天气表" in m for m in msgs), msgs



def test_unprovided_daily_never_warns_even_if_unreadable() -> None:
    """**没提供**日报表时不得报「日报表读不到」——哪怕可读状态是 False。

    判别力：`if view.daily_provided and view.daily_readable is False` 的 `and`
    写成 `or` ⇒ 只要 `daily_readable is False` 就告警 ⇒ 用户被一条**不存在的
    结构缺口**拦在运行前（"我根本没填日报表，凭什么说它读不到"）。
    """
    msgs = check_contract(_ok_view(daily_provided=False, daily_readable=False))
    assert not any("日报表" in m for m in msgs), msgs

if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    raise SystemExit(pytest.main([__file__, "-v"]))
