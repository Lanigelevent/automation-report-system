# -*- coding: utf-8 -*-
"""文档元数据一致性守卫：文档里写的「主套件数 / 完整门禁数 / E2E·PACK·verify 数」必须等于实际值。

为什么需要它
------------
主套件数与完整门禁数散落在 README、CONTRIBUTING、docs 索引、维护者指南、
项目总览、ci.yml、TODO 等 **10+ 处**，一直靠人工同步。2026-09-26~28 三轮整理中每加一个套件
就要手工改一批，且用 sed 批量替换时**曾误伤 TODO 里历史轮次记录的「43/43」**（已逐处回改）。
2026-10-03 审查发现首批扫描清单只有 3 个文件、3 个正则 —— README 技术栈表、目录结构、
CONTRIBUTING 的核心声明恰好都不在覆盖内（用户核查实测：守卫外的 5 处 43/49 旧数字正是
从那里漏掉的）。人工同步必然漂移，故立此闸门，并把覆盖面扩到「当前状态」声明的全部已知落点。

判定口径（只认「当前状态声明」，不误伤历史记录）
------------------------------------------------
正则全部带**窄上下文锚**（「默认」「主套件」「真机 E2E」「打包校验」「verify_*.py」
「含真机」「纯 CPU」等）；历史条目整行剥离后再查（见 `_strip_history_rows`，
两类形态：`| v20` 版本表行 + 标题列带 ISO 日期的表格行）。历史语境的数字按
**历史保真**原则不改也不查；被认定为易混淆的历史快照行，加限定语而不是改数字。

判别力自检（--selftest）
------------------------
把文档文本**读到内存里**注入错误数字后交给同一套链路（`_strip_history_rows` → `check_text`），
**必须**判红；不改磁盘，零风险、可反复跑。注入覆盖「默认 N 套件」与「N 主套件 /
N 个主套件」两类声明形态，另有契约数间隔维度、混合形态、TODO.md 剥离规则的
**双向**专项（历史行须不误报 / 非历史行须判红）。每条断言都做过 mutation 实测，
确认注入缺陷必红（规则恒真的守卫在这里被显式排除）。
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
import glob
import importlib.util
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(PROJECT_ROOT, "tests")

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import _lib  # noqa: E402 — 版本号口径的单一源（VER_SEG / same_version，理由见 _lib 注释）

# 只扫「当前状态」声明所在的文档。
#
# 【2026-10-06 整理轮】docs/TODO.md 由「刻意排除」改为**纳入**。
#   排除不是疏忽，而是有据的：首版把它纳入后**立刻误报**（2026-09-29 实测）——
#   该文件正文满是各轮次「默认 43 套件里…」「契约 24 项」这类**当时为真**的
#   历史记述，而当时的 `_strip_history_rows` 只能剥离 `| v20` 开头的版本表，
#   识别不了 TODO 的表格行，于是只能退回「页脚手工维护」。
#   ⚠ 那个手工维护**实测已漂移**：2026-10-06 整理轮在 TODO.md 里查出 4 处陈旧
#   声明（3 处「46 主套件/46 套件」、1 处「契约 234 项」口径），全部长期无人发现。
#   故本轮不再靠自觉，而是补上**可判别的剥离规则**（见 `_strip_history_rows`
#   的 RE_ISO_DATED_ROW）：凡第 2 列带 ISO 日期的表格行 = 历史条目，整行不查。
#   实测该规则下 TODO.md 既有历史行**零误报**，且对「现状：N 主套件」这类
#   当前状态行仍**能判红**（见 --selftest 的 TODO 专项），即覆盖不是假的。
# 2026-10-03 扩面：+CONTRIBUTING / 维护者指南 / 项目总览（三者均含当前状态声明；
# 项目总览此前自称「由本守卫守卫」却不在扫描清单内，属过度承诺）。
FILES = [
    "README.md",
    "README.en.md",
    "CONTRIBUTING.md",
    os.path.join("docs", "INDEX.md"),
    os.path.join("docs", "OPERATIONS.md"),
    os.path.join("docs", "ARCHITECTURE.md"),
    os.path.join("release", "README.md"),
    os.path.join(".gitea", "workflows", "ci.yml"),
    os.path.join("records", "TODO.md"),
    # 【P0-1 补，2026-10-16】用户手册 / 故障排查Runbook —— 此前**不在**扫描清单内，
    # 而两者的抬头都写着「当前版本 / 手册版本」这类当前状态声明，属本守卫正管的维度。
    # 漏掉它们是被端到端判别力验证抓出来的（合成探针照样绿、真实行改坏了守卫却 PASS）。
    os.path.join("docs", "USAGE.md"),
    os.path.join("docs", "TROUBLESHOOTING.md"),
    # 【F7 · 2026-10-23】AGENTS.md（协作规范）—— 此前**不在**扫描清单内 ⇒
    #   它写的「主套件 87 套件」「契约 573 例」「覆盖率 src 84」全部无人对账，
    #   实测三处**全部陈旧**（真实：102 / 574 / 74）⇒ 开发者视角审查「文档与代码
    #   漂移 2 分」的实证之一。⇒ 纳入扫描，并补两条**按实际文案**的锚。
    # 【§196 · 2026-11-04 覆盖面扩面】两份"没人对账所以数字一路漂"的落点：
    #   · WPS 升级预案写「默认 87 套件」（现值 124）——它是 WPS 升级时的**执行清单**，
    #     数字错就会让人以为闸门缩水；
    #   · 质量流程手册_20261018 的「事实 / 值」表停在 87 / 13 / 1 / 101（现值 124 / 25 / 2 / 151）。
    # ⚠ 只加文件名是**假覆盖**：锚按实际文案写 ⇒ 两份文档的文案已先改成锚认得的形态
    #   （`默认 N 套件` ‖ `N 个真机 WPS 套件` ‖ `N 个打包符号校验套件`），并用变异实证"改坏会红"。
    os.path.join("docs", "TESTING.md"),
    os.path.join("docs", "CONTRIBUTING.md"),
    "AGENTS.md",
]

# ---- 「主套件数」类（期望 = len(SUITES)） ----
# 「默认 46 套件」/「默认 **46** 套件」/「默认 46 主套件」
RE_DEFAULT = re.compile(r"默认\s*\**(\d+)\**\s*(?:主)?套件")
# 「46 主套件」/「46 个主套件」（README 技术栈表 / 目录结构图 / 项目总览 / 维护者指南）
RE_MAIN = re.compile(r"\**(\d+)\**\s*个?\s*主套件")
# 「run_all_tests.py`（46 套件」（项目总览「改了 src 跑什么」行）
RE_CMD_MAIN = re.compile(r"run_all_tests\.py`（\**(\d+)\**\s*套件")
# 「46 套件，纯 CPU」（维护者指南主闸门表行；粗体闭合可在「套件」后：**46 套件**，纯 CPU）
RE_PURE_CPU = re.compile(r"\**(\d+)\**\s*套件\**\s*[，,]\s*纯 CPU")
# 「全部 46 套件同时红」（维护者指南依赖缺失论述）
RE_ALL = re.compile(r"全部\s*\**(\d+)\**\s*套件")
# ---- 「配套数字」类（期望 = 各自清单长度 / 磁盘实数） ----
# 「5 真机 E2E」/「5 个真机 E2E」
# ⚠【2026-10-20 精度修正】数字前**不得紧跟数字或点**：否则**小节标题**里的
#   "### 4.2 真机 E2E 的 WPS 隔离纪律" 会被读成"2 个真机 E2E" ⇒ **误报**
#   （实测该守卫在 HEAD 上就因此是红的：维护者指南 §4.2 的标题被判成计数声明）。
#   真正的计数声明前面是空格/括号/加粗等，**不受影响**。
RE_E2E = re.compile(r"(?<![\d.])\**(\d+)\**\s*个?\s*真机\s*E2E")
# 「1 打包校验」/「1 个 PYZ 校验」
RE_PACK = re.compile(r"\**(\d+)\**\s*个?\s*(?:打包校验|PYZ\s*校验)")
# 「6 个 verify_*.py」（期望 = tests/verify_*.py 磁盘实数）
RE_VERIFY = re.compile(r"\**(\d+)\**\s*个\s*verify_\*\.py")
# ---- 「完整门禁数」类（期望 = 主 + E2E + PACK） ----
# 「完整闸门 = 46 主 + E2E×5 + PACK（PYZ）×1 = **52 套件」
RE_FULL = re.compile(r"完整闸门\s*=\s*(\d+)\s*主.*?=\s*\**(\d+)\**\s*套件", re.S)
# 「52 套件（含真机 COM、PYZ 校验）」（CONTRIBUTING 真机门禁命令行）
RE_FULL_PAREN = re.compile(r"\**(\d+)\**\s*套件（含真机")
# 「全量回归 46/46」
RE_SLASH = re.compile(r"全量回归\s*(\d+)/(\d+)")

# 「契约测试 97 项」（后端契约用例数；2026-10-03 纳入，防再次漂移）。
# ⚠ 写法经三轮试错才定（教训：正则要按**实际文案**写，别按理想文案写）：
#   ① 首版要求"契约"紧邻数字，而实际是「契约**测试** 97 项」→ 匹配数 0 → **断言恒真**
#      （注入 123 仍 PASS，靠判别力自检才发现）；
#   ② 放宽到 `[^\d]{0,8}?` 仍不够 —— 项目总览另有中间夹着长路径（`…pytest tests/`，**97 项**）的
#      写法，间隔 60+ 字符；
#   ③ 现版：间隔 ≤12 字符且**不跨标点/换行**（防跨越整句误抓历史行里的"N 项"）。
#      代价：带长路径的那处不被检查 —— 但「契约测试 N 项」被守住，判别力已实测（注入判红、
#      还原复绿）。历史发布说明的「契约 85/85」因后面是 "/85" 而非"项"，天然不命中（符合保真）。
# ⚠ 2026-10-06 第三次修正（D5）：此前字符集排除了全角括号 `（）`，
#   而 CONTRIBUTING / 维护者指南 的实际写法是
#   「后端契约测试（…现行 104 项）」——"契约"与数字之间隔着全角括号 + 长路径，
#   正则恒不命中 → **守卫 PASS 而真实数字漂移**（实测 104 vs 109）。
#   现版：间隔放宽到 20 字符且只排除「数字与换行」（不排除标点/括号）。
# ⚠ 2026-10-06 第四次修正：**上面第 ③ 条的判断被实测推翻，它高估了自己的覆盖面。**
#   ③ 声称「放宽到 20 字符已解决 CONTRIBUTING 那处」，实测**没有解决**：
#   `CONTRIBUTING.md` 的「后端契约测试（2026-10-03 起入 CI 阻断；改 web/backend 必跑，现行 109 项）」
#   里，「契约」到「109」间隔 **43 个字符**（整条注释 + 路径），20 字符够不着。
#   即：③ 修好了「全角括号」这个**症状**，没修「长间隔」这个**病根** ——
#   守卫至今仍对 CONTRIBUTING 这一处**恒不命中**（它写 109，实际早已 312，差 203）。
#   这正是「守卫说自己守住了、其实没守住」的最典型形态，故在此显式记下，避免后人再信 ③。
#   现版：间隔放宽到 **60** 字符（实测该值可覆盖 43 字符的真实写法，并留 ~17 字符余量）。
#   ⚠ 上限不是安全阀，真正的安全阀是**结尾必须跟「项」**：
#     历史一律是「契约 85/85」「契约 88/88」形态，其后是 `/` 而非「项」，**任何上限都不命中**
#     （实测 20 / 45 / 60 / 80 四档，release/README.md 命中数恒为 0）。
#     换言之「放宽会不会误抓历史行」这个担心不成立 —— 拦住它的是 `项` 这个锚点，不是长度。
#   实测放宽代价（守卫范围内 7 文件）：上限 20/30/40 → 6 处；45/50/60/80 → 7 处，
#   **新增的唯一一处是真漂移**（CONTRIBUTING 的 109），**零历史值误报**。
#   判别力：注入「契约测试 123 项」必须判红；另加两条覆盖间隔维度，见 --selftest。
# ⚠【§199 实测抓出的判据缺陷】原先数字两侧**不容粗体闭合**：README 写「契约 **755** 项」时
#   `(\d+)\s*项` 卡在 `755** 项`（`\s*` 吃不下 `**`）⇒ 惰性量词把间隔一路放宽，**跨过整格**
#   去抓后面那个真正的「N 项」（本轮首页加了「本地静态守卫 **51** 项（…其中 2 项…」后，
#   它抓到的是 2）⇒ 表现为「声明 2 项、实际 755 项」这种荒谬红。
#   根因不是文档写法错，是**锚只认理想文案**：同一条声明里 755 一直没被对账过（漏网），
#   而新加的守卫数锚把它暴露了 —— 是 §196「同一批锚彼此口径不一致」的复发形态。
#   ⇒ 数字两侧补 `\**`，并在 --selftest 里加「粗体闭合必须命中、且不被后文数字劫持」一格。
RE_CONTRACT = re.compile(r"契约[^\n]{0,60}?\**(\d+)\**\s*项")

# ---- 【F7 · 2026-10-23】AGENTS.md 的两条**实际文案**锚 ----------------------
# 为什么补：AGENTS.md 的写法是「主套件（87 套件）」「后端契约（573 例）」——
#   「数字在括号里」，而既有锚全都要求「默认/主套件/契约」在数字**前**
#   （RE_MAIN / RE_DEFAULT）或要求结尾是「项」（RE_CONTRACT）⇒ **恒不命中**
#   ⇒ 加进扫描清单也只是"假覆盖"。
# ⚠ 教训同 RE_CONTRACT 上方：**正则要按实际文案写**，不要按理想文案写。
#   故此处按 AGENTS.md 的真实写法定锚，并在 --selftest 里做**行为级**注入自检。
RE_MAIN_PAREN = re.compile(r"主套件[（(]\s*\**(\d+)\**\s*套件")
RE_CONTRACT_PAREN = re.compile(r"后端契约[（(]\s*\**(\d+)\**\s*例")
# 「18 个真机套件」（维护者指南 §主闸门表 E2E 行）——
# ⚠ 语序与 RE_E2E 不同（RE_E2E 要「真机 **E2E**」，这里写的是「真机**套件**」）
#   ⇒ 既有锚**零命中** ⇒ 陈旧数字（13）长期不可见（开发者审查 F2 实测）。
RE_E2E_SUITE = re.compile(r"(?<![\d.])\**(\d+)\**\s*个?\s*真机套件")

# =============================================================================
# 【P0-3 新增，2026-10-16】补上「非守卫形态」的套件数声明
# -----------------------------------------------------------------------------
# 为什么补：2026-10-16 全库普查发现 **9 处当前状态声明写了陈旧数字**（实测
# 51 / 55 / 69 / 46 / 5 / 52 / 49 …，实际主套件 71、E2E 6、PACK 1、完整 78），
# 而守卫**当时全绿**。逐条归因，全部是「同一语义、另一种语序」：
#   README:109  「自建 **69**」          ← 既有正则都要「主套件/默认」在前
#   README:240  「**69** + 7 个 verify」  ← 数字开头且无「主套件」
#   README:273  「默认 **55**（纯 CPU」   ← RE_PURE_CPU 要「套件」紧邻数字
#   README:303  「主套件 51 · ruff」      ← RE_MAIN 要数字在「主套件」**前**
#   CONTRIBUTING:24 / release/README:207 同 README:273 形态
#   项目总览:112  「46 个默认套件」       ← RE_DEFAULT 要「默认」在数字**前**
#              「5 个真机 WPS E2E」      ← RE_E2E 不容「真机」与「E2E」间夹「WPS」
#   项目总览:113  「合计 **52**」         ← RE_FULL 要「完整闸门 = N 主」
#   ci.yml:173   「单进程 49 套件」       ← 无任何既有锚
# 即：不是守卫没跑，是**语序一变就掉出覆盖面**。人工同步必然漂移，故按
# 「实际文案」补锚（教训见 RE_CONTRACT 上方注释：正则要按实际文案写）。
#
# ⚠ 每条新锚都先做过全库普查（对 FILES 全文 finditer，含会被 _strip_history_rows
#   剥离的历史行），确认**命中数恰为需要守的那一处**才落盘。实测：
#   · RE_MAIN_AFTER 若写成「主套件 N + 任意分隔符」，会命中 4 处，其中 3 处是
#     历史散文里的 **pytest passed 数**（`主套件 552`、`主套件 637 passed`）
#     —— 套件数与通过数在中文里共用「主套件」前缀，靠数字相邻位置分不开。
#     故退到「· ruff」这种**极窄锚**（唯一命中 README:303）。
#   · 「默认 N + 分隔符」实测命中 3 处，全是当前声明，无历史误报。
RE_SELF_HOSTED = re.compile(r"自建\s*\**(\d+)\**")
RE_MAIN_LOOSE = re.compile(r"(\d+)\s*个?\s*默认套件")
RE_PURE_CPU_PAREN = re.compile(r"默认\s*\**(\d+)\**\s*[（(;；,，·]")
RE_MAIN_RUFF = re.compile(r"主套件\s*\**(\d+)\**\s*[·、,]\s*ruff")
RE_E2E_WPS = re.compile(r"(\d+)\s*个?\s*真机\s*WPS\s*E2E")
RE_FULL_SUM = re.compile(r"--with-pack`[^\n]{0,12}合计\s*\**(\d+)\**")
RE_SINGLE_PROC = re.compile(r"单进程\s*\**(\d+)\**\s*套件")
# README:240 目录树行「**71** + 7 个 verify_*.py（…）」。
# ⚠ 此锚的加号在数字**之后**（`N + M 个`），不是 `+ N` —— 初版把 `\+` 写在最前，
#   finditer 恒零命中，是「合成探针能过、真实文案抓不到」的典型（详见下方 selftest）。
RE_TREE_VERIFY = re.compile(r"\**(\d+)\**\s*\+\s*\d+\s*个\s*verify_\*\.py")

# =============================================================================
# 【P0-1 新增，2026-10-16】文档「版本指针」一致性 —— 两个轴，分别对账
# -----------------------------------------------------------------------------
# 为什么是**两个**轴而不是一个数字：实测发现二者并存且互不相等
#   · 开发版本   = version.__version__（2026.10.14）——源码唯一源
#   · 最近正式发版 = docs/release/ 发布说明里版本号数值最大的一篇（2026.10.13.1226）
# 而修之前的 README:10 写「当前版本 2026.10.11（已正式发版）」—— **两个轴都错**
# （连"最近已发版"都不是，10.13.1226 才是）。故文档必须把两轴分开写，
# 守卫也必须分开对账；只查一个数字必然继续放行另一种错法。
RE_DEV_VERSION = re.compile(rf"当前(?:开发)?版本[^\n]{{0,30}}?({_lib.VER_SEG})")
RE_LAST_RELEASE = re.compile(rf"最近正式发版[^\n]{{0,40}}?v({_lib.VER_SEG})")
# 【2026-10-27 · §127 轮】**宽锚**：把「当前…版本」的各种措辞都纳入。
# ⚠ **为什么必须宽**（实测打出的真漂移）：上面那条窄锚要求「当前版本 / 当前开发版本」
#   **紧邻**数字 ⇒ 索引里写的是「**当前唯一有效版本**」⇒ 命中数 = 0 ⇒
#   索引的版本指针**落后两个发布轮次，守卫却 PASS**。
#   ⇒ 教训（仓库自己的）：「**语序一变就掉出覆盖面**」⇒ 锚必须覆盖**语义**，
#   而不是枚举措辞。宽锚用「当前」+ 最多 10 个非标点字符 + 「版本」。
RE_DEV_VERSION_WIDE = re.compile(
    rf"当前[^，、。；：\n]{{0,10}}版本[^\n]{{0,40}}?v?({_lib.VER_SEG})")
# 「构建版本」= **已发版的全版本**（年.月.日.HHMM）⇒ 与「最近正式发版」同轴。
RE_BUILD_VERSION = re.compile(rf"构建版本[^\n]{{0,30}}?v?({_lib.VER_SEG})")
# 【2026-10-29 · §129 轮 N13】「**构建号**」是同一件事的第二种措辞 —— 上面那条只认
# 「构建版本」⇒ 仓库根 README 写「exe 与安装器**当前对应构建号** `2026.10.25.1512`」
# 时**命中数为 0** ⇒ 指针**落后四个构建**而守卫一路 PASS（台账 N13）。
# 🔴 **不能把措辞直接并进上面那条**（这是 N13 真正的设计点）：全库普查「构建号」共
#   102 处、其中 43 处同行带版本号，但绝大多数是**本文自带的那个构建**的历史记述 ——
#   `docs/release/发布说明_*.md` 每篇抬头都写 `- 构建号：\`本版号\``（30+ 篇），
#   把那些当「当前指针」对账 ⇒ 每篇旧发布说明都判红 ⇒ 只能整体豁免 ⇒ 覆盖面倒退。
#   ⇒ 取**限定锚**：只有「当前 / 最近 / 最新 / 上一次可交付」限定的「构建号」才是指针。
#   扩面后实测（对 FILES 全文 finditer）：命中 2 处 ⇒ README 那处**现行声明**（要查）
#   + TODO 的 N13 行**引用 README 原句**（不该查，靠下面的「」引用剥离躲开）。
RE_BUILD_NUMBER = re.compile(
    r"(?:当前|最近|最新|上一次可交付)[^，。；\n]{0,16}?构建号"
    rf"[^\n]{{0,24}}?v?({_lib.VER_SEG})")
# 【2026-10-29 · §129 轮 N13】**直角引号内 = 引用他处原文，不是本文的当前状态声明**。
# 没有这条，「把旧缺陷的原句抄回台账」就会判红（N13 行自己就是第一个受害者）。
# ⚠ 已知边界（如实登记）：把**现行**声明故意写进「」就能躲开对账 ⇒ 靠下面的
#   「引号必须配对」这条 fail-closed + --selftest 的双向锁兜住，不装作没有这个口子。
QUOTE_OPEN = "「"
QUOTE_CLOSE = "」"
# 【2026-10-27】套件数宽锚：索引写「N 个真机 WPS 套件 / N 个打包符号校验套件」，
#   旧的 `RE_E2E_WPS`（要「真机 WPS **E2E**」措辞）**命中数为 0** ⇒ 索引写「5 个 / 1 个」
#   而真实是 22 / 2，守卫照样 PASS ⇒ 补两条**按实际文案**的锚。
#   ⚠ 命名与上面那条**刻意不同**（…_SUITE）⇒ 两条同时在扫，**不互相遮蔽**
#   （同名会静默覆盖掉旧锚 ⇒ 覆盖面倒退而不报错 —— 这类「同名遮蔽」正是本仓
#   反复踩的坑，见 selftest 里「同名常量」那类注入）。
#   ⚠【§196 · 2026-11-04】这两条原先**不容粗体**：本仓写「**25** 个真机 WPS 套件」时 `**` 落在
#   `\s*个` 之前 ⇒ finditer 恒零命中 ⇒ 注入 13 / 7 两个变异**双双存活**（同轮的「默认 **124** 套件」
#   却判红 —— 因为 `RE_DEFAULT` 写了 `\**`）。⇒ 不是文档写法错，是**同一批锚彼此口径不一致**。
#   教训：扩一个文件的覆盖面时，必须对**每一条声称的形态**各注入一次，不能只验其中一条。
RE_E2E_WPS_SUITE = re.compile(r"\**(\d+)\**\s*个真机\s*WPS\s*套件")
RE_PACK_SYMBOL = re.compile(r"\**(\d+)\**\s*个打包符号校验套件")
# 【§199 · 2026-11-04】README「本地静态守卫 N 项」——此前**没有任何锚对它**：注册表派生的静态守卫清单
#   已是 51 条（本轮又 +1），首页却一路写着 48（那个数实际是某一次的 PASS 数，不是清单条数 ⇒
#   **连口径都没对上**）。⇒ 现在绑到 `tools/_guards.toml` 派生的 `CI_STATIC_GUARDS` 长度上：
#   注册表加一条守卫，首页不说实话就判红；首页写了而注册表没有，也判红。
#: 【§502 · 2026-12-03 文档重构】**已退役的锚**（按名字登记，附理由）。
#: 新文档口径是「会变的数字一律现取」（`docs/INDEX.md` §4）⇒ 下面三条锚的**原文落点**
#: 随重构消失（README 不再抄守卫条数/套件数；质量流程手册原文归档）。
#: ⚠ 退役 ≠ 删正则：将来若又有人在日常文档里抄写这些数，锚照样点名；
#:   **但判别力自检不能因为"命中 0 次"就静默通过** —— 那正是"锚失效"与"一切正常"
#:   长得一模一样的形态。故命中 0 时必须在这里有登记，否则判红。
RETIRED_ANCHORS = {
    "本地静态守卫 N 项":
        "§502：新 README 不抄守卫条数（现取 `py -3 tools/dev.py guards`）",
    "主闸门 N 套件":
        "§502：新 README/docs 不抄套件数（现取 `py -3 tools/dev.py test` 末行）",
    "完整门禁四元公式":
        "§502：质量流程手册原文随文档重构归档，日常文档不再写四元公式",
}

RE_STATIC_GUARDS = re.compile(r"本地静态守卫\s*\**(\d+)\**\s*项")
# 【§230 · 台账 A-25】三条「同一件事换个说法就整段在尺子外」的现行声明。
#   缘起：§229 把 125⇒126 的 24 条联动按锚改齐之后，README 首页那一格**一条都没被点名** ——
#   它写「主闸门 **125** 套件（纯 CPU…」：`RE_PURE_CPU` 要「套件」后紧跟「，纯 CPU」，
#   `RE_MAIN` 要数字出现在「主套件」之前 ⇒ 数字在「主闸门」**之后** + 后面是全角括号 ⇒ 全落空。
#   覆盖面是**先量后定**的（`logs/_tmp/s230_anchor_measure.py`：三条锚在 13 个扫描文件里的
#   全部命中逐条读过原文，含"是不是历史行 / 是不是落在「」引文里"两项定性）：
#     · RE_MAIN_GATE_LABEL ⇒ 除首页那一格，只命中台账里对这句话的**引用** ⇒ 由 `in_quoted_span`
#       放过（引用他处原文不是现行声明，这条豁免早就是本守卫 F8/F10 通道的口径）；
#     · RE_FULL_FORMULA ⇒ 全仓 **1 处**（质量手册 §一 那行「完整门禁 | N 套件 = M 主 + E 真机 + P 打包」，
#       四个数一起核 —— 旧锚 `RE_FULL` 只认「完整闸门 = … = N 套件」的另一种写法）；
#     · RE_SINGLE_PROC_PAREN ⇒ 全仓 **1 处**（TODO「… = 120 套件（单进程 `pytest tests`）」，
#       与 `RE_SINGLE_PROC`「单进程 N 套件」互为镜像语序）。
#   ⚠ **不做**「凡是 N 套件都比一下」的宽口径：现量宽松探测 129 行、剥历史表行后仍有 107 行不在任何锚里，
#   而它们绝大多数是**每版发版当时的实测留痕**（138 / 147 / 152 / 101 套件 ALL PASS…）⇒
#   放宽 = 造一台假红机器，下一个人会去改文案而不是改事实（§206 / §220 那条口径的第四次实证）。
#   残留不沉默：`coverage_reading()` 每次把「宽松命中 / 被锚覆盖 / 差值」三个数打出来，
#   并给差值设**下限**（覆盖面塌掉 = 空转，按 §213「0 命中 = 没扫」同口径判红）。
RE_MAIN_GATE_LABEL = re.compile(r"主闸门\s*\**(\d+)\**\s*套件")
RE_FULL_FORMULA = re.compile(
    r"完整门禁\s*\|?\s*\**(\d+)\**\s*套件\s*=\s*(\d+)\s*主\s*\+\s*(\d+)\s*真机\s*\+\s*(\d+)\s*打包")
RE_SINGLE_PROC_PAREN = re.compile(r"(\d{2,4})\*{0,2}\s*套件\*{0,2}\s*[（(]\s*单进程")
#: 上面三条里**允许落在「」引文内**的那两条（台账与进度块要引用这些原句来描述缺陷本身）。
QUOTED_EXEMPT_ANCHORS = (RE_MAIN_GATE_LABEL, RE_SINGLE_PROC_PAREN)
#: 「套件数抄写」的**宽松**探测器 —— 只用于覆盖面读数，绝不进判据（理由见上）。
LOOSE_SUITE_COUNT = re.compile(r"(\d{2,4})\*{0,2}\s*(?:个)?\s*(?:主|默认)?\s*套件")
# 用户手册讲的是**已交付 exe**，故只校验「手册版本 == 紧邻声明的 exe 版本」这个自洽性，
# 而不要求它等于开发版本（那会把手册强行绑到未发版的开发树上）。
# ⚠【2026-10-29 · §129 轮实测】旧写法两段之间用 `[^\n]{0,60}?` ⇒ **只认同一行**。
#   而手册抬头已于此前拆成**两行**（第 7 行「手册版本」、第 8 行「｜ 对应 exe」）
#   ⇒ 命中数掉成 **0**：把「手册版本」单独改坏，守卫一路 PASS（端到端变异实测抓到的，
#   见 `tools/_verify_doc_meta_version_discriminates.py`）。⇒ 间距允许跨行。
#   ⚠ 仍限 90 字符内 ⇒ 不会把手册里相隔很远的两处版本号强行配成一对。
RE_MANUAL_EXE = re.compile(
    rf"手册版本[^\n]{{0,20}}?v?({_lib.VER_SEG})"
    rf"[\s\S]{{0,90}}?对应\s*exe[^\n]{{0,30}}?`({_lib.VER_SEG})`")

# 【§368 · 路线图 S1 / 手册 T02】PDF 导出**默认口径锚**：把「红线说不用 COM / 代码默认 COM」
#   的语义冲突（审查报告 F5）变成机器判据。口径由维护者 2026-11-19 拍板：**承认 COM 为默认**，
#   依据是同一 WPS 渲染引擎下实测 8/8 页方向一致、像素差 0.0000%，`dialog` 仅作可选校验路径。
#   · `RE_PDF_STALE`：陈旧表述在**非引文**处出现即判红 —— 台账/日志要引用原句描述这处缺陷，
#     引用不是现行声明，故沿用既有的 `in_quoted_span` 豁免（不另写一套）。
#   · `RE_PDF_DEFAULT`：README 必须仍写着这条锚。**只查陈旧表述是不够的** —— 把整句删掉
#     同样能"通过"，那是判据的覆盖面被"删文案"绕开（本仓 N9 同型）⇒ 另加一条**在场**判据，
#     只对 README 生效（它是唯一对外声明该默认值的地方）。
RE_PDF_STALE = re.compile(
    # 【2026-12-11】去掉「刻意」的强制要求：实际矛盾措辞没有这两个字（实测 finditer 命中 0）。
    # 覆盖「不用 / 避开 / 不经 / 不使用」；正确口径「经 ExportAsFixedFormat 直出」语序相反，不命中。
    r"(?:刻意)?(?:不用|避开|不经|不使用|避免使用)[^\n]{0,30}ExportAsFixedFormat"
    r"|刻意复用[^\n]{0,40}原生对话框")
RE_PDF_DEFAULT = re.compile(r"默认\s*\**COM\s*直出|defaults? to direct COM export")

# 【§368 · 路线图 S2】EV 证书决策前提锚。微软官方已明确 EV 自 2024-08 起不再绕过 SmartScreen
#   ⇒ 台账旧触发条件「用户投诉 ⇒ 上 EV」**前提失效**（买它也不消提示）。这条锚防两件事回流：
#   ① 谁再把「是否上 EV / EV 证书」写成「待拍板」；② README 里「不采购 EV」的结论被整句删掉。
#   与 PDF 那组同构：陈旧表述判红 ＋ README 在场锚（删文案同样要能红）。
RE_EV_STALE = re.compile(r"(?:是否)?上\s*EV[^\n]{0,30}待拍板|EV\s*证书[^\n]{0,10}待拍板")
RE_EV_DECISION = re.compile(r"不采购\s*\**EV|EV[^\n]{0,12}不采购")


def actual_dev_version() -> str:
    """开发版本（`src/monitor_tool/utils/version.py` 的 __version__）。"""
    p = os.path.join(PROJECT_ROOT, "src", "monitor_tool", "utils", "version.py")
    if not os.path.isfile(p):
        return ""
    m = re.search(r'__version__\s*=\s*"([^"]+)"', open(p, encoding="utf-8").read())
    return m.group(1) if m else ""


def actual_last_release() -> str:
    """最近正式发版版本号（`records/releases/发布说明_*.md` 中数值最大者）。

    ★ 2026-12-03 文档重构：发布说明整体迁入 `records/releases/`（原文迁移）。

    ⚠ 必须按**数值**排序：字符串比较下 `'2026.9.6' > '2026.10.13'`（'9' > '1'），
    会把九月的当成最新（该坑在 P0-1 修正脚本里已踩过一次）。
    """
    import glob as _glob
    best = ""
    for name in _glob.glob(os.path.join(PROJECT_ROOT, "records", "releases",
                                       "发布说明_*.md")):
        stem = os.path.basename(name)[:-3]
        digits = tuple(int(d) for d in re.findall(r"\d+", stem)) or (0,)
        for cand in re.findall(_lib.VER_SEG, stem):
            key = tuple(int(d) for d in re.findall(r"\d+", cand))
            if not best or key > tuple(int(d) for d in re.findall(r"\d+", best)):
                best = cand
        del digits
    return best


def in_quoted_span(text: str, start: int) -> bool:
    """位置 ``start`` 是否落在 ``「…」`` **直角引号内**（= 引用他处原文，不是现行声明）。

    判法是数**前面**开了几个、闭了几个 ⇒ 与配对检查（:func:`quote_balance_problems`）
    分开：本函数只管「这一段是不是引文」，配对不配对由后者负责响亮报错。
    """
    return (text.count(QUOTE_OPEN, 0, start)
            > text.count(QUOTE_CLOSE, 0, start))


def quote_balance_problems(text: str, where: str) -> list[str]:
    """整篇的 ``「`` 与 ``」`` 数量不等 ⇒ **判红**（fail-closed）。

    为什么这是**必须**的一条（N13 引入引号豁免之后）：一旦某处漏写闭合引号，
    从那儿往后的**所有**现行声明都会被 :func:`in_quoted_span` 误认成引文而不再对账
    ⇒ 守卫全绿、实际什么都没查（本仓定义为最危险的失效方向）。
    ⇒ 宁可用一条响亮报错把「引用语境」这个豁免面钉成**成对**才成立。
    """
    n_open, n_close = text.count(QUOTE_OPEN), text.count(QUOTE_CLOSE)
    if n_open == n_close:
        return []
    return ["%s：直角引号不配对（「 %d 个 vs 」 %d 个）⇒ 无法判定哪段是「引用」哪段是"
            "「现行声明」，版本指针对账不可信（补上缺失的那个引号）"
            % (where, n_open, n_close)]


def _version_hits(text: str):
    """逐条产出 ``(维度名, 匹配)``；落在「…」引号内的匹配**不产出**（见上面两条）。"""
    for name, rx in (("当前版本", RE_DEV_VERSION),
                     ("当前…版本", RE_DEV_VERSION_WIDE),
                     ("最近正式发版", RE_LAST_RELEASE),
                     ("构建版本", RE_BUILD_VERSION),
                     ("当前…构建号", RE_BUILD_NUMBER),
                     ("手册版本 vs 对应 exe", RE_MANUAL_EXE)):
        for m in rx.finditer(text):
            if in_quoted_span(text, m.start()):
                continue
            yield name, m


def check_versions(text: str, where: str) -> list[str]:
    """版本指针对账（与 check_text 分开：期望值不是计数，不能混进 exp）。

    六个维度共用一条链路：命中 ⇒ 剥掉「…」引文 ⇒ 与该轴的真值比。
    「构建版本 / 当前…构建号」两条同对**已发版全版本**这一轴（N13 补的正是后者）。
    """
    bad: list[str] = []
    dev = actual_dev_version()
    rel = actual_last_release()
    for name, m in _version_hits(text):
        original = m.group(0).strip()[:44]
        if name in ("当前版本", "当前…版本"):
            if dev and _lib.same_version(m.group(1), dev) is not True:
                bad.append("%s：声明「%s %s」（原文：%s），实际开发版本为 %s"
                           % (where, name, m.group(1), original, dev))
        elif name in ("最近正式发版", "构建版本", "当前…构建号"):
            if rel and _lib.same_version(m.group(1), rel) is not True:
                bad.append("%s：声明「%s %s」（原文：%s），实际最新发布说明为 v%s"
                           % (where, name, m.group(1), original, rel))
        elif _lib.same_version(m.group(1), m.group(2)) is not True:
            bad.append("%s：手册版本 %s 与紧邻的「对应 exe %s」不一致"
                       % (where, m.group(1), m.group(2)))
    return bad

# ---- 「历史条目行」识别（供 _strip_history_rows 用，见该函数 docstring）----
# 表格行，且**第 2 列**（标题列）内出现 ISO 日期：
#   | — | **CI 首次全绿但含隐患**（2026-09-25） | …  | ✅ … |
#   | A | **逐轮中间保存**（2026-10-06，b1a7508） | … | ✅ … |
# `[^|\n]*` 保证不跨列 —— 这是本规则的关键：日期出现在**第 3 列及以后**的行
# （如 §二 待办表里「现状：48 主套件不含后端契约」那条）**不会**被误剥离。
RE_ISO_DATED_ROW = re.compile(r"^\|[^|\n]*\|[^|\n]*20\d\d-\d\d-\d\d")


def _load_runner():
    """导入 tests/run_all_tests.py（模块级只有清单定义，有 __main__ 保护）。"""
    path = os.path.join(TESTS, "run_all_tests.py")
    spec = importlib.util.spec_from_file_location("_rt", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def actual_contract_count() -> int:
    """后端契约用例实际数（`pytest --collect-only -q`）。

    需工程 venv（web/backend/.venv）；取不到返回 **-1**（"未知"），
    调用方据此**跳过**该项并说明 —— 绝不因环境缺失而假红/假绿。
    """
    import subprocess

    venv_py = os.path.join(PROJECT_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
    if not os.path.isfile(venv_py):
        return -1
    try:
        out = subprocess.run(
            [venv_py, "-m", "pytest", os.path.join("web", "backend", "tests"),
             "--collect-only", "-q"],
            cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=120,
        )
    except Exception:
        return -1
    for line in reversed((out.stdout or "").splitlines()):
        m = re.search(r"(\d+)\s+tests?\s+collected", line)
        if m:
            return int(m.group(1))
    return -1


def actual_guard_count() -> int:
    """静态守卫条数（由 `tools/_guards.toml` 派生的 `CI_STATIC_GUARDS` 长度）。

    取不到返回 **-1**（调用方跳过该项并如实说明）——注册表读不出来时 `_verify_ci_static_guard_coverage`
    自己会判红，本守卫不越权替它报错，但**绝不**把"读不到"当成"0 条"进而把文档判红。
    """
    try:
        import _verify_ci_static_guard_coverage as _cov
    except Exception:  # noqa: BLE001 — 解释器/路径差异按环境缺失处理，不假红
        return -1
    n = len(getattr(_cov, "CI_STATIC_GUARDS", []) or [])
    return n if n else -1


def actual_counts() -> dict[str, int]:
    """从 run_all_tests.py 推导全部期望值（不再手写 E2E_PLUS_PACK —— 加套件后旧值会错放行）。"""
    mod = _load_runner()
    n_e2e = len(getattr(mod, "E2E_SUITES", []))
    n_pack = len(getattr(mod, "PACK_SUITES", []))
    return {
        "main": len(mod.SUITES),
        "e2e": n_e2e,
        "pack": n_pack,
        # verify_*.py 用磁盘实数对账（含 5 真机 E2E + 1 PYZ 校验）
        "verify": len(glob.glob(os.path.join(TESTS, "verify_*.py"))),
        "full": len(mod.SUITES) + n_e2e + n_pack,
        "contract": actual_contract_count(),       # -1 = 环境缺失 → 跳过该检查
        "guards": actual_guard_count(),            # -1 = 注册表读不出来 → 跳过该检查
    }


def check_text(text: str, exp: dict[str, int], where: str) -> list[str]:
    """返回问题列表（空 = 通过）。同样的函数也用于判别力自检。"""
    bad: list[str] = []
    for rx, want, label in (
            (RE_DEFAULT, exp["main"], "默认主套件"), (RE_MAIN, exp["main"], "主套件"),
            (RE_CMD_MAIN, exp["main"], "主闸门命令行"), (RE_PURE_CPU, exp["main"], "纯 CPU 闸门"),
            (RE_ALL, exp["main"], "全部套件"), (RE_E2E, exp["e2e"], "真机 E2E"),
            (RE_PACK, exp["pack"], "打包校验/PYZ"), (RE_VERIFY, exp["verify"], "verify_*.py"),
            (RE_FULL_PAREN, exp["full"], "完整门禁（含真机）"),
            # 【P0-3】非守卫形态的当前状态声明（语序变体，见上方注释）
            (RE_SELF_HOSTED, exp["main"], "自建套件"),
            (RE_MAIN_LOOSE, exp["main"], "N 个默认套件"),
            (RE_PURE_CPU_PAREN, exp["main"], "默认 N（…"),
            (RE_MAIN_RUFF, exp["main"], "主套件 N · ruff"),
            (RE_E2E_WPS, exp["e2e"], "真机 WPS E2E"),
            # 【2026-10-27 · §127 轮】按**实际文案**补的两条（旧措辞命中数为 0
            #   ⇒ 索引写「5 个真机 WPS 套件 / 1 个打包符号校验套件」而真实是 22 / 2
            #   ⇒ 守卫照样 PASS ⇒ 实测打出的真漂移）。
            (RE_E2E_WPS_SUITE, exp["e2e"], "真机 WPS 套件"),
            (RE_PACK_SYMBOL, exp["pack"], "打包符号校验套件"),
            (RE_FULL_SUM, exp["full"], "合计 N（完整门禁）"),
            (RE_SINGLE_PROC, exp["main"], "单进程 N 套件"),
            (RE_TREE_VERIFY, exp["main"], "目录树 N + M 个 verify")):
        for m in rx.finditer(text):
            if int(m.group(1)) != want:
                bad.append("%s：声明「%s %s」，实际应为 %d"
                           % (where, label, m.group(0).strip(), want))
    for m in RE_FULL.finditer(text):
        n, total = int(m.group(1)), int(m.group(2))
        if n != exp["main"] or total != exp["full"]:
            bad.append("%s：完整闸门公式 %d/%d，实际应为 %d/%d"
                       % (where, n, total, exp["main"], exp["full"]))
    for m in RE_SLASH.finditer(text):
        if int(m.group(1)) != exp["main"] or int(m.group(2)) != exp["main"]:
            bad.append("%s：「全量回归 %s/%s」，实际主套件 %d"
                       % (where, m.group(1), m.group(2), exp["main"]))
    if exp.get("contract", -1) >= 0:      # -1 = 环境缺失（venv 不在）→ 跳过，不假红
        for m in RE_CONTRACT.finditer(text):
            if int(m.group(1)) != exp["contract"]:
                bad.append("%s：声明「%s」，实际后端契约 %d 项"
                           % (where, m.group(0).strip(), exp["contract"]))
        # 【F7】AGENTS.md 的括号形态（「后端契约（574 例）」）
        for m in RE_CONTRACT_PAREN.finditer(text):
            if int(m.group(1)) != exp["contract"]:
                bad.append("%s：声明「%s」，实际后端契约 %d 例"
                           % (where, m.group(0).strip(), exp["contract"]))
    # 【F7】AGENTS.md 的括号形态（「主套件（102 套件）」）
    for m in RE_MAIN_PAREN.finditer(text):
        if int(m.group(1)) != exp["main"]:
            bad.append("%s：声明「%s」，实际主套件 %d"
                       % (where, m.group(0).strip(), exp["main"]))
    # 【F7】维护者指南的「N 个真机套件」语序（与 RE_E2E 的「真机 E2E」不同）
    for m in RE_E2E_SUITE.finditer(text):
        if int(m.group(1)) != exp["e2e"]:
            bad.append("%s：声明「%s」，实际真机 E2E 套件 %d 个"
                       % (where, m.group(0).strip(), exp["e2e"]))
    # 【§199】README 的「本地静态守卫 N 项」⇄ 注册表派生的 CI_STATIC_GUARDS 长度
    if exp.get("guards", -1) >= 0:         # -1 = 注册表读不出来 → 跳过（由元守卫负责判红）
        for m in RE_STATIC_GUARDS.finditer(text):
            if int(m.group(1)) != exp["guards"]:
                bad.append("%s：声明「%s」，实际静态守卫 %d 项（`tools/_guards.toml` 里 scope=static 的条数）"
                           % (where, m.group(0).strip(), exp["guards"]))
    # 【§230 · 台账 A-25】三条新锚的判定通道（覆盖面来历与"为什么不放宽"见锚定义处的注释）。
    # ⚠ 前两条允许落在「」引文里 —— 台账要**引用**这些原句来描述缺陷本身，引用不是现行声明
    #   （豁免函数用本守卫既有的 `in_quoted_span`，不另写一套）。`RE_FULL_FORMULA` 不开这个口子：
    #   四元公式出现在引文里，说明这段文案就在**当现行声明用**。
    for m in RE_MAIN_GATE_LABEL.finditer(text):
        if in_quoted_span(text, m.start()):
            continue
        if int(m.group(1)) != exp["main"]:
            bad.append("%s：声明「%s」，实际主套件 %d（现取 `py -3 tools/dev.py test`）"
                       % (where, m.group(0).strip(), exp["main"]))
    for m in RE_SINGLE_PROC_PAREN.finditer(text):
        if in_quoted_span(text, m.start()):
            continue
        if int(m.group(1)) != exp["main"]:
            bad.append("%s：声明「%s」，实际主套件 %d ⇒ 这一格是「N 套件（单进程 …」的镜像语序，"
                       "与「单进程 N 套件」说的是同一个数" % (where, m.group(0).strip(), exp["main"]))
    for m in RE_FULL_FORMULA.finditer(text):
        got = tuple(int(m.group(i)) for i in (1, 2, 3, 4))
        want = (exp["full"], exp["main"], exp["e2e"], exp["pack"])
        if got != want:
            bad.append("%s：公式「%s」与现值不符 ⇒ 应为 %d 套件 = %d 主 + %d 真机 + %d 打包"
                       % (where, m.group(0).strip(), *want))
    # 【§368】PDF 导出口径（S1）：陈旧表述判红 ＋ README 的"在场"锚（理由见锚定义处注释）
    for m in RE_PDF_STALE.finditer(text):
        if in_quoted_span(text, m.start()):
            continue
        bad.append("%s：写着「%s」⇒ 与现行口径矛盾（默认 COM 直出，实测与原生对话框像素差 "
                   "0.0000%%）" % (where, m.group(0).strip().replace("**", "")))
    if where in ("README.md", "README.en.md") and not RE_PDF_DEFAULT.search(text):
        bad.append("README.md：找不到「默认 COM 直出」口径锚 ⇒ PDF 红线声明被删或已被改写"
                   "（维护者 2026-11-19 拍板的口径必须有落点）")
    # 【§368】EV 证书决策前提（S2）：失效前提回流判红 ＋ README 的结论在场锚
    for m in RE_EV_STALE.finditer(text):
        if in_quoted_span(text, m.start()):
            continue
        bad.append("%s：写着「%s」⇒ 这是已失效的 EV 前提（官方 2024-08 起 EV 不再绕过 "
                   "SmartScreen，买它也不消提示；台账 B-4 已按 §368 更正）"
                   % (where, m.group(0).strip()))
    if where == "README.md" and not RE_EV_DECISION.search(text):
        bad.append("README.md：找不到「不采购 EV」结论 ⇒ §308 拍板 + §368 前提更正没有落点")
    return bad


def _judge_anchors() -> "list[re.Pattern]":
    """从 **`check_text` 自己引用的全局名**里取出锚清单（不在这里手抄第二份）。

    为什么这样取：覆盖面读数若由另一份手写列表决定，"列表漏一条"就会读成"这条锚不存在"——
    那正是 A-25 的病（文案在判据外，而读数说一切正常）。取 `co_names` 让**判据函数本身**成为真值源：
    往 `check_text` 里加一条锚 ⇒ 覆盖读数自动跟上；删一条 ⇒ 覆盖数当场掉下来（由下限兜住）。
    """
    mod = sys.modules[__name__]
    out = []
    for name in check_text.__code__.co_names:
        obj = getattr(mod, name, None)
        if name.startswith("RE_") and isinstance(obj, re.Pattern):
            out.append(obj)
    return out


def coverage_reading(texts: dict[str, str]) -> tuple[int, int]:
    """覆盖面读数：宽松探测到「N 套件」的**行数** ⇄ 其中被任一锚覆盖的行数。

    ⚠ 差值**不是判据**（为什么不放宽见 `RE_MAIN_GATE_LABEL` 上方那段：差值绝大多数是每版发版
    当时的实测留痕，放宽 = 把历史判红 ⇒ 下一个人改文案而不是改事实）。它存在的唯一意义是让**残留可见**：
    下次某个数字变了而守卫一条都没点名，先看这行的差值涨没涨，而不是等人工 `grep` 对账撞见。
    """
    anchors = _judge_anchors()
    loose = covered = 0
    for text in texts.values():
        for line in text.split("\n"):
            if not LOOSE_SUITE_COUNT.search(line):
                continue
            loose += 1
            if any(rx.search(line) for rx in anchors):
                covered += 1
    return loose, covered


#: 覆盖读数的**下限**（§230 现取 23 行被锚覆盖）。取 15 而不是 23：留出余地给"某轮把某条抄写
#: 改成指针"这种**合法**下降（A-23 那条路线本来就在减少抄写），而跌破一半就说明锚清单或扫描面被动过。
#: ⚠ 这个数是量出来的，不是拍的：现取命令 `py -3 -X utf8 tools/_verify_doc_meta.py` 的「覆盖对账」行。
MIN_COVERED_SUITE_LINES = 9   # 【§502 文档重构】扫描面由 62 份文档收敛到 9 份，「N 套件」声明实测 9 行 ⇒ 下限随实测下调（**仍非 0**：塌到 0 照样判红）


def coverage_problems(texts: dict[str, str], covered: int | None = None) -> list[str]:
    """覆盖面自己的判据：**锚覆盖数为零 / 掉到下限以下 ⇒ 判红**。

    单拎成函数是为了让它进 `--selftest`（铁律 1：新判据要有双向锁 —— 真面不红、空面必红）。
    :param covered: 已算过的覆盖行数（省一次全仓扫描）；不给就自己算。
    """
    if covered is None:
        _loose, covered = coverage_reading(texts)
    if covered >= MIN_COVERED_SUITE_LINES:
        return []
    return ["覆盖面塌：锚只覆盖到 %d 行「N 套件」声明（下限 %d）⇒ 锚清单（由 `check_text` 的引用名派生）"
            "或扫描面被动过 ⇒ 整条通道空转，**不得读成通过**（同 §213「0 命中 = 没扫」）"
            % (covered, MIN_COVERED_SUITE_LINES)]


def _strip_history_rows(text: str) -> str:
    """剥离「历史条目」行 —— 历史语境保真，永不检查。

    两类形态（两者都必须是**日期驱动**的，不能靠内容关键词猜）：

    ① **版本表行**（release/README.md）：以 ``| v20`` 开头的表格行。
       首版正则窄（只认「默认/完整闸门 =」形态）时天然不命中；2026-10-03 正则扩宽后
       RE_DEFAULT/RE_SLASH 会命中历史行（实测 3 处误报），故显式剥离，
       使实现回归 docstring 的声明。

    ② **带 ISO 日期的表格行**（2026-10-06 新增，为 docs/TODO.md 纳入扫描而补）：
       TODO.md 是「历史台账」，每条已关闭/观察项都在**第 2 列**带完成日期
       （`**CI 首次全绿…**（2026-09-25）`、`**已关闭（2026-10-06，b1a7508）**`），
       正文里带着**当时为真**的套件数/契约数。按历史保真原则不改、也不该被检查。
       判据取「第 2 列内出现 ISO 日期」而非「整行出现日期」，以免把第 3 列里
       顺带提到日期的**当前状态**行也一并放过。

    ⚠ 本剥离是**最危险的失效方向**（守卫全绿、实际什么都没查），故规则刻意取窄：
      · 要求日期出现在**第 2 列**（标题列）——「现状：48 主套件不含后端契约」这类
        当前状态描述在第 5 列，不受影响，仍被判红（--selftest 有专项钉死）；
      · 不匹配任何非表格行，页脚「已全库同步为 48」等现行声明照查。
    """
    out = []
    for l in text.splitlines():
        if l.strip().startswith("| v20") or RE_ISO_DATED_ROW.match(l):
            continue
        out.append(l)
    return "\n".join(out)


# ==== F8 / F9 / F10（2026-11-06 §225 · 台账 A-23 收口）==================== #
# 缘起：§224 给前端加了 13 条用例 ⇒ `docs/TODO.md` 当前进度块那句「vitest 714/714 · 35 文件」
# 当场过期，而 55 项守卫**一条都没点名**（`_verify_frontend_coverage_ratchet/scope` 钉的是阈值
# 与统计口径，本守卫 13 文件的声明面里没有前端读数）。⇒ 三条通道，覆盖面先量后定：
#   · 想在全仓禁「抄写用例数」是错的：实测 `vitest N/N` 在活文档命中 14 行，剥掉历史行仍剩 12 行，
#     其中绝大多数是各轮**当时为真**的留痕（`462 → 479` ‖ `398 → 462`…）⇒ blanket 禁形 = 假红一片。
#     ⇒ F8 的面定到**行**：只判 TODO 里那条含「**3 PASS**」的前端分量行（实测「当前进度」整块是
#     140 行连续引用区、里面混着各轮留痕 ⇒ 按块判会把历史行纳进来）；**一行都找不到就判红**
#     （覆盖面塌了绝不读成通过，同 §213 那条「0 命中 = 没扫」）。
#   · F9 钉**能对账的那一半**：测试文件数 = 磁盘实数，跑不跑测试都取得到；用例数必须跑 vitest
#     才有数（本机/CI 都没有稳定产物）⇒ 所以文档里那半改成**指针**，不进判据。
#   · F10 钉**能力否定句 ⇄ 实现**：README 那棵树里写着「无前端 E2E / 无视觉回归」，而同页三行之下
#     就画着 `tests\visual_baseline\`，`tools/_fe_flow_e2e.py` 也早已在门禁里跑（J1~J4）——
#     §203 当年靠手工订正同类失真，这次让它机器判。
LIVE_LINE_ANCHOR = "**3 PASS**"    # TODO 进度块里那条**前端分量行**的行内锚（F8 的面就定在这一行）
RE_COPIED_CASE_COUNT = re.compile(r"vitest\s*\**\s*(\d{2,5})\s*/\s*(\d{2,5})")
RE_TEST_FILE_COUNT = re.compile(r"(\d{1,3})\s*个\s*前端测试文件")
CAPABILITY_DENIALS = (
    ("无前端 E2E", os.path.join("tools", "_fe_flow_e2e.py")),
    ("无视觉回归", os.path.join("tests", "visual_baseline")),
)


def actual_frontend_test_files() -> int:
    """磁盘实数：`web/frontend/src/**` 下 ``.test.ts`` / ``.test.tsx`` 的个数。

    用 `os.walk` 而不是 `git ls-files` ⇒ 未入库的新测试文件也照样进分母（"文件数"这条判据
    要的是**现实**，不是"已提交的现实"）；口径与 vitest 报的 `Test Files` 同源（它同样按文件算）。
    """
    root = os.path.join(PROJECT_ROOT, "web", "frontend", "src")
    n = 0
    for _dir, _sub, files in os.walk(root):
        n += sum(1 for f in files if f.endswith(".test.ts") or f.endswith(".test.tsx"))
    return n


def frontend_live_lines(text: str) -> list[str]:
    """取 TODO 进度块里**那条前端分量行**（现行口径面）；找不到返回空表（调用方按面塌判红）。

    为什么不取整个「当前进度」块：实测那一块是 **140 行**的连续引用区，里面同时装着各轮
    「§162 轮做完的四件事」这类**当时为真**的留痕（`vitest 462 → 479` 就在其中）⇒ 按块判形会把
    历史行一起纳进来（§218 那条「放宽覆盖面必须当场用新范围再跑一遍」在这儿会立刻假红一片）。
    ⇒ 面定到**行**：只认含「**3 PASS**」的那条现行分量行；一行都找不到 = 面塌 ⇒ 判红。
    """
    return [l for l in text.split("\n") if LIVE_LINE_ANCHOR in l]


def check_frontend_claims(text: str, where: str, fe_files: int, is_todo: bool) -> list[str]:
    """F8 / F9 / F10（同样被 --selftest 与真树变异复用，别另写一套）。"""
    bad: list[str] = []
    # ---- F9：抄写的「N 个前端测试文件」⇄ 磁盘实数 ----
    for m in RE_TEST_FILE_COUNT.finditer(text):
        # 引文豁免（同 N13 口径）：落在「…」里的匹配 = 引用别处原文，不是现行声明 ⇒ 不对账。
        # 不接这层的后果本轮就演了一次：把被订正的假陈述写进台账当证据 ⇒ 判据报自己人。
        if in_quoted_span(text, m.start()):
            continue
        if int(m.group(1)) != fe_files:
            bad.append("%s：抄写「%s 个前端测试文件」与磁盘实数 **%d** 不符"
                       "（现取 = `web/frontend/src` 下 .test.ts(x) 计数 ‖ 与 vitest 的 `Test Files` 同源）"
                       % (where, m.group(1), fe_files))
    # ---- F8：TODO 那条前端分量行里不许抄用例数 ----
    if is_todo:
        live = frontend_live_lines(text)
        if not live:
            bad.append("records/TODO.md 找不到含「%s」的前端分量行 ⇒ **现行口径面塌了**（锚被改写或整行被删）"
                       "——不可读成通过：F8 失去判定对象时唯一正确的行为是判红" % LIVE_LINE_ANCHOR)
        for line in live:
            for m in RE_COPIED_CASE_COUNT.finditer(line):
                if in_quoted_span(line, m.start()):
                    continue
                bad.append("records/TODO.md 前端分量行抄写了用例数「vitest %s/%s」⇒ 加/减一条用例就静默过期"
                           "（§224 实测就是这么过期的，当时 55 项守卫 0 点名），且用例数没有可对账的产物源"
                           "⇒ 改成**指针**：跑 `py -3 tools/dev.py fe` 读末行 `Tests N passed`"
                           % (m.group(1), m.group(2)))
    # ---- F10：能力否定句 ⇄ 实现 ----
    for phrase, ev in CAPABILITY_DENIALS:
        # 同一个引文豁免：台账/日志里**引用**这句被订正过的话是正当用法，不是失真。
        idx = -1
        hit_now = False
        while True:
            idx = text.find(phrase, idx + 1)
            if idx < 0:
                break
            if not in_quoted_span(text, idx):
                hit_now = True
                break
        if hit_now and os.path.exists(os.path.join(PROJECT_ROOT, ev)):
            bad.append("%s：写着「%s」，而实现**在场**（%s）⇒ 能力否定句与代码矛盾"
                       "（§203 那轮同类失真靠人工订正；本轮起机器判）" % (where, phrase, ev))
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="文档元数据（套件数）一致性守卫")
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检：内存注入错误数字后必须判红（不改磁盘）")
    args = ap.parse_args(argv)

    print("===== _verify_doc_meta =====")
    exp = actual_counts()
    print("实际：主套件 %d ＋ E2E %d ＋ PACK %d ＝ 完整门禁 %d（verify_*.py 磁盘 %d 个）"
          % (exp["main"], exp["e2e"], exp["pack"], exp["full"], exp["verify"]))

    fe_files = actual_frontend_test_files()
    print("F9 真值源：磁盘前端测试文件 **%d** 个（`web/frontend/src` 下 .test.ts(x)，与 vitest `Test Files` 同源）"
          % fe_files)
    problems: list[str] = []
    texts: dict[str, str] = {}
    fe_named = 0
    for rel in FILES:
        p = os.path.join(PROJECT_ROOT, rel)
        if not os.path.isfile(p):
            print("  SKIP 不存在：%s" % rel)
            continue
        text = open(p, encoding="utf-8").read()
        # 【N13】引号配对先查**原文**（剥离历史行可能把某个引号整行删掉 ⇒ 在残文上
        #   数会假性失衡）；不配对 ⇒ 后续「引文豁免」不可信，直接判红。
        problems += quote_balance_problems(text, rel)
        text = _strip_history_rows(text)
        texts[rel] = text
        problems += check_text(text, exp, rel)
        problems += check_versions(text, rel)      # 【P0-1】版本指针对账
        fe_hits_before = len(problems)
        problems += check_frontend_claims(text, rel, fe_files,
                                         rel.endswith(os.path.join("records", "TODO.md")))
        fe_new = len(problems) - fe_hits_before
        fe_named += fe_new
        if fe_new:
            print("  扫描 %s（F8/F9/F10 点名 %d 条）" % (rel, fe_new))
        else:
            print("  扫描 %s" % rel)

    _todo_rel = os.path.join("records", "TODO.md")
    live_n = len(frontend_live_lines(texts.get(_todo_rel, "")))
    print("  F8/F9/F10 覆盖面：TODO 前端分量行 %d 行 ‖ F9 真值源 = 磁盘前端测试文件 %d 个 ‖ "
          "F10 登记表 %d 条 ‖ 本轮点名 %d 条" % (live_n, fe_files, len(CAPABILITY_DENIALS), fe_named))
    if live_n == 0:
        problems.append("F8 覆盖面塌：TODO 里一条「%s」前端分量行都没有 ⇒ 抄写检测已无对象"
                        "（**不可读成通过**，同 §213「0 命中 = 没扫」）" % LIVE_LINE_ANCHOR)
    if fe_files < 20:
        problems.append("F9 覆盖面塌：磁盘前端测试文件只数到 %d 个（应在 35 上下）⇒ 扫描根写错就是整条通道空转"
                        % fe_files)
    if len(CAPABILITY_DENIALS) < 2:
        problems.append("F10 覆盖面塌：能力否定句登记表被清空 ⇒ 又回到「靠人记着改文档」")

    # 【§230 · A-25】覆盖对账：把"文案在尺子外"这件事从**沉默**变成**一个数 + 一条下限**。
    loose_lines, covered_lines = coverage_reading(texts)
    print("  覆盖对账（§230）：宽松「N 套件」形态 %d 行 ‖ 被锚覆盖 %d 行 ‖ 残留 %d 行"
          "（残留**不判红**，绝大多数是每版发版当时的实测留痕；它涨了就说明有新写法在尺子外）"
          % (loose_lines, covered_lines, loose_lines - covered_lines))
    problems += coverage_problems(texts, covered_lines)

    if args.selftest:
        # 判别力：在**内存**里把声明数字改错，必须被抓出来
        injected_bad = 0
        for rel, text in texts.items():
            wrong = text.replace("默认 %d 套件" % exp["main"], "默认 %d 套件" % (exp["main"] + 50))
            wrong = wrong.replace("默认 **%d** 套件" % exp["main"], "默认 **%d** 套件" % (exp["main"] + 50))
            wrong = wrong.replace("默认 %d 主套件" % exp["main"], "默认 %d 主套件" % (exp["main"] + 50))
            wrong = wrong.replace("%d 主套件" % exp["main"], "%d 主套件" % (exp["main"] + 50))
            wrong = wrong.replace("%d 个主套件" % exp["main"], "%d 个主套件" % (exp["main"] + 50))
            if wrong == text:
                continue  # 该文件没有可注入的目标声明（如 ci.yml 措辞不同），跳过
            if not check_text(wrong, exp, rel):
                problems.append("判别力自检失败：%s 注入错误套件数后**未**判红（断言恒真）" % rel)
            else:
                injected_bad += 1
        if injected_bad == 0:
            problems.append("判别力自检失败：没有任何文件含可注入的套件数声明，"
                            "无法证明本守卫有判别力")
        else:
            print("  判别力自检：%d 个文件注入错误数字后均判红 ✓" % injected_bad)

        # ---- 【F7 · 2026-10-23】新锚（AGENTS.md 的括号形态）必须有判别力 ----
        # ⚠ 按**实际文案**注入，不是按理想文案：数字在括号里。
        _probe = "AGENTS.md"
        if _probe in texts:
            _t = texts[_probe]
            _bad_main = re.sub(r"主套件[（(]\s*\**(\d+)\**\s*套件",
                               lambda m: "主套件（%d 套件）" % (exp["main"] + 999), _t)
            if _bad_main == _t:
                problems.append("判别力自检失败：AGENTS.md 里找不到「主套件（N 套件）」形态"
                                "（锚写错了，或该文件已被改写 ⇒ 覆盖面失效）")
            elif not check_text(_bad_main, exp, _probe):
                problems.append("判别力自检失败：AGENTS.md 注入错误主套件数后**未**判红（断言恒真）")
            else:
                print("  判别力自检：AGENTS.md 括号形态（主套件 N 套件）注入错误数字后判红 ✓")
            if exp.get("contract", -1) >= 0:
                _bad_ct = re.sub(r"后端契约[（(]\s*\**(\d+)\**\s*例",
                                 lambda m: "后端契约（%d 例）" % (exp["contract"] + 999), _t)
                if _bad_ct == _t:
                    problems.append("判别力自检失败：AGENTS.md 里找不到「后端契约（N 例）」形态"
                                    "（锚写错了，或该文件已被改写 ⇒ 覆盖面失效）")
                elif not check_text(_bad_ct, exp, _probe):
                    problems.append("判别力自检失败：AGENTS.md 注入错误契约数后**未**判红（断言恒真）")
                else:
                    print("  判别力自检：AGENTS.md 括号形态（后端契约 N 例）注入错误数字后判红 ✓")
            # 【F7】新锚「N 个真机套件」也要有判别力（维护者指南的语序）。
            _probe2 = os.path.join("docs", "维护者指南.md")
            if _probe2 in texts:
                _t2 = texts[_probe2]
                _bad_e2e = re.sub(r"(?<![\d.])\**(\d+)\**\s*个?\s*真机套件",
                                  lambda m: "%d 个真机套件" % (exp["e2e"] + 999), _t2)
                if _bad_e2e == _t2:
                    problems.append("判别力自检失败：维护者指南里找不到「N 个真机套件」形态"
                                    "（锚写错了，或该文件已被改写 ⇒ 覆盖面失效）")
                elif not check_text(_bad_e2e, exp, _probe2):
                    problems.append("判别力自检失败：维护者指南注入错误真机套件数后**未**判红（断言恒真）")
                else:
                    print("  判别力自检：维护者指南语序（N 个真机套件）注入错误数字后判红 ✓")

        # ---- 【§199】「本地静态守卫 N 项」的判别力（双向：注入错数必须红、锚失效必须点名）----
        if exp.get("guards", -1) >= 0:
            _gprobe = "README.md"
            _gt = texts.get(_gprobe, "")
            _bad_g = RE_STATIC_GUARDS.sub(lambda m: "本地静态守卫 **%d** 项" % (exp["guards"] + 7), _gt)
            if _bad_g == _gt:
                if "本地静态守卫 N 项" in RETIRED_ANCHORS:
                    print("  判别力自检：静态守卫数锚**已退役**（%s）"
                          % RETIRED_ANCHORS["本地静态守卫 N 项"])
                else:
                    problems.append("判别力自检失败：README.md 里找不到「本地静态守卫 N 项」形态"
                                    "（锚写错了，或首页改写 ⇒ 这一维覆盖面已失效）")
            elif not check_text(_bad_g, exp, _gprobe):
                problems.append("判别力自检失败：README.md 注入错误守卫数后**未**判红（断言恒真）")
            elif check_text(RE_STATIC_GUARDS.sub(
                    lambda m: "本地静态守卫 **%d** 项" % exp["guards"], _gt), exp, _gprobe):
                problems.append("判别力自检失败：把守卫数改回实际值后仍判红（判据不认现值）")
            else:
                print("  判别力自检：静态守卫数 %d 注入错误值判红、改回现值复绿 ✓" % exp["guards"])

        # ---- 【§230 · A-25】三条新锚的判别力 + 引文豁免的**双向**锁 + 覆盖下限的空面锁 ----
        # 形状沿用 §199 那组：① 形态不在场 ⇒ 点名（覆盖面失效不许静默）；② 注入错数 ⇒ 必须红；
        # ③ 改回现值 ⇒ 必须复绿（防"判据不认现值"的恒红）。引文豁免额外加第 ④ 条：
        #   同一个错数**不带引号**时必须红 ⇒ 证明"放过引文"是豁免而不是锚本身失灵。
        _readme_rel = "README.md"
        _rt = texts.get(_readme_rel, "")
        _rbase = len(check_text(_rt, exp, _readme_rel))
        _gate_present = RE_MAIN_GATE_LABEL.search(_rt)
        if not _gate_present:
            if "主闸门 N 套件" in RETIRED_ANCHORS:
                print("  判别力自检：主闸门 N 套件锚**已退役**（%s）"
                      % RETIRED_ANCHORS["主闸门 N 套件"])
            else:
                problems.append("判别力自检失败：README.md 里找不到「主闸门 N 套件」形态"
                                "（锚写错了，或首页那一格被改写 ⇒ A-25 的覆盖面已静默失效）")
        else:
            _r_bad = RE_MAIN_GATE_LABEL.sub(lambda m: "主闸门 **%d** 套件" % (exp["main"] + 7), _rt)
            _r_ok = RE_MAIN_GATE_LABEL.sub(lambda m: "主闸门 **%d** 套件" % exp["main"], _rt)
            if len(check_text(_r_bad, exp, _readme_rel)) <= _rbase:
                problems.append("判别力自检失败：README「主闸门 N 套件」注入错误数字后**未**判红（断言恒真）")
            if len(check_text(_r_ok, exp, _readme_rel)) != _rbase:
                problems.append("判别力自检失败：把「主闸门 N 套件」改回现值后仍判红（判据不认现值）")
            # ④ 引文豁免：落在「」内的错数**不得**判红（台账要引用原句描述缺陷本身），
            #    而同一个数**不带引号**时必须判红 —— 两条一起钉，豁免与锚才有牙。
            _q_in = _rt + "\n> 台账引用：原文写的是「主闸门 **%d** 套件」，那是过期读数。\n" % (exp["main"] + 99)
            _q_out = _rt + "\n主闸门 **%d** 套件（非引文，同一形态）\n" % (exp["main"] + 99)
            if len(check_text(_q_in, exp, _readme_rel)) != _rbase:
                problems.append("判别力自检失败：**落在「」里的**错数被判红 ⇒ 引文豁免失效"
                                "（下一班为了变绿会去改台账文案 = 判据反过来咬文档）")
            if len(check_text(_q_out, exp, _readme_rel)) <= _rbase:
                problems.append("判别力自检失败：同一个错数**不带引号**却没判红 ⇒ 锚恒不命中，"
                                "上一条「豁免」其实是因为整条锚是死的")
            else:
                print("  判别力自检：主闸门 N 套件（注入红 ‖ 现值绿 ‖ 引文豁免 ‖ 非引文仍红）✓")

        _manual_rel = os.path.join("docs", "质量流程手册_20261018.md")
        _mt = texts.get(_manual_rel, "")
        if not RE_FULL_FORMULA.search(_mt):
            if "完整门禁四元公式" in RETIRED_ANCHORS:
                print("  判别力自检：完整门禁四元公式锚**已退役**（%s）"
                      % RETIRED_ANCHORS["完整门禁四元公式"])
            else:
                problems.append("判别力自检失败：%s 里找不到"
                                "「完整门禁 | N 套件 = M 主 + E 真机 + P 打包」公式"
                                "（锚写错，或那一行被改写 ⇒ 四元核账静默失效）" % _manual_rel)
        else:
            _mbase = len(check_text(_mt, exp, _manual_rel))
            _m_bad = RE_FULL_FORMULA.sub(
                lambda m: "完整门禁 | **%d** 套件 = %d 主 + %d 真机 + %d 打包"
                % (exp["full"] + 3, exp["main"], exp["e2e"], exp["pack"]), _mt)
            _m_ok = RE_FULL_FORMULA.sub(
                lambda m: "完整门禁 | **%d** 套件 = %d 主 + %d 真机 + %d 打包"
                % (exp["full"], exp["main"], exp["e2e"], exp["pack"]), _mt)
            if len(check_text(_m_bad, exp, _manual_rel)) <= _mbase:
                problems.append("判别力自检失败：完整门禁公式改错总数后**未**判红（四元核账恒真）")
            if len(check_text(_m_ok, exp, _manual_rel)) != _mbase:
                problems.append("判别力自检失败：完整门禁公式改回现值后仍判红（现值集合算错）")
            # 三个分量各自改错一位也必须红（只比总数 = 换个分量错就看不见，§215 成对参数那条同族）
            for _gi, _lbl in ((2, "主套件"), (3, "真机"), (4, "打包")):
                _comp_bad = RE_FULL_FORMULA.sub(
                    lambda m, gi=_gi: "完整门禁 | **%s** 套件 = %s 主 + %s 真机 + %s 打包"
                    % (m.group(1), int(m.group(2)) + 1 if gi == 2 else m.group(2),
                       int(m.group(3)) + 1 if gi == 3 else m.group(3),
                       int(m.group(4)) + 1 if gi == 4 else m.group(4)), _mt)
                if len(check_text(_comp_bad, exp, _manual_rel)) <= _mbase:
                    problems.append("判别力自检失败：完整门禁公式的「%s」分量改错后**未**判红"
                                    "（只核了总数）" % _lbl)
            print("  判别力自检：完整门禁四元公式（总数 + 三个分量各自改错）全判红、现值复绿 ✓")

        _todo_rel2 = os.path.join("records", "TODO.md")
        _tt = texts.get(_todo_rel2, "")
        if not RE_SINGLE_PROC_PAREN.search(_tt):
            problems.append("判别力自检失败：%s 里找不到「N 套件（单进程 …」形态 ⇒ 镜像语序那条锚空转"
                            % _todo_rel2)
        else:
            _tbase = len(check_text(_tt, exp, _todo_rel2))
            _t_bad = RE_SINGLE_PROC_PAREN.sub(lambda m: "%d 套件（单进程" % (exp["main"] + 11), _tt)
            if len(check_text(_t_bad, exp, _todo_rel2)) <= _tbase:
                problems.append("判别力自检失败：「N 套件（单进程」注入错误数字后**未**判红（断言恒真）")
            else:
                print("  判别力自检：镜像语序「N 套件（单进程」注入错误数字后判红 ✓")

        # ---- 【§368 · S1】PDF 导出口径锚的判别力：陈旧表述必红、删掉在场锚必红、现值复绿 ----
        _pdf_rel = "README.md"
        _pt = texts.get(_pdf_rel, "")
        if not RE_PDF_DEFAULT.search(_pt):
            problems.append("判别力自检失败：README.md 里找不到「默认 COM 直出」⇒ 口径锚没有落点")
        else:
            _pbase = len(check_text(_pt, exp, _pdf_rel))
            _p_stale = "本工具刻意复用原生对话框以保证一致。\n" + _pt
            if len(check_text(_p_stale, exp, _pdf_rel)) <= _pbase:
                problems.append("判别力自检失败：注入陈旧 PDF 口径后**未**判红（断言恒真）")
            else:
                print("  判别力自检：注入陈旧 PDF 口径（刻意复用原生对话框）判红 ✓")
            _p_gone = RE_PDF_DEFAULT.sub("默认导出", _pt)
            if len(check_text(_p_gone, exp, _pdf_rel)) <= _pbase:
                problems.append("判别力自检失败：摘掉「默认 COM 直出」在场锚后**未**判红"
                                "（判据可被「删文案」绕开）")
            else:
                print("  判别力自检：摘掉「默认 COM 直出」在场锚判红 ✓")
            # EV 决策前提（S2）：失效前提回流必红、「不采购 EV」结论被删必红
            if not RE_EV_DECISION.search(_pt):
                problems.append("判别力自检失败：README.md 里找不到「不采购 EV」结论 ⇒ S2 口径没有落点")
            else:
                _ev_stale = "是否上 EV 证书待拍板（台账 B-4）。\n" + _pt
                if len(check_text(_ev_stale, exp, _pdf_rel)) <= _pbase:
                    problems.append("判别力自检失败：注入失效的 EV 前提（待拍板）后**未**判红（断言恒真）")
                else:
                    print("  判别力自检：注入失效 EV 前提（是否上 EV 证书待拍板）判红 ✓")
                _ev_gone = RE_EV_DECISION.sub("另行决策", _pt)
                if len(check_text(_ev_gone, exp, _pdf_rel)) <= _pbase:
                    problems.append("判别力自检失败：摘掉「不采购 EV」结论后**未**判红（判据可被删文案绕开）")
                else:
                    print("  判别力自检：摘掉「不采购 EV」结论判红 ✓")

        # 覆盖下限：真面不红、**空面必红**（只钉单向的话，把下限改成 0 也照样绿）。
        if coverage_problems(texts, covered_lines):
            problems.append("判别力自检失败：真实扫描面的覆盖数 %d 已跌破下限 %d ⇒ 这条判据本身在报错"
                            % (covered_lines, MIN_COVERED_SUITE_LINES))
        if not coverage_problems(texts, 0):
            problems.append("判别力自检失败：覆盖数强行置 0 却不判红 ⇒ 下限是装饰（覆盖面塌了没人知道）")
        else:
            print("  判别力自检：覆盖对账（真面 %d 行不红 ‖ 空面 0 行必红）双向锁 ✓" % covered_lines)

        # ---- 契约数的判别力（含**间隔维度**，2026-10-06 第四次修正新增）----
        # 背景：③ 号注释曾声称「间隔放宽到 20 字符已解决 CONTRIBUTING 那处」，实测未解决
        # （那处间隔 43 字符）。为防止下次重构又把间隔收回去、或改文档时把间隔写长，
        # 这里把「间隔」也做成可断言的维度，而不只是断言数字本身。
        if exp.get("contract", -1) >= 0:
            real = exp["contract"]
            # ① 长间隔仍能命中：造一个间隔 >20 字（历史回归点）的声明，数字写错 → 必须判红。
            #    若判绿，说明间隔又被收窄了（这正是历史上真实发生过的回归）。
            #    实际间隔由构造决定，**按实测值报告**，不写死数字免得报告与实际脱节。
            gaps = []
            for pad in (35, 55):
                filler = "（" + ("注释文字" * 12)[:pad] + "现行 "
                gap = len(filler) + len("测试")   # 「契约测试」后到数字前的实际间隔
                gaps.append(gap)
                long_line = "契约测试%s%d 项" % (filler, real + 7)
                probe = "README.md"
                injected = texts[probe] + "\n" + long_line + "\n"
                if not RE_CONTRACT.findall(injected):
                    problems.append("判别力自检失败：间隔 %d 字符的长写法**扫不到**"
                                    "（间隔上限被收窄了？）" % gap)
                elif not check_text(injected, exp, probe):
                    problems.append("判别力自检失败：间隔 %d 字符的长写法注入错误数字后**未**判红"
                                    "（断言恒真）" % gap)
            # ② 反向：历史形态「契约 88/88」**不得**被当成声明（否则放宽会误抓历史行）。
            #    这是放宽方案成立的前提，必须钉死。
            #    FILES 里 release/README.md 用 os.path.join 拼的，Windows 上是反斜杠，
            #    故按 basename 找键，别硬写路径。
            rel_key = next((k for k in texts
                            if os.path.basename(k) == "README.md"
                            and os.path.basename(os.path.dirname(k)) == "release"), None)
            if rel_key is None:
                problems.append("判别力自检失败：在 FILES 里找不到 release/README.md，"
                                "无法验证历史形态不误报")
            else:
                hist = texts[rel_key] + "\n后端契约 **88/88** 全部通过\n"
                if RE_CONTRACT.findall(hist):
                    problems.append("判别力自检失败：历史形态「契约 88/88」被误当成声明 —— "
                                    "放宽间隔引入了误报")
                else:
                    print("  判别力自检：契约数长间隔（%s 字符）均判红；历史「88/88」形态不误报 ✓"
                          % "/".join(str(g) for g in gaps))

            # ③ 混合形态双向锁（2026-10-06 循环审查验收补）：历史数字与现行声明**同行**
            #    （「契约 88/88 … 现行 N 项」）——字符集放宽为 [^\n] 后此形态会被命中并抓
            #    「项」前那个数字（现状即设计：抓到的就是现行声明）。双向锁死：
            #    写对不红 / 写错必红，防止未来正则改动使混合形态漏检或误抓别的数字。
            #    （只对受控的追加行做 % 格式化，不 % 整份基文本——基文本含杂散 % 号。）
            mixed_ok_line = "\n后端契约 **88/88**（历史）。现行后端契约 %d 项\n" % real
            mixed_wrong_line = "\n后端契约 **88/88**（历史）。现行后端契约 %d 项\n" % (real + 7)
            if not check_text(texts[rel_key] + mixed_wrong_line, exp, rel_key):
                problems.append("判别力自检失败：混合形态注入错误数字后**未**判红"
                                "（混合形态漏检——正则或间隔被改动？）")
            if check_text(texts[rel_key] + mixed_ok_line, exp, rel_key):
                problems.append("判别力自检失败：混合形态写对实际数却**判红**（误报）")
            print("  判别力自检：混合形态（历史数字+现行声明同行）写对不红 / 写错红 ✓")

            # ④【§199 实测抓出的判据缺陷】粗体闭合形态必须命中，且**不被后文另一个「N 项」劫持**。
            #    本轮首页加「本地静态守卫 **51** 项（…其中 2 项…）」之后，旧正则因
            #    `(\d+)\s*项` 吃不下 `755**` 的两个星号，把惰性间隔一路放宽、跨过整格抓到「2」
            #    ⇒ 报出「声明 2 项、实际 755 项」这种荒谬红。真正的问题是**755 从来没被对账过**。
            #    这一格同时锁两件事：抓到的必须是粗体里那个数（不是后面的干扰数）、写对不红写错必红。
            bold_ok = "\n后端契约 **%d** 项 ‖ 同格另有说明，其中 2 项按设计 SKIP\n" % real
            bold_wrong = "\n后端契约 **%d** 项 ‖ 同格另有说明，其中 2 项按设计 SKIP\n" % (real + 11)
            found_bold = RE_CONTRACT.findall(bold_ok)
            if found_bold != [str(real)]:
                problems.append("判别力自检失败：粗体闭合形态（**N** 项）抓到 %s（应为 ['%s']）"
                                "—— 要么锚没放宽到闭合星号，要么被后文的「2 项」劫持"
                                % (found_bold, real))
            elif not check_text(texts[rel_key] + bold_wrong, exp, rel_key):
                problems.append("判别力自检失败：粗体闭合形态注入错误契约数后**未**判红（断言恒真）")
            elif check_text(texts[rel_key] + bold_ok, exp, rel_key):
                problems.append("判别力自检失败：粗体闭合形态写对实际数却**判红**（误报）")
            else:
                print("  判别力自检：契约数粗体闭合（**%d** 项）命中现值、不被后文数字劫持 ✓" % real)

        # ---- TODO.md 专项（2026-10-06 新增）：钉死「剥离历史行」这条新规则 ----
        # 为什么必须单独钉：RE_ISO_DATED_ROW 一旦被改宽（例如误写成
        # `^\s*\|.*20\d\d-\d\d-\d\d`，即不限定第 2 列），TODO.md 会被整段放过 ——
        # 守卫**全绿而什么都没查**，正是本项目最忌的失效形态（判别力自检存在的理由）。
        # 故两条方向都要有断言：
        #   A. 该剥离的剥离 —— 注入「第 2 列带日期 + 错误套件数」的历史行，必须**不**判红；
        #   B. 不该剥离的仍查 —— 在**未剥离**的当前状态行注入错误套件数，必须判红。
        todo_key = next((k for k in texts
                         if os.path.basename(k) == "TODO.md"), None)
        if todo_key is None:
            problems.append("判别力自检失败：FILES 里找不到 docs/TODO.md，"
                            "无法验证历史行剥离规则")
        else:
            todo_txt = texts[todo_key]
            wrong_n = exp["main"] + 50
            # 探针必须与 todo_txt 的**基线**比较，而不是要求「零发现」。
            # 若直接断言探针后为空，则 todo_txt 自身一旦有真实陈旧声明（本轮就发生过：
            # 页脚解释文字里写了「3 处『46 主套件』」，自己成了被判红的声明），
            # 探针 A 会以「历史行被当成现行声明」这种**误导性**信息报错，把真问题藏起来。
            base_hits = len(check_text(todo_txt, exp, todo_key))
            # ⚠ 探针必须走与守卫**同一条**链路（先 _strip_history_rows 再 check_text）。
            #   texts[] 里存的是已剥离的文本，而 check_text 自身不剥离 —— 直接拼接
            #   再 check_text 会让「历史行」根本没经过剥离，探针 A 就成了假失败
            #   （第一次实现就踩了这个坑：注入的历史行被当现行声明，误报 FAIL）。
            # A. 历史行（标题列带 ISO 日期，数字在后续列 —— 与真实 L52 同形）注入错误数字
            #    → 发现数**不得增加**（不得判红）
            hist_probe = ("\n| — | **历史条目注入**（2026-01-01） | 处置：默认 %d 套件 | ✅ |\n"
                          % wrong_n)
            after_a = len(check_text(_strip_history_rows(todo_txt + hist_probe), exp, todo_key))
            if after_a > base_hits:
                problems.append("判别力自检失败：TODO.md 历史行（标题列带 ISO 日期）"
                                "被当成现行声明 —— 剥离规则被改宽了？")
            else:
                print("  判别力自检：TODO.md 历史行剥离生效（注入错误数字不误报）✓")
            # B. 当前状态行注入错误数字 → 发现数**必须增加**（须判红）。
            #    探针**刻意在第 3 列放日期**（「P0（2026-01-01）」）：这正是
            #    RE_ISO_DATED_ROW 的 `[^|\n]*` 列约束要保护的情形 —— 若有人把规则
            #    改宽成「整行出现日期就剥离」（`^\s*\|.*20\d\d-\d\d-\d\d`），
            #    当前状态行会被连带放过，而**普通探针抓不到**（实测：过宽规则下本断言
            #    仍绿，是 mutation 实测暴露的）。带上第 3 列日期后，过宽规则必判绿 → 自检报红。
            live_probe = ("\n| C | **待办条目注入** | P0（2026-01-01） | "
                          "现状：%d 主套件不含后端契约 |\n" % wrong_n)
            if len(check_text(_strip_history_rows(todo_txt + live_probe), exp, todo_key)) <= base_hits:
                problems.append("判别力自检失败：TODO.md 当前状态行注入错误套件数后"
                                "**未**判红 —— 剥离规则被改宽到连非历史行也放过？")
            else:
                print("  判别力自检：TODO.md 当前状态行仍受检（注入错误数字判红）✓")

        # ---- P0-3 新增锚的判别力（2026-10-16）----
        # 每条新锚都做成「写错必红 / 写对不红」双向锁：
        #   只钉单向是不够的 —— 正则恒不命中时「写错不红」会抓到，
        #   但正则恒命中一切时「写对」会假红；两条一起钉，恒真与恒假都被排除。
        # 双向都用**发现数相对基线**比较，不要求「零发现」，
        # 以免探针自身与基文本的真实问题互相掩盖（同上方 TODO 专项的理由）。
        probe_key = next((k for k in texts
                          if os.path.basename(k) == "README.md"
                          and os.path.dirname(k) == ""), None) or "README.md"
        # ⚠ 本列表的模板里**禁止出现任何计数常量**（除 `%d` 占位，那是"被测的那一位"）。
        # 2026-10-17 两次踩到同一形态：先是硬编码 `71 个默认套件`（主套件 76 后自检误报），
        # 再是硬编码 `6 真机 E2E` / `7 个 verify_*.py`（E2E 涨到 7 后自检又误报）。
        # 根因不是某一处写错，而是"探针与被测锚是两套数字，探针没人守"——
        # 故凡非被测位，一律用 exp[...] 插值，让探针**自动跟随**实际值。
        new_anchors = [
            (RE_SELF_HOSTED, "自建 N", "main",
             f"| 质量门禁 | 自建 **%d** + {exp['e2e']} 真机 E2E |"),
            (RE_MAIN_LOOSE, "N 个默认套件", "main", "**测试**：%d 个默认套件（fake 注入）"),
            (RE_PURE_CPU_PAREN, "默认 N（纯 CPU", "main", "# 默认 **%d**（纯 CPU、无须 WPS）"),
            (RE_MAIN_RUFF, "主套件 N · ruff", "main", "已纳入 CI 阻断的只有：主套件 %d · ruff F,I"),
            (RE_E2E_WPS, "真机 WPS E2E", "e2e", f"测试：{exp['main']} 个默认套件 + %d 个真机 WPS E2E"),
            # 【2026-10-27 · §127 轮】按**实际文案**补的两条：索引写的是
            #   「N 个真机 WPS **套件**」与「N 个**打包符号校验**套件」——
            #   旧锚分别要求「真机 WPS E2E」「打包校验」⇒ 命中数为 0 ⇒
            #   索引写「5 个 / 1 个」而真实是 22 / 2，守卫照样 PASS（实测真漂移）。
            (RE_E2E_WPS_SUITE, "真机 WPS 套件", "e2e", "测试：追加 %d 个真机 WPS 套件"),
            (RE_PACK_SYMBOL, "打包符号校验套件", "pack", "测试：追加 %d 个打包符号校验套件"),
            # 【§196 · 2026-11-04】粗体形态各补一条：锚补上 \** 之后若不钉住，
            #   下一个人把 \** 撤掉时 selftest 照样绿 ⇒ 覆盖面会**静默倒退**。
            (RE_E2E_WPS_SUITE, "真机 WPS 套件（数字带粗体）", "e2e", "测试：追加 **%d** 个真机 WPS 套件"),
            (RE_PACK_SYMBOL, "打包符号校验套件（数字带粗体）", "pack", "测试：追加 **%d** 个打包符号校验套件"),
            (RE_FULL_SUM, "合计 N", "full",
             f"{exp['pack']} 个打包校验（`--with-e2e --with-pack` 合计 **%d**）"),
            (RE_SINGLE_PROC, "单进程 N 套件", "main", "- name: 门禁（pytest tests 单进程 %d 套件）"),
            # 注意加号位置：真实文案是「**N** + M 个 verify_*.py」，N 在前。
            (RE_TREE_VERIFY, "目录树 N + M 个 verify", "main",
             f"├── tests/               **%d** + {exp['verify']} 个 verify_*.py"
             f"（{exp['e2e']} 真机 E2E + {exp['pack']} PYZ 校验）"),
        ]
        base = len(check_text(texts[probe_key], exp, probe_key))
        for rx, label, key, tmpl in new_anchors:
            want = exp[key]
            probe_base = texts[probe_key] + "\n" + (tmpl % want) + "\n"
            probe_wrong = texts[probe_key] + "\n" + (tmpl % (want + 50)) + "\n"
            n_ok = len(check_text(probe_base, exp, probe_key))
            n_bad = len(check_text(probe_wrong, exp, probe_key))
            if n_ok != base:
                problems.append("判别力自检失败：新锚「%s」写对实际数却**判红**（误报 %d 条）"
                                % (label, n_ok - base))
            if n_bad <= base:
                problems.append("判别力自检失败：新锚「%s」注入错误数字后**未**判红"
                                "（锚点未命中 / 正则恒真）" % label)
        print("  判别力自检：P0-3 新增 %d 条锚双向锁（写错必红 / 写对不红）✓"
              % len(new_anchors))

        # ---- RE_E2E 的**精度**探针：小节号不是计数（2026-10-20 新增）----
        # 背景：旧正则把 `### 4.2 真机 E2E 的 WPS 隔离纪律` 里的 "2 真机 E2E"
        # 当成"2 个真机 E2E" ⇒ 误报（守卫在 HEAD 上就红）。加了小节号限定后，
        # 必须**双向**锁住：① 小节标题形态**不得**被判红；② 真正的计数写错**必须**判红。
        probe_rel = os.path.join("docs", "维护者指南.md")
        if probe_rel in texts:
            base_e2e = len(check_text(texts[probe_rel], exp, probe_rel))
            head_in = texts[probe_rel] + "\n### 4.2 真机 E2E 的小节标题（这不是计数）\n"
            if len(check_text(head_in, exp, probe_rel)) != base_e2e:
                problems.append("判别力自检失败：小节号形态的『4.2 真机 E2E』被当成计数"
                                "声明（误报）—— RE_E2E 的小节号限定失效？")
            wrong_in = (texts[probe_rel]
                        + "\n本仓现有 %d 个真机 E2E 套件。\n" % (exp["e2e"] + 3))
            if len(check_text(wrong_in, exp, probe_rel)) <= base_e2e:
                problems.append("判别力自检失败：注入错误『N 个真机 E2E』后**未**判红"
                                "（RE_E2E 锚点恒真？）")
            print("  判别力自检：RE_E2E 精度（小节号不误报 / 计数写错必红）✓")

        # 反向：新锚**不得**误抓历史语境。最典型的是「主套件 N」——
        # 历史散文里的 `主套件 552 passed` 是 **pytest 通过数**而非套件数，
        # 若锚写宽就会把历次发版记录判红（实测过宽锚命中 4 处，其中 3 处即此类）。
        for fake in ("主套件 552 passed/3 skipped（58 套件 ALL PASS）",
                     "契约 345→346、主套件 49→51、真机外壳 E2E 双变体 16/18 全过"):
            n_hist = len(check_text(texts[probe_key] + "\n" + fake + "\n", exp, probe_key))
            if n_hist != base:
                problems.append("判别力自检失败：历史语境「%s」被新锚误抓（误报 %d 条）"
                                % (fake[:24], n_hist - base))
        print("  判别力自检：历史「主套件 N passed」「主套件 N→M」形态不被新锚误抓 ✓")
        # ---- F8 / F9 / F10 的判别力（§225 · 台账 A-23 收口）----
        # 每条都做**双向锁**（写错必红 / 写对不红），再加「真值源消失必须响」那一格：
        # 这三条的真值源是行级锚 / 磁盘目录 / 实现文件，它们不见时判据会**静默失能**而不是报错。
        _tk = next((k for k in texts if os.path.basename(k) == "TODO.md"), None)
        _rmk = next((k for k in texts
                     if os.path.basename(k) == "README.md" and not os.path.basename(os.path.dirname(k))), None)
        if _tk is None or _rmk is None:
            problems.append("判别力自检失败：FILES 里找不到 docs/TODO.md 或仓根 README.md ⇒ F8/F9/F10 没有判定对象")
        else:
            _t = texts[_tk]
            _base = len(check_frontend_claims(_t, _tk, fe_files, True))
            # F9：文件数写对不红 / 写错必红
            ok_ptr = "\n> vitest：**%d 个前端测试文件**（与磁盘对账）\n" % fe_files
            bad_ptr = "\n> vitest：**%d 个前端测试文件**（与磁盘对账）\n" % (fe_files + 3)
            if len(check_frontend_claims(_t + ok_ptr, _tk, fe_files, True)) != _base:
                problems.append("判别力自检失败：F9 写对磁盘实数却**被判红**（误报）")
            if len(check_frontend_claims(_t + bad_ptr, _tk, fe_files, True)) <= _base:
                problems.append("判别力自检失败：F9 注入错误文件数后**未**判红（锚点恒真？）")
            # F8：前端分量行里抄用例数 ⇒ 必红
            live_bad = "\n> 前端 **3 PASS**（tsc ‖ eslint ‖ vitest **%d/%d**）\n" % (fe_files, fe_files)
            if len(check_frontend_claims(_t + live_bad, _tk, fe_files, True)) <= _base:
                problems.append("判别力自检失败：F8 往当前进度块注入抄写用例数后**未**判红"
                                "（§224 那种过期就此放行）")
            # 反向：同一种形态写在**锚之外**（TODO 里那种历史留痕表格行）⇒ 不得判红。
            # ⚠ 第一版这格用「> 后端 **3 PASS** 说明：vitest 999/999」当对照 —— 那行本身就带着行级锚，
            #    等于把对照放进了被测面 ⇒ 判红后被我的自检读成「面写宽了」（与 §224 的 M6 同一味错）。
            other = "\n| O4 | 前端覆盖率棘轮再上调 | ✅ 已完成（2026-10-17）：vitest 398/462 用例通过 |\n"
            if len(check_frontend_claims(_t + other, _tk, fe_files, True)) != _base:
                problems.append("判别力自检失败：F8 把**别的行**里的抄写形态也判红 ⇒ 面写宽了"
                                "（TODO 里这类留痕成片，宽面就是假红机器）")
            # 面塌：现行面行被改写掉 ⇒ 必须响（不能因为"没东西可查"而 PASS）
            if not any("现行口径面塌" in x for x in
                       check_frontend_claims(_t.replace(LIVE_LINE_ANCHOR, "（锚已改写）"), _tk, fe_files, True)):
                problems.append("判别力自检失败：现行面锚消失却**未**判红 ⇒ F8 会静默失能")
            # F10：登记表里的否定句 + 证据在场 ⇒ 红；表外的「无 X」不得红
            _rb = len(check_frontend_claims(texts[_rmk], _rmk, fe_files, False))
            if len(check_frontend_claims(texts[_rmk] + "\n（对照）前端**无前端 E2E**\n",
                                        _rmk, fe_files, False)) <= _rb:
                problems.append("判别力自检失败：F10 注入「无前端 E2E」后**未**判红（证据明明在场）")
            if len(check_frontend_claims(texts[_rmk] + "\n（对照）本仓**无手写 SQL**\n",
                                        _rmk, fe_files, False)) != _rb:
                problems.append("判别力自检失败：登记表外的否定句被判红 ⇒ F10 覆盖面过宽")
            # 引文豁免双向锁（§225 自己踩出来的：把被订正的原文**引用**进台账是正当用法）
            cited = "\n> 说明：曾写着「无前端 E2E」（已订正）\n"
            if len(check_frontend_claims(texts[_rmk] + cited, _rmk, fe_files, False)) != _rb:
                problems.append("判别力自检失败：落在「…」里的**引用**被 F10 判红 ⇒ 没接本仓的引文豁免口径"
                                "（后果是把台账里正当的取证句当成失真）")
            bare = "\n> 说明：前端**无前端 E2E**（现行陈述）\n"
            if len(check_frontend_claims(texts[_rmk] + bare, _rmk, fe_files, False)) <= _rb:
                problems.append("判别力自检失败：非引文位置的否定句**未**判红 ⇒ 引文豁免写宽了")
            # 豁免面必须**成对**才成立（N13 的 fail-closed 同源）：漏一个闭合引号 ⇒ 从那儿往后全成引文
            unbalanced = "\n> 说明：曾写着「无前端 E2E 已订正\n"
            if not quote_balance_problems(texts[_rmk] + unbalanced, _rmk):
                problems.append("判别力自检失败：直角引号不配对却**未**判红 ⇒ 引文豁免成了免检通道")
            print("  判别力自检：F8 行级面双向锁 + 锚消失必响 ‖ F9 文件数双向锁 ‖ F10 否定句双向锁"
                  " ‖ 引文豁免三向锁（引用不红 / 现行必红 / 引号不配对必红）✓")

        # ---- P0-1 版本指针的判别力 ----
        # 三个轴各做双向锁：写错必红 / 写对不红。
        # 特别要钉住「手册版本 vs 对应 exe」这一条 —— 它守的是**自相矛盾**
        # （手册写 v2026.10.11、同句 exe 写 2026.10.13.1226），
        # 这类错不会让任何计数守卫发现。
        dev = actual_dev_version()
        rel_v = actual_last_release()
        if not dev or not rel_v:
            problems.append("判别力自检失败：读不到开发版本(%r) / 最近正式发版(%r)" % (dev, rel_v))
        else:
            vb = len(check_versions(texts[probe_key], probe_key))
            ver_probes = [
                ("当前开发版本",
                 "**当前开发版本：`%s`**（唯一源 version.py）" % dev,
                 "**当前开发版本：`%s`**（唯一源 version.py）" % "2000.01.01"),
                ("最近正式发版",
                 "｜ 最近正式发版：v%s ｜" % rel_v,
                 "｜ 最近正式发版：v%s ｜" % "2000.01.01"),
                ("手册版本 vs 对应 exe（一致）",
                 "> **手册版本**：v%s ｜ **对应 exe**：文件版本 `%s`" % (rel_v, rel_v),
                 None),
                ("手册版本 vs 对应 exe（矛盾）",
                 "> **手册版本**：v%s ｜ **对应 exe**：文件版本 `%s`" % (rel_v, rel_v),
                 "> **手册版本**：v%s ｜ **对应 exe**：文件版本 `2000.01.01`" % rel_v),
                # 【2026-10-27 · §127 轮】**宽锚**的两条：措辞一变就掉出覆盖面
                #   （实测：索引写「当前唯一有效版本」⇒ 窄锚命中 0 ⇒ 指针落后两个
                #   发布轮次而守卫 PASS；「构建版本」括注同样漏检 ⇒ 由发版脚本
                #   每次留下一个陈旧数字 ⇒ 现在脚本自动同步 + 守卫兜底）。
                ("当前唯一有效版本（宽锚）",
                 "**当前唯一有效版本**：`%s`（语义版本）" % dev,
                 "**当前唯一有效版本**：`%s`（语义版本）" % "2000.01.01"),
                ("构建版本（宽锚）",
                 "（严格四件套；构建版本 %s）" % rel_v,
                 "（严格四件套；构建版本 2000.01.01）"),
                # 【2026-10-29 · §129 轮 N13】「**构建号**」这一措辞此前完全在覆盖面外
                #   —— README 的现行指针用的正是它 ⇒ 落后四个构建而守卫一路 PASS。
                ("当前对应构建号（限定锚 · N13）",
                 "> exe 与安装器当前对应构建号 `%s`（同源产物）" % rel_v,
                 "> exe 与安装器当前对应构建号 `2000.01.01`（同源产物）"),
                # 【2026-10-29 · §129 轮 N13 变异 M3】限定词表**少一个词**时，只用「当前」
                #   那一条探针**看不出来**（README 正好写的是「当前」⇒ 覆盖面掉了一半还全绿）。
                #   ⇒ 四个限定词**逐个**验，谁被删就红。
                ("最近对应构建号（限定锚另一措辞 · N13）",
                 "｜ 最近对应构建号 `%s`（同源产物）" % rel_v,
                 "｜ 最近对应构建号 `2000.01.01`（同源产物）"),
                ("最新对应构建号（限定锚另一措辞 · N13）",
                 "最新对应构建号 `%s`（同源产物）" % rel_v,
                 "最新对应构建号 `2000.01.01`（同源产物）"),
                ("上一次可交付对应构建号（限定锚另一措辞 · N13）",
                 "上一次可交付对应构建号 `%s`（同源产物）" % rel_v,
                 "上一次可交付对应构建号 `2000.01.01`（同源产物）"),
            ]
            for label, good, bad in ver_probes:
                if bad is None:
                    continue
                n_ok = len(check_versions(texts[probe_key] + "\n" + good + "\n", probe_key))
                n_bad = len(check_versions(texts[probe_key] + "\n" + bad + "\n", probe_key))
                if n_ok != vb:
                    problems.append("判别力自检失败：版本维度「%s」写对却**判红**（误报 %d 条）"
                                    % (label, n_ok - vb))
                if n_bad <= vb:
                    problems.append("判别力自检失败：版本维度「%s」注入错误后**未**判红"
                                    "（锚点未命中 / 正则恒真）" % label)
            print("  判别力自检：P0-1 版本指针 %d 组双向锁（开发版/已发版/手册自洽×2/"
                  "当前唯一有效版本（宽锚）/构建版本（宽锚）/构建号限定锚**四个措辞逐个验**）✓"
                  % len(ver_probes))
            # 【N13】**反向**锁：两种「不该抓」的形态必须真的不抓。
            #   发布说明每篇抬头的 `- 构建号：本版号` 有 30+ 处，若被当成现行指针，
            #   唯一"修法"就是整体豁免这一措辞 ⇒ 覆盖面倒退 ⇒ 所以锚**带限定词**。
            ver_quiet = [
                ("本文自带构建号（无限定词 ⇒ 不是指针）",
                 "- 构建号：`2000.01.01`"),
                ("「…」内引用别处的陈旧指针（引文 ≠ 现行声明）",
                 "写「exe 与安装器当前对应构建号 `2000.01.01`」⇒ 那是当时抄的一句"),
                ("历史叙述里的旧构建号（同样不带限定词）",
                 "构建号 = 构建当分钟（`2000.01.01`）"),
            ]
            for label, fake in ver_quiet:
                n_q = len(check_versions(texts[probe_key] + "\n" + fake + "\n", probe_key))
                if n_q != vb:
                    problems.append("判别力自检失败：版本维度「%s」被误抓（多判 %d 条）"
                                    % (label, n_q - vb))
            print("  判别力自检：N13 反向锁 %d 组（无限定词的构建号 / 引号内引文 / "
                  "历史叙述）全部不误抓 ✓" % len(ver_quiet))
            # 【N13】引号豁免的**fail-closed**：漏一个闭合引号 ⇒ 从那儿往后全被当引文
            #   ⇒ 守卫全绿而实际什么都没查。故配对不成立时必须响亮判红（两种都要试：
            #   只试"配对的不报错"是恒真断言）。
            if len(quote_balance_problems(
                    texts[probe_key] + "\n漏了闭合引号的一句「2000.01.01\n", probe_key)) != 1:
                problems.append("判别力自检失败：直角引号**不配对**却没有判红"
                                "⇒ 「引文豁免」会变成静默漏检的口子")
            if quote_balance_problems(
                    texts[probe_key] + "\n配对的一句「2000.01.01」\n", probe_key):
                problems.append("判别力自检失败：直角引号配对却判红（误报）")
            print("  判别力自检：N13 引号配对 fail-closed 双向（不配对必红 / 配对不红）✓")

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（%d 个文件、全部声明与实际一致）-----" % len(texts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
