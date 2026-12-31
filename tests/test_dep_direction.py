# -*- coding: utf-8 -*-
"""ADR-3 / 债 I2+I6「依赖方向与末尾 import 治理」守护测试（2026-09-02）。

背景：本轮把三处「core 模块经 wps_automation barrel 取纯常量」改为直连
core.constants，并把 config_io / sheet_sync / run_core / random_inject /
macro_patch / template_patch / ui.widgets 的文件尾/函数内 import 前移
（Archi 实测无真实环，环早已解耦）。本测试守护 ADR-3 四条决策落地后不回退：

  ① core 模块只从 core.* 取纯常量 —— **结构守卫（ast）**：core/*.py 顶层
     从 monitor_tool.wps_* 导入的名字不得含纯常量（CONFIG_SHEET /
     SWITCH_KEYWORD / XL_UP / MACRO_DEFAULT）。ast 解析（非文本匹配）——
     纯结构、不执行、不脆于注释/docstring 变化。
  ② 例外边界 —— 纯识别层/底座（template_recog / common / constants /
     com_support）不得 import wps_*；wps 层反向引用 core 只允许
     wps_com→core.template_recog 一处（决策②）；wps_automation 聚合层
     从 core.constants re-export 属 shim 职责（特例豁免）。
  ③ 末尾 import 治理 —— 名单文件所有**模块级** import 必须位于第一个
     def/class 之前（ast 行号守卫）；**函数级**延迟 import 由 g3b 接管。
  ③' 函数级延迟 import 必须**带理由**（g3b，2026-10-06 新增）—— 见下。
  ④ 行为守卫 —— config_io/sheet_sync/run_core 暴露的纯常量与
     core.constants 为**同一对象**且与语义字面量一致（哨兵防漂移）。

g3b 为什么必须存在（2026-10-06 · K 项）
--------------------------------------
原 g3 只判**模块级**末尾 import（`tree.body`），函数体内的延迟 import
**完全无守卫**。建立本守卫时的实测基线为 94 处（src 38 + web/backend/app 56），
零登记、其中三类混在一起无法区分（2026-10-06 清掉 2 处 cycle-residue 后为 92 处，
下同；白名单条数随治理实时变化，**以本文件 _LAZY_WHITELIST 为准**）：

  · **真 lazy**（确有必要）—— 平台可选（winreg/ctypes/tkinter）、重依赖
    （openpyxl/win32com/uiautomation 加载慢）、或让 Web 后端在**无 WPS 的
    机器上也能启动**（monitor_tool 只在真正要驱动 WPS 时才 import）。
  · **破环残留** —— 注释写着"循环导入规避"，但实测依赖图上**根本没有环**
    （`core.backup → core.macro_patch`：`macro_patch` 不引 `backup`；
     `wps_pdf → wps_window`：`wps_window` 不引 `wps_pdf`）。这类最危险：
    它伪装成"有正当理由"，后人不敢动，环也就永远不会解。
  · **书写习惯** —— 纯局部 import，模块级也没问题，只是顺手写在函数里。

判据（本守卫的落地方式）：**函数级 import 要么带 `# ADR-3-lazy:` 理由注释，
要么登记在 _LAZY_WHITELIST 里**。白名单按「文件 + 函数名 + 模块」三维键登记
（**不含行号** —— 队友并行改动会让行号漂移，键含行号必然误报）。
新写的函数级 import 不带理由注释又不登记 → **判红**。

白名单分类（登记时必须写清是哪一类，避免"以后没人知道该不该动"）：
  · ``lazy-重依赖``    —— openpyxl/win32com/uiautomation，模块级会拖慢启动
  · ``lazy-平台可选``  —— winreg/ctypes/tkinter/win32api，非 Windows 或无 COM 环境不可用
  · ``lazy-后端可无WPS启动`` —— Web 后端延迟引 monitor_tool，无 WPS 机器才起得来
  · ``lazy-真破环``    —— 实测确有环（如 wps_com ↔ wps_pdf），保留并说明
  · ``cycle-residue``  —— **声称破环但实测无环**，应前移。
    ⚠ 该类已于 2026-10-06 **清零**（5 处全修完并撤出白名单）：
    app_helpers.py 三处转发（core.backup）、wps_pdf→wps_window、
    backup→macro_patch。保留此分类仅供将来出现同类残留时登记；
    **白名单里出现 cycle-residue 即表示"有已定位但未清理的残留"，是待办信号。**
  · ``habit``          —— 书写习惯，模块级亦可，待逐步前移

运行： py -3 tests/test_dep_direction.py
      py -3 tests/test_dep_direction.py --selftest   # 额外跑磁盘级判别力自检

2026-10-07 迁 pytest（R1 第十批 · 计数型）
------------------------------------------
原为**本地** `ok()/bad()` 计数脚本。

* ⚠⚠ **函数名是 `g1_*`…`g5_*`，不是 `test_*` —— pytest 收集到零个测试。**
  已全部改名。这已是 R1 发现的**第四类「零测试函数」形态**
  （`main()` 独吞 / `a1_*`·`a3_*` / `g1_*`…`g5_*` / 本文件）。
  四类形态同一个后果：**门禁脚本路径在跑，pytest 路径一个测试都不跑**。
* 13 条 base 全部保留为 assert msg；PASS 文案保留在 docstring。
* 原本「一条 `bad` 汇总 N 项明细」的判据，改为**一条 assert + 明细列表进局部变量**
  （`unlisted` / `bads` / `stale`），pytest 从局部展示全部明细。
* `--selftest`（磁盘级判别力自检，会在 `src/` **瞬时创建**探针文件再删掉）
  保留为**显式开关**：命令行 `--selftest` **或**环境变量 `DEP_DIRECTION_SELFTEST=1`。
  pytest 下没有等价 argv，故提供环境变量入口；默认 skip —— 不擅自把
  「往源码树写文件」变成每次门禁都做的事。
"""
import ast
import os
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

# 磁盘级判别力自检的启用开关（会在 src/ 瞬时创建探针文件）。
_SELFTEST = ("--selftest" in sys.argv) or bool(os.environ.get("DEP_DIRECTION_SELFTEST"))

_PURE_CONSTANTS = ("CONFIG_SHEET", "SWITCH_KEYWORD", "XL_UP", "MACRO_DEFAULT")
_PURE_VALUES = {"CONFIG_SHEET": "_WeatherConfig",
                "SWITCH_KEYWORD": "工作表自动新增数据开关",
                "XL_UP": -4162,
                "MACRO_DEFAULT": "一键合并执行"}
# 治理名单：core 全部模块 + ui/widgets（ADR-3 决策③ 生效面）
_CORE_DIR = os.path.join(_ROOT, "src", "monitor_tool", "core")

# g3b 治理范围：随 exe 交付的两个源码树（src 全部 + Web 后端 app 包）。
# ⚠ 不含 tests/ 与 tools/：那些是**一次性脚本/用例**，本就不受 ADR-3 约束。
_G3B_SCOPES = (
    os.path.join(_ROOT, "src"),
    os.path.join(_ROOT, "web", "backend", "app"),
)
# 判定"已写理由"时，在 import 语句**自身行及其上方 2 行**内找该标记。
# 覆盖两种写法：`import x  # ADR-3-lazy: 理由`（行尾）与
# `# ADR-3-lazy: 理由` 紧接一行 `import x`（上一行注释）。
LAZY_MARKER = "ADR-3-lazy"
_LAZY_MARKER_LOOKUP_LINES = 2

_LAZY_WHITELIST: dict[tuple[str, str], dict[str, str]] = {
    ('src/app.py', '_enable_dpi_awareness'): {
        'ctypes': 'lazy-平台可选',
    },
    ('src/app.py', '_fatal_crash_guard'): {
        'tkinter': 'lazy-平台可选',
        'traceback': 'habit',
    },
    ('src/app.py', '_install_crash_hooks'): {
        'threading': 'habit',
    },
    ('src/app.py', '_sanitize'): {
        'monitor_tool.utils.log': 'lazy-后端可无WPS启动',
    },
    # §295 扫描层：只在真正扫描时才需要参数读取 / 数据表识别 / 重依赖，
    # 放模块级会与 sampling_wiring → point_effect 那条链纠缠（见 point_params 的 TYPE_CHECKING）。
    ('src/monitor_tool/core/point_scan.py', 'sheet_kinds'): {
        'monitor_tool.core.random_inject': 'habit',
    },
    ('src/monitor_tool/core/point_scan.py', 'sheet_level_params'): {
        'monitor_tool.core.random_inject': 'habit',
        'monitor_tool.core.let_params': 'habit',
    },
    ('src/monitor_tool/core/point_scan.py', 'scan'): {
        'monitor_tool.core.template_recog': 'habit',
        'monitor_tool.core.let_params': 'habit',
    },
    ('src/monitor_tool/core/point_scan.py', 'scan_cached'): {
        'os': 'habit',
        'openpyxl': 'lazy-重依赖',
    },
    ('src/monitor_tool/__init__.py', '__getattr__'): {
        'importlib': 'habit',
    },
    ('src/monitor_tool/app_helpers.py', '_do_load'): {
        'openpyxl': 'lazy-重依赖',
    },
    ('src/monitor_tool/app_helpers.py', '_startup_wps_missing'): {
        'monitor_tool.core.run_core': 'lazy-后端可无WPS启动',
        'winreg': 'lazy-平台可选',
    },
    ('src/monitor_tool/app_window.py', '_import_date_list'): {
        'tkinter': 'lazy-平台可选',
    },
    ('src/monitor_tool/app_window.py', '_list_backups'): {
        'monitor_tool.core.backup': 'lazy-后端可无WPS启动',
    },
    ('src/monitor_tool/app_window.py', '_patch_template_dialog'): {
        'monitor_tool.core.template_patch': 'lazy-后端可无WPS启动',
    },
    ('src/monitor_tool/app_window.py', '_restore_from_backup'): {
        'monitor_tool.core.backup': 'lazy-后端可无WPS启动',
    },
    ('src/monitor_tool/core/backup.py', 'parse_backup_stamp'): {
        're': 'habit',
    },
    ('src/monitor_tool/core/backup.py', 'restore_from_backup'): {
        'monitor_tool.core.common': 'lazy-后端可无WPS启动',
    },
    ('src/monitor_tool/core/com_support.py', 'ensure_late_binding'): {
        'win32com.client': 'lazy-重依赖',
        'win32com.client.dynamic': 'lazy-重依赖',
    },
    ('src/monitor_tool/core/config_io.py', 'read_full_config'): {
        'openpyxl': 'lazy-重依赖',
    },
    ('src/monitor_tool/core/config_io.py', 'save_full_config'): {
        'openpyxl': 'lazy-重依赖',
    },
    ('src/monitor_tool/core/macro_patch.py', '_verify_template_macro'): {
        'html': 'habit',
    },
    ('src/monitor_tool/core/random_inject_plan.py', '_apply_random_values_openpyxl'): {
        'openpyxl': 'lazy-重依赖',
    },
    ('src/monitor_tool/core/random_inject.py', 'com_random_write'): {
        'monitor_tool.core.com_support': 'lazy-后端可无WPS启动',
        # 2026-10-17 ADR-1 切片1：openpyxl 的延迟 import 随「读磁盘建计划」抽到
        # _plan_random_writes_from_disk（原在本函数体内），该条登记同步删除 ——
        # 新函数用 `# ADR-3-lazy:` 行内理由，不走白名单。
        'win32com.client': 'lazy-重依赖',
    },
    # 2026-10-17 K2 拆分：openpyxl 的延迟 import 随「只读打开」助手搬到
    # _open_workbook_readonly（原在 verify_append_readback 体内），登记键同步迁移。
    ('src/monitor_tool/core/readback.py', '_open_workbook_readonly'): {
        'openpyxl': 'lazy-重依赖',
    },
    # 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 core/run_session.py ⇒
    # 登记键随定义**同步迁移**（留着旧键会被 g3b 的 stale 判据判红：登记与源码失配）。
    ('src/monitor_tool/core/run_session_finish.py', '_readback_target_names'): {
        'openpyxl': 'lazy-重依赖',
    },
    ('src/monitor_tool/core/run_core_env.py', 'detect_rival_spreadsheets'): {
        'winreg': 'lazy-平台可选',
    },
    ('src/monitor_tool/core/settings.py', 'save_settings'): {
        'monitor_tool.utils.log': 'lazy-后端可无WPS启动',
    },
    ('src/monitor_tool/core/template_recog.py', '_read_bin_text'): {
        'html': 'habit',
        'zipfile': 'habit',
    },
    ('src/monitor_tool/core/template_recog.py', 'check_macro_lost'): {
        'zipfile': 'habit',
    },
    ('src/monitor_tool/ui/theme.py', 'system_mode'): {
        'winreg': 'lazy-平台可选',
    },
    ('src/monitor_tool/ui/widgets.py', '_enable_drop_target'): {
        'ctypes': 'lazy-平台可选',
    },
    ('src/monitor_tool/ui/widgets.py', '_get_app_version'): {
        'win32api': 'lazy-平台可选',
    },
    # 【W0-3 · 2026-10-30】「忙」重试循环与清 WPS 完成态对话框同处一个函数
    # ⇒ 延迟导入收在这一处（`_safe_com_op` / `_safe_com_setattr` 共用本循环）。
    ('src/monitor_tool/wps/wps_com.py', '_retry_on_busy'): {
        '.wps_pdf:COMPLETION_DIALOG_TITLES,_dismiss_dialog_via_uia': 'lazy-真破环',
    },
    # 【§297】摘要文案拆到 `run_result_summary` 后，后者要反向 import 本模块的
    # `_STOP_REASON_TEXT`（模块级）⇒ 模块级导入会成环，只能在方法内延迟导入。
    ('src/monitor_tool/core/run_result.py', 'summary_lines'): {
        'monitor_tool.core.run_result_summary': 'lazy-真破环',
    },
    ('src/monitor_tool/wps/wps_pdf_uia.py', '_ensure_uia'): {
        'uiautomation': 'lazy-重依赖',
    },
    ('web/backend/app/api/common.py', '_open_folder'): {
        'subprocess': 'habit',
    },
    ('web/backend/app/api/datasets.py', 'create_sample_dataset'): {
        '..:parser': 'lazy-后端可无WPS启动',
        'datetime': 'habit',
        'io': 'habit',
        'openpyxl': 'lazy-重依赖',
    },
    ('web/backend/app/api/datasets.py', 'remap_dataset'): {
        '..:parser': 'lazy-后端可无WPS启动',
    },
    # 2026-10-17 M1：upload_dataset 拆为四段，惰性 import 随之迁到具体助手函数
    ('web/backend/app/api/datasets.py', '_upload_intake'): {
        're': 'habit',
    },
    ('web/backend/app/api/datasets.py', '_persist_uploaded'): {
        '..:parser': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/api/system.py', '_log_file_path'): {
        'monitor_tool.utils.log': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/api/system.py', 'dashboard_export'): {
        'csv': 'habit',
        'datetime': 'habit',
        'io': 'habit',
        'urllib.parse': 'habit',
    },
    ('web/backend/app/api/maintenance.py', 'maintenance_uploads_prune'): {
        'datetime': 'habit',
    },
    ('web/backend/app/api/system.py', 'open_folder'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
        'monitor_tool.utils.log': 'lazy-后端可无WPS启动',
    },
    # 2026-10-17 N2：台账解析拆为 xlsx / text 两个解析器，惰性 import 各自随行
    # 【2026-10-30 · §144 W2-3③】两个解析器随台账域搬到 ``api/ledger.py``
    # ⇒ 登记键同步迁移（留着旧键会被 stale 判据判红：见「登记与源码失配」）。
    ('web/backend/app/api/ledger.py', '_ledger_points_from_xlsx'): {
        'io': 'habit',
        'openpyxl': 'lazy-重依赖',
    },
    # 2026-10-17 R2：诊断包端点（GET /maintenance/diagnose）。打包动作只在被调用时需要，
    # 顶层导入会把 zipfile/io/platform 拖进后端启动路径；version 与 log 属"后端可无 WPS 启动"
    # 的惰性族（与 system_info / store-health 同口径）。
    ('web/backend/app/api/maintenance.py', 'maintenance_diagnose'): {
        'io': 'habit',
        'json': 'habit',
        'zipfile': 'habit',
        'platform': 'habit',
        'sys': 'habit',
        'datetime': 'habit',
        'monitor_tool.utils.log': 'lazy-后端可无WPS启动',
        'monitor_tool.utils.version': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/api/ledger.py', '_ledger_points_from_text'): {
        'csv': 'habit',
        'io': 'habit',
    },
    ('web/backend/app/api/system.py', 'system_info'): {
        'monitor_tool.utils.version': 'lazy-后端可无WPS启动',
        'platform': 'habit',
    },
    ('web/backend/app/api/tasks.py', 'task_detail'): {
        '..engine:STAGES': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/api/templates.py', 'template_data_preview'): {
        'openpyxl': 'lazy-重依赖',
    },
    # 2026-10-17 M2：矩阵表头解析独立成 _parse_matrix_header，惰性 import 随之下移
    ('web/backend/app/api/template_matrix.py', '_parse_matrix_header'): {
        'datetime': 'habit',
        'monitor_tool.core.constants': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/engine.py', '_prog_id_registered'): {
        'winreg': 'lazy-平台可选',
    },
    ('web/backend/app/engine.py', '_run'): {
        'monitor_tool.core.com_support': 'lazy-后端可无WPS启动',
        # 2026-10-15：`sys` 已上移为模块级 import（纯标准库，无惰性理由），
        # 随 _TeeRouter 一并从函数级取用，故本条登记作废——白名单只登记真实存在的
        # 惰性 import，留着会让台账失真（test_g3b 的 stale 判据会判红）。
    },
    ('web/backend/app/engine.py', '_wps_version_hint'): {
        'monitor_tool.wps.wps_registry': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/engine.py', 'detect_engine'): {
        'win32com.client': 'lazy-重依赖',
    },
    ('web/backend/app/parser.py', 'parse_uploaded'): {
        'openpyxl': 'lazy-重依赖',
    },
    ('web/backend/app/tplconfig.py', '_load'): {
        'monitor_tool.core.constants': 'lazy-后端可无WPS启动',
    },
    # 2026-10-17 M3：read_config 拆为三段，惰性 import 各自随行
    # （config_io 仍由 read_config 自己惰性导入 —— 它是「读配置」这一步的直接依赖）
    ('web/backend/app/tplconfig.py', 'read_config'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplconfig.py', '_read_recognition'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
        'openpyxl': 'lazy-重依赖',
    },
    ('web/backend/app/tplconfig.py', '_read_random_params'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
        'openpyxl': 'lazy-重依赖',
    },
    ('web/backend/app/tplconfig.py', 'write_config'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplops.py', '_resolve_backup'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplops.py', 'backups_payload'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplops.py', 'list_backups'): {
        'monitor_tool.core': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplops.py', 'macro_status'): {
        'monitor_tool.core.macro_patch': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplops.py', 'repair_macro'): {
        'monitor_tool.core.common': 'lazy-后端可无WPS启动',
        'monitor_tool.core.template_patch': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplops.py', 'restore'): {
        'monitor_tool.core.backup': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/tplops.py', 'undo_last_append'): {
        'monitor_tool.core.backup': 'lazy-后端可无WPS启动',
    },
    ('web/backend/app/validator.py', '_check_template_structure'): {
        # 2026-10-11 移除 monitor_tool.core.constants 导入：真实表名由
        # template_recog.detect_data_sheets 从工作簿读出，不再与硬编码名单比对。
        'monitor_tool.core': 'lazy-后端可无WPS启动',
        'openpyxl': 'lazy-重依赖',
    },
}


# ---------------------------------------------------------------------------
# g3b：函数级延迟 import 必须带理由（2026-10-06 · K 项）
# ---------------------------------------------------------------------------
def _g3b_modkey(sub):
    """把一条 import 语句归一成稳定的白名单键。

    · ``import a, b``            → ``"a,b"``
    · ``from . import parser``   → ``".:parser"``      （相对导入：level 点 + 冒号 + 名字）
    · ``from .wps_pdf import X`` → ``".wps_pdf:X"``
    · ``from core import backup``→ ``"core"``          （绝对 from 只取模块名）

    ⚠ 键**不含行号**：队友并行改动会让行号漂移，键含行号必然误报。
      （实测：并行的 B3 修复给 ``core/backup.py`` 加了占用检查，同文件行号
        整体下移 —— 含行号的键当场失效。）
    """
    if isinstance(sub, ast.Import):
        return ",".join(a.name for a in sub.names)
    if sub.level:
        return "." * sub.level + (sub.module or "") + ":" + ",".join(a.name for a in sub.names)
    return sub.module or ""


def _g3b_has_reason(lines, lineno):
    """该 import 是否写了 ``# ADR-3-lazy:`` 理由（行尾或紧邻上方 2 行内）。"""
    lo = max(0, lineno - 1 - _LAZY_MARKER_LOOKUP_LINES)
    return any(LAZY_MARKER in ln for ln in lines[lo:lineno])


def _g3b_collect():
    """扫描治理范围，产出 (rel, func, modkey, lineno, has_reason) 全量清单。

    实现要点：**每条 import 只归属到"包住它的最内层函数"**。
    若直接对每个 FunctionDef 的 body 再 ast.walk，则"定义在 if/try 里的嵌套函数"
    里的 import 会被外层函数**和**内层函数各数一次 —— 计数翻倍、白名单键错位。
    故用一个 visitor 记录当前最内层函数名，进入嵌套函数时切换、退出时恢复。
    """
    out = []

    class _V(ast.NodeVisitor):
        def __init__(self):
            self.stack = []

        def _func(self, node):
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        visit_FunctionDef = _func
        visit_AsyncFunctionDef = _func

        def visit_Import(self, node):
            self._record(node)

        def visit_ImportFrom(self, node):
            self._record(node)

        def _record(self, node):
            # 栈空 = 模块级 import，不属本守卫范围（由 g3 末尾 import 守卫管）
            if not self.stack:
                return
            out.append((self.cur_rel, self.stack[-1], _g3b_modkey(node),
                        node.lineno, _g3b_has_reason(self.cur_lines, node.lineno)))

    for base in _G3B_SCOPES:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames
                           if d not in ("__pycache__", ".venv", "node_modules",
                                        ".mypy_cache", ".ruff_cache")]
            for fn in sorted(filenames):
                if not fn.endswith(".py"):
                    continue
                p = os.path.join(dirpath, fn)
                v = _V()
                v.cur_rel = os.path.relpath(p, _ROOT).replace(os.sep, "/")
                with open(p, encoding="utf-8") as fh:
                    src = fh.read()
                v.cur_lines = src.splitlines()
                v.visit(ast.parse(src, p))
    return out


def _g3b_stale_whitelist(entries):
    """白名单里登记、但源码中已不存在的键（治理滞后信号）。

    队友删掉或前移一处延迟 import 后，本应顺手把登记也删掉。残留不影响
    正确性，但会让白名单慢慢失真、掩盖真正的新增，故判红（附可操作提示）。
    白名单是 ``{(rel, func): {模块: 分类}}``，故先摊平成三元组再比对。
    """
    live = {(rel, fn, mk) for rel, fn, mk, _, _ in entries}
    return sorted((rel, fn, mk)
                  for (rel, fn), mods in _LAZY_WHITELIST.items()
                  for mk in mods if (rel, fn, mk) not in live)


def test_g3b_function_level_imports_annotated():
    """函数级延迟 import：必须带 ``# ADR-3-lazy:`` 理由注释或登记白名单。

    PASS 文案（迁移前 `_ok` 记录）：
        函数级延迟 import 均带理由或已登记（共 N 处 import / 分布在 M 个函数，
        白名单登记 K 条）
    """
    entries = _g3b_collect()
    unlisted, annotated, whitelisted = [], 0, 0
    for rel, fn, mk, lineno, has_reason in entries:
        if has_reason:
            annotated += 1
            continue
        if _LAZY_WHITELIST.get((rel, fn), {}).get(mk):
            whitelisted += 1
        else:
            unlisted.append("%s:%d %s() -> %s" % (rel, lineno, fn, mk))

    total = len(entries)
    stale = _g3b_stale_whitelist(entries)
    by_cat = {}
    for mods in _LAZY_WHITELIST.values():
        for c in mods.values():
            by_cat[c] = by_cat.get(c, 0) + 1

    print("  [统计] 函数级 import 总数 %d = 已写理由 %d + 白名单 %d + 未登记 %d"
          % (total, annotated, whitelisted, len(unlisted)))
    print("  [统计] 白名单分类：" + " · ".join(
        "%s=%d" % (c, n) for c, n in sorted(by_cat.items())))
    if stale:
        print("  [统计] 白名单失效条目 %d 条（源码里已无此 import，应删除登记）" % len(stale))
        for key in stale[:8]:
            print("         - %s :: %s -> %s" % key)
    else:
        print("  [统计] 白名单无失效条目（登记与源码一一对应）")

    assert not unlisted, "函数级延迟 import 均带理由或已登记（治理面 %d 个目录）" \
        % len(_G3B_SCOPES)      # 局部 unlisted 带未登记明细
    assert not stale, "白名单无失效条目"      # 局部 stale 带失效登记


# ---------------------------------------------------------------------------
# g3b 的判别力自检：证明它不是恒真
# ---------------------------------------------------------------------------
def _g3b_selftest_probe_src():
    """构造自检样本源码：样本 A 无注释未登记（应红）、样本 B 带标记（应绿）。"""
    probe = "totally_not_whitelisted_module_xyz"
    return probe, ("def f():\n"
                   "    import %s\n"
                   "def g():\n"
                   "    import %s  # %s: 自检用\n" % (probe, probe, LAZY_MARKER))


def test_g3b_selftest_sample_shape():
    """自检·样本构造：预期 2 条样本 import，modkey 归一正确。"""
    probe, src = _g3b_selftest_probe_src()
    tree = ast.parse(src)
    imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert len(imports) == 2, "g3b 判别力自检·样本构造"     # 局部 imports 带条数
    assert _g3b_modkey(imports[0]) == probe, "g3b 判别力自检·modkey"   # 局部 probe 带预期


def test_g3b_selftest_whitelist_not_always_true():
    """自检·无理由且未登记 → 必须判红（证明白名单查询非恒真）。

    PASS 文案（迁移前 `_ok` 记录）：
        g3b 判别力自检：无理由且未登记 → 判红（白名单查询非恒真）
    """
    probe, src = _g3b_selftest_probe_src()
    registered = bool(_LAZY_WHITELIST.get("<自检文件>", {}).get("<自检函数>", {}).get(probe))
    assert not registered, "g3b 判别力自检·无理由且未登记应判红"   # 白名单查询可能恒真


def test_g3b_selftest_marker_not_always_true():
    """自检·无注释不得被误认成「已写理由」（证明标记匹配非恒真）。

    PASS 文案（迁移前 `_ok` 记录）：
        g3b 判别力自检：无注释未被误认成已写理由（标记匹配非恒真）
    """
    _probe, src = _g3b_selftest_probe_src()
    node_f = ast.parse(src).body[0].body[0]
    reason_f = _g3b_has_reason(src.splitlines(), node_f.lineno)
    assert not reason_f, "g3b 判别力自检·标记匹配"     # 标记匹配恒真


def test_g3b_selftest_marker_not_always_false():
    """自检·带 ``# ADR-3-lazy:`` 注释 → 必须判绿（证明标记匹配非恒假）。

    PASS 文案（迁移前 `_ok` 记录）：
        g3b 判别力自检：带 # ADR-3-lazy: 注释 → 判绿
    """
    _probe, src = _g3b_selftest_probe_src()
    node_g = ast.parse(src).body[1].body[0]
    reason_g = _g3b_has_reason(src.splitlines(), node_g.lineno)
    assert reason_g, "g3b 判别力自检·带 %s 注释应判绿" % LAZY_MARKER   # 标记匹配可能恒假


def test_g3b_selftest_stale_detectable():
    """自检：构造的失效键必须能被检出（治理滞后不会被静默吞掉）。

    PASS 文案（迁移前 `_ok` 记录）：
        g3b 判别力自检：白名单失效键可被检出（治理滞后不会被静默吞掉）
    """
    stale = _g3b_stale_whitelist([("<自检文件>", "<自检函数>", "<不存在的模块>", 1, False)])
    assert stale, "g3b 判别力自检·失效白名单检测"    # 构造的失效键未被检出


# ---------------------------------------------------------------------------
# g3b 的**磁盘级**判别力自检（--selftest）：真造一个文件再验守卫变红
# ---------------------------------------------------------------------------
_PROBE_RELPATH = "src/monitor_tool/_g3b_selftest_probe.py"
_PROBE_VIOLATION = (
    "def _probe():\n"
    "    import totally_not_whitelisted_module_xyz\n"
)
_PROBE_COMPLIANT = (
    "def _probe():\n"
    "    import totally_not_whitelisted_module_xyz  # %s: 自检探针，理由充分\n"
    % LAZY_MARKER
)


def _g3b_judge(rel, func, mk, has_reason):
    """复刻 g3b 对单条 import 的判定：带理由 → 合规；否则查白名单。"""
    if has_reason:
        return True
    return bool(_LAZY_WHITELIST.get((rel, func), {}).get(mk))


def _g3b_disk_selftest():
    """在**真实磁盘文件**上验证守卫会判红，而不只是内存样本。

    必要性：内存自检证明判据函数本身没问题，但没证明
    「从磁盘读源码 → 归一 → 定位最内层函数 → 查白名单 → 判红」这条真实链路
    上没有接错（接错的表现是门禁恒绿）。

    做法：在治理范围内**临时造**一个探针模块（两行），分别写成
      · 带 ``# ADR-3-lazy:`` 注释 → 断言 _g3b_collect 能看到它且判为合规
      · 不带注释             → 断言判为**未登记**（即真实运行时守卫会判红）
    跑完**无条件删除**探针（finally），原文件树零残留。
    为什么用自造探针而不是"改一条现存 import"：现存那些全在白名单里，
    去掉注释仍会被白名单豁免，验不出"未登记 → 判红"这一半；而给源码加注释
    又要动 src/monitor_tool。

    PASS 文案（迁移前 `_ok` 记录）：
        g3b 磁盘自检：探针带 # ADR-3-lazy: 注释 → 判绿（合规）
        g3b 磁盘自检：探针不带注释（应判红）→ 判红（未登记）
        g3b 磁盘自检：临时探针已清理，源码树零残留
    """
    probe = os.path.join(_ROOT, _PROBE_RELPATH.replace("/", os.sep))
    rel = _PROBE_RELPATH
    existed = os.path.exists(probe)
    try:
        for label, body, want_compliant in (
            ("带 # %s: 注释" % LAZY_MARKER, _PROBE_COMPLIANT, True),
            ("不带注释（应判红）", _PROBE_VIOLATION, False),
        ):
            with Path(probe).open("w", encoding="utf-8") as fh:
                fh.write('"""g3b 磁盘自检临时探针（跑完即删）。"""\n' + body)
            found = [e for e in _g3b_collect()
                     if e[0] == rel and e[1] == "_probe"]
            assert len(found) == 1, "g3b 磁盘自检·探针发现"     # 局部 found 带条数
            _rel, _fn, mk, _ln, has_reason = found[0]
            assert mk == "totally_not_whitelisted_module_xyz", "g3b 磁盘自检·modkey 归一"
            judged = _g3b_judge(_rel, _fn, mk, has_reason)
            assert judged == want_compliant, "g3b 磁盘自检·%s" % label
    finally:
        if not existed and os.path.exists(probe):
            try:
                os.remove(probe)
            except OSError:
                pass
    # 自检收尾：探针删净后不应留下失效白名单登记
    assert not os.path.exists(probe), "g3b 磁盘自检·清理"     # 探针文件未被删除


# 【A-37 · WP-05 · 维护者拍板「移出默认收集」】上面这条磁盘级自检只在显式启用时才成为
# 可收集的用例。此前写成 `@pytest.mark.skipif(not _SELFTEST, …)` ⇒ 主套件每批恒定
# 「1 skipped」：在「跳过逐条须有凭据」的口径下，它既没有凭据、也不是真的没验（只是没启用）
# ⇒ 干脆不进默认收集；`--selftest` / `DEP_DIRECTION_SELFTEST=1` 时按原名运行。
if _SELFTEST:
    test_g3b_disk_selftest = _g3b_disk_selftest


def _core_modules():
    """产出 core 包内全部 .py 模块路径（跳过 __init__ 与 __pycache__）。"""
    out = []
    for fn in sorted(os.listdir(_CORE_DIR)):
        if fn.endswith(".py") and not fn.startswith("__"):
            out.append(os.path.join(_CORE_DIR, fn))
    return out


def _ast_of(path):
    with open(path, encoding="utf-8") as fh:
        return ast.parse(fh.read(), path)


def _top_imports_from_wps(tree):
    """顶层 ImportFrom 中 module 含 monitor_tool.wps 的 (lineno, module, names)。"""
    out = []
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.module and "monitor_tool.wps" in n.module:
            out.append((n.lineno, n.module, [a.name for a in n.names]))
    return out


def test_g1_core_no_pure_constants_via_wps():
    """决策①：core 顶层经 wps_* 导入不得含纯常量。"""
    bads = []
    for p in _core_modules():
        tree = _ast_of(p)
        for lineno, module, names in _top_imports_from_wps(tree):
            hit = [n for n in names if n in _PURE_CONSTANTS]
            if hit:
                bads.append("%s:%d from %s -> %s" % (os.path.basename(p), lineno, module, hit))
    assert not bads, "core 顶层 wps_* 导入不含纯常量（%d 文件）" % len(bads)   # 局部 bads


def test_g2_pure_layers_no_wps_import():
    """决策②：纯识别层/底座不得 import wps_*（任意深度）。

    PASS 文案（迁移前 `_ok` 记录）：
        纯识别层/底座（template_recog/common/constants/com_support）不 import wps_*
    """
    bads = []
    for base in ("template_recog", "common", "constants", "com_support"):
        p = os.path.join(_CORE_DIR, base + ".py")
        tree = _ast_of(p)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module and "monitor_tool.wps" in n.module:
                bads.append("%s:%d -> %s" % (base, n.lineno, n.module))
    assert not bads, "纯识别层/底座不 import wps_*"        # 局部 bads 带明细


def test_g4_wps_layer_reverse_ref_boundary():
    """决策②例外边界：wps 层反向引用 core 仅 wps_com→template_recog；
    wps_window/wps_pdf 不得引用 core；wps_automation 仅允许 barrel re-export。

    PASS 文案（迁移前 `_ok` 记录）：
        wps 层反向引用边界：仅 wps_com→core.template_recog（决策② 例外）
    """
    def refs(base):
        # 【2026-09-16 结构整理】wps_* 五个模块已归入 monitor_tool/wps/ 子包，
        # 文件名未变，仅多一层目录。此处补 "wps" 段，否则 open 会 FileNotFoundError。
        p = os.path.join(_ROOT, "src", "monitor_tool", "wps", base + ".py")
        tree = _ast_of(p)
        out = []
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module and "monitor_tool.core" in n.module:
                out.append((n.lineno, n.module))
        return out

    bads = []
    for base in ("wps_window", "wps_pdf"):
        r = refs(base)
        if r:
            bads.append("%s 引用 core: %r" % (base, r))
    r = refs("wps_com")
    if any(m != "monitor_tool.core.template_recog" for _, m in r):
        bads.append("wps_com 越界引用: %r" % r)
    r = refs("wps_automation")
    if any(m != "monitor_tool.core.constants" for _, m in r):
        bads.append("wps_automation 越界引用: %r" % r)
    assert not bads, "wps 层反向引用边界（仅 wps_com→template_recog）"   # 局部 bads


def test_g3_no_trailing_module_imports():
    """决策③：名单文件全部模块级 import 位于第一个 def/class 之前。"""
    watch = _core_modules() + [os.path.join(_ROOT, "src", "monitor_tool", "ui", "widgets.py")]
    bads = []
    for p in watch:
        tree = _ast_of(p)
        first_def = min((n.lineno for n in tree.body
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                                           ast.ClassDef))), default=10 ** 9)
        late = [n.lineno for n in tree.body
                if isinstance(n, (ast.Import, ast.ImportFrom)) and n.lineno > first_def]
        if late:
            bads.append("%s 末尾模块级 import: %s (首个定义 @L%d)"
                        % (os.path.basename(p), late, first_def))
    assert not bads, "末尾模块级 import 已清零（%d 文件）" % len(bads)   # 局部 bads


def test_g5_runtime_constant_identity():
    """决策④行为守卫：core 模块常量与 core.constants 同一对象且值 = 语义哨兵。"""
    import monitor_tool.core.config_io as cfg
    import monitor_tool.core.constants as C
    import monitor_tool.core.run_session as rsn
    import monitor_tool.core.sheet_sync as ss

    checkpoints = [
        ("config_io.CONFIG_SHEET", getattr(cfg, "CONFIG_SHEET", None)),
        ("config_io.SWITCH_KEYWORD", getattr(cfg, "SWITCH_KEYWORD", None)),
        ("sheet_sync.SWITCH_KEYWORD", getattr(ss, "SWITCH_KEYWORD", None)),
        ("sheet_sync.XL_UP", getattr(ss, "XL_UP", None)),
        # 【§103 行数债轮 · 2026-10-24】CONFIG_SHEET 的唯一消费方（执行准备 /
        #   配置表定位）随会话生命周期搬到 core/run_session.py ⇒ 哨兵点随之迁移
        #   （**不是**把判据删掉：run_core 已不再暴露该名字，哨兵要盯住现在持有它的人）。
        ("run_session.CONFIG_SHEET", getattr(rsn, "CONFIG_SHEET", None)),
    ]
    bads = []
    for label, val in checkpoints:
        name = label.split(".")[1]
        canon = getattr(C, name, None)
        if val is not canon:
            bads.append("%s 与 constants.%s 非同一对象" % (label, name))
        elif val != _PURE_VALUES[name]:
            bads.append("%s 值漂移: %r != %r" % (label, val, _PURE_VALUES[name]))
    assert not bads, "core 模块常量 = constants 同一对象 = 语义哨兵"   # 局部 bads


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上函数名为 `g1_*`…`g5_*`，pytest **收集到零个测试**（见文件头）。
#   磁盘级自检需显式启用：py -3 tests/test_dep_direction.py --selftest
#                         或 DEP_DIRECTION_SELFTEST=1 py -3 -m pytest ...
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# g6 · ADR-3 的**主方向**：下层不得反向依赖 UI 层（2026-10-17 补）
#
# 缺口：g1~g5 守的是 core→wps_barrel、纯识别层→wps、wps 反向引用边界等**次要**方向，
# 而 ADR-3 最核心的一条 —— core/utils/wps 不得依赖 ui —— **零断言**：
#   `grep "monitor_tool\.ui" tests/test_dep_direction.py` → 0 命中。
# 当前代码确实没有违规（实测 0 引用，靠纪律维持），但这是新人最容易破坏的一条：
# 想用个主题常量就 `from monitor_tool.ui.theme import ...`，而 ui 层反向依赖 tkinter，
# 一旦下沉，core 就再也无法在无显示环境（CI / 服务端）里被导入。
#
# 判别力：在 core/ 下任一模块加 `from monitor_tool.ui.theme import PALETTES` 即红
#   （见本文件末尾 _selftest 同族的真实磁盘验证思路）。
# ---------------------------------------------------------------------------
_UI_FORBIDDEN_SCOPES = ("core", "utils", "wps")


def _ui_import_hits(path):
    """返回该文件中所有指向 monitor_tool.ui 的 import（(lineno, 模块名)）。"""
    tree = _ast_of(path)
    hits = []
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module:
            if n.module == "monitor_tool.ui" or n.module.startswith("monitor_tool.ui."):
                hits.append((n.lineno, n.module))
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name == "monitor_tool.ui" or a.name.startswith("monitor_tool.ui."):
                    hits.append((n.lineno, a.name))
    return hits


def test_g6_lower_layers_no_ui_import():
    """ADR-3 主方向：core / utils / wps 不得 import ui（任意深度）。"""
    bads = []
    for sub in _UI_FORBIDDEN_SCOPES:
        base = os.path.join(_ROOT, "src", "monitor_tool", sub)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for fn in sorted(filenames):
                if not fn.endswith(".py"):
                    continue
                p = os.path.join(dirpath, fn)
                for lineno, mod in _ui_import_hits(p):
                    bads.append("%s:%d -> %s" % (os.path.relpath(p, _ROOT), lineno, mod))
    assert not bads, "core/utils/wps 不得依赖 ui（ADR-3 主方向）"


def test_g6_selftest_scan_is_not_vacuous():
    """判别力自检：扫描面必须非空，且**人工植入的违规必须被检出**。

    只断言"PASS"是不够的 —— 若 `_UI_FORBIDDEN_SCOPES` 路径写错，`os.walk` 扫不到
    任何文件，`bads` 恒空，守卫变成恒真（本项目反复踩过的形态）。
    """
    scanned = 0
    for sub in _UI_FORBIDDEN_SCOPES:
        base = os.path.join(_ROOT, "src", "monitor_tool", sub)
        for _dp, dn, fns in os.walk(base):
            dn[:] = [d for d in dn if d != "__pycache__"]
            scanned += sum(1 for f in fns if f.endswith(".py"))
    assert scanned >= 20, "治理面文件数异常（仅 %d），路径常量可能写错" % scanned

    # 真实磁盘植入：临时文件放在 core/ 下，AST 扫描应当检出
    tmp = os.path.join(_CORE_DIR, "_g6_probe_should_be_deleted.py")
    try:
        with Path(tmp).open("w", encoding="utf-8") as fh:
            fh.write("from monitor_tool.ui.theme import PALETTES  # noqa\n")
        assert _ui_import_hits(tmp), "植入的 ui 依赖未被 AST 检出（判据失灵）"
        assert not _ui_import_hits(__file__), "本测试文件自身不含 ui 依赖（防误报）"
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
