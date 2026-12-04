# -*- coding: utf-8 -*-
"""台账「活状态行」扫描器 —— 把「整理待办」这一步从**回忆**变成**现取**。

为什么要有它（§194/§195 的直接产物）：老大两次让「整理当前剩余待办」。第一次我手写了一份整理版
清单，第二次去核它时发现自己报的「台账上开着 0 条」**不成立** —— 整理版只核了 §〇之二
A/B/C/D/E 五组**自己的表**，没有对账 §〇 速览与 §一/§三 明细里**残留的状态词**。按这个漏法
一共找出三例：`W0-5` 挂着「⏳ 待维护者拍板」而它的下游早已落地（§148 拍板 ⇒ W1-1 落地、B-1 已闭）、
`R15-2` 挂着「待维护者拍板」而 §76 早已拍板并落地（形态登记在 `core/limit_judge.py` 的 unit 形、
一元负号与 `^` 优先级的修正在 `core/sampling.py::unary_operand`）、`B3` 两处写「P2-2 前端拆分
进行中」而磁盘 `pages/Settings.tsx` 早已从 734 行降到 310 行。⇒ **「清单说开着几条」必须由清单
自己扫全表得出，不能靠人回忆**。

判什么（口径与它声称的范围对齐）：

1. 按 GFM 表头**定位状态列**（表头格里含「状态 / 结论 / 处置 / 现在」之一 ⇒ 取该列；命中多个取
   最后一个，因为前面的列通常是「优先级」），**只看那一格** —— 正文里引用「待拍板 D1」这类标题词
   **不算命中**（原型前两版把整行当状态格，误报一堆）。
2. 状态格里挂着**活状态词**（⏳ / 🏃 / ⛔ / ◑ / 📋 / 待拍板 / 待维护者 / 进行中 / 未开始 / 待办 /
   待决策）的行 = 「活行」；同一格里**另有**闭合词（✅ / 已闭合 / 已闭环 / 已拍板 / 已定调 / 已落地 /
   已完成 / 结清）时叫「混写」——混写**不判红**（批次行「◑ 已部分闭环 + 子项 ✅」是正常形态），
   但照样列出给人看：§194 的 `W0-5` 最初就是混写形态。
3. 每条**有编号**且**纯活**（非混写）的行，其编号必须能在 §〇之二「真正还开着」的整理版里找到
   （从 `## 〇之二` 到下一个二级标题之间的所有表 + 粗体编号）；找不到 ⇒ **判红**并打印**文件绝对行号**
   与那一格原文。这就是「清单自己漏项」的机械化。
4. 两类行**刻意不判红**，但会被列出来并计数（避免把"正常操作"判成缺陷 —— 那种守卫活不过一轮）：
   * **无编号的观察行**（§三 里行首是 `—` 的 👁 条目）：没有稳定主键，无法与整理版对账；
   * **历史/归档段**（标题含「逐字保留 / 已关闭 / 归档 / 原「」）：那里的「待办 #61-b」是在引用
     当年的编号，不是今天的活状态。两张表都在覆盖读数里报数，不偷偷缩小扫描面。
5. 解析不出任何状态列 ⇒ **判红而不是静默放行**（表头改字 = 扫描面蒸发，这正是要报警的形态）。
6. **标题行的活状态断言 ⇄ 该节表内实况**（§220 加，`heading_state_findings`）：标题里写着
   「未开工 / ⏳ 待办 / 🏃 进行中 / ⛔ 受阻」而**该节的表格里一条活状态行都没有** ⇒ 判红。
   这一层是前两把尺子的盲区：§195 抓到的那例「标题带『已关闭』的活表」说明标题**会被读**，
   而 §220 现取抓到 Wave 3 的标题从 §203 起一直写「全部 ⏳ 待办 · 未开工」，七条却已在
   §204~§217 逐条落地。判据**复用第一把尺子的命中集**（只看状态列），不自建第二套"什么算活"。

7. **组标题的计数句 ⇄ 该组表状态列的行数**（§227 加，`group_count_findings`）：整理版各组标题写着
   「**N 条开着**」「N 条已闭[合环]索引」「**N 条仍是条件触发**」，本通道把这三句与状态列现数逐条比对。
   这一条是 §226 的直接后果：那张「现行待办本体」表补上状态列之后，「4 条开着」**第一次变得可核**——
   而「可核」不等于「核过」（A 组标题里那句旧说法「1 条开着：A-8」就是 §199 人工现量才订正的）。
   ⚠ 覆盖面诚实口径：某组标题有计数句而该组表**没有状态列** ⇒ **判红**（不许把「不可核」读成通过）；
   组标题用的是**第三种措辞**（D「5 条已落地索引」‖ E「六条全部转为」‖ F「七条全部落地」）⇒ **不收不判**，
   收进来等于改判据去迁就文案；一条计数句都没命中 ⇒ 判红（面塌），同 §213「0 命中 = 没扫」。
   条件触发那一族认**专用标记 👁**，不是「三样都不是」的残差 ⇒ 漏打标记不会被算成条件触发。

它**不判什么**（诚实边界）：「该行写进行中、可磁盘上早已做完」要语义判断，本工具看不见 ——
§194 的 `B3` 那两条靠的是现量磁盘。能钉这一类的只有 `_verify_ledger_claims.py` 的逐条绑定
（每条结论都得为它写一个探针）。

⚠ **扫描面的分母只数「表头带状态列」的表**（`find_status_tables` 不收没状态列的表，连分母都不进）
⇒ 「这张表里没有活行」与「这张表不在我面上」在旧读数里**是同一个字符串**。§220 现取：`records/TODO.md`（§508 随文档重构重指）
里表头+分隔行形状的表共 **64 张**，本轮把 Wave 3 接进来之后带状态列的只有 **31 张**（29 张 / 220 行仍在
尺子外，其状态写在「优先级」格或正文里）⇒ 缺口登记在台账 **A-21**，教训登记在陷阱 **B-n28**。
第三把尺子把 `no_state_col` 单独打成一个数，就是为了让这两种「没有」在打印里可区分。
   ⚠ 上面那组「64 / 31 / 29 张」是 **§220 当天的现场快照，不是现值**；现值一律跑本工具看「覆盖对账」行
   （§227 时点已因 A-21 的三次接入而变）⇒ 本 docstring 从此**不再复述这两个数**，避免又一处无人对账的抄写。

退出码：`0` 无「归类缺失」且无标题断言冲突、无组计数不符 ‖ `1` 有归类缺失 / 标题断言与节内实况相反 /
组标题计数与状态列现数不符或**无法机器核** / 一张表都没定位到 / 计数句命中数掉到下限以下
 ‖ `2` 文件不存在 / 读不了（显式不判）。

按需手跑，**不进门禁**：做成门禁会把「措辞习惯」变成硬约束，下一班就会为了变绿而改词而不是改事实
（登记见 `tests/run_all_tests.py::_TOOLS_DECLARED`）。`--selftest` 用临时目录里的合成台账证明判据
真的会响（格数**不在这里复述**——那是会腐烂的抄写，看 `--selftest` 输出末行的现取值）：除头三把尺子的
「故意漏归类 ⇒ 红」「状态词只出现在正文 ⇒ 不命中」「改成已闭合 ⇒ 复绿」「标题里带『已关闭』的活表**不许**
被当成归档段」「标题写未开工而节内全 ✅ ⇒ 红 / 节内确有活行 ⇒ 绿 / 节内无表 ⇒ 不误伤 / 表无状态列 ⇒ 点名
状态列缺失」「正文里的活词**不救**标题」之外，§227 为第四把尺子另加六组对照：
标题数字改错 ⇒ 红 ‖ 状态格改错（标题不动）⇒ 两句同时红 ‖ 抹列名 ⇒ 点名「没有状态列」而不是跳过 ‖
第三种措辞 ⇒ 不收不误红 ‖ 计数句掉到下限以下 ⇒ 报面塌 ‖ 👁 少一行 ⇒ 「条件触发」与「开着」同时红。

用法：`py -3 -X utf8 tools/_ledger_open_markers.py`（现取）‖ `--selftest` ‖ `--file <路径>`。
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 默认 cp936 ⇒ 打印报告里的 ◻/👁 会 UnicodeEncodeError，
# 而本工具的 rc=1 含义是「有归类缺失」⇒ **工具层崩溃会被读成一次判定**。只降级不可编码字符，
# 判定不看解码后的文本）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import argparse
import io
import os
import re
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODO = os.path.join(ROOT, "records", "TODO.md")  # §508：随文档重构重指（旧 docs/TODO.md 已不存在）
LEDGER_TITLE = "〇之二"

LIVE_WORDS = ("⏳", "🏃", "⛔", "◑", "📋", "待拍板", "待维护者", "进行中", "未开始", "待办", "待决策")
DONE_WORDS = ("✅", "已闭合", "已闭环", "已拍板", "已定调", "已落地", "已完成", "结清")
STATUS_HEADER_KEYS = ("状态", "结论", "处置", "现在")
#: 【§268 · A-21 改判】**第二段**列名：原口径一张都没命中时才启用。
#:
#: 为什么**不**合并成一串白名单（§267/§268 实测两次）：`status_col_index` 取"**最后一个**命中列"，
#: 白名单一宽，原本靠「状态」列判的表就会改用**它右边**的「结果」列 ⇒ **判据被稀释**。
#: 实测（合并式）：加 验收/落点/优先级 后命中 21（多抓到一条真缺口），但再加 结果/方案要点
#: ⇒ 命中**掉回 20**、覆盖面数字却更漂亮 —— 典型"看起来更全、实际更钝"。
#: ⇒ 两段式：第一段命中就**完全保持**既有 38 张表的行为（零回归）；只有原本"看不见"的表才走扩展列。
#:
#: ⚠ 刻意**不含「级别」**：那是 P1/P2/P3 **分类维度**，不是"这件事处于什么阶段"；
#:   实测纳入后多覆盖 3 张表、命中不变 ⇒ 只有噪音没有信号，还会让状态列指错列。
EXTENDED_HEADER_KEYS = ("验收", "落点", "优先级", "结果", "方案要点")
# 归档段的识别**只看这两条结构性标志**：「历史台账」（§四 那一节的自称）与「逐字保留」（该节内小表的自称）。
# ⚠ 这里吃过一次教训：第一版写成 ("逐字保留","已关闭","归档","原「") ⇒ §〇 速览表的**标题**里
# 有「下表保留已关闭项作索引」⇒ 整张速览表被当成归档段排除，扫描面从 29 张悄悄缩到 18 张，
# **注入未归类活行的变异当场存活**。判据的覆盖面必须与它声称的范围对账，且要靠变异实证。
HISTORY_KEYS = ("历史台账", "逐字保留")

RE_SEP = re.compile(r"^\|[\s:|-]+\|$")
RE_BOLD_ID = re.compile(r"\*\*(W\d-\d+|[ABCD]-\d+|OPT-\d+|P\d-\d+|R\d+-\d*|S\d{2}|N\d+|LINE-\d+)\*\*")


def cells(line: str) -> list[str]:
    """把一行 GFM 表格拆成单元格（去掉首尾竖线产生的空串）。"""
    return [c.strip() for c in line.split("|")[1:-1]]


def is_table_row(line: str) -> bool:
    """是否形如 `| a | b |` 的表格行。"""
    return line.startswith("|") and line.endswith("|") and line.count("|") >= 3


def status_col_index(header: list[str]) -> int | None:
    """按表头找「状态列」；**两段式**：原口径优先，找不到才用扩展列。

    * 第一段（`STATUS_HEADER_KEYS`）命中 ⇒ 取**最后一个**（前面往往是「优先级」这类分类列）；
    * 第二段（`EXTENDED_HEADER_KEYS`）只在第一段**完全没命中**时启用 —— 理由见那个常量的注释
      （合并式扩白名单会把判据稀释：§268 实测命中从 21 掉回 20）。
    """
    cand = [j for j, h in enumerate(header) if any(k in h for k in STATUS_HEADER_KEYS)]
    if cand:
        return cand[-1]
    ext = [j for j, h in enumerate(header) if any(k in h for k in EXTENDED_HEADER_KEYS)]
    return ext[-1] if ext else None


def normalize_id(raw: str) -> str:
    """行首编号规整成可比形态（去粗体与空格；`§1.1d W0-5` 这种取最后一个 token）。"""
    s = raw.strip().strip("*").strip()
    parts = [p for p in re.split(r"[\s/、]+", s) if p]
    return parts[-1] if parts else s


def section_spans(lines: list[str]) -> list[tuple[str, int, int]]:
    """按**二级标题**切段 ⇒ `(标题, 起始行下标, 结束行下标)`；三/四级标题留在段内。"""
    spans: list[tuple[str, int, int]] = []
    title, start = "(文件头)", 0
    for i, ln in enumerate(lines):
        if ln.startswith("## ") or (ln.startswith("# ") and i > 0):
            spans.append((title, start, i))
            title, start = ln.lstrip("#").strip(), i
    spans.append((title, start, len(lines)))
    return spans


def subsection_texts(lines: list[str], spans: list[tuple[str, int, int]]) -> list[tuple[str, int, list[str]]]:
    """在每个二级段里再按三/四级标题切开，返回 `(小标题, 该小标题所在的文件行下标, 行列表)`。"""
    out: list[tuple[str, int, list[str]]] = []
    for title, a, b in spans:
        sub, sstart = title, a
        for i in range(a + 1, b):
            if lines[i].startswith("###") :
                out.append((sub, sstart, lines[sstart:i]))
                sub, sstart = lines[i].lstrip("#").strip(), i
        out.append((sub, sstart, lines[sstart:b]))
    return out


def find_status_tables(rows: list[str], base: int) -> list[tuple[int, int, list[str]]]:
    """找「表头 + 分隔行 + 表头里有状态列」的表 ⇒ `(表头文件行下标, 状态列下标, 表头格)`。"""
    out: list[tuple[int, int, list[str]]] = []
    for k, ln in enumerate(rows):
        if k == 0 or not RE_SEP.match(ln) or not is_table_row(rows[k - 1]):
            continue
        hdr = cells(rows[k - 1])
        col = status_col_index(hdr)
        if col is not None:
            out.append((base + k - 1, col, hdr))
    return out


def live_rows(text: str) -> tuple[list[dict], dict]:
    """返回「活/混写状态行」（含**文件绝对行号**）+ 覆盖度读数（分子分母一起给）。"""
    lines = text.split("\n")
    found: list[dict] = []
    located = tables_total = scanned = 0
    hist_skipped = 0
    for sub, base, rows in subsection_texts(lines, section_spans(lines)):
        historical = any(k in sub for k in HISTORY_KEYS)
        for hdr_i, col, hdr in find_status_tables(rows, base):
            tables_total += 1
            if historical:
                hist_skipped += 1
                continue
            located += 1
            j = hdr_i + 2 - base
            while j < len(rows) and is_table_row(rows[j]):
                cs = cells(rows[j])
                scanned += 1
                if len(cs) > col:
                    state = cs[col]
                    live = [w for w in LIVE_WORDS if w in state]
                    if live:
                        rid = normalize_id(cs[0])
                        found.append({"section": sub, "row": base + j + 1, "id": rid,
                                      "state": state, "live": live, "header": hdr[col],
                                      "mixed": any(w in state for w in DONE_WORDS),
                                      "unnumbered": rid in ("", "—", "-")})
                j += 1
    return found, {"tables_total": tables_total, "located": located, "scanned": scanned,
                   "hits": len(found), "history_skipped_tables": hist_skipped}


def ledger_region(text: str) -> tuple[list[str], int]:
    """取 §〇之二 整理版那一**整段**（从 `## 〇之二` 到下一个二级标题）；返回行列表 + 起始下标。"""
    lines = text.split("\n")
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith("#") and LEDGER_TITLE in ln:
            start = i
            break
    if start is None:
        return [], -1
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## ") or (lines[j].startswith("# ") and not lines[j].startswith("## ")):
            end = j
            break
    return lines[start:end], start


def ledger_classified(text: str) -> tuple[set[str], int]:
    """整理版里**点名过**的编号集合（各表行首编号 + 正文里的粗体编号）+ 该段表格数。"""
    rows, _ = ledger_region(text)
    ids: set[str] = set()
    n_tables = 0
    for i, ln in enumerate(rows):
        if i and RE_SEP.match(ln) and is_table_row(rows[i - 1]):
            n_tables += 1
        if not is_table_row(ln) or RE_SEP.match(ln):
            continue
        cs = cells(ln)
        if cs:
            first = normalize_id(cs[0])
            if first and first != "—":
                ids.add(first)
        for c in cs:
            for m in RE_BOLD_ID.finditer(c):
                ids.add(m.group(1))
    return ids, n_tables


def is_classified(rid: str, classified: "set[str]") -> bool:
    """编号 ⇄ 整理版名册算不算「已归类」（A-27 收紧，2026-11-07 §246）。

    * **短编号（≤ ``SHORT_ID_FULL_EQ`` 个字符）只准全等** —— 旧写法是双向子串，于是 `A` 被名册里
      任何含 `A` 的编号（`A-9` ‖ `A-21`）兜住 ⇒ 那张表**只看得见、判不红**（§240 变异 M2 实测：
      往 4.2 的 A 行注入 ⏳ ⇒ 命中 +1 而归类缺失 0 ‖ rc=0；同一手法往 1.2d 的 `E2E-a` 注入才会红）。
    * 长编号仍保留子串兼容 —— 这条宽松的初衷是兼容 `§1.1d W0-5` / `W2-7③` 这类**带前后缀的写法**，
      一刀切成全等会把它们判成漏归类（§206 那条「判据宽了会把正常写法判红」的反向）。
    * ⚠ 收紧前已**现量**（§246）：现取 `records/TODO.md` 里从「已归类」翻成判红的是 **0 条**
      ⇒ 那条宽松匹配并没有在兜住任何现存行，它只兜住了"未来的判红"。
    """
    if rid in classified:
        return True
    if len(rid) <= SHORT_ID_FULL_EQ:
        return False
    return any(rid in c or c in rid for c in classified)


def evaluate(text: str) -> tuple[int, dict, list[dict], list[dict], int]:
    """核心判定：返回 `(退出码, 覆盖读数, 活/混写行, 判红行, 整理版表数)`。"""
    hits, cov = live_rows(text)
    classified, n_ledger_tables = ledger_classified(text)
    missing: list[dict] = []
    for h in hits:
        rid = h["id"]
        h["classified"] = is_classified(rid, classified)
        h["red"] = (not h["classified"]) and (not h["mixed"]) and (not h["unnumbered"])
        if h["red"]:
            missing.append(h)
    if cov["located"] == 0 or n_ledger_tables == 0:
        return 1, cov, hits, missing, n_ledger_tables
    return (1 if missing else 0), cov, hits, missing, n_ledger_tables


def render(cov: dict, hits: list[dict], missing: list[dict], n_ledger_tables: int,
           path: str) -> list[str]:
    """把读数排成可复制的一屏（🔴 判红 / ◻ 混写 / 👁 无编号观察 / ✅ 已归类）。"""
    red_rows = {m["row"] for m in missing}
    out = ["  台账：%s" % path,
           "  覆盖对账：状态列表 %d/%d 张（另有 %d 张属历史/归档段，按口径排除）‖ "
           "整理版（%s）表 %d 张 ‖ 扫描表格行 %d ‖ 活/混写命中 %d ‖ 归类缺失 %d"
           % (cov["located"], cov["tables_total"], cov["history_skipped_tables"],
              LEDGER_TITLE, n_ledger_tables, cov["scanned"], cov["hits"], len(missing))]
    for h in hits:
        if h["row"] in red_rows:
            mark = "🔴 缺"
        elif h["unnumbered"]:
            mark = "👁 观察"
        elif h["mixed"]:
            mark = "◻ 混写"
        else:
            mark = "✅ 在"
        out.append("  %s 行%-6d %-12s [%s] %s"
                   % (mark, h["row"], h["id"], h["section"][:26], h["state"][:88]))
    if cov["located"] == 0:
        out.append("  🔴 一张表都没定位到状态列 ⇒ 台账表头形态变了，本扫描器已看不见范围（不静默放行）")
    if n_ledger_tables == 0:
        out.append("  🔴 §〇之二 整理版没找到任何表 ⇒ 归类对账无从进行（同样判红，不静默放行）")
    return out


# ============================================================================
# 第二把尺子：语义级「台账说法 ⇄ 磁盘事实」对账（§197 加，OPT 台账 C 项）
# ============================================================================
# 为什么放这里：本工具的第一把尺子只回答「有没有行没被 §〇之二 归类」，
# 它**看不见**「这行写着进行中、可磁盘上早就做完了」——§194/§195 三次都是人肉现量抓出来的。
# 这里挂一张**登记表**：每条 = (编号, 台账里禁写的活措辞, 磁盘判据)。判据为真 ⇒ 台账不许再出现
# 那些措辞（出现即判红）。**新增一条就要为它写一个可跑的磁盘事实**，不写进表的条目不存在。
DISK_CLAIMS: list[tuple[str, tuple[str, ...], callable]] = [
    ("P2-2 前端拆分（`pages/Settings.tsx` 已拆出两个子组件）",
     ("P2-2 前端拆分进行中", "前端拆分进行中"),
     lambda root: _split_done(root)),
    ("§1.1d W0-5 签名证书类型（拍板已发生：内部 CA 落地、EV 拆成 B-4）",
     ("| W0-5 | 签名决策包（S-1 前半） | ⏳", "W0-5 | 签名决策包（S-1 前半） | ⏳ **待维护者拍板**"),
     lambda root: os.path.isfile(os.path.join(root, "tools", "make_signing_cert.py"))
     and os.path.isfile(os.path.join(root, "tools", "install_internal_ca.ps1"))),
]


def _split_done(root: str) -> bool:
    """磁盘事实：`Settings.tsx` 已从 734 行降到 ≤ 400 行，且两个拆出的子组件都在场。"""
    page = os.path.join(root, "web", "frontend", "src", "pages", "Settings.tsx")
    comps = [os.path.join(root, "web", "frontend", "src", "components", n)
             for n in ("DevReference.tsx", "ValidationCard.tsx")]
    if not (os.path.isfile(page) and all(os.path.isfile(c) for c in comps)):
        return False
    n = io.open(page, "rb").read().count(b"\n")
    return n <= 400


def disk_claim_findings(text: str, root: str) -> list[str]:
    """登记表逐条对账：判据为真 ⇒ 台账里不许再出现该条的活措辞。"""
    out: list[str] = []
    # 先剥"引文与行内代码"（与 `_verify_doc_meta` 的「」引文豁免同口径）：订正说明里**引用**旧文案
    # 是正当写法（"原文案『P2-2 前端拆分进行中』是漏回写"），不能被当成还在用它。
    # ⚠ 引号必须配对：不配对就**整体不剥**并点名 —— 否则"少打一个右引号"就能把后半篇变成引文而躲开对账。
    unbalanced = text.count("「") != text.count("」")
    body = text if unbalanced else re.sub("「[^「」]*」", " ", text)
    body = re.sub(r"`[^`]*`", " ", body)
    if unbalanced:
        out.append("台账里「」不配对（左 %d / 右 %d）⇒ 引文豁免**不生效**（fail-closed），"
                   "本轮的语义级对账按全文匹配" % (text.count("「"), text.count("」")))
    for label, banned, probe in DISK_CLAIMS:
        try:
            done = bool(probe(root))
        except Exception as exc:  # noqa: BLE001 - 判据本身坏 ≠ 台账没问题
            out.append("登记表条目「%s」的判据跑不起来 ⇒ %s（**不静默放行**）" % (label, exc))
            continue
        if not done:
            continue
        for w in banned:
            if w in body:
                out.append("磁盘事实已完成（%s），台账里却还写着「%s」⇒ 状态词过期" % (label, w))
    return out


SELFTEST_TEXT = """# 合成台账

# 〇之二 · 真正还开着（整理版）

#### A. 工程侧还能动手的

| # | 事项 | 状态 |
|---|---|---|
| **A-9** | 例子 | ✅ 已闭合 |
| **A-10** | 例子 | ⏳ 开着 |

#### D. 日后可选项

| # | 事项 | 状态 |
|---|---|---|
| **W2-7** | 第二台 runner | 📋 日后可选 |

## 明细

| 编号 | 事项 | 优先级 | 状态 |
|---|---|---|---|
| A-10 | 已归类的那条 | P1 | ⏳ 待拍板 |
| Z-99 | 没归类却挂着活词的 | P1 | ⏳ 待维护者拍板 |
| B-7 | 标题里有「待拍板 D1」但状态格是闭合 | P1 | ✅ 已闭合 |
| M-3 | 批次行：同一格混着写 | P2 | ◑ 已部分闭环（子项 ✅） |
| — | 无编号的观察行，写着「9 处清理列为待办」 | P3 | 👁 已上调并留痕（待办） |
| W2-7 | 归了类的日后项 | P3 | 📋 日后可选项（不作待办追踪） |

# 〇、事项速览（下表保留已关闭项作索引）

| 编号 | 事项 | 状态 |
|---|---|---|
| QG-1 | 标题里出现「已关闭」二字，但这张表**不是**归档段 | ⏳ 待拍板 |

# 四、历史（原「一、已关闭」全表，逐字保留）

| 编号 | 事项 | 状态 |
|---|---|---|
| 61 | 归档段里的行 | ✅ 完成（见待办 #61-b） |
"""


# ============================================================================
# 第三把尺子：标题行的"活状态断言" ⇄ 该节表内实况（§220 整理待办时加）
# ============================================================================
# 为什么要这一格：前两把尺子都只看**表格状态列**（§195 立）与登记表措辞（§197 立），
# 而"待办"最容易长期腐烂的地方恰恰是**标题**——它是接手顺序里给人指路的那一行。
# §220 现取实证：`### 1.1g Wave 3 … —— W3-1~W3-7 **全部 ⏳ 待办 · 未开工**` 从 §203 立
# Wave 3 那天起就没改过，而七条已在 §204~§217 逐条落地 ⇒ 表里全是 ✅，标题还在说"没开工"。
# 同一形状的盲区 §199 就记过一次（「A 组 1 条开着：A-8」那句过期藏在标题里）—— 那次靠人肉。
#
# 判据刻意取**最窄的一种形状**（宽了就等于把正常写法判红，本仓吃过多次）：
#   只在标题里出现"未开工 / ⏳ 待办 / 🏃 进行中"这类**活状态断言**时才看它，
#   且该节范围内**确实有表格行**却**一条活状态都没有** ⇒ 才判红。
#   节内没有表 ⇒ 不判（纯叙述性小节不该被表格计数绑架）。
#
# ⚠ 口径**复用第一把尺子的命中集**（`live_rows` 只看按表头定位到的状态列），不自建第二套"什么算活"：
#   §220 第一版这里是"整行扫活词"，实测被 W3-5 那格 **740 字正文里的一句「尚未纳入…没做的」**顶住 ⇒
#   判绿，而标题正是那一处过期。整行扫 = 把正文引用当状态 ⇒ 与 §195 立"只看状态列"时踩的是同一个坑。
#   反过来这也暴露一件事：**Wave 3 那张表本来就没有状态列**（状态写在「优先级」格里 ⇒
#   `status_col_index` 返回 None ⇒ 它根本不在第一把尺子的 30 张表里）。本轮把表头改成
#   「优先级 ‖ 状态」把它**接进尺子**（现取：七格 31~98 字、零活状态词 ⇒ 不新增判红），
#   于是两把尺子共用同一套状态列语义，标题通道也才量得到它。
#   若某节有表但**没有状态列** ⇒ 仍判红，但文案点名"状态列缺失"，给的是结构性出路（补状态列 / 改标题）。
HEADING_LIVE_ASSERTIONS = ("未开工", "⏳ 待办", "🏃 进行中", "⛔ 受阻")
_HEADING_RE = re.compile(r"^(#{2,5})\s+(.*)$")


def status_table_header_lines(text: str) -> "set[int]":
    """所有「表头带状态列」的表头所在行下标（0-based）——给标题通道报"这节在不在尺子里"。"""
    lines = text.split("\n")
    out: "set[int]" = set()
    for _sub, base, rows in subsection_texts(lines, section_spans(lines)):
        for hdr_i, _col, _hdr in find_status_tables(rows, base):
            out.add(hdr_i)
    return out


def heading_state_findings(text: str, hits: "list[dict]") -> "tuple[list[str], dict]":
    """标题里的活状态断言 ⇄ 该节表内实况（`hits` = 第一把尺子的活/混写行）；返回 `(判红行, 覆盖读数)`。"""
    lines = text.split("\n")
    live_at = {h["row"] - 1 for h in hits}          # hits 的 row 是 1-based ⇒ 统一到 0-based
    hdr_at = status_table_header_lines(text)
    problems: list[str] = []
    n_heads = n_assert = n_judged = n_no_col = n_green = 0
    for i, raw in enumerate(lines):
        m = _HEADING_RE.match(raw.strip())
        if not m:
            continue
        n_heads += 1
        level = len(m.group(1))
        head = m.group(2).strip()
        if not any(w in head for w in HEADING_LIVE_ASSERTIONS):
            continue
        n_assert += 1
        j = i + 1
        while j < len(lines):
            hm = _HEADING_RE.match(lines[j].strip())
            if hm and len(hm.group(1)) <= level:
                break
            j += 1
        tbl_rows = [k for k in range(i + 1, j)
                    if is_table_row(lines[k].strip()) and not RE_SEP.match(lines[k].strip())]
        if not tbl_rows:
            continue                      # 纯叙述节 ⇒ 不判（宁可漏判也不误伤）
        n_judged += 1
        no_col = not any(k in hdr_at for k in range(i + 1, j))
        if no_col:
            n_no_col += 1
        if any(k in live_at for k in range(i + 1, j)):
            n_green += 1
            continue                      # 节内确实还有活状态 ⇒ 标题成立
        problems.append(
            "L%d 标题写着「%s…」，但该节 L%d–L%d 的 %d 行表格里**一条活状态行都没有**（活状态 = 第一把"
            "尺子按状态列判出的那批）⇒ 标题会把接手的人带向错误的下一步。%s"
            % (i + 1, head[:44], i + 2, j, len(tbl_rows),
               "⚠ 而且该节的表头**没有状态列** ⇒ 它的落地状态本来就在尺子外面：出路只有两条——"
               "把状态写进可定位的状态列（让第一把尺子接手），或把标题改成与实况一致。"
               if no_col else "改法：把标题里的活状态断词按实况改成 ✅ / ◑，或删掉。"))
    return problems, {"headings": n_heads, "assertions": n_assert, "judged": n_judged,
                      "no_state_col": n_no_col, "green": n_green}


# ============================================================================
# 第四把尺子：组标题里的「N 条开着 ‖ N 条已闭[合环]索引」⇄ 该组表**状态列**数出来的行数
# （2026-11-06 §227 加 · 台账 A-21 / A-24 同族）
# ============================================================================
# 为什么现在加：§226 把整理版 §一 A 组那张接进尺子之后，「4 条开着」这句**第一次变得可核**——而"可核"
# 不等于"核过"。同一形状已踩过两次：A 组标题里那句「1 条开着：A-8」是 §192 之前的旧说法，§199 靠人工现量
# 才订正；§220 又发现这类过期藏在**标题行**，而第一把尺子只扫表格状态列看不见它。⇒ 这次让它机器判。
# ⚠ 覆盖面诚实口径（本通道最大的风险是把"不可核"读成"通过"）：
#   · 组标题有计数句而该组表**没有状态列** ⇒ **判红**（不是跳过）：这正是 §226 量到的"面外"那一族；
#   · 组标题没有这两种计数句 ⇒ 不判：D「5 条已落地索引」‖ E「六条全部转为」‖ F「七条全部落地」是**第三种
#     措辞**，收进来等于改判据去迁就文案，方向错（§206 那条"判据宽了会把正常写法判红"的反向）；
#   · 一条计数句都没命中 ⇒ **判红**（面塌），同 §213「0 命中 = 没扫」。
RE_GROUP_HEAD = re.compile(r"^####\s+([A-Z])[.\s]")
RE_CLAIM_OPEN = re.compile(r"\*\*\s*(\d+)\s*条开着")
RE_CLAIM_DONE = re.compile(r"(\d+)\*{0,2}\s*条已闭[合环](?:留作)?索引")
RE_CLAIM_COND = re.compile(r"\*\*(\d+)\s*条(?:仍是)?条件触发")
COND_MARK = "\U0001F441"   # 条件触发 / 不排期那一族的**专用标记**（不是"没打标记"的残差）
#: 「是否已归类」允许**子串兼容**的最小编号长度（A-27）：短于此只准全等 —— 否则 `A` 会被 `A-9` 兜住。
SHORT_ID_FULL_EQ = 2

MIN_GROUP_CLAIMS = 5      # 现取 = A(开着+闭环) ‖ B(开着+闭合) ‖ C(闭合+条件触发) 共 6 条 ⇒ 掉到 5 以下就是面塌


def _group_table(lines: "list[str]", start: int):
    """取组标题之后**本节内第一张**「表头 + 分隔行」形状的表 ⇒ `(表头行下标, 表头格)`；遇同级/更高级标题即停。"""
    level = len(re.match(r"^(#+)", lines[start]).group(1))
    i = start + 1
    while i < len(lines):
        hm = re.match(r"^(#+)\s", lines[i])
        if hm and len(hm.group(1)) <= level:
            return None
        if is_table_row(lines[i].strip()) and i + 1 < len(lines) and RE_SEP.match(lines[i + 1].strip()):
            return i, cells(lines[i].strip())
        i += 1
    return None


def group_count_findings(text: str) -> "tuple[list[str], dict]":
    """组标题的计数句 ⇄ 状态列行数。返回 `(判红句, 覆盖读数)`——读数把**比了几条**一起打印（汇总行必须说清了没清）。"""
    lines = text.split("\n")
    problems: "list[str]" = []
    n_groups = n_claims = n_cmp = n_nocol = 0
    for i, head in enumerate(lines):
        if not RE_GROUP_HEAD.match(head.strip()):
            continue
        n_groups += 1
        claims: "list[tuple[str, int]]" = []
        mo = RE_CLAIM_OPEN.search(head)
        if mo:
            claims.append(("开着", int(mo.group(1))))
        md = RE_CLAIM_DONE.search(head)
        if md:
            claims.append(("已闭环索引", int(md.group(1))))
        mc = RE_CLAIM_COND.search(head)
        if mc:
            claims.append(("条件触发", int(mc.group(1))))
        if not claims:
            continue
        n_claims += len(claims)
        shown = " ‖ ".join("%s=%d" % c for c in claims)
        tbl = _group_table(lines, i)
        if tbl is None:
            problems.append("L%d 组标题写着计数句（%s），但该节里没有「表头 + 分隔行」形状的表 ⇒ 无从对账"
                            % (i + 1, shown))
            continue
        hdr_i, hdr = tbl
        col = status_col_index(hdr)
        if col is None:
            n_nocol += 1
            problems.append("L%d 组标题写着「%s」，而该组表（表头在 L%d）**没有状态列** ⇒ 这些计数无法机器核"
                            % (i + 1, shown, hdr_i + 1)
                            + "。出路只有两条：给这张表补状态列（让第四把尺子接手），或把标题里的计数句改成不承诺数字的说法"
                              "——不许留着计数句又让下一班以为有人核过。")
            continue
        live = done = other = eye = 0
        j = hdr_i + 2
        while j < len(lines) and is_table_row(lines[j].strip()):
            cs = cells(lines[j].strip())
            state = cs[col] if len(cs) > col else ""
            if COND_MARK in state:
                eye += 1
            if any(w in state for w in LIVE_WORDS):
                live += 1
            elif any(w in state for w in DONE_WORDS):
                done += 1
            else:
                other += 1
            j += 1
        got = {"开着": live, "已闭环索引": done, "条件触发": eye}
        for name, want in claims:
            n_cmp += 1
            if got[name] != want:
                problems.append("L%d 组标题写「%d 条%s」，而该组表的状态列**现数**是 活 %d ‖ 已闭环 %d ‖ 条件触发 %d ‖ 三者皆非 %d"
                                " ⇒ 差 %d 条（状态列 = 第 %d 列「%s」；口径与第一把尺子一致：出现活词算开着、"
                                "只出现已闭环词算闭环、条件触发**只认专用标记 %s**；"
                                "三者皆非的残差单列出来，防止\"漏打标记\"被当成条件触发行）"
                                % (i + 1, want, name, live, done, eye, other, abs(got[name] - want),
                                   col, hdr[col], COND_MARK))
    cov = {"groups": n_groups, "claims": n_claims, "compared": n_cmp, "no_state_col": n_nocol}
    if n_claims < MIN_GROUP_CLAIMS:
        problems.append("第四把尺子覆盖面塌：只命中 %d 条计数句（下限 %d）⇒ 标题判式或措辞变了，本通道已看不见现行口径"
                        "（**不可读成通过**，同 §213「0 命中 = 没扫」）" % (n_claims, MIN_GROUP_CLAIMS))
    return problems, cov


def selftest() -> int:
    """合成台账判别力自检：证明「漏归类会响」「正文里的状态词不命中」「观察行/归档段不判红」「改回去会复绿」。"""
    tmp = tempfile.mkdtemp(prefix="ledger_selftest_")
    path = os.path.join(tmp, "TODO.md")
    io.open(path, "w", encoding="utf-8", newline="\n").write(SELFTEST_TEXT)
    checks: list[tuple[str, bool]] = []
    rc, cov, hits, missing, n_tables = evaluate(io.open(path, encoding="utf-8").read())
    ids = {m["id"] for m in missing}
    checks.append(("状态列定位到 >=2 张表（明细 + 整理版）", cov["located"] >= 2))
    checks.append(("整理版表被数到（n_tables>=2：A 组 + D 组）", n_tables >= 2))
    checks.append(("未归类的 Z-99 被判红", "Z-99" in ids))
    checks.append(("已归类的 A-10 / W2-7 不判红", not ({"A-10", "W2-7"} & ids)))
    checks.append(("状态格 ✅、正文含「待拍板」的 B-7 完全不进活行", not any(h["id"] == "B-7" for h in hits)))
    checks.append(("批次行 M-3 只算混写、不判红", "M-3" not in ids))
    checks.append(("混写行仍被列出（W0-5 最初就是混写）", any(h["mixed"] for h in hits)))
    checks.append(("无编号观察行不判红（否则正常操作被判红）", "—" not in ids))
    checks.append(("**标题里带「已关闭」的活表不被排除**（§195 变异存活换来的这一格）", "QG-1" in ids))
    checks.append(("归档段（逐字保留）整段排除且计数进覆盖读数",
                   cov["history_skipped_tables"] >= 1 and not any(h["id"] == "61" for h in hits)))
    checks.append(("判红行的行号是文件绝对行号（>30 才证明不是段内偏移）",
                   all(m["row"] > 20 for m in missing)))
    rc_fixed, *_ = evaluate(SELFTEST_TEXT.replace(
        "| Z-99 | 没归类却挂着活词的 | P1 | ⏳ 待维护者拍板 |",
        "| Z-99 | 没归类却挂着活词的 | P1 | ✅ 已闭合 |").replace(
        "| QG-1 | 标题里出现「已关闭」二字，但这张表**不是**归档段 | ⏳ 待拍板 |",
        "| QG-1 | 标题里出现「已关闭」二字，但这张表**不是**归档段 | ✅ 已闭合 |"))
    checks.append(("把 Z-99 与 QG-1 都改成已闭合 ⇒ 复绿（判据不是恒真）", rc_fixed == 0))
    rc_empty, cov_empty, *_ = evaluate("没有任何表格的文本")
    checks.append(("一张表都没有 ⇒ 判红而不是静默放行", rc_empty == 1 and cov_empty["located"] == 0))
    checks.append(("文件不存在 ⇒ rc=2（不当通过）", main(["--file", os.path.join(tmp, "不存在.md")]) == 2))
    # —— 第三把尺子（§220）：标题断言 ⇄ 节内实况（口径 = 第一把尺子的命中集）。四格 ——
    _head = "### 1.1x Wave X（升级路线）—— W-1~W-2 **全部 ⏳ 待办 · 未开工**\n"
    _hdr = "| # | 事项 | 优先级 ‖ 状态 |\n|---|---|---|\n"
    _all_done = _hdr + "| W-1 | 甲 | P1 ‖ ✅ **已落地（§1）** |\n| W-2 | 乙 | P1 ‖ ✅ **已落地（§2）** |\n"
    _one_live = _hdr + "| W-1 | 甲 | P1 ‖ ⏳ 待办 |\n| W-2 | 乙 | P1 ‖ ✅ **已落地（§2）** |\n"
    # Wave 3 原形：状态写在**没有状态列**的表里 ⇒ 第一把尺子看不见 ⇒ 标题断言无人核对
    # ⚠ §268：本样本的表头原先是 `| # | 事项 | 优先级 |` —— 而「优先级」自 §268 起进了
    #   `EXTENDED_HEADER_KEYS`（第二段列名）⇒ 它**不再是"无状态列"的样本**了。
    #   ⇒ 换成 `备注`（两段白名单里都没有），才继续代表"这张表根本没有状态列"这一形态。
    #   这是「判据变宽 ⇒ 样本失效」的正确维护动作，不是为了让自检变绿而迁就判据。
    _no_col = ("### 1.1y Wave Y —— W-3~W-4 **全部 ⏳ 待办 · 未开工**\n"
               "| # | 事项 | 备注 |\n|---|---|---|\n"
               "| W-3 | 丙 | P1 ‖ ✅ **已落地（§3）** |\n")
    for _name, _sample, _want in (("全 ✅ 节 + 「未开工」标题", _head + _all_done, 1),
                                  ("反向对照：节内确有活状态", _head + _one_live, 0),
                                  ("表无状态列 + 「未开工」标题", _no_col, 1)):
        got = len(heading_state_findings(_sample, evaluate(_sample)[2])[0])
        checks.append(("%s ⇒ 判红 %d 处" % (_name, _want), got == _want))
    _hp2 = heading_state_findings(_no_col, evaluate(_no_col)[2])[0]
    checks.append(("「无状态列」那一格点名的是状态列缺失（不是让人去改标题措辞）",
                   len(_hp2) == 1 and "没有状态列" in _hp2[0]))
    checks.append(("标题有断言但该节没有表格 ⇒ 不误伤纯叙述小节",
                   heading_state_findings(_head + "正文说明，没有表。\n", [])[0] == []))
    hp, hcov = heading_state_findings(_head + _all_done, evaluate(_head + _all_done)[2])
    checks.append(("覆盖读数在打印里给得出（标题 / 断言 / 判定 / 无状态列 / 判绿 五个数）",
                   all(k in hcov for k in ("headings", "assertions", "judged", "no_state_col", "green"))
                   and hcov["judged"] == 1 and hcov["no_state_col"] == 0 and len(hp) == 1))
    _prose = _head + _all_done.replace(
        "| W-2 | 乙 | P1 ‖ ✅ **已落地（§2）** |",
        "| W-2 | 乙 | P1 ‖ ✅ **已落地（§2）** | 这一条没做的留给将来（正文里带活词）")
    checks.append(("**正文里的活词不救标题**（§220 第一版整行扫活词 ⇒ 被这种正文顶成假绿，实测）",
                   _prose != _head + _all_done
                   and heading_state_findings(_prose, evaluate(_prose)[2])[0] != []))

    # —— 第四把尺子（§227）：组标题计数句 ⇄ 状态列行数。五格 + 一面塌 ——
    _gc = ("## 〇之二 · 测试\n"
           "#### A. **甲组**（**2 条开着：X-1 ◑ ‖ X-2 ⏳** ‖ 1 条已闭环索引：X-3）\n"
           "| # | 状态 | 事项 |\n|---|---|---|\n"
           "| X-1 | ◑ | 甲 |\n| X-2 | ⏳ | 乙 |\n| X-3 | ✅ | 丙 |\n"
           "#### B. **乙组**（**1 条开着：Y-1** ‖ 2 条已闭合留作索引：Y-2 / Y-3 ‖ **2 条仍是条件触发**）\n"
           "| # | 状态 | 事项 |\n|---|---|---|\n"
           "| Y-1 | ⛔ | 丁 |\n| Y-2 | ✅ | 戊 |\n| Y-3 | 已定调 | 己 |\n"
           "| Y-4 | 👁 | 庚 |\n| Y-5 | 👁 | 辛 |\n")
    gp, gc = group_count_findings(_gc)
    checks.append(("第四把尺子：计数与状态列一致 ⇒ 0 判红 ‖ 比了 5 条（含条件触发）",
                   gp == [] and gc["claims"] == 5 and gc["compared"] == 5 and gc["groups"] == 2))
    g1, _ = group_count_findings(_gc.replace("**2 条开着", "**3 条开着", 1))
    checks.append(("标题把 2 写成 3 ⇒ 判红并给出现数", len(g1) == 1 and "现数" in g1[0] and "差 1 条" in g1[0]))
    g2, _ = group_count_findings(_gc.replace("| X-2 | ⏳ |", "| X-2 | ✅ |", 1))
    checks.append(("状态格里把一条开着的改成已闭环（标题不动）⇒ **两句计数同时红**（开着差 1 ‖ 闭环差 1）",
                   len(g2) == 2 and all("差 1 条" in x for x in g2)))
    g6, _ = group_count_findings(_gc.replace("| Y-5 | 👁 |", "| Y-5 | ⏳ |", 1))
    checks.append(("条件触发少一行（把 👁 改成活词）⇒ 「条件触发」与「开着」两句同时红",
                   len(g6) == 2 and any("条件触发" in x for x in g6)))
    g3, _ = group_count_findings(_gc.replace("| # | 状态 | 事项 |\n|---|---|---|\n| X-1",
                                             "| # | 备注 | 事项 |\n|---|---|---|\n| X-1", 1))
    checks.append(("该组表没有状态列 ⇒ 判红且点名「没有状态列」（**不可读成跳过**）",
                   len(g3) == 1 and "没有状态列" in g3[0]))
    g4, _ = group_count_findings(_gc.replace("#### B. **乙组**（**1 条开着：Y-1** ‖ 2 条已闭合留作索引：Y-2 / Y-3 ‖ **2 条仍是条件触发**）",
                                             "#### B. **乙组**（5 条已落地索引 · 明细见别处）", 1))
    checks.append(("第三种措辞（「已落地索引」）**不收** ⇒ 不判、也不误红（判据不迁就文案）",
                   len(g4) == 1 and "覆盖面塌" in g4[0]))
    g5, _ = group_count_findings("## 〇之二\n#### Z. **丙组**（没有承诺数字的标题）\n"
                                 "| # | 状态 | 事项 |\n|---|---|---|\n| Z-1 | ✅ | 甲 |\n")
    checks.append(("一条计数句都没有 ⇒ 面塌判红（下限 %d），不静默放行" % MIN_GROUP_CLAIMS,
                   any("覆盖面塌" in x for x in g5)))

    # —— 第一把尺子的**编号身份**（§246 · A-27）：短编号只准全等。三格各自会红 ——
    _idb = SELFTEST_TEXT.replace(
        "| A-10 | 已归类的那条 | P1 | ⏳ 待拍板 |",
        "\n".join(["| A-10 | 已归类的那条 | P1 | ⏳ 待拍板 |",
                    "| A | 单字母编号（§240 那一案的形状） | P1 | ⏳ 待拍板 |",
                    "| W2-7③ | 带后缀的长编号，只能靠子串对上名册 | P2 | ⏳ 待拍板 |"]))
    _rc_idb, _cov_idb, _hits_idb, _miss_idb, _ = evaluate(_idb)
    _ids_idb = {m["id"] for m in _miss_idb}
    _cls_idb = ledger_classified(_idb)[0]
    checks.append(("面外单字母编号 `A` 挂着活词 ⇒ **判红**（旧口径被子串兜住、这就是 A-27 的病）",
                   "A" in _ids_idb))
    checks.append(("长编号 `W2-7③` 仍靠子串兼容归上 ⇒ 不判红，**且它确实不在名册里**（证明承重的是子串而不是全等）",
                   "W2-7③" not in _ids_idb and "W2-7③" not in _cls_idb))
    _rc_idb2, *_ = evaluate(_idb.replace("| A | 单字母编号（§240 那一案的形状） | P1 | ⏳ 待拍板 |",
                                         "| A | 单字母编号（§240 那一案的形状） | P1 | ✅ 已闭合 |")
                            .replace("| Z-99 | 没归类却挂着活词的 | P1 | ⏳ 待维护者拍板 |",
                                     "| Z-99 | 没归类却挂着活词的 | P1 | ✅ 已闭合 |")
                            .replace("| QG-1 | 标题里出现「已关闭」二字，但这张表**不是**归档段 | ⏳ 待拍板 |",
                                     "| QG-1 | 标题里出现「已关闭」二字，但这张表**不是**归档段 | ✅ 已闭合 |"))
    checks.append(("把那条单字母编号改成已闭合（连同 Z-99/QG-1）⇒ 复绿 ⇒ 这格不是恒真", _rc_idb2 == 0))

    # —— 【§268 · A-21 改判】**两段式列识别**：扩展列只在原口径找不到时才生效 ——
    #    这两格把"为什么不能合并成一串白名单"钉死：合并式会让原来靠「状态」列判的表
    #    改用**右边的**「结果」列 ⇒ 判据被稀释（§268 实测：命中从 21 掉回 20）。
    _ext_only = ("## 〇之二 · 测试\n"
                 "#### A. **甲组**（**1 条开着：X-1 ⏳**）\n"
                 "| # | 事项 | 落点 |\n|---|---|---|\n"
                 "| X-1 | 甲 | ⏳ 未做 |\n")
    _hit_ext = [h for h in evaluate(_ext_only)[2] if h["id"] == "X-1"]
    checks.append(("只有「落点」列的表：活行**也命中**（第二段扩展列生效；旧口径这里是 0 命中）",
                   len(_hit_ext) == 1))
    _dilute = ("## 〇之二 · 测试\n"
               "#### A. **甲组**（**1 条开着：X-1 ⏳**）\n"
               "| # | 状态 | 事项 | 结果 |\n|---|---|---|---|\n"
               "| X-1 | ✅ 已闭环 | 甲 | ⏳ 未做 |\n")
    _hit_dil = [h for h in evaluate(_dilute)[2] if h["id"] == "X-1"]
    checks.append(("有「状态」列时**不被右边的「结果」列稀释**（第一段优先 ⇒ 命中 0；合并式会误判 1）",
                   len(_hit_dil) == 0))

    checks.append(("默认台账路径在场且指向 records/TODO.md（注入旧路径必红；§508）",
                   os.path.isfile(TODO) and os.path.basename(os.path.dirname(TODO)) == "records"
                   and os.path.basename(TODO) == "TODO.md"))
    ok = True
    for name, res in checks:
        print("  %-6s %s" % ("PASS" if res else "FAIL", name))
        ok = ok and bool(res)
    print("----- _ledger_open_markers --selftest：%s（%d 格）-----"
          % ("PASS" if ok else "FAIL", len(checks)))
    return 0 if ok else 1


def main(argv=None) -> int:
    """命令行入口：默认扫 `records/TODO.md`；`--selftest` 跑判别力自检；`--file` 换台账。"""
    ap = argparse.ArgumentParser(prog="_ledger_open_markers.py",
                                 description="台账活状态行扫描（整理待办用；按需手跑、不进门禁）")
    ap.add_argument("--file", default=TODO, help="台账文件（默认 records/TODO.md）")
    ap.add_argument("--selftest", action="store_true", help="跑合成台账的判别力自检")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not os.path.isfile(args.file):
        print("  台账文件不存在：%s ⇒ 不判（rc=2，别当成通过）" % args.file)
        return 2
    raw = io.open(args.file, "rb").read()
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    rc, cov, hits, missing, n_tables = evaluate(text)
    disk = disk_claim_findings(text, ROOT)
    heads, head_cov = heading_state_findings(text, hits)
    gp, gcov = group_count_findings(text)
    rc = rc or (1 if disk else 0) or (1 if heads else 0) or (1 if gp else 0)
    for line in render(cov, hits, missing, n_tables, os.path.relpath(args.file, ROOT).replace(os.sep, "/")):
        print(line)
    print("  标题行断言对账（§220）：扫标题 %d 行 ‖ 含活状态断言 %d 处 ‖ 进入判定（节内有表）%d 处 ‖ "
          "其中表无状态列 %d 处 ‖ 被活状态顶住（判绿）%d 处 ‖ 判红 %d 处"
          % (head_cov["headings"], head_cov["assertions"], head_cov["judged"],
             head_cov["no_state_col"], head_cov["green"], len(heads)))
    for d in disk:
        print("  🔴 %s" % d)
    print("  组计数对账（§227）：组标题 %d 个 ‖ 计数句 %d 条 ‖ 逐条比了 %d 条 ‖ "
                  "其中所在表无状态列 %d 个 ‖ 判红 %d 处"
                  % (gcov["groups"], gcov["claims"], gcov["compared"], gcov["no_state_col"], len(gp)))
    for x in gp:
        print("  🔴 %s" % x)
    for h in heads:
        print("  🔴 %s" % h)
    if missing or disk or heads or gp:
        print("----- 结果：FAIL ⇒ 活状态行未归类 / 语义级过期 / 标题断言与节内实况相反 / 组计数不符或不可核 -----"
              + ("" if not missing else "（文件行 %s）" % "、".join(str(m["row"]) for m in missing)))
    elif rc == 1:
        print("----- 结果：FAIL ⇒ 扫描面失效（状态列表或整理版表数为 0）-----")
    else:
        print("----- 结果：PASS（活状态行都已被整理版归类；◻/👁 只列出不判红）-----")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
