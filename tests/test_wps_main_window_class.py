# -*- coding: utf-8 -*-
"""K11「WPS 主窗口类识别」行为测试（2026-09-02）。

真机实测（WPS 12.1.0.28488）暴露两个方向相反但同源的问题，均由「WPS 文档以
标签页嵌入统一外壳、窗口标题不含文件名」引起：

  1. **漏收**：COM 实例是 et.exe 且不可见，UI 与弹窗由外壳 wps.exe 承载。
     看门狗只盯 COM 实例 -> 弹窗被漏收 -> app.Run 永久阻塞（K8 同类）。
     -> 把拥有 WPS_MAIN_WINDOW_CLASSES 窗口的进程纳入作用域。
  2. **误伤**：``_is_dialog`` 对任何带 WS_CAPTION 的窗口返回 True；
     ``_try_handle_wps_alert`` 把任何标题含「WPS 表格」的窗口当弹窗。
     用户同时打开的另一张工作簿（「监测数据表.xlsx - WPS 表格」）会被
     误点「确定」甚至误关 —— 直接触碰用户数据。
     -> 主窗口类一票否决，绝不当作弹窗。

本测试用 fake win32 注入，无需真实 WPS 即可秒级回归。

运行： py -3 tests/test_wps_main_window_class.py
      py -3 -m pytest tests/test_wps_main_window_class.py -q

2026-10-07 迁 pytest（R1 第十二批 · 计数型）
-------------------------------------------
原为**本地** `ok()/bad()` 计数脚本，14 段场景全在 `main()` 里 ——
**pytest 收集到零个测试**。

* 14 段拆成 14 个 test 函数；13 条 base 全部保留为 assert msg；
  13 条 PASS 文案保留在 docstring，**不写成 `assert True, ...`**（恒真断言）。
* ⚠⚠ **本批修掉的真实缺陷：六个模块全局被替换后从不还原。**
  `win32gui` / `win32process` / `_all_top_windows` / `_click_affirmative` /
  `_send_keys_to_window` / `_click_bottom_center` 全部被直接赋值覆盖，
  「一文件一进程」时代无害，但同进程跑其它套件（即 R1 终局形态 `pytest tests`）
  时会**污染 `wps_window`**（本项目第三次栽在同一类坑：单进程时代被全局状态遮住、
  合并进程后暴露）。已改为 monkeypatch 逐项还原，并额外在每例前后清空
  K8 留痕缓冲（`_ALERT_RECORDS`），避免第 14 段「空标题不留痕」被上一段的
  残留记录污染。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


class _FakeGui(object):
    """windows: {hwnd: (title, cls)}"""

    def __init__(self, windows, style=0x00C00000, visible=True):  # 默认带 WS_CAPTION
        self.windows = windows
        self.style = style
        self.visible = visible

    def GetWindowText(self, hwnd):
        return self.windows[hwnd][0]

    def GetClassName(self, hwnd):
        return self.windows[hwnd][1]

    def GetWindowLong(self, hwnd, _idx):
        return self.style

    def IsWindowVisible(self, hwnd):
        return self.visible


class _FakeProcess(object):
    def __init__(self, pid_map):
        self.pid_map = pid_map  # hwnd -> pid

    def GetWindowThreadProcessId(self, hwnd):
        return (0, self.pid_map.get(hwnd))


@pytest.fixture
def W(monkeypatch):
    """返回 wps_window 模块；每例前后还原六个被替换的全局 + 清空 K8 留痕缓冲。"""
    import monitor_tool.wps.wps_window as w

    monkeypatch.setattr(w, "win32gui", w.win32gui)
    monkeypatch.setattr(w, "win32process", w.win32process)
    monkeypatch.setattr(w, "_all_top_windows", w._all_top_windows)
    monkeypatch.setattr(w, "_click_affirmative", w._click_affirmative)
    monkeypatch.setattr(w, "_send_keys_to_window", w._send_keys_to_window)
    monkeypatch.setattr(w, "_click_bottom_center", w._click_bottom_center)
    w.take_alert_log()          # 清留痕（与各用例内原 _bad 前置一致）
    yield w
    w.take_alert_log()


def _stub_clicks(monkeypatch, w, clicked):
    """把三个点击 seam 换成记录到 `clicked` 的假实现（不触碰真实窗口）。"""
    monkeypatch.setattr(w, "_click_affirmative",
                        lambda h: (clicked.append(h), True)[1])
    monkeypatch.setattr(w, "_send_keys_to_window", lambda h, k: False)
    monkeypatch.setattr(w, "_click_bottom_center", lambda h: False)


# -------------------------------------------------------------- 1
def test_user_workbook_window_not_dialog(W):
    """1.【核心】用户的另一张工作簿窗口不得被判为弹窗。

    PASS 文案（迁移前 `_ok` 记录）：XLMAIN 主窗口（标题含「WPS 表格」）判为非弹窗
    """
    XLMAIN = W.WPS_MAIN_WINDOW_CLASSES[0]
    W.win32gui = _FakeGui({1: ("监测数据表.xlsx - WPS 表格", XLMAIN)})
    got = W._is_dialog(1, 999)
    assert got is False, "主窗口不得判为弹窗"     # 局部 got 带实得


# -------------------------------------------------------------- 2
def test_main_class_vetoes_title_keywords(W):
    """2. 主窗口类一票否决优先于标题关键字。

    PASS 文案（迁移前 `_ok` 记录）：4 种弹窗式标题 + 主窗口类，全部判为非弹窗
    """
    XLMAIN = W.WPS_MAIN_WINDOW_CLASSES[0]
    false_pos = []
    for title in ("提示", "错误", "完成", "WPS 表格"):
        W.win32gui = _FakeGui({2: (title, XLMAIN)})
        if W._is_dialog(2, 999) is not False:
            false_pos.append(title)
    assert not false_pos, "主窗口类应一票否决"     # 局部 false_pos 带被误判的标题


# -------------------------------------------------------------- 3
def test_real_dialogs_still_detected(W):
    """3. 真弹窗仍须识别（不得因加固而漏收）。

    PASS 文案（迁移前 `_ok` 记录）：3 类真弹窗全部识别为弹窗（无漏收）
    """
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    cases = [
        ("运行时错误", QTDLG, "Qt 对话框类 + 错误标题"),
        ("提示", QTDLG, "Qt 对话框类"),
        ("宏执行失败", "Qt5152QWindowIcon", "Qt 对话框类（变体）+ 失败标题"),
    ]
    missed = []
    for title, cls, desc in cases:
        W.win32gui = _FakeGui({3: (title, cls)})
        if W._is_dialog(3, 999) is not True:
            missed.append(desc)
    assert not missed, "真弹窗不得被漏收"          # 局部 missed 带漏收项


# -------------------------------------------------------------- 4
def test_main_hwnd_itself_never_dialog(W):
    """4. main_hwnd 自身始终不算弹窗。

    PASS 文案（迁移前 `_ok` 记录）：hwnd == main_hwnd 时判为非弹窗
    """
    XLMAIN = W.WPS_MAIN_WINDOW_CLASSES[0]
    W.win32gui = _FakeGui({7: ("某文档.xlsx - WPS 表格", XLMAIN)})
    assert W._is_dialog(7, 7) is False, "main_hwnd 不得判为弹窗"


# -------------------------------------------------------------- 5
def test_alert_handler_does_not_click_user_doc(monkeypatch, W):
    """5. `_try_handle_wps_alert` 不得点击用户文档窗口（即使 pid 在作用域内）。

    PASS 文案（迁移前 `_ok` 记录）：用户工作簿窗口未被点击（pid 在看门狗作用域内也安全）
    """
    XLMAIN = W.WPS_MAIN_WINDOW_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({10: ("监测数据表.xlsx - WPS 表格", XLMAIN)})
    W.win32process = _FakeProcess({10: 1234})
    W._all_top_windows = lambda: [10]
    W._try_handle_wps_alert(999, {1234})
    assert not clicked, "不得点击用户文档窗口"     # 局部 clicked 带被点 hwnd


# -------------------------------------------------------------- 6
def test_alert_handler_still_dismisses_real_dialog(monkeypatch, W):
    """6. `_try_handle_wps_alert` 仍须消纳真弹窗（加固未削弱消纳能力）。

    PASS 文案（迁移前 `_ok` 记录）：真 Qt 弹窗已消纳（加固未削弱消纳能力）
    """
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({11: ("运行时错误", QTDLG)})
    W.win32process = _FakeProcess({11: 1234})
    W._all_top_windows = lambda: [11]
    W.take_alert_log()
    W._try_handle_wps_alert(999, {1234})
    assert clicked == [11], "真弹窗应被消纳"       # 局部 clicked 带实点列表


# -------------------------------------------------------------- 7
def test_out_of_scope_pid_skipped(monkeypatch, W):
    """7. 作用域外 PID 的窗口不受影响。

    PASS 文案（迁移前 `_ok` 记录）：不在 pid_set 内的窗口被跳过（作用域收敛）
    """
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({12: ("运行时错误", QTDLG)})
    W.win32process = _FakeProcess({12: 9999})
    W._all_top_windows = lambda: [12]
    W._try_handle_wps_alert(999, {1234})
    assert not clicked, "不该处理作用域外窗口"     # 局部 clicked


# -------------------------------------------------------------- 8
def test_mixed_scene_only_dismisses_dialog(monkeypatch, W):
    """8. 混合场景：文档窗口 + 真弹窗同在，只消纳弹窗。

    PASS 文案（迁移前 `_ok` 记录）：精确消纳 hwnd=21 弹窗，跳过 hwnd=20 文档窗口
    """
    XLMAIN = W.WPS_MAIN_WINDOW_CLASSES[0]
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({
        20: ("监测数据表.xlsx - WPS 表格", XLMAIN),
        21: ("宏执行失败", QTDLG),
    })
    W.win32process = _FakeProcess({20: 1234, 21: 1234})
    W._all_top_windows = lambda: [20, 21]
    W.take_alert_log()
    W._try_handle_wps_alert(999, {1234})
    assert clicked == [21], "混合场景消纳不正确"   # 局部 clicked（应为 [21]）


# -------------------------------------------------------------- 9
def test_main_window_class_set_content(W):
    """9. 主窗口类集合内容须与真机实测一致（XLMAIN 在主窗口类、不在对话框类）。

    PASS 文案（迁移前 `_ok` 记录）：XLMAIN 已列入主窗口类，且不在对话框类内（无自相矛盾）
    """
    ok = ("XLMAIN" in W.WPS_MAIN_WINDOW_CLASSES
          and "XLMAIN" not in W.WPS_DIALOG_CLASSES)
    assert ok, "主窗口类集合有误"                  # 局部带 MAIN/DIALOG 实际内容


# -------------------------------------------------------------- 10
def test_aggregate_reexports():
    """10. 聚合层 re-export 完整。

    PASS 文案（迁移前 `_ok` 记录）：
        monitor_tool.wps.wps_automation 已 re-export WPS_MAIN_WINDOW_CLASSES
    """
    import monitor_tool.wps.wps_automation as agg
    assert hasattr(agg, "WPS_MAIN_WINDOW_CLASSES"), "聚合层 re-export 缺失"


# -------------------------------------------------------------- 11
def test_empty_title_qt_window_skipped(monkeypatch, W):
    """11.【K11 附带修正】无标题的 Qt 窗口不得被当成弹窗。

    真机实测：wps.exe 外壳会创建大量无标题 Qt5QWindowIcon 辅助窗口，
    单轮 E2E 触发 234 次无效点击、累计拖慢约 60s。

    PASS 文案（迁移前 `_ok` 记录）：空标题 Qt 窗口已跳过（消除刷屏与无效点击）
    """
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({30: ("", QTDLG)})
    W.win32process = _FakeProcess({30: 1234})
    W._all_top_windows = lambda: [30]
    W._try_handle_wps_alert(999, {1234})
    assert not clicked, "空标题窗口不得处理"        # 局部 clicked


# -------------------------------------------------------------- 12
def test_invisible_window_skipped(monkeypatch, W):
    """12.【K11 附带修正】不可见窗口不得被处理。

    PASS 文案（迁移前 `_ok` 记录）：不可见窗口已跳过
    """
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({31: ("运行时错误", QTDLG)}, visible=False)
    W.win32process = _FakeProcess({31: 1234})
    W._all_top_windows = lambda: [31]
    W._try_handle_wps_alert(999, {1234})
    assert not clicked, "不可见窗口不得处理"        # 局部 clicked


# -------------------------------------------------------------- 13
def test_gates_do_not_weaken_real_dismissal(monkeypatch, W):
    """13. 闸门不得削弱真弹窗消纳（有标题 + 可见）。

    PASS 文案（迁移前 `_ok` 记录）：有标题且可见的真弹窗照常消纳
    """
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({32: ("宏执行失败", QTDLG)}, visible=True)
    W.win32process = _FakeProcess({32: 1234})
    W._all_top_windows = lambda: [32]
    W.take_alert_log()
    W._try_handle_wps_alert(999, {1234})
    assert clicked == [32], "真弹窗应被消纳"        # 局部 clicked


# -------------------------------------------------------------- 14
def test_empty_title_leaves_no_audit_trail(monkeypatch, W):
    """14. 空标题窗口不得污染 K8 留痕（告警不会被无关项淹没）。

    PASS 文案（迁移前 `_ok` 记录）：空标题窗口未留下任何留痕记录（告警不会被无关项淹没）
    """
    QTDLG = W.WPS_DIALOG_CLASSES[0]
    clicked = []
    _stub_clicks(monkeypatch, W, clicked)
    W.win32gui = _FakeGui({33: ("", QTDLG)})
    W.win32process = _FakeProcess({33: 1234})
    W._all_top_windows = lambda: [33]
    W.take_alert_log()
    W._try_handle_wps_alert(999, {1234})
    recs = W.take_alert_log()
    assert not recs, "空标题窗口不应留痕"           # 局部 recs 带残留记录


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上 14 段场景全在 `main()` 里，pytest **收集到零个测试**（见文件头）。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))