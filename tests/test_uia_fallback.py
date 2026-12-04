# -*- coding: utf-8 -*-
"""UIAutomation 降级路径单测。

背景：uiautomation 是纯 Python 包，``import`` 成功 ≠ 其 native DLL
（UIAutomationClient_VC140_*.dll）可用。该 DLL 在首次真实 UIA 操作（GetRootControl）
时才由 ctypes 加载，缺失即抛 OSError。打包后 exe 若未收集该 DLL，dialog PDF 导出
会在首次 UIA 调用处崩栈；而文档承诺「uiautomation 缺失时回退 Win32 文本匹配」。

本测试守护 ``_ensure_uia`` 的降级正确性：
  * uiautomation 不可导入时返回 None（且不抛异常）；
  * 可导入时返回模块或 None（绝不抛未捕获异常，覆盖 DLL 缺失探活失败路径）。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。
4 条 base 保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...``。
「抛异常」分支原为 `_bad` + return，改为显式记录异常并 assert（**有意加强**：
原写法在异常分支 return 后不再检查返回值）。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


def test_import_failure_returns_none():
    """uiautomation 导入失败时 _ensure_uia 必须返回 None（不得抛异常）。

    PASS 文案（迁移前 `_ok` 记录）：uiautomation 缺失时返回 None
    """
    import monitor_tool.wps.wps_pdf as wp
    saved = sys.modules.get("uiautomation")
    wp._UIA_PROBE = None
    sys.modules["uiautomation"] = None  # 强制 import 失败
    try:
        res, raised = None, None
        try:
            res = wp._ensure_uia()
        except Exception as e:  # noqa: BLE001
            raised = e
        assert raised is None, "uiautomation 缺失时返回 None"   # 局部 raised 带异常
        assert res is None, "uiautomation 缺失时返回 None"      # 局部 res 带返回值
    finally:
        if saved is None:
            sys.modules.pop("uiautomation", None)
        else:
            sys.modules["uiautomation"] = saved
        wp._UIA_PROBE = None


def test_no_crash_when_available():
    """uiautomation 可用时 _ensure_uia 返回模块或 None，绝不抛未捕获异常。

    PASS 文案（迁移前 `_ok` 记录）：
        uiautomation 可用时返回模块或 None（DLL 缺失则优雅降级）
    """
    import monitor_tool.wps.wps_pdf as wp
    wp._UIA_PROBE = None
    try:
        res, raised = None, None
        try:
            res = wp._ensure_uia()
        except Exception as e:  # noqa: BLE001
            raised = e
        assert raised is None, "uiautomation 可用时不抛异常"     # 局部 raised 带异常
        assert res is None or hasattr(res, "GetRootControl"), "uiautomation 可用时返回模块或 None"
    finally:
        wp._UIA_PROBE = None


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ===========================================================================
# UIA 假控件树（§469）：把「点哪个控件 / 什么时候放弃」在 CPU 级走通
#
# 为什么要有这一层：`wps_pdf` 的 101 个变异体全在控件树遍历与降级链上，
# 而真控件树只有真机才有。这些函数的**控件是参数**（`_walk_find_button(ctrl, …)`、
# `_click_export_button_via_uia(dlg, …)`）⇒ 造一棵假树就能把分支全部走到，
# 与 §467 用 fake win32 驱动 `wps_window` 同一手法。
# ===========================================================================
class _Rect:
    """UIA 的 BoundingRectangle（含 width/height 派生属性）。"""

    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom
        self.width = right - left
        self.height = bottom - top


class FakeCtrl:
    """假 UIA 控件：名称/类型/可见性/矩形/子控件 + 点击记录。

    与真实 uiautomation 的最小面保持一致：属性 ``Name`` / ``ControlType`` /
    ``IsOffscreen`` / ``BoundingRectangle`` / ``NativeWindowHandle``，方法
    ``GetChildren()`` / ``Click()`` / ``Exists(t)``，以及按类型按名查找
    ``TextControl(Name=…)`` / ``ButtonControl(…)`` / ``PaneControl(…)``。
    """

    def __init__(self, name="", ctype=None, *, offscreen=False, rect=None,
                 children=(), hwnd=0, click_error=None, exists=True):
        self.Name = name
        # ⚠ 默认值不能用 `FakeAuto.ControlType.ButtonControl`（类定义时 FakeAuto 还没定义）
        self.ControlType = (FakeAuto.ControlType.ButtonControl if ctype is None else ctype)
        self.IsOffscreen = offscreen
        if rect is not None:
            self.BoundingRectangle = rect
        self._children = list(children)
        self.NativeWindowHandle = hwnd
        self._click_error = click_error
        self.clicks = 0
        self.exists = exists

    def GetChildren(self):
        return list(self._children)

    def Click(self):
        if self._click_error is not None:
            raise self._click_error
        self.clicks += 1

    def Exists(self, timeout=0):
        return self.exists

    def __getattr__(self, item):
        if item in ("TextControl", "ButtonControl", "PaneControl", "WindowControl"):
            def _probe(*args, **kwargs):
                want = kwargs.get("Name")
                want_type = getattr(FakeAuto.ControlType, item)
                for c in self._children:
                    if c.Name == want and c.ControlType == want_type:
                        return c
                return FakeCtrl(name=want or "", ctype=want_type, exists=False)
            return _probe
        raise AttributeError(item)


class FakeAuto:
    """假 uiautomation 模块：根控件 + 句柄映射 + 屏幕点击。"""

    class ControlType:                     # noqa: N801 - 对齐 uiautomation 的命名
        WindowControl = 50032
        ButtonControl = 50000
        TextControl = 50020
        PaneControl = 50033

    def __init__(self, root=None, by_handle=None, click_error=None, probe_error=None,
                 handle_none=False):
        self.root = root
        self.by_handle = by_handle or {}
        self.handle_none = handle_none
        self.click_error = click_error
        self.probe_error = probe_error
        self.clicked = []
        self.timeouts = []
        self.handle_calls = []

    def SetGlobalSearchTimeout(self, t):   # noqa: N802 - 对齐 uiautomation 命名
        self.timeouts.append(t)

    def GetRootControl(self):              # noqa: N802
        if self.probe_error is not None:
            raise self.probe_error
        return self.root if self.root is not None else FakeCtrl(name="root")

    def ControlFromHandle(self, hwnd):     # noqa: N802
        self.handle_calls.append(hwnd)
        ctrl = self.by_handle.get(hwnd)
        if ctrl is None:
            if self.handle_none:
                return None          # 真实 UIA 在句柄失效时也可能给 None（不抛）
            raise OSError("no control for handle %r" % (hwnd,))
        return ctrl

    def Click(self, x, y):                 # noqa: N802
        if self.click_error is not None:
            raise self.click_error
        self.clicked.append((x, y))


class _FakeGui:
    def __init__(self, windows=None):
        self.windows = windows or {}
        self.posted = []
        self.foreground = 0
        self.enum_raise = False
        self.children_raise = False

    def EnumWindows(self, cb, ctx):        # noqa: N802
        if self.enum_raise:
            raise OSError("enum boom")
        for h in list(self.windows):
            cb(h, ctx)

    def EnumChildWindows(self, hwnd, cb, ctx):   # noqa: N802
        if self.children_raise:
            raise OSError("children boom")
        for h in self.windows.get(hwnd, {}).get("children", []):
            cb(h, ctx)

    def GetWindowText(self, h):            # noqa: N802
        return self.windows.get(h, {}).get("title", "")

    def GetClassName(self, h):             # noqa: N802
        return self.windows.get(h, {}).get("cls", "")

    def IsWindowVisible(self, h):          # noqa: N802
        return bool(self.windows.get(h, {}).get("visible"))

    def IsWindow(self, h):                 # noqa: N802
        return h in self.windows

    def GetForegroundWindow(self):         # noqa: N802
        return self.foreground

    def GetWindowRect(self, h):            # noqa: N802
        return self.windows.get(h, {}).get("rect", (0, 0, 0, 0))

    def PostMessage(self, h, msg, w, l):   # noqa: N802
        self.posted.append((h, msg))


class _FakeApi:
    def __init__(self):
        self.keys = []
        self.cursor = []
        self.mouse = []

    def keybd_event(self, *a):             # noqa: N802
        self.keys.append(a)

    def SetCursorPos(self, pos):           # noqa: N802
        self.cursor.append(pos)

    def mouse_event(self, *a):             # noqa: N802
        self.mouse.append(a)


class _FakeCon:
    WM_CLOSE = 0x10
    KEYEVENTF_KEYUP = 0x2
    MOUSEEVENTF_LEFTDOWN = 0x2
    MOUSEEVENTF_LEFTUP = 0x4


def _pdf_env(monkeypatch, gui=None, auto=None, proc_pids=None):
    """装好 win32 三件套 + `_ensure_uia` + 不睡眠的时钟（测试绝不真睡/真点）。"""
    import monitor_tool.wps.wps_pdf as wp

    gui = gui or _FakeGui()
    api = _FakeApi()
    monkeypatch.setattr(wp, "win32gui", gui)
    monkeypatch.setattr(wp, "win32api", api)
    monkeypatch.setattr(wp, "win32con", _FakeCon)
    if proc_pids is not None:
        class _P:
            @staticmethod
            def GetWindowThreadProcessId(h):   # noqa: N802
                return (1, proc_pids.get(h))
        monkeypatch.setattr(wp, "win32process", _P)
    monkeypatch.setattr(wp, "_ssleep", lambda s: None)
    if auto is not None:
        monkeypatch.setattr(wp, "_ensure_uia", lambda: auto)
    return {"wp": wp, "gui": gui, "api": api, "auto": auto}


def test_find_dialog_hwnd_prefers_foreground_then_largest(monkeypatch):
    """按标题找导出对话框：前台优先，否则取**面积最大**的候选。

    ⚠ 判错后果：`In` 写反 ⇒ 不相干的窗口被当导出对话框（后续点它/关它）；
      `IsWindowVisible and in_scope` 的 `and` 写成 `or` ⇒ **不可见窗口**也进候选；
      `area > best` 写反 ⇒ 取到最小的窗格；`>` 写成 `>=` ⇒ 同面积时取到**后者**
      （枚举顺序依赖，同一台机上时好时坏）。
    """
    gui = _FakeGui({
        1: {"title": "", "visible": True, "rect": (0, 0, 10, 10)},                # 空标题
        2: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 100, 100)},
        3: {"title": "输出为PDF（另一个）", "visible": True, "rect": (0, 0, 200, 200)},
        4: {"title": "无关窗口", "visible": True, "rect": (0, 0, 900, 900)},       # 标题不匹配
        5: {"title": "输出为PDF（不可见）", "visible": False, "rect": (0, 0, 400, 400)},
    })
    env = _pdf_env(monkeypatch, gui=gui)
    assert env["wp"]._find_dialog_hwnd_by_title(["输出为pdf"]) == 3
    gui.foreground = 2
    assert env["wp"]._find_dialog_hwnd_by_title(["输出为pdf"]) == 2, "前台优先"

    # 同面积：取**先枚举到的**那个（`>` 不是 `>=`）
    same = _FakeGui({
        7: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 100, 100)},
        8: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 100, 100)},
    })
    env2 = _pdf_env(monkeypatch, gui=same)
    assert env2["wp"]._find_dialog_hwnd_by_title(["输出为pdf"]) == 7


def test_find_wps_export_dlg_uia_falls_back_from_control_to_hwnd(monkeypatch):
    """UIA 取控件失败时必须退回裸 hwnd（不是放弃）；UIA 不可用时也照样给 hwnd。

    ⚠ `hwnd is not None and auto is not None` 两处写反、`ctrl is not None` 写反、
      以及后面的 `if hwnd is not None` / `if auto is not None` —— 任一处反向都会让
      这个函数在"能定位"的情况下返回 None，上层于是报「未能打开导出对话框」，
      把用户引向 WPS 而不是"我们自己的判定错了"。
    """
    gui = _FakeGui({10: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 50, 50)}})
    ctrl = FakeCtrl(name="dlg")
    auto = FakeAuto(by_handle={10: ctrl})
    env = _pdf_env(monkeypatch, gui=gui, auto=auto)
    assert env["wp"]._find_wps_export_dlg_uia() is ctrl

    # 取控件失败（句柄已失效）→ 必须回 hwnd
    auto2 = FakeAuto(by_handle={})
    env2 = _pdf_env(monkeypatch, gui=gui, auto=auto2)
    assert env2["wp"]._find_wps_export_dlg_uia() == 10

    # UIA 不可用 → 仍然返回 hwnd（Win32 路径）
    env3 = _pdf_env(monkeypatch, gui=gui)
    assert env3["wp"]._find_wps_export_dlg_uia() == 10


def test_find_wps_export_dlg_uia_scans_roots_for_window_control(monkeypatch):
    """没有 hwnd 时按 UIA 顶层扫描：只认 `WindowControl` 且标题命中导出对话框的窗口。

    ⚠ `name = (w.Name or "")` 的 `or` 写成 `and` ⇒ 名字恒空 ⇒ 永远匹配不上；
      `ctype != WindowControl` 写反 ⇒ **跳过**真正的窗口（只收非窗口控件）；
      `In` 写反 ⇒ 只认不相关的标题。
    """
    target = FakeCtrl(name="输出为PDF", ctype=FakeAuto.ControlType.WindowControl)
    other = FakeCtrl(name="记事本", ctype=FakeAuto.ControlType.WindowControl)
    root = FakeCtrl(name="root", children=[other, target])
    auto = FakeAuto(root=root)
    env = _pdf_env(monkeypatch, gui=_FakeGui(), auto=auto)
    assert env["wp"]._find_wps_export_dlg_uia() is target

    # 顶层扫描抛错 → None（不炸）
    auto_err = FakeAuto(probe_error=OSError("root boom"))
    env2 = _pdf_env(monkeypatch, gui=_FakeGui(), auto=auto_err)
    assert env2["wp"]._find_wps_export_dlg_uia() is None


def test_walk_find_button_matches_exact_and_suffix_names(monkeypatch):
    """控件树查找：先精确名，再"以「输出」结尾且不超长"的名字；越界/离屏一律不看。

    ⚠ 判错后果：`or` 写成 `and` ⇒ 精确名反而匹配不上（只认后缀名）；
      `len(cname) <= MAXLEN` 的等号侧或方向写反 ⇒ **过长的名字**（整段提示语）
      被当成按钮点下去；`auto is None or depth > max_depth` 写反 ⇒ 没有 UIA 时
      仍然返回控件（上层会对着它 `Click()`，异常被吞 ⇒ 静默没点上）。
    """
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch, auto=FakeAuto())
    exact = FakeCtrl(name=wp.GENERATE_BUTTON_NAMES[0])
    tree = FakeCtrl(name="dlg", children=[FakeCtrl(name="别的"), exact])
    assert wp._walk_find_button(tree, wp.GENERATE_BUTTON_NAMES) is exact

    suffix = FakeCtrl(name="格式" + wp.EXPORT_BTN_SUFFIX)     # 以「输出」结尾
    tree2 = FakeCtrl(name="dlg", children=[suffix])
    assert wp._walk_find_button(tree2, wp.GENERATE_BUTTON_NAMES) is suffix

    too_long = FakeCtrl(name="很长的" * 6 + wp.EXPORT_BTN_SUFFIX)
    tree3 = FakeCtrl(name="dlg", children=[too_long])
    assert wp._walk_find_button(tree3, wp.GENERATE_BUTTON_NAMES) is None, \
        "超过 MAXLEN 的名字不是按钮（那是整段提示语）"

    hidden = FakeCtrl(name=wp.GENERATE_BUTTON_NAMES[0], offscreen=True)
    tree4 = FakeCtrl(name="dlg", children=[hidden])
    assert wp._walk_find_button(tree4, wp.GENERATE_BUTTON_NAMES) is None, "离屏控件不点"

    # 没有 UIA ⇒ 一律 None（不许"照点"）
    monkeypatch.setattr(wp, "_ensure_uia", lambda: None)
    assert wp._walk_find_button(tree, wp.GENERATE_BUTTON_NAMES) is None
    env["wp"]


def test_walk_find_button_respects_max_depth(monkeypatch):
    """深度上限是**含**的：depth == max_depth 仍可匹配，再深才放弃。"""
    import monitor_tool.wps.wps_pdf as wp

    _pdf_env(monkeypatch, auto=FakeAuto())
    node = FakeCtrl(name=wp.GENERATE_BUTTON_NAMES[0])
    assert wp._walk_find_button(node, wp.GENERATE_BUTTON_NAMES, depth=20, max_depth=20) is node
    assert wp._walk_find_button(node, wp.GENERATE_BUTTON_NAMES, depth=21, max_depth=20) is None


def test_try_click_two_level_strategy(monkeypatch):
    """点击两级：控件自点优先；自点失败才按矩形中心点；两级都失败返回 False。

    ⚠ `auto is not None and _safe_auto_click(...)` 的 `and` 写成 `or` ⇒ 屏幕点击
      失败时**直接返回 True**（骗上层"点上了"），且不再尝试 Win32 点击。
    """
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch, auto=FakeAuto())
    ok = FakeCtrl(name="按钮")
    assert wp._try_click(ok, env["auto"]) is True and ok.clicks == 1

    # 自点失败 → 走矩形中心：auto.Click 记录坐标
    bad = FakeCtrl(name="按钮", rect=_Rect(10, 20, 110, 60), click_error=OSError("qt"))
    assert wp._try_click(bad, env["auto"]) is True
    assert env["auto"].clicked == [(60, 40)], env["auto"].clicked

    # auto.Click 失败 → 落回 Win32 点击
    win = []
    monkeypatch.setattr(wp, "_win_click", lambda x, y: win.append((x, y)) or True)
    auto_dead = FakeAuto(click_error=OSError("uia dead"))
    assert wp._try_click(bad, auto_dead) is True
    assert win == [(60, 40)], "UIA 点击失败必须落回 Win32 点击"

    # 两级都失败 ⇒ False（且不再谎报 True）
    monkeypatch.setattr(wp, "_win_click", lambda x, y: False)
    assert wp._try_click(bad, auto_dead) is False


def _dialog_with_button(monkeypatch, *, btn_rect, hwnd=20, dlg_rect=(0, 0, 500, 400),
                        offscreen=False, name="确定", auto=None):
    """造一棵「对话框 + 一个按钮」的假控件树，并装好 win32 与 auto。"""
    button = FakeCtrl(name=name, rect=btn_rect, offscreen=offscreen)
    # ⚠ 对话框自身也必须有矩形：`_geo` 对 `r is None` 的控件**整棵剪掉**
    #   （Qt 重建时的空壳就这样），没矩形的对话框连子控件都不会被遍历。
    left, top, right, bottom = dlg_rect
    dlg = FakeCtrl(name="输出为PDF", ctype=FakeAuto.ControlType.WindowControl,
                   rect=_Rect(left, top, right, bottom), children=[button])
    gui = _FakeGui({hwnd: {"title": "输出为PDF", "visible": True, "rect": dlg_rect}})
    auto = auto or FakeAuto(by_handle={hwnd: dlg})
    env = _pdf_env(monkeypatch, gui=gui, auto=auto)
    return env, dlg, button


def test_fallback_geometry_accepts_boundary_button_sizes(monkeypatch):
    """几何兜底的尺寸闸门是**含边界**的：40×20 与 320×80 都必须算候选。

    ⚠ `40 <= ww <= 320` / `20 <= hh <= 80` 的等号侧写反（`<` / `>`）⇒ 恰好卡在
      边界的按钮被排除 ⇒ 这一级兜底直接失效（本仓对话框按钮常见 40 / 320 宽），
      结果是"几何兜底永远找不到，退回键盘回车"——多打一次回车会触发别的按钮。
    """
    import monitor_tool.wps.wps_pdf as wp

    win = []
    monkeypatch.setattr(wp, "_win_click", lambda x, y: win.append((x, y)) or True)

    # 普通尺寸
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(0, 0, 100, 60))
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    assert win == [(50, 30)], win

    # 最小边界：宽 40、高 20（右下对齐）
    win.clear()
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(460, 380, 500, 400))
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    assert win == [(480, 390)], win

    # 最大边界：宽 320、高 80
    win.clear()
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(180, 320, 500, 400))
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    assert win == [(340, 360)], win


def test_fallback_geometry_respects_dialog_bounds(monkeypatch):
    """按钮必须在对话框矩形**内**（右/下边界各留 5px 容差）。

    ⚠ `r.right <= dr + 5` / `r.bottom <= db + 5` 写反方向 ⇒ 正常按钮（right=400 < 505）
      被判"越界"⇒ 兜底失效；写反等号侧 ⇒ 恰好贴边（right=505）的按钮被排除。
    """
    import monitor_tool.wps.wps_pdf as wp

    win = []
    monkeypatch.setattr(wp, "_win_click", lambda x, y: win.append((x, y)) or True)

    # 正常（right=400 << dr+5=505）
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(300, 300, 400, 360))
    assert wp._click_export_button_fallback(20, env["auto"]) is True

    # 恰好贴边（right=505 == dr+5，bottom=405 == db+5）
    win.clear()
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(465, 385, 505, 405))
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    assert win, "贴边按钮仍是候选（容差 5px 的等号侧）"


def test_fallback_geometry_skips_offscreen_and_rectless(monkeypatch):
    """离屏控件不点；**拿不到矩形**的控件要剪掉整棵子树（不是继续往下钻）。

    ⚠ `(not off) and …` 的 `not` 被删 ⇒ 离屏按钮被点（点了也不会有反应，只是白等）；
      `if r is None: return` 写成 `is not None` ⇒ 无矩形控件**不剪枝**，继续遍历它的
      子控件 —— 而这类控件正是 Qt 重建时的空壳，钻进去只会拿到一堆无效候选。
    """
    import monitor_tool.wps.wps_pdf as wp

    keys: list = []
    monkeypatch.setattr(wp, "_bring_to_front", lambda h: None)

    # 离屏 ⇒ 不采纳 ⇒ 走键盘
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(0, 0, 100, 60),
                                          offscreen=True)
    env["api"].keybd_event = lambda *a: keys.append(a)
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    assert keys, "离屏按钮不得被几何兜底选中（应落到键盘）"

    # 无矩形的父控件 + 合法子按钮 ⇒ 剪枝 ⇒ 仍走键盘
    keys.clear()
    child = FakeCtrl(name="确定", rect=_Rect(0, 0, 100, 60))
    shell = FakeCtrl(name="shell", children=[child])          # 没有 BoundingRectangle
    dlg = FakeCtrl(name="dlg", ctype=FakeAuto.ControlType.WindowControl, children=[shell])
    gui = _FakeGui({20: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 500, 400)}})
    auto = FakeAuto(by_handle={20: dlg})
    env2 = _pdf_env(monkeypatch, gui=gui, auto=auto)
    env2["api"].keybd_event = lambda *a: keys.append(a)
    assert wp._click_export_button_fallback(20, env2["auto"]) is True
    assert keys, "无矩形控件必须剪枝（否则会钻进 Qt 空壳）"


def test_fallback_uses_uia_click_when_win_click_fails(monkeypatch):
    """几何兜底的两条点击通道是 `or`：Win32 点不动时仍要试 UIA 屏幕点击。

    ⚠ `_win_click(cx, cy) or _safe_auto_click(...)` 的 `or` 写成 `and` ⇒ Win32 失败即
      整体失败，UIA 那条通道白留着（某些 DPI/多屏下 Win32 光标坐标不生效，只有 UIA 能点）。
    """
    import monitor_tool.wps.wps_pdf as wp

    monkeypatch.setattr(wp, "_win_click", lambda x, y: False)
    monkeypatch.setattr(wp, "_bring_to_front", lambda h: None)
    auto_ok = FakeAuto(by_handle={})
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(0, 0, 100, 60),
                                          auto=auto_ok)
    # 让"键盘兜底"炸掉，从而必须靠几何兜底里的 UIA 屏幕点击成功
    env["api"].keybd_event = lambda *a: (_ for _ in ()).throw(OSError("no kbd"))
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    assert env["auto"].clicked, "Win32 点不动时必须落回 UIA 屏幕点击"


def test_via_uia_clicks_when_button_is_findable(monkeypatch):
    """能在对话框里按名找到按钮 ⇒ 直接点它并返回 True（不需要 Win32 兜底）。"""
    import monitor_tool.wps.wps_pdf as wp

    name = wp.GENERATE_BUTTON_NAMES[0]
    button = FakeCtrl(name=name)
    dlg = FakeCtrl(name="dlg", ctype=FakeAuto.ControlType.WindowControl, children=[button])
    env = _pdf_env(monkeypatch, auto=FakeAuto())
    assert wp._click_export_button_via_uia(dlg) is True
    assert button.clicks == 1


def test_via_uia_works_without_uia_module(monkeypatch):
    """`_ensure_uia()` 返回 None 时也必须能点（纯控件树查找，不依赖 UIA 全局对象）。

    ⚠ `if auto is not None: auto.SetGlobalSearchTimeout(0.3)` 写成 `is None` ⇒
      **只有 UIA 不可用时才去调用它** ⇒ AttributeError 直接炸穿（导出中断）。
    """
    import monitor_tool.wps.wps_pdf as wp

    name = wp.GENERATE_BUTTON_NAMES[0]
    button = FakeCtrl(name=name)
    dlg = FakeCtrl(name="dlg", children=[button])
    env = _pdf_env(monkeypatch)
    monkeypatch.setattr(wp, "_ensure_uia", lambda: None)
    assert wp._click_export_button_via_uia(dlg) is True
    assert button.clicks == 1
    env


def test_via_uia_resolves_int_handle_to_control(monkeypatch):
    """`dlg` 是 hwnd(int) 时要先换成控件再按名找；换不到才走 Win32 兜底。

    ⚠ `if auto is not None:`（解析控件那一步）写成 `is None` ⇒ 有 UIA 时**跳过解析**，
      直接走兜底；而兜底是"几何/键盘"那一套，精度与副作用都更差。
    """
    import monitor_tool.wps.wps_pdf as wp

    name = wp.GENERATE_BUTTON_NAMES[0]
    button = FakeCtrl(name=name)
    dlg = FakeCtrl(name="dlg", children=[button])
    auto = FakeAuto(by_handle={30: dlg})
    env = _pdf_env(monkeypatch, auto=auto)
    called = []
    monkeypatch.setattr(wp, "_click_export_button_fallback",
                        lambda hwnd, a: called.append(hwnd) or True)
    assert wp._click_export_button_via_uia(30) is True
    assert button.clicks == 1 and called == [], "有控件可用时不该走兜底"
    env


def test_via_uia_falls_back_when_handle_has_no_control(monkeypatch):
    """句柄换不到控件（返回 None）⇒ 必须走 Win32 兜底，而不是拿着 None 空转。

    ⚠ `if ctrl is not None:` 写成 `is None` ⇒ 把 `dlg` 覆盖成 **None**，于是
      `isinstance(dlg, int)` 为假、后面的探测全打在 None 上 ⇒ 超时后返回 False，
      导出直接失败（而 Win32 兜底本来能点）。
    """
    import monitor_tool.wps.wps_pdf as wp

    auto = FakeAuto(handle_none=True)
    env = _pdf_env(monkeypatch, auto=auto)
    monkeypatch.setattr(wp, "_click_export_button_fallback",
                        lambda hwnd, a: hwnd == 30)
    assert wp._click_export_button_via_uia(30) is True
    env


def test_via_uia_refreshes_control_from_native_handle(monkeypatch):
    """对话框句柄会变（Qt 重建）：每轮要按 NativeWindowHandle 重新取控件。

    ⚠ `if fresh is not None:` 写成 `is None` ⇒ 取到新控件时反而**丢掉**，继续用旧壳
      ⇒ 找不到按钮 ⇒ 超时。
    """
    import monitor_tool.wps.wps_pdf as wp

    name = wp.GENERATE_BUTTON_NAMES[0]
    button = FakeCtrl(name=name)
    fresh = FakeCtrl(name="fresh", children=[button])
    stale = FakeCtrl(name="stale", hwnd=40, children=[])       # 旧壳里没有按钮
    auto = FakeAuto(by_handle={40: fresh})
    env = _pdf_env(monkeypatch, auto=auto)
    assert wp._click_export_button_via_uia(stale, timeout=1) is True
    assert button.clicks == 1
    env


def test_via_uia_reports_failure_instead_of_pretending(monkeypatch):
    """找不到按钮时：走兜底；兜底说不行就必须返回 False（不许把 None 当成功）。

    ⚠ `if btn is not None:` 两处写反 ⇒ 走到 `_try_click(None)`（必然 False）后
      **直接 return False**，连 Win32 兜底都不试。
    """
    import monitor_tool.wps.wps_pdf as wp

    dlg = FakeCtrl(name="dlg", hwnd=50, children=[])
    auto = FakeAuto(by_handle={50: dlg})
    env = _pdf_env(monkeypatch, auto=auto)
    called = []
    monkeypatch.setattr(wp, "_click_export_button_fallback",
                        lambda hwnd, a: called.append(hwnd) or True)
    assert wp._click_export_button_via_uia(dlg, timeout=1) is True
    assert called == [50], "找不到按钮时必须用 hwnd 走兜底"

    # 兜底失败 ⇒ False
    monkeypatch.setattr(wp, "_click_export_button_fallback", lambda hwnd, a: False)
    assert wp._click_export_button_via_uia(dlg, timeout=1) is False


def test_dismiss_via_uia_only_touches_in_scope_windows(monkeypatch):
    """关闭弹窗：只认 `WindowControl`、标题命中、且**在作用域内**的窗口。

    ⚠ 判错后果（SEC-01 那一族）：`except`/`ctype`/关键字任一反转 ⇒ 要么关不掉真弹窗，
      要么把**别的应用**标题含「完成/成功」的窗口当弹窗点掉；作用域判据的 `not`
      被删更直接——恰恰在没有归属证据时去点。
    """
    import monitor_tool.wps.wps_pdf as wp

    btn = FakeCtrl(name="确定")
    win = FakeCtrl(name="WPS 完成", ctype=FakeAuto.ControlType.WindowControl,
                   hwnd=60, children=[btn])
    auto = FakeAuto(root=FakeCtrl(children=[win]))
    env = _pdf_env(monkeypatch, gui=_FakeGui(), auto=auto, proc_pids={60: 1234})
    assert wp._dismiss_dialog_via_uia(["完成"], pid_set={1234}) is True
    assert btn.clicks == 1

    # 不在作用域内 ⇒ 绝不点，且要留痕
    btn.clicks = 0
    out = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a))))
    assert wp._dismiss_dialog_via_uia(["完成"], pid_set={999}) is False
    assert btn.clicks == 0, "跨会话窗口绝不能被关"
    assert any("跳过非本次会话" in line for line in out), out
    env


def test_dismiss_via_uia_win32_fallback_uses_control_then_enter(monkeypatch):
    """UIA 顶层扫不到时：按标题找 hwnd → 用它的控件找按钮；再不行才发回车。

    ⚠ `if hwnd is not None` / `if ctrl is not None` / `if b is not None` 三处任一写反
      ⇒ 明明有 hwnd 也不走 Win32 控件路径，直接掉到"发回车"（盲操作）。
    """
    import monitor_tool.wps.wps_pdf as wp

    btn = FakeCtrl(name="确定")
    dlg = FakeCtrl(name="WPS 完成", children=[btn])
    gui = _FakeGui({70: {"title": "WPS 完成", "visible": True, "rect": (0, 0, 50, 50)}})
    auto = FakeAuto(root=FakeCtrl(children=[]), by_handle={70: dlg})
    env = _pdf_env(monkeypatch, gui=gui, auto=auto)
    env["api"].keybd_event = lambda *a: (_ for _ in ()).throw(OSError("no kbd"))
    assert wp._dismiss_dialog_via_uia(["完成"]) is True
    assert btn.clicks == 1, "必须用 Win32 hwnd 对应的控件点按钮，而不是发回车"


def test_dismiss_via_uia_returns_false_when_nothing_found(monkeypatch):
    """找不到任何可关的窗口 ⇒ False（"没关"不能被报成"关了"）。"""
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch, gui=_FakeGui(), auto=FakeAuto(root=FakeCtrl(children=[])))
    assert wp._dismiss_dialog_via_uia(["完成"], pid_set={1}) is False
    env


def test_click_button_by_label_requires_button_class_and_text(monkeypatch):
    """Win32 回退：**类名是 Button 且文字含标签**才点（两个条件缺一不可）。

    ⚠ 判错后果：`cls == "Button"` 写反 ⇒ 点中同文字的静态文本；`label in t` 写反
      ⇒ 点到"取消"；`and` 写成 `or` ⇒ 第一个子控件（可能是输入框）被点；
      `(t or "")` 的 `or` 写成 `and` ⇒ 一切文字都不匹配（回退彻底失效）。
    """
    import monitor_tool.wps.wps_pdf as wp

    clicked = []
    monkeypatch.setattr(wp, "_click_control", lambda h: clicked.append(h))
    gui = _FakeGui({
        10: {"title": "dlg", "children": [11, 12, 13]},
        11: {"title": "开始输出", "cls": "Edit"},
        12: {"title": "取消", "cls": "Button"},
        13: {"title": "开始输出", "cls": "Button"},
    })
    env = _pdf_env(monkeypatch, gui=gui)
    assert wp._click_button_by_label(10, "输出") is True
    assert clicked == [13], clicked

    clicked.clear()
    assert wp._click_button_by_label(10, "不存在的按钮") is False
    assert clicked == []
    env


def test_close_export_dialogs_posts_close_and_sends_enter(monkeypatch):
    """收尾关闭：每个 hwnd 只处理一次（seen 去重），且窗口还在时补一次回车。

    ⚠ `hwnd is None or hwnd in seen` 的三个方向写反 ⇒ 要么一次都不关（seen 判据
      把第一个也当"见过"），要么对同一个窗口反复 PostMessage；
      `IsWindow(hwnd) and IsWindowVisible(hwnd)` 写成 `or` ⇒ 不可见窗口也补回车
      （把回车打到**别的**窗口上去）。
    """
    import monitor_tool.wps.wps_pdf as wp

    monkeypatch.setattr(wp, "_bring_to_front", lambda h: None)
    gui = _FakeGui({1: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 9, 9)}})
    env = _pdf_env(monkeypatch, gui=gui)
    seq = iter([1, 2, 2, None])
    monkeypatch.setattr(wp, "_find_dialog_hwnd_by_title", lambda *a, **k: next(seq, None))
    env["api"].keybd_event = lambda *a: None
    assert wp._close_wps_export_dialogs() == 2
    assert [h for h, _m in gui.posted] == [1, 2], gui.posted

    # 不可见窗口：只 PostMessage，不补回车
    gui2 = _FakeGui({3: {"title": "输出为PDF", "visible": False, "rect": (0, 0, 9, 9)}})
    env2 = _pdf_env(monkeypatch, gui=gui2)
    keys = []
    env2["api"].keybd_event = lambda *a: keys.append(a)
    seq2 = iter([3, None])
    monkeypatch.setattr(wp, "_find_dialog_hwnd_by_title", lambda *a, **k: next(seq2, None))
    assert wp._close_wps_export_dialogs() == 1
    assert keys == [], "不可见窗口不得补回车"


def test_is_export_dialog_matches_only_export_titles(monkeypatch):
    """`_is_export_dialog` 只看标题是否含导出对话框关键字（`in` 不是 `not in`）。"""
    import monitor_tool.wps.wps_pdf as wp

    gui = _FakeGui({1: {"title": "输出为PDF"}, 2: {"title": "记事本"}})
    env = _pdf_env(monkeypatch, gui=gui)
    assert wp._is_export_dialog(1) is True
    assert wp._is_export_dialog(2) is False
    env


def test_wait_export_dialog_returns_found_or_none(monkeypatch):
    """等待导出对话框：找到即返回；超时返回 None。

    ⚠ `while time.time() < deadline` 写成 `>` ⇒ 循环体一次都不执行 ⇒ 永远 None
      （每次导出都"打开对话框失败"）；`if dlg is not None` 写反 ⇒ 找到了也返回 None。
    """
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch)
    monkeypatch.setattr(wp, "_find_wps_export_dlg_uia", lambda: "DLG")
    assert wp._wait_export_dialog(1) == "DLG"

    monkeypatch.setattr(wp, "_find_wps_export_dlg_uia", lambda: None)
    assert wp._wait_export_dialog(0.01) is None
    env


def test_hwnd_pid_reads_process_id(monkeypatch):
    """`_hwnd_pid` 必须真的去查进程号（`win32process is None` 的反面）。"""
    import monitor_tool.wps.wps_pdf as wp

    class _P:
        @staticmethod
        def GetWindowThreadProcessId(h):     # noqa: N802
            return (1, 4321)

    monkeypatch.setattr(wp, "win32process", _P)
    assert wp._hwnd_pid(99) == 4321
    monkeypatch.setattr(wp, "win32process", None)
    assert wp._hwnd_pid(99) is None


def test_ensure_uia_reuses_cached_probe(monkeypatch):
    """探活成功一次后必须复用缓存（不再调 `GetRootControl`）。

    ⚠ `if _UIA_PROBE is not None: return auto if _UIA_PROBE else None` 的 `is not None`
      写成 `is None` ⇒ 缓存命中时反而**重新探活**（每次都加载 native DLL），
      并可能在第二次探活失败时把 `_UIA_PROBE` 改成 False（UIA 从此"消失"）。
    """
    import types

    import monitor_tool.wps.wps_pdf as wp

    fake = types.ModuleType("uiautomation")
    probes = []
    fake.SetGlobalSearchTimeout = lambda t: None
    fake.GetRootControl = lambda: probes.append(1) or FakeCtrl()
    monkeypatch.setitem(sys.modules, "uiautomation", fake)
    monkeypatch.setattr(wp, "_UIA_PROBE", True)
    assert wp._ensure_uia() is fake
    assert probes == [], "缓存命中时不得再次探活"


def test_walk_find_button_maxlen_boundary(monkeypatch):
    """按钮名长度闸门是**含上限**的：恰好 `EXPORT_BTN_MAXLEN` 的名字仍是按钮。

    ⚠ `len(cname) <= EXPORT_BTN_MAXLEN` 写成 `<` ⇒ 恰好卡在上限的名字（"xxx输出"）
      被排除 ⇒ 那一版 WPS 的按钮永远点不到，报"未能定位导出按钮"。
    """
    import monitor_tool.wps.wps_pdf as wp

    _pdf_env(monkeypatch, auto=FakeAuto())
    name = "输" * (wp.EXPORT_BTN_MAXLEN - len(wp.EXPORT_BTN_SUFFIX)) + wp.EXPORT_BTN_SUFFIX
    assert len(name) == wp.EXPORT_BTN_MAXLEN
    node = FakeCtrl(name=name)
    assert wp._walk_find_button(node, wp.GENERATE_BUTTON_NAMES) is node


def test_fallback_geometry_depth_limit_is_inclusive(monkeypatch):
    """几何扫描的深度上限 18 是**含**的：第 18 层的按钮必须仍被扫到。

    ⚠ `if depth > 18` 写成 `>=` ⇒ 第 18 层整棵子树被剪掉；真实对话框里"确定/开始输出"
      常常就在这种深度上（Qt 层层 Pane 包着），结果是几何兜底永远扫不到、
      退回键盘回车。
    """
    import monitor_tool.wps.wps_pdf as wp

    win = []
    monkeypatch.setattr(wp, "_win_click", lambda x, y: win.append((x, y)) or True)
    monkeypatch.setattr(wp, "_bring_to_front",
                        lambda h: (_ for _ in ()).throw(OSError("no front")))

    leaf = FakeCtrl(name="确定", rect=_Rect(0, 0, 100, 60))
    node = leaf
    for _ in range(17):                     # dlg 占 depth 0 ⇒ 叶子 depth 18
        node = FakeCtrl(name="pane", rect=_Rect(0, 0, 500, 400), children=[node])
    dlg = FakeCtrl(name="dlg", ctype=FakeAuto.ControlType.WindowControl,
                   rect=_Rect(0, 0, 500, 400), children=[node])
    gui = _FakeGui({20: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 500, 400)}})
    env = _pdf_env(monkeypatch, gui=gui, auto=FakeAuto(by_handle={20: dlg}))
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    assert win == [(50, 30)], "第 18 层的按钮必须被扫到"


def test_fallback_prints_which_control_was_clicked(monkeypatch, capsys):
    """几何兜底成功时要打印**控件名**（排障靠它区分"点到哪个按钮"）。

    ⚠ `nm = (w.Name or "")` 的 `or` 写成 `and` ⇒ 名字恒为空，日志里只剩
      `控件名=''` —— 真机上"点错按钮"这类事故就再也对不了账。
    """
    import monitor_tool.wps.wps_pdf as wp

    monkeypatch.setattr(wp, "_win_click", lambda x, y: True)
    env, _dlg, _btn = _dialog_with_button(monkeypatch, btn_rect=_Rect(0, 0, 100, 60),
                                          name="开始输出")
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    out = capsys.readouterr().out
    assert "开始输出" in out, out


def test_fallback_geometry_message_proves_which_path_was_used(monkeypatch, capsys):
    """Win32 点不动但 UIA 屏幕点击成功时，必须走的是**几何兜底**那条打印。

    ⚠ `_win_click(cx, cy) or _safe_auto_click(...)` 的 `or` 写成 `and` ⇒ 这一级被判失败，
      流程继续往下；虽然最后可能被"坐标兜底"救回来，但**点的是对话框右下的估算位置**
      而不是按钮自身矩形中心（多屏/缩放时偏得很远）。
    """
    import monitor_tool.wps.wps_pdf as wp

    monkeypatch.setattr(wp, "_win_click", lambda x, y: False)
    monkeypatch.setattr(wp, "_bring_to_front", lambda h: None)
    dlg = FakeCtrl(name="dlg", ctype=FakeAuto.ControlType.WindowControl,
                   rect=_Rect(0, 0, 500, 400),
                   children=[FakeCtrl(name="确定", rect=_Rect(0, 0, 100, 60))])
    auto_ok = FakeAuto(by_handle={20: dlg})     # 几何兜底必须先按句柄拿到对话框
    gui = _FakeGui({20: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 500, 400)}})
    env = _pdf_env(monkeypatch, gui=gui, auto=auto_ok)
    env["api"].keybd_event = lambda *a: (_ for _ in ()).throw(OSError("no kbd"))
    assert wp._click_export_button_fallback(20, env["auto"]) is True
    out = capsys.readouterr().out
    assert "几何兜底" in out, out
    assert "坐标兜底" not in out, out


def test_fallback_does_not_refresh_control_without_handle(monkeypatch):
    """`if h and auto is not None:` —— 句柄为 0 时**不得**去按句柄取控件。

    ⚠ `h and auto is not None` 的 `and` 写成 `or` ⇒ 句柄 0 也会去
      `ControlFromHandle(0)`；某些 UIA 实现对 0 会返回**桌面根控件**，于是后续
      "扫描按钮"扫的是整个桌面（可能点到别的窗口）——正是这条判据要挡的。
    """
    import monitor_tool.wps.wps_pdf as wp

    desktop = FakeCtrl(name="desktop", children=[FakeCtrl(name=wp.GENERATE_BUTTON_NAMES[0])])
    stale = FakeCtrl(name="stale", hwnd=0, children=[])
    auto = FakeAuto(by_handle={0: desktop})
    env = _pdf_env(monkeypatch, auto=auto)
    monkeypatch.setattr(wp, "_click_export_button_fallback",
                        lambda hwnd, a: False)
    assert wp._click_export_button_via_uia(stale, timeout=0.01) is False
    assert 0 not in auto.handle_calls, "句柄为 0 时不得按句柄取控件"


def test_via_uia_waits_only_once_with_message(monkeypatch, capsys):
    """等待按钮就绪的提示只打一次（否则热路径每 0.15s 刷一行）。

    ⚠ `if not waited_once:` 去掉 `not` ⇒ 第一次不打印、之后每轮都打印
      （`waited_once` 永远不被置 True 前的那一瞬 + 之后条件恒真）——
      真机日志被刷屏，反而看不到真正有用的那几行。
    """
    import monitor_tool.wps.wps_pdf as wp

    clock = {"t": 0.0}

    def tick():
        clock["t"] += 1.0
        return clock["t"]

    monkeypatch.setattr(wp.time, "time", tick)
    dlg = FakeCtrl(name="dlg", hwnd=0, children=[])
    env = _pdf_env(monkeypatch, auto=FakeAuto())
    monkeypatch.setattr(wp, "_click_export_button_fallback", lambda hwnd, a: False)
    assert wp._click_export_button_via_uia(dlg, timeout=3) is False
    out = capsys.readouterr().out
    assert out.count("等待内部") == 1, out
    env


def test_find_dialog_hwnd_only_uses_visible_in_scope(monkeypatch):
    """不可见窗口、越界进程的窗口都不得成为导出对话框候选。

    ⚠ `IsWindowVisible(hwnd) and _hwnd_in_scope(...)` 的 `and` 写成 `or` ⇒ 不可见窗口
      也进候选（进而被点/被关）。
    """
    import monitor_tool.wps.wps_pdf as wp

    class _P:
        @staticmethod
        def GetWindowThreadProcessId(h):     # noqa: N802
            return (1, 900 if h == 2 else 1234)

    gui = _FakeGui({
        1: {"title": "输出为PDF", "visible": False, "rect": (0, 0, 10, 10)},
        2: {"title": "输出为PDF", "visible": True, "rect": (0, 0, 900, 900)},
    })
    env = _pdf_env(monkeypatch, gui=gui)
    monkeypatch.setattr(wp, "win32process", _P)
    assert wp._find_dialog_hwnd_by_title(["输出为pdf"], pid_set={1234}) is None
    env


def _write(path, data=b"%PDF-1.4 test"):
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def test_scan_dir_rejects_equal_mtime_and_empty_file(tmp_path):
    """单目录扫描：`mtime > start` 是**严格**的，空文件也不参与。

    ⚠ `mtime > newest_time` 写成 `>=` ⇒ 恰好等于起点的旧文件被当成"新导出"；
      `getsize(p) > 0` 写成 `>=`（或 `and` 写成 `or`）⇒ 上次失败留下的**空壳**
      被当成果，随后被 move 到目标名（用户看到 0 字节 PDF）。
    """
    import monitor_tool.wps.wps_pdf as wp

    start = 1_700_000_000.0
    same = _write(tmp_path / "same.pdf")
    os.utime(same, (start, start))
    assert wp._scan_dir_for_new_pdf(str(tmp_path), start) is None, "等于起点不算新"

    os.remove(same)
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    os.utime(str(empty), (start + 100, start + 100))
    assert wp._scan_dir_for_new_pdf(str(tmp_path), start) is None, "空文件不是成果"


def test_find_new_pdf_skips_invalid_candidate_in_target_dir(tmp_path, monkeypatch):
    """目标目录里"又新又不是 PDF"的文件不能被当成果（必须继续找/返回 None）。

    ⚠ `if found and _is_valid_pdf(found)` 的 `and` 写成 `or` ⇒ 只要找到**任何**
      新文件（比如 WPS 顺手写的 .tmp / 用户的另一个文件）就直接返回，
      随后被 move 到目标名 —— 用户拿到一个不是 PDF 的东西。
    """
    import monitor_tool.wps.wps_pdf as wp

    target = tmp_path / "out"
    target.mkdir()
    (target / "junk.pdf").write_text("not a pdf at all", encoding="utf-8")
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path / "nowhere"))
    assert wp._find_new_pdf(1_700_000_000.0, str(target / "监测表.pdf")) is None


def test_is_valid_pdf_rejects_none_without_crashing(monkeypatch):
    """`_is_valid_pdf(None)` 必须安静地 False（`not path` 与 `not exists` 是 `or`）。

    ⚠ `if not path or not os.path.exists(path)` 的 `or` 写成 `and` ⇒ 传 None 时会去
      调 `os.path.exists(None)`，抛 **TypeError**（不在 try 里）⇒ 上层拿到的是崩溃
      而不是"不合法"。
    """
    import monitor_tool.wps.wps_pdf as wp

    assert wp._is_valid_pdf(None) is False
    assert wp._is_valid_pdf("") is False


def test_export_pdf_via_com_logs_only_on_real_unstable(monkeypatch, tmp_path):
    """`_wait_pdf_stable(...) is False` —— 只有**明确 False** 才落"未写完"日志。

    ⚠ `is False` 写成 `is not None` ⇒ 稳定通过（True）也会写
      "落盘稳定判据未在超时内成立（文件可能未写完）"，日志与事实相反，
      排障时把人引向"WPS 写盘有问题"。
    """
    import monitor_tool.wps.wps_pdf as wp

    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 ok")
    logs: list[str] = []

    monkeypatch.setattr(wp, "_disk_log", lambda m: logs.append(m), raising=False)
    # 导出会先删旧 PDF 再写新的 ⇒ 假装"导出"真的把文件写出来
    monkeypatch.setattr(wp, "_safe_com_op",
                        lambda *a, **k: pdf.write_bytes(b"%PDF-1.4 ok"))
    monkeypatch.setattr(wp, "_wait_pdf_stable", lambda p: True)

    class _Wb:
        def ExportAsFixedFormat(self, *a, **k):   # noqa: N802
            pass

    clock = {"t": 0.0}

    def tick():
        clock["t"] += 0.05
        return clock["t"]

    monkeypatch.setattr(wp.time, "time", tick)
    monkeypatch.setattr(wp, "_ssleep", lambda s: None)
    assert wp.export_pdf_via_com(None, 0, set(), str(pdf), _Wb()) == str(pdf)
    assert not any("未写完" in m for m in logs), logs


def test_find_new_pdf_stage2_rejects_unrelated_or_invalid(tmp_path, monkeypatch):
    """阶段2：**名字相关但内容非法**的 PDF 也不能采纳（必须继续找/返回 None）。

    ⚠ `if found and _is_valid_pdf(found)` 的 `and` 写成 `or` ⇒ 只要名字对就返回，
      哪怕文件不是 PDF（WPS 写了一半的残file）⇒ 随后被 move 到目标名。
    """
    import monitor_tool.wps.wps_pdf as wp

    target = tmp_path / "out"
    target.mkdir()
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / "监测表_2026.10.22.pdf").write_text("half written", encoding="utf-8")
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(desktop))
    assert wp._find_new_pdf(1_700_000_000.0, str(target / "监测表.pdf")) is None


def test_find_new_pdf_skips_non_directory_candidates(tmp_path, monkeypatch):
    """阶段2 的候选目录若**不是目录**（同名文件/失效路径）⇒ 直接跳过、且不落"列举失败"日志。

    ⚠ `if not directory or not os.path.isdir(directory)` 的 `or` 写成 `and` ⇒ 这种路径
      不会被跳过，而是进了 `_scan_dir_for_new_pdf`，`os.listdir` 失败后落一条
      "列举目录失败（此处找不到新 PDF 的结论不可信）" —— 每次导出都往日志里塞一条
      误导性的诊断（让人以为目标目录坏了）。
    """
    import monitor_tool.wps.wps_pdf as wp

    target = tmp_path / "out"
    target.mkdir()
    not_a_dir = tmp_path / "Desktop"
    not_a_dir.write_text("我是文件不是目录", encoding="utf-8")
    logs: list[str] = []
    monkeypatch.setattr(wp, "_disk_log", lambda m: logs.append(m), raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(not_a_dir))
    assert wp._find_new_pdf(1_700_000_000.0, str(target / "监测表.pdf")) is None
    assert not any("列举目录失败" in m for m in logs), logs


def test_find_export_dlg_prefers_root_scan_when_no_hwnd(monkeypatch):
    """没有 hwnd 时不得走"按句柄取控件"（那一步只在 hwnd 存在时才有意义）。

    ⚠ `if hwnd is not None and auto is not None:` 的 `and` 写成 `or` ⇒ hwnd 为 None 时
      也会去 `ControlFromHandle(None)`；不少 UIA 实现对 None 会返回**桌面根控件**，
      于是函数把"整个桌面"当成导出对话框返回，后续在桌面上找按钮/点按钮。
    """
    import monitor_tool.wps.wps_pdf as wp

    desktop = FakeCtrl(name="desktop", ctype=FakeAuto.ControlType.WindowControl)
    target = FakeCtrl(name="输出为PDF", ctype=FakeAuto.ControlType.WindowControl)
    auto = FakeAuto(root=FakeCtrl(children=[target]), by_handle={None: desktop})
    env = _pdf_env(monkeypatch, gui=_FakeGui(), auto=auto)
    assert wp._find_wps_export_dlg_uia() is target
    env


def test_export_ui_never_uses_win32_label_fallback_for_control(monkeypatch, tmp_path):
    """`dlg` 是**控件**（不是 hwnd）时，不得走 Win32 按文字找按钮那条路。

    ⚠ `if not clicked and isinstance(dlg, int) and dlg:` 的 `and` 写成 `or` ⇒ 控件形态
      也会进 `_click_button_by_label(dlg, …)`，而那里的实现是
      `win32gui.EnumChildWindows(hwnd=dialog控件对象)` —— 拿控件当 hwnd 用，
      在真机上等于对着一个非法句柄枚举子窗口（失败后照样报"未能定位按钮"，
      把真正的原因盖掉）。
    """
    import monitor_tool.wps.wps_pdf as wp

    dlg = FakeCtrl(name="输出为PDF", hwnd=0, children=[])
    env = _pdf_env(monkeypatch, gui=_FakeGui(), auto=FakeAuto())
    labels: list[str] = []
    monkeypatch.setattr(wp, "_guard_pdf_target", lambda p: None)
    monkeypatch.setattr(wp, "check_pdf_upgrade_warning", lambda *a, **k: (None, "", True, ""))
    monkeypatch.setattr(wp, "_open_export_dialog", lambda h: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda t: dlg)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda d, timeout=None: False)
    monkeypatch.setattr(wp, "_click_button_by_label",
                        lambda h, label: labels.append(label) or False)
    monkeypatch.setattr(wp, "_dump_windows_snapshot", lambda **k: None)
    # 绝不碰真窗口：置前/关闭弹窗两条都用替身
    monkeypatch.setattr(wp, "_bring_to_front", lambda h: None)
    monkeypatch.setattr(wp, "_close_wps_export_dialogs", lambda: 0)

    with pytest.raises(RuntimeError):
        wp.export_pdf_via_wps_ui(None, 1, set(), str(tmp_path / "x.pdf"), None)
    assert labels == [], "控件形态不得进 Win32 按文字找按钮（%r）" % (labels,)
    env


# ---------------------------------------------------------------------------
# 轮询边界（§469）：deadline 是**左闭右开**的 —— 恰好到点即视为超时
#
# 五处 `while time.time() < deadline` 里，`<` 写成 `<=` 的差别都是"恰好到点那一刻
# 多跑一轮"。这类差别在真实时钟下几乎撞不到，但**可以用冻结时钟精确摆出来**，
# 而它决定的是"超时到底算不算超时"（多跑一轮意味着多一次 EnumWindows /
# 多一次 getsize）。这里把其中三处钉住；另两处（UI 导出主循环）的入口太重，
# 用复核说明（见 docs/开发日志.md §469）。
# ---------------------------------------------------------------------------
def test_wait_export_dialog_deadline_is_exclusive(monkeypatch):
    """恰好等于 deadline 时**不再找**（循环左闭右开）。

    ⚠ `<` 写成 `<=` ⇒ 到点那刻还会再调一次查找；在"没有对话框"的场景里这不会改变
      返回值，但它让"超时"这个语义在边界上不确定（取决于时钟粒度）。
    """
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch)
    calls: list = []
    monkeypatch.setattr(wp, "_find_wps_export_dlg_uia", lambda: calls.append(1) or None)
    seq = iter([0.0, 1.0, 2.0])          # deadline = 0.0 + 1
    monkeypatch.setattr(wp.time, "time", lambda: next(seq, 99.0))
    assert wp._wait_export_dialog(1.0) is None
    assert calls == [], "恰好到点不得再查找（< 不是 <=）"
    env


def test_wait_pdf_stable_deadline_is_exclusive(monkeypatch, tmp_path):
    """`_wait_pdf_stable` 到点即退出：恰好等于 deadline 时连一次 getsize 都不做。"""
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch)
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 ok")
    seen: list = []
    real_getsize = os.path.getsize
    monkeypatch.setattr(wp.os.path, "getsize", lambda p: seen.append(p) or real_getsize(p))
    seq = iter([0.0, 6.0, 99.0])         # deadline = 0.0 + 6
    monkeypatch.setattr(wp.time, "time", lambda: next(seq, 99.0))
    assert wp._wait_pdf_stable(str(pdf), timeout=6) is False
    assert seen == [], "恰好到点不得再读文件大小"
    env


def test_export_pdf_via_com_deadline_is_exclusive(monkeypatch, tmp_path):
    """COM 导出：恰好到点即超时（循环左闭右开），不得悄悄多看一轮。

    ⚠ `<` 写成 `<=` ⇒ 到点那一刻还会再判一次；如果那一刻文件刚好写完，
      **超时被翻成成功** —— 而"到底有没有超时"是这条链唯一的外部可观测结论。
    """
    import monitor_tool.wps.wps_pdf as wp

    pdf = tmp_path / "x.pdf"
    monkeypatch.setattr(wp, "_safe_com_op",

                        lambda *a, **k: pdf.write_bytes(b"%PDF-1.4 ok"))
    monkeypatch.setattr(wp, "_disk_log", lambda m: None, raising=False)
    monkeypatch.setattr(wp, "_ssleep", lambda s: None)
    t = float(wp.EXPORT_DONE_TIMEOUT)
    seq = iter([0.0, t, t + 1.0, t + 2.0])
    monkeypatch.setattr(wp.time, "time", lambda: next(seq, t + 99))

    class _Wb:
        def ExportAsFixedFormat(self, *a, **k):    # noqa: N802
            pass

    with pytest.raises(RuntimeError, match="未在"):
        wp.export_pdf_via_com(None, 0, set(), str(pdf), _Wb())


def test_via_uia_loop_deadline_is_exclusive(monkeypatch):
    """`_click_export_button_via_uia` 的按钮轮询也是左闭右开：到点不再扫一轮。

    ⚠ `<` 写成 `<=` ⇒ 到点那刻还会走一遍"按类型按名探测 + 递归查找"（六个名字 ×
      三种控件类型 + 整棵树），在导出延迟的现场多耗一轮；更关键的是它把
      "超时即放弃"这条语义在边界上变得不确定。
    """
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch, auto=FakeAuto())
    dlg = FakeCtrl(name="dlg", hwnd=0, children=[])
    walked: list = []
    monkeypatch.setattr(wp, "_walk_find_button",
                        lambda *a, **k: walked.append(1) or None)
    monkeypatch.setattr(wp, "_click_export_button_fallback", lambda hwnd, a: False)
    seq = iter([0.0, 1.0, 2.0])          # deadline = 0.0 + 1
    monkeypatch.setattr(wp.time, "time", lambda: next(seq, 99.0))
    assert wp._click_export_button_via_uia(dlg, timeout=1) is False
    assert walked == [], "恰好到点不得再扫控件树"
    env


def test_wait_pdf_stable_treats_zero_size_as_present(monkeypatch, tmp_path):
    """`sz >= 0` 把"文件存在但 0 字节"当作**可比较的大小**（不是缺失）。

    ⚠ `sz >= 0` 写成 `> 0` ⇒ 0 字节的文件每轮都被判"没有大小变化信息"，
      `stable` 永远清零 ⇒ 一直轮询到超时。结果虽然都是 False，但**每次导出白等
      一个完整超时周期**（默认 6s），用户侧表现为"导出总是慢 6 秒"。
    """
    import monitor_tool.wps.wps_pdf as wp

    env = _pdf_env(monkeypatch)
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    reads: list = []
    seq_t = {"t": 0.0}

    def tick():
        seq_t["t"] += 1.0
        return seq_t["t"]

    real_getsize = os.path.getsize
    monkeypatch.setattr(wp, "_ssleep", lambda s: None)
    monkeypatch.setattr(wp.time, "time", tick)
    monkeypatch.setattr(wp.os.path, "getsize",
                        lambda p: reads.append(p) or real_getsize(p))
    assert wp._wait_pdf_stable(str(empty), timeout=100) is False
    assert len(reads) <= 4, "0 字节文件应很快判定（实际读了 %d 次）" % len(reads)
    env


def test_export_ui_deadline_is_exclusive(monkeypatch, tmp_path):
    """UI 导出主循环左闭右开：恰好到点即不再轮询（不得多清一次弹窗）。

    ⚠ `<` 写成 `<=` ⇒ 到点那刻仍会调一次 `_dismiss_dialog_via_uia`（UIA 顶层扫描 +
      可能点一个按钮），在"已经超时"的时刻做**副作用**动作。
    """
    import monitor_tool.wps.wps_pdf as wp

    dlg = FakeCtrl(name="dlg", hwnd=0)
    env = _pdf_env(monkeypatch, auto=FakeAuto())
    dismiss: list = []
    monkeypatch.setattr(wp, "_guard_pdf_target", lambda p: None)
    monkeypatch.setattr(wp, "check_pdf_upgrade_warning", lambda *a, **k: (None, "", True, ""))
    monkeypatch.setattr(wp, "_open_export_dialog", lambda h: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda t: dlg)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda d, timeout=None: True)
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia",
                        lambda *a, **k: dismiss.append(1) or False)
    monkeypatch.setattr(wp, "_bring_to_front", lambda h: None)
    monkeypatch.setattr(wp, "_close_wps_export_dialogs", lambda: 0)
    monkeypatch.setattr(wp, "_dump_windows_snapshot", lambda **k: None)
    t = float(wp.EXPORT_DONE_TIMEOUT)
    seq = iter([0.0, t, t + 1.0, t + 2.0])
    monkeypatch.setattr(wp.time, "time", lambda: next(seq, t + 99))

    with pytest.raises(RuntimeError):
        wp.export_pdf_via_wps_ui(None, 1, set(), str(tmp_path / "y.pdf"), None)
    assert dismiss == [], "恰好到点不得再做副作用（清弹窗）"
    env


def test_export_ui_never_moves_invalid_candidate(monkeypatch, tmp_path):
    """循环里"找到新 PDF"必须**同时**满足：是合法 PDF **且**不是目标路径本身。

    ⚠ `if found and _is_valid_pdf(found) and found != pdf_path:` 的 `and` 写成 `or`
      ⇒ 只要 `_find_new_pdf` 给了个路径（哪怕是别的目录里一个损坏/非 PDF 文件），
      就被 `shutil.move` 到目标名，然后**当成功返回** —— 用户拿到一个坏 PDF，
      而工具报"导出完成"。
    """
    import monitor_tool.wps.wps_pdf as wp

    dlg = FakeCtrl(name="dlg", hwnd=0)
    junk = tmp_path / "junk.pdf"
    junk.write_text("not a pdf", encoding="utf-8")
    env = _pdf_env(monkeypatch, auto=FakeAuto())
    monkeypatch.setattr(wp, "_guard_pdf_target", lambda p: None)
    monkeypatch.setattr(wp, "check_pdf_upgrade_warning", lambda *a, **k: (None, "", True, ""))
    monkeypatch.setattr(wp, "_open_export_dialog", lambda h: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda t: dlg)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda d, timeout=None: True)
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", lambda *a, **k: False)
    monkeypatch.setattr(wp, "_bring_to_front", lambda h: None)
    monkeypatch.setattr(wp, "_close_wps_export_dialogs", lambda: 0)
    monkeypatch.setattr(wp, "_dump_windows_snapshot", lambda **k: None)
    monkeypatch.setattr(wp, "_find_new_pdf", lambda start, p: str(junk))
    clock = {"t": 0.0}

    def tick():
        clock["t"] += 1.0
        return clock["t"]

    monkeypatch.setattr(wp.time, "time", tick)

    with pytest.raises(RuntimeError, match="未在"):
        wp.export_pdf_via_wps_ui(None, 1, set(), str(tmp_path / "z.pdf"), None)
    env


def test_via_uia_reports_recursive_lookup_in_message(monkeypatch, capsys):
    """按钮只能靠**递归查找**找到时，日志必须写明"递归"（排障靠它区分两条路径）。

    ⚠ `if btn is not None:`（递归赋值 `btn_via = "递归"` 的那一处）写成 `is None`
      ⇒ 标签不被赋值、`btn_via` 保持 None ⇒ 日志变成「已通过 UIA（None）点击导出按钮」。
      功能上按钮照样点上了，但**"是哪条路径点上的"这条排障信息永久丢失** ——
      真机上 UIA 按名失败而递归成功，正是最需要看到的那一类。
    """
    import monitor_tool.wps.wps_pdf as wp

    nested = FakeCtrl(name=wp.GENERATE_BUTTON_NAMES[0])
    pane = FakeCtrl(name="pane", ctype=FakeAuto.ControlType.PaneControl, children=[nested])
    dlg = FakeCtrl(name="dlg", ctype=FakeAuto.ControlType.WindowControl, children=[pane])
    env = _pdf_env(monkeypatch, auto=FakeAuto())
    assert wp._click_export_button_via_uia(dlg, timeout=1) is True
    assert nested.clicks == 1
    out = capsys.readouterr().out
    assert "递归" in out, out
    env
