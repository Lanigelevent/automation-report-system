"""数据目录实例锁（2026-09-25 审查 🔴#3）。

两个服务进程指向同一数据目录时，各自内存里都有一份 store 快照：任何一次写盘都会
用**自己的旧快照整盘覆盖**磁盘（实测：A 实例新增的批次在 B 实例改了个主题后从磁盘
消失）。exe 有单实例互斥体（闸门已验），但源码直跑 / 多端口没有任何互斥 ——
本模块用数据目录下的锁文件补齐：

  · :func:`acquire` —— 锁文件存在且其 PID 仍存活**或无法判定**（权限不足等）→ 抛
    RuntimeError（带处置指引）；PID **明确已死**或内容不可读（超宽限期）→ 视为陈旧锁，
    接管并重写。⚠ "无法判定"必须落在拒绝侧（fail-closed），见 :func:`_pid_state`。
  · :func:`release` —— 删除锁文件（仅当归属本进程；正常退出路径调用）。

⚠ PID 存活检测用 ctypes ``OpenProcess``：**不能用 ``os.kill(pid, 0)``** —— Windows
上那是真的终止进程（CPython 按 TerminateProcess 实现），是著名陷阱。
非 Windows 平台 ``ctypes.windll`` 不存在 → 按陈旧锁处理（本工具仅面向 Windows）。
"""
from __future__ import annotations

import ctypes
import os
import time
from pathlib import Path

__all__ = ["acquire", "release"]

LOCK_NAME = ".instance.lock"


def _load_kernel32():
    """加载 kernel32 并返回 ``(kernel32, get_last_error, set_last_error)``；非 Windows 返回 ``None``。

    ⚠ 必须用 ``ctypes.WinDLL("kernel32", use_last_error=True)`` + ``ctypes.get_last_error()``：
    ``ctypes.windll`` 不保存线程局部错误码，Python/ctypes 自身的调用可能把它覆盖 ⇒
    ``ERROR_ACCESS_DENIED`` 可能被读成别的值（例如 87 = PID 不存在）⇒ 误判陈旧锁 ⇒ 双开。
    与 ``web/desktop_shell.py`` 单实例互斥体的修复同款（该处注释已写明这是典型误用）。

    句柄/退出码的 restype/argtypes 显式声明：``restype`` 默认 32 位 ``c_int``，在 64 位
    Windows 上会把 HANDLE 截断（同 ``desktop_shell.py`` 的说明）。
    """
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except AttributeError:
        return None                                   # 非 Windows：维持原语义
    for name, argt, rest in (
        ("OpenProcess", [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong], ctypes.c_void_p),
        ("GetExitCodeProcess", [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)], ctypes.c_bool),
        ("CloseHandle", [ctypes.c_void_p], ctypes.c_bool),
    ):
        try:
            fn = getattr(k32, name)
            fn.argtypes = argt
            fn.restype = rest
        except (AttributeError, TypeError):
            pass
    return k32, ctypes.get_last_error, ctypes.set_last_error


def _pid_state(pid: int) -> str:
    """判定 PID 状态，返回 ``"alive"`` / ``"dead"`` / ``"unknown"``。

    【2026-10-17 fail-open 修复】原实现把「``OpenProcess`` 拿不到句柄」与
    「``GetExitCodeProcess`` 失败」**一律 return False**，于是这两种"查不出来"的情形
    被下游 ``_holder_pid`` 当成**陈旧锁**并 ``_take_over`` 接管。

    真实风险：持锁进程若以**更高完整性级别**运行（例如用户先以管理员启动一个实例，
    再用普通权限启动第二个），非提权进程的 ``OpenProcess`` 会被拒绝 ⇒ 误判陈旧
    ⇒ 两个持有者 ⇒ 各自用旧快照整盘覆盖 ⇒ **静默丢记录**（本模块存在的理由本身）。

    故必须区分三态，并让"查不出来"走 fail-closed：
      · ``ERROR_INVALID_PARAMETER``(87) = 该 PID 不存在 ⇒ 明确已死，允许接管；
      · 其余失败（尤其 ``ERROR_ACCESS_DENIED``(5)）= 存在但无权查询 ⇒ **unknown**；
      · ``GetExitCodeProcess`` 失败同理 ⇒ **unknown**。

    ⚠ 非 Windows 仍按原语义返回 ``"dead"``：本工具仅面向 Windows，若在非 Windows 上
    返回 unknown，``acquire`` 会变成永久拒绝，等于把"不支持该平台"伪装成"有人占着锁"。
    """
    if not isinstance(pid, int) or pid <= 0:
        return "dead"
    loaded = _load_kernel32()
    if loaded is None:
        return "dead"                             # 非 Windows：维持原语义
    kernel32, get_last_error, set_last_error = loaded
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    try:
        set_last_error(0)                         # 清掉上一次调用的残留错误码
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            # ERROR_INVALID_PARAMETER(87)：pid 不存在。其余一律不敢判死。
            return "dead" if get_last_error() == 87 else "unknown"
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return "unknown"
            return "alive" if exit_code.value == STILL_ACTIVE else "dead"
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return "unknown"                          # 探测本身抛错 ⇒ 不敢判死


def _pid_alive(pid: int) -> bool:
    """``True`` = 存活**或无法判定**（fail-closed）；``False`` = 明确已死。

    名字沿用历史；语义已从"存活"收紧为"不得视为陈旧"——调用方（``_holder_pid``）
    用它决定是否接管锁，因此"查不出来"必须落在拒绝侧。
    """
    return _pid_state(pid) != "dead"


def _lock_path(data_dir) -> Path:
    return Path(data_dir) / LOCK_NAME


def acquire(data_dir) -> None:
    """占用数据目录。被存活实例占用时抛 RuntimeError（run.py/desktop_shell 捕获后
    打印指引并退出，绝不能带病双开）。

    【P0 修复 2026-10-11】改为 **O_CREAT|O_EXCL 原子占位**。
    原实现是「先 ``exists()`` 判断、再 ``write_text()`` 写入」的 check-then-write：
    两个进程同时启动时都可能看到"无锁"→ 都写入 → 都继续，全过程无任何互斥。
    后果不是报错而是**静默丢记录**（B 实例的写盘用旧快照整盘覆盖 A 的数据），
    且与"首启零业务数据"在用户视角完全不可区分。

    原子占位后竞争方直接拿到 ``FileExistsError``，无需"看再写"。
    陈旧锁（持锁进程已死）仍按原口径接管，但接管本身也要原子（见 _take_over）。
    """
    lock = _lock_path(data_dir)
    try:
        # ① 原子占位：O_EXCL 保证"文件不存在时才创建"，由 OS 保证互斥
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        pass                                    # → 落到 ② 判定陈旧/存活
    else:
        # ⚠【修复】原实现「``with os.fdopen(...)`` + ``except: unlink``」在
        # Windows 上**清不掉**：``os.fdopen`` 失败时句柄仍归我们，而带着打开的句柄删文件
        # 是 sharing violation（实测 ``PermissionError`` / winerror 32）⇒ 下面那个
        # ``except OSError: pass`` 把它静默吞掉 ⇒ 盘上照样留下「O_EXCL 已建、内容为空」
        # 的活锁 —— 恰好是该分支注释声明要防的东西（空锁 10s 内拒绝后来者、超期后被当
        # 陈旧接管，两种结果都不是"没人持锁"）。
        # ⇒ 必须先关句柄再删。**只在 fdopen 未成功时关**：fdopen 成功后所有权已交给
        #   文件对象（``with`` 负责关），这里重复 ``os.close`` 会关掉**同号的别人**的 fd。
        attached = False
        try:
            fh = os.fdopen(fd, "w", encoding="utf-8")
            attached = True
            with fh:
                fh.write(str(os.getpid()))
        except BaseException:
            if not attached:
                try:
                    os.close(fd)
                except OSError:
                    pass
            # 写 PID 失败也要把锁清掉，否则留下一个内容为空的"活锁"
            try:
                lock.unlink()
            except OSError:
                pass
            raise
        return

    # ② 锁已存在：判存活
    if _holder_pid(lock) is not None:
        raise RuntimeError(_occupied_msg(_holder_pid(lock)))
    # 陈旧锁（进程已死 / 内容损坏）：原子接管
    _take_over(lock)


def _holder_pid(lock: Path) -> int | None:
    """读锁文件里的 PID；若其进程存活则返回该 PID，否则 None（陈旧/不可读）。

    ⚠ **空文件或内容不可解析 ≠ 陈旧**。``acquire`` 里 ``O_EXCL`` 占位与写入 PID
    是两步、非原子，存在「文件已建、PID 还没落盘」的窗口。若把这段窗口里的空文件
    判成陈旧并接管，就会有两个持有者 —— 恰好是本模块要防的事故。故空/不可解析
    内容按 mtime 判定：仍在 ``_CREATING_GRACE_S`` 内 ⇒ 视为"正在占位"，
    fail-closed 拒绝；超过才当陈旧。
    """
    try:
        raw = lock.read_text(encoding="utf-8").strip()
    except OSError:
        return None                                   # 文件已被移走 → 交给上层重试
    try:
        pid = int(raw)
    except ValueError:
        try:
            age = time.time() - lock.stat().st_mtime
        except OSError:
            return None
        if age < _CREATING_GRACE_S:
            raise _Creating(
                f"锁文件刚被创建（{age:.2f}s 前），可能正在写入 PID")
        return None
    return pid if _pid_alive(pid) else None


_CREATING_GRACE_S = 10.0


class _Creating(RuntimeError):
    """锁正处于「已占位、PID 未落盘」的窗口内 → fail-closed，不得接管。"""


def _occupied_msg(pid: int | None) -> str:
    who = f"（PID {pid}）" if pid else ""
    return (f"数据目录已被另一个实例占用{who}——两个实例同写一份数据会互相覆盖、"
            "造成记录丢失。请先关闭那个实例，或用 MONITOR_WEB_DATA 指定其它数据目录。")


def _take_over(lock: Path, max_rounds: int = 8) -> None:
    """接管一个陈旧锁（持锁进程已死 / 内容损坏）。

    ⚠ **不能**直接 ``unlink()`` 再 ``write_text()``：那仍是 check-then-write，
    两个竞争者都可能认为自己接管成功。这里的关键是两步 + 每步都重新判定：

      1. ``os.replace(lock → .stale-*)`` —— 同卷内**原子**移走，既不销毁内容
         （移走后仍可从 stale 文件读回原 PID 做复核），又腾出了锁名。
      2. 从**刚移走的那个文件**里读 PID 再判一次存活。

    第 2 步是必需的：移走之前判"陈旧"存在 TOCTOU 窗口 —— 在我们判定和 os.replace
    之间，持有者可能刚好释放并有另一个**存活**进程抢到了锁。此时若不复核，我们会把
    别人的**活锁**当陈旧锁接管走，于是两个实例同时持锁（正是本模块要防的事故）。
    复核发现存活就把锁原样放回并 fail-closed 拒绝启动。

    ``max_rounds`` 兜底：有界轮数内仍抢不到，说明有进程在高频抢锁。此时宁可
    **拒绝启动**也不放行 —— 否则等于没加锁。
    """
    last: OSError | None = None
    for _ in range(max_rounds):
        stale = lock.with_name(
            f"{lock.name}.stale-{os.getpid()}-{int(time.time() * 1000)}")
        try:
            os.replace(str(lock), str(stale))       # 原子移走（内容保留在 stale）
        except OSError as exc:
            last = exc                             # 移不动：下一轮重试，有界后 fail-closed
            continue

        # 复核：从**实际移走的这个文件**读 PID（不是之前那次可能已过期的判定）
        try:
            stolen_pid = _holder_pid(stale)
        except _Creating:
            # 移走的是"正在占位"的空锁：原样放回，绝不接管
            try:
                os.replace(str(stale), str(lock))
            except OSError:
                pass
            raise
        if stolen_pid is not None and _pid_alive(stolen_pid):
            # 竞态：移走的是个**活锁**。原样放回，绝不接管。
            try:
                os.replace(str(stale), str(lock))
            except OSError:
                pass
            raise RuntimeError(_occupied_msg(stolen_pid))

        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            # 另一个进程已抢先占位：放回我们的 stale（它可能是仍在用的锁），下一轮重判
            try:
                if not lock.exists():
                    os.replace(str(stale), str(lock))
            except OSError:
                pass
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(str(os.getpid()))
        finally:
            try:
                stale.unlink()                      # 清理挪走的陈旧锁（失败无碍）
            except OSError:
                pass
        return
    raise RuntimeError(
        f"数据目录的实例锁反复被其他进程抢占（{max_rounds} 轮未拿到）——为避免两个实例"
        "同写一份数据互相覆盖，本实例拒绝启动。请关闭其它实例后重试。") from last


def release(data_dir) -> None:
    """释放锁（只删属于自己的；异常路径静默——锁残留会被下次启动的陈旧接管处理）。"""
    lock = _lock_path(data_dir)
    try:
        if lock.exists() and lock.read_text(encoding="utf-8").strip() == str(os.getpid()):
            lock.unlink()
    except OSError:
        pass
