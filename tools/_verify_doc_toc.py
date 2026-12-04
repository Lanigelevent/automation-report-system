"""文档「目录 ⇄ 标题」双向对账守卫（Wave 3 · W3-3 第①半）。

为什么需要它（不是"断链守卫已经判了锚点"就算完了）
--------------------------------------------------
`tools/_verify_doc_links.py` 判的是**单向**：目录里写了某个锚点而那个标题不存在 ⇒ 判红。
**反方向没人管**：文档新加一个二级标题、目录没跟着加 ⇒ 全仓没有任何一把尺子会响。
首页 [README.md](../README.md) 的目录正是最要读的那一眼（两类读者靠它选路），而 §201/§202 两轮重写
里我都手工数过条目 —— 「靠人记得数」正是本仓头号禁忌。

判据（四条 + 防恒真）
--------------------
  T1 **少列**：带目录的文件里，每个二级标题**必须**被目录条目指向（按"这个标题的任一带法"判，
      不是按每种归一形态各判一遍 —— 首跑就是这么造出五条假红的）⇒ 少一条判红。
      这也是 §201「首页抹掉可演练形态」的同型病：结构变了，导航没跟着变。
  T2 **死锚**：目录条目指向的锚在该文件里找不到对应标题 ⇒ 判红。标题归一与代码区剥离
      **复用 `_verify_doc_links.heading_keys` 那一套键**，不抄第二套 slug 规则（抄第二套 = 陷阱 A32）。
  T3 **重复**：目录列表里同一锚出现两次 ⇒ 判红。⚠ 只认「连续那条列表」：README 的目录小节里还跟着
      一段「按角色选读」，它**故意**重复引用同一批锚点 ⇒ 按整节算会把正常写法判成缺陷（判据不许把
      正常操作判红）。
  T5 **门面必须在面内**：`REQUIRED_TOC`（= 仓根 README）必须被识别出目录小节 ⇒ 否则判红。
      它区分两种完全不同的情形：「识别失效」与「这份文档真的没有目录」——混成一句话就会把前者读成后者。
  下限 **防恒真**：被识别出目录的文件数 `< MIN_TOC_FILES` ⇒ 判红（0 份绝不当通过）。

覆盖面**按结构识别，不按标题措辞**（本轮实测换来的两条）
--------------------------------------------------------
* 「目录」在中文里同时指 table of contents 与 directory —— `AGENTS.md` 的 `## 目录` 列的是**仓库目录树**，
  早版按标题词白名单识别就把它当成目录、判了一条 T4 假红。⇒ 白名单整条删掉，改成
  「某小节里有连续 ≥3 行 `- [文字](#锚)`（或有序列表 / 带强调标记的同形）」才算目录。
* 只认 `- [x](#y)` 会漏掉有序列表与 `- **[x](#y)** 说明` ⇒ 覆盖面由结构决定，不由措辞决定
  （§195 那条「用关键词猜历史段 ⇒ 扫描面 29⇒18」的同型教训）。

三面一起打印（别只给分子）
--------------------------
* **扫描面** = 入库 `.md`（`git ls-files` 列全部再按后缀筛 —— pathspec 的 `*` 是否跨 `/` 不稳定，
  首跑被它坑到只扫到 73 份）减去产物根 `dl.ARTIFACT_ROOTS`；
* **实扫面** = 其中被识别出目录小节的文件（**点名打印名单**，不让人猜覆盖面）；
* **排除面** = 只报数。

用法与退出码
------------
    py -3 -X utf8 tools/_verify_doc_toc.py            # 对账（CI 阻断步）
    py -3 -X utf8 tools/_verify_doc_toc.py --selftest # 判别力自检（临时目录造文档，不碰真仓）

退出码：`0` 一致 / `1` 有不一致或防恒真触发 / `2` 拿不到 `git ls-files` 清单（fail-closed）。
"""
from __future__ import annotations

try:  # 控制台编码兜底：中文 Windows 默认 cp936，打印 ⇒/✗ 会 UnicodeEncodeError ⇒ 崩与判红不可分
    import sys as _sys_c

    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:
    pass

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent
ROOT = _TOOLS.parent
sys.path.insert(0, str(_TOOLS))

import _verify_doc_links as dl  # 标题归一与代码区剥离：复用同一实现，两处规则不会漂

#: 目录列表项的**形状**：行首项目符号或序号（可带强调标记）+ 方括号链接。
LIST_ITEM_RE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s*(?:[*_]{1,2})?\[")
MIN_ITEMS = 3           # 少于三条不认为是目录（两行"另见"式链接列表很常见，不该被当成目录管）
MIN_TOC_FILES = 1       # 本轮实测：全库只有仓根 README 一份带目录 ⇒ 下限的意义是"识别失效必响"
REQUIRED_TOC = ("README.md",)


def _tracked_md(root: str) -> list[str]:
    """入库 `.md` 清单；拿不到 ⇒ 调用方判 rc=2，不静默当「没有文档」。

    ⚠ 不用 `git ls-files '*.md'`：pathspec 里 `*` 是否跨 `/` 取决于 git 版本与 magic 前缀，
    首跑就是被这个口径坑到只扫到顶层 73 份（全库 290 份）⇒ **列全部再按后缀筛**。
    """
    p = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", check=False)
    if p.returncode != 0:
        return []
    return sorted(n.replace("\\", "/") for n in p.stdout.split("\0") if n.endswith(".md"))


def _norm_forms(raw: str) -> set[str]:
    """一个标题/锚点的**全部可比带法**（三种归一形态，与 `_verify_doc_links` 同口径）。"""
    low = raw.strip().strip("#").strip().lower()
    return {low,
            dl.re.sub(r"[^\w\s-]", "", low).strip().replace(" ", "-"),
            dl.re.sub(r"[\s\-_`*]", "", low)}


def _anchors_in_list(seg_lines: list[str], base_line: int) -> list[tuple[int, str]]:
    """取「连续那条目录列表」里的同文件锚点 `[(行号, 锚)]`；遇到第一条非列表行就停。

    只看**连续列表**而不是整节：README 的目录小节后面跟着「按角色选读」散文，它故意重复引用同一批锚点。
    """
    out: list[tuple[int, str]] = []
    for offset, line in enumerate(seg_lines):
        if not LIST_ITEM_RE.match(line):
            if out and line.strip():
                break                       # 列表已结束（下面是正文）⇒ 停，别把散文里的链接算进来
            continue
        m = dl.MD_LINK_RE.search(line)
        if not m:
            continue
        t = (m.group(1) or m.group(2) or "").strip()
        if t.startswith("#") and len(t) > 1:
            out.append((base_line + offset + 1, t[1:]))
    return out if len(out) >= MIN_ITEMS else []


def _headings(lines: list[str]) -> list[tuple[int, str]]:
    """二级标题 `[(行号, 原文)]`（行号 0 起，与 `lines` 对齐）。"""
    out: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            out.append((i, m.group(1).strip().strip("#").strip()))
    return out


def analyze(root: str, files: list[str]) -> tuple[list[str], dict]:
    """**唯一**判定实现：真仓与 `--selftest` 的合成小仓都走这里（两条路共用一套规则才不"自检绿、实跑瞎"）。"""
    stats = {"scanned": 0, "with_toc": 0, "excluded": 0, "entries": 0, "toc_files": []}
    problems: list[str] = []
    for rel in files:
        if any(rel.startswith(p) for p in dl.ARTIFACT_ROOTS):
            stats["excluded"] += 1
            continue
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            continue
        stats["scanned"] += 1
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            problems.append("%s: 读不出（%s）⇒ 不计入覆盖面" % (rel, exc))
            continue
        body = dl.strip_md_code(text)[0]        # 剥代码区：围栏里的伪标题/伪链接不参与判定
        lines = body.split("\n")
        heads = _headings(lines)
        sections: list[tuple[int, str, list[tuple[int, str]]]] = []
        for idx, (ln, title) in enumerate(heads):
            end = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines)
            found = _anchors_in_list(lines[ln + 1:end], ln + 1)
            if found:
                sections.append((ln, title, found))
        if not sections:
            continue
        stats["with_toc"] += 1
        stats["toc_files"].append(rel)
        entries = [e for _ln, _t, found in sections for e in found]
        stats["entries"] += len(entries)

        # 可比集合：每个**非目录所属小节**的二级标题 → 它的全部带法
        owner_lines = {ln for ln, _t, _f in sections}
        want: list[tuple[str, set[str]]] = [
            (t, _norm_forms(t)) for ln, t in heads if ln not in owner_lines
        ]
        listed_forms = {a for _l, a in entries}
        for ln, anchor in entries:
            forms = _norm_forms(anchor)
            if not any(forms & keys for _t, keys in want):
                problems.append("%s:%d 目录指向 #%s，但该文件没有对应二级标题（T2 死锚）" % (rel, ln, anchor))
        seen: set[str] = set()
        for ln, anchor in entries:
            if anchor in seen:
                problems.append("%s:%d 目录条目重复指向 #%s（T3）" % (rel, ln, anchor))
            seen.add(anchor)
        for title, keys in want:
            if not any(_norm_forms(a) & keys for a in listed_forms):
                problems.append("%s: 二级标题「%s」没被目录引用 ⇒ 目录少列（T1）" % (rel, title))

    for req in REQUIRED_TOC:
        if req in files and req not in stats["toc_files"]:
            problems.append("%s: 门面文档必须有**可识别**的目录小节（T5）⇒ 没被认出来是「识别失效」，"
                            "不是「它没有目录」——两种情形的修法完全不同，必须分开说" % req)
    return problems, stats


def selftest() -> int:
    """判别力自检：在临时目录里造文档（**不许**往真仓写坏文件再还原）。"""
    rows: list[tuple[str, bool]] = []
    good_doc = ("# T\n\n## 目录\n\n- [甲](#甲)\n- [乙](#乙)\n- [丙](#丙)\n\n"
                "## 甲\n\nx\n\n## 乙\n\ny\n\n## 丙\n\nz\n")
    with tempfile.TemporaryDirectory() as td:
        def write(name: str, content: str) -> None:
            Path(td, name).write_text(content, encoding="utf-8")

        write("good.md", good_doc)
        pr, st = analyze(td, ["good.md"])
        rows.append(("① 目录与标题一致 ⇒ 零发现", not pr))
        rows.append(("② 扫描面/实扫面/条目数确实非零（不是「空对空」绿）",
                     st["scanned"] == 1 and st["with_toc"] == 1 and st["entries"] == 3))

        write("miss.md", good_doc + "\n## 丁\n\n新加的一节，目录没跟着加\n")
        pr, _st = analyze(td, ["miss.md"])
        rows.append(("③ 新加一节没进目录 ⇒ T1 判红（本守卫存在的理由）",
                     any("T1" in p and "丁" in p for p in pr)))

        write("paren.md", "# T\n\n## 目录\n\n- [甲（一）](#甲一)\n- [乙](#乙)\n- [丙](#丙)\n\n"
                          "## 甲（一）\n\nx\n\n## 乙\n\ny\n\n## 丙\n\nz\n")
        pr, _st = analyze(td, ["paren.md"])
        rows.append(("④ 带括号的标题按其锚点写法命中 ⇒ 不误报（首跑就是这里连判五条假红）", not pr))

        write("extra.md", good_doc.replace("- [丙](#丙)", "- [幽灵](#幽灵)"))
        pr, _st = analyze(td, ["extra.md"])
        rows.append(("⑤ 目录指向不存在的标题 ⇒ T2 判红", any("T2" in p for p in pr)))

        write("dup.md", good_doc.replace("- [丙](#丙)", "- [甲啊](#甲)"))
        pr, _st = analyze(td, ["dup.md"])
        rows.append(("⑥ 同锚重复 ⇒ T3 判红", any("T3" in p for p in pr)))

        write("selread.md", good_doc.replace("\n## 甲\n",
                                             "\n**按角色选读**：见 [甲](#甲) 与 [乙](#乙)。\n\n## 甲\n", 1))
        pr, _st = analyze(td, ["selread.md"])
        rows.append(("⑦ 目录小节后面的散文重复引用不判 T3（只认那条连续列表）", not pr))

        write("codey.md", good_doc.replace("## 丙\n\nz", "## 丙\n\n```md\n## 不该被数的伪标题\n```"))
        pr, _st = analyze(td, ["codey.md"])
        rows.append(("⑧ 围栏里的伪标题不算缺列（剥离代码区）", not pr))

        write("sub.md", good_doc.replace("## 丙\n\nz", "## 丙\n\nz\n\n### 丙一\n\nw"))
        pr, _st = analyze(td, ["sub.md"])
        rows.append(("⑨ 三级标题不要求进目录（口径 = 只比二级，免得对手册类文档造噪音）", not pr))

        write("ordered.md", good_doc.replace("- [甲](#甲)\n- [乙](#乙)\n- [丙](#丙)",
                                             "1. [甲](#甲)\n2. [乙](#乙)\n3. [丙](#丙)"))
        pr, st = analyze(td, ["ordered.md"])
        rows.append(("⑩ 有序列表版目录同样被认出（覆盖面按结构，不按措辞）",
                     not pr and st["with_toc"] == 1 and st["entries"] == 3))

        write("bold.md", good_doc.replace("- [甲](#甲)", "- **[甲](#甲)**").replace(
            "- [乙](#乙)", "- **[乙](#乙)**"))
        pr, st = analyze(td, ["bold.md"])
        rows.append(("⑪ 带强调标记的目录项同样被认出（只认裸 `[` 会漏 ⇒ 覆盖面塌半）",
                     st["with_toc"] == 1 and not any("T2" in p for p in pr)))

        write("README.md", good_doc)
        pr, _st = analyze(td, ["README.md"])
        rows.append(("⑫ 门面文档有可识别目录 ⇒ T5 不响", not any("T5" in p for p in pr)))

        write("README.md", "# T\n\n## 甲\n\nx\n\n## 乙\n\ny\n\n## 丙\n\nz\n")
        pr, _st = analyze(td, ["README.md"])
        rows.append(("⑬ 门面文档掉出覆盖面 ⇒ T5 判红（对着空集自嗨是最坏的一种绿）",
                     any("T5" in p for p in pr)))

        write("README.md", "# T\n\n目录在下面这段散文里：见 [甲](#甲)、[乙](#乙)、[丙](#丙)。\n\n"
                           "## 甲\n\nx\n\n## 乙\n\ny\n\n## 丙\n\nz\n")
        pr, _st = analyze(td, ["README.md"])
        rows.append(("⑭ 散文里的链接列表不被当目录 ⇒ T5 仍判红（识别不能被「有没有链接」糊过去）",
                     any("T5" in p for p in pr)))

    ok = sum(1 for _n, p in rows if p)
    for name, passed in rows:
        print("  [%s] %s" % ("OK  " if passed else "FAIL", name))
    print("[SELFTEST] %d/%d 格合预期" % (ok, len(rows)))
    return 0 if ok == len(rows) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="文档目录 ⇄ 二级标题双向对账（W3-3①）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（临时目录造文档，不碰真仓）")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()

    files = _tracked_md(str(ROOT))
    if not files:
        print("FAIL：`git ls-files` 拿不到入库清单 ⇒ 无法判定（fail-closed，不静默放行）")
        return 2
    problems, stats = analyze(str(ROOT), files)
    print("===== _verify_doc_toc =====")
    print("  覆盖面：扫描 %d 份（入库 .md，另排除产物根 %d 份）‖ 实扫（被识别出目录）%d 份 ‖ 目录条目合计 %d 条"
          % (stats["scanned"], stats["excluded"], stats["with_toc"], stats["entries"]))
    print("  实扫名单：%s" % (" ‖ ".join(stats["toc_files"]) or "（空）"))
    if stats["with_toc"] < MIN_TOC_FILES:
        # ⚠ 下限触发时**不提前 return**：T5 等同轮线索必须一起打出来
        #   （首跑就是提前 return 把 T5 咽掉了 —— 一次注入被读成"只触发了下限"，掩盖了真实红因）
        problems.insert(0, "防恒真下限：一份目录都没识别出来（下限 %d）⇒ 扫描面塌了或识别失效，"
                           "绝不读成「文档都没目录」" % MIN_TOC_FILES)
    for p in problems:
        print("  FAIL  %s" % p)
    print("----- 结果：%s -----" % ("PASS（目录与二级标题双向一致）" if not problems
                                   else "%d 条不一致" % len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
