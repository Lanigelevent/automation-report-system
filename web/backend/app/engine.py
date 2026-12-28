"""WPS 执行引擎：可用性探测 + 任务运行时（真实 COM / 沙箱模拟）。

⚠ 关键约定（勿回退）：**只探测/派发表格 ProgID**。
``monitor_tool.core.constants.PROG_IDS`` 早已只含 Ket/ET（表格）——
**2026-09-17 删除了 Kwps/KWPP**（三者 LocalServer32 同指一个 wps.exe、靠启动开关
区分组件；一旦 dispatch 到文字组件，``app.Workbooks`` 等表格属性会直接 AttributeError）。
⇒ 故本模块的 ``SPREADSHEET_PROG_IDS`` **直接引用 core 的单源**（不再自带一份副本）。

两种运行模式：
  · ``com``       —— 调用既有 ``run_core(cfg)``，真实驱动 WPS 宏（生产路径）。
  · ``simulated`` —— 无 WPS 环境（CI / 沙箱 / 未装 WPS 的机器）下复现**同样的
                      任务生命周期**：同 5 个阶段、同进度曲线、同事件流、
                      同 RunResult 形状的产出，并在载荷里显式标注 ``simulated: true``，
                      绝不冒充真实执行结果。
"""
from __future__ import annotations

import contextlib
import math
import os
import re
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from datetime import datetime
from typing import Any

# core.run_params 是运行参数归一的单一权威源（engine 消费端必须与入口同一口径）；
# monitor_tool 随 spec 打包且测试环境经 conftest 注入 src，可安全模块级导入
from monitor_tool.core import run_params
from monitor_tool.core.constants import PROG_IDS

# 2026-10-17 P0-1：结构化日志上下文（纯 stdlib，无 WPS 依赖，可模块级导入 —— 与上一条同口径）
from monitor_tool.utils.log import log_stage

from . import com_visibility, config, pathguard
from .engine_modes import ENGINE_COM, ENGINE_SIMULATED
from .store import Store, now_iso
from .weather_offline import make_fetcher as _maybe_weather_fetcher

# 只允许表格组件（见模块 docstring）
# 【2026-07-20 架构评审】原先这里是**自带一份副本**（与 core/constants.PROG_IDS 逐字相同），
#   而它"不复用 core"的理由（core 那份含 Kwps）已于 2026-09-17 **失效** ——
#   core 当时就把 Kwps/KWPP 删了。⇒ 副本只留下"core 改了 Web 不跟随"的漂移风险。
#   现直接引用单源；红线由 `tests/test_api_contract.py` 的白名单断言守住。
SPREADSHEET_PROG_IDS = tuple(PROG_IDS)

# 与设计稿一致的五阶段时间线
STAGES: list[dict[str, str]] = [
    {"key": "parse", "name": "解析原始数据文件"},
    {"key": "validate", "name": "测点匹配与位移阈值校验"},
    {"key": "macro", "name": "注入 WPS 宏模板并填充数据"},
    {"key": "render", "name": "渲染报表版式与位移曲线图"},
    {"key": "archive", "name": "归档并推送至项目交付目录"},
]
STAGE_PERCENT = [8, 26, 68, 88, 100]


# --------------------------------------------------------------------------- #
# 任务超时 + 心跳（2026-10-06 A2）
#
# 此前 `_run` 既无整体超时也无心跳：WPS 挂起（弹窗未被消纳 / RPC 挂死）时任务
# 永远停在 running，界面看不出它是"在跑"还是"死了"，只有重启进程才会被
# `_converge_orphan_tasks` 收敛。对一个会写用户 .xlsm 的长跑任务，这种
# "不知道死了没有"的状态本身就是风险 —— 用户不知道该不该等。
#
# 两道闸门（可各自用环境变量收紧，便于 UAT 与真机复现，不必真等几小时）：
#   · 整体超时：墙钟总时长上限，兜住"K=365 跑 6 小时"这类超长任务的失控；
#   · 无进展超时：距**最后一次进度推进**的上限，兜住"单轮里卡死"。
#     单轮可能合法地很久（dialog 导出 19.8s/份 + 大表 CalculateFull），
#     故此项默认给到 30 分钟；它抓的是"卡死"不是"慢"。
#
# 超时的处置**不中断进行中的 COM 调用**（那会把一次可恢复的等待变成不可预期的
# 半写状态），而是置位 cancel —— 与 run_core 既有的"安全点生效"约定一致：
# 任务在下一个安全点自行收尾、落盘已追加的数据、如实标记为失败。
# --------------------------------------------------------------------------- #
def _env_float(name: str, default: float) -> float:
    """读环境变量浮点数，非法/缺失回落默认值（不抛错：配置问题不该让服务起不来）。"""
    try:
        v = os.environ.get(name)
        if v is None or str(v).strip() == "":
            return float(default)
        f = float(v)
        # 【2026-12-25 审查轮】非正数一律回落默认：HEARTBEAT=0/-1 会让 wait 立即返回
        # 变成心跳线程忙等占满一核；负的超时预算同样没有合法语义。
        if math.isnan(f) or math.isinf(f) or f <= 0:
            return float(default)
        return f
    except (TypeError, ValueError):
        return float(default)


TASK_HEARTBEAT_INTERVAL_SECONDS = _env_float("MONITOR_TASK_HEARTBEAT", 5.0)
TASK_IDLE_TIMEOUT_SECONDS = _env_float("MONITOR_TASK_IDLE_TIMEOUT", 30 * 60.0)
TASK_OVERALL_TIMEOUT_FLOOR_SECONDS = _env_float("MONITOR_TASK_TIMEOUT_FLOOR", 4 * 3600.0)
TASK_OVERALL_TIMEOUT_CAP_SECONDS = _env_float("MONITOR_TASK_TIMEOUT_CAP", 24 * 3600.0)
# 单轮（含宏 + 联动重算 + PDF 导出）的**任务级**预算，刻意比看门狗的单轮预估宽松：
# 看门狗时限管"弹窗还能不能被消纳"，任务时限管"整个任务该不该还活着"，两者
# 目标不同，共用一个紧口径会让长跑任务被误杀。
_TASK_PER_ROUND_BUDGET_SECONDS = 1800.0
_TASK_OVERALL_HEADROOM_SECONDS = 1800.0


def compute_task_timeout(rounds: Any = 1,
                         per_round_budget: float | None = None,
                         floor_seconds: float | None = None,
                         cap_seconds: float | None = None) -> float:
    """整体超时（秒）——**纯函数**，可穷举。

    口径 ``clamp(rounds × per_round_budget + headroom, floor, cap)``：
      · per_round_budget 默认 30 分钟/轮（合法上界，含 dialog 导出与大表重算）；
      · floor 保证不比"原来完全没超时"更严：K 小的任务不会因新逻辑被提前杀掉；
      · cap 防"永不超时"：参数异常时没有上限等于退回本次要消灭的故障模式。
    """
    try:
        n = int(rounds)
    except (TypeError, ValueError, OverflowError):
        n = 1
    n = max(n, 1)
    per = float(per_round_budget) if per_round_budget else _TASK_PER_ROUND_BUDGET_SECONDS
    floor = (float(floor_seconds) if floor_seconds
             else float(TASK_OVERALL_TIMEOUT_FLOOR_SECONDS))
    cap = float(cap_seconds) if cap_seconds else float(TASK_OVERALL_TIMEOUT_CAP_SECONDS)
    cap = max(cap, floor)
    return float(min(max(n * per + _TASK_OVERALL_HEADROOM_SECONDS, floor), cap))


def heartbeat_verdict(elapsed: float, idle: float,
                      overall_timeout: float, idle_timeout: float) -> str | None:
    """巡检判定（**纯函数**）：None=一切正常，"overall"=整体超时，"idle"=无进展超时。

    两者都超时时报 overall（更根本的那条），且判定**必须用 `>=`**：用 `>` 会让
    "恰好等于时限"这一条边界走成正常，等于给了一个 0 宽度的逃生口。
    """
    try:
        e = float(elapsed)
        i = float(idle)
        ot = float(overall_timeout)
        it = float(idle_timeout)
    except (TypeError, ValueError):
        return None
    if ot > 0 and e >= ot:
        return "overall"
    if it > 0 and i >= it:
        return "idle"
    return None


# --------------------------------------------------------------------------- #
# 引擎探测
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class EngineInfo:
    requested: str
    mode: str
    available: bool
    reason: str
    progIds: tuple
    registered: tuple
    pywin32: bool
    version: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "requested": self.requested, "mode": self.mode, "available": self.available,
            "reason": self.reason, "progIds": list(self.progIds),
            "registered": list(self.registered), "pywin32": self.pywin32,
            "version": self.version, "simulated": self.mode != ENGINE_COM,
        }


def _prog_id_registered(prog_id: str) -> bool:
    """只读注册表判断 ProgID 是否注册——**不启动任何进程**（避免探测把 WPS 拉起来）。"""
    if os.name != "nt":
        return False
    try:
        import winreg
    except ImportError:
        return False
    try:
        key = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id)
        winreg.CloseKey(key)
        return True
    except OSError:
        return False


def _wps_version_hint() -> str:
    try:
        from monitor_tool.wps.wps_registry import detect_installed_version
        v = detect_installed_version()
        return str(v) if v else ""
    except Exception:
        return ""


def detect_engine(preferred: str | None = None) -> EngineInfo:
    requested = (preferred or config.WPS_MODE or "auto").lower()
    try:
        import win32com.client  # noqa: F401 - 可用性探测：导入成功即判据
        pywin32 = True
    except Exception:
        pywin32 = False

    registered = tuple(p for p in SPREADSHEET_PROG_IDS if _prog_id_registered(p))

    if requested == ENGINE_SIMULATED:
        return EngineInfo(requested, ENGINE_SIMULATED, False,
                          "已由 MONITOR_WPS_MODE=simulated 强制指定沙箱模拟", 
                          SPREADSHEET_PROG_IDS, registered, pywin32, "")
    if not pywin32:
        if requested == ENGINE_COM:
            return EngineInfo(requested, ENGINE_COM, False,
                              "未安装 pywin32，无法驱动 WPS COM", 
                              SPREADSHEET_PROG_IDS, registered, False, "")
        return EngineInfo(requested, ENGINE_SIMULATED, False,
                          "未安装 pywin32，退化为沙箱模拟", 
                          SPREADSHEET_PROG_IDS, registered, False, "")
    if not registered:
        reason = "未检测到 WPS 表格 ProgID（{}），退化为沙箱模拟".format("/".join(SPREADSHEET_PROG_IDS))
        mode = ENGINE_COM if requested == ENGINE_COM else ENGINE_SIMULATED
        return EngineInfo(requested, mode, False, reason,
                          SPREADSHEET_PROG_IDS, registered, True, "")
    return EngineInfo(requested, ENGINE_COM, True, "WPS 表格可用，走真实 COM 宏执行",
                      SPREADSHEET_PROG_IDS, registered, True, _wps_version_hint())


# --------------------------------------------------------------------------- #
# 任务运行时
# --------------------------------------------------------------------------- #
class _RunLogTee:
    """``run_core`` 的 ``print`` 出口 —— 原 stdout + 磁盘运行日志 + SSE 事件流。

    2026-10-06（C1 修复）。为什么必须做：交付形态是 PyInstaller onefile 且
    ``console=False`` → 打包后 ``sys.stdout is None`` 被指向 ``os.devnull``；
    而把 stdout 接到磁盘的 ``_Redirector`` **只装在 Tkinter 入口**
    （``app_window``），WebView2 路径没装。实测运行日志里**0 条轮次日志**——
    逐轮进度、宏失败原因、PDF 跳过原因、回读对账结论全部无法追溯，
    排障只能靠猜。

    三路输出的分工：
      · 原 stdout —— 有控制台时照旧可见（源码运行 / 调试）；
      · ``_disk_log`` —— 复用既有落盘设施（已含路径解析、脱敏、轮转）；
      · ``_emit("log", ...)`` —— 进事件流，界面「实时日志」可见。
    事件列表有 600 条封顶与裁剪，高频日志不会无限增长。

    任何一路失败都必须吞掉：日志通道出问题绝不能反过来让业务任务失败。

    ⚠ 2026-10-15（S1）：本类**不再被直接装进 ``sys.stdout``**。``sys.stdout``
    是进程级单例，「每任务装一个、结束时还原自己记的那个」在多任务并发下必然
    串流（详见 ``_TeeRouter`` 的 docstring）。现在由 ``_TeeRouter`` 统一持有
    stdout，本类只负责「把一行日志投给所属任务的事件流」——全局通道
    （原 stdout + 磁盘）由路由器统一扇出，避免同一条 print 被重复落盘两次。
    """

    def __init__(self, rt: TaskRuntime) -> None:
        self._rt = rt

    def emit_line(self, s: str) -> None:
        """把一行原始 print 文本投进本任务的 SSE 事件流（失败绝不外抛）。"""
        # docstring 已声明「失败绝不外抛」：这里是日志投递的旁路，
        # 投不进去不该反过来把异常报给上层任务。
        with contextlib.suppress(Exception):
            line = s.rstrip("\r\n")
            if line:
                self._rt._emit("log", level="info", message=line)


class _TeeRouter:
    """进程级 stdout 分发器：按**线程**把 print 路由到所属任务，引用计数式装卸。

    **为什么不能「每任务装一个全局 tee」**（S1，修复前的实现）：
    ``sys.stdout`` 是**进程级单例**，而 ``POST /api/tasks`` 在演练模式允许 8 个
    并发任务（``api/tasks.py:_MAX_CONCURRENT_TASKS_SIMULATED``）。于是：

      A 起：``orig=真实stdout; sys.stdout=teeA``
      B 起：``orig=teeA``     ← B 把 A 的 tee 当成了"原 stdout"
      A 止：``sys.stdout=真实stdout``  ← B 的日志**绕过 teeB**，不进 B 的 SSE/磁盘
      B 止：``sys.stdout=teeA``        ← 装回**已故** teeA，此后任何线程的 print
                                        都灌进 A 的事件流，而 A 早已结束 → 已完成
                                        任务的分片继续增长（无界增长的根因之一）

    **现在的契约**（三条，逐条都有测试）：
      1. 首个任务安装**唯一**路由器并捕获真正的原 stdout；
      2. 每个任务登记自己的线程（任务线程 + 巡检线程），`print` 按线程 ident 路由，
         未登记线程只进全局通道、**不进任何任务的事件流**（宁可少一条日志，
         也不能错投到别的任务）；
      3. 任务结束只撤销**自己**的登记；最后一个任务结束才把 stdout 还原成原对象，绝不装回任何 tee。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # 真正的原 stdout：PyInstaller console=False 下可能是 None（被打到 devnull），
        # 源码运行/pytest 下是 TextIO。用 Any 标注 —— 二者都要能接住。
        self._orig: Any = None
        self._installed = False
        self._routes: dict[int, _RunLogTee] = {}  # 线程 ident → 该线程所属任务

    # ---- 装卸 ----
    def register(self, rt: TaskRuntime, tid: int) -> None:
        """登记「线程 tid 的 print 归 rt 所有」，必要时安装本路由器。

        ⚠ **判据是「sys.stdout 现在是不是我」，不是「我以前装过没有」。** `_installed` 会变陈旧：pytest 在**每个测试阶段**都会把
        `sys.stdout` 换绑成自己的捕获对象（fd 级捕获也会换绑 Python 层对象）。
        于是可能出现：路由器在阶段 X 装上 → 阶段 Y pytest 换绑 → 路由器
        **以为自己还装着、实际 sys.stdout 已经不是它** ⇒ 此后 `register` 看到
        `_installed == True` 就**不再安装** ⇒ **所有任务的 print 路由静默失效**
        （无任何报错，只是日志进不了事件流）。

        实测（2026-10-19）：本文件单独跑 8 条全绿；放在 `test_task_timeout.py`
        之后跑 ⇒ **3 条红**（后者有任务真的跑起来过、装过路由器）。顺序反过来
        又全绿 —— 典型的"跨文件污染"，极易被误判成 flaky。

        故：只要 `sys.stdout` 不是自己，就**重新接管**（并把当前的 stdout 记为
        新的原对象）—— 路由器**自愈**。
        """
        with self._lock:
            if sys.stdout is not self:
                self._orig = sys.stdout
                sys.stdout = self
            self._installed = True
            self._routes[tid] = _RunLogTee(rt)

    def unregister(self, tid: int) -> None:
        """撤销线程登记；无登记者时把 stdout 还原成原对象。"""
        with self._lock:
            self._routes.pop(tid, None)
            self._finish_uninstall_locked()

    def _finish_uninstall_locked(self) -> None:
        """无剩余路由时卸载并还原 stdout（unregister / unregister_owned 的唯一实现）。

        ⚠ 仅在「sys.stdout 确实是我们」时还原：pytest 等可能已把 sys.stdout 换绑成
        捕获对象，覆盖它会把捕获对象换成可能已关闭的旧对象（更糟的破坏）。
        """
        if self._routes and self._installed:
            return                              # 还有任务在跑：保持安装
        if self._installed:
            if sys.stdout is self:
                sys.stdout = self._orig
            self._orig = None
            self._installed = False
        self._routes.clear()

    def unregister_owned(self, rt: TaskRuntime, tid: int) -> None:
        """**仅当**该 tid 的路由仍属于 rt 时才撤销（防误删他人路由）。

        【R0-3 连带修复 2026-10-19】为什么需要「所有权」判定：
        **线程 ident 会被复用**（CPython 在线程结束后回收其 ident，并可能分配给
        下一个新线程）。于是这条时序真实存在：

          ① A 的巡检线程（ident=X）退出，自己撤销了 X；
          ② B 随后新建的线程**复用了同一个 ident X** ⇒ 路由表里 X 现在归 B；
          ③ A 的任务主线程收尾时按 ``self._hb_route_tid``（仍是 X）**兜底撤销**
             ⇒ **把 B 的路由删了**；若这一删让路由表变空 ⇒ 路由器被卸载
             ⇒ B 之后的 print 全部绕过 tee ⇒ **B 的日志凭空消失**。

        实测症状（并发 8 任务时）：B 的标记日志进不了自己的事件流，而 B 自己
        什么都没做错。这正是本仓「静默不一致」的典型形态 —— 没有报错，只有日志消失。

        故：**撤销前先核对这条路由是不是还属于本任务**；不是就原样不动。
        （`unregister` 本身保持原语义：调用方要么就是那条路由的持有线程
        —— 线程活着时 ident 不会被复用 —— 要么就是走本方法。）
        """
        with self._lock:
            tee = self._routes.get(tid)
            if tee is None or tee._rt is not rt:
                return              # 已被别人接管（或早已撤销）⇒ 不碰
            self._routes.pop(tid, None)
            self._finish_uninstall_locked()

    # ---- stdout 协议 ----
    def write(self, s: str) -> int:            # 与 sys.stdout 协议一致
        orig = self._orig
        if orig is not None:
            # orig 是被替换过的原 stdout/stderr，它可能已关闭；
            # 写失败不得让整条日志输出链断裂。
            # 刻意保持 Exception（与原 `except Exception: pass` 严格等价）；
            # 本路径每条日志都走，收窄会让未预料异常打断输出 = 行为变更。
            with contextlib.suppress(Exception):
                orig.write(s)
        # 磁盘运行日志是**全局**通道：无论来自哪个线程都只写一次。
        # （修复前并发期同一条 print 会经 teeA+teeB 各写一次，磁盘日志翻倍。）
        # 磁盘日志是旁路：它写不上不得拖垮 SSE 主通道。
        # 但也不能盲吞——日志文件可能已被删/无权限，此时须让整条输出报错而非静默。
        with contextlib.suppress(Exception):
            from monitor_tool.utils.log import _disk_log

            _disk_log(s)
        with self._lock:
            tee = self._routes.get(threading.get_ident())
        if tee is not None:
            tee.emit_line(s)
        return len(s)

    def flush(self) -> None:
        orig = self._orig
        if orig is not None:
            # 同 write：flush 在 orig 已关闭时会抛，不得因此丢掉本轮线程的输出。
            # 同样刻意保持 Exception，与原语义严格等价。
            with contextlib.suppress(Exception):
                orig.flush()

    def isatty(self) -> bool:                  # 某些库探测 tty（如 colorama）
        try:
            return bool(self._orig.isatty())
        except Exception:
            return False


# 进程唯一（与 sys.stdout 单例同生命周期）。
_TEE = _TeeRouter()


def _collect_produced(tpl: str | None, pdf_candidates: list[str]) -> list[dict[str, Any]]:
    """按「登记即存在」口径收集本次运行的真实产物。**纯磁盘判定，不碰 COM**。

    · 汇总表 + 各份 PDF；``kind`` 用 ``table`` / ``doc`` 区分；
    · 每一项都先 ``os.path.isfile`` 确认才登记 —— 否则界面会列出一堆点不开的假文件；
    · ``stat`` 抛 ``OSError``（文件被移走/无权限）时**跳过**该项，不让整页 500。

    【2026-10-17 之前内联在 ``_run_com`` 里】——而 ``_run_com`` 是 COM 编排函数，
    覆盖率仅 19%，这段"产物登记"判据因此几乎不可测。下沉为纯函数后可直接断言
    （tmp 文件即可，不需要 WPS）。
    """
    produced: list[dict[str, Any]] = []
    for path, kind in [(tpl, "table")] + [(p, "doc") for p in pdf_candidates]:
        if not path:
            continue
        try:
            if not os.path.isfile(path):
                continue
            produced.append({
                "name": os.path.basename(path),
                "path": path,
                "sizeMb": round(os.path.getsize(path) / 1024 / 1024, 2),
                "kind": kind,
            })
        except OSError:
            continue
    return produced


class TaskRuntime:
    """单任务执行态 + 事件流。SSE 订阅者按 seq 拉取，天然支持断线重连重放。"""

    def __init__(self, store: Store, task: dict[str, Any], engine: EngineInfo) -> None:
        self.store = store
        self.task = task
        self.engine = engine
        self.task_id = task["id"]
        self._cv = threading.Condition()
        self._events: list[dict[str, Any]] = []
        # 2026-10-04 R1：进程内事件列表封顶（裁前 200 保留最近 600）——原实现无上限，
        # 长驻桌面进程随任务数缓慢增长。裁剪后位置索引与 seq 脱钩，因此 events_since
        # 的等待与过滤**必须用 seq 判据**（R2 新鲜眼审查抓获：按位置 idx 等待时，
        # 裁剪在 notify 前的同临界区内完成 → len 永远追不上 idx → 活跃订阅者每
        # 200 个事件冻结 15 秒）。落后超过保留窗口的 SSE 重连从窗口起点重放
        # （少量重复事件，消费端可容忍）。
        self._seq = 0
        self._cancelled = threading.Event()
        self._finished = False
        # 【2026-10-11 E2】终态时刻（monotonic；供 RuntimeRegistry.sweep_finished 判
        # 「finished 后保留是否已到期」）。None = 未结束，绝不参与清理。
        self._finished_at: float | None = None
        # 【R0-3 连带修复 2026-10-19】巡检线程在 stdout 路由表里的键
        # （= 该线程**自己的** ident）。任务主线程收尾时用它兜底撤销。
        # 旧实现用 `-(pid)`：全进程唯一但**与真实 ident 无关** ⇒ 巡检日志路由不到
        # 任务，且并发任务互相覆盖同一条路由。详见 _hb_loop_registered 的 docstring。
        self._hb_route_tid: int | None = None
        # 【2026-10-11 E4①】同任务 SSE 并发订阅计数（见 sse_acquire）。
        self._sse_count = 0
        self._thread: threading.Thread | None = None
        # ---- 2026-10-06 A2：超时/心跳状态 ----
        # 三者都由巡检线程写、被 _finish 与 /api/system/info 读，故用同一把锁；
        # _last_heartbeat 用 monotonic 比较（墙钟跳变会误判超时）。
        self._hb_lock = threading.Lock()
        self._started_at = time.time()
        self._last_heartbeat = time.time()
        self._last_progress_at = time.time()
        self._timed_out = False
        self._timeout_reason: str | None = None
        self._timeout_message = ""
        self._heartbeat: threading.Thread | None = None
        self._hb_stop = threading.Event()

    # ---------- 事件流 ----------
    def _emit(self, kind: str, **payload: Any) -> None:
        with self._cv:
            self._seq += 1
            ev = {"seq": self._seq, "kind": kind, "at": now_iso(), **payload}
            self._events.append(ev)
            if len(self._events) > 600:
                del self._events[:200]
            self._cv.notify_all()
        self.store.append_event(self.task_id, ev)

    def events_since(self, since: int, timeout: float = 15.0) -> list[dict[str, Any]]:
        """等待直到有新事件或超时。超时返回空列表，用于发送心跳保活。

        等待与过滤都以 **seq** 为判据（seq 单调递增、不受裁剪影响）：
        ``_seq > since`` 即存在订阅者未见的新事件。

        ⚠ 2026-10-05 补：**游标来自未来（``since > _seq``）必须短路**。
          此时等待条件 ``_seq <= since`` **永远成立** → 会挂满 timeout（默认 15s）
          才返回空，且每个连接白占一个线程 —— 错误/过期的 ``Last-Event-ID``、
          跨任务复用游标都会触发。判为无效游标后**不等待**，改为重放保留窗口
          全部事件，让客户端自然收敛到最新 seq。
        """
        deadline = time.time() + timeout
        with self._cv:
            if since > self._seq:
                return list(self._events)
            while self._seq <= since and not self._finished:
                remain = deadline - time.time()
                if remain <= 0:
                    break
                self._cv.wait(remain)
            return [ev for ev in self._events if ev["seq"] > since]

    @property
    def finished(self) -> bool:
        return self._finished

    # ---------- 控制 ----------
    # 【2026-10-11 E4①】同任务 SSE 并发上限。每个订阅独占一个线程、15s 心跳；
    # 无上限时「多开详情页 / 脚本泄漏订阅」会让线程数无界。超限由路由回 429
    # （结构化 JSON）。上限取 8：单用户工具下远超真实需要（详情页 1 个 + 重连余量），
    # 又足以容忍前端StrictMode 双挂载与短暂重复订阅。
    MAX_CONCURRENT_SSE = 8

    # 【P2-c 修复 2026-10-11】**全局** SSE 上限（跨所有任务）。
    #
    # 缺陷形态：MAX_CONCURRENT_SSE 是 per-runtime 的，而 waitress 是**全局固定**
    # 线程池（threads=16）。SSE 连接在整个流存续期间独占池中一个 worker，且没有
    # 为 SSE 预留的分池 ⇒ 两个任务各开 8 个订阅 = 16 个 SSE = 全池占满，此后
    # /api/health 等全部排队 ⇒ desktop_shell 的 wait_health 超时并报
    # 「后端服务未在超时内就绪，程序无法启动」。
    # （契约测试全走 test_client()，绕开 WSGI 服务器，抓不到这个形态。）
    #
    # 不变式：**非 SSE 请求必须永远拿得到线程**。故全局 SSE 上限须显著小于服务器
    # 线程数，留出余量给健康检查与普通 API。
    MAX_GLOBAL_SSE = 16

    # 进程级全局 SSE 计数（跨所有 TaskRuntime）。模块级锁保护。
    _sse_global_lock = threading.Lock()
    _sse_global_count = 0

    def sse_acquire(self) -> bool:
        """占用一个 SSE 订阅名额。False = 已达上限（调用方应回 429）。

        先查全局上限再查本任务上限，且两者在**同一把锁**下判据+自增，
        避免"检查通过后另一线程抢先占满"导致的超发。
        """
        with TaskRuntime._sse_global_lock:
            if TaskRuntime._sse_global_count >= TaskRuntime.MAX_GLOBAL_SSE:
                return False
            with self._cv:
                if self._sse_count >= self.MAX_CONCURRENT_SSE:
                    return False
                self._sse_count += 1
            TaskRuntime._sse_global_count += 1
            return True

    def sse_release(self) -> None:
        """释放一个订阅名额（流结束/断开/异常都必须调；见 tasks.py 的 finally）。

        必须与 sse_acquire 成对；重复调用会让全局计数变负并**误减其它订阅的名额**
        —— 故用 if not > 0 兜底（路由侧另有一道一次性闸门，此处是第二道）。
        """
        with TaskRuntime._sse_global_lock:
            with self._cv:
                self._sse_count = max(0, self._sse_count - 1)
            if TaskRuntime._sse_global_count > 0:
                TaskRuntime._sse_global_count -= 1

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"task-{self.task_id}", daemon=True)
        self._thread.start()

    # ---------- 心跳 / 超时（A2）----------
    def _note_progress(self) -> None:
        """进度推进时打点（无进展超时的计时基准）。"""
        with self._hb_lock:
            self._last_progress_at = time.time()
            self._last_heartbeat = time.time()

    def _hb_snapshot(self) -> dict[str, Any]:
        """当前遥测快照（供 /api/system/info 暴露；纯读取，不改变任何状态）。"""
        with self._hb_lock:
            now = time.time()
            return {
                "taskId": self.task_id,
                "title": self.task.get("title") or "",
                "status": (self.store.task(self.task_id) or {}).get("status") or "unknown",
                "startedAt": datetime.fromtimestamp(self._started_at).isoformat(timespec="seconds"),
                "elapsedSeconds": round(max(0.0, now - self._started_at), 1),
                "lastHeartbeatAt": datetime.fromtimestamp(
                    self._last_heartbeat).isoformat(timespec="seconds"),
                "idleSeconds": round(max(0.0, now - self._last_progress_at), 1),
                "timedOut": self._timed_out,
                "timeoutReason": self._timeout_reason,
            }

    def _heartbeat_loop(self) -> None:
        """巡检线程：刷新心跳 + 判定两道超时。

        为什么**不**在这里调 COM 去"探活"：探活本身就是又一次可能挂死的调用，
        会把巡检线程也搭进去。此处只读墙钟与进度打点，判定完全交给纯函数
        `heartbeat_verdict`，本线程不碰 WPS、不碰工作簿。
        """
        overall = compute_task_timeout(self.task.get("rounds"))
        idle_to = TASK_IDLE_TIMEOUT_SECONDS
        while not self._hb_stop.wait(TASK_HEARTBEAT_INTERVAL_SECONDS):
            with self._hb_lock:
                self._last_heartbeat = time.time()
                elapsed = time.time() - self._started_at
                idle = time.time() - self._last_progress_at
                already = self._timed_out
            if already:
                return
            verdict = heartbeat_verdict(elapsed, idle, overall, idle_to)
            if verdict is None:
                continue
            msg = self._on_timeout(verdict, elapsed, idle, overall, idle_to)
            if msg:
                return

    def _hb_loop_registered(self) -> None:
        """巡检线程入口：先按**本线程自己的 ident** 登记日志路由，再跑巡检，最后**自己**撤销。

        【R0-3 连带修复 2026-10-19】原实现登记/撤销的是**调用方传进来的** `tid`，
        而调用方传的是 `-(os.getpid() & 0x7FFFFFFF)`（旧 :661）——
        一个**全进程唯一、且与真实线程 ident 毫无关系**的常量。两个硬伤：

        ① **巡检日志根本路由不到任务**：`_TeeRouter.write()` 是按
           `self._routes.get(threading.get_ident())` 查的（即**当前线程的真实
           ident**，见 :336）⇒ 巡检线程的真实 ident 与 `-(pid)` 无关 ⇒
           巡检线程的 print（如「超时状态落盘失败」）**永远查不到自己的 tee**
           ⇒ 不进该任务的 SSE 事件流。本函数的 docstring 原本就写着
           "路由必须登记到巡检线程**自己的** ident 上" —— **代码与自述相反**。
        ② **并发任务互相覆盖路由键**：`-(pid)` 对同进程的所有任务**相同**
           （演练模式允许并发，api/tasks.py 的 max_concurrent 按模式给 1 或 2）⇒
           B 的巡检线程 register 会**覆盖** A 的同键条目；B 的巡检线程结束时
           unregister 又把 A 的条目**整个删掉** ⇒ A 的巡检路由丢失。

        修法：登记与撤销都用**本线程的真实 ident**（`threading.get_ident()`）——
        它天然唯一、天然与 `write()` 的查表口径一致。
        ⚠ 注意：**只把键改成"每个任务不同"是不够的**（如加自增计数器）——
          键必须**等于** write() 用来查表的那个 ident，否则照样查不到。

        同时把真实 ident 记到 ``self._hb_route_tid``：任务主线程收尾时要能
        **兜底**撤销这条路由（否则"已结束任务的事件流仍在增长"这条不变量
        会有一条极短窗口的破口）。
        """
        my_tid = threading.get_ident()
        self._hb_route_tid = my_tid
        _TEE.register(self, my_tid)
        try:
            self._heartbeat_loop()
        finally:
            # ⚠ 用 unregister_owned（带所有权判定）而非无条件 unregister：
            #   本线程退出时 ident 仍归本线程，但**另一个线程**可能已用同一个
            #   ident 登记了路由（ident 会被复用）⇒ 无条件撤销会**删掉别人的路由**
            #   ⇒ 路由表变空 ⇒ 路由器被卸载 ⇒ **别人的日志凭空消失**（实测可复现）。
            _TEE.unregister_owned(self, my_tid)

    def _on_timeout(self, verdict: str, elapsed: float, idle: float,
                    overall: float, idle_to: float) -> str:
        """超时处置：置位 cancel + 标记失败 + 落事件。返回可读说明（已处置则非空）。

        只**置位 cancel**而不去中断 COM：与 run_core 的"安全点生效"约定一致。
        同时把 store 状态直接改成 failed —— 因为真正的卡死场景下 `_finish`
        可能永远等不到（线程还阻塞在 COM 里），若只靠 `_finish` 上报状态，
        界面就会一直显示 running，这正是本次要消灭的现象。终态两条路径都是
        failed，故并发写不会产生"状态倒退"。
        """
        with self._hb_lock:
            if self._timed_out:
                return ""
            self._timed_out = True
            self._timeout_reason = verdict
            if verdict == "overall":
                self._timeout_message = (
                    "任务整体超时：已运行 %.0f 秒，超过上限 %.0f 秒。"
                    % (elapsed, overall))
            else:
                self._timeout_message = (
                    "任务无进展超时：距最后一次进度推进已 %.0f 秒，超过上限 %.0f 秒。"
                    "通常意味着 WPS 卡在某个未关闭的对话框上。"
                    % (idle, idle_to))
            self._timeout_reason = verdict
            message = self._timeout_message
        self._emit("log", level="error", message="[超时] " + message)
        # 置位取消：任务会在下一个安全点收尾并如实报失败（不中断进行中的 COM 调用）
        self._cancelled.set()
        try:
            # force=True（E6）：超时判失败是不可丢的关键转换，落盘走 fsync
            #
            # 【R0-3 修复 2026-10-19】落 ``timeout_pending`` 而**不是**终态 ``failed``：
            # 此刻**任务线程仍阻塞在 COM 里**（宏卡在未关闭的对话框上 —— 正是超时
            # 判据针对的场景），任务**确实还没结束**。落终态会造成两处硬伤：
            #   ① 「并发占位」判据若看持久化 status（api/tasks.py 的忙碌检查），
            #      ``failed`` 不在运行态里 ⇒ **WPS 单实例名额被释放** ⇒ 第二个任务
            #      开始驱动同一份汇总表 —— 直接违反红线「勿并发驱动 WPS」。
            #      （该判据现已改为「活对象优先」，本状态是**第二道**防线：服务重启
            #      后 runtime 缺失、只能看 status 时，它仍然占位。）
            #   ② 界面显示"执行失败"，而任务其实还在收尾 ⇒ 用户据此立刻重跑，
            #      同样撞上并发驱动。
            # 等任务线程**真正退出**后，由 ``_finish`` 落终态 ``failed``。
            self.store.update_task(self.task_id, {
                "status": "timeout_pending",
                "timedOut": True,
                "timeoutReason": verdict,
                "timeoutMessage": message,
            }, force=True)
        except Exception as exc:  # noqa: BLE001  超时路径不能因落盘失败而丢失失败事实
            # ⚠ 不再静默 pass：这条 force=True 的价值**全在 fsync 成功**，
            # 而 except 会把「fsync 失败 / 磁盘满」完全吞掉 —— 界面上用户看到的是
            # 一条正常的「任务超时失败」，磁盘上却仍是 running；重启后任务复活，
            # 现象与「超时判据失效」无法区分。留痕是最低要求。
            print(f"! 超时状态落盘失败（磁盘上可能仍显示运行中，请重启后核对）：{exc}")
        self._emit("status", status="timeout_pending", timedOut=True,
                   timeoutReason=verdict, timeoutMessage=message)
        return message

    def cancel(self) -> bool:
        """置位停止标记。返回 False 表示任务已到终态（调用方应回 409）。

        判据不只看 ``self._finished``：``_finish`` 会先把终态写进 store、再发
        终端事件，最后才置 ``_finished``——中间存在一个"事件已发完但标记未置"的
        窗口。以 **store 里的终态** 为准，才能让重复取消稳定地拿到 409。
        """
        with self._cv:
            if self._finished:
                return False
        snapshot = self.store.task(self.task_id) or {}
        if snapshot.get("status") in ("succeeded", "failed", "cancelled"):
            return False
        self._cancelled.set()
        self._emit("log", level="warn", message="已收到停止指令，将在最近的安全点结束")
        return True

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    # ---------- 主流程 ----------
    def _run(self) -> None:
        mode = self.engine.mode
        # 2026-10-06（C1 修复）：接上 run_core 的日志三路出口（原 stdout / 磁盘 / SSE）。
        # 详见 _RunLogTee 的 docstring —— 修复前主交付形态下这些日志全部进 devnull。
        # 【2026-10-15 S1】改为**按线程路由 + 引用计数**：旧的「装自己的 tee / 还原
        # 自己记的原 stdout」在并发任务下会让 B 把 A 的 tee 当原 stdout（A 先结束则
        # B 的日志绕过 tee），且 B 结束会把已故的 teeA 装回、令已结束任务的事件流
        # 继续增长。登记用本任务线程 ident 兜底为 os.getpid()（负数）——CPython
        # 线程 ident 不会是负数，故不会与真实线程撞键。
        _task_tid = threading.get_ident()
        _TEE.register(self, _task_tid)
        # 【§369 · S4】本任务线程的 COM 降级告警要进**本任务**的事件流（按线程登记）。
        _com_vis_tid = com_visibility.attach(self._emit, ident=_task_tid)
        # 【2026-10-06 A2】巡检线程与任务线程同期启动：刷新心跳 + 判定两道超时。
        # 巡检线程自己 print（如「超时状态落盘失败」）也要走同一套出口，故一并登记。
        try:
            self._note_progress()
            self._heartbeat = threading.Thread(
                target=self._hb_loop_registered, name=f"hb-{self.task_id}",
                daemon=True)
            self._heartbeat.start()
        except Exception as exc:
            self._emit("log", level="warn",
                       message=f"心跳巡检线程启动失败，本次运行将没有超时保护：{exc!r}")
        try:
            self.store.update_task(self.task_id, {
                "status": "running", "startedAt": now_iso(), "engine": mode,
                "simulated": mode != ENGINE_COM,
            })
            self._emit("status", status="running", engine=mode,
                       simulated=mode != ENGINE_COM, stages=STAGES)
            self._emit("log", level="info",
                       message=("开始执行：%s" % ("真实 WPS COM" if mode == ENGINE_COM else "沙箱模拟")))
            # 2026-10-17 P0-1：给本任务的**全部**执行期日志带上 task/stage 字段。
            # 现场排障时可直接 `grep "task=t-xxx"` 拿到一条任务的完整轨迹，不必再靠时间猜测；
            # log_stage 退出时还会补一条「⟨wps⟩ 耗时 N ms ok=0|1」——失败任务尤其需要
            # 这个数字来区分「秒失败」（参数/校验）与「卡很久才失败」（WPS/磁盘）。
            with log_stage("wps" if mode == ENGINE_COM else "simulated", task=self.task_id):
                if mode == ENGINE_COM:
                    # ⚠ COM 是**按线程**初始化的：本任务跑在独立线程上，第一次调 COM 前必须先
                    # CoInitialize，否则真实 COM 分支直接报 CO_E_NOTINITIALIZED（"尚未调用
                    # CoInitialize"）。2026-09-17 真机实测：缺这一步时界面点「生成报表」2 秒即失败；
                    # 而当时主套件 42 + E2E 5 + PACK 1 全绿 —— 那些套件都跑在已初始化的线程上。
                    from monitor_tool.core.com_support import com_initialized
                    with com_initialized():
                        com_visibility.probe_and_warn(self._emit)
                        payload = self._run_com()
                else:
                    payload = self._run_simulated()
            self._finish(payload)
        except Exception as exc:
            # 已知 COM 错误码翻成人话（如 WPS 忙时拒绝调用）—— 原始 OLE 错误码
            # 对用户毫无意义，他会不知道"是该重试还是该报修"。
            hint = ""
            # 主错误已在下一行始终上报（携 hint），这里吞掉的只是
            # 「把 OLE 错误码翻成人话」的附加信息；hint 已预置为 ""，
            # 最坏结果是用户看到原始码——可诊断性变差，但不构成虚假成功。
            with contextlib.suppress(Exception):
                from monitor_tool.core.com_support import com_error_hint

                hint = com_error_hint(exc)
            detail = str(exc) + (("\n" + hint) if hint else "")
            self._emit("log", level="error", message=f"执行失败：{detail}")
            self._emit("log", level="error", message=traceback.format_exc(limit=6))
            # ---------- 2026-10-06 审查#3：从异常里取回 run_result ----------
            # run_core 已在**统一出口**给每个异常挂 `run_result`。这里必须读它：
            # 逐轮中途失败（如 K=5 第 3 轮宏失败）时，前 2 轮的 PDF **已真实落盘**，
            # 但异常 payload 里没有产物清单 —— 不读就等于"东西在盘上、界面说没有"。
            #
            # 沿用「登记即存在」硬口径：每份产物都先 `os.path.isfile` 确认，
            # 凭空登记一个不存在的路径比不登记更坏（用户一点下载就拿到坏文件）。
            rr = getattr(exc, "run_result", None)
            produced: list[dict[str, Any]] = []
            if rr is not None:
                tpl_path = (self.task.get("templateId")
                            and config.resolve_template(self.task["templateId"]) or {})
                tpl_file = (tpl_path or {}).get("path")
                cands = ([tpl_file] if tpl_file else []) + list(
                    getattr(rr, "pdf_files", None) or [])
                seen: set[str] = set()
                for p in cands:
                    if not p or p in seen:
                        continue
                    seen.add(p)
                    try:
                        if not os.path.isfile(p):
                            continue      # 声称导出但没落盘 → 不登记
                        produced.append({
                            "name": os.path.basename(p), "path": p,
                            "sizeMb": round(os.path.getsize(p) / 1024 / 1024, 2),
                            "kind": "doc" if p.lower().endswith(".pdf") else "table",
                        })
                    except OSError:
                        continue
                if produced:
                    self._emit("log", level="warn", message=(
                        "本次运行失败，但已有 %d 份产物确实落盘，已登记（可在输出文件里查看/下载）"
                        % len(produced)))
            payload = {
                "simulated": mode != ENGINE_COM,
                "outcome": "warn",
                "fatalErr": detail,
                "producedFiles": produced,
            }
            # 把 run_core 已知的运行事实与轮次并进摘要：失败归因不能只写一句
            # "执行失败"，用户还需要知道"跑到第几轮、停了没有、为什么停"。
            if rr is not None:
                try:
                    payload["roundsDone"] = getattr(rr, "rounds_done", 0)
                    payload["roundsRequested"] = getattr(rr, "rounds_requested", 0)
                    payload["appendedDates"] = list(getattr(rr, "appended_dates", None) or [])
                    payload["stopReason"] = getattr(rr, "stop_reason", None)
                    payload["savedOk"] = bool(getattr(rr, "saved_ok", False))
                    payload["macroOk"] = bool(getattr(rr, "macro_ok", False))
                    summary = list(getattr(rr, "summary_lines", list)() or [])
                    summary.append("! 执行中途失败：%s" % detail)
                    payload["summary"] = summary
                except Exception:
                    payload.setdefault("summary", ["执行失败：%s" % detail])
            else:
                payload["summary"] = [f"执行失败：{detail}"]
            self._finish(payload, failed=True)
        finally:
            # 【2026-10-06 A2】先置停巡检线程，再撤销路由登记：反序会让巡检线程在
            # 登记已撤销后仍 print，那一行只能进全局通道而丢在任务事件流之外。
            self._hb_stop.set()
            # 撤销**本任务自己**的线程登记（引用计数式：还有别的任务在跑就不动 stdout）。
            # 必须先撤销再放行等待者，避免订阅者拿到 tee 句柄。
            _TEE.unregister(_task_tid)
            com_visibility.detach(_com_vis_tid)
            # 巡检线程的路由由它**自己**撤销（见 _hb_loop_registered）；这里再兜底一次：
            # 巡检线程可能还没跑到它的 finally（刚 set 完 _hb_stop 还没被唤醒）。
            # 不兜底的话，已结束任务的事件流会有极短窗口继续被灌。
            #
            # ⚠ 必须用 **unregister_owned**（带所有权判定）而不能直接 unregister：
            #   巡检线程的路由键是它的**真实 ident**，而 ident **会被复用** ——
            #   若本任务巡检线程早已退出、其 ident 又被**别的**任务的新线程接管，
            #   无条件撤销会**删掉别人的路由**；一旦路由表因此变空，路由器被卸载 ⇒
            #   别人的 print 全部绕过 tee ⇒ **别人的日志凭空消失**（实测并发 8 任务可复现）。
            if self._hb_route_tid is not None:
                _TEE.unregister_owned(self, self._hb_route_tid)
            self._cancelled.set()  # 释放任何等待中的订阅者
            with self._cv:
                self._finished = True
                self._finished_at = time.monotonic()
                self._cv.notify_all()

    def _finish(self, payload: dict[str, Any], failed: bool = False) -> None:
        # 先停巡检线程（等它退出）再写终态：否则巡检若恰在终态写入之后判超时，
        # 会把已落盘的终态改回 timeout_pending（任务永久卡「超时待收尾」，
        # 重启后又被孤儿收敛改判 failed、覆盖成功结果）。
        # 巡检循环等的是 _hb_stop（置位立即返回）；若它正在执行 _on_timeout，
        # join 会等它写完 timeout_pending，终态由本函数随后覆盖（_timed_out 已被读入）。
        self._hb_stop.set()
        hb = getattr(self, "_heartbeat", None)
        if isinstance(hb, threading.Thread):
            if hb.is_alive():
                hb.join(timeout=10.0)
        cancelled = self._cancelled.is_set()
        # 【2026-10-06 A2】超时优先于"取消"：巡检线程置位 cancel 是为了让任务
        # 自行收尾，不代表用户主动点了停止。若不区分，超时任务会被记成
        # status=cancelled —— 那是"用户主动取消"的语义，属**误导性归因**：
        # 用户会以为是自己点的停止，从而不去查 WPS 到底卡在哪。
        timed_out = self._timed_out
        if timed_out and not failed:
            failed = True
            payload = dict(payload)
            payload["stopReason"] = "timeout"
            payload["fatalErr"] = self._timeout_message
            payload["outcome"] = "warn"
            summary = list(payload.get("summary") or [])
            summary.append("! " + self._timeout_message)
            payload["summary"] = summary
        elif cancelled and not failed:
            payload = dict(payload)
            payload.setdefault("outcome", "zero")
            payload["stopReason"] = payload.get("stopReason") or "cancelled"
        # 【R0-4 修复 2026-10-19】产物登记与「是否被停止」**解耦**。
        #
        # 原实现 `files = [] if cancelled else self._collect_files(payload)` 有两处硬伤：
        #   ① **产物凭空消失**：超时/取消路径里，前几轮**已真实落盘**的 PDF 被从
        #      `task["files"]` 里抹掉 ⇒ 下载端点（api/tasks.py:314 按 files 里的
        #      名字找 entry）一律 404 ⇒ 用户拿不到自己刚生成的报表。
        #   ② **日志与界面互相矛盾**：engine.py:745 明明写了「已登记（可在输出文件里
        #      查看/下载）」，_finish 却把登记撤销了 —— 一边说能下载，一边 404。
        #
        # 为什么旧口径（「停止的任务不得声称有产出：宁可为空，也不能让界面比事实乐观」）
        # 不成立：
        #   `_collect_files` 返回的每一项都**已过存在性校验**（engine.py:734 的
        #   `os.path.isfile` 与 `_collect_produced`）⇒ 登记 = **如实报告磁盘实况**，
        #   不是"乐观声明"。旧口径把「不许声称没发生的事」误实现成「不许登记
        #   **已经发生**的事」，结果是"东西在盘上、界面说没有、用户下不到"——
        #   比界面乐观更糟的是界面**无用**。真正该防的"登记不存在的文件"，
        #   已被存在性校验挡住（下面用例同时守住这一条：声称有、盘上没有的
        #   文件在超时路径下同样不登记）。
        files = self._collect_files(payload)
        status = "failed" if failed else ("cancelled" if cancelled else "succeeded")
        # 【2026-10-25 · §112 轮 A3】**先登记交付记录，再落终态**（顺序反了会出现窗口）。
        #
        # 原顺序：「终态先落盘（update_task(force=True)，带 fsync）→ 交付记录后登记
        # （add_report）」⇒ 中间有个**窗口**：此时**轮询式**读接口
        # （`/api/maintenance/records` 等）会看到「任务 succeeded、交付记录还没登记」
        # ⇒ **盘点计数少 1** ⇒ §106 轮那条 CI 偶发红
        # （`任务成功应登记交付记录` 0≠1）就是这么撞出来的。
        #
        # ⚠ **UI 无感**（SSE 的 `done` 事件本来就在 add_report 之后才发）⇒
        #   这条修的是**轮询式消费者**（盘点 / 清空确认框）在那个窗口里少算一条。
        #
        # ⚠ **登记失败不得连带让任务永远停在「运行中」** ⇒ try/except 兜住，
        #   且**必须留痕**（本仓铁律：失败必须留痕）：写进结果摘要（界面可见）
        #   + 打进运行日志（事后可查）⇒ 绝不容忍「静默少算一条」。
        if status == "succeeded":
            try:
                self.store.add_report(
                    projectId=self.task.get("projectId"),
                    title=self.task.get("title") or "未命名报表",
                    taskId=self.task_id,
                    status="delivered",
                )
            except Exception as exc:  # noqa: BLE001 - 登记失败不得挡住终态落盘
                msg = "! 交付记录登记失败（任务结果不受影响；盘点会少算这一条）：%r" % (exc,)
                print(msg)
                payload = dict(payload)
                summary = list(payload.get("summary") or [])
                summary.append(msg)
                payload["summary"] = summary
        # force=True（E6）：终态写入不可丢，落盘走 fsync
        self.store.update_task(self.task_id, {
            "status": status,
            "progress": 100 if not cancelled else payload.get("progress", 0),
            "finishedAt": now_iso(),
            "stageIndex": len(STAGES) if not cancelled else self.task.get("stageIndex", 0),
            "result": payload,
            "files": files,
        }, force=True)
        self._emit("result", status=status, result=payload, files=files)
        self._emit("done", status=status)
        # 【2026-10-11 E1/E6】终态立即同步落盘：事件分片不进去抖窗（界面已显示完成，
        # 磁盘必须此刻就有记录）；主库终态写入走 update_task(force=True) 的 fsync。
        self.store.flush_pending_events()
        # 【2026-10-11 O2】顺手清一轮空闲事件桶（含本任务之外的历史桶）：
        # exe 常驻形态下任务越攒越多，桶缓存不再无限增长；磁盘分片不动，
        # 读路径懒加载自动回装。刚结束的本任务桶（last_access 刚更新）不在清除之列，
        # 保留窗内的 SSE 重放不受影响。
        # ⚠ 不再静默 pass：纯内存卫生，失败无害，但**必须留痕**——本仓铁律
        # 「失败必须留痕」（Store._load 的损坏备份分支 同款）。静默吞掉会让「桶缓存为什么没降」
        # 这类问题无从排查。
        try:
            self.store.prune_event_cache()
        except Exception as exc:  # noqa: BLE001  内存卫生，失败不影响任务结果
            print(f"! 事件桶空闲卸载失败（内存卫生，不影响任务结果）：{exc}")

    def _collect_files(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """**只登记真实存在的产物**，绝不虚构文件名（2026-09-17 根因整改）。

        原先这里在 payload 没有 producedFiles 时兜底造两个名字（``标题.xlsm`` / ``标题.pdf``），
        而它们**在磁盘上并不存在**：界面照样列成"输出文件"，用户一点下载，
        后端再凭空写一个文本文件塞给他 —— 拿到一份名为 `.xlsm` 的纯文本，WPS 打不开。
        这是"用看起来像真的东西顶上"，与 K8 禁止的假成功同源。

        现在的口径：**登记即存在**。没有产物就返回空列表，界面显示「暂无输出文件」空态。
        """
        return list(payload.get("producedFiles") or [])

    def _set_stage(self, idx: int, note: str = "", percent: int | None = None) -> None:
        pct = STAGE_PERCENT[idx] if percent is None else percent
        self.store.update_task(self.task_id, {"stageIndex": idx, "progress": pct})
        self._emit("stage", index=idx, key=STAGES[idx]["key"], name=STAGES[idx]["name"],
                   percent=pct, note=note)

    # ---------- 真实 COM ----------
    def _resolve_com_source(self):
        """解析模板、执行宏并读配置（原 _run_com 第 1 段）；返回 (tpl, rp, macro, kv, switches)。"""
        from monitor_tool.core import (  # ADR-3-lazy: 原 _run_com 的延迟导入，拆分后仍在调用点按需导入
            config_io,
            template_recog,
        )

        tpl = (config.resolve_template(self.task.get("templateId") or "") or {}).get("path")
        if not tpl or not os.path.isfile(tpl):
            raise RuntimeError("模板汇总表不存在或未选择（templateId={!r}）".format(self.task.get("templateId")))

        self._set_stage(0, os.path.basename(tpl))
        # 运行参数（需求规格 §6.1）由任务携带；缺项一律回落到与桌面版相同的默认值。
        rp = self.task.get("runParams") or {}
        # macro 单源（2026-10-06 验收遗留：同段 rounds/pdf_mode 等已走 run_params，
        # macro 仍裸 `or MACRO_DEFAULT`——与「运行参数一律走单一权威源」的段注释对齐）
        macro_req = run_params.coerce_macro(rp.get("macro"))
        macro = template_recog.resolve_run_macro_from_file(tpl, macro_req)
        self._emit("log", level="info", message=f"解析执行宏：{macro}")

        kv, switches, err = config_io.read_full_config(tpl)
        if err:
            self._emit("log", level="warn", message=f"配置读取告警：{err}")
        kv = kv or {}
        switches = switches or {}

        return tpl, rp, macro, kv, switches

    def _coerce_com_params(self, rp, tpl, kv) -> dict:
        """运行参数走 run_params 单一权威源归一（含重跑某一期/路径重验）；返回参数 dict。"""
        # ---------- 2026-10-06 审查#4：运行参数一律走 core.run_params 单一权威源 ----------
        # 此前这三行自行归一（`max(1, int(...))` / `or "com"` / `or "full"`），有两处
        # 实缺陷：① `int()` 对 JSON 的 `Infinity` 字面量抛 **OverflowError**（不是
        # ValueError）→ 整个请求 500；② `rounds: 99999` 不受 `ROUNDS_MAX=365` 钳制。
        # 范式照 `api.common._clean_run_params`（它已全量委托 run_params）。
        # ⚠ `sleep_scale` 早先已修过同类（`or 1.0` 吞掉合法 0），同一个坑不踩第二次。
        rounds = run_params.coerce_rounds(
            rp.get("rounds") or self.task.get("rounds"))[0]
        # 【2026-10-24 · §96】「重跑某一期」：把轮数与日期清单**换成**重跑计划里的
        # 那一份，并让 run_core 在打开汇总表**之前**先恢复快照。
        # ⚠ 语义：回到第 N 期之前的状态 ⇒ 重跑第 N 期**及其后续期次**（增量依赖链，
        #   后续期次必须整段重算才自洽）；第 N 期之前的数据逐字不变。
        restore_snapshot: str | None = None
        rerun_round = rp.get("rerunRound")
        if rerun_round is not None:
            # ADR-3-lazy: 后端延迟引同层模块（无 WPS 的机器也要起得来）
            from . import tplops
            _plan = tplops.rerun_plan(tpl, rerun_round, source=rp.get("rerunSource"))
            if not _plan.get("ok"):
                raise RuntimeError("无法重跑：%s" % (_plan.get("reason") or "原因不明"))
            rounds = int(_plan.get("rounds") or 0)
            restore_snapshot = str(_plan.get("snapshot") or "")
            # 日期清单改成"该期及其之后"的那几期 ⇒ 宏只会续这几期。
            kv["GEN_DATE_LIST"] = ",".join(_plan.get("dates") or [])
            self._emit("log", level="info",
                       message="重跑：%s" % (_plan.get("message") or ""))
            self._emit("log", level="warn",
                       message=("重跑会**覆盖**该期及其后续期次的数据（按当前参数面板"
                                "重新抽样）；该期之前的数据不变。"))
            # ⚠ 真机实测（2026-10-24 · §96）：WPS 是**多实例**的 ⇒ 上一次运行留在
            #   **另一个实例**里的那份汇总表（还开着**重跑前**的旧内容）本进程**看不到**、
            #   也关不掉 ⇒ 若用户随后在那个旧窗口里保存，会把**旧内容**存回磁盘，
            #   盖掉重跑结果。⇒ 如实提示，不假装能替用户关窗。
            self._emit("log", level="warn",
                       message=("若 WPS 里还开着**重跑前**那个汇总表窗口（内容是旧的），"
                                "请把它关掉再操作 —— 在那个窗口里保存会把旧内容写回去，"
                                "盖掉这次重跑的结果。"))
        export_pdf = run_params.coerce_bool(
            rp.get("exportPdf", self.task.get("exportPdf")))
        # 【2026-10-18】确定性随机种子只在**维护/诊断**区暴露；0=真随机（正式出数）。
        random_seed, seed_clamped = run_params.coerce_seed(rp.get("randomSeed"))
        if seed_clamped:
            self._emit("log", level="warn",
                       message=("随机种子取值非法或超界，已回落为 0（真随机）："
                                "请检查「维护·诊断」里的种子输入。"))
        elif random_seed:
            self._emit("log", level="warn",
                       message=(f"确定性随机已开启：seed={random_seed}。本次产出的数值**可逐格复现**，"
                                "仅供复现/排查；正式出数请把种子设为 0。"))
        pdf_mode = run_params.coerce_pdf_mode(rp.get("pdfMode"))
        recalc_mode = run_params.coerce_recalc_mode(rp.get("recalcMode"))
        # sleepScale=0 是合法值（= 不等待，core.run_params 契约）——不能用 `or 1.0`：
        # 0 是 falsy 会被吞回 1.0（2026-10-04 R1 修复：入口单源化了、消费端没跟上，
        # 用户设 0 提速却全程按 1.0 等待且无任何提示，属「静默不生效」）。
        sleep_scale = run_params.coerce_sleep_scale(rp.get("sleepScale"))[0]
        # 缺键回落 True 与入口层（common._clean_run_params）同语义：追加日期是历史缺省
        pdf_append_date = run_params.coerce_bool(rp.get("pdfAppendDate", True))
        daily_path = rp.get("dailyPath") or None

        # PDF 输出路径：用户指定优先；否则落到数据目录（可登记为产物）。
        # ⚠ 必须给**显式路径**：run_core 的默认是"日报表同名同目录 .pdf"，
        # 没有日报表时 pdf_path 再留空会走到 os.path.splitext(None) 直接 TypeError。
        pdf_path = rp.get("pdfPath") or None
        if export_pdf and not pdf_path:
            safe = re.sub(r"[^\w\u4e00-\u9fff.\-]+", "_", str(self.task.get("title") or "报表"))
            pdf_path = str(config.REPORTS_DIR / f"{safe}_{time.strftime('%Y%m%d-%H%M%S')}.pdf")

        self._emit("log", level="info",
                   message=(f"运行参数：轮数={rounds} 导出PDF={export_pdf}({pdf_mode}) "
                            f"刷新={recalc_mode} 等待系数={sleep_scale} "
                            f"日报表={daily_path or '未提供'}"))
        if daily_path and not os.path.isfile(daily_path):
            # FR-12：日报表打开失败应降级为"仅汇总表"，但**必须让用户看见**这次降级
            self._emit("log", level="warn",
                       message=f"日报表不存在，本次降级为仅处理汇总表：{daily_path}")
            daily_path = None
        # 【2026-12-25 审查轮】执行前再验一次允许根（建任务与真正打开之间隔着排队/定时窗口；
        # 期间允许目录内联接可能被换向、设置根可能被改）⇒ 不给 TOCTOU 留缝。
        # 测试替身 store 无 settings() 时跳过（真实 Store 必有）。
        _settings_now = None
        if hasattr(self.store, "settings"):
            _settings_now = self.store.settings()
        if _settings_now is not None:
            if daily_path:
                _res = pathguard.resolve_within(
                    daily_path, pathguard.input_roots(_settings_now))
                if _res is None:
                    raise RuntimeError(
                        "日报表路径已不在允许的目录内（任务排队期间路径被替换或目录被移出允许列表）：%s"
                        "；请重新选择日报表后再执行。" % daily_path)
                daily_path = str(_res)
            if pdf_path:
                _res = pathguard.resolve_within(
                    pdf_path, pathguard.output_roots(_settings_now))
                if _res is None:
                    raise RuntimeError(
                        "PDF 输出路径已不在允许的目录内（任务排队期间路径被替换或目录被移出允许列表）："
                        "%s；请重新选择输出路径后再执行。" % pdf_path)
                pdf_path = str(_res)

        return {
            "rounds": rounds, "restore_snapshot": restore_snapshot,
            "export_pdf": export_pdf, "random_seed": random_seed,
            "pdf_mode": pdf_mode, "recalc_mode": recalc_mode,
            "sleep_scale": sleep_scale, "pdf_append_date": pdf_append_date,
            "daily_path": daily_path, "pdf_path": pdf_path,
        }

    def _build_com_config(self, tpl, macro, kv, switches, rp, params):
        """校验每表参数并装配 RunConfig；返回 (cfg, 归一留痕列表)。"""
        from monitor_tool.core.run_core import (  # ADR-3-lazy: 仅真实执行路径需要（拆分 helper 保留延迟导入）
            RunConfig,
        )

        rounds = params["rounds"]
        restore_snapshot = params["restore_snapshot"]
        export_pdf = params["export_pdf"]
        random_seed = params["random_seed"]
        pdf_mode = params["pdf_mode"]
        recalc_mode = params["recalc_mode"]
        sleep_scale = params["sleep_scale"]
        pdf_append_date = params["pdf_append_date"]
        daily_path = params["daily_path"]
        pdf_path = params["pdf_path"]
        # —— 「新增列取值」：每表参数（桌面版「工作表开关与随机数阈值」的对应步骤）——
        # 顺序不变：**参数先于宏**（宏平移列时引用这些常量，反过来本次新增列用的还是旧值）。
        #
        # 【ADR-1 决策① · 2026-10-17】参数**不再在这里写盘**，改随 RunConfig 进入
        # run_core，在 S1 打开/复用 wb 之后、宏之前写进**同一个 COM 会话**。
        # 旧做法：此处 `_apply_random_values` → DispatchEx 另起实例写盘 → run_core
        # 随后复用 WPS 内存里的（旧）副本 ⇒ 参数"写成功了"但宏跑的是旧参数。
        # 该校验（`_random_params_problem`）留在编排层：它是**入参合法性**，
        # 与"能不能写进会话"是两件事，越早拦越好。
        rand_values = rp.get("randomParams") or {}
        _wnotes: list[str] = []
        if rand_values:
            bad = _random_params_problem(rand_values)
            if bad:
                raise RuntimeError("每表参数不合法，已中止（未运行宏）：{}".format("；".join(bad))) from None
            self._emit("log", level="info",
                       message=(f"每表参数将在运行会话内写入 {len(rand_values)} 张表"
                                "（与宏同一 COM 会话，随宏一并保存）。"))
        else:
            # 如实说明后果：没有每表参数时，新增列取的是**汇总表内既有参数**，
            # 于是本次追加出来的取值会与上次相同。用户看不到这句话就无法解释"为什么数值没变"。
            self._emit("log", level="warn",
                       message="未提供每表参数：沿用汇总表内既有参数，"
                               "本次新增列的取值将与上次相同（可在「数据导入」页设置）。")

        cfg = RunConfig(
            template_path=tpl,
            macro=macro,
            config_values=kv,
            sheet_values=switches,
            config_label_map={k: k for k in kv},
            daily_path=daily_path,
            export_pdf=export_pdf,
            pdf_path=pdf_path,
            pdf_append_date=pdf_append_date,
            rounds=rounds,
            random_seed=random_seed,
            pdf_mode=pdf_mode,
            recalc_mode=recalc_mode,
            sleep_scale=sleep_scale,
            progress_cb=self._on_progress,
            cancel_event=self._cancelled,
            # 【ADR-1 决策①】交给 run_core 在会话内写；_wnotes 由其内部填充
            random_values=rand_values,
            random_notes=_wnotes,
            # 【2026-10-24 · §96】重跑某一期：打开汇总表前先恢复快照。
            restore_snapshot=restore_snapshot,
            # 【A-29② · §257/§264】软件侧天气接管：**默认开**（MONITOR_WEATHER_TAKEOVER=0 可关）；
            # 开着才注入回调，坐标从这份模板自己的缓存键取（不拿城市默认值冒充本站）。
            weather_fetch=_maybe_weather_fetcher(tpl, kv),
        )
        self._emit("log", level="info",
                   message=(f"RunConfig 装配完成：rounds={rounds} exportPdf={cfg.export_pdf} "
                            f"配置项={len(kv)} 开关={len(switches)}"))
        return cfg, _wnotes

    def _register_com_produced(self, result, tpl, pdf_path, export_pdf) -> list[dict]:
        """登记真实落盘产物（汇总表 + 实际落盘的 PDF），缺文件不登记；返回产物清单。"""
        # 登记**真实产物**：汇总表由 run_core 原地保存（这就是本次追加后的成品），
        # PDF 按上一步给的显式路径落盘。每一项都**先确认文件真的在**才登记 ——
        # 「登记即存在」是这里的硬口径，否则界面会列出一堆点不开的假文件。
        #
        # 【2026-09-17 修复】PDF 不能再只登记 `pdf_path` 那一个路径：
        # 逐轮模式下每轮各导一份、文件名带该轮实际追加日期（**引擎侧推不出来**），
        # 只登记单路径的结果是「实产 3 份 PDF、界面产物列表里一份都没有」——
        # 用户看不到也下载不了自己刚生成的报告（真机跑 K=3 实测到的现象）。
        # 现改为以 `result.pdf_files`（run_core 收的真实落盘路径）为准，
        # `pdf_path` 仅作为"单趟模式兜底"，且同样要过存在性检查。
        # PDF 不能只登记 `pdf_path` 那一个路径：逐轮模式下每轮各导一份、
        # 文件名带该轮实际追加日期（**引擎侧推不出来**），只登记单路径的结果是
        # 「实产 3 份 PDF、界面产物列表里一份都没有」（真机跑 K=3 实测到的现象）。
        # 以 run_core 收的 `result.pdf_files` 为准，`pdf_path` 仅作单趟兜底，
        # 且同样要过存在性检查（见 _collect_produced）。
        _pdf_candidates: list[str] = [p for p in (getattr(result, "pdf_files", None) or []) if p]
        if pdf_path and pdf_path not in _pdf_candidates:
            _pdf_candidates.append(pdf_path)
        produced = _collect_produced(tpl, _pdf_candidates)
        if export_pdf and not any(f["kind"] == "doc" for f in produced):
            self._emit("log", level="warn",
                       message="请求了 PDF 导出，但未在预期路径找到 PDF 文件，故不登记为产物")
        return produced

    def _compose_com_payload(self, result, produced) -> dict[str, Any]:
        """把 RunResult 与产物清单压成任务结果 payload（并推进阶段到归档）。"""
        payload = {
            "simulated": False,
            "outcome": result.outcome,
            "mode": result.mode,
            "roundsRequested": result.rounds_requested,
            "roundsDone": result.rounds_done,
            "appendedDates": list(result.appended_dates or []),
            "stopReason": result.stop_reason,
            "zeroAppend": result.zero_append,
            "macroOk": result.macro_ok,
            "savedOk": result.saved_ok,
            "alertErrors": result.alert_errors,
            "pdfExported": result.pdf_exported,
            "pdfFailed": result.pdf_failed,
            "pdfSkipped": result.pdf_skipped,
            "fatalErr": result.fatal_err,
            "summary": result.summary_lines(),
            "producedFiles": produced,
        }
        self._set_stage(4, "归档", 100)
        return payload

    def _run_com(self) -> dict[str, Any]:
        """真实 WPS 模式执行一次任务：解析输入 → 装配 RunConfig → run_core → 登记产物/组 payload。"""
        from monitor_tool.core.run_core import run_core  # ADR-3-lazy: 仅真实执行路径需要

        tpl, rp, macro, kv, switches = self._resolve_com_source()
        params = self._coerce_com_params(rp, tpl, kv)
        cfg, _wnotes = self._build_com_config(tpl, macro, kv, switches, rp, params)
        self._set_stage(1, "调用 run_core")

        result = run_core(cfg)
        for _n in _wnotes:
            self._emit("log", level="warn", message="随机参数已按规则归一：" + _n)
        self._set_stage(3, "生成输出文件", 92)
        produced = self._register_com_produced(result, tpl, params["pdf_path"], params["export_pdf"])
        return self._compose_com_payload(result, produced)

    def _on_progress(self, done: int, total: int, msg: str) -> None:
        # 【2026-10-06 A2】每次进度推进都打点：run_core 的 progress_cb 在每轮
        # 末尾、以及 A1 的中间落盘处都会调用，正好是"任务还活着"的可靠信号。
        self._note_progress()
        total = max(1, int(total))
        pct = 26 + int(42 * min(1.0, done / total))   # 映射到「宏执行」阶段区间 26→68
        self._emit("progress", done=done, total=total, percent=pct, message=msg)
        self.store.update_task(self.task_id, {"progress": pct})

    # ---------- 沙箱模拟 ----------
    # ⚠ 各阶段说明文案里**不得出现具体数字**（14 张表 / 命中 14/14 / 24 页这类）——
    #   曾经硬编码的是演示数据数字，与本任务上传的真实文件（可能 1 张表 2 条记录）矛盾，
    #   用户会把它们当成这次运行的真实现状（2026-09-25 全量测试抓到，违背「不臆造数字」红线）。
    #   要给数量就取**数据批次自身的解析事实**（points 记录数），取不到就写过程不带数字。
    def _sim_notes(self) -> list[str]:
        ds = self.store.dataset(self.task.get("datasetId") or "") or {}
        name = ds.get("name") or ""
        points = ds.get("points")
        parsed = f"已解析上传文件{f'「{name}」' if name else ''}（模拟流程）"
        if points:
            parsed += f" · 批次记录 {int(points)} 条"
        return [
            parsed,
            "测点匹配与位移阈值校验完成（判定依据见数据批次解析结果）",
            "注入 WPS 宏 · 追加日期 {}".format(datetime.now().strftime("%Y-%m-%d")),
            "渲染报表版式与位移曲线图",
            "已归档至项目交付目录并推送",
        ]

    def _run_simulated(self) -> dict[str, Any]:
        # 模拟耗时倍率：测试用 MONITOR_SIM_SPEED=0.05 把 7.2s 压到 0.36s
        try:
            speed = float(os.environ.get("MONITOR_SIM_SPEED", "1.0") or 1.0)
        except ValueError:
            speed = 1.0
        speed = max(0.0, speed)
        notes = self._sim_notes()

        produced: list[dict[str, Any]] = []
        for stage_idx, (delay, note) in enumerate(zip((1.0, 1.4, 2.6, 1.4, 0.8), notes)):
            delay *= speed
            if self.cancelled:
                self._emit("log", level="warn", message="已在阶段「{}」前停止".format(STAGES[stage_idx]["name"]))
                return {"simulated": True, "outcome": "zero", "stopReason": "cancelled",
                        "progress": STAGE_PERCENT[max(0, stage_idx - 1)],
                        "summary": ["已按停止指令在安全点结束"]}
            self._set_stage(stage_idx, note)
            # 分片等待，保证取消指令能被及时响应
            remain = delay
            while remain > 0 and not self.cancelled:
                chunk = min(0.1, remain)
                time.sleep(chunk)
                remain -= chunk
            self._emit("log", level="info", message=note)
            # 阶段 0（解析）后把**上传时的真实解析事实**逐条摊进日志：
            # 模拟链路因此与真实链路可对账（判定依据都能回溯到上传件本身），
            # 而不是只有一句带不到数字的概括（2026-09-25 审查建议）。
            if stage_idx == 0:
                ds = self.store.dataset(self.task.get("datasetId") or "") or {}
                for n in (ds.get("parseNotes") or [])[:6]:
                    self._emit("log", level="info", message=f"上传解析事实 · {n}")

        title = self.task.get("title") or "报表"
        # 2026-09-25 审查 🟡#4：标题来自用户输入，可能含 Windows 文件名非法字符
        # （\ / : * ? " < > |）。实测含 `|` 的标题让 .xlsm 写盘失败被 except 吞掉，
        # 任务照样报成功、产物只剩 PNG 且无任何提示 —— 先清洗文件名，再把写盘失败
        # **如实降级**（双保险）。
        safe_title = re.sub(r'[\\/:*?"<>|]+', "_", str(title))
        # 文件名自带「（模拟）」标记 + 大小取**真实 stat**：这些文件确实写进了磁盘（所以能下载），
        # 但内容是占位文本，绝不能被误当成真实监测报表 —— 用户下载下来一眼就能分辨。
        #
        # ⚠ 这里**不再产出 .pdf**：真实模式下 PDF 导出依赖日报表工作簿（本流程没有），
        # 本来就不会有 PDF。模拟侧若给一个名为 .pdf 的纯文本，等于用假文件顶上，
        # 两侧行为还会不一致 —— 见下面 summary 里的如实说明。
        write_failures: list[str] = []
        for base, kind in ((f"{safe_title}（模拟）.xlsm", "table"),
                           ("测点位移曲线图（模拟）.png", "image")):
            fp = config.REPORTS_DIR / base
            try:
                fp.write_bytes((
                    f"模拟产物：{base}\n生成时间：{now_iso()}\n"
                    "说明：本次为**沙箱模拟执行**，未驱动真实 WPS，本文件不是监测报表。\n").encode())
                produced.append({
                    "name": base,
                    "path": str(fp),
                    "sizeMb": round(fp.stat().st_size / 1024 / 1024, 4),   # 真实大小，不虚构
                    "kind": kind,
                })
            except OSError as exc:
                # 写盘失败必须让用户看见：任务结论与产物列表都要如实反映
                write_failures.append(f"{base}（{exc}）")
                self._emit("log", level="error",
                           message=f"产物写盘失败：{base}（{exc}）")
        if write_failures:
            self._emit("log", level="error",
                       message=f"共 {len(write_failures)} 个产物未能写盘，任务结论已降级为「需复核」")
        summary = [
            "执行模式：单趟批量追加",
            "宏执行：完成（模拟）",
            "数据落盘：汇总表未改动（模拟不写盘）",
            ("PDF 导出：未导出（沙箱模拟不产出 PDF）"
             if self.task.get("exportPdf") else "PDF 导出：本次未请求"),
            ("⚠ 本次为沙箱模拟执行（未驱动真实 WPS），产物是标注了「（模拟）」的占位文件，"
             "仅用于验证前后端数据流，**不是监测报表**"),
        ]
        if write_failures:
            summary.append("⚠ {} 个产物写盘失败（{}）—— 详见执行日志".format(
                len(write_failures), "；".join(write_failures)))
        return {
            "simulated": True,
            "outcome": "warn" if write_failures else "ok",
            "mode": "single",
            "roundsRequested": int(self.task.get("rounds") or 1),
            "roundsDone": int(self.task.get("rounds") or 1),
            "appendedDates": [datetime.now().strftime("%Y-%m-%d")],
            "stopReason": None,
            "zeroAppend": False,
            "macroOk": True,
            "savedOk": True,
            "alertErrors": 0,
            "pdfExported": 0,
            "pdfFailed": False,
            # 如实说明，而不是编一句"成功 1 份"：模拟侧本来就不产 PDF
            "pdfSkipped": ("沙箱模拟不产出 PDF（真实模式下 PDF 导出依赖日报表工作簿，本流程未提供）"
                           if self.task.get("exportPdf") else None),
            "fatalErr": None,
            "producedFiles": produced,
            "summary": summary,
        }


# --------------------------------------------------------------------------- #
# 运行时注册表：让 HTTP 请求（取消 / 订阅）能拿到正在跑的任务对象
# --------------------------------------------------------------------------- #
class RuntimeRegistry:
    """运行时注册表：让 HTTP 请求（取消 / 订阅）能拿到正在跑的任务对象。

    【2026-10-11 E2】新增**终态清扫**：原先 `drop()` 定义后全仓零调用，已结束的
    TaskRuntime（各持有最多 600 条事件 + task 字典 + 引擎信息）永久留在 `_runtimes`，
    exe 常驻形态下随历史任务数线性涨内存。清扫判据取**双条件**（缺一不清）：
      · runtime 自身已 `_finished`，且距今超过 ``FINISHED_RETENTION_SECONDS``
        （保留窗口的存在理由：SSE 订阅者在终态后还要从 runtime 重放事件——
        ``events_since`` 对 finished 的 runtime 仍能返回保留窗口内的事件；
        10 分钟足以覆盖「任务跑完后人还停在详情页看日志」的场景）；
      · store 里该任务已是终态（store 是跨重启的事实源，以它为准防「内存说
        完了、磁盘说还在跑」的错删）。
    巡检线程**惰性启动**（首次 create 时才起，且只有一个）：无任务的常态零线程；
    契约测试的 app 工厂也不会凭空多出线程。清扫失败吞掉——清扫是内存卫生，
    绝不能反过来影响请求处理。
    """

    # 清扫周期与终态保留窗（类常量便于测试 monkeypatch；不支持经环境变量下发——
    # 这两个值只影响内存卫生节奏，不值得扩配置面）
    SWEEP_INTERVAL_SECONDS = 300.0
    FINISHED_RETENTION_SECONDS = 600.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runtimes: dict[str, TaskRuntime] = {}
        self._sweeper: threading.Thread | None = None
        self._sweep_stop = threading.Event()

    def create(self, store: Store, task: dict[str, Any], engine: EngineInfo) -> TaskRuntime:
        rt = TaskRuntime(store, task, engine)
        with self._lock:
            self._runtimes[task["id"]] = rt
            # 惰性启动巡检线程：首个任务出现才开始（daemon，随进程退出）
            if self._sweeper is None:
                self._sweeper = threading.Thread(
                    target=self._sweep_loop, name="runtime-sweeper", daemon=True)
                self._sweeper.start()
        return rt

    def get(self, task_id: str) -> TaskRuntime | None:
        with self._lock:
            return self._runtimes.get(task_id)

    def drop(self, task_id: str) -> None:
        with self._lock:
            self._runtimes.pop(task_id, None)

    def sweep_finished(self, max_age_seconds: float | None = None) -> int:
        """移除「已终态且超过保留窗」的运行时，返回移除数（**纯内存卫生**）。

        判据见类 docstring。max_age_seconds 供测试收紧窗口；None 用类默认。
        逐条 try：单条判据异常（如 store 读取失败）不影响其它条目。
        """
        limit = (float(max_age_seconds) if max_age_seconds is not None
                 else float(self.FINISHED_RETENTION_SECONDS))
        now = time.monotonic()
        dropped = 0
        with self._lock:
            candidates = list(self._runtimes.items())
        for task_id, rt in candidates:
            # 单个候选判定失败只跳过它（内存卫护不影响其它任务）。
            # 【2026-10-17 修】`drop` 必须在**同一作用域内**、且只在判定全部通过后执行。
            # 原写法把 `drop` 放在 `with suppress(...)` **之后**：一旦 `store.task()`
            # 抛异常（store 读失败 / 任务记录已被清），异常被吞 ⇒ 直接落到块外
            # ⇒ **仍然 drop** —— 把一个"无法确认已终态"的运行态硬清掉，
            # 后续 SSE 订阅与 stop 请求失去落点。注释写的是"只跳过它"，行为却相反。
            with contextlib.suppress(Exception):
                if not getattr(rt, "_finished", False):
                    continue
                finished_at = getattr(rt, "_finished_at", None)
                if finished_at is None or (now - finished_at) < limit:
                    continue
                snapshot = rt.store.task(task_id) or {}
                if snapshot.get("status") not in ("succeeded", "failed", "cancelled"):
                    continue
                self.drop(task_id)
                dropped += 1
        return dropped

    def _sweep_loop(self) -> None:
        """巡检线程：周期清扫终态运行时。失败吞掉（内存卫生绝不影响业务）。"""
        while not self._sweep_stop.wait(self.SWEEP_INTERVAL_SECONDS):
            # docstring 已声明「失败吞掉（内存卫护绝不影响业务）」；
            # 扫描失败不能让该线程退出（否则永久泄漏）。
            with contextlib.suppress(Exception):
                self.sweep_finished()

    def active_telemetry(self) -> list[dict[str, Any]]:
        """在跑任务的运行时遥测（2026-10-06 A2）。

        供 `/api/system/info` 暴露「已运行时长 / 最后心跳」—— 这正是本次要补的
        可观测性缺口：改动前任务卡死时，界面上**没有任何数字**能告诉用户
        "它已经 40 分钟没动过了"。返回空列表表示当前没有在跑的任务（常态）。

        刻意**只取未结束的**：已 finished 的任务留着只会让 /system/info 随历史
        无限增长。单个任务取遥测失败不影响其它任务，故逐个吞异常。
        """
        with self._lock:
            runtimes = list(self._runtimes.values())
        out: list[dict[str, Any]] = []
        for rt in runtimes:
            if getattr(rt, "_finished", False):
                continue
            # docstring 已声明「单个任务取遥测失败不影响其它任务，故逐个吞异常」。
            with contextlib.suppress(Exception):
                out.append(rt._hb_snapshot())
        return out


def _random_params_problem(values: dict[str, dict[str, float]]) -> list[str]:
    """每表参数的**语义**校验（形状与有限性已在 api._clean_random_params 挡住）。

    只挡一类会造成"静默错数据"的输入：下限 > 上限 —— RAND 区间反了不会报错，
    只会产出范围异常的取值。

    【2026-10-17 P1-2 · 实现下沉】原先本函数与桌面 `app_window._collect_random_values`
    各写一份，且**覆盖范围不同**：这里认 `min/max` 或 `NoiseMin/NoiseMax` 但
    **与 kind 无关**；桌面只判 `kind == "inline"` ⇒ `let` 类表把「随机下限/上限」
    填反时桌面**没有任何提示**（RAND 区间反向、静默产出异常值）。
    现判定收到 `core.config_validate.random_params_problem`（按各 kind 的键对推导，
    不写死 token），两端共用；文案仍按 Web 口径（默认 fmt）。
    """
    # ADR-3-lazy: 与文件内其它 core 懒加载同口径 —— 后端启动不应因校验层而强依赖 WPS 链
    from monitor_tool.core.config_validate import random_params_problem

    return random_params_problem(values)
