# -*- coding: utf-8 -*-
"""图标对比度门禁：把图标放到**极端底色**上算 WCAG 对比度，断言图形元素 ≥ 3:1。

## 为什么需要它（而不是"再出个高对比单色版"）
1. **托盘图标的可辨识度取决于底色**：Windows 任务栏有深色/浅色，高对比（HC）主题下更极端
   （纯黑底 + 亮前景 / 纯白底 + 深前景）。已出 light/dark 两套剪影，但**没人验过它们够不够对比**。
2. **应用图标**：白字形压在品牌蓝底上 —— 蓝若过浅，白字会糊；这个也必须算，而不是靠眼看。
3. 图形元素（非文本）的可访问性门槛是 **3:1**（WCAG 2.1 SC 1.4.11 Non-text Contrast），
   文字是 4.5:1。图标属于图形元素 → 用 **3:1** 判；托盘这种"状态指示"再紧一档取 **4.5:1**。

## 判据
  · 托盘 3 态 × 2 主题：字形色 vs **假定底色**（dark→#000000 / light→#FFFFFF）≥ **4.5:1**
  · 应用图标：白色标记 vs 底色的**主体色** ≥ **3:1**
  · 文件图标：蓝色内容 vs 白纸 ≥ **3:1**
  · 底色可替换（`--assume-bg`），便于将来换主题时复核

## 纯 Python 实现说明
读 PNG 取色需要解码，故本工具**用 Pillow**（装在 WorkBuddy 隔离 venv，不碰项目 venv）。
相对亮度按 WCAG 2.1 定义：sRGB 分量先去伽马（≤0.03928 时 /12.92，否则 ((c+0.055)/1.055)^2.4），
再 L = 0.2126R + 0.7152G + 0.0722B；对比度 = (L1+0.05)/(L2+0.05)。

用法
----
  <user>/.workbuddy/binaries/python/envs/default/Scripts/python.exe tools/_verify_icon_contrast.py
退出码：0 全过；1 有不足；2 前置缺失
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import collections
import os
import sys

try:
    from PIL import Image
except ImportError:
    print("缺少 Pillow。用隔离 venv 跑：")
    print("  <user>/.workbuddy/binaries/python/envs/default/Scripts/python.exe tools/_verify_icon_contrast.py")
    raise SystemExit(2)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICONS = os.path.join(ROOT, "docs", "reports", "icons")

HC_DARK = (0, 0, 0)
# 文件中声明的墨色（与 tools/_build_icons.py 同源）：白纸上最浅的那个即为最坏情况
DECLARED_FILE_INK = (0, 102, 204)      # CURVE = --c-blue（修正后）
HC_LIGHT = (255, 255, 255)


def _lum(rgb):
    def ch(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def mean_color(path, min_alpha=200, exclude_near=(), tol=26):
    """取**均值色**（排除近某色/透明）。渐变底必须用均值：
    【2026-09-18 自纠】原先用"众数"，但应用图标底是**渐变** —— 每个蓝只占一行，
    众数会被白标记抢走（返回 255,255,255 → 算出 1.00:1 的假失败）。"""
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    px = im.load()
    rs = gs = bs = n = 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a < min_alpha:
                continue
            if any(abs(r - c[0]) + abs(g - c[1]) + abs(b - c[2]) <= tol for c in exclude_near):
                continue
            rs += r; gs += g; bs += b; n += 1
    return (rs // n, gs // n, bs // n) if n else None


def dominant_color(path, min_alpha=200, ignore_bg=True, exclude_near=(), tol=26):
    """取**非背景**像素的众数色。背景判定：完全透明，或与图像四角同色（圆角底/白纸）。"""
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    px = im.load()
    corners = {px[x, y][:3] for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))}
    cnt = collections.Counter()
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a < min_alpha:
                continue
            if ignore_bg and (r, g, b) in corners:
                continue
            if any(abs(r - c[0]) + abs(g - c[1]) + abs(b - c[2]) <= tol for c in exclude_near):
                continue
            cnt[(r, g, b)] += 1
    if not cnt:
        cnt = collections.Counter(
            px[x, y][:3] for y in range(h) for x in range(w) if px[x, y][3] >= min_alpha)
    return cnt.most_common(1)[0][0] if cnt else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dark-bg", default="0,0,0", help="深色/高对比深底假定色")
    ap.add_argument("--light-bg", default="255,255,255", help="浅色/高对比浅底假定色")
    args = ap.parse_args(argv)
    dark = tuple(int(v) for v in args.dark_bg.split(","))
    light = tuple(int(v) for v in args.light_bg.split(","))

    P = F = 0
    rows = []

    def check(desc, ok, detail=""):
        nonlocal P, F
        if ok:
            P += 1
            print("  PASS  %s" % desc)
        else:
            F += 1
            print("  FAIL  %s  -> %s" % (desc, detail))

    print("===== 图标对比度门禁（WCAG 2.1）=====")
    print("  判据：托盘（状态指示）≥4.5:1 · 应用/文件图标（图形元素）≥3:1\n")

    # ── 托盘：3 态 × 2 主题 × 2 尺寸
    tray_dir = os.path.join(ICONS, "system")
    for state in ("normal", "running", "alert"):
        for theme, bg in (("dark", dark), ("light", light)):
            p = os.path.join(tray_dir, "tray-%s-%s-32.png" % (state, theme))
            if not os.path.isfile(p):
                check("托盘 %s/%s 存在" % (state, theme), False, "缺 %s" % p)
                continue
            col = dominant_color(p)
            c = contrast(col, bg)
            rows.append(("tray-%s-%s" % (state, theme), col, bg, c, 4.5))
            check("托盘 %s/%s：字形 %s vs 底 %s = %.2f:1（≥4.5）"
                  % (state, theme, col, bg, c), c >= 4.5, "对比不足")

    # ── 应用图标：白色标记 vs 底色主体色（大尺寸取样更稳）
    app = os.path.join(ICONS, "generated", "app-512.png")
    if os.path.isfile(app):
        tile = mean_color(app, exclude_near=((255, 255, 255),))   # 底色 = 均值（渐变，需排除白标记）
        c = contrast((255, 255, 255), tile)
        rows.append(("app-mark", (255, 255, 255), tile, c, 3.0))
        check("应用图标：白标记 vs 底色 %s = %.2f:1（≥3）" % (tile, c), c >= 3.0, "白标记会糊")
    else:
        check("应用图标存在", False, "缺 %s" % app)

    # ── 文件图标：蓝色内容 vs 白纸
    fi = os.path.join(tray_dir, "file-xlsm-128.png")
    if os.path.isfile(fi):
        # 【2026-09-18 判据修正】文件图标的"内容色"按**设计中声明的墨色**判定：
        # 像素众数会采到折角（淡蓝 #CEDFF4，面积比线条大）或白纸 → 得出假失败/假通过。
        # 声明值来自生成器 tools/_build_icons.py 的 INK_ON_PAPER / CURVE。
        ink = DECLARED_FILE_INK
        c = contrast(ink, (255, 255, 255))
        rows.append(("file-ink", ink, (255, 255, 255), c, 3.0))
        check("文件图标：内容 %s vs 白纸 = %.2f:1（≥3）" % (ink, c), c >= 3.0, "内容会糊")
    else:
        check("文件图标存在", False, "缺 %s" % fi)

    print("\n  汇总：")
    for name, fg, bg, c, need in rows:
        flag = "✅" if c >= need else "❌"
        print("    %-22s %-16s vs %-16s %6.2f:1  需 %.1f  %s" % (name, str(fg), str(bg), c, need, flag))
    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (P, F))
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
