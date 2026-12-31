"""矩阵曲线预览的表头解析、有界扫描与载荷组装（自 ``api/templates.py`` 抽出）。"""
from __future__ import annotations

from typing import Any

from ..matrix_preview import (
    _matrix_data_rows,
    _rows_to_points,
    _scan_matrix_window_impl,
)
from .common import _err, _ok, _threshold_mm


def _parse_matrix_header(header_row: list[str]) -> tuple[dict[int, str], Any, Any, list[str]]:
    """矩阵表头 → ``(日期列, 测点列, 初始列, 被忽略的表头)``。

    识别顺序有讲究：**先认「测点/编号/点号」与「初始」，再认日期**——
    否则名为「测点编号 2020-08-01」这类表头会被抢先当成日期列。
    非法日历日期（如 2020-02-30）与认不出的表头一律进 ``ignored``：
    静默丢弃会让用户以为数据丢了（它会被 JS 的 Date 静默进位成 3 月，必须拒绝）。
    """
    import datetime as _dt

    from monitor_tool.core.constants import _DATE_RE

    date_cols: dict[int, str] = {}      # 列号 → ISO 日期
    ignored: list[str] = []
    point_col = None
    initial_col = None
    for ci, h in enumerate(header_row):
        if not h:
            continue
        if point_col is None and any(x in h for x in ("测点", "编号", "点号")):
            point_col = ci
            continue
        if initial_col is None and "初始" in h:
            initial_col = ci
            continue
        m = _DATE_RE.search(h)
        if m:
            y, mo, d = m.group(1), m.group(2), m.group(3)
            try:
                _dt.date(int(y), int(mo), int(d))
                date_cols[ci] = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
            except ValueError:
                ignored.append(h)
        else:
            ignored.append(h)
    return date_cols, point_col, initial_col, ignored


def _scan_matrix_window(ws: Any, start: int, max_scan: int = 50000) -> dict[str, Any]:
    """matrix 模式有界流式扫描入口（表头解析器由本模块注入，保持既有签名）。"""
    return _scan_matrix_window_impl(ws, start, _parse_matrix_header, max_scan)


def _matrix_preview_payload(ctx: Any, sheet: str, start: int,
                           scan: dict[str, Any]) -> Any:
    """matrix 模式（历史曲线数据源，P3-13 Phase 2）载荷组装（T4 抽取）。

    判定链：表头识别日期列/测点列/初始列 → 校验可绘制性（400 如实拒绝）→
    按测点去重逐行取值。返回 _ok/_err 结构（与路由层同口径）。

    【2026-10-17 M2 拆分】原为 cc34 / 82 行的单块。拆出
    ``_parse_matrix_header`` / ``_matrix_data_rows`` / ``_rows_to_points`` 三个纯函数，
    本函数只留「判定链 + 组装」。**行为零变更**，由
    ``web/backend/tests/test_matrix_preview.py``（10 条，含 5 条 400 拒绝路径与
    3 条静默丢弃规则）在拆分前后逐条守住。
    """
    header_row = scan["headerRow"]
    date_cols, point_col, initial_col, ignored = _parse_matrix_header(header_row)
    if not date_cols:
        return _err("该表未识别到日期列（表头需含 YYYY-MM-DD 等日期），不适合曲线视图", 400)
    if point_col is None:
        return _err("该表未识别到「测点/编号」列，无法按测点画曲线", 400)
    data_rows = _matrix_data_rows(scan["grid"], header_row, point_col)
    row_count = int(scan.get("dataRowCount", len(data_rows)))
    if row_count <= 0:
        return _err("该表没有可绘制的数据行", 400)
    if row_count > 400:
        return _err(f"该表数据行数 {row_count} 超过曲线视图上限 400 行"
                    "（疑似测斜类深度结构），请使用表格视图", 400)
    dates = sorted(set(date_cols.values()))
    col_of_date: dict[str, int] = {}
    for ci, iso in date_cols.items():
        col_of_date.setdefault(iso, ci)   # 同日期多列取先出现的
    return _ok({
        "sheet": sheet, "mode": "matrix", "start": start, "dates": dates,
        "points": _rows_to_points(data_rows, point_col, col_of_date, initial_col),
        "thresholdMm": _threshold_mm(ctx["store"]),
        "ignoredColumns": ignored,
        "scannedRows": scan["scannedRows"], "windowRows": scan["windowRows"],
        "truncated": scan["truncated"],
    })
