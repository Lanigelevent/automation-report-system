"""WPS 窗口枚举 / 弹窗看门狗子系统（从 monitor_tool.wps.wps_automation 拆分出的子模块）。

集中所有依赖 Windows Win32 GUI 的“看门狗”逻辑：
  * 枚举顶层窗口、判定 WPS 对话框；
  * 自动点击“确定/是”等确认按钮、发送回车/空格、点击窗口底部中心、PostMessage 关闭；
  * 启动后台看门狗线程 _watcher，在宏运行期间自动消纳 WPS 弹窗；
  * 解析 WPS 进程 PID 与主窗口句柄（_get_wps_pids）。

这些函数不依赖 tkinter / App 类，仅依赖 pywin32（缺失时本模块优雅降级，HAS_COM=False）。
实现下沉自原 monitor_tool/wps_automation.py；聚合层 monitor_tool/wps_automation 继续 re-export 全部符号，
 旧调用点（app_window / config_io / sheet_sync / run_core）无需改动。
"""
from __future__ import annotations

import contextlib
import os
import threading
import time
from typing import Any

# 2026-10-16 S110/S112 清理：唯一落盘口。wps 层此前的「留痕」全是 print，而打包 exe
# 里 stdout/stderr 都被重定向到 os.devnull —— print 在交付形态下**不可达**，不是日志
# 通道。凡是「吞掉异常会让用户以为成功」的路径，一律改走 _disk_log。
from monitor_tool.utils.log import _disk_log

# 【2026-09-06 P2-8】执行期等待缩放：run_core 按 RunConfig.sleep_scale 设置本值
# （0.3=加速已验证等价，1.0=默认），本模块全部等待随之缩放——旧实现仅 run_core
# 侧的 18 处 sleep 接了系数，wps 层等待不随"加速模式"缩放（审查 P2-21）。
# 执行期等待单源（2026-10-07 审查 M3 收口）：缩放系数与实现统一在
# utils.timing，本模块不再各持一份 _SLEEP_SCALE（旧形态靠 run_core 用
# setattr 逐模块下发，是「模块属性作隐藏传参通道」）。
from monitor_tool.utils.timing import scaled_sleep as _ssleep

# 【2026-09-02 · ADR-4 / 债 I1】WPS 窗口特征数据（按钮词/类名/标题关键字/映像名等）
# 的唯一权威源是 monitor_tool.wps.wps_registry（版本化 profile）；本模块只做绑定，
# 见下方「WPS 窗口特征绑定区」。
from .wps_registry import DEFAULT_PROFILE, check_upgrade_warning, get_features

# ---- COM 依赖（缺失则本模块优雅降级，HAS_COM=False） ----
try:
    import win32api
    import win32con
    import win32gui
    import win32process
    HAS_COM = True
except Exception as _e:
    HAS_COM = False
    print(f"[警告] 未安装 pywin32，WPS 自动化将不可用：{_e}")


DEADLINE_SECONDS = 4 * 3600  # 2026-08-30：原 600s 会让多轮/大表任务在 10 分钟后
# 看门狗提前退出，后半程 WPS 弹窗无人拦截 -> 回到已修复的 app.Run 永久阻塞。
# 改为 4 小时（覆盖数十轮逐轮场景），线程为 daemon，主流程结束即随进程退出。
#
# 【2026-10-06 A3】DEADLINE_SECONDS 由「硬上限」降级为**下限（floor）**：
# 它原是唯一上限，而 K=365 逐轮 + dialog 导出（实测 19.8s/份）+ 大表 CalculateFull
# 极易超过 4h；一旦超限看门狗此前是**静默 break**，此后任何 WPS 弹窗都会让
# app.Run 永久阻塞 —— 正是 2026-08-30 修掉的故障模式被重新打开。
# 现改为 compute_watchdog_deadline() 按「轮数 × 单轮预估 + 余量」动态计算，
# 此常量只作下限，保证不比旧行为更差（K 小时 = 不动）。
DEADLINE_FLOOR_SECONDS = DEADLINE_SECONDS

# 单轮耗时预估的经验基准（秒）。用于 deadline 动态计算，取值偏保守（宁可放宽）：
#   · 宏续列 + 日报表 CalculateFull/RefreshAll：大表实测数十秒；
#   · PDF 导出 dialog 实测 19.8s/份、com 实测 1.3s/份（见 run_core.pdf_mode 说明）。
# 下列系数是「宏+重算+杂项」固定开销的经验值，导出耗时另按模式叠加。
_ROUND_BASE_SECONDS = 45.0
_ROUND_PDF_DIALOG_SECONDS = 20.0
_ROUND_PDF_COM_SECONDS = 2.0
# 动态计算后再加的固定余量：覆盖打开工作簿、配置表改写、静默模式、收尾保存等
# 不随轮数线性增长的一次性阶段（实测首轮明显长于后续轮次）。
_DEADLINE_HEADROOM_SECONDS = 30 * 60
# 上限：K 已被 ROUNDS_MAX 钳制，但 deadline 仍设一道天花板，避免参数异常时
# 看门狗"永不超时"（那等于退回无超时状态，比超时更危险）。
DEADLINE_CAP_SECONDS = 24 * 3600

DEBUG_WATCHER = False

# 注：CONFIG_SHEET / SWITCH_KEYWORD / XL_UP / MACRO_DEFAULT 的单源是
# monitor_tool.core.constants，由聚合层 monitor_tool.wps.wps_automation 直接 re-export，
# 本模块不再中转（避免无用 2 跳导入，也避免被「未使用导入」检查误报）。

# ---------------------------------------------------------------------------
#  WPS 窗口特征绑定区（ADR-4 / 债 I1，2026-09-02）
#
#  特征数据（AFFIRMATIVE / NEGATIVE / WPS_ALERT_TITLES / DIALOG_TITLE_KEYWORDS /
#  WPS_DIALOG_CLASSES / WPS_MAIN_WINDOW_CLASSES / ERROR_DIALOG_KEYWORDS /
#  WPS_IMAGE_NAMES / MIN_TITLE_MATCH_LEN）已外置到 monitor_tool.wps.wps_registry ——
#  版本化 profile 数据，登记采集版本 12.1.0.28488（K8/K10/K11/P0-C 真机实测）。
#  历史逐项设计注释（P0-C 收敛 / K8 弹窗消纳留痕 / K10 PID 归属 / K11 主窗口类）
#  随数据迁至 wps_registry.KNOWN_PROFILES 对应条目，勿在本文件重复维护。
#
#  本区只做**绑定**：按默认 profile 取出并复制为原类型（set / tuple / int），
#  模块级名字与旧值逐项不变 ⇒ 看门狗行为字节级不变。结构守卫
#  tests/test_wps_registry.py 强制：本文件不得再出现这些名字的整块字面量赋值。
# ---------------------------------------------------------------------------
_WPS_FEATURES = get_features(DEFAULT_PROFILE)

# AFFIRMATIVE：可自动点击的「确认当前操作」按钮词（P0-C 收敛原则见 registry 注释）
AFFIRMATIVE = set(_WPS_FEATURES["AFFIRMATIVE"])
AFFIRMATIVE_NOAMP = {t.replace("&", "").strip() for t in AFFIRMATIVE}

# NEGATIVE：反向/破坏性按钮黑名单 —— 命中即拒绝点击并告警（原则见 registry 注释）
NEGATIVE = set(_WPS_FEATURES["NEGATIVE"])
NEGATIVE_NOAMP = {t.replace("&", "").strip().lower() for t in NEGATIVE}

WPS_ALERT_TITLES = tuple(_WPS_FEATURES["WPS_ALERT_TITLES"])
# 【P1-2 / F7 加固】本键的设计注释（含「监测」移除原因）见 wps_registry profile。
DIALOG_TITLE_KEYWORDS = tuple(_WPS_FEATURES["DIALOG_TITLE_KEYWORDS"])
# WPS 的模态对话框窗口类（Qt 实现，类名内嵌 Qt 版本号 —— 版本漂移高危项）
WPS_DIALOG_CLASSES = tuple(_WPS_FEATURES["WPS_DIALOG_CLASSES"])

# 归属于「异常/失败」的弹窗关键字，以及主窗口类 / 映像名 / 标题匹配闸门：
# 各特征的采集背景与设计注释见 wps_registry.KNOWN_PROFILES（默认 profile，
# 登记采集版本 12.1.0.28488），行为侧注释见 _is_dialog / _try_handle_wps_alert /
# _get_wps_pids 函数体（K8 留痕 / K10 归属 / K11 主窗口类语义均落在代码处）。
WPS_MAIN_WINDOW_CLASSES = tuple(_WPS_FEATURES["WPS_MAIN_WINDOW_CLASSES"])
ERROR_DIALOG_KEYWORDS = tuple(_WPS_FEATURES["ERROR_DIALOG_KEYWORDS"])
WPS_IMAGE_NAMES = tuple(_WPS_FEATURES["WPS_IMAGE_NAMES"])
MIN_TITLE_MATCH_LEN = int(_WPS_FEATURES["MIN_TITLE_MATCH_LEN"])
del _WPS_FEATURES

# ---- Win32 进程访问权限位（_pid_image_name 用；代码层常量，非 WPS 特征数据） ----
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_VM_READ = 0x0010

# 升级自检闸门：每次进程只探测比对一次（见 _get_wps_pids 顶部调用）
_UPGRADE_CHECK_DONE = False

_ALERT_RECORDS: list = []
_ALERT_LOCK = threading.Lock()

# 看门狗热路径限频落盘（2026-10-16）：看门狗每 0.1s 扫一遍全部顶层窗口，
# 若把每次扫描异常都落盘，一次「WPS 卡死/窗口句柄批量失效」就会刷出成百上千行，
# 反而把真正的告警淹掉。故按 key 限频：同一 key 在 interval 秒内只落第一行。
# 刻意不加锁——dict.get/set 在 GIL 下原子，最坏结果是两个线程各多落一行，
# 远优于给每 0.1s 的扫描路径套一把锁。
_WARN_THROTTLE: dict = {}


def _warn_throttled(key: str, msg: str, interval: float = 60.0) -> None:
    """按 key 限频地把告警写到运行日志（唯一落盘口 _disk_log）。

    仅用于**热路径**（看门狗扫描循环）上的 A 类留痕；一次性路径直接调 _disk_log。
    """
    now = time.time()
    if now - _WARN_THROTTLE.get(key, 0.0) < interval:
        return
    _WARN_THROTTLE[key] = now
    _disk_log(msg)


def _record_alert(title: str, cls: str, source: str) -> None:
    """记录一次被消纳的弹窗（线程安全）。"""
    rec = {
        "title": title,
        "class": cls,
        "source": source,          # "alert" = _try_handle_wps_alert / "watcher" = _watcher
        "is_error": any(k in (title or "") for k in ERROR_DIALOG_KEYWORDS),
    }
    with _ALERT_LOCK:
        _ALERT_RECORDS.append(rec)


def take_alert_log() -> list:
    """取出并清空弹窗记录（供上层在流程结束后一次性读取）。

    语义：取走即清空，避免跨轮次串味（逐轮导出时上一轮的错误不应报到下一轮）。
    """
    with _ALERT_LOCK:
        out = list(_ALERT_RECORDS)
        _ALERT_RECORDS.clear()
    return out


# ---- 看门狗退出留痕（2026-10-06 A3）----
# 此前看门狗超时是**静默 break**：日志/界面无任何线索，用户只看到"任务卡住不动"，
# 无从知道"弹窗消纳其实早已停止"。这类"故障发生时自己不出声"与项目反复治理的
# 静默失败同族，故补一条可被上层读取的退出记录（与 _ALERT_LOG 同一套模式）。
_WATCHDOG_EXIT: dict = {}
_WATCHDOG_EXIT_LOCK = threading.Lock()


def _record_watchdog_exit(deadline: float, elapsed: float) -> None:
    """记录一次「看门狗因超时退出」（线程安全）。仅超时路径调用。"""
    rec = {
        "reason": "deadline_exceeded",
        "deadlineSeconds": float(deadline),
        "elapsedSeconds": float(elapsed),
        "at": time.time(),
        "hint": "看门狗已停止消纳 WPS 弹窗；此后若 WPS 弹出模态框，宏调用可能永久阻塞。"
                "请检查 WPS 是否有未关闭的对话框，并适当调大等待系数或减少轮数后重试。",
    }
    with _WATCHDOG_EXIT_LOCK:
        _WATCHDOG_EXIT.clear()
        _WATCHDOG_EXIT.update(rec)
    # 同时打一行响亮告警：即便上层没读这份记录（例如异常路径），
    # 运行日志里也留得下"看门狗何时、因何退出"。
    print("! 看门狗超时退出（已运行 %.0f 秒 > 上限 %.0f 秒）：%s"
          % (elapsed, deadline, rec["hint"]))


def take_watchdog_exit() -> dict:
    """取出并清空看门狗退出记录（语义同 take_alert_log：取走即清空）。

    返回空 dict 表示"本次运行没有发生过看门狗超时退出"——这是常态，
    调用方不应把它当成异常。
    """
    with _WATCHDOG_EXIT_LOCK:
        out = dict(_WATCHDOG_EXIT)
        _WATCHDOG_EXIT.clear()
    return out


def error_alerts(records=None) -> list:
    """从记录中筛出「异常/失败」类弹窗（供上层判定是否需要告警）。"""
    recs = _ALERT_RECORDS if records is None else records
    return [r for r in recs if r.get("is_error")]


def _enum_top_windows(pid_set):
    out = []
    def _cb(hwnd, _):
        # B 类【热路径】：枚举过程中窗口被销毁 → GetWindowThreadProcessId 抛错是
        # 常态（枚举拿到的 hwnd 到回调执行时可能已失效），跳过该窗口即可 ——
        # 本函数的语义本就是「返回此刻仍能查到 pid 且命中 pid_set 的窗口」。
        with contextlib.suppress(OSError):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid in pid_set:
                out.append(hwnd)
        return True
    # A 类【热路径】：EnumWindows 调用本身失败 = 本轮扫描作废。返回的空列表与
    # 「本轮确实没有 WPS 窗口」**不可区分**，看门狗会静默失明（弹窗无人拦 →
    # app.Run 永久阻塞，正是 K8 事故的形态）⇒ 必须留痕，限频落盘。
    try:
        win32gui.EnumWindows(_cb, None)
    except Exception as exc:
        _warn_throttled(
            "enum_top",
            f"! [窗口] EnumWindows 失败，本轮看门狗可能漏收 WPS 弹窗（弹窗无人拦）：{exc!r}\n")
    return out


def _all_top_windows():
    out = []
    def _cb(hwnd, _):
        out.append(hwnd)
        return True
    # A 类【热路径】：同 _enum_top_windows —— 枚举作废时返回空表，等同于
    # 「系统里一个窗口都没有」，而 _try_handle_wps_alert 正靠它发现阻塞性弹窗。
    try:
        win32gui.EnumWindows(_cb, None)
    except Exception as exc:
        _warn_throttled(
            "all_top",
            f"! [窗口] EnumWindows 失败，本轮弹窗消纳可能整体失效：{exc!r}\n")
    return out


def _children(hwnd):
    items = []
    def _cb(h, _):
        # B 类【热路径】：单个子控件在被枚举后失效（Qt 重建控件树时常见），
        # 丢弃该子控件即可；其余子控件仍会被返回，判定不受影响。
        with contextlib.suppress(OSError):
            items.append((h, win32gui.GetClassName(h),
                          win32gui.GetWindowText(h).strip(),
                          win32gui.GetWindowLong(h, win32con.GWL_STYLE)))
        return True
    # A 类【热路径】：EnumChildWindows 调用本身失败 = 本窗口的控件表**整体**作废，
    # 返回空表与「这个弹窗没有子控件」不可区分 —— 后果是 _find_affirmative_controls
    # 找不到「确定」按钮、看门狗点不掉模态框 ⇒ app.Run 可能永久阻塞。
    try:
        win32gui.EnumChildWindows(hwnd, _cb, None)
    except Exception as exc:
        _warn_throttled(
            "children",
            f"! [窗口] EnumChildWindows 失败，确认控件查找可能落空（弹窗或残留）："
            f"hwnd={hwnd} {exc!r}\n")
    return items


def _find_affirmative_controls(hwnd):
    out = []
    for h, cls, text, _ in _children(hwnd):
        if not text:
            continue
        clean = text.replace("&", "").strip()
        if clean in AFFIRMATIVE_NOAMP:
            out.append((h, text, cls))
    return out


def _has_button(hwnd):
    if any(cls == "Button" for _, cls, _, _ in _children(hwnd)):
        return True
    return bool(_find_affirmative_controls(hwnd))


def _bring_to_front(hwnd):
    # B 类：两条都是**尽力而为的前置动作**——前台锁机制下 SetForegroundWindow
    # 失败本就是常态；后续 BM_CLICK / 鼠标 / 回车三条点击策略各自独立成立，
    # 抢前台失败不影响主结果，故不落盘（看门狗路径上会高频触发）。
    with contextlib.suppress(OSError):
        win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
    with contextlib.suppress(OSError):
        win32gui.SetForegroundWindow(hwnd)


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
        cls = win32gui.GetClassName(hwnd)
    if cls == "Button":
        try:
            win32gui.SendMessage(hwnd, win32con.BM_CLICK, 0, 0)
            return True
        except Exception as exc:
            print(f"[点击确认] BM_CLICK 失败：{exc!r}")
    try:
        rect = win32gui.GetWindowRect(hwnd)
        cx = (rect[0] + rect[2]) // 2
        cy = (rect[1] + rect[3]) // 2
        win32api.SetCursorPos((cx, cy))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        _ssleep(0.05)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return True
    except Exception as exc:
        print(f"[点击确认] 鼠标点击失败：{exc!r}")
    try:
        _bring_to_front(hwnd)
        _ssleep(0.1)
        win32api.keybd_event(win32con.VK_RETURN, 0, 0, 0)
        _ssleep(0.05)
        win32api.keybd_event(win32con.VK_RETURN, 0, win32con.KEYEVENTF_KEYUP, 0)
        return True
    except Exception as exc:
        print(f"[点击确认] 回车失败：{exc!r}")
    print(f"[点击确认] 三策略全败：hwnd={hwnd} cls={cls!r}——弹窗可能残留，"
          f"后续 COM 调用有阻塞风险")
    return False


def _send_keys_to_window(hwnd, keys):
    try:
        _bring_to_front(hwnd)
        _ssleep(0.15)
        vk_map = {"RETURN": win32con.VK_RETURN, "ENTER": win32con.VK_RETURN,
                  "SPACE": win32con.VK_SPACE, "ESC": win32con.VK_ESCAPE, "Y": 0x59}
        for k in keys:
            vk = vk_map.get(k.upper(), 0)
            if vk == 0:
                continue
            win32api.keybd_event(vk, 0, 0, 0)
            _ssleep(0.05)
            win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
            _ssleep(0.05)
        return True
    except Exception:
        return False


def _click_bottom_center(hwnd):
    # B 类：本函数是四级消纳策略之一，取不到矩形/打不出鼠标即「本级失败」，
    # 返回的 None（falsy）会被调用方如实当作 False，继续下一级策略 —— 结果诚实可见。
    with contextlib.suppress(OSError):
        rect = win32gui.GetWindowRect(hwnd)
        cx = (rect[0] + rect[2]) // 2
        cy = rect[3] - 25
        win32api.SetCursorPos((cx, cy))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        _ssleep(0.05)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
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
    return t in NEGATIVE_NOAMP


def _click_affirmative(hwnd):
    controls = _find_affirmative_controls(hwnd)
    if controls:
        _click_control(controls[0][0])
        return True
    buttons = [(h, t, s) for h, cls, t, s in _children(hwnd) if cls == "Button"]
    if not buttons:
        return False
    # 先过黑名单：任何一个按钮是反向语义且它恰好是默认按钮时，绝不点。
    for h, t, s in buttons:
        if _is_negative_button(t) and (s & win32con.BS_DEFPUSHBUTTON):
            try:
                title = win32gui.GetWindowText(hwnd)
            except Exception:
                title = "?"
            print(f"! 看门狗拒绝点击：弹窗「{title}」的默认按钮是「{t}」（反向/破坏性语义），"
                  "已跳过并留待人工处理。")
            return False
    for h, t, s in buttons:
        if s & win32con.BS_DEFPUSHBUTTON:
            _click_control(h)
            return True
    # 【P0-C ④】原实现此处无条件点 buttons[0]，而 buttons[0] 可能是「否」。
    # 改为：只有能确认它是正向语义时才点，否则放弃并告警。
    for h, t, s in buttons:
        tt = (t or "").replace("&", "").strip().lower()
        if tt in AFFIRMATIVE_NOAMP:
            _click_control(h)
            return True
    try:
        title = win32gui.GetWindowText(hwnd)
    except Exception:
        title = "?"
    print(f"! 看门狗未找到可确认的正向按钮（弹窗「{title}」，按钮：{[b[1] for b in buttons]}），"
          "已跳过以避免误点反向选项。")
    return False


def _window_class(hwnd):
    """取窗口类名；查询失败（窗口已销毁/句柄失效）返回 None。

    【2026-10-16 S112 清理】把「查不到」表达成 **None（无数据）** 而不是抛异常
    再吞掉：调用方只需 `in WPS_MAIN_WINDOW_CLASSES` 判一下，None 自然不命中
    ⇒ 行为与原先「except: continue」完全一致，却不再需要一处静默吞异常。
    """
    try:
        return win32gui.GetClassName(hwnd)
    except Exception:
        return None


def _window_text(hwnd):
    """取窗口标题；查询失败返回 None（无数据）。语义同 :func:`_window_class`。"""
    try:
        return win32gui.GetWindowText(hwnd)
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
            owner = win32gui.GetWindow(cur, win32con.GW_OWNER)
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
        return main_hwnd in _owner_chain(hwnd)
    except Exception:
        return False


def _owned_by_other_wps_main(hwnd, main_hwnd):
    """hwnd 是否归属于**另一个** WPS 主窗口（即用户另开的工作簿）。

    【2026-09-05 SEC-03】看门狗的 pid_set 含共享外壳进程 ``wps.exe``（K11 为不漏收
    弹窗而并入 shell_pids），因此仅按 PID 无法区分「本工具触发的弹窗」与
    「用户另一张工作簿弹出的对话框」——后者会命中 WPS 的 Qt 对话框类而被误点。

    owner 链可区分：本会话弹窗上溯到本会话 main_hwnd；用户另一工作簿的弹窗
    上溯到**另一个** WPS 主窗口（类在 WPS_MAIN_WINDOW_CLASSES 内）。
    """
    try:
        chain = _owner_chain(hwnd)
    except Exception:
        return False
    for h in chain:
        if h == main_hwnd:
            continue
        # B 类【热路径】：该 owner 节点已失效 → 类名 None → 不命中主窗口类 → 跳过，
        # 即「无法证明它属于用户的另一个 WPS 主窗口」，与原 except: continue 等价。
        if _window_class(h) in WPS_MAIN_WINDOW_CLASSES:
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
        title = win32gui.GetWindowText(hwnd).strip()
        if not title:
            return False
        cls = win32gui.GetClassName(hwnd)
        # K11：WPS 文档/外壳主窗口不是弹窗（用户可能同时开着别的工作簿）
        if cls in WPS_MAIN_WINDOW_CLASSES:
            return False
        # 【P0-C ③】可见性闸门：不可见的窗口不可能是阻塞用户的模态框。
        # 与 _try_handle_wps_alert 的判据对齐，避免两条路径标准不一。
        # B 类：可见性查询失败按「可见」放行（fail-open）—— 不可见的窗口不可能是
        # 阻塞性模态框，但反过来把真弹窗静默拦掉会重演 app.Run 挂死，代价更大。
        # 且该判定在下方仍会与标题/类名/会话归属三道闸门求交集，不构成误判。
        with contextlib.suppress(OSError):
            if not win32gui.IsWindowVisible(hwnd):
                return False
        lower_title = title.lower()
        is_wps = any(t in title for t in WPS_ALERT_TITLES)
        is_hint = any(k in lower_title for k in DIALOG_TITLE_KEYWORDS)
        is_qt_dialog = cls in WPS_DIALOG_CLASSES
        # 【P0-C ①】会话归属：owner 链上溯到 main_hwnd 即确定是本会话的弹窗。
        if _belongs_to_session(hwnd, main_hwnd):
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
        # 不再接受 is_hint —— DIALOG_TITLE_KEYWORDS 含「提示 / 完成 / 成功 / 信息」等通用词，
        # 单靠它判定会命中**其它应用**的同名窗口（与 SEC-01 跨应用误操作同源）。
        # 保留 is_qt_dialog 即保留了 F-3 已量化的「owner 链为空的合法 WPS 模态框」场景。
        # 【SEC-03】但若 owner 链指向**另一个** WPS 主窗口（用户另开的工作簿），
        # 即便共用 wps.exe 进程也绝不是本工具触发的弹窗 —— 一票否决。
        if _owned_by_other_wps_main(hwnd, main_hwnd):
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
    for hwnd in _all_top_windows():
        if hwnd == main_hwnd:
            continue
        if pid_set is not None:
            # B 类：查不到 pid → pid=None → 下面的 `pid not in pid_set` 判定为 True
            # → 该窗口被跳过。结果诚实可见，无需另行落盘。
            pid = None
            with contextlib.suppress(OSError):
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid not in pid_set:
                continue
        # B 类：标题/类名任一查不到（枚举后窗口已销毁）→ 该窗口直接跳过。
        # 用「返回 None 表示无数据」而非吞异常，行为与原 except: continue 逐位等价。
        title, cls = _window_text(hwnd), _window_class(hwnd)
        if title is None or cls is None:
            continue
        # K11：WPS 文档/外壳主窗口不是弹窗。用户同时打开的另一张工作簿
        # 标题形如「监测数据表.xlsx - WPS 表格」，会命中 WPS_ALERT_TITLES
        # 而被误点、误关 —— 主窗口类一票否决。
        if cls in WPS_MAIN_WINDOW_CLASSES:
            continue
        # 【2026-09-02 · K11 附带修正】只处理「有标题且可见」的窗口。
        # 真机实测：WPS 外壳进程（wps.exe）会创建大量**无标题的 Qt 辅助窗口**
        # （cls=Qt5QWindowIcon）。原逻辑仅凭窗口类即判定为弹窗并尝试确认，
        # 单轮 E2E 触发 234 次无效点击：日志被刷屏，累计拖慢约 60s，
        # 且存在误操作 WPS 界面元素的风险。
        # 真正会阻塞 app.Run 的模态框必然是**用户可见且带标题**的，
        # 故以此为闸门；与 _is_dialog / _watcher 路径（同样要求非空标题）保持一致。
        if not title or not title.strip():
            continue
        # B 类：可见性查不到按「可见」放行（与 _is_dialog 同款 fail-open 判据，
        # 见该处说明）：拦掉真弹窗的代价（app.Run 永久阻塞）远大于放过一个辅助窗口。
        with contextlib.suppress(OSError):
            if not win32gui.IsWindowVisible(hwnd):
                continue
        # 【2026-09-05 SEC-03 / 判据统一】改用 _is_dialog 作为**唯一**弹窗判据。
        # 此前本函数只按 PID 过滤（而 pid_set 含共享外壳进程 wps.exe —— K11 为不漏收
        # 弹窗而并入 shell_pids），再自行用「标题关键字 or Qt 类」判定：
        #   ① 与 _watcher 路径的 _is_dialog 标准不一致（历史注释已要求对齐而一直未对齐）；
        #   ② 完全没有会话归属校验 —— 实证已对用户**另一张工作簿**的对话框
        #      发过回车 / 鼠标点击 / WM_CLOSE（属替用户做未授权确认）。
        # 统一到 _is_dialog 后，两条路径共用同一套判据（含会话归属 + 排除他人主窗口）。
        # 上方的主窗口类/标题/可见性检查保留为廉价前置过滤，不改变判定结果。
        if not _is_dialog(hwnd, main_hwnd):
            continue
        print(f"发现弹窗：title={title} class={cls}，尝试确认...")
        _record_alert(title, cls, "alert")  # K8：消纳前留痕，供上层判定是否假成功
        if _click_affirmative(hwnd):
            _ssleep(0.3)
            handled = True
            continue
        if _send_keys_to_window(hwnd, ["RETURN"]):
            _ssleep(0.3)
            handled = True
            continue
        if _send_keys_to_window(hwnd, ["SPACE"]):
            _ssleep(0.3)
            handled = True
            continue
        if _click_bottom_center(hwnd):
            _ssleep(0.3)
            handled = True
            continue
        # A 类：WM_CLOSE 是**最后一级**消纳手段（确认按钮 / RETURN / SPACE /
        # 底部中心 四级全败后的兜底）。它失败意味着「已确认这是本会话的阻塞性弹窗，
        # 却一个都没消纳掉」，而 handled 仍返回 False 时上层完全看不出发生过什么 ——
        # 弹窗残留 → app.Run 永久阻塞。必须落盘。
        try:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            _ssleep(0.3)
            handled = True
        except Exception as exc:
            _disk_log(f"! [窗口] WM_CLOSE 兜底关闭失败（弹窗将残留，宏调用可能永久阻塞）："
                      f"hwnd={hwnd} title={title} cls={cls} {exc!r}\n")
    return handled


def estimate_round_seconds(pdf_mode: str = "com", recalc_mode: str = "full") -> float:
    """单轮耗时预估（秒）—— 看门狗动态 deadline 的输入之一（**纯函数**）。

    为什么要"预估"而不是实测：看门狗必须在**跑之前**就拿到 deadline，而单轮真实
    耗时依赖模板大小/表数/是否首次加载，只有跑过才知道。故取保守经验值 ——
    宁可高估（多留弹窗消纳时间），不可低估（提前退出 = 弹窗无人拦 = app.Run 挂死）。

    口径与 run_core 的既有实测记录同源，故 PDF 段按模式分档：
      · dialog：19.8s/份（抢前台，WPS 原生对话框 + UIA 点击）
      · com   ：1.3s/份（COM 直出，无弹窗）
    重算强度只影响固定开销的一部分，此处不再分档（full 与 minimal 的差异已被
    _ROUND_BASE_SECONDS 的宽松取值吸收）—— 高估无副作用。
    """
    _pdf = (str(pdf_mode or "com").strip().lower() == "dialog")
    return float(_ROUND_BASE_SECONDS
                 + (_ROUND_PDF_DIALOG_SECONDS if _pdf else _ROUND_PDF_COM_SECONDS))


def compute_watchdog_deadline(rounds: Any = 1,
                              per_round_seconds: float | None = None,
                              floor_seconds: float | None = None,
                              cap_seconds: float | None = None) -> float:
    """按「轮数 × 单轮预估 + 余量」算出看门狗 deadline（**纯函数**，无副作用）。

    2026-10-06 A3。此前是固定 4h 硬上限，与 K=365 正面冲突（见 DEADLINE_SECONDS
    处注释）；且超限后看门狗静默 break，等于把"弹窗无人消纳"重新打开。

    公式::

        deadline = clamp(rounds * per_round + headroom, floor, cap)

    三道边界各有明确职责：
      · **floor** = 旧行为（4h）。保证"不比改之前更差"：K 小时的任务与从前一致，
        不会因为新公式算出个更小的值而把原本能跑完的任务拒掉。
      · **cap**  = 防"永不超时"。参数异常时没有上限等于退回无超时状态，
        而无超时正是本次要消灭的故障模式（任务永久停在 running）。
      · **headroom** = 覆盖不随轮数线性增长的一次性阶段（打开/配置表/收尾保存）。
    """
    try:
        n = int(rounds)
    except (TypeError, ValueError, OverflowError):
        n = 1
    n = max(n, 1)
    per = float(per_round_seconds) if per_round_seconds else estimate_round_seconds()
    floor = float(floor_seconds) if floor_seconds else float(DEADLINE_FLOOR_SECONDS)
    cap = float(cap_seconds) if cap_seconds else float(DEADLINE_CAP_SECONDS)
    cap = max(cap, floor)                # 参数自相矛盾时以 floor 为准（不制造更紧的限制）
    est = n * per + _DEADLINE_HEADROOM_SECONDS
    return float(min(max(est, floor), cap))


def _watcher(pid_set, main_hwnd, stop_event, deadline_seconds=None):
    """看门狗主循环。

    `deadline_seconds` 为 None 时沿用模块默认（`DEADLINE_SECONDS`，保持既有调用点
    语义不变）；run_core 会按轮数动态算好后传入（2026-10-06 A3）。

    超时**必须留痕**（2026-10-06 A3）：此前 `break` 是完全无声的 —— 用户只会看到
    "任务卡住不动"，而日志里没有任何线索说明弹窗消纳已经在 4 小时前就停了。
    故超时落一条 `_WATCHDOG_EXIT` 记录 + 响亮告警，上层（run_core 收尾）可读取
    并透出到运行摘要/界面事件。
    """
    deadline = float(deadline_seconds) if deadline_seconds else float(DEADLINE_SECONDS)
    start = time.time()
    while not stop_event.is_set():
        if time.time() - start > deadline:
            _record_watchdog_exit(deadline, time.time() - start)
            break
        try:
            _try_handle_wps_alert(main_hwnd, pid_set)
            for hwnd in _enum_top_windows(pid_set):
                if hwnd == main_hwnd:
                    continue
                try:
                    title = win32gui.GetWindowText(hwnd)
                    cls = win32gui.GetClassName(hwnd)
                    # 【P0-C ③】可见性 + 非空标题双闸门，与 _try_handle_wps_alert
                    # 对齐：真机实测 WPS 外壳会创建大量无标题 Qt 辅助窗口，
                    # 单轮 E2E 曾因此触发 234 次无效点击。
                    if not title or not title.strip():
                        continue
                    if not win32gui.IsWindowVisible(hwnd):
                        continue
                    has_btn = _has_button(hwnd)
                    likely = _is_dialog(hwnd, main_hwnd)
                    if DEBUG_WATCHER:
                        print(f"[W] hwnd={hwnd} title={title} class={cls} has_button={has_btn} likely_dialog={likely}")
                    if not has_btn or not likely:
                        continue
                    print(f"看门狗发现弹窗：{title}，尝试点击确定...")
                    _record_alert(title, cls, "watcher")  # K8：同上
                    if _click_affirmative(hwnd):
                        _ssleep(0.3)
                    else:
                        # 2026-10-15（S14）：点击失败原先无记录——「看门狗发现弹窗」
                        # 与「到底点掉没有」之间断链，弹窗残留导致 app.Run 阻塞时
                        # 无法归因（K8 只记录"发现"，不记录"点击结果"）。
                        print(f"[看门狗] 确认按钮点击失败：hwnd={hwnd} title={title} "
                              f"cls={cls}——弹窗可能残留")
                except Exception as e:
                    if DEBUG_WATCHER:
                        print(f"[W] 扫描窗口异常：{e}")
                    continue
        except Exception as e:
            if DEBUG_WATCHER:
                print(f"[W] 看门狗循环异常：{e}")
        _ssleep(0.1)


def _pid_image_name(pid):
    """取进程可执行文件基名（小写），失败返回 None。只读、零副作用。

    优先用 PROCESS_QUERY_LIMITED_INFORMATION（Vista+，同用户进程几乎必成功）；
    失败再退到 GetModuleFileNameEx 所需的更高权限组合。
    """
    if not pid:
        return None
    handle = None
    for access in (_PROCESS_QUERY_LIMITED_INFORMATION,
                   _PROCESS_QUERY_INFORMATION | _PROCESS_VM_READ):
        try:
            handle = win32api.OpenProcess(access, False, int(pid))
            if handle:
                break
        except Exception:
            handle = None
    if not handle:
        return None
    try:
        try:
            path = win32process.GetModuleFileNameEx(handle, 0)
        except Exception:
            return None
        return os.path.basename(path).lower() if path else None
    finally:
        # B 类：关句柄是纯清理动作，映像名此刻已拿到并即将返回；关不掉最多在本次
        # 进程里泄漏一个句柄（下一轮 OpenProcess 照常成功），不影响判定结果。
        with contextlib.suppress(OSError):
            win32api.CloseHandle(handle)


def _is_wps_pid(pid, ref_image=None):
    """K10：判定某 PID 是否归属 WPS。ref_image 为 COM 实例的映像名（真值基准）。"""
    img = _pid_image_name(pid)
    if img is None:
        # 取不到映像名（权限不足 / 进程已退出）——无法证伪。
        # 此处选择**放行**：漏收 WPS 真弹窗的代价是 app.Run 永久阻塞
        # （K8 已发生过一次），风险高于多收一个身份不明的进程。
        return True
    if ref_image and img == ref_image:
        return True
    return img in WPS_IMAGE_NAMES


def _title_matches_workbook(title, names):
    """K10：全名优先 + 最短长度闸门。

    原实现对每个文件名取 `n.split(".")[0][:15]` 直接子串匹配——过短的
    前缀（如 "a.xls" → "a"）会命中大量无关窗口。改为：
      1) 带扩展名的全名命中即算（WPS 标题形如「监测表.xlsx - WPS 表格」）；
      2) 去扩展名前缀仅在长度 ≥ MIN_TITLE_MATCH_LEN 时参与匹配。
    """
    if not title:
        return False
    for n in names:
        if not n:
            continue
        if n in title:
            return True
        base = os.path.splitext(n)[0]
        if len(base) >= MIN_TITLE_MATCH_LEN and base[:15] in title:
            return True
    return False


def _get_wps_pids(app, paths):
    """取本次会话应归属的 WPS 进程号集合（顺带做一次窗口特征清单的升级自检）。

    归属识别按 exe 名 + 模块路径反查（ADR-4 外置特征清单），**不**依赖「窗口标题含
    文件名」—— 标签式 MDI 主框架标题恒为『WPS 表格』，该旧判据实测恒失败，
    会退化成拿不到 PID 而无法区分"本工具开的 WPS"与用户自己开的。

    升级自检每进程只跑一次（``_UPGRADE_CHECK_DONE``）：失败仅落盘留痕、绝不影响
    主流程 —— 但必须留痕，否则"版本漂移预警通道从未建立"会伪装成"WPS 没有弹窗"。
    """
    # 【2026-09-02 · ADR-4 / I1】升级自检：每次进程只探测一次（_UPGRADE_CHECK_DONE
    # 闸门）。本机 WPS 与特征清单登记版本代次不一致时打印提醒 —— 只告警、绝不影响
    # 主流程，任何异常都吞掉。详见 monitor_tool.wps.wps_registry.check_upgrade_warning。
    global _UPGRADE_CHECK_DONE
    if not _UPGRADE_CHECK_DONE:
        _UPGRADE_CHECK_DONE = True
        # A 类：ADR-4（特征清单外置）的全部价值就是「WPS 版本漂移能被看见」。
        # 自检本身抛异常时若静默，等于这条预警通道**从未建立**而用户毫不知情 ——
        # 后续窗口类名/按钮词/标题关键字失配会被当成「WPS 没有弹窗」来解释。
        # 每进程只跑一次，非热路径，直接落盘。
        try:
            check_upgrade_warning()
        except Exception as exc:
            _disk_log(f"! [窗口] WPS 特征升级自检失败（本次运行不再提示版本漂移，"
                      f"窗口特征可能已随 WPS 升级失配）：{exc!r}\n")
    pids = set()
    com_hwnd = None
    visible_hwnd = None
    com_pid = None
    try:
        com_hwnd = app.Hwnd
        _, com_pid = win32process.GetWindowThreadProcessId(com_hwnd)
        if com_pid:
            pids.add(com_pid)
    except Exception:
        com_pid = None
    # K10 真值基准：COM 实例的映像名（被 COM 驱动者按定义即 WPS 本体）
    ref_image = _pid_image_name(com_pid) if com_pid else None
    if DEBUG_WATCHER:
        print(f"[W] COM 实例 pid={com_pid} 映像名={ref_image}")
    names = [os.path.basename(p) for p in paths]
    rejected = {}   # pid -> 映像名，仅用于排障输出
    shell_pids = set()  # K11：拥有 WPS 主窗口的进程（真正渲染 UI 者）

    def _hwnd_pid(h):
        try:
            _, p = win32process.GetWindowThreadProcessId(h)
            return p
        except Exception:
            return None

    def _cb(hwnd, _):
        nonlocal visible_hwnd
        try:
            title = win32gui.GetWindowText(hwnd)
            cls = win32gui.GetClassName(hwnd)
        except Exception:
            return True
        # K11：把「拥有 WPS 主窗口的进程」纳入作用域。COM 实例（et.exe）
        # 往往不可见，UI 与弹窗由外壳进程（wps.exe）承载；只盯 COM 实例
        # 会漏收弹窗，重演 app.Run 永久阻塞。
        if cls in WPS_MAIN_WINDOW_CLASSES:
            spid = _hwnd_pid(hwnd)
            if spid and _is_wps_pid(spid, ref_image):
                shell_pids.add(spid)
        if not _title_matches_workbook(title, names):
            return True
        pid = _hwnd_pid(hwnd)
        if not pid:
            return True
        if not _is_wps_pid(pid, ref_image):
            # K10：非 WPS 进程（Excel / LibreOffice / 资源管理器…）一律排除，
            # 否则看门狗会在它的窗口上点「确定」/ 发 WM_CLOSE。
            rejected[pid] = _pid_image_name(pid) or "<unknown>"
            if DEBUG_WATCHER:
                print(f"[W] K10 排除非 WPS 进程 pid={pid} img={rejected[pid]} title={title}")
            return True
        pids.add(pid)
        if visible_hwnd is None:
            visible_hwnd = hwnd
        return True

    # A 类：EnumWindows 失败 ⇒ pids 只能包含 COM 实例自己的 pid，**看门狗作用域
    # 被静默缩小**（外壳 wps.exe 承载的弹窗会全部漏收）。这正是 K11 要根治的
    # app.Run 永久阻塞，且与「本次只匹配到一个 WPS 窗口」在返回值上不可区分。
    # 每个进程只调一次，非热路径，直接落盘。
    try:
        win32gui.EnumWindows(_cb, None)
    except Exception as exc:
        _disk_log(f"! [窗口] 枚举顶层窗口失败，看门狗 PID 作用域可能不完整"
                  f"（WPS 外壳进程的弹窗会漏收）：{exc!r}\n")
    # K11：并入外壳进程，使看门狗覆盖真正承载 UI/弹窗的 WPS 进程
    pids |= shell_pids
    if rejected:
        imgs = sorted({str(v) for v in rejected.values()})
        print("看门狗：已按进程归属排除 %d 个非 WPS 窗口（%s），避免跨应用误操作"
              % (len(rejected), "、".join(imgs)))
    main_hwnd = visible_hwnd if visible_hwnd else com_hwnd
    return pids, main_hwnd


def _dump_windows_snapshot(tag=""):
    """调试辅助：打印当前所有可见顶层窗口标题，帮助定位“找不到导出对话框”的根因。"""
    print("=== 窗口快照%s ===" % ((f"（{tag}）") if tag else ""))
    rel = []
    def _cb(hwnd, _):
        # B 类：单个窗口查不到标题/可见性（枚举后已销毁）→ 跳过，无影响。
        title = _window_text(hwnd)
        if title is None:
            return True
        vis = False
        with contextlib.suppress(OSError):
            vis = win32gui.IsWindowVisible(hwnd)
        if vis and title:
            rel.append(title)
        return True
    # A 类：本函数是「未识别到导出对话框」时的**诊断证据**（export_pdf_via_wps_ui
    # 抛错前调用）。枚举失败却继续往下走，会打印「未发现含 pdf/输出/导出/打印/wps
    # 的窗口」——把用户指向错误方向（以为是 WPS 没弹窗，其实是根本没扫到）。
    try:
        win32gui.EnumWindows(_cb, None)
    except Exception as exc:
        _disk_log(f"! [窗口] 窗口快照枚举失败（下列「未发现相关窗口」的结论不可信，"
                  f"别据此判断 WPS 是否弹窗）：{exc!r}\n")
    hits = [t for t in rel if any(k in t.lower() for k in
                                   ["pdf", "输出", "导出", "打印", "export", "wps"])]
    fg_title = None
    with contextlib.suppress(OSError):
        fg_title = win32gui.GetWindowText(win32gui.GetForegroundWindow())
    if fg_title is None:
        fg_title = ""
    for t in hits:
        print("  [相关]{} {}".format(" <前台>" if t == fg_title else "", t))
    if not hits:
        print("  （未发现含 pdf/输出/导出/打印/wps 的窗口）")
    print("  共 %d 个可见窗口，其中相关 %d 个。" % (len(rel), len(hits)))
    print("=== 快照结束 ===")
