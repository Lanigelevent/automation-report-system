"""桌面面板的启动与展示偏好（纯函数，零 Tk 依赖；2026-11-11 §298）。

为什么单列一个模块：ADR-7 把 Tk 兜底层冻结在「只保可开」，而 J-1（首次启动不自动读）、
J-3（自动读取可关）、J-6（运行时日志区展开）三条都是**可判定的纯决策**。把决策放在这里，
Tk 侧只留「读偏好 → 问函数 → 改控件」的接线，既守住行数预算，也让三条行为能在纯 CPU
用例里穷举（不必起 Tk）。
"""
from __future__ import annotations

from typing import Any

#: 日志区空闲/运行中的行高（J-6）。运行中放大，收尾恢复。
LOG_HEIGHT_IDLE = 9
LOG_HEIGHT_RUNNING = 16

_FALSE_WORDS = ("0", "false", "no", "off", "none")


def _as_bool(value: Any, default: bool) -> bool:
    """设置文件里的布尔归一：缺省用 default，字符串按常见假值表判假。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("", *_FALSE_WORDS)
    return bool(value)


def is_first_run(settings: dict[str, Any] | None) -> bool:
    """是否首次启动（J-1）：`startup_seen` 未置位即视为首次。

    首次启动不自动读配置 —— 用户还没看清界面就弹「路径失效 / 读取失败」是
    最糟的第一印象；改为在日志区给一句引导，由用户主动点「读取配置」。
    """
    return not _as_bool((settings or {}).get("startup_seen"), False)


def should_auto_load(settings: dict[str, Any] | None) -> bool:
    """选完文件后是否自动读取配置（J-3）。缺省开启；用户显式关闭后不再自动触发。"""
    return _as_bool((settings or {}).get("auto_load_config"), True)


def log_height(running: bool) -> int:
    """日志区目标行高（J-6）：运行中 16 行，空闲 9 行。"""
    return LOG_HEIGHT_RUNNING if running else LOG_HEIGHT_IDLE


def should_hint_expanded(settings: dict[str, Any] | None) -> bool:
    """「使用前须知」是否默认展开（J-1 补充）。缺省收起：首屏信息密度优先。

    收起不等于删除：说明文字仍在同一张卡片里，点一次入口（或键盘激活）即展开；
    显式展开过的值落盘，下次启动与主题重建都沿用 —— 决策留在纯函数里，
    Tk 侧只做「读偏好 → 问函数 → 改控件」的接线。
    """
    return _as_bool((settings or {}).get("hint_expanded"), False)
