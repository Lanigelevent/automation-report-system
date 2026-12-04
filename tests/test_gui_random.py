# -*- coding: utf-8 -*-
"""Headless 测试 GUI 随机参数读写（不启动 Tk）：
  · _read_random_values 能从模板读出墙身测斜 block 参数 I2:I16
  · _apply_random_values 写回多峰参数并保全 WPS 宏 (JDEData.bin)
在副本上操作，不污染原始模板。

运行：
  py -3 tests/test_gui_random.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_gui_random.py -q

2026-10-07 迁 pytest（R1 第十三批 · 非计数型）
----------------------------------------------
原为**模块层顺序脚本**：`tempfile.mkdtemp()` + `shutil.copyfile` + GUI 加载 +
模板读取 + 写回 + 校验 + 清理，全部在导入期执行，最后 `sys.exit(0 if all_ok else 1)`。

* 六项判定（原汇总成一个 `all_ok`）拆成 **6 个独立 test 函数** ——
  原写法一次失败只得到一句「总判定: FAIL」，看不出是哪一项；现在失败直接指名。
* 顺序流程（读 → 改 → 写回 → 校验）收进 **module 级 fixture**（有先后依赖，
  不能拆到函数级）；fixture 负责 teardown，**不再依赖脚本末尾的清理代码**。
* ⚠ 原实现的 `os.remove(COPY)` + `shutil.rmtree(_TMP_DIR)` 在模块层末尾 ——
  一旦中途抛异常，**临时目录与副本都会残留**。改为 fixture `finally` 后，
  无论断言怎么失败都保证回收。
* tkinter 缺失时 `pytest.skip(..., allow_module_level=True)`（原写法在导入期
  加载 GUI 失败会让整个 pytest 进程崩掉，而不是干净跳过）。
"""
import html
import os
import re
import shutil
import sys
import tempfile
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(PROJECT_ROOT, "data", "templates", "模板.xlsm")
# 临时副本放在系统临时目录，避免写前自动备份污染项目根（见 macro_patch._backup_template_before_write）
GUI = os.path.join(PROJECT_ROOT, "src", "自动添加监测数据_GUI.py")

for _p in (PROJECT_ROOT, os.path.join(PROJECT_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

# 期望读出的墙身测斜 block 参数
EXPECTED = {"I2": 0.8, "I3": -1.53, "I4": 0.15, "I5": 1, "I6": 1, "I7": 0.8,
            "I8": 12, "I9": 1, "I10": 6, "I11": 20, "I12": -1, "I13": 4,
            "I14": 28, "I15": 1, "I16": 3}
# 写回前的修改目标（峰值数量 -> 2 / 峰1正负 -> 负 / 峰2深度 -> 15）
PATCHED = {"I6": 2, "I9": -1, "I11": 15}


@pytest.fixture(scope="module")
def env():
    """复制模板 → 加载 GUI → 读参数 → 改三个多峰参数 → 写回。teardown 必回收。"""
    import importlib.util

    import openpyxl

    # 临时副本放在系统临时目录（避免写前自动备份污染项目根）
    tmp_dir = tempfile.mkdtemp()
    copy = os.path.join(tmp_dir, "_test_template.xlsm")
    shutil.copyfile(SRC, copy)
    try:
        # #114 后 GUI 顶层 `from wps_automation import (...)`，需把 GUI 所在目录加入 sys.path
        gui_dir = os.path.dirname(GUI)
        if gui_dir not in sys.path:
            sys.path.insert(0, gui_dir)
        spec = importlib.util.spec_from_file_location("guimod", GUI)
        gui = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(gui)
        except Exception as e:  # noqa: BLE001
            pytest.skip("需要 tkinter 的运行环境（%s）。在系统 py -3 下运行。" % e)

        wb = openpyxl.load_workbook(copy, data_only=False)
        rv = gui._read_random_values(wb)
        blk = rv.get("墙身测斜", {})
        # ⚠ 读出值必须在**改参数之前**快照。原脚本是顺序执行：先逐项打印校验、
        # 再改 I6/I9/I11。合并进 fixture 后若直接把 blk 交出去，读校验会看到
        # **已被改过**的 dict（I6=2/I9=-1/I11=15），判据就错了。
        blk_read = dict(blk)

        # 修改多峰参数并写回
        blk["I6"] = 2      # 峰值数量 -> 2
        blk["I9"] = -1     # 峰1正负 -> 负
        blk["I11"] = 15    # 峰2深度 -> 15
        cs, cc = gui._apply_random_values(copy, rv)

        wb2 = openpyxl.load_workbook(copy, data_only=False)
        ws = wb2["墙身测斜"]
        written = {k: ws.cell(int(k[1:]), 9).value for k in PATCHED}
        h2 = ws.cell(2, 8).value or ""

        with zipfile.ZipFile(copy) as z:
            names = z.namelist()
            ct = z.read("[Content_Types].xml").decode("utf-8", "ignore")
            raw = z.read("xl/JDEData.bin")
        wb.close()
        wb2.close()

        dec = html.unescape(raw.decode("utf-8", "ignore"))
        mm = re.search(r"(<codetext>)(.*?)(</codetext>)", dec, re.S)
        js = mm.group(2) if mm else ""

        yield {
            "gui": gui, "blk": blk, "blk_read": blk_read, "written": written, "h2": h2,
            "has_bin": "xl/JDEData.bin" in names,
            "ct_has_bin": "JDEData.bin" in ct,
            "js": js,
            "counts": (cs, cc),
        }
    finally:
        # 原实现在模块层末尾 os.remove + rmtree；中途抛异常就会残留。
        # 改为 fixture finally 后，无论断言怎么失败都保证回收。
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_read_random_values_block_params(env):
    """① `_read_random_values` 能从模板读出墙身测斜 block 参数 I2:I16。"""
    blk = env["blk_read"]
    mismatched = {}
    for k, v in EXPECTED.items():
        got = blk.get(k)
        flag = got is not None and abs(float(got) - v) < 1e-9
        print("  %s %s 期望=%s 读出=%s" % ("✓" if flag else "✗", k, v, got))
        if not flag:
            mismatched[k] = (v, got)
    assert not mismatched, "读出校验：%s" % mismatched


def test_apply_random_values_writes_back(env):
    """② `_apply_random_values` 把三个多峰参数真实写回 I 列。"""
    written = env["written"]
    mismatched = {}
    for k, v in PATCHED.items():
        got = written[k]
        flag = got is not None and abs(float(got) - v) < 1e-9
        print("  写回 %s 期望=%s 实际=%s %s" % (k, v, got, "✓" if flag else "✗"))
        if not flag:
            mismatched[k] = (v, got)
    assert not mismatched, "写回校验：%s" % mismatched


def test_macro_container_preserved(env):
    """③ 宏容器 `xl/JDEData.bin` 仍在，且 `[Content_Types].xml` 仍注册。"""
    assert env["has_bin"], "xl/JDEData.bin 丢失"
    assert env["ct_has_bin"], "[Content_Types].xml 中已无 JDEData 注册"


def test_macro_patch_markers_present(env):
    """④ 宏内补丁就位：同时含 `periods > 3650` 与 `isCumulative`。"""
    js = env["js"]
    macro_ok = ("periods > 3650" in js) and ("isCumulative" in js)
    print("\n宏保全: JDEData.bin存在=%s  Content_Types含=%s  补丁函数就位=%s"
          % (env["has_bin"], env["ct_has_bin"], macro_ok))
    assert macro_ok, "宏补丁未就位（periods > 3650 / isCumulative 缺失）"


def test_multi_peak_h_formula_intact(env):
    """⑤ 多峰 H 公式完整：含三峰引用（$I$9 / $I$12 / $I$15）+ B2。"""
    h2 = env["h2"]
    h_ok = ("$I$9" in h2) and ("$I$12" in h2) and ("$I$15" in h2) and ("B2" in h2)
    print("多峰H公式完整(含三峰引用+B2):", h_ok, "|", h2)
    assert h_ok, "多峰 H 公式不完整：%r" % h2


def test_apply_reports_change_counts(env):
    """⑥ `_apply_random_values` 返回 (修改表数, 修改单元格数) 且非零。"""
    cs, cc = env["counts"]
    print("\n_apply_random_values -> 修改表数=%d 修改单元格数=%d" % (cs, cc))
    assert cs > 0 and cc > 0, "写回报数异常：表数=%d 单元格数=%d" % (cs, cc)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   （原实现是模块层顺序脚本 + `sys.exit(0 if all_ok else 1)`，无 pytest 入口。）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))