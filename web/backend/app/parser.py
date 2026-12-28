"""上传文件的真实解析（openpyxl，不需要 WPS）。

只做三件**可判定**的事，所有数字都来自文件本身，不做估算：
  1. 识别候选监测数据表（排除下划线辅助表 / 配置表 / 天气表）
  2. 统计记录条数（表头行以下的非空数据行）
  3. 统计必填列缺失数与超阈值记录数

为什么不复用 ``template_recog``：它面向**模板汇总表**（含配置表区块、内容指纹判定），
而上传件是现场原始数据表，版面不同。硬套会把识别规则混在一起，反而更难解释。
两者职责边界：模板识别走 template_recog（见 validator.py），上传件解析走本模块。
"""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from .config import DEFAULT_THRESHOLD_MM
from .semantic_fields import (
    FIELD_LABELS,
    HEADER_SYNONYMS,
    HEADER_TOKENS,
    SEMANTIC_FIELDS,
)

MAX_ROWS = 5000          # 单表扫描上限，防超大文件把 Web 进程拖死
HEADER_SCAN_ROWS = 6     # 表头最多出现在前 6 行

# 语义列（date/point/value）的身份、中文名与识别词表统一由 semantic_fields 提供
# —— 单一事实源（此前在 parser / api / validator / 前端各写一份，属分叉形态）。
# 上面的 import 是**再导出**：既保证「定义只有一处」，又不破坏既有引用面
# （api/datasets 取 parser.HEADER_TOKENS；特性守卫与表征测试锚定 parser.HEADER_SYNONYMS）。

# 【P3 整改 2026-10-11】原写死 `EXCLUDE_EXACT = {"_WeatherConfig", "天气查询", "配置表"}`，
# 与本轮「表名单一事实源」的方向矛盾：用户把天气/配置表**改名**后，这里就不再排除，
# 该表会被当成监测数据表计入 records（上传件解析统计虚高）。改为**按内容指纹**排除，
# 与 core 侧 detect_data_sheets / 宏侧 MF_IsAuxSheet 同一思路：认内容，不认表名。
# 保留一份"兜底已知名"仅用于在**指纹不可用**（表为空/无表头）时仍能排除常见情形。
EXCLUDE_EXACT_FALLBACK = {"_WeatherConfig", "天气查询", "配置表"}


def _looks_like_aux_sheet(ws, name: str,
                          tokens: tuple[str, ...]) -> bool:
    """该表是否是"非监测数据表"（配置表 / 天气表 / 空表）。

    判据（全部基于内容，不依赖表名）：
      · 表为空（无任何非空单元格）→ 辅助/残留
      · 前若干行找不到任何"数据列同义词"（``tokens``：内置表 + **用户已学到的**
        列名 + 用户精确指认的列名）→ 不是监测数据表

    ⚠ ``tokens`` 必须包含**已学习**的列名：用户在 remap 里教过「观测日期 / 测杆号」
    之后，后续上传的同名表要能被认成数据表。若这里只用内置窄表，学习闭环会被
    本函数挡掉（表现为"教过了但后续上传仍报缺列"——正是它本该修的那个缺陷）。

    读不到任何单元格（权限/格式异常）时**不排除**（宁可多算也不漏算）。
    """
    if name.startswith("_"):
        return True
    if not tokens:
        return False
    try:
        hit = False
        for row in ws.iter_rows(min_row=1, max_row=12, values_only=True):
            cells = [_norm(c) for c in row]
            if not any(cells):
                continue
            for c in cells:
                low = c.lower()
                if any(tok in c or tok in low for tok in tokens):
                    hit = True
                    break
            if hit:
                break
        return not hit
    except Exception:
        return False


def _merged_synonyms(tables: list[dict[str, tuple[str, ...]]]) -> dict[str, tuple[str, ...]]:
    """多张同义词表按键合并（内置表在前、客户表追加去重）。"""
    out: dict[str, tuple[str, ...]] = {}
    for t in tables:
        for k, v in (t or {}).items():
            out[k] = tuple(out.get(k, ())) + tuple(v)
    return out


def _norm(cell: Any) -> str:
    return "" if cell is None else str(cell).strip()


def _pick_header(first_rows: list[list[str]],
                 extra_tokens: dict[str, tuple[str, ...]] | None = None) -> tuple[int, dict[str, int]]:
    # extra_tokens：客户在列映射中人工指认过、被系统**记住**的现场列名（P0-2/P1-5 闭环）——
    # 学过的列名下次上传直接自动识别，无需再次手动映射。
    tokens_by_key: dict[str, tuple[str, ...]] = dict(HEADER_TOKENS)
    for key, extra in (extra_tokens or {}).items():
        if key in tokens_by_key and extra:
            tokens_by_key[key] = tuple(tokens_by_key[key]) + tuple(extra)
    best_idx: int = -1
    best: dict[str, int] = {}
    for i, cells in enumerate(first_rows):
        hit: dict[str, int] = {}
        for key, tokens in tokens_by_key.items():
            for ci, cell in enumerate(cells):
                low = cell.lower()
                if any(t.lower() in low for t in tokens):
                    hit[key] = ci
                    break
        if len(hit) > len(best):
            best, best_idx = hit, i
    return best_idx, best


def _scan_sheet(ws: Any, column_map: dict[str, str] | None = None,
                extra_tokens: dict[str, tuple[str, ...]] | None = None) -> dict[str, Any]:
    # 一次性物化（有上限）：read_only 工作表的游标只能单向走一遍，
    # 而"先在前几行里找表头、再统计表头以下的行"天然需要回头。
    buf: list[list[str]] = []
    truncated = False
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i >= MAX_ROWS:
            truncated = True
            break
        buf.append([_norm(c) for c in row])

    if not buf:
        return {"headerRow": 0, "matchedColumns": {}, "records": 0, "values": [], "rows": 0,
                "truncated": False, "pointIds": [], "headers": []}

    header_idx, header = _pick_header(buf[:HEADER_SCAN_ROWS], extra_tokens)
    if header_idx < 0:
        header_idx, header = 0, {}
    # 2026-09-25 客户评审 P1-5 列映射：用户把实际表头**精确指认**为语义列时，
    # 覆盖 token 自动识别（自动识别有词表盲区，现场导出的列名千差万别）。
    if column_map:
        headers_row = buf[header_idx] if 0 <= header_idx < len(buf) else []
        by_text: dict[str, int] = {}
        for ci, h in enumerate(headers_row):
            if h.strip() and h.strip() not in by_text:
                by_text[h.strip()] = ci
        for key, col_name in column_map.items():
            if key in HEADER_TOKENS and isinstance(col_name, str) and col_name.strip() in by_text:
                header[key] = by_text[col_name.strip()]

    records = 0
    values: list[float] = []
    point_ids: list[str] = []
    value_col = header.get("value")
    point_col = header.get("point")
    for cells in buf[header_idx + 1:]:
        if not any(cells):
            continue
        records += 1
        if value_col is not None and value_col < len(cells) and cells[value_col]:
            try:
                values.append(abs(float(cells[value_col].replace(",", ""))))
            except ValueError:
                pass
        if point_col is not None and point_col < len(cells) and cells[point_col]:
            point_ids.append(cells[point_col])

    headers = buf[header_idx] if 0 <= header_idx < len(buf) else []
    return {"headerRow": header_idx + 1, "matchedColumns": header,
            "records": records, "values": values, "rows": len(buf),
            "pointIds": point_ids, "headers": headers,
            # ⚠ 必须上报：超过扫描上限的截断若不说，统计数字会被当成全量（2026-09-25 测试）
            "truncated": truncated}


def _collect_aux_tokens(column_map: dict[str, str] | None,
                        extra_tokens: dict[str, tuple[str, ...]] | None,
                        extra_synonyms: dict[str, list[str]] | None) -> tuple[str, ...]:
    """辅助表判定用的**全部**同义词（去重、保序）。

    必须是本次生效的全集：内置 ``HEADER_SYNONYMS`` + ``extra_synonyms``（客户表）
    + ``extra_tokens``（用户 remap 学到的）+ ``column_map``（被精确指认的列名）。
    少了后两者，用户"教过一次"的表会被判成辅助表而排除 —— 直接击穿「教过就自动认」。
    """
    all_tokens: list[str] = []
    for table in (HEADER_SYNONYMS, extra_synonyms or {},
                  extra_tokens or {}, column_map or {}):
        for vals in table.values():
            if isinstance(vals, str):
                vals = (vals,)
            for v in vals or ():
                v = _norm(v)
                if v:
                    all_tokens.append(v)
    return tuple(dict.fromkeys(all_tokens))


def _pick_candidates(wb: Any, sheets: list[str],
                     aux_tokens: tuple[str, ...]) -> list[str]:
    """挑出「可能是监测数据表」的工作表名（保持 sheets 原序）。

    排除三取一：下划线前缀 / 兜底已知名 / 按内容判定的辅助表。
    ⚠ 辅助表判定读不到单元格时返回 False（不排除），故**不会**因读取失败而丢表。
    """
    return [n for n in sheets
            if not (n.startswith("_")
                    or n in EXCLUDE_EXACT_FALLBACK
                    or _looks_like_aux_sheet(wb[n], n, aux_tokens))]


def _aggregate(scanned: list[dict[str, Any]],
               threshold_mm: float) -> dict[str, Any]:
    """把逐表扫描结果汇成上传事实（跨表联合口径）。

    · ``missing`` 跨**全部**表联合判定：任一张表认到该语义列就不算缺
      （改成逐表各判会把整体误记成缺列）；
    · ``overLimit`` 判定是 **``>=``**（含边界）—— 改成 ``>`` 会静默少统计一条；
    · ``headers`` 取**第一张有表头的数据表**（依赖 sheets 顺序）。
    """
    records = sum(s["records"] for s in scanned)
    missing = sum(1 for key in HEADER_TOKENS
                  if not any(key in s["matchedColumns"] for s in scanned))
    point_ids: list[str] = []
    for s in scanned:
        point_ids.extend(s["pointIds"])
    return {
        "records": records,
        "missing": missing,
        # 含边界（>=）：阈值恰好等于某条读数时那条**算超限**
        "over_limit": sum(1 for s in scanned for v in s["values"]
                          if v >= threshold_mm),
        "numeric": sum(len(s["values"]) for s in scanned),
        "point_ids": point_ids,
        "headers": next((s["headers"] for s in scanned if s["headers"]), []),
    }


def _suggest_columns(headers: list[str], scanned: list[dict[str, Any]],
                     missing: int,
                     extra_synonyms: dict[str, list[str]] | None
                     ) -> dict[str, str]:
    """列映射自动建议：仅在「有缺列且表头可得」时给出（否则返回 {}）。

    · 评分表 = ``HEADER_SYNONYMS`` + ``extra_synonyms``（**不含** ``extra_tokens``
      —— 那条路已由 ``_pick_header`` 的自动识别兜住）；
    · 只在**未被占用**的列里挑，且一个列**不得**同时建议给两个语义列：
      没有占位规则的话，同一列会被推荐给 date 与 value，用户确认后两列指向同一列，
      数据映射直接错。故宁可不建议，也不重复。
    """
    if not (missing and headers):
        return {}
    matched_cols = {ci for s in scanned for ci in s["matchedColumns"].values()}
    available = [(ci, h) for ci, h in enumerate(headers)
                 if h.strip() and ci not in matched_cols]
    used: set[int] = set()
    syn_tables = [HEADER_SYNONYMS]
    if extra_synonyms:
        syn_tables.append({k: tuple(v) for k, v in extra_synonyms.items() if v})
    out: dict[str, str] = {}
    for key, syns in _merged_synonyms(syn_tables).items():
        if any(key in s["matchedColumns"] for s in scanned):
            continue
        best_ci, best_h, best_score = None, None, 0
        for ci, h in available:
            if ci in used:
                continue
            low = h.lower()
            score = 0
            for syn in syns:
                if low == syn.lower():
                    score = 100
                    break
                if syn.lower() in low or low in syn.lower():
                    score = max(score, 50 + min(len(syn), 10))
            if score > best_score:
                best_ci, best_h, best_score = ci, h, score
        if best_h is not None and best_ci is not None:
            out[key] = best_h
            used.add(best_ci)
    return out


def _build_notes(candidates: list[str], sheets: list[str],
                 scanned: list[dict[str, Any]], agg: dict[str, Any],
                 threshold_mm: float) -> list[str]:
    """用户可见文案（3 条固定骨架 + 可选截断告警）。

    骨架不得在重构中丢失：界面上「识别了几张表 / 哪列缺 / 超限多少」全靠它。
    """
    # 表头匹配一览按语义列单源遍历（新增第四条列时文案自动带上，无需改本函数）
    match_line = "表头匹配：" + " / ".join(
        FIELD_LABELS[k] + ("有" if any(k in s["matchedColumns"] for s in scanned) else "缺")
        for k in SEMANTIC_FIELDS)
    notes = [f"识别数据表 {len(candidates)} 张（共 {len(sheets)} 张工作表）", match_line]
    if agg["numeric"]:
        notes.append(f"解析到 {agg['numeric']} 个数值记录，"
                     f"其中 ≥{threshold_mm:.1f} mm 的 {agg['over_limit']} 条")
    else:
        notes.append("未在累计值列解析到数值，超限统计按 0 计")
    # 截断必须摊在明面上：否则 20 万行的文件会被统计成"4999 条"，看着像真的
    truncated = [n for n, s in zip(candidates, scanned) if s.get("truncated")]
    if truncated:
        notes.append(
            f"⚠ 以下工作表超过单表扫描上限 {MAX_ROWS} 行，"
            f"上述统计仅覆盖前 {MAX_ROWS} 行（不代表全量）："
            + "、".join(truncated[:5])
            + (f"等 {len(truncated)} 张" if len(truncated) > 5 else ""))
    return notes


def parse_uploaded(path: Path, threshold_mm: float = DEFAULT_THRESHOLD_MM,
                   column_map: dict[str, str] | None = None,
                   extra_tokens: dict[str, tuple[str, ...]] | None = None,
                   extra_synonyms: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """解析上传的工作簿，返回结构化事实 + 可读结论。

    本函数原先是一段 133 行 / 圈复杂度 63 的单体（ADR-6 的典型形态）。
    2026-10-15 按**编排段**下沉为四个纯函数（`_collect_aux_tokens` / `_pick_candidates`
    / `_aggregate` / `_suggest_columns`）+ `_build_notes`，本体只留编排。
    **纯结构改动，无任何行为变更** —— 等价性由 ``web/backend/tests/test_parser_characterization.py``
    （26 条特征化测试，实测覆盖本模块 94%）把关：拆分前后该文件全绿，且向源码
    注入 6 处行为回归（``>=`` 改 ``>``、``MAX_ROWS`` 口径、missing 跨表改逐表、
    辅助表退回认表名、去掉 used 占位、吞掉扫描异常）能稳定判红。

    ``threshold_mm``：超限统计阈值。**调用方应显式传入设置值**
    （api._threshold_mm(store)）—— 用户改过 validationRules.thresholdMm 后，
    统计必须跟着变；本默认只兜底「没人传」的直调场景（2026-10-03 口径修复）。
    ``column_map``：用户在界面上把实际表头**精确指认**为语义列（date/point/value），
    用于现场导出列名五花八门、token 自动识别覆盖不到的场景（2026-09-25 客户评审 P1-5）。
    """
    import openpyxl

    # ADR-3-lazy: 仅在解析工作簿前做 zip 规模闸，按需导入避免加载期依赖
    from .xlsx_limits import check_zip_limits

    # 【2026-12-25 审查轮】解压前先按 zip 元数据设闸（防压缩炸弹把进程内存打爆）
    check_zip_limits(str(path))
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        sheets = list(wb.sheetnames)
        aux_tokens = _collect_aux_tokens(column_map, extra_tokens, extra_synonyms)
        candidates = _pick_candidates(wb, sheets, aux_tokens)
        scanned = [_scan_sheet(wb[n], column_map, extra_tokens) for n in candidates]

        agg = _aggregate(scanned, threshold_mm)
        return {
            "sheets": sheets,
            "dataSheets": candidates,
            "records": agg["records"],
            "missingColumns": agg["missing"],
            "overLimit": agg["over_limit"],
            "numericValues": agg["numeric"],
            # 测点台账比对的原材料：pointIds 是"测点编号"列的**真实单元格值**；
            # 台账未导入时 unmatchedPoints 恒 0（无法比对，不臆造数字）。
            "pointIds": agg["point_ids"],
            "headers": agg["headers"],
            "columnMapped": bool(column_map),
            # 列映射自动建议（仅在有缺失列且表头可得时给出；界面预填，用户确认）
            "suggestedMap": _suggest_columns(agg["headers"], scanned,
                                             agg["missing"], extra_synonyms),
            "notes": _build_notes(candidates, sheets, scanned, agg, threshold_mm),
            "sheetCount": len(scanned) or 1,
        }
    finally:
        with contextlib.suppress(Exception):   # finally 清理：close 失败不得覆盖主流程的真实返回值/异常
            wb.close()
