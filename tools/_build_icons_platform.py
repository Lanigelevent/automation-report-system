# -*- coding: utf-8 -*-
"""各平台图标形态打包（macOS .appiconset/.icns · Linux hicolor/SVG · 托盘与文件关联图标）。

**具象化改版后同步**（2026-09-18）：上一版本脚本 import 了 `HEX0`/`LINE0`（六边形几何），
而具象版把主形换成了「**报表纸 + 位移曲线 + 自动徽标**」，那两个常量已不存在 →
脚本直接 ImportError，**macOS/Linux/托盘/文件图标会停留在旧的抽象版**（与主图标不一致）。
本版改为复用 `_build_icons` 的**新几何**（SHEET / LINES / CURVE_PTS / FOLD）与 `render()`。

  macOS   AppIcon.appiconset（10 个 PNG，命名严格按 Xcode）+ app.icns（手写 ic07–ic14）
  Linux   hicolor/{16,24,32,48,64,128,256,512}/apps/monitor-report.png + scalable/*.svg
  托盘    3 态 × 2 主题 × 2 尺寸 = 12 个 —— **单色字形**：文档轮廓 + 曲线（32）/ 仅文档（16）
  文件关联 file-xlsm.ico（16,32,48,128,256）+ 3 PNG —— **白纸 + 蓝色内容**（不带蓝底：
           文件图标习惯是"文档"而不是"应用方块"）

托盘为什么出两套颜色：Windows 托盘跟随系统主题 —— 深色任务栏要白字形、浅色任务栏要墨字形；
只给一套必然在某一主题下看不见。

用法（WorkBuddy 隔离 venv，项目 venv 不装 Pillow）：
  <user>/.workbuddy/binaries/python/envs/default/Scripts/python.exe tools/_build_icons_platform.py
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


import io as _io
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image, ImageDraw                                                # noqa: E402

from _build_icons import (CURVE, CURVE_PTS, DOT_R, FOLD, INK_ON_PAPER, LINES,   # noqa: E402
                          PAPER, SHEET, SHEET_R, SS, png_size, render)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, "docs", "reports", "icons")

WHITE = (255, 255, 255, 255)
INK = (22, 23, 26, 255)                  # --c-ink 亮色（浅色任务栏用）
DANGER_DARK = (255, 107, 96, 255)        # --c-danger 暗色
DANGER_LIGHT = (199, 54, 43, 255)        # --c-danger 亮色
BLUE_SOLID = (0, 102, 204, 255)          # --c-blue
BLUE_ACCENT = (41, 151, 255, 255)        # --c-blue-accent
PAPER_EDGE = (227, 227, 230, 255)        # --c-line


def _geo(n, sk):
    """与主脚本同一套 100 盒换算（保证几何一致）。"""
    def px(p):
        return (n / 2 + (p[0] - 50) * sk * n / 100.0,
                n / 2 + (p[1] - 50) * sk * n / 100.0)

    def u(v):
        return v * sk * n / 100.0

    x0, y0, x1, y1 = SHEET
    return px((x0, y0)), px((x1, y1)), px, u


def draw_report_glyph(n, color, sk=1.0, with_curve=True, filled=False):
    """「报表纸 + 曲线」单色字形（托盘共用）。"""
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    (sx0, sy0), (sx1, sy1), px, u = _geo(n, sk)
    rr = int(round(u(SHEET_R)))
    lw = max(1, int(round(u(3.6))))
    if filled:
        d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=rr, fill=color)
    else:
        d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=rr, outline=color,
                            width=max(1, int(round(u(2.2)))))
    ly, lx0, lx1 = LINES[0]
    d.line([px((lx0, ly)), px((lx1, ly))], fill=color, width=lw)
    if with_curve:
        d.line([px(p) for p in CURVE_PTS], fill=color, width=lw, joint="curve")
        r = u(DOT_R)
        ex, ey = px(CURVE_PTS[-1])
        d.ellipse([ex - r, ey - r, ex + r, ey + r], fill=color)
    return img


def render_tray(S, state, light):
    col = (DANGER_LIGHT if light else DANGER_DARK) if state == "alert" else (INK if light else WHITE)
    sk = 1.34 if S <= 16 else 1.12
    img = draw_report_glyph(S * SS, col, sk=sk, with_curve=S >= 32)
    if state == "running":
        d = ImageDraw.Draw(img)
        cx = cy = S * SS * 0.77
        r = S * SS * 0.13
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  fill=(BLUE_SOLID if light else BLUE_ACCENT))
    return img.resize((S, S), Image.LANCZOS)


def render_file(S):
    """文件关联图标：白纸 + 蓝色内容（不带蓝底 —— 文件图标习惯是"文档"）。"""
    n = S * SS
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    (sx0, sy0), (sx1, sy1), px, u = _geo(n, 0.90)
    rr = int(round(u(SHEET_R)))
    d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=rr, fill=PAPER + (255,))
    d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=rr, outline=PAPER_EDGE,          # 已是 4 元组，勿再加 alpha
                        width=max(1, int(round(u(1.6)))))
    fy = u(FOLD)
    d.polygon([(sx1 - fy, sy0), (sx1, sy0), (sx1, sy0 + fy)], fill=(206, 223, 244, 255))
    lw = max(1, int(round(u(3.2))))
    for ly, lx0, lx1 in LINES:
        d.line([px((lx0, ly)), px((lx1, ly))], fill=INK_ON_PAPER + (150,), width=lw)
    d.line([px(p) for p in CURVE_PTS], fill=CURVE + (255,),
           width=max(1, int(round(u(3.4)))), joint="curve")
    if S >= 48:
        r = u(DOT_R)
        ex, ey = px(CURVE_PTS[-1])
        d.ellipse([ex - r, ey - r, ex + r, ey + r], fill=CURVE + (255,))
    return img.resize((S, S), Image.LANCZOS)


SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="{S}" height="{S}" viewBox="0 0 100 100">
  <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#3E90F0"/><stop offset="1" stop-color="#0B5BC4"/>
  </linearGradient></defs>
  <rect width="100" height="100" rx="22.37" fill="url(#g)"/>
  <rect x="26" y="15" width="48" height="70" rx="7" fill="#FFFFFF"/>
  <polygon points="57 15, 74 15, 74 32" fill="#CEDFF4"/>
  <path d="M34 31h32M34 39h21" stroke="#0B5BC4" stroke-opacity="0.59" stroke-width="3"/>
  <path d="M34 63 44 53 54 58 66 41" fill="none" stroke="#2997FF" stroke-width="3.4"
        stroke-linejoin="round" stroke-linecap="round"/>
  <circle cx="66" cy="41" r="2.7" fill="#2997FF"/>
  <circle cx="75" cy="75" r="14.6" fill="#0B5BC4"/>
  <path d="M64.4 70.3A12 12 0 0 1 82.6 66.7" fill="none" stroke="#FFFFFF" stroke-width="3.4"
        stroke-linecap="round"/>
</svg>
"""


def write_icns(path, images):
    """手写 .icns：ic07=128 · ic08=256 · ic09=512 · ic10=1024 · ic11=32 · ic12=64 · ic13=256 · ic14=512。"""
    chunks = [("ic07", 128), ("ic08", 256), ("ic09", 512), ("ic10", 1024),
              ("ic11", 32), ("ic12", 64), ("ic13", 256), ("ic14", 512)]
    body = b""
    for code, size in chunks:
        if size not in images:
            continue
        tmp = path + ".%d.png" % size
        images[size].save(tmp, "PNG")
        data = _io.open(tmp, "rb").read()
        os.remove(tmp)
        body += code.encode("ascii") + struct.pack(">I", len(data) + 8) + data
    with Path(path).open("wb") as fh:
        fh.write(b"icns" + struct.pack(">I", len(body) + 8) + body)


def main() -> int:
    made, bad = [], []
    macdir = os.path.join(BASE, "macos", "AppIcon.appiconset")
    os.makedirs(macdir, exist_ok=True)
    spec = [("icon_16x16", 16), ("icon_16x16@2x", 32), ("icon_32x32", 32), ("icon_32x32@2x", 64),
            ("icon_128x128", 128), ("icon_128x128@2x", 256), ("icon_256x256", 256),
            ("icon_256x256@2x", 512), ("icon_512x512", 512), ("icon_512x512@2x", 1024)]
    mac = {}
    for name, S in spec:
        im = render(S)
        im.save(os.path.join(macdir, name + ".png"), "PNG")
        mac.setdefault(S, im)
    with (Path(macdir) / "Contents.json").open("w", encoding="utf-8") as fh:
        fh.write('{\n  "images": [\n' + ",\n".join(
            '    {"filename": "%s.png", "idiom": "mac", "scale": "%sx", "size": "%sx%s"}'
            % (n, "2" if "@2x" in n else "1", int(s) // (2 if "@2x" in n else 1),
               int(s) // (2 if "@2x" in n else 1)) for n, s in spec)
            + '\n  ],\n  "info": {"author": "xcode", "version": 1}\n}\n')
    write_icns(os.path.join(BASE, "macos", "app.icns"), mac)
    made.append("macos/appiconset 10 个 + app.icns（%d 块）" % len(mac))

    for S in (16, 24, 32, 48, 64, 128, 256, 512):
        d = os.path.join(BASE, "linux", "hicolor", "%dx%d" % (S, S), "apps")
        os.makedirs(d, exist_ok=True)
        render(S).save(os.path.join(d, "monitor-report.png"), "PNG")
    svd = os.path.join(BASE, "linux", "hicolor", "scalable", "apps")
    os.makedirs(svd, exist_ok=True)
    with (Path(svd) / "monitor-report.svg").open("w", encoding="utf-8") as fh:
        fh.write(SVG.format(S=512))
    made.append("linux/hicolor 8 档 + scalable/monitor-report.svg")

    tdir = os.path.join(BASE, "system")
    os.makedirs(tdir, exist_ok=True)
    for state in ("normal", "running", "alert"):
        for theme, light in (("light", True), ("dark", False)):
            for S in (16, 32):
                render_tray(S, state, light).save(
                    os.path.join(tdir, "tray-%s-%s-%d.png" % (state, theme, S)), "PNG")
    made.append("system/tray-*：3 态 × 2 主题 × 2 尺寸 = 12 个")

    for S in (16, 32, 128):
        render_file(S).save(os.path.join(tdir, "file-xlsm-%d.png" % S), "PNG")
    fi = [render_file(s) for s in (16, 32, 48, 128, 256)]
    fi[-1].save(os.path.join(tdir, "file-xlsm.ico"), format="ICO",
                sizes=[(s, s) for s in (16, 32, 48, 128, 256)], append_images=fi[:-1])
    made.append("system/file-xlsm.ico（16,32,48,128,256）")

    for dp, _dn, fn in os.walk(BASE):
        for f in fn:
            if f.endswith(".png"):
                w, h = png_size(os.path.join(dp, f))
                if w != h:
                    bad.append("%s %dx%d" % (f, w, h))
    with Image.open(os.path.join(tdir, "file-xlsm.ico")) as im:
        ico_sizes = sorted(im.ico.sizes())
    with open(os.path.join(BASE, "macos", "app.icns"), "rb") as fh:
        head = fh.read(4)

    print("=== 各平台形态（具象版：报表纸 + 曲线 + 自动徽标）===")
    for m in made:
        print("  ·", m)
    print("\n  .ico 内嵌：%s" % ico_sizes)
    print("  .icns 头：%s（%s）" % (head, "OK" if head == b"icns" else "❌"))
    print("  全部 PNG 正方形：%s" % ("✅" if not bad else "❌ " + str(bad)))
    if bad or head != b"icns":
        return 1
    print("\n✅ 平台形态全部产出且校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
