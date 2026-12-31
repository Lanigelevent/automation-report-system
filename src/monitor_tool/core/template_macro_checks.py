# -*- coding: utf-8 -*-
"""模板 JSA 宏的解析/标记校验（从 ``core/template_recog.py`` 抽出的宏文本判定层）。"""
from __future__ import annotations

import os
import re

from monitor_tool.core.common import MACRO_PATCH_MARKERS
from monitor_tool.core.constants import MACRO_DEFAULT


def _zero_arg_funcs(bin_text: str) -> set[str]:
    """返回宏中所有**零参**函数名（`(`` 内为空）的集合。

    【2026-10-14 新增 · O3 修复核心判据】``app.Run`` 只能调用零参函数：
    带参的内部 API（如 ``MF_AddColumnsToSheets(sheetList, label)``）被
    ``app.Run`` 调用时**静默无效**——不抛异常、不报错。
    真机实测对照（2026-10-14 独立复测轮 · 完整取证已入库，见
    ``docs/reports/真机取证结论入库_20261028.md`` §二）：
        · ``一键合并执行()``        零参 → 正常执行，10/10 表全部追加；
        · ``MF_AddColumnsToSheets(sheetList, label)`` 带参 → 静默无效，
          0/10 表零产出，但 ``macro_ok=True`` / ``saved_ok=True``。
    故判据取「零参」而非维护函数名单：实施前先在真机**枚举 137 个函数签名**做对照，
    确认约束就是「``app.Run`` 只能调零参函数」⇒ 与真实约束一致，
    模板增删函数时无需同步维护名单（名单制正是本缺陷的成因形态）。
    """
    return {name for name, params in re.findall(
        r"function\s+([A-Za-z_一-龥][A-Za-z0-9_一-龥]*)\s*\(([^)]*)\)", bin_text)
        if not params.strip()}


def _has_defined_func(bin_text: str, name: str) -> bool:
    """宏中是否**定义**了名为 name 的函数（不限参数）。"""
    return re.search(
        r"function\s+%s\s*\(" % re.escape(name), bin_text) is not None


def resolve_run_macro(bin_text: str, preferred: str = MACRO_DEFAULT) -> str:
    """从解码后的 JSA 文本解析实际应调用的执行宏名。

    - 若 preferred（默认 一键合并执行）在宏中**零参**定义，优先用之（兼容未改名）；
    - 否则按指纹探测一个「一键…」命名的**零参**入口宏；
    - 兜底返回 preferred（调用时由 run_macro_robust 多变体重试，行为不变）。

    【2026-10-14 修复 · O3】原实现只判 ``f"function {preferred}(" in bin_text``，
    **不看参数表**⇒ 传内部 API 名（如 ``MF_AddColumnsToSheets``）会被静默
    判定为"可用"并原样返回；``app.Run`` 对带参函数静默无效，于是
    ``macro_ok=True`` 而实际零产出（真机 0/10 表）。现要求零参。
    判别力：传入带参的内部 API 名必须不再被原样放行 ——
    见 tests/test_resolve_macro_entry.py。
    """
    if preferred and preferred in _zero_arg_funcs(bin_text):
        return preferred
    # preferred 带参（内部 API）或未定义：只在**零参**函数里找「一键…」入口。
    zero = _zero_arg_funcs(bin_text)
    m = re.search(r"function\s+(一键\S+?)\s*\(\s*\)", bin_text)
    if m and m.group(1) in zero:
        return m.group(1)
    return preferred


def is_runnable_macro(path: str, name: str, *, read_bin_text_fn) -> bool:
    """模板中 ``name`` 是否为**可编程入口**（零参函数）。

    【2026-10-14 · O3】供 run_core 在启动 WPS **之前**做硬校验：
    ``app.Run`` 只能调用零参函数；带参内部 API 被调用时静默无效
    （真机实测：macro_ok=True 但 10/10 表零产出）。

    与 ``resolve_run_macro`` 的区别：那个负责"选哪个宏"，这个负责
    "选出来的到底能不能被 Run 调用"——两者都要求零参，故实现同源。
    宏读取失败时**放行**（返回 True）：读不出文本不等于宏不可用，
    真正的硬闸是 K12 ``check_macro_lost``（缺 JDEData.bin 才拦）。
    """
    if not name:
        return False
    try:
        text = read_bin_text_fn(path)
    except Exception:
        return True                      # 读不出文本不作为拒绝依据（见 docstring）
    if not text:
        return True
    return name in _zero_arg_funcs(text)


def resolve_run_macro_from_file(path: str, preferred: str = MACRO_DEFAULT, *,
                                read_bin_text_fn) -> str:
    """从模板文件探测执行宏名（便捷封装）。"""
    return resolve_run_macro(read_bin_text_fn(path), preferred)


# ---------------------------------------------------------------------------
# 【2026-09-06 审查 P0-5】日期时区修复（TZFIX）标记检测
#
# 逐轮同日期的根因（docs/_根因分析报告_逐轮同日期.html）：旧版宏把日期表头
# 写成 raw jsDate，WPS 按 UTC 存成「前一天 16:00」序列号 → 回读变昨天 →
# 每轮追加在同一列。修复（[TZFIX-BATCH-V1]）只存在于**打补丁后的模板**；
# 仓库源码有修复 ≠ 用户的汇总表打过补丁。运行前探测标记并告警，可把
# 「用户侧模板未重新打补丁」这一部署层风险提前暴露。
# ---------------------------------------------------------------------------

_TZFIX_MARKER = "[TZFIX-BATCH-V1]"

# 【E08 · 2026-10-14】单列路径 TZFIX 的形态判据（与 template_patch._step_12_block_hdr
# 的 A0 段替换目标一致）：批量标记在 + 序列号函数已定义 + 单列表头确实写序列号，
# 三者齐备才算「 TZFIX 完整」。仅有标记 = 用旧版补丁打的（2026-10-14 前），单趟
# 路径仍写 raw jsDate → 表头被按 UTC 存成「前一天 16:00」→ 支撑轴力等表 #DIV/0!。
_TZFIX_SINGLE_HEADER = "hdrCell.Value2 = _mfDateToSerial(date);"
_TZFIX_SERIAL_FN = "function _mfDateToSerial("

TZFIX_MISSING_HINT = (
    f"汇总表内嵌宏未检出日期时区修复标记（{_TZFIX_MARKER}）：这可能是一份尚未打补丁的旧模板，"
    "追加时日期表头会被写错（曾导致「逐轮都写进同一列」的缺陷）。"
    "请先用本工具的「修复模板宏」功能（或最新补丁流程）更新模板宏后再运行。"
)

TZFIX_INCOMPLETE_HINT = (
    "汇总表内嵌宏检出了日期时区修复标记，但**单趟路径**的表头仍写 raw 日期"
    "（2026-10-14 E08：旧版补丁只修了逐轮/批量路径，单趟路径漏修 ⇒ 单趟追加的"
    "新表头日期被按 UTC 存成「前一天 16:00」，支撑轴力等表出现 #DIV/0!）。"
    "请重新执行一次「修复模板宏」即可自动补齐（重打幂等、自愈）。"
)


def check_tzfix_patch(path: str, *, read_bin_text_fn) -> str | None:
    """判定 xlsm 的 JSA 宏的 TZFIX 修复是否**完整**（E08 起为两级判定）。

    返回 None = 完整（标记在 + _mfDateToSerial 已定义 + 单列表头确实写序列号），
    或无法确证（文件不存在/宏文本读不到——宏丢失由 check_macro_lost 单独确证，
    此处不重复报错）；
    返回非空字符串 = 宏健在但 TZFIX 缺失/不完整，内容为面向用户的告警与指引
    （不阻断）。两级：
      · 无 [TZFIX-BATCH-V1] 标记 → TZFIX_MISSING_HINT（完全未打补丁的旧模板）；
      · 有标记但单列路径未归一   → TZFIX_INCOMPLETE_HINT（旧版补丁打的，E08）。
    """
    if not path or not os.path.exists(path):
        return None
    text = read_bin_text_fn(path)
    if not text:
        # 空文本有两种可能：宏丢失（K12 会另行阻断）或读取失败——都不在此下结论
        return None
    if _TZFIX_MARKER not in text:
        return TZFIX_MISSING_HINT
    if _TZFIX_SERIAL_FN not in text or _TZFIX_SINGLE_HEADER not in text:
        return TZFIX_INCOMPLETE_HINT
    return None


def check_macro_current(path: str, *, read_bin_text_fn) -> str | None:
    """判定 xlsm 的 JSA 宏是否**已是当前世代**（按 ``MACRO_PATCH_MARKERS`` 全清单）。

    为什么需要这个函数（2026-10-23 · F2）
    --------------------------------------
    ``check_tzfix_patch`` 只查 **TZFIX 三项**（``[TZFIX-BATCH-V1]`` /
    ``_mfDateToSerial`` / 单列表头写序列号）⇒ **查不到后来新增的标记**
    （如 ``[WEATHER-HISTORY-V1]`` 天气历史窗口）。

    后果（已发布的 v2026.10.23.0858 发布说明承诺与实现**不一致**）：
    发布说明写「宏会被自动重打补丁：老模板缺 ``[WEATHER-HISTORY-V1]`` ⇒ 自动重打」，
    而**运行路径从不调用**修补逻辑（只有手动「修补宏…」按钮会调）⇒
    老用户升级后跑**回填历史期**时，天气**仍是 N/A**，且界面**无任何提示**
    ⇒ 升级本身反而引入新坑。

    ⇒ 这里按**唯一权威源** ``common.MACRO_PATCH_MARKERS`` 全清单判一次，
    缺项会被运行前自检捕获并**自动重打**（幂等、自带写前备份）。

    :return: None = 已是当前世代（或无法确证）；非空 = 缺项清单（面向用户）
    """
    if not path or not os.path.exists(path):
        return None
    text = read_bin_text_fn(path)
    if not text:
        # 空文本：宏丢失（K12 另行阻断）或读取失败 ⇒ 都不在此下结论
        return None
    missing = [desc for token, desc in MACRO_PATCH_MARKERS if token not in text]
    if not missing:
        return None
    shown = missing[:3]
    more = "" if len(missing) <= 3 else "（另有 %d 项）" % (len(missing) - 3)
    return (
        "汇总表内嵌宏**不是当前世代**（缺 %d 项补丁标记%s）：%s。"
        "这可能是一份尚未重打补丁的旧模板 —— 部分功能（如回填历史期的天气）会**静默不生效**。"
        "请用本工具的「修补宏…」功能一键更新（幂等、重打前自动备份）后再运行。"
        % (len(missing), more, "、".join(shown)))
