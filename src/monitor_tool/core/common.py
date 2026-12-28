"""core 包内**无依赖的公共小工具**（不得 import 本包其它模块，以免形成循环）。

背景：`config_io` 与 `sheet_sync` 曾互相在文件末尾 import 对方以破除循环依赖
（`config_io` 取 `_OpxSheet`/`_plan_switch_writes`/`_sync_config`，`sheet_sync` 取
`_is_plausible_switch_key`）。末尾 import 虽能运行，但任何模块单独导入即失败，
且静态分析（含 PyInstaller）易漏判。

解法：把双向依赖中的公共叶子符号下沉到本模块，使依赖退化为单向：
    config_io  ->  sheet_sync   （单向，合法）
    sheet_sync ->  common       （单向，合法）
    config_io  ->  common       （单向，合法）
"""
from __future__ import annotations

import re

# （2026-09-06 残留清理：移除未使用的 `import os`。）

__all__ = [
    "MACRO_PATCH_MARKERS",
    "SWITCH_SECTION_PREFIX",
    "file_is_locked",
    "is_plausible_switch_key",
    "switch_section_title",
]
# ---------------------------------------------------------------------------
# 宏补丁校验清单（单一权威源）
#
# **背景（务必记住）**：exe 侧自检（macro_patch._verify_template_macro）与
# tools 权威源（template_macro.is_patched）原先各维护一份清单，导致
# 新增补丁时单边漏加——历史上一共漏过两次（[SILENT-GATE-V1]/[FIXRATE-BATCH-V1]，
# 以及 [SWITCH-CACHE-V1]/[BLOCK-HDR-V1]）。漏检的后果是：模板实际缺补丁，
# exe 却报告「宏完整且已打补丁」-> 静默产出缺数据的报表。
#
# **解法**：清单只在此处定义一次，两侧均从本常量派生。新增补丁标记时
# 只改这里，两侧自动同步。字段缺失一律视为未打补丁。
# ---------------------------------------------------------------------------
MACRO_PATCH_MARKERS = (
    ("periods > 3650", "期数上限仍是 365（应放宽到 3650）"),
    ('indexOf("$I$")', "预填未含累计判别"),
    ("[BATCH-FUNC-V4]", "批量追加函数版本过旧（V4 起内含双块表块头行同步）"),
    ("[BLOCK-HDR-RESTORE-V1]", "缺少块头行日期回写（双块表块2 的表头日期会停在上一期）"),
    ("[BATCH-APPEND-PATCH]", "缺少批量追加补丁"),
    ("MF_AppendDateColumns", "缺少批量追加函数体"),
    ("[APPEND-NEXT-V2]", "缺少自动续列补丁"),
    ("MF_AppendNextDateColumn", "缺少自动续列入口"),
    ("MF_FixRateFormula", "缺少速率修复函数"),
    ("[FIX-RATE-V2]", "缺少间隔感知速率补丁"),
    ("GEN_DATE_LIST", "未消费日期清单"),
    # 【P0-2 修复】`[DATE-LIST-V1]` 此前**只被 is_patched 显式检查、未登记进本清单**，
    # 而 exe 自检（macro_patch._verify_template_macro）与 Web 自检只消费本清单 ⇒
    # 模板缺该标记时 tools 侧判红、exe/Web 侧判绿，用户看到"宏完整且已打补丁"
    # 而日期清单功能实际不可用。本清单是所有判据的唯一权威源（见 is_patched）。
    ("[DATE-LIST-V1]", "缺少日期清单解析补丁"),
    # 【2026-10-21 P7-3 方向②】速率修正整块化：**只影响性能**（宏内逐格写 → 整块写，
    # 真机实测宏内可计时部分 −43%），**不影响数据正确性** ⇒ 重打模板宏即可获得提速。
    ("[FIXRATE-VEC-V1]", "缺少速率修正整块化补丁（仅影响性能，重打模板宏可提速）"),
    ("_dcF", "缺少连续日期段过滤(_dcF)"),
    ("_bdF", "缺少连续日期段过滤(_bdF)"),
    ("[SCOPE-HOIST-V1]", "缺少作用域上提"),
    ("[GEN-PARAMS-FALLBACK-V1]", "缺少生成参数回退"),
    ("[SILENT-FIX-V1]", "缺少静默自初始化"),
    ("[ORDER-GUARD-V1]", "缺少时序护栏"),
    ("[TZFIX-BATCH-V1]", "缺少时区修复（表头用序列号）"),
    ("[PREV-VALUE-V1]", "缺少上次时间纯值化"),
    ("[SILENT-COMPLETE-V1]", "缺少完成报告静默门控"),
    ("[SILENT-GATE-V1]", "缺少静默门控补全（列缺失/中断/配置验证等裸 MsgBox）"),
    ("[FIXRATE-BATCH-V1]", "缺少批量追加路径补修（补调 MF_FixRateFormula + 辅助表过滤）"),
    ("[SWITCH-CACHE-V1]", "缺少开关表缓存（MF_IsSheetEnabled 每表重建整张开关表）"),
    ("[BATCH-STRUCTURE-V1]",
     "缺少「结构与内力」族开关接线（BATCH_STRUCTURE 从未被读取 + runStep 未接线即静默跳过整族）"),
    ("[BLOCK-HDR-V1]", "缺少双块表块头行同步（块2 拿不到新日期列）"),
    ("[DETECT-BATCH-V1]", "缺少格式检测批量化（行1/A列 一次性 Range 读取）"),
    ("[RECOG-V1]", "缺少改名鲁棒识别"),
    ("function MF_IsAuxSheet(", "缺少 MF_IsAuxSheet 函数定义"),
    ("function MF_FindConfigSheet(", "缺少 MF_FindConfigSheet 函数定义"),
    # 【E10 根因修复 · 2026-10-14】与上面两条同口径（2026-08-30 实测踩坑的延续）：
    # 补丁注入的 [TZFIX-BATCH-V1]/[PREV-VALUE-V1]/[BLOCK-HDR-V1]/[FIX-RATE-V2] 代码调用
    # _mfDateToSerial 与 colL，但老世代模板宏不定义它们、补丁也曾不注入定义 ⇒ 标记全在、
    # is_patched 判 True，逐轮宏却在运行期「引用错误」弹窗 + COM DISP_E_EXCEPTION。
    # 仅函数存在性才可证明"真的注入了"，版本标记不足以证明（本次 E10 的直接教训）。
    ("function _mfDateToSerial(", "缺少 _mfDateToSerial 函数定义（TZFIX 表头序列号化依赖）"),
    ("function colL(", "缺少 colL 函数定义（MF_FixRateFormula 列字母依赖）"),
    # 【E08b · 2026-10-14】滚动两段化：仅函数存在性还不够——函数在但逻辑仍是
    # 「逐行实时读本次列」时，本次公式依赖上次列的表（支撑轴力）滚动被公式链
    # 污染（上次=本次 → 速率分母归零 → #DIV/0!）。行为级标记，两世代同病同修。
    ("// [SHIFT-SNAP-V1]", "缺少滚动两段化修复（E08b：逐行实时读被本次公式链污染）"),
    # 【A1 · 2026-10-18】滚动量化为数组写：逐格写会让每格各触发一次增量重算
    # （auto-calc 实测 32ms/格），是宏阶段 274s 的成本主体。实测把
    # 274.25s 降到 144.0s（-47%）；正确性由 tests/verify_shift_invariant.py 守。
    ("// [SHIFT-BATCH-V1]", "缺少滚动量化（A1：上次列逐格写→连续段数组写）"),
    # 【A2 · 2026-10-18】预填量化为数组写：新日期列逐行写 → 连续段数组写。
    ("// [PREFILL-BATCH-V1]", "缺少预填量化（A2：新日期列逐行写→连续段数组写）"),
    # 【§330 · 2026-11-15】预填按 UsedRange 行尾整列写：真机实测墙身测斜
    # 有效数据 65 行、行尾 943，源列 RAND 在幻影区仍有值 ⇒ 新列凭空多 877 行数值。
    ("// [PREFILL-ROWS-V1]", "预填未含有效行保护（幻影 UsedRange 会给空行写值）"),
    # 【2026-10-23】零参天气刷新入口：宏里的天气运行器
    # `WeatherByHeader_Engineering_CrossValidator(sheetName)` **带参**，而 COM 的
    # `app.Run` **只认零参函数** ⇒ exe 侧调不动 ⇒「逐轮路径（连续导出）」永远刷不到天气。
    # ⇒ 注入一个零参包装：定位天气表 → 激活 → 调天气运行器。
    # 标记 + 函数存在性**两个都登记**（版本标记不足以证明真的注入了 —— E10 的教训）。
    ("// [WEATHER-REFRESH-V1]", "缺少零参天气刷新入口（逐轮路径刷不到天气）"),
    ("function MF_RefreshWeather(", "缺少 MF_RefreshWeather 函数定义"),
    # 【R16 · 2026-10-23】天气历史窗口 365 → 3650 天：原 365 天窗口把
    # **回填历史期**（本工具主场景）的日期判成「日期无效或超范围」⇒ 天气恒 N/A、
    # `_RunLog` 记「API请求总数：0 次」。真机对照见 logs/_probe_weather_root.py。
    ("// [WEATHER-HISTORY-V1]", "缺少天气历史窗口放宽（回填历史期天气恒 N/A）"),
    # 【2026-10-25 · T2 阶段 2 切片②】零参**预填**入口：宏的
    # `_mfPrefillFromPreviousDate(ws, insCol)` **带参** ⇒ COM 的 `app.Run`
    # （只认零参函数）调不动 ⇒ Python 侧自己插完列之后没法让宏填值。
    # ⇒ 注入一个零参包装（定位新列用**宏自己的算式** `appendCol - 1`，
    #   预填语义全部留在宏里，Python 侧不复制任何一条）。
    # 标记 + 函数存在性**两个都登记**（版本标记不足以证明真的注入了 —— E10 的教训）。
    ("// [PREFILL-NEW-V1]", "缺少零参预填入口（B 层插列后没法让宏填值）"),
    ("function MF_PrefillNewColumn(", "缺少 MF_PrefillNewColumn 函数定义"),
    ("// [P1-FIXRATE-GATE-V1]", "缺少 P1 宏内速率修正抑制门（默认关）"),
    ("function MF_IsP1Takeover(", "缺少 MF_IsP1Takeover 函数定义"),
)



def is_plausible_switch_key(k: str) -> bool:
    """col A 是否像「工作表开关」的键名（而非区块说明/标题）。

    判据：长度不超过 50，且不含句读类标点（；。，、, .）。
    """
    if not k:
        return False
    if len(k) > 50:
        return False
    return not re.search(r"[；。、，,.]", k)


def file_is_locked(path: str) -> bool:
    """目标文件是否被其它进程独占（WPS/Excel 打开后通常持有独占句柄）。

    提前探测可在 WPS 弹出「文件已锁定 / 只读」提示之前给出明确错误，
    避免弹窗被看门狗误点。

    【2026-09-02 P0-B】原实现只在 ``run_core`` 内部私有存在，而 openpyxl 侧的
    写回（``_apply_random_values`` / ``save_full_config``）**完全没有占用检查**，
    于是两套写后端可能同时对同一文件生效：openpyxl 先落盘，随后 run_core 复用
    WPS 内存中的旧版本 ``wb.Save`` 覆写回去，本次写回被**静默回滚**，界面却报
    「完成」。故下沉到本模块，供所有写回路径共用。
    """
    try:
        with open(path, "r+b"):
            return False
    except (PermissionError, OSError):
        return True
    except Exception:
        return False


# 工作表开关区块标题的唯一构造函数（2026-09-02 P0-2）
#
# 【背景】同一段「配置表缺少开关区 → 在末尾新建区块」的补救逻辑，此前在
# COM 后端（sheet_sync）与 openpyxl 后端（config_io）各写了一遍，且产出的
# 单元格文本不一致：COM 侧写 "'=== X ==="（带前导撇号）、openpyxl 侧写
# "=== X ==="。而专门为此定义的 APPEND_MARKER_SWITCH 常量两处都没用上。
#
# 宏侧判定为 ``s.indexOf(SWITCH_KEYWORD) >= 0``（子串匹配），前导撇号不会
# 导致区块识别失败，因此后果仅限于「两条路径产物不一致 + 单元格脏数据」，
# 不构成上线阻塞。但双份实现是下一次不一致的温床，故统一到本函数。
SWITCH_SECTION_PREFIX = "=== "


def switch_section_title(keyword: str) -> str:
    """构造工作表开关区块的标题文本（两条写回路径的**唯一**来源）。

    注意：以 "=" 开头的文本会被 WPS 当作公式解析。两条后端各自强制文本存储：
      · COM 侧（sheet_sync）：先 ``.NumberFormat = "@"`` 再赋 ``Value2``；
      · openpyxl 侧（config_io）：赋 ``value`` 后置 ``data_type = 's'``。
    **不要**在返回值里加前导撇号——那是 UI 输入的约定，直接写进 Value2
    会变成单元格可见内容的一部分。
    """
    return f"{SWITCH_SECTION_PREFIX}{keyword} ==="
