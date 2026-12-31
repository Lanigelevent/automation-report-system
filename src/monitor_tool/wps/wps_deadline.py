# -*- coding: utf-8 -*-
"""WPS 看门狗时限纯函数与经验常量（2026-12-31 A4d 自 wps_window.py 抽出，纯搬移）。

``DEADLINE_*`` / ``_ROUND_*`` / ``estimate_round_seconds`` /
``compute_watchdog_deadline`` 不依赖 Win32，可离线测试；``wps_window`` 再导出同名符号。
"""
from __future__ import annotations

from typing import Any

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
