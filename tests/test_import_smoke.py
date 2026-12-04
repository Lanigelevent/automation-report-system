# -*- coding: utf-8 -*-
"""全模块导入冒烟：包内每个 .py 都能独立 import 成功。

存在意义：本包是「行为中性拆分」的产物，各模块保留了原巨型导入头。清理未使用
导入（tools/_check_unused_imports.py 报告）时，删错一个名字只会在**导入期**
炸，而业务测试可能根本走不到那条路径——所以需要一道专门守门的冒烟测试。

同时守卫：
  * 顶层 GUI 入口模块（自动添加监测数据_GUI.py）可加载；
  * 拆分 shim（wps_automation.py）对所有历史导出名仍可 re-export。

tkinter 缺失时优雅 SKIP（与 test_gui_logic 等保持一致）。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 4 条 base 保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
* tkinter 探测从 `main()` 内部搬到**模块级 `pytest.importorskip`**：
  原写法里探测只在脚本路径生效；`pytest tests/` 直接跑时**完全不探测**，
  无 tkinter 环境会变成一堆红色 ImportError 噪音，而不是干净的 skip。
* 原 `if not broken: _ok(...) else: _bad(...)` 的分支改为单条 assert。
"""
import importlib
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

pytest.importorskip("tkinter", reason="需要 tkinter（无 tk 环境请用系统 py -3）")


def iter_modules():
    """产出包内所有模块的 dotted 名（含包自身，跳过 __pycache__）。"""
    pkg_dir = os.path.join(_ROOT, "src", "monitor_tool")
    for dirpath, dirnames, filenames in os.walk(pkg_dir):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        rel = os.path.relpath(dirpath, _ROOT).replace("\\", "/")
        pkg = rel.replace("/", ".")
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            if fn == "__init__.py":
                yield pkg
            else:
                yield "%s.%s" % (pkg, fn[:-3])


def test_import_all_modules():
    """包内每个模块都能独立 import。

    PASS 文案（迁移前 `_ok` 记录）：包内 N 个模块全部可导入
    """
    mods = sorted(set(iter_modules()))
    assert mods, "发现 monitor_tool 模块"                   # 一个都没找到即失败
    broken = []
    for m in mods:
        try:
            importlib.import_module(m)
        except Exception as e:  # noqa: BLE001
            broken.append("%s: %s: %s" % (m, type(e).__name__, e))
    # 原描述是动态的「包内 %d 个模块全部可导入」——base 恒为「发现 monitor_tool 模块」，
    # 断言身份取 base（模块发现），明细由局部 broken 带出。
    assert not broken, "发现 monitor_tool 模块"             # 局部 broken 带失败清单


def test_gui_entry_importable():
    """顶层 GUI 入口（历史文件名，含中文与空格）可被加载。

    PASS 文案（迁移前 `_ok` 记录）：GUI 入口可加载
    """
    gui = os.path.join(_ROOT, "src", "自动添加监测数据_GUI.py")
    assert os.path.exists(gui), "GUI 入口存在"              # 局部 gui 带路径
    import importlib.util
    spec = importlib.util.spec_from_file_location("_gui_smoke", gui)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod is not None, "GUI 入口可加载"


def test_shim_reexports_intact():
    """wps_automation shim 必须继续 re-export 历史导出名，否则老调用点全崩。

    PASS 文案（迁移前 `_ok` 记录）：wps_automation shim re-export 完整(11 个历史导出名)
    """
    required = [
        "XL_UP", "CONFIG_SHEET", "SWITCH_KEYWORD", "MACRO_DEFAULT",
        "_try_handle_wps_alert", "_get_wps_pids", "_watcher",
        "export_pdf_via_wps_ui", "export_pdf_via_com",
        "_get_query_date", "_safe_com_op",
    ]
    shim, import_error = None, None
    try:
        from monitor_tool.wps import wps_automation as shim
    except Exception as e:  # noqa: BLE001
        import_error = e
    # 原实现此处是 `_bad("wps_automation shim 可导入", …)` —— 即**导入失败算 FAIL**，
    # 故不能用 pytest.importorskip（那会把红变成绿）。
    assert import_error is None, "wps_automation shim 可导入"   # 局部带异常类型与消息
    missing = [n for n in required if not hasattr(shim, n)]
    assert not missing, "wps_automation shim re-export 完整"   # 局部 missing 带缺失名


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))