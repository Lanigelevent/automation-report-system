# -*- coding: utf-8 -*-
"""校验打包后的 exe：模块完整性 + 关键符号是否真正进去。

为什么不能直接 grep 二进制：exe 内模块是 **marshal 后的字节码**（且经 zlib 压缩），
源码里的函数名以 UTF-8 形式存在于 code object 的字节流中，但被压缩后 grep 不到。
必须走 PyInstaller 的归档读取器：
  * ``CArchiveReader(exe).extract('PYZ.pyz')`` —— **返回字节流**，不是文件路径；
  * ``ZlibArchiveReader(pyz_path)`` -> ``z.toc``（dict：模块名 -> 条目）；
  * ``z.extract(name)`` —— **返回已 unmarshal 的 code 对象**，不是 pyc 字节；
    需 ``marshal.dumps(code)`` 才能还原成可检索的字节流。

断言：
  1. 入口脚本在 CArchive 内；
  2. monitor_tool 全部模块都在 PYZ 的 toc 中——**清理未使用导入后最容易漏的就是这个**
     （导入少了，PyInstaller 的静态图可能跟着少收模块，而运行期靠动态/跨模块引用才用到）；
  3. 关键函数符号确实存在（防止"打包用的是旧缓存"）。

运行： py -3 tests/verify_exe_pyz.py
      （无 dist/*.exe 时**显式 SKIP 并以退出码 2 退出**，不静默通过、不静默假绿）
"""
# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "⇒/✓/✗" 这类字符会 UnicodeEncodeError ⇒ 脚本**崩在打印上**
# （而"崩"与"判红"不可分，真机套件会死在一个毫无信息量的位置）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import marshal
import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXE = os.path.join(ROOT, "dist", "监测数据自动添加工具.exe")

# 计数脚手架单源（§128 轮 · 台账 N5）：原先自带一份与另三个守卫逐字相同的
# PASS/FAIL + ok/bad ⇒ 别名转发到 tools/_lib.py，调用点不改（零行为变化）。
# ⚠ 导入自举：主入口 tests/run_all_tests.py 已把 tools/ 注入子进程 PYTHONPATH，
#   但**手跑** `py -3 tests/verify_exe_pyz.py` 时 sys.path[0] 是 tests/ ⇒
#   不补这一跳就是 ImportError。"只有主入口能跑"的守卫正是最难查的失效形态。
_TOOLS_DIR = os.path.join(ROOT, "tools")
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
import _lib  # noqa: E402

ok = _lib.ok
bad = _lib.bad

# 【2026-09-02 修正】此前此处是一份手写的 16 项常量清单，而 PYZ 内实际有 23 个
# monitor_tool 模块——monitor_tool.app_helpers / monitor_tool.core.template_patch
# 等 7 个模块长期不在校验范围内（所幸它们确实被打进了包，故产品无缺陷，
# 但门禁存在盲区：将来若真漏收，脚本仍会报 PASS）。
# 根因：任何手写清单都必然随源码演进而漂移。改为从 src/monitor_tool 动态枚举，
# 并以 MIN_EXPECTED_MODULES 兜底，防止枚举逻辑失效/目录搬移导致空清单"假绿"。
MIN_EXPECTED_MODULES = 15  # 当前实际 23；低于此值说明枚举逻辑坏了，直接判红


def _enumerate_package_modules(pkg_dir=None, src_root=None):
    """枚举 ``src/monitor_tool`` 下全部模块（含包 __init__），返回排序后的模块名列表。"""
    src_root = src_root or os.path.join(ROOT, "src")
    pkg_root = pkg_dir or os.path.join(src_root, "monitor_tool")
    mods = set()
    for dirpath, dirnames, filenames in os.walk(pkg_root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        rel = os.path.relpath(dirpath, src_root)
        parts = [] if rel in (".", "") else rel.split(os.sep)
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            stem = fn[:-3]
            mods.add(".".join(parts) if stem == "__init__" else ".".join(parts + [stem]))
    mods.discard("")
    return sorted(mods)


EXPECTED_MODULES = _enumerate_package_modules()

# Web 后端包（web/backend/app/*.py）也在交付 exe 里，同样要显式声明。
# 【2026-09-17 补齐】此前只校验 monitor_tool，`app` 包的模块**没有任何门禁** ——
# 实测新增 app.tplconfig / app.tplops 时两侧断言都没反应；
# 而 api.py（2026-10-03 起拆为 app/api/ 包）的模块级 import 涉及 tplconfig/tplops 等，漏收就是整站起不来。
EXPECTED_APP_MODULES = _enumerate_package_modules(
    pkg_dir=os.path.join(ROOT, "web", "backend", "app"),
    src_root=os.path.join(ROOT, "web", "backend"))

# 【2026-09-17 修正 · 门禁错配】原先只指向**兜底 Tkinter spec**
# （→ `监测数据自动添加工具_Tkinter兜底版.exe`），而**真正交付的 exe** 由
# `监测报表平台_WebView.spec` 构建（同为 `监测数据自动添加工具.exe`，是换壳后的主交付物）。
# 于是这条断言一直在给"不发货的产物"做体检 —— 交付 spec 漏收模块不会被发现。
SPEC_DELIVERED = os.path.join(ROOT, "packaging", "监测报表平台_WebView.spec")
SPEC_FALLBACK = os.path.join(ROOT, "packaging", "监测数据自动添加工具.spec")
SPEC_FILE = SPEC_DELIVERED

# (顶层包名, 期望最少模块数, 说明)
# 这三个是 .spec 里显式声明的 **hiddenimports** —— 它们在源码里是**函数内懒加载**
# （openpyxl 在 GUI 里、uiautomation 在 wps_automation._ensure_uia 里），
# PyInstaller 的静态分析抓不到，漏一个就是运行期 ModuleNotFoundError
# （openpyxl 缺失 = 读写 xlsx 时崩；uiautomation 缺失 = dialog 导出时崩）。
# 这是本项目**已发生过**的打包故障模式，必须断言。
EXPECTED_LAZY_PACKAGES = [
    ("openpyxl", 50, "函数内懒加载：xlsx 读写"),
    ("uiautomation", 1, "函数内懒加载：dialog 模式 PDF 导出"),
    ("win32com", 1, "COM 自动化"),
    # 【2026-10-17 补 · 红线 1 的产物级判据】
    # 此前本清单只有上面三个，`webview` **零命中** ⇒ 用错解释器（系统 py 而非 venv）
    # 构建出的"残废 exe"在产物层**不可检测**：`desktop_shell._have_webview()` 只是
    # 运行时 try-import，缺包会**静默降级**到 Edge --app / 纯服务 / Tk，界面照常打开、
    # 只是与网页端不再逐像素一致 —— 用户与门禁都不会报警。
    # 实测（2026-10-17 交付 exe）：webview 43 / flask 23 / clr 1（PYZ 共 1030 模块）。
    # 下限取实测的约 60%：依赖小版本升级可能增减模块，但掉到下限以下只可能是"没打包"。
    ("webview", 30, "桌面外壳 pywebview（缺包 → 静默降级，版式不再一致）"),
    ("flask", 15, "本地 Web 服务（缺包 → 整个界面起不来）"),
    ("clr", 1, "pythonnet：WebView2 的 .NET 桥（缺它 → WebView2 渲染层不可用）"),
    # 【2026-12-27 · A-37 WP-04】openpyxl 的实体加固是**条件导入**（`if DEFUSEDXML is True:`
    # 里才 import defusedxml）⇒ 构建环境里没有它，exe 就**静默**走标准库回落：外部实体仍拒，
    # 但内部实体会被展开（`tests/test_xml_entity_hardening.py` 量过）。此前它进包只因 dev
    # 传递依赖「碰巧在场」；`requirements.txt` 显式声明后，这里把「进包」钉成产物级判据。
    # 实测（2026-12-27 交付 exe v2026.12.27.1641）：10 个模块；下限取一半。
    ("defusedxml", 5, "openpyxl 的 XML 实体加固（条件导入；缺它 → 静默回落标准库）"),
]

# 这些**不应该**在包里：零引用却被打进来只会让 exe 变大。
# 若将来有人引入，应显式评估必要性，而不是被依赖顺带拖进来。
UNEXPECTED_PACKAGES = ["PIL", "lxml", "regex", "pandas", "numpy", "cryptography"]

# 【2026-10-17 新增】交付物**新鲜度**清单（模块名 -> 源码相对路径）。
#
# 为什么需要它：项目红线是"改了 src/web 必须重建 exe"，但此前**没有任何机器能判
# '忘了重建'** —— 已实证两次"前端有、exe 没有"。两个看起来可行的判据都不成立：
#   · 时间戳：exe 的 mtime 只会比源码新（构建发生在改动之后），判不出落后；
#   · 逐字节：版本资源里嵌了**构建时刻**（如 2026.10.14.2106），每次构建必然不同。
# 唯一可靠的是**内容**：源码顶层函数/类比包内多 ⇒ 包落后于源码。
# 清单不手维护：每次按当前源码 AST 解析，自动跟随。
FRESHNESS_MODULES = (
    ("monitor_tool.core.random_inject", "src/monitor_tool/core/random_inject.py"),
    ("monitor_tool.core.run_core", "src/monitor_tool/core/run_core.py"),
    ("monitor_tool.core.config_validate", "src/monitor_tool/core/config_validate.py"),
    # 【2026-10-24 · §99 行数债轮】拆分出来的新模块**必须一并进清单**：
    #   否则「只改了 run_shift.py 却忘了重建 exe」这条最常见的漏网场景，
    #   本守卫会**看不见**（它只比 run_core 的顶层 def/class 名 ⇒ 那边没变就绿）。
    ("monitor_tool.core.run_shift", "src/monitor_tool/core/run_shift.py"),
    ("monitor_tool.core.run_result", "src/monitor_tool/core/run_result.py"),
    ("monitor_tool.core.template_vba", "src/monitor_tool/core/template_vba.py"),
    # 【2026-10-24 · §100 行数债轮】JSA 补丁步骤机搬到新模块 ⇒ 一并登记
    # （否则「只改了 template_steps.py 却忘了重建 exe」本守卫看不见）。
    ("monitor_tool.core.template_steps", "src/monitor_tool/core/template_steps.py"),
    # 【2026-10-30 · §144 行数债轮 · W2-3】步骤机再按职责拆成「门面 + 6 个子模块」
    # ⇒ 六个子模块**全部**登记。为什么不能只留门面：本守卫比的是「源码顶层
    # def/class 是否都在包内」，门面里现在**一个 def 都没有**（只剩 import +
    # 编排表）⇒ 只登记门面等于给「改了子模块却忘了重建 exe」开后门（恒绿）。
    ("monitor_tool.core.template_js_text", "src/monitor_tool/core/template_js_text.py"),
    ("monitor_tool.core.template_steps_prefill",
     "src/monitor_tool/core/template_steps_prefill.py"),
    ("monitor_tool.core.template_steps_detect",
     "src/monitor_tool/core/template_steps_detect.py"),
    ("monitor_tool.core.template_steps_writeback",
     "src/monitor_tool/core/template_steps_writeback.py"),
    ("monitor_tool.core.template_steps_vectorize",
     "src/monitor_tool/core/template_steps_vectorize.py"),
    ("monitor_tool.core.template_steps_extras",
     "src/monitor_tool/core/template_steps_extras.py"),
    # 【2026-10-24 · §101 行数债轮】单趟执行链搬到新模块 ⇒ 一并登记
    # （否则「只改了 run_single.py 却忘了重建 exe」本守卫看不见）。
    ("monitor_tool.core.run_single", "src/monitor_tool/core/run_single.py"),
    # 【2026-10-24 · §102 行数债轮】逐轮执行链搬到新模块 ⇒ 一并登记
    # （否则「只改了 run_rounds.py 却忘了重建 exe」本守卫看不见）。
    ("monitor_tool.core.run_rounds", "src/monitor_tool/core/run_rounds.py"),
    # 【2026-10-24 · §103 行数债轮】会话生命周期搬到新模块 ⇒ 一并登记
    # （否则「只改了 run_session.py 却忘了重建 exe」本守卫看不见）。
    ("monitor_tool.core.run_session", "src/monitor_tool/core/run_session.py"),
    # 【2026-10-25 · §115 轮 · A3 结构拆分】双块表块头行语义下沉到新模块
    # ⇒ 一并登记（否则「只改了 block_header.py 却忘了重建 exe」本守卫看不见）。
    ("monitor_tool.core.block_header", "src/monitor_tool/core/block_header.py"),
)

# (模块, 符号, 说明)
EXPECTED_SYMBOLS = [
    ("monitor_tool.core.template_recog", b"recognition_warnings", "歧义告警"),
    ("monitor_tool.core.template_recog", b"detect_config_sheet_candidates", "配置表候选"),
    ("monitor_tool.core.sheet_sync", b"_count_enabled_switches", "开关启用数统计(0831新增)"),
    ("monitor_tool.core.sheet_sync", b"_iter_switch_rows", "开关区块共用扫描器(0831新增)"),
    ("monitor_tool.core.sheet_sync", b"run_macro_robust", "宏稳健执行"),
    # 2026-10-05 审查（M3）补：后端 engine 自 2026-10-04 起 `from monitor_tool.core
    # import run_params`，使 src 成为后端的**运行期真实依赖**（参数归一单一权威源）。
    # spec 的 hiddenimports 已显式登记，这里补符号校验形成双向保险 ——
    # 否则将来误删该 hiddenimports，exe 运行期 ImportError 而 PYZ 门禁仍全绿。
    ("monitor_tool.core.run_params", b"coerce_sleep_scale", "运行参数归一(单一权威源)"),
    ("monitor_tool.core.run_core", b"normalize_pdf_mode", "PDF 模式归一化"),
    ("monitor_tool.core.run_core", b"XL_CALC_AUTOMATIC", "自动计算常量(0831安全闸门)"),
    # 【2026-10-24 · §101 行数债轮】单趟执行链搬到 run_single.py ⇒ 符号断言跟着搬
    # （断言的仍是「exe 里带着这个函数」，不是「它在哪个模块」）。
    ("monitor_tool.core.run_single", b"_recalc_daily", "重算分派(含非自动升级闸门)"),
    ("monitor_tool.core.run_single", b"_run_single", "单趟执行链(开簿→宏→抽样→天气→日报表→PDF)"),
    # 【2026-10-24 · §102 行数债轮】逐轮执行链搬到 run_rounds.py ⇒ 符号断言跟着搬
    ("monitor_tool.core.run_rounds", b"_run_rounds", "逐轮执行链(每轮追加→刷新→导出)"),
    ("monitor_tool.core.run_rounds", b"_round_append", "逐轮追加(宏)"),
    ("monitor_tool.core.macro_patch", b"MACRO_PATCH_MARKERS", "宏补丁校验清单(引用)"),
    ("monitor_tool.core.common", b"MACRO_PATCH_MARKERS", "宏补丁校验清单(权威源)"),
    # 2026-09-02 补：P0-3「一键补丁模板」入口，app_window 内为函数内懒加载。
    # 此前该模块既不在旧的手写清单里，也没有符号断言，属门禁盲区。
    ("monitor_tool.core.template_patch", b"patch_template", "一键补丁模板入口(P0-3)"),
    # 【2026-10-24 · §100 行数债轮】补丁步骤机已搬到 template_steps.py ⇒
    # 符号断言跟着搬（断言的仍是「exe 里带着这一步」，不是「它在哪个模块」）。
    ("monitor_tool.core.template_steps", b"_step_01_m1", "JSA补丁步骤机(步骤1/28)"),
    ("monitor_tool.core.template_steps", b"_PATCH_STEPS", "JSA补丁步骤机顺序表(顺序不可漂移)"),
    # 【2026-10-30 · §144 · W2-3】拆分后每个子模块各挑一个代表符号：门面里的
    # `_step_01_m1` 只是 import 进来的名字（IMPORT_FROM 的 co_names 也含它），
    # 但「子模块本体真进了包」要靠模块内**定义**的符号证明 ⇒ 逐模块各一。
    ("monitor_tool.core.template_js_text", b"dedup_top_functions", "JSA文本层:去重顶层函数"),
    ("monitor_tool.core.template_steps_prefill", b"_step_02_prefill", "JSA步骤2:预填"),
    ("monitor_tool.core.template_steps_detect", b"_step_18_recog", "JSA步骤18:识别"),
    ("monitor_tool.core.template_steps_writeback", b"_step_19_sanitize", "JSA步骤19:净化(写回前最后一步)"),
    ("monitor_tool.core.template_steps_vectorize", b"_step_25_fixrate_vectorize", "JSA步骤25:速率整块写"),
    ("monitor_tool.core.template_steps_extras", b"_step_27_weather_refresh", "JSA步骤27:天气刷新入口"),
    ("monitor_tool.app_helpers", b"_cat_description", "工作表卡片说明文案(拆分出的无状态辅助)"),
    # 2026-09-02 新增：K8 弹窗消纳留痕（消纳保不挂死 + 留痕消除「假成功」）。
    ("monitor_tool.wps.wps_window", b"take_alert_log", "弹窗留痕读取端(K8)"),
    ("monitor_tool.wps.wps_window", b"ERROR_DIALOG_KEYWORDS", "错误弹窗关键字(K8)"),
    # 2026-09-02 新增：K10 PID 归属校验（防止 Excel/LibreOffice 被误纳进看门狗）。
    ("monitor_tool.wps.wps_window", b"_is_wps_pid", "PID归属校验(K10)"),
    ("monitor_tool.wps.wps_window", b"WPS_IMAGE_NAMES", "WPS二进制白名单(K10)"),
    # 2026-09-02 新增：K11 主窗口类识别（真机实测：WPS 文档嵌入统一外壳，
    # 窗口标题不含文件名，看门狗须按窗口类区分主窗口与弹窗）。
    ("monitor_tool.wps.wps_window", b"WPS_MAIN_WINDOW_CLASSES", "主窗口类识别(K11)"),
    # 2026-09-02 新增：K12 运行前宏存在性硬校验（Excel 另存会静默剥离
    # xl/JDEData.bin，无此闸门用户只会看到一个无关的报错）。
    ("monitor_tool.core.template_recog", b"check_macro_lost", "宏丢失硬校验(K12)"),
    ("monitor_tool.core.template_recog", b"MACRO_LOST_HINT", "宏丢失归因文案(K12)"),
    # 2026-09-02 新增：方案 C —— run_core 的 16 个参数收敛为 RunConfig dataclass。
    ("monitor_tool.core.run_core", b"RunConfig", "运行参数对象(方案C)"),
    # 2026-09-02 新增：阶段 3 —— 逐轮分支提升为模块级 _run_rounds（与 _run_single
    # 对称）。打包若漏收该函数，K≥2 会在调用点直接 NameError，故纳入门禁。
    ("monitor_tool.core.run_core", b"_run_rounds", "逐轮分支(阶段3)"),
    ("monitor_tool.core.run_core", b"APPEND_NEXT_MACRO", "逐轮续列宏名(阶段3)"),
    # 2026-09-17 补（TODO #63）：v2 外观体系的新增符号此前只有**一次性探针**测过，
    # 而一次性探针不是闸门 —— 改外观相关代码时容易被"本地能跑"蒙过去。
    # 主题令牌是**动态对象**（_Color 在取值时才解析配色），打包若漏收 PALETTES/_Color，
    # 表现是"界面还是老样子/直接崩"，且本地源码跑完全正常 → 必须进闸门。
    ("monitor_tool.ui.theme", b"PALETTES", "亮/暗双调色板(v2)"),
    ("monitor_tool.ui.theme", b"_Color", "动态颜色令牌类(v2)"),
    ("monitor_tool.ui.theme", b"resolve", "模式解析(v2)"),
    ("monitor_tool.ui.theme", b"system_mode", "读系统主题(v2)"),
    ("monitor_tool.ui.theme", b"set_mode", "设置主题(v2)"),
    ("monitor_tool.ui.theme", b"next_mode", "主题循环切换(v2)"),
    ("monitor_tool.ui.theme", b"mode_label", "外观按钮文案(v2)"),
    ("monitor_tool.ui.theme", b"palette", "取整套配色(v2)"),
    ("monitor_tool.app_window", b"_on_theme_cycle", "外观切换入口(v2)"),
    ("monitor_tool.app_window", b"_rebuild_ui", "重建界面换肤(v2)"),
    ("monitor_tool.app_window", b"_poll_system_theme", "跟随系统轮询(v2)"),
    ("monitor_tool.app_window", b"_cancel_theme_poll", "轮询取消(防销毁后回调)"),
    ("monitor_tool.app_helpers", b"_apply_style", "ttk 五态样式应用(v2)"),
    # 【2026-11-09 · §293】宏后天气整段下沉到独立模块 + 取数决策表。
    # 为什么必须进闸门：这段逻辑原先写在 `run_single` 里，打包时是"顺带"被收进去的；
    # 搬到新模块后若 PyInstaller 漏收，表现是**宏后那趟天气收尾整段不执行**
    # —— 不报错、不崩、只是天气不再被对齐/接管/复核（本地源码跑完全正常）。
    # 决策表那个符号是本轮"省一次取数"的唯一判定源，函数体改写不会被符号检查抓到
    # （单向增量检查的已知边界，见 `_verify_big_module_budget` 同族说明）。
    ("monitor_tool.core.weather_post", b"weather_refresh_decision", "天气取数决策表(§293)"),
    ("monitor_tool.core.weather_post", b"run_post_macro_weather", "宏后天气整段(§293)"),
    ("monitor_tool.core.weather_cache", b"prune_failed_weather_cache", "天气失败缓存清理(A-28剩余边界)"),
]


def main():
    # 【2026-10-06 · J4】改为「有 dist 就跑、无 dist 显式 warning 跳过」。
    #
    # 为什么要改：CI 从不构建 dist，故此前本脚本只能靠 `--with-pack` 手动跑 ——
    # 于是"PACK×1"这一项在自动化流程里**从未执行**，门禁形同虚设。而
    # `run_all_tests.py` 的 PACK 轮次正是靠本脚本的退出码决定成败，若这里
    # 在无 dist 时"悄悄返回 0"，CI 会因为"没产物所以检查通过"而全绿 ——
    # 那正是 K8 禁止的假成功。
    #
    # 口径：dist 存在 → 正常跑、判红判绿都真实；dist 不存在 → 打印显式
    # SKIP（含原因与"本次未做任何产物校验"字样）并返回 **2**（非 0），
    # 调用方必须显式处理，不会被读成"校验通过"。
    if not os.path.exists(EXE):
        print("===== verify_exe_pyz（打包产物 PYZ 校验）=====")
        print("  SKIP  未找到 exe：%s" % EXE)
        print("        本次**未做任何产物校验**（PYZ 模块 / 懒加载包 / 符号 全部未验）。")
        print("        原因：dist/ 不入仓，CI 干净 clone 下本就没有产物。")
        print("        要真正执行本门禁，请在已构建的机器上运行：")
        print("            <构建解释器> -m PyInstaller --clean --noconfirm "
              "packaging/监测报表平台_WebView.spec")
        print("            PYTHONPATH= py -3 tests/verify_exe_pyz.py")
        print("        绝不可把本 SKIP 读成 PASS。")
        return 2
    print("===== verify_exe_pyz（打包产物 PYZ 校验）=====")
    print("exe: %s (%.1f MB)" % (EXE, os.path.getsize(EXE) / 1024.0 / 1024.0))

    try:
        from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    except Exception as e:
        print("  SKIP  无 PyInstaller 库（%s）—— 产物校验需要它，无法执行。" % e)
        return 2

    # 0) 先自检枚举结果，防止"空清单 → 全 PASS"的假绿
    if len(EXPECTED_MODULES) < MIN_EXPECTED_MODULES:
        bad("monitor_tool 模块枚举有效",
            "仅枚举到 %d 个模块，低于下限 %d（枚举逻辑损坏或目录已搬移）"
            % (len(EXPECTED_MODULES), MIN_EXPECTED_MODULES))
        _p, _f, _s = _lib.counts()
        print("----- 结果：%d PASS / %d FAIL -----" % (_p, _f))
        return 1
    ok("monitor_tool 模块枚举有效（源码侧 %d 个模块）" % len(EXPECTED_MODULES))

    # 0b) 反向校验 .spec：所有 monitor_tool.* 模块都必须在 hiddenimports 显式声明。
    # 这是比"PYZ 里有没有"更上游的防御——本项目多次踩过"函数内懒加载 → 静态分析漏跟
    # → 打包后 ModuleNotFoundError"，故约定子模块一律显式声明。
    try:
        # 两个 spec 都要查，且**交付 spec 缺失即判红**（它是唯一发货的那份）
        for label, spec in (("交付(WebView)", SPEC_DELIVERED), ("兜底(Tkinter)", SPEC_FALLBACK)):
            if not os.path.isfile(spec):
                if label.startswith("交付"):
                    bad("读取交付 spec %s" % os.path.basename(spec), "文件不存在")
                else:
                    ok("兜底 spec 不存在，跳过（%s）" % os.path.basename(spec))
                continue
            with open(spec, encoding="utf-8") as fh:
                spec_src = fh.read()
            declared = set(re.findall(r"'(monitor_tool(?:\.[\w]+)*)'", spec_src))
            # 【2026-10-17】项目模块已改为 spec 构建期**从源码树派生**，spec 里不再有
            # 项目模块字面量 → 正则抽不到。这里与 spec 共用同一派生入口补齐 declared，
            # 判据本身（"每个源码模块都要被登记"）不变，只是登记来源换了。
            if "derive_project_modules" in spec_src:
                if os.path.join(ROOT, "packaging") not in sys.path:
                    sys.path.insert(0, os.path.join(ROOT, "packaging"))

                import spec_modules  # noqa: PLC0415
                declared |= set(spec_modules.derive_project_modules(
                    ROOT, include_app=label.startswith("交付")))
            undeclared = [m for m in EXPECTED_MODULES if m not in declared]
            if undeclared:
                bad("%s spec hiddenimports 覆盖全部 monitor_tool 模块" % label,
                    "未声明：%s" % undeclared)
            else:
                ok("%s spec 覆盖全部 %d 个 monitor_tool 模块"
                   % (label, len(EXPECTED_MODULES)))

            # app 包只在交付（WebView）spec 里，兜底 Tkinter 版不含 Web 后端
            if label.startswith("交付"):
                dapp = set(re.findall(r"'(app(?:\.[\w]+)*)'", spec_src))
                if "derive_project_modules" in spec_src:
                    dapp |= set(spec_modules.derive_project_modules(ROOT, include_app=True))
                und = [m for m in EXPECTED_APP_MODULES if m not in dapp]
                if und:
                    bad("交付 spec hiddenimports 覆盖全部 app 模块", "未声明：%s" % und)
                else:
                    ok("交付 spec 覆盖全部 %d 个 app 模块" % len(EXPECTED_APP_MODULES))
    except OSError as e:
        bad("读取 .spec 文件", "%s: %s" % (type(e).__name__, e))

    arc = CArchiveReader(EXE)
    names = set(arc.toc)

    # ---- §2e 模块级常量「值」校验（2026-10-18 新增）----
    # 为什么必须有：§2d 是**单方向增量**判据（`_want - _got`，只看"源里有、包里没有"），
    # 对以下三类变更**一律失明**：
    #   · 常量翻转（`T1_MACRO_MANUAL_ENABLED = True → False`）——模块级 Assign 不进 _want；
    #   · 修改函数体（符号名没变）；
    #   · **删除**顶层符号（源里没有了 ⇒ 差集为空 ⇒ 仍绿）。
    # 而本轮交付恰好只翻转一个常量 ⇒「重建 + 53 PASS」**不能**证明包内行为是新的
    # （Cody / Tessa 2026-10-18 独立指出）。这里补一道**值级**判据：
    # 从 PYZ 取模块 code object，用 dis 找 `STORE_NAME <常量>` 前一条 LOAD_CONST，与源码
    # AST 里同名顶层赋值的字面量**双向比对**（源==期望 且 包==期望）。
    _CONST_CHECKS = [("monitor_tool.core.run_core", "T1_MACRO_MANUAL_ENABLED", True)]
    try:
        import ast as _ast
        import dis as _dis
        import tempfile as _tempfile

        _src = os.path.join(ROOT, "src", "monitor_tool", "core", "run_core.py")
        _tree = _ast.parse(open(_src, encoding="utf-8").read())
        _src_vals = {}
        for _node in _tree.body:
            if isinstance(_node, _ast.Assign):
                for _t in _node.targets:
                    if isinstance(_t, _ast.Name) and isinstance(_node.value, _ast.Constant):
                        _src_vals[_t.id] = _node.value.value

        _pyz_tmp = os.path.join(_tempfile.mkdtemp(prefix="_pyzv_"), "PYZ.pyz")
        with Path(_pyz_tmp).open("wb") as _f:
            _f.write(arc.extract("PYZ.pyz"))
        _pyz = ZlibArchiveReader(_pyz_tmp)

        for _mod, _name, _expect in _CONST_CHECKS:
            _ins = list(_dis.get_instructions(_pyz.extract(_mod)))
            _idx = next((i for i, x in enumerate(_ins)
                         if x.opname == "STORE_NAME" and x.argval == _name), None)
            if _idx is None or _idx == 0 or _ins[_idx - 1].opname != "LOAD_CONST":
                bad("包内常量 %s.%s 可解析" % (_mod, _name),
                    "未找到模块级赋值或不是字面量常量 ⇒ 判据本身失效（不得当作通过）")
                continue
            _pkg_val = _ins[_idx - 1].argval
            _src_val = _src_vals.get(_name, "<未在源码中找到>")
            if _src_val != _expect:
                bad("源码常量 %s == %r" % (_name, _expect), "实际为 %r" % (_src_val,))
            elif _pkg_val != _expect:
                bad("包内常量 %s == %r" % (_name, _expect),
                    "实际为 %r ⇒ exe 不是由当前源码构建（§2d 看不见这类差异）" % (_pkg_val,))
            else:
                ok("包内常量 %s == %r（值级，§2d 盲区补偿）" % (_name, _expect))
    except Exception as _e:  # noqa: BLE001 - 判据失效必须响亮，不得静默跳过
        bad("§2e 常量值校验可执行", "%s: %s" % (type(_e).__name__, _e))

    # 1) 入口脚本
    # 【2026-09-17 A2 换壳】原判据写死了历史入口名（"自动添加监测数据_GUI" 或 *.app），
    # 而交付入口已由 src/app.py 改为 web/desktop_shell.py —— 写死即误报。
    # 现按**当前交付 spec 声明的入口**判定，并先做一道同源校验：
    # spec 里必须真的出现这个入口名，否则两边漂移后本断言会静默失效。
    _ENTRY_STEM = "desktop_shell"
    _ENTRY_SPEC = os.path.join(ROOT, "packaging", "监测报表平台_WebView.spec")
    try:
        _spec_src = open(_ENTRY_SPEC, encoding="utf-8").read()
        if _ENTRY_STEM in _spec_src:
            ok("交付 spec 声明入口 %s（%s）" % (_ENTRY_STEM, os.path.basename(_ENTRY_SPEC)))
        else:
            bad("交付 spec 声明入口 %s" % _ENTRY_STEM,
                "%s 内未出现该入口名，断言与实现已漂移" % os.path.basename(_ENTRY_SPEC))
    except OSError as e:
        bad("读取交付 spec", "%s: %s" % (type(e).__name__, e))

    entry = [n for n in names
             if n == _ENTRY_STEM or n.endswith("/" + _ENTRY_STEM)
             or n == _ENTRY_STEM + ".py"]
    if entry:
        ok("入口脚本在 CArchive 内：%s" % entry)
    else:
        bad("入口脚本在 CArchive 内", "未找到 %s（CArchive 头几个条目：%r）"
            % (_ENTRY_STEM, sorted(names)[:6]))

    # 2) PYZ 模块完整性
    pyz_bytes = arc.extract("PYZ.pyz")          # 返回字节流，不是路径
    pyz_path = os.path.join(HERE, "_verify_PYZ.pyz")
    with Path(pyz_path).open("wb") as fh:
        fh.write(pyz_bytes)
    try:
        z = ZlibArchiveReader(pyz_path)
        toc = set(z.toc)
        missing = [m for m in EXPECTED_MODULES if m not in toc]
        if missing:
            bad("monitor_tool 全部 %d 个模块均在 PYZ" % len(EXPECTED_MODULES),
                "缺失 %s" % missing)
        else:
            ok("monitor_tool 全部 %d 个模块均在 PYZ" % len(EXPECTED_MODULES))

        # 2b) 懒加载依赖是否真的进了包（已发生过的打包故障模式）
        for pkg, min_n, desc in EXPECTED_LAZY_PACKAGES:
            hits = [t for t in toc if t == pkg or t.startswith(pkg + ".")]
            if len(hits) >= min_n:
                ok("懒加载包已打包：%s（%d 个模块，%s）" % (pkg, len(hits), desc))
            else:
                bad("懒加载包已打包：%s（%s）" % (pkg, desc),
                    "仅 %d 个模块，期望 >= %d" % (len(hits), min_n))

        # 2c) 不应出现的重型依赖
        intruders = [p for p in UNEXPECTED_PACKAGES
                     if any(t == p or t.startswith(p + ".") for t in toc)]
        if intruders:
            bad("无多余重型依赖", "意外打包了 %s" % intruders)
        else:
            ok("无多余重型依赖（%s 均未进入）" % "/".join(UNEXPECTED_PACKAGES))

        # 2d) 交付物**新鲜度**：源码顶层 def/class 必须都在包内（判"改了没重建"）
        import ast as _ast
        for _mod, _rel in FRESHNESS_MODULES:
            _src = os.path.join(ROOT, _rel)
            if _mod not in toc or not os.path.isfile(_src):
                bad("新鲜度 %s" % _mod, "模块不在 PYZ 或源码缺失：%s" % _rel)
                continue
            try:
                _tree = _ast.parse(open(_src, encoding="utf-8").read())
                _want = {n.name for n in _tree.body
                         if isinstance(n, (_ast.FunctionDef, _ast.ClassDef))}
                _co = z.extract(_mod)
                _got = {c.co_name for c in _co.co_consts if hasattr(c, "co_name")}
                _miss = sorted(_want - _got)
                if _miss:
                    bad("exe 含 %s 的全部顶层定义" % _mod,
                        "包内缺少 %s —— 改了源码但没重建 exe" % _miss[:5])
                else:
                    ok("exe 含 %s 的全部顶层定义（%d 个）" % (_mod, len(_want)))
            except Exception as _e:            # noqa: BLE001 - 任一异常都要可见
                bad("新鲜度 %s" % _mod, "%s: %s" % (type(_e).__name__, _e))

        # 3) 符号检查
        cache = {}
        for mod, sym, desc in EXPECTED_SYMBOLS:
            if mod not in toc:
                bad("符号 %s（%s）" % (sym.decode(), desc), "模块 %s 不在 PYZ" % mod)
                continue
            if mod not in cache:
                try:
                    code = z.extract(mod)        # 返回 code 对象，不是字节
                    cache[mod] = marshal.dumps(code)
                except Exception as e:
                    cache[mod] = b""
                    bad("解出模块 %s" % mod, "%s: %s" % (type(e).__name__, e))
                    continue
            if sym in cache[mod]:
                ok("符号存在：%s（%s）" % (sym.decode(), desc))
            else:
                bad("符号存在：%s（%s）" % (sym.decode(), desc), "%s 中未检索到" % mod)
    finally:
        try:
            os.remove(pyz_path)
        except OSError:
            pass

    passed, failed, _skipped = _lib.counts()
    print("----- 结果：%d PASS / %d FAIL -----" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
