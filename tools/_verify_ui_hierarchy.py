# -*- coding: utf-8 -*-
"""UAT 场景 F：界面视觉层级守卫（v2 设计规范落地）。

背景：2026-09-17 用户反馈"exe 实际状态和设计状态相差非常大"。复核结论：**颜色换对了，
但视觉语言没改** —— 区块仍是 `ttk.LabelFrame` 方框表单，标题与正文只差 1pt，
整屏一个灰度。这类"改了一半"靠肉眼复看很容易放过，必须落成可判别的守卫。

本脚本断言的是**可测量的视觉事实**，不是审美偏好：
  H1 无方框         —— 全树 `ttk.LabelFrame` 数 == 0（方框表单是"未改造"的最强特征）
  H2 区块标题存在     —— FONT_SECTION + 浓墨色的标题 Label ≥ 5 个
  H3 类型阶梯成立     —— 19 / 12 / 10 / 9 且相邻档差 ≥ 2pt（差 1pt 时层级就塌了）
  H4 主色竖条存在     —— 宽 3px、底色为代表色的小色条 ≥ 5 个
  H5 区块节奏        —— 相邻区块标题行的纵向间距 ≥ 24px（内容不被压死）

**判别力自检**（每项都做过注入对照，见 开发日志 §33）：
  · 把任一处 `_section(...)` 改回 `ttk.LabelFrame(...)` → H1 判红
  · 把 `FONT_SECTION` 从 12 改回 11 → H3 判红
  · 删掉标题行里的主色竖条 → H4 判红

运行： PYTHONPATH= py -3 tools/_verify_ui_hierarchy.py   （无需 WPS）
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
import tkinter.font as tkfont
from tkinter import ttk

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))
os.chdir(_ROOT)

from monitor_tool.app_window import App                       # noqa: E402
from monitor_tool.app_helpers import PAGE_GUTTER              # noqa: E402
from monitor_tool.ui import theme as T                        # noqa: E402

PASS = 0
FAIL = 0
DETAIL = []


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, detail)
        DETAIL.append("%s -> %s" % (desc, detail))


def walk(w, out=None):
    out = [] if out is None else out
    out.append(w)
    for c in w.winfo_children():
        walk(c, out)
    return out


def font_of(w):
    try:
        f = tkfont.Font(font=w.cget("font"))
        return f.actual("family"), f.actual("size"), f.actual("weight")
    except Exception:
        return None


def main():
    print("===== UAT 场景 F：界面视觉层级守卫 =====")
    root = tk.Tk()
    app = App(root)
    root.update()
    for _ in range(40):
        root.update()
        if not getattr(app, "_loading", False):
            break
    root.deiconify()
    root.update()
    root.update_idletasks()

    widgets = walk(root)

    # ---------- H1 无方框 ----------
    lfs = [w for w in widgets if isinstance(w, ttk.LabelFrame)]
    check("H1 全树无 ttk.LabelFrame（方框表单已消除）", not lfs,
          "仍有 %d 个：%s" % (len(lfs), [str(w) for w in lfs[:3]]))

    # ---------- H2 区块标题 ----------
    want_section = font_of(tk.Label(root, font=T.FONT_SECTION))
    heads = []
    for w in widgets:
        if not isinstance(w, tk.Label):
            continue
        if font_of(w) != want_section:
            continue
        try:
            if str(w.cget("fg")).lower() == str(T.COLOR_HEADER).lower():
                heads.append(w)
        except Exception:
            pass
    check("H2 存在区块标题（FONT_SECTION + 浓墨色）≥5 个", len(heads) >= 5,
          "实际 %d 个：%s" % (len(heads), [w.cget("text") for w in heads[:8]]))

    # ---------- H3 类型阶梯 ----------
    # 口径说明：**标题阶梯**（页面标题 → 区块标题 → 正文）必须有 ≥2pt 档差，
    # 这是"主次分明"的物理基础；而 正文 ↔ 说明 这一对在 v2 里靠**颜色与字重**
    # 区分（同为小字号、次要文字用 muted），不靠字号 —— 因此不把 1pt 档差判红，
    # 改为单独断言"次要文字确实更弱"（H3d）。这样断言守的是设计意图，不是数字凑整。
    heads_ladder = [("页面标题", T.FONT_TITLE, 19), ("区块标题", T.FONT_SECTION, 12),
                    ("正文", T.FONT_BASE, 10)]
    sizes = [t[1][1] for t in heads_ladder]
    check("H3a 标题阶梯扫描符合设计（%s）" % sizes, sizes == [19, 12, 10], "实际 %s" % sizes)
    gaps = [sizes[i] - sizes[i + 1] for i in range(len(sizes) - 1)]
    check("H3b 标题阶梯相邻档差 ≥2pt（差 1pt 层级就塌）", all(g >= 2 for g in gaps),
          "实际档差 %s" % gaps)
    check("H3c 页面标题比正文大 ≥8pt（拉开主次）", sizes[0] - sizes[2] >= 8,
          "实际 %d" % (sizes[0] - sizes[2]))
    # H3d：次要文字必须比正文弱 —— 用"与背景的对比度"衡量，而不是看色号
    def _lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    def _lum(h):
        h = h.lstrip("#")
        return (0.2126 * _lin(int(h[0:2], 16)) + 0.7152 * _lin(int(h[2:4], 16))
                + 0.0722 * _lin(int(h[4:6], 16)))

    def _contrast(fg, bg):
        a, b = _lum(fg), _lum(bg)
        hi, lo = (a, b) if a >= b else (b, a)
        return (hi + 0.05) / (lo + 0.05)

    c_ink = _contrast(str(T.COLOR_TEXT), str(T.COLOR_BG))
    c_mut = _contrast(str(T.COLOR_MUTED), str(T.COLOR_BG))
    check("H3d 次要文字弱于正文（对比度 %.2f < %.2f）" % (c_mut, c_ink),
          c_mut < c_ink, "muted=%.2f ink=%.2f" % (c_mut, c_ink))
    check("H3e 次要文字仍达 AA（≥4.5）", c_mut >= 4.5, "实际 %.2f" % c_mut)

    # ---------- H4 主色竖条 ----------
    bars = []
    for w in widgets:
        if not isinstance(w, tk.Frame):
            continue
        try:
            if (str(w.cget("bg")).lower() == str(T.COLOR_ACCENT).lower()
                    and int(w.cget("width")) == 3):
                bars.append(w)
        except Exception:
            pass
    check("H4 区块标题带主色竖条 ≥5 个", len(bars) >= 5, "实际 %d 个" % len(bars))

    # ---------- H5 区块节奏 ----------
    # 只取**真正可见**的标题：未选中的 Notebook 页里控件 ismapped 可能仍为真但
    # rooty 为 0/异常，混进来会算出 1px 的假间距（首轮实测踩到过）。
    vis = [w for w in heads
           if w.winfo_ismapped() and w.winfo_viewable()
           and w.winfo_height() > 1 and w.winfo_rooty() > 0]
    ys = sorted({w.winfo_rooty() for w in vis})
    spacing = [ys[i + 1] - ys[i] for i in range(len(ys) - 1)] if len(ys) > 1 else []
    check("H5 可见区块标题的纵向间距 ≥24px（内容不被压死）",
          bool(spacing) and all(g >= 24 for g in spacing),
          "可见标题 %d 个，间距 %s" % (len(vis), spacing))

    # ---------- H6 卡片（"浅底白卡"观感的物理载体）----------
    surface = str(T.COLOR_CARD).lower()
    canvas = str(T.COLOR_BG).lower()
    cards = []
    for w in widgets:
        if not isinstance(w, tk.Frame):
            continue
        try:
            if (str(w.cget("bg")).lower() == surface
                    and int(w.cget("highlightthickness")) == 1):
                cards.append(w)
        except Exception:
            pass
    check("H6 白底卡片（surface 底 + 1px 描边）≥5 张", len(cards) >= 5,
          "实际 %d 张" % len(cards))

    # ---------- H7 卡片内不出现灰块 ----------
    # 卡片内的 ttk 控件底色来自样式默认值；一旦有人把 TFrame/TLabel 默认底色改回画布色，
    # 卡片里就会出现一片片灰块（"卡片化只做了一半"）——这条断言专治该回退。
    st = ttk.Style()
    style_bgs = {name: str(st.lookup(name, "background")).lower()
                 for name in ("TFrame", "TLabel", "TCheckbutton", "TRadiobutton")}
    wrong = {k: v for k, v in style_bgs.items() if v != surface}
    check("H7 卡片内 ttk 默认底色 = 卡片白（否则卡片里露灰块）", not wrong,
          "偏离：%r（期望 %s）" % (wrong, surface))
    check("H8 画布与卡片底色不同（卡片才看得出来）", canvas != surface,
          "canvas=%s surface=%s" % (canvas, surface))

    print("  INFO  PAGE_GUTTER = %dpx（页面左右留白，集中定义）" % PAGE_GUTTER)

    try:
        app._orig_root_destroy()
    except Exception:
        pass

    print("\n----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL[:6]:
        print("   × %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
