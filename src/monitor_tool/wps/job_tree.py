# -*- coding: utf-8 -*-
"""M1-a 路径1：WPS 家族进程树 Job 管控（维护者拍板「枚举全机 WPS 家族都 kill」）。

做什么
------
COM 调用超时后，不再只「放弃等待」，而是：
  ① 枚举**全机** WPS 家族进程（tasklist CSV 精确 PID + PowerShell Get-Process 交叉核对）；
  ② 创建带 ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` 的匿名 Job；
  ③ 逐个 ``AssignProcessToJobObject``；
  ④ 关 Job 句柄 ⇒ OS 秒级杀掉这些进程（含它们**当时**已派生的子进程）。

为什么先取证再实现
------------------
 实测已证实「只 assign 直接进程」不覆盖孙进程；路径1 在**超时那一刻**才枚举（已派生的孙进程也进清单）
⇒ 逐个 assign 后一并杀掉。手册 T13 的两处 API 错误（``CloseHandle`` 在 ``win32api``；``IsProcessInJob``）已纠正。

🔴 已知风险（维护者知情后仍选择本路径，必须显式开启 flag 才生效）
--------------------------------------------------------------
* ``wps.exe`` 是**共享宿主**：用户自己开的 WPS 文档与工具开的可能在同一进程。
  「枚举全机都 kill」会在超时时**连同用户未保存的文档一起杀掉** ⇒ 数据丢失风险。
* 因此本模块**默认不启用**（``WPS_JOB_KILL_ENABLED`` 未设/非 1 ⇒ 什么都不做）。
  升级后默认行为与旧版逐字一致；只有显式 ``WPS_JOB_KILL_ENABLED=1`` 才进入 kill 路径。
* 交叉核对 fail-closed：tasklist 与 Get-Process 结果不一致 ⇒ **不 kill**（防枚举错位杀错进程，
  这是项目记录过的真实假绿：自建 PROCESSENTRY32W 取回错位映像名恒判空闲）。

依赖方向（ADR-3）：只依赖 win32 三件套 + 标准库，**不 import** com_guard / run_core；由上层显式调用。
非 Windows / 模块缺失 ⇒ 显式返回不可用，绝不假绿。
"""
from __future__ import annotations

import csv
import io
import os
import subprocess
from typing import Callable

from monitor_tool.utils.applog import app_logger

# WPS 官方进程映像名白名单（与 wps_registry.WPS_IMAGE_NAMES 同源，此处内联是为了
# fail-closed：不依赖可能取不到的特征清单；新增进程要两处同步）。
WPS_IMAGE_NAMES = frozenset({
    "wps.exe", "et.exe", "wpp.exe", "wpspdf.exe", "wpsoffice.exe",
    "ksolaunch.exe", "ksomisc.exe", "wpscenter.exe",
    "promecefpluginhost.exe",
})
FLAG_ENV = "WPS_JOB_KILL_ENABLED"

# 可注入的探针（自检用合成输出，不碰真实进程）
TasklistFn = Callable[[], str]
PsListFn = Callable[[], str]


def _system32_exe(name: str) -> str:
    """系统目录下可执行文件的绝对路径（SEC-03）：防当前目录同名 exe 劫持 PATH 搜索。

    ⚠ ``powershell.exe`` 在 ``System32\\WindowsPowerShell\\v1.0\\``，不在 System32 根目录。
    """
    root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    if name.lower() == "powershell.exe":
        return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", name)
    return os.path.join(root, "System32", name)


def _default_tasklist() -> str:
    out = subprocess.run([_system32_exe("tasklist.exe"), "/NH", "/FO", "CSV"],
                         capture_output=True, encoding="gbk", errors="replace").stdout
    return out


def _default_ps_list() -> str:
    out = subprocess.run(
        [_system32_exe("powershell.exe"), "-NoProfile", "-Command",
         "Get-Process | Select-Object -ExpandProperty ProcessName"],
        capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    return out


def _parse_tasklist(text: str) -> dict[int, str]:
    """tasklist CSV → {pid: image}；精确取第 2 列 PID，不按子串匹配。"""
    out: dict[int, str] = {}
    for row in csv.reader(io.StringIO(text or "")):
        if not row or len(row) < 2:
            continue
        image = row[0].strip().lower()
        try:
            pid = int(row[1].strip())
        except ValueError:
            continue
        out[pid] = image
    return out


def _parse_ps_names(text: str) -> set[str]:
    """PowerShell Get-Process ProcessName 列表 → 小写名字集合（注意不含 .exe）。"""
    return {line.strip().lower() for line in (text or "").splitlines() if line.strip()}


def enumerate_wps_pids(*, tasklist: TasklistFn | None = None,
                       ps_list: PsListFn | None = None) -> tuple[list[int], str]:
    """枚举全机 WPS 家族 PID。

    返回 ``(pid列表, 说明)``。两来源交叉核对：tasklist 命中的进程，其映像名（去 .exe）
    必须能在 PowerShell 名字集合里找到；任一来源取不到 / 不一致 ⇒ 返回空列表 + 原因
    （fail-closed，绝不把"枚举失败"当成"没有 WPS 进程可杀"然后继续）。
    """
    try:
        rows = _parse_tasklist((tasklist or _default_tasklist)())
    except Exception as exc:  # noqa: BLE001 - 探针失败 = 未核查
        return [], "tasklist 失败：%r ⇒ 不 kill（未核查）" % exc
    try:
        ps_names = _parse_ps_names((ps_list or _default_ps_list)())
    except Exception as exc:  # noqa: BLE001
        return [], "Get-Process 失败：%r ⇒ 不 kill（未核查）" % exc
    if not ps_names:
        return [], "Get-Process 返回空 ⇒ 交叉核对不可用，不 kill"

    matched: list[int] = []
    for pid, image in sorted(rows.items()):
        if image not in WPS_IMAGE_NAMES:
            continue
        stem = image[:-4] if image.endswith(".exe") else image
        # 交叉核对：PS 名字集合里必须有它（PS 给的是 ProcessName，无 .exe）
        if stem not in ps_names:
            return [], ("PID %d 映像 %s 在 Get-Process 中不存在 ⇒ 两来源不一致，"
                        "不 kill（枚举错位保护）" % (pid, image))
        matched.append(pid)
    if not matched:
        return [], "两来源核对通过，但无 WPS 家族进程 ⇒ 无需 kill"
    return matched, "枚举到 %d 个 WPS 家族 PID：%s" % (len(matched), matched)


def job_enabled() -> bool:
    """显式 flag 才启用；未设 / 非 1 ⇒ 默认关（行为零变化）。"""
    return os.environ.get(FLAG_ENV, "") == "1"


def _win():
    """取 win32 三件套；非 Windows / 未安装 pywin32 ⇒ 返回 None（调用方据此 no-op）。"""
    if os.name != "nt":
        return None
    try:
        # ADR-3-lazy: win32 仅在真 Windows 清场路径需要；模块加载期导入会让非 Windows/测试桩直接崩。
        import win32api  # ADR-3-lazy: 同上，win32 平台可选依赖
        import win32con  # ADR-3-lazy: 同上
        import win32job  # ADR-3-lazy: 同上
    except ImportError:
        return None
    return win32api, win32con, win32job


def kill_wps_tree(*, on_kill: Callable[[str], None] | None = None,
                  tasklist: TasklistFn | None = None, ps_list: PsListFn | None = None,
                  on_assigned: Callable[[list[int]], None] | None = None) -> tuple[bool, str]:
    """超时清场：枚举 → 建 Job → 逐个 assign → 关句柄杀树。

    返回 ``(是否执行了 kill, 说明)``。flag 关 / 非 Windows / 枚举失败 / 无目标 ⇒
    返回 ``(False, 原因)``，调用方据此如实记录"未 kill"，绝不冒充成功。
    """
    if not job_enabled():
        return False, "flag %s 未启用 ⇒ 沿用旧路径（仅放弃等待，不 kill）" % FLAG_ENV
    w = _win()
    if w is None:
        return False, "非 Windows 或 win32job 不可用 ⇒ 未 kill"
    win32api, win32con, win32job = w
    pids, why = enumerate_wps_pids(tasklist=tasklist, ps_list=ps_list)
    if not pids:
        return False, why
    if on_kill is not None:
        on_kill("🔴 [M1-a] 超时清场：将 kill 全机 WPS 家族 PID %s（含用户可能打开的文档）" % pids)

    job_h = None
    assigned: list[int] = []
    try:
        job_h = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(
            job_h, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        win32job.SetInformationJobObject(
            job_h, win32job.JobObjectExtendedLimitInformation, info)
        for pid in pids:
            hp = None
            try:
                hp = win32api.OpenProcess(
                    win32con.PROCESS_TERMINATE | win32con.PROCESS_SET_QUOTA,
                    False, pid)
                win32job.AssignProcessToJobObject(job_h, hp)
                assigned.append(pid)
            except Exception as exc:  # noqa: BLE001 - 单个进程 assign 失败不影响其它
                if on_kill is not None:
                    on_kill("  assign PID %d 失败：%r" % (pid, exc))
            finally:
                if hp is not None:
                    win32api.CloseHandle(hp)
        if on_assigned is not None:   # 判据要用它断言「assigned == 枚举到的」：杀父会带走子，看"消失"不够
            on_assigned(list(assigned))
        if not assigned:
            return False, "枚举到 %d 个但一个都 assign 失败 ⇒ 未 kill" % len(pids)
        members = tuple(win32job.QueryInformationJobObject(
            job_h, win32job.JobObjectBasicProcessIdList))
        if set(members) != set(assigned):
            return False, ("Job 成员 %s ≠ 已 assign %s ⇒ 归属不一致，放弃 kill"
                           % (members, assigned))
        win32api.CloseHandle(job_h)   # 关句柄 ⇒ OS 杀掉 Job 内全部进程
        job_h = None
        return True, "已 kill %d 个 WPS 进程：%s" % (len(assigned), assigned)
    finally:
        if job_h is not None:
            try:
                win32api.CloseHandle(job_h)  # 异常路径也关句柄，避免残留
            except Exception:  # noqa: BLE001
                pass


def selftest() -> list[str]:
    """离线自检：枚举判据 + flag + kill 链路；fail-closed 注入必须生效。"""
    bad: list[str] = []
    # 枚举：正例命中 / 形近不中 / Excel 不中 / PID 精确匹配（不子串）
    tl = ("wps.exe,\"1234\",Console\n"
          "et.exe,\"5678\",Console\n"
          "EXCEL.EXE,\"9012\",Console\n"
          "notwps.exe,\"3456\",Console\n"
          "wps.exe.bak,\"7890\",Console\n")
    ps = "wps\net\nexcel\nnotwps\nwps.exe.bak\n"
    got, _ = enumerate_wps_pids(tasklist=lambda: tl, ps_list=lambda: ps)
    if set(got) != {1234, 5678}:
        bad.append("枚举误判：期望 {1234,5678}，实际 %s" % got)
    # 独立断言：非 WPS 家族（Excel / 形近名）绝不能进 kill 名单。
    # 与上面的等值断言分开，任一条被摘掉另一条仍能守住白名单。
    if {9012, 3456, 7890} & set(got):
        bad.append("白名单失守：Excel/形近进程进了 kill 名单 %s" % got)
    # 交叉核对缺失 ⇒ fail-closed（返回空）
    got2, _ = enumerate_wps_pids(tasklist=lambda: tl, ps_list=lambda: "et\n")
    if got2:
        bad.append("两来源不一致却仍给出 PID：%s（应 fail-closed）" % got2)
    # tasklist 失败 ⇒ fail-closed
    def _boom() -> str:
        raise OSError("tasklist 挂了")
    got3, _ = enumerate_wps_pids(tasklist=_boom, ps_list=lambda: ps)
    if got3:
        bad.append("tasklist 失败却仍给出 PID：%s" % got3)
    # 空 PS ⇒ fail-closed
    got4, _ = enumerate_wps_pids(tasklist=lambda: tl, ps_list=lambda: "")
    if got4:
        bad.append("Get-Process 空却仍给出 PID：%s" % got4)
    # flag 闸：直接断言 job_enabled() 的真值表（不借 kill 的返回值间接测——
    # 那样 flag 恒开时若恰好 assign 失败，会假绿）。
    old = os.environ.get(FLAG_ENV)
    try:
        os.environ.pop(FLAG_ENV, None)
        if job_enabled():
            bad.append("flag 未设却报告已启用")
        os.environ[FLAG_ENV] = "0"
        if job_enabled():
            bad.append("flag=0 却报告已启用")
        os.environ[FLAG_ENV] = "1"
        if not job_enabled():
            bad.append("flag=1 却报告未启用")
        did2, _ = kill_wps_tree(tasklist=lambda: "", ps_list=lambda: ps)
        if did2:
            bad.append("flag 开但无目标却报告已 kill")
    finally:
        if old is None:
            os.environ.pop(FLAG_ENV, None)
        else:
            os.environ[FLAG_ENV] = old

    # 活体判据：真实 tasklist（GBK）必须能解析出唯一 PID，且不能全军覆没。
    # 合成样本只证明"逻辑对"，证明不了"对真实输出形态也有效"（红线 B）。
    try:
        real_rows = _parse_tasklist(_default_tasklist())
        if len(real_rows) < 10 or len(set(real_rows)) != len(real_rows):
            bad.append("真实 tasklist 解析异常：行数 %d（应 ≥10 且 PID 唯一）" % len(real_rows))
    except Exception as exc:  # noqa: BLE001
        bad.append("真实 tasklist 解析抛异常：%r" % exc)

    # 白名单与 wps_registry 同源：精确相等（多一个后台服务/少一个进程都算漂移）
    # ADR-3-lazy: re/Path 只在自检的白名单同源核对里用，非生产热路径。
    import re  # ADR-3-lazy: 仅自检
    from pathlib import Path  # ADR-3-lazy: 仅自检
    reg_file = Path(__file__).with_name("wps_registry.py")
    m = re.search(r'"WPS_IMAGE_NAMES": \(([^)]*)\)',
                  reg_file.read_text(encoding="utf-8"))
    listed = set(re.findall(r'"([^"]+\.exe)"', m.group(1))) if m else set()
    if not listed or jt_names() != listed:
        bad.append("WPS 白名单与 wps_registry 漂移：job_tree=%s registry=%s"
                   % (sorted(jt_names()), sorted(listed)))
    return bad


def jt_names() -> set[str]:
    """返回本模块白名单（供自检与守卫核对同源）。"""
    return set(WPS_IMAGE_NAMES)


def main() -> int:
    """命令行入口：跑离线自检并 print 结果，返回 0=PASS / 1=FAIL。"""
    problems = selftest()
    for p in problems:
        app_logger.info("  FAIL " + p)
    app_logger.info("----- 自检：%s -----" % ("FAIL" if problems else "PASS（判别力全过）"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
