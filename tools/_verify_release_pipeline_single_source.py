# -*- coding: utf-8 -*-
"""发版流水线**唯一权威表**守卫（2026-10-28，§128 轮 · 台账 N6）。

为什么需要它
------------
流水线的命令表**只应有一处权威** = `release/README.md` 的「发版流水线」表。
但 `docs/项目总览.md` §五 与 `docs/维护者指南.md` §5.2 各抄了一份"九步速查行"
⇒ **三个维护点，必然漂**（§126 轮实跑第 ⑦ 步时撞上的就是这件事：两份速查行还把
安装器排在打包**之后**，而 ⑦ 的四件套白名单含安装器，`tools/release.py` 前置校验
查不到安装器即**直接中止** ⇒ 照抄速查行必然卡死在第 ⑦ 步，且卡在最后一步才暴露）。

本轮把两份速查行收敛成"只留指向 + 一句次序坑警告"（见台账 N6 已闭合项），
本守卫负责**防它长回来**——因为"三处漂"这种事故靠人记忆守不住，只有守卫能。

判据（四条，全部**数据级**：先把文本解析成结构，再比较结构 ⇒ 不做整句字面断言，合 ADR-6）
----------------------------------------------------------------------------------------
① **权威表自证**：从 `release/README.md` 的流水线小节解析出**恰好** ①–⑨ 九行
   （行序 = 权威次序，集合必须覆盖九步、无重复、无多余）。
   ⚠ 这是**fail-closed 锚**：权威表被删行/被改坏时，②③ 的"零命中"会退化成假绿 ⇒
   解析不出九行本身就判红。将来真要加第 ⑩ 步，改本文件的 `AUTHORITY_STEPS`
   常量（并同步两份速查文档的措辞），**而不是让守卫闭嘴**。
② **速查文档不复述九步**：两种形态都拦 ——
   ②a 任一「箭头连接的圈号序列」覆盖 **≥ 5 个**不同圈号 ⇒ 判红；
   ②b **流水线相关的段落**（含「流水线」/「九步」字样）里出现 **≥ 5 个**不同圈号
       ⇒ 判红 —— 这条与箭头**无关**，堵"把 `→` 换成 `、`/换行就绕开 ②a"的走法。
   阈值取 5 的理由：次序坑警告**合法地**要点名 ⑥⑨⑦⑧ 四步（少了任何一步都说不清），
   而"复述整条流水线"至少 5 步 —— 于是既放得下警告、又咬得住复述。
   ⚠ ②b 需要"流水线相关"这个限定：本仓两份文档各有与流水线**无关**的 ①②③④⑤ 编号段
     （如 §结构清理要点），不加限定会误伤 —— 误伤的守卫等于没人用的守卫。
③ **凡写出次序就必须与权威表一致**：速查文档里**任何**箭头连接的圈号序列都必须是
   权威次序的**子序列** ⇒ 「⑦ 排在 ⑨ 之前」这类漂**一次就红**（本轮病灶正是这一类）。
   与 ② 合起来才封死："抄一遍"被 ② 拦住，"抄半遍/抄错遍"被 ③ 拦住。
④ **必须指向权威表**：存在一个段落同时含 `release/README.md` 与「为准」
   ⇒ 堵"把整节删掉冒充不复述"（删了就没有指向 ⇒ 判红），也堵"指向漂丢"。

被扫文档刻意**只**这两份（`_QUICKREF_DOCS`）：其余 .md 里的 ①②③ 是各自无关的编号
（实测全仓有 40 处箭头序列，含开发日志的历史记录）⇒ 扩面会误伤，不是本守卫的职责。

判别力自检（``--selftest``，全部内存注入、不改磁盘）：八类注入必须判红（复述九步 / 无箭头形态的复述 /
次序漂 / 指向没了 / 整节被删 / 权威表少一行 / 权威表小节标题漂 / 权威表自身改序而速查行
未跟），一类合成干净输入必须不误伤，再加两条**判据自身**的锚：序列提取器对"复述"确实会咬
（提取器失效 = ②③ 假绿）、本仓真值必须判绿（防路径漂 ⇒ 恒红）。
手跑：``py -3 tools/_verify_release_pipeline_single_source.py --selftest``
"""
from __future__ import annotations

# 控制台编码兜底（仓库惯例）：中文 Windows 控制台默认 cp936，打印 ⇒/① 这类字符会
# UnicodeEncodeError ⇒ 守卫"崩"与"判红"不可分。只把"无法编码"降级为替换符。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

import _lib  # noqa: E402 — sys.path[0] 即 tools/（§128 轮 N5：文件读取单源）

_read = _lib.read_rel

# 唯一权威表（仓库相对路径，正斜杠）
AUTHORITY_REL = "release/README.md"
# 权威小节起点 / 终点（终点 = 该小节后的下一个二级标题，解析不到则取到文件尾）
SECTION_START = "## 发版流水线"
# 流水线表里「步骤号」列的形态：``| ① | …``（只认行首那一列，正文里的圈号不算）
RE_STEP_ROW = re.compile(r"^\|\s*([①②③④⑤⑥⑦⑧⑨])\s*\|", re.M)

# 两份速查文档（= 曾经的三维护点里除权威表外的两处）
QUICKREF_DOCS = ("docs/ARCHITECTURE.md", "docs/OPERATIONS.md")   # 【§502】重构后接替的两份

# 权威表**应当**解析出的九步（顺序无关，只看集合；顺序由表本身决定）
AUTHORITY_STEPS = "①②③④⑤⑥⑦⑧⑨"

# 判据② 的阈值：覆盖 ≥ 该数量的**不同**圈号 ⇒ 认定为"复述流水线"
RELIST_DISTINCT_MIN = 5

# 判据②b 的段落限定词：只有"流水线相关"的段落才允许用**无箭头**形态判复述
PIPELINE_HINTS = ("流水线", "九步")

CIRCLED = "①②③④⑤⑥⑦⑧⑨"
RE_CIRCLED = re.compile("[" + CIRCLED + "]")


def authority_section(text: str) -> str:
    """切出「## 发版流水线」小节（到下一个二级标题为止）。"""
    i = text.find(SECTION_START)
    if i < 0:
        return ""
    j = text.find("\n## ", i + len(SECTION_START))
    return text[i:j if j >= 0 else len(text)]


def authority_order(text: str) -> list[str]:
    """从权威表解析**行序**（文档顺序，不去重 ⇒ 「⑨ 插在 ⑦ 前」这类事实靠位置体现）。"""
    return RE_STEP_ROW.findall(authority_section(text))


def split_blocks(text: str) -> list[str]:
    """按空行切块：markdown 软换行会把一条九步序列拆成三四行 ⇒ 必须按块提取。"""
    return [b for b in text.split("\n\n") if b.strip()]


def arrow_runs(block: str) -> list[list[str]]:
    """块内「箭头连接的圈号序列」。

    相连两个圈号算同一条序列的**充要条件**：它们之间的文本含 `→` 且不含 `。`
    （`。` = 句子已断，后面另起话题，不能被硬接成一条流水线）。
    """
    hits = [(m.start(), m.group(0)) for m in RE_CIRCLED.finditer(block)]
    runs: list[list[str]] = []
    cur: list[str] = []
    for idx, (_pos, num) in enumerate(hits):
        if not cur:
            cur = [num]
            continue
        gap = block[hits[idx - 1][0] + 1:_pos]
        if "→" in gap and "。" not in gap:
            cur.append(num)
        else:
            if len(cur) >= 2:
                runs.append(cur)
            cur = [num]
    if len(cur) >= 2:
        runs.append(cur)
    return runs


def is_subsequence(run: list[str], order: list[str]) -> bool:
    """`run` 是否是 `order` 的子序列（保持相对顺序，允许跳步）。"""
    it = iter(order)
    return all(x in it for x in run)


def check_text(authority_text: str, docs: dict[str, str]) -> list[str]:
    """四条判据的**纯函数**入口（自检可直接喂合成输入，不碰磁盘）。"""
    problems: list[str] = []

    # ① 权威表自证（fail-closed：解析不出九行 ⇒ 后面全是空转，必须判红）
    order = authority_order(authority_text)
    if not order:
        problems.append("判据失效：%s 的「%s」小节解析出 0 行步骤 ⇒ ②③ 的零命中是假绿"
                        % (AUTHORITY_REL, SECTION_START))
        return problems
    if sorted(set(order)) != sorted(set(AUTHORITY_STEPS)):
        problems.append("权威表 %s 解析出的步骤号不是 ①–⑨ 九步：实得 %s（共 %d 行）"
                        " ⇒ 加/删步骤须显式改本守卫的 AUTHORITY_STEPS，不能让守卫闭嘴"
                        % (AUTHORITY_REL, "".join(order), len(order)))
    for rel, text in docs.items():
        if not text.strip():
            problems.append("速查文档读不到或为空：%s ⇒ 无法判定（不是通过）" % rel)
            continue
        # ②③ 逐块
        for blk in split_blocks(text):
            for run in arrow_runs(blk):
                distinct = set(run)
                if len(distinct) >= RELIST_DISTINCT_MIN:
                    problems.append("%s 复述了流水线（一条序列含 %d 个不同步骤号：%s）"
                                    " ⇒ 速查行只准指向 %s，命令与次序以它为准"
                                    % (rel, len(distinct), " ".join(run), AUTHORITY_REL))
                if order and not is_subsequence(run, order):
                    problems.append("%s 的次序与权威表不一致：%s 不是权威次序 %s 的子序列"
                                    " ⇒ 照抄会漏做/卡步（本轮病灶：安装器被排在打包之后）"
                                    % (rel, " → ".join(run), "".join(order)))
            # ②b 流水线相关段落里出现 ≥5 个**不同**圈号 ⇒ 就算没有箭头也算复述
            if any(h in blk for h in PIPELINE_HINTS):
                nums = set(RE_CIRCLED.findall(blk))
                if len(nums) >= RELIST_DISTINCT_MIN:
                    problems.append("%s 的流水线段落列了 %d 个不同步骤号（%s）"
                                    " 但没连成箭头序列 ⇒ 这是把 `→` 换掉的复述形态，"
                                    "同样只准指向 %s" % (rel, len(nums), "".join(sorted(nums)),
                                                         AUTHORITY_REL))
        # ④ 指向权威表（块级：markdown 软换行会把两半拆到相邻两行）
        if not any(AUTHORITY_REL in b and "为准" in b for b in split_blocks(text)):
            problems.append("%s 没有「以 %s 为准」的指向 ⇒ 要么指向漂丢，"
                            "要么整节被删（删掉不算修好）" % (rel, AUTHORITY_REL))
    return problems


def check(root: str) -> list[str]:
    authority = _read(root, AUTHORITY_REL)
    docs = {rel: _read(root, rel) for rel in QUICKREF_DOCS}
    return check_text(authority, docs)


# --------------------------------------------------------------------------- #
# 自检用的合成输入（刻意把"复述"写得**就是从权威表抄的**，保证咬的是判据不是措辞）
# --------------------------------------------------------------------------- #
_SYN_ROWS = ["| ① | 全量回归 | x | y | z |", "| ② | 构建 | x | y | z |",
             "| ③ | PYZ 门禁 | x | y | z |", "| ④ | 启动冒烟 | x | y | z |",
             "| ⑤ | DPI 清单 | x | y | z |", "| ⑥ | 交付清洁 | x | y | z |",
             "| ⑨ | 构建安装器 | x | y | z |", "| ⑦ | 打包 zip | x | y | z |",
             "| ⑧ | UAT 手跑 | x | y | z |"]


def _syn_authority(rows: list[str]) -> str:
    return "%s\n\n%s\n\n## 下一节\n" % (SECTION_START, "\n".join(rows))


_SYN_CLEAN = """### 流水线

权威命令表在 `release/README.md`（命令、判据、次序都以它为准）。本文不再复述九步。

> ⚠ 次序坑：⑨ 构建安装器必须早于 ⑦ 打包 ⇒ 次序 …⑥ → ⑨ → ⑦ → ⑧。
"""

_SYN_RELIST = """### 流水线

**九步**：① 全量回归 → ② 构建 → ③ PYZ 门禁 → ④ 启动冒烟 → ⑤ DPI 清单 →
⑥ 交付清洁 → ⑨ 构建安装器 → ⑦ 打包 zip → ⑧ UAT 手跑。
权威表：`release/README.md` 为准。
"""

_SYN_DRIFT = """### 流水线

速查：⑤ DPI 清单 → ⑥ 交付清洁 → ⑦ 打包 → ⑧ UAT → ⑨ 构建安装器。
命令以 `release/README.md` 为准。
"""

_SYN_RELIST_NOARROW = """### 发版流水线速查

九步：① 全量回归、② 构建、③ PYZ 门禁、④ 启动冒烟、⑤ DPI 清单、⑥ 交付清洁、
⑦ 打包 zip、⑧ UAT 手跑、⑨ 构建安装器。
命令与次序以 `release/README.md` 为准。
"""

_SYN_NO_POINTER = """### 流水线

> ⚠ 次序坑：⑨ 构建安装器必须早于 ⑦ 打包 ⇒ 次序 …⑥ → ⑨ → ⑦ → ⑧。
"""

_SYN_SECTION_DELETED = """### 其他

本文只讲版本号，`version.py` 是唯一版本源。
"""


def _selftest(root: str, real_problems: list[str]) -> tuple[int, int, list[str]]:
    """十二类探针 ⇒ 返回 (通过项数, 总项数, 自检本身发现的问题)。"""
    problems: list[str] = []
    authority_ok = _read(root, AUTHORITY_REL)
    docs_ok = {rel: _read(root, rel) for rel in QUICKREF_DOCS}
    hit = 0
    total = 0

    def expect_red(label: str, authority: str, docs: dict[str, str]) -> None:
        nonlocal hit, total
        total += 1
        try:
            got = check_text(authority, docs)
        except Exception as exc:  # noqa: BLE001 — 探针崩了不等于判红，必须如实报
            problems.append("自检失败：探针「%s」异常 %r" % (label, exc))
            return
        if got:
            hit += 1
        else:
            problems.append("自检失败：探针「%s」未判红（判据恒绿）" % label)

    def expect_green(label: str, authority: str, docs: dict[str, str]) -> None:
        nonlocal hit, total
        total += 1
        try:
            got = check_text(authority, docs)
        except Exception as exc:  # noqa: BLE001
            problems.append("自检失败：探针「%s」异常 %r" % (label, exc))
            return
        if got:
            problems.append("自检失败：探针「%s」误报：%s" % (label, got[0]))
        else:
            hit += 1

    # 反向：合成"干净速查文档"不得误伤（否则本守卫一上线就恒红）
    expect_green("合成干净速查（含合法的 ⑥→⑨→⑦→⑧ 警告）",
                 _syn_authority(_SYN_ROWS), {"docs/合成.md": _SYN_CLEAN})
    # ②a 复述整条九步（带箭头）
    expect_red("速查行复述九步", _syn_authority(_SYN_ROWS), {"docs/合成.md": _SYN_RELIST})
    # ②b 复述但不带箭头（把 `→` 换成 `、`）—— 必须照样咬住
    expect_red("流水线段落复述九步但没连箭头（绕 ②a 的走法）",
               _syn_authority(_SYN_ROWS), {"docs/合成.md": _SYN_RELIST_NOARROW})
    # ③ 次序漂（把安装器排到最后 —— 本轮实测病灶的形态）
    expect_red("次序与权威表不一致（⑨ 被排到 ⑧ 之后）",
               _syn_authority(_SYN_ROWS), {"docs/合成.md": _SYN_DRIFT})
    # ④ 指向被删
    expect_red("「以权威表为准」的指向没了",
               _syn_authority(_SYN_ROWS), {"docs/合成.md": _SYN_NO_POINTER})
    # ④ 反向：整节被删（"删掉冒充修好"不得算通过）
    expect_red("整节被删（冒充不复述）",
               _syn_authority(_SYN_ROWS), {"docs/合成.md": _SYN_SECTION_DELETED})
    # ① 权威表少一行（少 ⑨ ⇒ 解析不出九步，后面判据空转必须判红）
    expect_red("权威表被删掉 ⑨ 那一行", _syn_authority(_SYN_ROWS[:6] + _SYN_ROWS[7:]),
               {"docs/合成.md": _SYN_CLEAN})
    # ① 权威表小节整体不见了
    expect_red("权威表小节标题被改（解析出 0 行）", "## 别的标题\n\nnothing\n",
               {"docs/合成.md": _SYN_CLEAN})
    # 权威表行序被改（⑦/⑨ 互换）⇒ 文档里那条合法警告立刻不再自洽
    swapped = list(_SYN_ROWS)
    swapped[6], swapped[7] = swapped[7], swapped[6]
    expect_red("权威表自身改序（⑦ 提到 ⑨ 前）而速查行未跟着改",
               _syn_authority(swapped), {"docs/合成.md": _SYN_CLEAN})
    # 提取器自身不恒不匹配：复述文本必须真被抽出 ≥5 个不同圈号（抽不到 = ②③ 假绿）
    total += 1
    extracted = [r for b in split_blocks(_SYN_RELIST) for r in arrow_runs(b)]
    if any(len(set(r)) >= RELIST_DISTINCT_MIN for r in extracted):
        hit += 1
    else:
        problems.append("自检失败：序列提取器对「复述九步」文本抽不到 ≥%d 步的序列"
                        " ⇒ 判据②③ 恒不匹配（假绿）" % RELIST_DISTINCT_MIN)
    # 真仓必须判绿（路径/措辞漂了 ⇒ 本绑定恒红，也要在这里暴露）
    total += 1
    if real_problems:
        problems.append("自检失败：本仓真值判红 —— %s" % real_problems[0])
    else:
        hit += 1
    total += 1
    real_order = authority_order(authority_ok)
    if set(real_order) == set(AUTHORITY_STEPS) and len(real_order) == len(AUTHORITY_STEPS):
        hit += 1
    else:
        problems.append("自检失败：本仓权威表解析出的不是 ①–⑨ 九步：%s" % "".join(real_order))
    if not all(docs_ok.values()):
        problems.append("自检失败：本仓速查文档有读不到的：%s"
                        % [k for k, v in docs_ok.items() if not v])
    return hit, total, problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="发版流水线唯一权威表守卫（台账 N6）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_release_pipeline_single_source =====")
    authority = _read(root, AUTHORITY_REL)
    order = authority_order(authority)
    print("  权威表 %s：%d 行步骤 ⇒ 次序 %s"
          % (AUTHORITY_REL, len(order), "".join(order) or "（解析失败）"))
    for rel in QUICKREF_DOCS:
        text = _read(root, rel)
        n_run = sum(len(arrow_runs(b)) for b in split_blocks(text))
        print("  速查文档 %s：%d 行 · 箭头序列 %d 条" % (rel, len(text.splitlines()), n_run))

    problems = check(root)
    if args.selftest:
        hit, total, self_problems = _selftest(root, problems)
        problems = problems + self_problems
        print("  判别力自检：%d/%d 项通过（8 类注入须判红 + 1 类合成干净输入须不误伤"
              " + 提取器会咬 + 本仓真值须判绿）" % (hit, total))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（权威表九行可解析 · 两份速查文档不复述九步 · "
          "凡写次序皆与权威表一致 · 指向在位）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
