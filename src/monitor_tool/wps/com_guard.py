# -*- coding: utf-8 -*-
"""生产 COM 超时护栏（W0-3 / R-1）：WPS 不返回时，让任务**干净失败**而不是挂死。

为什么必须有
------------
WPS 在忙、显示模态框、或宏进入长循环时，COM 调用可能**永久不返回**。
测试侧 ``tests/_wps_quiesce.py::_guarded`` 早就用「子线程 + join 超时」解决了
自身挂死；生产侧此前只有 ``_safe_com_op`` 的「忙错误重试」，**没有任何调用级
超时** ⇒ 任务线程可以无限期卡在 ``app.Run`` / ``Save`` / ``Workbooks.Open``。

⚠ 不能照搬测试侧的实现
----------------------
COM 对象有**单元线程亲和性**。把主线程创建的 WPS 对象直接丢进子线程调用，
真机实测得到 ``RPC_E_WRONG_THREAD``（0x8001010E）：*“应用程序调用一个已为另一
线程整理的接口”*。因此本模块先把接口用
``CoMarshalInterThreadInterfaceInStream`` **封送**进子线程，再把结果封送回来
（真机已验证 app / Workbook 均可封送）。

语义
----
* 超时 ⇒ 放弃该调用、把**当前运行线程**标记为 wedged、抛 :class:`ComCallTimeout`；
* wedged 后**后续 COM 调用立即短路**（不再碰 WPS）⇒ run_core 的保存/关闭/退出
  不会再各自挂一遍，异常能带着可行动文案回到界面；
* 状态用 ``threading.local`` ⇒ 不同任务线程互不影响；
* 超时**只放弃、不杀进程**（数据安全：绝不误关用户自己打开的文档）。

调用面（谁接入了它）
--------------------
* ``wps_com._safe_com_op`` —— Save / Close / Calculate / Export 等；
* ``core.sheet_sync.run_macro_robust`` —— ``app.Run``；
* ``core.run_core.RunHooks.open_workbook`` —— ``Workbooks.Open``；
* ``core.run_session._wind_down`` —— Count / Quit（收尾自身也要防挂）。

⚠ 依赖方向（ADR-3 决策②）：本模块属 ``wps`` 层，**不得** import ``core.*``。
`CoInitialize` 的实现刻意与 ``core.com_support`` 保持同语义但不复用，避免
``wps → core`` 的反向依赖；``pythoncom`` / ``win32com`` 一律函数内延迟导入
（``# ADR-3-lazy``），保证无 WPS 的机器仍能启动后端。
"""
from __future__ import annotations

import contextlib
import os
import sys
import threading
from typing import Any, Callable

from monitor_tool.utils.log import _disk_log

# --------------------------------------------------------------------------- #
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

#: 封送不可用时的**一次性**告警（每进程只提示一次，避免刷屏）。
_WARN_LOCK = threading.Lock()
_WARNED = False

#: 降级告警的**附加出口**（按线程登记）—— 见 :func:`set_degrade_sink`。
#:
#: 【§369 · 路线图 S4 / 审查 F3】为什么需要它：``_disk_log`` 只写**盘**，
#: 而用户在界面看的是**任务事件流**（Web 侧由 ``engine._RunLogTee`` 抓 stdout 转 SSE，
#: 桌面侧是日志面板）。降级（没有超时保护）是"WPS 卡死就会挂住"的风险状态，
#: 只在日志文件里出现 = 用户看不见 ⇒ 风险不可见。
#: 只认"按线程登记"而不是一个全局回调：降级发生在**哪个任务线程**上，
#: 告警就该进**哪个任务**的事件流（并发任务不会串台）。
_DEGRADE_SINKS: dict[int, Any] = {}
_DEGRADE_LOCK = threading.Lock()


def set_degrade_sink(fn: Any, *, ident: int | None = None) -> None:
    """登记/注销**当前线程**的降级告警出口（``fn(message: str)``；``None`` = 注销）。

    ⚠ 出口抛异常绝不影响业务：降级本身已经是"退让"，不能因为"通知失败"再炸一次。
    """
    tid = threading.get_ident() if ident is None else ident
    with _DEGRADE_LOCK:
        if fn is None:
            _DEGRADE_SINKS.pop(tid, None)
        else:
            _DEGRADE_SINKS[tid] = fn


def apartment_label() -> str:
    """当前线程 COM 单元的**人话标签**（取不到 ⇒ ``UNKNOWN``，不猜）。

    与 ``_apartment_type()`` 一一对应（0=普通 STA / 1=MTA / 3=主 STA / 2=NA / 其它=UNKNOWN）。
    """
    apt = _apartment_type()
    return {
        _APTTYPE_STA: "STA",
        _APTTYPE_MTA: "MTA",
        _APTTYPE_MAIN_STA: "MAIN-STA",
        2: "NA",
    }.get(apt, "UNKNOWN") if apt is not None else "UNKNOWN"


def _warn_degraded(reason: str) -> None:
    """护栏降级时的响亮留痕（只提示一次；绝不静默）。"""
    global _WARNED
    with _WARN_LOCK:
        if _WARNED:
            return
        _WARNED = True
    message = ("[COM 护栏] 无法建立跨线程封送（%s）⇒ 本次运行退回**无超时**调用。"
               "这是降级状态：若 WPS 卡死，程序仍可能挂起。" % reason)
    # 【W0-3 收口】走唯一落盘口（exe 里 stdout 为 None，裸 print 是「假观测」）。
    # 一次性路径 ⇒ 直接 _disk_log，无需限频。
    _disk_log(message + "\n")
    # 【§369 · S4】再往**任务事件流**送一份（有登记才送；见 `_DEGRADE_SINKS` 的说明）。
    with _DEGRADE_LOCK:
        sink = _DEGRADE_SINKS.get(threading.get_ident())
    if sink is not None:
        with contextlib.suppress(Exception):   # 通知失败不得影响业务
            sink(message)


def _env_timeout(name: str, default: float) -> float:
    """读取单次调用超时；缺失/非法/≤0 一律回默认（0 不能当成“永不超时”）。"""
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default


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


def guard_call(fn: Callable[[], Any], *, timeout: float,
               operation: str) -> Any:
    """在**子线程**里执行 ``fn``，最多等 ``timeout`` 秒。

    与测试侧 ``_guarded`` 的关键差异：
      * 超时**抛** :class:`ComCallTimeout`（测试侧返回哨兵）——生产链需要异常
        来中止本轮，而不是继续用坏连接；
      * 超时同时把当前线程标记为 wedged；
      * ``fn`` 的异常原样重抛（含 traceback）。

    ⚠ 本函数不做 COM 封送：仅用于**不碰 COM** 的可调用对象，或作为
    :func:`guard_com_call` 的内层执行器。真实 COM 对象请用 ``guard_com_call``。
    """
    raise_if_wedged(operation)
    box: dict[str, Any] = {}

    def _worker() -> None:
        try:
            box["value"] = fn()
        except BaseException:  # noqa: BLE001 - 原样带回调用线程
            box["exc_info"] = sys.exc_info()

    th = threading.Thread(target=_worker, name="com-guard", daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        exc = ComCallTimeout(operation, timeout)
        _mark_wedged(exc)
        _register_stuck(th, operation)
        # 【W0-3 收口】走唯一落盘口：exe 里 stdout 不可见，裸 print 等于没留痕。
        _disk_log("[COM 超时] %s 在 %.1f 秒内未返回 ⇒ 放弃本次调用，本轮后续 COM 操作将跳过。\n"
                  % (operation, timeout))
        # 【§375 · M1-a 路径1】超时后按 flag 清场 WPS 进程树。job_tree 自带 flag 闸
        # （WPS_JOB_KILL_ENABLED≠1 时是 no-op）⇒ 默认行为逐字不变；kill 失败也绝不
        # 影响原本要抛的 ComCallTimeout（清场是尽力而为，不是调用成败的一部分）。
        # lazy import：job_tree 依赖 win32，非 Windows/测试桩上 import 失败要能降级。
        try:
            # ADR-3-lazy: job_tree 依赖 win32，仅超时清场路径需要；模块加载期导入会让非 Windows/测试桩崩。
            from .job_tree import kill_wps_tree  # noqa: PLC0415

            did, why = kill_wps_tree(on_kill=_disk_log)
            _disk_log("[COM 超时清场] %s\n" % why)
        except Exception as exc_kill:  # noqa: BLE001 - 清场失败不影响原异常
            _disk_log("[COM 超时清场] 未执行：%r\n" % exc_kill)
        raise exc
    info = box.get("exc_info")
    if info is not None:
        raise info[1].with_traceback(info[2])
    return box.get("value")


class ComRef:
    """跨线程封送回来的 COM 接口（持有 marshal stream）。

    必须在本线程用 :func:`unwrap` 解包；解包后对象归本线程的 COM 单元所有。
    """

    __slots__ = ("_stream", "_consumed")

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._consumed = False

    def take(self) -> Any:
        """取走 stream（只能取一次）；调用方负责 ``CoGetInterfaceAndReleaseStream``。"""
        if self._consumed:
            raise RuntimeError("ComRef 已被解包，不能重复使用")
        self._consumed = True
        stream, self._stream = self._stream, None
        return stream

    def release(self) -> None:
        """未解包就丢弃时，释放封送数据（避免 marshal stream 泄漏）。"""
        if self._consumed or self._stream is None:
            return
        stream, self._stream = self._stream, None
        self._consumed = True
        py = _pythoncom()
        if py is not None:
            with contextlib.suppress(Exception):
                py.CoReleaseMarshalData(stream)

    def __del__(self) -> None:  # pragma: no cover - 解释器收尾路径
        with contextlib.suppress(Exception):
            self.release()


def _pythoncom() -> Any:
    """延迟导入 pythoncom（重依赖）；不可用返回 None（降级为无超时调用）。"""
    try:
        # ADR-3-lazy: 重依赖（pywin32），无 WPS 的机器不加载
        import pythoncom  # noqa: PLC0415
        return pythoncom
    except Exception:  # noqa: BLE001 - 无 COM 环境是允许的
        return None


def _win32_dynamic() -> Any:
    """延迟导入 win32com.client.dynamic（用于把封送结果包装回 Dispatch）。"""
    try:
        # ADR-3-lazy: 重依赖（pywin32），无 WPS 的机器不加载
        import win32com.client.dynamic  # noqa: PLC0415
        return win32com.client.dynamic
    except Exception:  # noqa: BLE001 - 无 COM 环境是允许的
        return None


#: ``APTTYPE``（objbase.h）：只有**普通 STA** 能安全使用本模块的线程封送。
_APTTYPE_STA = 0
_APTTYPE_MTA = 1
_APTTYPE_MAIN_STA = 3


def _apartment_type() -> int | None:
    """当前线程的 COM 单元类型（取不到返回 ``None``）。

    **为什么只允许普通 STA（APTTYPE_STA=0）**（2026-10-30 真机实测，两小时代价）：

    * 生产任务线程（``com_initialized()`` 里创建 WPS 对象）是普通 STA ⇒
      封送出去、解回来、继续用，整条链正常；
    * 进程**主 STA**（pythoncom 导入时自动初始化的主线程）⇒ 对象**封送出去**没问题，
      但 **解回主 STA** 得到的是坏代理：``Workbook.Name`` 抛
      ``AttributeError('<unknown>.Name')``，紧接着**整个 WPS 连接断开**
      （``com_error(-2147220995, '对象没有连接到服务器')``）⇒ 比不设超时更糟；
    * MTA / NA 同理不可用（``CoMarshalInterThreadInterfaceInStream`` 不支持 MTA）。

    ⇒ 非普通 STA 一律**降级为同线程直调**（= 接入护栏前的行为）。宁可没有超时，
    也不能把用户正开着的 WPS 连接弄坏。
    """
    try:
        # ADR-3-lazy: ctypes 只在真 COM 路径用（判定单元类型），不拖累导入期
        import ctypes  # noqa: PLC0415
        apt = ctypes.c_int()
        qual = ctypes.c_int()
        hr = ctypes.windll.ole32.CoGetApartmentType(
            ctypes.byref(apt), ctypes.byref(qual))
        if hr != 0:
            return None
        return int(apt.value)
    except Exception:  # noqa: BLE001 - 非 Windows / 取不到 ⇒ 由调用方按“不可用”处理
        return None


@contextlib.contextmanager
def _com_initialized(py: Any):
    """当前线程进入 COM 单元（可嵌套）；退出时成对释放。

    刻意不复用 ``core.com_support.com_initialized``：ADR-3 决策② 只允许
    ``wps_com → core.template_recog`` 一处反向引用。语义保持一致：
    CoInitialize 失败视为「已就绪」并继续（pythoncom 的引用计数语义）。
    """
    inited = False
    with contextlib.suppress(Exception):
        py.CoInitialize()
        inited = True
    try:
        yield
    finally:
        if inited:
            with contextlib.suppress(Exception):
                py.CoUninitialize()


def _is_com_object(obj: Any) -> bool:
    """是否为 pywin32 的 COM 包装对象（有 ``_oleobj_`` 即视为可封送）。"""
    if obj is None:
        return False
    try:
        return getattr(obj, "_oleobj_", None) is not None
    except Exception:  # noqa: BLE001 - 个别代理的属性访问会抛，按非 COM 处理
        return False


def is_com_object(obj: Any) -> bool:
    """公开判据：对象能否走封送护栏（假对象/None 返回 False，走直接调用）。"""
    return _is_com_object(obj)


def _marshal_out(py: Any, obj: Any) -> Any:
    """把 COM 接口封送成可跨线程的 stream（必须在**持有该对象的线程**调用）。"""
    return py.CoMarshalInterThreadInterfaceInStream(
        py.IID_IDispatch, getattr(obj, "_oleobj_"))


def _marshal_in(py: Any, stream: Any) -> Any:
    """在目标线程解出封送 stream（只能消费一次）。"""
    return py.CoGetInterfaceAndReleaseStream(stream, py.IID_IDispatch)


def _wrap_dispatch(dynamic: Any, unk: Any) -> Any:
    """把裸 IDispatch 包回 late-binding Dispatch（与项目其它 COM 入口同口径）。"""
    return dynamic.Dispatch(unk)


def unwrap(value: Any) -> Any:
    """若 ``value`` 是 :class:`ComRef`，在本线程解包为 COM 对象；否则原样返回。"""
    if not isinstance(value, ComRef):
        return value
    py = _pythoncom()
    dynamic = _win32_dynamic()
    if py is None or dynamic is None:
        raise RuntimeError("无法解包 COM 引用：pywin32 不可用")
    stream = value.take()
    with _com_initialized(py):
        unk = _marshal_in(py, stream)
    return _wrap_dispatch(dynamic, unk)


def _resolve(root: Any, path: tuple[str, ...]) -> Any:
    """沿属性路径取值（如 ``("Workbooks", "Count")``）。"""
    obj = root
    for name in path:
        obj = getattr(obj, name)
    return obj


def _describe(target: Any, path: tuple[str, ...], verb: str) -> str:
    """构造留痕用的操作名；动态代理取不到类名时退为“COM 对象”。"""
    tail = ".".join(path) if path else "?"
    try:
        cls = type(target).__name__
    except Exception:  # noqa: BLE001
        cls = "COM"
    return "%s %s.%s" % (verb, cls, tail)


def _direct_apply(target: Any, path: tuple[str, ...], args: tuple,
                  kwargs: dict, mode: str) -> Any:
    """降级路径：在当前线程直接执行（与接入护栏前的行为逐字一致）。"""
    if mode == "set":
        parent = _resolve(target, path[:-1])
        setattr(parent, path[-1], args[0])
        return None
    if mode == "get":
        return _resolve(target, path)
    parent = _resolve(target, path[:-1])
    fn = getattr(parent, path[-1])
    return fn(*args, **kwargs)


def _guard_com(target: Any, path: tuple[str, ...], args: tuple, kwargs: dict,
               *, timeout: float | None, operation: str | None, mode: str) -> Any:
    """护栏主实现：封送 → 子线程调用 → 超时/结果处理；不可封送时响亮降级。"""
    op = operation or _describe(target, path,
                                "设置" if mode == "set" else
                                "读取" if mode == "get" else "调用")
    raise_if_wedged(op)
    path = tuple(path)
    if not path:
        raise ValueError("COM 护栏的 path 不能为空")
    if not _is_com_object(target):
        # 假对象/非 COM 对象：没有跨单元问题，直接执行即可（单测依赖此路径）。
        return _direct_apply(target, path, args, kwargs, mode)
    py = _pythoncom()
    dynamic = _win32_dynamic()
    if py is None or dynamic is None:
        _warn_degraded("pywin32 不可用")
        return _direct_apply(target, path, args, kwargs, mode)
    # 【W0-3 真机修复 · 2026-10-30】封送只在**普通 STA** 上成立（理由见
    # `_apartment_type` 的 docstring：主 STA 会把解回来的代理弄坏，并拖垮整个
    # WPS 连接）。其余单元类型一律退回同线程直调 —— 没有超时，但不会更糟。
    apt = _apartment_type()
    if apt != _APTTYPE_STA:
        _warn_degraded(
            "当前线程的 COM 单元不是普通 STA（apartment=%r，0=STA/1=MTA/3=主STA）"
            "—— 主 STA 解回封送对象会得到坏代理并断开 WPS 连接" % (apt,))
        return _direct_apply(target, path, args, kwargs, mode)
    try:
        stream = _marshal_out(py, target)
    except Exception as exc:  # noqa: BLE001 - 封送失败不得让整条业务链不可用
        _warn_degraded("封送 %s 失败：%r" % (op, exc))
        return _direct_apply(target, path, args, kwargs, mode)

    def _work() -> Any:
        """封送线程体：在独立 STA 里解回代理、执行调用并原样带回结果/异常。"""
        result: Any = None
        with _com_initialized(py):
            root: Any = None
            parent: Any = None
            fn: Any = None
            value: Any = None
            try:
                # 【W0-3 真机修复 · 2026-10-30】`CoGetInterfaceAndReleaseStream` 解出的
                # 是**裸 PyIDispatch**（没有任何 late-binding 属性）⇒ 必须包回
                # `win32com.client.dynamic` 的 Dispatch 才能 `obj.Workbooks` / 属性赋值。
                # ❌ 首版漏了这一步 ⇒ 真机第一动作即 `'PyIDispatch' object has no
                # attribute 'Workbooks'`（假对象走 `_direct_apply`，永远测不出来）。
                root = _wrap_dispatch(dynamic, _marshal_in(py, stream))
                if mode == "set":
                    parent = _resolve(root, path[:-1])
                    setattr(parent, path[-1], args[0])
                else:
                    if mode == "get":
                        value = _resolve(root, path)
                    else:
                        parent = _resolve(root, path[:-1])
                        fn = getattr(parent, path[-1])
                        value = fn(*args, **kwargs)
                    if _is_com_object(value):
                        # 返回值是 COM 对象（如 Workbooks.Open 的 Workbook）
                        # ⇒ 封送回调用线程
                        result = ComRef(_marshal_out(py, value))
                    else:
                        result = value
            finally:
                # 【W0-3 真机修复 · 2026-10-30】**必须在 CoUninitialize 之前**放掉
                # worker 侧的 COM 包装（本 finally 位于 with 内部）。反例（真机实测）：
                # 晚于 CoUninitialize 的隐式释放会把封送引用计数弄坏 ⇒ 主线程
                # `unwrap` 出来的 Workbook 变成 `<unknown>.Name`，随后**整个 WPS
                # 连接断开**（`对象没有连接到服务器`）。
                root = parent = fn = value = None
        return result

    return guard_call(_work, timeout=timeout if timeout is not None else op_timeout(),
                      operation=op)


def guard_com_get(target: Any, path: tuple[str, ...], *,
                  timeout: float | None = None,
                  operation: str | None = None) -> Any:
    """读取 COM 属性/路径（如 ``("Workbooks", "Count")``）。

    返回值是 COM 对象时返回 :class:`ComRef`，调用方须用 :func:`unwrap` 解包。
    """
    return _guard_com(target, path, (), {}, timeout=timeout,
                      operation=operation, mode="get")


def guard_com_call(target: Any, path: tuple[str, ...], *args,
                   timeout: float | None = None,
                   operation: str | None = None, **kwargs) -> Any:
    """调用 COM 方法（如 ``app.Run`` / ``wb.Save`` / ``app.Workbooks.Open``）。

    返回值是 COM 对象时返回 :class:`ComRef`，调用方须用 :func:`unwrap` 解包。
    超时抛 :class:`ComCallTimeout`，且会让当前线程的后续 COM 调用立即短路。
    """
    return _guard_com(target, path, args, kwargs, timeout=timeout,
                      operation=operation, mode="call")


def guard_com_set(target: Any, path: tuple[str, ...], value: Any, *,
                  timeout: float | None = None,
                  operation: str | None = None) -> None:
    """设置 COM 属性（如 ``app.Calculation = 1``）。"""
    _guard_com(target, path, (value,), {}, timeout=timeout,
               operation=operation, mode="set")
