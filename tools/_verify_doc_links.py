# -*- coding: utf-8 -*-
"""文档链接完整性守卫：全仓 `.md` / `.html` 的相对链接必须**指得到东西**。

为什么需要它（§129 轮 · 路线 1.5）
--------------------------------
`docs/ADR-5_目录分层与版本号单一源.md:100` 把这条写成了**已完成**的承诺：

    - [x] 全仓 `.md` / `.html` 相对链接断链数 = 0

它来自 2026-09 那次目录搬家（「30 处相对链接失效 ⇒ 手工重建 ⇒ 断链数 0」）。但**没有任何
持续守卫**接住它 ⇒ 「断链 = 0」是一个**一次性事实**，不是一个**约束**。本仓最高频的失效
形态恰恰是这种：结论写进 ADR 打了勾，此后每次改名 / 搬家 / 归档都在往回蚕食它，而没人会
重新数一遍。路线 §127 复核时该口径已被吃掉 1 处（当轮手工修掉）。

判据一览（六类发现 + 三道防恒真闸，全部**行为化**：真读文件、真解析路径、真比对 git 索引）
--------------------------------------------------------------------------------------
1. **文件级断链**：相对链接解析成仓库相对路径后目标必须存在。两种语法都抽：
   md 取 `](目标)`（含图片 `![…]`、尖括号 `](<目标>)`），html 取 `href=` / `src=`。
2. **「换机即断」**：目标在本机存在、但**既没入库也不在产物根** ⇒ 判红。
   为什么单列：`data/` `logs/` `dist/` 按 AGENTS.md **故意不入库** ⇒ 链向它们的链接在
   CI 全新克隆里必然指不到东西。所以只有两个诚实的选择：承认它是**产物链接**（前缀白名单，
   不参与存在性判定，但打印条数），或者把它**登记进仓库**。不能两边都不沾。
   ⚠ **同一条规则也管源头**：一份**没入库**、又落在产物根里的文档（实测 `deliverables/`
   下的交付副本）本身不是仓库表面 —— CI 克隆里没有它，却会在本地把守卫染红，而"修它"在
   仓库侧无意义（它是生成物）。这类文档**不计入扫描面**，但**打印跳过清单**；一旦它入库就
   照常扫（自检 ⑯/⑯b 把两侧都钉住，免得"跳过"写成无条件跳过）。
3. **占位符链接**：链接位写 `<全版本>` / `…` / `...` / 全角括号 ⇒ 判红。这种写法渲染出来
   就是一个点不动的死链接；要么写成真实链接，要么用反引号标成示例。
4. **锚点**：`目标.md#片段` 与同文件的 `#片段` —— 对面必须**真有一个标题**能对上
   （见 `heading_keys`：Gitea / GitHub / 本地预览器对中文标题的 slug 规则不一致 ⇒ 用**宽容**
   归一，职责是「那个标题还在不在」，不是复刻渲染器算法）。改名标题把这两类锚点全数作废，
   而**渲染出来照样是正常链接**，只是点了落到页首 —— 本仓实测同文件锚点 14 条、跨文件 0 条，
   正是「没人会去点第二遍」的那类债。
   ⚠ **不判的两类如实计数打印**（`anchor_na`）：html 里的锚点（id 规则太散：`<h2 id>` /
   `<div id>` / `<a name>`，猜就必然误报）与**目标不是 md** 的锚点。**计数**而不是静默跳过 ——
   将来这条数字涨起来，是"该补判据了"的信号，而不是"没问题"。
5. **豁免不得陈旧**：`EXEMPT_LINKS` 里逐条登记的豁免，本次必须**真的命中一条断链**
   ⇒ 修好了还留着豁免 = 判红。豁免是给债的，不是给历史荣誉的。
6. **围栏不配对**：见下方「剥离代码区」。

防恒真三道闸（本守卫最容易**自己骗自己**的地方）
------------------------------------------------
* 为了让「示例里的 `](…)` 不算链接」成立，判据必须先**剥离代码区**（围栏块 + 行内码；
  html 剥 `<pre>/<code>/<!-- -->`）。实测这一条消掉了 8 条误伤里的 5 条。
* 但剥离同时是本守卫**最大的假绿面**：一个**孤儿 ```** 就能把后半篇整片变成"代码"，
  那里所有断链从此无人可见。⇒ **闸 A**：任一 md 的围栏标记数为奇数 ⇒ 判红。
  行内码侧改用**按 CommonMark 逐对配对才剥**（`_strip_inline_code`）：闭合得到的才挖掉，
  ⇒ 配不到对的孤儿反引号**吞不掉**它后面的真链接。⚠ §129 轮此前写的是「整行反引号数为
  奇数 ⇒ 该行不剥离」，实测**站不住**：台账要描述链接语法就必然在行内码里写示例，一行里
  再夹进别处的奇数反引号（新登记的 N15 行：105 个、奇数）就把整行打回判定面 ⇒ 渲染器
  显示代码、守卫却判红。老口径想要的"不吞"由逐对配对免费提供，且它顺带修掉一个**正则**
  特有的错位（孤儿 ``` 串的第三个反引号会被当成一把 1 长的钥匙，此后每个行内码整体错一格）。
  剥离面本身不再静默：**「代码区里被剥掉的链接形态数」**（`n_in_code`）照实打印（实测 14 处）。
* **闸 B**：剥离后文本里「`](` 出现次数」必须等于「成功抽取的链接数」⇒ 不等即判红。
  这一条把"抽取正则被改坏 / 链接形态没被覆盖"从**静默漏检**变成**响亮失败**
  （实测当前 0 差异）。
* **闸 C**：扫描到的文件数与链接数各有一个**下限**（实测 269 份 / 441 条 ⇒ 取八成）。
  跌破说明扫描面或 git 清单被改坏 —— 那时「零断链」是假的。

为什么**不**按目录豁免（对路线 1.5 判据的一处偏离，如实登记）
-----------------------------------------------------------
路线原写的判据带一句「归档目录豁免」。实测：`docs/archive/**` 里三条看着像断链的
（`../../../docs/…`）**全部落在代码区里** —— 一份归档原始稿用反引号和围栏**描述**当初的
搬家动作 ⇒ 剥离之后**归档区断链 0 条**。既然底数是 0，就不建目录级口子：整棵
`docs/archive/`（41 份）一旦免检，等于给「坏东西拖进 archive 就没人管」开了永久通道。
本守卫改选**逐条显式豁免 + 豁免必须命中**（判据 5），与
`docs/archive/engineering-assurance/README.md` 那套「目录级入口不是豁免，是把清单搬一层」
的既有决定同构。

与 `tools/_verify_doc_index.py` 的分工
-------------------------------------
那把守「`docs/` 的文档有没有被**登记**进索引」（登记集只认 `.md`/`.html` 目标，索引侧口径）；
本把守「全仓任何一条相对链接**指不指得到**」（目标可以是 zip / exe / 图片 / 目录）。
**扫描集的来源也故意不同**：那把用 `os.walk` 只走 `docs/`（登记是目录级事实）；本把用
`git ls-files --cached --others --exclude-standard`（断链是**链接**这件事，仓根的 `README.md`、
`packaging/`、`.gitea/` 里的文档一样会把人带到坑上，必须全仓）。带上 `--others` 是为了
「刚写下、还没提交的坏链接」在**提交前**就染红，而不是等 CI。两把的链接正则**故意不合并**：
合并意味着一个口径要同时满足两个判据，放宽一边就悄悄改了另一边的覆盖面。

路径引用判据（2026-12-27 · 全面审查 R3-1 补齐的盲区）
------------------------------------------------------
上面整套判据只认 ``](目标)``。而接手链路里大量指针写在**反引号或纯文本**里
（「见 docs/签名与根证书部署.md §3.3b」）。2026-12-03 文档重构把手册搬进 ``records/``
之后，这类指针在 AGENTS.md / ci.yml 提示文案 / memory/ 接手页里失效了 50 多处，
Markdown 链接却一条没断。:func:`collect_path_refs` 把「写出来的路径必须指得到东西」
扩到这两类写法；扫描面、裸文件名、不判面与逐条豁免的口径见其上方说明。

用法
----
  py -3 -X utf8 tools/_verify_doc_links.py              # 全量判定
  py -3 -X utf8 tools/_verify_doc_links.py --selftest   # 判别力自检（临时目录，不碰仓库）

退出码：0 = 通过；1 = 有断链 / 占位 / 锚点失配 / 防恒真闸触发；
        2 = 读不到 git 文件清单（**不是通过** —— 判据根本没发生）。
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
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import urllib.parse

_HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(_HERE)

DOC_EXTS = (".md", ".html")

#: 实测底数（§129 轮）：扫描面 md 253 + html 16 = **269 份**（另有 1 份未入库的 `deliverables/`
#: 交付副本按「源头侧同规则」跳过）；剥离代码区后**相对链接 441 条** —— 带路径 410 条 +
#: 同文件锚点 31 条（其中 14 条真判锚点、17 条是归档 html 原型里的空 `href="#"`，计数不判）。
#: 下限取**实测的八成**：正常增删文档不该触发，但扫描面被改坏 / 正则写错时一定跌破。
#: 【A-37 · WP-13（2026-12-28）】旧 `.workbuddy/memory` 57 份归档到
#: `records/archive-2026-12-03-doc-restructure/workbuddy-memory/` 后落入 `records/` 历史层豁免
#: ⇒ 扫描面由 88 降至 **31** 份（31×0.8≈25）⇒ 下限 60→**25**；链接数下限 120 不动。
FILE_FLOOR = 25
LINK_FLOOR = 120

#: 链接抽取。⚠ 三种形态都要抽到，漏一种就是"静默不检查"（闸 B 会把它抓成判红）：
#: 普通 `](a.md)`、带标题 `](a.md "题")`、尖括号 `](<a b.md>)`；图片 `![…]` 同形。
MD_LINK_RE = re.compile(r"\]\(<([^>]+)>\)|\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
#: 只数「`]( ` 出现次数」用，与上一条做**差集对账**（闸 B）。
MD_BARE_RE = re.compile(r"\]\(")
HTML_ATTR_RE = re.compile(r"""(?:href|src)\s*=\s*["']([^"']*)["']""", re.I)

#: 不参与文件系统判定的前缀：外链 / 协议相对 / 仓根绝对 / 纯锚点。
EXT_PREFIX = ("http://", "https://", "mailto:", "file://", "ftp://", "tel:",
              "//", "/", "data:", "chrome://", "about:", "javascript:", "#")
#: 绝对盘符 / UNC / home：这类"链接"不是仓库内引用，也不该被当相对路径解析成假红。
ABS_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|~/)")

#: 链接位里出现这些字符 ⇒ 它是在**描述**一个链接而不是**给出**一个链接（判据 3）。
PLACEHOLDER_MARKS = ("<", ">", "…", "...", "（", "）", "％", "『", "』")

#: 本地产物根（AGENTS.md 规定**故意不入库**）：命中即不参与存在性判定，但打印条数。
ARTIFACT_ROOTS = ("data/", "logs/", "dist/", "build/", "deliverables/", "release/")

#: 逐条豁免（`(源文件, 链接原文)` 一起命中才豁免）。⚠ 当前**必须为空**：实测断链 0 条
#: ⇒ 现在加豁免就是无的放矢。将来真要豁免一条**历史留痕**时写清为什么不能修，
#: 且判据 5 会在它不再命中时把这条揪出来。
EXEMPT_LINKS: tuple[tuple[str, str], ...] = ()

# ---- 代码区剥离（配套「剥离代码区」口径与闸 A）----
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
#: 行内码**不**用正则剥（会被行里的孤儿 ``` 串带偏一格），见 `_strip_inline_code`。
HTML_DROP_RE = re.compile(r"(?is)(?:<pre\b.*?</pre>|<code\b.*?</code>|<!--.*?-->)")


def _blank(text: str) -> str:
    """等长空白替换，**换行原样保留**（行号必须可信：判红要报到 `文件:行号`）。"""
    return "".join(ch if ch == "\n" else " " for ch in text)


def _strip_inline_code(line: str) -> str:
    """按 CommonMark 的**反引号串**规则剥行内码，返回等长文本（只处理单行 ⇒ 行号不动）。

    为什么不用一条正则：正则会在"三个反引号的串"里从**第二个**反引号重新起算，把 ```` ``` ````
    当成 `` `` `` + `` ` `` 两把不同的钥匙 ⇒ 后面每个行内码的配对**整体错位一格**，
    该剥的没剥掉（实测台账 N15 行正是这样：行里写了一个孤儿 ```` ``` ```` 当示例，
    它后面那条 `` `](#…)` `` 示例就漏进了判定面）。CommonMark 把**连续同字符**当一个记号：
    长度 n 的串只能和后面**第一个**长度恰为 n 的串配成行内码；配不到 ⇒ 整串是普通文本。
    """
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        run = j - i                                   # 记号长度（整串一起算）
        k, closer = j, -1
        while k < n:
            if line[k] != "`":
                k += 1
                continue
            m = k
            while m < n and line[m] == "`":
                m += 1
            if m - k == run:
                closer = m                            # 闭合串**之后**的位置
                break
            k = m
        if closer < 0 or not line[j:closer - run].strip():
            out.append(line[i:j])                     # 配不到 / 内容全空格 ⇒ 不是行内码
            i = j
            continue
        out.append(" " * (closer - i))                # 整段（含两侧串）等长挖空
        i = closer
    return "".join(out)


def strip_md_code(text: str) -> tuple[str, bool, int, int]:
    """把围栏块与行内码挖成空白，返回 ``(文本, 围栏是否配对, 围栏数, 反引号未闭合行数)``。

    两处口径都要留痕，但**只有围栏那条判红**：
    * 围栏**不配对**（数量为奇数）⇒ 调用方判红：从那个孤儿标记起整篇被当代码 ⇒ 本守卫
      最隐蔽的假绿通道。
    * 第四项是**只计数不判红**的诊断：剥完之后行里还剩反引号 ⇒ 那段没有闭合对象。
      ⚠ §129 轮把原先的「整行反引号奇数 ⇒ 该行不剥离」换掉了。原口径想要的是"孤儿反引号
      别把同行真链接吞掉"，但它同时把**所有描述链接语法的行**打回判定面：本仓台账写
      `` `](` `` 这种示例时，一行里夹进任何一个别处的奇数反引号 ⇒ 整行不剥 ⇒ 渲染器明明
      显示代码、守卫却判红（实测：新登记的 N15 行自己就被这条咬住，105 个反引号 / 奇数）。
      改成按 CommonMark **逐对配对才剥**：闭合得到才挖掉（⇒ 孤儿反引号吞不掉后面的真链接，
      原口径想要的效果保留），闭合不到就不挖（⇒ 也不误放行）。判红的活交给闸 A（围栏奇偶）
      与「代码区里被挖掉的 `](` 形态数」（`n_in_code`，打印不静默）。
    """
    keep: list[str] = []
    in_fence = False
    mark = ""
    n_fence = 0
    n_unpaired = 0
    for ln in text.splitlines():
        m = FENCE_RE.match(ln)
        if m:
            n_fence += 1
            head = m.group(1)[0] * 3
            if not in_fence:
                in_fence, mark = True, head
            elif head == mark:
                in_fence, mark = False, ""
            keep.append(_blank(ln))
            continue
        if in_fence:
            keep.append(_blank(ln))
            continue
        stripped = _strip_inline_code(ln)
        if "`" in stripped:
            n_unpaired += 1                 # 剥完仍有反引号 ⇒ 配不成对的孤儿，只计数不判红
        keep.append(stripped)
    return "\n".join(keep), (n_fence % 2 == 0), n_fence, n_unpaired


def strip_html_code(text: str) -> str:
    """html 侧剥离 `<pre>` / `<code>` / 注释（实测注释里 0 条相对链接，剥离是为了**不误伤**）。"""
    return HTML_DROP_RE.sub(lambda m: _blank(m.group(0)), text)


def split_target(raw: str) -> tuple[str, str]:
    """拆 `(路径部分, 锚点部分)`；路径做百分号解码（中文文件名常被写成 `%E4%B8%AD…`）。"""
    path_part, sep, frag = raw.partition("#")
    return urllib.parse.unquote(path_part.strip()), (urllib.parse.unquote(frag) if sep else "")


def resolve(base_dir: str, path_part: str) -> str:
    """把「某文档里的相对路径」解析成**仓库相对 posix 路径**（反斜杠归一 + normpath）。"""
    p = path_part.replace("\\", "/").strip().rstrip("/")
    if not p:
        return base_dir
    joined = posixpath.join(base_dir, p) if base_dir else p
    return posixpath.normpath(joined)


def is_external(target: str) -> bool:
    """外链 / 仓根绝对 / 纯锚点 / 盘符路径 ⇒ 不参与仓库内文件判定。"""
    return target.startswith(EXT_PREFIX) or bool(ABS_RE.match(target))


def is_artifact(target: str) -> bool:
    """目标是否落在**本地产物根**里（那些目录故意不入库 ⇒ 不参与存在性判定）。"""
    return any(target == r.rstrip("/") or target.startswith(r) for r in ARTIFACT_ROOTS)


def heading_keys(text: str) -> set[str]:
    """一份 md 里可被 `#片段` 指向的键集合（三种归一形态并存，**宽容**匹配）。

    为什么宽容：Gitea / GitHub / 本地预览器对**中文标题**的 slug 规则不完全一致
    （标点、空格、全角字符处理不同）。守卫的职责是「那个标题还在不在」，不是
    「渲染器的 slug 算法是什么」⇒ 任一归一形态能对上就算存在，免得把渲染器差异变成假红。
    """
    keys: set[str] = set()
    for m in re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", text):
        raw = m.group(1).strip().strip("#").strip()
        low = raw.lower()
        keys.add(low)
        keys.add(re.sub(r"[^\w\s-]", "", low).strip().replace(" ", "-"))
        keys.add(re.sub(r"[\s\-_`*]", "", low))
    for m in re.finditer(r"\{\s*#([\w-]+)\s*\}", text):
        keys.add(m.group(1).lower())
    for m in re.finditer(r"""<a\s+[^>]*?id=["']([\w-]+)["']""", text, re.I):
        keys.add(m.group(1).lower())
    return keys


def iter_targets(rel: str, text: str) -> tuple[list[tuple[int, str]], int, int, str, int]:
    """抽出一份文档里的链接目标 ``[(行号, 原文)]``。

    返回 ``(目标表, 「](` 出现数, 围栏奇偶异常数, 剥离代码区后的文本, 代码区里被剥掉的形态数)``。
    对 html 用属性语法、对 md 用 markdown 语法；md 侧同时把「代码区外 `](` 出现次数」交出去，
    供闸 B 与抽取数对账；剥离文本一并交出，调用方据此算**本篇**的可锚定标题（同文件锚点判据）。
    ⚠ 最后一项是**剥离面**的可见性计数：「剥代码区」是本守卫最大的假绿面，打印而不判红 ——
    某篇"在代码里"的形态数涨起来 = 该人工看这篇的信号；把它变成噪音红线反而更容易被忽略。
    """
    if rel.lower().endswith(".html"):
        body = strip_html_code(text)
        out = [(body[:m.start()].count("\n") + 1, m.group(1).strip())
               for m in HTML_ATTR_RE.finditer(body)]
        return out, len(out), 0, body, max(0, len(HTML_ATTR_RE.findall(text)) - len(out))
    body, balanced, _nf, _nl = strip_md_code(text)
    out = []
    for m in MD_LINK_RE.finditer(body):
        t = (m.group(1) or m.group(2) or "").strip()
        if t:
            out.append((body[:m.start()].count("\n") + 1, t))
    return (out, len(MD_BARE_RE.findall(body)), (0 if balanced else 1), body,
            max(0, len(MD_BARE_RE.findall(text)) - len(MD_BARE_RE.findall(body))))


def anchor_keys(md_text: str) -> set[str]:
    """一份 **md** 里可被 `#片段` 指向的键：先剥代码区，免得把围栏里的伪标题当成锚点。"""
    return heading_keys(strip_md_code(md_text)[0])


def collect(root: str, files: list[str], tracked: set[str] | None = None,
            floors: bool = True) -> tuple[list[str], dict]:
    """**唯一**的判定实现：`analyze`（真仓）与 `--selftest`（合成小仓）都走这里。

    拆成"清单由调用方给"这一层，是为了让自检能在**临时目录**里造文档 —— 否则自检只能
    "往真仓写坏文件再还原"，那是本仓明令禁止的自检姿势（改坏了还原失败 = 污染仓库）。
    ``tracked=None`` 表示"不做入库性判定"（合成小仓没有 git 索引）。
    """
    dead: list[str] = []
    untracked: list[str] = []
    artifacts: list[str] = []
    placeholders: list[str] = []
    bad_anchor: list[str] = []
    anchor_na: list[str] = []
    odd_fence: list[str] = []
    unparsed: list[str] = []
    skipped_src: list[str] = []
    n_links = 0
    n_anchor = 0
    n_md = 0
    n_html = 0
    in_code = 0
    exempt_hit: set[tuple[str, str]] = set()

    for rel in files:
        # **源头侧同规则**：一份**没入库**、又落在**产物根**里的文档（实测 `deliverables/`
        # 下的交付副本）不是仓库表面 —— CI 全新克隆里根本没有它，本地却会因为它的链接判红，
        # 而"修它"在仓库侧无意义（它是生成物）。与目标侧 `is_artifact` 同一套前缀 ⇒ 口径一致。
        # ⚠ 只在比对得出"未入库"时才跳；`release/README.md` 这类**已入库**的产物根文档照常扫。
        if tracked is not None and rel not in tracked and is_artifact(rel):
            skipped_src.append(rel)
            continue
        if rel.lower().endswith(".md"):
            n_md += 1
        elif rel.lower().endswith(".html"):
            n_html += 1
        p = os.path.join(root, rel.replace("/", os.sep))
        try:
            raw_text = open(p, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError) as exc:
            dead.append("%s:0 读不出文本（%s）—— 判据没发生不等于通过" % (rel, exc))
            continue
        base = posixpath.dirname(rel)
        targets, n_bare, fence_bad, body, n_in_code = iter_targets(rel, raw_text)
        own_keys = heading_keys(body) if rel.lower().endswith(".md") else None
        if fence_bad:
            odd_fence.append("%s 的围栏标记数为**奇数** ⇒ 从那个孤儿 ``` 起后半篇被当代码，"
                             "那里的断链无人可见" % rel)
        if n_bare != len(targets):
            unparsed.append("%s：`](` 出现 %d 次但只抽出 %d 条链接 ⇒ 有链接形态没被覆盖"
                            "（抽取正则已失效或是新写法），**不得**当成没有断链"
                            % (rel, n_bare, len(targets)))
        in_code += n_in_code
        for ln, target in targets:
            if target.startswith("#"):                 # 同文件锚点：标题改名最常被漏掉的一类
                n_links += 1
                frag = urllib.parse.unquote(target[1:].strip())
                if not frag:                           # href="#" —— 归档原型里的死按钮占位
                    anchor_na.append("%s:%d -> 空锚（href=\"#\"，不指向任何标题）" % (rel, ln))
                    continue
                if own_keys is None:                   # html 的 id 规则太散（h2 id / div id /
                    anchor_na.append("%s:%d -> %s" % (rel, ln, target))  # 命名锚），不猜、只计数
                    continue
                n_anchor += 1
                if frag.lower() not in own_keys:
                    bad_anchor.append("%s:%d  ](%s) —— **本篇**没有任何标题能对上这个锚点"
                                      % (rel, ln, target))
                continue
            if is_external(target):
                continue
            path_part, frag = split_target(target)
            if not path_part and not frag:
                continue
            n_links += 1
            if any(x in path_part for x in PLACEHOLDER_MARKS):
                placeholders.append("%s:%d  ](%s) 链接位写的是**占位/示例** ⇒ 渲染出来是死链；"
                                    "要么写成真实链接，要么用反引号标成示例" % (rel, ln, target))
                continue
            resolved = resolve(base, path_part)
            fp = os.path.join(root, resolved.replace("/", os.sep))
            if is_artifact(resolved):
                artifacts.append("%s:%d -> %s" % (rel, ln, resolved))
                continue
            if not os.path.exists(fp):
                if (rel, target) in EXEMPT_LINKS:
                    exempt_hit.add((rel, target))
                    continue
                dead.append("%s:%d  ](%s) 解析为 %s —— 磁盘上找不到"
                            % (rel, ln, target, resolved))
                continue
            if tracked is not None and resolved not in tracked and not any(
                    t.startswith(resolved + "/") for t in tracked):
                untracked.append("%s:%d -> %s 只在本机存在、**未入库也不在产物根**"
                                 " ⇒ CI 全新克隆里必断" % (rel, ln, resolved))
                continue
            if frag:
                if not resolved.lower().endswith(".md"):
                    anchor_na.append("%s:%d -> %s" % (rel, ln, target))
                    continue
                try:
                    tgt_text = open(fp, encoding="utf-8", errors="replace").read()
                except OSError:
                    tgt_text = ""
                n_anchor += 1
                if frag.lower() not in anchor_keys(tgt_text):
                    bad_anchor.append("%s:%d  ](%s) —— %s 里没有一个标题能对上这个锚点"
                                      % (rel, ln, target, resolved))

    stale_exempt = ["豁免登记的 %s -> %s 本次**没命中任何断链**（修好了就删掉这条，"
                    "豁免不是荣誉墙）" % (a, b)
                    for a, b in EXEMPT_LINKS if (a, b) not in exempt_hit]

    problems: list[str] = []
    n_scanned = n_md + n_html
    if floors:
        if n_scanned < FILE_FLOOR:
            problems.append("扫描面只有 %d 份 md/html（下限 %d）⇒ 扫描逻辑或 git 清单已失效"
                            % (n_scanned, FILE_FLOOR))
        if n_links < LINK_FLOOR:
            problems.append("只抽取到 %d 条相对链接（下限 %d）⇒ 链接正则可能被改坏，"
                            "此时「零断链」是假的" % (n_links, LINK_FLOOR))
    if not n_scanned:
        problems.append("扫描集为空（判据根本没发生，不是「没断链」）")
    problems.extend(odd_fence)
    problems.extend(unparsed)
    problems.extend(dead)
    problems.extend(untracked)
    problems.extend(placeholders)
    problems.extend(bad_anchor)
    problems.extend(stale_exempt)
    stats = {"n_docs": n_scanned, "n_md": n_md, "n_html": n_html, "n_links": n_links,
             "n_anchor": n_anchor, "n_in_code": in_code,
             "dead": dead, "untracked": untracked, "artifacts": artifacts,
             "placeholders": placeholders, "bad_anchor": bad_anchor,
             "anchor_na": anchor_na,
             "odd_fence": odd_fence, "unparsed": unparsed,
             "skipped_src": skipped_src,
             "exempt": list(EXEMPT_LINKS), "stale_exempt": stale_exempt}
    return problems, stats


def git_lines(args: list[str], root: str) -> list[str] | None:
    """跑一条 git 命令并按 `\\0` 切；失败返回 ``None``（调用方据此**显式跳过**，不当通过）。"""
    try:
        out = subprocess.run(["git", "-c", "core.quotepath=false", *args],
                             cwd=root, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return [n for n in out.stdout.decode("utf-8", "replace").split("\0") if n]


def analyze(root: str = PROJECT_ROOT) -> dict:
    """跑一遍**全部**判据，返回结构化事实（供 `main` 打印、供台账绑定**真调**）。

    单独开这个入口的理由与 `_verify_doc_index.analyze` 一样：台账绑定必须用**这套**判据，
    不能在台账侧再写一遍「怎样算断链」—— 两份口径迟早分叉（N5 / N6 的教训同款）。
    读不到 git 清单 ⇒ 返回 ``{"err": ...}``，**不当「通过」**。
    """
    all_files = git_lines(["ls-files", "-z", "--cached", "--others",
                           "--exclude-standard"], root)
    if all_files is None:
        return {"err": "git ls-files 执行失败（不在 git 工作区内？git 不在 PATH？）"}
    tracked_only = git_lines(["ls-files", "-z"], root)
    if tracked_only is None:
        return {"err": "git ls-files（已跟踪清单）执行失败 ⇒ 「换机即断」判据无从比对"}
    # 2026-12-03 合并版：冻结历史层不参与现行链接判据（口径同 records/INDEX.md 历史链接豁免）：
    # 旧 docs 全树快照与逐日会话日志保留原文、不回改。
    history = ("records/", "memory/会话日志/")
    # 记录层整体豁免（历史原文不回改，口径见 records/INDEX.md）；仅记录区总索引照扫。
    docs = sorted(n for n in all_files if n.lower().endswith(DOC_EXTS)
                  and (n.replace("\\", "/") == "records/INDEX.md"
                       or not n.replace("\\", "/").startswith(history)))
    problems, stats = collect(root, docs, tracked=set(tracked_only), floors=True)
    # 路径引用判据与链接判据同批跑（口径见 collect_path_refs 上方说明）：
    # 只盯 `](…)` 的判据对「见 docs/xxx.md」这类指针是盲的。
    pref_files = sorted(n for n in all_files if in_pathref_scan(n.replace("\\", "/")))
    pref_problems, pref_stats = collect_path_refs(root, pref_files,
                                                  tracked=set(tracked_only), floors=True)
    problems.extend(pref_problems)
    stats.update(pref_stats)
    stats["problems"] = problems
    stats["err"] = ""
    return stats


# --------------------------------------------------------------------------- #
# 路径引用判据（2026-12-27 · 全面审查 R3-1）：反引号 / 纯文本里的 `xxx.md` 指针
# --------------------------------------------------------------------------- #
# 口径刻意保守——宁可少判，也不制造误报（误报会训练人习惯性往豁免表里加东西）：
#   · 扫描面 = PATHREF_SCAN 列出的**活文档**（现行手册 + 接手链路 + CI 提示文案）。
#     历史层（records/、memory/会话日志/、.workbuddy/）保留原文不回改 ⇒ 不扫。
#   · 带 `/` 的引用：先按「所在文件相对」解析，再按「仓根相对」；必须**存在且已入库**。
#   · 不带 `/` 的裸文件名：仓内任一已入库文件同名即过（INDEX / DECISIONS 的表格按行标题
#     给目录，逐条解析不了，不能因此误报）。
#   · 不判：占位符 / 通配 / 外链 / 绝对路径 / 产物根（口径同链接判据）、围栏代码区里的
#     示例、以及 Markdown 链接的文字与目标（那是链接判据的事，不在这里判第二遍）。
#   · 逐条豁免登记在 EXEMPT_PATHREFS 且带理由；没命中任何失效的豁免 ⇒ 判红（陈旧豁免）。
PATHREF_SCAN = (
    "AGENTS.md", "README.md", "README.en.md", "CONTRIBUTING.md",
    "docs/",                                   # 现行手册整层（平铺，无历史子目录）
    "memory/README.md", "memory/工作现场.md", "memory/口径与偏好.md",
    "release/README.md",                       # 发版流水线权威命令表
    ".gitea/workflows/ci.yml",                 # 日志里给人看的提示文案
)
#: 整份不扫的文件与理由。迁移对照表的左列**就是**旧路径，按设计不存在。
PATHREF_SKIP_FILES = {
    "docs/MIGRATION-2026-12-03.md": "迁移对照表：旧路径列按设计不存在",
}
#: 逐条豁免 ``(文件, 引用原文, 理由)``。
EXEMPT_PATHREFS: tuple[tuple[str, str, str], ...] = (
    ("docs/INDEX.md", "docs/TODO.md", "INDEX 归档去向表的旧路径列，按设计不存在"),
    ("docs/INDEX.md", "records/开发日志_卷1~卷29.md", "卷号区间速记，不是单一文件"),
)
PATHREF_FILE_FLOOR = 6      # 扫描面下限（真仓现量 18 份）
PATHREF_REF_FLOOR = 100     # 已判引用下限（真仓现量 300 余条）
PATHREF_BT_RE = re.compile(r"`([^`\n]+?\.md)(?::\d+(?:[-–]\d+)?|#[^`\n]*)?`")
#: 纯文本写法：以仓内一级目录开头（可带 `../` 前缀）、以 `.md` 结尾的一整段路径。
PATHREF_PLAIN_RE = re.compile(
    r"(?<![A-Za-z0-9_./\\-])((?:\.{1,2}/)*"
    r"(?:docs|records|memory|tools|tests|packaging|release|web|src)/"
    r"[^`\s'\"()<>\[\]{}|*，。；：、（）【】]+?\.md)(?![A-Za-z0-9_/.\-])")


def in_pathref_scan(rel: str) -> bool:
    """`rel`（已归一成 `/`）是否在路径引用判据的扫描面内。"""
    if rel in PATHREF_SKIP_FILES:
        return False
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in PATHREF_SCAN)


def _blank_fences(text: str) -> str:
    """把围栏代码区整行挖成空白（行号不变），围栏里的示例路径不参与判定。"""
    out: list[str] = []
    in_fence, mark = False, ""
    for ln in text.splitlines():
        m = FENCE_RE.match(ln)
        if m:
            head = m.group(1)[0] * 3
            if not in_fence:
                in_fence, mark = True, head
            elif head == mark:
                in_fence, mark = False, ""
            out.append(_blank(ln))
            continue
        out.append(_blank(ln) if in_fence else ln)
    return "\n".join(out)


def iter_pathrefs(text: str) -> list[tuple[int, str, str]]:
    """抽出一份文档里的路径引用：``(行号, 写法, 引用原文)``。

    反引号写法先抽；纯文本写法在**挖掉反引号区间与链接（文字 + 目标）之后**再抽
    ⇒ 同一处引用只报一次，链接标签里的旧路径也不当成指针。
    """
    out: list[tuple[int, str, str]] = []
    for no, line in enumerate(_blank_fences(text).splitlines(), 1):
        spans: list[tuple[int, int]] = []
        labels: list[tuple[int, int]] = []
        for m in MD_LINK_RE.finditer(line):
            start = line.rfind("[", max(0, m.start() - 200), m.start())
            if start >= 0:
                labels.append((start, m.start()))
            spans.append((m.start(), m.end()))
        spans.extend(labels)
        for m in PATHREF_BT_RE.finditer(line):
            a, b = m.span()
            if any(x <= a and b <= y for x, y in labels):
                continue                      # 链接文字里的路径是标签，不是指针
            out.append((no, "反引号", m.group(1)))
            spans.append((a, b))
        blanked = list(line)
        for a, b in spans:
            blanked[a:b] = " " * (b - a)
        for m in PATHREF_PLAIN_RE.finditer("".join(blanked)):
            out.append((no, "纯文本", m.group(1)))
    return out


def _pathref_skip(token: str) -> bool:
    """不参与判定的引用（占位 / 通配 / 外链 / 绝对路径 / 产物根 / 含空白或括号）。"""
    if any(ch in token for ch in PLACEHOLDER_MARKS) or any(ch in token for ch in "*{}%()（） "):
        return True
    return is_external(token) or is_artifact(token)


def _pathref_judge(root: str, rel_doc: str, raw: str, tracked: set[str] | None,
                   names: set[str]) -> str | None:
    """判定一条路径引用；返回 ``None`` = 通过，否则是发现文案（不含反引号以外的排版）。"""
    tok = raw.strip().strip('"').replace("\\", "/")
    if "/" not in tok:
        if tracked is None:
            return None                      # 没有入库清单 ⇒ 裸名无从判，不猜
        if tok in names:
            return None
        return "仓内没有同名文件（裸文件名按「任一已入库同名」判）"
    cands = [resolve(posixpath.dirname(rel_doc), tok), resolve("", tok)]
    for cand in cands:
        if cand.startswith("../"):
            continue                         # 指到仓库外 ⇒ 换机同样指不到，落到下面的「解析不到」
        if os.path.exists(os.path.join(root, *cand.split("/"))):
            if tracked is not None and cand not in tracked:
                return "本机存在但未入库（换机即断，解析为 %s）" % cand
            return None
    return "解析不到（按 %s 相对与仓根相对都找不到）" % cands[0]


def collect_path_refs(root: str, files: list[str], tracked: set[str] | None = None,
                      floors: bool = False) -> tuple[list[str], dict]:
    """路径引用判据的**唯一**判定实现（真仓 `analyze` 与 `--selftest` 都走这里）。

    返回 ``(发现清单, 统计)``；`floors=True` 时扫描面或已判条数跌破下限也判红
    （那时的「零失效」是假的）。
    """
    problems: list[str] = []
    names = {posixpath.basename(n.replace("\\", "/")) for n in (tracked or ())}
    stats = {"n_pathref_docs": len(files), "n_pathref": 0, "n_pathref_na": 0,
             "pathref_bad": []}
    if floors and len(files) < PATHREF_FILE_FLOOR:
        problems.append("路径引用扫描面只有 %d 份（下限 %d）—— 判据没有发生"
                        % (len(files), PATHREF_FILE_FLOOR))
    hit: set[tuple[str, str]] = set()
    for rel in files:
        rel_n = rel.replace("\\", "/")
        try:
            with open(os.path.join(root, *rel_n.split("/")), encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            problems.append("%s 读不到（%s）—— 读不到不是通过" % (rel_n, exc))
            continue
        for no, form, raw in iter_pathrefs(text):
            if _pathref_skip(raw):
                stats["n_pathref_na"] += 1
                continue
            stats["n_pathref"] += 1
            bad = _pathref_judge(root, rel_n, raw, tracked, names)
            if bad is None:
                continue
            for ex_file, ex_tok, _why in EXEMPT_PATHREFS:
                if ex_file == rel_n and ex_tok == raw:
                    hit.add((ex_file, ex_tok))
                    bad = None
                    break
            if bad:
                problems.append("%s:%d 路径引用 `%s`（%s）%s" % (rel_n, no, raw, form, bad))
    for ex_file, ex_tok, why in EXEMPT_PATHREFS:
        if (ex_file, ex_tok) not in hit:
            problems.append("豁免陈旧：%s 的 `%s` 本次没有命中任何失效引用（%s）"
                            % (ex_file, ex_tok, why))
    if floors and stats["n_pathref"] < PATHREF_REF_FLOOR:
        problems.append("路径引用已判条数只有 %d（下限 %d）—— 不判面被写宽了？"
                        % (stats["n_pathref"], PATHREF_REF_FLOOR))
    stats["pathref_bad"] = [p for p in problems if "路径引用 `" in p]
    return problems, stats


# --------------------------------------------------------------------------- #
# 判别力自检（临时目录里造合成小仓，**不碰仓库**）
# --------------------------------------------------------------------------- #
def _mk(root: str, rel: str, text: str) -> None:
    """在临时目录里写一份合成文档（自动建父目录）。"""
    p = os.path.join(root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def _selftest() -> list[str]:
    """二十八项注入：每类既断言「坏形态判红」，也断言**判红来自哪条判据**，
    并配反向不误报（代码区示例 / 产物根 / 百分号编码 / 正确锚点）与**成对的正反两侧**
    （未入库副本不扫 ⇄ 同文档一旦入库必须照扫；同文件错锚 ⇄ 同文件正锚；
    行内码配对不错位误报 ⇄ 孤儿反引号不吞行外真链接；路径引用的失效 ⇄ 合法写法不误报）。"""
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="_s129_link_st_") as td:
        _mk(td, "docs/a.md", "# A\n\n## 目标标题\n\n见 [b](../x/b.md)\n"
                             "示例写法：`[坏](missing.md)` 与围栏：\n\n```\n"
                             "[坏](missing.md)\n```\n")
        _mk(td, "x/b.md", "# B\n\n## 目标标题\n\n图：![图标](../assets/i.png)\n")
        _mk(td, "assets/i.png", "占位二进制")
        _mk(td, "x/c.html", "<html><body><a href=\"../x/b.md\">b</a>"
                             "<code><a href=\"gone.md\">x</a></code></body></html>\n")
        _mk(td, "docs/d.md", "# D\n\n看 [这里](../x/b.md#目标标题)\n")
        base = ["docs/a.md", "x/b.md", "assets/i.png", "x/c.html", "docs/d.md"]

        def run(label: str, files: list[str], expect_red: bool, hit: str = "",
                tracked: set[str] | None = None) -> None:
            got, _st = collect(td, files, tracked=tracked, floors=False)
            red = bool(got)
            if red != expect_red:
                problems.append("自检「%s」期望 %s，实际 %s（%s）"
                                % (label, "判红" if expect_red else "判绿",
                                   "判红" if red else "判绿", "; ".join(got[:2]) or "无发现"))
            elif expect_red and hit and not any(hit in g for g in got):
                problems.append("自检「%s」判红了但归因不到判据「%s」（实际：%s）"
                                % (label, hit, "; ".join(got[:2])))

        run("基准：健康合成仓", base, False)
        _mk(td, "docs/e1.md", "# E1\n\n见 [坏](../nope/gone.md)\n")
        run("① 真断链", base + ["docs/e1.md"], True, "解析为")
        _mk(td, "docs/e2.md", "# E2\n\n```\n[坏](gone.md)\n```\n行内：`[坏](gone.md)`\n")
        run("② 代码区里的伪链接不误报", base + ["docs/e2.md"], False)
        _mk(td, "docs/e3.md", "# E3\n\n```\n开头这个围栏没有闭合\n\n见 [也坏](../nope2.md)\n")
        run("③ 孤儿围栏不得静默吞掉后半篇（闸 A）", base + ["docs/e3.md"], True, "奇数")
        _mk(td, "docs/e4.md", "# E4\n\n见 [模板](发布说明_<全版本>.md)\n")
        run("④ 占位符链接", base + ["docs/e4.md"], True, "占位")
        _mk(td, "docs/e5.md", "# E5\n\n见 [锚](../x/b.md#没有这个标题)\n")
        run("⑤ 锚点失配", base + ["docs/e5.md"], True, "锚点")
        # ⑤b/⑤c 同文件锚点：标题改名后渲染仍正常、点了落回页首 ⇒ 必须咬得住；
        #     配对一份**锚点正确**的，证明不是"看见 # 就红"。
        _mk(td, "docs/l.md", "# L\n\n## 真标题\n\n见 [自家锚](#真标题) 与 [错锚](#改过名的)\n")
        run("⑤b 同文件锚点失配", base + ["docs/l.md"], True, "本篇")
        _mk(td, "docs/m.md", "# M\n\n## 真标题\n\n见 [自家锚](#真标题)\n")
        run("⑤c 同文件正确锚点不误报", base + ["docs/m.md"], False)
        _mk(td, "x/f.html", "<a href=\"nope.html\">x</a>\n")
        run("⑥ html 的 href 断链（证明 html 面不是空转）", base + ["x/f.html"], True, "解析为")
        _mk(td, "x/g.md", "![丢了的图](../assets/nope.png)\n")
        run("⑦ 图片链接断链", base + ["x/g.md"], True, "解析为")
        _mk(td, "docs/h.md", "# H\n\n数据见 [模板](../data/模板.xlsm)\n")
        run("⑧ 产物根链接不误报", base + ["docs/h.md"], False)
        _mk(td, "docs/i.md", "# I\n\n见 [带空格](../x/b%20x.md)\n")
        _mk(td, "x/b x.md", "# BB\n")
        run("⑨ 百分号编码的目标能解析（不误报）", base + ["docs/i.md"], False)
        # ⑩ 未入库目标（换机即断）：j.md 链向一份**本机存在但没入库**的文档 ⇒ 判红。
        #    ⚠ 目标必须真在磁盘上 —— 否则判红来自"找不到"而不是"未入库"，归因就错了。
        _mk(td, "x/local_only.md", "# 只在本地\n")
        _mk(td, "docs/j.md", "# J\n\n见 [本机文件](../x/local_only.md)\n")
        run("⑩ 目标未入库 ⇒ 换机即断", base + ["docs/j.md"], True, "未入库",
            tracked={"docs/a.md", "x/b.md", "assets/i.png", "x/c.html", "docs/d.md",
                     "docs/j.md"})
        # ⑪ 抽取正则漏形态（闸 B）：`[x]( y.md )` 空格写法不被 MD_LINK_RE 覆盖
        _mk(td, "docs/k.md", "# K\n\n见 [空格写法]( ../nope3.md )\n")
        run("⑪ ]( 出现但抽不出 ⇒ 必须判红（闸 B）", base + ["docs/k.md"], True, "没被覆盖")
        # ⑫ 空扫描集 + 零链接（防恒真两道）
        got, _st = collect(td, [], floors=False)
        if not any("扫描集为空" in g for g in got):
            problems.append("自检「⑫ 空扫描集」未被判红：%s" % (got or "无发现"))
        # ⑬ 下限闸：真仓口径（floors=True）下把文件清单裁短 ⇒ 必须判红
        got, _st = collect(td, base[:2], floors=True)
        if not any("扫描面只有" in g for g in got):
            problems.append("自检「⑬ 扫描面下限」未被判红：%s" % (got or "无发现"))
        # ⑭ 豁免陈旧：登记一条不存在于本次扫描的豁免 ⇒ 必须判红
        global EXEMPT_LINKS
        saved = EXEMPT_LINKS
        try:
            EXEMPT_LINKS = (("docs/zzz.md", "../nope/gone.md"),)
            got, _st = collect(td, base, floors=False)
            if not any("没命中任何断链" in g for g in got):
                problems.append("自检「⑭ 豁免陈旧」未被判红：%s" % (got or "无发现"))
            # ⑮ 豁免真命中：把断链豁免掉 ⇒ 该条不再判红（证明豁免确实接得上）
            EXEMPT_LINKS = (("docs/e1.md", "../nope/gone.md"),)
            _mk(td, "docs/e1.md", "# E1\n\n见 [坏](../nope/gone.md)\n")
            got, _st = collect(td, base + ["docs/e1.md"], floors=False)
            if any("nope/gone" in g for g in got):
                problems.append("自检「⑮ 豁免命中」仍判红（豁免没接上）：%s"
                                % "; ".join(got[:2]))
        finally:
            EXEMPT_LINKS = saved

        # ⑯ 源头侧同规则：产物根里**未入库**的交付副本不扫（CI 根本没有它），
        #    但同一条链接一旦**入库**就必须照扫 —— 两侧都断言，免得"跳过"写成无条件跳过。
        _mk(td, "deliverables/copy.md", "# 交付副本\n\n见 [坏](../nope/gone.md)\n")
        got, st = collect(td, base + ["deliverables/copy.md"],
                          tracked=set(base), floors=False)
        if got:
            problems.append("自检「⑯ 未入库的产物副本不扫」判红了：%s" % "; ".join(got[:2]))
        if st["skipped_src"] != ["deliverables/copy.md"]:
            problems.append("自检「⑯」跳过清单不对：期望 deliverables/copy.md，实际 %s"
                            % st["skipped_src"])
        got, _st = collect(td, base + ["deliverables/copy.md"],
                           tracked=set(base) | {"deliverables/copy.md"}, floors=False)
        if not any("解析为" in g for g in got):
            problems.append("自检「⑯b 同文档一旦入库必须照扫」未判红：%s" % (got or "无发现"))

        # ⑰⑱ 行内码配对（§129 轮把「整行反引号奇偶」换成 CommonMark 逐对配对后必须两侧都咬住）：
        #     ⑰ 同一行有个孤儿 ``` 串时，行内码示例**不许**因为配对错位而误报；
        #     ⑱ 同一个孤儿串后面的**行外**真断链**不许**被吞掉。
        #     只断言 ⑰ 会掩盖"越剥越宽"的假绿，只断言 ⑱ 会留着上一条的假红 ⇒ 成对写。
        _mk(td, "docs/p.md", "# P\n\n孤儿 ``` 串之后 `示例 [坏](gone.md)` 不是链接\n")
        run("⑰ 孤儿反引号串不得让配对错位 ⇒ 行内码示例不误报", base + ["docs/p.md"], False)
        _mk(td, "docs/q.md", "# Q\n\n孤儿 ``` 与 `码` 之间的真断链 [坏](../nope/q.md) 照判\n")
        run("⑱ 孤儿反引号吞不掉同行为外的真断链", base + ["docs/q.md"], True, "解析为")

        # ⑲ 剥离面必须**可见**：代码区里被剥掉的 `](` 形态数要如实计数（② 那份文件围栏 1 + 行内 1）
        #    ⇒ 这条断言盯的是"静默少扫"：哪天剥离写成无条件吞，数字归零或跑偏都要红。
        _got, st = collect(td, ["docs/e2.md"], floors=False)
        if st["n_in_code"] != 2:
            problems.append("自检「⑲ 剥离面计数」不对：期望代码区里 2 处链接形态，实际 %d"
                            "（e2.md 围栏 1 + 行内码 1；发现：%s）"
                            % (st["n_in_code"], "; ".join(_got[:2]) or "无"))

        # ⑳～㉗ 路径引用判据（2026-12-27 · R3-1）：反引号 / 纯文本里的 `xxx.md` 指针必须指得到
        #     东西；同时盯住它自己的假绿面（不判面写宽 / 豁免陈旧 / 链接标签不算指针 / 扫描面为空）。
        #     ⚠ 全段在豁免表清空的前提下跑：真表里登记的两条 INDEX 豁免在合成小仓里必然
        #       「没命中」，不清空的话 ⑳ 的失效集合就会被两条陈旧豁免污染。
        _mk(td, "AGENTS.md",
            "# 规则\n\n见 `docs/ok.md` 与 docs/ok.md §1、`x/b.md`；失效：`docs/gone.md`、`没有的.md`；"
            "不判：[`docs/label.md`](docs/ok.md)、`docs/*.md`、`<占位>.md`、"
            "`https://e.example/x.md`、`deliverables/草稿.md`。\n\n```\ndocs/in-fence.md\n```\n")
        _mk(td, "memory/README.md",
            "# 记忆\n\n规则在 `AGENTS.md`；相对本文件 `../docs/ok.md`；根相对 `docs/ok.md`。\n")
        _mk(td, "memory/工作现场.md", "# 现场\n\n本机稿 `docs/local.md`；历史稿 `docs/gone2.md`。\n")
        _mk(td, "docs/local.md", "# 只在本机\n")
        _mk(td, "docs/ok.md", "# OK\n")
        base_tracked = {"AGENTS.md", "memory/README.md", "memory/工作现场.md", "docs/ok.md",
                        "x/b.md"}
        global EXEMPT_PATHREFS
        saved_pr = EXEMPT_PATHREFS
        try:
            EXEMPT_PATHREFS = ()
            got, st = collect_path_refs(td, ["AGENTS.md", "memory/README.md"], tracked=base_tracked)
            bad = {p.split("`")[1] for p in got}
            if bad != {"docs/gone.md", "没有的.md"}:
                problems.append("自检「⑳ 路径引用失效集合」不对：期望 docs/gone.md 与 没有的.md，"
                                "实际 %s" % sorted(bad))
            if (st["n_pathref"], st["n_pathref_na"]) != (8, 4):
                problems.append("自检「㉑ 不判面计数」不对：期望已判 8 / 不判 4，实际 %d / %d"
                                "—— 不判面被写宽了？" % (st["n_pathref"], st["n_pathref_na"]))
            got, _st = collect_path_refs(td, ["memory/工作现场.md"], tracked=base_tracked)
            if not (any("未入库" in p and "docs/local.md" in p for p in got)
                    and any("解析不到" in p and "docs/gone2.md" in p for p in got)):
                problems.append("自检「㉒ 未入库 / 解析不到」归因不对：%s"
                                % ("; ".join(got[:3]) or "无发现"))
            EXEMPT_PATHREFS = (("memory/工作现场.md", "docs/gone2.md", "自检用"),)
            got, _st = collect_path_refs(td, ["memory/工作现场.md"], tracked=base_tracked)
            if (any("gone2" in p for p in got) or not any("未入库" in p for p in got)
                    or any("豁免陈旧" in p for p in got)):
                problems.append("自检「㉓ 豁免接得上」失败：%s" % ("; ".join(got[:3]) or "无发现"))
            EXEMPT_PATHREFS = (("memory/工作现场.md", "docs/never.md", "自检用"),)
            got, _st = collect_path_refs(td, ["memory/工作现场.md"], tracked=base_tracked)
            if not any("豁免陈旧" in p and "never" in p for p in got):
                problems.append("自检「㉔ 豁免陈旧」未判红：%s" % ("; ".join(got[:3]) or "无发现"))
        finally:
            EXEMPT_PATHREFS = saved_pr
        for rel, want in (("AGENTS.md", True), ("docs/USAGE.md", True),
                          ("docs/MIGRATION-2026-12-03.md", False),
                          ("memory/会话日志/2026-12-27.md", False),
                          ("records/TODO.md", False), (".gitea/workflows/ci.yml", True)):
            if in_pathref_scan(rel) is not want:
                problems.append("自检「㉕ 扫描面」把 %s 判成了「%s」"
                                % (rel, "扫" if want else "不扫"))
        _mk(td, "records/old.md", "# 历史\n\n旧稿 `docs/never.md` 原文不回改。\n")
        try:
            EXEMPT_PATHREFS = ()           # 同上：真表里的 INDEX 豁免在合成小仓里必然「没命中」
            got, _st = collect_path_refs(td, [], tracked=base_tracked)
            if got:
                problems.append("自检「㉖ 只扫给定清单」却判红了：%s" % ("; ".join(got[:2]) or "无发现"))
            got, _st = collect_path_refs(td, ["AGENTS.md"], tracked=base_tracked, floors=True)
            if not any("扫描面只有" in p for p in got):
                problems.append("自检「㉗ 扫描面下限」未判红：%s" % ("; ".join(got[:2]) or "无发现"))
        finally:
            EXEMPT_PATHREFS = saved_pr
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="文档链接完整性守卫（断链 = 0 持续化）")
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检：临时目录里造断链 / 藏进代码区 / 孤儿围栏 / 占位符 / "
                         "锚点失配 / 未入库 / 漏抽 / 豁免陈旧，均须符合预期（不碰仓库）")
    ap.add_argument("--root", default=PROJECT_ROOT)
    ap.add_argument("--max-print", type=int, default=8, help="每类发现最多打印几条")
    args = ap.parse_args(argv)

    print("===== _verify_doc_links =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  ✗ %s" % p)
        if problems:
            print("----- 结果：FAIL（守卫不具备判别力）-----")
            return 1
        print("  判别力自检：二十八项注入全部符合预期 —— 真断链 / 代码区不误报 / 孤儿围栏（闸 A）/ "
              "占位符 / 跨文件锚点失配与正确锚点不误报 / 同文件锚点失配与正确锚点不误报 / "
              "html href / 图片 / 产物根不误报 / 百分号编码不误报 / 未入库换机即断 / "
              "漏抽形态（闸 B）/ 空扫描集 / 扫描面下限（闸 C）/ 豁免陈旧 / 豁免接得上 / "
              "未入库的产物副本不扫（含入库后必须照扫）/ 孤儿反引号串不错位误报 / "
              "孤儿反引号不吞行外真链接 / 剥离面计数不静默 / "
              "路径引用失效与合法写法（含链接标签、围栏、通配、产物根不判）/ "
              "未入库与解析不到的归因 / 路径豁免接得上 / 路径豁免陈旧 / "
              "扫描面真值表 / 只扫给定清单 / 路径引用扫描面下限 ✓")
        print("----- 结果：PASS -----")
        return 0

    a = analyze(args.root)
    if a.get("err"):
        print("  SKIP  %s —— 环境缺失**不是通过**" % a["err"])
        print("----- 结果：SKIP（读不到 git 文件清单，判据没有发生）-----")
        return 2
    print("  扫描面：md %d 份 + html %d 份 = %d 份（已跟踪 ∪ 未忽略的新文档）；"
          "剥离代码区后相对链接 %d 条" % (a["n_md"], a["n_html"], a["n_docs"], a["n_links"]))
    print("  防恒真三道闸：A 围栏配对（异常 %d 份）· B 漏抽对账（异常 %d 处）· "
          "C 下限（文件 ≥%d / 链接 ≥%d）"
          % (len(a["odd_fence"]), len(a["unparsed"]), FILE_FLOOR, LINK_FLOOR))
    print("  产物根链接（%s）%d 条 ⇒ 不参与存在性判定；豁免登记 %d 条%s"
          % ("/".join(ARTIFACT_ROOTS), len(a["artifacts"]), len(a["exempt"]),
             "" if a["exempt"] else "（当前为空）"))
    print("  锚点：已判 %d 条（同文件 + 跨文件，均 md），**不判** %d 条（html 的 id 规则太散 / "
          "目标不是 md / 空锚 href=\"#\" ⇒ 不猜，只计数并打印，不当「没断链」）"
          % (a["n_anchor"], len(a["anchor_na"])))
    print("  剥离面（本守卫最大的假绿面，打印不判红）：代码区里被剥掉的链接形态 %d 处 ⇒ "
          "某篇涨到可疑量级就该人工看它" % a["n_in_code"])
    for x in a["anchor_na"][:2]:
        print("      · 不判：%s" % x)
    if len(a["anchor_na"]) > 2:
        print("      ·（同一处原型文件，另有 %d 条）" % (len(a["anchor_na"]) - 2))
    print("  路径引用（反引号 / 纯文本，扫描面 %d 份活文档）：已判 %d 条、不判 %d 条；"
          "失效 %d 条；逐条豁免 %d 条%s"
          % (a.get("n_pathref_docs", 0), a.get("n_pathref", 0), a.get("n_pathref_na", 0),
             len(a.get("pathref_bad", [])), len(EXEMPT_PATHREFS),
             "" if EXEMPT_PATHREFS else "（当前为空）"))
    if a["skipped_src"]:
        print("  未入库且落在产物根的文档 %d 份 ⇒ 不计入扫描面（CI 克隆里没有它们）：%s"
              % (len(a["skipped_src"]), " ".join(a["skipped_src"][:4])))
    for x in a["artifacts"][:args.max_print]:
        print("      · %s" % x)
    problems = a["problems"]
    if problems:
        for p in problems[:args.max_print]:
            print("  ✗ %s" % p)
        if len(problems) > args.max_print:
            print("  … 另有 %d 条（同一判据族）" % (len(problems) - args.max_print))
        print("----- 结果：FAIL（%d 条发现）-----" % len(problems))
        return 1
    print("----- 结果：PASS（全仓相对链接 0 断链 / 0 未入库 / 0 占位 / 0 锚点失配 / "
          "围栏全配对 / 无漏抽形态）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
