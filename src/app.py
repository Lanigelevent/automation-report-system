"""监测数据自动添加工具 · 程序入口与顶层崩溃兜底。"""
import contextlib
import datetime
import sys
import tkinter as tk
from pathlib import Path

from monitor_tool.app_window import App

# 唯一落盘口。窗口化 exe 无控制台，print 到 sys.stdout(=None) 是**静默空转**，
# 故崩溃路径上的「留痕」必须走 _disk_log，不能靠 print。
from monitor_tool.utils.log import _disk_log

# R4 映射层（2026-10-11）：stdlib logging（含第三方库告警）汇入既有磁盘日志；
# 幂等，且不改动既有 print 三轨。详见 utils/logging_bridge.py。
from monitor_tool.utils.logging_bridge import install_logging_bridge
from monitor_tool.utils.paths import _safe_exe_dir

install_logging_bridge()

CRASH_LOG_NAME = "监测数据自动添加工具_崩溃日志.txt"


def _enable_dpi_awareness():
    """让 Tk 在本机 DPI 下原生渲染，而非由 Windows 位图拉伸（根治 125%/150% 缩放与
    2K/4K 下整体模糊、控件发虚）。

    必须在创建 tk.Tk() 之前调用。优先 Per-Monitor v2（多屏不同缩放也清晰），
    降级到进程级 DPI_AWARE，再降级到忽略（绝不因失败中断启动）。
    说明：此前注释称“交由 Windows 系统 DPI 自动处理”，但 Tk 并不会主动声明进程
    DPI 感知；不声明时 Windows 对进程按 DPI 不感知处理 → 整个窗口被 GDI 位图拉伸，
    正是高缩放/高分辨率下“模糊”的根因。声明后由 Tk 按真实 DPI 矢量渲染，文字与
    1px 描边均锐利。"""
    # DPI 声明是**纯优化**，三级降级（PMv2 → 进程级 → 放弃）已由 docstring 明确
    # 接受「最差=系统位图拉伸」，不构成「用户以为成功」的假象；故整段抑制，
    # 连 ctypes 都取不到也只能降级，绝不能因此中断启动。
    with contextlib.suppress(Exception):
        import ctypes
        # Windows 8.1+：Per-Monitor v2（推荐，多显示器不同缩放比各自清晰）
        with contextlib.suppress(Exception):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        # Windows Vista+：进程级 DPI 感知（整进程统一缩放）
        with contextlib.suppress(Exception):
            ctypes.windll.user32.SetProcessDPIAware()


def _sanitize(text):
    """崩溃堆栈落盘前脱敏（用户主目录段 → ~）。

    【2026-09-05 SEC-04】崩溃日志是全项目**唯一被明确要求用户回传**的文件，
    而 traceback 里必然带 `C:\\Users\\<用户名>\\...` 的源码绝对路径。
    原实现直接 `print_exc(file=_f)` 绕过了 utils.log 的 sanitize_path，
    等于把机主账号名写进对外文件。此处统一走同一脱敏函数。
    """
    try:
        from monitor_tool.utils.log import sanitize_path
        return sanitize_path(text)
    except Exception:
        return text       # 脱敏失败也要留住堆栈（排障价值 > 脱敏），不因脱敏吞掉日志


def _write_crash(where, text):
    """把异常写进崩溃日志文件，返回文件路径；失败返回 None。"""
    crash = Path(_safe_exe_dir()) / CRASH_LOG_NAME  # mimosa-ignore path-traversal 目录由 _safe_exe_dir（exe 旁/回退数据根）派生，文件名是模块常量
    try:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with crash.open("w", encoding="utf-8") as f:
            f.write("程序启动/运行失败，请将本文件内容反馈给开发者：\n\n")
            f.write(f"发生时间：{stamp}\n")
            f.write(f"发生位置：{where}\n")
            f.write("-" * 60 + "\n")
            f.write(_sanitize(text))
        return str(crash)
    except Exception:
        return None


def _fatal_crash_guard(where="启动/运行", exc_info=None):
    """窗口化 exe 无控制台：任何未捕获异常都先落盘堆栈，再尽力弹窗，避免“静默消失”。

    ``exc_info`` 为 (type, value, traceback) 三元组；省略时取当前正在处理的异常。
    """
    import traceback as _tb
    if exc_info is None:
        exc_info = sys.exc_info()
    exc_type, exc, tb = exc_info
    if exc_type is None:
        return None
    if issubclass(exc_type, KeyboardInterrupt):
        return None                       # 用户主动中断不算崩溃
    text = "".join(_tb.format_exception(exc_type, exc, tb))
    crash = _write_crash(where, text)
    try:
        from tkinter import messagebox as _mb
        _mb.showerror(
            "程序错误",
            "发生未预期的错误，已记录到崩溃日志：\n%s\n\n请将该文件反馈给开发者。"
            % (crash or "（崩溃日志写入失败）"),
        )
    except Exception as e:
        # 【2026-10-16 S110 · A 类】弹窗失败 = 用户什么都看不到，正是本函数 docstring
        # 要消灭的「静默消失」；崩溃日志虽已落盘，但用户不知道它在哪。无控制台形态下
        # print 不可达，故必须走 _disk_log，否则这层兜底自己就成了静默。
        _disk_log(f"! [崩溃] 错误弹窗失败（用户未看到任何提示，崩溃日志：{crash}）："
                  f"{type(e).__name__} -> {e}\n")
    return crash


def _install_crash_hooks(root):
    """给「Tk 回调 / 主线程 / 工作线程」三处装异常兜底。

    【2026-09-05 F-01 根治】窗口化 exe 无控制台且 ``sys.stderr`` 为 ``None``：
      · Tk 回调（18 个按钮命令）抛异常 → 走 Tk 默认的 ``report_callback_exception``，
        只往 stderr 打印 —— 无控制台时**零痕迹**，用户看到的是「点了没反应」；
      · 工作线程异常 → 默认只打印，完全不影响主线程，用户毫无感知；
      · mainloop 内异常**不会**传播到 ``__main__`` 的 try/except —— 实测原注释
        声称「覆盖 mainloop 内未捕获异常」并不成立，崩溃日志从未生成过。
    故在此统一装三个钩子：落盘（脱敏）+ 弹窗，任何一处异常都不再静默。
    """
    def _tk_callback(exc, val, tb):
        _fatal_crash_guard("Tk 回调（界面操作）", (type(val), val, tb))
    root.report_callback_exception = _tk_callback

    def _sys_hook(exc_type, exc, tb):
        _fatal_crash_guard("主线程未捕获异常", (exc_type, exc, tb))
    sys.excepthook = _sys_hook

    try:
        import threading
        def _thread_hook(args):
            _fatal_crash_guard(
                "工作线程 {}".format(getattr(getattr(args, "thread", None), "name", "?")),
                (args.exc_type, args.exc_value, args.exc_traceback))
        threading.excepthook = _thread_hook
    except Exception as e:
        # 【2026-10-16 S110 · A 类】装不上 threading.excepthook ⇒ 工作线程异常退回
        # 默认处理器，而默认处理器只往 stderr 打印；exe 形态 stderr 是 devnull ⇒
        # 工作线程崩溃**彻底零痕迹**，用户看到的只是「跑着跑着不动了」。
        # 这正是本函数存在的理由（F-01：静默是最难归因的一类），装不上必须留痕。
        _disk_log(f"! [崩溃] 工作线程异常钩子安装失败（工作线程崩溃将无任何留痕）："
                  f"{type(e).__name__} -> {e}\n")


if __name__ == "__main__":
    try:
        # 2026-10-17 P0-1：faulthandler 必须在**最前面**开 —— 段错误/栈溢出属于
        # Python 无法 try/except 的信号，晚开一步就可能漏掉启动期的崩溃。
        # 放到 try 内的第一句：即使它自己失败（只读盘/权限），也不能挡住启动。
        from monitor_tool.utils.log import enable_crash_dump
        enable_crash_dump("Tk 源码模式启动")
        _enable_dpi_awareness()   # 必须在 tk.Tk() 之前：声明进程 DPI 感知，避免整体模糊
        root = tk.Tk()
        _install_crash_hooks(root)
        app = App(root)
        root.mainloop()
    except Exception:
        # 顶层兜底：App.__init__ 失败或 mainloop 内未捕获异常，窗口化 exe 不再静默崩溃。
        # root 可能尚未创建或已销毁 —— 销毁失败纯属收尾噪音，且紧随其后的
        # _fatal_crash_guard 已把崩溃落盘并弹窗，抑制即可。
        with contextlib.suppress(Exception):
            root.destroy()
        _fatal_crash_guard("启动/主循环")
        # 不向 sys.excepthook 再抛一次（已装自定义钩子，避免重复落盘/重复弹窗）
        sys.exit(1)
