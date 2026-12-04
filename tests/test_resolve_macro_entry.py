# -*- coding: utf-8 -*-
"""O3 · 宏入口可编程性守卫 —— `app.Run` 只能调用**零参**函数。

缺陷形态（本轮全量测试 P1-2 真机实测）：
    ``resolve_run_macro`` 原实现只判 ``f"function {preferred}(" in bin_text``，
    **不看参数表** ⇒ 传入带参的内部 API（``MF_AddColumnsToSheets(sheetList,
    label)``）会被判为"可用"并原样返回。而 ``app.Run`` 对带参函数
    **静默无效**（不抛异常）⇒ ``macro_ok=True`` / ``saved_ok=True``，
    实际 **10/10 表零新增日期**（日期序列号最大 44548 未变）。

真实模板实测数据（本轮 o3_probe.py）：
    ``一键合并执行()``                零参 → app.Run 正常，10/10 表全追加
    ``RunAllMacros()``                零参 → 可调用
    ``MF_AppendNextDateColumn()``    零参 → 可调用
    ``MF_AddColumnsToSheets(sheetList, label)``  带参 → 静默无效

判别力：把 ``resolve_run_macro`` 退回「不看参数表」→ 本文件用例立即判红。
"""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from monitor_tool.core import template_recog as tr  # noqa: E402
from monitor_tool.core import template_patch as tm  # noqa: E402
from monitor_tool.core.constants import MACRO_DEFAULT  # noqa: E402


def _real_js() -> str:
    """取一份真实模板宏的解码文本；取不到就跳过（不静默造断言）。"""
    for cand in ("data/汇总表.xlsm", "data/汇总表_外壳E2E.xlsm"):
        p = os.path.join(ROOT, cand)
        if os.path.exists(p) and tm.verify_macro(p).get("has_bin"):
            js, _ = tm._read_bin_js(p)
            if js:
                return js
    pytest.skip("无含宏基准模板，跳过")


# ---------------------------------------------------------------- resolve
def test_real_entry_is_returned():
    """正常路径：默认宏名在真实模板中零参存在 → 原样返回。"""
    js = _real_js()
    assert MACRO_DEFAULT in tr._zero_arg_funcs(js), (
        "夹具自检：真实模板应定义零参的 %s" % MACRO_DEFAULT)
    assert tr.resolve_run_macro(js, MACRO_DEFAULT) == MACRO_DEFAULT


def test_internal_api_is_not_returned_verbatim():
    """★ 核心守卫：带参内部 API **不得**被原样放行。

    缺陷形态下这里会返回 ``MF_AddColumnsToSheets``，而它带参 ⇒ app.Run 静默无效。
    """
    js = _real_js()
    assert "function MF_AddColumnsToSheets(" in js, "夹具自检：应存在该内部 API"
    zero = tr._zero_arg_funcs(js)
    assert "MF_AddColumnsToSheets" not in zero, \
        "夹具自检：MF_AddColumnsToSheets 应带参、不在零参集合内"

    resolved = tr.resolve_run_macro(js, "MF_AddColumnsToSheets")
    assert resolved != "MF_AddColumnsToSheets", (
        "★ 带参内部 API 不得被 resolve_run_macro 原样返回"
        "（app.Run 对带参函数静默无效 ⇒ 会「报成功但零产出」）；实际返回=%r" % resolved)
    assert resolved in zero, (
        "改用后的宏名必须是零参函数；实际=%r" % resolved)


def test_unknown_name_falls_back_to_zero_arg_entry():
    """模板改名/宏名错配 → 必须回退到**零参**的一键入口，而不是带参内部 API。"""
    js = _real_js()
    resolved = tr.resolve_run_macro(js, "根本不存在的宏名XYZ")
    zero = tr._zero_arg_funcs(js)
    assert resolved in zero, (
        "回退结果必须是零参函数；实际=%r（不在零参集合 %r）" % (resolved, sorted(zero)[:10]))


def test_zero_arg_detection_is_precise():
    """零参判据本身：带空格/带默认值的都不算零参。"""
    assert tr._zero_arg_funcs("function A(){}\nfunction B( x ){}\nfunction C(a){}\n") == {"A"}


def test_has_defined_func_ignores_params():
    assert tr._has_defined_func("function Q(a,b){}", "Q") is True
    assert tr._has_defined_func("function Q(){}", "Q") is True
    assert tr._has_defined_func("function R(){}", "Q") is False


# ---------------------------------------------------------------- runnable 闸
def test_is_runnable_rejects_internal_api():
    """run_core 启动前的可编程性硬闸：带参 API 必须被拒。"""
    p = None
    for cand in ("data/汇总表.xlsm", "data/汇总表_外壳E2E.xlsm"):
        q = os.path.join(ROOT, cand)
        if os.path.exists(q) and tm.verify_macro(q).get("has_bin"):
            p = q
            break
    if p is None:
        pytest.skip("无含宏基准模板，跳过")

    assert tr.is_runnable_macro(p, MACRO_DEFAULT) is True, "默认宏名应可运行"
    assert tr.is_runnable_macro(p, "MF_AddColumnsToSheets") is False, (
        "★ 带参内部 API 必须被 is_runnable_macro 拒绝"
        "（否则 run_core 会白启动 WPS、白等宏、静默零产出）")
    assert tr.is_runnable_macro(p, "不存在的宏名") is False, "不存在的宏名应拒绝"


def test_is_runnable_allows_when_text_unreadable(tmp_path):
    """读不出宏文本时**放行**（不作为拒绝依据）——真正的硬闸是 K12 缺 bin。"""
    empty = tmp_path / "empty.xlsm"
    empty.write_bytes(b"")
    # 文件不存在 / 不可解析 → 不抛异常且放行
    assert tr.is_runnable_macro(str(empty), MACRO_DEFAULT) is True
    assert tr.is_runnable_macro(str(tmp_path / "不存在.xlsm"), MACRO_DEFAULT) is True


if __name__ == "__main__":
    raise SystemExit(pytest.main([os.path.abspath(__file__), "-v"]))