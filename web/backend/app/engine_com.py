# -*- coding: utf-8 -*-
"""TaskRuntime 的真实 COM 执行路径（2026-12-30 自 engine.py 抽出，纯搬移）。

包含 `_resolve_com_source` / `_coerce_com_params` / `_build_com_config` /
`_register_com_produced` / `_compose_com_payload` / `_run_com` / `_on_progress`。
通过 `ComRuntimeMixin` 混入 `TaskRuntime`，不改变公开方法面或行为。
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

from monitor_tool.core import run_params

from . import config, pathguard
from .engine_probe import _collect_produced, _random_params_problem
from .weather_offline import make_fetcher as _maybe_weather_fetcher


class ComRuntimeMixin:
    """TaskRuntime 的 COM 路径混入（属性由 TaskRuntime.__init__ 初始化）。"""

    task: dict[str, Any]
    task_id: str
    store: Any
    engine: Any
    _cancelled: Any
    _emit: Any
    _set_stage: Any
    _note_progress: Any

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
        # 【2026-10-24】「重跑某一期」：把轮数与日期清单**换成**重跑计划里的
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
            # ⚠ 真机实测（2026-10-24）：WPS 是**多实例**的 ⇒ 上一次运行留在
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
            # 【2026-10-24】重跑某一期：打开汇总表前先恢复快照。
            restore_snapshot=restore_snapshot,
            # 【A-29②】软件侧天气接管：**默认开**（MONITOR_WEATHER_TAKEOVER=0 可关）；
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
