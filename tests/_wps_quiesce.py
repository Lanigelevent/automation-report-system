# -*- coding: utf-8 -*-
"""真机 E2E 之间的 **WPS 静默化**（关闭表格实例，等它真正退出）。

契约（2026-10-20 用户明确要求，**跨会话必须记住**）
--------------------------------------------------
    **同名文件不能同时打开 —— 会导致 WPS 报错；单个测试完毕后必须先完全关闭
     WPS 进程，再进行下一步测试。**

为什么必须"关"而不只是"等"
--------------------------
生产侧**故意**不关汇总表（用户要在 WPS 里看到刚跑出来的结果，见
``core/run_core.py::_wind_down`` 的「仅当实例中已无残留工作簿时才退出应用」）
⇒ 真机 E2E 里，**上一个用例的 WPS 实例连同汇总表会跨用例存活**。

而下一个用例是在**不同目录**复制出的**同名**（``汇总表.xlsm``）文件
⇒ WPS 认的是"同名文档" ⇒ 报同名冲突（"已打开，是否重新打开？"）
⇒ COM 调用被拒 / 挂起 ⇒ 用例一路挂到自己的超时上限。

2026-10-20 实测（**两轮、空机器同样复现**，故非负载问题）：

    E2E 多期规格(期数·间隔)      超时 1800s
    E2E 数据正确性(参数→分布)    超时 600s
    E2E 双限差维度(本次/累计)    超时 900s
    E2E 外壳真机(拖放+关窗+几何) 10/11 PASS（同一个「et.exe 未退出」前置检查红）

⇒ 分界线正是"一个套件里跑了几次 run_core"：**只跑一次的套件全过**。

更糟的是**连锁**：被超时杀掉的用例会留下**无窗口的 et.exe 僵尸**
⇒ 后续套件再因"残留实例"前置检查判红 ⇒ **一个残留能毁掉后面一串**。

本模块怎么关
------------
1. **先关簿**：对 WPS 表格实例，把**属于本测试**的工作簿 ``Close(SaveChanges=False)``；
2. **再退应用**：实例里**没有工作簿了**才 ``Quit()``
   —— 与 ``run_core`` 同一条"数据安全"口径（绝不误关用户自己打开的文档）；
3. **等它真退出**：轮询 et.exe 是否真的没了（``tasklist`` 输出是 GBK）。

⚠ **不按映像名乱杀**：只关"本测试的工作簿"，应用非空不退出 ⇒
用户自己开着的 WPS（连同未保存的文档）不受影响。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Iterable

#: 仓库根目录（本文件在 ``tests/`` 下 ⇒ 上两级）。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# WPS 表格的 ProgID（``core/constants.py`` 的口径：只允许表格 ProgID）。
_PROGIDS = ("Ket.Application", "ET.Application", "et.Application")

#: et.exe / wps.exe 等的**映像名**（只比映像名，不读命令行 ⇒ 作用域纪律）。
#:
#: ⚠ **取生产单源**（`monitor_tool.wps.wps_registry` 的版本化 profile 数据）——
#:   此前这里是**自造的一份**（4 项，且含**并不存在**的 ``etwps.exe``）⇒
#:   **漏认 5 个真实 WPS 映像名**（``wpp.exe`` / ``wpspdf.exe`` / ``wpsoffice.exe`` /
#:   ``ksomisc.exe`` / ``wpscenter.exe`` / ``promecefpluginhost.exe``）
#:   ⇒ **残留的 WPS 实例会被静默放过** ⇒ 下一个用例撞「同名文件不能同时打开」的红线。
#:   （2026-10-27 实测发现；同源缺陷在 `tools/_verify_ledger_claims.py` 也有一份 ⇒ 已一并收敛。）
_WPS_IMAGES_FALLBACK = ("et.exe", "ksolaunch.exe", "ksomisc.exe",
                        "promecefpluginhost.exe", "wpp.exe", "wps.exe",
                        "wpscenter.exe", "wpspdf.exe", "wpsoffice.exe")


def _load_wps_image_names() -> tuple[str, ...]:
    """取**生产单源**的 WPS 映像名清单；取不到 ⇒ 用**超集**兜底（宁可多认不可漏认）。"""
    src = os.path.join(_ROOT, "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    try:
        from monitor_tool.wps import wps_registry as _reg
        names = _reg.KNOWN_PROFILES[_reg.DEFAULT_PROFILE].get("WPS_IMAGE_NAMES")
        return tuple(str(n).lower() for n in (names or ()))
    except Exception:  # noqa: BLE001 - 取不到 ⇒ 兜底（超集 ⇒ 不漏认）
        return _WPS_IMAGES_FALLBACK


_WPS_IMAGES = _load_wps_image_names()


def _et_pids() -> list[int]:
    """当前 WPS 表格相关进程号（只读映像名）。

    ⚠ ``tasklist`` 输出是 **GBK**：``text=True`` 会按 UTF-8 解码 →
    ``UnicodeDecodeError`` 让调用方崩在一个与真实原因完全无关的错上
    （本项目 2026-10-17 踩过）。故显式 ``encoding="gbk"``。
    """
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True,
                           encoding="gbk", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    pids: list[int] = []
    for m in re.finditer(r'"([^"]*\.exe)","(\d+)"', r.stdout or ""):
        if m.group(1).lower() in _WPS_IMAGES:
            pids.append(int(m.group(2)))
    return pids


def _norm(path: str) -> str:
    try:
        return os.path.normcase(os.path.abspath(path))
    except Exception:  # noqa: BLE001
        return path


def temp_root() -> str:
    """系统临时目录的规范化路径（**只读**，不创建任何东西）。"""
    import tempfile
    return _norm(tempfile.gettempdir())


def is_test_copy(path: str) -> bool:
    """这个工作簿是不是**测试副本**（路径落在系统临时目录下）。

    为什么用「临时目录」而不是「文件名白名单」（2026-10-23 · F4 治根因）
    ------------------------------------------------------------------
    真机套件的副本**都叫同一个 basename**（`汇总表.xlsm` / `日报表.xlsm`，
    但在各自 `mkdtemp` 出来的**不同目录**里）⇒ 只按**全路径**比对时，
    上一套留下的副本**匹配不上**下一套的路径 ⇒ 关不掉 ⇒ 残留实例跨套件存活
    ⇒ 下一套打开**同名**文件即触发 WPS 同名冲突（AGENTS.md 明文红线）。

    ⇒ 「位于系统临时目录」才是**可靠的归属判据**：真机副本全部用
    ``tempfile.mkdtemp`` 造，而**用户自己的文档不在临时目录里**
    ⇒ 既能一次清掉所有残留副本，又**不会**误关用户文件。

    ⚠ 只判路径，**不读文件名白名单** ⇒ 用户把文件放在临时目录里是可能的，
    但那种情况下它也确实是"临时文件"（关掉不丢数据，只丢未保存的改动）。
    """
    try:
        p = _norm(path)
    except Exception:  # noqa: BLE001
        return False
    if not p or p in (None, ""):
        return False
    root = temp_root()
    return p.startswith(root + os.sep)


class _Timeout:
    """超时哨兵（与「返回 None」区分开：None 可能也是合法返回值）。"""

    def __repr__(self) -> str:  # pragma: no cover - 仅便于日志可读
        return "<COM 超时>"


_TIMEOUT = _Timeout()


def _guarded(fn: Callable[[], Any], timeout: float) -> Any:
    """在**子线程**里跑 `fn`，最多等 `timeout` 秒；超时则放弃（不抛）。

    🔴 为什么必须有这道护栏（2026-10-20 实测）：**COM 调用在 WPS 忙 / 有模态
    弹窗时会永久阻塞** ⇒ 一个"负责清理"的测试助手把自己挂死 ⇒ 整个真机套件
    一路挂到自己的超时上限（实测：多期规格套件在第 4 个用例后**停了 20 分钟**
    毫无进展，日志里最后一个宏阶段是 12:19:42）。
    ⇒ 超时即放弃：宁可"没关干净"（如实报告），也**绝不让测试挂死**。

    返回值：正常结果 / 异常会原样抛出 / 超时返回 `_TIMEOUT` 哨兵。
    """
    box: dict[str, Any] = {}

    def _worker() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        return _TIMEOUT
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _window_pids() -> set[int]:
    """有**可见顶层窗口**的进程号集合（EnumWindows + GetWindowThreadProcessId）。

    用途：区分"用户自己开着的 WPS"（有窗口）与"自动化残留僵尸"（无窗口）。
    ⚠ 只做**只读枚举**（作用域纪律：不读命令行）。
    """
    import ctypes
    from ctypes import wintypes

    out: set[int] = set()
    user32 = ctypes.windll.user32            # type: ignore[attr-defined]
    WNDENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            out.add(int(pid.value))
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:  # noqa: BLE001
        return out
    return out


def headless_pids(pids: list[int], window_pids: set[int]) -> list[int]:
    """给定进程号里**没有可见窗口**的那些（= 自动化残留僵尸）。

    只有它们可以被强制结束：它们**没有用户文档**（无窗口 ⇒ 不是用户开着的
    那个 WPS），留着只会让下一个测试打开**同名**文件时炸掉。
    """
    return [p for p in pids if p not in window_pids]


def _terminate(pid: int) -> bool:
    """按 PID 结束进程（精确到单个 PID，不误伤同名的其它进程）。"""
    import ctypes

    PROCESS_TERMINATE = 0x0001
    try:
        kernel32 = ctypes.windll.kernel32    # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
        if not handle:
            return False
        try:
            return bool(kernel32.TerminateProcess(handle, 1))
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False


def _close_matching(app: Any, keep: Callable[[str], bool]) -> list[str]:
    """关闭「``keep(全名)`` 为真」的工作簿（不保存）；返回被关掉的全名列表。

    抽出这个共用内核的理由：判定"关哪几个簿"有**两种**口径 ——
    ① **本测试拥有**的路径（``quiesce_wps``）；
    ② **测试副本**（位于系统临时目录 ⇒ 上一套留下的残留，``quiesce_test_copies``）。
    ② 是 F4 的**治根因**口径（见 :func:`is_test_copy` 的说明）。
    """
    closed: list[str] = []
    try:
        books = list(app.Workbooks)
    except Exception:  # noqa: BLE001 - 僵尸实例的 Workbooks 集合会抛
        return closed
    for wb in books:
        name = None
        try:
            name = str(wb.FullName)
        except Exception:  # noqa: BLE001
            continue
        if not keep(name):
            continue                                   # 不是本测试的工作簿 ⇒ 不动
        try:
            wb.Close(SaveChanges=False)
            closed.append(name)
        except Exception:  # noqa: BLE001
            continue
    return closed


def _close_workbooks(app: Any, paths: list[str] | None) -> list[str]:
    """关闭属于 ``paths`` 的工作簿（不保存）；返回被关掉的全名列表。"""
    wanted = {_norm(p) for p in paths} if paths else None
    return _close_matching(
        app, lambda name: wanted is None or _norm(name) in wanted)


def _count_workbooks(app: Any) -> int:
    try:
        return int(app.Workbooks.Count)
    except Exception:  # noqa: BLE001
        return -1                                         # 判不了 ⇒ 按"非空"处理


def _quiesce_core(keep: Callable[[str], bool], timeout: float, *,
                   dispatch: Callable[[str], Any] | None,
                   terminate_zombies: bool, settle_timeout: float,
                   com_timeout: float) -> dict[str, Any]:
    """静默化的**共用内核**：按 ``keep(全名)`` 关簿 → 实例变空才退出 → 等真退出。

    两种口径（关哪几个簿）共用这一条流程 ⇒ 行为一致、不会各自漂移：
    ① :func:`quiesce_wps` —— 关「本测试拥有」的工作簿；
    ② :func:`quiesce_test_copies` —— 关「位于系统临时目录」的**测试副本**残留。
    """
    closed: list[str] = []
    quit = False
    terminated: list[int] = []
    com_timeouts: list[str] = []
    if dispatch is None:
        def dispatch(progid: str) -> Any:                  # noqa: ANN401
            import win32com.client
            try:
                return win32com.client.GetActiveObject(progid)
            except Exception:  # noqa: BLE001
                return win32com.client.Dispatch(progid)
    for progid in _PROGIDS:
        try:
            app = _guarded(lambda p=progid: dispatch(p), com_timeout)
        except Exception:  # noqa: BLE001 - 没这个 ProgID / COM 不可用 ⇒ 跳过
            continue
        if app is _TIMEOUT:
            com_timeouts.append(progid)
            continue
        got = _guarded(lambda: _close_matching(app, keep), com_timeout)
        if got is _TIMEOUT:
            com_timeouts.append(progid)
        else:
            closed.extend(got or [])
        try:
            # ⚠ **也必须走护栏**：``app.Workbooks`` 在 WPS 忙/弹窗时同样会**永久阻塞**
            #    （实测：多期规格套件就是在这里挂了 20 分钟）。
            empty = _guarded(lambda: _count_workbooks(app), com_timeout) == 0
        except Exception:  # noqa: BLE001
            empty = False
        if empty:
            # 实例已空 ⇒ 可以退出（与 run_core 同口径：非空则保留，绝不误关用户文档）
            res = _guarded(lambda: app.Quit(), com_timeout)
            if res is _TIMEOUT:
                com_timeouts.append(progid)
            else:
                quit = True
    # 等它真退出（"Quit 已发出" ≠ "进程已没了"）
    t0 = time.time()
    remaining = _et_pids()
    while remaining and (time.time() - t0) < timeout:
        time.sleep(0.5)
        remaining = _et_pids()
    # 还在 ⇒ 只能是**无窗口的自动化僵尸**（集合已损坏，关不掉也不退）。
    # ⚠ 只结束它们：**有可见窗口的** WPS 是用户自己开着的（连同未保存的文档）⇒ 不碰。
    if remaining and terminate_zombies:
        for pid in headless_pids(remaining, _window_pids()):
            if _terminate(pid):
                terminated.append(pid)
        t1 = time.time()
        while remaining and (time.time() - t1) < settle_timeout:
            time.sleep(0.5)
            remaining = _et_pids()
    return {"closed": closed, "quit": quit, "terminated": terminated,
            "com_timeouts": com_timeouts, "remaining": remaining,
            "ok": not remaining}


def quiesce_wps(paths: list[str] | None = None, timeout: float = 30.0,
                *, dispatch: Callable[[str], Any] | None = None,
                terminate_zombies: bool = True,
                settle_timeout: float = 10.0,
                com_timeout: float = 15.0) -> dict[str, Any]:
    """关闭本测试的 WPS 工作簿并在实例变空时退出它；返回处置事实。

    :param paths: 本测试拥有的工作簿路径；``None`` = 关闭该实例里的**全部**工作簿
                   （⚠ 会连用户自己的文档一起关 ⇒ 仅在"整机专用"的机器上用）。
    :param timeout: 等 et.exe 退出的秒数上限。
    :param dispatch: COM 派发 seam（测试注入假 app 用；默认走 win32com）。
    :param terminate_zombies: 优雅关闭后仍有残留时，是否**只结束无可见窗口的
                              自动化僵尸**（绝不碰用户可见的 WPS）。

    返回 ``{"closed": [...], "quit": bool, "terminated": [pid...],
    "remaining": [pid...], "ok": bool}``。
    ``ok`` = 没有残留的 WPS 表格进程（下一个测试可以安全地打开**同名**文件）。
    """
    wanted = {_norm(p) for p in paths} if paths else None
    return _quiesce_core(
        lambda name: wanted is None or _norm(name) in wanted, timeout,
        dispatch=dispatch, terminate_zombies=terminate_zombies,
        settle_timeout=settle_timeout, com_timeout=com_timeout)


def quiesce_test_copies(timeout: float = 30.0, *,
                        dispatch: Callable[[str], Any] | None = None,
                        terminate_zombies: bool = True,
                        settle_timeout: float = 10.0,
                        com_timeout: float = 15.0) -> dict[str, Any]:
    """关掉 WPS 实例里**所有位于系统临时目录**的工作簿（= 上一套真机留下的副本）。

    为什么需要它（2026-10-23 · 测试者审查 F4 的**治根因**版）
    ------------------------------------------------------
    真机套件的副本**都叫同一个 basename**（`汇总表.xlsm` / `日报表.xlsm`），
    但在各自 ``mkdtemp`` 出来的**不同目录**里 ⇒
    「按本套件路径关簿」的口径**匹配不上上一套留下的副本**
    ⇒ 残留实例跨套件存活 ⇒ 下一套打开**同名**文件即触发 WPS 同名冲突
    ⇒ 表现为「RPC 服务器不可用 / 0 个已保存的工作簿 / 无法枚举工作表」等
    **与真实原因完全无关**的错误（本项目 2026-10-23 实测四轮批次，每轮 0~3 套
    随机失败，隔离复跑全部 ALL PASS ⇒ 典型的「整批红、单跑绿」）。

    ⇒ 判据改成**归属**（位于系统临时目录 ⇒ 是测试副本）而不是**本套件路径**
    ⇒ 一次清掉所有残留副本；且**用户自己的文档不在临时目录** ⇒ 不会误关。

    ⚠ 与 :func:`quiesce_wps` 同一套安全规则：实例非空**不**退出（绝不误关用户文档）、
         关不掉不得崩也不得谎报已清干净、COM 调用走子线程超时护栏。
    """
    return _quiesce_core(
        is_test_copy, timeout, dispatch=dispatch,
        terminate_zombies=terminate_zombies, settle_timeout=settle_timeout,
        com_timeout=com_timeout)


def wait_no_et(timeout: float = 30.0) -> bool:
    """等所有 et.exe 退出（**只等不关** ⇒ 残留时必然超时 ⇒ 请用 :func:`quiesce_wps`）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not _et_pids():
            return True
        time.sleep(1.0)
    return not _et_pids()


# --------------------------------------------------------------------------- #
# 【§124 轮 · 台账 S6-12】安全看门狗：**绝不**按映像名杀 WPS
# --------------------------------------------------------------------------- #
#
# 旧实现（四个真机脚本各抄一份）是 ``taskkill /F /IM wps.exe`` + ``/IM et.exe``
# ⇒ **按映像名**杀 ⇒ 连**用户自己正开着的**文档一起杀（未保存内容直接丢），
# 与本仓「绝不误关用户自己的文档」这条红线正面冲突。
#
# 新实现是**三级降级**，每一级都留痕，且**宁可漏杀、绝不误杀**：
#   ① 优雅：只关**本测试的副本**（副本都在系统临时目录 ⇒ 用户文档不在内），
#      实例空了才 ``Quit``（复用本模块已有的 :func:`quiesce_wps` /
#      :func:`quiesce_test_copies`，不另起一套口径）；
#   ② 定向：只对**本次测试自己拉起来的**进程号做**按 PID 结束**
#      （绝不按映像名），且必须满足「无可见窗口」或「窗口标题就是本次副本名」
#      —— 后者只可能出现在**本次新建**的实例里（用户文档不在其中）；
#   ③ 放弃：以上都不成立（实例是用户的 / 归属不明）⇒ **不强杀**，
#      写 trace 留痕，由外层超时上限兜底（宁可让套件超时，也不动用户的文档）。


def wps_pids() -> set[int]:
    """当前 WPS 相关进程号集合（**只比映像名**，不读命令行 ⇒ 作用域纪律）。"""
    return set(_et_pids())


def com_pid(app: Any) -> int | None:
    """取 **COM 实例**所属的进程号（取不到 ⇒ ``None`` ⇒ 不许按 PID 收尾）。

    只用 ctypes（不新增 pywin32 依赖）：``app.Hwnd`` ⇒ ``GetWindowThreadProcessId``。
    ⚠ ``Hwnd`` 为 0（无头实例）时取不到 ⇒ 返回 ``None`` ⇒ 上层据此**不**按 PID 收尾。
    """
    import ctypes
    from ctypes import wintypes

    try:
        hwnd = int(getattr(app, "Hwnd", 0) or 0)
    except Exception:  # noqa: BLE001 - 取不到就当"没有"
        return None
    if not hwnd:
        return None
    try:
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) or None
    except Exception:  # noqa: BLE001
        return None


def window_titles_by_pid() -> dict[int, list[str]]:
    """有**可见窗口**的进程 → 窗口标题列表（**只读枚举**，不读命令行）。

    用途：判定「这个可见窗口是不是就是本次副本」⇒ 归属不明时据此**跳过**强杀。
    """
    import ctypes
    from ctypes import wintypes

    out: dict[int, list[str]] = {}
    try:
        user32 = ctypes.windll.user32            # type: ignore[attr-defined]
        WNDENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if not pid.value:
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value or ""
                if title:
                    out.setdefault(int(pid.value), []).append(title)
            except Exception:  # noqa: BLE001
                pass
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:  # noqa: BLE001
        return out
    return out


def plan_terminations(owned: Iterable[int], *, visible: set[int],
                      titles: dict[int, list[str]],
                      markers: Iterable[str]) -> dict[str, list[int]]:
    """算出「**可以**安全结束」与「**必须**跳过」的进程号。

    规则（**宁可漏杀，绝不误杀**）
    ------------------------------
    * 不在 ``owned`` 里的进程：**一律不碰**（那是用户自己的 WPS，哪怕它正开着
      本次的副本 —— 因为同一个实例里可能有用户的其它文档）。
    * ``owned`` 里**没有可见窗口**的 ⇒ 自动化残留僵尸 ⇒ 可结束。
    * ``owned`` 里有可见窗口的 ⇒ **只有**当窗口标题里出现本次副本名
      （``markers``）时才可结束 —— 那说明这个实例是**本次测试自己拉起来的**、
      里面只有本次的副本；否则**跳过**并留痕。

    返回 ``{"terminate": [...], "skip": [...]}``。
    """
    terminate: list[int] = []
    skip: list[int] = []
    marks = [m for m in (markers or []) if m]
    for pid in sorted({int(p) for p in owned if p}):
        if pid not in visible:
            terminate.append(pid)
            continue
        text = " ".join(titles.get(pid, []))
        if marks and any(m in text for m in marks):
            terminate.append(pid)
        else:
            skip.append(pid)
    return {"terminate": terminate, "skip": skip}


class SafeWatchdog:
    """真机看门狗：超时后**只**收尾本测试自己的东西（**绝不**按映像名乱杀）。

    与旧实现的差别见本节顶部的注释（台账 S6-12）。三条硬约束：

    1. **绝不发** ``taskkill /F /IM <映像名>``（那会连带杀用户自己的文档）；
    2. 任何 COM 调用都走 :func:`_guarded` 子线程护栏（COM 忙/弹窗时会永久阻塞，
       「负责收尾的助手」绝不能把自己挂死）；
    3. 收尾结果**必须留痕**（``logs/wps_watchdog_trace.jsonl``），即使随后进程被卡住。

    用法::

        wd = SafeWatchdog(90, owned_paths=[copy], owned_pids=owned_pids,
                          markers=[os.path.basename(copy)])
        wd.start()
        try:
            ...                                  # 可能永久阻塞的 COM 调用
        finally:
            wd.stop()
    """

    def __init__(self, timeout: float, *,
                 owned_paths: list[str] | None = None,
                 owned_pids: Any = None,
                 markers: list[str] | None = None,
                 log: Callable[[str], None] | None = None,
                 dispatch: Callable[[str], Any] | None = None,
                 trace_dir: str | None = None,
                 com_timeout: float = 15.0) -> None:
        self.timeout = float(timeout)
        self.owned_paths = list(owned_paths or [])
        self._owned_pids = (owned_pids if callable(owned_pids)
                            else (lambda: list(owned_pids or [])))
        self.markers = [m for m in (markers or []) if m]
        self.log = log or (lambda msg: print(msg))
        self.dispatch = dispatch
        self.com_timeout = float(com_timeout)
        self.trace_dir = trace_dir or os.path.join(_ROOT, "logs")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.facts: dict[str, Any] = {"triggered": False}

    # ---- 生命周期 -------------------------------------------------------- #
    def start(self) -> "SafeWatchdog":
        """启动看门狗线程（守护线程 ⇒ 绝不阻止进程退出）。"""
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, daemon=True, name="wps-safe-watchdog")
            self._thread.start()
        return self

    def stop(self) -> None:
        """正常结束 ⇒ 取消看门狗（未超时则什么也不做）。"""
        self._stop.set()

    @property
    def triggered(self) -> bool:
        """是否真的超时触发过（**留痕用**：没触发 ≠ 验证过）。"""
        return bool(self.facts.get("triggered"))

    # ---- 超时处置 -------------------------------------------------------- #
    def _run(self) -> None:
        if self._stop.wait(self.timeout):
            return
        try:
            self._handle_timeout()
        except Exception as exc:  # noqa: BLE001 - 看门狗自己绝不能崩
            self.facts = {"triggered": True, "error": repr(exc)}
            self.log("! 看门狗收尾失败：%r" % (exc,))
            self._write_trace(self.facts)

    def _graceful(self) -> dict[str, Any]:
        """① 优雅：只关**本测试的副本**（用户文档绝不在内）。"""
        try:
            if self.owned_paths:
                def _do() -> dict[str, Any]:
                    return quiesce_wps(paths=self.owned_paths,
                                       dispatch=self.dispatch,
                                       com_timeout=self.com_timeout)
            else:
                def _do() -> dict[str, Any]:
                    return quiesce_test_copies(dispatch=self.dispatch,
                                               com_timeout=self.com_timeout)
            res = _guarded(_do, self.com_timeout + 10.0)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": repr(exc)}
        if res is _TIMEOUT:
            return {"ok": False, "com_timeout": True,
                    "note": "COM 阻塞 ⇒ 放弃优雅收尾（留痕，不强杀）"}
        return dict(res or {})

    def _handle_timeout(self) -> None:
        facts: dict[str, Any] = {
            "triggered": True,
            "timeout_s": self.timeout,
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.log("! 看门狗触发（%.0fs 未结束）⇒ 只收尾本测试自己的东西"
                 % self.timeout)
        facts["graceful"] = self._graceful()
        owned = sorted({int(p) for p in (self._owned_pids() or []) if p})
        plan = plan_terminations(owned, visible=_window_pids(),
                                  titles=window_titles_by_pid(),
                                  markers=self.markers)
        terminated: list[int] = []
        for pid in plan["terminate"]:
            if _terminate(pid):
                terminated.append(pid)
        facts.update({"owned_pids": owned, "planned": plan["terminate"],
                      "terminated": terminated, "skipped_pids": plan["skip"]})
        if plan["skip"]:
            self.log("! 跳过不强杀的进程（可能承载用户自己的文档）：%s"
                     % (plan["skip"],))
        if terminated:
            self.log("! 已按 PID 定向结束本次测试自己的实例：%s" % (terminated,))
        elif not plan["skip"]:
            self.log("! 看门狗收尾完成：无需结束任何进程")
        self.facts = facts
        self._write_trace(facts)

    # ---- 留痕 ------------------------------------------------------------ #
    def _write_trace(self, facts: dict[str, Any]) -> None:
        """把处置事实**落盘**（JSONL，追加）。

        ⚠ 必须落盘而不是只 print：触发看门狗的场景里，进程可能随后就被卡死，
        只打进 stdout 的信息会随进程一起消失 ⇒ 事后查无实据。
        """
        try:
            os.makedirs(self.trace_dir, exist_ok=True)
            path = os.path.join(self.trace_dir, "wps_watchdog_trace.jsonl")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(facts, ensure_ascii=False, default=str) + "\n")
        except Exception as exc:  # noqa: BLE001
            self.log("! 看门狗留痕失败：%r" % (exc,))
