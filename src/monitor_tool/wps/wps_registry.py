"""WPS 窗口特征清单注册表（ADR-4 · 架构债 I1 落地，2026-09-02）。

=====================================================================
背景（为什么需要这个模块）
=====================================================================
wps_window 的看门狗 / 弹窗消纳依赖一组 **WPS 窗口特征**：

  * AFFIRMATIVE / NEGATIVE —— 可自动点击的确认按钮词 / 拒绝点击的破坏性按钮词；
  * WPS_ALERT_TITLES / DIALOG_TITLE_KEYWORDS —— 弹窗标题关键字；
  * WPS_DIALOG_CLASSES / WPS_MAIN_WINDOW_CLASSES —— 对话框 / 主窗口类；
  * ERROR_DIALOG_KEYWORDS —— 「异常/失败」类弹窗判定关键字；
  * WPS_IMAGE_NAMES —— WPS 官方二进制进程映像名白名单；
  * MIN_TITLE_MATCH_LEN —— 标题前缀匹配的最短文件名长度闸门。

这些特征此前硬编码在 wps_window.py 的模块级常量里。它们随 WPS 版本、
皮肤、Qt 运行时升级而漂移（实测窗口类名即内嵌 Qt 版本号：
Qt5QWindow → Qt5152QWindowIcon → 未来 Qt6 又会变），而适配新版本 =
改代码 + 重打包 + 人工真机回归；且散落常量无从考证「某个词/类名是在
哪个 WPS 版本上采集的」。

=====================================================================
决策（ADR-4，Proposed → Accepted，详见 docs/ADR-4_WPS窗口特征清单外置与升级自检.md）
=====================================================================
把全部特征收敛为**单一数据清单（版本化 profile）**而非散落常量：

  * KNOWN_PROFILES —— 已登记的 WPS 版本 → 特征全集（登记采集版本）；
  * DEFAULT_PROFILE —— wps_window 绑定的默认清单；其值 = 原硬编码字面量
    逐项不变 ⇒ wps_window 运行行为字节级不变；
  * 新增 WPS 版本适配 = 在本文件追加一条 profile（**纯数据改动**），
    不改 wps_window 逻辑；发布/升级流程跑 check_upgrade_warning() 自检。

模块性质：**零业务逻辑、仅标准库、无任何 monitor_tool 内部依赖**，
wps_window 单向引用（无循环）。测试见 tests/test_wps_registry.py。
"""
from __future__ import annotations

import contextlib
import os
import re

try:  # 仅 Windows 可用；模块须在任何平台可导入
    import winreg
except Exception:  # pragma: no cover - 非 Windows
    winreg = None  # type: ignore[assignment]  # 平台守卫哨兵：非 Windows 下以 None 代替模块，调用点判空


# ---------------------------------------------------------------------------
#  特征清单 —— 版本化 profile 数据（唯一权威源）
# ---------------------------------------------------------------------------
#  注意：值与 wps_window 旧硬编码字面量**逐项对齐**（2026-09-02 采样），
#  只允许在「真机实测到新特征」后以新增/修订 profile 的方式演进。
# ---------------------------------------------------------------------------

PROFILE_12_1_0_28488 = {
    # 采集版本标注（K8/K10/K11/P0-C 轮次真机实测：WPS Office 12.1.0.28488）
    "version": "12.1.0.28488",
    "collected_from": "真机实测 2026-09-02（K8 弹窗消纳留痕 / K10 PID 归属 / "
                      "K11 主窗口类 / P0-C AFFIRMATIVE 收敛轮次）",

    # 【P0-C ④】AFFIRMATIVE 收敛原则：只保留语义明确、无副作用的「确认当前操作」
    # 类词。原集合含「继续」「完成」「成功」等宽泛词，命中即自动点击；而真正危险
    # 的是反向语义按钮 —— 一旦被误判为 affirmative（或落到 buttons[0] 兜底），
    # 看门狗就替用户做了「不保存」「取消」这类未授权的选择。
    "AFFIRMATIVE": frozenset({
        "确定", "是", "确认", "OK", "Yes",
        "确定(&D)", "是(&Y)", "确认(&C)", "OK(&O)", "Yes(&Y)",
    }),

    # 反向语义 / 破坏性按钮：命中即**拒绝点击**并告警，绝不静默放行。
    # 这类按钮一旦被误点，后果是用户数据丢失或流程被取消，属于不可接受的行为边界。
    "NEGATIVE": frozenset({
        "否", "取消", "不保存", "不保存(&N)", "否(&N)", "取消(&C)",
        "关闭", "放弃", "删除", "移除", "中止", "终止",
        "No", "Cancel", "Don't Save", "Dont Save", "Don't", "Abort",
        "No(&N)", "Cancel(&C)",
    }),

    "WPS_ALERT_TITLES": ("WPS 表格", "WPS 文字", "WPS 演示"),

    # 【P1-2 根因】实测：JSA 宏报错时 WPS 弹出标题为「失败」的模态框（非「错误」），
    # 原白名单缺该关键字 -> 弹窗无人关闭 -> app.Run 永久阻塞。
    # 【F7 加固】原列表含用户工程域名词「监测」，已移除：WPS 自身对话框标题绝不含
    # 用户域名；保留会使看门狗把「用户同时打开的另一张监测工作簿」误判为 WPS 弹窗。
    # 其余「结果 / 合并宏 / 添加 / 新增」保留（疑似真实 WPS 流程对话框标题；
    # 如需进一步收窄须真实 WPS E2E 验证，避免误删真信号）。
    "DIALOG_TITLE_KEYWORDS": ("提示", "确认", "警告", "信息", "错误", "失败", "异常",
                              "中止", "中断", "完成", "成功",
                              "结果", "合并宏", "添加", "新增"),

    # WPS 的模态对话框窗口类（Qt 实现，类名内嵌 Qt 版本号 —— 版本漂移高危项）；
    # 主窗口类见 WPS_MAIN_WINDOW_CLASSES，二者互斥，主窗口类绝不当作弹窗。
    "WPS_DIALOG_CLASSES": ("Qt5QWindow", "Qt5152QWindowIcon", "Qt5QWindowIcon"),

    # 【K11】WPS 主窗口（文档 / 外壳）类。真机实测（12.1.0.28488）：COM 实例
    # app.Hwnd 属于 et.exe 但不可见；唯一可见窗口是 wps.exe 的 XLMAIN 外壳。
    # 拥有主窗口类的进程 = 真正渲染 UI / 承载弹窗者，须纳入看门狗作用域；
    # 同时主窗口类**绝不当作弹窗**处理（避免误点用户另开的文档窗口）。
    "WPS_MAIN_WINDOW_CLASSES": ("XLMAIN", "KLiteMainWindowShadowBorder"),

    # 归属于「异常/失败」的弹窗关键字（区别于「提示/完成/成功」等正常流程弹窗）
    "ERROR_DIALOG_KEYWORDS": ("错误", "失败", "异常", "中止", "中断", "无法", "无效"),

    # 【K10】WPS Office 官方二进制（实测采样自 %LOCALAPPDATA%\Kingsoft\WPS Office\*\office6）
    "WPS_IMAGE_NAMES": (
        "wps.exe",           # 文字 / 统一宿主（实测本机在跑）
        "et.exe",            # 表格 —— 本工具 COM 实例的典型映像名
        "wpp.exe",           # 演示
        "wpspdf.exe",        # PDF
        "wpsoffice.exe",     # 启动器
        "ksolaunch.exe", "ksomisc.exe", "wpscenter.exe",
        "promecefpluginhost.exe",  # CEF 渲染的子进程，可承载对话框
    ),

    # 标题前缀匹配的最短文件名长度：短于此值的前缀过于宽泛（如 "a.xls" → "a"），
    # 极易命中无关窗口，直接放弃前缀匹配（仍保留「带扩展名全名」匹配）。
    "MIN_TITLE_MATCH_LEN": 4,
}

# 已登记 profile（版本串 -> 特征清单）。新 WPS 版本适配在此追加条目。
KNOWN_PROFILES = {
    "12.1.0.28488": PROFILE_12_1_0_28488,
}

# wps_window 绑定 / 守护测试遍历的默认清单名
DEFAULT_PROFILE = "12.1.0.28488"

# 特征键全集（确定性顺序；wps_window 绑定与结构守卫共用）
FEATURE_KEYS = (
    "AFFIRMATIVE", "NEGATIVE",
    "WPS_ALERT_TITLES", "DIALOG_TITLE_KEYWORDS",
    "WPS_DIALOG_CLASSES", "WPS_MAIN_WINDOW_CLASSES",
    "ERROR_DIALOG_KEYWORDS", "WPS_IMAGE_NAMES",
    "MIN_TITLE_MATCH_LEN",
)


def get_features(profile_name=None):
    """取指定（或默认）profile 的特征清单 dict。

    返回的是 KNOWN_PROFILES 中的原始 dict —— 其中值为 frozenset / tuple / int
    （全部不可变），调用方**只读**，不得改写。
    """
    name = DEFAULT_PROFILE if profile_name is None else profile_name
    if name not in KNOWN_PROFILES:
        raise KeyError(f"未知 WPS 特征 profile：{name!r}（KNOWN_PROFILES={sorted(KNOWN_PROFILES)}）")
    return KNOWN_PROFILES[name]


# ---------------------------------------------------------------------------
#  PDF 导出特征清单 —— 与窗口特征**平行**的第二份版本化 profile
# ---------------------------------------------------------------------------
#  【2026-09-05 架构债 P1-6 / ADR-4 补齐】
#  原问题：PDF 导出（本产品的核心产出环节）的 6 个特征常量硬编码在
#  wps_pdf.py:38-43，wps_pdf **完全不 import wps_registry**；而 ADR-4 的守护
#  （tests/test_wps_registry.py 的值守卫 + 结构守卫）只覆盖 wps_window。
#  于是「新增 WPS 版本 = 追加一条纯数据 profile」的价值主张只兑现了一半：
#  WPS 版本漂移改了导出对话框标题/按钮名时，这些特征**无处登记、无升级自检**。
#
#  为什么是**平行**的 PDF_PROFILES 而不是把 8 个键并进 PROFILE_12_1_0_28488：
#  守护测试里有一条「FEATURE_KEYS 与 profile 键集一一对应」的断言，且值守卫
#  会按 FEATURE_KEYS 逐个 getattr(wps_window, key) —— 把 PDF 键并入会同时
#  打破这两条（wps_window 不持有、也不应持有 PDF 导出特征）。故按**同一版本
#  串**另立一份 profile，共用一个版本号、各自独立演进。
#
#  登记/演进方式与窗口特征完全一致：新增 WPS 版本 → 在此追加一条 profile
#  （纯数据改动），wps_pdf 逻辑不动；发布/升级流程跑 check_pdf_upgrade_warning()。
# ---------------------------------------------------------------------------

PDF_PROFILE_12_1_0_28488 = {
    # 采集版本标注（与窗口特征同一真机实测轮次：WPS Office 12.1.0.28488）
    "version": "12.1.0.28488",
    "collected_from": "真机实测 2026-09-02（PDF 原生「输出为PDF」对话框轮次）；"
                      "2026-09-05 自 wps_pdf.py:38-43 原值逐项迁入，值未改动",

    # WPS「输出为PDF」对话框的标题关键字（小写匹配）。版本漂移高危项：
    # WPS 曾在版本间把「输出为」改称「导出为」，故两类同留。
    "EXPORT_DIALOG_TITLES": ("输出为", "输出 pdf", "导出为", "导出pdf", "pdf"),

    # 导出完成后 WPS 弹出的「完成」类对话框标题关键字。
    # 【P0-D / SEC-01 提醒】这些是「完成 / 成功 / done / success」这类**通用词**，
    # 必须与会话作用域（pid_set / main_hwnd）一起使用，否则会误关其它应用窗口。
    # 注意：wps_com.py:55 以**函数体内延迟导入**引用本常量以打破
    # wps_com ↔ wps_pdf 循环 —— 迁入 registry 不改变该破环结构，故 wps_pdf
    # 仍需在模块级保留同名绑定（见 wps_pdf.py 绑定区注释）。
    "COMPLETION_DIALOG_TITLES": ("完成", "成功", "输出完成", "done", "complete", "success"),

    # 「开始输出 / 确认输出」按钮名（UIA 按名定位；命中其一即点击）
    "GENERATE_BUTTON_NAMES": ("开始输出", "确认输出"),

    # 超时（秒）：打开对话框 / 等按钮就绪 / 等 PDF 落盘
    "EXPORT_OPEN_TIMEOUT": 20,
    "EXPORT_BTN_TIMEOUT": 20,
    "EXPORT_DONE_TIMEOUT": 90,

    # 按钮名兜底规则：Qt 自绘按钮未必暴露为标准 ButtonControl，
    # 实测常为 TextControl/PaneControl，故按「以『输出』结尾且长度不超上限」兜底。
    # 原为 wps_pdf.py:205 的内联魔数（"输出" / 6），一并外置以便版本化。
    "EXPORT_BTN_SUFFIX": "输出",
    "EXPORT_BTN_MAXLEN": 6,
}

# 已登记的 PDF 导出 profile（版本串 -> 特征清单）。新 WPS 版本适配在此追加条目。
PDF_PROFILES = {
    "12.1.0.28488": PDF_PROFILE_12_1_0_28488,
}

# wps_pdf 绑定 / 守护共用的默认清单名（与窗口特征共用版本号）
DEFAULT_PDF_PROFILE = "12.1.0.28488"

# PDF 特征键全集（确定性顺序；wps_pdf 绑定与结构守卫共用）
PDF_FEATURE_KEYS = (
    "EXPORT_DIALOG_TITLES",
    "COMPLETION_DIALOG_TITLES",
    "GENERATE_BUTTON_NAMES",
    "EXPORT_OPEN_TIMEOUT",
    "EXPORT_BTN_TIMEOUT",
    "EXPORT_DONE_TIMEOUT",
    "EXPORT_BTN_SUFFIX",
    "EXPORT_BTN_MAXLEN",
)


def get_pdf_features(profile_name=None):
    """取指定（或默认）PDF 导出 profile 的特征清单 dict。

    与 get_features() 同款语义：返回 PDF_PROFILES 中的原始 dict，
    值为 tuple / int（全部不可变），调用方**只读**，不得改写。
    """
    name = DEFAULT_PDF_PROFILE if profile_name is None else profile_name
    if name not in PDF_PROFILES:
        raise KeyError(f"未知 WPS PDF 特征 profile：{name!r}（PDF_PROFILES={sorted(PDF_PROFILES)}）")
    return PDF_PROFILES[name]


# ---------------------------------------------------------------------------
#  升级自检：探测本机已装 WPS 版本，与清单登记版本比对（只告警、不改行为）
# ---------------------------------------------------------------------------
_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)\.(\d+)$")

_WPS_INSTALL_DIR_CANDIDATES = tuple(
    os.path.join(base, "Kingsoft", "WPS Office")
    for base in (
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("PROGRAMFILES", ""),
        os.environ.get("PROGRAMFILES(X86)", ""),
    )
    if base
) + (r"C:\Program Files (x86)\Kingsoft\WPS Office",)


def _list_version_dirs():
    """扫 %...%\\Kingsoft\\WPS Office 下形如 12.1.0.28488 的版本目录，返回降序列表。"""
    found = []
    for root in _WPS_INSTALL_DIR_CANDIDATES:
        # B 类：单个候选根目录不存在/不可读/含非法字符 → 换下一个候选即可。
        # 本函数语义是「把扫得到的版本目录汇总起来」，部分候选缺失属常态。
        with contextlib.suppress(OSError, ValueError):
            if not os.path.isdir(root):
                continue
            for name in os.listdir(root):
                if _VERSION_RE.match(name or ""):
                    found.append(name)
    return sorted(found, reverse=True)


def _registry_version():
    """从卸载表（DisplayName 含 Kingsoft WPS Office）读 DisplayVersion，取最高版本。"""
    if winreg is None:  # pragma: no cover - 非 Windows
        return None
    found = []
    views = [getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0)]
    roots = [winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE]
    for root in roots:
        for view in views:
            try:
                with winreg.OpenKey(root, r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                                    0, winreg.KEY_READ | view) as key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            sub = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, sub) as sk:
                                name = ""
                                ver = ""
                                # B 类：某个卸载项没写 DisplayName/DisplayVersion
                                # （绝大多数非 WPS 条目都如此）→ 留空串即可，下面的
                                # "Kingsoft" in name 判据自然把它排除，无需报错。
                                with contextlib.suppress(OSError):
                                    name = str(winreg.QueryValueEx(sk, "DisplayName")[0] or "")
                                with contextlib.suppress(OSError):
                                    ver = str(winreg.QueryValueEx(sk, "DisplayVersion")[0] or "")
                                if "Kingsoft" in name and "WPS" in name and _VERSION_RE.match(ver):
                                    found.append(ver)
                        except OSError:
                            # B 类：某个卸载子项打不开（权限/并发删除）→ 跳过该子项，
                            # 其余子项照常扫；最终仍有兜底探测路径（安装目录）。
                            continue
            except OSError:
                # B 类：该 root/view 下没有 Uninstall 键或无权限 → 换下一个组合。
                # 与本函数的「尽力探测、扫不到就返回 None」契约一致。
                continue
    return max(found, default=None)


def detect_installed_version():
    """探测本机已装 WPS 版本串（形如 12.1.0.28488）。

    优先级：① %LOCALAPPDATA%\\Kingsoft\\WPS Office\\<版本目录>（现代 WPS 默认布局）；
    ② 注册表卸载表 DisplayVersion。全部失败返回 None（环境无 WPS / 读取失败）。
    只读、零副作用、任何异常都吞掉 —— 本函数只服务「告警」语义，绝不阻断主流程。
    """
    # B 类：目录扫描整条路径抛异常（极端环境）→ 无条件降级到下面的注册表探测。
    # 两条探测路径本就互为备份（docstring 已声明「全部失败返回 None」）。
    dirs = []
    with contextlib.suppress(Exception):
        dirs = _list_version_dirs()
    if dirs:
        return dirs[0]
    try:
        return _registry_version()
    except Exception:
        return None


def _version_series(version):
    """取版本代次（第一段整数）；非标准版本串返回 None。"""
    m = _VERSION_RE.match(version or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except (TypeError, ValueError):
        return None


def check_upgrade_warning(profile_name=None, installed=None, log=None):
    """升级自检：探测本机已装 WPS 主版本，与清单登记的采集版本比对。

    只**告警**、绝不改运行行为 —— 探测失败（无 WPS / 权限不足 / 版本串非标准）
    一律视为无需提醒，避免在异常环境误报。

    参数：
      profile_name  参与比对的清单名（默认 DEFAULT_PROFILE）
      installed     注入的本机 WPS 版本串（None = 运行时自动探测；测试注入用）
      log           告警输出回调（None = print）

    返回 (detected, expected, ok, message)：
      detected  探测到的版本串（探测失败为 None）
      expected  清单登记的采集版本串
      ok        True=无需提醒；False=检测到异代次 WPS，需人工核对特征清单
      message   ok=True 时为空串；否则为告警文案
    """
    prof = get_features(profile_name)
    expected = str(prof.get("version", ""))
    emit = log if callable(log) else (lambda msg: print(msg))
    if not installed:
        installed = detect_installed_version()
    if not installed:
        return (None, expected, True, "")
    exp_series = _version_series(expected)
    ins_series = _version_series(installed)
    # 代次相同（或清单版本未知 / 探测串非标准版本格式）→ 不提醒；
    # 仅「探测到、且代次确实不同」才告警，避免非标准串误报。
    if (exp_series is None or ins_series is None or ins_series == exp_series):
        return (installed, expected, True, "")
    msg = (
        f"[WPS 特征自检] 检测到本机 WPS 版本 {installed} 与特征清单登记的采集版本 {expected} 不同代次。"
        "窗口特征（对话框类名/标题关键字/按钮词/映像名）可能已随版本变更，"
        "请核对 src/monitor_tool/wps/wps_registry.py 的 KNOWN_PROFILES 是否需要追加 profile，"
        "并跑 tests/test_wps_registry.py 回归。"
    )
    emit(msg)
    return (installed, expected, False, msg)


def check_pdf_upgrade_warning(profile_name=None, installed=None, log=None):
    """PDF 导出特征的升级自检（check_upgrade_warning 的 PDF 版）。

    【2026-09-05 架构债 P1-6 / ADR-4 补齐】此前 PDF 导出特征硬编码在 wps_pdf.py，
    版本漂移时**无处登记也无自检**。特征迁入 PDF_PROFILES 后，本函数给出与窗口
    特征同款的升级信号：WPS 换大版本 → 导出对话框标题/按钮名/超时可能已变，
    需人工核对并追加 profile。

    判定语义与 :func:`check_upgrade_warning` **完全一致**（只告警、绝不改行为）：
    探测失败 / 非标准版本串 / 同代次 → 一律不提醒；仅「探测到且确实异代次」才告警。
    返回 (detected, expected, ok, message)，各字段含义同 check_upgrade_warning。
    """
    prof = get_pdf_features(profile_name)
    expected = str(prof.get("version", ""))
    emit = log if callable(log) else (lambda msg: print(msg))
    if not installed:
        installed = detect_installed_version()
    if not installed:
        return (None, expected, True, "")
    exp_series = _version_series(expected)
    ins_series = _version_series(installed)
    if (exp_series is None or ins_series is None or ins_series == exp_series):
        return (installed, expected, True, "")
    msg = (
        f"[WPS PDF 特征自检] 检测到本机 WPS 版本 {installed} 与 PDF 导出特征清单登记的采集版本 {expected} "
        "不同代次。「输出为PDF」对话框的标题关键字/按钮名/超时可能已随版本变更，"
        "请核对 src/monitor_tool/wps/wps_registry.py 的 PDF_PROFILES 是否需要追加 profile，"
        "并跑 tests/test_wps_registry.py 回归。"
    )
    emit(msg)
    return (installed, expected, False, msg)
