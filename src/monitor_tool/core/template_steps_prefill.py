# -*- coding: utf-8 -*-
"""JSA 补丁步骤 01–10：世代改写第一批（期数上限 / 预填 / 批量追加 / 日期清单 /
速率修正 / 上期值迁移 / 静默完成 / 静默门控 / 速率批量 / 开关缓存）。

【W2-3 · 2026-10-30 · §144 行数债轮】从 ``core/template_steps.py``（1681 行）按
**职责边界**拆出。拆分口径：``template_js_text`` 只做 JS 文本/结构操作；本模块只含
步骤 01–10；``template_steps.py`` 退化为**门面 + 编排表**（同名再导出 ⇒ 外部引用零改动）。

⚠ **纯搬移**：函数体、判定文本与注入文本**逐字未改**；``_PATCH_STEPS`` 的执行顺序
仍由门面单一维护。等价判据 = 黄金基线 ``tools/_golden_patch_macro.py check``
（真模板样本 JS sha256 + report 逐键）+ ``tests/test_template_macro.py``。
"""
from __future__ import annotations

from monitor_tool.core.template_js_text import (
    _replace_for_loop,
    brace_extract,
)
from monitor_tool.core.template_vba import (  # noqa: F401
    _MF_PARSE_DATE_LIST,
    _NEW_PREFILL,
    _NEW_READ_GEN_PARAMS,
    _READ_GEN_DATE_LIST_TOKEN,
    BATCH_FUNC_VER,
    BATCH_MARKER,
    DATE_LIST_MARKER,
    FIX_RATE_VER,
    FIXRATE_BATCH_VER,
    MF_APPEND_BATCH_FUNC,
    MF_FIX_RATE_FUNC,
    NEW_M1,
    OLD_M1,
    PREV_VALUE_VER,
    SILENT_COMPLETE_VER,
    SILENT_GATE_VER,
    SWITCH_CACHE_VER,
)


def _step_01_m1(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """M1：期数上限 365 -> 3650（行为中立搬迁自 patch_macro_incr 原第 1 段）。"""
    # ---- M1：期数上限 365 -> 3650 ----
    if OLD_M1 in new_js:
        new_js = new_js.replace(OLD_M1, NEW_M1, 1)
        report["m1"] = "patched"
    elif "periods > 3650" in new_js:
        report["m1"] = "already"
    return new_js, False


def _step_02_prefill(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """重写 _mfPrefillFromPreviousDate（行为中立搬迁自 patch_macro_incr 原第 2 段）。"""
    # ---- 重写 _mfPrefillFromPreviousDate ----
    old_fn = brace_extract(new_js, "function _mfPrefillFromPreviousDate(ws, insCol) {")
    if old_fn is None:
        report["prefill"] = "error: anchor not found"
        return new_js, True
    if 'indexOf("$I$")' in old_fn:
        report["prefill"] = "already"
    else:
        new_js = new_js.replace(old_fn, _NEW_PREFILL, 1)
        report["prefill"] = "patched"
    return new_js, False


def _step_03_batch(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """批量追加优化：新增 MF_AppendDateColumns，并把 MF_AddColumnsToSheets 的逐列循环
    改为「单条走旧路径 / 多条走批量路径」（行为中立搬迁自 patch_macro_incr 原第 3 段）。"""
    # ---- 批量追加优化：新增 MF_AppendDateColumns，并把 MF_AddColumnsToSheets 的
    #      逐列循环改为「单条走旧路径 / 多条走批量路径」（批量路径带降级兜底，行为不变）----
    # 批量函数：**老世代**（无当前版本标记）整体替换为最新版本（含护栏修正 + 块头同步），
    # 确保重打时修复老模板的 buggy 护栏；**已是当前世代**则原样保留。
    old_batch = brace_extract(new_js, "function MF_AppendDateColumns(ws, datesArr) {")
    if old_batch is None:
        new_js = new_js.replace(
            "function MF_AppendDateColumn(ws, date, opts) {",
            MF_APPEND_BATCH_FUNC + "\n\n" + "function MF_AppendDateColumn(ws, date, opts) {", 1)
        report["batch_func"] = "patched"
    elif BATCH_FUNC_VER in old_batch:
        # 【2026-10-21 · 幂等修复】已是**当前版本世代**（BATCH_FUNC_VER 标记在场）
        # ⇒ **不再整体替换**。
        #
        # 缺陷形态（实测复现，见 tests/test_template_patch_steps.py 的
        # test_step03_step12_roundtrip_keeps_block_hdr）：整体替换会把**别的补丁步
        # 注入进该函数的内容**一并抹掉 —— 具体是 _step_12_block_hdr 注入的
        # ``[BLOCK-HDR-V1]`` 块头行同步块（双块表块2 的日期取自其块头行）。
        # 而 _step_12 的判据是**全文标记**（别处已存在 BLOCK-HDR-V1 就判 already）
        # ⇒ 被抹掉的块**不会**再补回来 ⇒ **二次打补丁静默丢失块头行同步**
        # ⇒ 多日期批量追加时双块表块2 拿不到新日期（数据级后果）。
        #
        # ⚠ 因为判据是**版本标记**，"canonical 变了"必须**升版本号**（V3→V4），
        #   否则已打过旧版的模板会被这条规则挡住、永远拿不到新内容。
        report["batch_func"] = "already"
    else:
        new_js = new_js.replace(old_batch, MF_APPEND_BATCH_FUNC, 1)
        report["batch_func"] = "updated"

    batch_loop_done = BATCH_MARKER in new_js
    if not batch_loop_done:
        new_loop = (
            "            // 过滤已存在日期，收集待追加的新日期（避免重复追加/覆盖历史真实数据）\n"
            "            var newDates = [];\n"
            "            for (var p = 0; p < genDates.length; p++) {\n"
            "                var ds = _mfNormDate(genDates[p]);\n"
            '                if (_mfDateExists(ws, ds)) { existSkip++; _mfRunLog("跳过已存在日期列 " + ds + "（" + nm + "）"); continue; }\n'
            "                newDates.push(genDates[p]);\n"
            "            }\n"
            f"            {BATCH_MARKER} 单条走已验证路径；多条合并为单次插入（性能更优）\n"
            "            if (newDates.length === 1) {\n"
            "                var insCol = MF_AppendDateColumn(ws, newDates[0], { placeholder: \"\" });\n"
            "                _mfPrefillFromPreviousDate(ws, insCol);\n"
            "            } else if (newDates.length > 1) {\n"
            "                MF_AppendDateColumns(ws, newDates);\n"
            "            }"
        )
        replaced = _replace_for_loop(new_js, "for (var p = 0; p < genDates.length; p++) {", new_loop)
        if replaced is None:
            report["batch_loop"] = "error: anchor not found"
            return new_js, True
        new_js = replaced
        report["batch_loop"] = "patched"
    else:
        report["batch_loop"] = "already"
    return new_js, False


def _step_04_date_list(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """显式日期清单（GEN_DATE_LIST）支持（行为中立搬迁自 patch_macro_incr 原第 4 段）。"""
    # ---- 显式日期清单（GEN_DATE_LIST）支持 ----
    # 1) CFG.init：注入读取 GEN_DATE_LIST（getVal 在 init 闭包内，故在此就近注入）；
    #    若缺失则追加，已存在则跳过（幂等）。
    OLD_DL_INIT = 'this.GEN_START_DATE = (getVal("GEN_START_DATE", "") || "").toString().trim();'
    if OLD_DL_INIT in new_js and "this.GEN_DATE_LIST" not in new_js:
        new_js = new_js.replace(
            OLD_DL_INIT,
            OLD_DL_INIT + '\n                this.GEN_DATE_LIST = (getVal("GEN_DATE_LIST", "") || "").toString();',
            1)
        report["cfg_date_list"] = "patched"
    elif "this.GEN_DATE_LIST" in new_js:
        report["cfg_date_list"] = "already"

    # 2) applyDefaults：补齐默认值（空串）
    OLD_DL_DEF = 'this.GEN_START_DATE = "";'
    if OLD_DL_DEF in new_js and 'this.GEN_DATE_LIST = ""' not in new_js:
        new_js = new_js.replace(
            OLD_DL_DEF,
            OLD_DL_DEF + '\n            this.GEN_DATE_LIST = "";',
            1)
        report["cfg_def_date_list"] = "patched"
    elif 'this.GEN_DATE_LIST = ""' in new_js:
        report["cfg_def_date_list"] = "already"

    # 3) 注入 _mfParseDateList 解析函数（在 _mfReadGenParams 之前）
    if "function _mfParseDateList(" not in new_js:
        new_js = new_js.replace(
            "function _mfReadGenParams() {",
            _MF_PARSE_DATE_LIST + "\n\n" + "function _mfReadGenParams() {",
            1)
        report["parse_date_list"] = "patched"
    else:
        report["parse_date_list"] = "already"

    # 4) 重写 _mfReadGenParams 以读取/解析清单（brace_extract 整体替换，幂等）
    old_rp = brace_extract(new_js, "function _mfReadGenParams() {")
    if old_rp is None:
        report["read_gen_params"] = "error: anchor not found"
        return new_js, True
    # ⚠ 【2026-10-21 · 幂等修复（第二次修正 · 按实测证据定案）】
    #
    # 这里的判据三次改法都踩过坑，逐条留证（实测数据见下）：
    #
    # ① 只看函数内部的老判据（``DATE_LIST_MARKER in old_rp``）**恒为假**
    #    —— `[DATE-LIST-V1]` 标记实际落在**注入的解析函数**里（函数外）⇒
    #    ⇒ 二次执行时总是判「未改」⇒ 总是用 ``_NEW_READ_GEN_PARAMS`` 整体覆盖函数
    #    ⇒ **覆盖掉 _step_16_gen_fallback 注入的 `[GEN-PARAMS-FALLBACK-V1]` 回退块**
    #    ⇒ _step_16 重新注入时用的是常量里的**硬编码表名**形态
    #    ⇒ 而把硬编码表名升级成「按内容指纹定位」的 _step_18_recog 是**标记门控**的
    #    （`RECOG_VER` 在场就判 already，不再做那次全局替换）
    #    ⇒ **二次 patch 把模板从 `MF_FindConfigSheet(Application.ActiveWorkbook)`
    #    降级回 `Application.ActiveWorkbook.Sheets("_WeatherConfig")`**
    #    （实测：pass1=指纹定位 / pass2=硬编码表名；配置表一旦改名，宏就找不到它）。
    #
    # ② 改成看**整个 JS**（``DATE_LIST_MARKER in new_js``）能挡住 ① 的覆盖，
    #    但**太宽**：标记在解析函数里 ⇒ **老世代模板永远拿不到日期清单形态**
    #    （实测：老世代夹具 pass1 的 read_gen_params=already ⇒ `_mfReadGenParams`
    #    永远不被重写 ⇒ GEN_DATE_LIST 读了没人用 ⇒ 功能缺失）。
    #
    # ③ 本次定案：**判据落点必须是「本函数自己的形态特征」** —— 函数体内出现
    #    日期清单形态调用 `_mfParseDateList(dateListStr)` 即判「已是该形态」。
    #    · 老世代模板（函数体内无此调用）⇒ 判 patched ⇒ **重写、日期清单功能落地**；
    #    · 已打过补丁的模板（函数体内有该调用）⇒ 判 already ⇒ **不覆盖**
    #      ⇒ _step_16 的回退块与 _step_18 的指纹定位形态**原样保留** ⇒ 二次幂等。
    #    （`DATE_LIST_MARKER in old_rp` 作为**旧口径的兼容分支**保留：函数体内自带
    #      标记者视同已改，避免动到人工写过的形态。）
    if DATE_LIST_MARKER in old_rp or _READ_GEN_DATE_LIST_TOKEN in old_rp:
        report["read_gen_params"] = "already"
    else:
        new_js = new_js.replace(old_rp, _NEW_READ_GEN_PARAMS, 1)
        report["read_gen_params"] = "patched"

    # 5) MF_AddColumnsToSheets 完成提示：日期清单模式下列出“按清单精确追加 N 期”
    DL_MSG_OLD = '    if (gen.periods > 1) msg += "\\n（连续生成 " + gen.periods + " 期，间隔 " + gen.interval + " 天）";'
    if DL_MSG_OLD in new_js and "日期清单精确追加" not in new_js:
        DL_MSG_NEW = (
            '    if ((gen._dates && gen._dates.length > 1) || gen.periods > 1) {\n'
            '        if (gen._dates && gen._dates.length > 1) msg += "\\n（按日期清单精确追加 " + gen._dates.length + " 期）";\n'
            '        else msg += "\\n（连续生成 " + gen.periods + " 期，间隔 " + gen.interval + " 天）";\n'
            '    }'
        )
        new_js = new_js.replace(DL_MSG_OLD, DL_MSG_NEW, 1)
        report["date_list_msg"] = "patched"
    elif "日期清单精确追加" in new_js:
        report["date_list_msg"] = "already"
    return new_js, False


def _step_05_fix_rate(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """间隔感知速率补丁：注入 MF_FixRateFormula（幂等）（行为中立搬迁自 patch_macro_incr 原第 5 段）。"""
    # ---- 间隔感知速率补丁：注入 MF_FixRateFormula（幂等）----
    # 与 MF_AppendNextDateColumn 配套：每次成功追加后由后者自动调用，把变化速率/本次变量
    # 修正为按实际间隔天数计算（NJ/NI 动态引用末两日期列表头，NA 动态指向上一日期列）。
    if FIX_RATE_VER not in new_js:
        if "function MF_AddColumnsToSheets(" in new_js:
            new_js = new_js.replace(
                "function MF_AddColumnsToSheets(", MF_FIX_RATE_FUNC + "\n\n" + "function MF_AddColumnsToSheets(", 1)
            report["fix_rate"] = "patched"
        else:
            report["fix_rate"] = "error: anchor not found"
    else:
        report["fix_rate"] = "already"
    return new_js, False


def _step_06_prev_value(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """上次时间纯值化迁移 [PREV-VALUE-V1]：NI 不再写公式，改写静态序列号（行为中立搬迁自 patch_macro_incr 原第 6 段）。"""
    # ---- 上次时间纯值化迁移 [PREV-VALUE-V1]：NI 不再写公式，改写静态序列号 ----
    # 已打 FIX-RATE 补丁的旧文件不会重走 fix_rate 注入，故用标记门控做正文级迁移。
    if PREV_VALUE_VER not in new_js:
        NL = chr(10)
        _OLD_NI = NL.join([
            '                if (njCol > 0 && niCol > 0) {',
            '                    var fNJ = "=" + Llast + "$1";',
            '                    var fNI = "=" + Lprev + "$1";',
            '                    for (var r = r1; r <= r2; r++) {',
            '                        ws.Cells(r, njCol).Formula = fNJ;',
            '                        ws.Cells(r, niCol).Formula = fNI;',
            '                    }',
            '                    sheetFixed = true;',
            '                }'])
        _NEW_NI = NL.join([
            '                if (njCol > 0 && niCol > 0) {',
            '                    var fNJ = "=" + Llast + "$1";',
            '                    // [PREV-VALUE-V1] 上次时间=纯值非公式：追加后一律写上一日期列行1表头的',
            '                    // 静态序列号（单趟K=1时即追加前的"本次时间"，等价于复制本次并粘贴为值）。',
            '                    // 表头若为文本日期先归一为序列号，保证 NJ-NI 天数差可算。',
            '                    var pv = ws.Cells(1, prevDateCol).Value2;',
            '                    if (typeof pv === "string") {',
            '                        var pd = _mfDateFromStr(pv);',
            '                        if (pd instanceof Date && !isNaN(pd.getTime())) pv = _mfDateToSerial(pd);',
            '                    }',
            '                    for (var r = r1; r <= r2; r++) {',
            '                        ws.Cells(r, njCol).Formula = fNJ;',
            '                        ws.Cells(r, niCol).Value2 = pv;',
            '                    }',
            '                    sheetFixed = true;',
            '                }'])
        if _OLD_NI in new_js:
            new_js = new_js.replace(_OLD_NI, _NEW_NI, 1)
            report["prev_value"] = "patched"
        else:
            report["prev_value"] = "skipped: anchor not found"
    else:
        report["prev_value"] = "already"
    return new_js, False


def _step_07_silent_complete(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """完成报告静默门控 [SILENT-COMPLETE-V1]：finalizeExecution 的「完成」提示是裸
    MsgBox（未走 _mfNotify）（行为中立搬迁自 patch_macro_incr 原第 7 段）。"""
    # ---- 完成报告静默门控 [SILENT-COMPLETE-V1]：finalizeExecution 的「完成」提示是裸
    # MsgBox（未走 _mfNotify），自动化运行（SILENT_MODE=true）时仍弹「完成」阻塞流程。
    # 改法与 _mfNotify 一致：静默时改写 _RunLog，否则照旧弹窗。幂等（标记门控）。
    if SILENT_COMPLETE_VER not in new_js:
        _OLD_COMPLETE = 'MsgBox(perfReport, 0, "完成");'
        _NEW_COMPLETE = (
            SILENT_COMPLETE_VER + '\n'
            '    if (MF_IsSilent()) { try { _mfRunLog("[完成] " + perfReport); } catch (e) {} }'
            ' else { MsgBox(perfReport, 0, "完成"); }'
        )
        if _OLD_COMPLETE in new_js:
            new_js = new_js.replace(_OLD_COMPLETE, _NEW_COMPLETE, 1)
            report["silent_complete"] = "patched"
        else:
            report["silent_complete"] = "skipped: anchor not found"
    else:
        report["silent_complete"] = "already"
    return new_js, False


def _step_08_silent_gate(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """静默门控补全 [SILENT-GATE-V1]（行为中立搬迁自 patch_macro_incr 原第 8 段）。"""
    # ---- 静默门控补全 [SILENT-GATE-V1] ----
    # 自动化运行路径上的裸 MsgBox：静默时改写 _RunLog，否则照旧弹窗。幂等（标记门控）。
    if SILENT_GATE_VER not in new_js:
        _GATE_PAIRS = [
            ('        MsgBox("⚠️ 以下列在配置中存在但工作表表头中未找到，对应数据未能写入：\\n" + missingList, 0, "列缺失警告");',
             '        ' + SILENT_GATE_VER + ' 自动化静默时改写 _RunLog，不弹窗阻塞\n'
             '        if (MF_IsSilent()) { try { _mfRunLog("[列缺失] " + missingList); } catch (eG0) {} }'
             ' else { MsgBox("⚠️ 以下列在配置中存在但工作表表头中未找到，对应数据未能写入：\\n" + missingList, 0, "列缺失警告"); }'),
            ('        MsgBox(logMsg, 0, "日志列缺失警告");',
             '        ' + SILENT_GATE_VER + ' 自动化静默时改写 _RunLog，不弹窗阻塞\n'
             '        if (MF_IsSilent()) { try { _mfRunLog("[日志列缺失] " + logMsg); } catch (eG1) {} }'
             ' else { MsgBox(logMsg, 0, "日志列缺失警告"); }'),
            ('        MsgBox("宏已中断\\n\\n" + perfReport, 0, "中断");',
             '        ' + SILENT_GATE_VER + ' 自动化静默时改写 _RunLog，不弹窗阻塞\n'
             '        if (MF_IsSilent()) { try { _mfRunLog("[中断] " + perfReport); } catch (eG2) {} }'
             ' else { MsgBox("宏已中断\\n\\n" + perfReport, 0, "中断"); }'),
            ('            MsgBox(validation.message, 0, "配置验证失败");',
             '            ' + SILENT_GATE_VER + ' 自动化静默时改写 _RunLog，不弹窗阻塞\n'
             '            if (MF_IsSilent()) { try { _mfRunLog("[配置验证失败] " + validation.message); } catch (eG3) {} }'
             ' else { MsgBox(validation.message, 0, "配置验证失败"); }'),
            ('            MsgBox(validation.message, 1, "配置验证通过");',
             '            ' + SILENT_GATE_VER + ' 自动化静默时改写 _RunLog，不弹窗阻塞\n'
             '            if (MF_IsSilent()) { try { _mfRunLog("[配置验证通过] " + validation.message); } catch (eG4) {} }'
             ' else { MsgBox(validation.message, 1, "配置验证通过"); }'),
            ('        MsgBox("错误：" + e.message, 0, "运行错误");',
             '        ' + SILENT_GATE_VER + ' 自动化静默时改写 _RunLog，不弹窗阻塞\n'
             '        if (MF_IsSilent()) { try { _mfRunLog("[运行错误] " + e.message); } catch (eG5) {} }'
             ' else { MsgBox("错误：" + e.message, 0, "运行错误"); }'),
        ]
        n_gate = 0
        for _old_g, _new_g in _GATE_PAIRS:
            if _old_g in new_js:
                new_js = new_js.replace(_old_g, _new_g, 1)
                n_gate += 1
        report["silent_gate"] = "patched(%d/6)" % n_gate
    else:
        report["silent_gate"] = "already"
    return new_js, False


def _step_09_fixrate_batch(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """批量追加路径补修 [FIXRATE-BATCH-V1]（行为中立搬迁自 patch_macro_incr 原第 9 段）。"""
    # ---- 批量追加路径补修 [FIXRATE-BATCH-V1] ----
    if FIXRATE_BATCH_VER not in new_js:
        _OLD_A = '    var msg = label + "：已处理 " + okCount + " 张，跳过(禁用/无结构) " + skipCount + " 张。";'
        _NEW_A = (
            '    ' + FIXRATE_BATCH_VER + ' 批量追加后同样必须修复速率/本次变量公式\n'
            '    if (okCount > 0 && typeof MF_FixRateFormula === "function") {\n'
            '        try { MF_FixRateFormula(); } catch (eFR) {}\n'
            '    }\n'
            '    var msg = label + "：已处理 " + okCount + " 张，跳过(禁用/无结构) " + skipCount + " 张。";'
        )
        nA = 0
        if _OLD_A in new_js:
            new_js = new_js.replace(_OLD_A, _NEW_A, 1)
            nA = 1
        _OLD_B = ('        if (typeof MF_IsSheetEnabled === "function" '
                  '&& !MF_IsSheetEnabled(nm)) { skipCount++; continue; }')
        _NEW_B = (
            '        ' + FIXRATE_BATCH_VER + ' 按内容判定辅助表（配置表/天气表/下划线前缀），兼容改名\n'
            '        try {\n'
            '            var _auxWs = openSheet(wb, nm);\n'
            '            if (_auxWs && typeof MF_IsAuxSheet === "function" '
            '&& MF_IsAuxSheet(_auxWs)) { skipCount++; continue; }\n'
            '        } catch (eAux) {}\n'
            '        if (typeof MF_IsSheetEnabled === "function" '
            '&& !MF_IsSheetEnabled(nm)) { skipCount++; continue; }'
        )
        nB = 0
        if _OLD_B in new_js:
            new_js = new_js.replace(_OLD_B, _NEW_B, 1)
            nB = 1
        report["fixrate_batch"] = "patched(A=%d,B=%d)" % (nA, nB)
    else:
        report["fixrate_batch"] = "already"
    return new_js, False


def _step_10_switch_cache(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """开关表缓存 [SWITCH-CACHE-V1] + 双入口清空（行为中立搬迁自 patch_macro_incr 原第 10 段）。"""
    # ---- 开关表缓存 [SWITCH-CACHE-V1] + 双入口清空 ----
    if SWITCH_CACHE_VER not in new_js:
        nSC = 0
        #    【注入顺序 · 关键】本补丁块排在 RECOG 之前，此时模板里仍是原始写法
        #    `wb.Sheets("_WeatherConfig")`（要等 RECOG 步骤 2 才被替换为 MF_FindConfigSheet）。
        #    故锚点必须用**原始写法**；而替换后的新代码直接写成 MF_FindConfigSheet(wb)，
        #    这样后续 RECOG 的全局 replace 在新代码中找不到目标，不会被误替换
        #    （即绕开 P0-1 的「先注入后全局替换」陷阱）。
        _OLD_SC = ('function MF_IsSheetEnabled(name) {\n'
                   '    try {\n'
                   '        if (typeof CFG !== "undefined" && CFG.SHEETS && '
                   'CFG.SHEETS.hasOwnProperty(name)) {\n'
                   '            return CFG.SHEETS[name] !== false;\n'
                   '        }\n'
                   '    } catch (e) {}\n'
                   '    try {\n'
                   '        var wb = Application.ActiveWorkbook;\n'
                   '        var ws = wb.Sheets("_WeatherConfig");\n'
                   '        var map = readSheetSwitches(ws);\n'
                   '        if (map.hasOwnProperty(name)) return map[name] !== false;\n'
                   '        return true; // 不在开关表中 → 默认启用\n'
                   '    } catch (e) {\n'
                   '        return true; // 配置表缺失 → 默认启用\n'
                   '    }\n'
                   '}')
        _NEW_SC = ('function MF_IsSheetEnabled(name) {\n'
                   '    try {\n'
                   '        if (typeof CFG !== "undefined" && CFG.SHEETS && '
                   'CFG.SHEETS.hasOwnProperty(name)) {\n'
                   '            return CFG.SHEETS[name] !== false;\n'
                   '        }\n'
                   '    } catch (e) {}\n'
                   '    ' + SWITCH_CACHE_VER + ' 工作簿级 memo：'
                   'typeof CFG 恒为 "undefined"（CFG 是 initGlobals 的局部变量），'
                   '上面分支从不生效，每次都要重建整张开关表。\n'
                   '    try {\n'
                   '        var wb = Application.ActiveWorkbook;\n'
                   '        var key = wb ? (String(wb.FullName) + "|" + String(wb.Name)) : "";\n'
                   '        if (_mfSwitchCache && _mfSwitchCache.key === key) {\n'
                   '            if (_mfSwitchCache.map.hasOwnProperty(name)) '
                   'return _mfSwitchCache.map[name] !== false;\n'
                   '            return true;\n'
                   '        }\n'
                   '        var ws = MF_FindConfigSheet(wb);\n'
                   '        var map = readSheetSwitches(ws);\n'
                   '        _mfSwitchCache = { key: key, map: map };\n'
                   '        if (map.hasOwnProperty(name)) return map[name] !== false;\n'
                   '        return true; // 不在开关表中 → 默认启用\n'
                   '    } catch (e) {\n'
                   '        return true; // 配置表缺失 → 默认启用\n'
                   '    }\n'
                   '}')
        if _OLD_SC in new_js:
            new_js = new_js.replace(_OLD_SC, _NEW_SC, 1)
            nSC += 1
        # B) 在两个宏入口清空缓存：Python 每次 app.Run 是一次独立执行，入口清空可保证
        #    绝不跨 Run 读取陈旧开关（exe 在轮与轮之间可能改写开关配置）。
        _OLD_ENT1 = ('function MF_AppendNextDateColumn() {\n'
                     '    // [APPEND-NEXT-V2]')
        _NEW_ENT1 = ('function MF_AppendNextDateColumn() {\n'
                     '    ' + SWITCH_CACHE_VER + ' 入口清空开关缓存，避免跨 Run 读到陈旧开关\n'
                     '    _mfSwitchCache = null;\n'
                     '    // [APPEND-NEXT-V2]')
        if _OLD_ENT1 in new_js:
            new_js = new_js.replace(_OLD_ENT1, _NEW_ENT1, 1)
            nSC += 1
        _OLD_ENT2 = 'function MF_AddColumnsToSheets(sheetList, label) {\n'
        _NEW_ENT2 = ('function MF_AddColumnsToSheets(sheetList, label) {\n'
                     '    ' + SWITCH_CACHE_VER + ' 入口清空开关缓存\n'
                     '    _mfSwitchCache = null;\n')
        if _OLD_ENT2 in new_js:
            new_js = new_js.replace(_OLD_ENT2, _NEW_ENT2, 1)
            nSC += 1
        # C) 声明模块级缓存变量（置于首个函数之前，JSA 模块顶层只允许声明）
        if 'var _mfSwitchCache = null;' not in new_js.split('function MF_IsSheetEnabled')[0]:
            new_js = new_js.replace(
                'function MF_IsSheetEnabled(name) {',
                '// ' + SWITCH_CACHE_VER + ' 工作表开关 memo（工作簿级），由宏入口清空\n'
                'var _mfSwitchCache = null;\n'
                'function MF_IsSheetEnabled(name) {', 1)
            nSC += 1
        report["switch_cache"] = "patched(%d/4)" % nSC
    else:
        report["switch_cache"] = "already"
    return new_js, False
