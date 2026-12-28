# -*- coding: utf-8 -*-
"""JSA 补丁后加步 26–29：块头恢复 / 零参天气刷新 / 天气历史窗口 / 零参预填入口。

⚠ 编号只标记「后加」，**不代表执行顺序**；顺序一律以门面 ``_PATCH_STEPS`` 为准。

【W2-3 · 2026-10-30 · §144 行数债轮】从 ``core/template_steps.py``（1681 行）按
**职责边界**拆出。拆分口径：``template_js_text`` 只做 JS 文本/结构操作；本模块只含
后加步 26–29；``template_steps.py`` 退化为**门面 + 编排表**（同名再导出 ⇒ 外部引用零改动）。

⚠ **纯搬移**：函数体、判定文本与注入文本**逐字未改**；``_PATCH_STEPS`` 的执行顺序
仍由门面单一维护。等价判据 = 黄金基线 ``tools/_golden_patch_macro.py check``
（真模板样本 JS sha256 + report 逐键）+ ``tests/test_template_macro.py``。
"""
from __future__ import annotations

from monitor_tool.core.template_js_text import (
    brace_extract,
)
from monitor_tool.core.template_patch_jsa import (  # noqa: F401
    MF_PREFILL_NEW_FUNC,
    MF_REFRESH_WEATHER_FUNC,
    PREFILL_NEW_VER,
    WEATHER_REFRESH_VER,
)
from monitor_tool.core.template_vba import (  # noqa: F401
    _BLOCK_HDR_RESTORE_JS,
    BLOCK_HDR_RESTORE_VER,
    NEW_MAX_DAYS_PAST,
    OLD_MAX_DAYS_PAST,
    WEATHER_HISTORY_VER,
)


def _step_27_weather_refresh(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """注入**零参**天气刷新入口 ``MF_RefreshWeather``（幂等）。

    为什么必须（2026-10-23 真机实证）
    ------------------------------
    「逐轮路径（连续导出）」的宏是 ``MF_AppendNextDateColumn``，它**不含天气步**；
    而宏里唯一的天气运行器 ``WeatherByHeader_Engineering_CrossValidator(sheetName)``
    **带参** ⇒ COM 的 ``app.Run``（只认零参函数）调不动 ⇒ 逐轮产出的报告
    天气栏永远是旧值/空。
    ⇒ 本步注入一个零参包装：定位天气表（内容指纹）→ 激活 → 调天气运行器。

    注入点：``</codetext>`` **之前**（codetext 之外的内容会被 ``_normalize_shell``
    整体丢弃 —— 2026-08-30 致命坑，见 ``_step_18_recog`` 注释）。
    幂等：版本标记 + 函数存在性**双判**（缺一即重打）。
    """
    if WEATHER_REFRESH_VER in new_js and "function MF_RefreshWeather(" in new_js:
        report["weather_refresh"] = "already"
        return new_js, False
    if "</codetext>" not in new_js:
        report["weather_refresh"] = "error: </codetext> anchor not found"
        return new_js, False
    new_js = new_js.replace("</codetext>", "\n" + MF_REFRESH_WEATHER_FUNC + "\n</codetext>", 1)
    report["weather_refresh"] = "patched"
    return new_js, False


def _step_29_prefill_new_column(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """注入**零参**预填入口 ``MF_PrefillNewColumn``（幂等）。

    为什么必须注入（2026-10-25 · T2 阶段 2 切片②）
    ------------------------------------------------
    宏的预填 ``_mfPrefillFromPreviousDate(ws, insCol)`` **带参** ⇒ COM 的
    ``app.Run``（**只认零参函数**）调不动 ⇒ Python 侧自己插完列之后**没法让宏填值**。
    ⇒ 本步注入一个**零参**包装：定位「刚插入的那一列」→ 调宏自己的预填函数。

    ⚠ **为什么定位用「appendCol - 1」而不是别的算法**
    那是**宏自己的算式**：批量追加里就是
    ``_mfPrefillFromPreviousDate(ws, np.appendCol - n + j)``（n=1 即 ``appendCol - 1``）
    ⇒ 插完列后重检画像，``appendCol`` 恰是**新列的下一列**（日期矩阵与分析区之间
    本就隔 1 个空列 ⇒ 插入后那格仍为空 ⇒ 不触发 appendCol 的「非空则退到
    true_max+1」兜底）⇒ 减一即新列。
    ⇒ **预填的语义（累计/增量模型判别、合并格处理、块头行回写）全部留在宏里**，
    Python 侧**不复制任何一条**（否则就是本仓最禁的「同一语义两处实现」）。

    注入点：``</codetext>`` **之前**（codetext 之外的内容会被 ``_normalize_shell``
    整体丢弃 —— 2026-08-30 致命坑，见 ``_step_18_recog`` 注释）。
    幂等：版本标记 + 函数存在性**双判**（缺一即重打；E10 的教训）。
    """
    if PREFILL_NEW_VER in new_js and "function MF_PrefillNewColumn(" in new_js:
        report["prefill_new"] = "already"
        return new_js, False
    if "</codetext>" not in new_js:
        report["prefill_new"] = "error: </codetext> anchor not found"
        return new_js, False
    new_js = new_js.replace("</codetext>", "\n" + MF_PREFILL_NEW_FUNC + "\n</codetext>", 1)
    report["prefill_new"] = "patched"
    return new_js, False


def _step_26_block_hdr_restore(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """块头行日期**回写** [BLOCK-HDR-RESTORE-V1]：预填收尾把新列行1 的日期写回各块头行。

    缺陷形态（2026-10-21 真机取证，见 logs/_probe_block_hdr.py）：
      预填 `_mfPrefillFromPreviousDate` 把**上一列的整列值**（rows 2..maxRow）复制到新列
      ⇒ 双块表的**块2 表头行**（如立柱水平位移的行 47）也在其中 ⇒ 它上面的日期被复制成
      **上一个日期** ⇒ 把 ``[BLOCK-HDR-V1]`` 同步块刚写进去的新日期**覆盖掉**
      ⇒ 块2 永远认不出新日期（`_mfFindDateCol(块2)` 恒 -1）
      ⇒ 连带：``[BLOCK-HDR-V1]``（2026-08-30 加的）**至今从未真正生效**。

    修法：回写必须放在**预填内部**（预填是两条追加路径共同的最后一写）
      ⇒ 预填收尾时，把**新列行1 的日期**复制到各块的块头行
      ⇒ 值取行1 ⇒ 无需知道日期本身 ⇒ 对两条路径都成立、且不改变任何数据行的语义。
    """
    old_fn = brace_extract(new_js, "function _mfPrefillFromPreviousDate(ws, insCol) {")
    if old_fn is None:
        report["block_hdr_restore"] = "error: anchor not found"
        return new_js, True
    if BLOCK_HDR_RESTORE_VER in old_fn:
        report["block_hdr_restore"] = "already"
        return new_js, False
    # 插到函数体末尾（最后一个闭合括号之前）
    cut = old_fn.rstrip().rfind("}")
    if cut < 0:
        report["block_hdr_restore"] = "error: anchor not found"
        return new_js, True
    new_fn = old_fn[:cut] + _BLOCK_HDR_RESTORE_JS + old_fn[cut:]
    new_js = new_js.replace(old_fn, new_fn, 1)
    report["block_hdr_restore"] = "patched"
    return new_js, False


def _step_28_weather_history(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """天气历史窗口 365 天 -> 3650 天 [WEATHER-HISTORY-V1]（幂等）。

    为什么必须（2026-10-23 真机实证 · 根因）
    ----------------------------------------
    宏判「日期无效或超范围」的闸门是 ``dateObj < minD``，
    而 ``minD = today - SYS.MAX_DAYS_PAST 天``。原值 **365 天** ⇒
    **回填历史期**（本工具主场景：把 2020~2021 年的监测数据补进模板）
    的日期必然超窗 ⇒ 宏写「日期无效或超范围」⇒ 天气栏 **N/A**、
    ``_RunLog`` 记「API请求总数：0 次」。

    真机对照证据（``logs/_probe_weather_root.py``，用户真实模板）：
      · 日期格 = 模板自带的 ``2020-08-08`` ⇒ 天气全 N/A、API 0 次；
      · 日期格 = 本轮推进出来的 ``2026-10-23`` ⇒ **真实天气**
        （小雨 13°C~22°C / 11.7 km/h）、API 1 次。
    ⇒ 机制本身是好的，**唯一**拦路虎就是这个窗口。

    锚点唯一性：实测 donor 宏全文只有 **1 处** ``MAX_DAYS_PAST: 365,``。

    幂等：版本标记 + 常量值**双判**（缺一即重打）。
    """
    if WEATHER_HISTORY_VER in new_js and "MAX_DAYS_PAST: 3650," in new_js:
        report["weather_history"] = "already"
        return new_js, False
    if OLD_MAX_DAYS_PAST in new_js:
        new_js = new_js.replace(OLD_MAX_DAYS_PAST, NEW_MAX_DAYS_PAST, 1)
        report["weather_history"] = "patched"
        return new_js, False
    if "MAX_DAYS_PAST: 3650," in new_js:
        # 值已放宽但**缺版本标记**（例如手工改过）⇒ 补标记，保证 is_patched 口径一致。
        new_js = new_js.replace(
            "MAX_DAYS_PAST: 3650,",
            "MAX_DAYS_PAST: 3650,     " + WEATHER_HISTORY_VER,
            1)
        report["weather_history"] = "patched(marker-only)"
        return new_js, False
    report["weather_history"] = "error: anchor not found"
    return new_js, False


#: P1 宏内速率修正抑制门标记（默认关；仅当 Python P1 启用时由零参宏置位）。
P1_FIXRATE_GATE_VER = "// [P1-FIXRATE-GATE-V1]"

P1_FIXRATE_GATE_HELPER = '''// P1 接管时抑制宏内 MF_FixRateFormula（默认关，零参宏置位/复位）
var MF_P1_TAKEOVER_ACTIVE = false;
function MF_P1TakeoverOn() { MF_P1_TAKEOVER_ACTIVE = true; return MF_P1_TAKEOVER_ACTIVE; }
function MF_P1TakeoverOff() { MF_P1_TAKEOVER_ACTIVE = false; return MF_P1_TAKEOVER_ACTIVE; }
function MF_IsP1Takeover() { return MF_P1_TAKEOVER_ACTIVE === true; }'''


def _step_31_p1_fixrate_gate(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """注入 P1 宏内速率修正抑制门（幂等；默认关，不改既有模板行为）。"""
    old_fn = brace_extract(new_js, "function MF_FixRateFormula() {")
    if old_fn is None:
        report["p1_fixrate_gate"] = "error: anchor not found"
        return new_js, True
    has_helper = "function MF_IsP1Takeover(" in new_js
    has_guard = P1_FIXRATE_GATE_VER in old_fn
    if has_helper and has_guard:
        report["p1_fixrate_gate"] = "already"
        return new_js, False
    if not has_helper:
        new_js = new_js.replace("function MF_FixRateFormula() {",
                                P1_FIXRATE_GATE_HELPER + "\nfunction MF_FixRateFormula() {", 1)
        old_fn = brace_extract(new_js, "function MF_FixRateFormula() {")
        if old_fn is None:
            report["p1_fixrate_gate"] = "error: anchor not found"
            return new_js, True
    if not has_guard:
        brace_pos = old_fn.find("{")
        guard = ('\n    // [P1-FIXRATE-GATE-V1] P1 接管时跳过宏内速率修正（Python 侧负责）'
                 '\n    if (typeof MF_IsP1Takeover === "function" && MF_IsP1Takeover()) '
                 'return "P1 接管：跳过宏内速率修正";')
        new_fn = old_fn[:brace_pos + 1] + guard + old_fn[brace_pos + 1:]
        new_js = new_js.replace(old_fn, new_fn, 1)
    report["p1_fixrate_gate"] = "patched"
    return new_js, False
