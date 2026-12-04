# -*- coding: utf-8 -*-
"""打包产物启动冒烟（2026-09-02 v2）。

用途：确认 dist exe 能真正起来（而非进程存活但 GUI 未出现），并在结束后
**确认进程已释放文件**——2026-09-02 曾因残留进程占住 dist exe，导致下次打包
报 `PermissionError: [WinError 5]`。

## v2 修正：按进程名判定，而非 Popen().pid（关键）

v1 用 `subprocess.Popen(exe).pid` 作为被测 PID，据此枚举窗口——这是**错的**。

PyInstaller onefile 是双进程模型：

    父进程（bootloader）  解压到 _MEI*、持有 exe 文件锁、窗口只有
                          PyInstallerOnefileHiddenWindow（不可见）
      └ 子进程            加载 Python、创建 Tk 主窗口

`Popen()` 返回的是**父进程**。v1 因此永远只能看到那个不可见的隐藏窗口，
把好产物判成「GUI 未出现」。更糟的是：`proc.kill()` 只杀父进程，
子进程成为孤儿留在桌面 —— v1 每跑一次就泄漏一个 GUI 窗口。

v2 改为按**映像名**枚举进程，并对全部实例做窗口检查与清理。

## v3 修正：优雅关闭优先 + 兜底回收 _MEI*（2026-09-02）

v2 的收尾是 `taskkill /F`（TerminateProcess）——进程被瞬间抹掉，
bootloader 里「退出时删除 %TEMP%\\_MEI* 解压目录」的回收逻辑**根本没机会跑**，
于是每跑一次冒烟就泄漏一个 27 MB 的目录（历史累计 51 个 / 473 MB）。

v3 改为三级收尾：

  1. **优雅关闭**：向主窗口 PostMessage(WM_CLOSE)，等进程自然退出
     —— 让 PyInstaller 自己回收解压目录（真正的根因解法，不是打补丁）；
  2. **兜底强杀**：优雅关闭超时后才按进程名强杀（防孤儿 GUI 留在桌面）；
  3. **兜底回收**：只回收**本轮新出现**的 _MEI* 目录（启动前快照做差集），
     且逐个过三重校验（确属 PyInstaller / 不含用户文档 / 无进程占用）。
     用差集而非全量扫描，避免误删其他 PyInstaller 程序正在使用的目录。

## 检查项

  1. 启动后 N 秒内，是否出现「属于本 exe 任一进程」的可见主窗口；
  2. 若超时，dump 该 exe 全部进程的窗口快照（区分"慢"与"根本没起来"）；
  3. 结束后**按进程名清理全部实例**，验证 exe 不再被锁定；
  4. 验证未泄漏 _MEI* 解压目录。

运行： py -3 tools/_smoke_exe.py [等待秒数，默认 30]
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
import shutil
import subprocess
import sys
import time

import win32con
import win32gui
import win32process

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
from _cleanup_mei import verify_dir, mei_dirs  # noqa: E402

EXE = os.path.join(_ROOT, "dist", "监测数据自动添加工具.exe")
EXE_NAME = os.path.basename(EXE)
# 主窗口标题的判据：包含程序名即可，避免与未来文案微调耦合
# 【2026-09-02 UI 优化 P0-4】窗口标题统一为产品名「监测数据自动添加工具」
# （旧标题「监测表自动添加数据 · WPS 宏配置面板」已废弃）。标记取产品名本体，
# 与 exe 文件名一致，比旧文案更稳定；后续改 UI 文案时此处不需要再跟。
TITLE_MARK = "监测数据自动添加工具"
# 优雅关闭的最长等待（秒）；超时才降级为强杀
GRACE_TIMEOUT = 8.0


# --------------------------------------------------------------------- 进程
def _ps(arg):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", arg],
                       capture_output=True, text=True, encoding="utf-8")
    return r.stdout or ""


def procs_named(name):
    """所有映像名为 name 的 pid（onefile 的父进程与子进程映像名相同）。"""
    out = []
    for line in _ps("Get-CimInstance Win32_Process -Filter \"Name='%s'\" | "
                    "Select-Object -ExpandProperty ProcessId" % name).split():
        line = line.strip()
        if line.isdigit():
            out.append(int(line))
    return sorted(set(out))


def proc_table(name):
    """返回 [(pid, ppid, 映像名)]，用于观测 onefile 父子结构。"""
    out = []
    for line in _ps(
            "Get-CimInstance Win32_Process -Filter \"Name='%s'\" | "
            "ForEach-Object { \"$($_.ProcessId) $($_.ParentProcessId)\" }" % name
    ).splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            out.append((int(parts[0]), int(parts[1])))
    return out


def kill_pid(pid):
    subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --------------------------------------------------------------------- 窗口
def windows_of(pid):
    out = []

    def _cb(hwnd, _):
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return True
        if p != pid:
            return True
        try:
            out.append((hwnd, bool(win32gui.IsWindowVisible(hwnd)),
                        win32gui.GetClassName(hwnd), win32gui.GetWindowText(hwnd)))
        except Exception:
            pass
        return True

    win32gui.EnumWindows(_cb, None)
    return out


def main_windows(pids):
    """在给定 pid 集合中寻找可见且标题命中判据的主窗口。"""
    hits = []
    for p in pids:
        for hwnd, vis, cls, title in windows_of(p):
            if vis and title and TITLE_MARK in title:
                hits.append((p, hwnd, title))
    return hits


def is_locked(path):
    """用改名探测文件锁（比 open 可靠：任何句柄存在都会使 rename 失败）。"""
    probe = path + ".locktest"
    try:
        os.rename(path, probe)
        os.rename(probe, path)
        return False
    except Exception:
        try:
            if os.path.exists(probe):
                os.rename(probe, path)
        except Exception:
            pass
        return True


# ------------------------------------------------------- 收尾：优雅关闭 / 回收
def close_gracefully(pids, timeout=GRACE_TIMEOUT):
    """向主窗口发 WM_CLOSE，等进程自然退出。

    这是让 PyInstaller 自己回收 _MEI* 解压目录的**唯一**途径——
    TerminateProcess 会让回收逻辑彻底没机会执行。
    """
    sent = 0
    for p in pids:
        for hwnd, vis, _cls, title in windows_of(p):
            if vis and title and TITLE_MARK in title:
                try:
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                    sent += 1
                except Exception:
                    pass
    print("  已向 %d 个主窗口发送 WM_CLOSE，最多等 %.0fs ..." % (sent, timeout))
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.5)
        if not procs_named(EXE_NAME):
            print("  [%.1fs] 进程已自然退出（PyInstaller 有机会回收解压目录）"
                  % (timeout - (deadline - time.time())))
            return True
    print("  优雅关闭超时，降级为强杀")
    return False


def reclaim_mei(before):
    """只回收「本轮新出现」的 _MEI* 目录（差集），逐个过三重校验。"""
    after = set(mei_dirs())
    fresh = sorted(after - before)
    if not fresh:
        print("  _MEI* 新目录：0（无泄漏）")
        return 0

    freed, skipped = 0, []
    for d in fresh:
        ok, reason, size = verify_dir(d)
        if not ok:
            skipped.append((os.path.basename(d), reason))
            continue
        try:
            shutil.rmtree(d)
            freed += size
            print("  已回收 %s  %.1f MB" % (os.path.basename(d), size / 1048576.0))
        except Exception as e:
            skipped.append((os.path.basename(d), repr(e)))
    print("  _MEI* 新目录 %d 个，已回收 %s" % (len(fresh), "%.1f MB" % (freed / 1048576.0)))
    for name, why in skipped:
        print("    跳过 %s -> %s" % (name, why))
    return len(skipped)


# --------------------------------------------------------------------- 主流程
def main():
    wait = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    if not os.path.exists(EXE):
        print("FAIL 找不到产物：%s" % EXE)
        return 2
    print("exe : %s (%.2f MB)" % (EXE, os.path.getsize(EXE) / 1024 / 1024))

    prior = procs_named(EXE_NAME)
    if prior:
        print("WARN 启动前已存在 %d 个同名进程 %s，先清理" % (len(prior), prior))
        for p in prior:
            kill_pid(p)
        time.sleep(2)

    if is_locked(EXE):
        print("FAIL 启动前 exe 已被锁定，无法进行干净冒烟")
        return 2

    # 启动前快照：收尾时只回收「本轮新增」的 _MEI*，绝不动别人的
    mei_before = set(mei_dirs())

    proc = subprocess.Popen([EXE])
    print("已启动，Popen 返回 pid=%s（bootloader 父进程），最长等待 %.0fs ..."
          % (proc.pid, wait))

    hit = None
    waited = 0.0
    snapshot = {}
    table = []
    try:
        while waited < wait:
            time.sleep(1.0)
            waited += 1.0
            if proc.poll() is not None:
                print("  [%.0fs] 父进程已退出，退出码=%s —— 启动失败" % (waited, proc.returncode))
                break
            pids = procs_named(EXE_NAME)
            table = proc_table(EXE_NAME)
            snapshot = {p: windows_of(p) for p in pids}
            hits = main_windows(pids)
            if hits:
                hit = hits[0]
                print("  [%.0fs] 主窗口出现：pid=%s title=%r" % (waited, hit[0], hit[2]))
                break
            if int(waited) % 5 == 0:
                print("  [%.0fs] 尚无主窗口（同名进程 %d 个：%s）" % (waited, len(pids), pids))
    finally:
        print("")
        print("=== 进程树观测 ===")
        if table:
            parent = proc.pid
            for pid, ppid in table:
                role = "父(bootloader)" if pid == parent else (
                    "子" if ppid == parent else "孤儿/其他")
                print("  pid=%-8s ppid=%-8s %s" % (pid, ppid, role))
        else:
            print("  （未取到进程表）")

        print("")
        print("=== 收尾（优雅关闭 → 强杀 → 回收 _MEI*）===")
        # ① 优雅关闭：给 PyInstaller 自己回收解压目录的机会（根因解法）
        graceful = close_gracefully(procs_named(EXE_NAME))
        # ② 兜底强杀：防孤儿 GUI 留在桌面
        for p in procs_named(EXE_NAME):
            kill_pid(p)
        time.sleep(2)
        left = procs_named(EXE_NAME)
        print("  残留进程：%s" % (left if left else "无（正常）"))
        locked = is_locked(EXE)
        print("  exe 被锁定：%s" % ("是（下次打包会 WinError 5）" if locked else "否（正常）"))
        # ③ 兜底回收：只动本轮新增的
        print("  解压目录回收：")
        leak = reclaim_mei(mei_before)
        clean = (not left) and (not locked) and (leak == 0)
        if not graceful:
            print("  提示：优雅关闭未生效（窗口未响应 WM_CLOSE），已靠强杀+回收兜底")

    print("")
    if not hit:
        print("=== 该 exe 全部进程的窗口快照 ===")
        for p, wins in snapshot.items():
            print("  pid=%s  窗口数=%d" % (p, len(wins)))
            for hwnd, vis, cls, title in wins:
                print("      hwnd=%-10s visible=%-5s cls=%-30s title=%r"
                      % (hwnd, vis, cls, title))
        if not snapshot:
            print("  （无）")
        print("")
        print("----- 结果：FAIL（GUI 未出现）-----")
        return 1

    print("----- 结果：PASS（GUI 正常：%s）-----" % hit[2])
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
