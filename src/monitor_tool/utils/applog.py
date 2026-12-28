"""应用日志统一出口（C-1 全量收敛：桌面端 print 全部迁到 stdlib logging）。

为什么是「logger + 动态 stdout/stderr 处理器」而不是直接 StreamHandler
------------------------------------------------------------------------
本工具的 GUI / Web 两条交付链路各自**动态接管** ``sys.stdout``：

  · 桌面 Tk 运行线程：``utils/log_redirect.py::_StampedRedirector``（加
    ``[HH:MM:SS]`` 时间戳 → ``_disk_log`` + GUI 日志框队列）；
  · Web 任务线程：``web/backend/app/engine.py::_TeeRouter``（原 stdout +
    ``_disk_log`` + SSE 事件流）。

``logging.StreamHandler`` 在构造时**缓存 stream 对象**；若在这里缓存``sys.stdout``，
两套接管都会失效（日志框/SSE 看不到）。故本处理器在每次 ``emit`` 时取**当前**
``sys.stdout`` / ``sys.stderr``，输出的字节与迁移前的 ``print`` 完全一致
（``message + "\\n"``），既有重定向、捕获、脱敏与轮转链路零改动。

同时把 ``monitor_tool.app`` logger 的 ``propagate`` 设为 ``False``：既避开
``utils/logging_bridge.py`` 装到 root 上的磁盘处理器（否则同一条记录会落盘两次），
也保证第三方库经 root 的日志水位与路径不受本模块影响。
"""
from __future__ import annotations

import logging
import sys
import threading

__all__ = ["app_logger"]

_LOGGER_NAME = "monitor_tool.app"
_LEVEL = logging.INFO
_init_lock = threading.Lock()


class _CurrentStreamHandler(logging.Handler):
    """按记录目标（stdout/stderr）写入**当前**标准流，保持与 print 同字节输出。"""

    def __init__(self, level: int = logging.NOTSET) -> None:
        super().__init__(level=level)
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        """按记录目标写入当前 sys.stdout/stderr；异常由 logging 兜底，不反噬业务。"""
        try:
            stream = sys.stderr if getattr(record, "stream", "stdout") == "stderr" else sys.stdout
            if stream is None:
                return
            msg = self.format(record)
            # print 默认带换行；消息本身含换行时保留原样并再补 print 的那个换行
            stream.write(msg + "\n")
        except Exception:  # noqa: BLE001 - 日志通道绝不反噬业务
            self.handleError(record)


def _ensure_logger() -> logging.Logger:
    """幂等初始化 ``monitor_tool.app`` logger（线程安全，任意入口重复调用安全）。"""
    with _init_lock:
        lg = logging.getLogger(_LOGGER_NAME)
        if not any(isinstance(h, _CurrentStreamHandler) for h in lg.handlers):
            handler = _CurrentStreamHandler()
            lg.addHandler(handler)
        lg.setLevel(_LEVEL)
        lg.propagate = False
        return lg


app_logger = _ensure_logger()
