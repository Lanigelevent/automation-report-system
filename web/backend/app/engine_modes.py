# -*- coding: utf-8 -*-
"""执行引擎模式的**单一事实源**（2026-10-16，方案 P1-4）。

为什么要有它
------------
此前 ``"com"`` / ``"simulated"`` 两个字符串散落在后端多处（``api/tasks.py`` 三处
硬编码比较 + ``api/system.py`` 一处）与前端类型/组件处，**新增第三种引擎需连锁改
10+ 处**，且"改一处漏一处"没有任何机制拦得住。本模块把它们收敛成一张注册表：
**模式 → 元数据**，让「新增一个引擎」退化成「往表里加一条 + 前端单源加一条」。

与前端的关系
------------
前端对应单源在 ``web/frontend/src/constants/engine.ts``。两者是**两个进程的独立
枚举**，无法直接 import 共享，故由 ``tools/_verify_engine_modes.py`` 做**双向一致性
守卫**：任一侧多/少一个模式，或后端出现绕过本注册表的硬编码模式串，都判红。

保守回落
--------
``meta()`` 对未知模式**回落 COM** 而不是抛错：并发上限取最严格的那个（1），
宁可少放行也不放行 —— 与项目「fail-closed」的一贯取向一致。
"""
from __future__ import annotations

ENGINE_COM = "com"
ENGINE_SIMULATED = "simulated"

#: 模式 → 元数据。**新增引擎时只改这里**（外加前端 constants 一处）。
#:   label           —— 面向用户的模式名（界面/日志共用，避免各处自造说法）
#:   simulated       —— 是否沙箱模拟（载荷里 ``simulated`` 标志的来源）
#:   max_concurrent  —— 同模式并发上限（建任务闸门据此 409）
#:   requires_wps    —— 是否需要真机 WPS（决定 E2E/CI 可用性判断）
#:   busy_hint       —— 达上限时的可行动提示模板（{label}/{limit}/{n} 占位）
ENGINE_MODES: dict[str, dict] = {
    ENGINE_COM: {
        "label": "WPS 直连",
        "simulated": False,
        # 真实 WPS 同一时间只能跑一个任务：COM 单实例 + 窗口独占
        "max_concurrent": 1,
        "requires_wps": True,
        "busy_hint": "已有任务在执行（真实 WPS 模式同一时间只能运行一个：「{label}」）。"
                     "请等待其完成或先停止。",
    },
    ENGINE_SIMULATED: {
        "label": "沙箱模拟",
        "simulated": True,
        # 演练模式不碰 WPS，支持并行预演；上限 8 沿用 P1-3 修复时定的口径
        "max_concurrent": 8,
        "requires_wps": False,
        "busy_hint": "演练模式同时最多运行 {limit} 个任务（当前 {n} 个在执行，"
                     "最早的是「{label}」）。请等待其完成或先停止。",
    },
}


def meta(mode: str | None) -> dict:
    """取模式元数据；未知模式**回落 COM**（保守：按最严格上限处理）。"""
    return ENGINE_MODES.get(mode or "", ENGINE_MODES[ENGINE_COM])


def is_simulated(mode: str | None) -> bool:
    """该模式是否沙箱模拟（载荷 ``simulated`` 标志的唯一来源）。"""
    return bool(meta(mode)["simulated"])


def max_concurrent(mode: str | None) -> int:
    """该模式的并发上限（建任务闸门据此判 409）。"""
    return int(meta(mode)["max_concurrent"])


def busy_message(mode: str | None, label: str, limit: int, running: int) -> str:
    """达上限时的可行动提示（模板在注册表里，避免各调用点自造文案而漂移）。"""
    return str(meta(mode)["busy_hint"]).format(label=label, limit=limit, n=running)
