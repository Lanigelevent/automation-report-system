"""真机外壳验证（2026-10-15 收口轮）：两项 GUI 交互修复 + WebView2 外壳启动。

此前登记为「须手跑 UAT」的两项 + 外壳真机启动，本轮在真机（本机 Win32 + 显示器在场）
上自动化回放，纳入 E2E 档（--with-e2e）。三段验证：

  A. Tk 拖放启用路径回放（UAT-D 双重缺陷修复，2026-10-03）：
     真 Tk Entry + `_enable_drop_target` → 窗口过程子类化必须**成功**
     （旧缺陷：wintypes 无 LRESULT → AttributeError 被吞 →「假成功」），
     且 64 位消息透传三件套声明正确（旧缺陷：每条消息 OverflowError）。
     实证手法：真窗口泵 50 轮消息 + 无失败留痕 + 子类化句柄存活。
     ⚠ 验证面是「启用路径 + 消息泵存活」，未构造 WM_DROPFILES 投递本体
     （需 GlobalAlloc + DROPFILES 结构，收益不抵复杂度；旧缺陷的根因点
     子类化存活已由 A2 判定）。

  B. 外壳真机启动（WebView2 渲染层）：子进程拉起 desktop_shell →
     真窗口出现 + 后端健康 + 「关闭保护接线失败」告警缺席。

  C. 运行中关窗保护接线 + 干净退出（UAT-C 修复回放，2026-10-03）：
     WM_CLOSE → closing 处理器接线生效（B 段已证）→ 无任务时不弹确认、
     几何保存走后台线程（不在 closing 线程读 win.x —— 死锁修复点）→
     进程 30s 内退 0 + window.json 落盘更新。

隔离声明：B/C 段以 `--wps simulated` 启动后端（不驱动真实 WPS）；
A 段只创建本测试自己的 Tk 控件，不触碰工具运行实例。
单实例互斥体：本脚本串行运行、退出前确认无残留进程。

运行： py -3 tests/verify_shell_real_machine.py        （真机手跑 / --with-e2e）
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "⇒/✓/✗" 这类字符会 UnicodeEncodeError ⇒ 脚本**崩在打印上**
# （而"崩"与"判红"不可分，真机套件会死在一个毫无信息量的位置）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # 启动期兜底，失败不影响脚本本身
    pass

import contextlib
import io
import os
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), os.path.join(_ROOT, "web"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web", "backend", "app"))
from netguard import open_guarded

_RESULTS: list[tuple[str, bool, str]] = []


def _record(name: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append((name, ok, detail))
    print("[%s] %s %s" % ("OK  " if ok else "FAIL", name, detail))


#: Windows 退出码 → 人话。**为什么补这张表**：2026-11-14 的整批里，本用例判红只报了
#: 一个裸数字 `rc=3762504530`，而事后查 **Application 事件日志与 WER 都没有本程序的
#: 任何记录**（唯一那份 WER 属于别的程序）⇒ 完全无法定性，只能靠重跑碰运气。
_EXIT_HINTS = {
    0xE0434352: "CLR/.NET 未处理异常（托管异常逃逸到进程退出；WebView2/WinForms 销毁期最常见）",
    0xC0000005: "访问违例（原生层崩溃）",
    0xC0000409: "Fail-Fast：栈缓冲溢出或 runtime 主动快速失败",
    0x80000003: "断点 / 断言（调试器或 runtime 主动中断）",
}


def _explain_exit_code(rc: int) -> str:
    """把 Windows 退出码翻成人话（按 32 位无符号查表；未登记的原样给十六进制）。"""
    u = rc & 0xFFFFFFFF
    hint = _EXIT_HINTS.get(u)
    return "%s ｜ 0x%08X" % (hint, u) if hint else "未登记的退出码 ｜ 0x%08X" % u


def _preserve_failure_output(out_path: str, rc: int, tail: int = 40) -> str | None:
    """把本次外壳的 stdout/stderr 另存一份并打印尾部，返回存档路径（失败返回 None）。

    为什么必须另存：``out_path`` 每轮都被覆盖 —— 整批里下一个用例一跑，唯一现场就没了
    （上一次那条 flake 正是这么丢的）。这里连**最后 ``tail`` 行**一起打到批次日志，
    这样即使没人去看文件，日志本身也带着上下文。
    """
    try:
        src = Path(out_path)
        if not src.is_file():
            return None
        stamp = time.strftime("%H%M%S")
        dst = Path(_ROOT) / "logs" / ("shell_fail_%08X_%s.txt" % (rc & 0xFFFFFFFF, stamp))
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        lines = dst.read_text(encoding="utf-8", errors="replace").splitlines()
        if lines:
            print("  ── 外壳输出最后 %d 行（已留存 %s）──" % (min(tail, len(lines)), dst.name))
            for ln in lines[-tail:]:
                print("   | " + ln[:200])
        return str(dst)
    except Exception as e:  # 取证尽力而为，绝不影响用例判定
        print("  !! 失败现场留存未成功：%r" % (e,))
        return None


# --------------------------------------------------------------------------- #
# A. Tk 拖放启用路径回放
# ---------------------------------------------------------------------------

def _replay_tk_drop(pump_raise=None):
    """A 段回放。返回 (warn, pump_err, subclass_ok)。

    pump_raise：判别力自检注入用（`--discriminate` 模式）—— 传入异常让消息泵
    第 3 轮抛出，验证 A3「泵异常判红」路径可达，排除恒真（验收 F5 深化）。
    """
    import tkinter as tk

    from monitor_tool.ui.widgets import _enable_drop_target

    root = tk.Tk()
    root.withdraw()
    try:
        entry = tk.Entry(root)
        entry.pack()
        root.update()
        buf = io.StringIO()
        pump_err = None
        try:
            with contextlib.redirect_stdout(buf):
                _enable_drop_target(entry, lambda p: None)
                for i in range(50):
                    if pump_raise is not None and i == 3:
                        raise pump_raise
                    root.update()
                    time.sleep(0.01)
        except Exception as e:      # 显式捕获：旧缺陷形态 OverflowError 必须判红而非崩栈
            pump_err = repr(e)
        return buf.getvalue(), pump_err, hasattr(entry, "_drop_new")
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def check_tk_drop() -> None:
    warn, pump_err, subclass_ok = _replay_tk_drop()
    _record("A1 拖放启用无失败留痕", "拖放启用失败" not in warn,
            warn.strip()[:120] or "（无警告输出）")
    _record("A2 窗口过程子类化成功", subclass_ok,
            "旧缺陷形态 = AttributeError 被吞（假成功）；新形态必须有 _drop_new 活引用")
    _record("A3 64 位消息透传无异常", pump_err is None,
            pump_err or "50 轮 update 泵消息零异常（旧缺陷形态：每条消息 OverflowError）")


# --------------------------------------------------------------------------- #
# B/C. 外壳真机启动 + 干净退出
# ---------------------------------------------------------------------------

def _window_by_title(title: str, timeout: float = 60.0):
    import win32gui

    hwnd = None
    deadline = time.time() + timeout
    while time.time() < deadline and hwnd is None:
        def cb(h, _l):
            nonlocal hwnd
            try:
                if win32gui.GetWindowText(h) == title and win32gui.IsWindowVisible(h):
                    hwnd = h
            except Exception:
                pass
            return True
        try:
            win32gui.EnumWindows(cb, None)
        except Exception:
            pass
        if hwnd is None:
            time.sleep(0.5)
    return hwnd


def _geometry_snapshot() -> tuple[str, float]:
    path = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                        "MonitorReportShell", "window.json")
    try:
        with Path(path).open("rb") as f:
            return f.read().decode("utf-8"), os.path.getmtime(path)
    except Exception:
        return "", 0.0


def check_shell_launch_and_close() -> None:
    import re

    import win32con
    import win32gui

    # 不做 `import desktop_shell`：那会连锁导入 backend 的 flask（只装在 venv）。
    # APP_TITLE 从源码解析，保持单一来源、不写死字符串。
    with (Path(_ROOT) / "web" / "desktop_shell.py").open(encoding="utf-8") as f:
        m = re.search(r'^APP_TITLE\s*=\s*"([^"]+)"', f.read(), re.MULTILINE)
    assert m, "desktop_shell.py 中未解析到 APP_TITLE"
    shell_title = m.group(1)

    venv_py = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
    if not os.path.exists(venv_py):
        _record("B0 venv 解释器在场", False, venv_py)
        return
    # B0' 单实例前置：若本机已有外壳实例在跑，子进程会被互斥体拦下（激活旧窗后
    # 退出）→ 无新窗口 → B1 假红。fail-fast 并告知原因，而不是让 B1/C 段莫名失败。
    existing = _window_by_title(shell_title, timeout=2.0)
    if existing is not None:
        _record("B0 无既有外壳实例", False,
                f"hwnd={existing}：请先关闭正在运行的「{shell_title}」再跑本验证"
                "（单实例互斥体会让子进程被拦下）。关闭方式：任务管理器按标题结束，"
                "或回到该窗口正常关闭")
        return
    geo_before, mtime_before = _geometry_snapshot()
    out_path = os.path.join(_ROOT, ".workbuddy", "qa3", "shell_launch_out.txt")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    # -u：子进程非 tty 时 print 块缓冲，「服务就绪：」会滞留缓冲区不落盘
    # 【2026-10-20 修 · 编码】本测试以 **UTF-8** 读外壳输出，但 Windows 上子进程
    # stdout 重定向到文件时默认用 **locale 编码（cp936）** ⇒ 「服务就绪：」永远匹配
    # 不上 ⇒ 整批里出现「窗口已出、就绪行找不到」的三连假红（B2/B2'/C1，7/10）。
    # 单独跑之所以绿，是因为调用方 shell 恰好设了 PYTHONIOENCODING=utf-8 ——
    # 这是**测试依赖调用环境**的缺陷，不是产品问题。这里显式给子进程钉死 UTF-8。
    _shell_env = os.environ.copy()
    _shell_env["PYTHONIOENCODING"] = "utf-8"
    _shell_env["PYTHONUTF8"] = "1"
    proc = subprocess.Popen(
        [venv_py, "-u", os.path.join(_ROOT, "web", "desktop_shell.py"),
         "--wps", "simulated"],
        cwd=_ROOT,
        # 句柄必须活到子进程退出（Popen 的 stdout 目标），不能用 with。
        stdout=Path(out_path).open("w", encoding="utf-8", errors="replace"),  # noqa: SIM115
        stderr=subprocess.STDOUT, env=_shell_env)
    try:
        hwnd = _window_by_title(shell_title, timeout=90)
        _record("B1 外壳窗口出现（WebView2 渲染层）", hwnd is not None,
                f"hwnd={hwnd}")
        health_ok = False
        api_401 = False
        base = None
        base_note = "（未解析到服务地址）"
        if hwnd is not None:
            # 等待「服务就绪」的窗口必须 > 外壳自身的 `wait_health` 上限 25s
            # （web/desktop_shell.py）；原 10s 在慢机器上会先于外壳放弃。
            # 放宽**只放宽前置等待**，不放宽任何判据：B2 仍要求 /healthz=200、
            # B2' 仍要求无凭证 401、C1 仍要求 WM_CLOSE 后 30s 内退出。
            deadline = time.time() + 35
            while time.time() < deadline and base is None:
                with Path(out_path).open(encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if line.startswith("服务就绪："):
                            base = line.split("：", 1)[1].strip()
                            break
                if base is None:
                    time.sleep(0.3)
            if base is None:
                # 诊断：把外壳自己的输出末几行带进判据详情，否则只剩一句
                # "未解析到服务地址"，排查还得手工复跑（本项目忌"无信息量判红"）。
                with Path(out_path).open(encoding="utf-8", errors="replace") as f:
                    _tail = [ln for ln in f.read().splitlines() if ln.strip()][-6:]
                base_note = "（未解析到服务地址；外壳输出末 %d 行：%s）" % (
                    len(_tail), " | ".join(_tail) or "空")
            else:
                base_note = base
            if base:
                # 【2026-10-20 修正】探针端点从 `/api/health` 换成 **`/healthz`**。
                # 原因：R4-1（2026-10-19）给本地 API 加了**凭证闸门** —— `/api/health`
                # 现在**必须带凭证**（`X-Api-Token` 头 / 凭证 cookie 二选一；
                # 查询串 token 已按 2026-10-30 P3 收口移除），
                # 不带就拿 401 ⇒ 本探针（不带凭证）自 R4-1 起**恒红**，是**过期判据**
                # （产品行为是对的：外壳自己探活时是**带凭证**打的 /api/health）。
                # `/healthz` 是 app 级、**免凭证**的健康端点 ⇒ 正好用来判"后端真的在服务"。
                try:
                    with open_guarded(base + "/healthz", timeout=5) as r:  # mimosa-ignore ssrf 本机自起后端（netguard 校验）
                        health_ok = (r.status == 200)
                except Exception:
                    health_ok = False
                # 反向补一条更强的：凭证闸门**必须**在工作（不带凭证的 /api/health 必 401）
                try:
                    with open_guarded(base + "/api/health", timeout=5) as r:  # mimosa-ignore ssrf 本机自起后端（netguard 校验）
                        api_401 = (r.status == 401)
                except urllib.error.HTTPError as exc:
                    api_401 = (exc.code == 401)
                except Exception:
                    api_401 = False
        _record("B2 后端健康检查可达（/healthz，免凭证）", health_ok, base_note)
        _record("B2' 凭证闸门在工作（无凭证的 /api/health 必须 401）", api_401,
                "R4-1（2026-10-19）本地 API 鉴权契约：不带凭证必须被拒")
        with Path(out_path).open(encoding="utf-8", errors="replace") as f:
            out_text = f.read()
        _record("B3 关闭保护接线无失败告警", "关闭保护接线失败" not in out_text,
                "全仓唯一吞掉安全特性的点必须可见（2026-10-04 R1 留痕）")
        # B3' 结构断言：接线代码在场（防生产文案漂移导致 B3 恒真 —— 判据双保险）
        with open(os.path.join(_ROOT, "web", "desktop_shell.py"),
                  encoding="utf-8") as f:
            shell_src = f.read()
        _record("B3' closing 接线代码在场（判据防文案漂移）",
                "window.events.closing += _on_closing" in shell_src,
                "文案改字即 B3 假绿；结构断言兜底")

        # C 段：WM_CLOSE → 干净退出
        if hwnd is not None and base:
            time.sleep(1.5)   # 让前端完成首帧，模拟真实用户关闭时机
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            try:
                rc = proc.wait(timeout=30)
                _record("C1 WM_CLOSE 后 30s 内退出", True, f"rc={rc}")
                _record("C2 退出码为 0（干净退出）", rc == 0,
                        "rc=0" if rc == 0 else "rc=%d ｜ %s" % (rc, _explain_exit_code(rc)))
                if rc != 0:
                    # 失败现场必须**当场**留存：out_path 每轮被覆盖，下一轮一跑就没了。
                    saved = _preserve_failure_output(out_path, rc)
                    _record("C2' 失败现场已留存（供事后取证）", bool(saved),
                            saved or "未留存（外壳输出文件缺失）")
            except subprocess.TimeoutExpired:
                _record("C1 WM_CLOSE 后 30s 内退出", False, "超时（UAT-C 死锁形态复现？）")
            geo_after, mtime_after = _geometry_snapshot()
            _record("C3 几何已落盘（save_geometry 后台线程执行）",
                    mtime_after > mtime_before or geo_after != geo_before,
                    f"window.json mtime {mtime_before:.0f} → {mtime_after:.0f}")
        else:
            _record("C1 WM_CLOSE 后 30s 内退出", False,
                    "前置失败（无窗口/无服务）：%s" % base_note)
    finally:
        if proc.poll() is None:
            proc.terminate()   # 兜底；正常路径已在 C1 退出
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
        time.sleep(1.0)
        # 残留检查：同名标题窗口不应存在
        leftover = _window_by_title(shell_title, timeout=2.0)
        _record("C4 无残留外壳窗口", leftover is None)


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="真机外壳验证")
    ap.add_argument("--discriminate", action="store_true",
                    help="判别力自检：注入消息泵异常，验证 A3 判红路径可达（排除恒真）")
    args = ap.parse_args()
    print("=" * 72)
    print("真机外壳验证（Tk 拖放 + WebView2 外壳 + 运行中关窗保护接线）")
    print("=" * 72)
    if args.discriminate:
        # F5 深化：A3 原为恒真 _record(..., True, ...)；改为显式捕获后，
        # 必须证明「异常→判红」路径真的可达，否则仍是换皮恒真。
        _, pump_err, _ = _replay_tk_drop(pump_raise=OverflowError("注入-判别力"))
        _record("D1 判别力：消息泵注入异常 → A3 判红路径可达", pump_err is not None,
                pump_err or "注入未生效（判别力失效）")
        fails = [n for n, ok, _ in _RESULTS if not ok]
        print("-" * 72)
        print("判别力自检总判定：%s" % ("PASS" if not fails else "FAIL"))
        return 0 if not fails else 1
    check_tk_drop()
    check_shell_launch_and_close()
    fails = [n for n, ok, _ in _RESULTS if not ok]
    print("-" * 72)
    for n, ok, d in _RESULTS:
        print("  %s %s %s" % ("PASS" if ok else "FAIL", n, d if not ok else ""))
    print("-" * 72)
    print("总判定：%s（%d/%d PASS）" % (
        "ALL PASS" if not fails else "FAIL", len(_RESULTS) - len(fails), len(_RESULTS)))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
