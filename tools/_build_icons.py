# -*- coding: utf-8 -*-
"""应用图标渲染：**具象表达「自动化报告生成」**（PNG 多档 + 多尺寸 .ico）+ 写后校验。

## 主题语义（评审反馈：要体现"自动化报告生成"，此前太简单太抽象）
画面 = **一张报表纸**（白色、带折角与文本行）＋ **一条上升的位移曲线**（监测数据）＋
**右下角循环箭头徽标**（自动）。三者合起来读作「**数据自动汇成报表**」。

| 元素 | 语义 | 对应产品功能 |
|---|---|---|
| 白色报表纸（折角 + 文本行） | **报表** | 汇总表 / 日报表 / 导出 PDF |
| 上升折线 + 测点圆点 | **监测数据** | 逐期追加的位移观测值 |
| 循环箭头徽标（↻） | **自动** | 一键自动添加并生成 |
| 蓝色渐变底 | **品牌** | 界面主蓝（--c-blue-accent / --c-blue-solid） |

## 与界面设计语言的对应（第一版评审"不相符"的根因）
界面语言（web/frontend/src/index.css 有据）：--c-blue-glow 外发光 · --tile-glow 径向辉光 ·
linear-gradient 垂直渐变 · inset 内高光/内描边 · 品牌标记两色。
本版：**蓝色垂直渐变底** + **左上极淡径向辉光**（alpha 0.22）+ **1px 内框** +
**纸上的内容用蓝/亮蓝两色**（保住界面「强调色」语言）。**刻意不加外投影**
（图标应满幅，外投影由系统按平台施加）；但**纸在底上有极淡软阴影** —— 这是"底内部"的层次，
让纸读成**实物**而不是线描（"具象"的关键一笔）。

## 小尺寸分级（不缩放大图；元素数与描边随尺寸收敛）
| 尺寸 | 纸 | 折角 | 文本行 | 曲线 | 测点 | 自动徽标 |
|---|---|---|---|---|---|---|
| 512 / 256 / 128 | 有 | 有 | 2 | 有 | 有 | 有 |
| 64 | 有 | 有 | 2 | 有 | 有 | 有（缩小） |
| 48 / 40 / 32 | 有 | 无 | 1–2 | 有 | 有 | 无 |
| 24 / 20 | 有 | 无 | 1 | 有 | 无 | 无 |
| **16** | 有 | 无 | 无 | 有（加粗） | 无 | 无 |

用法（WorkBuddy 隔离 venv，项目 venv 不装 Pillow）：
  <user>/.workbuddy/binaries/python/envs/default/Scripts/python.exe tools/_build_icons.py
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


import math
import os
import struct
import sys

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
except ImportError:
    print("缺少 Pillow。用隔离 venv 跑：")
    print("  <user>/.workbuddy/binaries/python/envs/default/Scripts/python.exe tools/_build_icons.py")
    raise SystemExit(2)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "reports", "icons", "generated")
SS = 4

GRAD_TOP = (62, 144, 240)
GRAD_BOT = (11, 91, 196)
GLOW = (41, 151, 255)
PAPER = (255, 255, 255)
INK_ON_PAPER = (11, 91, 196)             # 纸上的文本行（深蓝）
# 【2026-09-18 令牌按角色修正】原先纸上曲线用 --c-blue-accent (#2997FF) —— 那是"深色/中性底"上的强调色，
# 压在**白纸**上只有 2.75:1（低于图形元素门槛 3:1，对比度门禁抓到）。白纸上的内容应当用亮色主题的 --c-blue。
CURVE = (0, 102, 204)                    # 纸上的曲线 = --c-blue（亮色主题前景蓝，对白纸 4.6:1）
SHADOW = (3, 40, 90)                     # 纸下软阴影（底内部层次）

# 100 单位盒几何
SHEET = (26.0, 15.0, 74.0, 85.0)         # 纸：x0,y0,x1,y1（竖版）
SHEET_R = 7.0
FOLD = 17.0                              # 折角边长
LINES = [(31.0, 34.0, 66.0), (39.0, 34.0, 55.0)]
CURVE_PTS = [(34.0, 63.0), (44.0, 53.0), (54.0, 58.0), (66.0, 41.0)]
DOT_R = 2.7           # 收小：原来像气球
BADGE_C = (75.0, 75.0)
BADGE_R = 12.0          # 收小：原来 14.5 压住了纸的内容、与纸抢主次

# S → (纸缩放, 折角, 文本行数, 曲线宽, 测点, 徽标, 辉光, 纸阴影)
TIERS = {
    # 1024 仅 macOS 512@2x 需要（同一套参数，设计按比例放大）
    1024: (1.00, True, 2, 3.4, True, True, True, True),
    512: (1.00, True, 2, 3.4, True, True, True, True),
    256: (1.00, True, 2, 3.4, True, True, True, True),
    128: (1.00, True, 2, 3.6, True, True, True, True),
    64: (1.06, True, 2, 4.6, True, True, False, True),
    48: (1.12, False, 2, 6.0, True, False, False, True),
    40: (1.16, False, 2, 6.6, True, False, False, False),
    32: (1.22, False, 1, 8.0, True, False, False, False),
    24: (1.30, False, 1, 10.5, False, False, False, False),
    20: (1.36, False, 1, 12.5, False, False, False, False),
    16: (1.46, False, 0, 15.5, False, False, False, False),
}


def _vertical_gradient(n, top, bottom):
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(n):
        t = y / max(1, n - 1)
        col = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        d.line([(0, y), (n, y)], fill=col)
    return img


def _radial_glow(n, color, alpha, cx_ratio=0.32, cy_ratio=0.20, spread=0.72):
    g = ImageOps.invert(Image.radial_gradient("L")).resize((n, n), Image.LANCZOS)
    layer = Image.new("RGBA", (n, n), color + (0,))
    layer.putalpha(g.point(lambda v: int(v * alpha)))
    m = Image.new("L", (n, n), 0)
    cx, cy, r = n * cx_ratio, n * cy_ratio, n * spread
    ImageDraw.Draw(m).ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
    m = m.filter(ImageFilter.GaussianBlur(n * 0.06))
    layer.putalpha(Image.composite(layer.getchannel("A"), Image.new("L", (n, n), 0), m))
    return layer


def _squircle_mask(n, radius_ratio=0.2237):
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, n - 1, n - 1],
                                        radius=int(round(radius_ratio * n)), fill=255)
    return m


def render(S: int) -> Image.Image:
    sk, fold, n_lines, curve_w, dot, badge, glow, paper_shadow = TIERS[S]
    n = S * SS
    mask = _squircle_mask(n)

    # 底：渐变 + 极淡左上辉光（都限制在圆角内）
    tile = _vertical_gradient(n, GRAD_TOP, GRAD_BOT)
    tile.putalpha(Image.composite(tile.getchannel("A"), Image.new("L", (n, n), 0), mask))
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    img.alpha_composite(tile)
    if glow:
        gl = _radial_glow(n, GLOW, 0.22)
        gl.putalpha(Image.composite(gl.getchannel("A"), Image.new("L", (n, n), 0), mask))
        img.alpha_composite(gl)

    def px(p):
        return (n / 2 + (p[0] - 50) * sk * n / 100.0,
                n / 2 + (p[1] - 50) * sk * n / 100.0)

    def u(v):
        return v * sk * n / 100.0

    x0, y0, x1, y1 = SHEET
    sx0, sy0 = px((x0, y0))
    sx1, sy1 = px((x1, y1))
    rr = int(round(u(SHEET_R)))

    # 纸下软阴影（让"纸"读成实物；属底内部层次，非外投影）
    if paper_shadow:
        sh = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        off = u(2.6)
        ImageDraw.Draw(sh).rounded_rectangle(
            [sx0 + off, sy0 + off * 1.8, sx1 + off, sy1 + off * 2.4],
            radius=rr, fill=SHADOW + (86,))
        sh = sh.filter(ImageFilter.GaussianBlur(u(3.2)))
        sh.putalpha(Image.composite(sh.getchannel("A"), Image.new("L", (n, n), 0), mask))
        img.alpha_composite(sh)

    d = ImageDraw.Draw(img)
    # 纸（白）
    if fold:
        fy = u(FOLD)
        d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=rr, fill=PAPER + (255,))
        d.polygon([(sx1 - fy, sy0), (sx1, sy0), (sx1, sy0 + fy)],
                  fill=(206, 223, 244, 255))            # 折角三角
    else:
        d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=rr, fill=PAPER + (255,))

    # 纸的 1px 淡描边（避免白纸直接压在亮蓝上"糊边"）
    d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=rr,
                        outline=(255, 255, 255, 210), width=max(1, int(round(u(1.1)))))

    # 文本行（深蓝）
    lw = max(1, int(round(u(3.0 if S >= 64 else 4.2))))
    for ly, lx0, lx1 in LINES[:n_lines]:
        d.line([px((lx0, ly)), px((lx1, ly))], fill=INK_ON_PAPER + (150,), width=lw)

    # 位移曲线（亮蓝 = 界面强调色）+ 测点
    pts = [px(p) for p in CURVE_PTS]
    d.line(pts, fill=CURVE + (255,), width=max(1, int(round(u(curve_w)))), joint="curve")
    if dot:
        r = u(DOT_R)
        ex, ey = pts[-1]
        d.ellipse([ex - r, ey - r, ex + r, ey + r], fill=CURVE + (255,))

    # 自动徽标：循环箭头（↻），压在纸的右下角；先铺一圈深蓝留缝再画箭头
    if badge:
        cx, cy = px(BADGE_C)
        r = u(BADGE_R)
        ring = int(round(u(2.6)))
        d.ellipse([cx - r - ring, cy - r - ring, cx + r + ring, cy + r + ring],
                  fill=GRAD_BOT + (255,))
        d.arc([cx - r, cy - r, cx + r, cy + r], start=-58, end=250,
              fill=PAPER + (255,), width=max(1, int(round(u(3.4)))))
        a0 = math.radians(-58)
        hx, hy = cx + r * math.cos(a0), cy + r * math.sin(a0)
        hh = r * 0.62
        d.polygon([(hx, hy - hh * 0.75), (hx + hh * 0.95, hy + hh * 0.1),
                   (hx - hh * 0.30, hy + hh * 0.62)], fill=PAPER + (255,))

    # 内框（1px 极淡）
    w = max(1, int(round(n * 0.004)))
    d.rounded_rectangle([w, w, n - 1 - w, n - 1 - w], radius=int(round(0.2237 * n)),
                        outline=(255, 255, 255, 26), width=w)
    return img.resize((S, S), Image.LANCZOS)


def png_size(path: str):
    with open(path, "rb") as fh:
        d = fh.read(33)
    return struct.unpack(">II", d[16:24])


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    made, bad = [], []
    for S in sorted(TIERS, reverse=True):
        p = os.path.join(OUT, "app-%d.png" % S)
        render(S).save(p, "PNG")
        w, h = png_size(p)
        made.append((S, w, h))
        if w != h:
            bad.append(p)

    ico_sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    imgs = [render(s) for s in ico_sizes]
    ico = os.path.join(OUT, "app.ico")
    imgs[-1].save(ico, format="ICO", sizes=[(s, s) for s in ico_sizes], append_images=imgs[:-1])
    with Image.open(ico) as im:
        embedded = sorted(im.ico.sizes()) if hasattr(im, "ico") else []
    if not embedded:
        bad.append(ico + "（读不到内嵌档位）")

    print("=== 具象版图标（报表纸 + 位移曲线 + 自动徽标）===")
    for S, w, h in made:
        print("  app-%-4d.png  %dx%d  %s" % (S, w, h, "正方形 ✅" if w == h else "非正方形 ❌"))
    print("  app.ico        内嵌 %d 档：%s" % (len(embedded), embedded))
    print("  产物目录：%s" % OUT)
    if bad:
        print("\n❌ 校验失败：%s" % bad)
        return 1
    print("\n✅ 全部正方形 + .ico 多档内嵌校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
