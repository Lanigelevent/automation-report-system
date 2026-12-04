"""WPS PDF 导出子系统（从 monitor_tool.wps.wps_automation 拆分出的子模块）。

关键约束：直接调用 COM 的 ExportAsFixedFormat 无法保留 WPS「输出为PDF」对话框自带的
“自动纵横向”等版式选项，会导致 PDF 排版不正确。因此沿用早期单文件脚本（已删除）的方案：
打开 WPS 原生「输出为PDF」对话框，用 UI Automation（uiautomation）精准点击
“开始输出/确认输出”按钮，复用 WPS 原生导出引擎；“自动纵横向”沿用对话框默认勾选。
仅当目标工作簿已在“同一 WPS 实例、已被激活”的状态下调用才有效（与数据联动刷新同源）。
uiautomation 为可选依赖：缺失时 _ensure_uia() 返回 None，点击环节回退到 Win32 文本匹配。

提供两条等价入口：
  * export_pdf_via_wps_ui —— 打开原生对话框 + UIA 精准点击（允许调整页面选项/自动纵横向）；
  * export_pdf_via_com    —— COM 直出（无弹窗、无需焦点，复用同一 WPS 渲染引擎）；
两者签名完全一致，可在 run_core 中原地替换。
实现下沉自原 monitor_tool/wps_automation.py；聚合层 monitor_tool.wps.wps_automation 继续 re-export 全部符号。

【2026-09-05 架构债 P1-6】PDF 导出特征（对话框标题关键字 / 按钮名 / 三处超时 /
按钮兜底后缀规则）已外置到 monitor_tool.wps.wps_registry 的 **PDF_PROFILES**
（版本化 profile，与窗口特征 KNOWN_PROFILES 平行的第二份清单）。本文件只做
模块级绑定，新增 WPS 版本适配 = 在 registry 追加一条纯数据 profile，不改本文件。
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import time

# 2026-10-16 S110/S112 清理：唯一落盘口。本文件原有的「留痕」全是 print，而打包 exe
# 里 stdout/stderr 均被重定向到 os.devnull —— print 在交付形态下**不可达**，不是日志
# 通道。凡「吞掉异常会让用户以为导出成功/看门狗在工作」的路径，一律改走 _disk_log。
from monitor_tool.utils import perf_switches
from monitor_tool.utils.log import _disk_log

# 【2026-09-06 P2-8】执行期等待缩放：run_core 按 RunConfig.sleep_scale 设置本值
# （0.3=加速已验证等价，1.0=默认），本模块全部等待随之缩放——旧实现仅 run_core
# 侧的 18 处 sleep 接了系数，wps 层等待不随"加速模式"缩放（审查 P2-21）。
# 执行期等待单源（2026-10-07 审查 M3 收口）：缩放系数与实现统一在
# utils.timing，本模块不再各持一份 _SLEEP_SCALE（旧形态靠 run_core 用
# setattr 逐模块下发，是「模块属性作隐藏传参通道」）。
from monitor_tool.utils.timing import scaled_sleep as _ssleep

try:
    import win32api
    import win32con
    import win32gui
    import win32process
except Exception:
    win32gui = win32con = win32api = win32process = None

# 窗口枚举/控件点击基础设施来自 wps_window（避免重复实现 Win32 交互）。
# COM 安全包装来自 wps_com（export_pdf_via_com 复用其重试/清弹窗逻辑 + 渲染常量）。
from .wps_com import XL_QUALITY_STANDARD, XL_TYPE_PDF, _safe_com_op

# 【2026-09-05 架构债 P1-6 / ADR-4 补齐】PDF 导出特征的单源是 wps_registry 的
# 版本化 profile（PDF_PROFILES），与窗口特征（wps_window ← KNOWN_PROFILES）同款。
# 此前本文件**完全不 import wps_registry**，6 个导出特征常量硬编码于此 →
# WPS 版本漂移时无处登记、无升级自检，ADR-4 只覆盖了一半。
# wps_registry 是零依赖叶子（与 wps_window 同层），本导入不引入新方向、不成环。
from .wps_registry import DEFAULT_PDF_PROFILE, check_pdf_upgrade_warning, get_pdf_features

# 【2026-10-06 K 项 · 破环残留清理】`_belongs_to_session` 原先在 `_hwnd_in_scope()`
# 函数体内延迟导入，注释暗示"为破环"。**实测不破环**：本模块**早已在顶层**
# `from .wps_window import ...`（见上），wps_window 顶层不引 wps_pdf（它连
# wps_com 都不引，只依赖 wps_registry 这个零依赖叶子）—— 单向依赖，前移安全。
# 前移后它只是同一模块的**重复导入**，属冗余而非破环必要，故一并清理。
#
# ⚠ 本文件里**唯一真需要延迟导入**的是 `wps_com` 那一侧
# （`wps_com._safe_com_op` 内 `from .wps_pdf import ...`）：那里 wps_pdf 已顶层
# 依赖 wps_com，反向再顶层引入就成环，注释与守卫都写明"切勿改回顶层"。
# 两处方向相反、别混淆：要动的是 wps_com 那处，本行不属于。
from .wps_window import (
    _belongs_to_session,
    _bring_to_front,
    _click_control,
    _dump_windows_snapshot,
    _warn_throttled,
)

# ---------------------------------------------------------------------------
#  PDF 导出特征绑定区（ADR-4 补齐，2026-09-05）
#
#  值逐项等于迁入前的原字面量（list → tuple 仅收紧可变性，消费方全是只读遍历：
#  any(...)/for ... in/list(a)+list(b)），行为不变。
#  新增 WPS 版本适配 = 在 wps_registry.PDF_PROFILES 追加一条 profile（纯数据），
#  本文件不动 —— 这才是 ADR-4 承诺的「适配不改逻辑」。
#
#  ⚠ 勿删本绑定区的**模块级同名常量**：
#    ① 聚合层 wps_automation 从这里 re-export 这 6 个名字（既有 shim 兼容面，
#       守护测试 test_import_smoke 依赖）；
#    ② wps_com.py:55 在函数体内 `from .wps_pdf import COMPLETION_DIALOG_TITLES`
#       以打破 wps_com ↔ wps_pdf 循环 —— 该延迟导入必须仍能取到本常量
#       （历史缺陷 P0-D：曾漏导常量 → NameError 被 except 吞掉 → 清弹窗静默失效）。
# ---------------------------------------------------------------------------
_PDF_FEATURES = get_pdf_features(DEFAULT_PDF_PROFILE)

EXPORT_DIALOG_TITLES = tuple(_PDF_FEATURES["EXPORT_DIALOG_TITLES"])
COMPLETION_DIALOG_TITLES = tuple(_PDF_FEATURES["COMPLETION_DIALOG_TITLES"])
GENERATE_BUTTON_NAMES = tuple(_PDF_FEATURES["GENERATE_BUTTON_NAMES"])
EXPORT_OPEN_TIMEOUT = _PDF_FEATURES["EXPORT_OPEN_TIMEOUT"]
EXPORT_BTN_TIMEOUT = _PDF_FEATURES["EXPORT_BTN_TIMEOUT"]
EXPORT_DONE_TIMEOUT = _PDF_FEATURES["EXPORT_DONE_TIMEOUT"]
# 按钮名兜底规则（原为 _walk_find_button 内的内联魔数 "输出" / 6）
EXPORT_BTN_SUFFIX = _PDF_FEATURES["EXPORT_BTN_SUFFIX"]
EXPORT_BTN_MAXLEN = _PDF_FEATURES["EXPORT_BTN_MAXLEN"]


_UIA_PROBE = None  # None=未探活；True/False=已探活结果（缓存，避免每次调用都枚举窗口）


def _ensure_uia():
    """惰性导入并探活 uiautomation；native DLL 不可用（缺失/加载失败）时返回 None。

    uiautomation 是纯 Python 包，``import`` 成功 ≠ 其 native DLL
    （``UIAutomationClient_VC140_*.dll``）可用——该 DLL 在首次真实 UIA 操作
    （如 ``GetRootControl``）时才由 ``ctypes.cdll`` 加载，缺失即抛 OSError。
    本机/打包环境若缺该 DLL，dialog PDF 导出会在首次 UIA 调用处崩栈；
    故此处额外做一次轻量探活并缓存，使 DLL 缺失时也能像文档所述「回退 Win32
    文本匹配」，而非运行期抛未捕获异常。探活失败一律按不可用处理（宁可降级也不崩）。
    """
    global _UIA_PROBE
    try:
        import uiautomation as auto
    except Exception:
        _UIA_PROBE = False
        return None
    if _UIA_PROBE is not None:
        return auto if _UIA_PROBE else None
    try:
        # 触发 native DLL 加载（GetRootControl 内部 ctypes.cdll.UIAutomationClient_*）
        auto.SetGlobalSearchTimeout(1)
        auto.GetRootControl()
        _UIA_PROBE = True
    except Exception:
        _UIA_PROBE = False
        return None
    return auto


def _hwnd_pid(hwnd):
    """取窗口所属进程 pid；失败返回 None。"""
    if win32process is None:
        return None
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return pid
    except Exception:
        return None


def _hwnd_in_scope(hwnd, pid_set=None, main_hwnd=None):
    """该窗口是否落在「允许操作」的作用域内（进程集合 / 本会话 owner 链）。

    【2026-09-05 P0 根治】此前本文件的窗口查找/关闭**完全不做进程归属校验**：
    只要标题命中关键字就点确定、发回车，而 COMPLETION_DIALOG_TITLES 是
    「完成 / 成功 / done / success」这类**通用词**；叠加 `_find_dialog_hwnd_by_title`
    原来「前台窗口优先」的选取规则，实证可把用户正在操作的**其它应用**窗口
    （如标题含「支付成功」的窗口）当成 WPS 弹窗抢焦点并回车关闭 —— 属跨应用误操作。

    修法：调用方显式给出 WPS 进程集合（看门狗/COM 重试路径天然持有 pid_set）时，
    窗口 pid 必须落在集合内；或该窗口沿 owner 链归属本会话主窗口。
    未给出作用域的旧调用/降级路径保持原行为（不因此变窄而漏收真正的导出对话框）。
    """
    if not pid_set and not main_hwnd:
        return True
    pid = _hwnd_pid(hwnd)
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
    :func:`_hwnd_in_scope`），避免命中其它应用的同名/近名窗口。"""
    found = []
    def _cb(hwnd, _):
        title = None
        with contextlib.suppress(OSError):
            title = win32gui.GetWindowText(hwnd)
        if not title:
            return True
        if any(k.lower() in title.lower() for k in keywords):
            # B 类：可见性/会话归属查询失败 → 该候选不采纳（宁可不收，也不跨应用误关）。
            # 失败只影响这一个候选窗口，剩余候选与后续 Win32 兜底路径照常，结论仍诚实。
            with contextlib.suppress(OSError):
                if win32gui.IsWindowVisible(hwnd) and _hwnd_in_scope(hwnd, pid_set, main_hwnd):
                    found.append(hwnd)
        return True
    # A 类：EnumWindows 调用失败 ⇒ found 恒空，与「本机没有该对话框」不可区分。
    # 调用方会据此重试/抛「未能打开/识别导出对话框」，并在抛错前打窗口快照 ——
    # 若不指出「这次是枚举失败」，排障会被引到 WPS 身上而非 Win32 侧。
    # 本函数在导出期 0.3~0.5s 的轮询里被反复调用 ⇒ 限频落盘。
    try:
        win32gui.EnumWindows(_cb, None)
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
        fg = win32gui.GetForegroundWindow()
    if fg in found:
        return fg
    best, best_area = None, -1
    for h in found:
        # B 类：取不到矩形的候选按面积 0 参与排序（排最后），不丢弃 ——
        # 丢弃会让"唯一可识别"的目标对话框凭空消失，故用 0 而非跳过。
        with contextlib.suppress(OSError):
            l, t, r, b = win32gui.GetWindowRect(h)
            area = (r - l) * (b - t)
            if area > best_area:
                best_area, best = area, h
    return best


def _find_wps_export_dlg_uia():
    """查找 WPS「输出为PDF」对话框，返回 UIA 控件或 Win32 hwnd(int)；找不到返回 None。"""
    auto = _ensure_uia()
    hwnd = _find_dialog_hwnd_by_title(EXPORT_DIALOG_TITLES)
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
            if any(k in name.lower() for k in EXPORT_DIALOG_TITLES):
                return w
    return None


def _walk_find_button(ctrl, names, depth=0, max_depth=20):
    """在控件树中递归查找名字精确匹配 names 之一、且控件类型不限的按钮（Qt 自绘按钮
    未必暴露为标准 ButtonControl，实测常为 TextControl/PaneControl）。"""
    auto = _ensure_uia()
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
    # （EXPORT_BTN_SUFFIX / EXPORT_BTN_MAXLEN），随 WPS 版本一同登记演进。
    name_match = (cname in names) or (
        isinstance(cname, str)
        and cname.endswith(EXPORT_BTN_SUFFIX) and len(cname) <= EXPORT_BTN_MAXLEN
    )
    if name_match:
        return ctrl
    try:
        children = ctrl.GetChildren()
    except Exception:
        return None
    for c in children:
        r = _walk_find_button(c, names, depth + 1, max_depth)
        if r is not None:
            return r
    return None


def _win_click(x, y):
    """Win32 在屏幕坐标 (x, y) 处执行“移动光标 + 左键单击”。"""
    try:
        win32api.SetCursorPos((x, y))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        _ssleep(0.03)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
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
        if auto is not None and _safe_auto_click(auto, cx, cy):
            return True
        return _win_click(cx, cy)
    return False


def _click_export_button_fallback(hwnd, auto):
    """UIA 按名定位按钮失败时的兜底：几何（右下按钮）/键盘 Enter/坐标。

    【2026-10-16 S110 清理】三级兜底是**串行降级链**：任一级失败即进入下一级，
    全部失败返回 False —— 调用方 `_click_export_button_via_uia` 把它如实上抛，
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
                    _, _, dr, db = win32gui.GetWindowRect(hwnd)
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
                    if _win_click(cx, cy) or _safe_auto_click(auto, cx, cy):
                        print(f"已通过几何兜底（右下按钮，控件名={cand[-1][2]!r}）点击导出按钮。")
                        return True
    # B 类：键盘兜底失败 → 进入坐标兜底。
    with contextlib.suppress(Exception):
        _bring_to_front(hwnd)
        _ssleep(0.2)
        win32api.keybd_event(0x0D, 0, 0, 0)
        _ssleep(0.05)
        win32api.keybd_event(0x0D, 0, win32con.KEYEVENTF_KEYUP, 0)
        print("已通过键盘（Enter）触发导出按钮。")
        return True
    # B 类：坐标兜底失败 → 返回 False（全部兜底均未成功，如实上抛）。
    with contextlib.suppress(Exception):
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        cx = int(left + (right - left) * 0.86)
        cy = int(top + (bottom - top) * 0.92)
        _bring_to_front(hwnd)
        _ssleep(0.2)
        if _safe_auto_click(auto, cx, cy) or _win_click(cx, cy):
            print("已通过坐标兜底（对话框右下）点击导出按钮。")
            return True
    return False


def _click_export_button_via_uia(dlg, timeout=EXPORT_BTN_TIMEOUT):
    """在「输出为PDF」对话框中精准点击“开始输出/确认输出”按钮（位置取自按钮自身矩形）。"""
    auto = _ensure_uia()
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
            return _click_export_button_fallback(hwnd, auto)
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
            for name in GENERATE_BUTTON_NAMES:
                found = None
                with contextlib.suppress(Exception):
                    c = getattr(cur, probe)(Name=name)
                    if c.Exists(0.1):
                        found = c
                if found is not None:
                    btn, btn_via = found, probe
                    break
        if btn is None:
            btn = _walk_find_button(cur, GENERATE_BUTTON_NAMES)
            if btn is not None:
                btn_via = "递归"
        if btn is not None:
            if _try_click(btn, auto):
                print(f"已通过 UIA（{btn_via}）点击导出按钮。")
                return True
            return False
        if not waited_once:
            print("对话框已打开，等待内部「开始输出」按钮就绪（Qt 加载中）...")
            waited_once = True
        _ssleep(0.15)
    print("UIA 按名查找按钮超时，启用兜底方案...")
    try:
        hwnd2 = getattr(dlg, "NativeWindowHandle", None)
    except Exception:
        hwnd2 = None
    # bool() 包装：保持原本"只返回 True/False"的严格语义（兜底函数可能返回其它真值）
    return bool(isinstance(hwnd2, int) and hwnd2 and _click_export_button_fallback(hwnd2, auto))


def _dismiss_dialog_via_uia(keywords, main_hwnd=None, pid_set=None):
    """关闭标题命中 keywords 的对话框（点击其 确定/完成/关闭 按钮）。UIA 优先，Win32 兜底。

    ``main_hwnd`` / ``pid_set``：把操作限定在本次会话的 WPS 进程内。
    【2026-09-05 P0 根治】必需——keywords 往往是「完成/成功/done/success」这类通用词，
    不做进程归属校验会把用户正在操作的**其它应用**窗口当成 WPS 弹窗关掉。
    调用方（``wps_com._safe_com_op`` / ``wps_pdf`` 导出收尾）本就持有这两个值，直接透传即可。
    """
    auto = _ensure_uia()
    button_names = ["确定", "完成", "关闭", "是", "OK"]
    if auto is not None:
        auto.SetGlobalSearchTimeout(1)
        try:
            tops = auto.GetRootControl().GetChildren()
        except Exception:
            tops = []
        for w in tops:
            # B 类：单个顶层控件读取失败 → 跳过它，其余顶层窗口继续扫（下方还有
            # Win32 兜底路径），结论仍由最终的 return True/False 如实给出。
            name, ctype = "", None
            with contextlib.suppress(Exception):
                name = (w.Name or "")
                ctype = w.ControlType
            if ctype != auto.ControlType.WindowControl:
                continue
            if not any(k in name for k in keywords):
                continue
            # 【P0】UIA 顶层扫描同样必须先过作用域闸门，再点击
            wh = 0
            with contextlib.suppress(Exception):
                wh = int(getattr(w, "NativeWindowHandle", 0) or 0)
            if not _hwnd_in_scope(wh, pid_set, main_hwnd):
                print(f"[UIA] 跳过非本次会话窗口（防跨应用误操作）：{name}")
                continue
            b = _walk_find_button(w, button_names)
            if b is not None:
                _try_click(b, auto)
                print(f"UIA 已关闭对话框：{name}")
                return True
    hwnd = _find_dialog_hwnd_by_title(keywords, pid_set=pid_set, main_hwnd=main_hwnd)
    if hwnd is not None:
        ctrl = auto.ControlFromHandle(hwnd) if auto is not None else None
        if ctrl is not None:
            b = _walk_find_button(ctrl, button_names)
            if b is not None:
                _try_click(b, auto)
                print(f"UIA（Win32 兜底）已关闭对话框 hwnd=0x{hwnd:08X}")
                return True
        # A 类：已按标题确认存在「完成/成功」类模态框，却连发一次回车都做不到
        # ⇒ 对话框**留在屏幕上**。两个调用方（export_pdf_via_wps_ui 收尾、
        # wps_com._safe_com_op 重试）都**忽略本函数的返回值**，所以静默 return False
        # 等于「用户以为弹窗已清，实际残留」——后续 Save/Close 被 RPC_E_CALL_REJECTED
        # 拒绝，正是 wps_com 重试链要治的故障。必须落盘。
        try:
            _bring_to_front(hwnd)
            _ssleep(0.1)
            win32api.keybd_event(0x0D, 0, 0, 0)
            _ssleep(0.05)
            win32api.keybd_event(0x0D, 0, win32con.KEYEVENTF_KEYUP, 0)
            print(f"键盘（Enter）已关闭对话框 hwnd=0x{hwnd:08X}")
            return True
        except Exception as exc:
            _disk_log(f"! [pdf] 回车兜底关闭对话框失败（弹窗将残留，后续 COM 调用可能被拒）："
                      f"hwnd=0x{hwnd:08X} title={keywords} {exc!r}\n")
    return False


def _is_export_dialog(hwnd):
    try:
        title = win32gui.GetWindowText(hwnd)
    except Exception:
        return False
    return any(k in title.lower() for k in EXPORT_DIALOG_TITLES)


def _open_export_dialog(main_hwnd):
    """通过键盘 Alt+F 打开“文件”菜单，再按 F 触发“输出为PDF”（已验证可用）。"""
    _bring_to_front(main_hwnd)
    _ssleep(0.4)
    VK_MENU = 0x12  # Alt
    VK_F = 0x46     # F
    win32api.keybd_event(VK_MENU, 0, 0, 0)
    _ssleep(0.1)
    win32api.keybd_event(VK_F, 0, 0, 0)
    _ssleep(0.05)
    win32api.keybd_event(VK_F, 0, win32con.KEYEVENTF_KEYUP, 0)
    _ssleep(0.1)
    win32api.keybd_event(VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
    _ssleep(0.5)
    win32api.keybd_event(VK_F, 0, 0, 0)
    _ssleep(0.05)
    win32api.keybd_event(VK_F, 0, win32con.KEYEVENTF_KEYUP, 0)
    _ssleep(1.0)


def _wait_export_dialog(timeout):
    """等待并定位 WPS 导出对话框（UIA 控件或 Win32 hwnd）。超时返回 None。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        dlg = _find_wps_export_dlg_uia()
        if dlg is not None:
            return dlg
        _ssleep(0.3)
    return None


def _click_button_by_label(hwnd, label):
    """Win32 回退：在对话框内按文字查找并点击按钮（EnumChildWindows + 文本匹配）。"""
    found = []
    def enum_cb(h, _):
        # B 类：单个子控件读取失败（对话框正在关闭）→ 跳过该控件。
        t = cls = None
        with contextlib.suppress(Exception):
            t = win32gui.GetWindowText(h)
            cls = win32gui.GetClassName(h)
        if cls == "Button" and label in (t or ""):
            found.append(h)
        return True
    # B 类：枚举失败 → found 为空 → 返回 False，调用方 export_pdf_via_wps_ui 会
    # 继续试下一个按钮名，全试完则抛「未能定位到开始输出按钮」—— 主结果诚实上报。
    with contextlib.suppress(Exception):
        win32gui.EnumChildWindows(hwnd, enum_cb, None)
    if not found:
        return False
    _click_control(found[0])
    return True


def _is_valid_pdf(path):
    """校验文件是合法 PDF：以 b'%PDF-' 开头且大小 > 0。"""
    if not path or not os.path.exists(path):
        return False
    try:
        if os.path.getsize(path) < 5:
            return False
        with open(path, "rb") as f:
            head = f.read(5)
        return head.startswith(b"%PDF-")
    except Exception:
        return False


def _guard_pdf_target(pdf_path):
    """导出前校验目标路径**确实是个 PDF**，否则拒绝删除（2026-09-02 全检 P1-6）。

    原实现无条件 `os.remove(pdf_path)`，而 pdf_path 可以来自文件对话框——
    用户一旦误选 `重要报告.docx`/`汇总表.xlsm`，导出第一步就把该文件**直接删掉**，
    且删除发生在任何导出动作之前，事后无法恢复。

    两道校验（缺一不可）：
      1. 扩展名必须是 `.pdf`——拦住绝大多数误选；
      2. 已存在时文件头必须是 `%PDF-`——拦住「改了扩展名冒充 PDF」的用户文档
         （扩展名可改，魔数改不了；`.pdf` 后缀的 xlsx 同样不该被删）。

    宁可报错中止，也绝不删除一个无法证明是 PDF 的文件。
    """
    if not pdf_path:
        raise RuntimeError("PDF 目标路径为空，无法导出。")
    if not str(pdf_path).lower().endswith(".pdf"):
        raise RuntimeError(
            f"PDF 目标路径扩展名不是 .pdf，已中止（拒绝删除未知类型文件）：{pdf_path}\n"
            "请在保存对话框中选择/输入以 .pdf 结尾的文件名。")
    if not os.path.exists(pdf_path):
        return
    try:
        if os.path.getsize(pdf_path) == 0:
            return          # 空文件：上一次导出失败留下的残壳，可安全覆盖
        with open(pdf_path, "rb") as f:
            head = f.read(5)
    except Exception as e:
        raise RuntimeError(f"无法读取已存在的 PDF 目标文件（已中止，未删除）：{pdf_path} -> {e}")
    if not head.startswith(b"%PDF-"):
        raise RuntimeError(
            f"目标路径已存在一个不是 PDF 的文件，已中止（未删除）：{pdf_path}\n"
            f"该文件头部为 {head!r}，不是 %PDF-。请换一个文件名再导出。")


def _pdf_name_related(candidate_name: str, target_name: str) -> bool:
    """判定候选 PDF 文件名是否与目标名实质相关（防误移用户无关 PDF）。

    【2026-08-30 加固】原实现只要在时间窗口内 mtime 更新的 ``.pdf`` 就被 move 到目标
    路径。若目标 PDF 未及时生成、而桌面/下载目录恰好出现任何新 PDF（用户下载、其它
    导出、他人共享），会被**移动**（源文件消失）到目标名 -> 用户文件丢失且难以察觉。
    缓解：跨目录候选必须与目标名实质相关——去掉扩展名与常见日期后缀后，双方相等或
    一方包含另一方才采纳。不相关的一律跳过（宁可报导出失败，不可误移）。
    """
    def _poll_export_done(n):
        s = os.path.splitext(os.path.basename(n))[0]
        # 去掉常见日期后缀：_YYYY.MM.DD / _YYYY-MM-DD / YYYYMMDD
        s = re.sub(r"[_\-\s]?\d{4}[.\-]?\d{2}[.\-]?\d{2}$", "", s)
        return s.strip().lower()
    a, b = _poll_export_done(candidate_name), _poll_export_done(target_name)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def _scan_dir_for_new_pdf(directory, start_time, must_match=None):
    """在单个目录内找 start_time 之后最新且非空的 PDF；must_match 非空时要求文件名相关。"""
    newest, newest_time = None, start_time
    # A 类：os.listdir 失败（目录不存在/无权限/路径含非法字符）→ 返回 None，
    # 上层会把结论报成「导出后未在 <路径> 找到有效的 PDF 文件」，把用户指向 WPS
    # 本身，而真实原因可能是目标目录压根列不出来。必须落盘以免误导排障方向。
    try:
        names = os.listdir(directory)
    except Exception as exc:
        _disk_log(f"! [pdf] 列举目录失败（此处找不到新 PDF 的结论不可信，"
                  f"请检查目标目录是否存在/可读）：{directory} {exc!r}\n")
        return None
    for f in names:
        if not f.lower().endswith(".pdf"):
            continue
        if must_match and not _pdf_name_related(f, must_match):
            continue
        p = os.path.join(directory, f)
        # B 类：单个文件的 stat 失败（正被写/已被移走）→ 跳过该文件，
        # 其余候选照常参与比对；最终结果仍由上层如实判定。
        with contextlib.suppress(OSError):
            mtime = os.path.getmtime(p)
            if mtime > newest_time and os.path.getsize(p) > 0:
                newest_time, newest = mtime, p
    return newest


def _find_new_pdf(start_time, pdf_path):
    """查找 start_time 之后最新的 PDF（分阶段、按目录收紧）。

    阶段1：**仅在 pdf_path 所在目录**查找——这是 WPS 的正常导出位置，绝大多数命中，
    且不施加文件名限制（保持既有行为）。
    阶段2：桌面 / 文档 / 下载等宽泛目录——**必须**与目标文件名实质相关才采纳，
    否则这些目录里任何新 PDF 都会被误 move 到目标名。
    两阶段都落空时返回 None（上层报导出失败），也绝不误移无关文件。
    """
    target_dir = os.path.dirname(os.path.abspath(pdf_path))
    target_name = os.path.basename(pdf_path)
    # 阶段1：目标目录（精确、安全）
    found = _scan_dir_for_new_pdf(target_dir, start_time, None)
    if found and _is_valid_pdf(found):
        return found
    # 阶段2：宽泛目录（必须文件名相关）
    broad = [os.path.expanduser("~/Desktop"),
             os.path.expanduser("~/Documents"),
             os.path.expanduser("~/Downloads")]
    for directory in broad:
        if not directory or not os.path.isdir(directory):
            continue
        if os.path.abspath(directory) == target_dir:
            continue  # 已在阶段1 处理
        found = _scan_dir_for_new_pdf(directory, start_time, target_name)
        if found and _is_valid_pdf(found):
            return found
    return None


def _wait_pdf_stable(path, timeout=6):
    """等待 PDF 文件大小连续稳定，避免 Save 时文件仍在写入。"""
    last, stable = -1, 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            sz = os.path.getsize(path) if os.path.exists(path) else -1
        except Exception:
            sz = -1
        if sz >= 0 and sz == last:
            stable += 1
            if stable >= 2:
                # §300 C3：稳定 ≠ 有效。大小不再变也可能是写了一半就卡住的坏文件，
                # 必须再过一次有效性判据（头部 %PDF / 尾部 %%EOF 由 _is_valid_pdf 管）。
                return _is_valid_pdf(path)
        else:
            stable, last = 0, sz
        _ssleep(0.15)
    # 🔴 原实现 return os.path.exists(path) —— 超时后「只要文件在」就报稳定，
    # 等于把「没确认写完」读成「通过了」。超时就是没验成 ⇒ 必须 False。
    return False


def _close_wps_export_dialogs():
    """导出完成后主动关闭仍可能残留的「输出为PDF/完成」类弹窗（含复用同一窗口的完成态）。"""
    keywords = list(EXPORT_DIALOG_TITLES) + list(COMPLETION_DIALOG_TITLES)
    seen = set()
    for _ in range(3):
        hwnd = _find_dialog_hwnd_by_title(keywords)
        if hwnd is None or hwnd in seen:
            break
        seen.add(hwnd)
        try:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        except Exception as exc:
            # 2026-10-15（S14 留痕）：原先 except pass——关闭失败意味着导出
            # 对话框残留，后续 Save/导出被拒时难归因。与 wps_com._safe_com_op
            # 同范式：print 异常 repr，行为不变。
            print(f"[导出对话框] PostMessage(WM_CLOSE) 失败：{exc!r} hwnd={hwnd}")
        _ssleep(0.4)
        try:
            if win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd):
                _bring_to_front(hwnd)
                _ssleep(0.1)
                win32api.keybd_event(0x0D, 0, 0, 0)
                win32api.keybd_event(0x0D, 0, win32con.KEYEVENTF_KEYUP, 0)
        except Exception as exc:
            # 同上：回车兜底失败原先无痕——窗口仍在 = 导出流程可能卡住。
            print(f"[导出对话框] 回车兜底失败：{exc!r} hwnd={hwnd}")
        _ssleep(0.3)
    return len(seen)


def export_pdf_via_wps_ui(app, main_hwnd, pid_set, pdf_path, wb_target):
    """
    打开 WPS 原生「输出为PDF」对话框，精准点击“开始输出/确认输出”，等待生成并关闭界面。
    复用 WPS 对话框自带的全部选项（含“自动纵横向”默认勾选），保证 PDF 版式正确。
    返回生成的 PDF 路径；失败抛 RuntimeError。
    """
    # P1-6：删除前必须证明目标是 PDF，否则拒绝（防止误删用户任意类型文件）
    _guard_pdf_target(pdf_path)
    # 【2026-09-05 P1-6】升级自检：本入口的全部定位特征（对话框标题/按钮名/超时）
    # 都取自 wps_registry 的 PDF profile。WPS 换大版本而 profile 未追加时，
    # 这里给出一次显式告警 —— 迁移前这些特征硬编码在本文件，漂移了也无人知晓。
    # 只告警、绝不改行为：探测失败/同代次一律静默（与窗口特征自检同款语义）。
    try:
        check_pdf_upgrade_warning()
    except Exception as e:
        print(f"[WPS PDF 特征自检] 跳过（自检失败不影响导出）：{e!r}")

    if os.path.exists(pdf_path):
        try:
            os.remove(pdf_path)
            print(f"已删除旧 PDF：{pdf_path}")
        except Exception as e:
            print(f"删除旧 PDF 失败（可能被占用，继续尝试）：{e}")

    # 确保要导出的工作簿为当前活动窗口，避免导错文件
    if wb_target is not None:
        # A 类：Activate 失败 ⇒ WPS 仍停留在别的活动工作簿上，而后续「输出为PDF」
        # 走的是**当前活动簿**。静默继续 = 导出的可能是**另一张表**，而用户看到
        # 「PDF 已生成且校验通过」——正是本模块最不能出的错。必须落盘。
        try:
            wb_target.Activate()
            _ssleep(0.4)
        except Exception as exc:
            _disk_log(f"! [pdf] 激活目标工作簿失败，导出可能落到 WPS 当前活动工作簿"
                      f"（请核对导出结果是否为所需表格）：{exc!r}\n")

    _bring_to_front(main_hwnd)
    _ssleep(0.3)

    # 1. 打开“输出为PDF”对话框（失败重试一次）
    _open_export_dialog(main_hwnd)
    dlg = _wait_export_dialog(EXPORT_OPEN_TIMEOUT)
    if dlg is None:
        print("首次打开「输出为PDF」对话框失败，重试一次...")
        _open_export_dialog(main_hwnd)
        dlg = _wait_export_dialog(EXPORT_OPEN_TIMEOUT)
    if dlg is None:
        _dump_windows_snapshot(tag="未识别到导出对话框")
        raise RuntimeError("未能打开/识别 WPS「输出为PDF」对话框。请确认 uiautomation 已安装，"
                           "且 WPS 弹窗确实已出现（标题仍为“输出为PDF”）。")

    print("已打开 WPS「输出为PDF」对话框，准备点击导出按钮...")

    # 2. 精准点击“开始输出/确认输出”按钮（位置取自按钮自身矩形）
    clicked = _click_export_button_via_uia(dlg)
    if not clicked and isinstance(dlg, int) and dlg:
        for label in GENERATE_BUTTON_NAMES:
            if _click_button_by_label(dlg, label):
                clicked = True
                print(f"（Win32 回退）点击导出按钮：{label}")
                break
    if not clicked:
        raise RuntimeError("未能定位到 WPS「输出为PDF」的“开始输出”按钮（UIA 与 Win32 均失败）。"
                           "请确认已安装 uiautomation：pip install uiautomation")

    # 3. 等待 PDF 生成并校验有效性；同时关闭可能弹出的“输出完成”对话框
    start_time = time.time()
    deadline = start_time + EXPORT_DONE_TIMEOUT
    result = None
    while time.time() < deadline:
        # 【2026-09-05 P0】限定在本会话 WPS 进程内清弹窗（防跨应用误操作）
        _dismiss_dialog_via_uia(COMPLETION_DIALOG_TITLES,
                                main_hwnd=main_hwnd, pid_set=pid_set)
        if _is_valid_pdf(pdf_path):
            print(f"PDF 已生成且校验通过：{pdf_path}")
            result = pdf_path
            break
        found = _find_new_pdf(start_time, pdf_path)
        if found and _is_valid_pdf(found) and found != pdf_path:
            try:
                # 覆盖落点前同样要走校验（此处 pdf_path 可能已被前一次删除重建）
                _guard_pdf_target(pdf_path)
                if os.path.exists(pdf_path):
                    os.remove(pdf_path)
                shutil.move(found, pdf_path)
                print(f"已将 PDF 移动到预期路径：{pdf_path}")
                result = pdf_path
                break
            except Exception as e:
                print(f"PDF 移动失败：{e}")
        _ssleep(0.5)

    if result is None:
        raise RuntimeError(f"WPS「输出为PDF」导出后未在 {pdf_path} 找到有效的 PDF 文件。")

    # 4. 收尾：等 PDF 落盘稳定，再主动关闭仍残留的“输出为PDF/完成”类弹窗，避免后续 Save/Close 被 COM 拒绝
    _wait_pdf_stable(result)
    _close_wps_export_dialogs()
    _ssleep(0.3)
    # 【2026-09-05 P0】限定在本会话 WPS 进程内清弹窗（防跨应用误操作）
    _dismiss_dialog_via_uia(COMPLETION_DIALOG_TITLES,
                            main_hwnd=main_hwnd, pid_set=pid_set)
    print("已确认 PDF 生成并完成弹窗清理。")
    return result


# ===================== COM 直出 PDF（无弹窗路径） =====================
# 与 export_pdf_via_wps_ui 的关系：
#   两者调用的是**同一个 WPS PDF 渲染引擎**。差别仅在入口——
#     · 对话框路径：导出前还允许调整页面选项（含「自动纵横向」）；
#     · COM   路径：直接使用各工作表**当前已保存的 PageSetup**。
#   实测（本项目日报表）：8 个工作表的 PageSetup.orientation 与成品 PDF 各页方向
#   8/8 完全对应，即方向已持久化在各表中，两条路径版式应当一致（须像素级 diff 复核）。
# 优点：不抢前台焦点 → 运行期间可继续操作电脑；省去开对话框/等按钮/点击/收尾的固定开销。
# 前置：各表 PageSetup（orientation / print_area / 缩放 / 分页）须已正确设置。


def export_pdf_via_com(app, main_hwnd, pid_set, pdf_path, wb_target):
    """用 WPS 原生 COM 接口 ExportAsFixedFormat 直接导出 PDF（无对话框、无需焦点）。

    签名与 export_pdf_via_wps_ui 完全一致，可在 run_core 中原地替换。
    返回生成的 PDF 路径；失败抛 RuntimeError。

    备注：这是**同一 WPS 引擎**的另一入口，不是第三方替代方案，
    因此不存在渲染质量降级；差异只可能来自 PageSetup 状态，而非导出方式。
    """
    # P1-6：同上——COM 路径同样先证明目标是 PDF 再删
    _guard_pdf_target(pdf_path)
    if os.path.exists(pdf_path):
        try:
            os.remove(pdf_path)
            print(f"已删除旧 PDF：{pdf_path}")
        except Exception as e:
            print(f"删除旧 PDF 失败（可能被占用，继续尝试）：{e}")

    # 确保导出目标为活动工作簿，避免导到别的文件上
    if wb_target is not None:
        # A 类：同 export_pdf_via_wps_ui —— Activate 失败即可能导错簿，
        # 而结果会被当作成功返回，故必须留痕（见该处完整论证）。
        try:
            wb_target.Activate()
        except Exception as exc:
            _disk_log(f"! [pdf] 激活目标工作簿失败，COM 导出可能落到 WPS 当前活动工作簿"
                      f"（请核对导出结果是否为所需表格）：{exc!r}\n")

    # 位置参数（后期绑定下最稳）：Type, Filename, Quality,
    #                          IncludeDocProperties, IgnorePrintAreas
    #  —— 不传 From/To：默认导出整簿；OpenAfterPublish 默认为 False（不自动打开）
    try:
        _safe_com_op(wb_target.ExportAsFixedFormat,
                     XL_TYPE_PDF, pdf_path, XL_QUALITY_STANDARD, True, False,
                     main_hwnd=main_hwnd, pid_set=pid_set)
    except Exception as e:
        raise RuntimeError(f"COM 导出 PDF 失败：{type(e).__name__} -> {e}")

    # 等待落盘并通过有效性校验（COM 调用返回后写盘偶有滞后）
    deadline = time.time() + EXPORT_DONE_TIMEOUT
    # §300 C3（默认关）：首轮轮询步长 0.3 → 0.1；收紧后若稳定判据失效，
    # 读到半截文件的概率会上升 ⇒ 上面的 _wait_pdf_stable 已同步改成「超时即 False」。
    _poll = 0.1 if perf_switches.on("c3") else 0.3
    while time.time() < deadline:
        if _is_valid_pdf(pdf_path):
            break
        _ssleep(_poll)
    else:
        raise RuntimeError(f"COM 导出后未在 {pdf_path} 找到有效的 PDF 文件。")

    if _wait_pdf_stable(pdf_path) is False:
        _disk_log("! [pdf] 落盘稳定判据未在超时内成立（文件可能未写完）：%s\n" % pdf_path)
    print(f"COM 直出 PDF 完成（无对话框）：{pdf_path}")
    return pdf_path
