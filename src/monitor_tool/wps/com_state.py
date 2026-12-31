# -*- coding: utf-8 -*-
"""COM 护栏的超时预算、超时异常与线程状态（从 ``wps/com_guard.py`` 抽出）。"""
from __future__ import annotations

import threading

from monitor_tool.utils.envnum import env_finite_float

# 超时预算（秒）。全部可用环境变量按单次调用覆盖 —— 现场排障不必改代码。
# --------------------------------------------------------------------------- #
OP_TIMEOUT_DEFAULT = 180.0       # Save / Close / Calculate / Export 等单次操作
OPEN_TIMEOUT_DEFAULT = 300.0     # Workbooks.Open（大表/网络盘可能慢）
MACRO_TIMEOUT_DEFAULT = 1200.0   # app.Run：一次宏调用的上限
CLEANUP_TIMEOUT_DEFAULT = 90.0   # 收尾探查 / Quit（不应接近任务级超时）

_ENV_OP = "MONITOR_COM_OP_TIMEOUT"
_ENV_OPEN = "MONITOR_COM_OPEN_TIMEOUT"
_ENV_MACRO = "MONITOR_COM_MACRO_TIMEOUT"
_ENV_CLEANUP = "MONITOR_COM_CLEANUP_TIMEOUT"


class ComCallTimeout(RuntimeError):
    """一次 COM 调用在限时内没有返回（或本轮已处于 wedged 状态被短路）。

    属性
    ----
    operation : str
        超时/被跳过的操作名（如 ``"执行宏 MF_AppendNextDateColumn"``）。
    timeout : float | None
        触发超时的秒数；短路时为**上一次**超时的秒数。
    previous : ComCallTimeout | None
        非 None 表示「上一次调用已经超时，本条是被短路的那条」。
    """

    def __init__(self, operation: str, timeout: float | None, *,
                 previous: "ComCallTimeout | None" = None) -> None:
        self.operation = operation
        self.timeout = timeout
        self.previous = previous
        super().__init__(self._build_message())

    def _build_message(self) -> str:
        """生成用户可行动的文案（界面直接展示，不能只写技术细节）。"""
        head = "WPS 在「%s」上%s" % (
            self.operation,
            "超过 %.1f 秒没有返回" % self.timeout if self.timeout else "已处于无响应状态")
        if self.previous is not None:
            return (
                "%s。上一次「%s」超时后 WPS 仍未恢复，本次调用已直接跳过（不再等待）。\n"
                "请先保存并关闭 WPS 中打开的文档，再关闭 WPS；若它已无响应，"
                "可在任务管理器中结束 et.exe。完成后点「重新执行」。"
                % (head, self.previous.operation))
        return (
            "%s。为避免整个程序永久挂死，本次调用已放弃，且本轮后续的"
            "保存/关闭等 COM 操作都会跳过（不会在无响应状态下继续写盘）。\n"
            "请先保存并关闭 WPS 中打开的文档，再关闭 WPS；若它已无响应，"
            "可在任务管理器中结束 et.exe。完成后点「重新执行」。"
            % head)


#: 当前运行线程的 wedged 状态（值为触发超时的 ComCallTimeout）。
_STATE = threading.local()


def _env_timeout(name: str, default: float) -> float:
    """读取单次调用超时；缺失/非法/非有限/≤0 一律回默认（0 不能当成“永不超时”）。

    DEV-01：改用 ``env_finite_float`` 单一口径 —— 此前 ``float("inf")`` 会被放行，
    随后 ``Thread.join(inf)`` 抛 ``OverflowError``（非 ComCallTimeout，也未置 wedged）。
    """
    return env_finite_float(name, default)


def op_timeout() -> float:
    """单次普通 COM 操作（Save/Close/Calculate/Export）的超时秒数。"""
    return _env_timeout(_ENV_OP, OP_TIMEOUT_DEFAULT)


def open_timeout() -> float:
    """打开工作簿（Workbooks.Open）的超时秒数。"""
    return _env_timeout(_ENV_OPEN, OPEN_TIMEOUT_DEFAULT)


def macro_timeout() -> float:
    """一次宏执行（app.Run）的超时秒数。"""
    return _env_timeout(_ENV_MACRO, MACRO_TIMEOUT_DEFAULT)


def cleanup_timeout() -> float:
    """收尾探查（Workbooks.Count / Quit）的超时秒数。"""
    return _env_timeout(_ENV_CLEANUP, CLEANUP_TIMEOUT_DEFAULT)


def is_wedged() -> "ComCallTimeout | None":
    """当前线程是否已因 COM 超时进入 wedged 状态；是则返回那次超时对象。"""
    return getattr(_STATE, "wedged", None)


def reset_guard() -> None:
    """清除当前线程的 wedged 状态（run_core 入口调用）。

    ⚠ **只能在一次运行的开头调用**：运行途中清除会让后续 Save/Close 再次敲打
    一个已经无响应的 WPS，重新把线程挂死。
    """
    _STATE.wedged = None


def raise_if_wedged(operation: str) -> None:
    """若当前线程已 wedged，立即抛 ``ComCallTimeout``（不再触达 WPS）。"""
    previous = is_wedged()
    if previous is not None:
        raise ComCallTimeout(operation, previous.timeout, previous=previous)


def _mark_wedged(exc: ComCallTimeout) -> None:
    """记录当前线程的 wedged 状态（保留第一次超时，后续短路不覆盖它）。"""
    if getattr(_STATE, "wedged", None) is None:
        _STATE.wedged = exc


#: 超时后仍存活的工作线程（**进程级**）：线程退出前，新任务不得再驱动同一 WPS。
#: 为什么需要它（2026-12-25 审查）：wedged 是 `threading.local`，超时任务线程收尾后
#: 新任务用新线程（未 wedged）且旧任务已释放并发名额 ⇒ 旧 COM 调用仍卡在 WPS 里时，
#: 新任务可与它并发驱动同一 WPS/工作簿（数据损坏风险）。此登记不依赖 runtime/status。
_STUCK_LOCK = threading.Lock()
_STUCK_WORKERS: dict[int, tuple[threading.Thread, str]] = {}


def _register_stuck(thread: threading.Thread, operation: str) -> None:
    """登记一个超时后仍存活的工作线程（线程结束后由 :func:`stuck_workers` 自动清理）。"""
    with _STUCK_LOCK:
        _STUCK_WORKERS[id(thread)] = (thread, operation)


def stuck_workers() -> list[str]:
    """当前仍存活在超时 COM 调用里的工作线程操作名；已结束的条目顺手清理。

    ``has_stuck_worker()`` 为真 ⇒ 上一轮 WPS 调用仍未返回，此时新任务若继续触达同一
    WPS 会与之并发（真机数据损坏风险）；调用方应拒建任务并提示用户关闭/结束 WPS。
    """
    with _STUCK_LOCK:
        alive: list[str] = []
        for key, (th, op) in list(_STUCK_WORKERS.items()):
            if th.is_alive():
                alive.append(op)
            else:
                _STUCK_WORKERS.pop(key, None)
        return alive


def has_stuck_worker() -> bool:
    """是否存在超时后仍阻塞的工作线程（任何活条目 ⇒ True）。"""
    return bool(stuck_workers())
