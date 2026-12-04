#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""台账/日志的**表格结构**守卫（§131 轮 · 台账 N16 ①a）。

判据只看**结构**，不读措辞 ⇒ 与「状态行 ⇄ 代码事实」那条内容守卫（`_verify_ledger_claims.py`）
正交互补：那条管「说的对不对」，这条管「这张表还是不是一张表」。

四类缺陷（前三类在 §130/§131 轮实测抓到过，第四类 §133 轮立）：

1. **跨物理行**：以竖线开头、但去尾空格后**不以竖线结尾**的表格行 ⇒ markdown 在这里
   就把表断了，续写那半截渲染成正文段落。更糟的是 `_verify_ledger_claims` 曾经按
   **物理行**取状态列 ⇒ 这类行在它眼里「没有状态列」⇒ 台账与代码的双向绑定**结构性失明**。
2. **单元格数 ≠ 表体列数**：列数权威 = 该表的**分隔行**（`|---|---|`）；差 1 格以上 ⇒
   GFM 要么**丢掉多出的格**（内容在渲染稿里消失），要么让内容**串到隔壁列**（读起来是
   另一列在说话）。§130 轮实测 30 条 = **18** 条「内容竖线没转义」（多出一格）+
   **12** 条「整行缺一列」（内容串列）。
3. **控制字符**（§131 轮只认 TAB，§132 轮扩到整族 C0）：§98 轮那次一次性写入把 4 处路径/
   标识符的字母吃成了 TAB（`tools/` → `<TAB>ools/`）⇒ 全文 TAB 是这类损坏的指纹。但同一批
   转义-吞噬不止 `\t`：`docs/工程陷阱清单.md` 的 B-n7 行实测留着 **BEL(0x07)**（`\act` 被
   Python 字面量吃成 `<BEL>ct`）＋ 同一处 `\r`（`\repo` → CR + `epo`，后来某次 `splitlines()`
   归一成了 LF）⇒ **跨物理行 + 不可见控制字节是同一笔损坏的两半**。两种 TAB 形态都要认：
   **格内**被吃字母，以及**行首**的 ``| `` 被吃掉（后者去掉前导 TAB 才认得出是表格行，否则整行
   逃逸出全部三条判据 —— 这条是 §131 变异实证当场抓出来的，不是设计时想到的）。
   判据范围 §132 轮从「仅表格行」放宽到**整文件**（BEL/FF 落在正文里同样是指纹）；
   唯一豁免 = **代码围栏内的 TAB**（那是真实的代码缩进，不是被吃掉的字母）。
4. **脱表行**（§133 轮 · 台账 N18）：**行本身完全合规**（竖线开头、竖线结尾、列数也对），
   但**它上方那张表已经结束了**（中间隔了空行或非竖线段落），或这一段竖线行**至今没有
   表头与分隔行** ⇒ GFM 把它们整块渲染成正文段落：读者看到一串带竖线的字，而不是一张表。
   这条比前三类更隐蔽 —— 前三类至少有一个可见的「坏」形态（断行 / 错列 / 不可见字节），
   这一类的每一行**单独看都是好的**，只有看「它挂在哪张表下面」才暴露。
   口径（与台账 N18 登记的一致）：**渲染表** = 分隔行（`|---|`）＋ 紧邻其上的**表头行**
   （必须是竖线行）＋ 其后**连续竖线行**；空行或非竖线段落一律终止表；围栏内不看。
   ⚠ 修复不能靠「删空行」硬接：那会把本该独立的段落吸进上一张表 ⇒ 应**补续表头**
   （重复表头 + 分隔行）或把这一段**搬回**它原本属于的那张表。

⚠ **围栏内不判结构**（§132 轮修扫描器时加）：代码围栏里是逐字文本，不是表格 —— 实测归档件
`raw-cody-r2` 里一段日志转写**每行都以竖线开头、行尾都没有收尾竖线**，照旧判就会产出 8 条
假阳性并把它们**写进基线**（那等于把扫描器自己的 bug 永久洗成「已知现状」）。⇒ 进入围栏
即结束表格上下文；围栏内仍然检查控制字符（BEL/FF 在那儿同样是指纹）。

⚠ 口径与 `_verify_ledger_claims._logical_rows()` **同一把尺子**：竖线**之前**有反斜杠
视为内容（`\\|`），不当列分隔符。⇒ 两个守卫不会在「第几列」上各执一词。

棘轮（**按文件、只降不升**）：基线写在本文件 `BASELINE` 里，实测**低于**基线只提示
「可以收紧」，**高于**基线判红。跨物理行另加**例外名册** `WRAPPED_ROSTER`：例外按
「行首锚」认人（不按行号，行号会被下一轮编辑冲掉）⇒ 即便总数没超基线，**换一条新的**
跨行也会被抓到。

扫描面（§132 轮 N17 扩面）：§131 轮是一张**静态 10 份元组** ⇒ 同一把尺子落在其余 ~250 份
`.md` 上是**面外盲区**（实测面外 23 条缺陷）。现改为 `git ls-files` **动态发现**全部 `.md`：
「下一轮新写一份文档」自动进面，而不是等下一轮再手工补一次元组。三条配套口径：

* **面外前缀** `OUT_OF_FACE` 只有两条，且每条都要写理由（排除名单本身是缩面通道）；
  git 清单读不到 ⇒ **显式 SKIP(rc=2)**，绝不当「零缺陷通过」（铁律②）。
* **防恒真下限** `FACE_FLOOR`：动态面一旦跌破该份数（发现逻辑退化 / 不在 git 工作区）
  **直接判红** —— 与 `_verify_devlog_volumes` 的「实测轮数跌破 100 判红」同一个理由：
  面塌掉之后的「零发现」不是通过。另有 `MUST_BE_IN_FACE` 四个文件必须真在面内。
* **活文档 vs 归档件**（`FROZEN_PREFIXES`）：归档/一次性报告**正文不回改**（承 N8 归档口径：
  改史料就是把一手记录改成二手叙事）⇒ 按实测登记基线封顶；代价如实承认：归档件**不要求**
  跨行例外名册 ⇒ 同样条数「换一条锚」在归档件里看不见（活文档仍强制名册）。

用法：
    py -3 -X utf8 tools/_verify_ledger_table_structure.py            # 门禁形态
    py -3 -X utf8 tools/_verify_ledger_table_structure.py --selftest  # 判别力自检
    py -3 -X utf8 tools/_verify_ledger_table_structure.py --report    # 判红之外再打实测⇄基线对照
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402  守卫脚手架（ok/bad/skip/counts/rc/reset/quiet 单源）

#: 扫描面 = `git ls-files` 动态发现的全部 `.md`（§132 轮起；§131 轮是一张静态 10 份元组）。
DOC_SUFFIX = ".md"

#: **面外**前缀 —— 排除名单本身是缩面通道，所以每条都写理由，不许无理由地少扫。
OUT_OF_FACE = (
    ".workbuddy/",    # 助手跨会话记忆（私人笔记，不是工程文档；表断了不影响任何交付物）
    "deliverables/",  # 本机交付副本（不入库，正文以 `docs/release/` 为唯一真值源）
)

#: **归档件**前缀：正文不回改（承 N8 归档口径）⇒ 基线按实测封顶、跨行不要求例外名册。
FROZEN_PREFIXES = (
    "records/archive/",  # 一次性外部评审/取证原文（史料）
    "records/reports/",  # 带日期的一次性报告
    "records/releases/",  # 每份对应一个已交付构建号
)

#: 防恒真下限：动态面跌破此份数 ⇒ **判红**（面塌掉之后的「零发现」不是通过）。
FACE_FLOOR = 60
#: 这四个必须真在面内（发现逻辑退化时，光看份数可能仍然够用 ⇒ 再钉一次身份）。
MUST_BE_IN_FACE = ("records/TODO.md", "records/开发日志.md", "AGENTS.md", "CONTRIBUTING.md")

#: 每文件四类缺陷的**上限**（棘轮）。未列出的文件按全 0 处理 ⇒ 新写进面内的文档默认**必须干净**。
BASELINE: dict[str, dict[str, int]] = {
    # docs/TODO.md 的 2 条跨物理行 = §1.2b 的 **E1** 行与 §1.2c 的 **T2-1b** 行：
    # 两条各自带 40~60 行的**按日期追加的过程记录**，已被渲染成表格下方的正文段落。
    # 出路只有两条且都有代价：并回一格 ⇒ 单行 8000 字符（diff 与行数守卫都变难看），
    # 或把叙述搬出表格 ⇒ 改动读者熟悉的段落顺序。本轮**都不做**，按实测定基线并登记在
    # 例外名册里；新增第三条 ⇒ 名册不认 ⇒ 判红。
    # §133 轮：脱表行 80 条（7 块）已**逐块归位**（续表头 6 处 + 纯误插空行 1 处）⇒ 归零。
    "records/TODO.md": {"wrapped": 2, "cells": 0, "ctrl": 0, "detached": 0},
    # ↓ 以下四条是 §132 轮扩面时**实测**到的归档件结构缺陷（一手外部评审/一次性报告的原貌）。
    #   为什么不修：归档口径（承 N8）= 正文不回改，改史料就是把一手记录改成二手叙事；
    #   为什么不是免检：基线按实测封顶 ⇒ 归档件里**再多一条**照样判红。
    #   已排除的假阳性：围栏里的日志转写（`raw-cody-r2` 8 条 + `raw-docu-r2` 2 条）不是表格，
    #   扫描器修好之后这两份文件实测 0 条 ⇒ 基线里**不给**它们留位置。
    # §133 轮的 `detached` 数字同样是**实测**（台账 N18 立案时 21 行 / 4 份，按 N8 不回改正文）。
    "records/archive/engineering-assurance/architecture-formula-vs-external-2026-10-17.md":
        {"wrapped": 3, "cells": 0, "ctrl": 0, "detached": 5},
    "records/archive/engineering-assurance/perf-deep-tessa-2026-10-18.md":
        {"wrapped": 0, "cells": 5, "ctrl": 0, "detached": 0},
    "records/archive/engineering-assurance/tech-debt-full-audit-2026-10-17.md":
        {"wrapped": 0, "cells": 0, "ctrl": 0, "detached": 6},
    "records/reports/优化路线图_20261019.md":
        {"wrapped": 0, "cells": 1, "ctrl": 0, "detached": 0},
    "records/reports/开发进度快照_20261020.md":
        {"wrapped": 0, "cells": 0, "ctrl": 0, "detached": 1},
    "records/reports/项目全面评审报告_20261019.md":
        {"wrapped": 1, "cells": 0, "ctrl": 0, "detached": 9},
}

#: 跨物理行的**例外名册**（文件 → 行首锚集合）；只对**活文档**强制（理由见模块文档串）。
WRAPPED_ROSTER: dict[str, set[str]] = {
    "records/TODO.md": {"| E1 |", "| T2-1b |"},
}

_DEFAULT_LIMIT = {"wrapped": 0, "cells": 0, "ctrl": 0, "detached": 0}
_PIPE = re.compile(r"(?<!\\)\|")


def is_frozen(rel: str) -> bool:
    """归档件判定（活文档默认基线 0 + 强制名册；归档件按实测封顶、不要求名册）。"""
    return rel.startswith(FROZEN_PREFIXES)


def git_lines(args: list[str]) -> list[str] | None:
    """跑一条 git 命令并按 `\\0` 切；失败返回 ``None`` ⇒ 调用方**显式跳过**，不当通过。"""
    try:
        out = subprocess.run(["git", "-c", "core.quotepath=false", *args],
                             capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return [n for n in out.stdout.decode("utf-8", "replace").split("\0") if n]


def discover() -> tuple[list[str], str]:
    """动态扫描面：`(相对路径升序列表, 错误信息)`；git 不可用 ⇒ 空列表 + 非空错误。

    口径与 `_verify_doc_links.py` 一致（`--cached --others --exclude-standard`）：带上
    `--others` 是为了**刚写下、还没提交**的那份文档里的坏表格在提交前就染红；
    `--exclude-standard` 保证 `data/`、`logs/`、`dist/` 这些忽略项不会把面撑大。
    """
    listed = git_lines(["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
    if listed is None:
        return [], "git ls-files 执行失败（不在 git 工作区内？git 不在 PATH？）⇒ 扫描面无从确定"
    return sorted(x for x in listed
                  if x.endswith(DOC_SUFFIX) and not x.startswith(OUT_OF_FACE)), ""



def cells_of(line: str) -> list[str]:
    """按**未转义**竖线切出的单元格（去掉行首/行尾的空段）。"""
    parts = _PIPE.split(line.strip())
    if parts and parts[0] == "":
        parts = parts[1:]
    if parts and parts[-1] == "":
        parts = parts[:-1]
    return [p.strip() for p in parts]


def is_separator(line: str) -> bool:
    """GFM 表格的分隔行（`|---|:--|`）—— 它是**表体列数的唯一权威**。"""
    stripped = line.lstrip(chr(9))  # 与 analyze() 同一把尺子：前导 TAB 不算缩进
    if not stripped.startswith("|"):
        return False
    c = cells_of(stripped)
    return len(c) >= 2 and all(x and set(x) <= set("-: ") for x in c)


def _ctrl_in(line: str, in_fence: bool) -> list[str]:
    """一行里的**控制字符指纹**（C0 除 LF/CR，再加 DEL）；代码围栏内的 TAB 不算。

    ⚠ 唯一的这条豁免要写明理由：围栏里的 TAB 是**真实的代码缩进**（§131 轮判据只走表格行，
      天然遇不到；§132 轮放宽到整文件后不豁免就会把合法缩进当成损坏，制造第一类假红）。
      BEL/FF/NUL 这类即使在围栏里也照样算 —— 代码里出现它们同样是转义-吞噬的指纹。
    """
    marks: list[str] = []
    for ch in line:
        o = ord(ch)
        if o == 9:
            if not in_fence:
                marks.append("TAB(09)")
        elif o in (10, 13):
            continue
        elif o < 32 or o == 127:
            marks.append("%02X" % o)
    return marks


def analyze(text: str) -> dict[str, list[tuple[int, str, str]]]:
    """扫出四类结构缺陷：返回 ``{"wrapped": [...], "cells": [...], "ctrl": [...], "detached": [...]}``。

    每项是 ``(行号, 行首 40 字符, 说明)``。纯函数 ⇒ 自检可以直接喂合成文本（行为判据，
    不读源码字面，合规 ADR-6）。
    """
    lines = text.split("\n")
    sep = [is_separator(x) for x in lines]
    wrapped: list[tuple[int, str, str]] = []
    mismatch: list[tuple[int, str, str]] = []
    ctrl: list[tuple[int, str, str]] = []
    solid: list[bool] = []  # 该行是否参与表格结构判据（围栏行与围栏内都不参与）
    pipe: list[bool] = []   # 该行是不是「竖线开头」的行（去掉前导 TAB 再认）
    expect: int | None = None
    expect_at = 0
    in_fence = False
    for i, line in enumerate(lines):
        n1 = i + 1
        is_fence_line = line.strip().startswith(("```", "~~~"))
        if is_fence_line:
            in_fence = not in_fence
        solid.append(not is_fence_line and not in_fence)
        pipe.append(solid[-1] and line.lstrip(chr(9)).startswith("|"))
        marks = _ctrl_in(line, in_fence)
        if marks:
            ctrl.append((n1, line[:40], "行内出现控制字符 " + " ".join(sorted(set(marks)))))
        if is_fence_line or in_fence:
            # **围栏内不参与表格结构判据**（§132 轮修扫描器）：实测归档件 `raw-cody-r2` 里一段
            # 日志转写被包在 ``` 里、逐行以 `|` 开头 ⇒ 照旧判「跨物理行」会把 **8 条假阳性**
            # 写进基线（那等于把扫描器的 bug 永久洗成"已知现状"）。先修尺子，再谈登记。
            expect = None
            continue
        # 前导 TAB 视作「被吃掉的字母」而不是缩进 ⇒ 去掉它才认得出这是一条表格行，
        # 否则「行首的 `| ` 被 TAB 吃掉」这种形态会整行逃逸出判据（§131 变异实证抓到）。
        body = line.lstrip(chr(9))
        if not body.startswith("|"):
            if not line.strip():
                expect = None  # 空行结束一张表
            continue
        if not body.rstrip().endswith("|"):
            wrapped.append((n1, line[:40], "行尾缺收尾竖线（表在此断开）"))
            continue
        n = len(cells_of(body))
        if sep[i]:
            expect, expect_at = n, n1
            continue
        if i + 1 < len(lines) and sep[i + 1]:
            # 紧邻分隔行之上 = **表头行** ⇒ 它自己就是这张表的开始，不参与判据
            # （否则第二张表的表头会被上一张表的列数误判 —— §131 轮实测到的扫描器盲区）
            expect, expect_at = n, n1
            continue
        if expect is not None and n != expect:
            mismatch.append((n1, line[:40],
                             "实得 %d 格 / 表体 %d 格（分隔行 L%d）" % (n, expect, expect_at)))
    # —— 判据④：算 GFM **渲染表**的 span，再找「竖线开头但不在任何 span 内」的行 ——
    # 表 = 分隔行 i ＋ 紧邻其上的表头行 i-1（必须是竖线行）＋ 其后连续竖线行；
    # 空行 / 非竖线段落 / 围栏一律终止或跳出（口径与台账 N18 登记的一致）。
    in_table = [False] * len(lines)
    for i in range(len(lines)):
        if solid[i] and sep[i] and i > 0 and pipe[i - 1]:
            in_table[i - 1] = True
            in_table[i] = True
            j = i + 1
            while j < len(lines) and pipe[j]:
                in_table[j] = True
                j += 1
    detached = [(i + 1, lines[i][:40],
                 "竖线开头但不在任何渲染表内（上方那张表已结束 / 这一段还没有表头）")
                for i in range(len(lines)) if pipe[i] and not in_table[i]]
    return {"wrapped": wrapped, "cells": mismatch, "ctrl": ctrl, "detached": detached}



def violations(rel: str, found: dict[str, list[tuple[int, str, str]]]
               ) -> tuple[list[str], list[str]]:
    """把实测缺陷按**棘轮 + 例外名册**折成 (判红项, 收紧提示)。

    ⚠ 名册只对**活文档**强制：归档件正文不回改 ⇒ 它的跨行是史料原貌，只能按实测封顶；
      代价如实承认并写进模块文档串 —— 归档件里「同样条数、换一条锚」看不见。
    """
    limit = dict(_DEFAULT_LIMIT)
    limit.update(BASELINE.get(rel, {}))
    problems: list[str] = []
    notes: list[str] = []
    if not is_frozen(rel):
        roster = WRAPPED_ROSTER.get(rel, set())
        unlisted = [x for x in found["wrapped"]
                    if not any(x[1].startswith(a) for a in roster)]
        if unlisted:
            problems.append("跨物理行 %d 条**不在例外名册**：%s"
                            % (len(unlisted),
                               "; ".join("L%d %s" % (n, h) for n, h, _ in unlisted)))
    for kind, label in (("wrapped", "跨物理行"), ("cells", "单元格数不符"),
                        ("ctrl", "控制字符"), ("detached", "脱表行")):
        got, cap = len(found[kind]), limit[kind]
        if got > cap:
            problems.append("%s %d 条 > 棘轮上限 %d：%s"
                            % (label, got, cap, "; ".join("L%d %s（%s）" % t for t in found[kind][:4])))
        elif got < cap:
            notes.append("%s 实测 %d < 基线 %d ⇒ 可把基线收紧到 %d" % (label, got, cap, got))
    return problems, notes


def check_file(rel: str) -> dict[str, list[tuple[int, str, str]]]:
    """读文件、跑判据、记账（ok/bad）。返回实测缺陷供摘要用。"""
    text = _lib.read_text(rel, required=False)
    if not text:
        _lib.skip("%s 不在场 ⇒ 本项未验证（缺文件不等于通过）" % rel)
        return {"wrapped": [], "cells": [], "ctrl": [], "detached": []}
    found = analyze(text)
    problems, notes = violations(rel, found)
    tag = "归档" if is_frozen(rel) else "活文档"
    if problems:
        _lib.bad(rel, " ‖ ".join(problems))
    else:
        _lib.ok("%s［%s］结构合格（跨物理行 %d ‖ 列数不符 %d ‖ 控制字符 %d ‖ 脱表行 %d）%s"
                % (rel, tag, len(found["wrapped"]), len(found["cells"]), len(found["ctrl"]),
                   len(found["detached"]), ("｜收紧提示：" + "；".join(notes)) if notes else ""))
    return found


def _selftest() -> int:
    """判别力自检：四类缺陷各自**会咬**，合法形态各自**不误伤**，棘轮与名册各自**不空转**。

    判据部分喂**合成 markdown** 给纯函数 `analyze()`（行为判据 ⇒ 不读源码字面，合规 ADR-6，
    也不会因为下一轮把台账改干净了就变成恒不匹配）；名册/棘轮部分直接喂构造好的
    `found` 给 `violations()`（这样"名册不是纯计数器"这条能被单独钉住）；最后回到**真台账**
    注入一次，证明这套尺子落在真文件上仍然会咬、且现状与基线对齐。
    """
    problems: list[str] = []

    def expect_bad(name: str, text: str, kind: str) -> None:
        got = analyze(text)
        if not got[kind]:
            problems.append("自检失败：%s 没抓到（判据对该形态失明）" % name)

    def expect_clean(name: str, text: str) -> None:
        got = analyze(text)
        hit = [(k, v) for k, v in got.items() if v]
        if hit:
            problems.append("自检失败：%s 被误判 %s" % (name, hit))

    tab = chr(9)
    expect_bad("跨物理行（行尾漏竖线）",
               "| # | 事项 | 状态 |\n|---|---|---|\n| A | 一句话说不完\n继续写完 | ✅ |\n",
               "wrapped")
    expect_bad("多塞一格（表体 3 格、行里 4 格）",
               "| # | 事项 | 状态 |\n|---|---|---|\n| A | 事项 | 顺手补的落点 | ✅ |\n",
               "cells")
    expect_bad("少一格（整行缺列 ⇒ 内容串列）",
               "| # | 事项 | 优先级 | 状态 |\n|---|---|---|---|\n| A | 事项 | ✅ |\n",
               "cells")
    expect_bad("内容竖线没转义（数学 |值| 把一格劈成三格）",
               "| # | 事项 | 状态 |\n|---|---|---|\n| A | 阈值 |值| 没转义 | ✅ |\n",
               "cells")
    expect_bad("格内 TAB 吃字母（§98 轮形态：tools/ → <TAB>ools/）",
               "| # | 事项 | 状态 |\n|---|---|---|\n| A | 落在" + tab + "ools/ 里 | ✅ |\n",
               "ctrl")
    expect_bad("行首 TAB 吃掉开头的 `|`（去掉前导 TAB 才认得出是表格行）",
               "| # | 事项 | 状态 |\n|---|---|---|\n" + tab + "| A | 行首被吃 | ✅ |\n",
               "ctrl")
    expect_bad("BEL(0x07) 吃字母（§132 轮实测形态：`\\act` 被 Python 字面量吃成 <BEL>ct）",
               "| # | 事项 | 状态 |\n|---|---|---|\n| A | 路径 " + chr(7) + "ct 里 | ✅ |\n",
               "ctrl")
    expect_bad("FF(0x0C) 落在**正文行**（判据已放宽到整文件，不在表格里也照样是指纹）",
               "| # | 事项 | 状态 |\n|---|---|---|\n| A | x | ✅ |\n\n"
               "这段正文里有" + chr(12) + "一个换页符。\n",
               "ctrl")
    expect_bad("脱表行（表后隔了空行又来一条竖线行 —— 行本身完全合规，§133 轮台账 N18 的形态）",
               "| # | 事项 | 状态 |\n|---|---|---|\n| A | x | ✅ |\n\n"
               "| B | 掉在表外 | ✅ |\n",
               "detached")
    expect_bad("无主的表头块（这一段竖线行上方没有分隔行 ⇒ 整块渲染成正文）",
               "开头一句正文。\n\n| A | 没有表头 | ✅ |\n| B | 也没有 | ✅ |\n",
               "detached")
    expect_bad("分隔行上方不是竖线行（表头丢了 ⇒ 从分隔行起整块脱表）",
               "一句正文\n|---|---|\n| A | x | ✅ |\n",
               "detached")
    expect_clean("已转义的内容竖线（数学 `|值|` / shell `|| true`）",
                 "| # | 事项 | 状态 |\n|---|---|---|\n| A | 判据 `a\\|\\|b` 与 \\|值\\| 都算一格 | ✅ |\n")
    expect_clean("代码围栏内的 TAB（真实代码缩进 ≠ 被吃掉的字母；唯一的豁免形态）",
                 "| # | 事项 | 状态 |\n|---|---|---|\n| A | 见下 | ✅ |\n```\n" + tab + "indent\n```\n")
    expect_clean("第二张表的表头（上一张表列数不同，且中间无空行）",
                 "| # | 事项 | 优先级 | 状态 |\n|---|---|---|---|\n| A | x | P1 | ✅ |\n"
                 "| # | 事项 | 状态 / 说明 |\n|---|---|---|\n| B | y | ✅ |\n")
    expect_clean("表下正文段落（不是表格行）",
                 "| # | 事项 | 状态 |\n|---|---|---|\n| A | x | ✅ |\n\n"
                 "这段是表格下方的叙述，不以竖线开头，不参与列数判据。\n")
    expect_clean("表格之后的代码围栏（缩进续行不是表格行）",
                 "| # | 事项 | 状态 |\n|---|---|---|\n| A | 见下 | ✅ |\n```\n"
                 "py -3 tools/dev.py test\n  | grep PASS\n```\n")
    expect_clean("围栏里的**日志转写**（逐行以竖线开头、行尾没有收尾竖线 —— §132 轮实测的假阳性）",
                 "| # | 事项 | 状态 |\n|---|---|---|\n| A | 实证见下 | ✅ |\n```\n"
                 "| ! 汇总表已在本实例中打开，直接复用\n| 逐轮模式：循环 2 次 ...\n| 汇总表已保存。\n```\n")

    def wrapped_row(n: int, head: str) -> tuple[int, str, str]:
        return (n, head, "行尾缺收尾竖线（表在此断开）")

    def cells_row(n: int, head: str) -> tuple[int, str, str]:
        return (n, head, "实得 4 格 / 表体 3 格（分隔行 L2）")

    def detached_row(n: int, head: str) -> tuple[int, str, str]:
        return (n, head, "竖线开头但不在任何渲染表内（上方那张表已结束）")

    def hit(**kw: list[tuple[int, str, str]]) -> dict[str, list[tuple[int, str, str]]]:
        found = {"wrapped": [], "cells": [], "ctrl": [], "detached": []}
        found.update(kw)
        return found

    # —— 棘轮 + 例外名册：证明「名册不是纯计数器」，也证明「收紧提示」不是判红 ——
    listed = [wrapped_row(3, "| E1 | 过程记录（落点"), wrapped_row(9, "| T2-1b | 过程记录（落点")]
    probs, notes = violations("records/TODO.md", hit(wrapped=list(listed)))
    if probs:
        problems.append("自检失败：两条**在册**跨行（= 基线）被判红：%s" % probs)
    probs, _ = violations("records/TODO.md",
                          hit(wrapped=[wrapped_row(3, "| E1 | 在册"),
                                       wrapped_row(9, "| XZ-新 | 换了个人")]))
    if not any("例外名册" in p for p in probs):
        problems.append("自检失败：跨行总数没超基线、但**换了新的行** ⇒ 名册没认出来（形同虚设）")
    probs, _ = violations("records/TODO.md", hit(wrapped=list(listed) + [wrapped_row(15, "| Q9 | 第三条")]))
    if not (probs and any("棘轮上限" in p for p in probs) and any("例外名册" in p for p in probs)):
        problems.append("自检失败：第三条跨行既超基线又不在册，判红项不完整：%s" % probs)
    probs, _ = violations("docs/AGENTS.md", hit(cells=[cells_row(7, "| 铁律 | 说了")]))
    if not probs:
        problems.append("自检失败：非台账文件（基线全 0）出现一条列数不符却没判红")
    probs, notes = violations("records/TODO.md", hit())
    if probs:
        problems.append("自检失败：零缺陷被判红：%s" % probs)
    if not any("收紧" in n for n in notes):
        problems.append("自检失败：实测低于基线没给出「可收紧」提示（棘轮只降不升的左半边丢失）")

    # —— frozen 分档：归档件走棘轮、**不走**名册；但绝不是免检 ——
    probs, _ = violations("records/archive/x.md", hit(wrapped=[wrapped_row(3, "| ZZ | 史料原貌")]))
    if any("例外名册" in p for p in probs):
        problems.append("自检失败：归档件也被要求例外名册 ⇒ FROZEN 分档没生效（会逼着人回改史料）")
    probs, _ = violations("records/archive/x.md", hit(cells=[cells_row(3, "| ZZ | 多一格")]))
    if not probs:
        problems.append("自检失败：归档件基线 0、实测一条列数不符却不判红 ⇒ frozen 被当成了免检")
    probs, _ = violations("records/TODO.md", hit(wrapped=[wrapped_row(3, "| ZZ | 活文档跨行")]))
    if not any("例外名册" in p for p in probs):
        problems.append("自检失败：活文档的跨行没走名册判据 ⇒ 分档的另一半丢了")

    # —— 判据④（脱表行）：活文档默认 0 ⇒ 一条就红；归档件按实测封顶（N8 不回改史料）——
    probs, _ = violations("docs/AGENTS.md", hit(detached=[detached_row(7, "| ZZ | 掉在表外")]))
    if not any("脱表行" in p for p in probs):
        problems.append("自检失败：活文档出现一条脱表行却没判红（判据④形同虚设）")
    probs, _ = violations("records/reports/项目全面评审报告_20261019.md",
                          hit(detached=[detached_row(249 + k, "| ZZ | 史料原貌") for k in range(9)]))
    if probs:
        problems.append("自检失败：归档件的脱表行**在基线内**（9/9）却被判红：%s" % probs)
    probs, _ = violations("records/reports/项目全面评审报告_20261019.md",
                          hit(detached=[detached_row(249 + k, "| ZZ | 史料原貌") for k in range(10)]))
    if not any("棘轮上限" in p for p in probs):
        problems.append("自检失败：归档件的脱表行**超出基线**（10 > 9）却没判红 ⇒ 归档被当成了免检")

    # —— 动态面本身：份数下限 + 关键文件在场 + 排除名单真的生效 ——
    files, ferr = discover()
    if ferr:
        problems.append("自检失败：%s ⇒ 面判据与真文件两组本组未验证" % ferr)
    else:
        if len(files) < FACE_FLOOR:
            problems.append("自检失败：动态面只有 %d 份（下限 %d）⇒ 发现逻辑退化"
                            % (len(files), FACE_FLOOR))
        absent = [m for m in MUST_BE_IN_FACE if m not in files]
        if absent:
            problems.append("自检失败：关键文件不在动态面内：%s" % absent)
        leaked = [x for x in files if x.startswith(OUT_OF_FACE)]
        if leaked:
            problems.append("自检失败：OUT_OF_FACE 没起作用，面外前缀仍被扫进来：%s" % leaked[:3])
        if not any(is_frozen(x) for x in files):
            problems.append("自检失败：动态面里一份归档件都没有 ⇒ FROZEN 前缀已过期（分档空转）")

    # —— 回到真文件：现状必须干净；往真台账注入一条跨行必须被咬 ——
    real = {}
    for rel in files:
        text = _lib.read_text(rel, required=False)
        if not text:
            continue
        real[rel] = text
        probs, _ = violations(rel, analyze(text))
        if probs:
            problems.append("自检失败：%s 现状在判据下就不干净 ⇒ 基线没对齐：%s" % (rel, probs))
    todo = real.get("records/TODO.md", "")
    lines = todo.split("\n")
    at = next((i for i, x in enumerate(lines) if is_separator(x)), None)
    if at is None:
        problems.append("自检失败：真台账里找不到分隔行 ⇒ 注入用例没跑成（本条未验证）")
    else:
        inj = "\n".join(lines[:at + 2] + ["| ZZ-注入 | 这条跨了物理行"] + lines[at + 2:])
        probs, _ = violations("records/TODO.md", analyze(inj))
        if not (probs and any("例外名册" in p for p in probs)):
            problems.append("自检失败：往真台账第一张表里注入一条跨行，判据没咬：%s" % probs)
        # 判据④在真文件上的判别力：往第一张表**下方**（隔一个空行）塞一条竖线行 ⇒ 必须被咬
        blank = next((j for j in range(at + 2, len(lines)) if not lines[j].strip()), None)
        if blank is None:
            problems.append("自检失败：真台账第一张表后找不到空行 ⇒ 判据④注入用例没跑成（本条未验证）")
        else:
            inj2 = "\n".join(lines[:blank + 1] + ["| ZZ-脱表 | 这条掉在表外"] + lines[blank + 1:])
            probs, _ = violations("records/TODO.md", analyze(inj2))
            if not (probs and any("脱表行" in p for p in probs)):
                problems.append("自检失败：往真台账第一张表下方注入一条脱表行，判据没咬：%s" % probs)

    for p in problems:
        print("  FAIL  " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：11 项缺陷形态全部判红（跨行 / 多格 / 缺格 / 未转义竖线 / 格内 TAB / "
          "行首 TAB / BEL 0x07 / 正文 FF 0x0C / 脱表行三种：表后空行 · 无主表头块 · 分隔行丢了表头）‖ "
          "6 类合法形态全部放行（转义竖线 / 第二张表表头 / 表下正文 / 表后代码围栏 / "
          "围栏内的 TAB 缩进 / **围栏里的日志转写**）‖ "
          "棘轮与名册 6 组构造用例各自成立（在册放行 / 换人判红 / 超基线判红 / 基线 0 咬 / "
          "零缺陷不咬 / 低于基线出收紧提示）‖ "
          "frozen 分档 3 组（归档走棘轮不逼改史料 / 归档不是免检 / 活文档仍强制名册）‖ "
          "判据④棘轮 3 组（活文档一条就红 / 归档基线内放行 / 归档超基线判红）‖ "
          "动态面 5 组（份数下限 / 关键文件在场 / 排除名单生效 / 归档前缀不空转 / "
          "git 不可用则本组响亮失败）‖ "
          "真扫描面 %d 份现状与基线对齐 + 往真台账注入跨行/脱表行各自被咬 ✓" % len(files))
    print("----- 结果：PASS -----")
    return 0


def main(argv: list[str]) -> int:
    """入口：默认按棘轮判红；``--selftest`` 走判别力自检；``--report`` 额外打实测 ⇄ 基线对照。

    退出码：`0` 全绿 ‖ `1` 有判红 ‖ **`2` 扫描面无从确定**（git 不可用 ⇒ 判定根本没发生，
    按铁律②必须显式跳过，**不许**报成「零缺陷通过」）。
    """
    if "--selftest" in argv:
        return _selftest()
    files, err = discover()
    if err:
        _lib.skip(err)
        print("----- 结果：0 PASS / 0 FAIL / 1 SKIP（扫描面未确定，未做任何结构判定）-----")
        return 2
    if len(files) < FACE_FLOOR:
        _lib.bad("扫描面份数跌破防恒真下限", "%d < %d ⇒ 发现逻辑退化；面塌掉之后的「零发现」不是通过"
                 % (len(files), FACE_FLOOR))
    absent = [m for m in MUST_BE_IN_FACE if m not in files]
    if absent:
        _lib.bad("关键文件不在动态面内", " ".join(absent)
                 + " ⇒ 发现逻辑已经看不见台账本身，后面所有结论都无从采信")
    measured = [(rel, check_file(rel)) for rel in files]
    p, f, s = _lib.counts()
    print("----- 结果：%d PASS / %d FAIL / %d SKIP（扫描面 %d 份，其中归档 %d 份）-----"
          % (p, f, s, len(files), sum(1 for x in files if is_frozen(x))))
    if "--report" in argv:
        print("实测 ⇄ 基线（只列**非零**的文件；下一轮决定「基线能不能往下压」就看这张表）：")
        shown = 0
        for rel, found in measured:
            limit = dict(_DEFAULT_LIMIT)
            limit.update(BASELINE.get(rel, {}))
            if not any(found[k] for k in ("wrapped", "cells", "ctrl", "detached")) and \
                    not any(limit[k] for k in limit):
                continue
            shown += 1
            print("  %-56s ［%s］跨行 %d/%d ‖ 列数 %d/%d ‖ 控制字符 %d/%d ‖ 脱表 %d/%d"
                  % (rel, "归档" if is_frozen(rel) else "活",
                     len(found["wrapped"]), limit["wrapped"],
                     len(found["cells"]), limit["cells"],
                     len(found["ctrl"]), limit["ctrl"],
                     len(found["detached"]), limit["detached"]))
        print("  （其余 %d 份：实测 0 条且基线 0 ⇒ 未列出）" % (len(measured) - shown))
    return _lib.rc()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
