# -*- coding: utf-8 -*-
"""wps_window COM 邻接逻辑行为测试（2026-10-15 覆盖率收口轮 · O5 残留）。

背景
----
``wps_window.py``（看门狗状态机 + 弹窗消纳 + PID 归属）在 2026-10-15 基线实测
仅 **52%**（530 语句 / 缺失 256），缺口全部是 Win32 GUI 邻接代码 —— 此前只有
``test_alert_audit_trail``（留痕缓冲）、``test_get_wps_pids``（部分）、
``test_wps_main_window_class``（类名否决）触到边角，核心的
「点哪 / 不点哪 / 何时放弃」语义（P0-C 反向按钮黑名单、会话归属、
四级点击降级、看门狗超时留痕）**零行为测试** —— 缺陷只能靠真机 E2E 兜底。

本文件用**可脚本化的 fake win32**（窗口树 + 调用记录）驱动真实生产函数，
锁定以下不变量（每条都有判别力：注入对应缺陷必判红，见本轮验收记录）：

  ① 反向按钮一票否决：默认按钮是「不保存/取消/否」时绝不点击（P0-C ④）
  ② 四级点击降级：affirmative 控件 → 默认按钮 → 回车 → 空格 → 底部点击 → WM_CLOSE
  ③ 会话归属：owner 链上溯到 main_hwnd 才是本会话弹窗；用户另开工作簿（SEC-03）
     即使共用 wps.exe 进程也不得触碰
  ④ 看门狗超时**必须留痕**（A3）：take_watchdog_exit 可读、取走即清空
  ⑤ K10 PID 归属：非 WPS 进程的窗口绝不进入看门狗作用域
  ⑥ 全部 Win32 异常吞掉不炸主流程（看门狗是守护线程，炸了等于没有）

隔离声明：本文件**绝不触碰真实系统窗口** —— win32gui/win32api/win32process
三个模块属性全部被 fake 替换（monkeypatch，用例结束自动还原），且 fake 的枚举
回调只产出本文件构造的窗口表。与 tests/_win32_stub.py 同一安全取向，但这里的
fake 是**有内容**的（要驱动判定逻辑），不是惰性桩。

运行： py -3 -m pytest tests/test_wps_window_behavior.py -q
"""
from __future__ import annotations

import os
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import monitor_tool.wps.wps_window as ww  # noqa: E402


# ===========================================================================
# fake win32 基础设施
# ===========================================================================

class FakeWin32Gui:
    """可脚本化 win32gui：窗口表驱动枚举/查询，副作用全部记录。"""

    def __init__(self, windows=None):
        # hwnd -> {"title", "cls", "visible", "children": [(h, cls, text, style)], "owner": hwnd}
        self.windows = windows or {}
        self.posted = []          # (hwnd, msg, w, l)
        self.sent = []            # (hwnd, msg, w, l)
        self.foregrounded = []
        self.enum_raise = False   # 置 True 时 EnumWindows 直接抛（异常吞掉路径）

    # ---- 枚举 ----
    def EnumWindows(self, cb, ctx):
        if self.enum_raise:
            raise OSError("enum boom")
        for h in list(self.windows):
            if cb(h, ctx) is False:
                return
        raise RuntimeError("enum aborted")  # 与真实 API 一致：回调 False 时以异常终止

    def EnumChildWindows(self, hwnd, cb, ctx):
        # children 是子 hwnd int 列表（本体已在 _add_dialog 登记）
        for h in self.windows.get(hwnd, {}).get("children", []):
            try:
                if cb(h, ctx) is False:
                    return
            except Exception:
                return

    # ---- 查询 ----
    def GetWindowText(self, hwnd):
        return self.windows.get(hwnd, {}).get("title", "")

    def GetClassName(self, hwnd):
        return self.windows.get(hwnd, {}).get("cls", "")

    def GetWindowLong(self, hwnd, idx):
        return self.windows.get(hwnd, {}).get("style", 0)

    def GetWindowRect(self, hwnd):
        return (0, 0, 100, 50)

    def IsWindowVisible(self, hwnd):
        return bool(self.windows.get(hwnd, {}).get("visible", False))

    def GetWindow(self, hwnd, kind):          # GW_OWNER
        return self.windows.get(hwnd, {}).get("owner", 0)

    def GetForegroundWindow(self):
        return 0

    # ---- 副作用（记录，不真点） ----
    def PostMessage(self, hwnd, msg, w, l):
        self.posted.append((hwnd, msg, w, l))
        return 1

    def SendMessage(self, hwnd, msg, w, l):
        self.sent.append((hwnd, msg, w, l))
        return 1

    def SetForegroundWindow(self, hwnd):
        self.foregrounded.append(hwnd)
        return True

    def ShowWindow(self, hwnd, cmd):
        return True


class FakeWin32Api:
    """keybd/mouse/SetCursorPos/OpenProcess/CloseHandle 全记录。"""

    def __init__(self, open_process=None):
        self.keys = []            # (vk, flags)
        self.mouse = []
        self.cursor = []
        self.open_process = open_process    # callable(access, inherit, pid) 或 None(必抛)
        self.closed = []

    def keybd_event(self, vk, b, flags, extra):
        self.keys.append((vk, flags))

    def mouse_event(self, flags, x, y, d, e):
        self.mouse.append(flags)

    def SetCursorPos(self, pt):
        self.cursor.append(pt)

    def OpenProcess(self, access, inherit, pid):
        if self.open_process is None:
            raise OSError("open denied")
        return self.open_process(access, inherit, pid)

    def CloseHandle(self, h):
        self.closed.append(h)


class FakeWin32Process:
    """GetWindowThreadProcessId 按 hwnd→pid 表；GetModuleFileNameEx 可脚本化。"""

    def __init__(self, pid_map=None, image=None, image_raise=False):
        self.pid_map = pid_map or {}
        self.image = image
        self.image_raise = image_raise

    def GetWindowThreadProcessId(self, hwnd):
        if hwnd not in self.pid_map:
            raise OSError("no such window")
        return (1, self.pid_map[hwnd])

    def GetModuleFileNameEx(self, handle, module):
        if self.image_raise:
            raise OSError("query denied")
        if self.image is None:
            raise OSError("query denied")
        return self.image


@pytest.fixture(autouse=True)
def clean_alert_buffers():
    """每个用例前后清空模块级留痕缓冲（_ALERT_RECORDS / _WATCHDOG_EXIT 是全局）。

    与 test_alert_audit_trail.py 的同类 fixture 同源教训：拆成独立 test 后顺序
    不再可靠，隔离必须显式做出，否则上一用例的消纳记录会串进下一用例的断言。
    """
    ww.take_alert_log()
    ww.take_watchdog_exit()
    yield
    ww.take_alert_log()
    ww.take_watchdog_exit()


@pytest.fixture()
def fake_win(monkeypatch):
    """安装三件 fake 并回填便捷句柄；用例结束自动还原（绝不触碰真实窗口）。"""
    gui = FakeWin32Gui()
    api = FakeWin32Api()
    proc = FakeWin32Process()
    monkeypatch.setattr(ww, "win32gui", gui)
    monkeypatch.setattr(ww, "win32api", api)
    monkeypatch.setattr(ww, "win32process", proc)
    # fake 场景下等待全部即时返回（测试不真睡；_watcher 的节奏由 stop_event 控制）
    monkeypatch.setattr(ww, "_ssleep", lambda s: None)
    return {"gui": gui, "api": api, "proc": proc}


def _add_dialog(gui, hwnd, *, title="提示", cls="Qt5QWindowIcon", visible=True,
                owner=None, children=None, pid_map=None, pid=999):
    """登记父窗口 + 把 children 逐项登记为独立窗口条目。

    ⚠ 生产 _children() 对每个子 hwnd 会**再次查询** GetClassName/GetWindowText/
    GetWindowLong —— 子窗口必须在本体表里有条目，否则查出来全是空值
    （首轮实跑 13 failed 的根因）。
    """
    gui.windows[hwnd] = {"title": title, "cls": cls, "visible": visible,
                         "owner": owner or 0, "children": [c[0] for c in (children or [])]}
    for h, c_cls, c_text, c_style in (children or []):
        gui.windows[h] = {"title": c_text, "cls": c_cls, "visible": True,
                          "style": c_style, "children": []}
    if pid_map is not None:
        pid_map[hwnd] = pid


MAIN_CLS = ww.WPS_MAIN_WINDOW_CLASSES[0]
QT_CLS = ww.WPS_DIALOG_CLASSES[0]


# ===========================================================================
# ① 反向按钮黑名单（P0-C ④）—— 一票否决
# ===========================================================================

def test_negative_button_veto_default_button(fake_win, capsys):
    """默认按钮是「不保存」时：绝不点击，打印留痕，返回 False。

    判别力：若把否决去掉（无条件点默认按钮），本用例判红。
    """
    gui = fake_win["gui"]
    # 默认按钮 = BS_DEFPUSHBUTTON；registry 的 NEGATIVE 含「不保存」类词
    neg_text = sorted(ww.NEGATIVE)[0]
    _add_dialog(gui, 100, children=[(11, "Button", neg_text, ww.win32con.BS_DEFPUSHBUTTON)])
    ok = ww._click_affirmative(100)
    assert ok is False, "反向默认按钮必须否决"
    assert fake_win["api"].mouse == [] and fake_win["api"].keys == [], "否决路径不得产生任何点击/按键"
    assert fake_win["gui"].sent == [], "否决路径不得发送 BM_CLICK"
    out = capsys.readouterr().out
    assert "拒绝点击" in out, "否决必须留痕（响亮告警）"


def test_negative_button_matcher_semantics(fake_win):
    """_is_negative_button：& 剥离 + 大小写归一 + 空文本安全。"""
    sample = sorted(ww.NEGATIVE)[0].replace("&", "")
    assert ww._is_negative_button("&" + sample) is True
    assert ww._is_negative_button(sample.upper()) is True
    assert ww._is_negative_button("") is False
    assert ww._is_negative_button(None) is False
    assert ww._is_negative_button("  ") is False
    assert ww._is_negative_button("确定") is False


# ===========================================================================
# ② _click_affirmative 五条路径
# ===========================================================================

def test_click_affirmative_prefers_affirmative_control(fake_win):
    """有 affirmative 文本控件 → 直接点它（BM_CLICK / 鼠标），不考默认按钮。"""
    gui = fake_win["gui"]
    aff = sorted(ww.AFFIRMATIVE_NOAMP)[0]
    _add_dialog(gui, 100, children=[
        (11, "Button", "&" + aff, ww.win32con.BS_DEFPUSHBUTTON),
    ])
    assert ww._click_affirmative(100) is True
    # 非 Button 类控件走鼠标路径；Button 类走 SendMessage——用 Button 保证确定性
    _add_dialog(gui, 200, children=[(21, "Button", aff, 0)])
    fake_win["gui"].sent.clear()
    assert ww._click_affirmative(200) is True
    assert any(h == 21 for h, *_ in fake_win["gui"].sent), "affirmative 控件应被点击"


def test_click_affirmative_no_buttons_false(fake_win):
    """无任何按钮 → False，不产生副作用。"""
    _add_dialog(fake_win["gui"], 100, children=[])
    assert ww._click_affirmative(100) is False


def test_click_affirmative_default_button_clicked(fake_win):
    """无 affirmative 文本但默认按钮非反向 → 点默认按钮。"""
    gui = fake_win["gui"]
    _add_dialog(gui, 100, children=[(11, "Button", "自定义文案", ww.win32con.BS_DEFPUSHBUTTON)])
    assert ww._click_affirmative(100) is True
    assert any(h == 11 for h, *_ in gui.sent)


def test_click_affirmative_affirmative_lowercase_no_default(fake_win):
    """无默认位时：仅 affirmative 语义可点（小写比对），其余放弃。"""
    gui = fake_win["gui"]
    aff = sorted(ww.AFFIRMATIVE_NOAMP)[0]
    _add_dialog(gui, 100, children=[(11, "Button", aff.upper(), 0)])
    assert ww._click_affirmative(100) is True
    assert any(h == 11 for h, *_ in gui.sent)
    # 语义不明的按钮：不点（宁可留给人工）
    gui2 = fake_win["gui"]
    gui2.windows.clear()
    gui2.sent.clear()
    _add_dialog(gui2, 100, children=[(11, "Button", "语义不明", 0)])
    assert ww._click_affirmative(100) is False
    assert gui2.sent == []


def test_click_affirmative_unmatched_warns(fake_win, capsys):
    """所有按钮都语义不明 → 告警 + False（绝不猜）。"""
    gui = fake_win["gui"]
    _add_dialog(gui, 100, title="未知弹窗",
                children=[(11, "Button", "foo", 0), (12, "Button", "bar", 0)])
    assert ww._click_affirmative(100) is False
    assert "未找到可确认的正向按钮" in capsys.readouterr().out


# ===========================================================================
# ②' 四级点击降级（_click_control / _send_keys / _bottom_center）
# ===========================================================================

def test_click_control_button_uses_bm_click(fake_win):
    gui = fake_win["gui"]
    gui.windows[11] = {"title": "", "cls": "Button", "children": []}
    assert ww._click_control(11) is True
    assert any(h == 11 for h, *_ in gui.sent), "Button 类必须走 BM_CLICK，不能模拟鼠标"


def test_click_control_non_button_mouse_then_keyboard(fake_win):
    gui = fake_win["gui"]
    api = fake_win["api"]
    gui.windows[12] = {"title": "", "cls": "Static", "children": []}
    assert ww._click_control(12) is True
    assert api.mouse and api.cursor, "非 Button 走 SetCursorPos+mouse_event"
    # GetWindowRect 抛 → 降到键盘回车
    def boom(hwnd):
        raise OSError()
    gui.GetWindowRect = boom
    api.mouse.clear()
    assert ww._click_control(12) is True
    assert api.keys, "鼠标失败必须降级到 keybd_event(回车)"
    # 全部失败 → False
    api.keybd_event = lambda *a, **k: (_ for _ in ()).throw(OSError())
    assert ww._click_control(12) is False


def test_send_keys_mapping_and_failure(fake_win):
    api = fake_win["api"]
    assert ww._send_keys_to_window(100, ["RETURN", "SPACE", "ESC", "Y", "NOPE"]) is True
    vks = [vk for vk, _ in api.keys]
    # 每键两次事件：按下(flags=0) + 抬起(KEYEVENTF_KEYUP)；未知键 NOPE 跳过
    assert vks == [ww.win32con.VK_RETURN, ww.win32con.VK_RETURN,
                   ww.win32con.VK_SPACE, ww.win32con.VK_SPACE,
                   ww.win32con.VK_ESCAPE, ww.win32con.VK_ESCAPE, 0x59, 0x59], \
        "按键映射必须逐个下发（按下+抬起），未知键跳过"
    # bring_to_front 内部已吞 SetForegroundWindow 异常（不会传导）；
    # 真正能让本函数返回 False 的是按键下发失败
    api.keybd_event = lambda *a, **k: (_ for _ in ()).throw(OSError())
    assert ww._send_keys_to_window(100, ["RETURN"]) is False


def test_click_bottom_center_success_and_failure(fake_win):
    api = fake_win["api"]
    assert ww._click_bottom_center(100) is True
    assert api.cursor, "底部中心点击必须移动光标"
    def boom(hwnd):
        raise OSError()
    fake_win["gui"].GetWindowRect = boom
    assert ww._click_bottom_center(100) in (None, False), "异常路径必须吞掉（不炸看门狗）"


def test_bring_to_front_swallows_errors(fake_win):
    def boom(*a):
        raise OSError()
    fake_win["gui"].ShowWindow = boom
    fake_win["gui"].SetForegroundWindow = boom
    assert ww._bring_to_front(100) is None, "异常必须被吞掉（返回 None，不炸看门狗）"


# ===========================================================================
# ③ 会话归属 / 他人主窗口否决（P0-C / SEC-03）
# ===========================================================================

def test_owner_chain_and_belonging(fake_win):
    gui = fake_win["gui"]
    # dialog(300) → owner 200 → owner 100（main）
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "owner": 0}
    gui.windows[200] = {"title": "mid", "cls": MAIN_CLS, "owner": 100}
    gui.windows[300] = {"title": "dialog", "cls": QT_CLS, "owner": 200}
    assert 100 in ww._owner_chain(300)
    assert ww._belongs_to_session(300, 100) is True
    assert ww._belongs_to_session(100, 100) is True      # 自身即 main
    assert ww._belongs_to_session(300, 999) is False     # 上溯不到
    assert ww._belongs_to_session(0, 100) is False
    assert ww._belongs_to_session(300, 0) is False
    # owner 查询异常 → False（不炸）
    def boom(*a):
        raise OSError()
    gui.GetWindow = boom
    assert ww._belongs_to_session(300, 100) is False


def test_owned_by_other_wps_main_veto(fake_win):
    """SEC-03：owner 链指向**另一个** WPS 主窗口 → 一票否决。"""
    gui = fake_win["gui"]
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "owner": 0}
    gui.windows[500] = {"title": "另一个工作簿 - WPS 表格", "cls": MAIN_CLS, "owner": 0}
    gui.windows[600] = {"title": "提示", "cls": QT_CLS, "owner": 500}   # 用户另开工作簿的弹窗
    assert ww._owned_by_other_wps_main(600, 100) is True
    assert ww._is_dialog(600, 100) is False, "他人工作簿弹窗绝不能被本会话消纳"
    # 归属本会话的同类弹窗 → 放行（⚠ visible 必须显式 True：闸门要求可见）
    gui.windows[700] = {"title": "提示", "cls": QT_CLS, "owner": 100, "visible": True}
    assert ww._is_dialog(700, 100) is True


def test_is_dialog_gates(fake_win):
    """_is_dialog 闸门逐条：空标题 / 主窗口类 / 不可见 / 异常。"""
    gui = fake_win["gui"]
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "visible": True}
    _add_dialog(gui, 101, title="", cls=QT_CLS)                    # 空标题
    _add_dialog(gui, 102, title="提示", cls=MAIN_CLS)               # 主窗口类
    _add_dialog(gui, 103, title="提示", cls=QT_CLS, visible=False)  # 不可见
    for h in (101, 102, 103):
        assert ww._is_dialog(h, 100) is False, f"hwnd={h} 必须被闸门拦下"
    # GetWindowText 抛 → False（吞异常）
    orig = gui.GetWindowText
    def boom(hwnd):
        raise OSError()
    gui.GetWindowText = boom
    assert ww._is_dialog(104, 100) is False
    gui.GetWindowText = orig
    # 非会话 + 仅 hint 词（通用词）→ 不认（SEC-01 同源，防跨应用误判）
    _add_dialog(gui, 105, title="完成", cls="NotQtClass", owner=0)
    assert ww._is_dialog(105, 100) is False


def test_try_handle_alert_pid_filter_and_gates(fake_win, capsys):
    """PID 过滤 / 主窗口类 / 空标题 / 不可见 全部 continue；命中才消纳。"""
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    pid_map = {100: 10, 200: 20, 202: 20, 203: 20, 204: 20}   # 201 由 _add_dialog 改写为 77
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "visible": True}
    _add_dialog(gui, 200, title="提示", cls=QT_CLS, visible=True,
                children=[(210, "Button", "确定", 0)])
    # 201: pid 不在作用域；202: 主窗口类；203: 空标题；204: 不可见
    _add_dialog(gui, 201, title="提示", cls=QT_CLS, pid_map=pid_map, pid=77)
    _add_dialog(gui, 202, title="提示", cls=MAIN_CLS, pid_map=pid_map, pid=20)
    _add_dialog(gui, 203, title="   ", cls=QT_CLS, pid_map=pid_map, pid=20)
    _add_dialog(gui, 204, title="提示", cls=QT_CLS, visible=False, pid_map=pid_map, pid=20)
    # ⚠ 必须在 _add_dialog 全部改写完 pid_map 之后再并入 proc（update 是拷贝）
    proc.pid_map.update(pid_map)
    handled = ww._try_handle_wps_alert(100, pid_set={10, 20})
    assert handled is True, "200 应被消纳"
    assert any(h == 210 for h, *_ in gui.sent), "应点到「确定」按钮"
    assert len(ww.take_alert_log()) == 1, "消纳必须留痕且只留一条（其余被闸门拦下）"
    # 查询标题/类名抛异常的窗口 → continue 不炸。
    # ⚠ 这里**刻意没有断言**（原 `assert True  # 不抛即通过` 是恒真，§498 删）：
    #   · 「不抛」= 抛异常就是 pytest 的 ERROR，不需要断言；
    #   · 「不得误点」的**单点判据**在 `test_is_dialog_gates`：空标题 / 主窗口类 /
    #     不可见 / 取值异常四条闸门逐条断言，注入任何一条都会红；
    #   · 本用例这里再做「点没点」的断言是**纵深兜底**，单点注入红不了（`_is_dialog`
    #     还有一层 None 判断）—— 那种「打不坏的断言」正是本轮要清掉的形态，故不留。
    orig = gui.GetWindowText
    def boom(hwnd):
        if hwnd == 205:
            raise OSError()
        return orig(hwnd)
    gui.GetWindowText = boom
    _add_dialog(gui, 205, title="x", cls=QT_CLS, pid_map=pid_map, pid=20)
    ww._try_handle_wps_alert(100, pid_set={10, 20})


def test_try_handle_alert_degradation_chain(fake_win, capsys, monkeypatch):
    """四级降级：click→RETURN→SPACE→bottom→WM_CLOSE，逐级兜底。

    ⚠ 一律用 monkeypatch.setattr —— 本用例曾有直接赋值 + finally 只还原部分的
    写法，`_click_affirmative` 泄漏成恒 False，杀死其后所有用例的真实点击
    （顺序相关失败，单跑全绿——正是这类泄漏的隐蔽之处）。
    """
    gui = fake_win["gui"]
    _add_dialog(gui, 300, title="提示", cls=QT_CLS)
    # 全部失败 → WM_CLOSE
    monkeypatch.setattr(ww, "_click_affirmative", lambda h: False)
    monkeypatch.setattr(ww, "_send_keys_to_window", lambda h, k: False)
    monkeypatch.setattr(ww, "_click_bottom_center", lambda h: False)
    assert ww._try_handle_wps_alert(1, pid_set=None) is True
    assert gui.posted and gui.posted[0][1] == ww.win32con.WM_CLOSE, "四级全败必须落 WM_CLOSE"
    # click 成功即返回（不落 WM_CLOSE）
    gui.posted.clear()
    monkeypatch.setattr(ww, "_click_affirmative", lambda h: True)
    assert ww._try_handle_wps_alert(1, pid_set=None) is True
    assert gui.posted == []
    # RETURN 降级
    monkeypatch.setattr(ww, "_click_affirmative", lambda h: False)
    monkeypatch.setattr(ww, "_send_keys_to_window", lambda h, k: ("RETURN" in k))
    assert ww._try_handle_wps_alert(1, pid_set=None) is True
    # SPACE 降级
    monkeypatch.setattr(ww, "_send_keys_to_window", lambda h, k: ("SPACE" in k))
    assert ww._try_handle_wps_alert(1, pid_set=None) is True
    # bottom 降级
    monkeypatch.setattr(ww, "_send_keys_to_window", lambda h, k: False)
    monkeypatch.setattr(ww, "_click_bottom_center", lambda h: True)
    assert ww._try_handle_wps_alert(1, pid_set=None) is True


# ===========================================================================
# ④ 看门狗主循环 + 超时留痕（A3）
# ===========================================================================

def test_watcher_records_timeout_exit(fake_win, monkeypatch):
    """deadline 极小：立即超时退出且必须留痕；take_watchdog_exit 取走即清空。

    ⚠ 生产语义：deadline_seconds 为 None/0（falsy）= 回落模块默认（4h）——
    本用例必须传 0.001 这类**真值**才能触发超时路径，传 0 会变成 4 小时空转。
    """
    stop = threading.Event()
    ww._watcher(pid_set={1}, main_hwnd=0, stop_event=stop, deadline_seconds=0.001)
    rec = ww.take_watchdog_exit()
    assert rec.get("reason") == "deadline_exceeded", "超时必须留痕（A3 反静默）"
    assert "hint" in rec and "deadlineSeconds" in rec
    assert ww.take_watchdog_exit() == {}, "取走即清空；常态无退出记录为空 dict"


def test_watcher_loop_scans_and_consumes(fake_win, monkeypatch, capsys):
    """正常循环：扫描窗口 → 判定弹窗 → 消纳 → stop_event 收敛退出。"""
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "visible": True}
    _add_dialog(gui, 200, title="提示", cls=QT_CLS, visible=True,
                children=[(210, "Button", "确定", 0)], pid_map={200: 20}, pid=20)
    proc.pid_map.update({100: 10, 200: 20})
    # 第二轮即停：用计数桩替代 _try_handle_wps_alert 的循环驱动
    calls = {"n": 0}
    real_handle = ww._try_handle_wps_alert

    def counting(main_hwnd, pid_set=None):
        calls["n"] += 1
        if calls["n"] >= 2:
            stop.set()
        return real_handle(main_hwnd, pid_set)

    monkeypatch.setattr(ww, "_try_handle_wps_alert", counting)
    stop = threading.Event()
    ww._watcher(pid_set={10, 20}, main_hwnd=100, stop_event=stop, deadline_seconds=60)
    assert calls["n"] >= 2, "看门狗应持续轮询直到 stop_event"
    assert any(h == 210 for h, *_ in gui.sent), "看门狗应消纳弹窗（点确定）"
    recs = ww.take_alert_log()
    assert any(r["source"] == "watcher" for r in recs), \
        "watcher 内层扫描路径必须留痕 source=watcher（alert 来源来自 _try_handle 前置路径）"
    # 单轮内扫描异常不炸循环（GetWindowText 抛 → except → continue）
    def boom(hwnd):
        raise OSError()
    gui.GetWindowText = boom
    stop2 = threading.Event()
    n2 = {"n": 0}

    def counting2(main_hwnd, pid_set=None):
        n2["n"] += 1
        if n2["n"] >= 2:
            stop2.set()
    monkeypatch.setattr(ww, "_try_handle_wps_alert", counting2)
    ww._watcher(pid_set={1}, main_hwnd=0, stop_event=stop2, deadline_seconds=60)
    assert n2["n"] >= 2, "扫描异常必须吞掉并继续轮询"


# ===========================================================================
# ⑤ K10 PID 归属 / 标题匹配
# ===========================================================================

def test_pid_image_name_paths(fake_win, monkeypatch):
    """OpenProcess 全败 → None；查询映像名失败 → None；成功 → 小写基名。"""
    api = fake_win["api"]
    proc = fake_win["proc"]
    proc.image_raise = True
    api.open_process = lambda a, i, p: 4321
    assert ww._pid_image_name(123) is None, "查询失败必须返回 None（不许带猜测值）"
    proc.image_raise = False
    proc.image = r"C:\Program Files\Kingsoft\WPS Office\office6\et.exe"
    assert ww._pid_image_name(123) == "et.exe"
    # 两次调用各关一次句柄（前次查询失败路径 + 本次成功路径）
    assert api.closed == [4321, 4321], "句柄必须关闭"
    api.open_process = None      # OpenProcess 必抛
    assert ww._pid_image_name(123) is None
    assert ww._pid_image_name(0) is None or ww._pid_image_name(None) is None


def test_is_wps_pid_policy(fake_win):
    """取不到映像名 → 放行（漏收代价高于误收，K10 取向）；命中清单/基准 → True。"""
    fake_win["proc"].image_raise = True       # 查不到映像名
    fake_win["api"].open_process = lambda a, i, p: 4321   # 让查询能走到映像名一步
    assert ww._is_wps_pid(123) is True        # 查询失败 → 放行
    fake_win["proc"].image_raise = False
    fake_win["proc"].image = r"x:\other\notepad.exe"
    ref = "et.exe"
    assert ww._is_wps_pid(123, ref_image=ref) is False, "映像名不匹配基准也不在清单 → 非 WPS"
    fake_win["proc"].image = r"C:\\wps\\et.exe"
    assert ww._is_wps_pid(123, ref_image=ref) is True
    assert ww._is_wps_pid(123) is True        # 命中 WPS_IMAGE_NAMES
    fake_win["proc"].image = r"C:\\windows\\explorer.exe"
    assert ww._is_wps_pid(123) is False


def test_title_matches_workbook_gates(fake_win):
    """全名优先；短前缀被 MIN_TITLE_MATCH_LEN 闸门拦下；无命中 False。"""
    n = ww.MIN_TITLE_MATCH_LEN
    assert ww._title_matches_workbook("监测表.xlsx - WPS 表格", ["监测表.xlsx"]) is True
    short = "b.xls"
    assert len(os.path.splitext(short)[0]) < n
    assert ww._title_matches_workbook("aaaa.xlsx - WPS 表格", [short]) is False, \
        "短前缀不得参与匹配（K10 误收根源）"
    assert ww._title_matches_workbook("", ["a.xlsx"]) is False
    assert ww._title_matches_workbook("t - WPS 表格", [None, ""]) is False
    long_base = "b" * n
    assert ww._title_matches_workbook(long_base[:15] + " 后缀 - WPS 表格",
                                      [long_base + ".xlsx"]) is True


def test_get_wps_pids_collection(fake_win, capsys):
    """K10/K11：COM pid + 工作簿标题窗口 pid + WPS 主窗口外壳 pid 都收；
    标题匹配但**非 WPS 进程**的窗口被排除并留痕。"""
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    pid_map = {1: 10, 2: 20, 4: 40, 3: 777}
    proc.pid_map.update(pid_map)
    proc.image = r"C:\\wps\\et.exe"
    gui.windows[1] = {"title": "x", "cls": "Other"}                        # 无关窗口
    gui.windows[2] = {"title": "监测表.xlsx - WPS 表格", "cls": MAIN_CLS}   # 外壳主窗口
    gui.windows[3] = {"title": "监测表.xlsx - Excel", "cls": "Other"}       # 同名但非 WPS 进程
    gui.windows[4] = {"title": "监测表.xlsx - WPS 表格", "cls": MAIN_CLS}

    def _open(access, inherit, pid):
        return pid                    # 句柄 = pid，便于映像名按 pid 定制

    fake_win["api"].open_process = _open
    real_img = proc.GetModuleFileNameEx

    def img_by_handle(handle, module):
        if handle == 777:
            return r"C:\\windows\\explorer.exe"    # pid 777 是资源管理器
        return real_img(handle, module)

    proc.GetModuleFileNameEx = img_by_handle

    class _App:
        Hwnd = 1

    ww._UPGRADE_CHECK_DONE = False
    pids, main_hwnd = ww._get_wps_pids(_App(), [r"C:\\d\\监测表.xlsx"])
    ww._UPGRADE_CHECK_DONE = False
    assert 10 in pids, "COM 实例 pid 必收"
    assert 20 in pids and 40 in pids, "WPS 主窗口（外壳）pid 必收（K11）"
    assert 777 not in pids, "非 WPS 进程必须被 K10 排除"
    out = capsys.readouterr().out
    # §501：原来只查 "排除" 两个字 —— 实测命中的是**聚合文案**（「已按进程归属排除 1 个非 WPS 窗口」），
    # 而测试声称的「K10 逐进程留痕」在 `DEBUG_WATCHER` 闸门后面、默认根本不打印。⇒ 判据改为绑定**被排除进程的镜像名**：
    # 只有真的走到 K10 排除分支、并把它记进 `rejected`，这句才会出现。
    assert "explorer.exe" in out and "排除" in out, \
        "留痕必须点名被排除的进程镜像（否则与任何一句含『排除』的文案都可能撞车）"
    assert main_hwnd == 2, "main_hwnd 取首个标题匹配的可见窗口"
    # app.Hwnd 抛 → com_pid None，不炸
    class _BadApp:
        Hwnd = property(lambda self: (_ for _ in ()).throw(OSError()))
    pids2, main2 = ww._get_wps_pids(_BadApp(), [r"C:\\d\\监测表.xlsx"])
    ww._UPGRADE_CHECK_DONE = False
    # COM 句柄失败 ≠ 放弃：标题匹配的可见窗口仍可作 main（优雅降级，不整体崩）
    assert isinstance(pids2, set) and 20 in pids2 and main2 == 2, "COM 句柄失败必须优雅降级"


def test_dump_windows_snapshot(fake_win, capsys):
    gui = fake_win["gui"]
    gui.windows[1] = {"title": "输出为 PDF", "cls": QT_CLS, "visible": True}
    gui.windows[2] = {"title": "记事本", "cls": "Notepad", "visible": True}
    ww._dump_windows_snapshot("测试")
    out = capsys.readouterr().out
    assert "输出为 PDF" in out and "记事本" not in out, "快照只列相关窗口"
    assert "快照结束" in out


def test_enum_helpers_swallow_exceptions(fake_win):
    """枚举/查询异常必须吞掉（看门狗守护线程炸了等于没有）。"""
    gui = fake_win["gui"]
    gui.enum_raise = True
    assert ww._enum_top_windows({1}) == []
    assert ww._all_top_windows() == []
    def boom_child(hwnd, cb, ctx):
        raise OSError()
    gui.EnumChildWindows = boom_child
    gui.enum_raise = False
    gui.windows[1] = {"title": "x", "cls": "c"}
    assert ww._children(1) == []


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys
    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))


# ===========================================================================
# ⑥ 判据补齐（§467）：留痕限频 / 弹窗特征 / 看门狗闸门 / 诊断输出
#
# 这一批对应变异里"存活"的 26 个。它们的共同点：**只在异常组合或诊断路径上分叉**
# （差一秒的限频边界、非主窗口类的 PID、不可见窗口、前台标记），而常规用例恰好
# 走在"两边同值"的那一侧。
# ===========================================================================
def test_warn_throttled_first_message_and_exact_boundary(fake_win, monkeypatch):
    """限频日志：**首条必落盘**，且恰好到点时必须放行。

    ⚠ 判错后果：
      · `now - last < interval` 写成 `>` ⇒ 首条（last=0）被判"太早"⇒ **第一条告警
        永久丢失**，而它往往正是"EnumChildWindows 失败/确认控件查找落空"这种要命的；
      · 写成 `<=` ⇒ 恰好等于间隔时被抑制 ⇒ 分钟级的消息密度翻倍（热路径刷屏）。
    """
    logs: list[str] = []
    monkeypatch.setattr(ww, "_disk_log", logs.append)
    monkeypatch.setattr(ww, "_WARN_THROTTLE", {})
    clock = {"t": 1000.0}
    monkeypatch.setattr(ww.time, "time", lambda: clock["t"])

    ww._warn_throttled("k", "一")
    assert logs == ["一"], "首条必须落盘"
    clock["t"] = 1059.9
    ww._warn_throttled("k", "二")
    assert logs == ["一"], "间隔内必须抑制"
    clock["t"] = 1060.0
    ww._warn_throttled("k", "三")
    assert logs == ["一", "三"], "恰好到点必须放行（`<` 不是 `<=`）"


def test_record_alert_error_flag_and_error_alerts_scope(fake_win):
    """`is_error` 按标题关键字判定；`error_alerts(records)` 必须用**传入的**那份。

    ⚠ 判错后果：`k in title` 写成 `not in` ⇒ 正常"提示"被标成失败、「打开失败」被
      标成正常（告警方向完全反过来）；`title or ""` 写成 `and` ⇒ 标题恒为空、
      关键字永不命中 ⇒ **异常弹窗再也不会进告警**；`records is None` 写成 `is not None`
      ⇒ 传进来的列表被丢掉、改用全局缓冲 ⇒ 调用方拿到别人的记录。
    """
    ww._record_alert("打开失败", "Qt5QWindowIcon", "alert")
    ww._record_alert("提示", "Qt5QWindowIcon", "alert")
    recs = ww.take_alert_log()
    assert [r["is_error"] for r in recs] == [True, False], recs

    # ⚠ take_alert_log() 是"取走即清空"，所以要重新灌一遍再验 error_alerts
    ww._record_alert("打开失败", "Qt5QWindowIcon", "alert")
    ww._record_alert("提示", "Qt5QWindowIcon", "alert")
    assert [r["title"] for r in ww.error_alerts()] == ["打开失败"]
    assert ww.error_alerts([]) == [], "显式传入的 records 必须原样使用"


def test_has_button_accepts_any_button_class(fake_win):
    """有 `Button` 类子控件就算"有按钮" —— 哪怕它的文案不可确认。

    ⚠ `cls == "Button"` 写成 `!=` ⇒ 只剩"文案恰好是正向词"的控件能命中；
      而 `_click_affirmative` 的四级降级里，"有按钮但语义不明"要**告警并放弃**，
      不是"没有按钮"。判反会让看门狗对这类弹窗直接不处理，也不留"未找到正向按钮"
      的告警 ⇒ 弹窗残留却查不到原因。
    """
    gui = fake_win["gui"]
    _add_dialog(gui, 700, title="提示", cls=QT_CLS,
                children=[(710, "Button", "取消", 0)])
    assert ww._has_button(700) is True
    _add_dialog(gui, 701, title="提示", cls=QT_CLS,
                children=[(711, "Edit", "", 0)])
    assert ww._has_button(701) is False


def test_is_dialog_hint_needs_keyword_present(fake_win):
    """本会话窗口的"提示词"判据：标题**含**关键字才算 hint。

    ⚠ `k in lower_title` 写成 `not in` ⇒ 任何**不含**提示词的本会话窗口都被判成弹窗
      ⇒ 看门狗会去点用户正常文档窗口里的按钮（P0-C 要消灭的误操作）。
    """
    gui = fake_win["gui"]
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "visible": True, "owner": 0}
    gui.windows[720] = {"title": "ABC123", "cls": "Other", "visible": True, "owner": 100}
    assert ww._is_dialog(720, 100) is False, "无提示词、非 Qt 类的本会话窗口不是弹窗"


def test_owner_chain_stops_at_missing_owner(fake_win):
    """owner 为 0（没有属主）时链必须**立即停止**，不能把 0 当成一节。

    ⚠ `not owner or owner == cur` 写成 `and` ⇒ owner=0 时继续上溯，把 0 收进链里。
      链里多一个"假节点"会让 `_owned_by_other_wps_main` 去查 hwnd=0 的类名，
      更糟的是掩盖"这条链其实断了"这一事实（归属判定从此基于错误前提）。
    """
    gui = fake_win["gui"]
    gui.windows[500] = {"title": "x", "cls": "Other", "owner": 0}
    assert ww._owner_chain(500) == []


def test_watcher_skips_buttoned_non_dialog(fake_win, monkeypatch):
    """看门狗只点"有按钮**且**像弹窗"的窗口，两者缺一即跳过。

    ⚠ `if not has_btn or not likely` 写成 `and` ⇒ 只要**满足其中一个**就会去点：
      本用例的窗口有按钮但不是弹窗 ⇒ 被点。这正是 2026-09 那轮"单轮 E2E 触发
      234 次无效点击、日志刷屏、误操作 WPS 界面元素"的形态。
    """
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    gui.windows[100] = {"title": "main", "cls": MAIN_CLS, "visible": True, "owner": 0}
    _add_dialog(gui, 800, title="ABC123", cls="Other", visible=True, owner=0,
                children=[(810, "Button", "确定", 0)], pid_map={800: 20}, pid=20)
    proc.pid_map.update({100: 10, 800: 20})

    clicks: list = []
    monkeypatch.setattr(ww, "_click_affirmative", lambda h: clicks.append(h) or True)
    scans = {"n": 0}

    def counting(main_hwnd, pid_set=None):
        scans["n"] += 1
        if scans["n"] >= 2:
            stop.set()
        return False

    stop = threading.Event()
    monkeypatch.setattr(ww, "_try_handle_wps_alert", counting)
    ww._watcher(pid_set={10, 20}, main_hwnd=100, stop_event=stop, deadline_seconds=60)
    assert clicks == [], "有按钮但不是弹窗 ⇒ 绝不点击"


def test_estimate_round_seconds_separates_dialog_pdf():
    """PDF 走窗口对话（dialog）与走 COM 的耗时估计必须分开。

    ⚠ `str(pdf_mode or "com").strip().lower() == "dialog"` 两处写反（`or`→`and`
      或 `==`→`!=`）⇒ 两种模式估成同一个值：要么把 dialog 的 19.8s/份当 com 的
      1.3s/份（**大幅低估**，看门狗/进度条全部算错），要么反过来。
    """
    d = ww.estimate_round_seconds("dialog")
    c = ww.estimate_round_seconds("com")
    assert d > c, "dialog 模式（抢前台 + UIA 点击）必须比 com 模式慢（dialog=%.1f com=%.1f）" % (d, c)


def test_title_match_rejects_short_base_that_happens_to_be_substring(fake_win):
    """短文件名（去扩展名后不足闸门长度）**即便恰好是标题子串**也不得参与匹配。

    ⚠ `len(base) >= MIN_TITLE_MATCH_LEN and base[:15] in title`：
      `and` 写成 `or` ⇒ 长度闸门失效，`a.xlsx` 的 `a` 命中任何含 a 的窗口；
      `>=` 写成 `<` ⇒ 只有**过短**的名字才走子串匹配（同样失效）。
      两者都会让看门狗把**别的进程/别的文档**的窗口当成目标工作簿
      （K10 记录的"误收 + 误点"根源）。
    """
    assert ww._title_matches_workbook("abc 表 - WPS 表格", ["a.xlsx"]) is False
    assert ww._title_matches_workbook("aaa - WPS 表格", ["a.xlsx"]) is False


def test_get_wps_pids_scopes_shell_pids_to_wps_main_windows(fake_win, monkeypatch, capsys):
    """外壳进程只收"拥有 **WPS 主窗口类** 且确实是 WPS 映像"的那些。

    ⚠ 两处判据的作用：`cls in WPS_MAIN_WINDOW_CLASSES` 写反 ⇒ 任意窗口的进程都进
      作用域（等于取消白名单）；`spid and _is_wps_pid(...)` 的 `and` 写成 `or`
      ⇒ 只要拿到 pid 就收（不看映像名）⇒ 看门狗会去点**资源管理器/其它应用**的窗口。
    """
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    proc.image = r"C:/wps/et.exe"
    proc.pid_map.update({1: 10, 2: 20, 5: 888, 6: 60})
    fake_win["api"].open_process = lambda access, inherit, pid: pid
    real_img = proc.GetModuleFileNameEx

    def img_by_handle(handle, module):
        if handle == 888:
            return r"C:/windows/explorer.exe"
        return real_img(handle, module)

    proc.GetModuleFileNameEx = img_by_handle
    gui.windows[1] = {"title": "x", "cls": "Other"}                       # COM 实例窗口
    gui.windows[2] = {"title": "监测表.xlsx - WPS 表格", "cls": MAIN_CLS}  # 外壳主窗口
    gui.windows[5] = {"title": "某目录", "cls": MAIN_CLS}                  # 主窗口类但非 WPS 进程
    gui.windows[6] = {"title": "无关 WPS 窗口", "cls": "Other"}            # WPS 进程但非主窗口

    class _App:
        Hwnd = 1

    monkeypatch.setattr(ww, "_UPGRADE_CHECK_DONE", False)
    pids, _main = ww._get_wps_pids(_App(), [r"C:/d/监测表.xlsx"])
    assert 20 in pids, "拥有 WPS 主窗口的外壳进程必须收（K11）"
    assert 888 not in pids, "主窗口类但不是 WPS 映像 ⇒ 绝不进作用域"
    assert 60 not in pids, "WPS 进程但非主窗口、标题也不匹配 ⇒ 不进作用域"
    capsys.readouterr()


def test_get_wps_pids_rejected_keeps_image_name(fake_win, monkeypatch, capsys):
    """排除非 WPS 窗口时，留痕里必须写出**真实映像名**（不是统一的占位符）。

    ⚠ `_pid_image_name(pid) or "<unknown>"` 的 `or` 写成 `and` ⇒ 拿得到名字时反而
      写成 `<unknown>`、拿不到时是空串 ⇒ 排障时"到底排除了谁"完全看不出。
    """
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    proc.image = r"C:/wps/et.exe"
    proc.pid_map.update({1: 10, 3: 777})
    fake_win["api"].open_process = lambda access, inherit, pid: pid
    real_img = proc.GetModuleFileNameEx
    proc.GetModuleFileNameEx = lambda h, m: (r"C:/windows/explorer.exe" if h == 777 else real_img(h, m))
    gui.windows[1] = {"title": "x", "cls": "Other"}
    gui.windows[3] = {"title": "监测表.xlsx - Excel", "cls": "Other"}

    class _App:
        Hwnd = 1

    monkeypatch.setattr(ww, "_UPGRADE_CHECK_DONE", False)
    pids, _main = ww._get_wps_pids(_App(), [r"C:/d/监测表.xlsx"])
    out = capsys.readouterr().out
    assert 777 not in pids
    assert "explorer.exe" in out, "排障输出必须写出真实映像名（实际：%r）" % out


def test_dump_snapshot_requires_visible_and_titled(fake_win, capsys):
    """快照只收**可见且非空标题**的窗口（不可见的同名窗口不能进结论）。

    ⚠ `if vis and title` 写成 `or` ⇒ 不可见窗口也被列进"当前可见窗口"，把
      "没找到导出对话框"的诊断指向错误方向。
    """
    gui = fake_win["gui"]
    gui.windows[1] = {"title": "输出为 PDF", "cls": QT_CLS, "visible": True}
    gui.windows[2] = {"title": "隐藏的 PDF 窗口", "cls": QT_CLS, "visible": False}
    ww._dump_windows_snapshot("可见性")
    out = capsys.readouterr().out
    assert "隐藏的 PDF 窗口" not in out


def test_dump_snapshot_marks_exactly_the_foreground_hit(fake_win, capsys):
    """前台标记只能打在**真正的前台窗口**那一条上。

    ⚠ `fg_title is None` 写成 `is not None` ⇒ 取到前台标题后立刻被清空
      ⇒ 所有条目都不带 `<前台>`（诊断信息丢一半）；`t == fg_title` 写成 `!=`
      ⇒ 反过来给**每一个**非前台条目都打标记（更误导）。
    """
    gui = fake_win["gui"]
    gui.windows[1] = {"title": "输出为 PDF", "cls": QT_CLS, "visible": True}
    gui.windows[2] = {"title": "导出完成", "cls": QT_CLS, "visible": True}
    gui.GetForegroundWindow = lambda: 1
    ww._dump_windows_snapshot("前台")
    out = capsys.readouterr().out
    assert out.count("<前台>") == 1, out
    marked = [ln for ln in out.splitlines() if "<前台>" in ln]
    assert "输出为 PDF" in marked[0], out


def test_upgrade_check_runs_once_per_process(fake_win, monkeypatch):
    """升级自检**每进程只跑一次**（ADR-4 的"版本漂移能被看见"靠它）。

    ⚠ `if not _UPGRADE_CHECK_DONE:` 去掉 `not` ⇒ 条件是"已经跑过"，于是自检**永远
      不跑** ⇒ WPS 升级后窗口类名/按钮词失配时，没有任何一处提示版本漂移，
      表现成"WPS 没有弹窗"（静默漏点，正是 ADR-4 要根治的形态）。
    """
    calls: list = []
    monkeypatch.setattr(ww, "check_upgrade_warning", lambda: calls.append(1))
    monkeypatch.setattr(ww, "_UPGRADE_CHECK_DONE", False)
    gui = fake_win["gui"]
    proc = fake_win["proc"]
    fake_win["api"].open_process = lambda access, inherit, pid: pid
    gui.windows[1] = {"title": "x", "cls": "Other"}
    proc.pid_map.update({1: 10})

    class _App:
        Hwnd = 1

    ww._get_wps_pids(_App(), [])
    ww._get_wps_pids(_App(), [])
    assert len(calls) == 1, "自检必须跑且只跑一次（实际 %d 次）" % len(calls)


def test_watcher_deadline_is_strictly_exclusive(fake_win, monkeypatch):
    """恰好等于 deadline 时**不算超时**（判据是 `>` 不是 `>=`）。

    ⚠ `>` 写成 `>=` ⇒ 时钟正好落在 deadline 那一刻就立刻记录"超时退出"，**一次扫描
      都不做**。生产里 deadline 是软上限（4h），提前一瞬间退出无实质危害，但它会让
      "看门狗退出原因"多出一类边界噪声；更要紧的是这条判据的语义是"**超过**才算"，
      写反之后若有人据此调小 deadline（如 0.001 级联调用），行为会整体前移一格。
    """
    state = {"n": 0}

    def fake_time():
        state["n"] += 1
        return 500.0 if state["n"] == 1 else 560.0   # start=500，之后恒为 start+60

    monkeypatch.setattr(ww.time, "time", fake_time)
    stop = threading.Event()
    scans = {"n": 0}

    def counting(main_hwnd, pid_set=None):
        scans["n"] += 1
        stop.set()
        return False

    monkeypatch.setattr(ww, "_try_handle_wps_alert", counting)
    monkeypatch.setattr(ww, "_ssleep", lambda s: None)
    ww._watcher(pid_set=set(), main_hwnd=0, stop_event=stop, deadline_seconds=60)
    assert scans["n"] >= 1, "恰好到点必须仍扫一轮（`>` 不是 `>=`）"
    assert ww.take_watchdog_exit() == {}, "恰好到点不算超时"


def test_affirmative_set_premise_no_lowercase_only_entry():
    """前提守卫：`AFFIRMATIVE_NOAMP` 不得出现**只有小写形态**的条目。

    为什么这条单独存在：变异基线里 `_click_affirmative` 最后那圈"正向按钮"循环
    被判为**结构上不可达**（`tt = text.lower()` 只在集合含小写条目时才可能与
    `_find_affirmative_controls` 分叉），因此那处的 `or→and` 记的是"等价复核"而
    不是判据。这个结论**依赖词表形状**，而词表来自 ADR-4 的外置清单
    （`wps_registry._WPS_FEATURES`）—— 改清单不会改变 `wps_window.py` 的哈希，
    基线的指纹因此**不会**提醒你复核失效。

    ⇒ 把前提本身钉成断言：一旦有人加入 `"ok"` 这类小写条目，这条先红，
      提示"该循环已可达，去重跑变异并补判据"，而不是让一句等价复核悄悄变旧。
    """
    ascii_entries = {t for t in ww.AFFIRMATIVE_NOAMP if t.isascii()}
    lowercase_only = {t for t in ascii_entries if t == t.lower() and t.upper() not in ww.AFFIRMATIVE_NOAMP}
    assert not lowercase_only, (
        "出现只有小写形态的正向词 %r ⇒ `_click_affirmative` 的\"正向按钮\"循环变成可达，"
        "必须重跑 wps_window 变异并补判据（见 docs/开发日志.md §467）" % (lowercase_only,))
