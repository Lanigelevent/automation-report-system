# -*- coding: utf-8 -*-
"""引擎探测、超时/心跳纯策略与共享常量（2026-12-30 自 engine.py 抽出）。

包含 STAGES/STAGE_PERCENT、超时/心跳常量与纯函数、EngineInfo 以及
``_collect_produced``（登记即存在的产物收集）。``engine.py`` 显式再导出这些名字，
保持既有调用面与测试 monkeypatch 点不变。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from monitor_tool.utils.envnum import env_finite_float

from .engine_modes import ENGINE_COM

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
    """读环境变量浮点数，非法/缺失/非有限/非正数回落默认值（DEV-01 单一口径）。"""
    return env_finite_float(name, default)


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
