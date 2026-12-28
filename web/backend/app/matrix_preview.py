"""matrix 模式下曲线预览的扫描与取值纯函数（C-3/E14 自 api/templates.py 拆出）。

独立成模块的原因：``api/templates.py`` 是行数预算闸的受管模块，矩阵有界流式扫描
（≤401 条保留行 + 精确 ``dataRowCount``）让表格/曲线两条路径的扫描口径分开；
这里只放不依赖 Flask 的解析/扫描/取值函数，路由与载荷组装仍留在 templates.py。
"""
from __future__ import annotations

from typing import Any, Callable


def _scan_matrix_window_impl(ws: Any, start: int,
                            parse_header: Callable[[list[str]], tuple[dict[int, str], Any, Any, list[str]]],
                            max_scan: int = 50000) -> dict[str, Any]:
    """matrix 模式专用**有界流式扫描**实现（C-3 / E14）。

    与 ``_scan_preview_window`` 共用表头口径（窗口前 10 行内非空格最多的一行），但
    不再把最多 5 万行 × 全列物化进 ``grid``：表头冻结后只保留至多 401 条有效数据行，
    其余行继续流式计数（``dataRowCount`` 仍为真实行数，超限文案不变）。
    表头解析函数由调用方注入（``api/templates.py`` 保持既有导入/登记面）。
    """
    header_row: list[str] = []
    header_idx = 0
    grid: list[list[str]] = []
    scanned = 0
    truncated = False
    total_data_rows = 0
    point_col = None
    header_point = ""
    frozen = False

    def _is_data(cells: list[str]) -> bool:
        return (point_col is not None and point_col < len(cells)
                and bool(cells[point_col]) and cells[point_col] != header_point)

    for i, row in enumerate(ws.iter_rows(min_row=start + 1, values_only=True)):
        if i >= max_scan:
            truncated = True
            break
        cells = ["" if c is None else str(c).strip() for c in row]
        scanned += 1
        if i < 10:
            if sum(1 for c in cells if c) > sum(1 for c in header_row if c):
                header_row, header_idx = cells, start + i + 1
            if any(cells):
                grid.append(cells)
            if i == 9:
                _dc, pc, _ic, _ig = parse_header(header_row)
                point_col = pc
                header_point = (header_row[point_col]
                                if point_col is not None and point_col < len(header_row) else "")
                total_data_rows = sum(1 for r in grid if _is_data(r))
                frozen = True
            continue
        if not frozen:
            if any(cells):
                grid.append(cells)
            continue
        if _is_data(cells):
            total_data_rows += 1
            if total_data_rows <= 401:
                grid.append(cells)
    if not frozen:
        _dc, point_col, _ic, _ig = parse_header(header_row)
        header_point = (header_row[point_col]
                        if point_col is not None and point_col < len(header_row) else "")
        total_data_rows = sum(1 for r in grid if _is_data(r))
    return {
        "grid": grid, "headerRow": header_row, "headerIdx": header_idx,
        "scannedRows": scanned, "windowRows": scanned, "truncated": truncated,
        "dataRowCount": total_data_rows,
    }


def _matrix_data_rows(grid: list[list[str]], header_row: list[str],
                      point_col: int) -> list[list[str]]:
    """有效数据行：测点列非空，且不等于表头自身（表头被重复写进数据区时不算一行）。"""
    header_point = header_row[point_col] if point_col < len(header_row) else ""
    return [r for r in grid
            if point_col < len(r) and r[point_col] and r[point_col] != header_point]


def _rows_to_points(data_rows: list[list[str]], point_col: int,
                    col_of_date: dict[str, int], initial_col: Any) -> list[dict]:
    """逐行取值 → 曲线点（**按测点去重，保留首条**；非数字 → None，不抛也不编造 0）。"""
    points_out: list[dict] = []
    seen_point: set[str] = set()
    for r in data_rows:
        pid = r[point_col] if point_col < len(r) else ""
        if not pid or pid in seen_point:
            continue
        seen_point.add(pid)
        values: dict[str, float | None] = {}
        for iso, ci in col_of_date.items():
            v = r[ci] if ci < len(r) else ""
            try:
                values[iso] = float(str(v).replace(",", "")) if v else None
            except ValueError:
                values[iso] = None
        initial = None
        if initial_col is not None and initial_col < len(r) and r[initial_col]:
            try:
                initial = float(str(r[initial_col]).replace(",", ""))
            except ValueError:
                initial = None
        points_out.append({"id": pid, "initial": initial, "values": values})
    return points_out
