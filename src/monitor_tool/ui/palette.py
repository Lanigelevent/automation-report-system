"""亮/暗双主题调色板（设计令牌的**数据面**；2026-11-11 从 theme.py 拆出）。

为什么单独成文件（§297 · ADR-7 同族的大模块预算）：
  `theme.py` 同时承担「调色板数据 + 动态令牌 + 模式解析 + 字体阶梯」，已顶到
  受管模块预算；再往里加设计令牌会迫使预算上调。调色板是**纯数据**，与
  动态解析逻辑没有耦合 ⇒ 拆开后 `theme.py` 只留行为，`PALETTES` 仍由
  `theme` 模块 re-export（`from monitor_tool.ui.theme import PALETTES` 照旧可用）。

口径：两套调色板的**键集必须完全一致**（tests/test_gui_a11y.py G3 守卫）；
值必须是 `#RRGGBB`（非颜色令牌 —— 如圆角半径 —— 不要放进这里）。
"""
from __future__ import annotations

PALETTES = {
    "light": {
        "canvas": "#F4F4F6",
        "surface": "#FFFFFF",
        "surface2": "#FAFAFC",
        "surface3": "#F7F7F9",
        "line": "#E3E3E6",
        "linesoft": "#F0F0F2",
        "ink": "#16171A",
        "ink2": "#3A3A3E",
        "muted": "#66666C",
        "muted2": "#8E8E93",
        "tile": "#16171A",
        "tileline": "#3A3A3E",
        "ondark": "#FFFFFF",
        "ondarkmuted": "#C4C4C8",
        "onprimary": "#FFFFFF",
        "blue": "#0066CC",
        "bluehover": "#0071E3",
        "bluepress": "#0055B3",
        "bluesoft": "#EAF2FC",
        "accent": "#0066CC",
        "accenthover": "#0071E3",
        "ghostbg": "#EAF2FC",
        "ghosthover": "#D9E8F9",
        "ok": "#1F8A46",
        "oksoft": "#E9F7EE",
        "warn": "#A85A00",
        "warnsoft": "#FFF4E6",
        "danger": "#C7362B",
        "dangersoft": "#FDECEA",
        "info": "#0EA5E9",
        "hover": "#F1F5FB",
        "pressedbg": "#DCE8F8",
        "disabledbg": "#E9ECF1",
        "trough": "#EDEDF0",
        "disabledfg": "#8E8E93",
        "bannerpill": "#2A2A2E",
        "bannerpillhover": "#3A3A3E",
        "accent_block": "#0066CC",
        "accent_let": "#7C3AED",
        "accent_inline": "#0F766E",
        "accent_unknown": "#94A3B8",
        # 【第三波·视觉质感】阴影层次：用近背景色模拟 Tkinter 可达到的"浮起"感
        # Tkinter 不支持 box-shadow，用多层 highlight + 边框色差模拟
        "shadow_soft": "#D8DADE",    # 卡片浮起阴影（浅底下的柔和投影色）
        "shadow_mid": "#C5CACF",     # 弹窗/下拉阴影
        "shadow_strong": "#A8AEB5",  # 模态对话框强阴影
        # 圆角半径（仅作设计令牌记录；Tkinter 原生不支持圆角，供未来迁移或文档参考）
    },
    "dark": {
        "canvas": "#0C0D0F",
        "surface": "#1A1B1E",
        "surface2": "#222327",
        "surface3": "#1E1F23",
        "line": "#2E2F33",
        "linesoft": "#26272B",
        "ink": "#F5F5F7",
        "ink2": "#D2D2D7",
        "muted": "#9A9AA0",
        "muted2": "#6E6E73",
        "tile": "#000000",
        "tileline": "#343539",
        "ondark": "#FFFFFF",
        "ondarkmuted": "#A8A8AE",
        "onprimary": "#FFFFFF",
        "blue": "#0A5FD0",
        "bluehover": "#0B6FE8",
        "bluepress": "#0849A6",
        "bluesoft": "#1E3A5C",
        "accent": "#2997FF",
        "accenthover": "#5CAEFF",
        "ghostbg": "#1E3A5C",
        "ghosthover": "#24466B",
        "ok": "#3FCF6B",
        "oksoft": "#16352A",
        "warn": "#FFB340",
        "warnsoft": "#3D2C14",
        "danger": "#FF6B60",
        "dangersoft": "#421E1C",
        "info": "#38BDF8",
        "hover": "#26272B",
        "pressedbg": "#2C3038",
        "disabledbg": "#26272B",
        "trough": "#26272B",
        "disabledfg": "#6E6E73",
        "bannerpill": "#26272B",
        "bannerpillhover": "#343539",
        "accent_block": "#0A5FD0",
        "accent_let": "#6D28D9",
        "accent_inline": "#0F766E",
        "accent_unknown": "#6E6E73",
        # 【用户模拟 U-2】暗色阴影：必须比画布明显更深才能产生"浮起"效果。
        # 原值 #0A0A0C 与画布 #0C0D0F 差仅 #020203，人眼几乎不可分辨。
        # 改为 #000000（纯黑），与画布差 #0C0D0F，浮起感清晰。
        "shadow_soft": "#000000",
        "shadow_mid": "#000000",
        "shadow_strong": "#000000",
    },
}
