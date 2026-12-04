# -*- coding: utf-8 -*-
"""JSA 补丁步骤 30：[PREFILL-ROWS-V1] 预填只写**有效数据行**（§330）。

隔离成独立模块的原因：本仓 JSA 门面按「顶格相等」管辖行数，新增职责应先做
结构拆分（见 ``tools/_verify_big_module_budget.py``）。本模块只含一个步骤、
一个版本标记、一段 JS 注入文本。
"""
from __future__ import annotations

from monitor_tool.core.template_js_text import brace_extract

PREFILL_ROWS_VER = "// [PREFILL-ROWS-V1]"

#: 动态算「有效数据末行」的宏内 JS。
#: 判定列 = 点号列 ∪ 二次键列(点号+1) ∪ 上一期日期列 —— 与 Python 侧
#: ``sampling_plan._effective_data_rows`` 同款语义：点号列纵向合并的表（支撑轴力 /
#: 地墙应力）只有左上格有值，必须靠上期日期列兜底，否则会**漏写**真数据。
#: 方向标签行（"南北方向"）不算数据行（§291 同款口径）。
#: **fail-open**：任何异常 / 算不出 ⇒ 回退 ``prof.maxRow``（原行为）。
#: ⚠ 计算块内必须写 ``prof.maxRow`` 字面量：本步骤先替换函数体里已有的
#: ``prof.maxRow`` 再插入本块 ⇒ 块内不会被替换，拿到的是原始 UsedRange 上界。
_PREFILL_LAST_ROW_JS = (
    "    " + PREFILL_ROWS_VER + " 有效数据末行：排除幻影 UsedRange 的空白行\n"
    "    //   墙身测斜真机实测：UsedRange 行尾 943，有效数据只到 66；源列 RAND 公式\n"
    "    //   在 r67..r943 仍有值 ⇒ 按 maxRow 整列写会凭空多出 877 个数值。\n"
    "    var _pfLastRow = prof.maxRow;\n"
    "    try {\n"
    "        var _pgCols = [];\n"
    "        var _pgPid = (prof && prof.pointIdCol) ? prof.pointIdCol : 1;\n"
    "        _pgCols.push(_pgPid);\n"
    "        _pgCols.push(_pgPid + 1);\n"
    "        if (prevDateCol >= 0) _pgCols.push(prevDateCol);\n"
    "        var _pgMax = ws.UsedRange.Row + ws.UsedRange.Rows.Count - 1;\n"
    "        var _pgLast = 2;\n"
    "        for (var _pgi = 0; _pgi < _pgCols.length; _pgi++) {\n"
    "            var _pgV = ws.Range(ws.Cells(2, _pgCols[_pgi]),\n"
    "                               ws.Cells(_pgMax, _pgCols[_pgi])).Value2;\n"
    "            if (!_pgV) continue;\n"
    "            for (var _pgk = 0; _pgk < _pgV.length; _pgk++) {\n"
    "                var _pgCell = _pgV[_pgk];\n"
    "                if (_pgCell && typeof _pgCell === \"object\" && _pgCell.length !== undefined)\n"
    "                    _pgCell = _pgCell[0];\n"
    "                if (_mfIsEmpty(_pgCell)) continue;\n"
    "                if (typeof _pgCell === \"string\" && _pgCell.indexOf(\"方向\") >= 0) continue;\n"
    "                if (2 + _pgk > _pgLast) _pgLast = 2 + _pgk;\n"
    "            }\n"
    "        }\n"
    "        if (_pgLast >= 2 && _pgLast < _pfLastRow) _pfLastRow = _pgLast;\n"
    "    } catch (ePFR) { _pfLastRow = prof.maxRow; }\n"
)


def _step_30_prefill_rows(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """把 ``_mfPrefillFromPreviousDate`` 的行范围从 ``prof.maxRow`` 换成有效末行。

    顺序很重要：**先替换、后插入** —— 若先插入计算块，块内的 ``prof.maxRow``
    也会被一起替换成 ``_pfLastRow``，形成自引用（变量算不出来）。
    """
    if PREFILL_ROWS_VER in new_js:
        report["prefill_rows"] = "already"
        return new_js, False

    old_fn = brace_extract(new_js, "function _mfPrefillFromPreviousDate(ws, insCol) {")
    if old_fn is None:
        report["prefill_rows"] = "error: 预填函数锚点未找到"
        return new_js, False
    n = old_fn.count("prof.maxRow")
    if n < 1:
        report["prefill_rows"] = "error: 函数体内没有 prof.maxRow"
        return new_js, False

    new_fn = old_fn.replace("prof.maxRow", "_pfLastRow")
    # 插在 prevDateCol / randCol 都算完之后（逐行版与量化版都有这行）
    anchor = "    if (prevDateCol < 0 && randCol < 0) return;\n"
    if anchor not in new_fn:
        report["prefill_rows"] = "error: 有效末行计算块锚点未找到"
        return new_js, False
    new_fn = new_fn.replace(anchor, anchor + _PREFILL_LAST_ROW_JS, 1)

    new_js = new_js.replace(old_fn, new_fn, 1)
    report["prefill_rows"] = "patched (maxRow x%d)" % n
    return new_js, False


__all__ = ["PREFILL_ROWS_VER", "_step_30_prefill_rows"]
