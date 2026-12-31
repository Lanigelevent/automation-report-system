# -*- coding: utf-8 -*-
"""UAT 场景 D：小屏可达性程序化验证（UI/UX 优化 P0-6/P1-4 收官项）。

背景：UAT-3 曾抓到 pack 腔体耗尽导致 1080p 屏运行按钮不映射。本轮 UI 优化把
日志区吸附执行条上方、进度条改自适应宽、执行条改左右分组——布局骨架再次变动，
须按最小目标屏复验。此前的验证方式是"真机人工瞄一眼"，本脚本把它程序化：
  1. 以 1366x768（1080p 档以下常见笔记本）与 820x640（=窗口 minsize）两档
     强制窗口尺寸，断言执行条（运行/停止）、状态字、日志区全部**映射且落在
     视口内**（不因腔体耗尽被静默吃掉）；
  2. 断言可滚动 body 能滚到底（yview 底部达 1.0）——标签页下方的 PDF 导出
     选项等尾部内容可达；
  3. 断言高级模式开关生效（5 个标签页全部显示）。
运行： py -3 tools/_uat_small_screen.py   （无需 WPS/COM）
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

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))
os.chdir(_ROOT)

import tkinter as tk

from monitor_tool.app_window import App

PASS = 0
FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, detail)


def wait_loading_done(app, timeout=40.0):
    """等后台读取配置收尾（不要求一定找到模板——空态同样要做可达性验证）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            app.root.update()
        except tk.TclError:
            return False
        if not getattr(app, "_loading", False):
            return True
        time.sleep(0.1)
    return False


def visible_in(win, root):
    """控件已映射且完整落在主窗口视口内（防 pack 腔体耗尽静默吃控件）。"""
    try:
        if not win.winfo_ismapped():
            return False, "not mapped"
        rx, ry = win.winfo_rootx(), win.winfo_rooty()
        w, h = win.winfo_width(), win.winfo_height()
        rrx, rry = root.winfo_rootx(), root.winfo_rooty()
        rw, rh = root.winfo_width(), root.winfo_height()
        if ry < rry - 2 or ry + h > rry + rh + 2:
            return False, "y 超出视口 (y=%d h=%d root_y=%d root_h=%d)" % (ry, h, rry, rh)
        if rx < rrx - 2 or rx + w > rrx + rw + 2:
            return False, "x 超出视口 (x=%d w=%d root_x=%d root_w=%d)" % (rx, w, rrx, rw)
        return True, ""
    except Exception as e:
        return False, repr(e)


def run_at(w_target, h_target):
    print("== 窗口 %dx%d ==" % (w_target, h_target))
    root = tk.Tk()
    app = App(root)
    # 构造后强制目标尺寸（覆盖 __init__ 里的默认 1000x820 与上次保存的 geometry）
    root.geometry("%dx%d+0+0" % (w_target, h_target))
    root.update()
    check("读取配置收尾（不闪退）", wait_loading_done(app))
    root.update_idletasks()
    root.update()
    check("窗口尺寸生效（=%dx%d）" % (root.winfo_width(), root.winfo_height()),
          root.winfo_width() <= w_target + 8 and root.winfo_height() <= h_target + 8)
    # 执行条与日志区：映射 + 视口内
    for name, w in (("▶ 运行按钮", app.run_btn), ("■ 停止按钮", app.stop_btn),
                    ("状态字", app.status), ("运行日志区", app.log)):
        ok, d = visible_in(w, root)
        check("常驻可见：%s" % name, ok, d)
    # 可滚动 body 能滚到底（尾部 PDF 导出选项等可达）
    body_canvas = app._body.master
    try:
        body_canvas.yview_moveto(1.0)
        root.update()
        frac = body_canvas.yview()
        check("滚动到底可达（yview 底部≈1.0）", frac[1] >= 0.999, str(frac))
    except Exception as e:
        check("滚动到底可达", False, repr(e))
    # 高级模式开关：5 页全部显示
    try:
        app.config_mode.set("advanced")
        app._apply_config_mode()
        root.update()
        check("高级模式 5 个标签页全部显示", len(app.note.tabs()) == 5,
              "n=%d" % len(app.note.tabs()))
    except Exception as e:
        check("高级模式 5 个标签页全部显示", False, repr(e))
    # 【2026-09-17】销毁前走 App 的清理钩子：原实现直接 root.destroy()，既绕过了
    # _on_close（不真实——真实用户是点 X 关闭），又留下未取消的 after 定时器，
    # 使 Tcl 在解释器销毁后报 `invalid command name "..._drain_ui_queue"`
    # 污染 UAT 输出。此处显式调用，与真实关闭路径保持一致。
    try:
        app._cancel_drain()
    except Exception:
        pass
    # 取消全部挂起的 after（如 _load_config）—— 否则第二次 run_at 时旧根的回调会
    # 在新 Tcl 解释器上报 `invalid command name "..._load_config"` 并卡住。
    try:
        for _aid in root.tk.call("after", "info"):
            root.after_cancel(_aid)
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


def main():
    print("===== UAT 场景 D：小屏可达性 =====")
    run_at(1366, 768)   # 小于 1080p 的常见笔记本档
    run_at(820, 640)    # 窗口 minsize 极限档
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
