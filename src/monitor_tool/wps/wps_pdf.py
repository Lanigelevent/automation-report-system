"""WPS PDF 导出子系统（从 monitor_tool.wps.wps_automation 拆分出的子模块）。

关键约束：直接调用 COM 的 ExportAsFixedFormat 无法保留 WPS「输出为PDF」对话框自带的
“自动纵横向”等版式选项，会导致 PDF 排版不正确。因此沿用早期单文件脚本（已删除）的方案：
打开 WPS 原生「输出为PDF」对话框，用 UI Automation（uiautomation）精准点击
“开始输出/确认输出”按钮，复用 WPS 原生导出引擎；“自动纵横向”沿用对话框默认勾选。
仅当目标工作簿已在“同一 WPS 实例、已被激活”的状态下调用才有效（与数据联动刷新同源）。
uiautomation 为可选依赖：缺失时 _ensure_uia() 返回 None，点击环节回退到 Win32 文本匹配。

提供两条等价入口：
  * export_pdf_via_wps_ui —— 打开原生对话框 + UIA 精准点击（允许调整页面选项/自动纵横向）；
  * export_pdf_via_com    —— COM 直出（无弹窗、无需焦点，复用同一 WPS 渲染引擎）；
两者签名完全一致，可在 run_core 中原地替换。
实现下沉自原 monitor_tool/wps_automation.py；聚合层 monitor_tool.wps.wps_automation 继续 re-export 全部符号。

【2026-09-05 架构债 P1-6】PDF 导出特征（对话框标题关键字 / 按钮名 / 三处超时 /
按钮兜底后缀规则）已外置到 monitor_tool.wps.wps_registry 的 **PDF_PROFILES**
（版本化 profile，与窗口特征 KNOWN_PROFILES 平行的第二份清单）。本文件只做
模块级绑定，新增 WPS 版本适配 = 在 registry 追加一条纯数据 profile，不改本文件。
"""
from __future__ import annotations

import os
import shutil
import time

# 2026-10-16 S110/S112 清理：唯一落盘口。本文件原有的「留痕」全是 print，而打包 exe
# 里 stdout/stderr 均被重定向到 os.devnull —— print 在交付形态下**不可达**，不是日志
# 通道。凡「吞掉异常会让用户以为导出成功/看门狗在工作」的路径，一律改走 _disk_log。
from monitor_tool.utils import perf_switches
from monitor_tool.utils.log import _disk_log

# 【2026-09-06 P2-8】执行期等待缩放：run_core 按 RunConfig.sleep_scale 设置本值
# （0.3=加速已验证等价，1.0=默认），本模块全部等待随之缩放——旧实现仅 run_core
# 侧的 18 处 sleep 接了系数，wps 层等待不随"加速模式"缩放（审查 P2-21）。
# 执行期等待单源（2026-10-07 审查 M3 收口）：缩放系数与实现统一在
# utils.timing，本模块不再各持一份 _SLEEP_SCALE（旧形态靠 run_core 用
# setattr 逐模块下发，是「模块属性作隐藏传参通道」）。
from monitor_tool.utils.timing import scaled_sleep as _ssleep

try:
    import win32api
    import win32con
    import win32gui
    import win32process
except Exception:
    win32gui = win32con = win32api = win32process = None

# 窗口枚举/控件点击基础设施来自 wps_window（避免重复实现 Win32 交互）。
# COM 安全包装来自 wps_com（export_pdf_via_com 复用其重试/清弹窗逻辑 + 渲染常量）。
from monitor_tool.utils.applog import app_logger

from .wps_com import XL_QUALITY_STANDARD, XL_TYPE_PDF, _safe_com_op

# 【2026-09-05 架构债 P1-6 / ADR-4 补齐】PDF 导出特征的单源是 wps_registry 的
# 版本化 profile（PDF_PROFILES），与窗口特征（wps_window ← KNOWN_PROFILES）同款。
# 此前本文件**完全不 import wps_registry**，6 个导出特征常量硬编码于此 →
# WPS 版本漂移时无处登记、无升级自检，ADR-4 只覆盖了一半。
# wps_registry 是零依赖叶子（与 wps_window 同层），本导入不引入新方向、不成环。
from .wps_registry import DEFAULT_PDF_PROFILE, check_pdf_upgrade_warning, get_pdf_features
from .wps_window import (
    _bring_to_front,
    _dump_windows_snapshot,
)

# 【2026-10-06 K 项 · 破环残留清理】`_belongs_to_session` 原先在 `_hwnd_in_scope()`
# 函数体内延迟导入，注释暗示"为破环"。**实测不破环**：本模块**早已在顶层**
# `from .wps_window import ...`（见上），wps_window 顶层不引 wps_pdf（它连
# wps_com 都不引，只依赖 wps_registry 这个零依赖叶子）—— 单向依赖，前移安全。
# 前移后它只是同一模块的**重复导入**，属冗余而非破环必要，故一并清理。
#
# ⚠ 本文件里**唯一真需要延迟导入**的是 `wps_com` 那一侧
# （`wps_com._safe_com_op` 内 `from .wps_pdf import ...`）：那里 wps_pdf 已顶层
# 依赖 wps_com，反向再顶层引入就成环，注释与守卫都写明"切勿改回顶层"。
# 两处方向相反、别混淆：要动的是 wps_com 那处，本行不属于。
from .wps_window import _click_control as _click_control

# ---------------------------------------------------------------------------
#  PDF 导出特征绑定区（ADR-4 补齐，2026-09-05）
#
#  值逐项等于迁入前的原字面量（list → tuple 仅收紧可变性，消费方全是只读遍历：
#  any(...)/for ... in/list(a)+list(b)），行为不变。
#  新增 WPS 版本适配 = 在 wps_registry.PDF_PROFILES 追加一条 profile（纯数据），
#  本文件不动 —— 这才是 ADR-4 承诺的「适配不改逻辑」。
#
#  ⚠ 勿删本绑定区的**模块级同名常量**：
#    ① 聚合层 wps_automation 从这里 re-export 这 6 个名字（既有 shim 兼容面，
#       守护测试 test_import_smoke 依赖）；
#    ② wps_com.py:55 在函数体内 `from .wps_pdf import COMPLETION_DIALOG_TITLES`
#       以打破 wps_com ↔ wps_pdf 循环 —— 该延迟导入必须仍能取到本常量
#       （历史缺陷 P0-D：曾漏导常量 → NameError 被 except 吞掉 → 清弹窗静默失效）。
# ---------------------------------------------------------------------------
_PDF_FEATURES = get_pdf_features(DEFAULT_PDF_PROFILE)

EXPORT_DIALOG_TITLES = tuple(_PDF_FEATURES["EXPORT_DIALOG_TITLES"])
COMPLETION_DIALOG_TITLES = tuple(_PDF_FEATURES["COMPLETION_DIALOG_TITLES"])
GENERATE_BUTTON_NAMES = tuple(_PDF_FEATURES["GENERATE_BUTTON_NAMES"])
EXPORT_OPEN_TIMEOUT = _PDF_FEATURES["EXPORT_OPEN_TIMEOUT"]
EXPORT_BTN_TIMEOUT = _PDF_FEATURES["EXPORT_BTN_TIMEOUT"]
EXPORT_DONE_TIMEOUT = _PDF_FEATURES["EXPORT_DONE_TIMEOUT"]
# 按钮名兜底规则（原为 _walk_find_button 内的内联魔数 "输出" / 6）
EXPORT_BTN_SUFFIX = _PDF_FEATURES["EXPORT_BTN_SUFFIX"]
EXPORT_BTN_MAXLEN = _PDF_FEATURES["EXPORT_BTN_MAXLEN"]


_UIA_PROBE = None  # None=未探活；True/False=已探活结果（缓存，避免每次调用都枚举窗口）


# 显式保留测试 patch 面与常量再导出
try:
    import win32api as win32api
    import win32con as win32con
    import win32gui as win32gui
    import win32process as win32process
except Exception:  # noqa: BLE001
    pass
from monitor_tool.wps.wps_pdf_files import _click_button_by_label as _click_button_by_label
from monitor_tool.wps.wps_pdf_files import _close_wps_export_dialogs as _close_wps_export_dialogs
from monitor_tool.wps.wps_pdf_files import _dismiss_dialog_via_uia as _dismiss_dialog_via_uia
from monitor_tool.wps.wps_pdf_files import _find_new_pdf as _find_new_pdf
from monitor_tool.wps.wps_pdf_files import _guard_pdf_target as _guard_pdf_target
from monitor_tool.wps.wps_pdf_files import _is_export_dialog as _is_export_dialog
from monitor_tool.wps.wps_pdf_files import _is_valid_pdf as _is_valid_pdf
from monitor_tool.wps.wps_pdf_files import _open_export_dialog as _open_export_dialog
from monitor_tool.wps.wps_pdf_files import _pdf_name_related as _pdf_name_related
from monitor_tool.wps.wps_pdf_files import _scan_dir_for_new_pdf as _scan_dir_for_new_pdf
from monitor_tool.wps.wps_pdf_files import _wait_export_dialog as _wait_export_dialog
from monitor_tool.wps.wps_pdf_files import _wait_pdf_stable as _wait_pdf_stable
from monitor_tool.wps.wps_pdf_uia import (
    _click_export_button_fallback as _click_export_button_fallback,
)
from monitor_tool.wps.wps_pdf_uia import (
    _click_export_button_via_uia as _click_export_button_via_uia,
)

# 2026-12-31 A4v：UIA 交互与文件校验/收尾抽到 wps_pdf_uia.py / wps_pdf_files.py（显式再导出）
from monitor_tool.wps.wps_pdf_uia import _ensure_uia as _ensure_uia
from monitor_tool.wps.wps_pdf_uia import _find_dialog_hwnd_by_title as _find_dialog_hwnd_by_title
from monitor_tool.wps.wps_pdf_uia import _find_wps_export_dlg_uia as _find_wps_export_dlg_uia
from monitor_tool.wps.wps_pdf_uia import _hwnd_in_scope as _hwnd_in_scope
from monitor_tool.wps.wps_pdf_uia import _hwnd_pid as _hwnd_pid
from monitor_tool.wps.wps_pdf_uia import _safe_auto_click as _safe_auto_click
from monitor_tool.wps.wps_pdf_uia import _try_click as _try_click
from monitor_tool.wps.wps_pdf_uia import _walk_find_button as _walk_find_button
from monitor_tool.wps.wps_pdf_uia import _win_click as _win_click


def export_pdf_via_wps_ui(app, main_hwnd, pid_set, pdf_path, wb_target):
    """
    打开 WPS 原生「输出为PDF」对话框，精准点击“开始输出/确认输出”，等待生成并关闭界面。
    复用 WPS 对话框自带的全部选项（含“自动纵横向”默认勾选），保证 PDF 版式正确。
    返回生成的 PDF 路径；失败抛 RuntimeError。
    """
    # P1-6：删除前必须证明目标是 PDF，否则拒绝（防止误删用户任意类型文件）
    _guard_pdf_target(pdf_path)
    # 【2026-09-05 P1-6】升级自检：本入口的全部定位特征（对话框标题/按钮名/超时）
    # 都取自 wps_registry 的 PDF profile。WPS 换大版本而 profile 未追加时，
    # 这里给出一次显式告警 —— 迁移前这些特征硬编码在本文件，漂移了也无人知晓。
    # 只告警、绝不改行为：探测失败/同代次一律静默（与窗口特征自检同款语义）。
    try:
        check_pdf_upgrade_warning()
    except Exception as e:
        app_logger.info(f"[WPS PDF 特征自检] 跳过（自检失败不影响导出）：{e!r}")

    if os.path.exists(pdf_path):
        try:
            os.remove(pdf_path)
            app_logger.info(f"已删除旧 PDF：{pdf_path}")
        except Exception as e:
            app_logger.info(f"删除旧 PDF 失败（可能被占用，继续尝试）：{e}")

    # 确保要导出的工作簿为当前活动窗口，避免导错文件
    if wb_target is not None:
        # A 类：Activate 失败 ⇒ WPS 仍停留在别的活动工作簿上，而后续「输出为PDF」
        # 走的是**当前活动簿**。静默继续 = 导出的可能是**另一张表**，而用户看到
        # 「PDF 已生成且校验通过」——正是本模块最不能出的错。必须落盘。
        try:
            wb_target.Activate()
            _ssleep(0.4)
        except Exception as exc:
            _disk_log(f"! [pdf] 激活目标工作簿失败，导出可能落到 WPS 当前活动工作簿"
                      f"（请核对导出结果是否为所需表格）：{exc!r}\n")

    _bring_to_front(main_hwnd)
    _ssleep(0.3)

    # 1. 打开“输出为PDF”对话框（失败重试一次）
    _open_export_dialog(main_hwnd)
    dlg = _wait_export_dialog(EXPORT_OPEN_TIMEOUT)
    if dlg is None:
        app_logger.info("首次打开「输出为PDF」对话框失败，重试一次...")
        _open_export_dialog(main_hwnd)
        dlg = _wait_export_dialog(EXPORT_OPEN_TIMEOUT)
    if dlg is None:
        _dump_windows_snapshot(tag="未识别到导出对话框")
        raise RuntimeError("未能打开/识别 WPS「输出为PDF」对话框。请确认 uiautomation 已安装，"
                           "且 WPS 弹窗确实已出现（标题仍为“输出为PDF”）。")

    app_logger.info("已打开 WPS「输出为PDF」对话框，准备点击导出按钮...")

    # 2. 精准点击“开始输出/确认输出”按钮（位置取自按钮自身矩形）
    clicked = _click_export_button_via_uia(dlg)
    if not clicked and isinstance(dlg, int) and dlg:
        for label in GENERATE_BUTTON_NAMES:
            if _click_button_by_label(dlg, label):
                clicked = True
                app_logger.info(f"（Win32 回退）点击导出按钮：{label}")
                break
    if not clicked:
        raise RuntimeError("未能定位到 WPS「输出为PDF」的“开始输出”按钮（UIA 与 Win32 均失败）。"
                           "请确认已安装 uiautomation：pip install uiautomation")

    # 3. 等待 PDF 生成并校验有效性；同时关闭可能弹出的“输出完成”对话框
    start_time = time.time()
    deadline = start_time + EXPORT_DONE_TIMEOUT
    result = None
    while time.time() < deadline:
        # 【2026-09-05 P0】限定在本会话 WPS 进程内清弹窗（防跨应用误操作）
        _dismiss_dialog_via_uia(COMPLETION_DIALOG_TITLES,
                                main_hwnd=main_hwnd, pid_set=pid_set)
        if _is_valid_pdf(pdf_path):
            app_logger.info(f"PDF 已生成且校验通过：{pdf_path}")
            result = pdf_path
            break
        found = _find_new_pdf(start_time, pdf_path)
        if found and _is_valid_pdf(found) and found != pdf_path:
            try:
                # 覆盖落点前同样要走校验（此处 pdf_path 可能已被前一次删除重建）
                _guard_pdf_target(pdf_path)
                if os.path.exists(pdf_path):
                    os.remove(pdf_path)
                shutil.move(found, pdf_path)
                app_logger.info(f"已将 PDF 移动到预期路径：{pdf_path}")
                result = pdf_path
                break
            except Exception as e:
                app_logger.info(f"PDF 移动失败：{e}")
        _ssleep(0.5)

    if result is None:
        raise RuntimeError(f"WPS「输出为PDF」导出后未在 {pdf_path} 找到有效的 PDF 文件。")

    # 4. 收尾：等 PDF 落盘稳定，再主动关闭仍残留的“输出为PDF/完成”类弹窗，避免后续 Save/Close 被 COM 拒绝
    _wait_pdf_stable(result)
    _close_wps_export_dialogs()
    _ssleep(0.3)
    # 【2026-09-05 P0】限定在本会话 WPS 进程内清弹窗（防跨应用误操作）
    _dismiss_dialog_via_uia(COMPLETION_DIALOG_TITLES,
                            main_hwnd=main_hwnd, pid_set=pid_set)
    app_logger.info("已确认 PDF 生成并完成弹窗清理。")
    return result


# ===================== COM 直出 PDF（无弹窗路径） =====================
# 与 export_pdf_via_wps_ui 的关系：
#   两者调用的是**同一个 WPS PDF 渲染引擎**。差别仅在入口——
#     · 对话框路径：导出前还允许调整页面选项（含「自动纵横向」）；
#     · COM   路径：直接使用各工作表**当前已保存的 PageSetup**。
#   实测（本项目日报表）：8 个工作表的 PageSetup.orientation 与成品 PDF 各页方向
#   8/8 完全对应，即方向已持久化在各表中，两条路径版式应当一致（须像素级 diff 复核）。
# 优点：不抢前台焦点 → 运行期间可继续操作电脑；省去开对话框/等按钮/点击/收尾的固定开销。
# 前置：各表 PageSetup（orientation / print_area / 缩放 / 分页）须已正确设置。


def export_pdf_via_com(app, main_hwnd, pid_set, pdf_path, wb_target):
    """用 WPS 原生 COM 接口 ExportAsFixedFormat 直接导出 PDF（无对话框、无需焦点）。

    签名与 export_pdf_via_wps_ui 完全一致，可在 run_core 中原地替换。
    返回生成的 PDF 路径；失败抛 RuntimeError。

    备注：这是**同一 WPS 引擎**的另一入口，不是第三方替代方案，
    因此不存在渲染质量降级；差异只可能来自 PageSetup 状态，而非导出方式。
    """
    # P1-6：同上——COM 路径同样先证明目标是 PDF 再删
    _guard_pdf_target(pdf_path)
    if os.path.exists(pdf_path):
        try:
            os.remove(pdf_path)
            app_logger.info(f"已删除旧 PDF：{pdf_path}")
        except Exception as e:
            app_logger.info(f"删除旧 PDF 失败（可能被占用，继续尝试）：{e}")

    # 确保导出目标为活动工作簿，避免导到别的文件上
    if wb_target is not None:
        # A 类：同 export_pdf_via_wps_ui —— Activate 失败即可能导错簿，
        # 而结果会被当作成功返回，故必须留痕（见该处完整论证）。
        try:
            wb_target.Activate()
        except Exception as exc:
            _disk_log(f"! [pdf] 激活目标工作簿失败，COM 导出可能落到 WPS 当前活动工作簿"
                      f"（请核对导出结果是否为所需表格）：{exc!r}\n")

    # 位置参数（后期绑定下最稳）：Type, Filename, Quality,
    #                          IncludeDocProperties, IgnorePrintAreas
    #  —— 不传 From/To：默认导出整簿；OpenAfterPublish 默认为 False（不自动打开）
    try:
        _safe_com_op(wb_target.ExportAsFixedFormat,
                     XL_TYPE_PDF, pdf_path, XL_QUALITY_STANDARD, True, False,
                     main_hwnd=main_hwnd, pid_set=pid_set)
    except Exception as e:
        raise RuntimeError(f"COM 导出 PDF 失败：{type(e).__name__} -> {e}")

    # 等待落盘并通过有效性校验（COM 调用返回后写盘偶有滞后）
    deadline = time.time() + EXPORT_DONE_TIMEOUT
    # （默认关）：首轮轮询步长 0.3 → 0.1；收紧后若稳定判据失效，
    # 读到半截文件的概率会上升 ⇒ 上面的 _wait_pdf_stable 已同步改成「超时即 False」。
    _poll = 0.1 if perf_switches.on("c3") else 0.3
    while time.time() < deadline:
        if _is_valid_pdf(pdf_path):
            break
        _ssleep(_poll)
    else:
        raise RuntimeError(f"COM 导出后未在 {pdf_path} 找到有效的 PDF 文件。")

    if _wait_pdf_stable(pdf_path) is False:
        _disk_log("! [pdf] 落盘稳定判据未在超时内成立（文件可能未写完）：%s\n" % pdf_path)
    app_logger.info(f"COM 直出 PDF 完成（无对话框）：{pdf_path}")
    return pdf_path
