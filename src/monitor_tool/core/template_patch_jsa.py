# -*- coding: utf-8 -*-
"""JSA **注入资产**（``template_steps.py`` 拆出 · §108 行数债轮 · LINE-50）。

这个模块只放**「注入什么」**：会被拼进宏 JS 的文本常量与它们的版本标记
（零参天气刷新入口 / 零参预填入口 / 生成参数回退 / 作用域上提 …）。

**「怎么注入」留在** ``core/template_steps*.py``（门面 + 6 个语义化子模块，§144）：
各 ``_step_xx`` + ``_PATCH_STEPS`` 顺序表 ⇒ 方向单一（steps → jsa）⇒ **不成环**。

为什么拆（与本仓上一轮同原则）
----------------------------
``template_steps.py`` 混着两种层次：**注入什么**（资产）与**怎么注入**（步逻辑）
⇒ 改资产的人要翻 30 个步、改步的人要翻长 JSA ⇒ 冲突面大、review 难。
（同一条原则的上一次应用：``template_patch.py`` 拆出 ``template_steps.py`` 时，
分的是「改 JS 文本」vs「改 .xlsm 包」。）

⚠ **搬移不改行为**：按精确行区间剪切（不手抄）⇒ 字节级一致；
判据是**黄金基线** ``tools/_golden_patch_macro.py check``
（比对 patch_macro_incr 输出 JS 的 sha256 与报告逐键），不是本文件的排版。
"""

from __future__ import annotations

# ===================== 作用域修复（"追加 0 列"根因，2026-08-29） =====================
# 病因：isSystemSheet / getActualReportSheets / readSheetSwitches / addConfigInstructions
#       被嵌套定义在 initGlobals() 内部成为【局部函数】，而顶层的 findSheetsByPattern /
#       MF_IsSheetEnabled / getConfigTemplate 调用它们 → ReferenceError →
#       「一键合并执行」4 个位移步骤全部失败（弹「失败」）、单表开关静默失效、
#       不写任何结束日志 → 表现为"宏执行成功却追加 0 列"。
SCOPE_HOIST_VER = "// [SCOPE-HOIST-V1]"
GEN_FALLBACK_VER = "// [GEN-PARAMS-FALLBACK-V1]"
SILENT_FIX_VER = "// [SILENT-FIX-V1]"
HOIST_FUNCS = ("isSystemSheet", "getActualReportSheets", "readSheetSwitches",
               "addConfigInstructions")

OLD_READ_GEN = '''    try {
        if (typeof STATE !== "undefined" && STATE && STATE.CFG) {
            periods = parseInt(STATE.CFG.GEN_PERIODS, 10);
            interval = parseInt(STATE.CFG.GEN_INTERVAL_DAYS, 10);
            startDateStr = (STATE.CFG.GEN_START_DATE || "").toString().trim();
            dateListStr = (STATE.CFG.GEN_DATE_LIST || "").toString();
        }
    } catch (e) {}'''

# 静默模式判定修复：MF_IsSilent 原引用全局 STATE（实为函数局部、不可见）→ 恒 false，
# 导致 SILENT_MODE 配置与"自动化调用抑制弹窗"预案全部失效，逐轮宏的
# 「变化速率修复」等诊断通知每轮弹 MsgBox 阻塞流程。修法：自初始化 CFG 后判定
# （与 MF_AppendNextDateColumn 的自初始化模式一致）。旧函数体（按 STATE 判定）
# 已废弃，由 _step_17_silent_fix 用 brace_extract 动态定位后整体替换为下述新实现。
NEW_IS_SILENT = '''function MF_IsSilent() {
    ''' + SILENT_FIX_VER + ''' 原判定引用全局 STATE（实为函数局部、不可见）→ 恒 false；
    // 改为自初始化 CFG 后判定（与 MF_AppendNextDateColumn 同一模式），
    // 使 SILENT_MODE 配置真正生效：自动化执行时通知改写 _RunLog 而非弹 MsgBox。
    try {
        var _S = initGlobals();
        if (_S && _S.CFG) {
            try { _S.CFG.init(Application.ActiveWorkbook); } catch (e0) {}
            if (_S.CFG.SILENT) return true;
        }
    } catch (e) {}
    try { if (Application.Visible === false) return true; } catch (e) {}
    return false;
}'''

NEW_READ_GEN = '''    try {
        if (typeof STATE !== "undefined" && STATE && STATE.CFG) {
            periods = parseInt(STATE.CFG.GEN_PERIODS, 10);
            interval = parseInt(STATE.CFG.GEN_INTERVAL_DAYS, 10);
            startDateStr = (STATE.CFG.GEN_START_DATE || "").toString().trim();
            dateListStr = (STATE.CFG.GEN_DATE_LIST || "").toString();
        } else {
            ''' + GEN_FALLBACK_VER + ''' STATE 是函数局部变量、此处不可见 → 直接读配置表
            // （与 MF_IsEnabled / MF_IsSheetEnabled 同一回退策略）。
            // 无此回退时 GEN_PERIODS 等恒为默认值，单趟执行永远只追加 1 期。
            var _cs = Application.ActiveWorkbook.Sheets("_WeatherConfig");
            var _lastR = _cs.Cells(_cs.Rows.Count, 1).End(getExcelConsts().XL_UP).Row;
            for (var _gr = 1; _gr <= _lastR; _gr++) {
                var _gk = _cs.Cells(_gr, 1).Value2;
                if (!_gk) continue;
                var _gks = _gk.toString().trim();
                var _gv = _cs.Cells(_gr, 2).Value2;
                if (_gv === null || _gv === undefined) continue;
                if (_gks === "GEN_PERIODS") { periods = parseInt(_gv.toString().trim(), 10); }
                else if (_gks === "GEN_INTERVAL_DAYS") { interval = parseInt(_gv.toString().trim(), 10); }
                else if (_gks === "GEN_START_DATE") { startDateStr = _gv.toString().trim(); }
                else if (_gks === "GEN_DATE_LIST") { dateListStr = _gv.toString(); }
            }
        }
    } catch (e) {}'''

# ===================== 零参天气刷新入口（MF_RefreshWeather）=====================
# 为什么必须注入一个**零参**包装（2026-10-23 真机实证）
# -----------------------------------------------------------
# 宏里的天气运行器是 ``WeatherByHeader_Engineering_CrossValidator(sheetName)``：
#   · 它**带参** ⇒ COM 的 ``app.Run``（**只认零参函数**）调不动
#     ⇒ exe 侧无法在「逐轮路径（连续导出）」里刷新天气（逐轮宏本身不含天气步）；
#   · 它内部 ``createSheetContext(STATE, undefined)`` 取的是 ``app.ActiveSheet``
#     ⇒ **必须先把天气表激活**，否则天气会写进别的表（这正是 2026-10-22 那次
#     「报告天气恒为 0」的第一根因）。
# ⇒ 本包装：定位天气表（按内容指纹，兼容改名）→ 激活 → 调天气运行器。
WEATHER_REFRESH_VER = "// [WEATHER-REFRESH-V1]"


MF_REFRESH_WEATHER_FUNC = '''function MF_FindWeatherSheet(wb) {
    // 天气表定位：按**内容指纹**（行1 命中天气关键词 ≥2）⇒ 用户改了表名也认得出；
    // 排除配置表与下划线辅助表（它们也是「辅助表」但不是天气表）。
    var sheets = wb.Worksheets;
    var cfg = null;
    try { if (typeof MF_FindConfigSheet === "function") cfg = MF_FindConfigSheet(wb); } catch (e) { cfg = null; }
    var fallback = null;
    for (var i = 1; i <= sheets.Count; i++) {
        var ws = null; try { ws = sheets(i); } catch (e) { continue; }
        var nm = ws.Name; if (!nm) continue;
        if (nm.indexOf("_") === 0) continue;                 // 下划线辅助表
        if (cfg && ws.Name === cfg.Name) continue;          // 配置表
        var cc = ws.UsedRange.Columns.Count; if (cc > 60) cc = 60;
        var hits = 0;
        for (var c = 1; c <= cc; c++) {
            var h = ws.Cells(1, c).Value2;
            if (h === null || h === undefined) continue;
            var hs = h.toString();
            if (hs.indexOf("天气") >= 0 || hs.indexOf("气温") >= 0 || hs.indexOf("城市") >= 0 ||
                hs.indexOf("降水量") >= 0 || hs.indexOf("风速") >= 0 || hs.indexOf("日照") >= 0) hits++;
        }
        if (hits < 2) continue;
        if (nm === "天气查询") return ws;                    // 标准名优先（确定性）
        if (!fallback) fallback = ws;                        // 否则取第一个命中者
    }
    return fallback;
}

function MF_RefreshWeather() {
    // ''' + WEATHER_REFRESH_VER + ''' 零参天气刷新：定位天气表 → 激活 → 调天气运行器。
    // 零参是**硬要求**：COM 的 app.Run 只接受零参函数（带参的天气运行器调不动）。
    var wb = null;
    try { wb = Application.ActiveWorkbook; } catch (e) { wb = null; }
    if (!wb) return "no-workbook";
    var ws = null;
    try { ws = MF_FindWeatherSheet(wb); } catch (e) { ws = null; }
    if (!ws) {
        try { _mfRunLog("[天气刷新] 没找到天气表（按内容指纹）"); } catch (e2) {}
        return "no-weather-sheet";
    }
    try { ws.Activate(); } catch (e3) {}
    try {
        if (typeof WeatherByHeader_Engineering_CrossValidator === "function") {
            WeatherByHeader_Engineering_CrossValidator();
            return "ok";
        }
    } catch (e4) {
        try { _mfRunLog("[天气刷新] 调用失败：" + e4.message); } catch (e5) {}
        return "error";
    }
    try { _mfRunLog("[天气刷新] 宏里没有天气运行器（WeatherByHeader_Engineering_CrossValidator）"); } catch (e6) {}
    return "no-runner";
}'''

# ===================== 零参预填入口（MF_PrefillNewColumn）=====================
# 为什么必须注入一个**零参**包装（2026-10-25 · T2 阶段 2 切片②）
# -----------------------------------------------------------
# 宏的预填是 ``_mfPrefillFromPreviousDate(ws, insCol)``：**带参** ⇒ COM 的
# ``app.Run``（**只认零参函数**）调不动 ⇒ Python 侧自己插完列之后**没法让宏填值**。
# ⇒ 本包装：定位「刚插入的那一列」→ 调**宏自己的**预填函数。
#
# ⚠ **预填的语义必须留在宏里**：它要判别「累计模型 / 增量模型」（看 RAND 列公式是否
#   含 ``$I$``）、要处理合并单元格（MERGE-FILL-V1）、还要在双块表上回写块头行
#   （BLOCK-HDR-RESTORE-V1）⇒ Python 侧复刻任何一条都是本仓最禁的
#   「同一语义两处实现」⇒ **只注入入口，不搬逻辑**。
PREFILL_NEW_VER = "// [PREFILL-NEW-V1]"

MF_PREFILL_NEW_FUNC = '''function MF_PrefillNewColumn() {
    // ''' + PREFILL_NEW_VER + ''' 零参预填：Python 侧自己插完列后，把**新列的值**交给宏填。
    // 零参是**硬要求**：COM 的 app.Run 只接受零参函数（带参的预填调不动）。
    //
    // 定位新列用「appendCol - 1」——那是**宏自己的算式**（批量追加里就是
    // `_mfPrefillFromPreviousDate(ws, np.appendCol - n + j)`，n=1 即此）：
    // 插完列后重检画像，appendCol 恰是**新列的下一列**（日期矩阵与分析区之间本就
    // 隔 1 个空列 ⇒ 插入后那格仍为空 ⇒ 不触发 appendCol 的「非空则退到
    // true_max+1」兜底）⇒ 减一即新列。
    var wb = null;
    try { wb = Application.ActiveWorkbook; } catch (e) { wb = null; }
    if (!wb) return "no-workbook";
    var sheets = wb.Worksheets;
    var done = 0;
    for (var i = 1; i <= sheets.Count; i++) {
        var ws = null;
        try { ws = sheets(i); } catch (e0) { continue; }
        var nm = "";
        try { nm = String(ws.Name || ""); } catch (e1) { continue; }
        if (!nm) continue;
        if (nm.indexOf("_") === 0) continue;                   // 下划线辅助表（含 _RunLog）
        // 与宏的追加路径**同款**过滤：辅助表 / 表级开关关掉的表 ⇒ 一律不碰
        if (typeof MF_IsAuxSheet === "function") { try { if (MF_IsAuxSheet(ws)) continue; } catch (e2) {} }
        if (typeof MF_IsSheetEnabled === "function") { try { if (!MF_IsSheetEnabled(nm)) continue; } catch (e3) {} }
        var prof = null;
        try { prof = MF_DetectSheet(ws); } catch (e4) { continue; }
        if (!prof || !prof.appendCol || prof.appendCol < 2) continue;
        if (!prof.blocks) continue;
        var insCol = prof.appendCol - 1;
        // 该列必须是**日期列**（Python 侧写的表头是序列号 ⇒ 宏认得出）
        var isDateCol = false;
        try {
            for (var b = 0; b < prof.blocks.length && !isDateCol; b++) {
                var dcs = prof.blocks[b].dateCols;
                for (var j = 0; j < dcs.length; j++) {
                    if (dcs[j].col === insCol) { isDateCol = true; break; }
                }
            }
        } catch (e5) { isDateCol = false; }
        if (!isDateCol) continue;
        if (typeof _mfPrefillFromPreviousDate !== "function") continue;
        try { _mfPrefillFromPreviousDate(ws, insCol); done++; } catch (e6) { }
    }
    try { _mfRunLog("[B层插列] 预填完成：" + done + " 张表"); } catch (e7) {}
    return "prefilled:" + done;
}'''
