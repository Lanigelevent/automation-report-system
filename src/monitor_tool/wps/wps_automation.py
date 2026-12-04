r"""WPS 自动化 / 弹窗告警处理聚合层（原单文件已拆分为子模块，本文件仅做 re-export）。

职责子模块（实现均下沉于此，本文件不保留业务逻辑）：
  * monitor_tool.wps.wps_window  —— 窗口枚举 / 弹窗看门狗 / Win32 控件点击 / PID 解析（独立，无子模块依赖）
  * monitor_tool.wps.wps_pdf     —— UIA 点击 / PDF 查找校验 / 两条 PDF 导出入口（顶层依赖 wps_window）
  * monitor_tool.wps.wps_com     —— COM 安全包装 / 日期解析（顶层依赖 wps_window；仅在 _safe_com_op 内
                                延迟 import wps_pdf._dismiss_dialog_via_uia 以打破循环）

2026-08-29：根目录同名 wps_automation.py 兼容 shim 已删除（现由 src\自动添加监测数据_GUI.py
承担历史符号透传，消费方仅剩测试与 tools 脚本）。
本聚合层继续对外暴露**与原模块完全相同的导入名**，旧调用点
（app_window / config_io / sheet_sync / run_core / 自动添加监测数据_GUI / tools 脚本）
无需任何改动。任何实现改动请到对应子模块。

拆分约束（铁律）：
  * wps_window 不得 import wps_pdf / wps_com（保持无出边，避免循环）；
  * wps_com 仅允许在 _safe_com_op 函数体内延迟 import wps_pdf（禁止顶层 import wps_pdf）；
  * 新增符号必须同步在下方 re-export，否则 test_import_smoke 会判红。
"""
from __future__ import annotations

import contextlib

# CONFIG_SHEET / SWITCH_KEYWORD / XL_UP / MACRO_DEFAULT 的单源是 monitor_tool.core.constants；
# 由聚合层直接 re-export（不再经 wps_window 中转，避免无用 2 跳导入 + 被「未使用导入」误报）。
from monitor_tool.core.constants import CONFIG_SHEET, MACRO_DEFAULT, SWITCH_KEYWORD, XL_UP

# ---- COM 安全包装 / 日期解析 ----
from .wps_com import (
    COM_RETRY_MAX,
    XL_QUALITY_STANDARD,
    XL_TYPE_PDF,
    _get_query_date,
    _is_com_busy_error,
    _safe_com_op,
    _to_date,
)

# ---- UIA 点击 / PDF 查找校验 / 两条 PDF 导出入口 ----
from .wps_pdf import (
    COMPLETION_DIALOG_TITLES,
    EXPORT_BTN_TIMEOUT,
    EXPORT_DIALOG_TITLES,
    EXPORT_DONE_TIMEOUT,
    EXPORT_OPEN_TIMEOUT,
    GENERATE_BUTTON_NAMES,
    _click_button_by_label,
    _click_export_button_fallback,
    _click_export_button_via_uia,
    _close_wps_export_dialogs,
    _dismiss_dialog_via_uia,
    _ensure_uia,
    _find_dialog_hwnd_by_title,
    _find_new_pdf,
    _find_wps_export_dlg_uia,
    _is_export_dialog,
    _is_valid_pdf,
    _open_export_dialog,
    _pdf_name_related,
    _safe_auto_click,
    _scan_dir_for_new_pdf,
    _try_click,
    _wait_export_dialog,
    _wait_pdf_stable,
    _walk_find_button,
    _win_click,
    export_pdf_via_com,
    export_pdf_via_wps_ui,
)

# ---- WPS 版本特征清单注册表（2026-09-02 · ADR-4 / 债 I1）----
# 窗口特征（按钮词/类名/标题关键字/映像名）的版本化 profile 数据 + 升级自检。
# wps_window 只从该模块绑定默认 profile；新增 WPS 版本适配 = 追加 profile（纯数据）。
from .wps_registry import (
    DEFAULT_PDF_PROFILE,
    DEFAULT_PROFILE,
    FEATURE_KEYS,
    KNOWN_PROFILES,
    PDF_FEATURE_KEYS,
    # 2026-09-05 新增（ADR-4 补齐 / 债 P1-6）：PDF 导出特征清单 —— 与窗口特征
    # 平行的第二份版本化 profile。wps_pdf 从中绑定导出对话框标题/按钮名/超时。
    PDF_PROFILES,
    check_pdf_upgrade_warning,
    check_upgrade_warning,
    get_features,
    get_pdf_features,
)

# ---- 窗口枚举 / 看门狗 / Win32 控件点击 / PID 解析 ----
from .wps_window import (
    AFFIRMATIVE,
    AFFIRMATIVE_NOAMP,
    DEADLINE_SECONDS,
    DEBUG_WATCHER,
    DIALOG_TITLE_KEYWORDS,
    # 2026-09-02 新增（K8 弹窗消纳留痕）：看门狗照常消纳弹窗以免挂死，
    # 同时留痕供上层判定「是否发生了被自动确认的宏报错」（消除假成功）。
    ERROR_DIALOG_KEYWORDS,
    HAS_COM,
    MIN_TITLE_MATCH_LEN,
    WPS_ALERT_TITLES,
    WPS_DIALOG_CLASSES,
    # 2026-09-02 新增（K10 PID 归属校验）：看门狗只操作 WPS 自身进程，
    # 杜绝 Excel / LibreOffice 打开同名文件时被误纳并遭跨应用点击。
    WPS_IMAGE_NAMES,
    # 2026-09-02 新增（K11 主窗口类识别）：既避免误点用户文档窗口，
    # 又让看门狗覆盖真正承载 UI/弹窗的 WPS 外壳进程。
    WPS_MAIN_WINDOW_CLASSES,
    _all_top_windows,
    _bring_to_front,
    _children,
    _click_affirmative,
    _click_bottom_center,
    _click_control,
    _dump_windows_snapshot,
    _enum_top_windows,
    _find_affirmative_controls,
    _get_wps_pids,
    _has_button,
    _is_dialog,
    _is_wps_pid,
    _pid_image_name,
    _record_alert,
    _send_keys_to_window,
    _title_matches_workbook,
    _try_handle_wps_alert,
    _watcher,
    error_alerts,
    take_alert_log,
)

# B 类【2026-10-16 S110 清理】：pywin32 是可选依赖，缺失时**必须**让本模块照常导入
# （否则整个程序起不来），而「不可用」这一事实并非静默——wps_window 已把
# HAS_COM=False 导出出去，app_window/GUI 启动时据此明确提示用户。真正「名字不存在」
# 的后果也是可见的（from ... import win32gui 会抛 ImportError），不会伪装成成功。
with contextlib.suppress(Exception):  # pragma: no cover - 仅在无 pywin32 环境触发
    from .wps_window import win32api, win32con, win32gui, win32process

__all__ = [
    "HAS_COM",
    "DEADLINE_SECONDS",
    "DEBUG_WATCHER",
    "CONFIG_SHEET",
    "SWITCH_KEYWORD",
    "XL_UP",
    "MACRO_DEFAULT",
    "AFFIRMATIVE",
    "AFFIRMATIVE_NOAMP",
    "WPS_ALERT_TITLES",
    "WPS_DIALOG_CLASSES",
    "DIALOG_TITLE_KEYWORDS",
    # 2026-09-02 新增（K8 弹窗消纳留痕）
    "ERROR_DIALOG_KEYWORDS",
    "_record_alert",
    "take_alert_log",
    "error_alerts",
    # 2026-09-02 新增（K10 PID 归属校验）
    "WPS_IMAGE_NAMES",
    "MIN_TITLE_MATCH_LEN",
    "_pid_image_name",
    "_is_wps_pid",
    "_title_matches_workbook",
    # 2026-09-02 新增（K11 主窗口类识别）
    "WPS_MAIN_WINDOW_CLASSES",
    # 2026-09-02 新增（ADR-4 / 债 I1）：版本特征清单注册表 + 升级自检
    "KNOWN_PROFILES",
    "DEFAULT_PROFILE",
    "FEATURE_KEYS",
    "get_features",
    "check_upgrade_warning",
    # 2026-09-05 新增（ADR-4 补齐 / 债 P1-6）：PDF 导出特征清单
    "PDF_PROFILES",
    "DEFAULT_PDF_PROFILE",
    "PDF_FEATURE_KEYS",
    "get_pdf_features",
    "check_pdf_upgrade_warning",
    "EXPORT_DIALOG_TITLES",
    "COMPLETION_DIALOG_TITLES",
    "GENERATE_BUTTON_NAMES",
    "EXPORT_OPEN_TIMEOUT",
    "EXPORT_BTN_TIMEOUT",
    "EXPORT_DONE_TIMEOUT",
    "COM_RETRY_MAX",
    "XL_TYPE_PDF",
    "XL_QUALITY_STANDARD",
    "_enum_top_windows",
    "_all_top_windows",
    "_children",
    "_find_affirmative_controls",
    "_has_button",
    "_bring_to_front",
    "_click_control",
    "_send_keys_to_window",
    "_click_bottom_center",
    "_click_affirmative",
    "_is_dialog",
    "_try_handle_wps_alert",
    "_watcher",
    "_get_wps_pids",
    "_dump_windows_snapshot",
    "_ensure_uia",
    "_find_dialog_hwnd_by_title",
    "_find_wps_export_dlg_uia",
    "_walk_find_button",
    "_win_click",
    "_safe_auto_click",
    "_try_click",
    "_click_export_button_fallback",
    "_click_export_button_via_uia",
    "_dismiss_dialog_via_uia",
    "_is_export_dialog",
    "_open_export_dialog",
    "_wait_export_dialog",
    "_click_button_by_label",
    "_is_valid_pdf",
    "_pdf_name_related",
    "_scan_dir_for_new_pdf",
    "_find_new_pdf",
    "_wait_pdf_stable",
    "_close_wps_export_dialogs",
    "_is_com_busy_error",
    "_safe_com_op",
    "_to_date",
    "_get_query_date",
    "export_pdf_via_wps_ui",
    "export_pdf_via_com",
    "win32gui",
    "win32con",
    "win32process",
    "win32api",
]
