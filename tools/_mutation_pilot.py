#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""W1-4 变异试点 runner（**Windows 原生** · 决策运算符目录 v1）。

⚠ 重跑之前先看这两条（§248 实测踩过，代价是覆盖掉整份入库基线）：
  · **写盘是整份覆盖**：``--module <单个>`` 只会把**那一个模块**的结果写进 ``--out``（默认就是入库的
    ``tools/_mutation_baseline.json``）⇒ 其余模块的条目当场消失。要么 ``--module all`` 全量重跑，
    要么 ``--out`` 指到临时路径再按模块块合并（合并时记得把存活体的 ``review`` 复核正文搬回来 ——
    那是人工产物，runner 重生成带不出来）。漏了会被 ``_verify_mutation_baseline`` 抓住
    （「试点被悄悄缩小了？」），但**别指望靠它擦掉的东西能被追回来**。
  · ``--module all`` 里 netguard / pathguard 两条腿的目标测试在 ``web/backend/tests`` ⇒ 必须用
    **venv 解释器**跑（``py -3`` 下 collection 直接 ``ModuleNotFoundError: flask``），
    而那条失败会让整批只留下部分模块的条目 —— 跑完先数一遍 ``modules`` 是不是 6 个。

为什么不是 mutmut
-----------------
路线图 W1-4 点名 mutmut 3.5.0。实测（2026-10-30，``web/backend/.venv``）：

    $ python -m mutmut --version
    To run mutmut on Windows, please use the WSL.
    Native windows support is tracked in issue https://github.com/boxed/mutmut/issues/397

而本仓的门禁（``py -3 tools/dev.py gate``）与 CI 都跑在**原生 Windows** 上
（``ci.yml`` 用的是 ``web/backend/.venv/Scripts/python.exe``）⇒ 引入 mutmut 等于
给门禁加一个平台级外部依赖；它的依赖闭包还会把 6 个包（mutmut / libcst /
setproctitle / textual / linkify-it-py / mdit-py-plugins）塞进依赖契约，
并逼着 SBOM 豁免口径再放宽一轮。收益（换一个变异体生成器）与代价不成比例。

⇒ 本工具实现**同一件事的确定性版本**：变异体来自一个**显式目录**（只有决策
运算符：比较 / 布尔 / not），AST 变换生成副本，逐个跑目标测试文件，记录
killed / survived，产出可入库的基线 JSON（棘轮判据见
``tools/_verify_mutation_baseline.py``）。

目录**故意窄**：判官模块的价值是"该红时红"，而**决策运算符**正是判据面
（比较写反 / 布尔连接写反 / 取反漏写）。

v2（2026-11-29）只加了一类：**方向翻转**（``<``→``>``、``<=``→``>=`` 及其反向）。
为什么它不算噪声：``a < b`` 与 ``a > b`` 在 a≠b 时语义明确相反、在 a=b 时同值
⇒ 不涉及浮点容差，判别力是"**上下界有没有都测到**"，与 v1 的"等号侧"互补。
实测（69 模块全量）：新增 250 个体、新增存活 15 个 ⇒ 逐条核实后 13 条是**真缺口**
（判据只测了单侧边界），已补判据；2 条如实登记（1 条不可达、1 条待真机）。

**仍然不在目录内**（噪声）：算术运算符与数字字面量 —— ``0.5`` 与 ``0.5000001`` 在
1e-12 容差下同义，等价体比例高，只会稀释分数。要引入必须先有一套"容差等价判定"，
那是另一件事。

判据（与 mutmut 同口径）
------------------------
1. **对照组**：把源码原样 ``ast.parse`` → ``ast.unparse`` 后跑目标测试 ⇒ 必须全绿。
   对照组红 ⇒ 说明是流水线坏了，本轮**一个变异体都不跑**（rc=1）。
2. 每个变异体只跑**该模块的目标测试文件**（清单在 ``_MODULES`` 里，基线会记录
   文件哈希）⇒ 分数是"**这些测试**对该模块的判别力"，不是全仓判别力。
3. ``rc=0`` ⇒ survived；``rc=1`` ⇒ killed；收集期就炸（模块导入不了）⇒ killed
   并标 ``collection_error``（与 mutmut 一致：测试"跑不了"也是被检出）。
   其余退出码（内部错误 / 用法错误 / 无用例）⇒ ``error``，**不计分**且让本轮 rc=1
   —— 宁可这次不出基线，也不把 runner 缺陷混进分数。

用法
----
    web/backend/.venv/Scripts/python.exe tools/_mutation_pilot.py            # 四个模块
    web/backend/.venv/Scripts/python.exe tools/_mutation_pilot.py --module readback
    web/backend/.venv/Scripts/python.exe tools/_mutation_pilot.py --jobs 4   # 并行（各自独立进程）
    web/backend/.venv/Scripts/python.exe tools/_mutation_pilot.py --dry-run  # 只列变异体

⚠ 产出路径默认 ``tools/_mutation_baseline.json``（**入库**）；上一份基线里同模块
  哈希一致的 ``review`` 备注会被沿用（人工复核的结论不该每次重跑都丢）。
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印状态符号会 UnicodeEncodeError）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import ast
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_HOOK = os.path.join(_HERE, "_mutation_import_hook.py")
DEFAULT_OUT = os.path.join(_HERE, "_mutation_baseline.json")

#: 变异体目录标识 —— 改动目录（增删算子 / 改交换表）**必须**换版本号，
#: 否则新旧基线会被当成同一把尺子（守卫会比对注册表里的同一个常量）。
CATALOG_ID = "decision-ops-v2"
CATALOG_DOC = ("比较运算符：等号侧（<-><=）+ 方向翻转（<->> / <=->>=）+ 等值/成员/身份互换 / "
               "and<->or / 去掉 not")

#: 比较运算符的变异目标（**多对多**：同一位置可产生多个变异体）。
#: v1 是一对一 ⇒ 只有"等号侧"一个方向，**方向翻转整类缺失**；
#: v2 给四个顺序算子各补一个反向目标（`<`→`>` 等）：
#:   · 语义在 a≠b 时明确相反、在 a==b 时同值 ⇒ 测的是"上下界有没有都测"，
#:     与等号侧（只差边界那一点）互补；
#:   · **噪声低**：不碰算术/字面量/浮点容差，不引入"等价体比例高"的那类变异
#:     （算术与数字字面量仍**不在**目录内，见模块头「目录故意窄」）。
_SWAPS: dict[type, tuple[type, ...]] = {
    ast.Eq: (ast.NotEq,),
    ast.NotEq: (ast.Eq,),
    ast.Lt: (ast.LtE, ast.Gt),
    ast.LtE: (ast.Lt, ast.GtE),
    ast.Gt: (ast.GtE, ast.Lt),
    ast.GtE: (ast.Gt, ast.LtE),
    ast.In: (ast.NotIn,),
    ast.NotIn: (ast.In,),
    ast.Is: (ast.IsNot,),
    ast.IsNot: (ast.Is,),
}

#: 试点范围：模块 → 导入名 / 目标测试文件。测试清单即"判别力口径"（见模块头判据 2）。
_MODULES = {
    # 【§554 · QA-05】补登 4 个有决策算子的 core 模块（此前只登记到 108，漏了它们）
    "readback_advance": {
        "path": "src/monitor_tool/core/readback_advance.py",
        "target": "monitor_tool.core.readback_advance",
        "tests": [
            "tests/test_readback_single_sheet_silent_skip.py",
        ],
    },
    "readback_pre": {
        "path": "src/monitor_tool/core/readback_pre.py",
        "target": "monitor_tool.core.readback_pre",
        "tests": [
            "tests/test_readback_single_sheet_silent_skip.py",
        ],
    },
    "template_precheck": {
        "path": "src/monitor_tool/core/template_precheck.py",
        "target": "monitor_tool.core.template_precheck",
        "tests": [
            "tests/test_template_precheck.py",
        ],
    },
    "weather_cache": {
        "path": "src/monitor_tool/core/weather_cache.py",
        "target": "monitor_tool.core.weather_cache",
        "tests": [
            "tests/test_weather_cache_edges.py",
        ],
    },
    "readback": {
        "path": "src/monitor_tool/core/readback.py",
        "target": "monitor_tool.core.readback",
        "tests": [
            "tests/test_value_readback.py",
            "tests/test_readback_pure.py",
            "tests/test_readback_summary.py",
            "tests/test_readback_family_guard.py",
        ],
    },
    "readback_models": {
        "path": "src/monitor_tool/core/readback_models.py",
        "target": "monitor_tool.core.readback_models",
        "tests": [
            "tests/test_value_readback.py",
            "tests/test_readback_pure.py",
            "tests/test_readback_summary.py",
            "tests/test_readback_family_guard.py",
        ],
    },
    "limit_judge": {
        "path": "src/monitor_tool/core/limit_judge.py",
        "target": "monitor_tool.core.limit_judge",
        "tests": [
            "tests/test_limit_judge.py",
            "tests/test_dual_limit_judgement.py",
        ],
    },
    "limit_parse": {
        "path": "src/monitor_tool/core/limit_parse.py",
        "target": "monitor_tool.core.limit_parse",
        "tests": [
            "tests/test_limit_judge.py",
            "tests/test_dual_limit_judgement.py",
        ],
    },
    # 【§431 扩面 · 39 ⇒ 40】`core/dual_track.py` = **双轨等价判据本体**（容差分档 /
    #   统计等价 / 确定性列逐格相等）。为什么挑它：它不跑生产路径，但**所有跨轨结论都经它**，
    #   判反一格的方向是"把不等价判成等价"（假绿）或"把正常抽样差异判成红"（假红）。
    #   判别面只取纯 CPU 的 `test_dual_track.py`；E2E 套件 `verify_*_dual_track.py` 要 WPS，
    #   不能作为变异目标（会把每个变异体都拖成环境失败）。
    "dual_track": {
        "path": "src/monitor_tool/core/dual_track.py",
        "target": "monitor_tool.core.dual_track",
        "tests": [
            "tests/test_dual_track.py",
        ],
    },
    # 【§432 扩面 · 40 ⇒ 41】`core/point_effect.py` = 逐测点参数的**生效层**：
    #   把 CSV 覆盖真正用到公式求值与按行夹取上。判反一格的后果不是文案，而是
    #   "配置了却没生效"或"把表达式绑定猜着改"（后者会算错且不留痕）。
    #   判别面取两个纯 CPU 套件（表结构画像 / 抽样计划）；不拉 Web 契约与真机。
    "point_effect": {
        "path": "src/monitor_tool/core/point_effect.py",
        "target": "monitor_tool.core.point_effect",
        "tests": [
            "tests/test_sheet_profile.py",
            "tests/test_sampling_plan.py",
        ],
    },
    # 【§434 扩面 · 41 ⇒ 42】`core/point_params.py` = 逐测点 CSV 的**唯一解析/校验面**：
    #   CSV 错一格不是文案问题，而是参数套错点、限差被静默放行。判别面取表结构画像套件
    #   （CSV 往返 / 空单元格 / 点号与副键核对都在这里），不拉 Web 契约与真机。
    "point_params": {
        "path": "src/monitor_tool/core/point_params.py",
        "target": "monitor_tool.core.point_params",
        "tests": [
            "tests/test_sheet_profile.py",
        ],
    },
    # 【§435 扩面 · 42 ⇒ 43】`core/limit_apply.py` = 「无夹取链」四张表的**限差补偿**：
    #   判反一格不是文案，而是累计偏差被少夹/多夹、频率族反算错尺度。判别面取抽样计划套件
    #   （按行夹取与 corrected 两条路径都在这里），不拉真机。
    "limit_apply": {
        "path": "src/monitor_tool/core/limit_apply.py",
        "target": "monitor_tool.core.limit_apply",
        "tests": [
            "tests/test_sampling_plan.py",
        ],
    },
    # 【§436 扩面 · 43 ⇒ 44】`core/block_header.py` = 双块表块头行的**唯一实现**
    #   （定位 / 写日期 / 验前提）。判反一格会让块 2 的宏再插一列（同一日期两列）
    #   或让填值侧在前提未就位时继续写。专用套件已覆盖三件事，直接按算子级重跑。
    "block_header": {
        "path": "src/monitor_tool/core/block_header.py",
        "target": "monitor_tool.core.block_header",
        "tests": [
            "tests/test_block_header.py",
        ],
    },
    # 【§437 扩面 · 44 ⇒ 45】`core/column_prefill.py` = B 轨「Python 自己填新列」的入口：
    #   判反一格 = 该填的没填 / 填错列 / 合并格与块头前提未满足仍继续写（半残表）。
    #   判别面取专用套件；它同时是 column_insert 的判别面 ⇒ 改测试要连带重跑那一个。
    "column_prefill": {
        "path": "src/monitor_tool/core/column_prefill.py",
        "target": "monitor_tool.core.column_prefill",
        "tests": [
            "tests/test_column_prefill.py",
        ],
    },
    # 【§438 扩面 · 45 ⇒ 46】`core/template_fingerprint.py` = 识别链最热的只读层：
    #   COM 块规范化 + 单元格取值 + 配置/天气强签名命中数。判反一格会让配置表被当数据表
    #   （或反之），整条识别链静默走错分支。判别面取识别批量套件里的指纹段。
    "template_fingerprint": {
        "path": "src/monitor_tool/core/template_fingerprint.py",
        "target": "monitor_tool.core.template_fingerprint",
        "tests": [
            "tests/test_template_recog_bulk.py",
        ],
    },
    # 【§439 扩面 · 46 ⇒ 47】`core/run_result_summary.py` = 结果摘要的**单源文案**：
    #   判反一格会让"保存失败/零追加/宏失败/取消"在摘要里说反，界面与日志各说各话。
    #   纯函数、只读 result；判别面取回读摘要套件里的 RunResult 段。
    "run_result_summary": {
        "path": "src/monitor_tool/core/run_result_summary.py",
        "target": "monitor_tool.core.run_result_summary",
        "tests": [
            "tests/test_readback_summary.py",
            # 【2026-12-11 · F1-5′】backup_warnings 的摘要消费（写进结果对象 ≠ 看得见）。
            "tests/test_backup_failure_visibility.py",
        ],
    },
    # 【§441 扩面 · 47 ⇒ 48】`core/template_js_text.py` = 28 个补丁步骤共用的**纯 JS
    #   文本/结构助手**（去重/剥导出/花括号截取/替换 for/缩进找回/上提嵌套函数）。
    #   判反一格会让 WPS 因双份函数挂死、或补丁注入半截。审计 0/34（旧测试只 import），
    #   补专用行为判据后复跑。
    "template_js_text": {
        "path": "src/monitor_tool/core/template_js_text.py",
        "target": "monitor_tool.core.template_js_text",
        "tests": [
            "tests/test_template_macro.py",
        ],
    },
    # 【§442 扩面 · 48 ⇒ 49】`core/weather_upstream.py` = 天气上游**纯计算半边**：
    #   URL 唯一拼法 / 按日期取值 / 端点选择 / 内容级结论 / 缓存可用性。审计 0/32
    #   （weather_sync 测试只走自己的路径）⇒ 补专用判据后复跑。
    "weather_upstream": {
        "path": "src/monitor_tool/core/weather_upstream.py",
        "target": "monitor_tool.core.weather_upstream",
        "tests": [
            "tests/test_weather_sync.py",
        ],
    },
    # 【§443 扩面 · 49 ⇒ 50】`core/settings.py` = 偏好持久化单源（PII 折叠 / 版本迁移 /
    #   损坏备份 / 原子写）。审计 7/18，缺口集中在迁移的版本等号侧与非法值留痕。
    "settings": {
        "path": "src/monitor_tool/core/settings.py",
        "target": "monitor_tool.core.settings",
        "tests": [
            "tests/test_settings_behavior.py",
        ],
    },
    # 【§444 扩面 · 50 ⇒ 51】`core/macro_patch.py` = 宏/JSA 部件**保全写回**唯一实现：
    #   备份轮转 / 宏部件回注 / 引用级硬闸门 / 自动发现。审计 29/79，50 存活
    #   ⇒ 先补 29 条判据（自动发现冻结态 / 宏校验 / 部件回注 / 备份轮转 / r:id 闸门）。
    "macro_patch": {
        "path": "src/monitor_tool/core/macro_patch.py",
        "target": "monitor_tool.core.macro_patch",
        "tests": [
            "tests/test_write_parts_preserved.py",
        ],
    },
    # 2026-12-31 A4k：模板自动发现循环抽到 template_discovery.py（纯搬移）。
    "template_discovery": {
        "path": "src/monitor_tool/core/template_discovery.py",
        "target": "monitor_tool.core.template_discovery",
        "tests": [
            "tests/test_write_parts_preserved.py",
        ],
    },
    # 【2026-12-11 · F1-2 行数债拆】备份创建/轮转/预运行快照搬到 `core/auto_backup.py`，
    #   算子覆盖面随代码走：不登记它 = 这 30 个算子从变异目录里**静默消失**。
    #   判别面 = 轮转保留 + 截断/完整性 + 部件保全（均纯 CPU）。
    "auto_backup": {
        "path": "src/monitor_tool/core/auto_backup.py",
        "target": "monitor_tool.core.auto_backup",
        "tests": [
            "tests/test_backup_retention.py",
            "tests/test_backup_truncated_source.py",
            "tests/test_write_parts_preserved.py",
        ],
    },
    # 【§445 扩面 · 51 ⇒ 52】`core/template_health.py` = 宏之前的**只读体检**：
    #   幻影列双阈值 / 便宜筛 / 规模护栏。审计 6/18，先补 6 条判据。
    "template_health": {
        "path": "src/monitor_tool/core/template_health.py",
        "target": "monitor_tool.core.template_health",
        "tests": [
            "tests/test_scale_budget.py",
        ],
    },
    # 【§446 扩面 · 52 ⇒ 53】`core/date_conv.py` = 日期⇄Excel 序列号的成对单源
    #   （写 datetime 会整体偏移一天）。审计 4/6，缺口是区间端点的 `<` 等号侧。
    "date_conv": {
        "path": "src/monitor_tool/core/date_conv.py",
        "target": "monitor_tool.core.date_conv",
        "tests": [
            "tests/test_weather_date_align.py",
        ],
    },
    # 【§447 扩面 · 53 ⇒ 54】`core/zip_entries.py` = zip 读写的统一入口 +
    #   解压前/后两道压缩炸弹闸。审计 2/5，缺口是三处上限的 `>` 等号侧。
    "zip_entries": {
        "path": "src/monitor_tool/core/zip_entries.py",
        "target": "monitor_tool.core.zip_entries",
        "tests": [
            "tests/test_module_autofill.py",
        ],
    },
    # 【§448】列号↔列字母单源：审计已 2/2，直接收编。
    "column_ref": {
        "path": "src/monitor_tool/core/column_ref.py",
        "target": "monitor_tool.core.column_ref",
        "tests": [
            "tests/test_column_insert.py",
        ],
    },
    # 【§449】两个差一条就满分的模块：错误文案 `in use`（16/17）与 T1 状态
    #   `not enabled`（8/9），各补 1 条判据。
    "errors": {
        "path": "src/monitor_tool/core/errors.py",
        "target": "monitor_tool.core.errors",
        "tests": [
            "tests/test_app_helpers_user_text.py",
        ],
    },
    "run_result": {
        "path": "src/monitor_tool/core/run_result.py",
        "target": "monitor_tool.core.run_result",
        "tests": [
            "tests/test_readback_summary.py",
        ],
    },
    # 【§450】天气接管写回（审计 11/18）：保护列归因/重名表头/row 兜底/say-log 通道。
    "weather_takeover": {
        "path": "src/monitor_tool/core/weather_takeover.py",
        "target": "monitor_tool.core.weather_takeover",
        "tests": [
            "tests/test_weather_sync.py",
        ],
    },
    # 【§459 扩面 · 65 ⇒ 66】`core/weather_format.py` = 天气行**文本格式**的软件侧复刻
    #   （与厂商宏 `WRITE_FIELD_CONFIG` 逐条对齐）。判错的方向是"数值对、文本不对"：
    #   整数写成 `88.0`、缺数写成 `0.0 mm`、气温只写半边 ⇒ 与宏产物逐字不等且无报错。
    #   审计 24/30；补 3 条判据（整数形式 / None 与空串 / 气温双侧）⇒ **28/30**，
    #   余 2 条为**可证明等价**（1e15 指数窗口是登记边界；`_num` 内层 and 冗余）。
    "weather_format": {
        "path": "src/monitor_tool/core/weather_format.py",
        "target": "monitor_tool.core.weather_format",
        "tests": [
            "tests/test_weather_sync.py",
        ],
    },
    # 【§450】UI 偏好判据（审计即 6/6）直接收编，不重复造测试。
    "ui_prefs": {
        "path": "src/monitor_tool/core/ui_prefs.py",
        "target": "monitor_tool.core.ui_prefs",
        "tests": [
            "tests/test_gui_logic.py",
        ],
    },
    # 【§452 扩面 · 59 ⇒ 60】`core/macro_columns.py` = 与宏同源的列定位（审计 0/4）：
    #   只认字符串表头、不 trim、本次↔上次双向配对。
    "macro_columns": {
        "path": "src/monitor_tool/core/macro_columns.py",
        "target": "monitor_tool.core.macro_columns",
        "tests": [
            "tests/test_run_core_pure.py",
        ],
    },
    # 【§453】开关键名单源（`common`）审计 2/3 ⇒ 补长度上限等号侧判据。
    "common": {
        "path": "src/monitor_tool/core/common.py",
        "target": "monitor_tool.core.common",
        "tests": [
            "tests/test_backup_restore_safety.py",
        ],
    },
    # 【§443 扩面 · 49 ⇒ 50】`core/com_support.py` = COM 依赖引导与形状规范化：
    #   `com_flat_block` 的四种形状 / `com_error_hint` 的归因 / 单元初始化。
    #   审计用错了测试文件（random_inject）⇒ 0/12；改用真正覆盖形状的图表行在线套件。
    # 【§466 扩面：`core/` 之外的第一批】`wps/com_guard.py` = 生产 COM 超时护栏。
    #   为什么挑它：判错的后果不是文案，而是「WPS 挂死时任务无限期卡住」或
    #   「超时后还继续碰 WPS（再挂一遍）」或最坏的「误判成可用 ⇒ 误关用户文档」。
    #   测试面在 `tests/test_com_guard.py`（fake COM + 线程级超时）。
    # 【§471b】`web/backend/app/` 第二批：**中等体量、纯逻辑为主**（18~31 体）。
    #   判错后果：单实例锁判活（双开静默丢记录）、参数归一（抽样区间整体错位）、
    #   重跑期次清单（取错期）、校验结论文案（必填列/阈值判反）、配置读写（落错位）。
    "app_instancelock": {
        "path": "web/backend/app/instancelock.py",
        "target": "app.instancelock",
        "tests": ["web/backend/tests/test_instancelock_pid_state.py",
                  "web/backend/tests/test_instancelock_race.py",
                  "web/backend/tests/test_instancelock_cleanup_paths.py",
                  "web/backend/tests/test_single_instance_failclosed.py"],
    },
    "app_params": {
        "path": "web/backend/app/params.py",
        "target": "app.params",
        "tests": ["web/backend/tests/test_api_contract.py"],
    },
    "app_tplops": {
        "path": "web/backend/app/tplops.py",
        "target": "app.tplops",
        "tests": ["web/backend/tests/test_rerun_api.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "app_validator": {
        "path": "web/backend/app/validator.py",
        "target": "app.validator",
        "tests": ["web/backend/tests/test_api_contract.py"],
    },
    "app_config": {
        "path": "web/backend/app/config.py",
        "target": "app.config",
        # ⚠ 本模块的 HERE = Path(__file__).parent 决定 PROJECT_ROOT / TEMPLATE_DIRS
        #   ⇒ 必须让变异副本留在真实包目录里（否则模板扫描拿到空列表、对照组直接崩）。
        "shadow_dir": "web/backend/app",
        "tests": ["web/backend/tests/test_api_contract.py"],
    },
    # 【§472】`web/backend/app/` 第三批：`scheduler`（排程/超时看护）+ `tplconfig`（模板配置读写）。
    #   判错后果：任务被提前判超时或永不判超时、配置键写错位置（用户改了没生效）。
    "app_scheduler": {
        "path": "web/backend/app/scheduler.py",
        "target": "app.scheduler",
        "tests": ["web/backend/tests/test_schedule.py"],
    },
    "app_tplconfig": {
        "path": "web/backend/app/tplconfig.py",
        "target": "app.tplconfig",
        "tests": ["web/backend/tests/test_tplconfig_random_params.py",
                  "web/backend/tests/test_tplconfig_recognition_warnings.py",
                  "web/backend/tests/test_config_validate_cross.py",
                  "web/backend/tests/test_secret_masking.py"],
    },
    "app_tpl_helpers": {
        "path": "web/backend/app/tpl_helpers.py",
        "target": "app.tpl_helpers",
        "tests": ["web/backend/tests/test_tplconfig_random_params.py",
                  "web/backend/tests/test_tplconfig_recognition_warnings.py",
                  "web/backend/tests/test_config_validate_cross.py",
                  "web/backend/tests/test_secret_masking.py"],
    },
    # 【§473】`web/backend/app/` 第四批：**状态与数据通道**（store / parser / updates /
    #   updates_download）。判错后果：任务库读写错位（丢记录/旧值回写）、解析列猜错、
    #   更新包双验被绕过。`engine` 体量最大，按 §471 定的顺序留最后。
    "app_store": {
        "path": "web/backend/app/store.py",
        "target": "app.store",
        "tests": ["web/backend/tests/test_store_read_cache.py",
                  "web/backend/tests/test_store_events_split.py",
                  "web/backend/tests/test_store_recovery.py",
                  "web/backend/tests/test_perf_store.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    # 2026-12-31 A4s：演示数据/迁移与批量改删抽到 store_seed.py / store_bulk.py。
    "app_store_seed": {
        "path": "web/backend/app/store_seed.py",
        "target": "app.store_seed",
        "tests": ["web/backend/tests/test_store_read_cache.py",
                  "web/backend/tests/test_store_events_split.py",
                  "web/backend/tests/test_store_recovery.py",
                  "web/backend/tests/test_perf_store.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "app_store_bulk": {
        "path": "web/backend/app/store_bulk.py",
        "target": "app.store_bulk",
        "tests": ["web/backend/tests/test_store_read_cache.py",
                  "web/backend/tests/test_store_events_split.py",
                  "web/backend/tests/test_store_recovery.py",
                  "web/backend/tests/test_perf_store.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    # 【2026-12-30 A2b store 拆分】备份/恢复/health 搬到 store_backup.py（store.py 63 体不变拆分）
    "app_store_backup": {
        "path": "web/backend/app/store_backup.py",
        "target": "app.store_backup",
        "tests": ["web/backend/tests/test_store_recovery.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "app_parser": {
        "path": "web/backend/app/parser.py",
        "target": "app.parser",
        "tests": ["web/backend/tests/test_parser_characterization.py",
                  "web/backend/tests/test_property_invariants.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "app_updates": {
        "path": "web/backend/app/updates.py",
        "target": "app.updates",
        "tests": ["web/backend/tests/test_update.py"],
    },
    "app_updates_download": {
        "path": "web/backend/app/updates_download.py",
        "target": "app.updates_download",
        "tests": ["web/backend/tests/test_update.py"],
    },
    # 【§474】最后一个模块：`engine`（任务运行时 / SSE 名额 / 超时与并发）。
    #   判错后果：任务状态说反、并发上限形同虚设、终态事件丢在内存里。
    "app_engine": {
        "path": "web/backend/app/engine.py",
        "target": "app.engine",
        "tests": ["web/backend/tests/test_engine_produced.py",
                  "web/backend/tests/test_task_timeout.py",
                  "web/backend/tests/test_events_ring.py",
                  "web/backend/tests/test_tee_router_concurrency.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    # 2026-12-31 A4p：事件流/SSE/心跳方法抽到 engine_runtime.py。
    "app_engine_runtime": {
        "path": "web/backend/app/engine_runtime.py",
        "target": "app.engine_runtime",
        "tests": ["web/backend/tests/test_engine_produced.py",
                  "web/backend/tests/test_task_timeout.py",
                  "web/backend/tests/test_events_ring.py",
                  "web/backend/tests/test_tee_router_concurrency.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    # 【§471】`web/backend/app/` 第一批：**小体量纯函数**（1~10 体）。
    #   判错后果：状态/阶段标签错位（界面把"失败"显示成"完成"）、撤销窗口语义反、
    #   离线天气兜底失效、审计记录漏写。
    "app_status_labels": {
        "path": "web/backend/app/status_labels.py",
        "target": "app.status_labels",
        "tests": ["web/backend/tests/test_api_contract.py"],
    },
    # 【2026-12-30 A1】stdout 日志路由（自 engine.py 拆出；纯搬移，行为不变）。
    "app_engine_log": {
        "path": "web/backend/app/engine_log.py",
        "target": "app.engine_log",
        "tests": ["web/backend/tests/test_tee_router_concurrency.py",
                  "web/backend/tests/test_engine_produced.py"],
    },
    # 【2026-12-30 A2】事件分片子系统中抽自 store.py（纯搬移；目标测试取事件/存储/契约面）。
    "app_event_store": {
        "path": "web/backend/app/event_store.py",
        "target": "app.event_store",
        "tests": ["web/backend/tests/test_store_events_split.py",
                  "web/backend/tests/test_store_recovery.py",
                  "web/backend/tests/test_perf_store.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    # 【2026-12-30 TaskRuntime 拆分】三个新模块（engine.py 132 → 72+13+35+12，共 132 不变）
    "app_engine_probe": {
        "path": "web/backend/app/engine_probe.py",
        "target": "app.engine_probe",
        "tests": ["web/backend/tests/test_engine_produced.py",
                  "web/backend/tests/test_task_timeout.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "app_engine_com": {
        "path": "web/backend/app/engine_com.py",
        "target": "app.engine_com",
        "tests": ["web/backend/tests/test_engine_produced.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "app_engine_sim": {
        "path": "web/backend/app/engine_sim.py",
        "target": "app.engine_sim",
        "tests": ["web/backend/tests/test_engine_produced.py",
                  "web/backend/tests/test_task_timeout.py"],
    },
    "app_engine_registry": {
        "path": "web/backend/app/engine_registry.py",
        "target": "app.engine_registry",
        "tests": ["web/backend/tests/test_engine_produced.py",
                  "web/backend/tests/test_task_timeout.py"],
    },
    "app_engine_modes": {
        "path": "web/backend/app/engine_modes.py",
        "target": "app.engine_modes",
        "tests": ["web/backend/tests/test_task_timeout.py"],
    },
    "app_tpl_moved": {
        "path": "web/backend/app/tpl_moved.py",
        "target": "app.tpl_moved",
        "tests": ["web/backend/tests/test_tpl_moved_fields.py"],
    },
    "app_com_visibility": {
        "path": "web/backend/app/com_visibility.py",
        "target": "app.com_visibility",
        "tests": ["web/backend/tests/test_com_visibility.py"],
    },
    "app_undo": {
        "path": "web/backend/app/undo.py",
        "target": "app.undo",
        "tests": ["web/backend/tests/test_api_contract.py",
                  "web/backend/tests/test_hardening_p2.py",
                  "web/backend/tests/test_undo_persistence.py"],
    },
    "app_weather_offline": {
        "path": "web/backend/app/weather_offline.py",
        "target": "app.weather_offline",
        "tests": ["web/backend/tests/test_weather_fetch.py"],
    },
    "app_weather_fetch": {
        "path": "web/backend/app/weather_fetch.py",
        "target": "app.weather_fetch",
        "tests": ["web/backend/tests/test_weather_fetch.py",
                  "web/backend/tests/test_weather_equivalence.py"],
    },
    "app_updates_staging": {
        "path": "web/backend/app/updates_staging.py",
        "target": "app.updates_staging",
        "tests": ["web/backend/tests/test_update.py"],
    },
    "app_audit": {
        "path": "web/backend/app/audit.py",
        "target": "app.audit",
        "tests": ["web/backend/tests/test_audit_log.py"],
    },
    # 【§470】`utils/` 纯函数层（不碰 COM/WPS，可完全离线驱动）。
    #   判错后果分两类：日志链（写错 = 事故无证据）、路径与性能开关（写错 = 落点/预算失准）。
    "utils_log": {
        "path": "src/monitor_tool/utils/log.py",
        "target": "monitor_tool.utils.log",
        "tests": [
            "tests/test_log_sanitize_rotate.py",
            "tests/test_log_redirect.py",
            "tests/test_log_structured.py",
        ],
    },
    "utils_log_redirect": {
        "path": "src/monitor_tool/utils/log_redirect.py",
        "target": "monitor_tool.utils.log_redirect",
        "tests": [
            "tests/test_log_redirect.py",
        ],
    },
    "utils_logging_bridge": {
        "path": "src/monitor_tool/utils/logging_bridge.py",
        "target": "monitor_tool.utils.logging_bridge",
        "tests": [
            "tests/test_logging_bridge.py",
        ],
    },
    "utils_paths": {
        "path": "src/monitor_tool/utils/paths.py",
        "target": "monitor_tool.utils.paths",
        "tests": [
            "tests/test_utils_paths.py",
        ],
    },
    "utils_perf_probe": {
        "path": "src/monitor_tool/utils/perf_probe.py",
        "target": "monitor_tool.utils.perf_probe",
        "tests": [
            "tests/test_perf_budget.py",
        ],
    },
    "utils_perf_switches": {
        "path": "src/monitor_tool/utils/perf_switches.py",
        "target": "monitor_tool.utils.perf_switches",
        "tests": [
            "tests/test_perf_budget.py",
        ],
    },
    "utils_xmlguard": {
        "path": "src/monitor_tool/utils/xmlguard.py",
        "target": "monitor_tool.utils.xmlguard",
        "tests": [
            "web/backend/tests/test_property_invariants.py",
        ],
    },
    "utils_authenticode": {
        "path": "src/monitor_tool/utils/authenticode.py",
        "target": "monitor_tool.utils.authenticode",
        "tests": [
            "tests/test_signing.py",
        ],
    },
    # 【§468】`wps/wps_registry.py` = ADR-4 特征清单（窗口类/按钮词/告警词/映像名）。
    #   判错后果：整条"认 WPS 弹窗"的判据面全部失配 —— 看起来像"WPS 没弹窗"，
    #   实际是清单缺项（静默漏点）。测试面是专属套件。
    "wps_registry": {
        "path": "src/monitor_tool/wps/wps_registry.py",
        "target": "monitor_tool.wps.wps_registry",
        "tests": [
            "tests/test_wps_registry.py",
        ],
    },
    # 【§468】`wps/wps_com.py` = COM 调用薄封装（_safe_com_op / 保存 / 关闭 / 导出）。
    #   判错后果：把超时当普通失败重试（再挂一遍）、或把真实故障吞掉。
    "wps_com": {
        "path": "src/monitor_tool/wps/wps_com.py",
        "target": "monitor_tool.wps.wps_com",
        "tests": [
            "tests/test_safe_com_op_dismiss.py",
            "tests/test_wps_com_date_query.py",
            "tests/test_com_guard.py",
        ],
    },
    # 【§468】`wps/wps_pdf.py` = PDF 导出主链（COM 直出 + UIA 后备 + 目标文件守卫）。
    #   判错后果：导出到**错误的路径**（覆盖用户文件）、或把失败报成成功。
    "wps_pdf": {
        "path": "src/monitor_tool/wps/wps_pdf.py",
        "target": "monitor_tool.wps.wps_pdf",
        "tests": [
            "tests/test_pdf_export_failure.py",
            "tests/test_pdf_mainline_behavior.py",
            "tests/test_pdf_target_guard.py",
            "tests/test_uia_fallback.py",
        ],
    },
    # 2026-12-31 A4v：UIA 交互与文件校验/收尾抽到 wps_pdf_uia.py / wps_pdf_files.py。
    "wps_pdf_uia": {
        "path": "src/monitor_tool/wps/wps_pdf_uia.py",
        "target": "monitor_tool.wps.wps_pdf_uia",
        "tests": [
            "tests/test_pdf_export_failure.py",
            "tests/test_pdf_mainline_behavior.py",
            "tests/test_pdf_target_guard.py",
            "tests/test_uia_fallback.py",
        ],
    },
    "wps_pdf_files": {
        "path": "src/monitor_tool/wps/wps_pdf_files.py",
        "target": "monitor_tool.wps.wps_pdf_files",
        "tests": [
            "tests/test_pdf_export_failure.py",
            "tests/test_pdf_mainline_behavior.py",
            "tests/test_pdf_target_guard.py",
            "tests/test_uia_fallback.py",
        ],
    },
    # 【§467】`wps/wps_window.py` = WPS 窗口枚举 / 弹窗看门狗（Win32 GUI 那一层）。
    #   判错后果：**误点用户对话框**（把"是否保存"当确认点）、漏消纳弹窗 ⇒ 宏挂住、
    #   或关闭时按错窗口（PostMessage 到别人的窗口）。测试面是两个专属套件。
    "wps_window": {
        "path": "src/monitor_tool/wps/wps_window.py",
        "target": "monitor_tool.wps.wps_window",
        "tests": [
            "tests/test_wps_window_behavior.py",
            "tests/test_wps_window_edge_paths.py",
        ],
    },
    # 2026-12-31 A4u：窗口枚举/弹窗识别/点击实现抽到 wps_window_ui.py。
    "wps_window_ui": {
        "path": "src/monitor_tool/wps/wps_window_ui.py",
        "target": "monitor_tool.wps.wps_window_ui",
        "tests": [
            "tests/test_wps_window_behavior.py",
            "tests/test_wps_window_edge_paths.py",
        ],
    },
    "wps_deadline": {
        "path": "src/monitor_tool/wps/wps_deadline.py",
        "target": "monitor_tool.wps.wps_deadline",
        "tests": [
            "tests/test_wps_window_behavior.py",
            "tests/test_run_core_resilience.py",
        ],
    },
    # 【§466】`wps/job_tree.py` = WPS 进程树枚举与 kill（M1-a 的落地实现）。
    #   判错后果：**杀到用户别的文档进程**（枚举误判）或 **该杀的不杀**（残留 WPS）。
    #   两个套件都要：`test_job_tree.py` 是本体，`test_com_guard.py` 覆盖"超时清场"接线。
    "job_tree": {
        "path": "src/monitor_tool/wps/job_tree.py",
        "target": "monitor_tool.wps.job_tree",
        "tests": [
            "tests/test_job_tree.py",
            "tests/test_com_guard.py",
        ],
    },
    "com_guard": {
        "path": "src/monitor_tool/wps/com_guard.py",
        "target": "monitor_tool.wps.com_guard",
        "tests": [
            "tests/test_com_guard.py",
        ],
    },
    # 2026-12-31 A4m：超时预算/ComCallTimeout/wedged/卡住线程抽到 com_state.py。
    "com_state": {
        "path": "src/monitor_tool/wps/com_state.py",
        "target": "monitor_tool.wps.com_state",
        "tests": [
            "tests/test_com_guard.py",
        ],
    },
    "com_support": {
        "path": "src/monitor_tool/core/com_support.py",
        "target": "monitor_tool.core.com_support",
        "tests": [
            "tests/test_chart_rows_online.py",
        ],
    },
    # 【§393 扩面 · 6 ⇒ 7】`core/date_plan.py` = 日期列清单的**唯一实现**。
    #   为什么挑它：日期清单解析错一格的后果不是"文案难看"，而是**整段数据写进错误的日期列**
    #   （跨月/闰年/进位/去重计数任意一处判反都不可逆），而它此前只有 `tests/_verify_guard_discrimination.py`
    #   里"一条判据一个注入"的抽样，**没有算子级全量**。文件 148 行 / 16 个决策点，规模小、跑得快，
    #   适合作为"入口层之外的核心数据模块"首例，替后续模块（run_rounds / run_session）探口径。
    #   ⚠ 两条口径差异（tokens/scan、严格/非严格）是**有意策略**不是缺陷 ⇒ 复核等价体时必须先读
    #   date_plan 模块 docstring 的三份实现对照表，别把"策略不同"记成"判据缺失"。
    "date_plan": {
        "path": "src/monitor_tool/core/date_plan.py",
        "target": "monitor_tool.core.date_plan",
        "tests": [
            "tests/test_date_plan.py",
        ],
    },
    # 【§395 扩面 · 7 ⇒ 8】`core/run_rounds.py` = **每轮编排**（"这一期从哪一列开始、写几列、
    #   什么时候停、异常怎么收"）。为什么挑它：判反一格的后果是**整期数据落在错误的列 / 少写一期 /
    #   多跑一轮**，且都在汇总表里不可逆。它被 14 个测试文件引用，判别面足够；这里只取**真正跑编排**
    #   的 4 个（其余是 E2E / 工具 / 快照辅助），避免每个变异体都要跑几千行外部依赖。
    "run_rounds": {
        "path": "src/monitor_tool/core/run_rounds.py",
        "target": "monitor_tool.core.run_rounds",
        "tests": [
            "tests/test_run_core_fake.py",
            "tests/test_run_core_resilience.py",
            "tests/test_run_core_pdf_name.py",
            "tests/test_run_snapshot.py",
            # 【2026-12-11 · F1-5′】逐轮预运行/中间落盘的备份失败告警与去重判据。
            "tests/test_backup_failure_visibility.py",
        ],
    },
    # 2026-12-31 A4o：逐轮纯 helper/中间保存判定/刷新抽到 run_rounds_pure.py。
    "run_rounds_pure": {
        "path": "src/monitor_tool/core/run_rounds_pure.py",
        "target": "monitor_tool.core.run_rounds_pure",
        "tests": [
            "tests/test_run_core_fake.py",
            "tests/test_run_core_resilience.py",
            "tests/test_run_core_pdf_name.py",
            "tests/test_run_snapshot.py",
            "tests/test_backup_failure_visibility.py",
        ],
    },
    # 【§396 扩面 · 8 ⇒ 9】`core/config_validate.py` = **参数值域校验**（配置值清洗 + 随机参数域）。
    #   为什么挑它：判反一格的两面都是真事故 —— 放宽 ⇒ 「min>max / 限差为负」这类非法参数被放行，
    #   数据整体镜像且无报错；收紧 ⇒ 合法配置被拒、用户被卡住（"错误文案也是契约"那条）。
    #   判别面取三处：域校验专套（§389 补的 32 条）+ 跨层一致性 + 配置随机参数 + 主链纯函数。
    "config_validate": {
        "path": "src/monitor_tool/core/config_validate.py",
        "target": "monitor_tool.core.config_validate",
        "tests": [
            "web/backend/tests/test_random_param_domain.py",
            "web/backend/tests/test_config_validate_cross.py",
            "web/backend/tests/test_tplconfig_random_params.py",
            "tests/test_run_core_pure.py",
        ],
    },
    # 【§397 扩面 · 9 ⇒ 10】`core/sampling_plan.py` = **抽样写入计划**（读哪一列、认哪些公式、
    #   哪些格子判为"可写"）。判反一格 ⇒ 写错列/覆盖不该写的格子，且属于"看起来有数"的静默错。
    #   判别面取计划本身的 4 个套件（计划 / 应用 / fail-safe / 接线），不拉真机 E2E。
    "sampling_plan": {
        "path": "src/monitor_tool/core/sampling_plan.py",
        "target": "monitor_tool.core.sampling_plan",
        "tests": [
            "tests/test_sampling_plan.py",
            "tests/test_sampling_apply.py",
            "tests/test_sampling_fail_safe.py",
            "tests/test_sampling_wiring.py",
        ],
    },
    # 【§398 扩面 · 10 ⇒ 11】`core/column_insert.py` = **插列与引用平移**（B 层）。
    #   为什么挑它：平移判错一格 ⇒ 表内公式指向错误的列，而表面"有数、无报错"
    #   （真机实测一次要平移 6951 条引用）。规模小（194 行）但决策密集。
    "column_insert": {
        "path": "src/monitor_tool/core/column_insert.py",
        "target": "monitor_tool.core.column_insert",
        "tests": [
            "tests/test_column_insert.py",
            "tests/test_column_prefill.py",
        ],
    },
    # 【§399 扩面 · 11 ⇒ 12】`core/weather_sync.py` = **天气回写与失败判定**。
    #   为什么挑它：判错会把"没取到"写成真值（或反过来把真值判成占位符）⇒ 报告上的天气栏
    #   静默失真，而这类错**在表里看不出来**（数字都长得像数）。
    #   判别面只取**三个专套件**（回写本体 / 日期对齐 / 图表行在线取数）：
    #   `test_run_core_fake.py` 单文件就 ~66s，拉进来会让每个变异体都付这笔钱（40 倍成本）
    #   而它覆盖的天气路径已在 §395 的 `run_rounds` 试点里跑过。
    "weather_sync": {
        "path": "src/monitor_tool/core/weather_sync.py",
        "target": "monitor_tool.core.weather_sync",
        "tests": [
            "tests/test_weather_sync.py",
            "tests/test_weather_date_align.py",
            "tests/test_chart_rows_online.py",
        ],
    },
    # 2026-12-31 A4h：日志列/失败结论/用户文案抽到 weather_verdict.py（纯搬移）。
    "weather_verdict": {
        "path": "src/monitor_tool/core/weather_verdict.py",
        "target": "monitor_tool.core.weather_verdict",
        "tests": [
            "tests/test_weather_sync.py",
            "tests/test_weather_date_align.py",
            "tests/test_chart_rows_online.py",
        ],
    },
    # 【§400 扩面 · 12 ⇒ 13】`core/run_single.py` = **单趟链**（与已覆盖的 run_rounds 对称）。
    #   为什么挑它：`run_rounds` 已 0.93，对称的另一半从没跑过 —— 两条链共用同一批语义
    #   （保存/回读/PDF/天气/日志），一边有判据另一边没有，正是"同语义两处实现"的典型盲区。
    #   判别面只用 `test_run_core_fake.py`（单趟链的端到端驱动就在那里，~66s/次）。
    "run_single": {
        "path": "src/monitor_tool/core/run_single.py",
        "target": "monitor_tool.core.run_single",
        "tests": [
            "tests/test_run_core_fake.py",
        ],
    },
    # 2026-12-31 A4l：_StageTimer/_update_links_to_summary 抽到 run_single_common.py。
    "run_single_common": {
        "path": "src/monitor_tool/core/run_single_common.py",
        "target": "monitor_tool.core.run_single_common",
        "tests": [
            "tests/test_run_core_fake.py",
        ],
    },
    # 【§401 扩面 · 13 ⇒ 14】`core/sheet_sync.py` = **工作表开关同步 + 宏调用的健壮壳**。
    #   为什么挑它：它决定"配置勾选**有没有真的落到表里**"（`_sync_config` / `_write_sheet_switches`）
    #   和"宏调用失败时**要不要重试/换变体**"（`run_macro_robust`）—— 两侧判反的后果分别是
    #   **用户勾了却没生效**（界面显示已启用、实际整期没跑）与**该放弃时死等/该重试时直接放弃**。
    #   判别面取三套：开关写入不覆盖、COM 表末行对齐、宏调用超时/变体的接线点。
    "sheet_sync": {
        "path": "src/monitor_tool/core/sheet_sync.py",
        "target": "monitor_tool.core.sheet_sync",
        "tests": [
            "tests/test_write_switches_no_overwrite.py",
            "tests/test_comsheet_maxrow_alignment.py",
            "tests/test_com_guard.py",
        ],
    },
    # 【§402 扩面 · 14 ⇒ 15】`core/run_shift.py` = **T1「本次→上次」平移链**。
    #   为什么挑它：这是全仓最"判反即静默错数据"的一段 —— 平移把区间复制成镜像/错位，
    #   表面有数、无报错，污染 11 张表（记忆里 §373 那一族事故的现场）。657 行却只有两个判别面。
    "run_shift": {
        "path": "src/monitor_tool/core/run_shift.py",
        "target": "monitor_tool.core.run_shift",
        "tests": [
            "tests/test_prefill_shift.py",
            "tests/test_run_core_fake.py",
        ],
    },
    # 2026-12-31 A4i：预平移纯判定/列读写 helper 抽到 run_shift_plan.py（纯搬移）。
    "run_shift_plan": {
        "path": "src/monitor_tool/core/run_shift_plan.py",
        "target": "monitor_tool.core.run_shift_plan",
        "tests": [
            "tests/test_prefill_shift.py",
            "tests/test_run_core_fake.py",
        ],
    },
    # 【§403 扩面 · 15 ⇒ 16】`core/module_autofill.py` = **模块体检与补全（纯 zip/XML 侧）**。
    #   为什么挑它：它直接改 xlsm 的 zip 部件（新增工作表 / 改 dimension / 写外链），
    #   判错就是"文件能打开但结构不对"——最坏会造出**同名表**（Excel 打开即报错）
    #   或让日报表指向不存在的汇总表（`#REF!`）。全模块不打 COM ⇒ 变异跑得快。
    "module_autofill": {
        "path": "src/monitor_tool/core/module_autofill.py",
        "target": "monitor_tool.core.module_autofill",
        "tests": [
            "tests/test_module_autofill.py",
            "tests/test_daily_discovery.py",
            "tests/test_weather_city_nanjing.py",
        ],
    },
    "weather_sheet_probe": {
        "path": "src/monitor_tool/core/weather_sheet_probe.py",
        "target": "monitor_tool.core.weather_sheet_probe",
        "tests": [
            "tests/test_module_autofill.py",
            "tests/test_daily_discovery.py",
            "tests/test_weather_city_nanjing.py",
        ],
    },
    "autofill_xml": {
        "path": "src/monitor_tool/core/autofill_xml.py",
        "target": "monitor_tool.core.autofill_xml",
        "tests": [
            "tests/test_module_autofill.py",
            "tests/test_daily_discovery.py",
            "tests/test_weather_city_nanjing.py",
        ],
    },
    # 【§404 扩面 · 16 ⇒ 17】`core/rerun_period.py` = **重跑指定期**（快照 + 计划 + 恢复）。
    #   为什么挑它：它决定"回到哪一份快照、重跑第几期、恢复后清理哪些"——判错就是
    #   **覆盖掉用户唯一的好快照**，或"重跑了一期却报成功"（数据没回去）。
    #   判别面：单元（快照命名/裁剪/计划）+ 后端 API 契约（两处各有一半语义）。
    "rerun_period": {
        "path": "src/monitor_tool/core/rerun_period.py",
        "target": "monitor_tool.core.rerun_period",
        "tests": [
            "tests/test_rerun_period.py",
            "web/backend/tests/test_rerun_api.py",
        ],
    },
    # 【§412 扩面 · 23 ⇒ 24】`core/sampling_apply.py` = **A 层抽样的落地执行**
    #   （写计划到工作表 / 合并单元格安全写 / 批量数组写 / 写入后逐格核对）。
    #   判错 = 抽样值写错格、合并格被拆、或"写进去了但读回不一致"却报成功。
    # 【§414 扩面 · 25 ⇒ 26】`core/formula_write_plan.py` = **P1 的唯一写入计划生成器**。
    #   它决定"每一期要写哪些格、写成什么公式"，判错 = 公式落到错误的行/列、
    #   OFFSET 基准列判错（插入新列后指向旧列）、宏不写的行被 Python 写进去（不可逆）。
    #   首跑 **1/33 = 0.0303**（迄今最低）：判别面只有执行器套件，而计划生成器
    #   一个判据都没有 ⇒ 补 14 条行为判据进 `test_p1_formula_apply.py`（同一 P1 链，
    #   不新建套件 ⇒ 套件总数与文档指针不动）⇒ **33/33 = 1.0**（第九个零容忍）。
    # 【§415 扩面 · 26 ⇒ 27】`core/sheet_profile.py` = **表结构识别层**（宏 `MF_DetectSheet` 的
    #   Python 对应物）：哪几列是日期、哪一列是点号、有几块、追加列在哪、分析区边界在哪。
    #   它判错 = 后面所有写入（抽样 / 平移 / 公式计划）都作用在错的列与错的行上。
    # 【§416 扩面 · 27 ⇒ 28】`core/chart_rows.py` = **时程图源行修复**（把新追加的期
    #   接到时程曲线上）：定位图表 XML 的行号 / 用基线列校准「时程行 ↔ 分析区行」映射 /
    #   写新列。判错 = 曲线右端仍是平直线（用户看得见的"这期没数据"），且不报错。
    # 【§417 扩面 · 28 ⇒ 29】`core/point_scan.py` = **逐测点参数扫描**（openpyxl 侧）：
    #   哪些表是数据表 / 每表怎么分组 / 表级参数取哪一格 / 点号与二次键怎么合并。
    #   判错 = 界面上列出的测点少几个或多几个、参数取到隔壁格 —— 用户看着"数不对"却无处可查。
    # 【§418 扩面 · 29 ⇒ 30】`core/weather_post.py` = **宏后天气收尾**（判定三态 / 接管 /
    #   回写天气表 / 失败留痕）。判错 = 天气没取到却写上一期旧值，或取到了却被判失败 ⇒
    #   报告里出现"昨天的天气"或"N/A"，两者都不报错。
    # 【§419 扩面 · 30 ⇒ 31】`core/run_params.py` = **运行参数归一唯一源**（期数 / 种子 /
    #   倍速 / PDF 模式 / 重算模式 / 宏名 / 确认阈值 / 摘要文案）。判错 = 用户填 8 期跑 1 期、
    #   种子被悄悄归 0（随机不可复现）、PDF 模式落回默认 —— 全部无报错。
    # 【§420 扩面 · 31 ⇒ 32】`core/sampling_wiring.py` = **A/B 两臂的抽样接线**
    #   （种子推导 / 日期段识别 / 抽样源列定位 / 快照 / 落地调度）。
    #   判错 = 抽样用错种子（不可复现）、源列认错（写进观测数据列）、
    #   灰度表被绕过 —— 全部"看起来有数"。
    # 【§421 扩面 · 32 ⇒ 33】`core/weather_text.py` = **天气文本口径的唯一实现**
    #   （WMO 码表 / 描述归一 / 风向 / 保留表头）。判错 = 报告里的天气文字与宏不一致
    #   （同一期软件接管与宏接管给出不同字样），或风向整体偏移 45°。
    # 【§422 扩面 · 33 ⇒ 34】`core/merge_probe.py` = **合并格锚点的批量探测**。
    #   三态契约：False=无合并 / True=整块一个合并区 / None=混合 ⇒ **回退逐格**。
    #   判错 = 把 None 当 False ⇒ 合并行的值写到非左上格 ⇒ WPS **静默丢值**。
    # 【§423 扩面 · 34 ⇒ 35】`core/template_contract.py` = **模板结构契约**（宏之前的前置断言）：
    #   表名 / 命名区域 / 必填列 / 数据块规模。判错 = 契约该报的不报（模板被改坏仍开跑
    #   ⇒ 产出"看起来完整、实际空"），或该放行的不放（合法模板被拒，用户被卡住）。
    # 【§424 扩面 · 35 ⇒ 36】`core/config_io.py` = **配置读写**（读现存配置 / 保存新配置 /
    #   合并保留宏）。判错 = 用户设置没写进去（界面显示已保存）、或保存时把宏/格式冲掉。
    # 【§425 扩面 · 36 ⇒ 37】`core/let_params.py` = **LET 公式里的参数解析**
    #   （noise/alarm/step 的唯一来源）。判错 = 界面上显示"沿用"但实际取到的是
    #   上一格的值 / 报警线整列丢失。
    # 【§426 扩面 · 37 ⇒ 38】`core/p1_formula_apply.py` = **P1 COM 执行器**（默认关）：
    #   公式格走 `.Formula`、静态值走 `.Value2`、批量失败整段回退逐格。判错 =
    #   公式写成文本（WPS 不重算）或批量失败时丢格。
    # 【§427 扩面 · 38 ⇒ 39】`core/run_record.py` = **运行记录**（落盘台账 / 成败判定 / 摘要）。
    #   判错 = 台账说"成功"而实际没写、或失败原因丢失，事后无从复盘。
    "run_record": {
        "path": "src/monitor_tool/core/run_record.py",
        "target": "monitor_tool.core.run_record",
        "tests": [
            "tests/test_run_record.py",
        ],
    },
    "p1_formula_apply": {
        "path": "src/monitor_tool/core/p1_formula_apply.py",
        "target": "monitor_tool.core.p1_formula_apply",
        "tests": [
            "tests/test_p1_formula_apply.py",
        ],
    },
    "let_params": {
        "path": "src/monitor_tool/core/let_params.py",
        "target": "monitor_tool.core.let_params",
        "tests": [
            "tests/test_sheet_profile.py",
        ],
    },
    "config_io": {
        "path": "src/monitor_tool/core/config_io.py",
        "target": "monitor_tool.core.config_io",
        "tests": [
            "tests/test_save_config_preserves_macro.py",
            "tests/test_recognition_readonly_equivalence.py",
        ],
    },
    "template_contract": {
        "path": "src/monitor_tool/core/template_contract.py",
        "target": "monitor_tool.core.template_contract",
        "tests": [
            "tests/test_template_contract.py",
        ],
    },
    "merge_probe": {
        "path": "src/monitor_tool/core/merge_probe.py",
        "target": "monitor_tool.core.merge_probe",
        "tests": [
            "tests/test_sampling_apply.py",
        ],
    },
    "weather_text": {
        "path": "src/monitor_tool/core/weather_text.py",
        "target": "monitor_tool.core.weather_text",
        "tests": [
            "tests/test_weather_text.py",
        ],
    },
    "sampling_wiring": {
        "path": "src/monitor_tool/core/sampling_wiring.py",
        "target": "monitor_tool.core.sampling_wiring",
        "tests": [
            "tests/test_sampling_wiring.py",
        ],
    },
    "run_params": {
        "path": "src/monitor_tool/core/run_params.py",
        "target": "monitor_tool.core.run_params",
        "tests": [
            "tests/test_run_core_pure.py",
        ],
    },
    "weather_post": {
        "path": "src/monitor_tool/core/weather_post.py",
        "target": "monitor_tool.core.weather_post",
        "tests": [
            "tests/test_weather_sync.py",
            "tests/test_weather_date_align.py",
        ],
    },
    "point_scan": {
        "path": "src/monitor_tool/core/point_scan.py",
        "target": "monitor_tool.core.point_scan",
        "tests": [
            "tests/test_point_scan.py",
            "tests/test_sheet_profile.py",
        ],
    },
    "chart_rows": {
        "path": "src/monitor_tool/core/chart_rows.py",
        "target": "monitor_tool.core.chart_rows",
        "tests": [
            "tests/test_chart_rows_online.py",
        ],
    },
    "sheet_profile": {
        "path": "src/monitor_tool/core/sheet_profile.py",
        "target": "monitor_tool.core.sheet_profile",
        "tests": [
            "tests/test_sheet_profile.py",
        ],
    },
    "formula_write_plan": {
        "path": "src/monitor_tool/core/formula_write_plan.py",
        "target": "monitor_tool.core.formula_write_plan",
        "tests": [
            "tests/test_p1_formula_apply.py",
        ],
    },
    "sampling_apply": {
        "path": "src/monitor_tool/core/sampling_apply.py",
        "target": "monitor_tool.core.sampling_apply",
        "tests": [
            "tests/test_sampling_apply.py",
            "tests/test_sampling_fail_safe.py",
            "tests/test_sampling_wiring.py",
        ],
    },
    # 【§410 扩面 · 22 ⇒ 23】`core/run_core.py` = **主入口 + COM 适配层 + 种子注入**。
    #   1133 行、49 个测试文件直接引用；判错 = 整轮数据错 / COM 调用错 / 随机值不可复现。
    "run_core": {
        "path": "src/monitor_tool/core/run_core.py",
        "target": "monitor_tool.core.run_core",
        "tests": [
            "tests/test_run_core_fake.py",
            "tests/test_run_core_pure.py",
            "tests/test_run_core_pdf_name.py",
            "tests/test_find_open_workbook.py",
            "tests/test_zombie_diagnose.py",
            "tests/test_start_failure_hint.py",
            # 【A-37 · WP-07（2026-12-28）】行覆盖前置 + 存活体击杀（独立新套件）。
            "tests/test_wp07_coverage.py",
        ],
    },
    # 2026-12-31 A4x：环境/上下文/准备层拆到 run_core_env.py / run_core_context.py / run_core_prep.py。
    "run_core_env": {
        "path": "src/monitor_tool/core/run_core_env.py",
        "target": "monitor_tool.core.run_core_env",
        "tests": [
            "tests/test_run_core_fake.py",
            "tests/test_run_core_pure.py",
            "tests/test_run_core_pdf_name.py",
            "tests/test_find_open_workbook.py",
            "tests/test_zombie_diagnose.py",
            "tests/test_start_failure_hint.py",
            "tests/test_wp07_coverage.py",
        ],
    },
    "run_core_context": {
        "path": "src/monitor_tool/core/run_core_context.py",
        "target": "monitor_tool.core.run_core_context",
        "tests": [
            "tests/test_run_core_fake.py",
            "tests/test_run_core_pure.py",
            "tests/test_run_core_pdf_name.py",
            "tests/test_find_open_workbook.py",
            "tests/test_zombie_diagnose.py",
            "tests/test_start_failure_hint.py",
            "tests/test_wp07_coverage.py",
        ],
    },
    "run_core_prep": {
        "path": "src/monitor_tool/core/run_core_prep.py",
        "target": "monitor_tool.core.run_core_prep",
        "tests": [
            "tests/test_run_core_fake.py",
            "tests/test_run_core_pure.py",
            "tests/test_run_core_pdf_name.py",
            "tests/test_find_open_workbook.py",
            "tests/test_zombie_diagnose.py",
            "tests/test_start_failure_hint.py",
            "tests/test_wp07_coverage.py",
        ],
    },
    # 【§409 扩面 · 21 ⇒ 22】`core/template_recog.py` = **模板/宏识别层**（认配置表、天气表、
    #   监测表、宏入口解析、宏丢失/过时体检）。判错 = 认错表 ⇒ 参数/数据写进错误的受害人表。
    "template_recog": {
        "path": "src/monitor_tool/core/template_recog.py",
        "target": "monitor_tool.core.template_recog",
        "tests": [
            "tests/test_macro_lost.py",
            "tests/test_recognition_readonly_equivalence.py",
            "tests/test_readback_summary.py",
            "tests/test_silent_except_logging.py",
            # §409 首跑只有 22/72（0.31）——首版判别面漏了打分/选优/宏解析/标记体检。
            # 下列两套**文件本身不改**（只在本模块判别面里引用）⇒ 不牵连 template_patch 基线。
            "tests/test_template_macro.py",
            "tests/test_resolve_macro_entry.py",
        ],
    },
    # 2026-12-31 A4n：宏解析/TZFIX 校验实现抽到 template_macro_checks.py。
    "template_macro_checks": {
        "path": "src/monitor_tool/core/template_macro_checks.py",
        "target": "monitor_tool.core.template_macro_checks",
        "tests": [
            "tests/test_macro_lost.py",
            "tests/test_recognition_readonly_equivalence.py",
            "tests/test_readback_summary.py",
            "tests/test_silent_except_logging.py",
            "tests/test_template_macro.py",
            "tests/test_resolve_macro_entry.py",
        ],
    },
    # 【§408 扩面 · 20 ⇒ 21】`core/template_patch.py` = **宏补丁的落盘与校验层**（编解码 / zip 原地基换 /
    #   供体注入 / 关系修复 / 体检升级）。红线三条都压在这里：宏与部件不得销毁、zip 原地替换（不用 wb.save()）、
    #   PDF 版式复用 WPS 原生。判错一格 = 宏丢了 / JDEData.bin 丢了 / 备份被覆盖且用户不知。
    "template_patch": {
        "path": "src/monitor_tool/core/template_patch.py",
        "target": "monitor_tool.core.template_patch",
        "tests": [
            "tests/test_template_macro.py",
            "tests/test_donor_integrity.py",
            "tests/test_macro_rel_guard.py",
            "tests/test_repair_donor_selection.py",
            "tests/test_resolve_macro_entry.py",
            "tests/test_affected_selection.py",
            "tests/test_dep_direction.py",
            "tests/test_wp07_template_donor.py",
        ],
    },
    # 2026-12-31 A4q：donor 注入/关系修复/zip 重写/verify/upgrade 实现抽到 template_patch_ops.py。
    "template_patch_ops": {
        "path": "src/monitor_tool/core/template_patch_ops.py",
        "target": "monitor_tool.core.template_patch_ops",
        "tests": [
            "tests/test_template_macro.py",
            "tests/test_donor_integrity.py",
            "tests/test_macro_rel_guard.py",
            "tests/test_repair_donor_selection.py",
            "tests/test_resolve_macro_entry.py",
            "tests/test_affected_selection.py",
            "tests/test_dep_direction.py",
            "tests/test_wp07_template_donor.py",
        ],
    },
    "template_bin": {
        "path": "src/monitor_tool/core/template_bin.py",
        "target": "monitor_tool.core.template_bin",
        "tests": [
            "tests/test_template_macro.py",
            "tests/test_donor_integrity.py",
            "tests/test_macro_rel_guard.py",
            "tests/test_repair_donor_selection.py",
            "tests/test_resolve_macro_entry.py",
            "tests/test_wp07_template_donor.py",
        ],
    },
    # 【§407 扩面 · 19 ⇒ 20】`core/run_session.py` = **一次运行的编排层**（开簿/准备/收尾/回读/停机）。
    #   为什么挑它：它是"一次运行"的唯一主干 —— 判错的影响面是**整轮**（打开失败被静默放过、
    #   收尾把成功报成失败、停机阶段漏关实例）。1093 行、此前只有间接用例覆盖。
    "run_session": {
        "path": "src/monitor_tool/core/run_session.py",
        "target": "monitor_tool.core.run_session",
        "tests": [
            "tests/test_run_core_resilience.py",
            "tests/test_run_core_fake.py",
            # 【2026-12-11 · F1-5′】收尾保存的备份失败告警必须进结果对象+摘要。
            "tests/test_backup_failure_visibility.py",
        ],
    },
    # 2026-12-31 A4w：诊断层与收尾层拆到 run_session_diag.py / run_session_finish.py。
    "run_session_diag": {
        "path": "src/monitor_tool/core/run_session_diag.py",
        "target": "monitor_tool.core.run_session_diag",
        "tests": [
            "tests/test_run_core_resilience.py",
            "tests/test_run_core_fake.py",
            "tests/test_backup_failure_visibility.py",
        ],
    },
    "run_session_finish": {
        "path": "src/monitor_tool/core/run_session_finish.py",
        "target": "monitor_tool.core.run_session_finish",
        "tests": [
            "tests/test_run_core_resilience.py",
            "tests/test_run_core_fake.py",
            "tests/test_backup_failure_visibility.py",
        ],
    },
    # 【§406 扩面 · 18 ⇒ 19】`core/template_steps_prefill.py` = **宏注入的十步"已打补丁"判定**。
    #   为什么挑它：每一步都靠"源码里是否已有这段补丁"来决定要不要再注入 ——
    #   判定写反的后果是**重复注入**（同一段补丁出现两次 ⇒ 宏语法错/行为翻倍）
    #   或**该注入却没注入**（模板缺能力但报告说"已是最新"）。
    "template_steps_prefill": {
        "path": "src/monitor_tool/core/template_steps_prefill.py",
        "target": "monitor_tool.core.template_steps_prefill",
        "tests": [
            "tests/test_template_steps_split.py",
            "tests/test_template_patch_steps.py",
        ],
    },
    # 【§455 扩面 · 63 ⇒ 64】`core/template_steps_vectorize.py` = 步骤 25「速率修正整块写」
    #   （宏内可计时总量 43% 的那一段）。它决定"整块写还是逐格写"，判错的方向是
    #   **合并区非锚点格被清空 / AUTO 重算下崩 WPS / 该加速的没加速**。
    #   ⚠ 审计选错了目标测试：§451 统一把 4 个 `template_steps_*` 指向 `test_template_macro.py`
    #   ⇒ 只有 6/15 = 0.4000；本模块的**专测**是 `test_template_patch_steps.py`
    #   （9 条 step25 用例）⇒ 实测 **13/15**，补 2 条后 **15/15**。
    #   ⇒ 收编口径以专测为准（"验证对象选错 = 结论错"）。
    "template_steps_vectorize": {
        "path": "src/monitor_tool/core/template_steps_vectorize.py",
        "target": "monitor_tool.core.template_steps_vectorize",
        "tests": [
            "tests/test_template_patch_steps.py",
        ],
    },
    # 【§460 扩面 · 66 ⇒ 67】`core/template_steps_detect.py` = 步骤 11~18（检测批量化 /
    #   块头行同步 / 续列入口 / 检测过滤 / 作用域上提 / 生成参数回退 / 静默修复 / 配置表识别）。
    #   为什么此前只有 17/28：这 8 步的判定全是 `if <旧锚点> in js: 替换`，**只在旧世代模板**
    #   上走得到；真模板已是当前世代，`archive/` 的旧模板是业务数据不入库
    #   ⇒ 补一份**合成旧世代样本**（`tests/test_template_patch_steps.py::OLD_GEN_DETECT_JS`）
    #   ⇒ **28/28 = 1.0000**（第二十二个零容忍）。
    #   ⚠ 目标测试取两个文件：macro 套件（真模板主路径 / 幂等）+ steps 套件（合成旧样本）。
    "template_steps_detect": {
        "path": "src/monitor_tool/core/template_steps_detect.py",
        "target": "monitor_tool.core.template_steps_detect",
        "tests": [
            "tests/test_template_macro.py",
            "tests/test_template_patch_steps.py",
        ],
    },
    # 【§461 扩面 · 67 ⇒ 69】后加步 26~29（`extras`）与兼容层（`writeback`）。
    #   存活体与 §460 同源：判定是「双判（标记 + 函数/值）/ 部分缺」这类**只在异常组合**
    #   下才分叉的分支（真模板两条件恒同时成立 ⇒ 变异看不出差别）。
    #   ⇒ 用**最小合成串**把每个组合单独摆出来（不造整份旧世代样本）。
    #   extras 审计 11/16 ⇒ 补 4 条 + 1 条不可达边界复核 ⇒ **15/16**；
    #   writeback 审计 18/21 ⇒ 补 2 条（两个方向各一）⇒ **21/21 = 1.0000**（第二十四个零容忍）。
    "template_steps_extras": {
        "path": "src/monitor_tool/core/template_steps_extras.py",
        "target": "monitor_tool.core.template_steps_extras",
        "tests": [
            "tests/test_template_macro.py",
            "tests/test_template_patch_steps.py",
        ],
    },
    "template_steps_writeback": {
        "path": "src/monitor_tool/core/template_steps_writeback.py",
        "target": "monitor_tool.core.template_steps_writeback",
        "tests": [
            "tests/test_template_macro.py",
            "tests/test_template_patch_steps.py",
        ],
    },
    # 【§455 补注册缺口】`jsa_parts` / `template_steps_prefill_rows` 在 §454 已"直接收编"进
    #   基线，却**没登记到本表** ⇒ `--module <name>` 选不到它们，只能 `--module all`
    #   （整份覆盖 64 个模块）。§455 改了共用测试文件后立刻撞上这一条：
    #   "测试变了必须重跑该模块"，而重跑入口不存在。⇒ 补登记，形状与原审计一致。
    "jsa_parts": {
        "path": "src/monitor_tool/core/jsa_parts.py",
        "target": "monitor_tool.core.jsa_parts",
        "tests": [
            "tests/test_macro_rel_guard.py",
        ],
    },
    "template_steps_prefill_rows": {
        "path": "src/monitor_tool/core/template_steps_prefill_rows.py",
        "target": "monitor_tool.core.template_steps_prefill_rows",
        "tests": [
            "tests/test_template_patch_steps.py",
        ],
    },
    # 【§405 扩面 · 17 ⇒ 18】`core/random_inject.py` = **随机参数注入源头**（1322 行，全仓最大单体）。
    #   为什么挑它：它决定"每个参数写进哪一格、写什么值、写不进去时算成功还是失败"——
    #   判错就是**整张表的参数错位/整体平移**（记忆里 §373 那一族事故的现场），
    #   而表面"格子有数、无报错"。判别面取四套：写回后端 / 边界路径 / 参数完整性 / 写路径护栏。
    "random_inject": {
        "path": "src/monitor_tool/core/random_inject.py",
        "target": "monitor_tool.core.random_inject",
        "tests": [
            "tests/test_random_inject_write_backend.py",
            "tests/test_random_inject_edge_paths.py",
            "tests/test_param_integrity.py",
            "tests/test_write_path_guards.py",
        ],
    },
    # 2026-12-31 A4t：识别/计划层拆到 random_inject_detect.py / random_inject_plan.py。
    "random_inject_detect": {
        "path": "src/monitor_tool/core/random_inject_detect.py",
        "target": "monitor_tool.core.random_inject_detect",
        "tests": [
            "tests/test_random_inject_write_backend.py",
            "tests/test_random_inject_edge_paths.py",
            "tests/test_param_integrity.py",
            "tests/test_write_path_guards.py",
        ],
    },
    "random_inject_plan": {
        "path": "src/monitor_tool/core/random_inject_plan.py",
        "target": "monitor_tool.core.random_inject_plan",
        "tests": [
            "tests/test_random_inject_write_backend.py",
            "tests/test_random_inject_edge_paths.py",
            "tests/test_param_integrity.py",
            "tests/test_write_path_guards.py",
        ],
    },
    "random_param_domain": {
        "path": "src/monitor_tool/core/random_param_domain.py",
        "target": "monitor_tool.core.random_param_domain",
        "tests": [
            "tests/test_random_inject_write_backend.py",
            "tests/test_random_inject_edge_paths.py",
            "tests/test_param_integrity.py",
            "tests/test_write_path_guards.py",
        ],
    },
    # 【§189 · A-12④】覆盖面补到 **A26 那一类**（入口层 / 裁决层）。
    # 为什么挑这两个：陷阱清单 A26 的教训是「包装层/替身层出错时报错会借用被测对象的
    # 语气 ⇒ 入口短路让判据**从没执行到那一行」**。readback / limit_judge 已经证明
    # "判官模块"用这套算子能杀到 97%，而**出口与路径裁决**这两处此前只在行口径覆盖率里
    # "看着被覆盖了"——行覆盖看得见"这行走过"，看不见"这行的两个分支都走过"。
    "netguard": {
        "path": "web/backend/app/netguard.py",
        "target": "app.netguard",
        "tests": [
            "web/backend/tests/test_netguard.py",
        ],
    },
    "pathguard": {
        "path": "web/backend/app/pathguard.py",
        "target": "app.pathguard",
        "tests": [
            "web/backend/tests/test_path_policy.py",
            "web/backend/tests/test_property_invariants.py",
        ],
    },
    # 【§209 补测 · §210 并入】覆盖面 4 ⇒ 5：补**日期链对齐**这一处决策密集点。
    #   `weather_align.py` 是 §186 新立的链对齐（顺链找上游输入格 + 写整数序列号），分支全是
    #   "这条链认得出吗 / 写完复核对上了吗"，正是决策运算符变异能吃到的形状。
    #   ⚠ 同一轮也试过 `core/sampling.py`（163 个体 / 138 杀 / 24 存活 / 1 超时 = 0.8519，187.7s）：
    #     24 条存活里多数是**边界判据缺失**（`Lt->LtE` 之类只有取到边界值才杀得掉），逐条补用例是
    #     独立一轮的活 ⇒ 本轮不并入，缺口清单（行号 + 变异类型）记在台账 W3-5② 那一格。
    #   并入 weather_align 前先补了 3 条判据（`test_weather_date_align.py` 的五之二组）——
    #   首跑 40/45 杀，补完后 **44/45 杀（0.9778）**，唯一存活是 max 取值的并列序等价体（有复核正文）。
    "weather_align": {
        "path": "src/monitor_tool/core/weather_align.py",
        "target": "monitor_tool.core.weather_align",
        "tests": [
            "tests/test_weather_date_align.py",
            "tests/test_weather_sync.py",
        ],
    },
    # 【§212 · W3-5② 后半并入】`core/sampling.py` = A 层抽样内核（决策最密集的一处）。
    #   §209 首跑 163 体 / 138 杀 / **24 存活 / 1 超时** = 0.8519 ⇒ 当时判「先补判据再并入」；
    #   §212 逐条分诊后并入：**22 条是真缺口** ⇒ 补 10 条边界行为判据（`tests/test_sampling.py` 第 5 组，
    #     每条注明要杀的 id）⇒ 138 → 160 杀；**2 条是真等价**（`cmp-003` ‖ `bool-007`，复核正文在基线里，
    #     对拍证据见那两段 review）；**1 条超时**（`cmp-027`：`postfix` 的 while 判据被写反 ⇒ 既不消费
    #     token 也不退出 ⇒ 死循环，只能撞 `_TIMEOUT` 被排除，而基线要求 error/timeout = 0）⇒
    #     该处已改成**有界推进**写法（上界 = 进入时剩余 token 数 ⇒ 每轮至多消费一个 ⇒ 真上界成立），
    #     于是同一头变异必被断言杀掉而非拖到超时 ⇒ 复跑 **161 杀 / 2 存活 = 0.9877，timeout=0**。
    #   ⚠ 这条改动落在 `src/**` ⇒ **T6 债第六笔**（与 §204 那批前端改动一起随下一版构建结清）。
    "sampling": {
        "path": "src/monitor_tool/core/sampling.py",
        "target": "monitor_tool.core.sampling",
        "tests": [
            "tests/test_sampling.py",
            "tests/test_sampling_apply.py",
            "tests/test_sampling_plan.py",
            "tests/test_sampling_fail_safe.py",
            "tests/test_sampling_wiring.py",
        ],
    },
    # 2026-12-31 A4r：抽样内核按解析/求值/形态三块拆分（sampling.py 仅门面）。
    "sampling_parser": {
        "path": "src/monitor_tool/core/sampling_parser.py",
        "target": "monitor_tool.core.sampling_parser",
        "tests": [
            "tests/test_sampling.py",
            "tests/test_sampling_apply.py",
            "tests/test_sampling_plan.py",
            "tests/test_sampling_fail_safe.py",
            "tests/test_sampling_wiring.py",
        ],
    },
    "sampling_eval": {
        "path": "src/monitor_tool/core/sampling_eval.py",
        "target": "monitor_tool.core.sampling_eval",
        "tests": [
            "tests/test_sampling.py",
            "tests/test_sampling_apply.py",
            "tests/test_sampling_plan.py",
            "tests/test_sampling_fail_safe.py",
            "tests/test_sampling_wiring.py",
        ],
    },
    "sampling_shape": {
        "path": "src/monitor_tool/core/sampling_shape.py",
        "target": "monitor_tool.core.sampling_shape",
        "tests": [
            "tests/test_sampling.py",
            "tests/test_sampling_apply.py",
            "tests/test_sampling_plan.py",
            "tests/test_sampling_fail_safe.py",
            "tests/test_sampling_wiring.py",
        ],
    },
    # 【§413 扩面 · 24 ⇒ 25】`core/backup.py` = **备份的列举 / 描述 / 恢复 / 撤销**。
    #   这是全仓**唯一会覆盖用户汇总表**的模块：`restore_from_backup` 用一份备份
    #   覆写当前工作簿，判错 = 恢复到错误的文件 / 把用户唯一的好版本覆盖掉 / 在
    #   文件被 WPS 占用时静默覆盖未保存改动。撤销口径（预运行快照优先）判反 ⇒
    #   用户以为整轮已回滚、继续叠加操作 ⇒ 数据不可逆错乱。
    "backup": {
        "path": "src/monitor_tool/core/backup.py",
        "target": "monitor_tool.core.backup",
        "tests": [
            "tests/test_backup_behavior.py",
            "tests/test_backup_describe.py",
            "tests/test_backup_restore_safety.py",
            "tests/test_backup_retention.py",
            "tests/test_backup_line_summary.py",
            "tests/test_backup_dialog_branches.py",
        ],
    },
    # 【§496 扩面 · 104 ⇒ 106】TM-01b / TM-27 的两段判据代码是 2026-12-01 才落地的
    #   （§481 / §492），至今只经「真模板 0 命中 + 污染快照 12 格」一次性对照，没有算子级判别力：
    #   · `param_shape`（形态检测器本体）判反一格有两个反向后果 —— 把全参数化模板误报成
    #     半参数化（对客户说「你的公式写死了」），或把真硬编码漏成「通过」
    #     （`ACTION` 里那句「改成全参数化」的处置建议直接消失）；
    #   · `half_param_scan`（整簿扫描）判反一格 = 撞上限提前返回却没标 `truncated`
    #     ⇒ 预检把「没扫完」记成「查过没问题」，TM-27 的前提「截断必须可见」当场失效。
    #   ⚠ 判据面刻意分清：`param_shape` 取 TM-01b 段（`test_param_integrity.py`，它同时是
    #   `random_inject` 的判据面 ⇒ 在那边加用例必须连带重跑 random_inject）；
    #   `half_param_scan` 取预检接线套件（截断可见那两条只在这里）。
    "param_shape": {
        "path": "src/monitor_tool/core/param_shape.py",
        "target": "monitor_tool.core.param_shape",
        "tests": [
            "tests/test_param_integrity.py",
        ],
    },
    "half_param_scan": {
        "path": "src/monitor_tool/core/half_param_scan.py",
        "target": "monitor_tool.core.half_param_scan",
        "tests": [
            "tests/test_template_precheck.py",
        ],
    },
    # 【§505 扩面 · 106 ⇒ 107】`alarm_check`（§492 从 template_precheck 下沉的阈值读取，
    #   2026-12-02 落地，至今只经 test_template_precheck 的间接覆盖，没有算子级判别力）：
    #   判反一格的后果是「报警线读错」—— 下界/上界互换、汇总文案格被当判定格、
    #   同表两种形态静默取第一行 —— 全部是「界面显示配置正常、实际限差对不上」的静默错。
    #   判别面取预检套件（它同时是 half_param_scan 的判据面 ⇒ 在那边加用例必须连带
    #   重跑 half_param_scan）。
    "alarm_check": {
        "path": "src/monitor_tool/core/alarm_check.py",
        "target": "monitor_tool.core.alarm_check",
        "tests": [
            "tests/test_template_precheck.py",
        ],
    },
    # 【2026-12-29 扩面】四个此前未登记、已有专属测试的纯函数/边界模块（QA-05 续）：
    #   xlsx_limits（zip 解压炸弹闸）、origin（同源/开发端口判定）、
    #   http_tuning（HTTP 缓存/并发调优判定）、matrix_preview（矩阵预览边界）。
    "xlsx_limits": {
        "path": "web/backend/app/xlsx_limits.py",
        "target": "app.xlsx_limits",
        "tests": [
            "web/backend/tests/test_xlsx_limits.py",
        ],
    },
    "origin": {
        "path": "web/backend/app/api/origin.py",
        "target": "app.api.origin",
        "tests": [
            "web/backend/tests/test_origin_edges.py",
        ],
    },
    "http_tuning": {
        "path": "web/backend/app/http_tuning.py",
        "target": "app.http_tuning",
        "tests": [
            "web/backend/tests/test_http_tuning.py",
        ],
    },
    "matrix_preview": {
        "path": "web/backend/app/matrix_preview.py",
        "target": "app.matrix_preview",
        "tests": [
            "web/backend/tests/test_matrix_preview.py",
        ],
    },
    # 【2026-12-29 扩面】环境变量解析护栏（非法/越界/非有限回落默认，配置问题不让服务导入期崩溃）。
    "env_guard": {
        "path": "web/backend/app/env_guard.py",
        "target": "app.env_guard",
        "tests": [
            "web/backend/tests/test_env_guard.py",
        ],
    },
}

#: **按"死循环"排除的变异体**：``{(模块名, 行号, 说明): 理由}``。
#:
#: 判据：变异体把某处循环变成**无条件不退出** ⇒ 目标测试跑它必然撞 `_TIMEOUT`，
#: 而基线要求 ``error/timeout == 0``（§212 定的口径：「跑不完」既不是「守住了」，
#: 也不是「等价」——算成存活会让分数失真，算成杀掉更是撒谎）。
#:
#: 处置只有两条路（§212 先例）：
#:   ① 把该处改成**有界推进**（收敛上界写在代码里）⇒ 同一头变异必被断言杀掉而非拖到超时；
#:      但改动落 ``src/**`` ⇒ **T6 债**，须重建 exe + 真机证据；
#:   ② 在此**登记并写明影响面** —— 登记不等于放过：它仍是一条**已知缺口**，
#:      报告里必须按"未守住"计数，不许并进"等价"。
KNOWN_HANGS: dict[tuple[str, int, str], str] = {
    # 【§489】`events_since` 的 `if remain <= 0: break` 改成 `>=` ⇒ 超时到点时不 break，
    # 转而 `cv.wait(负数或 0)` 立即返回后继续循环 ⇒ **真实活锁**（180s 超时）。
    # 生产写法正确（`<=` 是"到点即退出"）；本轮新增 `events_since(timeout=0)` 判据后才被驱动到。
    ("app_engine_runtime", 71, "LtE->GtE"): (
        "`if remain <= 0: break` 改成 `>=` ⇒ 到点不退出，`cv.wait(<=0)` 立即返回后继续循环，"
        "形成**真实活锁**（180s 超时）。生产写法正确；§489 补 `events_since(timeout=0)` "
        "判据后首次驱动到该行。若将来把该判据删掉，本轮排除会失效 ⇒ 该变异体重新变成 timeout。"),
    # ⚠ 行号随源码改动漂移（§429 顶部加一行 import ⇒ 841→842；2026-12-11 F1-1′ 加
    #   import + ctx 槽位 + 采集调用 ⇒ 842→**848**；2026-12-26 C-1 加 app_logger import ⇒ 848→**865**；
    #   2026-12-27 竞品探测 helper 加行 ⇒ 865→**940**；2026-12-28 WP-07 拆分 helper ⇒ 940→**1191**）：
    #   锚点以 **`hooks = _hooks` 这一行**为准，改源码后按该行重新定位，否则排除失效 ⇒ 该变异体拖到 180s 超时。
    ("run_core", 438, "IsNot->Is"): (
        "`hooks = _hooks if _hooks is not None else RunHooks()` 的 `is not` 写成 `is` ⇒ "
        "fake 测试传入的假 hooks 被丢弃、改用默认 `RunHooks()` ⇒ 测试路径直接去起真 WPS/COM，"
        "180s 超时。影响面：调用方无法注入 hooks ⇒ 整个测试替身体系失效、真机表现为"
        "「所有 fake 回归都变成真机调用」。修法是给 hooks 绑定加一条"
        "「传入的 hooks 必须被使用」的行为判据（现有 fake 套件其实已隐式依赖它，"
        "但没有一条断言点名；本轮补进 run_core 判别面，见 §410）。"),
    ("app_scheduler", 236, "Not->删除"): (
        "`while not self._stop.wait(self._tick):` 去掉 `not` ⇒ 循环条件变成"
        "`while self._stop.wait(tick)`。`Event.wait` 在**未置位**时阻塞满一个 tick 后返回 False"
        "（首次就卡 3600s），而 `stop()` 一置位它就**立刻返回 True** ⇒ 循环恒真、线程空转，"
        "每轮还要 `with self._lock` 跑一遍 `maybe_fire`。结果是**构造性活锁**：`stop()` 自己"
        "在 `with self._lock:` 上被饿死、`join(timeout=tick+1)` 永远等不到 ⇒ 任何"
        "「停用计划 / 退出进程 / 重载配置」都在主线程无限阻塞。"
        "为什么只能排除、不能补判据：这是**测试如何观测挂死**的问题，不是产品缺陷 —— "
        "生产写法（`while not ...wait(tick)`）本身正确；要在离线判据里把它变成"
        "「被检出」就得给 `stop()` 的加锁路径加上界（改 `web/**`），代价远大于收益。"
        "⚠ 人工复核过：把整份 `test_schedule.py` 逐个用例跑一遍，挂点是"
        "`stop()` 抢锁 + `test_patch_*` 三个 HTTP 用例（请求线程里 stop）。"),
    ("app_engine", 201, "Not->删除"): (
        "`while not self._hb_stop.wait(interval):` 去掉 `not` ⇒ 置停事件后 wait 立即返回 True，"
        "循环条件恒真；巡检线程每轮还持 `_hb_lock` 读时钟，形成构造性活锁。"
        "生产写法本身正确，离线套件要判它必须给巡检线程加上界停止（改 web/**），"
        "代价大于收益 ⇒ 只排除、不谎称覆盖。"),
    ("app_engine_sim", 68, "Gt->GtE"): (
        "`while remain > 0 and not self.cancelled:` 的 `>` 写成 `>=` ⇒ remain 归零后仍进循环，"
        "`chunk = min(0.1, 0) = 0`、`sleep(0)`、`remain -= 0` ⇒ 下一轮仍满足，永久空转。"
        "这是构建性活锁，非业务分支缺失；离线判据不能以挂死 180s 作为判红口径。"),
    ("app_engine_sim", 68, "And->Or"): (
        "同一处 `and`→`or` 后，取消置位时 `not cancelled` 为假但 `remain > 0` 仍真 ⇒ "
        "循环无视取消继续 sleep；remain 归零后 `not cancelled` 为真又会因 remain=0 停住。"
        "两种错法都是控制流活锁/提前退出的构造体，登记排除而非补不可判的超时断言。"),
    ("app_engine_registry", 109, "Not->删除"): (
        "`while not self._sweep_stop.wait(interval):` 去掉 `not` ⇒ 置停即恒真，清扫线程"
        "按 300s 周期空转且无法停止。与 scheduler/app_engine:617 同族：属测试如何观测挂死，"
        "不是产品缺陷；生产写法正确，排除分母并如实留痕。"),
    ("random_inject_detect", 279, "NotIn->In"): (
        "`if dep not in reach:` 写成 `in` ⇒ 依赖闭包每轮都把**已可达**的 dep 重新 add 一次"
        "并置 changed=True ⇒ 永不退出。影响面：参数可达性判定（`MaxDeviation` / "
        "`MaxDeviationNow` 双维度）一旦写反不是判错而是**挂死**，真机表现为"
        "「运行卡在参数面板不动」而不是报错。修法应把 `while changed` 改成 "
        "**worklist 有界推进**（每次只消费一个待查节点，上界 = |names|）—— 该改动落 "
        "`src/**`，须重建 exe + 真机证据，故本轮只登记（见 §405 日志「诚实边界③」）。"),
}

#: KNOWN_HANGS 的**源码锚点文本**（按登记时的语句片段）。仅校验「行号上恰好也有一个同
#: 算子 `<=`/`not`」不够：engine.py 前部插行后 `519 LtE->GtE` 会静默命中另一条
#: `while self._seq <= since`，真正的活锁行（521）反而被放跑。开跑前同时核对锚点。
KNOWN_HANG_ANCHORS: dict[tuple[str, int, str], str] = {
    ("app_engine_runtime", 71, "LtE->GtE"): "if remain <= 0:",
    ("app_engine", 201, "Not->删除"): "while not self._hb_stop.wait(",
    ("app_engine_sim", 68, "Gt->GtE"): "while remain > 0 and not self.cancelled:",
    ("app_engine_sim", 68, "And->Or"): "while remain > 0 and not self.cancelled:",
    ("app_engine_registry", 109, "Not->删除"): "while not self._sweep_stop.wait(",
    ("run_core", 438, "IsNot->Is"): "hooks = _hooks if _hooks is not None else RunHooks()",
    ("app_scheduler", 236, "Not->删除"): "while not self._stop.wait(self._tick):",
    ("random_inject_detect", 279, "NotIn->In"): "if dep not in reach:",
}


def _known_hang_drift(name: str, mutants: list["Mutant"], source: str) -> list[tuple[tuple[str, int, str], str]]:
    """返回该模块 KNOWN_HANGS 的漂移清单（无对应变异体 / 缺锚点 / 锚点文本不符）。"""
    mod_hangs = sorted(k for k in KNOWN_HANGS if k[0] == name)
    matched = {(name, m.line, m.detail) for m in mutants}
    src_lines = source.splitlines()
    drift: list[tuple[tuple[str, int, str], str]] = []
    for key in mod_hangs:
        if key not in matched:
            drift.append((key, "no-mutant"))
            continue
        anchor = KNOWN_HANG_ANCHORS.get(key)
        line_no = key[1]
        text = src_lines[line_no - 1] if 1 <= line_no <= len(src_lines) else ""
        if not anchor:
            drift.append((key, "no-anchor"))
        elif anchor.strip() not in text:
            drift.append((key, "anchor-mismatch: %r" % anchor))
    return drift

#: 单个变异体的超时（秒）。正常目标测试 10s 内跑完；超时说明变异体把代码拖死了。
_TIMEOUT = 180


@dataclass(frozen=True)
class Mutant:
    """一个变异体（位置 + 算子 + 可读说明）。"""

    mid: str
    kind: str          # "cmp" | "bool" | "not"
    line: int
    col: int
    opindex: int       # 比较节点内第几个算子；bool/not 恒为 0
    detail: str        # 如 "Eq->NotEq"


def _sha256(path: str) -> str:
    """文件内容哈希（基线指纹：模块 / 测试文件**内容**改动即失配）。

    ⚠ **先做行尾归一**（§160 · CI run 1716 的 gate-test 就是被这条判据的假红顶出来的）：
    本仓 `.gitattributes` 是 ``* text=auto``，而那台 runner 的 git 是**系统级**
    ``core.autocrlf=true`` ⇒ 同一个 blob 在 CI 检出后是 **CRLF**，在开发机工作树里却可能是
    **LF**（编辑工具直接写 LF）。实测复现：``git checkout-index`` 造出的
    ``src/monitor_tool/core/limit_judge.py`` 有 779 个 CRLF、sha ``6906e597…``，
    而本机工作树是纯 LF、sha ``c3c79db5…`` == 基线 ⇒ **逐字节哈希把"检出形态差异"判成
    "代码改了"**，基线跟着行尾配置在两台机器之间来回失配，永远对不齐。
    ⇒ 归一后判据守的还是它真正的语义（**代码内容**有没有改），行尾不是代码内容。
    """
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def _collect(tree: ast.AST, kind: str) -> list[tuple[ast.AST, int, str]]:
    """按**源码位置**收集可变异目标：``[(node, opindex, 交换说明)]``（已排序）。"""
    out: list[tuple[ast.AST, int, str]] = []
    for node in ast.walk(tree):
        if kind == "cmp" and isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                for target in _SWAPS.get(type(op), ()):
                    out.append((node, i, "%s->%s" % (type(op).__name__, target.__name__)))
        elif kind == "bool" and isinstance(node, ast.BoolOp):
            swap = ast.Or if isinstance(node.op, ast.And) else ast.And
            out.append((node, 0, "%s->%s" % (type(node.op).__name__, swap.__name__)))
        elif kind == "not" and isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            out.append((node, 0, "Not->删除"))
    out.sort(key=lambda t: (t[0].lineno, t[0].col_offset, t[1]))
    return out


def enumerate_mutants(source: str) -> list[Mutant]:
    """源码 → 变异体清单（按 kind 各自的出现顺序编号，位置排序保证确定性）。"""
    tree = ast.parse(source)
    mutants: list[Mutant] = []
    for kind in ("cmp", "bool", "not"):
        for i, (node, opindex, detail) in enumerate(_collect(tree, kind), start=1):
            mutants.append(Mutant(mid="%s-%03d" % (kind, i), kind=kind,
                                  line=node.lineno, col=node.col_offset,
                                  opindex=opindex, detail=detail))
    return mutants


def _replace_child(tree: ast.AST, old: ast.AST, new: ast.AST) -> None:
    """把 ``tree`` 里的 ``old`` 节点替换成 ``new``（按对象身份定位父字段）。"""
    for parent in ast.walk(tree):
        for field, value in ast.iter_fields(parent):
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if item is old:
                        value[i] = new
                        return
            elif value is old:
                setattr(parent, field, new)
                return
    raise RuntimeError("变异目标节点没有父节点（不应该发生）")


def mutate_source(source: str, mutant: Mutant) -> str:
    """按变异体描述**重新解析**源码生成变异副本（不依赖上一次的 AST）。

    ⚠ 位置 + 说明**双向核对**：枚举与应用各自解析一次，若期间有任何漂移
      （同一进程内不应发生）⇒ 直接报错，绝不"按编号误改另一个算子"。
    """
    tree = ast.parse(source)
    targets = _collect(tree, mutant.kind)
    hit = None
    for node, opindex, detail in targets:
        # ⚠ **v2 起同一位置会有多个变异体**（`<`→`<=` 与 `<`→`>`）⇒ 必须按
        #   (行, 列, 算子序号, **说明**) 四元组定位，否则两个变异体会互相串。
        if ((node.lineno, node.col_offset, opindex, detail)
                == (mutant.line, mutant.col, mutant.opindex, mutant.detail)):
            hit = (node, opindex, detail)
            break
    if hit is None:
        raise RuntimeError("变异目标定位失败：%s %s:%d" % (mutant.mid, mutant.kind, mutant.line))
    node, opindex, detail = hit
    if detail != mutant.detail:
        raise RuntimeError("变异目标说明不一致：%s 期望 %s 实际 %s"
                           % (mutant.mid, mutant.detail, detail))

    if mutant.kind == "cmp":
        assert isinstance(node, ast.Compare)
        node.ops[opindex] = getattr(ast, mutant.detail.split("->", 1)[1])()
    elif mutant.kind == "bool":
        assert isinstance(node, ast.BoolOp)
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    else:  # not
        assert isinstance(node, ast.UnaryOp)
        _replace_child(tree, node, node.operand)
    return ast.unparse(tree) + "\n"


def _shadow_path(module: dict, mutant: Mutant, control: bool = False) -> str | None:
    """需要**真实 __file__ 位置**的模块：把变异副本写进它自己的包目录（隐藏名）。

    为什么需要这一档：`web/backend/app/config.py` 的 ``HERE = Path(__file__).parent``
    决定 ``PROJECT_ROOT`` / ``TEMPLATE_DIRS``（模板扫描、data 落点全挂在上面）。
    变异副本落在 ``%TEMP%`` 时这些路径全部指错 ⇒ 对照组直接崩（实测：
    ``测试环境应能扫到仓库 data/ 下的模板`` 拿到空列表），整个模块量不了。
    **不能改被测代码去读环境变量**来迁就测试钩子（那是为了让判据变绿而改生产语义）。

    ⚠ 只在模块显式声明 ``"shadow_dir"`` 时启用；文件名以 ``._mut_`` 开头 ⇒
      pytest 不收集（不是 ``test_*``）、ruff 不参与（不在检查路径里），
      跑完在 `run_module` 的 finally 里删掉（超时/异常也删）。
    """
    shadow = module.get("shadow_dir")
    if not shadow:
        return None
    dest = os.path.join(_ROOT, shadow)
    os.makedirs(dest, exist_ok=True)
    stem = "control" if control else str(mutant.mid)
    return os.path.join(dest, "._mut_%s_%s.py"
                        % (os.path.splitext(os.path.basename(module["path"]))[0], stem))


def _sweep_shadow(module: dict) -> None:
    """清掉本模块遗留的隐藏副本（崩溃/中断留下的残渣）。"""
    shadow = module.get("shadow_dir")
    if not shadow:
        return
    dest = os.path.join(_ROOT, shadow)
    if not os.path.isdir(dest):
        return
    prefix = "._mut_%s_" % os.path.splitext(os.path.basename(module["path"]))[0]
    for name in os.listdir(dest):
        if name.startswith(prefix) and name.endswith(".py"):
            try:
                os.remove(os.path.join(dest, name))
            except OSError:
                pass


def _copy_siblings(module: dict, workdir: str) -> None:
    """把**同目录的兄弟模块**复制进变异工作目录（"包形态"副本）。

    为什么：有的模块在运行期按 ``Path(__file__).with_name("X.py")`` 读同级文件
    （``wps/job_tree.py::selftest`` 就是），变异副本落到临时目录后那些读取直接
    ``FileNotFoundError`` ⇒ 对照组挂掉 ⇒ 整个模块量不了。

    ⚠ 只复制同层 ``*.py``、**不复制目标模块本身**（那是变异副本的位置）；
      这些文件**不被导入**，只是让"读兄弟文件"的路径成立。
    """
    rel = module.get("path")
    if not rel:            # 合成夹具没有真实路径（§464 的自测就是这种）
        return
    src_dir = os.path.dirname(os.path.join(_ROOT, rel))
    src_name = os.path.basename(rel)
    if not os.path.isdir(src_dir):
        return
    for sib in os.listdir(src_dir):
        if sib.endswith(".py") and sib != src_name:
            try:
                shutil.copy2(os.path.join(src_dir, sib), os.path.join(workdir, sib))
            except OSError:
                pass


def _pytest_cmd(python: str, tests: list[str], workdir: str) -> list[str]:
    """目标测试的 pytest 命令（``--basetemp`` 落本变异体自己的目录）。"""
    bt = os.path.join(workdir, "bt")
    return [python, "-m", "pytest", *tests, "-x", "-q", "-p", "no:cacheprovider",
            "-p", "_mutation_import_hook", "--basetemp=" + bt]


def _run_mutant(python: str, module: dict, mutant: Mutant, source: str,
                workdir: str, cwd: str | None = None) -> dict:
    """跑一个变异体 → ``{status, seconds, rc, tail}``。

    ``cwd`` 默认仓根（生产口径：``module["tests"]`` 是仓内**相对**路径）。
    合成夹具给它自己的临时目录 —— 把 ``%TEMP%`` 下的**绝对**路径交给 pytest 时，
    rootdir 会落到 ``%TEMP%`` 并去收集那一堆临时目录，撞上已被删掉的目录就 rc=2
    （实测：收集期 ``FileNotFoundError``，看起来像"测试挂了"，其实是选错了 rootdir）。
    """
    path = _shadow_path(module, mutant) or os.path.join(workdir, "mutant.py")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(mutate_source(source, mutant))
    if path.endswith("mutant.py"):
        _copy_siblings(module, workdir)
    env = os.environ.copy()
    # 【§464】内层 pytest 的参数**只由本函数决定**：外层可能带着 PYTEST_ADDOPTS
    #   （本仓 `run_all_tests.run_one()` 就靠它注入 `--basetemp`）⇒ 内层再传一次
    #   同选项直接 rc=4（usage error），表现成"变异体跑不了"。
    #   更隐蔽的是 `-k` / `--cov` / `-p` 这类会**改变判定结果**的注入 —— 判据的
    #   环境必须是自己给的，不能是继承来的。
    env.pop("PYTEST_ADDOPTS", None)
    # ⚠ 影子副本写在真实包目录里：同秒改写 + 同长度时 pyc 可能被复用 ⇒ 跑的是旧代码。
    #   一律不写字节码，让每次导入都从源码编译。
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = _HERE                     # 让 -p _mutation_import_hook 可导入
    env["MUTATION_TARGET"] = module["target"]
    env["MUTATION_FILE"] = path
    marker = os.path.join(workdir, "imported.ok")
    env["MUTATION_MARKER"] = marker
    started = time.time()
    try:
        proc = subprocess.run(_pytest_cmd(python, module["tests"], workdir),
                              cwd=cwd or _ROOT, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=_TIMEOUT)
        rc, out = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "seconds": round(time.time() - started, 2),
                "rc": None, "tail": "超时 %ds" % _TIMEOUT}
    seconds = round(time.time() - started, 2)
    collection_error = "error during collection" in out or "ERROR collecting" in out
    if rc == 0:
        status = "survived"
    elif rc == 1:
        status = "killed"
    elif rc == 3 and "INTERNALERROR" in out and path in out:
        # 【§466】变异体在**导入期**就炸掉（最典型：`if __name__ == "__main__":` 的
        # `==` 被改反 ⇒ 被 import 时就 `raise SystemExit`），pytest 只能以
        # INTERNALERROR 退出（rc=3），既不是 rc=1 也不是"收集错误"。
        # 这**仍然是"被检出"**：traceback 指向**变异副本本身**（不是环境），
        # 说明该改写确实改变了行为 —— 与"收集期就炸也算检出"同口径。
        status = "killed"
    elif rc in (2, 3) and collection_error:
        # 模块导入不了 / 收集期就炸 ⇒ 测试"跑不了"也是被检出（mutmut 同口径），
        # 但单独标记，便于区分"断言杀死"与"炸在导入期"。
        status = "killed"
    else:
        status = "error"
    need_tail = status in ("error", "timeout") or collection_error
    tail = "\n".join(out.strip().splitlines()[-12:]) if need_tail else ""
    # 【§464】先证明"变异体真的被导入过"，再谈结论。
    # 钩子没拦截（目标模块从未被这套测试导入 / 被别的 finder 抢先）时，
    # `rc == 0` 只说明"原模块的测试全绿"，与这个变异体毫无关系 ——
    # 判 survived 会把"未生效"写成"等价"，比没有判据更坏。故一律降级为 error。
    if not os.path.isfile(marker):
        return {"status": "error", "seconds": seconds, "rc": rc,
                "tail": "变异体未被导入（钩子未拦截 / 这套测试没触达 %s）⇒ 结果不可归因"
                        % module["target"],
                "collection_error": False, "not_imported": True}
    return {"status": status, "seconds": seconds, "rc": rc, "tail": tail,
            "collection_error": status == "killed" and collection_error}


def _control(python: str, module: dict, source: str, workdir: str) -> tuple[bool, str]:
    """对照组：原样 unparse 后必须全绿（证明 AST 来回转换本身不改行为）。

    【§464】同时证明**钩子确实拦截了**：对照组跑的是 unparse 副本，若钩子没生效，
    这轮"通过"验的是真模块 ⇒ 对照组变成一句空话，后面的变异结果也不可归因。
    """
    os.makedirs(workdir, exist_ok=True)
    path = _shadow_path(module, Mutant("control", "control", 0, 0, 0, ""), control=True) \
        or os.path.join(workdir, "control.py")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(ast.unparse(ast.parse(source)) + "\n")
    if path.endswith("control.py"):
        _copy_siblings(module, workdir)
    env = os.environ.copy()
    # 【§464】内层 pytest 的参数**只由本函数决定**：外层可能带着 PYTEST_ADDOPTS
    #   （本仓 `run_all_tests.run_one()` 就靠它注入 `--basetemp`）⇒ 内层再传一次
    #   同选项直接 rc=4（usage error），表现成"变异体跑不了"。
    #   更隐蔽的是 `-k` / `--cov` / `-p` 这类会**改变判定结果**的注入 —— 判据的
    #   环境必须是自己给的，不能是继承来的。
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTHONPATH"] = _HERE
    env["MUTATION_TARGET"] = module["target"]
    env["MUTATION_FILE"] = path
    marker = os.path.join(workdir, "imported.ok")
    env["MUTATION_MARKER"] = marker
    proc = subprocess.run(_pytest_cmd(python, module["tests"], workdir),
                          cwd=_ROOT, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=_TIMEOUT)
    out = (proc.stdout or "") + (proc.stderr or "")
    if not os.path.isfile(marker):
        return False, ("对照组未被钩子拦截（%s 这套测试没有导入目标模块）⇒ 本模块的"
                       "全部变异结论不可归因\n%s" % (module["tests"], out[-1500:]))
    return proc.returncode == 0, "\n".join(out.strip().splitlines()[-15:])


def _previous_reviews(out_path: str, module_path: str, module_sha: str) -> dict[str, str]:
    """沿用上一份基线里**同模块哈希**的复核备注（源码变了就全部作废）。"""
    try:
        with open(out_path, encoding="utf-8") as fh:
            prev = json.load(fh)
        entry = (prev.get("modules") or {}).get(module_path) or {}
        if entry.get("module_sha256") != module_sha:
            return {}
        return {m["id"]: m["review"] for m in entry.get("mutants", [])
                if isinstance(m, dict) and m.get("review")}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def run_module(name: str, module: dict, python: str, jobs: int, out_path: str) -> dict:
    """跑一个模块的全部变异体 → 基线条目。"""
    path = os.path.join(_ROOT, module["path"])
    with open(path, encoding="utf-8") as fh:
        source = fh.read()
    module_sha = _sha256(path)
    mutants = enumerate_mutants(source)
    # 【2026-12-25 审查轮】KNOWN_HANGS 按字面行号记账 ⇒ 源码行位移会让排除静默失效
    # （实测：engine.py 前部插行后 3 条已知活锁重新被跑，且同算子的别行会假匹配）。
    # 开跑前同时校验「行号+算子有对应变异体」与「该行仍含源码锚点」⇒ 漂移即拒跑。
    _stale = _known_hang_drift(name, mutants, source)
    if _stale:
        raise SystemExit(
            "[%s] KNOWN_HANGS 行号漂移：%d 条登记与当前源码不符，拒绝开跑"
            "（否则这些已知活锁会被静默放跑）：%s —— 请按锚点行重新校准。"
            % (name, len(_stale), _stale))
    skipped = [(m, KNOWN_HANGS[(name, m.line, m.detail)])
               for m in mutants if (name, m.line, m.detail) in KNOWN_HANGS]
    for m, why in skipped:
        print("[%s] ⚠ 排除 %s（第 %d 行 %s）—— %s" % (name, m.mid, m.line, m.detail, why))
    if skipped:
        bad = {m.mid for m, _ in skipped}
        mutants = [m for m in mutants if m.mid not in bad]
    reviews = _previous_reviews(out_path, module["path"], module_sha)
    print("[%s] %d 个变异体（%s）；目标测试 %d 个"
          % (name, len(mutants), CATALOG_ID, len(module["tests"])))

    workroot = tempfile.mkdtemp(prefix="_mut_%s_" % name)
    _sweep_shadow(module)          # 清掉上次中断留下的隐藏副本（本模块专属前缀）
    try:
        ok, tail = _control(python, module, source, os.path.join(workroot, "control"))
        if not ok:
            raise SystemExit("[%s] 对照组失败 —— AST 来回转换改变了行为，本轮不产出基线：\n%s"
                             % (name, tail))
        print("[%s] 对照组通过（parse→unparse 不改变测试结果）" % name)

        results: list[dict] = []
        started = time.time()

        def _one(index_mutant: tuple[int, Mutant]) -> dict:
            index, mutant = index_mutant
            workdir = os.path.join(workroot, mutant.mid)
            os.makedirs(workdir, exist_ok=True)
            try:
                res = _run_mutant(python, module, mutant, source, workdir)
            finally:
                # 影子副本写在真实包目录里 ⇒ 每个变异体跑完立刻删（超时/异常也删）
                stray = _shadow_path(module, mutant)
                if stray and os.path.exists(stray):
                    try:
                        os.remove(stray)
                    except OSError:
                        pass
            res["index"] = index
            print("  [%3d/%3d] %-10s %s:%d  %-18s %-9s %5.1fs"
                  % (index, len(mutants), mutant.mid, name, mutant.line,
                     mutant.detail, res["status"], res["seconds"]))
            return res

        items = list(enumerate(mutants, start=1))
        if jobs <= 1:
            results = [_one(item) for item in items]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
                results = list(pool.map(_one, items))
        results.sort(key=lambda r: r["index"])

        ledger = []
        counts = {"killed": 0, "survived": 0, "error": 0, "timeout": 0}
        for mutant, res in zip(mutants, results):
            counts[res["status"]] = counts.get(res["status"], 0) + 1
            entry = {"id": mutant.mid, "kind": mutant.kind, "line": mutant.line,
                     "detail": mutant.detail, "status": res["status"]}
            if res.get("collection_error"):
                entry["collection_error"] = True
            if mutant.mid in reviews and res["status"] == "survived":
                entry["review"] = reviews[mutant.mid]
            if res["status"] in ("error", "timeout") and res.get("tail"):
                entry["note"] = res["tail"]
            if res["status"] == "survived" and "review" not in entry:
                entry["review"] = ""
            ledger.append(entry)

        scored = counts["killed"] + counts["survived"]
        score = round(counts["killed"] / scored, 4) if scored else 0.0
        elapsed = round(time.time() - started, 1)
        print("[%s] killed %d / survived %d / error %d / timeout %d ⇒ 分数 %.4f（%.1fs）"
              % (name, counts["killed"], counts["survived"], counts["error"],
                 counts["timeout"], score, elapsed))
        return {
            "module_sha256": module_sha,
            "target": module["target"],
            "tests": [{"path": t, "sha256": _sha256(os.path.join(_ROOT, t))}
                      for t in module["tests"]],
            "total": len(mutants),
            "killed": counts["killed"],
            "survived": counts["survived"],
            "error": counts["error"],
            "timeout": counts["timeout"],
            "score": score,
            "elapsed_seconds": elapsed,
            "mutants": ledger,
        }
    finally:
        _sweep_shadow(module)
        shutil.rmtree(workroot, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    """命令行入口：跑变异体 → 写基线 JSON。"""
    parser = argparse.ArgumentParser(description="W1-4 变异试点 runner（决策运算符目录）")
    parser.add_argument("--module", choices=["all", *list(_MODULES)], default="all")
    parser.add_argument("--jobs", type=int, default=1, help="并行进程数（默认 1 = 串行）")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="基线输出路径（默认入库；**整份覆盖** ⇒ 只跑单模块时请指到临时路径再合并）")
    parser.add_argument("--dry-run", action="store_true", help="只列变异体，不执行")
    args = parser.parse_args(argv)

    python = sys.executable
    try:
        import pytest  # noqa: F401 - 只做可用性探测（runner 必须跑在有 pytest 的解释器上）
    except ImportError:
        print("[mutation] ❌ 当前解释器没有 pytest：%s —— 用 venv 解释器跑本工具" % python)
        return 2

    names = list(_MODULES) if args.module == "all" else [args.module]
    if args.dry_run:
        for name in names:
            path = os.path.join(_ROOT, _MODULES[name]["path"])
            with open(path, encoding="utf-8") as fh:
                mutants = enumerate_mutants(fh.read())
            # 与正式跑同一口径：死循环体按 KNOWN_HANGS 排除（dry-run 的数字必须与基线一致）
            mutants = [m for m in mutants
                       if (name, m.line, m.detail) not in KNOWN_HANGS]
            print("[%s] %d 个变异体" % (name, len(mutants)))
            for m in mutants:
                print("  %-10s %s:%d  %s" % (m.mid, _MODULES[name]["path"], m.line, m.detail))
        return 0

    data = {
        "schema": 1,
        "catalog": {"id": CATALOG_ID, "doc": CATALOG_DOC},
        "tool": "tools/_mutation_pilot.py",
        "interpreter": sys.version.split()[0],
        "modules": {},
    }
    for name in names:
        data["modules"][_MODULES[name]["path"]] = run_module(
            name, _MODULES[name], python, args.jobs, args.out)

    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, args.out)
    print("[mutation] 基线已写入 %s（%s）" % (args.out, CATALOG_ID))

    bad = sum(m["error"] + m["timeout"] for m in data["modules"].values())
    if bad:
        print("[mutation] ❌ %d 个变异体运行异常（error/timeout）—— 本轮基线不可采信" % bad)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
