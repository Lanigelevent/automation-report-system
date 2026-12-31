#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""交互式 Gitea runner 的**守护重拉**（§165 · 还 §163 登记的那笔债）。

它解决什么
----------
§163 把 CI runner 从 SYSTEM 迁回**交互式会话**（真机 WPS 那一格结构性打通），代价写在
`records/archive-2026-12-03-doc-restructure/签名与根证书部署.md` §3.3b：交互式实例**没有守护重拉** —— `gitea-runner.exe daemon`
一旦退出（崩溃 / 被杀 / 网络致命 / 开机任务没跑成），job 只会一直 pending，**没有任何地方
会响**，直到某个人手工发现「进程不在了」再去跑那条 launcher。本轮把那一格变成机器。

三条红线（都是本仓踩过的坑，不是通用建议）
------------------------------------------
1. **绝不杀任何进程**：§163 事故 —— 按映像名 `taskkill /im gitea-runner.exe` 把**正在跑活**
   的实例带走了（同一映像名下有两套注册）⇒ CI 空窗约 8 分钟（陷阱清单 **A19 第五张脸**）。
   本工具只做「死则拉起」这一件事，永不 `taskkill`、永不 `TerminateProcess`。
2. **宁可不动，绝不双跑**：拉起前要求**两条独立信号都说死**（见下「怎么判活」）。误判成
   「活」的代价是这一轮不动作（与从前一样，人还能发现）；误判成「死」的代价是**两个 daemon
   同时领同一份注册**去轮询服务器 —— 那正是上一代 `GiteaRunnerGuard` 留下 663 条
   `unregistered runner` 的形状。
3. **不造第二个失效装置**：窗口内重拉次数有上限，超了就**停手并挂起**（`STUCK`），退出码
   3 留给「必须有人看」。一个会无限重试的守护 = 一个没人看的死循环。

怎么判活（两条独立信号）
------------------------
* **信号 A · 实例目录内的互斥句柄**：`act_runner` 启动时对 `<instance>\\.runner.lock` 持有
   **不共享**的 OS 句柄（进程死 ⇒ OS 自动释放）。本工具用 `CreateFileW(dwShareMode=0)` 以
   **只读、不开共享**的方式试着打开它：`ERROR_SHARING_VIOLATION(32)` ⇒ 有人在持 ⇒ 活。
   ⚠ Python 的 `open()` 打不开这一层语义（CPython 请求的是全共享，实测**恒成功** ⇒ 拿它
   当判据就是恒「死」）⇒ 必须走 WinAPI。
* **信号 B · 该实例目录下的进程**：快照进程列表，只比**映像名** `gitea-runner.exe`，再用
   `QueryFullProcessImageNameW` 拿**映像路径**与实例目录比前缀。
   ⚠ **绝不读 `CommandLine`**（AGENTS「作用域纪律」+ `tools/_verify_no_shell_exec.py` 的
   作用域维度）：本工具没有理由知道别的进程在跑什么参数；输出里也只打 PID 与计数。
   按**路径前缀**而不是按映像名认定归属，正是 A19 第五张脸的对症解法。

`活 = A 或 B`（任一说活就不动）；两条不一致时额外留一条 `SIGNAL_SPLIT`（信息性，不掩盖）。

⚠ **探测→拉起之间有 TOCTOU 窗口**：读到「两条都说死」与交棒 launcher 之间，若人恰好自己起了
daemon，守护会再起一个。本工具不假装消灭了这个窗口，只把动手条件收到最严（两信号都说死 + 冷却 +
上限 + 批次互斥）。最后一道防线在 daemon 自己身上 —— 它启动时要拿 `<实例>\\.runner.lock` 的独占句柄
（`install_boot_task.ps1` 抬头记的是「第二个实例会自己退出，不会双跑」）。⚠ 本轮**实测到的只有**
「句柄被持时独占打开会被拒」这一面，第二个 daemon 的真实行为没有验过 ⇒ 那句是继承来的现场记录，
不是本轮证据。

与真机批次的关系
----------------
runner 复活 ⇒ CI 可能立刻接单 ⇒ 同机开跑构建/真机，会破坏正在跑的**本机真机批次**。
所以拉起前还要看本仓那把真机互斥锁（`logs/.e2e_batch.lock`，**同一把锁、同一第 0 字节**；
§165 上线当晚由独立复核抓出「锁错了字节段 ⇒ 恒答空闲」这条静默失效，见 `e2e_batch_busy` 的 docstring）：
被占 ⇒ 本轮**推迟**（`DEFER`，留痕），等批次结束由下一轮补上。

用法（无参 = 只读核查，**不写盘、不动作**）
------------------------------------------
    py -3 tools/runner_guard.py                      # 现状：ALIVE / DEAD / STUCK / DEFER
    py -3 tools/runner_guard.py --once               # 一轮守护（计划任务里跑的就是这条）
    py -3 tools/runner_guard.py --status             # 状态文件 + 留痕末尾若干行
    py -3 tools/runner_guard.py --ack                # 人工确认过 STUCK：解除挂起
    py -3 tools/runner_guard.py --selftest           # 判别力自检（真子进程持锁，见下）

退出码（fail-closed，没有「警告但通过」）
----------------------------------------
    0 = 无需动作 / 动作成功 / 按设计推迟
    1 = `--check` 判到「死」（人可据此决定）
    2 = 探测本身出错 ⇒ **不动作**（不猜）
    3 = `STUCK`（达上限已停手，必须有人看）
    4 = 该拉起但拉起失败（launcher 不存在 / `Popen` 抛错）

判别力（铁律 1）：`--selftest` 与 `tests/test_runner_guard.py` 都**真起子进程真持锁**，
覆盖「持锁⇒判活 / 释放⇒判死」「两条信号一致才动手」「超上限停手不再拉起」三族；
把 `ERROR_SHARING_VIOLATION` 的映射改反、或把「两信号都说死」放宽成「任一说死就动手」，
都必须判红。

⚠ **红的时候还要说清是哪一类**（§232 · 台账 **A-26**）：CI 上这一族红过两次（run 2101 ‖ 2108），
两次能留下的只有「真子进程持锁⇒HELD：得到 'ABSENT'」一句，而 ①进程没起来 ②起来了没来得及建锁
③锁在而探针读不了 ④持锁桩自己退出 **四种原因在这句话里长得一模一样** ⇒ 每次红都要重付一遍取证成本。
现在 `lock_probe()` 把四类各自唯一的证据一次取全，`classify_probe()` 归因，`selftest_problems()`
把归因**写进问题文本**（打印只是外面一层壳），下一次红由现场自己说话。**8s 预算一格没动**
（A-26 的口径：先问原因再谈数）。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes

# --------------------------------------------------------------------------- #
# 装置常量（本机特定路径一律「常量 + 可覆盖」，且每次输出都把**用过的值**打出来 ——
# 陷阱 A18（抄漏成空串）/ A19（身份看不见）两轮的对症做法）
# --------------------------------------------------------------------------- #
#: 在服务全部仓库的那个实例目录（§163 现查确认；**不是** `gitea-runner\` 那套）。
DEFAULT_INSTANCE_DIR = r"<user>\toolchain\act_runner_global"
#: runner 二进制名（只用来过滤，归属一律由**路径前缀**认定）。
RUNNER_EXE = "gitea-runner.exe"
#: daemon 生命周期内持有不共享的互斥文件（实例目录内 ⇒ 天然按实例隔离）。
LOCK_NAME = ".runner.lock"
#: 拉起用的 launcher（与 `GiteaRunnerInteractive` 任务跑的是同一条）。
LAUNCHER_NAME = "run-runner-global.cmd"
#: 本工具的留痕与状态（都在实例目录内，**不入库**）。
GUARD_LOG_NAME = "guard.log"
STATE_NAME = "guard_state.json"

#: 计数窗口：窗口内最多允许这么多次重拉。
WINDOW_SECONDS = 1800
#: 窗口内重拉上限 —— 超过 ⇒ STUCK（不再自动试）。
MAX_STARTS_IN_WINDOW = 3
#: 两次重拉之间的最小间隔（防同一分钟内两个触发源抢着拉）。
MIN_INTERVAL_SECONDS = 60
#: 拉起后等多久再复检一次，只为把「拉起来了没有」写进留痕。
CONFIRM_SECONDS = 3.0
#: 留痕文件上限（超过就只保留尾部，免得守护自己把盘填满）。
LOG_MAX_BYTES = 1_000_000
LOG_KEEP_BYTES = 256_000

#: 行为证据里「日志还算新鲜」的阈值（小时）。**只用于披露，不参与判活**。
#: 2026-11-06：daemon 自 21:53 起不再写 daemon.err.log，但进程一直保持连接并接单；
#: 旧 verdict 只有「锁被持 + PID」⇒ 读者既可能读成「一切正常」，也可能反过来
#: 读成「日志没动就是死了」，两个方向都把排查带偏过。现在把连通与日志新鲜度明示。
BEHAVIOR_LOG_STALE_HOURS = 2.0

#: `--check` / `--once` 的结论词（留痕与判据都认这些字面）。
VERDICT_ALIVE = "ALIVE"
VERDICT_SPLIT = "SIGNAL_SPLIT"

ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_SHARING_VIOLATION = 32
ERROR_ACCESS_DENIED = 5

#: 持锁桩拿句柄的瞬时冲突重试（§367）。只在上面两类**可恢复**错误上重试；
#: 窗口 = 次数×间隔 = 约 1.5s，远小于测试侧 30s 等待预算，不会掩盖长期占用。
_HOLD_LOCK_RETRIES = 8
_HOLD_LOCK_RETRY_GAP = 0.2
_HOLD_LOCK_RETRYABLE = (ERROR_SHARING_VIOLATION, ERROR_ACCESS_DENIED)
#: Toolhelp 枚举「没有更多条目」= 正常结束（≠ 出错）；别的错误码 ⇒ 清单是残缺的，不可当「没有进程」
ERROR_NO_MORE_FILES = 18

# Windows API（只用进程快照 + 句柄语义两件事；不碰 CommandLine）
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GENERIC_READ = 0x80000000
OPEN_EXISTING = 3
OPEN_ALWAYS = 4
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000


class _ProcessEntry32W(ctypes.Structure):
    """`CreateToolhelp32Snapshot` 的进程条目（64 位下堆句柄字段是指针宽度）。"""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.Process32FirstW.restype = wintypes.BOOL
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
kernel32.Process32NextW.restype = wintypes.BOOL
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]


def _last_error() -> int:
    """取上一次 WinAPI 失败的错误码（`use_last_error=True` ⇒ 读线程本地副本）。"""
    return ctypes.get_last_error()


# --------------------------------------------------------------------------- #
# 信号 A：实例目录内的互斥句柄
# --------------------------------------------------------------------------- #
def try_exclusive_open(path: str) -> tuple[bool, int]:
    """以「只读 + **不开共享** + 只打开已存在的」方式尝试打开 `path`。

    返回 `(opened, winerror)`：`opened=True` 表示拿到了句柄（调用方**必须**已经关掉）；
    `opened=False` 时 `winerror` 说明为什么没拿到 —— `32` 是「有别的句柄正持着」。
    """
    handle = kernel32.CreateFileW(
        path, GENERIC_READ, 0, None, OPEN_EXISTING, 0, None
    )
    if handle and handle != INVALID_HANDLE_VALUE:
        kernel32.CloseHandle(handle)
        return True, 0
    return False, _last_error()


def lock_signal(instance_dir: str) -> dict[str, object]:
    """信号 A：`<instance>/.runner.lock` 有没有被活着持有。

    `state` 取 `HELD`（有人在持 ⇒ 活）/ `FREE`（打得开 ⇒ 这个信号说死）/
    `ABSENT`（文件不存在 ⇒ 还没起过，同样说死，但留痕要能区分）/
    `DENIED`（存在却因权限打不开 ⇒ **本信号不可用**，不拿它当「活」也不当「死」）。
    """
    path = os.path.join(instance_dir, LOCK_NAME)
    if not os.path.exists(path):
        return {"state": "ABSENT", "winerror": None, "path": path, "usable": True}
    opened, err = try_exclusive_open(path)
    if opened:
        return {"state": "FREE", "winerror": 0, "path": path, "usable": True}
    if err == ERROR_SHARING_VIOLATION:
        return {"state": "HELD", "winerror": err, "path": path, "usable": True}
    if err in (ERROR_ACCESS_DENIED, ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND):
        # 竞态（刚被删）或权限：本信号**不可用** ⇒ 不参与判定，也不冒充「死」。
        return {"state": "DENIED", "winerror": err, "path": path, "usable": False}
    return {"state": "DENIED", "winerror": err, "path": path, "usable": False}


# --------------------------------------------------------------------------- #
# 信号 B：实例目录下的 runner 进程（按路径前缀认定归属，绝不读命令行）
# --------------------------------------------------------------------------- #
def _image_path_of(pid: int) -> str | None:
    """取某个 PID 的**映像路径**（`QueryFullProcessImageNameW`）；取不到返回 None。"""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle or handle == INVALID_HANDLE_VALUE:
        return None
    try:
        buf = ctypes.create_unicode_buffer(4096)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value[: size.value]
        return None
    finally:
        kernel32.CloseHandle(handle)


def process_signal(instance_dir: str, exe_name: str = RUNNER_EXE) -> dict[str, object]:
    """信号 B：`instance_dir` 下有没有正在跑的 `exe_name` 进程。

    只比映像名、只取映像路径 ⇒ 不触碰 `CommandLine`（作用域纪律）。输出里**不打**非本实例
    的任何路径，只打命中的 PID 与扫描条目数。
    ⚠ 两处「不猜」（§165 独立复核抓的第 6 条）：**①** 枚举中途出错（不是「没有更多条目」）
    ⇒ 这份清单是**残缺的**，不能当「该目录没进程」用 ⇒ `usable=False`；**②** 同名进程拿不到
    映像路径（权限/别的会话）⇒ 无从否证它属于本实例 ⇒ 同样 `usable=False`（保守方向是
    「不动手」，但必须让 `--check` 与留痕看得见，而不是静默降级成「死」）。
    """
    prefix = os.path.normcase(os.path.abspath(instance_dir)).rstrip("\\/") + os.sep
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return {"pids": [], "usable": False, "winerror": _last_error(), "scanned": 0}
    entry = _ProcessEntry32W()
    entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
    pids: list[int] = []
    scanned = 0
    unknown = 0
    err = 0
    try:
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        if not ok:
            err = _last_error()  # 空快照通常是 18（没有更多条目）⇒ 下面照样判可用
        while ok:
            scanned += 1
            name = (entry.szExeFile or "").lower()
            if name == exe_name.lower():
                path = _image_path_of(int(entry.th32ProcessID))
                if path is None:
                    unknown += 1
                elif os.path.normcase(path).startswith(prefix):
                    pids.append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
            if not ok:
                err = _last_error()
        # 循环正常结束的最后一次错误码必须是「没有更多条目」，否则这份清单是残缺的
        usable = (err == ERROR_NO_MORE_FILES) and unknown == 0
    finally:
        kernel32.CloseHandle(snap)
    return {"pids": pids, "usable": usable, "winerror": 0 if usable else err,
            "scanned": scanned, "unknown": unknown}


def behavior_signal(instance_dir: str, pids: object) -> str:
    """只读第三信号：进程是否仍与 Gitea 连通 + daemon 日志是否还在更新。

    🔴 边界（2026-11-06，别改）：本函数的结果**只写进 verdict 文案**，
    绝不参与 `decide()` 的判活。判活仍只认「锁 + 进程」—— 网络抖动、日志停写、
    psutil 缺位都不该让守护误判死而拉起第二份实例（双跑比不跑更坏）。
    它治的是**诊断假绿**：旧 verdict 只有「ALIVE：锁被持 + PID=…」，于是
    「CI 排队」被误读成「runner 死了、要重新注册」，来回折腾了几轮。
    两项都按「未能判定」兜底，绝不冒充「没有」。
    """
    log_txt = "daemon 日志新鲜度未能判定"
    try:
        log_path = os.path.join(instance_dir, "daemon.err.log")
        size = os.path.getsize(log_path)
        age_h = max(0.0, (time.time() - os.path.getmtime(log_path)) / 3600.0)
        if size == 0:
            # 2026-11-06 实测：该实例以 detached 方式启动时 act_runner 不写本地 stderr，
            # 文件会被创建但恒为 0 字节。此时「mtime 很新」会被读成「日志正常」，
            # 是另一种假绿，必须单列一档，且不要写成「故障」。
            log_txt = "daemon.err.log 为空（该启动方式下不写本地日志，非故障）"
        elif age_h > BEHAVIOR_LOG_STALE_HOURS:
            log_txt = f"daemon.err.log {age_h:.1f}h 未更新（可观测性缺口）"
        else:
            log_txt = f"daemon.err.log {age_h:.1f}h 内有更新"
    except OSError:
        pass

    link_txt = "服务端连通未能判定"
    try:
        with open(os.path.join(instance_dir, ".runner"), encoding="utf-8") as fh:
            address = str(json.load(fh).get("address") or "")
        host = address.split("://", 1)[-1].split(":", 1)[0].split("/", 1)[0]
        import psutil
        hits = 0
        for pid in (pids if isinstance(pids, (list, tuple)) else []):
            try:
                conns = psutil.Process(int(pid)).net_connections(kind="tcp")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            hits += sum(1 for c in conns
                        if c.status == psutil.CONN_ESTABLISHED and c.raddr
                        and getattr(c.raddr, "ip", "") == host)
        link_txt = (f"到 {host} 的 Established 连接 {hits} 条（仍在通信）" if hits
                    else f"到 {host} 无 Established 连接")
    except ImportError:
        link_txt = "服务端连通未能判定（psutil 不可用）"
    except Exception as exc:  # noqa: BLE001 - 辅助证据不许把整轮守护带崩
        link_txt = f"服务端连通未能判定（{type(exc).__name__}）"

    return f"{link_txt}；{log_txt}（仅披露，不参与判活）"


def probe(instance_dir: str, exe_name: str = RUNNER_EXE) -> dict[str, object]:
    """把两条信号合成一份现场读数（`alive` / `split` / 两条各说什么）。

    另附第三信号 `behavior`：**只读披露**，不参与 `alive` / `decide()`。
    """
    lock = lock_signal(instance_dir)
    proc = process_signal(instance_dir, exe_name)
    lock_alive = lock["state"] == "HELD"
    proc_alive = bool(proc["pids"])
    usable = bool(lock["usable"]) and bool(proc["usable"])
    return {
        "lock": lock,
        "proc": proc,
        "lock_alive": lock_alive,
        "proc_alive": proc_alive,
        "alive": lock_alive or proc_alive,
        "split": lock_alive != proc_alive,
        "usable": usable,
        "behavior": behavior_signal(instance_dir, proc["pids"]) if proc_alive else "",
    }


# --------------------------------------------------------------------------- #
# 本仓真机批次互斥锁（推迟拉起，别把 CI 放进来撞正在跑的真机批次）
# --------------------------------------------------------------------------- #
def e2e_batch_busy(repo_dir: str) -> bool:
    """本仓 `logs/.e2e_batch.lock` 是否被占（与 `tests/_batch_lock.py` **同一把锁、同一段字节**）。

    做法是「试抢同一段字节锁 ⇒ 抢到了立刻放回去」。
    🔴 **字节段必须对得上**：批次侧 `BatchLock.acquire()` 是 `fh.seek(0)` 之后锁**第 0 字节**
    （`tests/_batch_lock.py:133-136`），而 `msvcrt.locking` 锁的是**当前文件指针**处那一段 ——
    本函数原先用 `"a+b"` 打开后直接锁（指针落在 EOF ⇒ 第 1 字节），与批次那一段**不重叠** ⇒
    批次明明在跑却恒答「空闲」，DEFER 这条红线**静默失效**（§165 上线当晚由独立复核抓出，
    并用真的 `BatchLock` 现场复现：持有中本函数答 `False`）。⇒ 现在显式 `seek(0)`，
    且测试那头的反向用例改用**真的** `BatchLock` 持有（自造一份抢法 = 下一个假绿源）。

    ⚠ 抢占窗口是微秒级：真机批次只在**开跑**那一刻抢这把锁，真撞上也是它按既有口径 rc=2
    响亮拒绝 ⇒ 人重跑一次即可，不改判据。
    """
    path = os.path.join(repo_dir, "logs", ".e2e_batch.lock")
    if not os.path.exists(path):
        return False
    try:
        fh = open(path, "a+b")
    except OSError:
        return True  # 打不开 ⇒ 当作「有人在用」，保守
    try:
        import msvcrt

        fh.seek(0)  # ← 与 BatchLock.acquire() 同一段（第 0 字节）；漏了就是恒「空闲」
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return True
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return False
    finally:
        fh.close()


# --------------------------------------------------------------------------- #
# 决策：纯函数，输入读数 + 状态 ⇒ 输出动作（判据都聚在这一处，变异只打这一处）
# --------------------------------------------------------------------------- #
def _start_ts(item: object) -> float | None:
    """一条 `starts` 记录里的时刻；形状不对 / 不是数 ⇒ `None`（**两处共用同一个谓词**）。

    ⚠ 「数窗口」与「剪窗口」必须用**同一把尺**（§165 独立复核抓的第 5 条）：原先 `recent_starts`
    认单元素 `[ts]`、而拉起路径的剪枝只认 `len>=2` ⇒ 同一份状态两处读出不一样，坏条目会在
    下一次真拉起时抛 `ValueError`/`TypeError` 把整轮带崩。
    """
    if isinstance(item, (list, tuple)) and item:
        ts = item[0]
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            return float(ts)
    return None


def recent_starts(state: dict[str, object], now: float) -> list[float]:
    """窗口内（`now - WINDOW_SECONDS` 之后）已发生的**尝试**时刻列表（含失败的尝试）。"""
    raw = state.get("starts") or []
    return [t for t in (_start_ts(x) for x in raw) if t is not None and now - t <= WINDOW_SECONDS]


def prune_starts(state: dict[str, object], now: float) -> list[list[object]]:
    """把 `starts` 剪到窗口内、且只留形状可认的条目（与 :func:`recent_starts` 同一条尺）。"""
    out: list[list[object]] = []
    for item in (state.get("starts") or []):
        ts = _start_ts(item)
        if ts is None or now - ts > WINDOW_SECONDS:
            continue
        pid = item[1] if isinstance(item, (list, tuple)) and len(item) >= 2 else None
        out.append([ts, pid])
    return out


def decide(
    reading: dict[str, object],
    state: dict[str, object],
    *,
    now: float,
    launcher_exists: bool,
    batch_busy: bool,
) -> tuple[str, str]:
    """给出本轮动作与理由。动作 ∈ {noop, defer, launch, stuck, refuse, probe-error}。

    顺序是刻意的：① **探测不可用** ⇒ 什么都不做；② **只要有任何一条信号说活** ⇒ 绝不动手
    （「不碰正在跑的实例」是最硬的一条，比「挂起」优先 —— 否则会出现「实例明明被人手工拉起来了、
    守护却还在报挂起」的陈旧读数）；③ 之后才轮到「我已经停手」（stuck）、「想拉但拉不了」
    （launcher 缺 / 批次占），最后是上限与冷却。
    """
    if not reading.get("usable"):
        return "probe-error", "两条信号至少一条不可用 ⇒ 不猜、不动作"
    if reading.get("alive"):
        bits = []
        if reading.get("lock_alive"):
            bits.append("锁被持")
        if reading.get("proc_alive"):
            bits.append("PID=%s" % ",".join(str(p) for p in reading["proc"]["pids"]))  # type: ignore[index]
        note = f" ⇒ {VERDICT_SPLIT}（两条不一致，仍按活处理：宁可不动）" if reading.get("split") else ""
        extra = reading.get("behavior")
        tail = f" · 行为证据：{extra}" if extra else ""
        return "noop", f"{VERDICT_ALIVE}：{' + '.join(bits)}{note}{tail}"
    if state.get("stuck"):
        return "stuck", f"已挂起（{state.get('stuck_reason') or '原因未记'}）⇒ 需人工 --ack"
    if not launcher_exists:
        return "refuse", "两条都说死，但 launcher 不存在 ⇒ 拉不起来，必须有人看"
    if batch_busy:
        return "defer", "本仓真机批次在跑 ⇒ 推迟拉起（下一轮再试）"
    hits = recent_starts(state, now)
    if len(hits) >= MAX_STARTS_IN_WINDOW:
        return "stuck", (
            f"{WINDOW_SECONDS // 60} 分钟内已重拉 {len(hits)} 次仍未活 ⇒ 停手（不再造"
            "无限重试的失效装置），需人工查 daemon 日志后 --ack"
        )
    if hits and now - max(hits) < MIN_INTERVAL_SECONDS:
        return "noop", f"冷却中（距上次拉起 {int(now - max(hits))}s < {MIN_INTERVAL_SECONDS}s）"
    return "launch", f"两条信号都说死（锁={reading['lock']['state']} · 进程=0）⇒ 拉起"  # type: ignore[index]


# --------------------------------------------------------------------------- #
# 留痕与状态（都写在实例目录里，随实例走；本仓 logs/ 不入库）
# --------------------------------------------------------------------------- #
def _stamp(now: float) -> str:
    """人读时间戳（本地时区，秒级）。"""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))


def append_log(path: str, line: str, *, now: float | None = None) -> bool:
    """追加一行留痕；超过 `LOG_MAX_BYTES` 就只保留尾部 `LOG_KEEP_BYTES`。返回是否写成。

    守护每天跑几百轮，**不能**把盘填满；也不能因为滚动而丢掉「最近发生了什么」。
    ⚠ 写不成**不许抛**（§165 独立复核抓到的那条）：留痕盘不可写 / 被别的句柄占着时，
    原先的 `open(...,"a")` 在 `save_state` 之前抛 OSError ⇒ 整轮崩掉、状态落不了盘
    （第一次 STUCK 就这样被吞掉）⇒ 现在把失败转成「打到 stderr + 返回 False」，
    让守护继续把状态写完。**留痕丢了可以补，判据状态丢了会继续拉起。**
    """
    text = f"[{_stamp(now if now is not None else time.time())}] {line}\n"
    try:
        size = os.path.getsize(path) if os.path.exists(path) else 0
        if size > LOG_MAX_BYTES:
            with open(path, "rb") as fh:
                fh.seek(max(0, size - LOG_KEEP_BYTES))
                tail = fh.read()
            # 落点多半在一行中间 ⇒ 丢掉半行，避免留下解码残块（读侧用 errors=replace，
            # 但没人该看到半个字）。
            cut = tail.find(b"\n")
            tail = tail[cut + 1:] if cut >= 0 else tail
            with open(path, "wb") as fh:
                fh.write("…（前面已滚动）…\n".encode("utf-8") + tail)
    except OSError:
        pass  # 滚动失败不影响追加
    try:
        with open(path, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(text)
        return True
    except OSError as exc:
        print("留痕写不进 %s（%s）⇒ 本轮只落状态" % (path, exc), file=sys.stderr)
        return False


def read_log_tail(path: str, lines: int = 12) -> list[str]:
    """读留痕末尾若干行（`--status` 用）；文件不存在返回空列表。"""
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return [ln.rstrip("\n") for ln in fh.readlines()][-lines:]


def load_state(path: str) -> dict[str, object]:
    """读状态文件；缺失/损坏 ⇒ 返回干净初值（**并保留原文件让人看**，见 save_state）。"""
    if not os.path.exists(path):
        return _fresh_state()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return _fresh_state()
    if not isinstance(data, dict):
        return _fresh_state()
    base = _fresh_state()
    base.update(data)
    return base


def _fresh_state() -> dict[str, object]:
    """状态初值：没拉过、没挂起。"""
    return {
        "schema": 1,
        "starts": [],
        "total_starts": 0,
        "stuck": False,
        "stuck_reason": "",
        "last_verdict": "",
        "last_check": 0,
    }


def save_state(path: str, state: dict[str, object]) -> None:
    """写状态文件（先写临时件再 `os.replace` ⇒ 崩溃不会留下半个 JSON）。

    ⚠ 临时件名**必须带 PID**（§165 独立复核抓的第三条）：固定名 `.tmp` 时，手跑的 `--once`
    与计划任务那一轮撞上（拉起后还要 sleep 复检 ⇒ 窗口有秒级）⇒ 两个写者交替覆同一个
    `.tmp` ⇒ 可能留下坏 JSON ⇒ `load_state` 回落干净初值 ⇒ `stuck`/`starts` **被静默清零**，
    「会停手」这条就没了。同名同 PID 才会自覆，跨进程各写各的 ⇒ `os.replace` 原子性才真成立。
    """
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.flush()
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# 动作：拉起（唯一有副作用的一步，且只会「多起一个进程」，不会动任何已有进程）
# --------------------------------------------------------------------------- #
def detached_argv(launcher: str) -> list[str]:
    """构造 detached 跑 launcher 的 argv（launcher 自己把输出接进 daemon 日志）。"""
    return ["cmd.exe", "/c", launcher]


def start_instance(
    instance_dir: str, launcher: str, *, spawn=None
) -> tuple[int | None, str]:
    """ detached 拉起 launcher；返回 `(pid 或 None, 说明)`。

    `spawn` 是为测试留的**唯一**注入口（默认 = 真的 `subprocess.Popen`，detached 进程组）。

    🔴 **2026-11-06 实测教训：不要从受管 shell（WorkBuddy / Git Bash 等）手动跑
    `--once` 去拉起实例。** Popen 不传 env ⇒ 会继承该 shell 的环境，其中
    `BASH_ENV`、导出的 `BASH_FUNC_rm` / `BASH_FUNC_unlink`、`MSYS*` 会一路传给
    cmd → gitea-runner → CI job 里的 bash。结果 job 里的 `rm` 变成宿主的安全删除垫片，
    `rm -rf C:/...` 直接报 `SAFE_DELETE_INVALID_PATH: embedded drive prefix is not allowed`，
    表现为**每个 run 都在 checkout 末尾 exit 1**（脚本本身早已 `· 检出成功`），
    而 runner 进程和锁一切正常 —— 极易被误判成代码或配置问题。
    正确做法：用计划任务触发（`schtasks /Run /TN GiteaRunnerGuard`），
    或从干净 cmd/PowerShell 启动；手动调试请在拉起后核对子进程环境里
    **没有** `BASH_FUNC_*` / `BASH_ENV` / `MSYS*`。
    """
    argv = detached_argv(launcher)
    target = spawn or (
        lambda a: subprocess.Popen(  # noqa: S603 - 固定 argv、无 shell、路径由调用方显式给定
            a,
            cwd=instance_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
        )
    )
    try:
        proc = target(argv)
    except (OSError, ValueError) as exc:
        return None, f"Popen 失败：{type(exc).__name__}: {exc}"
    return int(getattr(proc, "pid", 0) or 0), f"已交棒 launcher（cmd pid={getattr(proc, 'pid', '?')}）"


# --------------------------------------------------------------------------- #
# 一轮守护
# --------------------------------------------------------------------------- #
def run_once(
    instance_dir: str,
    launcher: str,
    repo_dir: str,
    *,
    exe_name: str = RUNNER_EXE,
    spawn=None,
    now: float | None = None,
    write: bool = True,
    confirm_seconds: float = CONFIRM_SECONDS,
) -> tuple[int, str, str]:
    """跑一轮守护：探测 ⇒ 决策 ⇒（只可能）拉起 ⇒ 留痕。返回 `(rc, action, reason)`。

    `spawn` / `now` / `confirm_seconds` 是为测试留的注入口 —— 决策与留痕全部走**真代码**，
    只有「交棒给 launcher」和「等多久复检」这两处可换（铁律 3：行为判据，不读源码字面）。
    """
    now = time.time() if now is None else now
    log_path = os.path.join(instance_dir, GUARD_LOG_NAME)
    state_path = os.path.join(instance_dir, STATE_NAME)
    state = load_state(state_path)

    reading = probe(instance_dir, exe_name)
    action, reason = decide(
        reading,
        state,
        now=now,
        launcher_exists=os.path.exists(launcher),
        batch_busy=e2e_batch_busy(repo_dir),
    )
    state["last_check"] = now
    state["last_verdict"] = f"{action}:{reason}"

    rc = {"noop": 0, "defer": 0, "stuck": 3, "probe-error": 2, "refuse": 4, "launch": 0}[action]

    if action == "noop" and reading.get("alive") and state.get("stuck"):
        # 实例又在线了（多半是人自己拉起来的）⇒ 「停手」这个状态已经过期，当场解除并留痕。
        # ⚠ 不清就会留下「runner 明明在跑、守护一直报挂起」的陈旧读数 —— 判据要跟着事实走。
        state["stuck"] = False
        state["stuck_reason"] = ""
        state["starts"] = []
        reason += " · 挂起自动解除（实例已在线）"

    if action == "launch":
        pid, note = start_instance(instance_dir, launcher, spawn=spawn)
        if pid is None:
            rc = 4
            # 🔴 **交棒失败也要计入窗口**（§165 独立复核抓的第 2 条）：原先只有成功才记，
            # 于是「launcher 存在但每次 Popen 都炸」（路径被改走 / 杀软拦 / cwd 没了）这一支
            # 每 5 分钟重试一次、**永远到不了上限** ⇒ 「会停手」只挡住了崩溃循环，没挡住坏拉起。
            state["starts"] = prune_starts(state, now) + [[now, None]]
            state["total_starts"] = int(state.get("total_starts") or 0) + 1
            reason = f"{reason} ⇒ 拉起失败（已计入窗口）：{note}"
        else:
            # 剪到窗口内（**连同各自 pid**，别把历史条目刷成本次那个）再追加本次；
            # 剪枝与数窗口共用 `prune_starts` / `_start_ts` 这一把尺。
            state["starts"] = prune_starts(state, now) + [[now, pid]]
            state["total_starts"] = int(state.get("total_starts") or 0) + 1
            reason = f"{reason} ⇒ {note}"
            if confirm_seconds > 0:
                time.sleep(confirm_seconds)
                after = probe(instance_dir, exe_name)
                reason += (
                    f" · 复检（{confirm_seconds:g}s 后）："
                    f"{after['lock']['state']} / PID={after['proc']['pids']}"  # type: ignore[index]
                )
    elif action == "stuck" and not state.get("stuck"):
        # 第一次判到「超上限」⇒ 把挂起落到状态里，此后每轮都只报不动作（停手是真的停手）。
        state["stuck"] = True
        state["stuck_reason"] = reason

    if write:
        append_log(log_path, reason, now=now)
        save_state(state_path, state)
    return rc, action, reason


def clear_stuck(instance_dir: str, *, write: bool = True) -> str:
    """人工确认过 ⇒ 解除挂起并清空窗口计数（`--ack`）。"""
    state_path = os.path.join(instance_dir, STATE_NAME)
    state = load_state(state_path)
    was = bool(state.get("stuck"))
    state["stuck"] = False
    state["stuck_reason"] = ""
    state["starts"] = []
    if write:
        save_state(state_path, state)
        append_log(os.path.join(instance_dir, GUARD_LOG_NAME),
                   f"ACK：人工确认，解除挂起（此前={'挂起中' if was else '本就未挂起'}）")
    return f"挂起已解除（此前={'挂起中' if was else '本就未挂起'}）；窗口计数清零"


# --------------------------------------------------------------------------- #
# 持锁桩（`--hold-lock`）：自检与测试用它**真**模拟一个活实例
# --------------------------------------------------------------------------- #
def hold_lock(path: str, seconds: float) -> None:
    """以「不共享」方式持有 `path` 若干秒，模拟 daemon 在跑时的那把句柄。

    ⚠ 这里用 `OPEN_ALWAYS`（可创建）而探测侧用 `OPEN_EXISTING`：桩要能在临时目录里造出现场。

    🔴 **短暂重试拿句柄**（2026-11-19 · §367）：批次内曾出现桩 `rc=1` —— `CreateFileW`
    在启动时撞上瞬时冲突（上一轮桩刚 `CloseHandle` 的尾巴 / 杀软扫描 / 同机其它进程短暂
    占用），拿不到独占句柄就抛错退出。原来的"一次失败即退出"把**可恢复的瞬时冲突**变成了
    **整条测试白等 30s 的假红**（现场 `state=FREE rc=1 等满 30s`）。这里改成有限次短重试，
    只重试 `ERROR_SHARING_VIOLATION` / `ERROR_ACCESS_DENIED` 这两类**可恢复**错误；其它错误
    （路径不存在、句柄真被长期占用）仍立即抛，不掩盖真实故障。重试窗口远小于测试的
    30s 等待预算，不会拖慢真正的失败路径。
    """
    handle = None
    last_err = 0
    for attempt in range(_HOLD_LOCK_RETRIES):
        handle = kernel32.CreateFileW(
            path, GENERIC_READ, 0, None, OPEN_ALWAYS, 0, None
        )
        if handle and handle != INVALID_HANDLE_VALUE:
            break
        last_err = _last_error()
        if last_err not in _HOLD_LOCK_RETRYABLE or attempt == _HOLD_LOCK_RETRIES - 1:
            raise OSError(last_err, f"桩拿不到独占句柄：{path}（重试 {attempt + 1} 次）")
        time.sleep(_HOLD_LOCK_RETRY_GAP)
    try:
        time.sleep(seconds)
    finally:
        if handle and handle != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(handle)


def _stub_interpreter() -> str:
    """持锁桩要用**真实映像**跑，别经过 venv 的转接器。

    ⚠ §165 自检实测踩过：`sys.executable` 指向 `.venv\\Scripts\\python.exe`，那是个
    **转接器** —— 它会再开一层真正干活的子进程。于是 `terminate()` 只杀到转接器，
    锁还握在孙进程手里 ⇒ 自检读到「退出后仍 HELD」。`_base_executable` 就是那层真映像。
    """
    return os.path.abspath(getattr(sys, "_base_executable", None) or sys.executable)


# --------------------------------------------------------------------------- #
# 持锁探针的结构化读数（§232 · 台账 A-26）
# ---------------------------------------------------------------------------
#: 探针的两个预算。**这两个数是 §232 后半动过的，动之前先取了三份实测**（口径照 §211 那次
#: 45⇒75：先量再动，不猜）：
#: ① 归因到手 —— run 2118 的红话自己说清了是 **②**：`returncode=None`（桩活着）而 8.03s 内
#:    **41 次轮询全是 `ABSENT`**（锁文件从没被创建）；测试侧同一族等满 **10.09s** 还是
#:    `state=FREE 存在=True rc=None` ⇒ CI 上是「子进程还活着，但十几秒都没走到 `CreateFileW`」。
#: ② 本机实测（`logs/_tmp/s232_measure.py`：n=8 空载 ‖ n=8 同时压契约段）落锁耗时**恒 0.21s**
#:    （= 一个轮询间隔）⇒ 本机与 CI 差 40 倍以上，「再跑一遍本机看看」这条路到此为止。
#: ③ 🔴 **真正的病灶不是预算太小，是这两个数原来配错了**：旧值 `持锁 6s < 等待 8s` ⇒
#:    桩只要在 6~8s 之间起来，它创建锁时**已经没有预算可读了**（等待窗口先到期）；测试侧同形
#:    （`_hold` 8s < `_wait` 10s）。⇒ 新值把不变式 **持锁 > 等待** 摆正：等待 30s
#:    （= 实测下限 10.09s 的三倍）‖ 持锁 45s。哪天再红，读数里的 `等待/预算` 与轮询次数会
#:    直接说「30s 也不够」，那时再抬 —— 而不是现在猜。
PROBE_HOLD_SECONDS = 45.0
PROBE_DEADLINE_SECONDS = 30.0
#: 子进程退出 → OS 真正收回句柄之间的容忍窗口（§165 实测踩过：不等它，
#: `TemporaryDirectory` 清理会撞 WinError 32 ⇒ 自检自己把临时目录留盘上）。
HANDLE_RELEASE_SECONDS = 5.0


def lock_probe(temp_root: str, *, hold_seconds: float = PROBE_HOLD_SECONDS,
               deadline_seconds: float = PROBE_DEADLINE_SECONDS,
               popener=subprocess.Popen) -> dict:
    """真起一个持锁子进程，把「等到了什么」交回成**结构化读数**（不判定、不抛、不打印）。

    为什么需要它（§232 · 台账 **A-26**）
    ------------------------------------
    CI 那一班红的时候，本文件只留下一句
    「真子进程持锁⇒HELD：得到 'ABSENT'」——可 **四种完全不同的原因在上面这句话里长得一模一样**：
    ① 子进程压根没起来（映像路径 / 权限 / 杀软当场拦）；② 起来了但没来得及创建锁文件（机器被压满、
    解释器冷启动慢）；③ 锁文件在，而探针读不到它（共享模式冲突 ⇒ `DENIED`，或竞态刚被删）；
    ④ 持锁桩自己失败（`hold_lock` 抛 ⇒ 进程已退出带 returncode）。
    ⇒ 本机四种形状都复现不出来，而每次红都要重新付一遍"三问 + 加载对照 + CI 同形复跑"的成本
    （§230 那一班就付了一次）。⇒ 这个函数把那四类各自**唯一**的证据一次取全：
    等待实测秒数 ‖ 子进程 pid 与 returncode（含启动即失败的异常文本）‖
    临时根与锁文件的绝对路径 + 锁文件到底存不存在 + `lock_signal` 的 winerror/usable ‖
    每一次轮询的 `(第几秒, 状态)` 序列。判定住在 `classify_probe()`，打印住在 `selftest()`。

    :param popener: 进程启动器，默认 `subprocess.Popen`；**测试用它喂一份假现场**
        （真红的时候是哪一类，就只能靠现场自己说；本机造不出那种时刻）。
    :return: 读数字典；`_child` 是那个子进程对象（Popen 或替身），由调用方负责收尾。
    """
    lk = os.path.join(temp_root, LOCK_NAME)
    t0 = time.time()
    info: dict = {
        "temp_root": temp_root, "lock_path": lk, "pid": None, "returncode": None,
        "start_error": None, "polls": [], "state": "ABSENT", "waited_s": 0.0,
        "exists": False, "winerror": None, "usable": True,
        "deadline_s": deadline_seconds, "hold_s": hold_seconds, "_child": None,
    }
    try:
        child = popener([_stub_interpreter(), os.path.abspath(__file__),
                         "--hold-lock", lk, "--seconds", str(hold_seconds)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
    except Exception as exc:  # noqa: BLE001 - ①「进程没起来」这一类必须被**记下来**而不是抛出
        info["start_error"] = "%s: %s" % (type(exc).__name__, exc)
        info["waited_s"] = round(time.time() - t0, 2)
        return info
    info["_child"] = child
    info["pid"] = getattr(child, "pid", None)
    sig: dict = {}
    while True:
        sig = lock_signal(temp_root)
        info["polls"].append([round(time.time() - t0, 2), sig.get("state")])
        if sig.get("state") == "HELD" or time.time() - t0 >= deadline_seconds:
            break
        time.sleep(0.2)
    info["state"] = sig.get("state", "ABSENT")
    info["winerror"] = sig.get("winerror")
    info["usable"] = sig.get("usable", True)
    info["exists"] = os.path.exists(lk)
    info["waited_s"] = round(time.time() - t0, 2)
    try:
        info["returncode"] = child.poll()
    except Exception as exc:  # noqa: BLE001 - 连 poll 都读不到 ⇒ 也归进「①没起来」那一类
        info["start_error"] = "poll 抛 %s: %s" % (type(exc).__name__, exc)
    return info


def classify_probe(info: dict) -> str:
    """把一份探针读数归成**四类之一**（次序即归因优先级，本机与 CI 用同一把尺子）。

    ⚠ 每条都控制在几十字以内：这一串是 `summarize_probe` 的**行首**，太长会把后面的
    pid/returncode/存在性挤出 pytest 的省略窗口（§232 实测：现场行的中段被 `...` 吃掉）。
    """
    if info.get("start_error"):
        return "① 进程没起来：%s" % info["start_error"]
    state = info.get("state")
    if state == "HELD":
        return "✔ 正常（等 %.2fs 时读到 HELD）" % info.get("waited_s", 0.0)
    rc = info.get("returncode")
    if rc is not None:
        return "④ 持锁桩自己退出 rc=%s 存在=%s ⇒ 查桩侧" % (rc, info.get("exists"))
    if not info.get("exists"):
        return ("② 起得慢/没建锁：桩仍活 pid=%s 轮询 %d 次全是 %s"
                % (info.get("pid"), len(info.get("polls", [])),
                   sorted({s for _t, s in info.get("polls", [])}) or ["(空)"]))
    if state == "DENIED":
        return ("③ 锁在而探针读不了 winerror=%s usable=%s ⇒ 挡在探针侧"
                % (info.get("winerror"), info.get("usable")))
    return "③′ 锁文件在而探针说 %s ⇒ 存在性与状态矛盾" % (state,)


def summarize_probe(info: dict, max_polls: int = 12) -> str:
    """一行话把四项诊断打全，**并把归因放在最前**。

    ⚠ 次序不是排版偏好：pytest 的失败行**过长会从中间省略**（实测：现场里 `信号={…}` 与
    `存在=` 两段被 `...` 吃掉，而 pid/returncode 在尾部幸存）⇒ 「最想说清的那一项」
    必须落在行首，路径落在行尾。junit 的 `<failure message>` 属性存全文，但 CI 里人读的是日志行。
    """
    polls = list(info.get("polls", []))
    shown = " ".join("%.2fs:%s" % (t, s) for t, s in polls[:max_polls])
    if len(polls) > max_polls:
        shown += " …(+%d 次)" % (len(polls) - max_polls)
    return ("归因：%s ‖ 等待 %.2fs / 预算 %.1fs ‖ pid=%s returncode=%s start_error=%s "
            "‖ 存在=%s winerror=%s usable=%s ‖ 轮询[%s] ‖ 锁文件=%s"
            % (classify_probe(info), info.get("waited_s", 0.0), info.get("deadline_s", 0.0),
               info.get("pid"), info.get("returncode"), info.get("start_error"),
               info.get("exists"), info.get("winerror"), info.get("usable"),
               shown or "空", info.get("lock_path")))


# --------------------------------------------------------------------------- #
# 判别力自检
# --------------------------------------------------------------------------- #
def selftest_problems() -> "tuple[list[str], dict[str, int], list[str]]":
    """跑全部判别格 ⇒ 返回 `(问题列表, 分组格数, 实测读数)`；问题列表为空 = 全绿。

    为什么把判定从打印里拆出来（§232 · 台账 **A-26**）
    --------------------------------------------------
    CI 红的那一班，这一层只把问题**打印**到 stdout，而 junit 只留
    `<failure message>` ⇒ 留档里能看到的只有「真子进程持锁⇒HELD：得到 'ABSENT'」一句，
    四类完全不同的原因（进程没起来 / 起得慢没建锁 / 锁在而读不了 / 桩自己退出）在这句话里
    **长得一模一样** —— 于是每次红都要重付一遍「三问 + 本机四形复现 + 同形复跑」。
    ⇒ 现在：判定与取证住在函数里（返回结构化问题，锁信号那几条自带 `summarize_probe` 的四项
    诊断），打印只是外面一层壳；测试直接断言这个列表并把**整个列表**写进 assertion message
    ⇒ 下一次红，诊断自己进 CI 日志，不需要我再猜。

    ⚠ 返回格数是**真跑过的格数**（分组统计）而不是字面量：旧版 PASS 那行写死「决策 7 格」
    而真值表是 8 格 —— 守卫自己的输出里躺着一个抄旧了的数（§232 自查抓到）。

    ⚠ 第三个返回值 `notes` 是**绿路径也要留下的实测读数**（§232 后半）：这两个预算以前只在
    失败时才被读到，于是「CI 上到底几秒落锁」这件事从来没有一份数据 —— 每次都是红了才去猜。
    现在 PASS 那行带着 `等待 X.XXs / 预算 Ys ‖ 持锁 Zs`，绿几班就把 CI 的分布攒出来了，
    下次再动这两个数就有依据（§211 的口径：**先量实测再动数**）。

    :return: `problems` 为空即无缺陷；`cells` 形如
        `{"决策真值表": 8, "锁信号": 3, "进程信号": 2}`，供打印层如实播报；
        `notes` 是信息性读数（不落判定），例如「真测：桩 0.21s 落锁（预算 30s ‖ 持锁 45s）」。
    """
    import tempfile

    problems: list[str] = []
    cells: dict[str, int] = {}
    notes: list[str] = []
    now = time.time()

    def note(group: str) -> None:
        cells[group] = cells.get(group, 0) + 1

    def check(group: str, name: str, got: object, want: object) -> None:
        note(group)
        if got != want:
            problems.append(f"{name}：得到 {got!r}，期望 {want!r}")

    # —— 决策真值表（不碰盘）——
    alive = {"usable": True, "alive": True, "split": False, "lock_alive": True,
             "proc_alive": True, "lock": {"state": "HELD"}, "proc": {"pids": [1]}}
    dead = {"usable": True, "alive": False, "split": False, "lock_alive": False,
            "proc_alive": False, "lock": {"state": "FREE"}, "proc": {"pids": []}}
    clean = _fresh_state()
    check("决策真值表", "活⇒不动", decide(alive, clean, now=now, launcher_exists=True, batch_busy=False)[0], "noop")
    check("决策真值表", "死⇒拉起", decide(dead, clean, now=now, launcher_exists=True, batch_busy=False)[0], "launch")
    check("决策真值表", "批次占⇒推迟", decide(dead, clean, now=now, launcher_exists=True, batch_busy=True)[0], "defer")
    check("决策真值表", "无 launcher⇒拒", decide(dead, clean, now=now, launcher_exists=False, batch_busy=False)[0], "refuse")
    check("决策真值表", "不可用⇒不动",
          decide({"usable": False, "alive": False, "lock": {"state": "DENIED"},
                  "proc": {"pids": []}}, clean, now=now,
                 launcher_exists=True, batch_busy=False)[0], "probe-error")
    flooded = {"starts": [[now - i * 700, 1] for i in range(MAX_STARTS_IN_WINDOW)]}
    flooded.update({k: v for k, v in clean.items() if k != "starts"})
    check("决策真值表", "超上限⇒停手", decide(dead, flooded, now=now, launcher_exists=True, batch_busy=False)[0], "stuck")
    check("决策真值表", "已挂起且仍死⇒不停试", decide(dead, {"stuck": True, "stuck_reason": "x"}, now=now,
                                                    launcher_exists=True, batch_busy=False)[0], "stuck")
    check("决策真值表", "已挂起但实例在线⇒不动手（优先绝不碰活的）",
          decide(alive, {"stuck": True, "stuck_reason": "x"}, now=now,
                 launcher_exists=True, batch_busy=False)[0], "noop")

    # —— 锁信号：真子进程持锁 ⇒ HELD；子进程退出 ⇒ FREE；句柄在预算内真被 OS 收回 ——
    with tempfile.TemporaryDirectory() as td:
        info = lock_probe(td)
        note("锁信号")
        if info["state"] != "HELD":
            # 第一格带上四项诊断；后两格（退出⇒FREE / 句柄释放）在这一格失败时**无从比**，
            # 连带判红会把一条根因说成三条（§225「失败签名归类」的同族）。
            problems.append(
                "真子进程持锁⇒HELD：得到 %r，期望 'HELD' ‖ %s ‖ 后两格（退出⇒FREE / 句柄释放）"
                "本次无从比，不连带判红" % (info["state"], summarize_probe(info)))
        else:
            notes.append("真测：持锁桩 %.2fs 落锁（预算 %.1fs ‖ 持锁 %.1fs ‖ 轮询 %d 次）"
                         % (info["waited_s"], PROBE_DEADLINE_SECONDS, PROBE_HOLD_SECONDS,
                            len(info["polls"])))
            child = info.get("_child")
            if child is not None:
                try:
                    child.terminate()
                    child.wait(timeout=10)
                except Exception as exc:  # noqa: BLE001 - 收尾失败也是现场，不许把自检炸掉
                    problems.append("持锁桩收尾失败：%s: %s ‖ %s"
                                    % (type(exc).__name__, exc, summarize_probe(info)))
            check("锁信号", "子进程退出⇒FREE", lock_signal(td)["state"], "FREE")
            # ⚠ 进程退出到 OS 真正收回句柄之间有窗口：不等到「删得掉」就退出 with 块，
            #    TemporaryDirectory 的清理会撞 WinError 32（实测踩过，表现为自检自己把临时目录留盘上）。
            t_rel = time.time()
            deadline = t_rel + HANDLE_RELEASE_SECONDS
            released = False
            while time.time() < deadline:
                try:
                    os.unlink(info["lock_path"])
                    released = True
                    break
                except OSError:
                    time.sleep(0.1)
            note("锁信号")
            if released:
                notes.append("真测：退出到句柄可删 %.2fs（预算 %.1fs）"
                             % (time.time() - t_rel, HANDLE_RELEASE_SECONDS))
            else:
                problems.append(
                    "子进程退出 %g 秒后句柄仍未释放（判据与真实 OS 语义不符）‖ unlink 目标 %s ‖ %s"
                    % (HANDLE_RELEASE_SECONDS, info["lock_path"], summarize_probe(info)))

    # —— 进程信号：本实例目录里没有 runner ⇒ 必须说「没有」，且不能误报 ——
    with tempfile.TemporaryDirectory() as td:
        sig = process_signal(td, RUNNER_EXE)
        check("进程信号", "空目录⇒无 PID", sig["pids"], [])
        check("进程信号", "进程信号可用", sig["usable"], True)

    return problems, cells, notes


def selftest() -> int:
    """打印层：把 `selftest_problems()` 的读数转成退出码（判定不住在这一层）。"""
    problems, cells, notes = selftest_problems()
    census = " ‖ ".join(f"{g} {n} 格" for g, n in cells.items())
    for p in problems:
        print(f"  ✗ {p}")
    for n in notes:
        print(f"  · {n}")
    if problems:
        print(f"SELFTEST FAIL（{len(problems)} 条 ‖ 本次比过 {census}）")
        return 1
    print("SELFTEST PASS（%s ‖ %s）" % (census, " ‖ ".join(notes) or "(无实测读数)"))
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def default_repo_dir() -> str:
    """仓库根 = 本文件所在 `tools/` 的上一级。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_parser() -> argparse.ArgumentParser:
    """命令行：默认只读核查，动作全部要显式开关。"""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只读：打印现状与结论（默认，不写盘）")
    mode.add_argument("--once", action="store_true", help="跑一轮守护（计划任务用这条；会写留痕与状态）")
    mode.add_argument("--status", action="store_true", help="打印状态文件 + 留痕末尾若干行（只读）")
    mode.add_argument("--ack", action="store_true", help="人工确认过 STUCK ⇒ 解除挂起并清空窗口计数")
    mode.add_argument("--selftest", action="store_true", help="判别力自检（真子进程真持锁）")
    mode.add_argument("--hold-lock", metavar="PATH", help=argparse.SUPPRESS)
    parser.add_argument("--seconds", type=float, default=5.0, help="与 --hold-lock 搭配：持锁秒数")
    parser.add_argument("--instance-dir", default=DEFAULT_INSTANCE_DIR, help="runner 实例目录")
    parser.add_argument("--launcher", default="", help=f"launcher 路径（缺省 = <实例目录>\\{LAUNCHER_NAME}）")
    parser.add_argument("--repo-dir", default=default_repo_dir(), help="本仓根（用来查真机批次互斥锁）")
    parser.add_argument("--exe-name", default=RUNNER_EXE, help="进程信号要比的映像名")
    return parser


def main(argv: list[str] | None = None) -> int:
    """入口：见模块 docstring 的退出码表。"""
    args = build_parser().parse_args(argv)
    instance_dir = os.path.abspath(args.instance_dir)
    launcher = os.path.abspath(args.launcher or os.path.join(instance_dir, LAUNCHER_NAME))

    if args.hold_lock:
        hold_lock(os.path.abspath(args.hold_lock), max(0.1, args.seconds))
        return 0
    if args.selftest:
        return selftest()

    print(f"实例目录 = {instance_dir}")
    print(f"launcher = {launcher}（存在={'是' if os.path.exists(launcher) else '否'}）")
    print(f"本仓根   = {os.path.abspath(args.repo_dir)}")

    if not os.path.isdir(instance_dir):
        print("✗ 实例目录不存在 ⇒ 无法守护（不猜）")
        return 2

    if args.status:
        state = load_state(os.path.join(instance_dir, STATE_NAME))
        print("—— 状态 ——")
        print(json.dumps({k: v for k, v in state.items() if k != "starts"}, ensure_ascii=False, indent=1))
        print(f"窗口内重拉次数 = {len(recent_starts(state, time.time()))}")
        print("—— 留痕末尾 ——")
        for line in read_log_tail(os.path.join(instance_dir, GUARD_LOG_NAME), 12):
            print(f"  {line}")
        return 0

    if args.ack:
        print(clear_stuck(instance_dir))
        return 0

    if args.once:
        rc, action, reason = run_once(instance_dir, launcher, os.path.abspath(args.repo_dir),
                                      exe_name=args.exe_name)
        print(f"[ONCE] action={action} rc={rc}")
        print(f"       {reason}")
        return rc

    # 默认 / --check：只读核查（写盘与动作都要显式开关）
    reading = probe(instance_dir, args.exe_name)
    state = load_state(os.path.join(instance_dir, STATE_NAME))
    action, reason = decide(
        reading, state, now=time.time(),
        launcher_exists=os.path.exists(launcher),
        batch_busy=e2e_batch_busy(os.path.abspath(args.repo_dir)),
    )
    lock = reading["lock"]  # type: ignore[assignment]
    proc = reading["proc"]  # type: ignore[assignment]
    print(f"信号A 互斥句柄 = {lock['state']}（winerror={lock['winerror']}）")
    print(f"信号B 实例进程 = {proc['pids'] or '无'}（扫描条目 {proc['scanned']}）")
    print(f"结论 action={action} · {reason}")
    if action == "launch":
        return 1
    return {"noop": 0, "defer": 0, "stuck": 3, "probe-error": 2, "refuse": 4}[action]


if __name__ == "__main__":
    raise SystemExit(main())
