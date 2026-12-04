# -*- coding: utf-8 -*-
"""时程图**源行**修复：让新追加的期真正出现在时程曲线上。

问题（2026-10-22 真机实证 · 用户目视发现）
--------------------------------------------
日报表的时程曲线读的是**汇总表里一套「遗留常量行」**：
「日期行」作横轴 + 「连续若干行」作各测点的累计变化量。
例：``[2]垂直位移!$C$9:$NE$9``（横轴）+ ``$C$11:$NE$11``（QD02 累计变化量）。

追加新列时，这些行**只是被 Excel 插列复制**（把左边一列的内容搬过来），
**从来没有人更新它们** ⇒ 曲线的右端是一串重复点 ⇒ 渲染成**平直线**。

实测（仓库 UAT 与用户模板两套版式都成立；行号不同但性质相同）：
垂直位移 行9=日期、行11~15=QD02~QD06；坑外水位 行11=日期、行12~=累计沉降量；
用户模板：地表垂直位移 行51=日期、行52~=数据；立柱垂直 位移 行64/65~78 …

修法（**不改宏、不改图表定义**，只把源行补对）
------------------------------------------------
1. 读**日报表**图表 XML ⇒ 得到每张表每个时程图引用的**行号集合**；
2. 在 WPS 会话里 **COM 现场定位**：真日期列（末位=本期新列、倒数第二=基线列）+
   分析区「累计变量」列 —— 该列是**公式驱动**的（``=ROUND((本次−初始)*1000,2)``）
   ⇒ 新列的值**本来就是对的**；
3. **用基线列校准映射**：哪个时程数据行 == 分析区哪一行的「累计变量」值
   （数值相等，唯一解）⇒ 得到「时程行 ↔ 分析区行」映射（**不解析任何公式** ⇒ 与版式无关）；
4. 把**新列**的时程数据行写成**分析区对应行的值**，横轴行写成**新列的日期表头**
   ⇒ 曲线右端立刻变成真实数据，紧接着刷新的日报表/PDF 也就是对的。

§128 · N3 删掉的「离线双胞胎」
------------------------------
本模块曾另有 ``plan_series_rows`` / ``repair_series_rows``（**离线纯 zip 手术**写盘），
以及只为它们服务的 ``_analysis_columns`` / ``_date_cols`` / ``_plan`` / ``_cell_xml`` /
``_replace_cell`` / ``_ANALYSIS_TAGS`` —— 全仓**零调用**（生产走 COM 的
``apply_series_rows``，由 ``run_rounds`` / ``run_single`` 接线）⇒ 2026-10-28 连同
6 个私有件一并删除。要复活时从历史取：``git log --all -S repair_series_rows -- src``
（引入于 ``3a6c1e5``「时程图源行更新」）。
"""
from __future__ import annotations

import os
import re
from typing import Any

from monitor_tool.core.com_support import com_flat_block
from monitor_tool.core.module_autofill import (  # 复用 zip 手术小工具（同一套口径）
    _read_entries,
    _summary_link_index,
)
from monitor_tool.core.sampling_wiring import DATE_SERIAL_MAX as _SERIAL_HI
from monitor_tool.core.sampling_wiring import DATE_SERIAL_MIN as _SERIAL_LO

# ✅ §129 · N12：上面两行是**唯一**的日期序列号区间定义处（宏 `_mfIsDate` 的同一条开区间）。
#   此前本模块自带 `_SERIAL_HI = 60000` ⇒ 与 `sampling_wiring` 的 80000 **两套口径**，
#   序列号落在 60000~80000（约 2064-06 之后）时两条路径结论相反（宏认是日期、
#   本模块认不是 ⇒ 「真日期列不足 2 列」⇒ 时程源行静默 skip）。
#   ⇒ 方向是**对齐宏**（宏是外部真值源），不是把单源收到 60000。
#   判别力：`tests/test_chart_rows_online.py::test_n12_*`（与单源逐点一致 + 开区间
#   **字面量**边界探针 ⇒ 改单源那两个数当场判红，N1 同一手法）+ 台账 N12 绑定。

#: 分析区里代表「累计变量」的列标题口径（**单一事实源**）。
#: §128 · N3：此前 ``_ANALYSIS_TAGS``（离线路径）与 ``apply_series_rows`` 里的内联元组
#: 是**两套**写法 ⇒ 删掉离线路径后把内联元组提成这个常量（取值逐字相同 ⇒ 行为不变）。
_ACC_TAGS = ("累计变量", "累计变形", "累计沉降量", "累计变化量", "本次累计")


def chart_rows_of_summary(daily_path: str, tpl_name: str) -> dict[str, set[int]]:
    """日报表里**指向本汇总表**的图表引用了汇总表哪些表的哪些行。"""
    out: dict[str, set[int]] = {}
    _infos, dblobs = _read_entries(daily_path)
    target = _summary_link_index(dblobs, tpl_name)
    if target is None:
        return out
    for cn in sorted(x for x in dblobs if x.startswith("xl/charts/chart")
                     and x.endswith(".xml")):
        xml = dblobs[cn].decode("utf-8", "replace")
        for m in re.finditer(r"<c:f>(.*?)</c:f>", xml):
            mm = re.match(r"\[(\d+)\](.+?)!\$([A-Z]+)\$(\d+)(?::\$([A-Z]+)\$(\d+))?$", m.group(1))
            if not mm:
                continue
            if int(mm.group(1)) != target:
                continue
            r1 = int(mm.group(4))
            r2 = int(mm.group(6)) if mm.group(6) else r1
            out.setdefault(mm.group(2), set()).update(range(r1, r2 + 1))
    return out


def _is_date_header(value: Any, formula: Any = None) -> bool:
    """行 1 的这个格是不是**日期表头**？

    序列号区间用**单源**别名 ``_SERIAL_LO`` / ``_SERIAL_HI``（= `sampling_wiring` 的
    ``DATE_SERIAL_MIN`` / ``DATE_SERIAL_MAX``）⇒ 本模块**没有**第二个数字。
    四种形态都要认（用户模板实测）：
    * ``datetime``/``date`` 对象；
    * **序列号数字**（44049 之类；格式是普通数字 ⇒ COM 读回也是数字）；
    * **序列号的数字字符串**（openpyxl 读到的就是 ``'44049'`` ⇒ 用户模板实测就是这个形态）；
    * ``formula`` 是公式（生成列表头 ``=NT2``）⇒ **不是**日期列（要排除）。
    """
    if isinstance(formula, str) and formula.startswith("="):
        return False
    if hasattr(value, "year"):
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return _SERIAL_LO < float(value) < _SERIAL_HI
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            return _SERIAL_LO < float(s) < _SERIAL_HI
    return False


def _com_col(ws, col: int, nrow: int, prop: str) -> dict[int, Any]:
    """整列快照（一次 Range ⇒ {行号: 值}）；失败返回空 dict（**不**当 0）。"""
    try:
        block = ws.Range(ws.Cells(1, col), ws.Cells(nrow, col)).Value2 if prop == "Value2" \
            else ws.Range(ws.Cells(1, col), ws.Cells(nrow, col)).Formula
    except Exception:  # noqa: BLE001
        return {}
    out: dict[int, Any] = {}
    if isinstance(block, (list, tuple)):
        for r, item in enumerate(block, start=1):
            if isinstance(item, (list, tuple)):
                out[r] = item[0] if item else None
            else:
                out[r] = item
    else:
        out[1] = block
    return out


def _com_header_row(ws, ncol: int, nrow: int) -> tuple[dict[int, Any], dict[int, Any]]:
    """行 1 的 **值** 与 **公式** 快照（判定真日期列 / 分析区标签列）。

    ⚠ **形状陷阱（2026-10-22 实测踩过）**：``Range(1,1)-(1,n)`` 的 ``Value2`` 返回
    **1×N 二维数组** ⇒ 直接展平会把 N 个值压成 1 个 ⇒ 永远只认出第 1 列
    ⇒ 「真日期列不足 2 列」⇒ 时程源行同步**从来没真正生效过**。
    ⇒ 展平口径**统一到** ``core/com_support.py::com_flat_block``（**单一事实源**，
    2026-10-23 收口：此前本模块与 ``core/weather_sync.py`` 各存一份**逐字等价**的实现，
    修一处漏一处不会有任何告警）。
    """
    try:
        vals = com_flat_block(ws.Range(ws.Cells(1, 1), ws.Cells(1, ncol)).Value2)
    except Exception:  # noqa: BLE001
        vals = []
    try:
        forms = com_flat_block(ws.Range(ws.Cells(1, 1), ws.Cells(1, ncol)).Formula)
    except Exception:  # noqa: BLE001
        forms = []
    return (dict(enumerate(vals, start=1)), dict(enumerate(forms, start=1)))


def apply_series_rows(ctx) -> dict[str, Any]:
    """**在线**把时程源行写对（WPS 会话内）⇒ 紧接着刷新的日报表/PDF 就是对的。

    流程（自包含，不跨函数传状态）：
      ① 从 ``ctx.daily_path`` 读图表 XML ⇒ 每张表被引用的行号集合；
      ② COM 现场定位：真日期列（末位=本期新列、倒数第二=基线列）、分析区（累计变量列）；
      ③ 用**基线列**校准「时程行 ↔ 分析区行」（数值相等、唯一解）；
      ④ 读分析区**新列**的累计变量值 ⇒ 写进时程数据行的新列；横轴行写新列日期。

    :return: ``{"written": int, "skipped": [...], "errors": [...]}``
    """
    out: dict[str, Any] = {"written": 0, "skipped": [], "errors": []}
    wb = getattr(ctx, "wb", None)
    daily_path = getattr(ctx, "daily_path", None)
    if wb is None or not daily_path:
        out["skipped"].append("没有工作簿或日报表路径")
        return out
    try:
        rows_by_sheet = chart_rows_of_summary(daily_path, os.path.basename(
            getattr(ctx, "template_path", "") or ""))
    except Exception as exc:  # noqa: BLE001
        out["errors"].append("读日报表图表引用失败：%r" % (exc,))
        return out
    if not rows_by_sheet:
        out["skipped"].append("日报表没有指向本汇总表的图表引用")
        return out
    try:
        sheets = wb.Worksheets
    except Exception as exc:  # noqa: BLE001
        out["errors"].append("取工作表集合失败：%r" % (exc,))
        return out
    for sn, rows in rows_by_sheet.items():
        try:
            ws = sheets(sn)
        except Exception:  # noqa: BLE001
            out["skipped"].append("工作簿里没有表「%s」" % sn)
            continue
        try:
            used = ws.UsedRange
            ncol = (used.Column or 1) + (used.Columns.Count or 1) - 1
            nrow = min((used.Row or 1) + (used.Rows.Count or 1) - 1, 4000)
            hvals, hforms = _com_header_row(ws, ncol, nrow)
            date_cols = [c for c in range(1, ncol + 1)
                         if _is_date_header(hvals.get(c), hforms.get(c))]
            if len(date_cols) < 2:
                out["skipped"].append("表「%s」真日期列不足 2 列" % sn)
                continue
            new_col, base_col = date_cols[-1], date_cols[-2]
            acc_col = None
            for c in range(1, ncol + 1):
                hv = hvals.get(c)
                if isinstance(hv, str) and hv.strip() in _ACC_TAGS \
                        and acc_col is None:
                    acc_col = c
            if acc_col is None:
                out["skipped"].append("表「%s」没有「累计变量」分析列" % sn)
                continue
            acc_base = _com_col(ws, acc_col, nrow, "Value2")
            acc_new = _com_col(ws, acc_col, nrow, "Value2")
            base_vals = _com_col(ws, base_col, nrow, "Value2")
            # 校准：哪个时程行（基线列）== 分析区哪一行（基线列）
            ana_index: dict[Any, int] = {}
            for r in range(2, nrow + 1):
                v = acc_base.get(r)
                if v is not None:
                    ana_index.setdefault(round(float(v), 6) if isinstance(v, (int, float))
                                        else v, r)
            used_ana: set[int] = set()
            for chart_row in sorted(rows):
                bv = base_vals.get(chart_row)
                if bv is None:
                    continue
                if hasattr(bv, "date"):
                    try:
                        ws.Cells(chart_row, new_col).Value2 = hvals.get(new_col)
                        out["written"] += 1
                    except Exception as exc:  # noqa: BLE001
                        out["errors"].append("表「%s」行%d（横轴）写入失败：%r"
                                            % (sn, chart_row, exc))
                    continue
                try:
                    key = round(float(bv), 6)
                except (TypeError, ValueError):
                    continue
                ana_row = ana_index.get(key)
                if ana_row is None or ana_row in used_ana:
                    continue
                used_ana.add(ana_row)
                val = acc_new.get(ana_row)
                if val is None:
                    continue
                try:
                    ws.Cells(chart_row, new_col).Value2 = val
                    out["written"] += 1
                except Exception as exc:  # noqa: BLE001
                    out["errors"].append("表「%s」行%d 写入失败：%r" % (sn, chart_row, exc))
        except Exception as exc:  # noqa: BLE001
            out["errors"].append("表「%s」处理异常：%r" % (sn, exc))
    return out
