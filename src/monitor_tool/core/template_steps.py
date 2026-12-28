# -*- coding: utf-8 -*-
"""JSA 补丁**步骤机门面**（W2-3 · 2026-10-30 · §144 行数债轮）。

这块是**一条完整的能力链**：把「解码后的宏 JS」按 29 个**同签名**的增量步骤
改写成新世代（期数上限 / 预填 / 批量追加 / 日期清单 / 速率修正 / 静默门控 /
开关缓存 / 块头行同步 / 作用域上提 / 生成参数回退 / 改名鲁棒识别 / 滚动量化 /
时程图 / 天气刷新与历史窗口 …），每步返回 ``(新JS, 是否中止)``。

为什么拆（§144）
----------------
本模块曾是 1681 行：**编排表**（本文件）、**28/29 个步骤**、**文本助手**三层混在
一处 ⇒ 改步骤的人要跨 1600 行 review，冲突面大。现按职责拆分：

  · ``template_js_text``        —— 纯 JS 文本/结构助手（无补丁语义）
  · ``template_steps_prefill``  —— 步骤 01–10（世代改写第一批）
  · ``template_steps_detect``   —— 步骤 11–18（检测与鲁棒性）
  · ``template_steps_writeback``—— 步骤 19–24（净化与批量写回）
  · ``template_steps_vectorize``—— 步骤 25（速率整块写）
  · ``template_steps_extras``   —— 后加步 26–29（块头恢复/天气/零参预填入口）

**本文件只保留两件事**：同名再导出（⇒ 外部 ``from ...template_steps import X``
零改动）+ ``_PATCH_STEPS`` **顺序表单一真源**（顺序即执行顺序，不可调换）。

⚠ **搬移不改行为**：29 个步骤的**判定与注入文本逐字未改**、**执行顺序逐字未改**。
真正的判据是**黄金基线** ``tools/_golden_patch_macro.py``（真模板 + 未打补丁样本，
比对 patch_macro_incr 输出 JS 的 sha256 与报告逐键）、``tests/test_template_macro.py``
与真机 E2E，不是本文件的排版。

⚠ 依赖方向：本模块只依赖 ``core/template_js_text`` / 各步骤子模块 /
``core/template_vba`` / ``core/template_patch_jsa`` ⇒ **不反向 import
template_patch** ⇒ 无循环依赖（AST 双向闭合校验见开发日志 §100/§144）。
"""
from __future__ import annotations

# —— 文本层助手（同名再导出：template_patch 仍从这里取） ——
from monitor_tool.core.template_js_text import (  # noqa: F401
    _find_block,
    _replace_for_loop,
    brace_extract,
    dedup_top_functions,
    hoist_nested_functions,
    strip_top_level_module_export,
)

# —— 注入资产常量（真源在 template_patch_jsa；此处仅保持既有导入面不变） ——
from monitor_tool.core.template_patch_jsa import (  # noqa: F401
    GEN_FALLBACK_VER,
    HOIST_FUNCS,
    MF_PREFILL_NEW_FUNC,
    MF_REFRESH_WEATHER_FUNC,
    NEW_IS_SILENT,
    NEW_READ_GEN,
    OLD_READ_GEN,
    PREFILL_NEW_VER,
    SCOPE_HOIST_VER,
    SILENT_FIX_VER,
    WEATHER_REFRESH_VER,
)

# —— 步骤 11–18 ——
from monitor_tool.core.template_steps_detect import (  # noqa: F401
    _step_11_detect_batch,
    _step_12_block_hdr,
    _step_13_append_next,
    _step_14_detect_filter,
    _step_15_scope_hoist,
    _step_16_gen_fallback,
    _step_17_silent_fix,
    _step_18_recog,
)

# —— 后加步 26–29 ——
from monitor_tool.core.template_steps_extras import (  # noqa: F401
    _step_26_block_hdr_restore,
    _step_27_weather_refresh,
    _step_28_weather_history,
    _step_29_prefill_new_column,
    _step_31_p1_fixrate_gate,
)

# —— 步骤 01–10 ——
from monitor_tool.core.template_steps_prefill import (  # noqa: F401
    _step_01_m1,
    _step_02_prefill,
    _step_03_batch,
    _step_04_date_list,
    _step_05_fix_rate,
    _step_06_prev_value,
    _step_07_silent_complete,
    _step_08_silent_gate,
    _step_09_fixrate_batch,
    _step_10_switch_cache,
)

# —— 步骤 30（§330 预填有效行保护，独立模块以避免受管模块涨行） ——
from monitor_tool.core.template_steps_prefill_rows import (  # noqa: F401
    _step_30_prefill_rows,
)

# —— 步骤 25 ——
from monitor_tool.core.template_steps_vectorize import (  # noqa: F401
    _step_25_fixrate_vectorize,
)

# —— 步骤 19–24 ——
from monitor_tool.core.template_steps_writeback import (  # noqa: F401
    _step_19_sanitize,
    _step_20_batch_structure,
    _step_21_compat_helpers,
    _step_22_shift_snapshot,
    _step_23_shift_batch,
    _step_24_prefill_batch,
)

# 20 步编排表：顺序即执行顺序。存在注入顺序依赖（SWITCH-CACHE/DETECT-BATCH 须早于
# RECOG，RECOG 注入须排在其全局 replace 之后等），顺序不可调换——与拆分前逐语句等价。
_PATCH_STEPS = (
    _step_01_m1,
    _step_02_prefill,
    _step_03_batch,
    _step_04_date_list,
    _step_05_fix_rate,
    _step_06_prev_value,
    _step_07_silent_complete,
    _step_08_silent_gate,
    _step_09_fixrate_batch,
    _step_10_switch_cache,
    _step_11_detect_batch,
    _step_12_block_hdr,
    _step_13_append_next,
    _step_14_detect_filter,
    _step_15_scope_hoist,
    _step_16_gen_fallback,
    _step_17_silent_fix,
    _step_18_recog,
    # 新增步（编号 20）：执行位置排在 _step_19_sanitize **之前**——
    # sanitize 是写回前的净化（去重顶层函数 / 剔除模块顶层语句），必须最后跑；
    # 编号用 20 只为标记为后加的步，不代表执行顺序。
    _step_20_batch_structure,
    # 新增步（编号 21，2026-10-14 E10 根因修复）：同样排在 sanitize 之前。
    # 老世代模板缺 _mfDateToSerial/colL 定义 ⇒ 补丁注入代码运行期引用错误。
    _step_21_compat_helpers,
    # 新增步（编号 22，2026-10-14 E08b 根因修复）：同样排在 sanitize 之前。
    # 滚动函数逐行实时读「本次」列被公式链污染（上次=本次 → 速率分母归零）。
    _step_22_shift_snapshot,
    # 新增步（编号 23，2026-10-18 A1）：把「上次」列逐格写改成连续段数组写。
    # 必须排在 22 之后（锚点是 22 的产出），且在 sanitize 之前。
    _step_23_shift_batch,
    # 新增步（编号 24，2026-10-18 A2）：预填逐行写改成连续段数组写。
    _step_24_prefill_batch,
    # 新增步（编号 25，2026-10-21 P7-3 方向②）：速率修正的逐格写改成整块写。
    # 必须排在 06（PREV-VALUE 迁移）之后 —— 锚点就是迁移后的形态；且在 sanitize 之前。
    _step_25_fixrate_vectorize,
    # 新增步（编号 26，2026-10-21）：预填收尾把**新列行1 的日期**回写到各块头行。
    # 必须排在 24（预填量化）之后 —— 它的插入点是预填函数体末尾；
    # 且在 sanitize 之前（sanitize 是写回前的净化，必须最后跑）。
    _step_26_block_hdr_restore,
    # 新增步（编号 27，2026-10-23）：注入**零参**天气刷新入口 MF_RefreshWeather
    # （宏里的天气运行器带参 ⇒ app.Run 调不动 ⇒ 逐轮路径刷不到天气）。
    # 必须排在 sanitize 之前（sanitize 是写回前的净化，必须最后跑）。
    _step_27_weather_refresh,
    # 新增步（编号 28，2026-10-23）：把宏的天气历史窗口 365 天放宽到 3650 天
    # （回填历史期是本工具主场景，原窗口把回填日期判成超范围 ⇒ 天气恒 N/A）。
    # 纯常量替换，无顺序依赖；同样排在 sanitize 之前。
    _step_28_weather_history,
    # 新增步（编号 29，2026-10-25 · T2 阶段 2 切片②）：注入**零参**预填入口
    # MF_PrefillNewColumn（宏的预填带参 ⇒ app.Run 调不动 ⇒ Python 侧插完列后
    # 没法让宏填值）。纯注入，无顺序依赖；排在 sanitize 之前。
    _step_29_prefill_new_column,
    # 新增步（编号 30，2026-11-15 §330）：预填只写有效数据行。
    # 必须排在 24（预填量化）之后 —— 用 brace_extract 改的是**最终函数体**；
    # 且在 sanitize 之前（净化必须最后跑）。
    _step_30_prefill_rows,
    # 新增步（编号 31，2026-12-27）：P1 宏内速率修正抑制门（默认关；零参宏置位/复位）。
    _step_31_p1_fixrate_gate,
    _step_19_sanitize,
)

