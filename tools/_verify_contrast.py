#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""配色对比度守卫（W3-7① · §215）：令牌级配对必须达 WCAG AA，且覆盖面对账。

它守什么
--------
W1-6 那轮手工把配色调到达标（`index.css` 里留着当时的实测注释：「原 #8E8E93 在白卡 3.26、
画布 2.97，四个组合全不达标」）。**但注释不是判据** —— 今天有人把一个 `--c-*` 值改到让某个
组合掉到 4.2，没有任何东西会变红。本守卫把「比值」变成机器判。

数据源（三处，都不抄第二份）
--------------------------
* `web/frontend/src/index.css` 的 `:root`（浅色）与 `.dark`（暗色）两套 `--c-*` 三元组
  （形如 ``--c-ink: 22 23 26;``），字号取同文件的 `--fs-*`；
* `web/frontend/tailwind.config.js` 的 `theme.extend.colors` ⇒ 工具类名 ⇄ 令牌的映射
  （**不在本文件里再抄一份映射**：那里改名而这里还认旧名，就是又一处「两份真值」）；
* 组件源码 `web/frontend/src/**/*.tsx`（排除 `*.test.tsx` 与 `src/test/`，与 tailwind 的
  content 排除口径一致）—— 配对从**实际写法**里推，不靠我手写。

配对从哪来（能推的绝不手写）
----------------------------
* **自动**：同一个 `className` 串里同时出现 `text-<色>` 与 `bg-<色>` ⇒ 那是"自己就是背景"的
  元素（徽标、胶囊、遮罩上的控件），正是最容易出问题的地方；CSS 规则里同一串 `@apply` 同时
  出现 `bg-X` 与 `text-Y` 也算（`.chip-ok { @apply bg-ok-soft text-ok; }` 就是这个形状）。
* **声明**：底色来自祖先的那些（正文压在卡片/画布上、深色面板上的白字）。每条都带**出处**，
  守卫核验出处仍在场（判据 2）⇒ 注册表既不能凭空造配对，也不能留着实现里已经消失的配对。
  出处认两种等价写法：显式 `background: rgb(var(--c-*))` 与编译后等价的 `@apply bg-*`
  （本仓 `.card` 走的是后者；不认 ⇒ 注册表里 8 条「卡片底」被误判「不在场」，本轮实测）。
* **暗色侧改前景**：同一选择器若在 `.dark <选择器>` 里另设了文字色（`.dark .chip-blue` 用
  `@apply text-blue-hover`，或显式 `color: rgb(var(--c-…))`），判暗色那一侧就用**覆盖后的令牌**
  —— 覆盖不是免检通道：覆盖后仍不达标照样红，而判据看不见覆盖会把已经修好的代码判红。

阈值（判的是"文字能不能读清"，不是审美）
----------------------------------------
* 正文 4.5:1（WCAG 2.1 AA · 1.4.3）‖ 大字 3.0:1 —— **只有**配对给出 `size_token` 且该
  `--fs-*` 实测 ≥ 24px 才降档（"自称是大字"不作数，字号取不到也一律按 4.5）‖
  非文字（图标、描边、焦点环）3.0:1（1.4.11）。
* **明暗两侧各判一次**，任一侧不达标即红 —— 本仓历史上出的正是「浅色够用、暗色翻车」
  （本轮第一跑就抓到一条：暗色下选中态底部标签的 `--c-blue` 压在 `--c-blue-soft` 软底上只有
  3.84，而那是 12px 小字）。

四条判据（`--selftest` 逐格注入实证）
------------------------------------
1. 任一配对在任一侧低于其阈值 ⇒ 判红，打印配对名、两侧比值、阈值与**依据**。
2. 声明配对的出处不成立（前景规则/工具类不在场 ‖ 底色出处没设那个令牌）⇒ 判红。
3. 覆盖对账：每个 `--c-*` 令牌要么参与配对，要么在 `NON_TEXT_TOKENS` / `DECORATIVE_TOKENS`
   里带理由；新增未归类 ⇒ 红；归类了但令牌已不在 CSS 里 ⇒ 也红（陈旧豁免）。计数全打印。
4. 防恒真下限：解析出的令牌数、自动配对数、声明配对数任一低于下限 ⇒ 红
   （源文件改名/正则读空 ⇒ 覆盖面塌了不许当「全部达标」）。

诚实边界（不许读成「无障碍已被全面看护」）
------------------------------------------
* 判的是**令牌级配对**。渐变底（`.side-nav` 的两段渐变、`--tile-glow`）、`rgb(255 255 255 / .17)`
  这类**背景侧**的字面 alpha、图片上的文字，本守卫看不见 —— 需要真渲染。前景侧的 alpha
  （如 `white@.66`）与玻璃层（`tile/.86` 压画布）已经按混合后的实际色建模，所以那类是判的。
* 不看行高/字距/语言混排的可读性；**键盘可达与焦点顺序是 W3-7 的 ②③**（走浏览器通道），
  不在这条静态算术里。
* 组件里 Tailwind 的 `dark:` **变体写法**（`className="text-ink dark:text-ink2"`）目前不解析 ——
  只认 CSS 里的 `.dark 选择器` 覆盖。现量依据：全仓 `dark:` 只出现在 `ErrorBoundary.tsx` 的
  `slate-*`（Tailwind 默认色板，不是本仓 `--c-*` 令牌）⇒ 这条分支现在没有真实消费者，硬写就是
  一段验证不了的覆盖面。**哪天有人用令牌写 `dark:text-*`，这里会静默漏判**，所以把它记在边界上。
* 只覆盖 `web/frontend`（桌面外壳与 WebView 用同一份 CSS ⇒ 同一份真值）。

用法
----
    py -3 tools/_verify_contrast.py            # 判定（不达标 / 未归类 ⇒ 退出码 1）
    py -3 tools/_verify_contrast.py --selftest # 注入实证（合成语料 + 现仓核账，不写仓内文件）
    py -3 tools/_verify_contrast.py --report   # 打印全部配对与比值，不因判红而退出 1（标定用）

退出码：0 = 全部达标；1 = 判红；2 = 配色源读不到（显式不判，不当通过）。
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 默认 cp936；打印中文/符号会 UnicodeEncodeError
# ⇒ 「守卫崩了」与「判红了」不可分。判定只看结构，不看解码后的文本）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import argparse
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

CSS_REL = "web/frontend/src/index.css"
TW_REL = "web/frontend/tailwind.config.js"
SRC_REL = os.path.join("web", "frontend", "src")

TEXT_AA = 4.5            # WCAG 1.4.3 正文
LARGE_AA = 3.0           # WCAG 1.4.3 大字
UI_AA = 3.0              # WCAG 1.4.11 非文字 UI 组件
LARGE_MIN_PX = 24.0      # 唯一的大字依据：CSS 里实测到的 --fs-* 值

MIN_TOKENS = 20          # 防恒真下限：实测 32 个 --c-* 令牌
MIN_AUTO_PAIRS = 5       # 自动配对种类下限：§215 实测 11 种（修掉 fg/bg 传反的重复计数前是 15）
MIN_DECLARED_PAIRS = 12  # 声明配对下限：注册表被清空 = 覆盖面塌 ⇒ 判红

_SKIP_DIR = ("test", "node_modules")
_SKIP_NAME = ".test."

# 出处（provenance）用小元组写，避免字符串前缀被误读：
#   ("util", "text-muted")                 ⇒ 组件 className 或 CSS @apply 里仍在用这个工具类
#   ("color", ".tab[aria-selected='true']", "--c-blue")
#                                           ⇒ CSS 里该选择器规则把该令牌设成了 color
#   ("bg", ".card", "--c-surface")         ⇒ 该选择器把该令牌设成 background
#   ("apply-bg", "bg-canvas")              ⇒ CSS 里有规则 @apply 了这个底色类（body 默认底）
#   ("white-color", ".btn-primary")         ⇒ 该规则把文字设成纯白（@apply text-white 或 #fff）
DECLARED_PAIRS = (
    {"name": "正文 · 画布底", "fg": "--c-ink", "bg": "--c-canvas",
     "fg_src": ("util", "text-ink"), "bg_src": ("apply-bg", "bg-canvas"),
     "why": "body @apply bg-canvas text-ink（整站默认文字）"},
    {"name": "正文 · 卡片底", "fg": "--c-ink", "bg": "--c-surface",
     "fg_src": ("util", "text-ink"), "bg_src": ("bg", ".card", "--c-surface"),
     "why": "卡片是文字的主要载体"},
    {"name": "次要文字 · 卡片底", "fg": "--c-muted", "bg": "--c-surface",
     "fg_src": ("util", "text-muted"), "bg_src": ("bg", ".card", "--c-surface"),
     "why": "W1-6 就是为这一对把 #8E8E93 调深的"},
    {"name": "次要文字 · 画布底", "fg": "--c-muted", "bg": "--c-canvas",
     "fg_src": ("util", "text-muted"), "bg_src": ("apply-bg", "bg-canvas"),
     "why": "卡外的说明文字"},
    {"name": "最浅文字 · 卡片底", "fg": "--c-muted-2", "bg": "--c-surface",
     "fg_src": ("util", "text-muted2"), "bg_src": ("bg", ".card", "--c-surface"),
     "why": "最浅一档（5.07 / 5.03，贴着阈值 ⇒ 再调浅必先过这里）"},
    {"name": "最浅文字 · 画布底", "fg": "--c-muted-2", "bg": "--c-canvas",
     "fg_src": ("util", "text-muted2"), "bg_src": ("apply-bg", "bg-canvas"), "why": "同上，画布侧"},
    {"name": "次级正文 · 卡片底", "fg": "--c-ink-2", "bg": "--c-surface",
     "fg_src": ("util", "text-ink2"), "bg_src": ("bg", ".card", "--c-surface"),
     "why": "表头与次级正文"},
    {"name": "链接蓝 · 卡片底", "fg": "--c-blue", "bg": "--c-surface",
     "fg_src": ("util", "text-blue"), "bg_src": ("bg", ".card", "--c-surface"),
     "why": "链接与选中态文字"},
    {"name": "链接蓝 · 画布底", "fg": "--c-blue", "bg": "--c-canvas",
     "fg_src": ("util", "text-blue"), "bg_src": ("apply-bg", "bg-canvas"), "why": "卡外链接"},
    {"name": "成功 · 卡片底", "fg": "--c-ok", "bg": "--c-surface",
     "fg_src": ("util", "text-ok"), "bg_src": ("bg", ".card", "--c-surface"), "why": "状态文字"},
    {"name": "告警 · 卡片底", "fg": "--c-warn", "bg": "--c-surface",
     "fg_src": ("util", "text-warn"), "bg_src": ("bg", ".card", "--c-surface"), "why": "状态文字"},
    {"name": "危险 · 卡片底", "fg": "--c-danger", "bg": "--c-surface",
     "fg_src": ("util", "text-danger"), "bg_src": ("bg", ".card", "--c-surface"),
     "why": "错误/失败文字（软底那一档由自动配对的 chip 覆盖）"},
    # 底部标签栏已改为无软底的 iOS 式选中态；旧 .tab::before 配对随样式下线。
    {"name": "实心主按钮白字", "fg": "--c-on-dark", "bg": "--c-blue-solid",
     "fg_src": ("white-color", ".btn-primary"), "bg_src": ("bg", ".btn-primary", "--c-blue-solid"),
     "why": "底必须用 solid 而不是前景蓝（注释里记着 3.02 那次翻车）"},
    {"name": "顶栏分段未选中（white@.66）", "fg": "--c-on-dark", "bg": "--c-tile",
     "alpha": 0.66, "fg_src": ("color-literal", ".seg-on-dark button"),
     "bg_src": ("bg", ".glass-dark", "--c-tile"),
     "bg_alpha": 0.86, "bg_alpha_dark": 0.78, "bg_over": "--c-canvas",
     "why": "CSS 写的是 rgb(255 255 255 / .66) ⇒ 按混合后的实际色判，不拿纯白蒙"},
    {"name": "深色面板次要白", "fg": "--c-on-dark-muted", "bg": "--c-tile",
     "fg_src": ("util", "text-ondarkmuted"), "bg_src": ("bg", ".glass-dark", "--c-tile"),
     "bg_alpha": 0.86, "bg_alpha_dark": 0.78, "bg_over": "--c-canvas",
     "why": "tokenized 的次要白（面板上未选中/辅助信息）"},
    # —— toast 深底上的语义色（2026-12-07 新增）——
    # 为什么单列：toast 底恒为 --c-tile（深色），若直接用主题语义色，浅色主题下
    # ok/warn/danger 实测只有 3.32 / 3.52 / 3.41:1（14px 需 4.5），撤销按钮的
    # blue-accent 也只有 4.46:1 —— 恰恰是用户最需要读的"成功/失败/警告"回执。
    {"name": "toast 成功色 · toast 深底", "fg": "--c-ok-on-dark", "bg": "--c-tile",
     "fg_src": ("color", ".toast-item .text-ok", "--c-ok-on-dark"),
     "bg_src": ("bg", ".toast-item", "--c-tile"),
     "why": "浅色主题的 --c-ok 压深底只有 3.32:1"},
    {"name": "toast 告警色 · toast 深底", "fg": "--c-warn-on-dark", "bg": "--c-tile",
     "fg_src": ("color", ".toast-item .text-warn", "--c-warn-on-dark"),
     "bg_src": ("bg", ".toast-item", "--c-tile"),
     "why": "浅色主题的 --c-warn 压深底只有 3.52:1"},
    {"name": "toast 危险色 · toast 深底", "fg": "--c-danger-on-dark", "bg": "--c-tile",
     "fg_src": ("color", ".toast-item .text-danger", "--c-danger-on-dark"),
     "bg_src": ("bg", ".toast-item", "--c-tile"),
     "why": "浅色主题的 --c-danger 压深底只有 3.41:1"},
    {"name": "toast 撤销按钮 · toast 深底", "fg": "--c-blue-on-dark", "bg": "--c-tile",
     "fg_src": ("color", ".toast-action", "--c-blue-on-dark"),
     "bg_src": ("bg", ".toast-item", "--c-tile"),
     "why": "blue-accent 压深底 4.46:1，差 0.04 不达 AA"},
)

#: 参与判定但**不是文字**的令牌（阈值 3.0 档；本身不配对比对，只归类）
NON_TEXT_TOKENS = {
    "--c-blue-solid-hover": "实心按钮 hover 底色（其上文字由「实心主按钮」同族配对判）",
    "--c-blue-solid-press": "实心按钮按压底色（同上）",
    "--c-blue-accent": "导航选中条 / 半透明选中底 / 内描边 —— 都是非文字 UI（1.4.11 档）；"
                       "其上白字由「深色面板上的白字」那条判（本轮第一版把它当文字配对写了，"
                       "出处核验直接判『text-accent 这个类根本没人用』——这就是判据在拦凭空造的配对）",
}

#: 不参与文字对比的令牌：底面色 / 描边 / 渐变 / 阴影 / 焦点环。**必须带理由**（判据 3）。
DECORATIVE_TOKENS = {
    "--c-canvas": "画布底（作背景参与配对）",
    "--c-surface": "卡片底（同上）",
    "--c-surface-2": "内凹/悬浮底（auto 配对里出现）",
    "--c-surface-3": "更深一档底（auto 配对里出现）",
    "--c-tile": "深色面板底（参与声明配对）",
    "--c-blue-soft": "选中态软底（参与声明配对）",
    "--c-ok-soft": "成功徽标软底（参与 auto 配对）",
    "--c-warn-soft": "告警徽标软底（同上）",
    "--c-danger-soft": "危险徽标软底（同上）",
    "--c-line": "描边与滚动条 —— 非文字（1.4.11 一类，由视觉基线 + 人工核）",
    "--c-line-soft": "更浅描边（同上）",
    "--c-tile-line": "深色面板描边（同上）",
    "--c-shim-1": "骨架屏渐变端点（background-image，非文字）",
    "--c-shim-2": "骨架屏渐变亮端（同上）",
    "--c-blue-glow": "发光阴影 / filter（非文字）",
    "--c-blue-hover": "既是 focus outline 色，也参与暗色标签补偿 ⇒ 见 DECLARED_PAIRS",
    "--c-ink-2": "次级文字色（参与声明配对）",
    "--c-blue-press": "前景蓝按压态（当前没有文字配对引用 ⇒ 只登记，改动前先确认用在哪儿）",
    "--c-blue-accent-hover": "强调蓝 hover（当前零引用 ⇒ 只登记）",
}


# --------------------------------------------------------------------------- #
# 解析层
# --------------------------------------------------------------------------- #
def strip_css_comments(css: str) -> str:
    """去掉 ``/* … */``：**不剥就会把注释当选择器的一部分**，出处核验全线误判（本轮实测踩过）。"""
    return re.sub(r"/\*.*?\*/", " ", css, flags=re.S)


def flatten_at_rules(css: str) -> str:
    """去掉 ``@media`` / ``@supports`` / ``@layer`` 这类**包裹层**（保留其中的规则），
    并整块删掉 ``@keyframes``。**先剥注释再扫** —— 这不是讲究，是本轮量出来的 bug（见下）。

    为什么不按嵌套花括号做完整解析：本守卫要的是「哪条选择器设了什么属性」，包裹层只是让同一条
    规则多一层壳 ⇒ 平铺后语义不变。

    两件事各有各的凭据，别混着写（第一版这里写的是**我编的故事**：说「`.tab` 与本轮修的
    ``.dark .tab`` 都在 `@media (max-width: …)` 里，扁平正则看不见」—— 实测 `index.css` 全文只有
    一个 `@media (prefers-reduced-motion)`，那两条规则在 `@layer components` 里，而扁平正则**本来就
    看得见**媒体里的规则。量法：把本函数换成恒等 ⇒ 五处关键出处与 `judge()` 的读数**逐键相同**）：

    * **整块删 ``@keyframes`` 是承重的**：不删 ⇒ ``from`` / ``to``（或 ``0%`` 这类百分比帧）会被当成
      **选择器**，而关键帧体里写的正是 ``color:`` / ``background:`` ⇒ 「某选择器把某令牌设成文字色」
      这种出处会在根本不渲染的地方成立（S13 用同一份字节的 A/B 钉住）。
    * **先剥注释也是承重的**（本轮实测到的自家 bug）：包裹层扫描认的是
      ``@[a-zA-Z-]+[^{};]*\\{``，而**注释里提到的** `@keyframes` / `@layer` 一样匹配得上 —— 本仓
      `index.css` 那段「放在 @layer 之外：@keyframes 嵌在 @layer 里会被部分构建链路丢弃…」的注释
      一路吃到下一条真规则的 `{`，于是把紧跟其后的 ``.anim-item { … }`` **当成 keyframes 整块删掉**。
      今天它没改变任何判定（那条规则不含颜色），但同一形状砸中的若是颜色规则，就是「出处不在场」的
      假红或一条配对静默消失的假绿 ⇒ S14 钉住「注释里的 at 词不许冒充语法」。
    * 近似口径（如实记着）：注释一律换成**一个空格** ⇒ `.a/*x*/.b` 会读成后代选择器 `.a .b`；
      本仓没有这种写法，有则是下一条要修的。
    """
    css = strip_css_comments(css)
    out, i, n = [], 0, len(css)
    while i < n:
        m = re.compile(r"@([a-zA-Z-]+)[^{};]*\{").search(css, i)
        if not m:
            out.append(css[i:])
            break
        kind = m.group(1).lower()
        out.append(css[i:m.start()])
        if kind == "keyframes":
            i = _skip_block(css, m.end() - 1)      # 整块丢掉
            continue
        i = m.end() - 1                            # 指向包裹层的 {
        depth, j = 0, i
        while j < n:
            if css[j] == "{":
                depth += 1
            elif css[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        inner_start = i + 1
        inner_end = min(j, n)
        out.append(flatten_at_rules(css[inner_start:inner_end]))   # 递归：媒体里还能套媒体
        i = inner_end + 1
        # 外层的那个 } 丢掉，内层内容已经拼进去
    return "".join(out)


def _skip_block(text: str, open_idx: int) -> int:
    """返回 ``text[open_idx] == '{'`` 那个块的结束位置（块后一位）。"""
    depth, i = 0, open_idx
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def css_rule_blocks(css: str):
    """产出 (选择器片段列表, 规则体) —— 先展平包裹层，所以媒体查询里的规则也看得见。"""
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", flatten_at_rules(css)):
        sels = [" ".join(s.split()) for s in strip_css_comments(m.group(1)).split(",")]
        yield [s for s in sels if s], m.group(2)


def parse_css_tokens(css: str) -> tuple[dict, dict, dict]:
    """解出 (浅色令牌, 暗色令牌, 字号档)。暗色块里的同名条目覆盖浅色值。"""
    def toks(body: str) -> dict:
        out = {}
        for k, v in re.findall(r"(--c-[a-z0-9-]+)\s*:\s*([0-9][0-9 ]*)\s*;", body):
            parts = [int(x) for x in v.split()]
            if len(parts) == 3 and all(x <= 255 for x in parts):
                out[k] = (parts[0], parts[1], parts[2])
        return out

    def block(name: str) -> str:
        m = re.search(r"(?m)^%s\s*\{([^{}]*)\}" % re.escape(name), css)
        return m.group(1) if m else ""

    light = toks(block(":root"))
    dark = dict(light)
    dark.update(toks(block(".dark")))
    sizes = {k: float(v) for k, v in re.findall(r"(--fs-[a-z0-9-]+)\s*:\s*(\d+(?:\.\d+)?)px", css)}
    return light, dark, sizes


def parse_tw_aliases(tw: str) -> dict:
    """解析 ``theme.extend.colors`` ⇒ 工具类名 ⇄ 令牌（支持一层嵌套 ``blue: {DEFAULT, hover}``）。

    为什么不用平铺正则：嵌套里的 ``hover: 'rgb(var(--c-blue-hover)…)'`` 会被当成顶层类名
    ``text-hover``，于是真实类名 ``text-blue-hover`` 永远匹配不上 —— 覆盖面会**静默缺一半**。
    """
    start = tw.find("colors:")
    if start < 0:
        return {}
    i = tw.index("{", start)
    depth, path, out, buf = 0, [], {}, ""
    while i < len(tw):
        ch = tw[i]
        if ch == "{":
            depth += 1
            key = re.search(r"([A-Za-z0-9_]+)\s*:\s*$", buf)
            path.append(key.group(1) if key else "")
            buf = ""
        elif ch == "}":
            depth -= 1
            m = re.search(r"([A-Za-z0-9_]+)\s*:\s*['\"]rgb\(var\((--c-[a-z0-9-]+)\)", buf)
            if m:
                out[_tw_name(path, m.group(1))] = m.group(2)
            buf = ""
            if path:
                path.pop()
            if depth <= 0:
                break
        elif ch == ",":
            m = re.search(r"([A-Za-z0-9_]+)\s*:\s*['\"]rgb\(var\((--c-[a-z0-9-]+)\)", buf)
            if m:
                out[_tw_name(path, m.group(1))] = m.group(2)
            buf = ""
        else:
            buf += ch
        i += 1
    return {k: v for k, v in out.items() if k}


def _tw_name(path: list, key: str) -> str:
    """Tailwind 的嵌套键拼法：DEFAULT 取父名，其余用 '-' 连接。"""
    parts = [p for p in path if p]
    if key == "DEFAULT":
        return parts[-1] if parts else ""
    return "-".join(parts + [key])


# --------------------------------------------------------------------------- #
# 算术层（WCAG 2.1）
# --------------------------------------------------------------------------- #
def rel_lum(rgb) -> float:
    """相对亮度：sRGB 线性化后按 0.2126/0.7152/0.0722 加权。"""
    def chan(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (chan(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    """两色对比度（1.0 ~ 21.0）。"""
    la, lb = rel_lum(a), rel_lum(b)
    if la < lb:
        la, lb = lb, la
    return (la + 0.05) / (lb + 0.05)


def blend_over(fg, alpha: float, bg) -> tuple:
    """前景按 alpha 叠到背景上的实际颜色（与浏览器合成的近似一致）。"""
    return tuple(int(round(alpha * f + (1 - alpha) * b)) for f, b in zip(fg, bg))


# --------------------------------------------------------------------------- #
# 配对层
# --------------------------------------------------------------------------- #
def _iter_source_files(root: str):
    src = os.path.join(root, SRC_REL)
    for dirpath, dirnames, fnames in os.walk(src):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIR]
        for fn in fnames:
            if fn.endswith((".tsx", ".ts")) and _SKIP_NAME not in fn:
                yield os.path.join(dirpath, fn)


def scan_auto_pairs(root: str, alias: dict, css: str) -> list[dict]:
    """自动配对：① 组件 className 里 text-X 与 bg-X 同串 ‖ ② CSS 规则里 @apply 同串。

    推出来源选择器后还要**再读一遍 `.dark 同一选择器`**（`dark_text_override`）：暗色侧改了
    前景，判据就得跟着改 —— 否则「暗色翻车」这一维会把已经修好的代码判红。
    """
    names = sorted(alias)
    if not names:
        return []
    found: dict = {}

    def add(fg_cls: str, bg_cls: str, where: str, sel: str = "") -> None:
        f, b = alias.get(fg_cls), alias.get(bg_cls)
        if not f or not b or f == b:
            return
        hit = found.setdefault((f, b), {"fg": f, "bg": b, "kind": "text",
                                        "name": "auto · text-%s / bg-%s" % (fg_cls, bg_cls),
                                        "src": where})
        if sel and not hit.get("sel"):
            hit["sel"] = sel        # 暗色覆盖按**选择器**找，同一配对可能由多处 @apply 供出

    for path in _iter_source_files(root):
        rel = _rel(path, root)
        try:
            text = open(path, encoding="utf-8").read()
        except OSError:
            continue
        for m in re.finditer(r"className=\s*[\"'`]([^\"'`]*)", text):
            words = m.group(1).split()
            for w in words:
                if w.startswith("text-") and w[5:] in alias:
                    for v in words:
                        if v.startswith("bg-") and v[3:] in alias:
                            add(w[5:], v[3:], rel)
    for sels, body in css_rule_blocks(css):        # CSS 里的 @apply 同一串也算
        for decl in body.split(";"):
            if "@apply" not in decl:
                continue
            words = decl.replace("@apply", " ").split()
            for w in words:
                if w.startswith("text-") and w[5:] in alias:
                    for v in words:
                        if v.startswith("bg-") and v[3:] in alias:
                            # 实参顺序 = (前景类名, 底色类名)。第一版这里传反了，于是配对名读成
                            # 「text-blue-soft / bg-blue」——**文字与底互换**。比值是对称的，所以
                            # 判定数字没变、也就没人发现；但 fg/bg 一反，暗色覆盖、alpha 叠色、
                            # 大字降档这三件事全打在错的那一侧上。
                            add(w[5:], v[3:], "index.css:%s" % (sels[0] if sels else "?"),
                                sel=(sels[0] if sels else ""))
    for p in found.values():                        # 暗色侧改了前景 ⇒ 记下来，判暗色时用新值
        ov = dark_text_override(css, p.get("sel", ""), alias)
        if ov and ov != p["fg"]:
            p["fg_dark"] = ov
    return list(found.values())


def util_in_use(root: str, util: str, css: str = "") -> bool:
    """工具类是否仍在场：组件里出现，或 CSS 的 @apply 里出现（两处都算实现）。"""
    pat = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(util))
    if css and pat.search(css):
        return True
    for path in _iter_source_files(root):
        try:
            if pat.search(open(path, encoding="utf-8").read()):
                return True
        except OSError:
            continue
    return False


def rule_sets(css: str, selector: str, prop: str, token: str | None = None,
              alias: dict | None = None) -> bool:
    """某选择器的规则是否设了该属性（``token`` 给了就必须把该令牌设成那个值）。

    ``prop`` 是**属性名**（``color`` / ``background``），不是正则 —— 第一版把
    ``background(?:-color)?`` 当正则传进来又 ``re.escape`` 掉了，于是所有底色出处**全部误判为
    不在场**（判据反过来咬注册表，本轮实测）。别名在这里显式列出，可读 also 可核。
    遍历**所有**匹配块：同名选择器出现多次时只要有
    一处成立即算在场 —— "第一处不匹配就判失"会把有效出处误杀。

    ``alias`` 给了则 ``@apply bg-surface`` 这类**编译后等价**的写法也算设了该令牌（Tailwind 把它
    编成 ``background-color: rgb(var(--c-surface))``）。不认它 ⇒ 注册表里所有「卡片底」出处都被判
    「不在场」（本轮实测 8 条），可那件事在实现里**确实成立** —— 那是判据在撒谎，不是注册表在撒谎。
    类名边界用 ``(?![\\w-])``：``bg-blue`` 若允许后接 ``-soft``，就会把「软底」认成「前景蓝」，
    出处核验从此分不开这两个档。
    """
    props = {"background": ("background", "background-color"), "color": ("color",)}.get(prop, (prop,))
    pat = re.compile(r"(?:^|[\s;])(?:%s)\s*:\s*([^;]+)" % "|".join(map(re.escape, props)))
    pre = {"background": "bg-", "color": "text-"}.get(prop, "")
    for sels, body in css_rule_blocks(css):
        if selector not in sels:
            continue
        for m in pat.finditer(body):
            val = m.group(1)
            if token is None:
                return True
            if "var(%s)" % token in val:
                return True
        if token and alias and pre:
            for cls, tok in sorted(alias.items()):
                if tok == token and re.search(r"@apply[^;]*(?<![\w-])%s%s(?![\w-])"
                                              % (pre, re.escape(cls)), body):
                    return True
    return False


def dark_text_override(css: str, base_sel: str, alias: dict) -> str | None:
    """``.dark <原选择器>`` 对**文字色**的覆盖 —— 本仓两种形状都认，返回覆盖后的令牌。

    * ``.dark .chip-blue { @apply text-blue-hover; }`` —— 同串 @apply；
    * ``.dark .tab[aria-selected='true'] { color: rgb(var(--c-blue-hover)); }`` —— 显式声明。

    为什么必须认：暗色侧改了前景而判据还拿浅色那个令牌去算，「暗色翻车」这一维就会**反过来咬已经
    修好的代码**（本轮第一跑就是这样误报 chip-blue 一族：3.84 早被 `.dark` 覆盖成 4.93 了）。
    它同时也有牙：覆盖后仍不达标 ⇒ 照样判红 —— 覆盖不是免检通道。
    """
    if not base_sel:
        return None
    target = ".dark " + base_sel
    for sels, body in css_rule_blocks(css):
        if target not in sels:
            continue
        for decl in body.split(";"):
            if "@apply" in decl:
                for w in decl.replace("@apply", " ").split():
                    if w.startswith("text-") and w[5:] in alias:
                        return alias[w[5:]]
            m = re.search(r"(?:^|[\s;])color\s*:\s*rgb\(var\((--c-[a-z0-9-]+)\)", decl)
            if m:
                return m.group(1)
    return None


def rule_is_white_text(css: str, selector: str) -> bool:
    """该规则的"文字色"是不是纯白（``@apply text-white`` 或 ``color: #fff`` / ``rgb(255 …)``）。"""
    for sels, body in css_rule_blocks(css):
        if selector not in sels:
            continue
        if re.search(r"@apply[^;]*\btext-white\b", body):
            return True
        for m in re.finditer(r"(?:^|[\s;])color\s*:\s*([^;]+)", body):
            v = m.group(1).replace(" ", "").lower()
            if v.startswith("#fff") or v.startswith("rgb(255,255,255"):
                return True
    return False


def verify_src(root: str, css: str, src, fg_token: str, alias: dict | None = None) -> bool:
    """出处核验（判据 2）：每种出处都有明确的"在什么情况下算在场"，不靠模糊字符串匹配。"""
    kind = src[0]
    if kind == "util":
        return util_in_use(root, src[1], css)
    if kind == "color":
        return rule_sets(css, src[1], "color", fg_token, alias)
    if kind == "bg":
        return rule_sets(css, src[1], "background", src[2], alias)
    if kind == "apply-bg":
        # 边界同 rule_sets：`bg-canvas` 不许匹配到 `bg-canvas-2` 这种"看着像"的类名。
        return bool(re.search(r"@apply[^;]*(?<![\w-])%s(?![\w-])" % re.escape(src[1]),
                              strip_css_comments(css)))
    if kind == "white-color":
        return rule_is_white_text(css, src[1])
    if kind == "color-literal":
        return rule_sets(css, src[1], "color")
    return False


def threshold_for(pair: dict, sizes: dict) -> tuple[float, str]:
    """阈值与依据 —— 依据必须打印，否则"过/不过"看起来像凭感觉定的。"""
    if pair.get("kind") == "ui":
        return UI_AA, "非文字 UI 组件（WCAG 1.4.11）"
    tok = pair.get("size_token")
    px = sizes.get(tok) if tok else None
    if px is not None and px >= LARGE_MIN_PX:
        return LARGE_AA, "大字档：%s 实测 %.0fpx ≥ %.0fpx（WCAG 1.4.3）" % (tok, px, LARGE_MIN_PX)
    if tok:
        return TEXT_AA, "正文阈 4.5；声明的字号令牌 %s 实测 %s ⇒ 不够大不降档" % (
            tok, "%.0fpx" % px if px is not None else "取不到")
    return TEXT_AA, "正文阈 4.5（WCAG 1.4.3）"


# --------------------------------------------------------------------------- #
# 判定层
# --------------------------------------------------------------------------- #
def judge(root: str, detail: bool = False) -> tuple[int, list[str], dict]:
    """跑一遍判定，返回 (退出码, 输出行, 读数)。``detail`` 让达标时也打印逐条比值。"""
    try:
        css = open(os.path.join(root, CSS_REL), encoding="utf-8").read()
        tw = open(os.path.join(root, TW_REL), encoding="utf-8").read()
    except OSError as exc:
        return 2, ["[SKIP] 读不到配色源（%s）⇒ 不判，也不当通过" % exc], {}

    light, dark, sizes = parse_css_tokens(css)
    alias = parse_tw_aliases(tw)
    if len(light) < MIN_TOKENS or not alias:
        return 1, ["判红：解析出令牌 %d（下限 %d）‖ 工具类别名 %d ⇒ 源文件被改名或解析器读空了；"
                   "覆盖面塌了不许当『全部达标』" % (len(light), MIN_TOKENS, len(alias))], {}

    auto = scan_auto_pairs(root, alias, css)
    if len(auto) < MIN_AUTO_PAIRS or len(DECLARED_PAIRS) < MIN_DECLARED_PAIRS:
        return 1, ["判红：自动配对 %d（下限 %d）‖ 声明配对 %d（下限 %d）⇒ 有一面被清空了"
                   % (len(auto), MIN_AUTO_PAIRS, len(DECLARED_PAIRS), MIN_DECLARED_PAIRS)], {}

    pairs = list(auto) + [dict(p, src="(声明)") for p in DECLARED_PAIRS]
    lines: list[str] = []
    problems: list[str] = []
    used: set[str] = set()
    worst = (99.0, "", "")

    for p in pairs:
        fg, bg = p["fg"], p["bg"]
        if fg not in light or bg not in light:
            problems.append("配对「%s」引用了不存在的令牌（fg=%s ‖ bg=%s）" % (p["name"], fg, bg))
            continue
        used.add(fg)
        used.add(bg)
        thr, basis = threshold_for(p, sizes)
        cells = []
        for label, key, theme in (("明", "light", light), ("暗", "dark", dark)):
            if key not in p.get("themes", ("light", "dark")):
                continue
            ftok = fg
            if label == "暗" and p.get("fg_dark"):
                ftok = p["fg_dark"]
                if ftok not in theme:
                    problems.append("配对「%s」的暗色前景覆盖引用了不存在的令牌 %s"
                                    % (p["name"], ftok))
                    continue
                used.add(ftok)
            a = theme[ftok]
            if p.get("alpha"):
                a = blend_over(a, p["alpha"], theme[bg])
            b = theme[bg]
            al = p.get("bg_alpha_dark" if label == "暗" else "bg_alpha")
            if al is not None and p.get("bg_over") in theme:
                b = blend_over(b, al, theme[p["bg_over"]])
            r = contrast(a, b)
            cells.append("%s %.2f" % (label, r))
            if r < worst[0]:
                worst = (r, p["name"], label)
            if r < thr:
                problems.append("「%s」%s色侧 %.2f < %.2f（%s）" % (p["name"], label, r, thr, basis))
        for side in ("fg_src", "bg_src"):
            if p.get(side) and not verify_src(root, css, p[side], fg, alias):
                problems.append("「%s」的出处不成立：%s ⇒ 注册表在说实现里没有的东西"
                                "（要么改出处，要么删掉这条配对）" % (p["name"], p[side]))
        tok_col = "%s / %s" % (fg.replace("--c-", ""), bg.replace("--c-", ""))
        if p.get("fg_dark"):
            tok_col += " ⚑暗%s" % p["fg_dark"].replace("--c-", "")
        lines.append("  %-36s %-26s %s   阈 %.1f" % (
            p["name"][:36], tok_col, " ‖ ".join(cells), thr))

    all_tokens = set(light)
    unknown = sorted(all_tokens - used - set(NON_TEXT_TOKENS) - set(DECORATIVE_TOKENS))
    stale = sorted((set(NON_TEXT_TOKENS) | set(DECORATIVE_TOKENS)) - all_tokens)
    for t in unknown:
        problems.append("令牌 %s 既没进任何配对、也没归类 ⇒ 进 DECLARED/自动配对，"
                        "或写进 NON_TEXT_TOKENS / DECORATIVE_TOKENS 并给理由" % t)
    for t in stale:
        problems.append("归类表里有 %s，但 CSS 里已经没有这个令牌 ⇒ 陈旧豁免，删掉它" % t)

    stats = {"令牌": len(all_tokens), "参与配对": len(used), "未归类": len(unknown),
             "归类失效": len(stale), "自动配对": len(auto), "声明配对": len(DECLARED_PAIRS),
             "判定组合": len(pairs), "别名": len(alias), "字号档": len(sizes)}
    head = ["  令牌 %d（参与配对 %d ‖ 未归类 %d ‖ 归类失效 %d）‖ 配对：自动 %d + 声明 %d = %d 条"
            "（明/暗各判一次）‖ 别名 %d ‖ 字号档 %d"
            % (stats["令牌"], stats["参与配对"], stats["未归类"], stats["归类失效"],
               stats["自动配对"], stats["声明配对"], stats["判定组合"], stats["别名"],
               stats["字号档"]),
            "  最低比值 %.2f（%s ‖ %s侧）" % worst]
    if problems:
        return 1, head + lines + ["  🔴 %d 条判红：" % len(problems)] + \
            ["     - %s" % x for x in problems], stats
    return 0, head + (lines if detail else []) + [
        "  ✅ 全部配对达 WCAG AA（明暗两侧各判一次）；覆盖对账：未归类 0 ‖ 归类失效 0"], stats


def _rel(path: str, root: str) -> str:
    """相对仓库根的路径（打印用，不把本机绝对路径写进日志）。"""
    return os.path.relpath(path, root).replace("\\", "/")


# --------------------------------------------------------------------------- #
# 判别力自检（合成语料，绝不写仓内文件）
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    """20 格注入实证 + 现仓核账（同一把尺子既验能力也出现状）。"""
    ok = True

    def cell(label: str, cond: bool) -> None:
        """打印一格并累计判定。"""
        nonlocal ok
        print("  [%s] %s" % ("OK " if cond else "FAIL", label))
        ok = ok and cond

    css = """
:root {
  --c-canvas: 244 244 246; --c-surface: 255 255 255; --c-ink: 22 23 26;
  --c-muted: 88 88 93; --c-ok: 26 122 61; --c-line: 227 227 230;
  --fs-caption: 12px; --fs-title: 20px; --fs-metric: 40px;
}
/* 注释里写着 .card 也不算选择器 */
.dark { --c-canvas: 12 13 15; --c-surface: 26 27 30; --c-ink: 245 245 247; --c-muted: 154 154 160; }
body { @apply bg-canvas text-ink; }
/* 卡片 */ .card, .panel { background: rgb(var(--c-surface)); }
.chip-ok { @apply bg-ok-soft text-ok; }
.side-link:hover { color: #fff; }
.tab[aria-selected='true'] { color: rgb(var(--c-ok)); }
"""
    light, dark, sizes = parse_css_tokens(css)
    cell("S1 解析：浅色 6 个令牌 ‖ 暗色覆盖后 ink=%s ‖ 字号档 %d"
         % (dark["--c-ink"], len(sizes)),
         len(light) == 6 and dark["--c-ink"] == (245, 245, 247) and len(sizes) == 3)
    cell("S2 比值算术：白/黑 = 21.00 ‖ 墨/画布 ≈ 16.32（与 WCAG 定义一致）",
         abs(contrast((255, 255, 255), (0, 0, 0)) - 21.0) < 0.01
         and abs(contrast((22, 23, 26), (244, 244, 246)) - 16.32) < 0.05)
    cell("S3 alpha 叠色：white@.66 压 tile ⇒ (176,176,177)（不是纯白，判的必须是混合后的）",
         blend_over((255, 255, 255), 0.66, (22, 23, 26)) == (176, 176, 177))
    cell("S4 阈值分档：20px 不降档 4.5 ‖ 40px 降到 3.0 ‖ ui 3.0（依据都带出处）",
         (threshold_for({"kind": "text", "size_token": "--fs-title"}, sizes)[0],
          threshold_for({"kind": "text", "size_token": "--fs-metric"}, sizes)[0],
          threshold_for({"kind": "ui"}, sizes)[0]) == (4.5, 3.0, 3.0))
    cell("S5 字号令牌不存在 ⇒ 不降档（不许靠自述放宽阈值）",
         threshold_for({"kind": "text", "size_token": "--fs-没有这个"}, sizes)[0] == 4.5)

    tw = """
export default { theme: { extend: { colors: {
  canvas: 'rgb(var(--c-canvas) / <alpha-value>)',
  ink: 'rgb(var(--c-ink) / <alpha-value>)',
  ok: { DEFAULT: 'rgb(var(--c-ok) / <alpha-value>)',
        hover: 'rgb(var(--c-line) / <alpha-value>)' },
} } } }
"""
    alias = parse_tw_aliases(tw)
    cell("S6 Tailwind 一层嵌套别名：ok ⇒ %s ‖ ok-hover ⇒ %s ‖ canvas ⇒ %s（共 %d 个）"
         % (alias.get("ok"), alias.get("ok-hover"), alias.get("canvas"), len(alias)),
         alias.get("ok") == "--c-ok" and alias.get("ok-hover") == "--c-line"
         and alias.get("canvas") == "--c-canvas" and "hover" not in alias)

    cell("S7 出处核验：组合选择器 .card/.panel 设了 --c-surface 作背景；注释里的 .card 不算选择器",
         rule_sets(css, ".card", "background", "--c-surface")
         and not rule_sets(css, ".card", "background", "--c-line")
         and not rule_sets(css, "/* 卡片 */ .card", "background", "--c-surface"))
    cell("S7b @apply 同串自动配出 chip-ok（text-ok / bg-ok-soft）而不必手写",
         any(p["fg"] == "--c-ok" for p in scan_auto_pairs(_ROOT, {"ok": "--c-ok", "oksoft": "--c-line"},
                                                          ".chip { @apply bg-oksoft text-ok; }")))
    cell("S7c 纯白文字识别：.side-link:hover 的 color:#fff 算，且不误判没设色的规则",
         rule_is_white_text(css, ".side-link:hover") and not rule_is_white_text(css, ".card"))
    cell("S7d 前景出处按令牌核：选中态设的是 --c-ok ⇒ 说 --c-muted 的出处不成立",
         rule_sets(css, ".tab[aria-selected='true']", "color", "--c-ok")
         and not rule_sets(css, ".tab[aria-selected='true']", "color", "--c-muted"))

    # S7e：本仓 `.card` 的底色是 `@apply bg-surface`（不是显式 background）——出处核验若不认这种
    # 编译后等价的写法，注册表里 8 条「卡片底」全被判「不在场」（本轮实测），而那件事在实现里
    # 确实成立 ⇒ 那是判据在撒谎。反过来它必须**只**认边界完整的类名：bg-blue 不许匹配 bg-blue-soft。
    css_apply = (".card { @apply bg-surface rounded-3 p-[26px] "
                 "shadow-[inset_0_0_0_1px_rgb(var(--c-line))] "
                 "transition-[transform,box-shadow,background-color]; }\n"
                 ".hero { @apply bg-blue-soft text-blue; }\n")
    alias_a = {"surface": "--c-surface", "blue": "--c-blue", "blue-soft": "--c-blue-soft"}
    cell("S7e 出处核验认 @apply：.card 的 bg-surface 算设了 --c-surface ‖ .hero 的 bg-blue-soft "
         "不许被读成 bg-blue（档位边界）",
         rule_sets(css_apply, ".card", "background", "--c-surface", alias_a)
         and rule_sets(css_apply, ".hero", "background", "--c-blue-soft", alias_a)
         and not rule_sets(css_apply, ".hero", "background", "--c-blue", alias_a)
         and not rule_sets(css_apply, ".card", "background", "--c-blue", alias_a))

    css_ov = """.chip-blue { @apply bg-blue-soft text-blue; }
.dark .chip-blue { @apply text-blue-hover; }
.chip-warn { @apply bg-warn-soft text-warn; }
"""
    alias_ov = {"blue": "--c-blue", "blue-soft": "--c-blue-soft", "blue-hover": "--c-blue-hover",
                "warn": "--c-warn", "warn-soft": "--c-warn-soft"}
    ap = {p["name"]: p for p in scan_auto_pairs(_ROOT, alias_ov, css_ov)}
    cell("S7f 暗色侧改前景被接住：auto · text-blue / bg-blue-soft 拿到 fg_dark=--c-blue-hover（"
         "@apply 形状），而没被覆盖的 chip-warn 不乱认",
         ap["auto · text-blue / bg-blue-soft"].get("fg_dark") == "--c-blue-hover"
         and "fg_dark" not in ap["auto · text-warn / bg-warn-soft"])
    cell("S7g 覆盖也认显式声明形状（color: rgb(var(--c-*))）‖ 没覆盖 / 只设底色 ⇒ None（覆盖不是"
         "免检通道，判的是覆盖后的那个令牌）",
         dark_text_override(".dark .tab[aria-selected='true'] { color: rgb(var(--c-blue-hover)); }",
                            ".tab[aria-selected='true']", alias_ov) == "--c-blue-hover"
         and dark_text_override(".chip-blue { @apply bg-blue-soft; }", ".chip-blue", alias_ov) is None
         and dark_text_override(".chip-blue { @apply text-blue; }", ".chip-blue", alias_ov) is None)

    cell("S8 明暗两侧比值不同 ⇒ 必须各判一次（暗 %.2f ‖ 明 %.2f）"
         % (contrast(dark["--c-muted"], dark["--c-surface"]),
            contrast(light["--c-muted"], light["--c-surface"])),
         contrast(dark["--c-muted"], dark["--c-surface"])
         < contrast(light["--c-muted"], light["--c-surface"]))

    # S13 / S14：`flatten_at_rules` 的**两件事各自有没有牙**（第一版这里的注释是我编的故事，
    # 量过之后才知道：媒体查询本来就看得见，真正承重的是 keyframes 假选择器 + 注释里的 at 词）。
    kf = ("@keyframes shim { from { color: rgb(var(--c-blue)); } to { color: rgb(var(--c-ok)); } }\n"
          ".tab { color: rgb(var(--c-ok)); }\n")
    naive = {s.strip() for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", kf) for s in m.group(1).split(",")}
    cell("S13 @keyframes 整块删是**承重的**：同一份字节直接扫，`from` 会被当成选择器（体里就是 "
         "color: ⇒ 假出处）‖ 现实现里它不存在，而真规则 .tab 照样看得见（%s）"
         % ("假选择器在场" if "from" in naive else "读空了，这格失去意义"),
         "from" in naive and not rule_sets(kf, "from", "color", "--c-blue")
         and rule_sets(kf, ".tab", "color", "--c-ok"))

    cm = ("/* 放在 @layer 之外：@keyframes 嵌在 @layer 里会被部分构建链路丢弃 */\n"
          ".anim-item { animation: itemIn 620ms both; }\n"
          ".chip-ok { color: rgb(var(--c-ok)); }\n")
    ghost = re.search(r"@([a-zA-Z-]+)[^{};]*\{", cm)
    cell("S14 注释里的 at 词不许冒充语法：不先剥注释 ⇒ 包裹层扫描从注释那句 `@layer` 一路吃到下一条"
         "真规则的 `{`（本轮实测本仓 `.anim-item` 就这样被整块吞过）‖ 现实现先剥 ⇒ 两条都在场",
         bool(ghost) and ".anim-item" in ghost.group(0)
         and any(sels == [".anim-item"] for sels, _b in css_rule_blocks(cm))
         and rule_sets(cm, ".anim-item", "animation")
         and rule_sets(cm, ".chip-ok", "color", "--c-ok"))
    cell("S9 源文件被清空 ⇒ 令牌数 0 ⇒ 上层判红而不是『没有发现』",
         len(parse_css_tokens("--c-: broken")[0]) == 0)

    rc, out_lines, stats = judge(_ROOT)
    cell("S10 现仓实跑：rc=%d ‖ 读数 %s" % (rc, stats),
         rc == 0 and stats.get("未归类") == 0 and stats.get("归类失效") == 0
         and stats.get("自动配对", 0) >= MIN_AUTO_PAIRS)
    if rc != 0:
        for l in out_lines[-9:]:
            print("     ", l)

    cell("S11 暗色标签选中态有明确前景补偿（--c-blue / --c-blue-hover；§516 设计统一为 --c-blue）"
         "—— 主判据仍是明暗各判一次的比值",
         (rule_sets(open(os.path.join(_ROOT, CSS_REL), encoding="utf-8").read(),
                    ".dark .tab[aria-selected='true']", "color", "--c-blue")
          or rule_sets(open(os.path.join(_ROOT, CSS_REL), encoding="utf-8").read(),
                       ".dark .tab[aria-selected='true']", "color", "--c-blue-hover")))

    cell("S12 反向对照：把正文白字压到浅色画布上必然不达标 ⇒ 证明『不达标』这条路是通的",
         contrast((255, 255, 255), light["--c-canvas"]) < TEXT_AA)
    return 0 if ok and rc == 0 else 1


def main(argv=None) -> int:
    """入口：默认判定；``--selftest`` 注入实证；``--report`` 打印比值不判红。"""
    ap = argparse.ArgumentParser(description="配色对比度守卫（W3-7① · §215）")
    ap.add_argument("--selftest", action="store_true", help="注入实证（合成语料 + 现仓核账）")
    ap.add_argument("--report", action="store_true", help="打印全部配对与比值，不因判红退出 1")
    ap.add_argument("--root", default=_ROOT)
    args = ap.parse_args(argv)
    if args.selftest:
        print("===== _verify_contrast --selftest =====")
        return _selftest()
    rc, lines, _stats = judge(args.root, detail=args.report)
    print("===== _verify_contrast（令牌级 WCAG AA 判定）=====")
    for l in lines:
        print(l)
    print("----- 结果：%s%s -----" % (
        {0: "PASS", 1: "FAIL", 2: "SKIP（配色源读不到 ⇒ 不是通过）"}[rc],
        "（--report：只读数，不以此拦提交）" if args.report and rc == 1 else ""))
    return 0 if args.report else rc


if __name__ == "__main__":
    sys.exit(main())
