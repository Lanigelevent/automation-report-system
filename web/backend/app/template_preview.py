# -*- coding: utf-8 -*-
"""模板数据快照的窗口化扫描纯函数（2026-12-31 自 api/templates.py 抽出，纯搬移）。

``_scan_preview_window`` 只读工作表行迭代（尾部视图/前向分页双语义）；
``api/templates.py`` 再导出同名符号，测试与路由入口不变。
"""
from __future__ import annotations

from typing import Any


def _scan_preview_window(ws: Any, start: int, rows_wanted: int,
                         max_scan: int = 50000,
                         tail_mode: bool | None = None) -> dict[str, Any]:
    """窗口化扫描工作表。

    【P2-b 修复 2026-10-11】区分「尾部视图」与「前向分页」两种窗口语义，并补齐
    分页定位字段。

    缺陷形态：原实现对窗口内非空行一律做 deque 弹出（``kept.pop(0)``），永远返回
    窗口的**最后** N 行。对默认视图（"最近怎么样"）是对的，但对分页是**结构性不可
    翻页**：窗口尾部锚定在窗口末端，调用方无论把 start 改成多少，返回的都是同一批
    尾部行。朴素分页方（``start += rows``）会静默跳过每页前 N 行，而响应里没有任何
    字段能让他发现（无 totalRows / nextStart / hasMore）。

    修复口径（**默认行为逐字节不变**）：
      · ``tail_mode=True``（**未传** ``start`` 参数时的既有默认）：返回窗口末尾
        N 行 —— 产品口径「最新追加的日期列在表尾，客户关心的是最近怎么样」，一字未改。
      · ``tail_mode=False``（**显式传了** ``start``，含 ``start=0``）：返回从该行起
        的**前** N 行，并给出 ``nextStart``/``hasMore``/``firstRow``/``lastRow``，
        使「自顶向下逐页取全表」不重不漏。

    ⚠ 为何用"参数是否出现"而非 start 值来分派：若把 tail 语义绑在 ``start == 0``
    上，调用方就**永远无法从第 0 行开始前向翻页**（第 0 行只能走 tail 分支），
    全表分页从第一页起就是残缺的。改成"缺省 ⇒ 尾部、显式 ⇒ 前向"后，两种需求
    互不干扰，且缺省路径与历史逐字节一致。

    另：``iter_rows(min_row=start+1)`` 让 start **真正减少扫描量**（原实现只是
    ``continue`` 跳过，仍从第 1 行迭代，``?start=999999`` 要解析整张表）。
    """
    if tail_mode is None:
        tail_mode = (start == 0)
    grid: list[list[str]] = []          # 窗口内全部非空行（matrix 模式需要）
    kept: list[list[str]] = []          # 展示行
    header_row: list[str] = []
    header_idx = 0
    scanned = 0
    truncated = False
    first_kept_row = 0                  # 返回块的首行（1 起始绝对行号），0 = 未命中
    last_kept_row = 0
    has_more = False                    # 前向模式下"还有未返回的非空行"
    for i, row in enumerate(ws.iter_rows(min_row=start + 1, values_only=True)):
        if i >= max_scan:
            truncated = True
            break
        abs_row = start + i + 1          # 1 起始的绝对行号
        cells = ["" if c is None else str(c).strip() for c in row]
        scanned += 1
        if i < 10 and sum(1 for c in cells if c) > sum(1 for c in header_row if c):
            header_row, header_idx = cells, abs_row
        if any(cells):
            grid.append(cells)
            if tail_mode:
                kept.append(cells)
                if not first_kept_row:
                    first_kept_row = abs_row
                if len(kept) > rows_wanted:
                    kept.pop(0)
                    first_kept_row += 1
                # 尾部视图：最后一次 append 即为表尾，last_kept_row 取最新
                last_kept_row = abs_row
            elif len(kept) < rows_wanted:
                if not first_kept_row:
                    first_kept_row = abs_row
                kept.append(cells)
                last_kept_row = abs_row   # 只记**真正进入返回块**的行
            else:
                # 展示行已填满，又遇到一行非空 ⇒ 后面还有数据
                has_more = True
                # ⚠ 此处**不能**更新 last_kept_row：它必须停在返回块的最后一行，
                #   否则 nextStart 会跳到"已扫描到的最后一行"，整段未返回的行被吞掉。
    if truncated:
        has_more = True
    return {
        "grid": grid, "kept": kept, "headerRow": header_row,
        "headerIdx": header_idx,
        "scannedRows": scanned, "windowRows": scanned, "truncated": truncated,
        "firstRow": first_kept_row, "lastRow": last_kept_row,
        # 前向分页的续取起点 = **最后一条已返回的行**（1 起始）转成 0 起始游标：
        # 下一轮 start=last_kept_row ⇒ min_row=last_kept_row+1，恰好接在返回块之后，
        # 不重不漏。（用 start+scanned 会跳过一整段未返回的行。）
        # 尾部视图没有"下一页"可言（返回的已是表尾），nextStart 如实给 None，
        # 而不是给一个会让调用方"以为能翻页"的值。
        "nextStart": (None if tail_mode
                      else (last_kept_row if last_kept_row else start + scanned)),
        "hasMore": has_more,
        "tailMode": tail_mode,
    }
