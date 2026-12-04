# -*- coding: utf-8 -*-
"""Headless 回归测试：合并原子保存 + 统一开关写入（Tier B 重构验证）。
不启动 Tk；在副本上操作，不污染原始模板。

运行：
  py -3 tests/test_save_unify.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_save_unify.py -q

2026-10-07 迁 pytest（R1 第十四批 · 非计数型）
-----------------------------------------------
原为**模块层顺序脚本**：`mkdtemp` + `copyfile` + GUI 加载 + 单元/集成两段校验 +
模块层末尾 `os.remove` / `rmtree`，最后 `sys.exit(0 if all_ok else 1)`。

* 四项判定（原汇总成一个 `all_ok`）拆成 **4 个独立 test 函数** ——
  原写法一次失败只得到一句「总判定: FAIL」，看不出是哪一项；现在失败直接指名。
* 顺序流程（读随机参数 → 改多峰 → 合并保存 → 回读校验）收进 **module 级 fixture**。
* ⚠ 原实现的 `os.remove(COPY)` + `shutil.rmtree(_TMP_DIR)` 在**模块层末尾** ——
  中途抛异常则临时目录与副本**全部残留**。改为 fixture `finally` 后，
  无论断言怎么失败都保证回收（与同批 `test_gui_random` 同一处修法）。
* tkinter 缺失改 `pytest.skip(..., allow_module_level=True)`（原写法在导入期
  加载 GUI 失败会让整个 pytest 进程崩掉，而非干净跳过）。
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

# ---- 单元：_plan_switch_writes 纯算法用的假 _WeatherConfig 开关区块（仅 col A 键名） ----
# 行结构：其它区块标题、配置项、开关区块开始、两个已管理开关、一个未管理开关、其它说明
_ROWS = [
    "=== 其它配置 ===",
    "GEN_PERIODS",
    "=== 工作表自动新增数据开关 ===",
    "墙身测斜",
    "支撑轴力",
    "天气查询",       # 区块内但 GUI 未管理 -> 应保持原值，不被翻转
    "=== 其它配置 ===",  # 关闭开关区块（含 === 标题，in_section 变 False）
]


def _fake_read(r, c):
    if c != 1:
        return None
    return _ROWS[r - 1] if 1 <= r <= len(_ROWS) else None


@pytest.fixture(scope="module")
def env():
    """加载 GUI + 复制模板 → 改多峰参数 → 合并保存一次，回读校验所需的全部实测量。"""
    import importlib.util

    import openpyxl

    tmp_dir = tempfile.mkdtemp()
    copy = os.path.join(tmp_dir, "_test_save_unify.xlsm")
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

        wb0 = openpyxl.load_workbook(copy, data_only=False)
        rv = gui._read_random_values(wb0)
        wb0.close()
        # 调两个多峰参数
        rv.setdefault("墙身测斜", {})["I6"] = 3
        rv["墙身测斜"]["I11"] = 18

        config_values = {"GEN_PERIODS": "5", "GEN_INTERVAL_DAYS": "1"}
        sheet_values_full = {"墙身测斜": True, "支撑轴力": False, "立柱水平位移": True}
        label_map = {"GEN_PERIODS": "连续生成期数", "GEN_INTERVAL_DAYS": "每期间隔天数"}

        upd, appd, cs, cc = gui.save_full_config(copy, config_values, sheet_values_full,
                                                 label_map, rv)

        wb2 = openpyxl.load_workbook(copy, data_only=False)
        cfg = wb2["_WeatherConfig"]
        gen_periods = None
        for row in cfg.iter_rows(values_only=True):
            if row and row[0] == "GEN_PERIODS":
                gen_periods = row[1]
                break
        ws_cx = wb2["墙身测斜"]
        i6, i11 = ws_cx["I6"].value, ws_cx["I11"].value
        with zipfile.ZipFile(copy) as z:
            names = z.namelist()
            raw = z.read("xl/JDEData.bin")
        wb2.close()

        dec = html.unescape(raw.decode("utf-8", "ignore"))
        mm = re.search(r"(<codetext>)(.*?)(</codetext>)", dec, re.S)
        js = mm.group(2) if mm else ""

        yield {
            "gui": gui, "counts": (upd, appd, cs, cc),
            "gen_periods": gen_periods, "i6": i6, "i11": i11,
            "has_bin": "xl/JDEData.bin" in names, "js": js,
        }
    finally:
        # 原实现在模块层末尾 os.remove + rmtree；中途抛异常就会残留。
        # 改为 fixture finally 后，无论断言怎么失败都保证回收。
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_plan_switch_writes_algorithm(env):
    """① 单元：`_plan_switch_writes` 纯算法（区块内未托管键不得被翻转）。"""
    gui = env["gui"]
    # GUI 管理：墙身测斜=开，支撑轴力=关；天气查询不在 managed 中（应保持 false 不变）
    sheet_values = {"墙身测斜": True, "支撑轴力": False}
    updates, missing_on, section_end_row = gui._plan_switch_writes(
        _fake_read, len(_ROWS), sheet_values)
    print("\n[单元] _plan_switch_writes: updates=%s missing_on=%s section_end_row=%s"
          % (updates, missing_on, section_end_row))
    # 期望：墙身测斜(row4)->true(已 true，仍写入 true)，支撑轴力(row5)->false；
    # 天气查询(row6)未管理不翻转
    assert updates == [(4, "true"), (5, "false")], "开关规划算法"
    assert missing_on == [], "开关规划算法"
    assert section_end_row == 6, "开关规划算法"


def test_config_value_written_back(env):
    """② 集成：合并保存后配置项 `GEN_PERIODS` 写回为 5。"""
    gen_periods = env["gen_periods"]
    ok_cfg = (str(gen_periods).strip() == "5")
    print("\n[集成] save_full_config -> counts=%s" % (env["counts"],))
    print("  配置 GEN_PERIODS 写回=5:", ok_cfg)
    assert ok_cfg, "GEN_PERIODS 写回异常：%r" % (gen_periods,)


def test_random_params_written_back(env):
    """③ 集成：同一次保存里，多峰随机参数 I6=3 / I11=18 一并写入。"""
    i6, i11 = env["i6"], env["i11"]
    ok_rand = (i6 == 3 and i11 == 18)
    print("  随机 I6=3/I11=18:", ok_rand)
    assert ok_rand, "多峰随机写回异常：I6=%r I11=%r" % (i6, i11)


def test_macro_preserved(env):
    """④ 宏保全：`xl/JDEData.bin` 仍在，且补丁函数（`periods > 3650` / `isCumulative`）就位。"""
    js = env["js"]
    ok_macro = (env["has_bin"] and "periods > 3650" in js and "isCumulative" in js)
    print("  宏保全 JDEData.bin+补丁:", ok_macro)
    assert ok_macro, "宏未保全（JDEData.bin 丢失或补丁缺失）"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   （原实现是模块层顺序脚本 + `sys.exit(0 if all_ok else 1)`，无 pytest 入口。）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))