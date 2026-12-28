# -*- coding: utf-8 -*-
"""任务服务层：**创建任务**的领域编排（W2-3 · §144 服务层正式化 · 纯搬移）。

从 ``api/tasks.py::create_task`` 原样搬出（约 195 行）。为什么必须下沉
------------------------------------------------------------
此前路由函数同时承担「协议」与「业务」：数据批次/模板校验 → 演练模式降级 →
参数归一 → 重跑计划体检 → 路径类型/存在性/**允许根** → 并发闸门 → 落库 →
启动运行时。后果是①编排无法脱离 Flask 测试；②将来「定时执行」等其它入口
只能复制这条链（本仓头号禁忌：同一语义两处实现）。

⇒ 本模块负责编排，**错误用 ``TaskCreateError``（带 status）表达**，
路由层只做 `except → _err(str(exc), exc.status)`。

不变式（拆分前后逐字一致，由契约 640 例锁定）
--------------------------------------------
* **校验顺序**就是错误优先级（datasetId → templateId → 参数 → 重跑计划 →
  扩展名 → 存在性 → 允许根 → 并发闸门）—— 不许"顺手重排"；
* 所有文案、状态码保持不变；
* **``_CREATE_GATE`` 必须留在本层**：R1 竞态根治要求「查忙 → create_task（写入
  queued）→ 登记运行时」在同一临界区；把闸门留在路由层会让两个几乎同时的
  POST 各自通过检查后并发驱动 WPS（红线「勿并发驱动 WPS」）。
"""
from __future__ import annotations

import dataclasses
import os
import threading

from .. import config, pathguard
from ..engine_modes import ENGINE_COM, ENGINE_SIMULATED, busy_message, is_simulated, max_concurrent
from ..params import BadRandomParams, _clean_run_params
from ..status_labels import is_running
from ..store import now_iso

# 任务创建闸门（2026-10-04 R1 竞态根治）：「查忙 → create_task → 登记运行时」必须
# 在同一临界区内完成。原先查忙与创建之间无锁，两个几乎同时的 POST /tasks 可各自
# 通过检查后并发驱动 WPS（违反红线「勿并发驱动 WPS」）。模拟模式同样过闸——
# 单用户桌面工具下创建串行化的成本可忽略。
_CREATE_GATE = threading.Lock()

# 日报表允许的文件类型白名单。dailyPath 会被交给 COM 打开，限定类型可砍掉
# "打开一个任意类型文件"这一无必要输入面（代码执行风险本身由 run_core 的
# AutomationSecurity=3 + UpdateLinks=0 挡住，见其注释）。
# 【2026-07-20 架构评审】清单**归到 config.WPS_OPENABLE_EXTS**（本仓单一真值源）。
_SPREADSHEET_EXTS = config.WPS_OPENABLE_EXTS


class TaskCreateError(Exception):
    """创建任务的**领域错误**：``status`` 由路由层映射成 HTTP 状态码。

    为什么不用返回值元组：校验点有十余处，每一处都要携带"是否失败 + 文案 +
    状态码"三件事；用异常可以让正常路径保持直线（与 ``BadRandomParams`` 同范式）。
    """

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _resolve_dataset_and_template_id(store, body) -> tuple[dict, str]:
    """解析 datasetId（给了就必须存在）并返回 (ds, template_id)；无批次时 ds 为 {}。"""
    ds_id = (body.get("datasetId") or "").strip()
    ds = store.dataset(ds_id) if ds_id else None
    if ds_id and not ds:
        # ⚠ **给了但不认得** = 调用方/用户填错 ⇒ 必须**指名道姓**说哪个 id 不存在。
        #   （此前把它与"没给"混成一句「无效或缺失」⇒ 用户查错方向。）
        raise TaskCreateError(f"datasetId 无效：{ds_id}（该数据批次不存在）")
    if not ds:
        # 【2026-10-23 · U3】允许**「仅模板」任务**：不带数据批次，只跑汇总表本身。
        # 依据：数据批次**只被模拟引擎**用来写叙述文案（engine._sim_notes），
        # 真实 WPS 运行用的是 templateId + 运行参数 ⇒ **不需要**数据批次。
        # ⇒ 落地用户手册 §一·二 的主线："已有汇总表+日报表，只想追加一期并出 PDF"。
        ds = {}
    template_id = body.get("templateId") or ""
    return ds, template_id


def _resolve_engine(store, engine):
    """演练模式（preferSimulation）：即使检测到真实 WPS 也降级为沙箱模拟。"""
    # 演练模式（客户评审 P1-7）：设置页开启后，即便检测到真实 WPS 也按沙箱模拟执行。
    # 引擎对象相应降级，使 TaskRuntime / 任务记录 / 串行化判定全线一致。
    if bool(store.settings().get("preferSimulation")) and not is_simulated(engine.mode):
        engine = dataclasses.replace(
            engine, mode=ENGINE_SIMULATED, available=False,
            reason="已开启演练模式（设置页）：不驱动真实 WPS、不写真实汇总表")
    return engine


def _validate_template_targets(ds, template_id, engine) -> None:
    """模板/批次至少选一、模板存在、真机模式必须选模板（失败抛 TaskCreateError）。"""
    if template_id and not config.resolve_template(template_id):
        raise TaskCreateError(f"templateId 不存在：{template_id}", 404)
    if not is_simulated(engine.mode) and not template_id:
        raise TaskCreateError("真实 WPS 模式必须选择模板汇总表（templateId）")
    if not ds and not template_id:
        # 【2026-10-23 · U3】数据批次与汇总表模板**至少要有一个**：
        # 两者都没给 ⇒ 这不是"仅模板任务"，而是**什么都没选** ⇒ 明确拒绝。
        raise TaskCreateError("需要选择数据批次或汇总表模板（至少其一）")


def _clean_task_params(body) -> tuple[dict, list]:
    """归一运行参数并返回 (params, dropped)；每表参数形状非法 → 400。"""
    # 【2026-10-06】值级丢弃的留痕：随任务记录持久化，界面从 `GET /api/tasks/<id>`
    # 就能读到并提示"参数已调整"。**不阻断**其它表（值级不该中断整体）。
    dropped: list = []
    try:
        params = _clean_run_params(body, dropped)
    except BadRandomParams as exc:
        # 【2026-10-06】每表参数形状非法 → 400。路由层转出，因为 _clean_run_params
        # 是纯函数、不该知道 HTTP；异常类型即契约，路由只负责映射状态码。
        raise TaskCreateError(str(exc), 400) from exc
    return params, dropped


def _validate_rerun_round(params, template_id) -> None:
    """「重跑某一期」：期次必须是正整数、须选模板、且计划必须可行才受理。"""
    # 【2026-10-24 · §96】「重跑某一期」：期次必须合法，且**计划必须可行**才受理。
    # ⚠ 早失败好过"跑到一半才发现快照没了"（那时汇总表已经被恢复到一半的状态）。
    _rr = params.get("rerunRound")
    if _rr is not None:
        try:
            _rno = int(_rr)
        except (TypeError, ValueError):
            raise TaskCreateError(f"rerunRound 必须是正整数（当前：{_rr!r}）", 400) from None
        if _rno < 1:
            raise TaskCreateError(f"rerunRound 必须从 1 起（当前：{_rno}）", 400)
        if not template_id:
            raise TaskCreateError("重跑某一期必须选择汇总表模板（templateId）", 400)
        # ADR-3-lazy: 后端延迟引同层模块（无 WPS 的机器也要起得来）
        from .. import tplops
        _tpl = config.resolve_template(template_id) or {}
        _plan = tplops.rerun_plan(_tpl.get("path") or "", _rno,
                                  source=params.get("rerunSource"))
        if not _plan.get("ok"):
            raise TaskCreateError("无法重跑：%s" % (_plan.get("reason") or "原因不明"), 400)


def _validate_and_normalize_paths(store, params) -> None:
    """路径校验：类型白名单（400）→ 存在性（404）→ 允许根（400）+ 归一化回写。"""
    # 【P0-4 修复】路径**类型**白名单先于存在性检查（刻意不做目录白名单，理由见下）。
    # 类型错误比"文件不存在"更可操作，故放前面。
    if params["dailyPath"]:
        ext = os.path.splitext(params["dailyPath"])[1].lower()
        if ext not in _SPREADSHEET_EXTS:
            raise TaskCreateError(
                f"日报表必须是 Excel 文件（{'/'.join(sorted(_SPREADSHEET_EXTS))}），"
                f"当前为 {ext or '(无扩展名)'}", 400)
    if params["pdfPath"]:
        ext = os.path.splitext(params["pdfPath"])[1].lower()
        if ext != ".pdf":
            raise TaskCreateError(
                f"PDF 输出路径必须以 .pdf 结尾，当前为 {ext or '(无扩展名)'}", 400)

    # 日报表：给了路径就必须真的存在 —— 否则 run_core 会按"打开失败"降级为仅汇总表，
    # 用户却以为自己选了日报表（FR-12 允许降级，但**不能让用户误以为选中了**）。
    if params["dailyPath"] and not os.path.isfile(params["dailyPath"]):
        raise TaskCreateError(
            "日报表文件不存在：{}（留空表示不使用日报表）".format(params["dailyPath"]), 404)
    if params["pdfPath"]:
        parent = os.path.dirname(params["pdfPath"]) or "."
        if not os.path.isdir(parent):
            raise TaskCreateError(f"PDF 保存目录不存在：{parent}", 404)

    # 【R4-4 · 绝对路径注入】路径必须落在**已配置的根**之内，否则 400。
    #
    # 为什么放在**类型/存在性检查之后**：既有契约是"类型错 ⇒ 400、文件不存在 ⇒ 404"，
    # 存在性检查不能被吞掉（tests/test_api_contract.py 的 P0-4 用例钉死了这一点）。
    # 根检查是**更靠后**的一道 ⇒ 只对"真实存在且类型正确"的路径生效。
    #
    # 口径与界面一致：日报表下拉框只列 config.TEMPLATE_DIRS 里的文件
    # ⇒ 本守卫**不会**挡住用户能选出来的任何一个日报表（不是"偷偷加限制"）。
    _roots_settings = store.settings()
    if params["dailyPath"]:
        _in_roots = pathguard.input_roots(_roots_settings)
        _allowed, _why = pathguard.check_within(
            params["dailyPath"], _in_roots, label="日报表")
        if not _allowed:
            raise TaskCreateError(_why, 400)
        # 【2026-12-25 审查轮】持久化**归一化后**的路径（resolve 解引用符号链接/..），
        # 执行侧据此打开/删除，不再拿原始字符串（消除"校验的路径"与"使用的路径"分叉）。
        _resolved = pathguard.resolve_within(params["dailyPath"], _in_roots)
        if _resolved is not None:
            params["dailyPath"] = str(_resolved)
    if params["pdfPath"]:
        _out_roots = pathguard.output_roots(_roots_settings)
        _allowed, _why = pathguard.check_within(
            params["pdfPath"], _out_roots, label="PDF 输出路径")
        if not _allowed:
            raise TaskCreateError(_why, 400)
        _resolved = pathguard.resolve_within(params["pdfPath"], _out_roots)
        if _resolved is not None:
            params["pdfPath"] = str(_resolved)



def _task_still_running(registry, t: dict) -> bool:
    # 【R0-3 修复 2026-10-19】**先查 runtime，再看 status**（原顺序反了）。
    #
    # 为什么必须反：store 里的 status 是**持久化快照**，而**超时路径会先把
    # status 写成超时态**（engine.py 的巡检线程写的 `timeout_pending`，
    # 见 engine.py:666-703 与 app/status_labels.py:89 的 RUNNING_STATUSES）——
    # **此时任务线程仍阻塞在 COM 里**（宏卡在未关闭的对话框上，正是超时
    # 判据针对的场景）。原实现第一行就 `is_running(status)`，
    # 而超时态**不在** ("queued","running") 里 ⇒ 直接 return False
    # ⇒ **该任务不被算作占位** ⇒ `POST /api/tasks` 被放行
    # ⇒ **第二个任务开始驱动同一份汇总表** ——
    # 这正是本仓红线「勿并发驱动 WPS」（两个并发会得到 -2147418111，
    # 且会污染夹具）。而超时恰恰是最可能卡住的那条路径。
    #
    # ⚠ **2026-07-20 架构评审订正**：本段原写「超时路径会先把 status 写成
    #   `failed`」并锚点 `engine.py:613-618` —— 那是**修复前的世界**：
    #   超时现已落 `timeout_pending`（不是 `failed`），`engine.py:613-618`
    #   现在是心跳锁块。照旧注释会让人以为"runtime-first 判据多余"，
    #   进而可能动到「勿并发驱动 WPS」这条红线。⇒ 锚点与措辞按现状重写。
    #
    # 判据"谁更真"：runtime 是**活的对象**（`rt.finished` 由 _run 的
    # finally 置位 ⇒ 线程真正退出才为 True），status 是**快照** ——
    # 快照会撒谎，活对象不会。原顺序把快照放在活对象前面，是反的。
    #
    # ⚠ 不改变的行为：runtime 缺失（服务重启后的孤儿 queued）仍算占用 ——
    #   它要么正在被收敛、要么需要用户处理，放行会叠加更多不确定性；
    #   此时才回落到 status 判据（单源仍是 app.status_labels.is_running）。
    rt = registry.get(t.get("id") or "")
    if rt is not None:
        return not rt.finished
    return is_running(t.get("status") or "")


def _enqueue_task(ctx, store, engine, params, dropped, body, ds, template_id) -> dict:
    """在 _CREATE_GATE 临界区内：查忙（COM 卡死守卫 + 并发上限）→ 落库 queued → 建 runtime 并启动。"""
    # 2026-09-25 审查 🟡#5：真实 WPS 模式同一时间只允许一个任务。实测并发受理两个
    # 任务会并发驱动 WPS（违反项目红线「勿并发驱动 WPS」，桌面版有单实例纪律）。
    # 沙箱模拟不碰 WPS，不受限。
    # 2026-10-04 R1 竞态根治：忙检查原先在闸门外——两个几乎同时的 POST 可各自通过
    # 检查后并发驱动 WPS。现把「查忙 + create_task（写入 queued，即可被他人查到）」
    # 收敛进 _CREATE_GATE 同一临界区；rt.start() 也在闸门内（启动失败要回滚占位）。
    with _CREATE_GATE:
        # 【2026-12-25 审查轮】上一次任务 COM 超时放弃的 worker 线程若仍存活，它可能仍
        # 卡在 WPS 调用里；此时新任务线程（未 wedged）会与它并发驱动同一 WPS/工作簿。
        # 只查真机模式：模拟模式不触达 WPS，不受这条守卫约束。
        if engine.mode == ENGINE_COM:
            # ADR-3-lazy: 仅真机建任务闸门需要；延迟导入避免模块加载期牵入 wps 链。
            from monitor_tool.wps import com_guard
            if com_guard.has_stuck_worker():
                ops = "、".join(com_guard.stuck_workers()[:3])
                raise TaskCreateError(
                    "上一个任务的 WPS 调用超时后仍未返回（卡在：%s）。"
                    "为避免与它并发驱动同一 WPS 导致数据损坏，请先保存并关闭 WPS"
                    "（必要时在任务管理器中结束 et.exe），重启本工具后再试。"
                    % (ops or "未知操作"), 409)
        # 【P1-3 修复 2026-10-11】模拟模式**同样设上限**：原先只有 `mode == "com"` 才查忙，
        # 于是 `--wps simulated`（演练模式，也是 demo/CI 形态）下 POST /api/tasks
        # 可无界并发 —— 每个任务起一个 threading.Thread + 一个事件分片文件。
        # 一旦服务监听非回环（P1-1 允许 --allow-anonymous），同网段脚本循环 POST
        # 即可让线程与磁盘无界增长。上限取 2（比 COM 的 1 宽，演练本就该支持并行预演）。
        # 2026-10-16 P1-4：上限改由**引擎模式注册表**给出（原为就地硬编码的模式比较）
        limit = max_concurrent(engine.mode)
        # 只数**真正占用资源**的任务：runtime 还在且未 finished 的。
        # store 里的 status 是持久化快照，可能滞后于真实结束（尤其模拟模式任务
        # 毫秒级跑完）；把已结束的任务算进来会误伤"连续快速建任务"的正常用法，
        # 而它其实早已不占线程、也不占分片句柄。
        registry = ctx["registry"]

        busy = [t for t in store.tasks() if _task_still_running(registry, t)]
        if len(busy) >= limit:
            busy_label = busy[0].get("title") or busy[0].get("id") or ""
            # 文案模板同样来自注册表（避免各调用点自造说法而漂移）
            raise TaskCreateError(
                busy_message(engine.mode, busy_label, limit, len(busy)), 409)
        task = store.create_task(
            # 【2026-10-23 · U3】「仅模板」任务没有数据批次 ⇒ 这两个字段留空串
            # （**不是** None：前端按字符串比对，None 会变成 "None" 字面量）。
            datasetId=ds.get("id", ""),
            projectId=ds.get("projectId", ""),
            # ⚠ 括号必须包住「period or name」整个回退式：写成 `"报表 · %s" % ds.get("period") or …`
            #   时 % 先绑定，period 为空会得到「报表 · 」孤悬分隔符（且 or 分支永远走不到），
            #   产物文件名也会带上这个垃圾后缀（2026-09-25 测试）。
            #   【U3】没有数据批次时，标题说清这是"仅汇总表"的一次运行（不留空、不编造批次名）。
            title=body.get("title") or (
                ("报表 · %s" % (ds.get("period") or ds.get("name"))) if ds
                else "报表 · 汇总表（不导入现场数据）"),
            templateId=template_id,
            rounds=params["rounds"],
            exportPdf=params["exportPdf"],
            # 运行参数一并落到任务记录里：界面能回显、重跑能复用、排障能对账
            runParams=params,
            # 被丢弃的每表参数（值级坏值）：表名/token/原值/原因。
            # 空列表也写入：让"没有丢弃"是一个**明确事实**而不是"字段缺失"。
            droppedParams=dropped,
            engine=engine.mode,
            simulated=is_simulated(engine.mode),
            status="queued",
        )
        # 【2026-12-25 审查轮】runtime 登记与线程启动也放进创建闸门，且失败必须回滚：
        # 原实现 rt.start() 在闸门外；线程启动失败会在 store 留下 queued 无 runtime 任务
        # ⇒ 忙判据回退 status 恒占位（真机模式后续全 409，只能重启收敛）。
        try:
            rt = registry.create(store, task, engine)
            rt.start()
        except Exception as exc:  # noqa: BLE001 - 启动失败须回滚占位并响亮报错
            _msg = "任务线程启动失败，未进入排队：%r" % (exc,)
            try:
                store.update_task(task["id"], {
                    "status": "failed", "finishedAt": now_iso(),
                    "result": {"outcome": "warn", "fatalErr": _msg, "summary": [_msg]},
                }, force=True)
            except Exception:  # noqa: BLE001 - 回滚失败不得盖住原始启动错误
                pass
            try:
                registry.drop(task["id"])
            except Exception:  # noqa: BLE001 - 同上
                pass
            raise TaskCreateError(_msg, 500) from exc
    # 202 semantics：回「受理时」的资源快照（queued），不回已经被后台线程推进过的状态
    return task


def create_task(ctx: dict, body: dict) -> dict:
    """校验 + 受理一次任务的创建，返回**已落库**的任务记录（路由回 202）。

    参数 ``ctx`` 是 ``app.extensions['monitor']``（store / registry / engine），
    ``body`` 是已解析的 JSON 请求体。失败抛 ``TaskCreateError``。
    """
    store = ctx["store"]
    ds, template_id = _resolve_dataset_and_template_id(store, body)
    engine = _resolve_engine(store, ctx["engine"])
    _validate_template_targets(ds, template_id, engine)
    params, dropped = _clean_task_params(body)
    _validate_rerun_round(params, template_id)
    _validate_and_normalize_paths(store, params)
    return _enqueue_task(ctx, store, engine, params, dropped, body, ds, template_id)
