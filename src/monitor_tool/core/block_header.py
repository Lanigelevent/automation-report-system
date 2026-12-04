# -*- coding: utf-8 -*-
"""**双块表块头行**的定位与日期同步（§114/§115 轮 A3 · B 轨两个模块拆出来的自立体）。

为什么单独成模块（行数棘轮的规矩：「先做结构拆分，再显式上调预算」）
--------------------------------------------------------------------
双块表（如立柱水平位移）的块 2 有**自己的块头行**（A 列「方向」标签所在行）⇒
新列的日期必须**同时**写进那个块头行，否则块 2 的 ``_mfFindDateCol`` 恒 -1 ⇒
宏的自动填充会**再插一列** ⇒ 同一日期出现两列（真机取证见台账 §1.2c 与模板宏注释）。

本模块只做三件事，**职责单一**：
  ① :func:`direction_label_rows` —— 找出块头行（与宏 ``prof.blocks[].headerRow`` 同源）；
  ② :func:`write_block_header_dates` —— 把新日期**写进**各块头行（与宏 ``[BLOCK-HDR-V1]`` 同款）；
  ③ :func:`block_header_dates_ok` —— 验证各块头行**确实**拿到本期日期（填值侧的前置判据）。

⚠ **不重写宏的语义，只对齐它**：写法（序列号 + 数字格式 ``yyyy-mm-dd``）与宏的
``[BLOCK-HDR-V1]`` 逐条一致 ⇒ 两边表头**长得一样**。
⚠ **填值侧只验前提、不写**（写由插列侧负责）⇒ 前提不就位就**拒绝填**
（fail-closed，绝不交出一张半残的表）。

⚠ **单一真源**：§115 轮之前，这三段语义**内联在** ``core/column_insert.py``（写入）
与 ``core/column_prefill.py``（定位/校验）两处 ⇒ 本仓头号禁忌「同一语义两处实现」。
⇒ 现全部收口到本模块；那两个模块改为**导入调用**（外部引用零改动：同名再导出）。
"""
from __future__ import annotations

from typing import Any

#: 扫描 A 列「方向」标签时的行数上限（防幻影 UsedRange 拖死）。
#:
#: ⚠ 宏的 ``MF_DetectSheet`` 是**扫到 maxRow**；这里设上限是**性能兜底**
#:   （块头行都在表头附近，2000 行绰绰有余）⇒ 若真出现「标签在 2000 行之后」的
#:   版式，本模块会**误判成单块表** ⇒ 那种版式本来就超出本轮能力范围，
#:   真机对照会因「有值的行集合不一致」而判红（不会静默写坏）。
#: ⚠ **数值不得随意调小**：调小 ⇒ 更早误判成单块表 ⇒ 宏会**再插一列**（静默写坏）。
_MAX_SCAN_ROWS = 2000


def _column_values(block: Any, n: int) -> list[Any]:
    """把 COM 读回的一整块规整成**长度 n** 的一维列表（形状不符 ⇒ 补 None）。"""
    vals: list[Any] = []
    if isinstance(block, (list, tuple)):
        if block and isinstance(block[0], (list, tuple)):
            for row in block:
                vals.append(row[0] if row else None)
        else:
            vals = list(block)
    else:
        vals = [block]
    if len(vals) < n:
        vals = vals + [None] * (n - len(vals))
    return vals[:n]


def direction_label_rows(ws: Any) -> list[int]:
    """A 列里**含「方向」**文本的行号（1-based）⇒ 即各块的块头行。

    ⚠ 判据与宏**逐字对齐**：宏是 ``/方向/.test(a)``（**子串**匹配）
    ⇒ 这里用 ``"方向" in v``，**不要**改成「整格等于『方向』」。
    """
    try:
        used = ws.UsedRange
        nrow = (used.Row or 1) + (used.Rows.Count or 1) - 1
    except Exception:  # noqa: BLE001 - 读不到 ⇒ 当作「没有方向标签」
        return []
    nrow = min(int(nrow or 0), _MAX_SCAN_ROWS)
    if nrow < 1:
        return []
    try:
        block = ws.Range(ws.Cells(1, 1), ws.Cells(nrow, 1)).Value2
    except Exception:  # noqa: BLE001 - 读不到 ⇒ 当作「没有方向标签」
        return []
    vals = _column_values(block, nrow)
    return [i + 1 for i, v in enumerate(vals)
            if isinstance(v, str) and "方向" in v]


def is_double_block(ws: Any) -> bool:
    """这张表是不是**双块表**（A 列有「方向」标签 ⇒ 块 2 在下面、另有一行块头）。

    ⚠ **为什么必须判**：双块表的块 2 有**自己的块头行**
      （如立柱水平位移的行 47）⇒ 新列的日期必须**同时**写进块 2 的块头行
      （宏侧靠 ``[BLOCK-HDR-V1]`` 同步 + ``[BLOCK-HDR-RESTORE-V1]`` 回写两段代码）
      ⇒ 只写行 1 的话，块 2 认不出新日期 ⇒ 宏的自动填充会**再插一列** ⇒ 同一日期
      出现两列（真机取证见 ``docs/analysis/T2T3立项提案_20261020.md`` 与模板宏注释）。

    ✅ **【§114 轮 A3】现在不再「一律拒绝」**：
      · 插列侧（``core/column_insert.py::insert_date_column``）按宏的
        ``[BLOCK-HDR-V1]`` 把新日期**写进各块块头行**（:func:`write_block_header_dates`）
        ⇒ 块 2 认得出本期；
      · 填值前**验证前提**（:func:`block_header_dates_ok`）⇒ 前提不就位
        就**拒绝填**（fail-closed，不写半残表）。
    """
    return bool(direction_label_rows(ws))


def _same_date_value(a: Any, b: Any) -> bool:
    """两个格子的日期值是否**同一个**（数值序列号按容差比；其余严格相等）。

    ⚠ COM 可能把日期格返回成 ``datetime`` ⇒ 数值比不了 ⇒ 退回**等值**比。
    """
    if a is None and b is None:
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return a == b


def write_block_header_dates(ws: Any, col: int, serial: Any) -> tuple[bool, int, str]:
    """把新日期**写进各块块头行**（宏 ``[BLOCK-HDR-V1]`` 同款）。

    :param col: 新列的列号（1-based）
    :param serial: 新日期的**序列号**（与行 1 表头用**同一个**值 ⇒ 两处一致）
    :returns: ``(是否成功, 写了几行, 说明)``；
        非双块表 ⇒ ``(True, 0, "非双块表（无需块头行）")``；
        写失败 ⇒ ``(False, 已写行数, 失败原因)``（**如实报**，不静默）。
    ⚠ 写失败**必须让调用方知道**（否则块 2 静默认不出本期 ⇒ 半残表）。
    """
    rows = direction_label_rows(ws)
    if not rows:
        return True, 0, "非双块表（无需块头行）"
    done = 0
    for r in rows:
        try:
            cell = ws.Cells(r, col)
            cell.Value2 = serial
            try:
                cell.NumberFormat = "yyyy-mm-dd"
            except Exception:  # noqa: BLE001 - 数字格式失败不影响日期本身
                pass
        except Exception as exc:  # noqa: BLE001 - 写失败 ⇒ 如实报，不留半残
            return False, done, ("写块头行 %d 第 %d 列失败：%r" % (r, col, exc))
        done += 1
    return True, done, "已同步 %d 个块头行" % done


def block_header_dates_ok(ws: Any, target_col: int) -> tuple[bool, str]:
    """各块块头行是否已拿到**本期日期**（填值侧的**前置判据**）。

    ⚠ 本函数**只验前提、不写** ⇒ 前提由插列侧（:func:`write_block_header_dates`）保证，
      但这里**不假设、只验证** ⇒ 前提不就位就**拒绝填**（fail-closed）。

    :returns: ``(是否就位, 说明)``；非双块表 ⇒ ``(True, "非双块表（无需块头行）")``。
    """
    rows = direction_label_rows(ws)
    if not rows:
        return True, "非双块表（无需块头行）"
    try:
        head = ws.Cells(1, target_col).Value2
    except Exception as exc:  # noqa: BLE001 - 读不到 ⇒ 判不就位（fail-closed）
        return False, "读行 1 第 %d 列失败：%r" % (target_col, exc)
    for r in rows:
        try:
            v = ws.Cells(r, target_col).Value2
        except Exception as exc:  # noqa: BLE001
            return False, "读块头行 %d 第 %d 列失败：%r" % (r, target_col, exc)
        if not _same_date_value(v, head):
            return False, ("块头行 %d 的日期（%r）≠ 行 1 的日期（%r）⇒ 块 2 认不出本期"
                           " ⇒ 拒绝填（不写半残表）" % (r, v, head))
    return True, "块头行日期已就位（%d 行）" % len(rows)


__all__ = [
    "block_header_dates_ok",
    "direction_label_rows",
    "is_double_block",
    "write_block_header_dates",
]
