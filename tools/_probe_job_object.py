# -*- coding: utf-8 -*-
"""M1-a 前置取证（§374）：win32job KILL_ON_JOB_CLOSE 是否覆盖孙进程。

手册 T13 / 路线图 M1-a 的骨架假设
--------------------------------
「超时关 Job 句柄 ⇒ OS 杀整棵树（WPS 及其子进程）⇒ 无孤儿 WPS」。

本机 2026-11-20 实测（pywin32 312 / Windows）：
  * 直接 ``AssignProcessToJobObject`` 进 Job 的进程：关句柄后被秒杀（~0.004s）✓
  * Python ``subprocess`` 创建的**孙进程**：**不在** ``JobObjectBasicProcessIdList`` 里，
    关句柄后**残留**（不得不手动 taskkill）⇒ "杀整树、无孤儿" 的承诺**不成立**。

这不是实验误差：Job 成员列表明确只列直接 assign 的父进程 PID。根因是 Windows Job 默认
不把后代进程自动纳入（需要子进程创建时带 Job 亲和 / 显式逐个 assign）。

用途
----
M1-a 若要把 KILL_ON_JOB_CLOSE 接进生产链，**必须**先解决孙进程归属；否则会得到
"看起来在管进程树、实际留孤儿 WPS"的假绿（本仓最忌讳）。本脚本把基石做成机器判据：
若将来输出显示"孙进程已被一并杀掉" ⇒ 环境/API 行为已变，可重新评估 M1-a。

安全边界
--------
只操作本脚本自己 fork 出的进程；精确 PID 匹配（tasklist CSV 第 2 列），``finally`` 兜底
清理，**绝不碰 WPS 或任何用户进程**。非 Windows ⇒ SKIP(2)。

用法::

    py -3 -X utf8 tools/_probe_job_object.py            # 取证
    py -3 -X utf8 tools/_probe_job_object.py --selftest # 自检（含判别力）
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MARK = str(ROOT / "logs" / "_tmp" / "job_probe_gc.txt")
CHILD_SLEEP = 60


def _win():
    """延迟导入 Windows 专用模块；非 Windows 返回 None。"""
    if os.name != "nt":
        return None
    try:
        import win32api
        import win32con
        import win32job
    except ImportError:
        return None
    return win32api, win32con, win32job


def pid_alive(pid: int) -> bool:
    """精确匹配 tasklist CSV 第 2 列（子串匹配会把 PID 当别人的尾数，假绿）。"""
    out = subprocess.run(["tasklist", "/NH", "/FO", "CSV"], capture_output=True,
                         encoding="gbk", errors="replace").stdout
    return any(r and len(r) > 1 and r[1].strip() == str(pid)
               for r in csv.reader(io.StringIO(out)))


def _kill(pid: int) -> None:
    if pid_alive(pid):
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, timeout=15)


def probe() -> dict[str, object]:
    """跑一次完整取证；返回值含每个环节的实测读数，调用方据此判定。"""
    w = _win()
    if w is None:
        return {"supported": False}
    win32api, win32con, win32job = w
    if os.path.exists(MARK):
        os.remove(MARK)

    # 孙进程：立即写标记（证明它确已启动），然后长睡
    grandchild_code = (
        "import time\n"
        "open(%r,'w').write('alive')\n" % MARK
        + "time.sleep(%d)\n" % CHILD_SLEEP
    )
    # 父进程：起孙进程、打印其 PID、长睡
    parent_code = (
        "import subprocess,sys,time\n"
        "c=subprocess.Popen([sys.executable,'-c',sys.argv[1]])\n"
        "print(c.pid,flush=True)\n"
        "time.sleep(%d)\n" % CHILD_SLEEP
    )

    parent = subprocess.Popen([sys.executable, "-c", parent_code, grandchild_code],
                              stdout=subprocess.PIPE, text=True)
    grandchild = 0
    parent_h = None
    job_h = None
    try:
        grandchild = int(parent.stdout.readline().strip())
        job_h = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(
            job_h, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        win32job.SetInformationJobObject(
            job_h, win32job.JobObjectExtendedLimitInformation, info)

        parent_h = win32api.OpenProcess(
            win32con.PROCESS_TERMINATE | win32con.PROCESS_SET_QUOTA,
            False, parent.pid)
        win32job.AssignProcessToJobObject(job_h, parent_h)
        win32api.CloseHandle(parent_h)
        parent_h = None

        time.sleep(0.4)
        members = tuple(win32job.QueryInformationJobObject(
            job_h, win32job.JobObjectBasicProcessIdList))
        before = {"parent": pid_alive(parent.pid), "grandchild": pid_alive(grandchild),
                  "mark": os.path.exists(MARK), "job_members": members}

        t0 = time.time()
        win32api.CloseHandle(job_h)
        job_h = None
        time.sleep(0.6)
        after = {"parent": pid_alive(parent.pid), "grandchild": pid_alive(grandchild),
                 "kill_seconds": round(time.time() - t0, 3)}
        return {"supported": True, "parent_pid": parent.pid, "grandchild_pid": grandchild,
                "before": before, "after": after}
    finally:
        # 兜底清理：只杀自己 fork 的两个 PID，绝不碰其它进程
        if job_h is not None:
            try:
                win32api.CloseHandle(job_h)
            except Exception:  # noqa: BLE001
                pass
        if parent_h is not None:
            try:
                win32api.CloseHandle(parent_h)
            except Exception:  # noqa: BLE001
                pass
        try:
            parent.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        for pid in (grandchild, parent.pid):
            _kill(pid)
        try:
            parent.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass


def report(r: dict[str, object]) -> list[str]:
    """把实测读数翻成人话，并返回"发现偏离预期"的判红项（环境变了才红）。"""
    if not r.get("supported"):
        print("  SKIP：非 Windows 或 win32job 不可用 ⇒ 未取证（不是通过）")
        return []
    before = r["before"]  # type: ignore[index]
    after = r["after"]    # type: ignore[index]
    print("  父进程 pid=%s  孙进程 pid=%s" % (r["parent_pid"], r["grandchild_pid"]))
    print("  关句柄前：父活=%s 孙活=%s 孙标记=%s Job成员=%s" %
          (before["parent"], before["grandchild"], before["mark"],
           before["job_members"]))
    print("  关句柄后：父活=%s 孙活=%s 用时=%ss" %
          (after["parent"], after["grandchild"], after["kill_seconds"]))
    bad: list[str] = []
    if not before["parent"] or not before["grandchild"] or not before["mark"]:
        bad.append("样本未正确起效（父/孙/标记未全就绪）⇒ 本次取证无效")
    if r["parent_pid"] not in before["job_members"]:  # type: ignore[operator]
        bad.append("父进程不在 Job 成员列表 ⇒ assign 失败，取证无效")
    if r["grandchild_pid"] in before["job_members"]:  # type: ignore[operator]
        bad.append("⚠ 环境行为已变：孙进程现在自动进入 Job ⇒ M1-a 基石可能成立，请重新评估")
    if after["parent"]:
        bad.append("直接子进程未被 KILL_ON_JOB_CLOSE 杀掉 ⇒ 基石失效")
    if not after["grandchild"]:
        bad.append("⚠ 环境行为已变：孙进程现在随 Job 一起被杀 ⇒ M1-a 基石可能成立，请重新评估")
    if not bad:
        print("  结论：KILL_ON_JOB_CLOSE 只杀**直接 assign** 的进程，孙进程残留 ⇒ "
              "手册 T13「杀整树无孤儿」不成立；M1-a 接入前必须解决孙进程归属。")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="win32job 杀进程树前置取证（§374）")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    r = probe()
    if not r.get("supported"):
        report(r)
        return 2
    bad = report(r)
    if args.selftest:
        # 自检：报告里"孙进程残留"是预期发现，不判红；只有"环境行为变"或"样本无效"才红。
        # 另核一条判别力：pid_alive 对不存在的 PID 必须为 False（防子串/恒真假绿）。
        if pid_alive(2147483647):
            bad.append("pid_alive 对不存在的 PID 返回 True（匹配器失牙）")
        print("----- 自检：%s -----" % ("FAIL" if bad else "PASS（取证链有效）"))
    for line in bad:
        print("  FAIL " + line)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
