# -*- coding: utf-8 -*-
"""T1「本次 → 上次」预平移的纯判定与列读写 helper（从 ``core/run_shift.py`` 抽出）。

包含：宏闸门布尔判定、列块读写、``_prefill_shift_sheet``（与 JSA
``_mfShiftCurrentToPrevious`` 同源）、恢复目标/单列恢复、值比较与表头定位。
宏后恢复计划与计算模式治理留在 ``run_shift.py`` 以保留 ``_disk_log`` 打桩面。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from monitor_tool.core.macro_columns import (
    CUR_HEADER_PREFIXES,
    PREV_HEADER_PREFIXES,
    header_pairs,
)

# 宏侧三个步骤入口的表名匹配模式（macro.js：AddVerticalDisplacementColumn /
# AddWaterLevelColumn / AddHorizontalDisplacementColumn 的 findSheetsByPattern）。
# 预平移只动这些表——名字不匹配的表宏根本不会处理，动它就是改用户数据。
_MACRO_STEP_NAME_PATTERNS = ("垂直位移", "水平位移", "坑外水位")
# 宏侧「是否允许执行列追加」的全局闸门键（JSA：MF_IsEnabled() 读 ENABLE_MONITOR_FILL；
# 四步 runStep 各读一个 BATCH_*）。预平移必须与这些闸门同源，否则会出现
# 「宏整段跳过、Python 却平移了」⇒「上次」列永久停在错值且无报错（Cody 2026-10-18 审查）。
# ⚠ 不含 BATCH_WEATHER：天气步骤只查天气、不追加日期列，与平移无关；把它算进来
# 会在"只关天气"时无谓地放弃提速（实测模板里 BATCH_STRUCTURE 由补丁补建，默认 true）。
_GATE_KEYS = ("ENABLE_MONITOR_FILL", "BATCH_DISPLACEMENT_V", "BATCH_DISPLACEMENT_H",
              "BATCH_WATER_LEVEL", "BATCH_STRUCTURE")
# 宏 _mfShiftCurrentToPrevious 的表头配对前缀（去掉前缀后剩余文本相等才配对）。
# 📌 **单一真源在 `core/macro_columns.py`**（2026-10-20 抽出）：A 层切片②
#    也要"按表头定位本期新列"⇒ 两边共用同一份实现 ⇒ 不再是"同一语义两处"。
_CUR_HEADER_PREFIXES = CUR_HEADER_PREFIXES
_PREV_HEADER_PREFIXES = PREV_HEADER_PREFIXES


def _macro_flag(v: Any) -> bool:
    """**逐字对齐 JSA** 的布尔判定，不得放宽。

    JSA 原文：
      `getVal(key, "true")` → 值若为 null/undefined/'' **返回默认 "true"**；
      随后 `.toString().toLowerCase() === "true"`。

    因此：空值 ⇒ True；其余必须**恰好**是 "true"（大小写不敏感，**不 trim**）。
    ⚠ 不能接受 "1"/"是"/"on"/" true "：那会让 Python 认为"宏会执行"而实际宏整段
    跳过 ⇒ Python 平移了、宏没平移 ⇒「上次」列永久错值（Cody 2026-10-18 审查）。
    """
    if v is None:
        return True
    s = v if isinstance(v, str) else str(v)
    if s == "":
        return True
    return s.lower() == "true"


def _read_col_block(ws: Any, r1: int, c: int, r2: int) -> list:
    """一次数组读一列（r1..r2），**保证返回长度恰为 (r2-r1+1)**（空 -> None）。

    两段式：先 `Range.Value2` 批量读，形状/长度不符或抛错则退回逐格 `.Cells`。
    长度必须**保证**而不是"读到几个算几个"：调用方用 `zip` 配对两列写回，
    一旦一侧短了，`zip` 会**静默截断** ⇒ 只平移前几行（半平移），且新列的
    LET 已按新基线重算 ⇒ 那一列永久错值（Cody 2026-10-18 审查指出）。
    """
    n = r2 - r1 + 1
    if n <= 0:
        return []
    try:
        v = ws.Range(ws.Cells(r1, c), ws.Cells(r2, c)).Value2
    except Exception:  # noqa: BLE001 - 批量读不可用即退回逐格
        v = None
        bulk_ok = False
    else:
        bulk_ok = True
    if bulk_ok:
        if v is None:
            return [None] * n
        if not isinstance(v, (list, tuple)):
            # 单格标量：只有 n==1 才合法
            return [v] if n == 1 else _read_col_cells(ws, r1, c, r2)
        out = []
        for row in v:
            if isinstance(row, (list, tuple)):
                out.append(row[0] if row else None)
            else:
                out.append(row)
        if len(out) == n:
            return out
        return _read_col_cells(ws, r1, c, r2)
    return _read_col_cells(ws, r1, c, r2)


def _read_col_cells(ws: Any, r1: int, c: int, r2: int) -> list:
    """逐格读一列（回退路径）。异常**向上抛**——读不到盘绝不当成空值。"""
    return [ws.Cells(r, c).Value2 for r in range(r1, r2 + 1)]


def _write_col_block(ws: Any, r1: int, c: int, values: list) -> None:
    """一次数组写一列（N×1 二维数组；一维数组会被 WPS 静默填成同值，故必须二维）。"""
    r2 = r1 + len(values) - 1
    ws.Range(ws.Cells(r1, c), ws.Cells(r2, c)).Value2 = [[v] for v in values]


def _write_cell(ws: Any, r: int, c: int, v: Any) -> None:
    """逐格写一格（数组写失败时的回退路径，与宏的 `ws.Cells(r, pc).Value2 = v` 同语义）。"""
    ws.Cells(r, c).Value2 = v


@dataclass
class _ShiftRestoreTarget:
    """一对「本次→上次」列在**预平移前**的两侧快照（供宏后校正 / 失败回滚）。

    为什么需要它（2026-10-20 真机双轨闸实证）
    ----------------------------------------
    「本次时间/本次日期」这类列的公式是 `=上次+1`：预平移先写「上次=本次」，
    随后的显式 Calculate 会把「本次」推进一天；宏在 MANUAL 下再平移一次时，
    推进后的「本次」又被写进「上次」⇒ **「上次」比正确值多走一期**（实测
    支撑轴力 25 格：运行前本次 2021-12-18 → 运行后上次 2021-12-19）。
    ⇒ 宏结束后必须按**预平移前**的快照把「上次」列校正回来；宏失败时则整体
    回滚（否则会留下"上次=本次"而宏没有追加新列的半成品）。

    ⚠ **列定位必须按表头文本，不能用快照里的列号**：宏追加日期列时是**插入**
    一列（实测 支撑轴力 max_col 31→32，右侧所有列号 +1）⇒ 宏后按旧列号写会
    落到错列（实测误写 894 格，还改掉了「变化速率」的公式）。``prev_header``
    是预平移时与该列配对的**原始表头字符串**，宏后用它重新定位（同名多列取
    最后一列，与宏的配对语义一致）。

    字段：``prev_before`` / ``cur_before`` 与数据行一一对应（行 2 起）。
    """

    ws: Any
    prev_header: str
    prev_col_before: int
    prev_before: list
    cur_before: list


def _prefill_shift_sheet(ws: Any, plan: list | None = None) -> bool:
    """对单表预演宏的「本次→上次」平移（**与 JSA `_mfShiftCurrentToPrevious` 同源**）。

    ``plan`` 非空时，每对列在写入前把两侧快照追加进去（供
    ``_restore_shift_plan`` 在宏后校正/回滚）；不传则完全不额外读盘
    （既有单测与"只看平移本身"的调用保持原行为）。


    **同源依据（2026-10-20 实测比对）**：把模板 JSA 里的
    `_mfShiftCurrentToPrevious` 抽出来逐条对（`tools/template_macro.py` /
    `core/template_patch.py::_read_bin_js` + `brace_extract`），两侧规则如下：

    | 维度 | 宏（JSA） | 本函数 |
    |---|---|---|
    | 配对 | 表头以「本期/本次」开头取 `substring(2)` 为 key，`cur[key]`；以「上期/上次」开头取 `prev[key]`；key 相同才配对 | 同（`_CUR_HEADER_PREFIXES` / `_PREV_HEADER_PREFIXES` + 后缀相等） |
    | 读 | **先整列快照**「本次」再写（两段式：避免写行 2 后公式链变化） | 同（`nb` 先读全列，再写） |
    | 写 | 只写「本次」**非空**的行；**源为空 ⇒ 绝不碰目标格**（目标格可能带公式，写回缓存值会毁掉公式） | 同（本函数） |
    | 批量 | 头部**连续非空段**一次二维数组写；数组写失败（合并单元格等）整段回退逐格；其余非空行逐格写 | 同（本函数） |
    | 相同 | 宏**没有**「值相等就跳过」的判断 ⇒ 照样写（写相同值同样触发一次重算） | 同（旧版的「相同不写」优化已删） |
    | 表头 | **只认字符串**；**不 trim**（`h.substring(2)`，带空格即不配 / 带尾空格须两侧一致） | 同（本函数） |
    | 空表 | `maxRow < 2` 跳过 | 同 |

    ⚠ **修掉的两处真实同源缺陷（2026-10-20）**：
      ① 旧版把「本次」列为空的行也写了一遍（写回旧的「上次」**缓存值**）⇒
         **把目标格里的公式换成了静态值**（宏明确不写这些格）；
      ② 旧版对表头 `str().strip()`，会把宏不认的 `" 本次高程"` 认成一对 ⇒
         多平移宏不会动的列。
    该路径**自 2026-10-20 起已启用**（`T1_MACRO_MANUAL_ENABLED = True`；按 M6 更正过时表述）——
    一旦偏离宏的语义就会造成「上次」列错值/公式被毁 ⇒ 下面这些语义必须**逐条对齐宏**。
    """
    ur = ws.UsedRange
    ncol = (ur.Column or 1) + (ur.Columns.Count or 1) - 1
    nrow = (ur.Row or 1) + (ur.Rows.Count or 1) - 1
    if ncol < 2 or nrow < 2:
        return False
    hdr = ws.Range(ws.Cells(1, 1), ws.Cells(1, ncol)).Value2
    if not isinstance(hdr, (list, tuple)):
        hdr = [[hdr]]
    row1 = hdr[0] if hdr and isinstance(hdr[0], (list, tuple)) else hdr
    # 【与宏逐字同源】配对口径已抽到 ``core/macro_columns.py``（**单一真源**）：
    #   只认**字符串**表头；**不 trim**（" 本次高程" 不配对、"本次高程 " 的 key
    #   带尾空格并只与同样带尾空格的「上次… 」配对）；key 取前缀后的后缀；
    #   **同名多列取最后一列**（宏的 `cur[key] = i` 覆盖赋值语义）。
    #   ⚠ 旧实现曾 `strip()` 表头 ⇒ 会把宏不认的 `" 本次高程"` 认成一对
    #     ⇒ 多平移宏不会动的列（2026-10-20 已修，见本函数 docstring）。
    pairs = header_pairs(row1)
    did = False
    for c_col, p_col, p_hdr in pairs:
        # 两段式（与宏同源）：**先整列快照**「本次」，再写「上次」——
        # 写行 2 后「本次」列的公式链可能变化（=Y$2/=X2+1 这类）⇒ 逐行实时读会把
        # 「已滚动的本次」再滚一次 ⇒ 上次=本次 ⇒ 速率分母归零 ⇒ #DIV/0!（E08b）。
        nb = _read_col_block(ws, 2, c_col, nrow)
        if not nb:
            continue
        if plan is not None:
            # 先读「上次」原值再写（回滚要用）。⚠ 顺序不能反：写完再读拿到的是新值。
            # prev_header 是宏后重新定位该列的唯一依据（宏会插入日期列 ⇒ 列号会变）。
            pb = _read_col_block(ws, 2, p_col, nrow)
            plan.append(_ShiftRestoreTarget(ws=ws, prev_header=p_hdr,
                                            prev_col_before=p_col,
                                            prev_before=pb, cur_before=list(nb)))
        # 头部**连续非空段**（与宏的 _ssN 同口径）⇒ 一次二维数组写（省 COM 往返）
        head = 0
        while head < len(nb) and nb[head] is not None:
            head += 1
        if head:
            try:
                _write_col_block(ws, 2, p_col, nb[:head])
            except Exception:  # noqa: BLE001 - 数组写失败（合并单元格等）⇒ 整段回退逐格
                for i in range(head):
                    _write_cell(ws, 2 + i, p_col, nb[i])
            did = True
        # 其余行：逐格写，且**源为空 ⇒ 绝不碰目标格**
        # （目标格可能带公式；写回缓存值会毁掉公式 ⇒ 宏明确不写这些格）。
        for i in range(head, len(nb)):
            v = nb[i]
            if v is None:
                continue
            _write_cell(ws, 2 + i, p_col, v)
            did = True
    return did


def _same_cell_value(a: Any, b: Any) -> bool:
    """两个单元格值是否"同一个值"（浮点留 1e-9 余量；日期/文本按等值）。

    注意**不能**用双限差那种宽容差：这里要抓的是"日期被多推了一期"
    （差值 = 1 天），容差放宽只会放过真错。
    """
    if a is None or b is None:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-9
    return a == b


def _write_cell_runs(ws: Any, col: int, cells: list[tuple[int, Any]]) -> None:
    """把 ``[(行号, 值)]`` 按**连续行**分组写：优先二维数组，失败回退逐格。

    校正的脏格通常只占少数行；分组后常见情况是一次数组写（回滚时是整段），
    既避免逐格 COM 往返，也保持与预平移/宏相同的写入形态。
    """
    i = 0
    n = len(cells)
    while i < n:
        j = i
        while j + 1 < n and cells[j + 1][0] == cells[j][0] + 1:
            j += 1
        run = cells[i:j + 1]
        try:
            _write_col_block(ws, run[0][0], col, [v for _r, v in run])
        except Exception:  # noqa: BLE001 - 数组写失败（合并单元格等）⇒ 整段回退逐格
            for r, v in run:
                _write_cell(ws, r, col, v)
        i = j + 1


def _find_col_by_header(ws: Any, header: str) -> int | None:
    """在表头行按**原始文本精确匹配**定位列；同名多列取**最后一列**。

    ⚠ 不能在宏后沿用预平移时的**列号**：宏追加日期列是**插入**一列（实测
    支撑轴力 max_col 31→32、右侧所有列号 +1）⇒ 按旧列号写会落到错列
    （真机实测把日期写进「变化速率」并毁掉公式，误写 894 格）。
    同名取最后一列 = 宏 `prev[key] = i` 的赋值语义（后者覆盖前者）。
    """
    ur = ws.UsedRange
    ncol = (ur.Column or 1) + (ur.Columns.Count or 1) - 1
    if ncol < 1:
        return None
    hdr = ws.Range(ws.Cells(1, 1), ws.Cells(1, ncol)).Value2
    if not isinstance(hdr, (list, tuple)):
        hdr = [[hdr]]
    row1 = hdr[0] if hdr and isinstance(hdr[0], (list, tuple)) else hdr
    found = None
    for i, v in enumerate(row1, start=1):
        if isinstance(v, str) and v == header:
            found = i
    return found


def _restore_one_target(t: _ShiftRestoreTarget, *, macro_ok: bool) -> int:
    """校正/回滚一对列，返回实际写入的格数。

    判据（与 T1 的 A1 不变量同源：运行后「上次」== 运行前「本次」）：
      · 宏成功：源非空的行 ⇒ 期望 = **运行前**「本次」；源为空的行走宏不会写，
        但若因重算"长出"了值而被宏写了，恢复运行前「上次」（宏在 AUTO 下不写这些格）。
      · 宏失败：只回滚预平移真正写过的行（源非空）⇒ 期望 = 运行前「上次」，
        让随后（AUTO）的宏看到与改前完全一致的基线。
    只写**与期望不同**的格；空快照（两侧都无值）不产生任何写。
    """
    cur = t.cur_before
    prev = t.prev_before
    col = _find_col_by_header(t.ws, t.prev_header)
    if col is None:
        # 宏可能删列/改表头：此时写任何列都是猜 ⇒ 明确判失败，由调用方响亮留痕。
        raise RuntimeError("宏后找不到表头「%s」（列被删除或改名）" % t.prev_header)
    post = _read_col_block(t.ws, 2, col, 1 + len(cur))
    dirty: list[tuple[int, Any]] = []
    for i, (c_val, p_val) in enumerate(zip(cur, prev)):
        if c_val is None:
            if not macro_ok or p_val is None:
                continue
            want = p_val
        else:
            want = c_val if macro_ok else p_val
        have = post[i] if i < len(post) else None
        if not _same_cell_value(have, want):
            dirty.append((2 + i, want))
    if dirty:
        _write_cell_runs(t.ws, col, dirty)
    return len(dirty)
