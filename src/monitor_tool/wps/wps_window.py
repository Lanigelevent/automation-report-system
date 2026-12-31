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

from monitor_tool.utils.applog import app_logger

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
from monitor_tool.wps.wps_deadline import _DEADLINE_HEADROOM_SECONDS as _DEADLINE_HEADROOM_SECONDS
from monitor_tool.wps.wps_deadline import _ROUND_BASE_SECONDS as _ROUND_BASE_SECONDS
from monitor_tool.wps.wps_deadline import _ROUND_PDF_COM_SECONDS as _ROUND_PDF_COM_SECONDS
from monitor_tool.wps.wps_deadline import _ROUND_PDF_DIALOG_SECONDS as _ROUND_PDF_DIALOG_SECONDS
from monitor_tool.wps.wps_deadline import DEADLINE_CAP_SECONDS as DEADLINE_CAP_SECONDS
from monitor_tool.wps.wps_deadline import DEADLINE_FLOOR_SECONDS as DEADLINE_FLOOR_SECONDS

# 2026-12-31 A4d：看门狗时限常量/估算纯函数抽到 wps_deadline.py（纯搬移，显式再导出）
from monitor_tool.wps.wps_deadline import DEADLINE_SECONDS as DEADLINE_SECONDS
from monitor_tool.wps.wps_deadline import compute_watchdog_deadline as compute_watchdog_deadline
from monitor_tool.wps.wps_deadline import estimate_round_seconds as estimate_round_seconds

# 【2026-09-02 · ADR-4 / 债 I1】WPS 窗口特征数据（按钮词/类名/标题关键字/映像名等）
# 的唯一权威源是 monitor_tool.wps.wps_registry（版本化 profile）；本模块只做绑定，
# 见下方「WPS 窗口特征绑定区」。
from .wps_registry import DEFAULT_PROFILE, check_upgrade_warning, get_features

# ---- COM 依赖（缺失则本模块优雅降级，HAS_COM=False） ----
try:
    import win32api
    import win32con as win32con
    import win32gui
    import win32process
    HAS_COM = True
except Exception as _e:
    HAS_COM = False
    app_logger.info(f"[警告] 未安装 pywin32，WPS 自动化将不可用：{_e}")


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


# 2026-12-31 A4u：窗口枚举/弹窗识别/点击交互实现抽到 wps_window_ui.py（显式再导出）
from monitor_tool.wps.wps_window_ui import _all_top_windows as _all_top_windows
from monitor_tool.wps.wps_window_ui import _belongs_to_session as _belongs_to_session
from monitor_tool.wps.wps_window_ui import _bring_to_front as _bring_to_front
from monitor_tool.wps.wps_window_ui import _children as _children
from monitor_tool.wps.wps_window_ui import _click_affirmative as _click_affirmative
from monitor_tool.wps.wps_window_ui import _click_bottom_center as _click_bottom_center
from monitor_tool.wps.wps_window_ui import _click_control as _click_control
from monitor_tool.wps.wps_window_ui import _enum_top_windows as _enum_top_windows
from monitor_tool.wps.wps_window_ui import _find_affirmative_controls as _find_affirmative_controls
from monitor_tool.wps.wps_window_ui import _has_button as _has_button
from monitor_tool.wps.wps_window_ui import _is_dialog as _is_dialog
from monitor_tool.wps.wps_window_ui import _is_negative_button as _is_negative_button
from monitor_tool.wps.wps_window_ui import _owned_by_other_wps_main as _owned_by_other_wps_main
from monitor_tool.wps.wps_window_ui import _owner_chain as _owner_chain
from monitor_tool.wps.wps_window_ui import _send_keys_to_window as _send_keys_to_window
from monitor_tool.wps.wps_window_ui import _try_handle_wps_alert as _try_handle_wps_alert
from monitor_tool.wps.wps_window_ui import _window_class as _window_class
from monitor_tool.wps.wps_window_ui import _window_text as _window_text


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
    app_logger.info("! 看门狗超时退出（已运行 %.0f 秒 > 上限 %.0f 秒）：%s"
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
                        app_logger.info(f"[W] hwnd={hwnd} title={title} class={cls} has_button={has_btn} likely_dialog={likely}")
                    if not has_btn or not likely:
                        continue
                    app_logger.info(f"看门狗发现弹窗：{title}，尝试点击确定...")
                    _record_alert(title, cls, "watcher")  # K8：同上
                    if _click_affirmative(hwnd):
                        _ssleep(0.3)
                    else:
                        # 2026-10-15（S14）：点击失败原先无记录——「看门狗发现弹窗」
                        # 与「到底点掉没有」之间断链，弹窗残留导致 app.Run 阻塞时
                        # 无法归因（K8 只记录"发现"，不记录"点击结果"）。
                        app_logger.info(f"[看门狗] 确认按钮点击失败：hwnd={hwnd} title={title} "
                              f"cls={cls}——弹窗可能残留")
                except Exception as e:
                    if DEBUG_WATCHER:
                        app_logger.info(f"[W] 扫描窗口异常：{e}")
                    continue
        except Exception as e:
            if DEBUG_WATCHER:
                app_logger.info(f"[W] 看门狗循环异常：{e}")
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
        app_logger.info(f"[W] COM 实例 pid={com_pid} 映像名={ref_image}")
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
                app_logger.info(f"[W] K10 排除非 WPS 进程 pid={pid} img={rejected[pid]} title={title}")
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
        app_logger.info("看门狗：已按进程归属排除 %d 个非 WPS 窗口（%s），避免跨应用误操作"
              % (len(rejected), "、".join(imgs)))
    main_hwnd = visible_hwnd if visible_hwnd else com_hwnd
    return pids, main_hwnd


def _dump_windows_snapshot(tag=""):
    """调试辅助：打印当前所有可见顶层窗口标题，帮助定位“找不到导出对话框”的根因。"""
    app_logger.info("=== 窗口快照%s ===" % ((f"（{tag}）") if tag else ""))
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
        app_logger.info("  [相关]{} {}".format(" <前台>" if t == fg_title else "", t))
    if not hits:
        app_logger.info("  （未发现含 pdf/输出/导出/打印/wps 的窗口）")
    app_logger.info("  共 %d 个可见窗口，其中相关 %d 个。" % (len(rel), len(hits)))
    app_logger.info("=== 快照结束 ===")
