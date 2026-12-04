# -*- coding: utf-8 -*-
"""UAT 场景 A：普通用户首次双击 exe（全新环境，无任何配置）。

以用户视角断言（**2026-10-03 重定基线到 WebView 交付形态**；旧断言针对 09-17 前
的 Tkinter 形态，双向验证实证两形态同一套脚本的差异——旧 exe 2253 与新 exe 同样
5/8，3 项失败均为「断言停在旧形态」而非回归）：
  1. 双击后主窗口正常出现；
  2. 进程存活（未闪退）；
  3. 首启数据目录建立（%LOCALAPPDATA%\\MonitorReportShell\\store.json 生成）——
     WebView 形态下「后端服务与数据就绪」的文件系统证据；
  4. 关闭窗口后进程自然退出、无残留；
  5. 关闭时偏好持久化（window.json 生成，几何/偏好载体）。
  【SKIP-显式】无模板指引 / 日志脱敏：前者断言对象是 Web 渲染层空态（由
  `tools/_verify_webview_exe.py`（A2）与 `tools/_verify_ui_web.py` 覆盖），
  后者属于 `utils/log.py` 运行日志性质（由 `tests/test_log_sanitize_rotate.py`
  覆盖）；WebView 首启不落运行日志，文件系统断言不可达 —— 显式跳过，绝不粉饰。

运行： py -3 tools/_uat_exe_first_launch.py   （无需 WPS/COM）
退出码：0 = 全部通过；1 = 有失败。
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
import sys
import time
import subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_DIST = os.path.join(_ROOT, "dist")
_EXE = os.path.join(_DIST, "监测数据自动添加工具.exe")
_STORE = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                      "MonitorReportShell", "store.json")
_WINJSON = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                        "MonitorReportShell", "window.json")

PASS = 0
FAIL = 0
SKIP = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s  %s" % (desc, detail))


def skip(desc, reason):
    global SKIP
    SKIP += 1
    print("  【SKIP】%s —— %s（未验证 ≠ 通过，覆盖闸门见上）" % (desc, reason))


def main():
    if not os.path.exists(_EXE):
        print("!! exe 不存在：%s" % _EXE)
        return 1

    print("== 场景 A：双击 exe 首次启动（WebView 形态） ==")
    env = dict(os.environ)
    proc = subprocess.Popen([_EXE], cwd=_DIST, env=env)
    holder = []
    deadline = time.time() + 40
    import win32gui
    while time.time() < deadline and not holder:
        def find(h, _):
            try:
                if "监测数据自动添加工具" in win32gui.GetWindowText(h):
                    holder.append(h)
            except Exception:
                pass
        win32gui.EnumWindows(find, None)
        if not holder:
            time.sleep(0.5)
    hwnd = holder[0] if holder else None
    check("主窗口正常出现（≤40s）", hwnd is not None)
    if hwnd is None:
        proc.terminate()
        return 1
    time.sleep(6)                     # 等后端就绪 / 数据目录落盘
    check("进程仍存活（未闪退）", proc.poll() is None)
    check("首启数据目录建立（store.json 生成）", os.path.isfile(_STORE),
          "%s 不存在" % _STORE)

    skip("无模板时给出友好指引",
         "断言对象是 Web 渲染层空态，由 A2 外壳闸门 + Web UI 门禁覆盖")
    skip("落盘运行日志脱敏",
         "WebView 首启无落盘运行日志，该性质由 test_log_sanitize_rotate 覆盖")

    # window.json 是**关闭时**才落盘（几何/偏好持久化），断言放在关闭后
    import win32con
    allwins = []

    def collect(h, _):
        try:
            if "监测数据自动添加工具" in win32gui.GetWindowText(h):
                allwins.append(h)
        except Exception:
            pass
    win32gui.EnumWindows(collect, None)
    targets = allwins or ([hwnd] if hwnd else [])
    for h in targets:
        win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
    try:
        rc = proc.wait(timeout=30)
        exited = True
    except subprocess.TimeoutExpired:
        exited = False
        proc.terminate()
    time.sleep(2)
    leftover = []
    win32gui.EnumWindows(collect, None)
    leftover = [h for h in allwins if win32gui.IsWindow(h)]
    check("点关闭后进程自然退出（≤30s，无残留窗口）",
          exited and not leftover, "exited=%s leftover=%s" % (exited, leftover))
    check("关闭时偏好持久化（window.json 生成）", os.path.isfile(_WINJSON),
          "%s 不存在" % _WINJSON)

    print()
    print("通过 %d 项，失败 %d 项，显式跳过 %d 项" % (PASS, FAIL, SKIP))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
