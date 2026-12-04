"""App 主窗口（GUI 协调器）：组装各面板、运行流程、状态反馈。"""

from __future__ import annotations

import datetime
import os
import platform
import queue
import re
import sys
import threading
import time
import tkinter as tk
import traceback
import types
from tkinter import filedialog, messagebox, ttk
from typing import Any

from monitor_tool.core import run_params
from monitor_tool.core.com_support import HAS_COM, pythoncom
from monitor_tool.core.config_io import (
    _all_config_fields,
    _config_defaults,
    save_full_config,
)
from monitor_tool.core.config_validate import clean_config_values, random_params_problem
from monitor_tool.core.constants import (
    _DATE_RE,
    CONFIG_SCHEMA,
    GEN_SETTINGS_FIELDS,
    KNOWN_DATA_SHEETS,
    RANDOM_PARAM_DOMAIN,
)
from monitor_tool.core.constants import ROUNDS_MAX as _ROUNDS_MAX
from monitor_tool.core.date_plan import parse_date_list
from monitor_tool.core.macro_patch import (
    AUTO_BACKUP_KEEP,
    _auto_discover_template,
)
from monitor_tool.core.random_inject import (
    _fmt_num,
    coerce_param_input,
)
from monitor_tool.core.run_core import RunConfig, run_core
from monitor_tool.core.settings import load_settings, save_settings
from monitor_tool.core.ui_prefs import (
    is_first_run,
    log_height,
    should_auto_load,
    should_hint_expanded,
)
from monitor_tool.ui import backup_dialog

# 【v2 外观】模块本身（而非其常量）——切主题要调用 set_mode / next_mode / mode_label。
# 不可用 `from ... import mode`：那会把函数按值绑定，且与上面的常量名混淆。
from monitor_tool.ui import theme as theme_mod
from monitor_tool.ui.theme import (
    COLOR_ACCENT,
    COLOR_ACCENT_UNKNOWN,
    # v2 追加：深色横幅三件套 + 前景蓝 + 未识别色条
    COLOR_BANNER_BG,
    COLOR_BANNER_FG,
    COLOR_BANNER_MUTED,
    COLOR_BG,
    COLOR_CARD,
    COLOR_CARDLINE,
    COLOR_DANGER,
    COLOR_HEADER,
    COLOR_HEADER_PILL,
    COLOR_LINE,
    COLOR_MUTED,
    COLOR_ON_PRIMARY,
    COLOR_PRIMARY,
    COLOR_SUCCESS,
    COLOR_TEXT,
    COLOR_WARNING,
    FONT_BASE,
    FONT_FAMILY,
    FONT_LABEL,
    FONT_SECTION,
    FONT_SMALL,
    FONT_TITLE,
    KIND_STYLE,
)
from monitor_tool.ui.widgets import _enable_drop_target, _get_app_version
from monitor_tool.utils.log import _disk_log, _log_tag, sanitize_path

# 日志重定向族已迁 utils/log_redirect.py（2026-10-08 R3）
from monitor_tool.utils.log_redirect import _stamp_line, _StampedRedirector
from monitor_tool.utils.paths import _resolve_base_dir
from monitor_tool.wps.wps_automation import MACRO_DEFAULT, SWITCH_KEYWORD

# 2026-09-02（I4/ADR-2）：HERE 原自 core.constants 间接取得（constants 曾为取路径
# 连带 import threading/os）。路径-运行态归消费方属地解析：本模块顶层解析一次，
# 供日志目录拼接与模板自动发现基准（_auto_discover）使用。
HERE = _resolve_base_dir()
from monitor_tool.app_helpers import (
    PAGE_GUTTER,
    SECTION_GAP,
    _apply_style,
    _cat_description,
    _do_load,
    _friendly_error,
    _label_maps,
    _open_folder,
    _section,
    _section_header,
    _startup_wps_missing,
    _tooltip,
)


def _geometry_size_ok(geom: str, min_w: int, min_h: int) -> bool:
    """判断保存的 geometry 字符串是否仍适用于当前 DPI（升级兼容闸门）。

    旧版本（DPI 不感知时代）保存的 ``1000x860`` 之类尺寸，在启用 DPI 感知后
    单位语义已变（像素 = 物理像素），直接套用会让窗口在高缩放屏上明显偏小。
    故要求其尺寸不小于当前换算后的最小尺寸，否则视为过期、退回默认值。
    解析失败时保守返回 True（沿用旧行为，不因格式怪异就丢弃用户偏好）。
    """
    try:
        head = str(geom).split("+")[0]
        w_s = head.partition("x")[0]
        h_s = head.partition("x")[2].split("-")[0]
        return int(w_s) >= int(min_w) and int(h_s) >= int(min_h)
    except Exception:
        return True


def _log_thread_exc(tag: str, exc: BaseException) -> None:
    """工作线程异常完整堆栈落盘（可观测性修复，新视角审查②🟠）。

    主线程崩溃钩子（app.py 三处 ``sys.excepthook``/``tk.Tk.report_callback_exception``）
    只覆盖**未捕获**异常；工作线程主动捕获处此前仅回传 ``str(e)`` —— 堆栈永不落盘，
    用户拿着失败截图却无堆栈可追。此处统一把完整 traceback 经唯一落盘口 ``_disk_log``
    写出（``_disk_log`` 内部已脱敏绝对路径/用户名）。放在模块级、不依赖 ``self``，
    便于各工作线程闭包直接调用（读取线程 ``_work``、运行线程 ``_run_thread``）。"""
    try:
        _disk_log("! [{}] 工作线程异常：{}\n{}".format(tag, exc, "".join(traceback.format_exc())))
    except Exception:  # noqa: S110 - _log_thread_exc 的落盘兜底，落盘已试过
        pass


# 逐轮轮数上限已收敛为单一源 `core.constants.ROUNDS_MAX`（2026-09-25），
# 供 Web `_clean_run_params` 同口径钳制；此处仅 re-export 保持既有引用不变。
ROUNDS_MAX = _ROUNDS_MAX
# 读取模板的看门狗超时（毫秒）：超时仅解除按钮锁定并提示，不强行中断后台线程
LOAD_WATCHDOG_MS = 120000
# 运行期"疑似卡住"告警阈值（毫秒）：超过该时长无任何进度更新即提示用户检查 WPS 弹窗
RUN_STALL_WARN_MS = 300000
# 看门狗轮询间隔（毫秒）：首次告警在 RUN_STALL_WARN_MS 后，之后按此间隔复核是否恢复进度
RUN_WATCHDOG_POLL_MS = 30000
# 【U-4 · 2026-11-11 真实用户模拟】等待心跳：超过此时长仍无进度、但未到告警阈值时，
# 每轮轮询给一条「程序还活着」的日志 —— 用户不会在 300 秒里以为程序死了去杀进程。
RUN_HEARTBEAT_AFTER_MS = 60000


class App:
    """Tkinter 主窗口协调器：组装界面、收集/校验配置、调度后台运行与状态反馈。"""
    def __init__(self, root: tk.Tk) -> None:
        """初始化全部状态变量（Tk 变量/缓存/忙态标志），构建界面后自动发现并读取上次汇总表。"""
        self.root = root
        self.template_path = tk.StringVar()  # 汇总表（数据源，原「模板」）
        self.daily_path = tk.StringVar()      # 日报表（报告文件，引用汇总表）
        self.pdf_path = tk.StringVar()        # 导出 PDF 路径（留空=日报表同名同目录）
        self.export_pdf = tk.BooleanVar(value=True)       # 运行后自动导出日报表 PDF
        self.pdf_append_date = tk.BooleanVar(value=True)  # PDF 文件名追加查询日期(天气查询)
        # PDF 导出方式：dialog=WPS 原生「输出为PDF」对话框（保守默认，与手动导出结构一致）；
        #               com=COM ExportAsFixedFormat 直出（无弹窗、不抢焦点，已验证与手工导出结构等价）
        self.pdf_mode = tk.StringVar(value="com")
        # 联动刷新强度（执行期参数，不写回模板 _WeatherConfig）：
        #   full=app.CalculateFull()+RefreshAll(最稳); auto=仅 RefreshAll; minimal=跳过主动重算(最快,依赖WPS自动重算)
        self.recalc_mode = tk.StringVar(value="full")
        # 各阶段等待时间(s)乘数（执行期参数）：0.3=加速(已验证等价), 1.0=默认
        self.sleep_scale = tk.StringVar(value="1.0")
        self.rounds = tk.StringVar(value="1")             # 逐轮轮数 K：循环「追加下一期 + （可选）导出PDF」的次数
        self.vars = {}          # 配置键 -> BooleanVar/StringVar
        self.field_widgets = {} # 配置键 -> (输入控件, 所在标签页标题)（P1-1 错误定位用）
        self._cur_field_tab = None  # _add_field 渲染时所在的标签页（渲染期临时上下文）
        self.sheet_vars = {}    # 工作表名 -> BooleanVar
        # 【P1 trace 泄漏】每张表卡片的 (Tk 变量, trace id) 回撤句柄。
        # 不登记就没有"解绑入口"：trace 挂在 Tk 变量上，不随控件 destroy 而解除，
        # 闭包又反向钉住已销毁控件 → 每次重建卡片都泄漏一轮（实测 6 张表×10 轮：6→60）。
        self._sheet_traces = []  # [(var, trace_id)]
        self.switches = {}       # 工作表开关 {name: bool}（读取模板后填充，先初始化避免脆弱依赖）
        self.config_mode = tk.StringVar(value="core")   # P1 配置分层：core=仅执行开关；advanced=全显示
        self._schema_tab_outer = {}   # tab 标题 -> Notebook 直接子框架（用于 hide/show 高级页）
        self.random_vars = {}   # 工作表名 -> {token: StringVar}（随机参数输入）
        self.cur_random = {}    # 工作表名 -> {token: value}（模板当前值，读自公式）
        self._wb = None         # 当前模板 wb 对象（读取期间临时持有，完成后置空）
        self._detected = []     # 当前模板检测到的数据表清单（排除配置/辅助表）
        self._specs = {}        # 工作表名 -> (spec, family_desc) 缓存，避免重复扫描
        self._loading = False   # 读取模板进行中（防重入 + 按钮忙态）
        self.read_btn = None    # 读取配置按钮（忙态时禁用）
        self.save_btn = None    # 保存配置按钮
        self.rescan_btn = None  # 重新扫描模板按钮
        self.running = False
        self._run_started_at = 0.0   # 本次运行的起点（time.time），运行结束分隔头算耗时用
        self._cancel = threading.Event()  # 运行期停止指令（由「停止」按钮置位）
        # 【2026-09-02 UAT 场景B发现】Python 3.14 tkinter 强化了线程限制：
        # 工作线程直接调用 root.after() 会抛 RuntimeError（最小复现 5/5 ERR），
        # 导致 运行完成回调/进度回调/日志刷新/读取配置回调 全部静默失效——
        # 数据落了盘但界面永远卡在「运行中…」、运行按钮永锁。
        # 根因修法：工作线程一律只往线程安全队列投递 UI 事件，
        # 主线程由 _drain_ui_queue 周期取件派发（唯一的 Tk 触点在主线程）。
        self._ui_q: queue.Queue[tuple] = queue.Queue()
        # 【2026-09-17 修复 · 关闭时 Tcl 报错】接管 root.destroy，使**任何**销毁路径
        # （用户点 X 走 _on_close、测试/UAT 脚本直接 root.destroy()、异常兜底）都先
        # 取消周期派发任务的 after 定时器。
        # 根因：Tcl 的 after 在解释器销毁后仍会触发，而对应命令已随解释器一并移除
        #   → 输出 `invalid command name "..._drain_ui_queue"`（实测于 UAT 输出）。
        # 只在 _on_close 里取消盖不住绕过它的路径：仓库内实测有 7 个脚本直接调
        #   root.destroy()。把清理挂到 destroy 本身，才是与生命周期绑定的解法。
        self._orig_root_destroy = root.destroy

        def _destroy_cleanup() -> None:
            """销毁前统一清理，再执行原始 destroy（幂等、绝不抛错）。"""
            self._cancel_drain()
            self._cancel_theme_poll()
            try:
                self._orig_root_destroy()
            except Exception:  # noqa: S110 - 销毁钩子自身兜底，不得冒泡
                pass
        try:
            root.destroy = _destroy_cleanup      # type: ignore[method-assign]
        except Exception:  # noqa: S110 - 猴补 destroy 失败则退回原行为
            pass
        # 【v2 外观】必须在 _build_ui 之前定档：_build_ui → _apply_style 会把令牌
        # 写进 ttk 样式与各控件，而令牌是"取值时才解析"的，此刻定档即全局生效。
        # 读盘失败 / 值非法一律回落「跟随系统」——不静默变黑，也不阻断启动。
        try:
            _saved_theme = str(load_settings().get("ui_theme") or theme_mod.MODE_SYSTEM).strip()
        except Exception:
            _saved_theme = theme_mod.MODE_SYSTEM
        if _saved_theme not in theme_mod.MODES:
            _saved_theme = theme_mod.MODE_SYSTEM
        try:
            theme_mod.set_mode(_saved_theme)
        except Exception:
            _saved_theme = theme_mod.MODE_SYSTEM
            theme_mod.set_mode(_saved_theme)
        self.ui_theme = _saved_theme
        # 上一次看到的系统明暗（用于轮询比对，避免无变化时重建界面）
        self._sys_theme_seen = theme_mod.system_mode()
        self._theme_after_id = None
        self._build_ui()
        # 【P1 日志可追溯】启动分隔头必须在任何业务日志之前落盘，否则用户回传的
        # 日志无法回答"哪次启动 / 哪个版本"。放在 _build_ui 之后是刻意的：
        # 此刻日志控件已就绪，头信息能同时进界面与磁盘。
        self._log_session_start()
        self._auto_discover()
        # 【2026-09-17 修复 · 关闭时 Tcl 报错】周期任务的 after 句柄必须留档：
        # 窗口 destroy 后，Tcl 事件队列里**已排定**的 after 回调仍会被执行，而
        # 对应命令已随解释器销毁 → 输出 `invalid command name "..._drain_ui_queue"`
        # （源码运行时污染控制台与 UAT 输出；exe 无控制台故用户不可见）。
        # 保存句柄后由 _on_close 显式 after_cancel，从源头取消，而不是靠异常兜底。
        self._drain_after_id = self.root.after(80, self._drain_ui_queue)
        # 【v2 外观】「跟随系统」档的系统主题轮询（4s；非 system 档内部直接跳过）
        self._theme_after_id = self.root.after(4000, self._poll_system_theme)

    def _log_session_start(self) -> None:
        """写一行启动分隔头：版本号 + ISO 时间 + 运行环境（P1：日志可追溯）。

        运维链路里最贵的一环是"用户把 logs/ 发回来"：日志会轮转（8MB×4 片），
        同一份文件里混着多天、多个 exe 版本的记录。没有版本/时间/会话边界，
        就无法判断"哪次运行、哪个版本、持续多久"。
        """
        try:
            ver = _get_app_version()
        except Exception:
            ver = "unknown"
        try:
            exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
        except Exception:
            exe = "?"
        self._log("===== 启动 v{} | {} | py={} | os={} | exe={} | pid={} =====\n".format(ver, datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                     sys.version.split()[0], platform.platform(), exe, os.getpid()))

    def _drain_ui_queue(self) -> None:
        """主线程周期任务：取空 UI 事件队列并派发。

        事件格式（put 端均为工作线程，禁止直接触 Tk）：
          ("log", s)                追加运行日志（落盘已由 put 端完成）
          ("progress", done, total, msg)
          ("done", ok[, err[, summary[, level]]])
                                    运行收尾（err 非 None 时弹错误框；
                                    summary 为运行结果摘要文本，level 决定弹窗基调）
          ("finish_load", result)   读取配置收尾
        """
        try:
            while True:
                try:
                    item = self._ui_q.get_nowait()
                except queue.Empty:
                    break
                # 【P1 修法】旧实现用一个 `except Exception: pass` 罩住整个派发分支：
                # _finish_load（重建卡片/恢复按钮态）与 _on_run_done（running=False、
                # 解锁全部按钮）的任何异常，表现都是「永久忙态 + 无弹窗 + 无日志」——
                # 与本项目 2026-09-02 UAT 踩过的"静默失效"同源。
                # 现把"不拖垮队列"与"必须留痕"解耦：异常**只**罩单个事件的处理，
                # 且必须落盘留痕（含事件类型）；finally 里的 after 重排不受影响。
                kind = "?"
                try:
                    kind = item[0]
                    if kind == "log":
                        self._append_log_line(item[1])
                    elif kind == "progress":
                        self._set_progress(item[1], item[2], item[3])
                    elif kind == "done":
                        ok = item[1]
                        err = item[2] if len(item) > 2 else None
                        summary = item[3] if len(item) > 3 else None
                        level = item[4] if len(item) > 4 else "ok"
                        if not ok and err is not None:
                            # 【2026-09-06 双向验证修复】失败路径也必须展示结构化摘要：
                            # 此前 fatal_err（部分轮失败）只弹一行 err，摘要被丢弃——
                            # "已成功前 N 轮"的信息只在日志里，弹窗层不可见。
                            _txt = f"宏执行出错：{err}\n\n请查看下方运行日志了解详情。"
                            if summary:
                                _txt += f"\n\n―――― 运行结果摘要 ――――\n{summary}"
                            messagebox.showerror("运行失败", _txt)
                        elif summary:
                            self._show_run_summary(summary, level)
                        self._on_run_done(ok)
                    elif kind == "finish_load":
                        self._finish_load(item[1])
                    else:
                        _disk_log(f"! UI 事件派发：未知事件类型 {kind!r}（已忽略）\n")
                except Exception as _e:
                    # 留痕三重保险：磁盘日志（可回传）+ 界面一行 + 控制台。
                    # 留痕自身再失败也不能冒泡，否则会打断下方 finally 的周期重排。
                    try:
                        _disk_log(f"! UI 事件派发失败 kind={kind}：{type(_e).__name__} -> {_e}\n")
                        _disk_log("".join(traceback.format_exc()) + "\n")
                        self._append_log_line(f"! 界面更新异常（kind={kind}）：{_e}（详见日志）\n")
                    except Exception:  # noqa: S110 - 留痕块自身失败，落盘已试过
                        pass
                    try:
                        sys.stderr.write(f"[ui-queue] kind={kind} {type(_e).__name__}: {_e}\n{traceback.format_exc()}")
                    except Exception:  # noqa: S110 - stderr 已指向 devnull，写入无处可去
                        pass
                    # done 事件异常时兜底解锁：否则按钮永久锁死、进度条不消失。
                    # _on_run_done 首句即置 running=False，二次调用是幂等的。
                    if kind == "done":
                        try:
                            self._on_run_done(False)
                        except Exception:  # noqa: S110 - 兜底解锁再失败已无路可走
                            pass
        finally:
            # 周期任务必须无条件续排：异常已被上面逐个事件吞掉，这里只管不中断。
            try:
                self._drain_after_id = self.root.after(80, self._drain_ui_queue)
            except Exception:  # noqa: S110 - finally 必须无条件续排，不得打断
                pass        # 窗口已销毁：停止派发循环

    def _append_log_line(self, s: str) -> None:
        """主线程内追加一行运行日志（按级别着色）；控件已销毁时静默。"""
        try:
            self.log.configure(state="normal")
            tag = _log_tag(s)
            self.log.insert(tk.END, s, tag)
            self.log.see(tk.END)
            self.log.configure(state="disabled")
        except Exception:  # noqa: S110 - 控件已销毁；_log 随后仍会落盘
            pass

    def _ui_scale(self) -> float:
        """返回「当前 DPI / 96」的缩放系数，用于把**像素**尺寸换算到当前显示环境。

        仅在启用进程 DPI 感知后才有必要（见 :meth:`_build_ui` 中窗口尺寸的说明）：
        DPI 感知下 Tk 的像素 = 物理像素，200% 缩放屏上同样的像素数视觉上只有一半。
        字体是「点」单位，Tk 已自动按 DPI 换算，**不需要**也不应该走本系数。

        取值下限 1.0（低 DPI 屏保持原样）、上限 4.0（防异常 DPI 把窗口撑爆）。
        """
        try:
            dpi = self.root.winfo_fpixels("1i")   # 每英寸像素数
            if dpi and dpi > 0:
                return max(1.0, min(float(dpi) / 96.0, 4.0))
        except Exception:  # noqa: S110 - 取 DPI 失败按 1.0 兜底，属常态
            pass
        return 1.0

    def _dl_refresh(self, *_a: Any) -> None:
        """日期清单实时识别摘要：P2-2。

        由 _build_ui 的嵌套闭包提升为 App 方法（2026-10-08 R3 第 3 步）；
        trace 回调为 self._dl_refresh 绑定方法。"""
        val = self.vars["GEN_DATE_LIST"].get().strip()
        if not val:
            self._dl_hint.configure(
                text="留空 = 按上方期数/间隔连续生成；填入日期后此处实时显示识别结果。",
                foreground=COLOR_MUTED)
            return
        hits = _DATE_RE.findall(val)
        if not hits:
            self._dl_hint.configure(
                text="⚠ 未识别到任何合法日期（支持 YYYY-MM-DD / YYYY/MM/DD / YYYY年M月D日）",
                foreground=COLOR_WARNING)
            return
        valid = []
        for y, m, d in hits:
            try:
                datetime.datetime(int(y), int(m), int(d))
                valid.append("%s-%02d-%02d" % (y, int(m), int(d)))
            except ValueError:  # 已登记豁免：非法日历日期按无效处理，属正常输入，不逐条落盘
                pass
        if not valid:
            self._dl_hint.configure(
                text="⚠ 日期格式可识别但均非有效日历日期（如 2026-02-30），运行校验将拦截。",
                foreground=COLOR_DANGER)
            return
        msg = "已识别 %d 个日期：%s ～ %s" % (len(valid), valid[0], valid[-1])
        if len(valid) < len(hits):
            msg += "（另有 %d 个无效日期将被忽略）" % (len(hits) - len(valid))
        self._dl_hint.configure(text=msg, foreground=COLOR_MUTED)

    def _run_summary_refresh(self, *_a: Any) -> None:
        """U-7：把当前运行参数压成一行常驻摘要（纯展示，不改任何值）。"""
        lbl = getattr(self, "_run_summary_lbl", None)
        if lbl is None:
            return
        try:
            _cnt = len(parse_date_list(self.vars["GEN_DATE_LIST"].get()).valid)
            lbl.configure(text=run_params.format_run_summary(
                self.vars["GEN_PERIODS"].get(), self.vars["GEN_INTERVAL_DAYS"].get(),
                self.vars["GEN_START_DATE"].get(), self.rounds.get(), _cnt))
        except Exception as _e:  # noqa: BLE001 - 摘要刷新失败不得影响输入
            _disk_log("! 运行参数摘要刷新失败：%s -> %s\n" % (type(_e).__name__, _e))

    def _build_ui(self) -> None:
        """构建主窗口全部区块：横幅、文件区、PDF 区、标签页、生成设置、执行区与日志区。"""
        _apply_style()
        self.root.title("监测数据自动添加工具")
        # 【v2 外观】根窗口底色也走令牌：默认是系统色（SystemButtonFace），
        # 暗色下拖动/缩放窗口时会露出系统浅灰边，与"只换一半"是同一类缺陷。
        try:
            self.root.configure(bg=COLOR_BG)
        except Exception:  # noqa: S110 - root 配色失败仅影响观感
            pass
        # ---- 窗口尺寸：按 DPI 换算【2026-09-05 修复】----
        # 启用进程 DPI 感知后（v2026.9.2.2045，为根治高缩放/高分辨率模糊），
        # Tk 的「像素」单位变为**物理像素**：在 200% 缩放的屏上（实测本机 tk scaling
        # 由 1.333 变为 2.667，即 192 DPI），geometry("1000x820") 的视觉大小只有原先的一半
        # （原先 DPI 不感知时由 Windows 位图拉伸放大），甚至会突破 minsize(820,640)，
        # 表现为「窗口莫名变小、控件挤在一起」。
        # 故凡以**像素**给出的尺寸（窗口尺寸 / 最小尺寸 / 对话框尺寸）都需按 DPI/96 换算，
        # 才能在各缩放比下保持一致的视觉大小。
        # 字体以「点」为单位，Tk 已按真实 DPI 自动换算（10pt 在任何缩放比下都是正确物理大小），
        # 因此**不要**去动字体、也不要去动 tk scaling（那会让字号失真）。
        _s = self._ui_scale()
        _W, _H = int(1000 * _s), int(820 * _s)
        _MW, _MH = int(820 * _s), int(640 * _s)
        self.root.geometry("%dx%d" % (_W, _H))
        # P3：恢复上次窗口尺寸；首次启动（无记录）则居中，常见分辨率下都规整。
        # 升级兼容：旧版本保存的 geometry 是「DPI 不感知」时代的单位，在当前 DPI 下会偏小，
        # 故仅当它不小于换算后的最小尺寸时才采用（否则退回默认并居中，关闭时自愈）。
        _restored = False
        try:
            g = load_settings().get("geometry")
            if g and _geometry_size_ok(g, _MW, _MH):
                self.root.geometry(g)
                _restored = True
        except Exception:  # noqa: S110 - geometry 读取失败走默认即可
            pass
        if not _restored:
            self.root.update_idletasks()
            _w, _h = self.root.winfo_width(), self.root.winfo_height()
            _sw, _sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.geometry("+%d+%d" % (max(0, (_sw - _w) // 2),
                                           max(0, (_sh - _h) // 2)))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.minsize(_MW, _MH)
        # 不再硬编码 tk scaling，交由 Windows 系统 DPI 自动处理（避免 HiDPI 屏 UI 过大）

        self._build_layout_skeleton()
        self._build_banner()
        self._build_hint()
        self._build_template_area()
        self._build_daily_area()
        self._build_run_param_area()
        self._build_config_mode_row()
        self._build_notebook()
        self._build_pdf_area()
        self._build_exec_bar()
        # ---- 日志区已移至布局骨架处（吸附执行条上方，见 P1-4）----

    def _build_layout_skeleton(self) -> None:
        """布局骨架 + 可滚动容器 + 日志区固定骨架（由 _build_ui 一次性调用）。"""
        # ---- 布局骨架【2026-09-02 UAT-3 根治】----
        # 1080p 屏可用高度约 1040 < 面板内容需求 1355：原先运行按钮条排在
        # expand 的 Notebook 之后，pack 腔体耗尽即不映射 → 在 1080p 屏上运行
        # 按钮根本不可见（用户点不到「运行」，也无任何提示）。根治：
        #   ① 执行条（运行/撤销/停止/状态/进度）固定窗口底部，常驻可见可点；
        #   ② 其余内容装入纵向可滚动容器，任何屏幕高度都可达全部功能。
        bot = ttk.Frame(self.root)
        bot.pack(side="bottom", fill="x", padx=12, pady=(6, 4))
        # 执行条上方加 hairline 分隔，使其从日志区视觉锚定、层次更清晰
        ttk.Separator(self.root, orient="horizontal").pack(side="bottom", fill="x")
        # ---- 运行日志区【P1-4 交互优化】吸附在执行条上方（不再嵌在可滚动 body 内）----
        # 旧版日志 Text 嵌在滚动容器里形成"滚动套滚动"；且只能看，排障需手动翻 logs/ 目录。
        # 改为：与执行条同层常驻，标题行提供 复制 / 清空 / 打开日志目录 三个自助工具。
        # 【v2】日志区同样去方框：标题行（主色竖条 + 区块标题 + 灰色提示）+ 扁平文本区。
        logwrap = tk.Frame(self.root, bg=COLOR_BG)
        logwrap.pack(side="bottom", fill="x", padx=PAGE_GUTTER, pady=(0, SECTION_GAP))
        # 日志区同样是一张卡片（与主区统一为"浅底白卡"）
        logcard = tk.Frame(logwrap, bg=COLOR_CARD, highlightthickness=1,
                           highlightbackground=COLOR_LINE, highlightcolor=COLOR_LINE)
        logcard.pack(fill="x")
        log_hdr = tk.Frame(logcard, bg=COLOR_CARD)
        log_hdr.pack(fill="x", padx=18, pady=(14, 0))
        tk.Frame(log_hdr, bg=COLOR_ACCENT, width=3, height=16).pack(side="left", padx=(0, 9))
        tk.Label(log_hdr, text="运行日志", bg=COLOR_CARD, fg=COLOR_HEADER,
                 font=FONT_SECTION).pack(side="left")
        tk.Label(log_hdr, text="与 logs/ 目录同源；发给他人排障请点「复制」", bg=COLOR_CARD,
                 fg=COLOR_MUTED, font=FONT_SMALL).pack(side="left", padx=(10, 0))
        _lb_copy = ttk.Button(log_hdr, text="复制", width=6, style="Ghost.TButton", underline=0, takefocus=1,
                              command=self._copy_log)
        _lb_copy.pack(side="right", padx=(6, 0))
        _tooltip(_lb_copy, "复制全部日志到剪贴板（自动抹去本机用户名，可放心外发）。")
        _lb_clr = ttk.Button(log_hdr, text="清空", width=6, style="Ghost.TButton", underline=0, takefocus=1,
                             command=self._clear_log)
        _lb_clr.pack(side="right", padx=(6, 0))
        _tooltip(_lb_clr, "只清空界面显示；logs/ 目录里的日志文件不受影响。")
        _lb_dir = ttk.Button(log_hdr, text="打开日志目录", width=12, underline=0, takefocus=1,
                             command=lambda: _open_folder(os.path.join(HERE, "logs")))
        _lb_dir.pack(side="right")
        _tooltip(_lb_dir, "打开 logs/ 目录（与上方日志窗口同源），需要回传完整文件时用。")
        # 文本区用 highlightthickness=1 画 1px 内描边：ttk 无卡片/圆角，
        # 一条细描边 + 底色差就是桌面端能给出的"浮起"表达。
        logbox = tk.Frame(logcard, bg=COLOR_CARD)
        logbox.pack(fill="x", padx=18, pady=(10, 16))
        self.log = tk.Text(logbox, height=9, state="disabled", wrap="word",
                           font=FONT_BASE, bg=COLOR_CARD, fg=COLOR_TEXT,
                           relief="flat", padx=10, pady=8,
                           highlightthickness=1, highlightbackground=COLOR_LINE,
                           highlightcolor=COLOR_LINE, insertbackground=COLOR_TEXT)
        self.log.pack(side="left", fill="x", expand=True)
        lb = ttk.Scrollbar(logbox, orient="vertical", command=self.log.yview)
        lb.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=lb.set)
        self.log.tag_configure("err", foreground=COLOR_DANGER)
        self.log.tag_configure("warn", foreground=COLOR_WARNING)
        self.log.tag_configure("ok", foreground=COLOR_SUCCESS)
        # ttk 默认底色现为卡片白，故画布承载层必须显式指定画布色
        wrapper = tk.Frame(self.root, bg=COLOR_BG)
        wrapper.pack(fill="both", expand=True)
        body_canvas = tk.Canvas(wrapper, highlightthickness=0, bg=COLOR_BG)
        body_vsb = ttk.Scrollbar(wrapper, orient="vertical", command=body_canvas.yview)
        body_canvas.configure(yscrollcommand=body_vsb.set)
        body_vsb.pack(side="right", fill="y")
        body_canvas.pack(side="left", fill="both", expand=True)
        body = tk.Frame(body_canvas, bg=COLOR_BG)   # 页面底色 = 画布（卡片浮在其上）
        _bw = body_canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>",
                  lambda e: body_canvas.configure(scrollregion=body_canvas.bbox("all")))

        def _on_body_canvas_configure(e):
            body_canvas.itemconfigure(_bw, width=e.width)
            # 说明文字换行宽度随窗口自适应（见 _dyn_wrap；2026-09-06 审查 P1-13）
            self._on_body_resize(e.width)
        body_canvas.bind("<Configure>", _on_body_canvas_configure)
        # 【P0-5 滚轮统一】旧版只给外层画布绑 <MouseWheel>，标签页内画布未绑——
        # 指针落在标签页内容上时滚轮时常无响应。改为全局路由：bind_all 一次，
        # 按"指针下方控件"向上找最近的可滚动画布驱动（见 _on_global_wheel）。
        body_canvas._kb_scrollable = True
        self.root.bind_all("<MouseWheel>", self._on_global_wheel)
        self._body = body
        # 自适应换行说明文字登记表（_dyn_wrap 注册；_on_body_resize 统一重算）
        self._dyn_wrap_labels = []

        self._bot = bot

    def _build_banner(self) -> None:
        """顶部横幅：标题块 + 版本胶囊 + 外观切换按钮（由 _build_ui 一次性调用）。"""
        body = self._body
        # ---- 顶部标题横幅【2026-09-17 风格优化】----
        # 旧实现把 4 个 Label 平铺在 banner 里，用 pady 魔法数（10/12/20/24）模拟
        # "底部对齐"——字号或字体微调一次就会错位，且「●」符号与版本号抢视觉焦点。
        # 改为常规应用头部结构：左侧「标题块」（主标题 + 副标题 anchor="w" 自然叠放，
        # 整体由 pack 垂直居中，无魔法数），右侧「版本胶囊」（浅色底块，弱化但常驻）。
        banner = tk.Frame(body, bg=COLOR_BANNER_BG)
        banner.pack(fill="x")
        _brand = tk.Frame(banner, bg=COLOR_BANNER_BG)
        _brand.pack(side="left", padx=(20, 0), pady=16)
        tk.Label(_brand, text="监测数据自动添加工具", bg=COLOR_BANNER_BG, fg=COLOR_BANNER_FG,
                 font=FONT_TITLE).pack(anchor="w")
        tk.Label(_brand, text="监测数据自动填写 · WPS 自动化", bg=COLOR_BANNER_BG, fg=COLOR_BANNER_MUTED,
                 font=FONT_SMALL).pack(anchor="w", pady=(3, 0))
        _ver = tk.Label(banner, text=f"v{_get_app_version()}",
                        bg=COLOR_HEADER_PILL, fg=COLOR_BANNER_FG, font=FONT_SMALL, padx=9, pady=3)
        _ver.pack(side="right", padx=(0, 20))
        _tooltip(_ver, "当前版本号。升级后首次运行建议先点「读取配置」刷新模板识别。")
        # 【v2 外观】单按钮三档循环：跟随系统 → 亮色 → 暗色。
        # 放在版本胶囊左侧：两者同为"状态胶囊"视觉族，但外观可点、版本不可点，
        # 用 hover 反馈区分。切换后立即重建界面（令牌是"创建控件时求值"的）。
        self.theme_btn = ttk.Button(banner, text=theme_mod.mode_label(), style="Banner.TButton",
                                    underline=0, takefocus=1, command=self._on_theme_cycle)
        self.theme_btn.pack(side="right", padx=(0, 10), pady=16)
        _tooltip(self.theme_btn,
                 "外观：跟随系统 / 亮色 / 暗色 三档循环。选「跟随系统」时会随 Windows 主题自动同步。")
        # 主色下划线，强化品牌感
        tk.Frame(body, bg=COLOR_ACCENT, height=3).pack(fill="x")
        tk.Frame(body, bg=COLOR_BG, height=SECTION_GAP).pack(fill="x")


    def _build_hint(self) -> None:
        """使用前须知入口区：默认收起说明文字，收进二级必须可达（J-1 补充）。

        首屏只留一行可展开入口；入口是带 underline/takefocus 的按钮 ⇒ 鼠标与键盘
        都能切换。展开状态跨主题重建保留（仿 auto_load 的 try/except）并落盘。
        """
        body = self._body
        _hint = _section(body, "使用前须知 · 数据写回与备份", "写盘前自动备份，可一键撤销")
        try:
            _expanded = bool(self._hint_expanded.get())
        except Exception:  # noqa: BLE001 - 首次构建没有旧变量
            _expanded = should_hint_expanded(load_settings())
        self._hint_expanded = tk.BooleanVar(value=_expanded)
        # 按钮单独占一个 Frame：否则 hint 卡片的 inner 会因含 TButton 被布局溢出判据
        # 当成「控件行」，而 inner 里的 _dyn_wrap 标签 wraplength 贴着可用宽度 ⇒ 恒等式假红。
        _hint_btn_row = ttk.Frame(_hint)
        _hint_btn_row.pack(fill="x")
        self._hint_btn = ttk.Button(_hint_btn_row, text="", underline=0, takefocus=1,
                                    command=self._on_hint_toggle)
        self._hint_btn.pack(anchor="w")
        self._hint_label = self._dyn_wrap(ttk.Label(_hint,
                  text="ℹ 运行 / 保存会把当前面板配置写回本汇总表；每次写前自动备份至"
                        "「汇总表所在目录/backups/」（轮转保留最近 %d 份），可用底部「↺ 撤销本次运行」一键恢复，"
                        "或点「历史备份…」在时间轴上回退到任意版本。\n"
                        "⌨ 快捷键：F5 读取配置 · Enter 运行 · Esc 停止。"
                        % AUTO_BACKUP_KEEP,
                  foreground=COLOR_MUTED, font=FONT_SMALL, justify="left"), pad=56)
        self._apply_hint_expanded()

    def _apply_hint_expanded(self) -> None:
        """按当前折叠状态摆好入口文案与说明文字显隐（重建后复用同一处）。"""
        on = bool(self._hint_expanded.get())
        self._hint_btn.configure(text="收起使用前须知 ▴" if on else "展开使用前须知 ▾")
        if on:
            self._hint_label.pack(anchor="w")
        else:
            self._hint_label.pack_forget()

    def _on_hint_toggle(self) -> None:
        """展开/收起并落盘；写盘失败只留痕，不改当前会话的可见状态。"""
        on = not bool(self._hint_expanded.get())
        self._hint_expanded.set(on)
        self._apply_hint_expanded()
        try:
            s = load_settings()
            s["hint_expanded"] = on
            save_settings(s)
        except Exception as e:  # noqa: BLE001 - 偏好落盘失败不该让按钮失效
            _disk_log(f"! [使用前须知] 展开状态保存失败：{e!r}\n")


    def _build_template_area(self) -> None:
        """① 汇总表文件区：路径/浏览/读取 + 低频次操作排（由 _build_ui 一次性调用）。"""
        body = self._body
        # ---- ① 汇总表文件区（数据源）【P0-3 主次分层】----
        # 旧版一行 6 控件平铺，高频「读取配置」与低频「修补宏…」视觉权重相同。
        # 改为两层：主行 = 路径 + 浏览 + 读取配置（主操作，主色）；输入框 width=1 由 expand 撑满（按字符定宽随字族虚高，CI 实测 839>781）。
        #           次排 = 保存配置 / 打开目录 / 修补宏… + 历史备份… / 恢复默认…（§300 拆 3+2 两排）。
        # 【2026-09-06 UI 轮】区块标题步骤化（①→④），从上到下即操作顺序。
        top = _section(body, "① 数据源 · 汇总表", "必选 · 本工具的数据来源与写回目标")
        frow = ttk.Frame(top)
        frow.pack(fill="x")
        self.template_entry = ttk.Entry(frow, textvariable=self.template_path, width=1)
        self.template_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        _tooltip(self.template_entry,
                 "数据源：内嵌 WPS 宏的 .xlsm 汇总表。可直接把文件拖进本输入框；"
                 "行尾圆点实时显示文件是否存在（绿=存在，红=已填但不存在）。")
        ttk.Button(frow, text="浏览…", underline=0, takefocus=1, command=lambda: self._browse("template")).pack(side="left", padx=3)
        self.read_btn = ttk.Button(frow, text="读取配置", underline=0, takefocus=1, command=self._load_config,
                                   style="Primary.TButton")
        self.read_btn.pack(side="left", padx=3)
        _tooltip(self.read_btn,
                 "从汇总表读回当前配置、工作表开关与随机参数范围（快捷键 F5）。"
                 "读取后会自动扫描全部工作表并生成开关卡片——换模板后必须先执行这一步。")
        # J-3：自动读取开关（缺省开）。关掉后选文件只记录路径，由用户自己决定何时读。
        # 主题切换会重建界面 ⇒ 重建时保留当前值，不能重置成 True。
        try:
            _auto_now = bool(self.auto_load.get())
        except Exception:  # noqa: BLE001 - 首次构建没有旧变量
            _auto_now = should_auto_load(load_settings())
        self.auto_load = tk.BooleanVar(value=_auto_now)
        self.auto_load_chk = ttk.Checkbutton(
            frow, text="选完自动读取", variable=self.auto_load,
            command=self._on_auto_load_toggle, takefocus=1)
        self.auto_load_chk.pack(side="left", padx=(0, 3))
        _tooltip(self.auto_load_chk,
                 "勾选：选完/拖入文件后自动读取配置；取消：先选文件，再手动点「读取配置」。"
                 "（选错文件时不必等后台读取跑完就能重选。）")
        self._attach_path_dot(frow, self.template_path)
        _enable_drop_target(self.template_entry, self._set_template)
        # 次操作排：低频/修复/恢复类，弱化展示但保留入口与说明。
        # 【§300 修布局溢出 · CI 实测】5 个按钮挤一排时，宽字族回退下需求 852px > 最小窗口
        #   可用 781px ⇒ 右侧「⚙ 恢复默认…」被裁到不可达（2026-09-17 那次只把说明文字下沉，
        #   5 个按钮本身仍挤在一排）。拆成 3+2 两排，单排需求降到 ~500px。
        subrow = ttk.Frame(top)
        subrow.pack(fill="x", pady=(6, 0))
        subrow2 = ttk.Frame(top)
        subrow2.pack(fill="x", pady=(4, 0))
        self.save_btn = ttk.Button(subrow, text="保存配置", underline=0, takefocus=1, command=self._save_config)
        self.save_btn.pack(side="left", padx=3)
        _tooltip(self.save_btn,
                 "把面板上的配置写回汇总表并保存。运行时也会自动写回当前面板值——"
                 "改完参数直接运行即可，不保存同样生效。")
        ttk.Button(subrow, text="打开目录", underline=0, takefocus=1, command=lambda: _open_folder(self.template_path.get())).pack(side="left", padx=3)
        ttk.Button(subrow, text="修补宏…", underline=0, takefocus=1, command=self._patch_template_dialog).pack(side="left", padx=3)
        _tooltip(subrow.winfo_children()[-1],
                 "宏丢失/未打补丁时一键修复汇总表内嵌宏；日常无需使用（读取配置后会自动检测并提示）。")
        ttk.Button(subrow2, text="历史备份…", underline=0, takefocus=1, command=self._restore_pick_dialog).pack(side="left", padx=3)
        _tooltip(subrow2.winfo_children()[-1],
                 "列出全部自动备份（新→旧），任选一份恢复——比「撤销本次运行」多退几步。")
        ttk.Button(subrow2, text="⚙ 恢复默认…", command=self._reset_defaults, underline=2, takefocus=1).pack(side="left", padx=3)
        _tooltip(subrow2.winfo_children()[-1],
                 "把全部配置、工作表开关与随机参数重置为默认值；破坏性操作，会弹出确认。")
        # 【2026-09-17 修复 · 布局溢出（实测）】原实现把下面这句说明当作 subrow 的
        # **行内第 6 个元素**（pack side="left"），实测最小窗口 820×640（可用 781px）
        # 下 subrow 需求宽度 912px —— 右侧「⚙ 恢复默认…」被裁到可视区之外，用户
        # 既看不到也点不到。说明文字下沉为独立一行并接入自适应换行后，subrow 只剩
        # 5 个按钮（需求 ≈592px），最小窗口下亦不再溢出。
        self._dyn_wrap(ttk.Label(top,
                  text="修补宏仅用于宏完整性告警后修复，日常无需使用。",
                  foreground=COLOR_MUTED, font=FONT_SMALL), pad=56).pack(anchor="w", pady=(6, 0))
        if not HAS_COM:
            # 【2026-09-06 P2-4】"pywin32"是开发者词汇，对 exe 用户不可行动——
            # 措辞改为"运行组件缺失 + 重新获取完整版"。
            ttk.Label(top, text="⚠ 运行组件缺失：本副本缺少运行所需的组件，运行功能不可用"
                                "（读取/保存配置仍可用）。请重新获取完整版工具。",
                      foreground=COLOR_DANGER).pack(anchor="w", pady=(6, 0))
        elif _startup_wps_missing():
            # 【2026-09-06 P2-4】启动期 WPS 环境预检：只读注册表/文件系统，不启动进程。
            # 把"没装 WPS"从点运行才失败提前到首屏常驻提示。
            self._dyn_wrap(ttk.Label(top,
                  text="⚠ 未检测到 WPS 表格：运行功能不可用。本工具依赖 WPS 的宏（JSA），"
                       "请安装 WPS Office 后重试；本工具不能在 Excel / LibreOffice 上运行。",
                  foreground=COLOR_WARNING, font=FONT_SMALL, justify="left"),
                  pad=56).pack(anchor="w", pady=(6, 0))


    def _build_daily_area(self) -> None:
        """② 日报表文件区：可选输入 + 外部引用说明（由 _build_ui 一次性调用）。"""
        body = self._body
        # ---- ② 日报表文件区（报告文件，通过外部引用联动汇总表）----
        dlf = _section(body, "② 报告联动 · 日报表", "可选 · 留空则仅处理汇总表")
        drow = ttk.Frame(dlf)
        drow.pack(fill="x")
        self.daily_entry = ttk.Entry(drow, textvariable=self.daily_path)
        self.daily_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        _tooltip(self.daily_entry,
                 "可选：日报表通过外部链接引用汇总表。留空则只处理汇总表、不生成 PDF 报告。")
        ttk.Button(drow, text="浏览…", underline=0, takefocus=1, command=lambda: self._browse("daily")).pack(side="left", padx=3)
        ttk.Button(drow, text="打开目录", underline=0, takefocus=1, command=lambda: _open_folder(self.daily_path.get())).pack(side="left", padx=3)
        self._attach_path_dot(drow, self.daily_path)
        _enable_drop_target(self.daily_entry, self._set_daily)
        self._dyn_wrap(ttk.Label(dlf,
                  text="运行时会自动打开日报表、刷新其指向汇总表的外部链接并保存，使报告随汇总表数据更新。",
                  foreground=COLOR_MUTED, font=FONT_SMALL), pad=56).pack(anchor="w", pady=(6, 0))


    def _build_run_param_area(self) -> None:
        """③ 运行参数区：期数/间隔/起始日期/K/导出/静默 + 日期清单（由 _build_ui 一次性调用）。"""
        body = self._body
        # ---- ③ 运行参数区【P0-1 动线归位】----
        # 旧版「逐轮轮数 K」寄居在 PDF 导出区、「生成设置」压在标签页之下——两者都是
        # 运行前必看参数，主流程动线断裂（用户极易漏设轮数 K，误以为追加多期实为 1 期）。
        # 改为：运行核心参数集中在标签页之上的「运行参数」区，一屏可达。
        runparam = _section(body, "③ 运行参数 · 追加几期、怎么生成", "每次运行生效 · 不写回模板")
        rp1 = ttk.Frame(runparam)
        rp1.pack(fill="x")
        rp2 = ttk.Frame(runparam)
        rp2.pack(fill="x", pady=(6, 0))
        # 【2026-09-17 修复 · 布局溢出（实测）】原实现把 6 组控件全部 pack 进 rp1 一行：
        # 需求 **1195px** vs 默认窗口可用 **961px** ⇒ 右侧控件被裁到可视区外，用户既看不到
        # 也点不到（最小窗口 820px 更严重）。功能性缺陷，不是审美问题。现按语义拆行：
        # 行1 生成节奏(期数/间隔) / 行2 日期清单 / 行3 执行方式 / 行4 起始日期+限差计划。
        # 【§294】后两项的标签特别长（121px / 181px），留在 rp1 会把该行顶到 918px ——
        # 实测默认窗口余量只剩 5px、最小窗口溢出 175px（这个缺陷曾长期被一个
        # 「窗口 withdraw 后 geometry 不生效」的假守卫掩盖，见 tests/test_ui_layout_overflow.py）。
        rp3 = ttk.Frame(runparam)
        rp3.pack(fill="x", pady=(6, 0))
        rp4 = ttk.Frame(runparam)
        rp4.pack(fill="x", pady=(6, 0))
        # 执行方式行的前两项先落位，第 3 项（静默运行）由下方字段循环路由进来，
        # 保证「K → 导出 → 静默」的阅读顺序与该行语义一致。
        ttk.Label(rp3, text="逐轮轮数 K：", anchor="w", font=FONT_LABEL).pack(side="left")
        rounds_ent = ttk.Entry(rp3, textvariable=self.rounds, width=6)
        rounds_ent.pack(side="left", padx=(4, 6))
        _tooltip(rounds_ent, "循环「追加下一期日期列 + （勾选时）导出PDF」的次数；"
                             "≥2 时每轮各导出一份带当日日期的 PDF。上限 %d。" % ROUNDS_MAX)
        _exp = ttk.Checkbutton(rp3, text="运行后自动导出日报表 PDF",
                               variable=self.export_pdf)
        _exp.pack(side="left", padx=(18, 0))
        _tooltip(_exp, "勾选后运行结束自动导出日报表 PDF（导出文件名/方式等细节见"
                       "下方「④ 报告导出」）。与逐轮轮数 K≥2 共同决定是否逐轮导出多份。")
        for f in GEN_SETTINGS_FIELDS:
            key, label, ftype, default, hint = f
            if key == "GEN_DATE_LIST":
                continue    # 日期清单独占第二行（见下）
            # 静默运行属「执行方式」(rp3)；起始日期与限差计划标签都长(121/181px)，单列 rp4。
            _row = {"SILENT_MODE": rp3, "GEN_START_DATE": rp4, "LIMIT_PLAN": rp4}.get(key, rp1)
            # 行内首个控件不缩进（用「该行是否已有子控件」判定，随行的增删自动成立，
            # 比维护「首个」布尔标志更抗改动）。
            _is_first = not _row.winfo_children()
            _lbl = ttk.Label(_row, text=label + "：", anchor="w", font=FONT_LABEL)
            _lbl.pack(side="left", padx=(0 if _is_first else 18, 4))
            # 【2026-09-06 UI 轮】标签与控件都挂说明：非技术用户常悬停文字而非输入框
            _tooltip(_lbl, hint)
            if ftype == "bool":
                var = tk.BooleanVar(value=(default.lower() == "true"))
                w = ttk.Checkbutton(_row, variable=var)
                w.pack(side="left", padx=(0, 6))
            else:
                var = tk.StringVar(value=default)
                w = ttk.Entry(_row, textvariable=var, width=8 if ftype == "int" else 12)
                w.pack(side="left", padx=(0, 6))
            _tooltip(w, hint)
            self.vars[key] = var
            # 【2026-09-06 双向验证修复】GEN_* 字段此前不登记 field_widgets，
            # 校验报错后 _focus_first_error 对最常见的期数/间隔/起始日期错误
            # 全部落空（get 返回 None 直接 return）。登记后错误定位真正可达。
            self.field_widgets[key] = (w, None)
        # 日期清单（可能很长，独占一行） + 导入清单
        ttk.Label(rp2, text="日期清单(可选)：", anchor="w", font=FONT_LABEL).pack(side="left")
        _dl_var = tk.StringVar(value=_config_defaults().get("GEN_DATE_LIST", ""))
        _dl_ent = ttk.Entry(rp2, textvariable=_dl_var)
        _dl_ent.pack(side="left", fill="x", expand=True, padx=(0, 6))
        _tooltip(_dl_ent, "留空=按期数/间隔连续生成；填写则按清单精确追加任意日期"
                          "（分号/逗号/换行分隔，YYYY-MM-DD）。清单优先于期数设置。")
        ttk.Button(rp2, text="导入清单…", width=10, underline=0, takefocus=1,
                   command=self._import_date_list).pack(side="left")
        self.vars["GEN_DATE_LIST"] = _dl_var
        self.field_widgets["GEN_DATE_LIST"] = (_dl_ent, None)
        # 【P2-2 结构化摘要】清单内容实时识别：数量 / 首尾 / 无效项提示，
        # 让"所见即所得"，非法日期在输入时刻即暴露（而非运行时才报错）。
        dl_hint = ttk.Label(runparam, text="", foreground=COLOR_MUTED, font=FONT_SMALL)
        self._dl_hint = dl_hint
        dl_hint.pack(anchor="w", pady=(4, 0))

        # 【U-7 · 2026-11-11 真实用户模拟】当前配置摘要：常驻一行，
        # 用户不必来回滚动对比期数/间隔/起始日期/轮数四个输入框。
        run_summary = ttk.Label(runparam, text="", foreground=COLOR_MUTED, font=FONT_SMALL)
        self._run_summary_lbl = run_summary
        run_summary.pack(anchor="w", pady=(2, 0))
        for _k in ("GEN_PERIODS", "GEN_INTERVAL_DAYS", "GEN_START_DATE", "GEN_DATE_LIST"):
            _v = self.vars.get(_k)
            if _v is not None:
                _v.trace_add("write", self._run_summary_refresh)
        self.rounds.trace_add("write", self._run_summary_refresh)
        self._run_summary_refresh()

        _dl_var.trace_add("write", self._dl_refresh)
        self._dl_refresh()
        self._dyn_wrap(ttk.Label(runparam,
                  text="说明：① 留空「日期清单」时按期数/间隔连续生成（留空起始日期→末期为今天往前递推）。"
                       "② 填了「日期清单」则忽略期数/间隔。③ 勾选「静默运行」后宏不弹完成提示（适合批量/后台）。",
                  foreground=COLOR_MUTED, font=FONT_SMALL,
                  justify="left"), pad=56).pack(anchor="w", pady=(6, 0))


    def _build_config_mode_row(self) -> None:
        """配置显示模式开关行（由 _build_ui 一次性调用）。"""
        body = self._body
        # ---- 配置模式开关【P1-2 语义矫正】----
        # radio 语义是"二选一模式"，实际只是"是否多显示 4 个高级标签页"——改为勾选开关。
        # 持久化键 config_mode（core/advanced）与读取/保存协议保持不变。
        _modef = tk.Frame(body, bg=COLOR_BG)
        _modef.pack(fill="x", padx=PAGE_GUTTER, pady=(0, SECTION_GAP))
        tk.Label(_modef, text="配置显示：", bg=COLOR_BG, fg=COLOR_HEADER, font=FONT_LABEL).pack(side="left")
        _adv = ttk.Checkbutton(_modef, text="显示高级选项（天气 / 列映射 / 校验边界 / 性能）",
                               variable=self.config_mode, onvalue="advanced", offvalue="core",
                               command=self._apply_config_mode)
        _adv.pack(side="left", padx=(4, 2))
        _tooltip(_adv, "高级项日常无需改动。含：天气 API 开关、列名映射、校验边界、执行性能。")
        tk.Label(_modef, text="未勾选时仅显示「执行开关」，高级配置折叠隐藏。",
                 bg=COLOR_BG, fg=COLOR_MUTED, font=FONT_SMALL).pack(side="left", padx=(10, 0))


    def _build_notebook(self) -> None:
        """中部 Notebook 标签页容器 + 各子页装配（由 _build_ui 一次性调用）。"""
        body = self._body
        # ---- 中部：Notebook 标签页 ----
        self.note = ttk.Notebook(body)
        self.note.pack(fill="both", expand=True, padx=12, pady=(6, 2))

        self._tab_switch = self._make_tab("执行开关")
        self._tab_api = self._make_tab("API 与密钥")
        self._tab_cols = self._make_tab("列名映射")
        self._tab_bound = self._make_tab("校验边界")
        self._tab_perf = self._make_tab("性能配置")

        # 「执行开关」标签页承载：工作表卡片（启用开关 + 版面/写法只读识别 + 随机阈值）；
        # 大类不再单独成页，已合并进每张卡片，方便用户在同一处完成勾选与分类。
        self._build_schema_tabs()
        # 执行期性能调优控件（独立于配置表，仅作为运行参数透传，绝不写回模板）
        self._build_perf_exec_controls(self._tab_perf)
        # 工作表卡片区域渲染到执行开关页
        self._build_sheet_switch_area(self._tab_switch)
        # P1 配置分层：按当前模式（默认核心）显隐高级标签页
        self._apply_config_mode()


    def _build_pdf_area(self) -> None:
        """④ PDF 导出选项（由 _build_ui 一次性调用）。"""
        body = self._body
        # ---- ④ PDF 导出选项（次要导出设置，下沉到标签页之下）【P0-1 配套】----
        # 「运行后自动导出 PDF」勾选与「逐轮轮数 K」已迁入上方「运行参数」区；
        # 此处只留导出细节：文件名追加日期 / 保存路径 / 导出方式。
        pdf = _section(body, "④ 报告导出 · PDF 选项", "可选 · 运行后自动导出日报表 PDF")
        prow = ttk.Frame(pdf)
        prow.pack(fill="x")
        _pad = ttk.Checkbutton(prow, text="PDF 文件名追加查询日期", variable=self.pdf_append_date)
        _pad.pack(side="left")
        _tooltip(_pad, "文件名末尾追加天气查询日期（如 日报表_2026.08.09.pdf），"
                       "逐日归档互不覆盖；未读取到查询日期时沿用默认名称。")
        prow2 = ttk.Frame(pdf)
        prow2.pack(fill="x", pady=(6, 0))
        ttk.Label(prow2, text="PDF 保存路径（留空=与日报表同名同目录）：").pack(side="left")
        self.pdf_entry = ttk.Entry(prow2, textvariable=self.pdf_path, width=1)
        self.pdf_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        _tooltip(self.pdf_entry, "PDF 输出位置。留空 = 与日报表同名同目录；"
                                 "逐轮模式会自动在文件名后追加各轮日期。")
        ttk.Button(prow2, text="浏览…", underline=0, takefocus=1, command=lambda: self._browse("pdf")).pack(side="left", padx=3)
        ttk.Button(prow2, text="打开目录", underline=0, takefocus=1, command=lambda: _open_folder(self.pdf_path.get())).pack(side="left", padx=3)
        self._attach_path_dot(prow2, self.pdf_path)
        _enable_drop_target(self.pdf_entry, self._set_pdf)
        prow4 = ttk.Frame(pdf)
        prow4.pack(fill="x", pady=(6, 0))
        ttk.Label(prow4, text="导出方式：").pack(side="left")
        # 【2026-09-05 修正】「默认」二字原标在 dialog 上，与代码默认值 `value="com"`
        # （见 __init__ 的 self.pdf_mode）矛盾，会误导用户以为是当前选中的方式。
        _rd1 = ttk.Radiobutton(prow4, text="WPS 原生对话框（与手动导出一致）",
                               variable=self.pdf_mode, value="dialog")
        _rd1.pack(side="left", padx=(0, 10))
        _rd2 = ttk.Radiobutton(prow4, text="COM 直出（默认·无弹窗·不抢焦点）",
                               variable=self.pdf_mode, value="com")
        _rd2.pack(side="left")
        _tooltip(_rd1, "弹出 WPS 的「输出为PDF」对话框逐份导出：可在导出前改页面选项，"
                       "但会抢用电脑前台（约 15 倍耗时）。")
        _tooltip(_rd2, "直接调用 WPS 接口导出：无弹窗、不抢焦点，运行期间可继续用电脑；"
                       "沿用各表已保存的页面设置。")
        self._dyn_wrap(ttk.Label(pdf,
                  text="两种均为 WPS 同一渲染引擎，非第三方转换；差别只在入口："
                  "对话框可在导出前改页面选项，COM 直出沿用各表已保存的 PageSetup，"
                  "运行期间可继续操作电脑。建议先用小 K 值比对两种产物再切换。",
                  foreground=COLOR_MUTED, font=FONT_SMALL), pad=56).pack(anchor="w", pady=(6, 0))


    def _build_exec_bar(self) -> None:
        """底部执行条：状态/进度/运行/停止/撤销（由 _build_ui 一次性调用）。"""
        bot = self._bot
        # bot（执行条）已在布局骨架处创建并固定窗口底部（见 UAT-3 注释）。
        # 当前版本只支持「一键合并执行」一个宏，UI 隐藏下拉。
        # 仍保留 self.macro_var 供 _run 读取。
        self.macro_var = tk.StringVar(value=MACRO_DEFAULT)
        # 【P0-6 分组重排】左组=状态反馈（状态字 + 进度条自适应宽度），
        # 右组=命令簇（运行主色最右，符合 Windows 惯例）；窗口缩窄时状态/进度不再被挤出。
        self.status_dot = tk.Label(bot, text="●", fg=COLOR_MUTED, bg=COLOR_BG,
                                    font=(FONT_FAMILY, 10))
        self.status_dot.pack(side="left", padx=(12, 4))
        self.status = ttk.Label(bot, text="就绪", foreground=COLOR_MUTED)
        self.status.pack(side="left", padx=(0, 10))
        # 进度条（运行期显示逐轮进度；空闲时隐藏）——自适应宽度，不再固定 160px
        self.progress = ttk.Progressbar(bot, orient="horizontal", mode="determinate",
                                        maximum=1)
        self.progress.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.progress.pack_forget()  # 空闲时隐藏，运行中才显示
        # 右侧命令簇：side="right" 先 pack 的在最右 → 运行最右，依次向左 撤销/停止
        # 「恢复默认」已移入汇总表区次操作排（破坏性操作不与运行命令并排，见 P0-2）
        self.run_btn = ttk.Button(bot, text="▶ 运行", underline=2, takefocus=1, command=self._run,
                                  style="Primary.TButton")
        _tooltip(self.run_btn, "运行（宏：一键合并执行）——按当前配置执行：写回随机参数 → "
                               "运行宏追加数据 →（可选）联动刷新日报表并导出 PDF。快捷键 Enter。")
        self.run_btn.pack(side="right", padx=(4, 12))
        # P1-2/P2：运行期停止入口。COM 调用无法被强制中断，故停止指令在 run_core 的
        # 安全点（每轮开始 / 宏执行前）生效；已追加的数据仍会落盘，不会丢失。
        self.stop_btn = ttk.Button(bot, text="■ 停止", underline=2, takefocus=1, command=self._stop_run,
                                   state="disabled")
        _tooltip(self.stop_btn, "请求停止：在当前轮结束后停止运行，已追加的数据会照常保存。快捷键 Esc。")
        self.stop_btn.pack(side="right", padx=4)
        # P0-1：撤销按钮紧邻运行按钮，强化「写回可恢复」的可见安全感
        undo_btn = ttk.Button(bot, text="↺ 撤销本次运行", underline=2, takefocus=1, command=self._undo_last_append)
        undo_btn.pack(side="right", padx=4)
        _tooltip(undo_btn, "恢复到**本次运行开始前**（预运行快照）；没有预运行快照时只退回到最后一次写盘前。撤销前会先把当前版本另存，可再撤销。")
        # 键盘加速键：F5=读取配置；Enter=运行（焦点在输入框时让位给正常编辑）；
        # Esc=请求停止。绑定在 root 上，对话框打开时为模态，不会误触。
        self.root.bind("<F5>", lambda _e: self._load_config())
        self.root.bind("<Escape>", lambda _e: self._stop_run())
        self.root.bind("<Return>", self._on_return_key)



    # =====================================================================
    # 【v2 外观】主题切换与界面重建
    # =====================================================================
    def _on_theme_cycle(self) -> None:
        """循环切换 跟随系统 → 亮色 → 暗色；持久化后立即重建界面。

        运行期间拒绝切换：重建会销毁进度条/状态控件，而运行回调仍在按名取它们，
        中断运行去换个皮肤不划算。宁可明确拒绝，也不做半吊子的热更新。
        """
        if self.running:
            messagebox.showinfo(
                "运行中不支持切换外观",
                "当前正在执行监测数据写入。\n"
                "换肤需要重建界面，会打断进度显示与停止按钮，因此请等本次运行结束后再切换。")
            return
        new_mode = theme_mod.next_mode(self.ui_theme)
        try:
            theme_mod.set_mode(new_mode)
        except ValueError:
            return
        self.ui_theme = new_mode
        self._sys_theme_seen = theme_mod.system_mode()
        try:
            s = load_settings()
            s["ui_theme"] = new_mode
            save_settings(s)
        except Exception as exc:
            # 2026-10-15（S14 留痕）：原先静默 pass——保存失败时界面照常 rebuild
            # （用户以为主题已切换），重启后主题不生效且无任何痕迹可查。
            # 只加留痕不改变行为：rebuild 仍执行（当前会话即时生效）。
            _disk_log(f"! [外观] 主题设置保存失败（重启后不生效）：{exc!r}\n")
        self._rebuild_ui()
        self._log(f"外观已切换为：{theme_mod.mode_label(new_mode)}")

    def _rebuild_ui(self) -> None:
        """按当前令牌重建整个界面（主题切换的唯一落地方式）。

        为什么必须重建：颜色令牌在**创建控件时**才求值，已存在的控件仍持有旧色值。
        逐控件改色需要知道每个控件当初用了哪个令牌 —— 等价于把令牌登记进控件属性表，
        比重建更脆、更容易漏改。

        重建三件必做事：① 清渲染期缓存（否则每切一次累积一轮）；
        ② 保住日志正文并还原窗口几何（Text 会被销毁、geometry 会被 _build_ui 重设）；
        ③ 回填依赖模板识别的业务状态（工作表卡片、配置分层）。
        """
        # ① 清渲染期缓存：这些容器都由 _build_ui 及其下游重新填充
        try:
            self._unbind_sheet_traces()
        except Exception as _e:
            _disk_log(f"! 重建①：解绑工作表 trace 失败：{type(_e).__name__} -> {_e}\n")
        self._sheet_traces.clear()
        self.field_widgets.clear()
        self._schema_tab_outer.clear()
        self.sheet_vars.clear()
        self.random_vars.clear()
        self._cur_field_tab = None
        # ② 快照：日志正文 + 当前窗口几何
        keep = ""
        try:
            keep = self.log.get("1.0", "end-1c")
        except Exception as _e:
            _disk_log(f"! 重建②：日志快照失败（重建后日志丢失）：{type(_e).__name__} -> {_e}\n")
        if len(keep) > 4000:
            keep = keep[-4000:]          # 只留尾部：超长日志会显著拖慢重建
        try:
            geo = self.root.geometry()
        except Exception:
            geo = None
        # ③ 销毁全部子控件后重建
        for w in list(self.root.winfo_children()):
            try:
                w.destroy()
            except Exception:  # noqa: S110 - 遍历全部子控件，批量失败会刷屏
                pass
        self._build_ui()
        # ④ 回填
        if geo:
            try:
                self.root.geometry(geo)
            except Exception as _e:
                _disk_log(f"! 重建③：窗口几何恢复失败（仅位置）：{type(_e).__name__} -> {_e}\n")
        if keep:
            try:
                self.log.configure(state="normal")
                self.log.insert("end", keep)
                self.log.see("end")
                self.log.configure(state="disabled")
            except Exception as _e:
                _disk_log(f"! 重建④：日志回填失败（日志区为空）：{type(_e).__name__} -> {_e}\n")
        if self._detected:
            try:
                self._populate_sheets()
            except Exception as exc:
                # 2026-10-15（S14 留痕）：原先静默 pass——_populate_sheets 失败
                # 时工作表卡片全丢，但界面显示"重建成功"（假成功家族）；
                # 用户看到空面板无从判断是没数据还是渲染炸了。
                _disk_log(f"! [界面重建] 工作表卡片填充失败：{exc!r}\n")
        try:
            self._apply_config_mode()
        except Exception as _e:
            _disk_log(f"! 重建⑤：配置分层显隐失败（高级页可能错显）：{type(_e).__name__} -> {_e}\n")

    def _poll_system_theme(self) -> None:
        """「跟随系统」档下每 4s 探一次系统明暗；**发生变化才**重建界面。

        为何轮询而非事件：Windows 对 ``AppsUseLightTheme`` 的变更不保证向普通进程
        投递可用通知（WM_SETTINGCHANGE 不可靠）。4s 读一次 HKCU 注册表，开销可忽略，
        且不会漏。非 system 档直接跳过，零成本。
        """
        try:
            if self.ui_theme == theme_mod.MODE_SYSTEM and not self.running:
                cur = theme_mod.system_mode()
                if cur != self._sys_theme_seen:
                    self._sys_theme_seen = cur
                    self._rebuild_ui()
                    self._log("已随系统外观切换为：%s"
                              % ("亮色" if cur == theme_mod.MODE_LIGHT else "暗色"))
        except Exception:  # noqa: S110 - 4s 轮询，失败会无限重复刷屏
            pass
        finally:
            try:
                self._theme_after_id = self.root.after(4000, self._poll_system_theme)
            except Exception:
                self._theme_after_id = None

    def _cancel_theme_poll(self) -> None:
        """取消外观轮询的 after 句柄。

        与 _cancel_drain 同一口径：窗口销毁后 Tcl 仍会执行已排定的 after，
        此时命令已随解释器移除 → 控制台报 `invalid command name`。
        """
        aid = getattr(self, "_theme_after_id", None)
        if aid is not None:
            try:
                self.root.after_cancel(aid)
            except Exception:  # noqa: S110 - after 句柄已失效或窗口已销毁
                pass
            self._theme_after_id = None

    def _make_tab(self, title: str) -> ttk.Frame:
        """创建一个带纵向滚动的 Notebook 标签页，返回其内容容器。"""
        outer = ttk.Frame(self.note)
        self.note.add(outer, text=title)
        self._schema_tab_outer[title] = outer
        canvas = tk.Canvas(outer, borderwidth=0, bg=COLOR_BG, highlightthickness=0)
        canvas._kb_scrollable = True   # P0-5：标记为可滚动画布，供全局滚轮路由识别
        canvas.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        sb.pack(side="right", fill="y")
        canvas.configure(yscrollcommand=sb.set)
        inner = ttk.Frame(canvas)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        # 让内容宽度跟随画布，使卡片撑满可用宽度
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfigure(win, width=e.width))
        return inner

    # ---------- 自适应换行（2026-09-06 审查 P1-13） ----------

    def _dyn_wrap(self, label: Any, pad: int = 48, min_w: int = 320) -> Any:
        """让说明文字的 wraplength 跟随窗口宽度自适应，返回原 label 便于链式使用。

        旧版固定像素（940/640/620/600）：最小窗口（820 物理像素宽）下，
        最重要的「数据写回与备份」安全说明恰好被截断不可读。注册进
        ``_dyn_wrap_labels`` 后由 body 画布 <Configure> 统一重算：
        wraplength = max(min_w, 画布宽 - pad)；min_w 防过窄抖动。"""
        self._dyn_wrap_labels.append((label, pad, min_w))
        try:
            label.configure(wraplength=max(min_w, self._body.winfo_width() - pad))
        except Exception:  # noqa: S110 - 换行宽度设置失败仅影响观感
            pass
        return label

    def _on_body_resize(self, width: int) -> None:
        """body 画布宽度变化时，重算全部已注册说明文字的换行宽度。"""
        for lbl, pad, min_w in getattr(self, "_dyn_wrap_labels", []):
            try:
                lbl.configure(wraplength=max(min_w, int(width) - pad))
            except Exception:  # noqa: S110 - 鼠标移动逐帧触发，禁止落盘
                pass  # 控件已销毁（运行中关窗）时静默

    # ---------- 交互辅助（P0-5 / P1-4 / P1-5 / P1-6） ----------

    def _on_global_wheel(self, event: Any) -> None:
        """全局滚轮路由【P0-5】：按指针下方控件向上找最近的可滚动画布并驱动。

        旧实现只给外层 body 画布绑 <MouseWheel>，标签页内画布未绑——
        指针落在标签页内容上时滚轮时常无响应。bind_all 一次 + 指针定位：
        winfo_containing 取指针下最内层控件，沿 master 链上溯，命中带
        _kb_scrollable 标记的画布即滚动；不命中则放行（交给系统处理）。"""
        try:
            w = self.root.winfo_containing(event.x_root, event.y_root)
        except Exception:
            return
        steps = int(-event.delta / 120)
        if not steps:
            return
        seen = 0
        while w is not None and seen < 12:      # 上限防异常层级死循环
            seen += 1
            if getattr(w, "_kb_scrollable", False):
                try:
                    w.yview_scroll(steps, "units")
                except Exception:  # noqa: S110 - 滚轮逐 tick 触发，禁止落盘
                    pass
                return
            w = getattr(w, "master", None)

    def _attach_path_dot(self, parent: Any, var: tk.StringVar) -> None:
        """路径状态灯【P1-5】：在文件行尾挂一个圆点，实时反映路径存在性。

        绿=文件存在；红=已填但不存在；灰=空。错误前置到输入时刻，
        不必等到运行时才由报错弹窗告知。"""
        dot = tk.Label(parent, text="●", fg=COLOR_MUTED, bg=COLOR_BG, font=(FONT_FAMILY, 10))

        def _refresh(*_a: Any) -> None:
            p = var.get().strip()
            if not p:
                fg = COLOR_MUTED
            elif os.path.exists(p):
                fg = COLOR_SUCCESS
            else:
                fg = COLOR_DANGER
            try:
                dot.configure(fg=fg)
            except Exception:  # noqa: S110 - trace 回调，每次变量写都触发
                pass
        dot.pack(side="left", padx=(6, 2))
        _tooltip(dot, "路径状态：绿=文件存在，红=已填写但文件不存在，灰=未填写。")
        var.trace_add("write", _refresh)
        _refresh()

    def _copy_log(self) -> None:
        """复制运行日志全文到剪贴板（排障自助化：可直接粘贴发人）。

        【2026-09-02 审查 🟠-3】GUI 文本框按设计保留完整路径（本机排查需要），
        但「复制发给他人」等于把 `C:\\Users\\<用户名>\\…` 一键外发——恰好绕过
        落盘脱敏（log.py 的 sanitize 只作用于磁盘副本）。故复制内容必须先过同一
        脱敏函数，与磁盘日志保持一致。
        """
        try:
            text = self.log.get("1.0", tk.END).strip()
            text = sanitize_path(text)
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self._set_status("运行日志已复制到剪贴板（已脱敏路径）", "ok")
        except Exception:  # noqa: S110 - 剪贴板失败另有状态栏兜底
            pass

    def _clear_log(self) -> None:
        """清空界面运行日志（不影响磁盘日志文件）。"""
        try:
            self.log.configure(state="normal")
            self.log.delete("1.0", tk.END)
            self.log.configure(state="disabled")
        except Exception:  # noqa: S110 - 清空失败不影响磁盘日志
            pass

    def _on_return_key(self, event: Any) -> str:
        """Enter=运行【P0-6】：焦点在可编辑控件（输入框/下拉/文本域）时让位给正常编辑。"""
        try:
            f = self.root.focus_get()
            if isinstance(f, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox)):
                return None
        except Exception:  # noqa: S110 - 取焦点失败时按普通 Enter 处理
            pass
        self._run()
        return "break"

    def _update_sheet_count(self) -> None:
        """工作表启用计数【P1-6】：「已启用 N / M 张」常驻按钮行尾，批量操作即时反馈。"""
        lbl = getattr(self, "sheet_count_label", None)
        if lbl is None:
            return
        total = len(self.sheet_vars)
        on = sum(1 for v in self.sheet_vars.values() if v.get())
        try:
            lbl.configure(text="已启用 %d / %d 张" % (on, total),
                          foreground=COLOR_PRIMARY if on else COLOR_MUTED)
        except Exception:  # noqa: S110 - 计数徽标失败不影响开关状态
            pass

    def _apply_config_mode(self) -> None:
        """P1 配置分层：核心模式隐藏 4 个高级标签页（天气/列映射/边界/性能），仅留「执行开关」；
        高级模式全部显示。隐藏不销毁控件，self.vars 仍登记完整，保存/读取配置不受影响。

        【2026-09-02 UAT-D 实测修复】ttk.Notebook **没有 show() 方法**——旧实现调用
        self.note.show(f) 必抛 AttributeError，即"切到高级模式"自重构以来一直是坏的；
        结构守卫只做源码文本断言（'self.note.show(' in src）从未真正执行过，形成假绿。
        正解：隐藏页复位用 self.note.add(f) 重新挂载（append 到末尾，配合先全部隐藏
        再按序 add，可还原原始页序），并以 note.tabs() 实时集合判断当前可见性。"""
        adv = ["API 与密钥", "列名映射", "校验边界", "性能配置"]
        core = self.config_mode.get() != "advanced"
        tabs_now = set(self.note.tabs())
        for t in adv:
            f = self._schema_tab_outer.get(t)
            if f is None:
                continue
            visible = str(f) in tabs_now
            if core and visible:
                self.note.hide(f)
            elif (not core) and not visible:
                self.note.add(f)    # 隐藏页按 adv 顺序 append，还原原始页序
        if core:
            sf = self._schema_tab_outer.get("执行开关")
            if sf is not None:
                try:
                    self.note.select(sf)
                except Exception:  # noqa: S110 - 切页失败不影响配置分层
                    pass

    def _add_field(self, parent: Any, field: tuple) -> None:
        """渲染一条配置字段行（bool→勾选框 / enum→下拉 / 其他→文本框），并登记进 self.vars。"""
        key, label, ftype, default, hint = field[0], field[1], field[2], field[3], field[4]
        choices = field[5] if len(field) > 5 else None
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(5, 6), padx=2)
        # 标签：固定宽度、左对齐，整列对齐
        ttk.Label(row, text=label, width=20, anchor="w", font=FONT_LABEL).grid(
            row=0, column=0, sticky="w", padx=(0, 10))
        # 控件
        if ftype == "bool":
            var = tk.BooleanVar(value=(default.lower() == "true"))
            w = ttk.Checkbutton(row, variable=var)
        elif ftype == "enum":
            var = tk.StringVar(value=default)
            w = ttk.Combobox(row, textvariable=var, values=choices, width=14,
                             state="readonly")
        else:
            var = tk.StringVar(value=default)
            w = ttk.Entry(row, textvariable=var, width=34)
        w.grid(row=0, column=1, sticky="w")
        self.vars[key] = var
        # P1-1 错误定位登记：控件 + 所在标签页（校验失败时一键跳转聚焦）
        self.field_widgets[key] = (w, self._cur_field_tab)
        # 说明文字：置于控件下方并自动换行（宽度随窗口自适应，避免横向溢出、阅读更顺）
        if hint:
            self._dyn_wrap(ttk.Label(row, text=hint, foreground=COLOR_MUTED,
                                     font=FONT_SMALL, justify="left"),
                           pad=270, min_w=280).grid(
                row=1, column=1, sticky="w", pady=(3, 0))

    def _build_schema_tabs(self) -> None:
        """按 CONFIG_SCHEMA 把各配置分区渲染到对应标签页（工作表开关区单独渲染）。"""
        for grp in CONFIG_SCHEMA:
            tab_inner = {"执行开关": self._tab_switch, "API 与密钥": self._tab_api,
                         "列名映射": self._tab_cols, "校验边界": self._tab_bound,
                         "性能配置": self._tab_perf}[grp["tab"]]
            self._cur_field_tab = grp["tab"]   # P1-1：登记本页字段归属，供错误定位跳转
            # P0-2：在「API 与密钥」页顶部常驻联网天气说明 + 一键总开关（须先于分区渲染，置顶显示）
            if grp["tab"] == "API 与密钥" and not getattr(self, "_api_notice_built", False):
                self._build_api_notice(tab_inner)
                self._api_notice_built = True
            for sec in grp["sections"]:
                # 跳过“工作表自动新增数据开关”（单独处理，在标签页底部展示）
                if SWITCH_KEYWORD in sec["header"]:
                    continue
                lf = _section(tab_inner, sec["header"].strip("="), "", gutter=12)
                for f in sec["fields"]:
                    self._add_field(lf, f)

    def _build_api_notice(self, parent: Any) -> None:
        """P0-2：在「API 与密钥」页顶部常驻联网天气说明 + 一键总开关。"""
        lf = _section(parent, "⚠ 天气数据联网说明", "非本工具功能，仅提供开关", gutter=12)
        # 2026-09-02 定位澄清：明确「天气数据的产生方是模板宏，不是本工具」，
        # 避免用户误以为天气是本工具的功能，或误以为本工具会上传数据。
        self._dyn_wrap(ttk.Label(lf,
                  text="天气数据由【汇总表内嵌 JSA 宏】在运行期联网获取并写入"
                        "（彩云 / 和风 / 心知 / Open-Meteo）；"
                        "本工具（exe）自身不联网、不产生也不上传任何数据，仅提供下方开关。\n"
                        "若你在离线、防火墙或涉密环境，点击「全部关闭天气 API」即可纯本地运行、"
                        "不向外发任何请求。",
                  foreground=COLOR_WARNING, font=FONT_SMALL, justify="left"), pad=72).pack(anchor="w")
        row = ttk.Frame(lf)
        row.pack(anchor="w", pady=(6, 0))
        ttk.Button(row, text="全部关闭天气 API（离线/涉密用）", underline=0, takefocus=1,
                   command=lambda: self._set_weather_api(False)).pack(side="left", padx=4)
        ttk.Button(row, text="全部开启天气 API", underline=2, takefocus=1,
                   command=lambda: self._set_weather_api(True)).pack(side="left", padx=4)

    def _set_weather_api(self, on: bool) -> None:
        """P0-2：一键总开关，批量设置 4 个天气 API 启用开关（离线/涉密场景置 False）。"""
        for k in ("ENABLE_CAIYUN", "ENABLE_QWEATHER", "ENABLE_SENIVERSE", "ENABLE_OPENMETEO"):
            v = self.vars.get(k)
            if v is not None:
                v.set(on)

    def _build_perf_exec_controls(self, parent: Any) -> None:
        """在「性能配置」页追加「执行期性能」区块：联动刷新强度 + 等待时间系数。

        关键约束：这两个是**运行期参数**，与 pdf_mode 同类——必须独立于 CONFIG_SCHEMA
        渲染，绝不能走 _add_field → self.vars → config_values → 写回模板 _WeatherConfig 的路径，
        否则会在用户模板配置表里写入无意义的 RECALC_MODE/SLEEP_SCALE 键。仿 pdf_mode 模式单独持有变量。"""
        sec = _section(parent, "执行性能（追加流程）", "运行期参数，不写回模板", gutter=12)
        # 联动刷新强度
        r = ttk.Frame(sec)
        r.pack(fill="x", pady=(4, 2))
        ttk.Label(r, text="联动刷新强度", width=20, anchor="w", font=FONT_LABEL).grid(
            row=0, column=0, sticky="w", padx=(0, 10))
        cb = ttk.Combobox(r, textvariable=self.recalc_mode,
                          values=["full", "auto", "minimal"], width=16, state="readonly")
        cb.grid(row=0, column=1, sticky="w")
        _tooltip(cb, "联动刷新强度：full=全簿重算(最稳最慢)；auto=仅刷新外部链接；minimal=跳过主动重算(最快，依赖 WPS 自动重算)。")
        self._dyn_wrap(ttk.Label(r, text="full=全簿重算(最稳最慢); auto=仅刷新链接; minimal=跳过主动重算(最快,依赖WPS自动重算)",
                  foreground=COLOR_MUTED, font=FONT_SMALL, justify="left"),
                  pad=270, min_w=280).grid(
            row=1, column=1, sticky="w", pady=(3, 0))
        # 等待时间系数
        r2 = ttk.Frame(sec)
        r2.pack(fill="x", pady=(6, 2))
        ttk.Label(r2, text="等待时间系数", width=20, anchor="w", font=FONT_LABEL).grid(
            row=0, column=0, sticky="w", padx=(0, 10))
        ent = ttk.Entry(r2, textvariable=self.sleep_scale, width=16)
        ent.grid(row=0, column=1, sticky="w")
        _tooltip(ent, "各阶段等待时间(s)的乘数：0.3=加速(已验证等价)，1.0=默认；过小可能抢算导致 WPS 未就绪。")
        self._dyn_wrap(ttk.Label(r2, text="各阶段等待(s)乘数；0.3=加速(已验证等价), 1.0=默认；过小可能抢算",
                  foreground=COLOR_MUTED, font=FONT_SMALL, justify="left"),
                  pad=270, min_w=280).grid(
            row=1, column=1, sticky="w", pady=(3, 0))

    def _build_sheet_switch_area(self, parent: Any) -> None:
        """渲染「执行开关」页头部：说明文字 + 全选/全不选/重扫按钮 + 工作表卡片容器。"""
        _section_header(parent, "工作表开关与随机数阈值")
        self._dyn_wrap(ttk.Label(parent,
                  text="① 勾选=本次为该表添加数据；② 每张表由程序按模板实际版面自动识别"
                       "（单块点号A列 / 单块点号B列 / 双块北东 / 深度编号多行），并在卡片上只读展示，无需手动选择；"
                       "③ 随机扰动范围每个表独立识别、可单独设定，互不干扰。",
                  foreground=COLOR_MUTED, font=FONT_SMALL, justify="left"), pad=64).pack(anchor="w", padx=4)
        btnrow = ttk.Frame(parent)
        btnrow.pack(fill="x", padx=4, pady=(4, 2))
        ttk.Button(btnrow, text="全选", underline=0, takefocus=1, command=lambda: self._toggle_all(True)).pack(side="left", padx=3)
        ttk.Button(btnrow, text="全不选", underline=1, takefocus=1, command=lambda: self._toggle_all(False)).pack(side="left", padx=3)
        self.rescan_btn = ttk.Button(btnrow, text="重新扫描模板", underline=0, takefocus=1, command=self._rescan_template)
        self.rescan_btn.pack(side="left", padx=3)
        _tooltip(self.rescan_btn,
                 "汇总表里增删过工作表时点此：重新识别全部监测表并重建开关卡片（读不到新表时先点它）。")
        ttk.Label(btnrow, text="（汇总表增删工作表后点此刷新）", foreground=COLOR_MUTED,
                  font=FONT_SMALL).pack(side="left", padx=6)
        # 【P1-6】启用计数常驻按钮行尾：全选/全不选/单卡勾选即时反馈
        self.sheet_count_label = ttk.Label(btnrow, text="已启用 0 / 0 张",
                                           foreground=COLOR_MUTED, font=FONT_LABEL)
        self.sheet_count_label.pack(side="right")
        # 注：标签页本身（_make_tab）已提供整体纵向滚动；工作表卡片直接排入即可撑满并可滚动。
        self.sheet_inner = ttk.Frame(parent)
        self.sheet_inner.pack(fill="x", padx=4, pady=(2, 6))
    def _import_date_list(self) -> None:
        """从 CSV/文本文件批量载入日期清单：抽取其中的日期（多格式），排序去重后写入 GEN_DATE_LIST 输入框。"""
        try:
            from tkinter import filedialog
        except Exception:
            return
        p = filedialog.askopenfilename(
            title="导入日期清单（CSV / 文本）",
            filetypes=[("CSV/文本", "*.csv;*.txt"), ("所有文件", "*.*")])
        if not p:
            return
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except Exception as e:
            messagebox.showerror("导入失败", f"无法读取文件：{e}")
            return
        # §273：解析收口到 core/date_plan（scan = 全局扫，strict = 拦 2/30 这类假日期）。
        # ⚠ 提示条 `_dl_refresh` **故意不并过来**：它按「输入顺序、不去重」显示首末与无效条数，
        #    换成去重+排序的结果会改变用户看到的数字（那属于行为变更，不在本轮范围内）。
        plan = parse_date_list(text, mode="scan", strict_calendar=True)
        if not plan.valid:
            messagebox.showinfo(
                "未找到日期",
                "该文件中未识别到任何 YYYY-MM-DD / YYYY/MM/DD / YYYY年M月D日 格式的日期。")
            return
        var = self.vars.get("GEN_DATE_LIST")
        if var is not None:
            var.set(plan.as_text())
        self._set_status("已导入 %d 个日期到日期清单" % len(plan.valid), "ok")
        self._log("从 %s 导入 %d 个日期到日期清单" % (os.path.basename(p), len(plan.valid)))

    # ---------- 工作表识别说明（只读展示：版面 + 随机写法，不作分类分组） ----------

    # （早期 _on_cat_change 已移除：不再有“大类下拉”，逐表自动识别，无需用户指派。）

    def _rescan_template(self) -> None:
        """校验当前汇总表路径有效性后触发重新读取配置。"""
        path = self.template_path.get().strip()
        if not path or not os.path.exists(path):
            messagebox.showerror("错误", "请先选择有效的汇总表文件。")
            return
        self._load_config()

    # （早期 .sheetcat.json 大类映射持久化已移除：逐表识别，无需用户指派大类。）

    # ---------- 执行开关页（基于检测到的表，逐表识别渲染） ----------
    def _unbind_sheet_traces(self) -> None:
        """解绑并清空全部工作表卡片的 ``trace_add`` 回撤句柄（P1 trace 泄漏修法）。

        【原问题】``_add_sheet_row`` 里 ``var.trace_add("write", _sync)`` 的注册
        挂在 **Tk 变量**上，不随控件 ``destroy()`` 解除；``_sync`` 闭包又反向捕获
        ``dot``（Label）与 ``dim``（Entry 列表），形成
        ``var → Tcl trace command(挂在 Tkapp 全局表，是 GC root) → 闭包 → var``
        的环 —— 环上有 GC root，**不可回收**。实测 6 张表×10 轮重建：
        存活 BooleanVar 6→60 单调增长。

        【为何这样修】逐个 ``trace_remove`` 才是真正的解绑；``destroy()`` 只拆
        控件不拆 trace。解绑后闭包与变量的环断开，已销毁控件即可被回收。
        ``random_vars`` / ``sheet_vars`` 也必须清空，否则字典仍持有旧变量引用
        （虽不再构成 GC-root 环，但会让"存活对象数"看起来仍在涨，且属无引用滞留）。
        """
        traces = getattr(self, "_sheet_traces", None) or []
        for var, tid in traces:
            try:
                var.trace_remove("write", tid)
            except Exception:  # noqa: S110 - 遍历全部 trace 解绑，批量失败会刷屏
                # 控件已销毁 / trace 已失效：解绑失败不影响重建，绝不冒泡
                pass
        self._sheet_traces = []

    def _populate_sheets(self) -> None:
        """按已知表优先顺序重建工作表卡片（启用开关 + 随机参数输入框）。"""
        # 【P1 trace 泄漏】顺序不可换：先解绑 trace，再销毁控件。
        # 反过来的话，销毁瞬间仍有未解绑的 trace 回调指向已死控件，闭包继续被
        # GC root 钉住 —— 正是泄漏的成因。
        self._unbind_sheet_traces()
        for w in list(self.sheet_inner.children.values()):
            w.destroy()
        self.sheet_vars.clear()
        self.random_vars.clear()
        # 【2026-10-11 表名单一事实源】卡片集合 = **Excel 里真实检测到的数据表**。
        # 此前末尾还有一段 `for s in self.switches`，把「配置表里存过、但工作簿里已删除/已改名」
        # 的旧开关键也渲染成卡片 —— 那些表在 Excel 中根本不存在，却以「显示名」出现在面板上，
        # 且 `switches.get(name, True)` 还默认勾选，形成**幽灵卡片**：用户以为已覆盖该表，
        # 实际没有任何表会被处理。开关键只是**附着在真实表上的状态**，不是表名清单的来源——
        # 名单只认 self._detected（来自 template_recog.detect_data_sheets，逐张读工作簿实际
        # Worksheets 的 .Name，改名/增删自动跟上）。
        # 保留「已知表优先排序」：KNOWN_DATA_SHEETS 只决定**先排谁**，不决定**有没有这张卡**。
        seen = set()
        ordered = []
        detected_set = set(self._detected)
        for s in KNOWN_DATA_SHEETS:
            if s in detected_set:
                ordered.append(s); seen.add(s)
        for s in self._detected:
            if s not in seen:
                ordered.append(s); seen.add(s)
        for name in ordered:
            spec, fam = self._specs.get(name, (None, ""))
            # 真实表若没有开关键：按宏 MF_IsSheetEnabled 的 fail-open 语义默认启用
            # （core/sheet_sync.py:84-90：开关表里没有该名 → 默认启用）。
            v = tk.BooleanVar(value=bool(self.switches.get(name, True)))
            self.sheet_vars[name] = v
            self._add_sheet_row(name, v, spec, fam)
        if not self.sheet_vars:
            # 【P2-1 空状态引导】未识别到工作表时不只报"未找到"，而是给出
            # 三步上手路径 + 直达入口，新用户零文档上手。
            empty = tk.Frame(self.sheet_inner, bg=COLOR_CARD,
                             highlightbackground=COLOR_CARDLINE, highlightthickness=1)
            empty.pack(fill="x", pady=6, padx=4)
            tk.Label(empty, text="尚未识别到工作表——按下面三步开始：",
                     bg=COLOR_CARD, fg=COLOR_HEADER, font=FONT_LABEL).pack(
                anchor="w", padx=12, pady=(10, 2))
            tk.Label(empty,
                     text="① 在上方「汇总表」区点「浏览…」选择 .xlsm 数据源（也可直接把文件拖入路径框）\n"
                          "② 读取后此处会出现每张表的处理开关，勾选本次要追加数据的表\n"
                          "③ 在「运行参数」区设好期数/轮数后，点底部「▶ 运行」",
                     bg=COLOR_CARD, fg=COLOR_MUTED, font=FONT_BASE,
                     justify="left").pack(anchor="w", padx=12)
            tk.Button(empty, text="浏览选择汇总表…", command=lambda: self._browse("template"), underline=0, takefocus=1,
                      bg=COLOR_PRIMARY, fg=COLOR_ON_PRIMARY, relief="flat", cursor="hand2",
                      font=FONT_BASE, padx=12, pady=2).pack(anchor="w", padx=12, pady=(8, 10))
        self._update_sheet_count()

    def _add_sheet_row(self, name: str, var: tk.BooleanVar, spec: dict | None = None, family_desc: str = "") -> None:
        """渲染一张工作表卡片：左侧色条(按随机写法着色) + 启用圆点 + 表名 + 类型徽标
        + 通俗说明 + 随机参数输入框；关闭启用时整体置灰。逐表独立识别。"""
        kind = (spec or {}).get("kind")
        accent, badge = KIND_STYLE.get(kind, (COLOR_ACCENT_UNKNOWN, "未识别"))
        # 卡片主体：白底 + 细边框，左侧色条区分随机写法
        card = tk.Frame(self.sheet_inner, bg=COLOR_CARD,
                        highlightbackground=COLOR_CARDLINE, highlightthickness=1, bd=0)
        card.pack(fill="x", pady=6, padx=4)
        bar = tk.Frame(card, bg=accent, width=6)
        bar.pack(side="left", fill="y")
        content = tk.Frame(card, bg=COLOR_CARD)
        content.pack(side="left", fill="both", expand=True, padx=10, pady=8)

        def _on_enter(e: Any) -> None:
            """鼠标移入：卡片边框转为主色。"""
            card.configure(highlightbackground=COLOR_PRIMARY)
        def _on_leave(e: Any) -> None:
            """鼠标移出：卡片边框恢复默认色。"""
            card.configure(highlightbackground=COLOR_CARDLINE)
        card.bind("<Enter>", _on_enter)
        card.bind("<Leave>", _on_leave)

        # 头部：启用圆点 + 勾选 + 表名 + 类型徽标(右侧)
        head = tk.Frame(content, bg=COLOR_CARD)
        head.pack(fill="x", pady=(0, 3))
        dot = tk.Label(head, text="●", bg=COLOR_CARD,
                       fg=COLOR_SUCCESS if var.get() else COLOR_MUTED,
                       font=(FONT_FAMILY, 10))
        dot.pack(side="left", padx=(0, 6))
        cb = tk.Checkbutton(head, text="处理此表", variable=var, bg=COLOR_CARD,
                            fg=COLOR_TEXT, font=FONT_BASE, activebackground=COLOR_CARD,
                            selectcolor=COLOR_CARD, cursor="hand2")
        cb.pack(side="left")
        tk.Label(head, text=name, bg=COLOR_CARD, fg=COLOR_HEADER,
                 font=FONT_LABEL).pack(side="left", padx=(10, 0))
        tk.Label(head, text=badge, bg=accent, fg=COLOR_ON_PRIMARY, font=FONT_SMALL,
                 padx=8, pady=2).pack(side="right")

        # 通俗说明（含版面识别 + 随机写法）
        # 【2026-09-17 修复 · 换行宽度硬编码】原 wraplength=600 是写死的像素值：
        # 窗口拉宽时说明文字仍在 600px 处折行、右侧大片留白；窗口收窄到卡片可用
        # 宽度 < 600 时，tk.Label 不会因父容器变窄而重排固定 wraplength，末行被裁。
        # 现绑定卡片内容区的 <Configure>，让换行宽度跟随实际可用宽度（下限 240px
        # 防极窄窗口下来回抖动）；只在数值变化时才 configure，避免布局事件风暴。
        _desc_lbl = tk.Label(content, text=_cat_description(name, spec, family_desc),
                             bg=COLOR_CARD, fg=COLOR_MUTED, font=FONT_SMALL,
                             wraplength=600, justify="left")
        _desc_lbl.pack(anchor="w", pady=(0, 4))

        def _wrap_desc(e: Any) -> None:
            """卡片宽度变化时重算说明文字换行宽度（tk.Label 自身不会跟随父容器）。"""
            try:
                want = max(240, int(e.width) - 8)
                if int(_desc_lbl.cget("wraplength")) != want:
                    _desc_lbl.configure(wraplength=want)
            except Exception:  # noqa: S110 - Configure 逐帧回调，禁止落盘
                pass
        content.bind("<Configure>", _wrap_desc)

        # 随机参数输入框（若该表有可调随机范围）
        if spec is None:
            return
        self.random_vars.setdefault(name, {})
        params = spec["params"]
        cols = min(len(params), 4)
        gridf = tk.Frame(content, bg=COLOR_CARD)
        gridf.pack(fill="x", padx=2, pady=(2, 0))
        dim = []  # 关闭启用时置灰的控件（不含勾选框本身）
        for i, (token, label, default, ptype) in enumerate(params):
            r, c = divmod(i, cols)
            cur = self.cur_random.get(name, {}).get(token, default)
            sv = tk.StringVar(value=_fmt_num(cur))
            self.random_vars[name][token] = sv
            cell = tk.Frame(gridf, bg=COLOR_CARD)
            cell.grid(row=r, column=c, padx=8, pady=4, sticky="nw")
            tk.Label(cell, text=label, bg=COLOR_CARD, font=FONT_SMALL,
                     fg=COLOR_MUTED).pack(anchor="w")
            ent = ttk.Entry(cell, textvariable=sv, width=9, font=FONT_BASE)
            ent.pack(anchor="w")
            dim.append(ent)
        unit = spec.get("unit", "")
        if unit:
            tk.Label(content, text=f"单位：{unit}", bg=COLOR_CARD,
                     font=FONT_SMALL, fg=COLOR_MUTED).pack(anchor="w", pady=(3, 0))

        # 启用状态联动：关闭时随机参数整体置灰，圆点转灰
        def _sync(*_a: Any) -> None:
            """启用状态联动：关闭时随机参数输入框置灰、圆点转灰。"""
            on = bool(var.get())
            for w in dim:
                try:
                    w.configure(state="normal" if on else "disabled")
                except Exception:  # noqa: S110 - 联动逐控件循环，失败会刷屏
                    pass
            try:
                dot.configure(fg=COLOR_SUCCESS if on else COLOR_MUTED)
            except Exception:  # noqa: S110 - 圆点置色失败不影响勾选联动
                pass
            self._update_sheet_count()   # P1-6：单卡勾选同步刷新计数徽标
        # 【P1 trace 泄漏】登记 trace id 作为回撤句柄：trace 挂在 Tk 变量上、
        # 不随控件销毁解除，只能靠 trace_remove(模式, tid) 显式解绑。
        # _sync 闭包捕获了本卡片的 dot/dim，不解绑会把已销毁控件一起钉在内存里。
        _tid = var.trace_add("write", _sync)
        # __init__ 已初始化该列表；此处兜底 getattr 是为了兼容"直接调用本方法
        # 渲染卡片"的场景（如 GUI 冒烟测试），不至于因缺属性把渲染打断。
        _traces = getattr(self, "_sheet_traces", None)
        if _traces is None:
            _traces = self._sheet_traces = []
        _traces.append((var, _tid))
        if not var.get():
            _sync()

    def _focus_first_error(self, errors: list[str]) -> None:
        """校验失败定位【P1-1】：弹出错误汇总后自动跳到第一个出错字段并聚焦。

        旧版只弹 messagebox 列出错误，用户须自己在几十个字段里找错在哪。
        据错误消息中的配置键反查 field_widgets 登记表：字段若在隐藏的高级页，
        先临时切到高级模式，再切到对应标签页、聚焦并全选该输入框。
        【2026-09-06 审查 P0-3】错误文案已改为「中文标签 (KEY) 描述」格式，
        定位从"解析首段英文键"改为提取括号内的大写键（结构化，不受文案改动影响）。"""
        if not errors:
            return
        first_key = None
        m = re.search(r"\(([A-Z][A-Z0-9_]{1,})\)", errors[0])
        if m:
            first_key = m.group(1)
        else:
            # 兼容尚未改造的错误格式（首段裸键）
            first_key = errors[0].split(" ", 1)[0].strip()
        reg = self.field_widgets.get(first_key)
        if reg is None:
            return
        w, tab = reg
        try:
            if tab and tab != "执行开关":
                outer = self._schema_tab_outer.get(tab)
                if outer is not None:
                    if self.config_mode.get() != "advanced":
                        self.config_mode.set("advanced")
                        self._apply_config_mode()
                    self.note.select(outer)
                self.note.update_idletasks()
            if hasattr(w, "focus_set"):
                w.focus_set()
            if hasattr(w, "select_range"):
                w.select_range(0, tk.END)
        except Exception:  # noqa: S110 - 聚焦定位失败只影响体验
            pass

    def _log(self, s: str) -> None:
        """追加日志到界面文本框（按级别着色）并落盘；窗口销毁后静默。

        【P1 日志可追溯】行首补 ``[HH:MM:SS]``：界面与磁盘**同一份文本**，
        用户点「复制日志」贴回来的内容也就天然带时间。时间戳在"交给日志通道
        之前"组织好——utils/log.py 的 _disk_log 是唯一落盘口且按约定不改。
        """
        s = _stamp_line(s)
        try:
            self.log.configure(state="normal")
            tag = _log_tag(s)
            self.log.insert(tk.END, s, tag)
            self.log.see(tk.END)
            self.log.configure(state="disabled")
        except Exception as _e:
            # 窗口已销毁（运行中关闭）时界面写不进；改为落盘，不靠控制台刷屏
            _disk_log(f"! 界面日志框写入失败（正文仍会落盘）：{type(_e).__name__} -> {_e}\n")
        _disk_log(s)

    def _auto_discover(self) -> None:
        """启动时自动发现汇总表/日报表路径、恢复上次 PDF 与性能设置，最后触发读取配置。"""
        # J-1/J-3：启动偏好一次读入 —— 首次启动不自动读；自动读取开关缺省开。
        _boot = load_settings()
        try:
            self.auto_load.set(should_auto_load(_boot))
        except Exception:  # noqa: S110 - 偏好读不到就按缺省（开）
            pass
        # P3：优先使用上次成功打开的汇总表路径（若仍存在）
        # 【U-3 · 2026-11-11 真实用户模拟】路径失效要给可理解的提示：
        #   用户只看到「路径没了」时会当成 bug；这里明说是文件被移动/删除，
        #   并在自动发现补回来时告诉他「已经找回来了」，不用再手动选。
        last = load_settings().get("last_template")
        if last and os.path.exists(last):
            self.template_path.set(last)
        else:
            if last:
                self._log("ℹ 上次的汇总表路径已失效（文件已移动或删除）：%s\n" % last)
            p = _auto_discover_template(HERE, "汇总表")
            if p:
                self.template_path.set(p)
                if last:
                    self._log("ℹ 已在程序目录自动找到汇总表：%s\n" % p)
            else:
                # 不回退到硬编码绝对路径（跨机器会指向错误位置）；给出友好提示，等待用户浏览
                self._log("未在程序目录找到汇总表 .xlsm，请点击「浏览…」手动选择。\n")
        # 日报表：优先上次路径，否则按文件名含“日报表/日报”自动发现（strict，避免误填汇总表）
        last_d = load_settings().get("last_daily")
        if last_d and os.path.exists(last_d):
            self.daily_path.set(last_d)
        else:
            if last_d:
                self._log("ℹ 上次的日报表路径已失效（文件已移动或删除）：%s\n" % last_d)
            d = _auto_discover_template(HERE, "日报表", strict=True)
            if d:
                self.daily_path.set(d)
                if last_d:
                    self._log("ℹ 已在程序目录自动找到日报表：%s\n" % d)
        # PDF 导出设置：优先上次持久化的路径与勾选状态
        last_pdf = load_settings().get("last_pdf")
        if last_pdf and os.path.exists(os.path.dirname(last_pdf)):
            self.pdf_path.set(last_pdf)
        try:
            s = load_settings()
            if "export_pdf" in s:
                self.export_pdf.set(bool(s["export_pdf"]))
            if "pdf_append_date" in s:
                self.pdf_append_date.set(bool(s["pdf_append_date"]))
            if "pdf_mode" in s and s["pdf_mode"] in ("dialog", "com"):
                self.pdf_mode.set(s["pdf_mode"])
            if "recalc_mode" in s and s["recalc_mode"] in ("full", "auto", "minimal"):
                self.recalc_mode.set(s["recalc_mode"])
            if "config_mode" in s and s["config_mode"] in ("core", "advanced"):
                self.config_mode.set(s["config_mode"])
            if "sleep_scale" in s:
                try:
                    self.sleep_scale.set("{:.2f}".format(float(str(s["sleep_scale"]).strip())))
                except Exception as _e:
                    _disk_log(f"! 配置：sleep_scale 非法改用缺省：{type(_e).__name__} -> {_e}\n")
            if "rounds" in s:
                try:
                    rv = int(s["rounds"])
                    if rv >= 1:
                        self.rounds.set(str(rv))
                except Exception as _e:
                    _disk_log(f"! 配置恢复：轮数非法，已用缺省：{type(_e).__name__} -> {_e}\n")
        except Exception as _e:
            _disk_log(f"! 配置恢复：读取设置失败，本次按缺省启动：{type(_e).__name__} -> {_e}\n")
        # P1 配置分层：按持久化模式（默认核心）显隐高级标签页
        self._apply_config_mode()
        # J-1：首次启动不自动读 —— 用户还没看清界面就弹「读取失败」是最糟的第一印象。
        # J-3：开关关闭时同样不自动读，由用户自己点「读取配置」。
        # 非首次且开关开启：延时 500ms，让首屏先画完再读，失败弹窗不会盖住空界面。
        if is_first_run(_boot):
            try:
                _boot["startup_seen"] = True
                save_settings(_boot)
            except Exception as _e:  # noqa: BLE001 - 偏好落盘失败不应影响启动
                _disk_log(f"! 首次启动标记未持久化（下次仍按首次处理）：{type(_e).__name__} -> {_e}\n")
            self._log("首次启动：已保留/找到汇总表路径。确认无误后点「读取配置」开始。\n")
        elif getattr(self, "auto_load", None) is not None and self.auto_load.get():
            self.root.after(500, self._load_config)
        else:
            self._log("自动读取已关闭：选好文件后点「读取配置」。\n")

    def _on_auto_load_toggle(self) -> None:
        """J-3：「选完自动读取」开关落盘 + 可见提示（不静默改行为）。"""
        on = bool(self.auto_load.get())
        try:
            s = load_settings()
            s["auto_load_config"] = on
            save_settings(s)
        except Exception as _e:  # noqa: BLE001 - 落盘失败只留痕，不改当前会话行为
            _disk_log(f"! 自动读取开关未持久化（本次仍生效）：{type(_e).__name__} -> {_e}\n")
        self._log("已%s「选完自动读取」——%s\n" % (
            "开启" if on else "关闭",
            "选完/拖入文件后会自动读取配置。" if on else "选完文件后请手动点「读取配置」。"))

    def _set_template(self, p: str) -> None:
        """设置汇总表路径（拖拽/浏览共用）：持久化 + 触发读取配置。"""
        if not p:
            return
        self.template_path.set(p)
        try:
            s = load_settings(); s["last_template"] = p; save_settings(s)
        except Exception as _e:
            _disk_log(f"! 模板路径未持久化（下次启动需重选）：{type(_e).__name__} -> {_e}\n")
        # J-3：自动读取关闭时只记路径，不触发后台读取（选错文件可立刻重选）。
        if getattr(self, "auto_load", None) is None or self.auto_load.get():
            self._load_config()
        else:
            self._log("已选择汇总表；自动读取已关闭，请点「读取配置」。\n")

    def _set_daily(self, p: str) -> None:
        """设置日报表路径（拖拽/浏览共用）：持久化 + 日志。"""
        if not p:
            return
        self.daily_path.set(p)
        try:
            s = load_settings(); s["last_daily"] = p; save_settings(s)
        except Exception as _e:
            _disk_log(f"! 日报表路径未持久化（下次启动需重选）：{type(_e).__name__} -> {_e}\n")
        self._log(f"已选择日报表：{os.path.basename(p)}")

    def _set_pdf(self, p: str) -> None:
        """设置 PDF 保存路径（拖拽/浏览共用）：持久化 + 日志。"""
        if not p:
            return
        self.pdf_path.set(p)
        try:
            s = load_settings(); s["last_pdf"] = p; save_settings(s)
        except Exception as _e:
            _disk_log(f"! PDF 路径未持久化（下次启动需重选）：{type(_e).__name__} -> {_e}\n")
        self._log(f"已设置 PDF 保存路径：{os.path.basename(p)}")

    def _browse(self, which: str = "template") -> None:
        """文件对话框选择路径，按 which 分派到 _set_template/_set_daily/_set_pdf。"""
        if which == "pdf":
            # 【2026-09-02 全检 P1-6】去掉「所有文件 *.*」过滤器：保留它会让用户把
            # 导出目标指向任意类型的已存在文件（如 重要报告.docx），而导出第一步
            # 正是无条件删除目标路径 -> 用户文件直接消失。只留 *.pdf 一道。
            # 后端 wps_pdf._guard_pdf_target 另有扩展名 + %PDF- 魔数双校验兜底。
            p = filedialog.asksaveasfilename(
                title="选择 PDF 保存位置",
                filetypes=[("PDF 文件", "*.pdf")],
                defaultextension=".pdf")
            if not p:
                return
            self._set_pdf(p)
            return
        if which == "daily":
            p = filedialog.askopenfilename(
                title="选择日报表 xlsm（报告文件）",
                filetypes=[("Excel 宏工作簿", "*.xlsm"), ("所有文件", "*.*")])
            if not p:
                return
            self._set_daily(p)
            return
        p = filedialog.askopenfilename(
            title="选择汇总表 xlsm（数据源）",
            filetypes=[("Excel 宏工作簿", "*.xlsm"), ("所有文件", "*.*")])
        if p:
            self._set_template(p)

    def _cancel_drain(self) -> None:
        """取消周期派发任务的 after 句柄（幂等，供所有销毁路径复用）。

        【2026-09-17 修复 · 关闭时 Tcl 报错】Tcl 的 after 定时器在解释器销毁后
        仍会触发，而对应命令已随解释器一并移除 → 输出
        ``invalid command name "..._drain_ui_queue"``（实测于 UAT 输出）。

        只在 _on_close 里取消并不充分：**任何非 WM_CLOSE 的销毁路径**都会绕过它
        （测试脚本直接 ``root.destroy()``、app.py 的异常兜底 destroy）。故把取消
        动作抽成本方法，让这些路径也能显式调用——根因是"after 未随销毁取消"，
        不是"报错信息难看"。
        """
        try:
            aid = getattr(self, "_drain_after_id", None)
            if aid:
                self.root.after_cancel(aid)
                self._drain_after_id = None
        except Exception:  # noqa: S110 - after 句柄已失效或窗口已销毁
            pass

    def _on_close(self) -> None:
        """关闭前持久化窗口尺寸与各路径/勾选状态，再销毁窗口。"""
        # 【P1 trace 泄漏】关闭前统一解绑：窗口销毁后 trace 回调会指向已死的
        # Tk 变量/控件，留在 Tkapp 全局表里就是纯泄漏。
        try:
            self._unbind_sheet_traces()
        except Exception as _e:
            _disk_log(f"! 关闭前：解绑 trace 失败（仅泄漏风险）：{type(_e).__name__} -> {_e}\n")
        # 【2026-09-17 修复】取消周期派发任务的 after 句柄：destroy 之后 Tcl 仍会
        # 执行队列中已排定的回调，此时命令已随解释器销毁 → 输出
        # `invalid command name "..._drain_ui_queue"`。见 _cancel_drain 的说明。
        self._cancel_drain()
        self._cancel_theme_poll()
        # P3：关闭时持久化窗口尺寸与当前模板路径
        try:
            s = load_settings()
            try:
                s["geometry"] = self.root.geometry()
            except Exception as _e:
                _disk_log(f"! 关闭前：窗口几何取失败（下次回默认）：{type(_e).__name__} -> {_e}\n")
            try:
                cur = self.template_path.get().strip()
                if cur:
                    s["last_template"] = cur
            except Exception as _e:
                _disk_log(f"! 关闭前：模板路径未保存：{type(_e).__name__} -> {_e}\n")
            try:
                cur_d = self.daily_path.get().strip()
                if cur_d:
                    s["last_daily"] = cur_d
            except Exception as _e:
                _disk_log(f"! 关闭前：日报表路径未保存：{type(_e).__name__} -> {_e}\n")
            try:
                cur_p = self.pdf_path.get().strip()
                if cur_p:
                    s["last_pdf"] = cur_p
                s["export_pdf"] = bool(self.export_pdf.get())
                s["pdf_append_date"] = bool(self.pdf_append_date.get())
                s["pdf_mode"] = self.pdf_mode.get().strip() or "com"
                s["recalc_mode"] = self.recalc_mode.get().strip() or "full"
                try:
                    s["sleep_scale"] = "{:.2f}".format(float(self.sleep_scale.get().strip() or "1.0"))
                except Exception:
                    s["sleep_scale"] = "1.0"
                s["rounds"] = self.rounds.get().strip() or "1"
                s["config_mode"] = self.config_mode.get().strip() or "core"
                s["ui_theme"] = self.ui_theme
            except Exception as _e:
                _disk_log(f"! 关闭前：PDF/执行页设置未保存：{type(_e).__name__} -> {_e}\n")
            save_settings(s)
        except Exception as _e:
            _disk_log(f"! 关闭前：设置写盘失败（下次启动按缺省）：{type(_e).__name__} -> {_e}\n")
        try:
            self.root.destroy()
        except Exception as _e:
            _disk_log(f"! 关闭：销毁窗口失败（进程可能无法退出）：{type(_e).__name__} -> {_e}\n")

    def _undo_last_append(self) -> None:
        """撤销最近追加 = 恢复到最近自动备份的前一版本（R3 第二步：实现已迁移至
        ``ui/backup_dialog.undo_last_append``，本方法保留为按钮 command 的薄委托）。"""
        backup_dialog.undo_last_append(
            self.root, self.template_path.get, self._restore_from_backup)

    def _restore_from_backup(self, bk: str, verb: str = "恢复") -> None:
        """用指定备份恢复汇总表【P2-3 与撤销共用核心】。

        恢复前先保全当前版本（**保全失败时如实告知"无法再撤销"**，文案见 core.restore_result_message）；verb 仅影响日志措辞（撤销=「已撤销」，时间轴恢复=「已恢复」）。

        【2026-09-17】文件操作下沉到 core.backup.restore_from_backup —— 与 Web 端
        共用同一实现（原先此处与 Web 各写一份，属"两套实现漂移"的隐患）。
        """
        from monitor_tool.core.backup import restore_from_backup, restore_result_message
        path = self.template_path.get().strip()
        try:
            res = restore_from_backup(path, bk)
            cur_bk = res.get("preBackup")
            note = (f"（恢复前已将当前版本备份至 {os.path.basename(cur_bk)}）") if cur_bk else "（⚠ 恢复前未能生成自动备份，本次无法再撤销）"
            self._log(f"已{verb}：用 {os.path.basename(bk)} 恢复汇总表{note}\n")
            messagebox.showinfo("已" + verb, restore_result_message(cur_bk))
            self._load_config()
        except Exception as e:
            messagebox.showerror("恢复失败", _friendly_error(e))

    def _list_backups(self, path: str) -> list[str]:
        """列出当前汇总表 backups/ 下全部受管备份（按文件名时间戳倒序 = 新→旧）。

        【2026-09-17】下沉到 core.backup.list_backups：受管标记（``.自动备份_`` /
        ``.预运行_``）与排序口径在桌面端与 Web 端必须完全一致，否则同一次故障
        在两条路径上会给出不同的"可恢复清单"。
        """
        from monitor_tool.core.backup import list_backups
        return list_backups(path)


    def _restore_pick_dialog(self) -> None:
        """【P2-3】打开历史备份时间轴，可选其中一份恢复（R3 第二步：完整对话框构建已迁移至
        ``ui/backup_dialog.show_restore_picker``，本方法保留为薄委托）。"""
        backup_dialog.show_restore_picker(
            self.root, self.template_path.get, self._restore_from_backup)

    def _patch_template_dialog(self) -> None:
        """一键修补宏——选汇总表后调用 core SSOT 幂等修复宏，免开发者步骤。"""
        from monitor_tool.core.template_patch import patch_template
        p = filedialog.askopenfilename(
            title="选择要修补宏的汇总表（.xlsm）",
            filetypes=[("Excel 宏工作簿", "*.xlsm"), ("所有文件", "*.*")])
        if not p:
            return
        self._log(f"开始修补宏：{p}\n")
        try:
            rep = patch_template(p)
        except Exception as e:
            messagebox.showerror("补丁失败", _friendly_error(e))
            self._log(f"! 补丁失败：{e}\n")
            return
        # 【2026-09-05 P1 根治】先查 error 再查 after：
        # repair_macro 的 4 条早退分支只往 report["error"] 写原因、after 仍是修复前状态，
        # 原实现只看 after → 一律退化成「未知问题，详见日志」，用户拿不到真正原因。
        err = rep.get("error")
        after = rep.get("after") or {}
        donor = rep.get("donor")
        if err:
            msg = str(err)
            if donor:
                msg += f"\n\ndonor：{donor}"
            messagebox.showerror("修补宏失败", msg)
            self._log(f"! 修补宏失败：{msg}\n")
            return
        if after.get("ok"):
            messagebox.showinfo("补丁完成", f"模板宏已修复/确认完整：\n{p}")
            self._log(f"模板补丁完成（宏完整且已打补丁）：{p}\n")
        else:
            messagebox.showwarning("补丁后仍有问题", after.get("detail", "未知问题，详见日志。"))
            self._log("! 补丁后仍有问题：{}\n".format(after.get("detail", "")))

    def _load_config(self) -> None:
        """读取模板配置（非阻塞：在后台线程开簿/扫描，避免大模板卡住界面）。"""
        path = self.template_path.get().strip()
        if not path:
            self._log("请先选择汇总表文件。\n")
            return
        if not os.path.exists(path):
            messagebox.showerror("错误", f"汇总表文件不存在：\n{path}")
            return
        if not path.lower().endswith(".xlsm"):
            messagebox.showwarning("格式提示",
                "所选文件不是 .xlsm（启用宏的表格）。\n宏可能无法运行，建议选择带宏的 .xlsm 模板。")
        if self._loading:
            return
        self._loading = True
        self._set_status("读取中…", "busy")
        self._set_busy(True)
        self.root.update()

        # P2 看门狗：后台线程若异常终止或卡死，_loading 会恒为 True，
        # 令 运行/保存/重扫 按钮被永久禁用（只能重启程序）。故登记令牌并定时复核。
        self._load_token = getattr(self, "_load_token", 0) + 1
        _token = self._load_token

        def _work():
            try:
                result = _do_load(path)
            except Exception as e:
                _log_thread_exc("load", e)
                result = ("error", f"读取异常：{e}")
            # 【UAT 修复】工作线程禁触 Tk：经 UI 队列交主线程收尾
            self._ui_q.put(("finish_load", result))

        threading.Thread(target=_work, daemon=True).start()
        self.root.after(LOAD_WATCHDOG_MS, self._load_watchdog, _token)

    def _load_watchdog(self, token: int) -> None:
        """读取看门狗：超时仍未完成则复位忙态并提示，避免按钮被永久禁用。

        仅当令牌仍是最新一次读取任务时才动作（期间若已发起新读取则跳过）。"""
        if token != getattr(self, "_load_token", 0):
            return
        if not self._loading:
            return
        self._loading = False
        self._set_busy(False)
        self._log("⚠ 读取模板超时（%d 秒仍未完成），已解除按钮锁定；"
                  "请确认文件未被 WPS/Excel 占用后重试。\n" % (LOAD_WATCHDOG_MS // 1000))
        self._set_status("读取超时", "warn")

    def _finish_load(self, result: tuple) -> None:
        """后台读取完成后的主线程收尾：填充变量、重建卡片、宏完整性告警。"""
        self._loading = False
        self._set_busy(False)
        if result[0] == "error":
            messagebox.showerror("读取失败", result[1])
            self._log(result[1] + "\n")
            self._set_status("读取失败", "err")
            return
        _, all_kv, switches, detected, cur_random, specs, n_cfg, defaults, macro_report = result
        # 普通配置项：表里有的用表里的值，否则用默认
        for f in _all_config_fields():
            key = f[0]
            val = all_kv.get(key, defaults[key])
            var = self.vars.get(key)
            if var is None:
                continue
            if isinstance(var, tk.BooleanVar):
                var.set(val.strip().lower() == "true")
            else:
                var.set(val)
        self.switches = switches or {}
        self._detected = detected
        self.cur_random = cur_random
        self._specs = specs
        self._wb = None          # 读取完毕即释放；运行期全部走 specs 缓存
        self._populate_sheets()
        self._log("已读取配置：表内配置 %d 项，工作表开关 %d 项，检测到数据表 %d 张（缺失项按默认）。\n"
                  % (n_cfg, len(switches), len(detected)))
        # 宏完整性告警：宏丢失 / 未打补丁会导致“运行”失败，提前在日志+状态栏提示修复方法
        if not macro_report.get("ok"):
            self._log("⚠️ 宏完整性告警：{}\n".format(macro_report.get("detail", "")))
            self._log("   修复方法：点击汇总表区「修补宏…」按钮一键修复。\n")
            self._set_status("⚠️ 宏异常：{}".format(macro_report.get("detail", "")), "warn")
        else:
            self._set_status(f"就绪 · {os.path.basename(self.template_path.get().strip())}", "idle")

    def _set_busy(self, busy: bool) -> None:
        """读取模板期间禁用运行/读取/保存/重扫按钮，避免并发与重复触发。

        【2026-09-02 审查 🟠-2】非忙态解锁时若后台 run 线程仍在运行（self.running），
        运行/保存按钮**必须保持禁用**：保存走 openpyxl 写同一模板，而 run 线程在
        弹窗消纳后仍会 wb.Save（COM）——双后端并发写会把本次保存静默回滚，还可能
        撞固定临时名。只有 _on_run_done 收尾（running=False 置位）后才真正放行
        写模板类按钮；本方法即那道统一兜底闸门。
        """
        state = "disabled" if busy else "normal"
        for b in (self.run_btn, self.read_btn, self.save_btn, self.rescan_btn):
            if b is None:
                continue
            try:
                if (not busy) and self.running and b in (self.run_btn, self.save_btn):
                    b.configure(state="disabled")
                else:
                    b.configure(state=state)
            except Exception:  # noqa: S110 - 逐个按钮置态，失败不影响其余
                pass
        # 停止按钮与忙态相反：仅在运行中可用（读取模板期间无可停止的宏）
        sb = getattr(self, "stop_btn", None)
        if sb is not None:
            try:
                sb.configure(state=("normal" if (busy and self.running) else "disabled"))
            except Exception:  # noqa: S110 - 停止按钮置态失败不影响主流程
                pass

    def _set_log_height(self, running: bool) -> None:
        """J-6：运行中放大日志区（9→16 行），收尾恢复；控件已销毁时静默。

        高度只改 `Text` 的 `height`（行数），字号与配色不动 —— 视觉层级不因此变化，
        只是把「运行中要盯的那块」临时放大。
        """
        try:
            self.log.configure(height=log_height(running))
        except Exception:  # noqa: S110 - 窗口已销毁/控件不存在时忽略
            pass

    def _set_status(self, text: str, kind: str = "idle") -> None:
        """统一设置底部状态文字与彩色圆点的颜色。"""
        fg = {"idle": COLOR_MUTED, "busy": COLOR_PRIMARY,
              "ok": COLOR_SUCCESS, "err": COLOR_DANGER,
              "warn": COLOR_WARNING}.get(kind, COLOR_MUTED)
        try:
            self.status.configure(text=text, foreground=fg)
            self.status_dot.configure(fg=fg)
        except Exception:  # noqa: S110 - 状态栏失败不影响业务；调用频繁
            pass

    def _set_progress(self, *args: Any, **kwargs: Any) -> None:
        """线程安全更新进度条（由 run_core 的 progress_cb 经 after 调度）。"""
        if not getattr(self, "_progress_ok", True):
            return  # 进度条初始化失败过（见 _run_thread），本次运行不再对失效控件写值
        try:
            total = max(int(kwargs.get("total", args[1] if len(args) > 1 else 1)), 1)
            self.progress.configure(maximum=total)
            done = int(args[0] if args else 0)
            self.progress["value"] = min(done, total)
        except Exception:  # noqa: S110 - 进度回调高频，落盘会拖慢运行
            pass
        if len(args) > 2 and args[2]:
            self._set_status(args[2], "busy")

    def _collect_values(self) -> tuple[dict[str, str], dict[str, bool], list[str]]:
        """从面板控件收集 (config_values, sheet_values, 校验错误)。

        【2026-10-06 E 项 · B 域下沉】字段校验改为调用
        `core.config_validate.clean_config_values(raw, label_prefix=name)` ——
        与 Web `tplconfig.clean_values` **共用同一份规则与文案**。

        为什么下沉：此前桌面与 Web 各写一份校验，同一张配置表、同一套规则，
        整数上界更是桌面硬编码 `1~3650/1~3660`、Web 另写 `INT_BOUNDS`。
        两份真值、零守卫，改一侧另一侧静默分歧。现在规则在 core 一处，
        两端只是消费者；本方法剩下的独有职责只有"从控件取值"。

        **错误文案逐字不变**（桌面 UI 文案是既有用户约定）：文案里的表名前缀
        由 `label_prefix=name` 提供，与改造前 `f"{name} 的「{label}」…"` 一致。
        由 `tests/test_gui_logic.py`（桌面侧） 与
        `web/backend/tests/test_config_validate_cross.py` 双向锁定。

        校验（B2/B5 加强，规则已下沉但口径不变）：
          · GEN_START_DATE 必须为 YYYY-MM-DD 且为真实日期，否则报错；
          · enum 字段（DATE_FORMAT / CLEAR_MODE 等）取值必须落在枚举列表内；
          · GEN_PERIODS / GEN_INTERVAL_DAYS 必须为 1 起的合理正整数。
        """
        # 按 schema 遍历需要"本次实际提交了哪些键" —— 桌面口径是"控件有值才提交"
        # （`self.vars` 里存在且非空），与改造前 `if var is None: continue` 一致。
        raw: dict[str, str] = {}
        for _key, _var in self.vars.items():
            try:
                _v = _var.get()
            except Exception:  # noqa: S112 - 逐字段取值循环，批量失败会刷屏
                continue
            if _v is None:
                continue
            if isinstance(_var, tk.StringVar):
                # ⚠ 空串**必须原样提交**给 core：int 字段留空要报「不得为空」——
                # 改造前桌面就是显式报错（"原实现静默写 0 且跳过范围校验 → 期数/间隔
                # 留空时运行报『完成』却一列未追加"，P1-1）。我第一版误以为"空=不改
                # 这一项"而跳过它，被 test_readback_summary 判红 —— 守卫是对的。
                # str 字段的留空由 core 按"留空=用默认/不追加"处理，与旧行为一致。
                raw[_key] = str(_v).strip()
            else:
                raw[_key] = "true" if _var.get() else "false"
        # 文案格式与改造前逐字一致：桌面旧文案是 `「标签」(KEY) 消息`（**带配置键**，
        # 便于日志检索与 `_focus_first_error` 结构化定位），Web 不带键。
        # 配置面板是全局的（`_WeatherConfig`），**不含表名** —— 表名前缀那是
        # `_collect_random_values`（每表一张）的形态，两者别混。
        config_values, errors = clean_config_values(raw, with_key=True)
        sheet_values = {n: bool(v.get()) for n, v in self.sheet_vars.items()}
        return config_values, sheet_values, errors

    def _collect_random_values(self) -> tuple[dict[str, dict[str, float]], list[str]]:
        """从执行开关页收集各表随机参数 (dict sheet->{token:value}, 校验错误)。

        【2026-10-06 C 域第 ③步】值域校验改为调用 core 的 `coerce_param_input`
        （与 Web 入口同一函数），桌面/Web 两端从此共用一套判据与文案。

        **错误文案逐字不变** —— 桌面 UI 文案是既有用户约定，改了会让"同一个坏值
        在桌面/Web 两种说法"，比拦截本身更伤。文案黄金基准由
        `web/backend/tests/test_random_param_domain.py::test_desktop_golden_baseline`
        逐字锁死。

        各类型口径（语义未变，只是判据搬到了 core）：
          float     : 普通浮点（深度/半宽/幅度/上下限等）
          ratio01   : 0~1 闭区间（噪声占比）
          switch01  : 仅 0/1（约束开关）—— 入口**拒绝**，不再 `>=0.5` 静默归一
          int       : `int(float(raw))` 截断后须落在 1~3（峰值数量）
                       ⚠ 截断语义是复刻现状（"2.7"→2 通过），属既有行为；
                         改成"拒绝非整数"是行为变更，须单独决策，不在本次收敛内
          sign      : 归一为 ±1（正数→1，非正→-1，峰值正负）
        """
        out = {}
        errors = []
        for name, toks in self.random_vars.items():
            spec = self._specs.get(name, (None, ""))[0]
            if not spec:
                continue
            label_of = {p[0]: p[1] for p in spec["params"]}
            type_of = {p[0]: p[3] for p in spec["params"]}
            d = {}
            for token, sv in toks.items():
                raw = sv.get().strip()
                ptype = type_of.get(token)
                label = label_of.get(token, token)
                if ptype in RANDOM_PARAM_DOMAIN:
                    # 已登记 ptype：判据与文案全在 core，两端共用
                    v, msg = coerce_param_input(ptype, raw, label, name)
                    if msg:
                        errors.append(msg)
                        continue
                    d[token] = v
                    continue
                # 未登记 ptype：保持改造前行为（原样 float()，不做值域校验）。
                # 不能直接交给 coerce_param_input —— 它对未登记 ptype 会原样返回
                # **字符串** raw，那会把存进 d 的值从 float 变成 str，改了用户可见行为。
                try:
                    d[token] = float(raw)
                except ValueError:
                    errors.append(f"{name} 的「{label}」需为数字（当前：{raw}）")
            # P1-2：原判据只覆盖 inline，let 表反填零提示（Web 端 400）——判定已收到 core。
            errors.extend(random_params_problem({name: d}, desktop=True))
            out[name] = d
        return out, errors

    def _save_config(self) -> None:
        """收集并校验面板值后，一次性原子写回模板（配置+开关+随机参数）。"""
        if self._loading:
            return
        # 【2026-09-02 审查 🟠-2】运行中禁止保存：后台 run 线程仍持有 WPS 工作簿，
        # 弹窗消纳后 run_core 会 wb.Save（COM）——此刻 openpyxl 写盘必被回滚且可能
        # 撞固定临时名。方法级守卫与按钮禁用双保险（防止任何旁路触发）。
        if self.running:
            messagebox.showwarning("运行中",
                "正在运行批量追加，暂不能保存配置。\n"
                "请先等待本次运行结束（或点『停止』）后再保存，"
                "否则本次修改会被 WPS 中已打开的版本覆盖。")
            return
        path = self.template_path.get().strip()
        if not path or not os.path.exists(path):
            messagebox.showerror("错误", "请先选择有效的汇总表文件。")
            return
        if not path.lower().endswith(".xlsm"):
            messagebox.showwarning("格式提示",
                "所选文件不是 .xlsm，保存后宏可能无法运行。建议选择带宏的 .xlsm 汇总表。")
        config_values, sheet_values, errors = self._collect_values()
        if errors:
            messagebox.showerror("配置错误", "\n".join(errors))
            self._focus_first_error(errors)   # P1-1：自动跳转聚焦第一个出错字段
            return
        random_values, rerr = self._collect_random_values()
        if rerr:
            messagebox.showerror("随机参数错误",
                "\n".join(rerr) + "\n\n提示：可点『⚙ 恢复默认…』把随机参数重置为模板默认值后重试。")
            return
        config_label = _label_maps()
        try:
            # R1：配置 + 开关 + 随机参数在【一次】加载/保存内写完，原子且更快
            upd, appd, cs, cc = save_full_config(path, config_values, sheet_values,
                                                 config_label, random_values)
            messagebox.showinfo("已保存",
                "配置已写回 %s\n更新配置 %d 项，新增 %d 项；随机参数写回 %d 张表、%d 处。"
                % (os.path.basename(path), upd, appd, cs, cc))
            self._log("配置写回（更新 %d，新增 %d）；随机参数写回 %d 张表 %d 处。\n"
                      % (upd, appd, cs, cc))
        except Exception as e:
            messagebox.showerror("保存失败", _friendly_error(e))

    def _reset_defaults(self) -> None:
        """恢复全部配置项/工作表开关/随机参数为默认值。

        【P0-2 交互安全】该操作一次清空 用户全部手工调整（含隐藏高级页字段、
        工作表勾选、随机参数），属破坏性操作——原版与「运行」并排在一级执行条
        且无任何确认，误触即静默丢失。现移入次操作排并强制二次确认，
        确认框列明将被重置的范围，让用户在知情前提下决定。"""
        n_cfg = sum(1 for f in _all_config_fields() if f[0] in self.vars)
        n_sheets = len(self.sheet_vars)
        n_rand = len(self.random_vars)
        if not messagebox.askyesno(
                "确认恢复默认",
                "即将把以下内容全部重置为默认值（不可撤销）：\n\n"
                "· 面板配置 %d 项（含高级页：天气 / 列映射 / 校验边界 / 性能）\n"
                "· 工作表启用开关 %d 项（全部恢复为勾选）\n"
                "· %d 张表的随机参数范围\n\n"
                "是否继续？" % (n_cfg, n_sheets, n_rand)):
            return
        defaults = _config_defaults()
        for f in _all_config_fields():
            key = f[0]
            var = self.vars.get(key)
            if var is None:
                continue
            if isinstance(var, tk.BooleanVar):
                var.set(defaults[key].lower() == "true")
            else:
                var.set(defaults[key])
        for v in self.sheet_vars.values():
            v.set(True)
        for name, toks in self.random_vars.items():
            spec = self._specs.get(name, (None, ""))[0]
            if not spec:
                continue
            def_of = {p[0]: p[2] for p in spec["params"]}
            for token, sv in toks.items():
                sv.set(_fmt_num(def_of.get(token, 0)))
        self._log("已恢复全部默认配置。\n")

    def _toggle_all(self, val: bool) -> None:
        """一键全选/全不选所有工作表开关。"""
        for v in self.sheet_vars.values():
            v.set(val)

    def _run(self) -> None:
        """运行入口：校验路径/可写性/配置后组装参数对象，交后台线程执行。"""
        if self.running or self._loading:
            return
        if not HAS_COM:
            messagebox.showerror("不可用", "运行组件缺失，无法运行。请重新获取完整版工具后在有 WPS 的环境运行。")
            return
        path = self.template_path.get().strip()
        if not path or not os.path.exists(path):
            messagebox.showerror("错误", "请先选择有效的汇总表文件。")
            return
        # 日报表：可选；若提供则校验存在性与格式
        daily = self.daily_path.get().strip()
        if daily:
            if not os.path.exists(daily):
                messagebox.showerror("错误", f"日报表文件不存在：{daily}")
                return
            if not daily.lower().endswith(".xlsm"):
                messagebox.showwarning("格式提示",
                    "所选日报表不是 .xlsm，刷新外部链接可能异常。建议选择带宏的 .xlsm。")
        # PDF 导出设置（仅当勾选且提供了日报表时生效；PDF 取自日报表）
        export_pdf = bool(self.export_pdf.get())
        pdf_append_date = bool(self.pdf_append_date.get())
        pdf_path = self.pdf_path.get().strip()
        if export_pdf and daily:
            if pdf_path:
                if not pdf_path.lower().endswith(".pdf"):
                    pdf_path += ".pdf"
                d = os.path.dirname(pdf_path) or os.path.dirname(daily)
                if not os.path.isdir(d):
                    messagebox.showerror("错误", f"PDF 保存目录不存在：{d}")
                    return
                if not os.access(d, os.W_OK):
                    messagebox.showerror("无法写入", f"PDF 保存目录不可写：{d}")
                    return
                # P2：显式指定路径同样要确认覆盖，否则会静默覆盖用户已有 PDF
                if os.path.exists(pdf_path) and not messagebox.askyesno(
                        "覆盖确认",
                        f"PDF 文件已存在：\n{os.path.basename(pdf_path)}\n\n是否覆盖？"):
                    self._log(f"PDF 导出已跳过（用户拒绝覆盖）：{os.path.basename(pdf_path)}\n")
                    export_pdf = False
            else:
                pdf_path = os.path.splitext(daily)[0] + ".pdf"
                # 默认同名 PDF 已存在时询问覆盖，避免静默覆盖用户旧报告
                if os.path.exists(pdf_path) and not messagebox.askyesno(
                        "覆盖确认",
                        f"PDF 文件已存在：\n{os.path.basename(pdf_path)}\n\n是否覆盖？"):
                    self._log(f"PDF 导出已跳过（用户拒绝覆盖）：{os.path.basename(pdf_path)}\n")
                    export_pdf = False
        elif export_pdf and not daily:
            messagebox.showwarning("PDF 跳过", "未选择日报表，自动导出 PDF 已跳过（PDF 来自日报表）。")
            export_pdf = False
        # P1 预检：汇总表不可写（只读/被占用）时直接阻断，避免 WPS 内保存到一半才失败
        if not os.access(path, os.W_OK):
            messagebox.showerror("无法写入",
                "汇总表文件不可写（可能被设为只读，或被 WPS/Excel 占用）。\n"
                "请解除只读属性或关闭占用程序后重试。")
            return
        if not path.lower().endswith(".xlsm"):
            messagebox.showwarning("格式提示",
                "所选文件不是 .xlsm，写回后宏可能无法运行。建议选择带宏的 .xlsm 汇总表。")
        # 逐轮轮数 K：口径收进 core.run_params（单一权威源，Web API 同源）——
        # 非法/低于下限回落 1、超上限钳到 ROUNDS_MAX，语义与原逐行实现一致；
        # 告警日志只在「确实被钳制」时保留（用户需要知道 400 变成了 365）。
        _rounds_raw = self.rounds.get().strip()
        rounds, _rounds_clamped = run_params.coerce_rounds(_rounds_raw)
        if _rounds_clamped and _rounds_raw.isdigit() and int(_rounds_raw) > ROUNDS_MAX:
            self._log("⚠ 轮数 %d 超过上限 %d，已按 %d 执行（如需更多请分批运行）。\n"
                      % (int(_rounds_raw), ROUNDS_MAX, ROUNDS_MAX))
        config_values, sheet_values, errors = self._collect_values()
        if errors:
            messagebox.showerror("配置错误", "\n".join(errors))
            self._focus_first_error(errors)   # P1-1：自动跳转聚焦第一个出错字段
            return
        # 【U-6 · 2026-11-11 真实用户模拟】大额操作前确认：期数/轮数 > 10 时，
        # 误点一次要等很久，还会往汇总表里追加难以撤销的多期数据；小额日常操作不打扰。
        _dl_cnt = len(parse_date_list(str(config_values.get("GEN_DATE_LIST", ""))).valid)
        try:
            _periods = int(str(config_values.get("GEN_PERIODS", "1")).strip())
        except (TypeError, ValueError):
            _periods = 1
        if _dl_cnt > 0:
            _periods = _dl_cnt
        if run_params.needs_run_confirmation(rounds, _periods):
            if not messagebox.askyesno(
                    "确认运行",
                    "即将追加 %d 期数据（逐轮轮数 %d）。\n\n"
                    "数据会写入汇总表并自动备份；如参数不对请点「取消」返回修改。"
                    % (_periods, rounds)):
                self._log("已取消本次运行（大额操作确认中选择取消）。\n")
                return

        random_values, rerr = self._collect_random_values()
        if rerr:
            messagebox.showerror("随机参数错误",
                "\n".join(rerr) + "\n\n提示：可点『⚙ 恢复默认…』把随机参数重置为模板默认值后重试。")
            return
        # 日期清单在单趟与逐轮两条路径都按清单精确追加（_mfReadGenParams 可从
        # 配置表读取 GEN_DATE_LIST），此处无需任何"清单仅逐轮生效"的警告。
        macro = self.macro_var.get().strip()
        config_label = _label_maps()
        _rm = run_params.coerce_recalc_mode(self.recalc_mode.get())
        # P2：须为 [0,10] 内的有限数（口径收进 core.run_params，Web API 同源）。
        # 负值会让 time.sleep 抛错并被上层吞掉（静默跳过日报表刷新）；inf 会令线程
        # 永久挂起；nan 同理 —— 三者都不可放行；0 合法（= 不等待）。
        _ss_raw = self.sleep_scale.get().strip() or "1.0"
        _ss, _ss_fell = run_params.coerce_sleep_scale(_ss_raw)
        if _ss_fell:
            self._log(f"⚠ 等待时间系数 {_ss_raw!r} 非法（应为 0~10 的数字），已回退 1.0。\n")
        ns = types.SimpleNamespace(
            template_path=path, macro=macro,
            config_values=config_values, sheet_values=sheet_values,
            config_label_map=config_label, random_values=random_values,
            daily_path=daily,
            export_pdf=export_pdf, pdf_path=pdf_path, pdf_append_date=pdf_append_date,
            rounds=rounds, pdf_mode=(self.pdf_mode.get().strip() or "com"),
            recalc_mode=_rm, sleep_scale=_ss)
        # 进度回调：投递到 UI 队列，由主线程 _drain_ui_queue 派发
        # （【UAT 修复】3.14 tkinter 工作线程禁触 Tk，禁止直接 after）
        ns.progress_cb = lambda done, total, msg=None: self._ui_q.put(
            ("progress", done, total, msg))
        # 运行期统一禁用 读取/保存/重扫/运行 按钮，避免并发与重复触发
        self.running = True
        self._cancel.clear()
        ns.cancel_event = self._cancel
        # 卡住看门狗：记录最近一次进度时间，超时则提示（参数用 list 以便在回调中更新）
        # 【P1 去重】list 槽位约定：
        #   _seen[0] = 最近一次进度更新的时刻（time.time）
        #   _seen[1:] = 本段停滞"已告警"标记（长度>1 即已告警过）
        # 槽位 1 起由 _run_watchdog 追加、由 _progress_cb 清空，二者互为逆操作。
        self._run_token = getattr(self, "_run_token", 0) + 1
        _seen = [time.time()]
        _orig_cb = ns.progress_cb

        def _progress_cb(done, total, msg=None):
            _seen[0] = time.time()
            # 进度恢复即清空"已告警"标记：下一次真正的停滞仍可告警。
            # 缺失这一步会让程序在整个进程生命周期内只告警一次。
            del _seen[1:]
            if _orig_cb:
                _orig_cb(done, total, msg)

        ns.progress_cb = _progress_cb
        self.root.after(RUN_STALL_WARN_MS, self._run_watchdog, self._run_token, _seen)
        self._set_busy(True)
        self._set_status("运行中...", "busy")
        self._set_log_height(True)      # J-6：运行中把日志区放大，排障不用手动翻
        # 显示进度条（逐轮模式显示 K 步；单趟显示为两步进度）
        try:
            self.progress.pack(side="left", fill="x", expand=True, padx=(0, 12))
            self.progress.configure(mode="determinate", value=0, maximum=max(rounds, 1))
            self._progress_ok = True
        except Exception as _p_exc:
            # 进度条挂不上时置标志，_set_progress 对失效控件写值同样会静默吞 ——
            # 让后续更新短路（2026-10-07 审查 M2：静默点必须留痕/自保护）。
            self._progress_ok = False
            try:
                _disk_log(f"! 进度条初始化失败（本次运行无进度显示）：{type(_p_exc).__name__} -> {_p_exc}\n")
            except Exception:  # noqa: S110 - 留痕自身失败，落盘已试过
                pass
        # 【P1 日志可追溯】运行分隔头：带版本号与会话序号，便于用户回传日志后
        # 定位"哪次运行、哪个版本"（日志会轮转，同一文件混有多个版本/多天记录）。
        self._run_started_at = time.time()
        try:
            _ver = _get_app_version()
        except Exception:
            _ver = "unknown"
        self._log("===== 运行开始 #%d | v%s | %s | 宏：%s | 轮数 %d =====\n"
                  % (self._run_token, _ver,
                     datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                     macro, rounds))
        t = threading.Thread(target=self._run_thread, args=(ns,), daemon=True)
        t.start()

    def _stop_run(self) -> None:
        """请求停止：置位取消事件。指令在 run_core 的安全点生效，不中断进行中的 COM 调用。"""
        try:
            self._cancel.set()
            self._log("已请求停止：将在当前步骤结束后停止（已追加的数据会照常保存）…\n")
            self._set_status("正在停止…", "warn")
        except Exception as e:
            self._log(f"停止请求失败：{e}\n")

    def _run_watchdog(self, token: int, last_seen: list) -> None:
        """运行期卡住告警：超过阈值仍无进度更新则提示用户检查 WPS 弹窗，并解锁非运行按钮。

        不强行中断后台线程（COM 调用无法安全中断），只保证用户不会面对一个
        完全冻结、无任何提示、也无法操作的界面。

        【2026-09-02 审查 🟠-2】解锁范围收紧：疑似卡住 ≠ 运行已结束——后台 run
        线程仍在跑，弹窗消纳后 run_core 会继续 wb.Save（COM）。此时若把「保存配置」
        也解锁，用户点保存 → openpyxl 写同一模板 → 双后端并发写 + 固定临时名冲突
        （与 P0-B 同源）。故只解锁只读路径（读取/重扫），写模板的保存按钮保持禁用，
        须等 _on_run_done 真正收尾后统一放行。

        【2026-09-05 P1 去重】每个停滞段（两次进度更新之间）只告警一次：
        ``last_seen[1:]`` 非空即本段已告警；进度恢复时由 ``_progress_cb`` 清空该
        标记。告警文案的秒数取**真实已耗时** ``elapsed``，而非写死的阈值常量。
        """
        if token != getattr(self, "_run_token", 0) or not self.running:
            return
        elapsed = time.time() - (last_seen[0] if len(last_seen) else time.time())
        if elapsed < RUN_STALL_WARN_MS / 1000.0:
            # 进度已恢复（或尚未到阈值）：清空"本段已告警"标记，
            # 保证下一次真正的停滞还能告警——不能只靠"进程内告警过一次"来去重。
            if len(last_seen) > 1:
                del last_seen[1:]
            # 【U-4 · 2026-11-11 真实用户模拟】等待期心跳：
            #   60 秒起每轮轮询（默认 30 秒）给一条「还在跑」，
            #   让用户知道不是卡死；进度恢复后计时清零，下一段停滞重新计。
            if elapsed >= RUN_HEARTBEAT_AFTER_MS / 1000.0:
                _hb_last = getattr(self, "_run_hb_elapsed", 0.0)
                if elapsed - _hb_last >= RUN_WATCHDOG_POLL_MS / 1000.0 - 0.5:
                    self._run_hb_elapsed = elapsed
                    self._log("⌛ 已等待 %d 秒，WPS 可能正在处理"
                              "（程序仍在运行，请稍候）…\n" % int(elapsed))
            else:
                self._run_hb_elapsed = 0.0
        elif len(last_seen) == 1:
            # 本段首次告警：秒数用真实已耗时（跑 40 分钟的任务日志里
            # 写的不再是恒定 300，而是首次轮询到的真实秒数）。
            self._log("⚠ 已 %d 秒无进度更新，疑似卡住：请检查 WPS 是否弹出对话框"
                      "（如宏安全提示、文件占用提示），处理后本程序会继续；"
                      "若确认无望可点『停止』。\n" % int(elapsed))
            self._set_status("疑似卡住（检查 WPS 弹窗）", "warn")
            # 置位"本段已告警"标记，后续轮询不再重复刷同一条告警。
            last_seen.append(1)
            # 解锁读取/重扫（只读、不写模板），避免整窗被锁死；
            # 运行按钮与保存按钮保持禁用：运行未结束前不得写模板（防并发双写）。
            # run_btn 也保持禁用——原实现未解锁 run_btn，此处延续防重复触发语义。
            for b in (self.read_btn, self.rescan_btn):
                try:
                    b.configure(state="normal")
                except Exception:  # noqa: S110 - 看门狗轮询逐个解锁按钮
                    pass
        # 轮询重排必须在两个分支之外：早退会让看门狗永久停摆，之后卡死无人提示。
        # （2026-09-06 残留清理：移除包裹 if/elif 的空 try/finally: pass 壳——
        #   历史版本 finally 内有重排逻辑，搬迁后遗留，异常路径与无 try 等价。）
        self.root.after(RUN_WATCHDOG_POLL_MS, self._run_watchdog, token, last_seen)

    def _run_thread(self, ns: types.SimpleNamespace) -> None:
        """工作线程：写回随机参数 → COM 初始化 → run_core → 恢复 stdout 并回主线程收尾。"""
        old = sys.stdout
        # 【P1 日志可追溯】用带时间戳的重定向器：run_core 的全部 print 输出
        # 都经此落盘，补上 [HH:MM:SS] 后用户回传的日志才有时间轴。
        # 【2026-09-06 遗留①】绑定 owner_ident（只认本线程输出）+ 持有原 stdout；
        # 还原仅在"当前 sys.stdout 仍是本重定向器"时执行，杜绝与被解锁线程的还原竞态。
        _redir = _StampedRedirector(self._ui_q, owner_ident=threading.get_ident(), orig=old)
        sys.stdout = _redir
        err = None
        _result = None   # run_core 的结构化结果（RunResult），供摘要弹窗
        try:
            # COM 必须在工作线程显式初始化单元（STA），且必须先于任何 COM 调用——
            # 包括 _apply_random_values 走的 COM 写回后端（Dispatch KET.Application），
            # 否则 Dispatch 可能 RPC_E_COINIT_NOT_CALLED（2026-09-06 审查 H-1：原先
            # CoInitialize 位于随机写回之后，默认后端改为 COM 后暴露该顺序隐患）。
            # 若 pythoncom 已自动初始化，CoInitialize 为引用计数式，与下方 CoUninitialize 配对，安全无害。
            try:
                pythoncom.CoInitialize()
            except Exception as _e:
                _disk_log(f"! COM 初始化失败（可能 RPC 报错）：{type(_e).__name__} -> {_e}\n")
            # 【ADR-1 决策① · 2026-10-17】随机参数不再由编排层写盘，改随 RunConfig
            # 进入 run_core，在 S1 打开/复用 wb 之后、宏之前写进**同一个 COM 会话**。
            # 旧做法：此处 DispatchEx 另起实例写盘 → run_core 复用 WPS 内存里的旧副本
            # ⇒ 参数"写成功了"但宏跑的是旧值（1a 放开"文件开着也能跑"后这条路径才可达）。
            # 留痕由 run_core 内部打印；写失败由 run_core 统一抛出（绝不基于错配置跑宏）。
            _wnotes: list[str] = []
            # 方案 C：原先 16 个实参的展开收敛为单个 RunConfig 参数对象。
            # pdf_mode / recalc_mode / sleep_scale 的缺省值改由 RunConfig 的字段
            # 默认值兜底，不再需要此处散落的 getattr(ns, "x", 默认)。
            _result = run_core(RunConfig(
                template_path=ns.template_path, macro=ns.macro,
                config_values=ns.config_values, sheet_values=ns.sheet_values,
                config_label_map=ns.config_label_map, daily_path=ns.daily_path,
                export_pdf=ns.export_pdf, pdf_path=ns.pdf_path,
                pdf_append_date=ns.pdf_append_date, rounds=ns.rounds,
                pdf_mode=ns.pdf_mode, recalc_mode=ns.recalc_mode,
                sleep_scale=ns.sleep_scale,
                progress_cb=ns.progress_cb, cancel_event=ns.cancel_event,
                # 【ADR-1 决策①】交给 run_core 在会话内写入；_wnotes 由其内部填充
                random_values=ns.random_values, random_notes=_wnotes,
            ))
        except Exception as e:
            err = e
            _log_thread_exc("run", e)
            print(f"运行异常：{e}")
            # 【2026-09-06 审查 P0-1】宏失败但前若干轮已落盘时，run_core 把
            # RunResult 挂在异常上带回——部分成功的轮次信息不能因报错而丢。
            _result = getattr(e, "run_result", None)
        finally:
            # 工作线程中使用 COM 必须显式初始化/反初始化单元（否则可能 RPC_E_COINIT_NOT_CALLED）。
            # 若 pythoncom 已自动初始化，CoInitialize 为引用计数式、CoUninitialize 与之配对，安全无害。
            try:
                pythoncom.CoUninitialize()
            except Exception as _e:
                _disk_log(f"! COM 反初始化失败（可能残留单元）：{type(_e).__name__} -> {_e}\n")
            # 防御：仅当 stdout 仍指向本重定向器时才还原（否则说明已有别人接管，不动）
            if sys.stdout is _redir:
                sys.stdout = old
            try:
                # 【UAT 修复】工作线程禁触 Tk：完成/错误一并经 UI 队列派发。
                # 【2026-09-06 审查 P0-1】附加结构化摘要（RunResult.summary_lines），
                # 供主线程弹「运行结果」对话框——零追加/部分失败不再只报绿色「完成」。
                _summary, _level = None, "ok"
                if _result is not None:
                    try:
                        _summary = "\n".join(_result.summary_lines())
                        _level = _result.outcome
                    except Exception as _e:
                        _summary, _level = None, "ok"
                        # 摘要组装失败要留痕（日志里已有 run_core 打印的同份摘要可兜底）
                        try:
                            _disk_log(f"! 运行结果摘要组装失败：{type(_e).__name__} -> {_e}\n")
                        except Exception:  # noqa: S110 - 留痕自身失败，落盘已试过
                            pass
                self._ui_q.put(("done", err is None, err, _summary, _level))
            except Exception as _q_exc:
                # 队列异常理论上不可能；但一旦发生，UI 将永久停在忙态且看不到
                # 任何收尾 —— 必须留痕（2026-10-07 审查 M2：与上方摘要失败的
                # 留痕口径对齐，不再裸 pass）。
                try:
                    _disk_log(f"! 运行收尾事件投递队列失败：{type(_q_exc).__name__} -> {_q_exc}\n")
                except Exception:  # noqa: S110 - 留痕自身失败，落盘已试过
                    pass

    def _show_run_summary(self, summary: str, level: str = "ok") -> None:
        """运行结束的结构化结果摘要弹窗【2026-09-06 审查 P0-1】。

        旧实现只有二值结果：绿色「完成」或红色「运行失败」。零追加、部分轮
        失败、PDF 失败、回读对账不一致都只能翻日志发现——而程序自己都打印
        「不要仅凭完成二字判断成功」，等于把判断责任推给了用户。
        现按 run_core 汇聚的运行事实分三档弹窗：
          ok   → showinfo「运行完成」；
          zero → showwarning「运行完成（未追加数据）」；
          warn → showwarning「运行完成（有需要核对的事项）」。
        摘要正文由 RunResult.summary_lines 生成（与日志一致，可回传可核对）。
        """
        try:
            if level == "zero":
                messagebox.showwarning("运行完成（未追加数据）", summary)
            elif level == "warn":
                messagebox.showwarning("运行完成（有需要核对的事项）", summary)
            else:
                messagebox.showinfo("运行完成", summary)
        except Exception:  # noqa: S110 - 收尾弹窗失败不应打断收尾流程
            pass  # 弹窗失败不影响收尾（日志里已有同一份摘要）

    def _on_run_done(self, ok: bool = True) -> None:
        """运行收尾：解除忙态、隐藏进度条、按结果设置状态与日志。"""
        self.running = False
        # 失效看门狗轮询（递增令牌即可让已排队的回调自动跳过）
        # 先取旧值再递增：分隔头要打印的是"本次运行"的序号（兜底二次调用时仍对得上）。
        _run_no = getattr(self, "_run_token", 0)
        self._run_token = _run_no + 1
        self._set_busy(False)     # 重新启用 读取/保存/重扫/运行 按钮
        self._set_log_height(False)   # J-6：收尾恢复日志区高度（把版面还给主区）
        # 运行结束隐藏进度条（保留状态文字与彩色圆点传达结果）
        try:
            self.progress.pack_forget()
        except Exception:  # noqa: S110 - 进度条已隐藏或不存在
            pass
        # 【P1 日志可追溯】结束分隔头带上本次运行耗时：与开头"运行开始 #N"
        # 成对出现，用户回传日志后能直接读出"这一趟跑了多久"。
        try:
            _dur = max(time.time() - getattr(self, "_run_started_at", 0.0), 0.0)
        except Exception:
            _dur = 0.0
        if ok:
            self._set_status("完成", "ok")
            self._log("===== 运行结束 #%d | 用时 %.1f 秒 =====\n" % (_run_no, _dur))
        else:
            self._set_status("运行失败", "err")
            self._log("===== 运行结束 #%d（存在错误，见上方日志）| 用时 %.1f 秒 =====\n"
                      % (_run_no, _dur))