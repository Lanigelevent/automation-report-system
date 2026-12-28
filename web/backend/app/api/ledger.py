"""测点台账文件导入（客户评审 P0-2 强化：xlsx/csv/txt 一键入台账）。

【2026-10-30 · §144 W2-3③】从 ``api/system.py`` **原样搬出**（逻辑零改动）。
为什么单独成模块：本域的核心风险是**不可信客户文件解析**（CSV 公式注入），
信任边界与「系统信息 / 设置」这类本机配置端点完全不同；混在一个 900 行模块里
很难只盯着这条不可信输入链 review。

⚠ ``_is_formula_like`` 是**本域内**的单一判据（xlsx / csv / txt 三分支共用）。
导出侧的 ``_csv_safe``（见 ``api/system.py``）是「生成文件」方向，与这里方向相反、
口径**有意不同**（导出侧还要防制表符前缀）。
"""
from __future__ import annotations

import os
from typing import Any

from flask import request

from .. import config
from .blueprint import bp
from .common import _err, _mask_paths, _ok

# --------------------------------------------------------------------------- #
# 测点台账文件导入
# --------------------------------------------------------------------------- #
# 公式前缀（CSV 公式注入的经典载荷）。**模块级单一真值源**：导入侧的 CSV 与
# TXT 两个分支共用它，导出侧另见 `_csv_safe`（那是"生成的文件"侧，方向相反）。
# 【E8】原先这个判定**内联在 CSV 分支里**、TXT 分支没有 ⇒ 同一语义两种语序：
# 同一份台账，换个扩展名就多出一条注入路径。判据只有一份 ⇒ 不会再漂。
_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _is_formula_like(cell: Any) -> bool:
    """该单元格是否以**公式前缀**开头（台账内容来自客户文件、不可信）。

    命中即**跳过**（不消毒）：一个合法的测点编号不会以这些前缀开头
    （`-` 开头的负数编号也不存在）。

    ⚠ 与导出侧 `_csv_safe` 的差别（**有意**不同，不是漏项）：导出侧还要防
    **制表符**前缀（那是 Excel 的另一种触发方式）；导入侧**沿用 CSV 分支的
    原有口径**（只判 ``= + - @``），不改动既有行为。
    """
    if not isinstance(cell, str):
        return False
    s = cell.strip().strip('"')
    return bool(s) and s[:1] in _FORMULA_PREFIXES


def _ledger_points_from_xlsx(raw: bytes) -> tuple[list[str], str]:
    """从 .xlsx 字节里取点号列。返回 ``(点号清单, 说明)``。

    列识别有优先级：表头行含「测点/编号」的列**直接胜出**（header_seen），
    否则取「非空命中率最高」的列并**如实说明**（`note` 会回显给用户）——
    猜列不告诉用户，等于让人不知道台账是从哪一列来的。

    ⚠【§121 轮 · P2-4】**整行跳过**含公式前缀的行（与 CSV/TXT 分支**同一判据**
    ``_is_formula_like``）—— 台账内容来自**客户文件、不可信**；不消毒而是跳过
    （一个合法的测点编号不会以 ``= + - @`` 开头）。
    ⚠ **此前 xlsx 分支从不调用该判据** ⇒ 同一份台账，**换个扩展名就多出一条注入路径**
    （``=HYPERLINK(...)`` 直进台账 ⇒ 之后被回填/导出就会在 WPS/Excel 里求值）。
    ⇒ 与文本分支**同口径**（判据只有一份 ⇒ 不会再漂）。
    """
    import io as _io

    import openpyxl

    points: list[str] = []
    note = ""
    # ADR-3-lazy: 仅在导入台账 xlsx 时校验 zip 规模
    from ..xlsx_limits import check_zip_limits

    check_zip_limits(_io.BytesIO(raw))
    wb = openpyxl.load_workbook(_io.BytesIO(raw), read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        best_col, best_hits, header_seen = None, -1, False
        grid: list[list[str]] = []
        for row in ws.iter_rows(values_only=True):
            grid.append(["" if c is None else str(c).strip() for c in row])
        # ⚠ 载荷行整行剔除（表头行保留：它只用于识别「测点/编号」列）
        if grid:
            grid = [grid[0]] + [r for r in grid[1:]
                                if not any(_is_formula_like(c) for c in r)]
        # 表头行含「测点/编号」的列优先；否则取非空命中率最高的列
        for ci in range(min(12, max((len(r) for r in grid), default=0))):
            hits = sum(1 for r in grid[1:] if ci < len(r) and r[ci])
            if any(ci < len(r) and ("测点" in r[ci] or "编号" in r[ci]) for r in grid[:1]):
                best_col, header_seen = ci, True
                break
            if hits > best_hits:
                best_col, best_hits = ci, hits
        if best_col is not None:
            start = 1 if header_seen else 0
            points = [r[best_col] for r in grid[start:] if best_col < len(r) and r[best_col]]
            note = ("已按表头「测点/编号」列识别" if header_seen
                    else "未见表头标记，已取命中率最高列")
    finally:
        wb.close()
    return points, note


def _ledger_points_from_text(raw: bytes, ext: str) -> tuple[list[str], str]:
    """从 .csv / .txt 字节里取点号。返回 ``(点号清单, 说明)``。

    ⚠ **两个分支都跳过**含公式前缀单元格的**整行**：这几个前缀在 WPS/Excel 里会被
    当公式求值，台账内容来自客户文件、不可信 —— 跳过而不是消毒，因为一个合法的
    测点编号不会以它们开头（`-` 开头的负数编号也不存在）。

    【E8 修复 2026-10-19】原先**只有 CSV 分支**跳过、TXT 分支不跳 ⇒ 同一语义
    两种语序（同一份台账，换个扩展名就多了一条注入路径）。现把判定提成模块级
    ``_is_formula_like``，**两分支共用**（判据只有一份 ⇒ 不会再漂）。

    ⚠ 为什么是「**整行**跳过」而不是「逐格跳过」：载荷里带逗号时会被切碎 ——
    CSV 侧 csv.reader 把 `=HYPERLINK("http://x","pwn")` 切成 ``=HYPERLINK("http://x"``
    与 ``pwn")``，TXT 侧按逗号切同理。**尾巴片段**（`pwn)`）不以公式前缀开头 ⇒
    逐格判会把它当编号收进清单（它构不成公式，不构成注入，但那是**垃圾数据进了
    台账**）。⇒ 整行判定才真正封住：**任一格是公式前缀 ⇒ 整行是载荷行**。
    （代价：像 `CX-01,-1` 这种"一半干净"的行会被整行丢掉 —— 这是**有意的**：
    脏值说明该行来自不可信内容，宁可整行不收，也不让半可信的行进台账。）
    """
    points: list[str] = []
    text = raw.decode("utf-8-sig", "replace")
    if ext == ".csv":
        import csv as _csv
        import io as _io

        # csv.reader 产出的行恒为 str 列表；行变量改名避免与 xlsx 分支的元组行 row
        # 复用同名（mypy 按首用推断）
        for csv_row in _csv.reader(_io.StringIO(text)):
            if any(_is_formula_like(c) for c in csv_row):
                continue
            for cell in csv_row:
                c = cell.strip().strip('"')
                if c:
                    points.append(c)
    else:
        for line in text.splitlines():
            cells = line.replace(";", ",").replace("，", ",").split(",")
            if any(_is_formula_like(c) for c in cells):
                continue
            for cell in cells:
                c = cell.strip()
                if c:
                    points.append(c)
    return points, ("已按每行/每格一个编号解析" if points else "未解析到编号")


@bp.post("/settings/ledger-import")
def settings_ledger_import():
    """解析上传的台账文件（.xlsx/.csv/.txt），返回去重后的测点编号清单。

    **只解析不保存** —— 清单回填到设置页的台账输入框，客户看过再点「保存台账」，
    与手输同一条确认路径。

    【2026-10-17 N2 拆分】cc19 → 两个解析器（xlsx / csv·txt）+ 本函数只留
    「大小闸门 + 分派 + 去重」。错误文案与 note 措辞逐字未动。
    """
    f = request.files.get("file")
    if not f or not f.filename:
        return _err("未收到文件（字段名应为 file）")
    ext = os.path.splitext(f.filename)[1].lower()
    # 大小前置检查（2026-10-03）：raw = f.read() 整体进内存，台账是编号清单
    # （设置侧 2 万点上限 ≈ 1MB 量级），10MB 已是数量级冗余；请求体总量另有
    # MAX_CONTENT_LENGTH 兜底，这里是台账语义的更细闸（超限几乎必然是选错文件）。
    f.seek(0, 2)
    _ledger_size = f.tell()
    f.seek(0)
    if _ledger_size > config.MAX_LEDGER_MB * 1024 * 1024:
        return _err(f"台账文件过大（> {config.MAX_LEDGER_MB:g} MB）：台账应为测点编号清单，"
                    "请确认没有选错文件", 413)
    raw = f.read()
    try:
        if ext == ".xlsx":
            points, note = _ledger_points_from_xlsx(raw)
        else:
            points, note = _ledger_points_from_text(raw, ext)
    except Exception as exc:
        return _err(f"台账文件解析失败：{_mask_paths(str(exc))}", 400)
    seen: dict[str, None] = {}
    for x in points:
        if x:
            seen.setdefault(x, None)
    return _ok({"points": list(seen)[:20000], "total": len(seen), "note": note})
