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
import os
import threading
import time
import traceback
from typing import Any

# core.run_params 是运行参数归一的单一权威源（engine 消费端必须与入口同一口径）；
# monitor_tool 随 spec 打包且测试环境经 conftest 注入 src，可安全模块级导入
from monitor_tool.core.constants import PROG_IDS

# 2026-10-17 P0-1：结构化日志上下文（纯 stdlib，无 WPS 依赖，可模块级导入 —— 与上一条同口径）
from monitor_tool.utils.log import log_stage

from . import com_visibility, config
from .engine_com import ComRuntimeMixin
from .engine_log import _TEE as _TEE
from .engine_log import _RunLogTee as _RunLogTee
from .engine_log import _TeeRouter as _TeeRouter
from .engine_modes import ENGINE_COM, ENGINE_SIMULATED
from .engine_probe import STAGE_PERCENT as STAGE_PERCENT
from .engine_probe import STAGES as STAGES
from .engine_probe import TASK_HEARTBEAT_INTERVAL_SECONDS as TASK_HEARTBEAT_INTERVAL_SECONDS
from .engine_probe import TASK_IDLE_TIMEOUT_SECONDS as TASK_IDLE_TIMEOUT_SECONDS
from .engine_probe import TASK_OVERALL_TIMEOUT_CAP_SECONDS as TASK_OVERALL_TIMEOUT_CAP_SECONDS
from .engine_probe import TASK_OVERALL_TIMEOUT_FLOOR_SECONDS as TASK_OVERALL_TIMEOUT_FLOOR_SECONDS
from .engine_probe import EngineInfo as EngineInfo
from .engine_probe import _collect_produced as _collect_produced
from .engine_probe import _env_float as _env_float
from .engine_probe import _random_params_problem as _random_params_problem
from .engine_probe import compute_task_timeout as compute_task_timeout
from .engine_probe import heartbeat_verdict as heartbeat_verdict
from .engine_registry import RuntimeRegistry as RuntimeRegistry
from .engine_runtime import RuntimeEventMixin
from .engine_sim import SimRuntimeMixin
from .store import Store, now_iso

# 只允许表格组件（见模块 docstring）
# 【2026-07-20 架构评审】原先这里是**自带一份副本**（与 core/constants.PROG_IDS 逐字相同），
#   而它"不复用 core"的理由（core 那份含 Kwps）已于 2026-09-17 **失效** ——
#   core 当时就把 Kwps/KWPP 删了。⇒ 副本只留下"core 改了 Web 不跟随"的漂移风险。
#   现直接引用单源；红线由 `tests/test_api_contract.py` 的白名单断言守住。
SPREADSHEET_PROG_IDS = tuple(PROG_IDS)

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
class TaskRuntime(RuntimeEventMixin, ComRuntimeMixin, SimRuntimeMixin):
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


    # ---------- 主流程 ----------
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
        # 本任务线程的 COM 降级告警要进**本任务**的事件流（按线程登记）。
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
        # 【2026-10-25】**先登记交付记录，再落终态**（顺序反了会出现窗口）。
        #
        # 原顺序：「终态先落盘（update_task(force=True)，带 fsync）→ 交付记录后登记
        # （add_report）」⇒ 中间有个**窗口**：此时**轮询式**读接口
        # （`/api/maintenance/records` 等）会看到「任务 succeeded、交付记录还没登记」
        # ⇒ **盘点计数少 1** ⇒ 那条 CI 偶发红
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
