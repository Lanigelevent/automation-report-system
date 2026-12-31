# -*- coding: utf-8 -*-
"""WPS 窗口枚举/弹窗识别/确认点击（从 ``wps/wps_window.py`` 抽出的 Win32 GUI 交互层）。"""
from __future__ import annotations

import contextlib
from typing import Any

from monitor_tool.utils.applog import app_logger
from monitor_tool.utils.log import _disk_log

try:
    import win32con
except Exception:  # noqa: BLE001 - 非 Windows / 无 pywin32 时优雅降级
    win32con = None


def _ww():
    """惰性取 wps_window 模块（ADR-3-lazy：测试按模块属性 patch，需动态解析）。"""
    from monitor_tool.wps import wps_window  # ADR-3-lazy: 测试 patch 面在 wps_window 命名空间
    return wps_window


def _enum_top_windows(pid_set):
    """枚举顶层窗口并筛出 pid_set 命中的句柄。"""
    out = []
    def _cb(hwnd, _):
        # B 类【热路径】：枚举过程中窗口被销毁 → GetWindowThreadProcessId 抛错是
        # 常态（枚举拿到的 hwnd 到回调执行时可能已失效），跳过该窗口即可 ——
        # 本函数的语义本就是「返回此刻仍能查到 pid 且命中 pid_set 的窗口」。
        with contextlib.suppress(OSError):
            _, pid = _ww().win32process.GetWindowThreadProcessId(hwnd)
            if pid in pid_set:
                out.append(hwnd)
        return True
    # A 类【热路径】：EnumWindows 调用本身失败 = 本轮扫描作废。返回的空列表与
    # 「本轮确实没有 WPS 窗口」**不可区分**，看门狗会静默失明（弹窗无人拦 →
    # app.Run 永久阻塞，正是 K8 事故的形态）⇒ 必须留痕，限频落盘。
    try:
        _ww().win32gui.EnumWindows(_cb, None)
    except Exception as exc:
        _ww()._warn_throttled(
            "enum_top",
            f"! [窗口] EnumWindows 失败，本轮看门狗可能漏收 WPS 弹窗（弹窗无人拦）：{exc!r}\n")
    return out


def _all_top_windows():
    """枚举当前全部顶层窗口句柄。"""
    out = []
    def _cb(hwnd, _):
        out.append(hwnd)
        return True
    # A 类【热路径】：同 _ww()._enum_top_windows —— 枚举作废时返回空表，等同于
    # 「系统里一个窗口都没有」，而 _ww()._try_handle_wps_alert 正靠它发现阻塞性弹窗。
    try:
        _ww().win32gui.EnumWindows(_cb, None)
    except Exception as exc:
        _ww()._warn_throttled(
            "all_top",
            f"! [窗口] EnumWindows 失败，本轮弹窗消纳可能整体失效：{exc!r}\n")
    return out


def _children(hwnd):
    """取指定窗口的直接子窗口句柄列表。"""
    items = []
    def _cb(h, _):
        # B 类【热路径】：单个子控件在被枚举后失效（Qt 重建控件树时常见），
        # 丢弃该子控件即可；其余子控件仍会被返回，判定不受影响。
        with contextlib.suppress(OSError):
            items.append((h, _ww().win32gui.GetClassName(h),
                          _ww().win32gui.GetWindowText(h).strip(),
                          _ww().win32gui.GetWindowLong(h, win32con.GWL_STYLE)))
        return True
    # A 类【热路径】：EnumChildWindows 调用本身失败 = 本窗口的控件表**整体**作废，
    # 返回空表与「这个弹窗没有子控件」不可区分 —— 后果是 _ww()._find_affirmative_controls
    # 找不到「确定」按钮、看门狗点不掉模态框 ⇒ app.Run 可能永久阻塞。
    try:
        _ww().win32gui.EnumChildWindows(hwnd, _cb, None)
    except Exception as exc:
        _ww()._warn_throttled(
            "children",
            f"! [窗口] EnumChildWindows 失败，确认控件查找可能落空（弹窗或残留）："
            f"hwnd={hwnd} {exc!r}\n")
    return items


def _find_affirmative_controls(hwnd):
    out = []
    for h, cls, text, _ in _ww()._children(hwnd):
        if not text:
            continue
        clean = text.replace("&", "").strip()
        if clean in _ww().AFFIRMATIVE_NOAMP:
            out.append((h, text, cls))
    return out


def _has_button(hwnd):
    if any(cls == "Button" for _, cls, _, _ in _ww()._children(hwnd)):
        return True
    return bool(_ww()._find_affirmative_controls(hwnd))


def _bring_to_front(hwnd):
    # B 类：两条都是**尽力而为的前置动作**——前台锁机制下 SetForegroundWindow
    # 失败本就是常态；后续 BM_CLICK / 鼠标 / 回车三条点击策略各自独立成立，
    # 抢前台失败不影响主结果，故不落盘（看门狗路径上会高频触发）。
    with contextlib.suppress(OSError):
        _ww().win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
    with contextlib.suppress(OSError):
        _ww().win32gui.SetForegroundWindow(hwnd)


def _click_control(hwnd):
    """点击窗口内确认控件：BM_CLICK → 鼠标点击 → 回车，三策略依次降级。

    2026-10-15（S14 留痕）：三策略全败原先裸 ``return False`` 零留痕——
    看门狗场景下这意味着「发现了弹窗却没点掉」，而后果是 ``app.Run`` 可能
    永久阻塞；排障时只看得到"发现弹窗"，看不到"点击失败及原因"。
    与 ``wps_com._safe_com_op`` 同范式：各策略失败 print 异常 repr，
    全败再汇总一行（行为不变：仍返回 False，调用方逻辑不动）。
    """
    cls = ""
    # B 类：类名查不到时按「非标准 Button」处理 —— 下方仍会走鼠标点击与回车两条
    # 策略，返回值诚实（成功 True / 全败 False），失败另有统一留痕，故此处不重复落盘。
    with contextlib.suppress(OSError):
        cls = _ww().win32gui.GetClassName(hwnd)
    if cls == "Button":
        try:
            _ww().win32gui.SendMessage(hwnd, win32con.BM_CLICK, 0, 0)
            return True
        except Exception as exc:
            app_logger.info(f"[点击确认] BM_CLICK 失败：{exc!r}")
    try:
        rect = _ww().win32gui.GetWindowRect(hwnd)
        cx = (rect[0] + rect[2]) // 2
        cy = (rect[1] + rect[3]) // 2
        _ww().win32api.SetCursorPos((cx, cy))
        _ww().win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        _ww()._ssleep(0.05)
        _ww().win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return True
    except Exception as exc:
        app_logger.info(f"[点击确认] 鼠标点击失败：{exc!r}")
    try:
        _ww()._bring_to_front(hwnd)
        _ww()._ssleep(0.1)
        _ww().win32api.keybd_event(win32con.VK_RETURN, 0, 0, 0)
        _ww()._ssleep(0.05)
        _ww().win32api.keybd_event(win32con.VK_RETURN, 0, win32con.KEYEVENTF_KEYUP, 0)
        return True
    except Exception as exc:
        app_logger.info(f"[点击确认] 回车失败：{exc!r}")
    app_logger.info(f"[点击确认] 三策略全败：hwnd={hwnd} cls={cls!r}——弹窗可能残留，"
          f"后续 COM 调用有阻塞风险")
    return False


def _send_keys_to_window(hwnd, keys):
    """向窗口发送按键序列（含 RETURN/SPACE/ESC 等虚拟键）。"""
    try:
        _ww()._bring_to_front(hwnd)
        _ww()._ssleep(0.15)
        vk_map = {"RETURN": win32con.VK_RETURN, "ENTER": win32con.VK_RETURN,
                  "SPACE": win32con.VK_SPACE, "ESC": win32con.VK_ESCAPE, "Y": 0x59}
        for k in keys:
            vk = vk_map.get(k.upper(), 0)
            if vk == 0:
                continue
            _ww().win32api.keybd_event(vk, 0, 0, 0)
            _ww()._ssleep(0.05)
            _ww().win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
            _ww()._ssleep(0.05)
        return True
    except Exception:
        return False


def _click_bottom_center(hwnd):
    """点击窗口底部中心坐标（回退策略）。"""
    # B 类：本函数是四级消纳策略之一，取不到矩形/打不出鼠标即「本级失败」，
    # 返回的 None（falsy）会被调用方如实当作 False，继续下一级策略 —— 结果诚实可见。
    with contextlib.suppress(OSError):
        rect = _ww().win32gui.GetWindowRect(hwnd)
        cx = (rect[0] + rect[2]) // 2
        cy = rect[3] - 25
        _ww().win32api.SetCursorPos((cx, cy))
        _ww().win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        _ww()._ssleep(0.05)
        _ww().win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return True


def _is_negative_button(text):
    """按钮文本是否属于「反向 / 破坏性」语义（绝不点击）。

    【2026-09-02 P0-C ④】看门狗的职责是**清理由本工具触发的阻塞性弹窗**，
    不是替用户在未知对话框上做选择。「不保存」「取消」「否」一旦被点，
    后果是用户数据丢失或流程被取消 —— 宁可放着不点（等待人工介入），
    也不能猜。
    """
    if not text:
        return False
    t = str(text).replace("&", "").strip().lower()
    if not t:
        return False
    return t in _ww().NEGATIVE_NOAMP


def _click_affirmative(hwnd):
    """点击对话框的正向确认按钮并返回是否点到。"""
    controls = _ww()._find_affirmative_controls(hwnd)
    if controls:
        _ww()._click_control(controls[0][0])
        return True
    buttons = [(h, t, s) for h, cls, t, s in _ww()._children(hwnd) if cls == "Button"]
    if not buttons:
        return False
    # 先过黑名单：任何一个按钮是反向语义且它恰好是默认按钮时，绝不点。
    for h, t, s in buttons:
        if _ww()._is_negative_button(t) and (s & win32con.BS_DEFPUSHBUTTON):
            try:
                title = _ww().win32gui.GetWindowText(hwnd)
            except Exception:
                title = "?"
            app_logger.info(f"! 看门狗拒绝点击：弹窗「{title}」的默认按钮是「{t}」（反向/破坏性语义），"
                  "已跳过并留待人工处理。")
            return False
    for h, t, s in buttons:
        if s & win32con.BS_DEFPUSHBUTTON:
            _ww()._click_control(h)
            return True
    # 【P0-C ④】原实现此处无条件点 buttons[0]，而 buttons[0] 可能是「否」。
    # 改为：只有能确认它是正向语义时才点，否则放弃并告警。
    for h, t, s in buttons:
        tt = (t or "").replace("&", "").strip().lower()
        if tt in _ww().AFFIRMATIVE_NOAMP:
            _ww()._click_control(h)
            return True
    try:
        title = _ww().win32gui.GetWindowText(hwnd)
    except Exception:
        title = "?"
    app_logger.info(f"! 看门狗未找到可确认的正向按钮（弹窗「{title}」，按钮：{[b[1] for b in buttons]}），"
          "已跳过以避免误点反向选项。")
    return False


def _window_class(hwnd):
    """取窗口类名；查询失败（窗口已销毁/句柄失效）返回 None。

    【2026-10-16 S112 清理】把「查不到」表达成 **None（无数据）** 而不是抛异常
    再吞掉：调用方只需 `in _ww().WPS_MAIN_WINDOW_CLASSES` 判一下，None 自然不命中
    ⇒ 行为与原先「except: continue」完全一致，却不再需要一处静默吞异常。
    """
    try:
        return _ww().win32gui.GetClassName(hwnd)
    except Exception:
        return None


def _window_text(hwnd):
    """取窗口标题；查询失败返回 None（无数据）。语义同 :func:`_ww()._window_class`。"""
    try:
        return _ww().win32gui.GetWindowText(hwnd)
    except Exception:
        return None


def _owner_chain(hwnd, max_hops=8):
    """返回 hwnd 的 owner 链（沿 GW_OWNER 上溯，不含自身）。

    用于判断一个窗口「归属于谁」。模态对话框通常由其主窗口拥有，
    因此 owner 链是比进程名强得多的会话归属判据。
    """
    chain = []
    cur = hwnd
    for _ in range(max_hops):
        try:
            owner = _ww().win32gui.GetWindow(cur, win32con.GW_OWNER)
        except Exception:
            break
        if not owner or owner == cur:
            break
        chain.append(owner)
        cur = owner
    return chain


def _belongs_to_session(hwnd, main_hwnd):
    """hwnd 是否归属于本次会话（沿 owner 链上溯能到达 main_hwnd）。

    【2026-09-02 P0-C】看门狗此前只校验「进程属于 WPS」（K10），
    **不校验「属于本次会话」**。而用户自己另开的 WPS 文档同样是 WPS 进程，
    于是看门狗会在 4 小时内对所有 WPS 窗口自动点「确定/是」——
    用户另开的文档弹出「已修改，是否保存？」「文件已存在，是否替换？」
    时被代点「是」，属于**替用户做未授权的确认**。

    owner 链是强判据：本工具通过 COM 打开的 WPS 实例所弹出的模态框，
    其 owner 链必然上溯到本会话的 main_hwnd；用户在另一个 WPS 窗口里
    触发的对话框则不会。
    """
    if not hwnd or not main_hwnd:
        return False
    if hwnd == main_hwnd:
        return True
    try:
        return main_hwnd in _ww()._owner_chain(hwnd)
    except Exception:
        return False


def _owned_by_other_wps_main(hwnd, main_hwnd):
    """hwnd 是否归属于**另一个** WPS 主窗口（即用户另开的工作簿）。

    【2026-09-05 SEC-03】看门狗的 pid_set 含共享外壳进程 ``wps.exe``（K11 为不漏收
    弹窗而并入 shell_pids），因此仅按 PID 无法区分「本工具触发的弹窗」与
    「用户另一张工作簿弹出的对话框」——后者会命中 WPS 的 Qt 对话框类而被误点。

    owner 链可区分：本会话弹窗上溯到本会话 main_hwnd；用户另一工作簿的弹窗
    上溯到**另一个** WPS 主窗口（类在 _ww().WPS_MAIN_WINDOW_CLASSES 内）。
    """
    try:
        chain = _ww()._owner_chain(hwnd)
    except Exception:
        return False
    for h in chain:
        if h == main_hwnd:
            continue
        # B 类【热路径】：该 owner 节点已失效 → 类名 None → 不命中主窗口类 → 跳过，
        # 即「无法证明它属于用户的另一个 WPS 主窗口」，与原 except: continue 等价。
        if _ww()._window_class(h) in _ww().WPS_MAIN_WINDOW_CLASSES:
            return True
    return False


def _is_dialog(hwnd, main_hwnd):
    """判断 ``hwnd`` 是否为「会阻塞主流程的 WPS 弹窗」。

    逐层收窄：排除主窗口 → 标题非空 → 类名不在 WPS 主窗口特征清单 → 可见性 +
    会话归属（PID 属于本工具打开的 WPS 实例）求交集。

    可见性查询失败时 **fail-open**（按可见处理）：漏拦一个真弹窗会让
    ``Application.Run`` 挂死十几分钟，代价远大于多判一个非弹窗。
    """
    try:
        if hwnd == main_hwnd:
            return False
        title = _ww().win32gui.GetWindowText(hwnd).strip()
        if not title:
            return False
        cls = _ww().win32gui.GetClassName(hwnd)
        # K11：WPS 文档/外壳主窗口不是弹窗（用户可能同时开着别的工作簿）
        if cls in _ww().WPS_MAIN_WINDOW_CLASSES:
            return False
        # 【P0-C ③】可见性闸门：不可见的窗口不可能是阻塞用户的模态框。
        # 与 _ww()._try_handle_wps_alert 的判据对齐，避免两条路径标准不一。
        # B 类：可见性查询失败按「可见」放行（fail-open）—— 不可见的窗口不可能是
        # 阻塞性模态框，但反过来把真弹窗静默拦掉会重演 app.Run 挂死，代价更大。
        # 且该判定在下方仍会与标题/类名/会话归属三道闸门求交集，不构成误判。
        with contextlib.suppress(OSError):
            if not _ww().win32gui.IsWindowVisible(hwnd):
                return False
        lower_title = title.lower()
        is_wps = any(t in title for t in _ww().WPS_ALERT_TITLES)
        is_hint = any(k in lower_title for k in _ww().DIALOG_TITLE_KEYWORDS)
        is_qt_dialog = cls in _ww().WPS_DIALOG_CLASSES
        # 【P0-C ①】会话归属：owner 链上溯到 main_hwnd 即确定是本会话的弹窗。
        if _ww()._belongs_to_session(hwnd, main_hwnd):
            # 已确认归属本会话 → 三项特征任一命中即认定为本工具触发的弹窗。
            return bool(is_wps or is_hint or is_qt_dialog)
        # 【P0-C ②】不属于本会话时，只接受**强特征**判定，完全不靠 style 兜底。
        # 原实现的两个 style 兜底都过于宽泛：
        #   · WS_CAPTION —— 几乎所有顶层窗口都有，等价于「有标题即弹窗」；
        #   · WS_POPUP   —— 多数顶层窗口同样带此位。
        # 二者叠加是误判用户文档窗口的主因，一并移除。
        #
        # 【2026-09-05 修复：本分支原为死代码】此处原写
        #     return bool(is_qt_dialog or is_wps or is_hint)
        # 与上一行的 (is_wps or is_hint or is_qt_dialog) **完全恒等**（同样三个子句、
        # 仅顺序不同）→ 无论是否归属本会话，返回值都一样，整个会话归属闸门形同虚设，
        # P0-C 自上线起从未真正生效。
        # 现收敛为「只认结构化判据」：Qt 对话框窗口类（WPS 原生弹窗）或 WPS 已知告警标题。
        # 不再接受 is_hint —— _ww().DIALOG_TITLE_KEYWORDS 含「提示 / 完成 / 成功 / 信息」等通用词，
        # 单靠它判定会命中**其它应用**的同名窗口（与 SEC-01 跨应用误操作同源）。
        # 保留 is_qt_dialog 即保留了 F-3 已量化的「owner 链为空的合法 WPS 模态框」场景。
        # 【SEC-03】但若 owner 链指向**另一个** WPS 主窗口（用户另开的工作簿），
        # 即便共用 wps.exe 进程也绝不是本工具触发的弹窗 —— 一票否决。
        if _ww()._owned_by_other_wps_main(hwnd, main_hwnd):
            return False
        return bool(is_qt_dialog or is_wps)
    except Exception:
        return False


def _try_handle_wps_alert(main_hwnd: Any, pid_set: Any = None) -> bool:
    """扫描顶层窗口、代点**本会话 WPS** 的阻塞性弹窗，返回是否处理过。

    ``pid_set`` 非空时只处理属于这些进程的窗口 —— 用户自己另开的 WPS 一律不碰。
    按钮文案与窗口特征取自 ADR-4 外置清单：WPS 大版本升级后若清单失配，这里会
    静默漏点，外部表现为宏调用长时间挂起（而非报错），故必须与升级自检配套看。
    """
    handled = False
    for hwnd in _ww()._all_top_windows():
        if hwnd == main_hwnd:
            continue
        if pid_set is not None:
            # B 类：查不到 pid → pid=None → 下面的 `pid not in pid_set` 判定为 True
            # → 该窗口被跳过。结果诚实可见，无需另行落盘。
            pid = None
            with contextlib.suppress(OSError):
                _, pid = _ww().win32process.GetWindowThreadProcessId(hwnd)
            if pid not in pid_set:
                continue
        # B 类：标题/类名任一查不到（枚举后窗口已销毁）→ 该窗口直接跳过。
        # 用「返回 None 表示无数据」而非吞异常，行为与原 except: continue 逐位等价。
        title, cls = _ww()._window_text(hwnd), _ww()._window_class(hwnd)
        if title is None or cls is None:
            continue
        # K11：WPS 文档/外壳主窗口不是弹窗。用户同时打开的另一张工作簿
        # 标题形如「监测数据表.xlsx - WPS 表格」，会命中 _ww().WPS_ALERT_TITLES
        # 而被误点、误关 —— 主窗口类一票否决。
        if cls in _ww().WPS_MAIN_WINDOW_CLASSES:
            continue
        # 【2026-09-02 · K11 附带修正】只处理「有标题且可见」的窗口。
        # 真机实测：WPS 外壳进程（wps.exe）会创建大量**无标题的 Qt 辅助窗口**
        # （cls=Qt5QWindowIcon）。原逻辑仅凭窗口类即判定为弹窗并尝试确认，
        # 单轮 E2E 触发 234 次无效点击：日志被刷屏，累计拖慢约 60s，
        # 且存在误操作 WPS 界面元素的风险。
        # 真正会阻塞 app.Run 的模态框必然是**用户可见且带标题**的，
        # 故以此为闸门；与 _ww()._is_dialog / _watcher 路径（同样要求非空标题）保持一致。
        if not title or not title.strip():
            continue
        # B 类：可见性查不到按「可见」放行（与 _ww()._is_dialog 同款 fail-open 判据，
        # 见该处说明）：拦掉真弹窗的代价（app.Run 永久阻塞）远大于放过一个辅助窗口。
        with contextlib.suppress(OSError):
            if not _ww().win32gui.IsWindowVisible(hwnd):
                continue
        # 【2026-09-05 SEC-03 / 判据统一】改用 _ww()._is_dialog 作为**唯一**弹窗判据。
        # 此前本函数只按 PID 过滤（而 pid_set 含共享外壳进程 wps.exe —— K11 为不漏收
        # 弹窗而并入 shell_pids），再自行用「标题关键字 or Qt 类」判定：
        #   ① 与 _watcher 路径的 _ww()._is_dialog 标准不一致（历史注释已要求对齐而一直未对齐）；
        #   ② 完全没有会话归属校验 —— 实证已对用户**另一张工作簿**的对话框
        #      发过回车 / 鼠标点击 / WM_CLOSE（属替用户做未授权确认）。
        # 统一到 _ww()._is_dialog 后，两条路径共用同一套判据（含会话归属 + 排除他人主窗口）。
        # 上方的主窗口类/标题/可见性检查保留为廉价前置过滤，不改变判定结果。
        if not _ww()._is_dialog(hwnd, main_hwnd):
            continue
        app_logger.info(f"发现弹窗：title={title} class={cls}，尝试确认...")
        _ww()._record_alert(title, cls, "alert")  # K8：消纳前留痕，供上层判定是否假成功
        if _ww()._click_affirmative(hwnd):
            _ww()._ssleep(0.3)
            handled = True
            continue
        if _ww()._send_keys_to_window(hwnd, ["RETURN"]):
            _ww()._ssleep(0.3)
            handled = True
            continue
        if _ww()._send_keys_to_window(hwnd, ["SPACE"]):
            _ww()._ssleep(0.3)
            handled = True
            continue
        if _ww()._click_bottom_center(hwnd):
            _ww()._ssleep(0.3)
            handled = True
            continue
        # A 类：WM_CLOSE 是**最后一级**消纳手段（确认按钮 / RETURN / SPACE /
        # 底部中心 四级全败后的兜底）。它失败意味着「已确认这是本会话的阻塞性弹窗，
        # 却一个都没消纳掉」，而 handled 仍返回 False 时上层完全看不出发生过什么 ——
        # 弹窗残留 → app.Run 永久阻塞。必须落盘。
        try:
            _ww().win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            _ww()._ssleep(0.3)
            handled = True
        except Exception as exc:
            _disk_log(f"! [窗口] WM_CLOSE 兜底关闭失败（弹窗将残留，宏调用可能永久阻塞）："
                      f"hwnd={hwnd} title={title} cls={cls} {exc!r}\n")
    return handled
