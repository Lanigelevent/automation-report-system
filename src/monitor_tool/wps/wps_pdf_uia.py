# -*- coding: utf-8 -*-
"""WPS PDF 导出的窗口/UIA 交互层（自 wps_pdf.py 抽出）"""
from __future__ import annotations

import contextlib
import time

from monitor_tool.utils.applog import app_logger
from monitor_tool.wps.wps_window import _belongs_to_session, _warn_throttled


def _wp():
    """惰性取 wps_pdf 模块（ADR-3-lazy：测试按模块属性 patch，需动态解析）。"""
    from monitor_tool.wps import wps_pdf  # ADR-3-lazy: 测试 patch 面在 wps_pdf 命名空间
    return wps_pdf


def _ensure_uia():
    """惰性导入并探活 uiautomation；native DLL 不可用（缺失/加载失败）时返回 None。

    uiautomation 是纯 Python 包，``import`` 成功 ≠ 其 native DLL
    （``UIAutomationClient_VC140_*.dll``）可用——该 DLL 在首次真实 UIA 操作
    （如 ``GetRootControl``）时才由 ``ctypes.cdll`` 加载，缺失即抛 OSError。
    本机/打包环境若缺该 DLL，dialog PDF 导出会在首次 UIA 调用处崩栈；
    故此处额外做一次轻量探活并缓存，使 DLL 缺失时也能像文档所述「回退 Win32
    文本匹配」，而非运行期抛未捕获异常。探活失败一律按不可用处理（宁可降级也不崩）。
    """
    try:
        import uiautomation as auto
    except Exception:
        _wp()._UIA_PROBE = False
        return None
    if _wp()._UIA_PROBE is not None:
        return auto if _wp()._UIA_PROBE else None
    try:
        # 触发 native DLL 加载（GetRootControl 内部 ctypes.cdll.UIAutomationClient_*）
        auto.SetGlobalSearchTimeout(1)
        auto.GetRootControl()
        _wp()._UIA_PROBE = True
    except Exception:
        _wp()._UIA_PROBE = False
        return None
    return auto


def _hwnd_pid(hwnd):
    """取窗口所属进程 pid；失败返回 None。"""
    if _wp().win32process is None:
        return None
    try:
        _, pid = _wp().win32process.GetWindowThreadProcessId(hwnd)
        return pid
    except Exception:
        return None


def _hwnd_in_scope(hwnd, pid_set=None, main_hwnd=None):
    """该窗口是否落在「允许操作」的作用域内（进程集合 / 本会话 owner 链）。

    【2026-09-05 P0 根治】此前本文件的窗口查找/关闭**完全不做进程归属校验**：
    只要标题命中关键字就点确定、发回车，而 _wp().COMPLETION_DIALOG_TITLES 是
    「完成 / 成功 / done / success」这类**通用词**；叠加 `_wp()._find_dialog_hwnd_by_title`
    原来「前台窗口优先」的选取规则，实证可把用户正在操作的**其它应用**窗口
    （如标题含「支付成功」的窗口）当成 WPS 弹窗抢焦点并回车关闭 —— 属跨应用误操作。

    修法：调用方显式给出 WPS 进程集合（看门狗/COM 重试路径天然持有 pid_set）时，
    窗口 pid 必须落在集合内；或该窗口沿 owner 链归属本会话主窗口。
    未给出作用域的旧调用/降级路径保持原行为（不因此变窄而漏收真正的导出对话框）。
    """
    if not pid_set and not main_hwnd:
        return True
    pid = _wp()._hwnd_pid(hwnd)
    if pid is not None and pid_set and pid in pid_set:
        return True
    if main_hwnd:
        try:
            return bool(_belongs_to_session(hwnd, main_hwnd))
        except Exception:
            return False
    return False


def _find_dialog_hwnd_by_title(keywords, pid_set=None, main_hwnd=None):
    """Win32 枚举所有顶层窗口，返回标题命中 keywords 的可见窗口 hwnd；找不到返回 None。
    导出对话框是『被 WPS 主窗口拥有的顶层窗口』，EnumWindows 能枚举到而 UIA 顶层扫描可能漏。

    ``pid_set`` / ``main_hwnd`` 用于把搜索限定在本次会话的 WPS 进程内（见
    :func:`_wp()._hwnd_in_scope`），避免命中其它应用的同名/近名窗口。"""
    found = []
    def _cb(hwnd, _):
        title = None
        with contextlib.suppress(OSError):
            title = _wp().win32gui.GetWindowText(hwnd)
        if not title:
            return True
        if any(k.lower() in title.lower() for k in keywords):
            # B 类：可见性/会话归属查询失败 → 该候选不采纳（宁可不收，也不跨应用误关）。
            # 失败只影响这一个候选窗口，剩余候选与后续 Win32 兜底路径照常，结论仍诚实。
            with contextlib.suppress(OSError):
                if _wp().win32gui.IsWindowVisible(hwnd) and _wp()._hwnd_in_scope(hwnd, pid_set, main_hwnd):
                    found.append(hwnd)
        return True
    # A 类：EnumWindows 调用失败 ⇒ found 恒空，与「本机没有该对话框」不可区分。
    # 调用方会据此重试/抛「未能打开/识别导出对话框」，并在抛错前打窗口快照 ——
    # 若不指出「这次是枚举失败」，排障会被引到 WPS 身上而非 Win32 侧。
    # 本函数在导出期 0.3~0.5s 的轮询里被反复调用 ⇒ 限频落盘。
    try:
        _wp().win32gui.EnumWindows(_cb, None)
    except Exception as exc:
        _warn_throttled(
            "pdf_enum",
            f"! [pdf] 按标题枚举顶层窗口失败（找不到导出对话框的结论不可信）：{exc!r}\n")
    if not found:
        return None
    # 【2026-09-05 P0】前台优先只在候选**已通过作用域过滤**后才有意义
    # （found 里的每一项都已校验过 pid/会话归属），不再无脑优先用户当前窗口。
    fg = None
    with contextlib.suppress(OSError):
        fg = _wp().win32gui.GetForegroundWindow()
    if fg in found:
        return fg
    best, best_area = None, -1
    for h in found:
        # B 类：取不到矩形的候选按面积 0 参与排序（排最后），不丢弃 ——
        # 丢弃会让"唯一可识别"的目标对话框凭空消失，故用 0 而非跳过。
        with contextlib.suppress(OSError):
            l, t, r, b = _wp().win32gui.GetWindowRect(h)
            area = (r - l) * (b - t)
            if area > best_area:
                best_area, best = area, h
    return best


def _find_wps_export_dlg_uia():
    """查找 WPS「输出为PDF」对话框，返回 UIA 控件或 Win32 hwnd(int)；找不到返回 None。"""
    auto = _wp()._ensure_uia()
    hwnd = _wp()._find_dialog_hwnd_by_title(_wp().EXPORT_DIALOG_TITLES)
    if hwnd is not None and auto is not None:
        # B 类：UIA 取控件失败 → 退到裸 hwnd（Win32 路径），这正是本函数文档承诺的
        # 「uiautomation 不可用时回退 Win32」的降级形态；返回值对两种形态都诚实。
        with contextlib.suppress(Exception):
            ctrl = auto.ControlFromHandle(hwnd)
            if ctrl is not None:
                return ctrl
    if hwnd is not None:
        return hwnd
    if auto is not None:
        auto.SetGlobalSearchTimeout(1)
        try:
            tops = auto.GetRootControl().GetChildren()
        except Exception:
            return None
        for w in tops:
            # B 类：单个顶层控件在扫描瞬间失效（Name/ControlType 抛错）→ 跳过它，
            # 其余顶层控件继续扫；扫完没有就返回 None，上层会走 Win32 兜底/抛错。
            name, ctype = "", None
            with contextlib.suppress(Exception):
                name = (w.Name or "")
                ctype = w.ControlType
            if ctype != auto.ControlType.WindowControl:
                continue
            if any(k in name.lower() for k in _wp().EXPORT_DIALOG_TITLES):
                return w
    return None


def _walk_find_button(ctrl, names, depth=0, max_depth=20):
    """在控件树中递归查找名字精确匹配 names 之一、且控件类型不限的按钮（Qt 自绘按钮
    未必暴露为标准 ButtonControl，实测常为 TextControl/PaneControl）。"""
    auto = _wp()._ensure_uia()
    if auto is None or depth > max_depth:
        return None
    try:
        cname = (ctrl.Name or "")
        offscreen = getattr(ctrl, "IsOffscreen", False)
    except Exception:
        return None
    if offscreen:
        return None
    # 【2026-09-05 P1-6】"输出" / 6 原为内联魔数，现取自 wps_registry 的 PDF profile
    # （_wp().EXPORT_BTN_SUFFIX / _wp().EXPORT_BTN_MAXLEN），随 WPS 版本一同登记演进。
    name_match = (cname in names) or (
        isinstance(cname, str)
        and cname.endswith(_wp().EXPORT_BTN_SUFFIX) and len(cname) <= _wp().EXPORT_BTN_MAXLEN
    )
    if name_match:
        return ctrl
    try:
        children = ctrl.GetChildren()
    except Exception:
        return None
    for c in children:
        r = _wp()._walk_find_button(c, names, depth + 1, max_depth)
        if r is not None:
            return r
    return None


def _win_click(x, y):
    """Win32 在屏幕坐标 (x, y) 处执行“移动光标 + 左键单击”。"""
    try:
        _wp().win32api.SetCursorPos((x, y))
        _wp().win32api.mouse_event(_wp().win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        _wp()._ssleep(0.03)
        _wp().win32api.mouse_event(_wp().win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return True
    except Exception:
        return False


def _safe_auto_click(auto, x, y):
    try:
        auto.Click(x, y)
        return True
    except Exception:
        return False


def _try_click(ctrl, auto):
    """对 UIA 控件尝试点击：先 UIA.Click()，失败再用自身矩形中心点击。成功返回 True。"""
    # B 类：UIA 自点失败 → 按自身矩形中心降级点击，这正是本函数的既定两级策略；
    # 两级都失败返回 False，由调用方如实判定「没点上」。
    with contextlib.suppress(Exception):
        ctrl.Click()
        return True
    with contextlib.suppress(Exception):
        rect = ctrl.BoundingRectangle
        cx = (rect.left + rect.right) // 2
        cy = (rect.top + rect.bottom) // 2
        if auto is not None and _wp()._safe_auto_click(auto, cx, cy):
            return True
        return _wp()._win_click(cx, cy)
    return False


def _click_export_button_fallback(hwnd, auto):
    """UIA 按名定位按钮失败时的兜底：几何（右下按钮）/键盘 Enter/坐标。

    【2026-10-16 S110 清理】三级兜底是**串行降级链**：任一级失败即进入下一级，
    全部失败返回 False —— 调用方 `_wp()._click_export_button_via_uia` 把它如实上抛，
    最终由 export_pdf_via_wps_ui 抛「未能定位到开始输出按钮」。故各级失败都是
    B 类（主结果始终诚实上报），无需逐级落盘。
    """
    if auto is not None:
        # B 类：几何兜底整块失败（取不到控件/遍历中途抛错）→ 进入键盘兜底。
        with contextlib.suppress(Exception):
            ctrl = auto.ControlFromHandle(hwnd)
            if ctrl is not None:
                # B 类：取不到对话框矩形 → dr/db 置 0，几何筛选退化为「右下区域」，
                # 仍是合法的降级（宁可多筛几个候选，也不放弃这一级）。
                dr = db = 0
                with contextlib.suppress(Exception):
                    _, _, dr, db = _wp().win32gui.GetWindowRect(hwnd)
                cand = []
                def _geo(w, depth):
                    """递归扫描 UIA 控件树，收集候选「确定 / 保存」按钮的几何信息。

                    筛选：可见、尺寸落在 40–320 × 20–80 像素、右下角不越出对话框矩形
                    （``dr`` / ``db`` 为对话框右 / 下边界）。候选按 ``right + bottom``
                    排序后取**最大值**（最靠右下）—— 中文对话框的主按钮惯例在右下角，
                    这比按控件名匹配更能扛住 WPS 改版改文案。

                    深度上限 18：控件树异常展开时兜住递归。
                    这是键盘兜底失败后的最后一级，扫不到就退回坐标点击。
                    """
                    if depth > 18:
                        return
                    # B 类：单个控件的属性读取失败（Qt 重建控件树）→ 剪掉该子树，
                    # 其余分支照常扫；扫不到候选也只是少一级兜底。
                    nm, off, r, ww, hh = "", False, None, 0, 0
                    with contextlib.suppress(Exception):
                        nm = (w.Name or "")
                        off = getattr(w, "IsOffscreen", False)
                        r = w.BoundingRectangle
                        ww = getattr(r, "width", 0)
                        hh = getattr(r, "height", 0)
                    if r is None:
                        return
                    if ((not off) and 40 <= ww <= 320 and 20 <= hh <= 80
                            and r.right <= dr + 5 and r.bottom <= db + 5):
                        cand.append((r.right + r.bottom, r, nm))
                    with contextlib.suppress(Exception):
                        for c in w.GetChildren():
                            _geo(c, depth + 1)
                _geo(ctrl, 0)
                if cand:
                    cand.sort()
                    r = cand[-1][1]
                    cx = (r.left + r.right) // 2
                    cy = (r.top + r.bottom) // 2
                    if _wp()._win_click(cx, cy) or _wp()._safe_auto_click(auto, cx, cy):
                        app_logger.info(f"已通过几何兜底（右下按钮，控件名={cand[-1][2]!r}）点击导出按钮。")
                        return True
    # B 类：键盘兜底失败 → 进入坐标兜底。
    with contextlib.suppress(Exception):
        _wp()._bring_to_front(hwnd)
        _wp()._ssleep(0.2)
        _wp().win32api.keybd_event(0x0D, 0, 0, 0)
        _wp()._ssleep(0.05)
        _wp().win32api.keybd_event(0x0D, 0, _wp().win32con.KEYEVENTF_KEYUP, 0)
        app_logger.info("已通过键盘（Enter）触发导出按钮。")
        return True
    # B 类：坐标兜底失败 → 返回 False（全部兜底均未成功，如实上抛）。
    with contextlib.suppress(Exception):
        left, top, right, bottom = _wp().win32gui.GetWindowRect(hwnd)
        cx = int(left + (right - left) * 0.86)
        cy = int(top + (bottom - top) * 0.92)
        _wp()._bring_to_front(hwnd)
        _wp()._ssleep(0.2)
        if _wp()._safe_auto_click(auto, cx, cy) or _wp()._win_click(cx, cy):
            app_logger.info("已通过坐标兜底（对话框右下）点击导出按钮。")
            return True
    return False


def _click_export_button_via_uia(dlg, timeout=_wp().EXPORT_BTN_TIMEOUT):
    """在「输出为PDF」对话框中精准点击“开始输出/确认输出”按钮（位置取自按钮自身矩形）。"""
    auto = _wp()._ensure_uia()
    if dlg is None:
        return False
    if isinstance(dlg, int):
        hwnd = dlg
        if auto is not None:
            # B 类：取不到 UIA 控件 → dlg 仍是 int，直接走 Win32 兜底（既定降级路径）。
            with contextlib.suppress(Exception):
                ctrl = auto.ControlFromHandle(hwnd)
                if ctrl is not None:
                    dlg = ctrl
        if isinstance(dlg, int):
            return _wp()._click_export_button_fallback(hwnd, auto)
    if auto is not None:
        auto.SetGlobalSearchTimeout(0.3)
    deadline = time.time() + timeout
    waited_once = False
    while time.time() < deadline:
        cur = dlg
        h = None
        with contextlib.suppress(Exception):
            h = getattr(dlg, "NativeWindowHandle", None)
        if h and auto is not None:
            # B 类【热路径】：每 0.15s 一次「刷新控件句柄」的尽力尝试，失败就沿用
            # 上一轮的 cur 继续找按钮 —— 轮询本身有超时兜底，不必逐次落盘。
            with contextlib.suppress(Exception):
                fresh = auto.ControlFromHandle(h)
                if fresh is not None:
                    cur = fresh
        btn = None
        btn_via = None
        # 以下三段按控件类型依次探测按钮名。Exists(0.1) 抛错 = 「该类型下没有这个
        # 名字的按钮」，正是本循环的正常否定结果（Qt 控件树随时在重建）⇒ B 类。
        # 热路径（0.15s/轮 × 6 个名字），不落盘。
        for probe in ("TextControl", "ButtonControl", "PaneControl"):
            if btn is not None:
                break
            for name in _wp().GENERATE_BUTTON_NAMES:
                found = None
                with contextlib.suppress(Exception):
                    c = getattr(cur, probe)(Name=name)
                    if c.Exists(0.1):
                        found = c
                if found is not None:
                    btn, btn_via = found, probe
                    break
        if btn is None:
            btn = _wp()._walk_find_button(cur, _wp().GENERATE_BUTTON_NAMES)
            if btn is not None:
                btn_via = "递归"
        if btn is not None:
            if _wp()._try_click(btn, auto):
                app_logger.info(f"已通过 UIA（{btn_via}）点击导出按钮。")
                return True
            return False
        if not waited_once:
            app_logger.info("对话框已打开，等待内部「开始输出」按钮就绪（Qt 加载中）...")
            waited_once = True
        _wp()._ssleep(0.15)
    app_logger.info("UIA 按名查找按钮超时，启用兜底方案...")
    try:
        hwnd2 = getattr(dlg, "NativeWindowHandle", None)
    except Exception:
        hwnd2 = None
    # bool() 包装：保持原本"只返回 True/False"的严格语义（兜底函数可能返回其它真值）
    return bool(isinstance(hwnd2, int) and hwnd2 and _wp()._click_export_button_fallback(hwnd2, auto))
