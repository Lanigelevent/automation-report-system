"""文档索引登记完整性守卫（2026-12-03 文档重构后重写）。

为什么需要它
------------
「新增文档请同步登记」这句话没有机器校验时必然失守（2026-10-06 实测：`reports/`
35 份只登记 21 份、`analysis/` 5 份只登记 4 份，**19 份占 48% 未登记**）。
本守卫把「登记」从人的自觉变成可执行判据。

⚠ 2026-12-03 重写（本轮 §502）：旧版判的是**旧 `docs/` 结构**（根 62 份 + release/
reports/ analysis/ archive/ 逐份登记 + 181KB 索引的份数段 / 分节份数）。文档重构后：
  · 说明性文档收敛为 `docs/` 8 份日常（+ INDEX + MIGRATION + THIRD-PARTY），
    **逐份登记**归 [`docs/INDEX.md`](../docs/INDEX.md) §2；
  · 追加型记录整体迁入 `records/`，按**目录级**登记（`records/INDEX.md` §1 +
    `docs/INDEX.md` §8）——**逐份**只对发布说明保留（`records/releases/INDEX.md`）。
⇒ 旧版直接重指路径会判**已冻结的归档快照**（验证对象选错 = 结论错）。故按新结构
重写；旧版的「份数段 / 分节份数 / archive 目录级入口 / D8 机制文档」四套机制在新结构
里**已无对应物**，按「前提消失」显式退役（各自的接替者见下），不保留成恒真通道：
  · 份数对账 → 本文件「§8 份数与磁盘对账」+ `releases/INDEX.md` 头三个硬数字；
  · 分卷连续性 / 跳转表 → `tools/_verify_devlog_volumes.py`（已重指 `records/`）；
  · 目录级入口 → `records/INDEX.md` §1（本文件判它是否覆盖所有顶层条目）。

判据一览（全部**可失败**，`--selftest` 逐条注入验证）
----------------------------------------------------
1. **docs/ 现行面逐份登记**：`docs/` 下每份 `.md`/`.html`（除 `INDEX.md` 自身）必须
   被 `docs/INDEX.md` 里的相对链接指向。
2. **反向断链**：`docs/` 各现行文档里的**相对** `.md`/`.html` 链接必须指向真实存在的
   文件（`records/` 内部历史链接不在本判据范围 —— 那些文件本文件不读，且新结构已按
   目录级豁免，见 `docs/INDEX.md` §8 末的豁免声明）。
3. **records 目录级登记**：`records/` 顶层**每个条目**（含 30 份开发日志分卷）必须出现在
   `records/INDEX.md` §1 表的**首列**（分卷可写区间 `` `x_卷1.md`~`x_卷29.md` ``，
   由本文件展开）；且首列登记的名字必须**在磁盘上真实存在**（反向，堵「登记了却没这份」）。
4. **§8 份数与磁盘对账**：`docs/INDEX.md` §8 是 `records/` 的目录级登记表，也是新结构里
   **唯一**写死的份数（"157 份发布说明 + 120 份 SBOM + 121 份 SHA256SUMS（共 398 份）"
   等）。五个子树的数字逐一与磁盘实数对账，合计与分量必须自洽。
5. **发布说明逐份登记**：`records/releases/` 每份 `发布说明_<版本>[_后缀].md` 必须在
   `records/releases/INDEX.md` 的表行里出现；「看着像发布说明却取不出版本号」的**必须判红**
   （盲区是一笔债，不是一种豁免）。
6. **防恒真闸**：扫描集为空 / 登记集为空 / 发布说明或表行数低于下限 / §8 对账命中的行数
   低于下限 ⇒ 一律判红（"没人被检查"造成的零发现不算通过）。

**不守**：句子是否为真、描述是否准确、登记顺序 —— 那是语义判断，本文件不猜作者意图。

与其它守卫的分工
----------------
* `tools/_verify_doc_links.py`：全仓（git 清单）链接判定，含 `records/` 之外的仓根文档；
  本文件只管 `docs/` 现行面这一层，且**判登记**而不是只判链接。
* `tools/_verify_devlog_volumes.py`：分卷连续性 / 跳转表 / 名册（本文件只判「每卷被登记」）。
* `tools/_verify_doc_meta.py`：数字一致（套件数 / 契约数）。

一个 Windows 路径分隔符坑（写守卫时踩过，记在这里避免重犯）
-----------------------------------------------------------
磁盘扫描拼出来的是反斜杠，markdown 链接解析出来的是 posix 路径；直接比 ⇒ 满屏假红。
所有磁盘路径统一 `rel.replace(os.sep, "/")` 后再比。

用法与退出码
------------
  py -3 tools/_verify_doc_index.py            # 全量判定
  py -3 tools/_verify_doc_index.py --selftest # 连同判别力自检（八类注入）

退出码：0 = 通过；1 = 有未登记 / 断链 / 份数不符；2 = 索引文件本身缺失。
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 控制台默认 cp936，打印 ⇒/✓ 会 UnicodeEncodeError
# ⇒「守卫崩了」与「守卫判红」就分不开了。只把「无法编码」降级为替换符。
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
import shutil
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(PROJECT_ROOT, "docs")
INDEX_REL = "INDEX.md"
INDEX = os.path.join(DOCS, INDEX_REL)

#: `docs/` 现行面的文档扩展名。
DOC_EXTS = (".md", ".html")

#: `records/` 下按目录级登记的部分（§8 的五个子树）。
RECORDS_DIRNAME = "records"

#: 一条 markdown 链接：`](路径.md)` / `](路径.html)`，允许尾随 `#锚点`，忽略外链与绝对路径。
LINK_RE = re.compile(r"\]\(([^)\s]+?\.(?:md|html))(?:#[^)]*)?\)")
EXT_LINK_PREFIX = ("http://", "https://", "mailto:", "file://", "//", "/")

# ---- 发布说明：文件名形态（后缀必须能匹配上，理由见旧版 N10 记录，保留原注释要点）----
#: 严格形态仍必须是 `年.月.日.HHMM`；允许尾随一段**不含点**的主题后缀
#: （`发布说明_2026.10.14.2307_双限差维度.md`）—— 旧版只认严格四段时，该份整份掉出
#: 扫描面（磁盘 101 份、守卫只看见 100 份）而守卫照样 PASS。
_RELEASE_NOTE = re.compile(r"^发布说明_(\d{4}\.\d+\.\d+\.\d+)(?:_[^./]+)?\.md$")
#: 「看着像发布说明、但取不出版本号」的兜底网 ⇒ 必须判红，而不是当它不存在。
_RELEASE_NOTE_ANY = re.compile(r"^发布说明_.*\.md$")

# ---- 下限（防恒真）：数字都是**下限**，不写精确值（文档与记录只会变长） ----
#: `docs/` 现行面份数（除 INDEX 自身）。2026-12-03 重构后实测 9 份。
MIN_DOCS = 8
#: 被索引登记的份数下限。
MIN_REGISTERED = 8
#: `records/` 顶层条目下限（30 份开发日志 + 待办 + 五个子树 ⇒ 实测 38）。
MIN_RECORDS_TOP = 8
#: 发布说明份数下限（实测 157）。
MIN_NOTES = 100
#: `releases/INDEX.md` 表行下限（实测 157）。
MIN_NOTE_ROWS = 100
#: §8 份数对账至少命中的行数（五个子树）。
MIN_SECTION8_ROWS = 5


# --------------------------------------------------------------------------- #
# 读盘与解析（纯函数 + 明确的容错口径）
# --------------------------------------------------------------------------- #
def _posix(rel: str) -> str:
    return rel.replace(os.sep, "/")


def is_external(target: str) -> bool:
    """外链 / 绝对路径 ⇒ 不参与「登记」与「断链」判定。"""
    return not target.strip() or target.strip().startswith(EXT_LINK_PREFIX)


def extract_links(text: str) -> list[str]:
    """抽出一段 markdown 里所有 `.md`/`.html` 链接目标（原文，未解析相对基准）。"""
    return [m.group(1) for m in LINK_RE.finditer(text or "")]


def scan_docs(docs_dir: str = DOCS) -> list[str]:
    """`docs/` **根**的文档清单（非递归，排除索引自身），按名排序。

    为什么只扫根：重构后 `docs/` 根就是日常文档面；其下的记录类已整体迁入 `records/`
    （按目录级登记），再把子目录纳入「逐份登记」只会逼索引退化成堆放处。
    """
    out: list[str] = []
    try:
        names = sorted(os.listdir(docs_dir))
    except OSError:
        return out
    for fn in names:
        if not fn.lower().endswith(DOC_EXTS):
            continue
        if not os.path.isfile(os.path.join(docs_dir, fn)):
            continue
        if fn == INDEX_REL:
            continue
        out.append(fn)
    return out


def registered_docs(index_text: str) -> set[str]:
    """索引里**直接登记**的 `docs/` 内文档（相对 `docs/` 的 posix 路径）。

    只认「解析后仍在 `docs/` 内」的链接：`../records/x.md`、`../README.md` 不算
    「登记 docs/ 里的文档」，否则任何一条外链都能替一份没登记的文档蒙过判据。
    """
    out: set[str] = set()
    for raw in extract_links(index_text):
        if is_external(raw):
            continue
        p = posixpath.normpath(raw.replace("\\", "/"))
        if p.startswith("../") or p.startswith("/"):
            continue
        out.add(p)
    return out


def check_docs(documents: list[str], registered: set[str]) -> list[str]:
    """判据 1：`docs/` 现行面逐份登记。"""
    if not documents:
        return ["`docs/` 现行面扫到 0 份文档 ⇒ 判据没有对象（不得按「全部已登记」放行）"]
    if not registered:
        return ["索引里没解析出任何 `docs/` 内登记链接 ⇒ 判据没有对象"]
    return ["`docs/` 文档未在 `docs/%s` 登记：`%s`" % (INDEX_REL, rel)
            for rel in documents if rel not in registered]


def check_links(docs_dir: str, documents: list[str]) -> list[str]:
    """判据 2：`docs/` 现行文档里的相对链接必须可达（反向断链）。"""
    problems: list[str] = []
    for rel in [INDEX_REL] + list(documents):
        path = os.path.join(docs_dir, rel)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            problems.append("`docs/%s` 读不到 ⇒ 无法判其链接（不得当通过）" % rel)
            continue
        base = posixpath.dirname(rel)
        for raw in extract_links(text):
            if is_external(raw):
                continue
            target = posixpath.normpath(posixpath.join(base, raw.replace("\\", "/")))
            # 链接可能指到 docs/ 之外（仓根 / records / release）⇒ 统一以 docs/ 为基准
            # normpath（`../AGENTS.md` 自然升到仓根，**不要**再手工拼 dirname，否则多升一级）
            abs_path = os.path.normpath(os.path.join(docs_dir, target.replace("/", os.sep)))
            if not os.path.exists(abs_path):
                problems.append("`docs/%s` 的链接断开：`%s`（解析为 `%s`）"
                                % (rel, raw, _posix(target)))
    return problems


def scan_records_top(records_dir: str) -> list[str]:
    """`records/` 顶层条目名（文件带扩展名、目录带 `/`），排除索引自身。"""
    out: list[str] = []
    try:
        names = sorted(os.listdir(records_dir))
    except OSError:
        return out
    for fn in names:
        full = os.path.join(records_dir, fn)
        if fn == "INDEX.md":
            continue
        out.append(fn + "/" if os.path.isdir(full) else fn)
    return out


def _section(text: str, head_re: str) -> str:
    """取某个 `## N.` 小节正文（到下一个 `## ` 为止）；读不到 ⇒ 空串（调用方判红）。"""
    m = re.search(head_re, text)
    if not m:
        return ""
    rest = text[m.end():]
    nxt = re.search(r"(?m)^## ", rest)
    return rest[:nxt.start()] if nxt else rest


def _table_rows(block: str) -> list[list[str]]:
    """把一个 markdown 表格块拆成行（跳过表头分隔行与表头本身）。"""
    rows: list[list[str]] = []
    seen_head = False
    for line in block.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        if re.match(r"^\|[\s:|-]+\|$", s):
            seen_head = True
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not seen_head:      # 第一行是表头
            continue
        rows.append(cells)
    return rows


#: `开发日志_卷1.md`~`开发日志_卷29.md` 这种**区间登记**的展开形态（records/INDEX.md §1 用它）。
_RANGE_RE = re.compile(r"`([^`\s]+?)_卷(\d+)\.md`\s*[~～\-]\s*`[^`]*?_卷(\d+)\.md`")


def registered_records(index_text: str) -> tuple[set[str], list[str]]:
    """`records/INDEX.md` §1 **首列**登记的名字集合 + 区间展开的说明。

    只取首列：第二列是「原路径」（`docs/TODO.md` 之类），拿它当登记集会把所有条目
    都算成"登记了不存在的 docs/ 文件"。
    """
    block = _section(index_text, r"(?m)^## 1\.")
    names: set[str] = set()
    notes: list[str] = []
    for cells in _table_rows(block):
        first = cells[0] if cells else ""
        for tok in re.findall(r"`([^`]+)`", first):
            tok = tok.strip()
            if not tok:
                continue
            head = tok.split("/")[0].strip()
            if not head:
                continue
            if tok.endswith("/"):
                names.add(head + "/")
            else:
                names.add(head)
    for m in _RANGE_RE.finditer(block):
        prefix, lo, hi = m.group(1), int(m.group(2)), int(m.group(3))
        for i in range(lo, hi + 1):
            names.add("%s_卷%d.md" % (prefix, i))
        notes.append("%s 卷 %d~%d 展开为 %d 条" % (prefix, lo, hi, hi - lo + 1))
    return names, notes


def check_records(top: list[str], registered: set[str]) -> list[str]:
    """判据 3：`records/` 顶层条目逐条登记 + 登记的名字必须真实存在（反向）。"""
    problems: list[str] = []
    if not top:
        return ["`records/` 顶层扫到 0 个条目 ⇒ 判据没有对象（不得放行）"]
    if not registered:
        return ["`records/INDEX.md` §1 首列没解析出任何登记项 ⇒ 判据没有对象"]
    for name in top:
        if name not in registered:
            problems.append("`records/%s` 未在 `records/INDEX.md` §1 登记" % name)
    top_set = set(top)
    dir_set = {n for n in top if n.endswith("/")}
    for name in sorted(registered):
        if name in top_set:
            continue
        # 目录可被登记成 `memory/会话日志/`（子路径）⇒ 只看首段
        head = name.split("/")[0] + "/" if "/" in name else name
        if head in dir_set:
            continue
        problems.append("`records/INDEX.md` §1 登记的 `%s` 在磁盘上**不存在**"
                        "（登记了却没这份 ⇒ 反向不对账）" % name)
    return problems


# --------------------------------------------------------------------------- #
# 判据 4：§8 份数与磁盘对账
# --------------------------------------------------------------------------- #
def _count_files(base: str, *, recursive: bool, pred=None) -> int:
    """数文件（`pred(name)` 过滤）；目录不存在 ⇒ 0。"""
    n = 0
    if not os.path.isdir(base):
        return 0
    if recursive:
        for _dp, _dn, fns in os.walk(base):
            n += sum(1 for f in fns if (pred is None or pred(f)))
        return n
    for fn in os.listdir(base):
        if os.path.isfile(os.path.join(base, fn)) and (pred is None or pred(fn)):
            n += 1
    return n


def disk_counts(records_dir: str, docs_dir: str) -> dict:
    """§8 与 `releases/INDEX.md` 要对账的全部实数量（一次算齐，避免两套口径）。"""
    rel = os.path.join(records_dir, "releases")
    return {
        "notes": _count_files(rel, recursive=False, pred=lambda f: bool(_RELEASE_NOTE.match(f))),
        "sbom": _count_files(rel, recursive=False, pred=lambda f: f.startswith("SBOM_")
                             and f.endswith(".json")),
        "sums": _count_files(rel, recursive=False, pred=lambda f: f.startswith("SHA256SUMS_")
                             and f.endswith(".txt")),
        # ⚠ 排除 `INDEX.md` 自身：§8 的「共 398 份」= 157 + 120 + 121（不含子索引）
        "releases_total": _count_files(rel, recursive=False,
                                       pred=lambda f: f != "INDEX.md"),
        "reports_top": _count_files(os.path.join(records_dir, "reports"), recursive=False),
        "icons": _count_files(os.path.join(records_dir, "reports", "icons"), recursive=True),
        "archive_all": _count_files(os.path.join(records_dir, "archive"), recursive=True),
        "memory_all": _count_files(os.path.join(records_dir, "memory"), recursive=True),
        "restructure_all": _count_files(
            os.path.join(records_dir, "archive-2026-12-03-doc-restructure"), recursive=True),
        "docs_md": len([f for f in os.listdir(docs_dir)
                        if f.lower().endswith((".md", ".html"))]),
    }


#: §8 每行的对账规则：首列路径 → 该行数字应依次等于的实数量名。
#: ⚠ 顺序即行内出现顺序（`157 + 120 + 121（共 398）`）。
_SECTION8_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("records/releases/", ("notes", "sbom", "sums", "releases_total")),
    ("records/reports/", ("reports_top", "icons")),
    ("records/archive/", ("archive_all",)),
    ("records/memory/会话日志/", ("memory_all",)),
    ("records/archive-2026-12-03-doc-restructure/", ("restructure_all",)),
)


def check_section8(index_text: str, counts: dict) -> tuple[list[str], int]:
    """判据 4：§8 的份数与磁盘逐条对账；返回 (问题, 命中行数)。"""
    problems: list[str] = []
    block = _section(index_text, r"(?m)^## 8\.")
    if not block:
        return (["`docs/INDEX.md` 里读不到 §8「records 导航」小节 ⇒ 份数对账没有对象"], 0)
    rows: dict[str, list[str]] = {}
    for cells in _table_rows(block):
        if not cells:
            continue
        head = cells[0].replace("`", "").strip()
        rows[head] = cells
    hit = 0
    for path, keys in _SECTION8_RULES:
        cells = rows.get(path)
        if cells is None:
            problems.append("§8 没有 `%s` 这一行 ⇒ 该子树在索引里没有归属" % path)
            continue
        nums = [int(x) for x in re.findall(r"(\d+)\s*份", " ".join(cells[1:]))]
        if len(nums) < len(keys):
            problems.append("§8 `%s` 行的份数只有 %d 个，规则要求 %d 个（%s）"
                            % (path, len(nums), len(keys), " / ".join(keys)))
            continue
        hit += 1
        for got, key in zip(nums, keys):
            want = int(counts.get(key) or 0)
            if got != want:
                problems.append("§8 `%s` 写 **%d 份**，磁盘实数 **%d**（`%s`）⇒ 份数与磁盘不符"
                                % (path, got, want, key))
        if path == "records/releases/" and len(nums) >= 4:
            # 合计必须等于前三个分量之和（新结构里唯一写死的合计数）
            if nums[3] != nums[0] + nums[1] + nums[2]:
                problems.append("§8 releases 行合计 %d ≠ %d+%d+%d ⇒ 分量与合计不自洽"
                                % (nums[3], nums[0], nums[1], nums[2]))
    # 反向（「磁盘上的每个 records 顶层目录都必须在 §8 有一行」）在
    # `check_section8_dirs` 里做 —— 那里拿得到 records_dir，本函数只吃索引文本。
    return problems, hit


def check_section8_dirs(records_dir: str, index_text: str) -> list[str]:
    """§8 必须覆盖 `records/` 的**每个顶层目录**（文件级由 `records/INDEX.md` §1 管）。"""
    block = _section(index_text, r"(?m)^## 8\.")
    listed = {c[0].replace("`", "").strip().rstrip("/") for c in _table_rows(block) if c}
    problems: list[str] = []
    try:
        names = sorted(os.listdir(records_dir))
    except OSError:
        return ["`records/` 读不到 ⇒ §8 目录级登记没有对象"]
    for fn in names:
        if fn == "INDEX.md" or not os.path.isdir(os.path.join(records_dir, fn)):
            continue
        want = "records/" + fn
        # 允许登记成子路径（如 `records/memory/会话日志/`）⇒ 判「有以它开头的行」
        if not any(x == want or x.startswith(want + "/") for x in listed):
            problems.append("`records/%s/` 未在 `docs/INDEX.md` §8 登记" % fn)
    return problems


# --------------------------------------------------------------------------- #
# 判据 5：发布说明逐份登记（records/releases/）
# --------------------------------------------------------------------------- #
def scan_release_notes(releases_dir: str) -> tuple[list[tuple[str, str]], list[str]]:
    """返回 (`[(版本, 文件名)]`, `[取不出版本号的发布说明]`)。"""
    notes: list[tuple[str, str]] = []
    unparsed: list[str] = []
    try:
        names = sorted(os.listdir(releases_dir))
    except OSError:
        return notes, unparsed
    for fn in names:
        if not os.path.isfile(os.path.join(releases_dir, fn)):
            continue
        m = _RELEASE_NOTE.match(fn)
        if m:
            notes.append((m.group(1), fn))
        elif _RELEASE_NOTE_ANY.match(fn):
            unparsed.append(fn)
    return notes, unparsed


def note_rows(index_text: str) -> list[list[str]]:
    """`releases/INDEX.md` 的登记表行（每行含 版本 与 文件名 两列）。"""
    return [c for c in _table_rows(index_text) if len(c) >= 3]


def check_release_registration(index_text: str, notes: list[tuple[str, str]],
                               unparsed: list[str]) -> tuple[list[str], list[str]]:
    """判据 5：每份发布说明必须在子索引里有**覆盖它自己**的表行。"""
    problems: list[str] = []
    rows = note_rows(index_text)
    blob_rows = [" | ".join(r) for r in rows]
    missing: list[str] = []
    for ver, fn in notes:
        if not any((fn in row) or (ver in row) for row in blob_rows):
            missing.append(ver)
            problems.append("发布说明 `%s`（%s）在 `records/releases/INDEX.md` 里**没有表行**"
                            % (fn, ver))
    for fn in unparsed:
        problems.append("`records/releases/%s` 看着像发布说明却**取不出版本号** ⇒ "
                        "文件名盲区必须判红（不得当它不存在）" % fn)
    return problems, missing


def check_release_counts(index_text: str, counts: dict) -> list[str]:
    """`releases/INDEX.md` 头部的三个硬数字与磁盘对账（新结构里写死份数的地方之一）。"""
    problems: list[str] = []
    rules = (("发布说明", "notes"), ("SBOM", "sbom"), ("SHA256SUMS", "sums"))
    for label, key in rules:
        m = re.search(r"%s：\*\*(\d+) 份\*\*" % re.escape(label), index_text)
        if not m:
            problems.append("`records/releases/INDEX.md` 读不到「%s：**N 份**」这一行 ⇒ "
                            "份数对账没有对象" % label)
            continue
        got, want = int(m.group(1)), int(counts.get(key) or 0)
        if got != want:
            problems.append("`releases/INDEX.md` 写「%s：**%d 份**」，磁盘实数 **%d**"
                            % (label, got, want))
    return problems


# --------------------------------------------------------------------------- #
# 汇总入口
# --------------------------------------------------------------------------- #
def analyze(docs_dir: str = DOCS, index_path: str = INDEX) -> dict:
    """跑一遍全部判据，返回结构化事实（供 `main` 打印、供台账绑定 N7/N8/N10 **真调**）。

    索引读不到 ⇒ ``{"err": ...}``，**不当「通过」**（拿不到结论不是通过）。
    """
    if not os.path.isfile(index_path):
        return {"err": "索引文件不存在：%s" % os.path.relpath(index_path, PROJECT_ROOT)}
    with open(index_path, encoding="utf-8", errors="replace") as fh:
        index_text = fh.read()
    records_dir = os.path.join(os.path.dirname(os.path.abspath(docs_dir)), RECORDS_DIRNAME)
    rec_index_path = os.path.join(records_dir, "INDEX.md")
    rel_index_path = os.path.join(records_dir, "releases", "INDEX.md")
    rec_text = rel_text = ""
    for path, label in ((rec_index_path, "records/INDEX.md"),
                        (rel_index_path, "records/releases/INDEX.md")):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return {"err": "读不到 %s（%s）" % (label, path)}
        if label.startswith("records/INDEX"):
            rec_text = text
        else:
            rel_text = text

    documents = scan_docs(docs_dir)
    registered = registered_docs(index_text)
    top = scan_records_top(records_dir)
    rec_registered, range_notes = registered_records(rec_text)
    counts = disk_counts(records_dir, docs_dir)
    notes, unparsed = scan_release_notes(os.path.join(records_dir, "releases"))
    rows = note_rows(rel_text)

    rel_problems, missing_versions = check_release_registration(rel_text, notes, unparsed)
    sec8_problems, sec8_hit = check_section8(index_text, counts)

    problems: list[str] = []
    problems += check_docs(documents, registered)
    problems += check_links(docs_dir, documents)
    problems += check_records(top, rec_registered)
    problems += check_section8_dirs(records_dir, index_text)
    problems += sec8_problems
    problems += check_release_counts(rel_text, counts)
    problems += rel_problems

    # 防恒真闸：每一路判据都必须有对象，否则「零发现」只是没人被检查
    if len(documents) < MIN_DOCS:
        problems.append("防恒真：`docs/` 现行面只有 %d 份（下限 %d）⇒ 扫描面可能被裁窄"
                        % (len(documents), MIN_DOCS))
    if len(registered) < MIN_REGISTERED:
        problems.append("防恒真：索引只登记了 %d 份 `docs/` 文档（下限 %d）"
                        % (len(registered), MIN_REGISTERED))
    if len(top) < MIN_RECORDS_TOP:
        problems.append("防恒真：`records/` 顶层只有 %d 个条目（下限 %d）"
                        % (len(top), MIN_RECORDS_TOP))
    if len(notes) < MIN_NOTES:
        problems.append("防恒真：发布说明只扫到 %d 份（下限 %d）⇒ 扫描面或文件名正则被改窄"
                        % (len(notes), MIN_NOTES))
    if len(rows) < MIN_NOTE_ROWS:
        problems.append("防恒真：`releases/INDEX.md` 只有 %d 行表行（下限 %d）"
                        "⇒ 掏空索引会让「未覆盖」自然为空" % (len(rows), MIN_NOTE_ROWS))
    if sec8_hit < MIN_SECTION8_ROWS:
        problems.append("防恒真：§8 份数对账只命中 %d 行（下限 %d）⇒ 份数判据被架空"
                        % (sec8_hit, MIN_SECTION8_ROWS))

    return {
        "index_text": index_text,
        "documents": documents,
        "registered": registered,
        "missing_docs": [d for d in documents if d not in registered],
        "records_top": top,
        "records_registered": rec_registered,
        "records_range_notes": range_notes,
        "counts": counts,
        "release_notes": notes,
        "release_unparsed": unparsed,
        "release_rows": len(rows),
        "missing_versions": missing_versions,
        "section8_rows": sec8_hit,
        "problems": problems,
    }


# --------------------------------------------------------------------------- #
# 判别力自检：八类注入都必须判红（否则判据是装饰）
# --------------------------------------------------------------------------- #
FIXTURE_DOCS = ("ARCHITECTURE.md", "CONTRIBUTING.md", "DECISIONS.md", "MIGRATION-x.md",
                "OPERATIONS.md", "TESTING.md", "THIRD-PARTY.md", "TROUBLESHOOTING.md",
                "USAGE.md")


def _fixture_index(docs: tuple[str, ...], counts: dict, extra: str = "",
                   sec8_bump: int = 0) -> str:
    """按给定的份数生成一份**形状与真索引一致**的 fixtures 索引。"""
    links = "\n".join("| [%s](%s) | 权威范围 | 不负责 |" % (d, d) for d in docs)
    counts = dict(counts)
    if sec8_bump:      # 注入：让 §8 的发布说明份数与磁盘差 sec8_bump
        counts["notes"] = int(counts["notes"]) + sec8_bump
    return (
        "# 文档索引\n\n"
        "## 2. 文档地图\n\n| 文件 | 权威范围 | 不管什么 |\n|---|---|---|\n"
        + links + "\n\n"
        "## 8. records 导航\n\n| 路径 | 内容 | 纪律 |\n|---|---|---|\n"
        "| `records/TODO.md` + `records/开发日志.md` | 待办与逐轮历史 | 只增不改 |\n"
        "| `records/releases/` | %d 份发布说明 + %d 份 SBOM + %d 份 SHA256SUMS（共 %d 份） | 只增不改 |\n"
        "| `records/reports/` | %d 份报告 + `icons/` 资产 %d 份 | 只增不改 |\n"
        "| `records/archive/` | 旧归档（%d 份） | 冻结 |\n"
        "| `records/memory/会话日志/` | %d 份会话日志快照 | 冻结 |\n"
        "| `records/archive-2026-12-03-doc-restructure/` | 原文（%d 份） | 历史快照 |\n"
        % (counts["notes"], counts["sbom"], counts["sums"], counts["releases_total"],
           counts["reports_top"], counts["icons"], counts["archive_all"],
           counts["memory_all"], counts["restructure_all"])
        + extra
    )


def _build_fixture(root: str) -> None:
    """造一棵**结构正确**的临时仓库（docs/ + records/），供八类注入使用。"""
    docs = os.path.join(root, "docs")
    rec = os.path.join(root, "records")
    rel = os.path.join(rec, "releases")
    for d in (docs, rec, rel, os.path.join(rec, "reports", "icons"),
              os.path.join(rec, "archive", "engineering-assurance"),
              os.path.join(rec, "memory", "会话日志"),
              os.path.join(rec, "archive-2026-12-03-doc-restructure", "analysis")):
        os.makedirs(d, exist_ok=True)
    for d in FIXTURE_DOCS:
        with open(os.path.join(docs, d), "w", encoding="utf-8") as fh:
            fh.write("# %s\n\n正文。\n" % d)
    # records 顶层：待办 / 开发日志（主 + 3 卷）/ 五个子树
    for name in ("TODO.md", "TODO_归档_已关闭.md", "开发日志.md",
                 "开发日志_卷1.md", "开发日志_卷2.md", "开发日志_卷3.md"):
        with open(os.path.join(rec, name), "w", encoding="utf-8") as fh:
            fh.write("# %s\n" % name)
    # 发布说明 / SBOM / SHA256SUMS：份数取**下限**（够多才不会被防恒真闸拦下）
    for i in range(MIN_NOTES):
        ver = "2026.01.%02d.1200" % (i % 28 + 1) if i < 28 else "2026.%02d.%02d.1200" % (
            i // 28 + 1, i % 28 + 1)
        with open(os.path.join(rel, "发布说明_%s.md" % ver), "w", encoding="utf-8") as fh:
            fh.write("# 发布说明\n")
    for i in range(MIN_NOTES + 20):
        with open(os.path.join(rel, "SBOM_2026.01.01.%04d.json" % i), "w", encoding="utf-8") as fh:
            fh.write("{}")
    for i in range(MIN_NOTES + 21):
        with open(os.path.join(rel, "SHA256SUMS_2026.01.01.%04d.txt" % i), "w",
                  encoding="utf-8") as fh:
            fh.write("x\n")
    for i in range(MIN_NOTE_ROWS - 40):
        with open(os.path.join(rec, "reports", "报告_%03d.md" % i), "w", encoding="utf-8") as fh:
            fh.write("# 报告\n")
    for i in range(3):
        with open(os.path.join(rec, "reports", "icons", "i%d.png" % i), "w",
                  encoding="utf-8") as fh:
            fh.write("x")
    for i in range(4):
        with open(os.path.join(rec, "archive", "a%d.md" % i), "w", encoding="utf-8") as fh:
            fh.write("# 归档\n")
    with open(os.path.join(rec, "archive", "engineering-assurance", "README.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# 入口\n")
    for i in range(5):
        with open(os.path.join(rec, "memory", "会话日志", "2026-11-0%d.md" % (i + 1)), "w",
                  encoding="utf-8") as fh:
            fh.write("# 会话\n")
    for i in range(6):
        with open(os.path.join(rec, "archive-2026-12-03-doc-restructure", "old%d.md" % i),
                  "w", encoding="utf-8") as fh:
            fh.write("# 旧文\n")
    with open(os.path.join(rec, "archive-2026-12-03-doc-restructure", "analysis", "r.md"),
              "w", encoding="utf-8") as fh:
        fh.write("# 研究\n")


def _write_fixture_indexes(root: str, *, counts: dict, rec_extra: str = "",
                           rel_rows_from: int = 0, drop_doc: str = "",
                           extra_doc_link: str = "", sec8_bump: int = 0,
                           drop_rec: str = "") -> None:
    """写两份索引；`drop_doc` / `rel_rows_from` 等参数用于逐类注入。"""
    docs = os.path.join(root, "docs")
    rec = os.path.join(root, "records")
    shown = tuple(d for d in FIXTURE_DOCS if d != drop_doc)
    extra = ""
    if extra_doc_link:
        extra = "\n[坏链](%s)\n" % extra_doc_link
    with open(os.path.join(docs, INDEX_REL), "w", encoding="utf-8") as fh:
        fh.write(_fixture_index(shown, counts, sec8_bump=sec8_bump) + extra)
    rec_index = (
        "# records\n\n## 1. 记录清单\n\n| 本目录路径 | 原路径 | 内容 | 份数 |\n|---|---|---|---|\n"
        "| `TODO.md` | `docs/TODO.md` | 待办 | — |\n"
        "| `TODO_归档_已关闭.md` | `docs/TODO_归档_已关闭.md` | 历史 | — |\n"
        "| `开发日志.md` + `开发日志_卷1.md`~`开发日志_卷3.md` | `docs/开发日志.md` | 逐轮 | 4 份 |\n"
        "| `releases/` | `docs/release/` | 发布说明 | — |\n"
        "| `reports/` | `docs/reports/` | 报告 | — |\n"
        "| `archive/` | `docs/archive/` | 归档 | — |\n"
        "| `memory/会话日志/` | `memory/会话日志/` | 快照 | — |\n"
        "| `archive-2026-12-03-doc-restructure/` | 旧 docs | 原文 | — |\n"
        + rec_extra)
    if drop_rec:      # 注入：删掉某条登记行
        rec_index = "\n".join(ln for ln in rec_index.splitlines()
                              if not (ln.startswith("|") and ("`%s`" % drop_rec) in ln)) + "\n"
    with open(os.path.join(rec, "INDEX.md"), "w", encoding="utf-8") as fh:
        fh.write(rec_index)
    rel_dir = os.path.join(rec, "releases")
    names = sorted(f for f in os.listdir(rel_dir) if _RELEASE_NOTE.match(f))
    rows = []
    for i, fn in enumerate(names):
        if i < rel_rows_from:
            continue
        m = _RELEASE_NOTE.match(fn)
        rows.append("| %d | %s | [%s](%s) |" % (i + 1, m.group(1), fn, fn))
    rel_index = (
        "# releases\n\n- 发布说明：**%d 份**\n- SBOM：**%d 份**\n- SHA256SUMS：**%d 份**\n\n"
        "| # | 版本 | 发布说明 |\n|---|---|---|\n" % (counts["notes"], counts["sbom"],
                                                     counts["sums"])
        + "\n".join(rows) + "\n")
    with open(os.path.join(rel_dir, INDEX_REL), "w", encoding="utf-8") as fh:
        fh.write(rel_index)


def _prepare_case(tmp: str, **kw) -> tuple[str, dict]:
    root = os.path.join(tmp, kw.pop("tag", "case"))
    _build_fixture(root)
    rec = os.path.join(root, "records")
    counts = disk_counts(rec, os.path.join(root, "docs"))
    _write_fixture_indexes(root, counts=counts, **kw)
    return root, counts


def _selftest(tmp: str) -> list[str]:
    """八类注入：每类都必须**判红**，且干净基线必须**全绿**。"""
    out: list[str] = []

    def run(tag: str, **kw) -> list[str]:
        root, _c = _prepare_case(tmp, tag=tag, **kw)
        a = analyze(os.path.join(root, "docs"), os.path.join(root, "docs", INDEX_REL))
        return [a["err"]] if "err" in a else list(a["problems"])

    base = run("base")
    if base:
        return ["自检基线就不绿（%d 条，首条：%s）⇒ 先修判据再谈判别力"
                % (len(base), base[0][:120])]

    cases: list[tuple[str, str, dict]] = [
        ("① docs 未登记", "索引漏登记一份日常文档", {"drop_doc": "ARCHITECTURE.md"}),
        ("② 反向断链", "链接指向不存在的文件", {"extra_doc_link": "GONE.md"}),
        ("③ records 顶层未登记", "删掉 §1 的 `reports/` 行", {"drop_rec": "reports/"}),
        ("④ §8 份数不符", "§8 发布说明份数 +1", {"sec8_bump": 1}),
        ("⑤ 发布说明无表行", "子索引漏掉 3 份", {"rel_rows_from": 3}),
    ]
    for label, _desc, kw in cases:
        got = run("c" + label[0], **kw)
        if not got:
            out.append("自检 %s：注入后**没判红** ⇒ 该判据是装饰" % label)

    # ③ 反向：登记了磁盘上没有的条目
    root = os.path.join(tmp, "c_rev")
    _build_fixture(root)
    counts = disk_counts(os.path.join(root, "records"), os.path.join(root, "docs"))
    _write_fixture_indexes(root, counts=counts,
                           rec_extra="| `ghost/` | `docs/ghost/` | 不存在 | — |\n")
    a = analyze(os.path.join(root, "docs"), os.path.join(root, "docs", INDEX_REL))
    if not a.get("problems"):
        out.append("自检 ③b：登记了磁盘上不存在的 `ghost/` 却**没判红**")

    # ⑥ 发布说明文件名盲区
    root = os.path.join(tmp, "c_blind")
    _build_fixture(root)
    with open(os.path.join(root, "records", "releases", "发布说明_坏名字.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# x\n")
    counts = disk_counts(os.path.join(root, "records"), os.path.join(root, "docs"))
    _write_fixture_indexes(root, counts=counts)
    a = analyze(os.path.join(root, "docs"), os.path.join(root, "docs", INDEX_REL))
    if not any("取不出版本号" in p for p in a.get("problems") or []):
        out.append("自检 ⑥：`发布说明_坏名字.md` 没被判红 ⇒ 盲区成了豁免")

    # ⑦ 掏空 docs/ ⇒ 防恒真闸必须响
    root = os.path.join(tmp, "c_empty")
    os.makedirs(os.path.join(root, "docs"), exist_ok=True)
    _build_fixture(root)
    for d in FIXTURE_DOCS:
        os.remove(os.path.join(root, "docs", d))
    counts = disk_counts(os.path.join(root, "records"), os.path.join(root, "docs"))
    _write_fixture_indexes(root, counts=counts)
    a = analyze(os.path.join(root, "docs"), os.path.join(root, "docs", INDEX_REL))
    if not any("防恒真" in p for p in a.get("problems") or []):
        out.append("自检 ⑦：`docs/` 被掏空却没触发防恒真闸")

    # ⑧ 索引缺失 ⇒ err（不得当通过）
    a = analyze(os.path.join(root, "docs"), os.path.join(root, "docs", "NOPE.md"))
    if "err" not in a:
        out.append("自检 ⑧：索引缺失时没返回 err ⇒ 拿不到结论被当成了通过")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="文档索引登记完整性守卫")
    ap.add_argument("--selftest", action="store_true", help="跑判别力自检（八类注入）")
    ap.add_argument("--docs", default=DOCS, help="docs/ 目录（默认仓内）")
    ap.add_argument("--index", default=INDEX, help="索引文件（默认 docs/INDEX.md）")
    args = ap.parse_args(argv)

    if args.selftest:
        tmp = tempfile.mkdtemp(prefix="_doc_index_selftest_")
        try:
            bad = _selftest(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if bad:
            print("----- 判别力自检：FAIL -----")
            for b in bad:
                print("  FAIL " + b)
            return 1
        print("----- 判别力自检：PASS（八类注入全部符合预期）-----")
        return 0

    a = analyze(args.docs, args.index)
    if "err" in a:
        print("----- 结果：FAIL（%s，无法判定登记完整性）-----" % a["err"])
        return 2
    c = a["counts"]
    print("===== 文档索引登记完整性 =====")
    print("  docs/ 现行面 %d 份 · 索引登记 %d 份 · records/ 顶层 %d 条"
          % (len(a["documents"]), len(a["registered"]), len(a["records_top"])))
    print("  发布说明 %d 份 · 子索引表行 %d 行 · §8 对账命中 %d 行"
          % (len(a["release_notes"]), a["release_rows"], a["section8_rows"]))
    print("  份数：releases %d（notes %d / sbom %d / sums %d）· reports %d(+icons %d) · "
          "archive %d · memory %d · restructure %d"
          % (c["releases_total"], c["notes"], c["sbom"], c["sums"],
             c["reports_top"], c["icons"], c["archive_all"],
             c["memory_all"], c["restructure_all"]))
    problems = a["problems"]
    if problems:
        print("----- 结果：FAIL（%d 条）-----" % len(problems))
        for p in problems[:40]:
            print("  FAIL " + p)
        if len(problems) > 40:
            print("  … 其余 %d 条省略" % (len(problems) - 40))
        return 1
    print("----- 结果：PASS（docs/ 逐份登记 + 反向断链 0 + records 目录级登记齐 + "
          "§8 份数与磁盘一致 + 发布说明逐份有表行）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
