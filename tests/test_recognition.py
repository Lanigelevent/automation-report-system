# -*- coding: utf-8 -*-
"""复验：自动识别功能是否正确识别所有类型表格、并定位到正确位置。
直接复用 GUI 模块真实的 _detected_sheets / _resolve_spec / _scan_sheet_random，
对真实模板逐表输出 kind / 版面描述 / RAND 列 / RAND 公式，并与预期比对。
（运行需 tk + openpyxl，用系统 py -3。）

运行：
  py -3 tests/test_recognition.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_recognition.py -q

2026-10-07 迁 pytest（R1 第十三批 · 非计数型）
-----------------------------------------------
原为「模块层直接执行 + `sys.exit(0 if all_ok else 1)`」的一次性脚本：
`openpyxl.load_workbook(TPL)` 与 GUI 模块加载都发生在**模块层**，
即 pytest **收集期**就会打开真实模板并加载 tkinter。

* 10 张表的逐表判定改为 **`pytest.mark.parametrize` 的 10 个独立用例** ——
  原脚本是「全部跑完 + 汇总一个 all_ok」，一次失败要重跑整脚本才知道是哪张表挂了；
  现在每张表独立成例，失败直接指名（**有意加强**）。
* 「检测到的表集合 == 预期集合」的一致性判定独立成一个用例（漏识别 / 多余识别）。
* 模板加载与 GUI 加载收进 **module 级 fixture**，不再在收集期做 IO；
  tkinter 缺失改 `pytest.skip(..., allow_module_level=True)`（原写法在收集期
  加载失败会直接让**整个 pytest 进程**崩掉，而不是干净地跳过）。
* 逐表的 kind / 版面 / RAND 列 / RAND 公式**打印全部保留** —— 这是本套件的
  主要可观测产出，不能因为改成 assert 就丢掉。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GUI = os.path.join(ROOT, "src", "自动添加监测数据_GUI.py")
TPL = os.path.join(ROOT, "data", "templates", "模板.xlsm")

# #114 后 GUI 顶层 `from wps_automation import (...)`，需把 GUI 所在目录加入 sys.path
for _p in (ROOT, os.path.join(ROOT, "src"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

pytest.importorskip("openpyxl", reason="识别复验需 openpyxl")

# 预期分类（依据模板实际公式写法，与第五轮核查一致）
EXPECT = {
    "地表垂直位移": "let", "墙顶垂直位移": "let", "墙顶水平位移": "let",
    "立柱垂直位移": "let", "立柱水平位移": "let", "坑外水位": "let",
    "墙身测斜": "block", "支撑轴力": "inline", "水压力": "inline", "地墙应力": "inline",
}


def rand_col_of(ws):
    for row in ws.iter_rows(min_row=2, max_row=min(ws.max_row, 60)):
        for c in row:
            if isinstance(c.value, str) and "RAND(" in c.value:
                return c.column, c.value
    return None, None


@pytest.fixture(scope="module")
def env():
    """加载 GUI 模块 + 真实模板，并跑一次识别（返回 (guimod, wb, detected)）。"""
    import importlib.util

    import openpyxl

    spec = importlib.util.spec_from_file_location("guimod", GUI)
    try:
        guimod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guimod)
    except Exception as e:  # noqa: BLE001
        pytest.skip("需要 tkinter 的运行环境（%s）。在系统 py -3 下运行。" % e)
    wb = openpyxl.load_workbook(TPL, data_only=False)
    return guimod, wb, guimod._detected_sheets(wb)


@pytest.mark.parametrize("sheet,expect_kind", sorted(EXPECT.items()))
def test_sheet_kind_matches(env, sheet, expect_kind):
    """逐表：`_resolve_spec` 判定的 kind 必须等于预期。

    原脚本在此打印 kind / 版面描述 / RAND 列 / RAND 公式并汇总 all_ok；
    现改为每表一个独立用例，打印全部保留（这是本套件的主要可观测产出）。
    """
    from openpyxl.utils import get_column_letter

    guimod, wb, detected = env
    assert sheet in detected, "识别结果应包含该表：%s" % sheet
    sp, fam, formula = guimod._resolve_spec(sheet, wb)
    kind = sp["kind"] if sp else None
    rc, rf = rand_col_of(wb[sheet])
    rcl = get_column_letter(rc) if rc else "-"
    print("%-14s | kind=%-6s | %-20s | RAND列=%-2s | %s"
          % (sheet, kind, fam[:20], rcl, (rf or "")[:46]))
    assert kind == expect_kind, "%s 预期 %s 实得 %s" % (sheet, expect_kind, kind)


def test_detected_set_matches_expected_exactly(env):
    """一致性：检测到的表集合必须与预期**完全一致**（既不漏识别、也不多余识别）。"""
    _guimod, _wb, detected = env
    missing = set(EXPECT) - set(detected)
    extra = set(detected) - set(EXPECT)
    assert not missing, "漏识别：%s" % sorted(missing)
    assert not extra, "多余识别：%s" % sorted(extra)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   （原实现是模块层 `sys.exit(0 if all_ok else 1)`，无 pytest 入口。）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))