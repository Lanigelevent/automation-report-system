"""Headless smoke test for UI beautification (cards / status / log tags).

细粒度化（2026-09-01）：原版只在末尾打印「1 PASS / 0 FAIL」，所有校验都靠
裸 assert 抛错。一旦某一项失败，看不到其它项结果，定位困难。现改为逐项
check() 计数：每节（sheet 卡片 / 状态着色 / 日志标签 / 日志写入）各自计 PASS/FAIL，
失败不中断、全部跑完再汇总。run_all_tests 总入口仍依赖两条通道判红：
  * 退出码（FAIL>0 -> rc=1）；
  * 末尾「N PASS / M FAIL」正则。
任一通道都能捕获，且 FAIL 数直接暴露是哪一项挂了。

2026-10-07 迁 pytest（R1 第五批 / 打印型收官）
----------------------------------------------
原为**模块层**顺序脚本：`tk.Tk()` 与 `gui.App(root)` 直接建在模块顶层，
后面 12 条断言靠共享同一个 `app` 对象与**有先后依赖的状态**推进
（先加两张卡片 → 逐个开关切换 → 再看布局）。迁移要点：

* **12 条 check() 调用 / 11 条去重描述全部保留**（`log insert` 那条原本在
  try / except 两个**互斥分支**各写一次，迁移为单条 `assert err is None`，等价）。
* 把 Tk 与 App 的构造收进 **module 级 fixture**：原写法在**导入期**就建 Tk 窗口，
  pytest 收集阶段即产生 GUI 副作用；改后 fixture 只在建窗时创建、teardown 销毁。
* `mb.showerror = …` 留在**模块层**（必须在导入 GUI **前**屏蔽弹窗）；而
  `App._auto_discover` 改由 `app_env` 用 `MonkeyPatch` 在**构造 App 前**打、teardown 撤销
  —— 原来写在模块层会**永久泄漏**到同进程后续文件：§300 实测 `test_ui_layout_overflow`
  与这里各泄漏一次，把 `App._auto_discover` 换成空实现后 `test_gui_logic` 的
  「失效路径必须可见」断言就变成空日志判红（CI 签名 `实际日志=''`）。
* 有先后依赖的「开关切换 → 布局稳定」序列整体留在**同一个** test 函数内，
  不拆开（拆了就会引入顺序依赖）。

运行：
  py -3 tests/test_gui_beautify.py              # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_gui_beautify.py -q
"""
import importlib.util
import os
import sys
import tkinter as tk
import tkinter.messagebox as mb

import pytest

mb.showerror = mb.showwarning = mb.askokcancel = lambda *a, **k: None

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUI = os.path.join(PROJECT_ROOT, "src", "自动添加监测数据_GUI.py")
# #114 后 GUI 顶层 `from wps_automation import (...)`，需把 GUI 所在目录加入 sys.path
if os.path.dirname(GUI) not in sys.path:
    sys.path.insert(0, os.path.dirname(GUI))
spec = importlib.util.spec_from_file_location("guimod", GUI)
gui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gui)


@pytest.fixture(scope="module")
def app_env():
    """建 Tk + App，并预置两张 sheet 卡片（原模块层状态构建搬到这里）。

    scope="module"：一次建窗供本文件各用例共用，teardown 时销毁 —— 原脚本正是
    「建一次窗、顺序跑完所有断言、最后 root.destroy()」的语义。
    """
    # 有界重试建 root（TODO ⑱）：单进程 pytest 偶发 init.tcl 瞬时读失败，失败在
    # **创建阶段**（已订正此前「after/trace_add 回调」的根因判断）。只吃瞬时签名，
    # 持续失败原样抛出；重试 warn 留痕，不影响本文件任何布局断言。
    from _tkroot import make_tk_root

    root = make_tk_root(tk)
    root.withdraw()
    mp = pytest.MonkeyPatch()
    try:
        # 屏蔽自动发现（headless 下会真的读盘并弹提示）；必须在构造 App **之前**打，
        # 且用 MonkeyPatch 以便 teardown 撤销 —— 否则会泄漏到同进程后续文件（§300）。
        mp.setattr(gui.App, "_auto_discover", lambda self: None)
        app = gui.App(root)

        # ---- exercise the redesigned sheet card (enabled + disabled states) ----
        app.cur_random = {}
        spec_block = {"kind": "block", "unit": "mm",
                      "params": [("I2", "Δ上限(+)", "0.8", "float"),
                                 ("I6", "峰值数量(1~3)", "1", "int"),
                                 ("I9", "峰1·正负(±1)", "1", "sign")]}
        spec_inline = {"kind": "inline", "params": [("min", "下限", "-1", "float"),
                                                    ("max", "上限", "1", "float")]}
        app._specs = {"墙身测斜": (spec_block, "深度编号多行"),
                      "支撑轴力": (spec_inline, "单块点号A列")}
        app.sheet_vars = {}
        v_on = tk.BooleanVar(value=True)
        v_off = tk.BooleanVar(value=False)
        app.sheet_vars["墙身测斜"] = v_on
        app.sheet_vars["支撑轴力"] = v_off
        app._add_sheet_row("墙身测斜", v_on, spec_block, "深度编号多行")
        app._add_sheet_row("支撑轴力", v_off, spec_inline, "单块点号A列")
        yield app, root, v_on
    finally:
        mp.undo()
        root.destroy()


def test_sheet_card_layout(app_env):
    """sheet 卡片：两张均入布局；关闭 / 重开都不崩（序列有先后依赖，勿拆）。"""
    app, root, v_on = app_env
    assert len(app.sheet_inner.children) >= 2, "sheet card: 启用+禁用 两张均已加入布局"

    # toggle off -> should grey entries; toggle on -> re-enable
    v_on.set(False)
    root.update()
    assert len(app.sheet_inner.children) >= 2, "sheet card: 关闭后布局不崩"
    v_on.set(True)
    root.update()
    assert len(app.sheet_inner.children) >= 2, "sheet card: 重新启用后布局稳定"


def test_status_coloring(app_env):
    """状态栏文本随 _set_status 的 kind 切换。"""
    app, _root, _v_on = app_env
    app._set_status("运行中...", "busy")
    assert app.status.cget("text") == "运行中...", "status: busy 文本"
    app._set_status("完成", "ok")
    assert app.status.cget("text") == "完成", "status: ok 文本"
    app._set_status("读取失败", "err")
    assert app.status.cget("text") == "读取失败", "status: err 文本"


def test_log_tag():
    """_log_tag 的四类判定（纯函数，不依赖 Tk 实例）。"""
    assert gui._log_tag("运行失败：xxx") == "err", "log_tag: err"
    assert gui._log_tag("⚠ 警告：注意") == "warn", "log_tag: warn"
    assert gui._log_tag("===== 运行结束 =====") == "ok", "log_tag: ok"
    assert gui._log_tag("普通信息一行") is None, "log_tag: none"


def test_log_insert_with_tags(app_env):
    """_log 带标签写入不抛异常。

    原实现是 `try: …; check(..., True) / except: check(..., False)` ——
    两处**同一条描述**写在互斥分支里。迁移为单条 assert：把异常收进 err，
    再断言它是 None，描述与语义都不变，但失败时能看到异常类型与消息。
    """
    app, _root, _v_on = app_env
    err = None
    try:
        app._log("运行失败：测试\n")
        app._log("===== 运行结束 =====\n")
    except Exception as e:  # noqa: BLE001
        err = e
    # 描述必须与迁移前逐字一致（保真比对要求），异常细节交给 pytest 从局部变量展示
    assert err is None, "log insert: 带标签写入无异常"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码；
#   pytest 形态下没有垫片则「导入即空跑、exit 0」= 看起来全绿而实际零断言运行。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))