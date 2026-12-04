# -*- coding: utf-8 -*-
"""UAT 场景 E：外观主题切换运行时验证（v2 亮/暗双主题）。

背景：v2 把颜色令牌从「模块级字符串」改成「随主题解析的动态对象」，并新增
「外观」三档切换（跟随系统 → 亮色 → 暗色）+ 跟随系统的 4s 轮询。这项能力**必须
真跑一次**才能证明 —— 静态检查只能证明"令牌定义得对"，证明不了"换肤真的落到了
已创建的控件上"。本脚本要证的就是后半句：

  1. 令牌随主题变化，且**变化落到了真实控件**（不只是模块变量变了）；
  2. 暗色下**没有残留的亮色控件**（"只换一半"是这类改造最典型的翻车形态）；
  3. 重建界面保住了业务状态（日志正文）与窗口几何；
  4. 反复切换不泄漏控件、不泄漏 trace 句柄；
  5. 运行期间拒绝切换（不打断正在跑的写入）；
  6. 关闭时外观轮询的 after 句柄被取消（防 `invalid command name`）。

不做的事：不驱动 WPS、不改模板（与 UAT-D 同档，无 WPS 机器也能跑）。
运行： PYTHONPATH= py -3 tools/_verify_theme_switch.py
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
import tkinter as tk
from tkinter import messagebox, ttk

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))
os.chdir(_ROOT)

from monitor_tool.app_window import App                      # noqa: E402
from monitor_tool.ui import theme as theme_mod               # noqa: E402

PASS = 0
FAIL = 0
DETAILS = []


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, detail)
        DETAILS.append("%s -> %s" % (desc, detail))


def wait_loading_done(app, timeout=40.0):
    import time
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


def scan_bg(widget, found, path=""):
    """递归收集所有 tk 控件的 bg 取值（ttk 控件跳过：其配色由 Style 管理）。

    ``found`` 形如 {色值: [控件路径, ...]}；路径便于把"未上色的控件"直接点名，
    而不是只报一个「有 N 个控件颜色不对」。
    """
    here = "%s/%s" % (path, widget.winfo_class())
    try:
        bg = str(widget.cget("bg"))
        if bg:
            found.setdefault(bg, []).append(here)
    except Exception:
        pass
    try:
        for child in widget.winfo_children():
            scan_bg(child, found, here)
    except Exception:
        pass
    return found


def main():
    print("===== UAT 场景 E：外观主题切换运行时验证 =====")
    # 弹窗打桩：运行中拒绝切换会弹 messagebox，阻塞自动化
    messagebox.showinfo = lambda *a, **k: None
    messagebox.showwarning = lambda *a, **k: None
    messagebox.showerror = lambda *a, **k: None

    root = tk.Tk()
    root.withdraw()
    app = App(root)
    wait_loading_done(app)
    root.update_idletasks()

    pal = theme_mod.PALETTES
    light, dark = pal["light"], pal["dark"]

    # ---------- 1. 亮色基线 ----------
    print("\n[1] 亮色基线")
    theme_mod.set_mode(theme_mod.MODE_LIGHT)
    app.ui_theme = theme_mod.MODE_LIGHT
    app._rebuild_ui()
    root.update_idletasks()
    check("日志框底色 = 亮色 surface（%s）" % light["surface"],
          str(app.log.cget("bg")).lower() == light["surface"].lower(),
          "实际 %s" % app.log.cget("bg"))
    st = ttk.Style()
    # 【2026-09-17 卡片化】TFrame 默认底色现为**卡片白**（surface），不再是画布色：
    # 画布（parchment）改由 tk.Frame/tk.Canvas 显式指定。断言随设计意图更新，
    # 否则守的是旧实现细节而非新意图。
    check("ttk TFrame 底色 = 亮色 surface（卡片白 %s）" % light["surface"],
          str(st.lookup("TFrame", "background")).lower() == light["surface"].lower(),
          "实际 %s" % st.lookup("TFrame", "background"))
    check("实心按钮底色 = 亮色 blue（%s）" % light["blue"],
          str(st.lookup("Primary.TButton", "background")).lower() == light["blue"].lower(),
          "实际 %s" % st.lookup("Primary.TButton", "background"))
    app._log("主题切换验证：这是一行必须在换肤后仍存在的日志")

    # ---------- 2. 切到暗色 ----------
    print("\n[2] 切换到暗色")
    theme_mod.set_mode(theme_mod.MODE_DARK)
    app.ui_theme = theme_mod.MODE_DARK
    app._rebuild_ui()
    root.update_idletasks()
    check("日志框底色已变暗色 surface（%s）" % dark["surface"],
          str(app.log.cget("bg")).lower() == dark["surface"].lower(),
          "实际 %s" % app.log.cget("bg"))
    check("ttk TFrame 底色已变暗色 surface（卡片白 %s）" % dark["surface"],
          str(st.lookup("TFrame", "background")).lower() == dark["surface"].lower(),
          "实际 %s" % st.lookup("TFrame", "background"))
    check("实心按钮底色已变暗色 blue（%s）" % dark["blue"],
          str(st.lookup("Primary.TButton", "background")).lower() == dark["blue"].lower(),
          "实际 %s" % st.lookup("Primary.TButton", "background"))
    check("幽灵按钮字色已变暗色 accent（%s）" % dark["accent"],
          str(st.lookup("Ghost.TButton", "foreground")).lower() == dark["accent"].lower(),
          "实际 %s" % st.lookup("Ghost.TButton", "foreground"))

    # ---------- 3. 无残留亮色控件（"只换一半"体检）----------
    print("\n[3] 残留亮色体检")
    found = scan_bg(root, {})
    stale = {c: paths[:3] for c, paths in found.items()
             if c.lower() in (light["canvas"].lower(), light["surface"].lower())}
    check("暗色下无残留亮色控件（canvas/surface）", not stale,
          "残留 %r" % stale)
    lowers = {c.lower() for c in found}
    check("存在使用暗色面色的控件",
          dark["canvas"].lower() in lowers or dark["surface"].lower() in lowers,
          "取值 %r" % sorted(found)[:12])
    # 未上色的 tk 控件在暗色下会露出系统默认浅灰 —— 属于"只换一半"的隐蔽形态，
    # 单独点名（ttk 小部件不受影响，其配色由 Style 统一管理）。
    unset = {c: paths[:4] for c, paths in found.items()
             if c.startswith("System")}
    check("无未上色的 tk 控件（暗色下不会露系统灰底）", not unset, "未上色 %r" % unset)

    # ---------- 4. 状态保全 ----------
    print("\n[4] 重建的状态保全")
    try:
        body = app.log.get("1.0", "end-1c")
    except Exception:
        body = ""
    check("日志正文在换肤后保留", "必须在换肤后仍存在的日志" in body,
          "尾部 %r" % body[-60:])
    check("外观按钮文案已更新", "暗色" in str(app.theme_btn.cget("text")),
          "实际 %r" % app.theme_btn.cget("text"))
    check("工作表 trace 句柄已清空（无泄漏）", len(app._sheet_traces) == 0,
          "实际 %d" % len(app._sheet_traces))

    # ---------- 5. 反复切换不累积 ----------
    print("\n[5] 反复切换（6 次）")
    base_children = len(root.winfo_children())
    base_fields = len(app.field_widgets)
    for i in range(6):
        app.ui_theme = theme_mod.MODE_LIGHT if i % 2 else theme_mod.MODE_DARK
        theme_mod.set_mode(app.ui_theme)
        app._rebuild_ui()
        root.update_idletasks()
    check("子控件数不随切换累积", len(root.winfo_children()) == base_children,
          "%d -> %d" % (base_children, len(root.winfo_children())))
    check("配置字段控件不随切换累积", len(app.field_widgets) == base_fields,
          "%d -> %d" % (base_fields, len(app.field_widgets)))
    check("切换后 trace 表仍为空", len(app._sheet_traces) == 0,
          "实际 %d" % len(app._sheet_traces))

    # ---------- 6. 三档循环顺序 ----------
    print("\n[6] 三档循环顺序")
    seq = []
    app.ui_theme = theme_mod.MODE_SYSTEM
    for _ in range(4):
        nxt = theme_mod.next_mode(app.ui_theme)
        seq.append(app.ui_theme)
        app.ui_theme = nxt
    check("循环顺序 = 跟随系统 → 亮色 → 暗色 → 跟随系统",
          seq[:4] == [theme_mod.MODE_SYSTEM, theme_mod.MODE_LIGHT,
                      theme_mod.MODE_DARK, theme_mod.MODE_SYSTEM],
          "实际 %r" % seq)

    # ---------- 7. 运行中拒绝切换 ----------
    print("\n[7] 运行期间拒绝切换")
    app.ui_theme = theme_mod.MODE_LIGHT
    theme_mod.set_mode(theme_mod.MODE_LIGHT)
    app.running = True
    before = app.ui_theme
    app._on_theme_cycle()
    check("运行中切换被拒绝（模式不变）", app.ui_theme == before and theme_mod.mode() == before,
          "before=%s after=%s mode=%s" % (before, app.ui_theme, theme_mod.mode()))
    app.running = False

    # ---------- 8. 跟随系统轮询 ----------
    print("\n[8] 跟随系统轮询")
    sysmode = theme_mod.system_mode()
    check("能读到系统明暗（%s）" % sysmode, sysmode in (theme_mod.MODE_LIGHT, theme_mod.MODE_DARK))
    app.ui_theme = theme_mod.MODE_SYSTEM
    app._sys_theme_seen = sysmode
    theme_mod.set_mode(theme_mod.MODE_SYSTEM)
    check("轮询未触发重建（系统明暗未变）",
          theme_mod.resolve() == sysmode, "resolve=%s" % theme_mod.resolve())

    # ---------- 9. 收尾句柄 ----------
    print("\n[9] 关闭清理")
    app._cancel_theme_poll()
    check("外观轮询 after 句柄已取消", app._theme_after_id is None,
          "实际 %r" % app._theme_after_id)
    try:
        app._orig_root_destroy()
    except Exception:
        pass

    print("\n----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAILS[:8]:
        print("   × %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
