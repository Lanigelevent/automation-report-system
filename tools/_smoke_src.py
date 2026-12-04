# -*- coding: utf-8 -*-
"""源码直跑冒烟（2026-09-02）：区分「代码回归」与「打包问题」。

用法：
  py -3 tools/_smoke_src.py [等待秒数，默认 15]

与 tools/_smoke_exe.py 完全同构，只是把被测对象从 dist exe 换成
`py -3 src/app.py`。若源码直跑能出窗口而 exe 不能，问题在打包；
若两边都不能，问题在代码（与打包无关）。
"""
# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import os
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
APP = os.path.join(_ROOT, "src", "app.py")


def windows_of(pid):
    import win32gui
    import win32process
    out = []

    def _cb(hwnd, _):
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return True
        if p != pid:
            return True
        try:
            title = win32gui.GetWindowText(hwnd)
            cls = win32gui.GetClassName(hwnd)
            vis = bool(win32gui.IsWindowVisible(hwnd))
        except Exception:
            return True
        out.append((hwnd, vis, cls, title))
        return True

    win32gui.EnumWindows(_cb, None)
    return out


def pid_alive(pid):
    try:
        import win32process
        return pid in win32process.EnumProcesses()
    except Exception:
        return False


def main():
    wait = float(sys.argv[1]) if len(sys.argv) > 1 else 15.0
    py = sys.executable
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(_ROOT, "src")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    print("cmd : %s %s" % (py, APP))

    proc = subprocess.Popen([py, APP], cwd=_ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print("已启动，pid=%s，最长等待 %.0fs ..." % (proc.pid, wait))

    visible_title = None
    waited = 0.0
    snapshot = []
    out_buf = []
    try:
        while waited < wait:
            time.sleep(1.0)
            waited += 1.0
            # 非阻塞抽干输出（Windows 下用 peek + read1 不可靠，改为读全部已有字节）
            if proc.poll() is not None:
                print("  [%.0fs] 进程已退出，退出码=%s" % (waited, proc.returncode))
                break
            try:
                snapshot = windows_of(proc.pid)
            except Exception as e:
                print("  窗口枚举异常：%s" % e)
                continue
            vis = [w for w in snapshot if w[1] and w[3]]
            if vis:
                visible_title = vis[0][3]
                print("  [%.0fs] 主窗口出现：%r" % (waited, visible_title))
                break
            if int(waited) % 5 == 0:
                print("  [%.0fs] 尚无可见主窗口（该 PID 顶层窗口 %d 个）" % (waited, len(snapshot)))
    finally:
        print("")
        print("=== 终止 ===")
        try:
            proc.kill()
        except Exception:
            pass
        time.sleep(2)
        if pid_alive(proc.pid):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(2)
        print("  进程残留：%s" % ("是（异常）" if pid_alive(proc.pid) else "否"))

    print("")
    if not visible_title:
        print("=== 该 PID 下全部顶层窗口快照 ===")
        for hwnd, vis, cls, title in snapshot:
            print("  hwnd=%-10s visible=%-5s cls=%-28s title=%r" % (hwnd, vis, cls, title))
        if not snapshot:
            print("  （无）")
        print("")
        print("----- 结果：FAIL（源码直跑 GUI 也未出现）-----")
        return 1

    print("----- 结果：PASS（源码直跑 GUI 正常：%s）-----" % visible_title)
    return 0


if __name__ == "__main__":
    sys.exit(main())
