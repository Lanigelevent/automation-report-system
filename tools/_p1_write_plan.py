# -*- coding: utf-8 -*-
"""P1 写入计划的 **openpyxl 适配层**（判据侧便利入口，不含业务规则）。

🔴 单一实现（2026-11-09 §292）
------------------------------
计划生成逻辑的**唯一权威**在 ``src/monitor_tool/core/formula_write_plan.py``。
本模块只负责：把 xlsm 的两个视图（公式 / 缓存值）包装成生产模块要的
``SheetSnapshot`` + ``formula_at``，再提供 ``build_book_plan(path)`` 便利入口。

为什么不在这里再写一份规则：§288 之前把 tools 侧定位成「独立 oracle」，
但 P1 一旦真的接管写入，两份实现就是**同一语义两处实现**（本仓最高危模式）——
生产侧改坏了、判据侧照样全绿。现在判据改调生产实现，而**独立性**由另三条
不共享代码的尺子保证：
  ① ``tools/_verify_fix_rate.py`` 独立形态断言（五条规则逐格比表内宏产物）；
  ② ``tools/_verify_fix_rate.py --compare`` 两臂产物签名对照；
  ③ 真机两臂产物对账（A/B 跑出来的 xlsm 逐格比）。

§291 的行范围口径（宏同源 ``pointIdCol.End(xlUp)`` + blocks，``strict=True``）
已在生产模块里实现；``strict=False`` 保留为诊断对照（宽口径会多写 831 格、
改写 8 格历史残留），判据用它把归因结论绑成断言。
"""
from __future__ import annotations

import os
import sys
from typing import Any

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "src"), os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import config_io as _config_io  # noqa: E402
from monitor_tool.core.formula_write_plan import (  # noqa: E402
    NJ_TITLE,
    CellWrite,
    SheetWritePlan,
    sheet_is_planned,
    text_of,
)
from monitor_tool.core.formula_write_plan import (
    build_sheet_plan as _prod_build_sheet_plan,
)
from monitor_tool.core.formula_write_plan import (
    macro_rows as _prod_macro_rows,
)
from monitor_tool.core.template_recog import detect_data_sheets  # noqa: E402

__all__ = ["CellWrite", "NJ_TITLE", "SheetWritePlan", "XlSnapshot",
           "build_book_plan", "build_sheet_plan", "macro_rows", "text_of"]


class XlSnapshot:
    """openpyxl 工作表 → ``SheetSnapshot`` 只读协议。

    与 ``core/sheet_profile.WsSnapshot``（COM 版）实现同一协议 ⇒ 离线判据与
    运行时 COM 计划走**同一份**结构判定。

    ⚠ 传进来的应是 ``data_only=True`` 的视图（值的语义 = COM 的 ``Value2``）；
      公式文本另由 ``formula_at`` 从 ``data_only=False`` 的视图读，两者不可混。
    """

    def __init__(self, ws: Any) -> None:
        self._ws = ws
        # ⚠ 不要减 1（§292 实测）：End(xlUp) 必须从**真实末行**往下扫，
        #   否则会吃掉最后一行数据（墙顶水平位移行 37 的 5 格曾被静默漏写）。
        self.max_row = int(ws.max_row or 2)
        self.max_col = int(ws.max_column or 1)
        self._merged = list(ws.merged_cells.ranges)

    def row_values(self, r: int) -> list:
        return [self.value(r, c) for c in range(1, self.max_col + 1)]

    def value(self, r: int, c: int) -> Any:
        try:
            return self._ws.cell(r, c).value
        except Exception:  # noqa: BLE001 - 与宏 _mfVal 的 try/catch 同义
            return None

    def is_merged(self, r: int, c: int) -> bool:
        return any(m.min_row <= r <= m.max_row and m.min_col <= c <= m.max_col
                   for m in self._merged)

    def merged_value(self, r: int, c: int) -> Any:
        for m in self._merged:
            if m.min_row <= r <= m.max_row and m.min_col <= c <= m.max_col:
                return self.value(m.min_row, m.min_col)
        return self.value(r, c)


def build_sheet_plan(wsf: Any, wsv: Any, sheet: str, *, strict: bool = True):
    """openpyxl 双视图 → 生产侧计划（``strict`` 默认必须是 ``True``）。"""
    def formula_at(row: int, col: int) -> Any:
        try:
            return wsf.cell(row, col).value
        except Exception:  # noqa: BLE001
            return None

    return _prod_build_sheet_plan(XlSnapshot(wsv), formula_at, sheet, strict=strict)


def macro_rows(wsv: Any) -> set[int]:
    """宏口径行集合（转发生产实现，供判据自检/对照使用）。"""
    return _prod_macro_rows(XlSnapshot(wsv))


def build_book_plan(path: str, *, strict: bool = True) -> dict[str, SheetWritePlan]:
    """整簿 ⇒ ``{表名: 计划}``（反解不出的表不出现，由调用方如实计数）。"""
    import openpyxl

    wf = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    wv = openpyxl.load_workbook(path, data_only=True, keep_vba=True)
    out: dict[str, SheetWritePlan] = {}
    allowed = set(detect_data_sheets(wv))
    try:
        _all_kv, _switches, _err = _config_io.read_full_config(wb=wv)
        switches = _switches or {}
    except Exception:  # noqa: BLE001 - 配置读取异常按宏 fail-open（全部默认启用）
        switches = {}
    for name in wf.sheetnames:
        if name.startswith("_") or name not in wv.sheetnames:
            continue
        if name not in allowed or not sheet_is_planned(name, switches):
            continue
        plan = build_sheet_plan(wf[name], wv[name], name, strict=strict)
        if plan is not None and not plan.is_empty():
            out[name] = plan
    wf.close()
    wv.close()
    return out
