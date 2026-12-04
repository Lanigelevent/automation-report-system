"""stdlib logging 映射层（R4 收口，2026-10-11）。

=====================================================================
为什么是这个形态（不是替换 182 处 print）
=====================================================================
R4 的注册评估（TODO §4.3 R4 行）结论：本项目 print + ``_disk_log`` + GUI 队列
三轨体系功能上等价 stdlib logging + custom handler（自带时间戳/脱敏/轮转/GUI
路由），**全量替换 182 处 print 的回归风险 > 收益**；预设的后续路径是
「若将来出现多进程 / 多 handler 需求，再做映射层」。本模块就是那个映射层——
它**不替换**任何既有 print 调用，而是让 stdlib ``logging`` 的记录**汇入**
既有磁盘日志设施（复用其时间戳之外的脱敏 + 轮转 + 失败留痕），达成：

  · 第三方库 / 未来新代码用 ``logging.getLogger(...).warning(...)`` 时，
    记录不会消失（默认 lastResort 只打 stderr，GUI 形态下 stderr 是 devnull）；
  · 多进程 / 多 handler 需求出现时，这里已有一个标准接缝可扩展；
  · 既有 print 三轨零改动、零回归面。

设计要点
--------
  · **只落盘、不上控制台**： attaching 本 Handler 后 stdlib 的 lastResort
    被 bypass；记录统一走 ``_disk_log``（含 ``sanitize_path`` 脱敏 + 轮转 +
    首次失败告警）。刻意**不**再向 stdout/stderr 转发——桌面形态下控制台
    噪声是 pyproject 全局豁免 BLE001/S110 时明确要避免的。
  · **幂等**：重复 install 只装一个 handler（按模块级哨兵判断），任意入口
    多次调用安全。
  · **可注入 writer**：生产默认 ``_disk_log``；测试可注入收集函数
    （与 RunHooks/_open_folder 同款 seam 纪律）。
  · **格式**：``LEVEL logger 名: 消息``，一行一条（``_disk_log`` 按追加写、
    不自动补换行，故消息末尾显式带 ``\\n``）。
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

__all__ = ["install_logging_bridge", "uninstall_logging_bridge", "is_installed"]

_LEVEL = logging.WARNING          # INFO 以下的库噪声不进磁盘日志（磁盘日志面向排障）
_bridge_lock = threading.Lock()
_handler: "_DiskLogHandler | None" = None


class _DiskLogHandler(logging.Handler):
    """把 stdlib logging 记录路由进 ``_disk_log``（或注入的 writer）的 Handler。"""

    def __init__(self, writer: Callable[[str], None], level: int) -> None:
        super().__init__(level=level)
        self._writer = writer
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            # _disk_log 追加写、不自动补换行；多行消息（含 traceback）原样保留
            self._writer(msg if msg.endswith("\n") else msg + "\n")
        except Exception:
            # 日志通道绝不反噬业务（与 _RunLogTee 同一口径）；logging 内部
            # 对 emit 异常本就只调 handleError 不抛，这里是双保险
            self.handleError(record)


def install_logging_bridge(writer: Callable[[str], None] | None = None,
                           level: int = _LEVEL) -> None:
    """把 stdlib logging 接到磁盘日志。幂等；线程安全。

    writer：None = 生产默认 ``monitor_tool.utils.log._disk_log``（惰性导入，
    避免导入期依赖顺序问题）；测试注入收集函数。
    """
    global _handler
    with _bridge_lock:
        if _handler is not None:
            return
        if writer is None:
            # ADR-3-lazy: 惰性导入 monitor_tool.utils.log——生产 writer 延迟到
            # install 时刻解析，避免导入期依赖顺序问题（与 core 惰性导入同纪律）
            from monitor_tool.utils.log import _disk_log
            writer = _disk_log
        h = _DiskLogHandler(writer, level)
        root = logging.getLogger()
        root.addHandler(h)
        if root.level > _LEVEL or root.level == 0:
            # 未显式配置过的根 logger（默认 WARNING）；保持 WARNING 水位即可放行
            root.setLevel(max(root.level, _LEVEL) if root.level else _LEVEL)
        _handler = h


def uninstall_logging_bridge() -> None:
    """移除桥（测试用；生产入口装上就不拆）。幂等。"""
    global _handler
    with _bridge_lock:
        if _handler is not None:
            logging.getLogger().removeHandler(_handler)
            _handler = None


def is_installed() -> bool:
    return _handler is not None
