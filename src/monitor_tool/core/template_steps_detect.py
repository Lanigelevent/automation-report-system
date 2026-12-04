# -*- coding: utf-8 -*-
"""JSA 补丁步骤 11–18：检测与鲁棒性（批量检测 / 块头行 / 追加下一列 / 检测过滤 /
作用域上提 / 生成参数回退 / 静默修复 / 配置表识别）。

【W2-3 · 2026-10-30 · §144 行数债轮】从 ``core/template_steps.py``（1681 行）按
**职责边界**拆出。拆分口径：``template_js_text`` 只做 JS 文本/结构操作；本模块只含
步骤 11–18；``template_steps.py`` 退化为**门面 + 编排表**（同名再导出 ⇒ 外部引用零改动）。

⚠ **纯搬移**：函数体、判定文本与注入文本**逐字未改**；``_PATCH_STEPS`` 的执行顺序
仍由门面单一维护。等价判据 = 黄金基线 ``tools/_golden_patch_macro.py check``
（真模板样本 JS sha256 + report 逐键）+ ``tests/test_template_macro.py``。
"""
from __future__ import annotations

from monitor_tool.core.template_js_text import (
    brace_extract,
    hoist_nested_functions,
)
from monitor_tool.core.template_patch_jsa import (  # noqa: F401
    GEN_FALLBACK_VER,
    NEW_IS_SILENT,
    NEW_READ_GEN,
    OLD_READ_GEN,
    SILENT_FIX_VER,
)
from monitor_tool.core.template_vba import (  # noqa: F401
    _BLOCK_HDR_BATCH_SNIPPET,
    _BLOCK_HDR_SINGLE_SNIPPET,
    APPEND_NEXT_VER,
    BLOCK_FILTER,
    DETECT_BATCH_VER,
    MAIN_FILTER,
    MF_APPEND_NEXT_FUNC,
    MF_RECOG_FUNC,
    RECOG_VER,
)


def _step_11_detect_batch(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """格式检测批量化 [DETECT-BATCH-V1]（行为中立搬迁自 patch_macro_incr 原第 11 段）。"""
    # ---- 格式检测批量化 [DETECT-BATCH-V1] ----
    # 本块排在 RECOG 之前 -> 注入的函数体内【不得】出现 wb.Sheets("_WeatherConfig")
    # （会被 RECOG 的全局 replace 误替换，见 P0-1 注入顺序铁律）。此处仅含 Range 读取。
    if DETECT_BATCH_VER not in new_js:
        _HELPER = ('// [DETECT-BATCH-V1] 一次性读取矩形区域为数组；失败返回 null，'
                   '由调用方回退逐格路径。\n'
                   '// 实测：JSA 内 Range.Value2 为【0-based】——单行区域 v[0] 为该行，'
                   'v[0][0] 为第1列。\n'
                   'function _mfRangeRows(ws, r1, c1, r2, c2) {\n'
                   '    try {\n'
                   '        var v = ws.Range(ws.Cells(r1, c1), ws.Cells(r2, c2)).Value2;\n'
                   '        if (v === null || v === undefined) return null;\n'
                   '        if (typeof v !== "object") return null;\n'
                   '        return v;\n'
                   '    } catch (e) { return null; }\n'
                   '}')
        nDB = 0
        if "_mfRangeRows" not in new_js:
            new_js = new_js.replace("</codetext>", "\n" + _HELPER + "\n</codetext>", 1)
            nDB += 1
        # A) 行1 日期列扫描：maxCol 次逐格 -> 1 次 Range（0-based：第 c 列 = [0][c-1]）
        _OLD_A = ('    var dateCols = []; // {col, date:\'YYYY-MM-DD\'}\n'
                  '    for (var c = 1; c <= maxCol; c++) {\n'
                  '        var v = _mfVal(ws, 1, c);\n'
                  '        if (_mfIsDate(v)) dateCols.push({ col: c, date: _mfNormDate(v) });\n'
                  '    }')
        _NEW_A = ('    var dateCols = []; // {col, date:\'YYYY-MM-DD\'}\n'
                  '    // [DETECT-BATCH-V1] 一次性取整行（原为 maxCol 次逐格调用）\n'
                  '    var _row1 = _mfRangeRows(ws, 1, 1, 1, maxCol);\n'
                  '    if (_row1) {\n'
                  '        for (var c = 1; c <= maxCol; c++) {\n'
                  '            var v = (_row1[0] !== undefined) ? _row1[0][c - 1] : null;\n'
                  '            if (_mfIsDate(v)) dateCols.push({ col: c, date: _mfNormDate(v) });\n'
                  '        }\n'
                  '    } else {\n'
                  '        for (var c = 1; c <= maxCol; c++) {\n'
                  '            var v = _mfVal(ws, 1, c);\n'
                  '            if (_mfIsDate(v)) dateCols.push({ col: c, date: _mfNormDate(v) });\n'
                  '        }\n'
                  '    }')
        if _OLD_A in new_js:
            new_js = new_js.replace(_OLD_A, _NEW_A, 1); nDB += 1
        # B) A 列方向标签扫描：maxRow 次逐格 -> 1 次 Range（0-based：第 r 行 = [r-1][0]）
        _OLD_B = ('    var dirLabels = []; // {row, label}\n'
                  '    for (var r = 1; r <= maxRow; r++) {\n'
                  '        var a = _mfVal(ws, r, 1);\n'
                  '        if (typeof a === "string" && /方向/.test(a)) '
                  'dirLabels.push({ row: r, label: a });\n'
                  '    }')
        _NEW_B = ('    var dirLabels = []; // {row, label}\n'
                  '    // [DETECT-BATCH-V1] 一次性取 A 列（原为 maxRow 次逐格调用）\n'
                  '    var _colA = _mfRangeRows(ws, 1, 1, maxRow, 1);\n'
                  '    if (_colA) {\n'
                  '        for (var r = 1; r <= maxRow; r++) {\n'
                  '            var a = (_colA[r - 1] !== undefined) ? _colA[r - 1][0] : null;\n'
                  '            if (typeof a === "string" && /方向/.test(a)) '
                  'dirLabels.push({ row: r, label: a });\n'
                  '        }\n'
                  '    } else {\n'
                  '        for (var r = 1; r <= maxRow; r++) {\n'
                  '            var a = _mfVal(ws, r, 1);\n'
                  '            if (typeof a === "string" && /方向/.test(a)) '
                  'dirLabels.push({ row: r, label: a });\n'
                  '        }\n'
                  '    }')
        if _OLD_B in new_js:
            new_js = new_js.replace(_OLD_B, _NEW_B, 1); nDB += 1
        # C) 点号列探测：复用 _colA
        _OLD_C = ('        var aHasIds = false;\n'
                  '        for (var r2 = 2; r2 <= Math.min(maxRow, 60); r2++) {\n'
                  '            var av = _mfVal(ws, r2, 1);\n'
                  '            if (typeof av === "string" && av.length > 0) '
                  '{ aHasIds = true; break; }\n'
                  '        }')
        _NEW_C = ('        var aHasIds = false;\n'
                  '        // [DETECT-BATCH-V1] 复用上面已取的 A 列数组\n'
                  '        for (var r2 = 2; r2 <= Math.min(maxRow, 60); r2++) {\n'
                  '            var av = _colA ? ((_colA[r2 - 1] !== undefined) '
                  '? _colA[r2 - 1][0] : null) : _mfVal(ws, r2, 1);\n'
                  '            if (typeof av === "string" && av.length > 0) '
                  '{ aHasIds = true; break; }\n'
                  '        }')
        if _OLD_C in new_js:
            new_js = new_js.replace(_OLD_C, _NEW_C, 1); nDB += 1
        report["detect_batch"] = "patched(%d/4)" % nDB
    else:
        report["detect_batch"] = "already"
    return new_js, False


def _step_12_block_hdr(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """双块表块头行同步 [BLOCK-HDR-V1]（行为中立搬迁自 patch_macro_incr 原第 12 段）。
    【E08 · 2026-10-14】本步同时负责**单列入口的 TZFIX**（见下 A0 段）——它必须
    先于块头锚点 A 匹配执行，否则老世代 raw 写法不归一、锚点 A 恒失配（1/2）。"""
    # ---- A0) 单列入口 TZFIX（E08 · P0 数据正确性，2026-10-14）----
    # [TZFIX-BATCH-V1]（第十六轮）只修了**注入的**批量函数 MF_AppendDateColumns；
    # 原装单列函数 MF_AppendDateColumn 是老世代宏自带代码，表头写 raw jsDate 会被
    # WPS 按 UTC 存成「前一天 16:00」的序列号 ⇒ 单趟路径新表头日期系统性偏移
    # 0.67 天 → 支撑轴力等表 #DIV/0!（真机实测汇总表 +23、日报表 +56）。
    # raw 三元写法逐字取自 2026-08 代真实模板；新世代模板已是序列号写法 → already。
    _OLD_TZS = ('    hdrCell.Value2 = (date instanceof Date) ? date : '
                '_mfDateFromStr(dateStr);')
    _NEW_TZS = '    hdrCell.Value2 = _mfDateToSerial(date);'
    if _OLD_TZS in new_js:
        new_js = new_js.replace(_OLD_TZS, _NEW_TZS, 1)
        report["tzfix_single"] = "patched"
    else:
        report["tzfix_single"] = "already"
    # ---- 双块表块头行同步 [BLOCK-HDR-V1] ----
    #
    # 【2026-10-21 · 判据改成**逐锚点**】原判据是**全文标记**
    # （`BLOCK_HDR_VER not in new_js` ⇒ 一个锚点都没做）⇒ 两个洞：
    #   ① **过宽**：标记住在别的函数里（单列入口）⇒ 批量入口**永远拿不到**块头同步
    #      ⇒ 双块表批量追加时块2 的表头行拿不到新日期 ⇒ `_mfFindDateCol(块2)` 恒 -1
    #      ⇒ 自动填充路径会**再插一列**（真机实测，见 logs/_probe_block_hdr.py）；
    #   ② **过窄**：块头同步块被别的步抹掉后，全文标记仍在 ⇒ 永不补回。
    # ⇒ 现在**逐锚点**判：A 看单列入口的**新形态**是否在场，B 看批量入口的**新形态**
    #   是否在场；两者共用 ``_BLOCK_HDR_BATCH_SNIPPET``（与 canonical 同源）⇒ 幂等。
    nBH = 0
    # A) 单列入口 MF_AppendDateColumn
    _OLD_BH_A = ('    var hdrCell = ws.Cells(1, insCol);\n'
                 '    hdrCell.Value2 = _mfDateToSerial(date);\n'
                 '    try { hdrCell.NumberFormat = "yyyy-mm-dd"; } catch (e) {}')
    _NEW_BH_A = _OLD_BH_A + _BLOCK_HDR_SINGLE_SNIPPET
    if _NEW_BH_A not in new_js and _OLD_BH_A in new_js:
        new_js = new_js.replace(_OLD_BH_A, _NEW_BH_A, 1)
        nBH += 1
    # B) 批量入口 MF_AppendDateColumns（与 canonical 同源 ⇒ 同一段文本）
    _OLD_BH_B = '        var hdr = ws.Cells(1, col);'
    _NEW_BH_B = _OLD_BH_B + _BLOCK_HDR_BATCH_SNIPPET
    if _NEW_BH_B not in new_js and _OLD_BH_B in new_js:
        new_js = new_js.replace(_OLD_BH_B, _NEW_BH_B, 1)
        nBH += 1
    # 报告口径：「已同步几个入口」；两个入口都在场（canonical 或已注入）⇒ already。
    if nBH:
        report["block_hdr"] = "patched(%d/2)" % nBH
    elif _NEW_BH_A in new_js and _NEW_BH_B in new_js:
        report["block_hdr"] = "already"
    else:
        report["block_hdr"] = "skipped: anchor not found"
    return new_js, False


def _step_13_append_next(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """自动续列入口 MF_AppendNextDateColumn（幂等注入）（行为中立搬迁自 patch_macro_incr 原第 13 段）。"""
    # ---- 自动续列入口 MF_AppendNextDateColumn（幂等注入）----
    # 该入口基于各监测表已有最大日期 + 间隔追加下一期，供 exe 循环调用 K 次完成“逐轮追加+生成PDF”。
    # 不读取/改写任何日期生成参数，彻底消除早期“配置改写+还原”的 hack。向后兼容：仅新增函数。
    if APPEND_NEXT_VER not in new_js:
        if "function MF_AddColumnsToSheets(" in new_js:
            new_js = new_js.replace(
                "function MF_AddColumnsToSheets(",
                MF_APPEND_NEXT_FUNC + "\n\n" + "function MF_AddColumnsToSheets(", 1)
            report["append_next"] = "patched"
        else:
            report["append_next"] = "error: anchor not found"
    else:
        report["append_next"] = "already"
    return new_js, False


def _step_14_detect_filter(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """ROOT FIX：MF_DetectSheet 仅保留连续日期段（幂等，排除分析区派生日期公式污染）（行为中立搬迁自 patch_macro_incr 原第 14 段）。"""
    # ---- ROOT FIX：MF_DetectSheet 仅保留连续日期段（幂等，排除分析区派生日期公式污染）----
    # 用功能信号 _dcF 判定（已验证模板经 __fix_detect 注入但不带新标记，仍视为已修，避免重复注入）
    if "_dcF" not in new_js:
        old_ds = brace_extract(new_js, "function MF_DetectSheet(")
        if old_ds is None:
            report["detect_filter"] = "error: anchor not found"
        else:
            _a1 = "    var firstDateCol = dateCols.length ? dateCols[0].col : (maxCol + 1);"
            _a2 = ("                if (_mfIsDate(bv)) bDates.push({ col: bc, date: _mfNormDate(bv) });\n"
                   "            }\n"
                   "            blocks.push({")
            if _a1 in old_ds and _a2 in old_ds:
                new_ds = old_ds.replace(_a1, MAIN_FILTER + "\n" + _a1, 1)
                new_ds = new_ds.replace(_a2,
                    "                if (_mfIsDate(bv)) bDates.push({ col: bc, date: _mfNormDate(bv) });\n"
                    "            }\n" + BLOCK_FILTER + "\n            blocks.push({", 1)
                new_js = new_js.replace(old_ds, new_ds, 1)
                report["detect_filter"] = "patched"
            else:
                report["detect_filter"] = "error: anchor not found in MF_DetectSheet"
    else:
        report["detect_filter"] = "already"
    return new_js, False


def _step_15_scope_hoist(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """作用域修复：上提被误嵌套的工具函数（"追加 0 列"根因，幂等）（行为中立搬迁自 patch_macro_incr 原第 15 段）。"""
    # ---- 作用域修复：上提被误嵌套的工具函数（"追加 0 列"根因，幂等）----
    new_js, hoisted = hoist_nested_functions(new_js)
    report["scope_hoist"] = hoisted if hoisted else "already"
    return new_js, False


def _step_16_gen_fallback(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """生成参数回退：STATE 不可见时直接读配置表（期数/间隔恒默认的根因）（行为中立搬迁自 patch_macro_incr 原第 16 段）。"""
    # ---- 生成参数回退：STATE 不可见时直接读配置表（期数/间隔恒默认的根因）----
    if GEN_FALLBACK_VER in new_js:
        report["gen_fallback"] = "already"
    elif OLD_READ_GEN in new_js:
        new_js = new_js.replace(OLD_READ_GEN, NEW_READ_GEN, 1)
        report["gen_fallback"] = "patched"
    else:
        report["gen_fallback"] = "skipped: anchor not found"
    return new_js, False


def _step_17_silent_fix(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """静默模式判定修复（自动化执行抑制宏弹窗，幂等）（行为中立搬迁自 patch_macro_incr 原第 17 段）。"""
    # ---- 静默模式判定修复（自动化执行抑制宏弹窗，幂等）----
    old_silent = brace_extract(new_js, "function MF_IsSilent() {")
    if old_silent is None:
        report["silent_fix"] = "error: anchor not found"
    elif SILENT_FIX_VER in new_js:
        report["silent_fix"] = "already"
    else:
        new_js = new_js.replace(old_silent, NEW_IS_SILENT, 1)
        report["silent_fix"] = "patched"
    return new_js, False


def _step_18_recog(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """改名鲁棒：配置表/天气表/辅助表 内容指纹识别（[RECOG-V1]）（行为中立搬迁自 patch_macro_incr 原第 18 段）。"""
    # ---- 改名鲁棒：配置表/天气表/辅助表 内容指纹识别（[RECOG-V1]）----
    if RECOG_VER in new_js:
        report["recog"] = "already"
    else:
        # 0) 重置配置块：先 try/catch 改 if/else（须早于全局 wb.Sheets 替换，否则旧文本已变）
        _OLD_RESET = '''        try {
            // 检查配置表是否存在
            configSheet = wb.Sheets("_WeatherConfig");
            sheetExists = true;
        } catch(e) {
            // 不存在则创建新表
            configSheet = wb.Sheets.Add();
            configSheet.Name = "_WeatherConfig";
            sheetExists = false;
            configSheet.Activate();
            drawHeader(configSheet, CONST);
        }'''
        _NEW_RESET = '''        // [RECOG-V1] 配置表按内容指纹定位（兼容改名）；找不到再创建
        configSheet = MF_FindConfigSheet(wb);
        if (configSheet) {
            sheetExists = true;
        } else {
            // 不存在则创建新表
            configSheet = wb.Sheets.Add();
            configSheet.Name = "_WeatherConfig";
            sheetExists = false;
            configSheet.Activate();
            drawHeader(configSheet, CONST);
        }'''
        if _OLD_RESET in new_js:
            new_js = new_js.replace(_OLD_RESET, _NEW_RESET, 1)
        # 1) 跳过表：按内容判定（兼容天气表/日报表改名）
        #    ⚠ 这两句 replace **必须保留**：它们升级的是**已经注入到既有模板里的旧宏文本**
        #    （2026-10-11 起新注入的 MF_APPEND_NEXT_FUNC / MF_FIX_RATE_FUNC 源码已直接写成
        #    MF_IsAuxSheet，这两句对新注入是空操作；但存量模板里仍写着硬编码表名，
        #    删掉它们 = 存量模板永远停在按名跳过）。
        new_js = new_js.replace(
            'if (nm0 === "天气查询" || nm0 === "日报表") continue;',
            'if (typeof MF_IsAuxSheet === "function" && MF_IsAuxSheet(ws0)) continue;', 1)
        new_js = new_js.replace(
            'if (nm === "天气查询" || nm === "日报表") continue;',
            'if (typeof MF_IsAuxSheet === "function" && MF_IsAuxSheet(ws)) continue;')
        # 2) 配置表按内容指纹定位（兼容改名）
        new_js = new_js.replace(
            'Application.ActiveWorkbook.Sheets("_WeatherConfig")',
            'MF_FindConfigSheet(Application.ActiveWorkbook)')
        new_js = new_js.replace(
            'wb.Sheets("_WeatherConfig")', 'MF_FindConfigSheet(wb)')
        # 3) 注入辅助函数（必须落在 <codetext> 内，且必须【排在所有全局 replace 之后】！）
        #    【致命坑 · 2026-08-30】原实现 new_js = new_js + "\n\n" + MF_RECOG_FUNC
        #    把函数追加到 new_js 末尾（即 </document> 之后、codetext 之外）。
        #    encode_bin 的 _normalize_shell 重建外壳时只取首个 <codetext> 内部内容，
        #    会整体丢弃 codetext 之外的一切 -> 函数定义丢失，仅残留调用点 ->
        #    改名模板运行时调用未定义函数而崩溃。现改为注入到 </codetext> 之前。
        #    【致命坑 · 2026-08-30 补充 · 注入顺序】注入必须排在上面 1)/2) 的 replace 之后：
        #    MF_RECOG_FUNC 内部的兜底语句本身含 `wb.Sheets("_WeatherConfig")`，若先注入再执行
        #    2) 的全局替换，该兜底会被一并替换成 `MF_FindConfigSheet(wb)` -> 退化为无终止条件的
        #    自递归 -> best 为空时栈溢出、WPS 挂死。此顺序为唯一正确解，勿调换。
        new_js = new_js.replace("</codetext>", "\n" + MF_RECOG_FUNC + "\n</codetext>", 1)
        report["recog"] = "patched"
    return new_js, False
