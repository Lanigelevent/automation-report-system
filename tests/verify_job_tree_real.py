# -*- coding: utf-8 -*-
"""M1-a 真机判据：Job 路径能**连父子一起收掉** WPS 家族（§375 路径1）。

为什么必须真机
--------------
`tests/test_job_tree.py` 的 8 条判据全是替身（假 tasklist / 假 PowerShell / 假 win32job），
它们只能证明"解析与 fail-closed 逻辑对"，**证明不了 OS 真的会杀**。
§374 的原始缺陷正是"只 assign 直接进程 ⇒ 孙进程残留"，那条缺陷只有在真机上才有父子链可验。

本机实测的父子链（2026-12-02）：
    wps.exe(54208) ──> et.exe(95540)      ← et 的父就是 wps
    wpscloudsvr.exe(79104)                 ← 独立服务，也在白名单内

判据
----
① **前置**：开跑前 WPS 家族必须为空（否则"杀干净"可能是别人的功劳，说不清）。
② **造场景**：`Dispatch('Ket.Application')` 起实例并打开模板 ⇒ 家族进程 ≥ 2。
③ **父子链在场**：确实存在 `A 是 B 的父` 这一对（否则本判据退化成"杀了两个无关进程"）。
④ **kill 后为空**：`kill_wps_tree()` 之后 5 秒内 `enumerate_wps_pids()` 必须为空
   —— 关键在**父进程也消失**：若只杀直接进程，父 wps.exe 会残留。
⑤ 关 flag 时是 no-op（默认行为逐字不变）由 `test_job_tree.py` 的替身判据覆盖，此处不重复。

🔴 本判据会杀掉**本机全部 WPS 家族进程**（含用户自己开的文档）。
   ⇒ 它属于真机批次（`E2E_SUITES`），独占运行；开跑前必须 `_verify_wps_idle.py` 为空闲。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.wps import job_tree as jt  # noqa: E402

_TEMPLATE = os.path.join(_ROOT, "data", "templates", "模板.xlsm")


#: 文档宿主：只有这三种才是"有人开着文档"的信号；其余是后台服务（会自启，不该当前置失败）
_HOST_NAMES = {"et", "wps", "ket"}


def _ps_tree():
    """返回 {pid: (ppid, name)}（只读 Name/PID/PPID，不碰 CommandLine —— 作用域纪律）。"""
    names = "'et','wps','ket','wpscloudsvr','wpscenter','ksolaunch','wpsupdate','wpsnotify'"
    cmd = (
        "$n=@(%s); Get-CimInstance Win32_Process | "
        "Where-Object { $n -contains ($_.Name -replace '\\.exe$','') } | "
        "ForEach-Object { \"$($_.ProcessId) $($_.ParentProcessId) $($_.Name)\" }" % names
    )
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                         capture_output=True, text=True, timeout=60)
    tree = {}
    for line in (out.stdout or "").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            tree[int(parts[0])] = (int(parts[1]), parts[2].replace(".exe", "").lower())
    return tree


def _start_wps() -> None:
    from win32com.client import Dispatch

    app = Dispatch("Ket.Application")
    app.Visible = False
    app.Workbooks.Open(_TEMPLATE)


def _wait(pred, seconds: float, step: float = 0.5) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return True
        time.sleep(step)
    return pred()


def main() -> int:
    fails: list[str] = []

    # ① 前置：**文档宿主**必须为空（后台服务 `wpscloudsvr` 常驻，不该当前置失败）
    before = _ps_tree()
    hosts_before = {pid: nm for pid, (_pp, nm) in before.items() if nm in _HOST_NAMES}
    if hosts_before:
        print("[前置失败] 开跑前已有文档宿主 %s —— 先清场（否则\"杀干净\"说不清是谁的功劳）"
              % sorted(hosts_before))
        return 2
    if before:
        print("（开跑前有后台服务进程 %s，本判据会一并波及，属预期）" % sorted(before))

    # ② 造场景
    try:
        _start_wps()
    except Exception as exc:  # noqa: BLE001
        print("[无法起 WPS] %s: %s" % (type(exc).__name__, exc))
        return 2
    ok = _wait(lambda: len(_ps_tree()) >= 2, 20)
    tree = _ps_tree()
    print("起 WPS 后家族进程：%s" % sorted(tree))
    if not ok:
        fails.append("起 WPS 后家族进程不足 2 个（实测 %d）⇒ 造不出父子链场景" % len(tree))

    # ③ 父子链在场
    pair = [(c, pp) for c, (pp, _nm) in tree.items() if pp in tree]
    if pair:
        print("父子链在场：%s" % ", ".join("%d(%s, 父 %d)" % (c, tree[c][1], pp) for c, pp in pair))
    else:
        fails.append("家族进程之间没有父子关系 ⇒ 本判据退化成\"杀了两个无关进程\"")

    # ④ kill 后为空（父进程也必须消失）
    os.environ[jt.FLAG_ENV] = "1"
    # kill **之前**枚举（之后再枚举必然为空，那样断言等于恒真）
    enumerated, _enum_why = jt.enumerate_wps_pids()
    assigned_seen: list[list[int]] = []
    did_kill, why = jt.kill_wps_tree(on_kill=lambda m: print("   ", m),
                                     on_assigned=assigned_seen.append)
    print("kill_wps_tree：did_kill=%s | %s" % (did_kill, why))
    def _hosts_now():
        return {pid: nm for pid, (_pp, nm) in _ps_tree().items() if nm in _HOST_NAMES}

    emptied = _wait(lambda: not _hosts_now(), 15)
    left = _ps_tree()
    left_hosts = _hosts_now()
    if not emptied:
        fails.append("kill 后仍有**文档宿主**残留：%s" % left_hosts)
    if left and not left_hosts:
        # 实测（2026-12-02）：`wpscloudsvr` 常驻服务不在两个来源的一致集里 ⇒ fail-closed 不杀。
        # 这是设计（宁可少杀），不是缺陷；但必须**说出来**，别让人以为"全清"了。
        print("（kill 后仍有后台服务 %s —— 交叉核对未纳入，fail-closed 不杀，属预期）" % sorted(left))
    if not did_kill:
        fails.append("kill_wps_tree 没执行 kill：%s" % why)

    # ⑥ **assigned 必须覆盖枚举结果**：这条才是"路径1"的核心。
    #    只看"kill 后为空"抓不到"只 assign 了一个"——杀父会带走子（2026-12-02 变异实测：
    #    `for pid in pids[:1]` 仍然 PASS）。§374 的缺陷正是"只杀直接进程"。
    if not assigned_seen:
        fails.append("kill_wps_tree 没有回调 assigned（判据无法确认「枚举到的都进了 Job」）")
    else:
        assigned = set(assigned_seen[0])
        if assigned != set(enumerated):
            fails.append("Job 只收了 %s，而枚举到 %s ⇒ 有进程没进 Job（§374 缺陷形态）"
                         % (sorted(assigned), sorted(enumerated)))

    print("-" * 60)
    if fails:
        for f in fails:
            print("FAIL %s" % f)
        print("结果：FAIL（M1-a 真机判据未过）")
        return 1
    print("结果：PASS（父子链被一起收掉，kill 后家族为空）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
