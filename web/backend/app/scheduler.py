# -*- coding: utf-8 -*-
"""每日计划任务调度（W2-6 · F-2 最小版）：到点自动建一次任务，复用引擎队列。

为什么是**服务端**调度，而不是前端 ``setInterval``
--------------------------------------------------
计划任务要成为一条**真实契约**（契约测试可以把时钟注入到任意时刻来验证），
它就不能只活在某个页面的内存里：换页、刷新、关浏览器都不该让"每天 08:00
自动出报表"凭空消失。前端只负责把开关 / 时刻 / 模板如实存进设置，并展示
"上次执行 / 下次执行 / 上次失败原因"。这与 ``undo.py``（延迟删除排程）是
同一取向 —— 排程是服务端的事实，界面只是它的视图。

与 ``undo.py`` 的边界（W2-2 已预留）
----------------------------------
``UndoQueue.MAX_DELAY_MS = 60_000``：超过一分钟就不再是"误操作撤销"，而是
定时任务了。两者刻意分开 —— 撤销是**一次性、短窗、可取消**的内存排程；
计划任务是**每日、长周期、跨重启**的持久排程。本模块只管后者。

复用而非复制（本仓头号禁忌：同一语义两处实现）
----------------------------------------------
到点后**直接调** ``app.services.tasks.create_task(ctx, body)`` —— 那正是
W2-3 服务层正式化时从路由里抽出来的领域编排（其 docstring 明写"将来『定时
执行』等其它入口只能复制这条链"，抽出来就是为了让本模块复用）。于是调度
触发自动继承：参数清洗 / 路径**允许根** / 校验顺序 / ``_CREATE_GATE`` 忙闸
（真实 WPS 同一时刻只允许一个任务 ⇒ **不会并发驱动 WPS**）。本模块**不**
重写任何一条校验，只负责"什么时候、用哪份模板参数"去触发它。

三条安全默认（比"准时跑"更重要）
--------------------------------
1. **同日幂等**：``lastFiredDate`` 持久化在设置里 ⇒ 一天最多触发一次；
   触发**前**先标记今日已触发，即便随后建任务失败 / 进程崩溃，也不会在
   同一天里风暴重试（宁可今天没跑成、留一条可查的失败原因，也不刷屏）。
2. **惰性起线程**：仅当 ``enabled=True`` 才起 daemon tick 线程（仿
   ``RuntimeRegistry`` 的惰性巡检）⇒ 未启用计划的常态**零额外线程**，
   契约测试的 app 工厂也不会凭空多出线程。
3. **留痕必须可达**：tick 线程是 Flask 进程的**非任务**后台线程，无 app
   context、stdout 在 exe 里指向 devnull、任务期 tee 也不覆盖它 ⇒ 诊断
   **只能走 ``_disk_log``，绝不 ``print``**（与 ``undo._report_failure``
   同口径；``tools/_verify_observability_reachable.py`` 正是拦这个）。

诚实边界（最小版取舍）
----------------------
* **补跑**：当天 HH:MM 时程序没开、之后才打开 ⇒ 首个满足条件的 tick 立即
  补跑一次（``lastFiredDate`` 防重复）。不做"错过就跳过今天"。
* **忙即跳过**：到点时引擎正忙（上一个任务还在跑）⇒ ``create_task`` 回 409，
  本模块记一条 ``lastError`` 并**当日不再重试**（不排队、不 storm）。
* **本地墙钟**：用 ``datetime.now()`` 本地时区（与 ``store.now_iso`` 一致，
  桌面单用户工具按本地时间思考）。夏令时 / 手动改钟导致的跳变由"同日幂等"
  兜住最坏情形（向后跳不会重复触发；向前跳过点则补跑一次）。
"""
from __future__ import annotations

import contextlib
import re
import sys
import threading
from datetime import datetime
from typing import Any, Callable

# HH:MM 严格格式（00-23 时 / 00-59 分）。**单一真源**：设置校验器
# （api/system.py::_clean_schedule）与触发判定共用它，避免两处各写一份正则。
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

# 计划任务的默认设置（**单一真源**：store._empty() 直接引用它，不在两处各抄
# 一份字面量）。enabled 默认 False ⇒ 首启不起线程、不自动跑任何东西。
DEFAULT_SCHEDULE: dict[str, Any] = {
    "enabled": False,
    "time": "08:00",
    # 到点要建的任务体（与 POST /api/tasks 同形状：templateId/rounds/exportPdf/
    # dailyPath/pdfPath/...）。空 = 尚未配置；启用前由设置校验器要求选好模板。
    "task": {},
    # 以下三项是**调度器写、界面读**的状态（不是用户配置）：
    "lastFiredDate": None,   # "YYYY-MM-DD"：最近一次触发的日期（同日幂等判据）
    "lastError": None,       # 最近一次触发失败的原因（忙 / 模板失效 / 路径越界…）
    "lastTaskId": None,      # 最近一次成功建出的任务 id（界面可直达详情）
}


def _now() -> datetime:
    """本地墙钟（**时钟接缝**：契约测试 monkeypatch 它注入确定性时刻，不真睡）。

    刻意与 ``store.now_iso`` 同口径用本地时间，不用 UTC —— 用户填的 HH:MM
    是他本机的钟点，换算成 UTC 反而会让"每天 08:00"在界面上对不上。
    """
    return datetime.now()


def parse_hhmm(value: Any) -> tuple[int, int] | None:
    """把 "HH:MM" 解析成 (时, 分)；非法（含非字符串 / 越界）一律 ``None``。

    返回 None 而不是抛异常：触发判定里"配置坏了"应当**安静地不触发**
    （并由设置校验器在入口就拦住非法值），不该让 tick 线程崩掉。
    """
    if not isinstance(value, str):
        return None
    m = _TIME_RE.match(value.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def clean_schedule(raw: object, base: dict | None = None) -> tuple[dict | None, str | None]:
    """每日计划任务的**设置校验**（W2-6 · F-2）：形状 + 时刻 + 启用时模板必须存在。

    返回 ``(完整 schedule, 错误)``；错误非空即 400（不静默丢弃 —— 与
    ``api.system._clean_path_roots`` 同口径："设置看着存了却不生效"最难查）。

    为什么住在调度域而非 HTTP 层（W2-6② 行数预算整改）：校验与触发共用
    ``DEFAULT_SCHEDULE`` / ``parse_hhmm`` 这两份单一真源 ⇒ 同域同处，避免
    「改了一处忘另一处」。``api/system.py`` 只保留薄分派（调本函数 + reload）。

    两条刻意的设计：
    * **与当前值合并**（``base`` = store 里现有 schedule）：配置字段以本次 PATCH
      为准、缺省沿用旧值 ⇒ "只改时刻"不会把 enabled/task 顺手丢掉（那会让用户
      改个时间就把计划关了，且无从察觉）。返回**完整**对象落库。
    * **语义校验不在此重复**：路径允许根 / 参数值域 / 并发忙闸到点触发时由
      ``services.tasks.create_task`` 统一做（头号禁忌：同一语义两处实现）。
      这里只拦"会让计划永不触发 / 界面映射坏掉"的形状错 + 启用时模板存在性
      （cheap 检查，免得用户每天对着一条"模板不存在"的失败原因猜）。

    状态字段（lastFiredDate/lastTaskId/lastError）由**调度器写、界面读**：
    客户端不得伪造（未知键即 400）；配置保存时保留前两者（改配置不该让今天
    重复触发）、清 lastError（一次保存 = 一次全新尝试）。
    """
    base = base or {}
    if not isinstance(raw, dict):
        return None, "schedule 应为对象（含 enabled / time / task）"
    allowed = {"enabled", "time", "task"}
    unknown = set(raw) - allowed
    if unknown:
        return None, "schedule 含未知键：{}（允许：{}）".format(
            "、".join(sorted(unknown)), "、".join(sorted(allowed)))
    merged = {**DEFAULT_SCHEDULE, **base, **raw}
    if not isinstance(merged.get("enabled"), bool):
        return None, "schedule.enabled 应为布尔值（当前：{!r}）".format(merged.get("enabled"))
    if parse_hhmm(merged.get("time")) is None:
        return None, "schedule.time 应为 HH:MM（00-23 时 / 00-59 分，当前：{!r}）".format(
            merged.get("time"))
    if not isinstance(merged.get("task"), dict):
        return None, "schedule.task 应为对象（与生成任务同形状：templateId/rounds/…）"
    merged["time"] = merged["time"].strip()
    if merged["enabled"]:
        # ADR-3-lazy: 惰性引 config（模板扫描牵入 monitor_tool）——保持本模块
        # 模块级零 app 依赖（store/__init__ 在初始化期 import 它，不牵入任务链）。
        from . import config
        tid = (merged["task"] or {}).get("templateId") or ""
        if not tid:
            return None, "启用计划任务前必须选择汇总表模板（schedule.task.templateId）"
        if not config.resolve_template(tid):
            return None, "schedule.task.templateId 不存在：{}".format(tid)
    merged["lastFiredDate"] = base.get("lastFiredDate")
    merged["lastTaskId"] = base.get("lastTaskId")
    merged["lastError"] = None
    return merged, None


def _disk_log_safe(line: str) -> None:
    """后台线程的**可达**留痕（仿 ``undo._report_failure``，绝不 print）。

    tick 线程无 app context、exe 里 stdout→devnull ⇒ print 等于静默蒸发。
    落盘不可用再退 stderr；两条通道都断时也不得反过来抛进 tick 线程，
    否则"负责调度"的错误路径会把整个调度线程带崩（之后每天都不再触发）。
    """
    try:
        # ADR-3-lazy: 惰性导入 + 失败可兜底（与 undo._report_failure 同口径）；
        # 导入失败本身就是这条错误路径要兜的情形 ⇒ 不进白名单。
        from monitor_tool.utils.log import _disk_log
        _disk_log(line)
    except Exception:  # noqa: BLE001 — 落盘不可用不得盖掉原始失败
        with contextlib.suppress(Exception):
            sys.stderr.write(line + "\n")


class Scheduler:
    """每日 HH:MM 计划任务调度器（按 app 隔离，存于 ``extensions['monitor']``）。

    生命周期：``create_app`` 建对象后 ``reload(settings)`` —— 仅 enabled 时
    起 daemon tick 线程；``PATCH /system/settings`` 改动 schedule 后再
    ``reload`` 一次（启用⇒起、停用⇒停、改时刻⇒下个 tick 生效）。

    可测性：``now`` / ``create`` / ``log`` / ``tick`` 四个接缝均可注入 ⇒
    契约测试用确定性时钟直接调 ``maybe_fire()``，不起线程、不真睡。
    """

    #: tick 周期（秒）。类常量便于测试收紧；不支持经环境变量下发 ——
    #: 它只影响"到点后最多多久触发"的精度，不值得扩配置面（同 RuntimeRegistry）。
    TICK_SECONDS = 20.0

    def __init__(self, ctx: dict[str, Any], *,
                 create: Callable[[dict], dict] | None = None,
                 now: Callable[[], datetime] | None = None,
                 log: Callable[[str], None] | None = None,
                 tick: float | None = None) -> None:
        self._ctx = ctx
        # 生产默认走惰性 import 的 services.tasks.create_task；测试可注入替身。
        self._create = create
        self._now = now or _now
        self._log = log or _disk_log_safe
        self._tick = float(tick) if tick is not None else float(self.TICK_SECONDS)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cfg: dict[str, Any] = dict(DEFAULT_SCHEDULE)

    # ---------- 配置装载 / 线程生命周期 ----------
    def reload(self, settings: dict[str, Any]) -> None:
        """按最新设置刷新配置并起停 tick 线程（启用⇒起、停用⇒停）。

        幂等：已起线程时再 reload（enabled 仍 True）只更新配置、不重复起线程；
        停用则置停事件并 join（有界等待，绝不无限阻塞请求线程）。
        """
        sched = settings.get("schedule") or {}
        with self._lock:
            self._cfg = {**DEFAULT_SCHEDULE, **sched}
            enabled = bool(self._cfg.get("enabled"))
        if enabled:
            with self._lock:
                if self._thread is None or not self._thread.is_alive():
                    self._stop.clear()
                    self._thread = threading.Thread(
                        target=self._tick_loop, name="schedule-tick", daemon=True)
                    self._thread.start()
        else:
            self.stop()

    def stop(self) -> None:
        """置停 tick 线程并有界 join（仅供停用 / 进程收尾 / 测试隔离）。"""
        self._stop.set()
        with self._lock:
            th = self._thread
            self._thread = None
        if th is not None and th.is_alive():
            th.join(timeout=self._tick + 1.0)

    def _tick_loop(self) -> None:
        """tick 线程：周期判定是否到点。失败吞掉（调度卫护绝不影响业务）。"""
        while not self._stop.wait(self._tick):
            # 与 RuntimeRegistry._sweep_loop 同口径：单次判定异常不能让线程退出
            # （否则永久不再触发，且无人察觉）。maybe_fire 内部已各自留痕。
            with contextlib.suppress(Exception):
                self.maybe_fire()

    # ---------- 触发判定（公开：契约测试直接调，不起线程） ----------
    def maybe_fire(self) -> dict[str, Any]:
        """判定"现在是否该触发一次"，到点则建任务。返回可断言的结果视图。

        判据顺序（缺一不可）：启用 → 时刻合法 → 已到点 → 今日未触发。
        任一不满足即返回 ``fired=False`` 并带上原因（便于测试区分"没到点"
        与"已触发过"）。到点则**先标记今日已触发**再建任务（防风暴重试）。
        """
        with self._lock:
            cfg = dict(self._cfg)
        if not cfg.get("enabled"):
            return {"fired": False, "reason": "disabled"}
        hhmm = parse_hhmm(cfg.get("time"))
        if hhmm is None:
            return {"fired": False, "reason": "bad-time"}
        now = self._now()
        today = now.date().isoformat()
        if (now.hour, now.minute) < hhmm:
            return {"fired": False, "reason": "not-due"}
        if cfg.get("lastFiredDate") == today:
            return {"fired": False, "reason": "already-fired"}

        # 先标记今日已触发（**在建任务之前**）：即便随后失败 / 进程崩溃，
        # 同一天也不会再触发 ⇒ 不刷屏、不叠加每日运行。
        self._persist_status(lastFiredDate=today, lastError=None, lastTaskId=None)
        body = self._build_body(cfg.get("task") or {}, today)
        try:
            task = self._fire_create(body)
        except Exception as exc:  # noqa: BLE001 — tick 线程里的任何逃逸都要留痕
            status = getattr(exc, "status", None)
            reason = "busy" if status == 409 else "error"
            msg = "%s: %s" % (type(exc).__name__, exc)
            self._persist_status(lastError=msg)
            self._log("! [计划任务] %s 触发失败（%s）——今日不再重试：%s\n"
                      % (cfg.get("time"), reason, msg))
            return {"fired": False, "reason": reason, "error": msg}
        task_id = task.get("id") if isinstance(task, dict) else None
        self._persist_status(lastTaskId=task_id, lastError=None)
        self._log("[计划任务] %s 已自动建任务 %s（模板 %s）\n"
                  % (cfg.get("time"), task_id, body.get("templateId") or "（仅数据批次）"))
        return {"fired": True, "reason": "created", "taskId": task_id}

    def status(self) -> dict[str, Any]:
        """当前计划状态的只读视图（界面 / 诊断用；不含可调用对象与线程）。"""
        with self._lock:
            cfg = dict(self._cfg)
            alive = self._thread is not None and self._thread.is_alive()
        return {
            "enabled": bool(cfg.get("enabled")),
            "time": cfg.get("time"),
            "lastFiredDate": cfg.get("lastFiredDate"),
            "lastError": cfg.get("lastError"),
            "lastTaskId": cfg.get("lastTaskId"),
            "threadAlive": alive,
        }

    # ---------- 内部助手 ----------
    def _build_body(self, task: dict[str, Any], today: str) -> dict[str, Any]:
        """把存储的任务体模板归一成 create_task 的 body，并注入当日日期标题。

        **参数化最小版**：标题带当天日期（让每日运行可区分）；PDF 的日期化
        交给既有 ``pdfAppendDate``（默认 True，见 params._clean_run_params）⇒
        每日产物不互相覆盖，无需另造占位符系统。其余参数原样透传，由
        create_task 内部的 _clean_run_params 统一清洗（不在此重复）。
        """
        body = dict(task)
        if not body.get("title"):
            body["title"] = "计划报表 · %s" % today
        return body

    def _fire_create(self, body: dict[str, Any]) -> dict:
        """调服务层建任务（生产默认惰性 import；测试可经构造注入替身）。"""
        if self._create is not None:
            return self._create(body)
        # ADR-3-lazy: 惰性导入服务层编排 —— 调度器模块加载不牵入任务链
        # （与 undo.py 同口径，且避免 app 工厂初始化期的潜在循环导入）。
        from .services.tasks import create_task
        return create_task(self._ctx, body)

    def _persist_status(self, **status: Any) -> None:
        """把状态字段合并进 store 的最新 schedule，并只更新内存快照的状态键。

        **职责分离**（smoke 实测抓出的缺陷修正）：配置字段（enabled/time/task）
        由 ``reload`` 独占拥有；本方法**只写状态键**（lastFiredDate/lastError/
        lastTaskId）。早期写法把 store 的整份 schedule 回灌进 ``_cfg`` ⇒ 一旦
        store 配置与 ``_cfg`` 不一致（如测试经 reload 注入配置而未改 store），
        触发一次就会把 ``_cfg`` 的 enabled 冲成 store 的 False ⇒ **调度器把自己
        关掉**。现 ``_cfg`` 只 ``{**self._cfg, **status}``，配置不被状态写回污染。

        store 侧仍**合并而非整体替换**：读 store 当前 schedule（可能刚被界面
        PATCH 改过配置），只覆盖状态键 ⇒ 不丢用户的并发改动。单用户桌面工具 +
        20s tick 下该窗口极小；最小版不为此引入额外锁协议（诚实边界）。
        """
        store = self._ctx["store"]
        cur = store.settings().get("schedule") or {}
        merged = {**DEFAULT_SCHEDULE, **cur, **status}
        store.patch_settings({"schedule": merged})
        with self._lock:
            self._cfg = {**self._cfg, **status}