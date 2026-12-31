# -*- coding: utf-8 -*-
"""TaskRuntime 的沙箱模拟执行路径（2026-12-30 自 engine.py 抽出，纯搬移）。

包含 `_sim_notes` 与 `_run_simulated`；通过 `SimRuntimeMixin` 混入 `TaskRuntime`。
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any

from monitor_tool.utils.envnum import env_finite_float

from . import config
from .engine_probe import STAGE_PERCENT, STAGES
from .store import now_iso


class SimRuntimeMixin:
    """TaskRuntime 的沙箱模拟路径混入（属性由 TaskRuntime 显式提供）。"""

    task: dict[str, Any]
    task_id: str
    store: Any
    cancelled: Any
    _emit: Any
    _set_stage: Any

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
        # 模拟耗时倍率：测试用 MONITOR_SIM_SPEED=0.05 把 7.2s 压到 0.36s；
        # DEV-01：允许 0（无延迟），inf/nan/负数回落默认 1.0（此前 inf 会让 while 卡死）
        speed = env_finite_float("MONITOR_SIM_SPEED", 1.0, allow_zero=True)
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
