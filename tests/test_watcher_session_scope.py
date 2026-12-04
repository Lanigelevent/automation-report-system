# -*- coding: utf-8 -*-
"""看门狗必须只处理「本次会话」的弹窗（2026-09-02 全检 P0-C）。

背景：看门狗（``_watcher`` / ``_try_handle_wps_alert``）的作用是清理由本工具
触发的 WPS 阻塞性弹窗。但原实现只校验「进程属于 WPS」（K10），
**不校验「属于本次会话」**——而用户自己另开的 WPS 文档同样是 WPS 进程。

配合两个过宽的判据：
  * ``_get_wps_pids`` 末尾 ``pids |= shell_pids`` 把作用域扩张到所有 WPS 窗口；
  * ``_is_dialog`` 的 ``(style & WS_CAPTION)`` 兜底等价于「有标题即弹窗」。

结果：用户另开的文档弹出「已修改，是否保存？」「文件已存在，是否替换？」时，
看门狗会代用户点「是」——**替用户做未授权的确认**，属于不可接受的行为边界。
``_find_open_workbook`` 的 P0 保护只挡住「重复 Open 同一文件」，挡不住这条。

修复四条：
  ① 会话归属：新增 ``_belongs_to_session``（沿 GW_OWNER 上溯到 main_hwnd）；
  ② ``_is_dialog`` 移除 WS_CAPTION / WS_POPUP 两个过宽的 style 兜底；
  ③ ``_watcher`` 补「非空标题 + IsWindowVisible」双闸门；
  ④ ``AFFIRMATIVE`` 收敛 + 新增 ``NEGATIVE`` 黑名单，兜底不再盲点 buttons[0]。

本套件用假窗口树验证这些判据（无需真机 WPS）。

运行： py -3 tests/test_watcher_session_scope.py
      py -3 -m pytest tests/test_watcher_session_scope.py -q

2026-10-07 迁 pytest（R1 第十二批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：**有 6 个 `test_*` 函数、却零 assert** ——
「能被采集、但每条断言都空转」的恒真形态。

* 12 条 base 全部保留为 assert msg；6 条 PASS 文案保留在 docstring，
  **刻意不写成 `assert True, ...`**（恒真断言）。
* 原「循环里逐个 `_bad` + return」与「第一条不过就 return」全部改为
  **明细列表进局部变量 + 一条 assert**（pytest 从局部展示全部未通过项）。
* `wps_window.win32gui` 的替换由手写 `try/finally` 改为 **monkeypatch**，
  与本批其它套件的隔离做法统一。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_ROOT, "src"), _ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


# ---------------------------------------------------------------- 假 win32 环境
class FakeWin32:
    """最小 win32gui 替身：可构造窗口树与标题/类名/样式。"""

    def __init__(self):
        self.windows = {}      # hwnd -> dict(title, cls, style, owner, visible)
        self.style_flag = None  # 全局注入的 style 位（用于验证兜底已移除）

    def add(self, hwnd, title="", cls="", style=0, owner=0, visible=True):
        self.windows[hwnd] = {"title": title, "cls": cls, "style": style,
                              "owner": owner, "visible": visible}

    # --- win32gui API ---
    def GetWindowText(self, hwnd):
        return self.windows.get(hwnd, {}).get("title", "")

    def GetClassName(self, hwnd):
        return self.windows.get(hwnd, {}).get("cls", "")

    def GetWindowLong(self, hwnd, _idx):
        st = self.windows.get(hwnd, {}).get("style", 0)
        return st | (self.style_flag or 0)

    def GetWindow(self, hwnd, _cmd):
        return self.windows.get(hwnd, {}).get("owner", 0)

    def IsWindowVisible(self, hwnd):
        return self.windows.get(hwnd, {}).get("visible", True)


def _patch(fake):
    """把假 win32 装进 wps_window 模块（返回可 monkeypatch 的 _G 替身）。"""
    class _G:
        @staticmethod
        def GetWindowText(h):
            return fake.GetWindowText(h)

        @staticmethod
        def GetClassName(h):
            return fake.GetClassName(h)

        @staticmethod
        def GetWindowLong(h, i):
            return fake.GetWindowLong(h, i)

        @staticmethod
        def GetWindow(h, c):
            return fake.GetWindow(h, c)

        @staticmethod
        def IsWindowVisible(h):
            return fake.IsWindowVisible(h)

    return _G


@pytest.fixture
def win(monkeypatch):
    """装上假 win32gui，返回 (wps_window 模块, FakeWin32)。每个用例后自动还原。"""
    import monitor_tool.wps.wps_window as w
    fake = FakeWin32()
    monkeypatch.setattr(w, "win32gui", _patch(fake))
    return w, fake


def test_owner_chain_and_session_scope(win):
    """owner 链判定：本会话弹窗 True，用户另开的窗口 False。

    PASS 文案（迁移前 `_ok` 记录）：会话归属：本会话弹窗放行、用户另开窗口拒绝
    """
    w, fake = win
    MAIN = 1000
    fake.add(MAIN, title="汇总表.xlsm - WPS 表格", cls="OpusApp")
    # 本会话弹窗：owner 直接指向 main
    fake.add(2001, title="WPS 表格", cls="Qt5QWindowIcon", owner=MAIN)
    # 本会话弹窗：owner 链两跳
    fake.add(2002, title="提示", cls="Qt5QWindowIcon", owner=2001)
    # 用户另开的文档窗口：无 owner
    fake.add(3001, title="日报.xlsm - WPS 表格", cls="Qt5QWindowIcon", owner=0)
    # 用户另开文档的弹窗：owner 指向用户窗口，不指向 main
    fake.add(3002, title="WPS 表格", cls="Qt5QWindowIcon", owner=3001)

    # 原为「第一条不过就 _bad + return」串联 —— 拆开是有意加强：四条各自独立
    assert w._belongs_to_session(2001, MAIN), "会话归属：本会话弹窗"
    assert w._belongs_to_session(2002, MAIN), "会话归属：本会话弹窗（两跳）"
    assert not w._belongs_to_session(3001, MAIN), "会话归属：用户另开文档"
    assert not w._belongs_to_session(3002, MAIN), "会话归属：用户另开文档的弹窗"


def test_caption_fallback_removed(win):
    """WS_CAPTION / WS_POPUP 兜底必须已移除：仅凭 style 不再判定为弹窗。

    PASS 文案（迁移前 `_ok` 记录）：
        WS_CAPTION / WS_POPUP 兜底均已移除（不再「有标题即弹窗」）
    """
    import win32con

    w, fake = win
    MAIN = 1000
    fake.add(MAIN, title="汇总表.xlsm - WPS 表格", cls="OpusApp")
    # 一个普通的用户文档窗口：无 WPS 标题关键字、非 Qt dialog 类，
    # 但带 WS_CAPTION（几乎所有顶层窗口都有）
    USER_DOC = 4001
    fake.add(USER_DOC, title="我的工作报告", cls="SomeWindowClass", owner=0)

    # 注入 WS_CAPTION：修复前应判为弹窗，修复后必须判为非弹窗
    fake.style_flag = win32con.WS_CAPTION
    assert not w._is_dialog(USER_DOC, MAIN), "WS_CAPTION 兜底已移除"
    # 再叠加 WS_POPUP，同样不应判为弹窗
    fake.style_flag = win32con.WS_CAPTION | win32con.WS_POPUP
    assert not w._is_dialog(USER_DOC, MAIN), "WS_POPUP 兜底已移除"


def test_invisible_window_not_dialog(win):
    """不可见窗口不得判为弹窗（P0-C ③）。

    PASS 文案（迁移前 `_ok` 记录）：不可见窗口不判为弹窗（可见性闸门生效）
    """
    w, fake = win
    MAIN = 1000
    fake.add(MAIN, title="汇总表.xlsm - WPS 表格", cls="OpusApp")
    fake.add(5001, title="WPS 表格", cls="Qt5QWindowIcon", owner=MAIN, visible=False)
    assert not w._is_dialog(5001, MAIN), "不可见窗口非弹窗"


def test_this_session_alert_still_detected(win):
    """防过度收紧：本会话的真实弹窗仍必须被识别（否则 app.Run 会永久阻塞）。

    PASS 文案（迁移前 `_ok` 记录）：本会话真实弹窗仍全部识别（未过度收紧）
    """
    w, fake = win
    MAIN = 1000
    fake.add(MAIN, title="汇总表.xlsm - WPS 表格", cls="OpusApp")
    fake.add(6001, title="WPS 表格", cls="Qt5QWindowIcon", owner=MAIN)
    fake.add(6002, title="提示", cls="Qt5QWindowIcon", owner=MAIN)
    fake.add(6003, title="操作失败", cls="Qt5QWindowIcon", owner=MAIN)
    # 原为「循环里第一条不过就 _bad + return」—— 改为收集未识别项后一条 assert
    missed = [desc for hwnd, desc in ((6001, "WPS 标题"), (6002, "提示关键字"),
                                      (6003, "失败关键字"))
              if not w._is_dialog(hwnd, MAIN)]
    assert not missed, "本会话真实弹窗仍可识别"      # 局部 missed 带未识别项


def test_negative_button_never_clicked():
    """反向语义按钮（否/取消/不保存）绝不被点击（P0-C ④）。

    PASS 文案（迁移前 `_ok` 记录）：
        黑名单识别正确（否/取消/不保存 命中，确定/是 不误伤）
    """
    import monitor_tool.wps.wps_window as w

    missed = [t for t in ("否", "取消", "不保存", "No", "Cancel", "Don't Save", "否(&N)")
              if not w._is_negative_button(t)]
    assert not missed, "黑名单识别"                 # 局部 missed 带漏识别词
    false_pos = [t for t in ("确定", "是", "OK", "Yes", "确认")
                 if w._is_negative_button(t)]
    assert not false_pos, "黑名单误伤"               # 局部 false_pos 带误伤词


def test_affirmative_converged():
    """AFFIRMATIVE 已收敛：不再含「继续」「完成」「成功」等宽泛词。

    PASS 文案（迁移前 `_ok` 记录）：AFFIRMATIVE 已收敛且 NEGATIVE 黑名单已建立
    """
    import monitor_tool.wps.wps_window as w
    # 原为「第一条不过就 _bad + return」串联 —— 拆开是有意加强
    kept_broad = [t for t in ("继续", "完成", "成功") if t in w.AFFIRMATIVE]
    assert not kept_broad, "AFFIRMATIVE 收敛"        # 局部 kept_broad 带仍含的宽泛词
    lost = [t for t in ("确定", "是", "确认") if t not in w.AFFIRMATIVE]
    assert not lost, "AFFIRMATIVE 收敛"              # 局部 lost 带丢失的必要词
    assert w.NEGATIVE, "NEGATIVE 黑名单存在"         # 黑名单为空


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))