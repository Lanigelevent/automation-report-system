"""stdout→磁盘+Tk 队列的日志重定向族；自 app_window.py 与 ui/widgets.py 抽离，2026-10-08，R3 第一步。"""

from __future__ import annotations

import contextlib
import datetime
import sys
import threading
from typing import Any

from monitor_tool.utils.log import _disk_log, log_prefix

# 日志时间戳格式：[[HH:MM:SS]] 行首前缀，界面文本框与磁盘日志同一份文本
_LOG_STAMP_FMT = "%H:%M:%S"


def _stamp_line(s: str) -> str:
    """给一行运行日志加 ``[HH:MM:SS] `` 前缀（界面与落盘共用，保证两份一致）。

    【P1 修法】utils/log.py 的 ``_disk_log`` 是**唯一落盘口**且按约定不改，
    本模块只能在"交给日志通道之前"把带时间戳的文本组织好。

    只在**行首**加一次：``print()`` 会把内容与换行分两次 ``write``，
    裸 ``"\\n"`` 是行结束符而非新行，加前缀会把时间戳甩到行尾成噪音。

    分隔头（``===== …``）不加前缀：它自带完整 ISO 日期时间，再叠一个
    ``[HH:MM:SS]`` 是重复噪音，且会挡住"这是一条分隔头"的视觉扫描。

    【2026-10-17 P0-1】在时间戳之后、正文之前插入 ``log_prefix()`` 的结构化字段
    （如 ``task=t-3 stage=append | ``）。无上下文时它返回空串 ⇒ 输出与改动前**逐字一致**，
    既有日志断言不受影响。分隔头同样不加字段（理由同上：它是视觉分隔，不是事件）。
    """
    if not isinstance(s, str) or not s or s.startswith(("\n", "=====")):
        return s
    return f"[{datetime.datetime.now().strftime(_LOG_STAMP_FMT)}] {log_prefix()}{s}"


class _Redirector:
    """stdout/stderr 重定向器：同时落盘（_disk_log）与投递 Tk 日志框事件。

    【2026-09-02 UAT】Python 3.14 tkinter 禁止工作线程触 Tk（after 直接抛
    RuntimeError），旧实现 text.after(0, ...) 全部静默失败 → 运行日志框
    全程空白。改为把日志行投递到**线程安全队列**，由主线程 _drain_ui_queue
    统一追加（落盘仍在 put 端立即完成，与 UI 解耦）。"""
    def __init__(self, ui_q: Any) -> None:
        """绑定 App 的 UI 事件队列（queue.Queue）。"""
        self.q = ui_q
    def write(self, s: str) -> None:
        """写入一行：先落盘日志，再投递到主线程队列追加到控件。"""
        # 落盘与 UI 解耦：无论控件是否可用都先写磁盘日志（便于后台批运行追溯）
        _disk_log(s)
        # 队列投递失败（主循环已退出/队列已关闭）不影响落盘那一半，且本模块**就是**
        # 日志通道 —— 此处再调 _disk_log 会自我递归，只能抑制。
        with contextlib.suppress(Exception):
            self.q.put(("log", s))
    def flush(self) -> None:
        """缓冲区刷新：本项目无缓冲，保持空实现以兼容 file 接口。"""


class _StampedRedirector(_Redirector):
    """给后台线程 ``print`` 的输出补时间戳后再落盘/投递（P1：日志可追溯）。

    基类 ``_Redirector`` 在 put 端直接 ``_disk_log(s)``，那些行（run_core 的
    全部进度输出都走这条路）因此永远没有时间信息。本子类只改"组织文本"，
    落盘口与队列协议不变，符合「不动 utils/log.py」的边界约束。

    【2026-09-06 遗留①收口】**线程过滤**：``sys.stdout`` 是进程级全局，
    看门狗解锁"读取"后 _work 线程若有 print 会混进本次运行的日志流，且还原
    时序与读取线程交叠会让 stdout 归属不确定。现绑定 owner_ident——
    只有运行线程的输出走"落盘+投递"，其它线程透传原始 stdout（当前实际
    无此输出——读取路径经队列回传——本过滤是结构性防护，防未来引入）。
    """

    def __init__(self, ui_q: Any, owner_ident: int | None = None,
                 orig: Any = None) -> None:
        super().__init__(ui_q)
        self.owner_ident = owner_ident
        # Any 标注：typeshed 把 sys.__stdout__ 标为可 None（sys.stdout 被替换时），
        # 而本类只在 Tk 运行期使用，运行时非 None；沿用 app_window 原实现语义。
        self._orig: Any = orig if orig is not None else sys.__stdout__

    def write(self, s: str) -> None:
        """按**线程归属**分流 stdout：运行线程落盘 + 投递界面，其它线程透传。

        分流的意义：worker 线程的输出属于本次运行的日志流，必须同时进日志文件与
        界面；而 Tk 主线程/其它线程的打印不应混进本次运行的日志（否则一次运行的
        日志里会掺进无关输出）。队列投递失败仅影响界面那一半，不影响已完成的落盘。
        """
        if self.owner_ident is not None and \
                threading.current_thread().ident != self.owner_ident:
            # 非运行线程：不属于本次运行的日志流，透传原始 stdout。
            # 原始 stdout 也可能已不可写（console=False 下为 None）；尽力而为即可。
            with contextlib.suppress(Exception):
                self._orig.write(s)
            return
        line = _stamp_line(s)
        _disk_log(line)
        # 同基类：落盘已完成，队列投递失败只影响界面那一半（此处即日志通道自身）。
        with contextlib.suppress(Exception):
            self.q.put(("log", line))
