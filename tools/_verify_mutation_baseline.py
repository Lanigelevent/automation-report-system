#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""W1-4 变异基线**棘轮**守卫：变异分数只升不降 + 每个存活变异体都必须有复核结论。

守什么（路线图 W1-4 的验收项「变异分数基线入库，棘轮只升不降」）
------------------------------------------------------------------
``tools/_mutation_baseline.json`` 是 ``tools/_mutation_pilot.py``（Windows 原生
确定性变异 runner，目录 ``decision-ops-v1``）的产出。基线一旦入库，**它自己**
就成了新的漂移面：改源码 / 改测试 / 改 runner 的算子目录 / 手工改 JSON，
都可能让"分数"变成一句没人核对的话。本守卫把它变成**可执行判据**。

六条判据（全部**数据级**：先解析成结构再比较，不做整句字面断言 ⇒ 合 ADR-6）
--------------------------------------------------------------------------
 ① **基线本身**：存在、能解析、``schema == 1``、``catalog.id`` 与 runner 的
    ``CATALOG_ID`` **同源一致**（runner 读不到 ⇒ 判红：判据必须看得见被测物）。
 ② **试点范围**：基线里的模块集合**恰为**登记的模块（``EXPECTED_MODULES``：两个判官模块
    + §189 补的两个入口/裁决层）—— 删模块 = 悄悄缩小试点；加模块 = 登记没同步。
 ③ **指纹新鲜**：每个模块的 ``module_sha256``、以及**每条目标测试**的 sha256
    都必须与磁盘**一致**。为什么连测试文件也钉住 —— runner 头判据 2 写明
    "分数 = **这些测试**对该模块的判别力"；测试被改/被删而不重跑，基线说的
    就是**另一组测试**的分数 ⇒ 典型假绿。源码或测试一变 ⇒ 基线作废，必须
    重跑 runner（顺带重新人工复核新的存活变异体）。
 ④ **计数自洽**：``total == len(mutants) == killed + survived + error + timeout``；
    逐条 ``status`` 只有 ``killed`` / ``survived``；``error`` / ``timeout`` 必须为
    **0**（runner 自身的运行异常不得混进分数 —— 与 runner 的 rc 口径一致）；
    ``score == killed / (killed + survived)``（4 位小数）。
 ⑤ **存活必有人工复核**：每个 ``survived`` 必须带 ``review``（≥40 字）说明
    **为什么等价**。这是本守卫的核心：没有复核的存活体 = 一个**没人看过**的
    测试缺口，不能因为"分数还够"就混过去；而复核过的等价体也不会被误当成缺口。
 ⑥ **棘轮**：分数 ≥ ``SCORE_FLOORS``；变异体个数 ≥ ``MIN_MUTANTS``。
    · 分数**只升不降**：下调 ``SCORE_FLOORS`` 是一次**看得见的 diff**，必须写明
      理由与证据（例如源码长出新分支、等价体确实增多）；
    · 个数下限防"目录被悄悄变窄"（少收一类算子 ⇒ 分母变小、分数变好看）。
    现行下限的来历（2026-10-30 实测）：readback 76/78 = **0.9744**、
    limit_judge 105/108 = **0.9722** ⇒ 都取 0.97（实测下方约 0.2pt；
    等价于"再冒 1 个存活变异体就判红"）。

⚠ **本守卫不跑变异体**（一轮约 3 分钟，属"改判官模块时手跑"口径）。它守的是
  "入库的那份基线**没有过期、没有被偷偷放宽**"；重跑与复核是人的动作：
      ``web/backend/.venv/Scripts/python.exe tools/_mutation_pilot.py --jobs 4``
  重跑后**必须**给新的存活变异体写 ``review``（否则本守卫判红 —— 这是有意为之）。

判别力自检（``--selftest``）
---------------------------
合成一份"好基线"（阈值/清单/模块集合全部**取自生产常量**，不另抄数字 ——
避免 ``_verify_cov_thresholds_locked`` 当年"自检验的是另一组数字"的假绿），
再用**注入的哈希函数**逐条做注入 ⇒ 每类漂移都必须判红、好基线必须判绿；
最后用**现仓真实基线**跑一遍「在场核账」（自检同时验能力与现状）。

手跑：``py -3 tools/_verify_mutation_baseline.py [--selftest]``
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印中文/符号会 UnicodeEncodeError
# ⇒ "守卫崩"与"判红"不可分；只把无法编码的字符降级为替换符）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
BASELINE_REL = "tools/_mutation_baseline.json"

# 被 importlib 方式加载（tests/_verify_ci_static_guard_coverage 等）时 sys.path[0]
# 不是 tools/ ⇒ 补上，才能导入同目录的 runner（CATALOG_ID 的**单一事实源**）。
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    import _mutation_pilot as _pilot  # CATALOG_ID / _sha256 的唯一真源
    _RUNNER_ERROR = ""
except Exception as _exc:  # noqa: BLE001 — 读不到 runner ⇒ 判据①判红（fail-closed）
    _pilot = None
    _RUNNER_ERROR = repr(_exc)

# --------------------------------------------------------------------------- #
# 生产登记（**改这里 = 改门禁**，必须是一次看得见的 diff）
# --------------------------------------------------------------------------- #

#: 试点范围（= runner ``_MODULES`` 的两个判官模块）。增删模块必须同改这里与 runner。
EXPECTED_MODULES = (
    "src/monitor_tool/core/readback.py",
    # 【2026-12-31 A4g】日期表头解析/报告模型抽到 readback_models.py（21/21；readback 82→61+21）。
    "src/monitor_tool/core/readback_models.py",
    # 【§554 · QA-05】补登 4 个有决策算子的 core 模块（此前未覆盖；实测均 100% 杀掉）：
    "src/monitor_tool/core/readback_advance.py",
    "src/monitor_tool/core/readback_pre.py",
    "src/monitor_tool/core/template_precheck.py",
    "src/monitor_tool/core/weather_cache.py",
    # 【2026-12-11 · F1-2 行数债拆】备份创建/轮转从 macro_patch 搬到 auto_backup；
    #   算子覆盖面随代码走（不登记 = 30 个算子从变异目录静默消失）。
    "src/monitor_tool/core/auto_backup.py",
    "src/monitor_tool/core/limit_judge.py",
    # 【2026-12-30 A4b】限差公式解析抽到 limit_parse.py（63/63 全杀；limit_judge 122→59+63，总量不变）。
    "src/monitor_tool/core/limit_parse.py",
    # 【§431】再扩到**双轨等价判据本体**（`dual_track`）：它不跑生产路径，但所有跨轨结论
    #   都经它；判反一格的方向是"把不等价判成等价"（假绿）或把正常抽样差异判成红（假红）。
    #   首跑 **30/52 = 0.5769、22 个存活** ⇒ 逐条补边界判据（容差等号 / 单侧空值 /
    #   单侧缺日期列 / 白名单过滤 / 结论行回退）⇒ **49/52 = 0.9423**，余 3 条已写等价复核。
    "src/monitor_tool/core/dual_track.py",
    # 【§432】再扩到**逐测点参数的生效层**（`point_effect`）：配置了却没生效、
    #   或把表达式绑定猜着改，都是"数值看起来像样"的静默错。首跑 16/34、18 存活
    #   ⇒ 补 11 条边界判据 ⇒ **34/34 = 1.0000**（本仓第十五个零容忍模块）。
    "src/monitor_tool/core/point_effect.py",
    # 【§434】再扩到**逐测点 CSV 的解析/校验面**（`point_params`）：CSV 错一格不是文案问题，
    #   而是参数套错点、限差被静默放行。首跑 46/58、12 存活 ⇒ 补 6 条边界判据 ⇒ **54/58 = 0.9310**，
    #   余 4 条已写等价复核（无效表头行 / 无效点号列 / 无副键列 / 取值域等价）。
    "src/monitor_tool/core/point_params.py",
    # 【§435】再扩到**无夹取链四张表的限差补偿**（`limit_apply`）：判反一格是累计偏差
    #   被少夹/多夹、频率族反算错尺度，全部是"看起来有数"的静默错。首跑 38/49、11 存活
    #   ⇒ 补 6 条边界判据 ⇒ **46/49 = 0.9388**，余 3 条已写等价复核。
    "src/monitor_tool/core/limit_apply.py",
    # 【§436】再扩到**双块表块头行的唯一实现**（`block_header`）：定位/写日期/验前提。
    #   判反一格会让块 2 的宏再插一列（同一日期两列）或让填值侧带病继续。
    #   首跑 9/17、8 存活 ⇒ 补 4 条边界判据 ⇒ **16/17 = 0.9412**，余 1 条已写等价复核。
    "src/monitor_tool/core/block_header.py",
    # 【§437】再扩到**B 轨 Python 填值入口**（`column_prefill`）：该填的没填 / 填错列 /
    #   合并格与块头前提未满足仍继续写，都是半残表。首跑 15/16、1 存活（两列日期边界）
    #   ⇒ 补 1 条判据 ⇒ **16/16 = 1.0000**（第十六个零容忍模块）。
    "src/monitor_tool/core/column_prefill.py",
    # 【§438】再扩到**识别链最热的只读层**（`template_fingerprint`）：COM 块规范化 +
    #   单元格取值 + 配置/天气签名命中。判反一格会让配置表被当数据表（或反之），
    #   整条识别链静默走错分支。首跑 22/35、13 存活 ⇒ 补 6 条边界判据 ⇒ **34/35 = 0.9714**，
    #   余 1 条已写等价复核（非法尺寸域）。
    "src/monitor_tool/core/template_fingerprint.py",
    # 【§439】再扩到**结果摘要的单源文案**（`run_result_summary`）：判反一格会让
    #   「保存失败 / 零追加 / 宏失败 / 取消」在摘要里说反，界面与日志各说各话。
    #   首跑 5/17、12 存活 ⇒ 补 5 条分支边界判据 ⇒ **17/17 = 1.0000**（第十七个零容忍）。
    "src/monitor_tool/core/run_result_summary.py",
    # 【§441】再扩到**28 个补丁步骤共用的纯 JS 文本/结构助手**（`template_js_text`）：
    #   去重/剥导出/花括号截取/替换 for/缩进找回/上提嵌套函数。审计 0/34（旧测试只 import）
    #   ⇒ 补 8 组行为判据 ⇒ **27/34 = 0.7941**；余 7 条全部是非法域/不可达边界，
    #   已逐条写等价复核正文（未强行为"非法输入"造测试）。
    "src/monitor_tool/core/template_js_text.py",
    # 【§442】再扩到**天气上游纯计算半边**（`weather_upstream`）：URL 唯一拼法 /
    #   按日期取值 / 端点选择 / 内容级结论 / 缓存可用性。审计 0/32（weather_sync 测试
    #   没触达）⇒ 补 7 组行为判据 ⇒ **32/32 = 1.0000**（第十八个零容忍）。
    "src/monitor_tool/core/weather_upstream.py",
    # 【§443】再扩到**偏好持久化单源**（`settings`）：PII 折叠 / v1→v2 迁移 /
    #   损坏备份 / 原子写。审计 7/18 ⇒ 补 4 条边界判据 ⇒ **13/18 = 0.7222**，
    #   余 5 条已写等价复核（兜底分支/幂等 makedirs/迁移终态一致）。
    "src/monitor_tool/core/settings.py",
    # 【§444】再扩到**宏/JSA 部件保全写回**（`macro_patch`）：备份轮转 / 宏部件回注 /
    #   sheet r:id 硬闸门 / 自动发现。审计 29/79 ⇒ 先补 29 条判据（另补 5 条收口）
    #   ⇒ **70/79 = 0.8861**；余 9 条已写等价复核正文。
    "src/monitor_tool/core/macro_patch.py",
    # 【2026-12-31 A4k】模板自动发现抽到 template_discovery.py（10/13；macro_patch 69→56+13）。
    "src/monitor_tool/core/template_discovery.py",
    # 【§445】再扩到**宏前只读体检**（`template_health`）：幻影列双阈值 / 便宜筛 /
    #   规模护栏。审计 6/18 ⇒ 补 6 条判据（另补 1 条只读列数兜底）⇒ **18/18 = 1.0000**
    #   （第十九个零容忍）。
    "src/monitor_tool/core/template_health.py",
    # 【§446】再扩到**日期⇄序列号成对单源**（`date_conv`）：审计 4/6，
    #   补 1 条端点判据 ⇒ **6/6 = 1.0000**（第二十个零容忍）。
    "src/monitor_tool/core/date_conv.py",
    # 【§447】再扩到**zip 统一入口/压缩炸弹闸**（`zip_entries`）：审计 2/5，
    #   补 3 条上限等号侧判据 ⇒ **5/5 = 1.0000**（第二十二个零容忍）。
    # 【§466】**`core/` 之外的第一批**：生产 COM 超时护栏（`wps/com_guard`）
    #   审计 19/35 ⇒ 补 9 条（单元标签/封送释放/unwrap 前置条件/超时透传/
    #   模式动词/封送分支 set-get-call/查询失败）⇒ **35/35 = 1.0000**。
    #   判错方向：该有时超时的地方变成无限等待、set/get 认反、marshal stream 泄漏。
    "src/monitor_tool/wps/com_guard.py",
    # 【2026-12-31 A4m】超时预算/ComCallTimeout/wedged/卡住线程抽到 com_state.py（3/3；com_guard 32→29+3）。
    "src/monitor_tool/wps/com_state.py",
    # 【§466】WPS 进程树枚举与 kill（`wps/job_tree`）：审计 26/34（1 条 error）
    #   ⇒ 补 7 条（两列 tasklist / `_win()` 平台判据 / 进程句柄与 Job 句柄收尾 /
    #   自检活体判据两个方向 / 白名单漂移）⇒ **34/34 = 1.0000**。
    #   判错方向：**杀到用户别的文档**（枚举误判）或该杀的不杀（残留占模板）。
    "src/monitor_tool/wps/job_tree.py",
    # 【§469】PDF 导出主链（`wps_pdf`）：审计 36/154 ⇒ 用**假 UIA 控件树**把控件/降级链
    #   全部走通，补 20 条判据 ⇒ **154/154 = 1.0000**。判错后果：点错控件、
    #   把无关窗口当导出对话框、把坏文件当成果 move 到目标名。
    "src/monitor_tool/wps/wps_pdf.py",
    # 【2026-12-31 A4v】UIA 交互与文件校验/收尾抽到 wps_pdf_uia.py / wps_pdf_files.py（154→75+64+15）。
    "src/monitor_tool/wps/wps_pdf_uia.py",
    "src/monitor_tool/wps/wps_pdf_files.py",
    # 【§468】ADR-4 特征清单（`wps_registry`）：审计 17/26 ⇒ 补 3 条（版本目录扫描 /
    #   卸载表探测 / PDF 同代次不告警）⇒ **26/26 = 1.0000**。判错后果：整条“认 WPS 弹窗”
    #   的判据面失配，表现成“WPS 没弹窗”。
    "src/monitor_tool/wps/wps_registry.py",
    # 【§468】COM 薄封装（`wps_com`）：审计 16/24 ⇒ 补 5 条（空 args 判忙 / 操作名 /
    #   重试上界 / 无主窗口不清弹窗 / 天气日期列）⇒ **24/24 = 1.0000**。
    "src/monitor_tool/wps/wps_com.py",
    # 【§467】WPS 窗口枚举 / 弹窗看门狗（`wps_window`）：审计 64/90 ⇒ 补 15 条判据
    #   ⇒ **85/90 = 0.9444**（余 5 条已写等价复核；非零容忍，下限 0.94）。
    "src/monitor_tool/wps/wps_window.py",
    # 【2026-12-31 A4u】窗口枚举/弹窗识别/点击实现抽到 wps_window_ui.py（88→43+45）。
    "src/monitor_tool/wps/wps_window_ui.py",
    # 【2026-12-31 A4d】看门狗时限常量/估算纯函数抽到 wps_deadline.py（2/2；wps_window 90→88+2 总量不变）。
    "src/monitor_tool/wps/wps_deadline.py",
    "src/monitor_tool/core/zip_entries.py",
    # 【§448】列号↔列字母的**单一事实源**（`column_ref`）：审计已 2/2 = 1.0000
    #   （边界 26/27/702/703 与互逆判据先在 §128 立过）⇒ 直接收编，不重复造判据。
    "src/monitor_tool/core/column_ref.py",
    # 【§449】两个"差一条就满分"的模块：`errors`（`in use` 的 or→and）与
    #   `run_result`（`not enabled` 被删）各补 1 条判据 ⇒ 均 1.0000。
    "src/monitor_tool/core/errors.py",
    "src/monitor_tool/core/run_result.py",
    # 【§450】天气接管写回（审计 11/18）补 8 条判据 ⇒ **18/18 = 1.0000**；
    #   UI 偏好审计即 **6/6 = 1.0000** ⇒ 直接收编。
    "src/monitor_tool/core/weather_takeover.py",
    "src/monitor_tool/core/ui_prefs.py",
    # 【§452】宏同源列定位（`macro_columns`）审计 0/4 ⇒ 补 2 条判据 ⇒ 4/4 = 1.0000。
    "src/monitor_tool/core/macro_columns.py",
    # 【§453】开关键名单源（`common`）审计 2/3 ⇒ 补长度等号侧 ⇒ 3/3 = 1.0000。
    "src/monitor_tool/core/common.py",
    # 【§454】两个审计即满分的模块：`jsa_parts` 4/4、`template_steps_prefill_rows` 4/4
    #   ⇒ 直接收编审计基线（测试文件未改，无需连带重跑）。
    "src/monitor_tool/core/jsa_parts.py",
    "src/monitor_tool/core/template_steps_prefill_rows.py",
    # 【§455】步骤 25 速率修正整块写（`template_steps_vectorize`）：§451 审计给它
    #   **选错了目标测试**（`test_template_macro.py`）⇒ 只报 6/15；改成专测
    #   `test_template_patch_steps.py` 后实测 13/15，补 2 条判据 ⇒ **15/15 = 1.0000**
    #   （第二十个零容忍）。判错的方向是"合并区非锚点格被清空 / AUTO 下崩 WPS"。
    "src/monitor_tool/core/template_steps_vectorize.py",
    # 【§456】COM 适配层（`com_support`）：§443 只登记了 runner、没进基线/门禁
    #   ⇒ 三处真源不同步（跑 `--module all` 会把它写进基线并触发本守卫②判红）。
    #   本轮补 4 条行为判据（错误归因优先 args[0] / HAS_COM 双向语义 / 单元初始化
    #   如实回报 / 畸形二维块回落首行）⇒ **12/12 = 1.0000**。
    "src/monitor_tool/core/com_support.py",
    # 【§459】天气行文本格式的软件侧复刻（`weather_format`）：审计 24/30 ⇒ 补 3 条判据
    #   （整数形式 / None 与空串 / 气温双侧）⇒ **28/30 = 0.9333**；余 2 条为可证明等价
    #   （1e15 指数窗口是 docstring 登记的边界；`_num` 内层 and 因 `v == ""` 已蕴含
    #   类型判断而冗余）。判错的方向是"数值对、文本不对"。
    "src/monitor_tool/core/weather_format.py",
    # 【§460】步骤 11~18（`template_steps_detect`）：审计 17/28 ⇒ 补一份**合成旧世代样本**
    #   （`OLD_GEN_DETECT_JS`）驱动 8 个步骤的「锚点在场 ⇒ 改写」分支 + 三条边界
    #   （缺锚点报 3/4、只有一个块头入口报 skipped、reset 段真被换）
    #   ⇒ **28/28 = 1.0000**（第二十二个零容忍）。真模板走不到这些分支，旧模板是业务数据。
    "src/monitor_tool/core/template_steps_detect.py",
    # 【§461】后加步 26~29（`extras`）：审计 11/16 ⇒ 补 4 条（weather_refresh / prefill_new
    #   的双判 `and`、history 的 marker-only 分支、history 值替换）+ 1 条不可达边界复核
    #   ⇒ **15/16 = 0.9375**。判错的方向是"报告说已是最新、实际函数/值没改"。
    "src/monitor_tool/core/template_steps_extras.py",
    # 【§461】兼容层（`writeback` 的 `_step_21_compat_helpers`）：审计 18/21 ⇒ 补 2 条
    #   （「只缺一个 + 无注入口」两个方向各一条 + 一条正向注入）⇒ **21/21 = 1.0000**
    #   （第二十四个零容忍）。判错的方向是"半修谎报 patched"。
    "src/monitor_tool/core/template_steps_writeback.py",
    # 【§189 · A-12④】覆盖面从"判官模块"扩到**入口 / 裁决层**（A26 那一类）
    "web/backend/app/netguard.py",
    "web/backend/app/pathguard.py",
    # 【§210 · W3-5② 前半】再扩到**日期链对齐**（§186 新立的 A-17 修法）。
    #   并入前先把判据补齐：首跑 40/45 杀 ⇒ 补 3 条"原因不能被覆盖 / 日志要带根因"的行为用例
    #   （`tests/test_weather_date_align.py` 五之二组）⇒ 复跑 **44/45 杀 = 0.9778**；
    #   唯一存活体是 `newest_column_date` 里 max 取值的并列序等价体（基线里带复核正文）。
    #   ⚠ 同一轮实测过的 `core/sampling.py`（163 体 / 138 杀 / 24 存活）**没有并入**：
    #     那 24 条多数是边界判据缺失，逐条补用例是独立一轮 ⇒ 缺口清单见台账 W3-5②。
    "src/monitor_tool/core/weather_align.py",
    # 【§212 · W3-5② 后半】再扩到**抽样内核**（A 层，E1-b 可判定性的真值源）。
    #   并入前逐条分诊过 24 条存活体：22 条补了边界判据（138 ⇒ 160 杀），2 条写了等价复核正文；
    #   另外把 `postfix` 的死循环形改成有界推进 ⇒ `timeout` 归零（基线不许带 error/timeout）。
    # 【2026-12-31 A4r】抽样内核拆到 sampling_parser/sampling_eval/sampling_shape（185→49+96+40；sampling 仅门面 0 变异）。
    "src/monitor_tool/core/sampling_parser.py",
    "src/monitor_tool/core/sampling_eval.py",
    "src/monitor_tool/core/sampling_shape.py",
    # 【§393】再扩到**日期列清单**（`date_plan`）：它是"把哪一列当哪一天"的唯一实现，
    #   判反一格的后果是整段数据写进错误的日期列（不可逆），而此前只有"一条判据一次注入"的抽样。
    #   首跑 **13/18 = 0.7222、5 个存活** ⇒ 三个是**区间边界从未被测**（1 月 / 1 日 / 31 日），
    #   一个是 `_build` 进位标志用 `min(d, 28)` 当对照基准（d>28 的合法日期全被误报进位，已修根因），
    #   一个是 `_match` 里归一化与 `_TOKEN` 字符类冗余的等价体。补 3 条判据 + 修 1 行 ⇒ **19/21 = 0.9048**。
    "src/monitor_tool/core/date_plan.py",
    # 【§395】再扩到**每轮编排**（`run_rounds`）：它决定"这一期从哪一列开始、写几列、
    #   什么时候停"，判反一格的后果是整期数据落在错误的列 / 少写一期，且不可逆。
    #   首跑 **25/43 = 0.5814、18 个存活**（编排层判别面比纯函数薄得多）⇒ 逐条分诊后补 7 条判据、
    #   写 3 条等价复核 ⇒ **40/43 = 0.9302**。分诊里最值钱的三条：
    #   ① 「配置表没有开关区块」时零追加被误归因成"开关全关"（没有用例走过 switch_entries==0）；
    #   ② 逐轮日报表刷新只数 Activate 会假绿（收尾保存块也激活）⇒ 改为数 `_recalc_daily`；
    #   ③ 「日期对齐已接管」那条路径（attempted=True & changed=True）从未被走过 ——
    #      把它写成"未接管"会退回直写日期格，**把公式换成常量**（A-17 的不可逆后果）。
    "src/monitor_tool/core/run_rounds.py",
    # 【2026-12-31 A4o】逐轮纯 helper/中间保存判定/刷新抽到 run_rounds_pure.py（17；run_rounds 57→40+17）。
    "src/monitor_tool/core/run_rounds_pure.py",
    # 【§396】再扩到**参数值域校验**（`config_validate`）：判反一格的两面都是真事故 ——
    #   放宽 ⇒ 「min>max / 限差为负」被放行，数据整体镜像且无报错；收紧 ⇒ 合法配置被拒、
    #   用户被卡住。首跑 **39/46 = 0.8478、7 个存活** ⇒ 补 4 条判据（布尔归一 / 空日期清单 /
    #   上下限相等 / 只缺一侧不崩）+ 2 条等价复核 ⇒ **44/46 = 0.9565**。
    "src/monitor_tool/core/config_validate.py",
    # 【§397】再扩到**抽样写入计划**（`sampling_plan`）：读哪一列、认哪些公式、哪些格子算"可写"。
    #   判反一格 ⇒ 写错列 / 把幻影空行当真数据 / 整列抽样静默失效，全部是"看起来有数"的静默错。
    #   首跑 **30/50 = 0.6000、20 个存活**（计划层判别面极薄）⇒ 补 9 条判据 + 1 条等价复核
    #   ⇒ **49/50 = 0.9800**。分诊里最值钱的三条：
    #   ① `bool` 求值结果必须拒（`bool` 是 `int` 子类，isinstance 拦不住）——写反就凭空多出 0/1；
    #   ② 有效数据行判据写反 ⇒ 数值格全被当空 / 方向标签行被当数据行（双块表只剩一行）；
    #   ③ `UsedRange` 的 0 值兜底与退化守卫写反 ⇒ 整段抽样静默失效或拿负列号继续跑。
    "src/monitor_tool/core/sampling_plan.py",
    # 【§398】再扩到**插列与引用平移**（`column_insert`）：平移判错 ⇒ 表内公式指向错误的列，
    #   表面"有数无报错"（真机一次要平移 6951 条引用）。规模小（194 行）但决策密集。
    #   首跑 **7/9 = 0.7778**，两个存活都是**护栏边界**（`col < 2` 的 2 这一格、
    #   `source <= col` 的相等这一格）⇒ 补 2 条判据 ⇒ **9/9 = 1.0000**（零存活，下限锁 1.0）。
    "src/monitor_tool/core/column_insert.py",
    # 【§399】再扩到**天气回写与失败判定**（`weather_sync`）：判错会把"没取到"写成真值、
    #   或把真值判成占位符 ⇒ 报告天气栏静默失真（数字都长得像数，表里看不出来）。
    #   首跑 **44/57 = 0.7719、13 个存活** ⇒ 补 7 条判据（三态结论 / 恰好两格 / 日志原因透传 /
    #   日期列精确优先 / 单候选不误报歧义 / 零 UsedRange / 日志 OK 但三格占位）
    #   + 3 条等价复核 ⇒ **54/57 = 0.9474**。
    "src/monitor_tool/core/weather_sync.py",
    # 【2026-12-31 A4h】日志列/失败结论/用户文案抽到 weather_verdict.py（17/17；weather_sync 60→43+17）。
    "src/monitor_tool/core/weather_verdict.py",
    # 【§400】再扩到**单趟链**（`run_single`）—— 与 §395 已覆盖的 `run_rounds` 对称。
    #   首跑 **8/25 = 0.3200、17 个存活**（迄今最低）⇒ 补 13 条判据 ⇒ **25/25 = 1.0000**
    #   （本仓第二个零容忍模块）。最值钱的三条：
    #   ① 「auto/minimal 但 WPS 手动重算」的安全闸门有四处算子，任一写反都会静默导出陈旧数据；
    #   ② 宏名被指纹探测替换后失败，报错若不说明"原请求是谁"，排查方向直接偏；
    #   ③ 指定了 PDF 路径却取默认同名路径 ⇒ 静默覆盖同目录旧 PDF。
    "src/monitor_tool/core/run_single.py",
    # 【2026-12-31 A4l】计时器/外链刷新抽到 run_single_common.py（8/8；run_single 25→17+8）。
    "src/monitor_tool/core/run_single_common.py",
    # 【§401】再扩到**开关同步 + 宏稳健壳**（`sheet_sync`）。首跑 **9/31 = 0.2903、22 存活**
    #   ⇒ 补 11 条判据 ⇒ **28/31 = 0.9032**。最值钱的四条：
    #   ① `_plan_switch_writes` 的 `in` 写反 ⇒ 配置表里**未受管的历史开关全被写成 false**；
    #   ② `_count_enabled_switches` 的 `is None` / `== "true"` 写反 ⇒ 启用统计失真（假告警/漏告警）；
    #   ③ `_is_macro_resolve_error` 写反 ⇒ 执行期故障被当"宏名未解析"⇒ 写类宏被重复执行；
    #   ④ `_OpxSheet` 的 `max_row or 0` 写成 `and` ⇒ 末行恒 0 ⇒ 配置表被重复追加。
    "src/monitor_tool/core/sheet_sync.py",
    # 【§402】再扩到**T1「本次→上次」平移链**（`run_shift`）—— 全仓最"判反即静默错数据"的一段。
    #   首跑 **53/78 = 0.6795、25 存活** ⇒ 补 14 条判据 ⇒ **70/78 = 0.8974**（8 条复核：
    #   6 条等价 + 2 条"不可达（依赖不变量）"，后者其中一条是长度契约的余量闸，保留当哨兵）。
    "src/monitor_tool/core/run_shift.py",
    # 【2026-12-31 A4i】预平移纯判定/列读写抽到 run_shift_plan.py（53/59；run_shift 88→29+59）。
    "src/monitor_tool/core/run_shift_plan.py",
    # 【§403】再扩到**模块体检与补全**（`module_autofill`，纯 zip/XML 侧）。
    #   首跑 **78/93 = 0.8387、15 存活** ⇒ 补 9 条判据 ⇒ **92/93 = 0.9892**（1 条等价）。
    #   最贵的三处：识别阈值被抬高（两列天气表认不出 ⇒ 再建空表 ⇒ A-9）、
    #   dimension 不同步（只读解析裁剪 ⇒ "补全没生效"）、改名不让位（重名表 ⇒ Excel 打开即报错）。
    "src/monitor_tool/core/module_autofill.py",
    # 【2026-12-31 A4f】XML 写回/改名 helper 抽到 autofill_xml.py（18/19 + 1 条原等价复核；module_autofill 61→42+19）。
    "src/monitor_tool/core/autofill_xml.py",
    # 【2026-12-30 A4b】内容指纹/XML 读取 helper 抽到 weather_sheet_probe.py（34/34 全杀；module_autofill 95→61，总量不变）。
    "src/monitor_tool/core/weather_sheet_probe.py",
    # 【§404】再扩到**重跑某一期**（`rerun_period`：快照 + 计划 + 恢复）。
    #   为什么挑它：判错就是**覆盖掉用户唯一的好快照**，或"重跑了一期却报成功"。
    #   首跑 **33/53 = 0.6226、20 存活** ⇒ 补 7 条判据 ⇒ **52/53 = 0.9811**（1 条等价）。
    "src/monitor_tool/core/rerun_period.py",
    # 【§405】再扩到**随机参数注入源头**（`random_inject`，1322 行 / 205 个变异体）。
    #   首跑 **125/206 = 0.6098、80 存活 + 1 死循环** ⇒ 分三批补 25 条判据 ⇒
    #   **194/205 = 0.9463**（1 条按死循环排除、8 条等价、1 条不可判据化、2 条待决）。
    #   最贵的三处：`_fmt_num` 指数展开（写 1e-07 读回放大 1e7 倍）、
    #   `param_reachability` 三段最小 LET 被判不可达（面板字段改了不生效）、
    #   `mismatched_cells` 的 `not` 被删（报"一致"的格＝假红，真漂移不报）。
    "src/monitor_tool/core/random_inject.py",
    # 【2026-12-31 A4t】识别层/计划层拆到 random_inject_detect.py / random_inject_plan.py（138→75+46+17）。
    "src/monitor_tool/core/random_inject_detect.py",
    "src/monitor_tool/core/random_inject_plan.py",
    # 【2026-12-30 A4c】值域/输入归一/块参数健全性抽到 random_param_domain.py（76/84 计分，8 条原有等价复核；random_inject 222→138+84）。
    "src/monitor_tool/core/random_param_domain.py",
    # 【§406】再扩到**宏注入的十步"已打补丁"判定**（`template_steps_prefill`）。
    #   每一步都靠"源码里是否已有这段补丁"决定要不要再注入 —— 判定写反 = 重复注入
    #   （同一段补丁进两遍 ⇒ JSA 语法错/行为翻倍）或"该注入却没注入"。
    #   首跑 **29/42 = 0.6905、13 存活**（第 8/9/10 步此前**零用例**）⇒ 补 5 条 ⇒ **42/42 = 1.0**。
    "src/monitor_tool/core/template_steps_prefill.py",
    # 【§407】再扩到**一次运行的编排层**（`run_session`：开簿/准备/收尾/回读/停机）。
    #   判错影响面是**整轮**（开簿失败被静默放过、收尾把成功报成失败、停机漏关实例）。
    #   首跑 **37/73 = 0.5068、36 存活** ⇒ 补 11 条判据 ⇒ **70/73 = 0.9589**（3 条复核）。
    "src/monitor_tool/core/run_session.py",
    # 【2026-12-31 A4w】诊断层/收尾层拆到 run_session_diag.py / run_session_finish.py（82→34+23+25）。
    "src/monitor_tool/core/run_session_diag.py",
    "src/monitor_tool/core/run_session_finish.py",
    # 【§408】再扩到**宏补丁落盘/校验层**（`template_patch`：编解码 / zip 原地基换 /
    #   供体注入 / 关系修复 / 体检升级）。红线"宏与部件不得销毁"压在这里。
    #   首跑 **66/85 = 0.7765、19 存活** ⇒ 补 8 条判据 ⇒ **84/85 = 0.9882**。
    #   最贵的三处：整代升级的 `==` 写反（除 bin 外所有部件被宏字节替换）；
    #   CT/rels 读侧写反（原有声明全丢）；donor 备份关键词放宽（注入错误来源的宏）。
    "src/monitor_tool/core/template_patch.py",
    # 【2026-12-31 A4q】donor 注入/关系修复/verify/upgrade 抽到 template_patch_ops.py（63/63；template_patch 85→22+63）。
    "src/monitor_tool/core/template_patch_ops.py",
    # 【2026-12-31 A4d】bin 编解码/外壳重建抽到 template_bin.py（1/1；template_patch 86→85+1 总量不变）。
    "src/monitor_tool/core/template_bin.py",
    # 【§409】再扩到**模板/宏识别层**（`template_recog`：认配置表/天气表/数据表、宏入口、
    #   宏丢失与 TZFIX/世代体检）。判错认错表 ⇒ 参数与数据写进错误的受害人表。
    #   首跑 **22/72 = 0.3056（迄今最低）** ⇒ 扩判别面 + 补 11 条判据 ⇒ **72/72 = 1.0**。
    "src/monitor_tool/core/template_recog.py",
    # 【2026-12-31 A4n】宏解析/TZFIX 校验实现抽到 template_macro_checks.py（25/25；template_recog 80→55+25）。
    "src/monitor_tool/core/template_macro_checks.py",
    # 【§410】再扩到**主入口 + COM 适配层**（`run_core`：1133 行 / 65 体）。
    #   首跑 **24/65 = 0.3692、41 存活 + 1 死循环**（hooks 守卫写反⇒走真 COM）。
    #   补 12 条判据（4 个专属套件 + 3 条 fake 端到端）⇒ **52/65 = 0.80**（13 条复核，
    #   含 1 条按 KNOWN_HANGS 排除）。最贵四族：WPS 便携兜底启停、种子自愈、
    #   PDF 后端选择与宏名替换说明、运行记录 ok 判定。
    "src/monitor_tool/core/run_core.py",
    # 【2026-12-31 A4x】环境/上下文/准备层拆到 run_core_env.py / run_core_context.py / run_core_prep.py（73→18+10+11+34）。
    "src/monitor_tool/core/run_core_env.py",
    "src/monitor_tool/core/run_core_context.py",
    "src/monitor_tool/core/run_core_prep.py",
    # 【§412】再扩到**A 层抽样落地**（`sampling_apply`：写值/合并格安全写/批量/回读核对）。
    #   首跑 **28/40 = 0.70、12 存活** ⇒ 补 9 条判据 ⇒ **40/40 = 1.0**（第七个零容忍）。
    #   最贵三处：`_block_values` 长度不符判反（zip 截断 ⇒ 半写入报成功）、空行 `row[0]` 抛错、
    #   合并/常规两条路径各有一处 `corrected` 计数（同一语义两处实现，判据必须各证一次）。
    "src/monitor_tool/core/sampling_apply.py",
    # 【§413】再扩到**备份的列举 / 描述 / 恢复 / 撤销**（`backup`：唯一会覆盖用户汇总表的模块）。
    #   首跑 **22/26 = 0.8462、4 存活** ⇒ 补 3 条边界判据（1 MiB 口径 / 恰好 1 小时与
    #   1 分钟 / `backup_info` 取值来源）⇒ **26/26 = 1.0**（第八个零容忍）。
    #   四个存活体全是"相等边界从未被取到"：`sz < 1024*1024`、`secs >= 3600`、
    #   `secs >= 60`、`backup_info` 的 `ts is None`（解析成功后反而去读 mtime）。
    "src/monitor_tool/core/backup.py",
    # 【§414】再扩到**P1 写入计划生成器**（`formula_write_plan`：该写哪些格、写成什么公式）。
    #   首跑 **1/33 = 0.0303（迄今最低）** —— 判别面只有执行器套件，计划生成本身零判据。
    #   补 14 条行为判据（假快照 + 假公式读器）⇒ **33/33 = 1.0**（第九个零容忍）。
    #   最贵四处：`infer_round` 的上一列取 `<=`（上次X 与本次X 同列）、块头行排除、
    #   两个时间表头的 `or`（缺一个就 KeyError）、OFFSET 基准缺失时 `and`⇒`or`（KeyError）。
    "src/monitor_tool/core/formula_write_plan.py",
    # 【§415】再扩到**表结构识别层**（`sheet_profile`：日期列 / 点号列 / 数据块 / 追加列 / 分析边界）。
    #   首跑 **23/34 = 0.6765、11 存活** —— 缺口集中在私有助手 `_first_scalar_row` 的
    #   长度与形态边界、`WsSnapshot` 的降级口径、二次键列 `cand == max_col` 的边界。
    #   补 5 条判据 ⇒ **33/34 = 0.9706**（唯一存活是 `_append_col` 的 `> 1` 等价体，
    #   依赖"date_cols 为空 ⇒ first_date_col = max_col+1"这条生产不变量）。
    "src/monitor_tool/core/sheet_profile.py",
    # 【§416】再扩到**时程图源行修复**（`chart_rows`：从日报表图表 XML 取行号，
    #   再用基线列校准「时程行 ↔ 分析区行」映射后写新列）。
    #   首跑 **23/30 = 0.7667、7 存活**；其中 4 条落在 `chart_rows_of_summary` ——
    #   这一段此前**零判据**（其余用例都把它打桩掉）。补 3 条 zip 夹具判据 ⇒
    #   **27/30 = 0.90**；余 3 条是不可达（ctx 的 str 不变量 + COM UsedRange 契约）。
    "src/monitor_tool/core/chart_rows.py",
    # 【§417】再扩到**逐测点参数扫描**（`point_scan`：选表 / 合并判据 / 最小行数 / 单位来源 /
    #   LET 参数合并 / mtime 缓存）。首跑 **10/41 = 0.2439** —— 扫描主干此前零判据。
    #   新建 `tests/test_point_scan.py`（11 例）⇒ **37/41 = 0.9024**；
    #   余 4 条：1 条等价（`col <= 0`，依赖快照列 0 恒 None 的判据）+ 3 条不可达
    #   （blocks 恒非空 / header_row ≥ 1 / spec.kind 恒非空）。
    "src/monitor_tool/core/point_scan.py",
    # 【§418】再扩到**宏后天气收尾**（`weather_post`：三态判定 / 接管 / 兜底回写 / 复核）。
    #   首跑 **21/24 = 0.875、3 存活**，三条都落在"用户能不能看见"这一层：
    #   消息通道被换成空壳 / 跳过条数报 0 / 无原因时文案印出 `None`。补 3 条 ⇒ **24/24 = 1.0**
    #   （第十个零容忍）。
    "src/monitor_tool/core/weather_post.py",
    # 【§419】再扩到**运行参数归一**（`run_params`：期数/种子/倍速/PDF 模式/重算模式/宏名/
    #   确认阈值/摘要文案）。首跑 **22/28 = 0.7857、6 存活**：种子的两个**端点**（0 与 2^31-1）
    #   从未被测 —— 0 被判非法回落（"关随机"变成"被修正"）、恰好上界被标记钳制；
    #   `coerce_bool` 的 `is None` 写反（**所有非 None 值一律 False**）+ 字符串真值表写反；
    #   摘要的轮数默认值两处 `or`。补 3 条 ⇒ **28/28 = 1.0**（第十一个零容忍）。
    "src/monitor_tool/core/run_params.py",
    # 【§420】再扩到**A/B 两臂的抽样接线**（`sampling_wiring`：种子推导 / 日期段 / 源列定位 /
    #   快照 / 落地调度）。首跑 **36/57 = 0.6316、21 存活**；补 12 条边界判据
    #   （1 列 / 1 行 / 恰好两列日期 / 源列==目标列 / 失败留痕 / 修正计数）⇒ **50/57 = 0.8772**；
    #   余 7 条：2 条等价（长度补零、种子基准取法）+ 4 条不可达（COM UsedRange 契约 ≥ 1）
    #   + 1 条等价（灰度"无"分支不可达）。
    "src/monitor_tool/core/sampling_wiring.py",
    # 【§421】再扩到**天气文本口径**（`weather_text`：WMO 码表 / 描述归一 / 风向 / 保留表头）。
    #   首跑即 **12/14 = 0.8571、2 存活**，两条都是**纯等价**（`or`→`and` 的早退消失后
    #   由异常兜底给出同一个 None / "N/A"）⇒ 无可补判据，floor 0.85 只容这 2 条。
    "src/monitor_tool/core/weather_text.py",
    # 【§422】再扩到**合并格锚点批量探测**（`merge_probe`：三态判定 + 回退逐格）。
    #   4 个体全部杀掉 ⇒ **4/4 = 1.0**（第十二个零容忍）。规模最小的一档
    #   （56 行 / 4 个决策点）⇒ 判定力上限低，诚实记在 MIN_MUTANTS=4。
    "src/monitor_tool/core/merge_probe.py",
    # 【§423】再扩到**模板结构契约**（`template_contract`：配置表/数据表/天气表/日报表前置断言）。
    #   首跑 **7/10 = 0.70、3 存活**：未提供日报表时仍告警（`and`→`or` ⇒ 用户被一条
    #   不存在的结构缺口拦住）+ 两处 UsedRange 的 `or 1`（不可达，外部契约）。
    #   补 1 条 ⇒ **8/10 = 0.80**，floor 0.80。
    "src/monitor_tool/core/template_contract.py",
    # 【§424】再扩到**配置读写**（`config_io`：读现存配置 / 保存新配置 / 合并宏）。
    #   首跑 **6/18 = 0.3333、12 存活**，缺口全在「开关区块」：区块外的配置项被当开关、
    #   区块标题混进配置键、缺开关不追加（宏拿不到启用表）、无区块时把首行顶掉、
    #   随机写回后端选反（COM 配置走 openpyxl ⇒ 被 WPS 回滚）。补 6 条 ⇒ **13/18 = 0.7222**。
    "src/monitor_tool/core/config_io.py",
    # 【§425】再扩到**LET 公式参数解析**（`let_params`：noise/alarm/step 的唯一来源）。
    #   **8/9 = 0.8889**，唯一存活体登记为「待决」（探针实测有差异、目标测试集未判红）。
    "src/monitor_tool/core/let_params.py",
    # 【§426】再扩到**P1 COM 执行器**（`p1_formula_apply`：公式走 .Formula / 静态值走 .Value2 /
    #   批量失败整段回退）。首跑 **6/13 = 0.4615、7 存活**：空白表名与下划线辅助表的跳过、
    #   无计划表静默跳过、空计划不计表、单表失败留痕 —— 这五格此前零判据。补 4 条 ⇒ **12/13 = 0.9231**。
    "src/monitor_tool/core/p1_formula_apply.py",
    # 【§427】再扩到**运行记录**（`run_record`：台账装配 / 成败 / PDF / 回读结论）。
    #   首跑 **8/12 = 0.6667、4 存活**（时间戳被丢、readback_ok 反、None 计数抛 TypeError）
    #   ⇒ 补 1 条 ⇒ **12/12 = 1.0**（第十三个零容忍）。
    "src/monitor_tool/core/run_record.py",
    # 【§470】扩到 **`utils/` 纯函数层**（不碰 COM/WPS，可完全离线驱动）。8 个模块：
    #   首跑 15/42、4/8、1/3、12/14、4/5 … 共 **96 体 / 78 杀**，逐模块补判据后
    #   ⇒ **94/96**（余 2 条已写等价复核：`sanitize_path` 的短路时机、根 logger 的同值赋值）。
    #   判错后果分两类：**日志链**（少记/错记 = 事故时没有证据）与**落点/预算/签名**
    #   （路径解析、性能开关、签名判据 = 静默失效）。
    "src/monitor_tool/utils/log.py",
    "src/monitor_tool/utils/log_redirect.py",
    "src/monitor_tool/utils/logging_bridge.py",
    "src/monitor_tool/utils/paths.py",
    "src/monitor_tool/utils/perf_probe.py",
    "src/monitor_tool/utils/perf_switches.py",
    "src/monitor_tool/utils/xmlguard.py",
    "src/monitor_tool/utils/authenticode.py",
    # 【§471】扩到 **`web/backend/app/` 第一批：小体量纯函数（1~10 体）**，9 个模块
    #   共 39 体，首跑 33/39 ⇒ 补 6 条判据后 **39/39**。判错后果：状态/阶段标签错位
    #   （界面把"失败"显示成"完成"）、撤销窗口语义反、模板坐标读不到（软件接管静默不执行）、
    #   安装包文件名放行 `..`（路径逃出暂存区）、审计日志到点不轮转。
    "web/backend/app/status_labels.py",
    "web/backend/app/engine_modes.py",
    "web/backend/app/tpl_moved.py",
    "web/backend/app/com_visibility.py",
    "web/backend/app/undo.py",
    "web/backend/app/weather_offline.py",
    "web/backend/app/weather_fetch.py",
    "web/backend/app/updates_staging.py",
    "web/backend/app/audit.py",
    # 【§471b】后端 app 第二批：**中等体量、纯逻辑为主**（18~31 体），5 个模块共 121 体，
    #   首跑 78/121 ⇒ 补 22 条判据后 **120/121**（余 1 条已写等价复核）。
    #   判错后果：单实例锁判活（双开静默丢记录）、参数归一（抽样区间整体错位）、
    #   重跑来源认错表、校验结论文案（缺配置表却全绿）、模板扫描（改名即永久失踪）。
    "web/backend/app/instancelock.py",
    "web/backend/app/params.py",
    "web/backend/app/tplops.py",
    "web/backend/app/validator.py",
    "web/backend/app/config.py",
    # 【§472】后端 app 第三批：`scheduler`（排程/超时看护）+ `tplconfig`（模板配置读写）。
    #   scheduler 首跑 33/34（1 条**构造性活锁**登记为 known-hang，见 runner 的 KNOWN_HANGS）
    #   ⇒ 33/33；(tplconfig) 首跑 13/51 ⇒ 发现「专属套件 test_secret_masking.py 没进目标集」
    #   后 30/51 ⇒ 补 12 条判据 ⇒ **48/51**（余 3 条已写等价复核）。
    "web/backend/app/scheduler.py",
    "web/backend/app/tplconfig.py",
    # 【2026-12-31 A4e】纯掩码/字段/开关/路径 helper 抽到 tpl_helpers.py（24/26 计分，2 条原等价复核；tplconfig 49→23+26）。
    "web/backend/app/tpl_helpers.py",
    # 【§473】后端 app 第四批：**状态与数据通道**（store / parser / updates /
    #   updates_download）。`engine` 体量最大，按 §471 定的顺序留最后。
    "web/backend/app/store.py",
    # 【2026-12-31 A4s】演示数据/迁移与批量改删抽到 store_seed.py / store_bulk.py（47→32+10+5）。
    "web/backend/app/store_seed.py",
    "web/backend/app/store_bulk.py",
    # 【2026-12-30 A2】事件分片子系统中抽到 event_store.py（19/20 + 等价复核；store 79 体不变：59+20）。
    "web/backend/app/event_store.py",
    # 【2026-12-30 A2b】备份/恢复/health 抽到 store_backup.py（12/12；store 59 体不变：47+12）。
    "web/backend/app/store_backup.py",
    "web/backend/app/parser.py",
    "web/backend/app/updates.py",
    "web/backend/app/updates_download.py",
    # 【§489 续记】再扩到**任务运行时本体**（`engine`）：判反一格是任务状态说反、
    #   并发名额形同虚设、终态事件丢在内存里、失败归因误导用户。
    #   首跑 68/145 = 0.4690（77 存活，4 条构造性活锁已排除）⇒ 逐轮补判据：
    #   参数接线 → 归因三态 → 事件裁剪 → Tee 路由 → 平台探测 → 失败收尾 → 模拟链
    #   ⇒ **141/144 = 0.9792**，余 3 条均**实测**等价（不是推演：见各自 review 的输入集）。
    "web/backend/app/engine.py",
    # 【2026-12-31 A4p】事件流/SSE/心跳方法抽到 engine_runtime.py（23；engine 63→40+23）。
    "web/backend/app/engine_runtime.py",
    # 【2026-12-30 A1】stdout 日志路由从 engine 拆出（纯搬移；覆盖率不缩水：engine 132 + engine_log 9 = 原 141）。
    "web/backend/app/engine_log.py",
    # 【2026-12-30 TaskRuntime 拆分】原 engine 132 体 = engine 72 + engine_probe 13 + engine_com 35 + engine_sim 12（总量不变）。
    "web/backend/app/engine_probe.py",
    "web/backend/app/engine_com.py",
    "web/backend/app/engine_sim.py",
    # 【2026-12-30 A4】RuntimeRegistry 自 engine.py 抽到 engine_registry.py（9/9 计分，8 杀 + 1 等价复核）。
    "web/backend/app/engine_registry.py",
    # 【§496】再扩到**TM-01b / TM-27 的两段判据代码**（`param_shape` 形态检测器 +
    #   `half_param_scan` 整簿扫描）。理由：它们是 2026-12-01 才落地的（§481 / §492），
    #   此前只经「真模板 0 命中 + 污染快照 12 格」一次性对照，没有算子级判别力。
    #   首跑 `param_shape` **20/24 = 0.8333（4 存活）** ⇒ 四条各指向一个真实空洞：
    #   ① `start < 0`（不带 `=` 的公式不切）；② `while i < len`（括号不配对的残句）；
    #   ③ `isinstance` 的 `or`（None/数字格值直接做 `in` 会 TypeError）；
    #   ④ `CorrectionStep` 的粗粒度闸门（"body 里出现参数就放过" ⇒ **半改形态漏判**）。
    #   ④ 是**真缺陷**（不是缺用例）：`CEILING((ABS(x)-9.6)/0.5,_xlpm.CorrectionStep_mm)`
    #   与 `CEILING(_xlpm.CorrectionStep_mm*2,0.5)` 两族被静默放过 ⇒ 改成按**步长位**
    #   判（`_ceil_args` + 先看除数写死），并补 6 条判据 ⇒ **29/30 = 0.9667**，
    #   余 1 条（`step_slot` 的 `or`→`and`）**实测等价**（1183 条语料 0 差异）。
    #   `half_param_scan` 首跑 4/5（截断边界 `>` 与 `>=` 无人取）⇒ 补 1 条 ⇒ **5/5 = 1.0**。
    "src/monitor_tool/core/param_shape.py",
    "src/monitor_tool/core/half_param_scan.py",
    # 【§505】再扩到**报警阈值读取**（`alarm_check`，§492 从 template_precheck 下沉）：
    #   判反一格是报警线读错（下界/上界互换、汇总文案格被当判定格、同表两形态静默取第一行），
    #   全部是"界面显示配置正常、实际限差对不上"的静默错。首跑 **11/13 = 0.8462（2 存活）**：
    #   两条都是 L42 `Lt→LtE` —— `low < 0` 与 `0 < high` 的**等号侧边界**（下界恰好 0 /
    #   上界恰好 0），现有用例的下界全是负数，抓不到 ⇒ 补 2 条边界判据 ⇒ **13/13 = 1.0**
    #   （第二十三个零容忍）。
    "src/monitor_tool/core/alarm_check.py",
    # 【2026-12-29 扩面 · 112 ⇒ 116】四个已有专属测试、此前未登记的纯函数边界模块：
    #   xlsx_limits（zip 解压炸弹闸）/ origin（同源与开发端口判定）/
    #   http_tuning（HTTP 缓存与 gzip 调优）/ matrix_preview（矩阵曲线预览扫描与取值）。
    "web/backend/app/xlsx_limits.py",
    "web/backend/app/api/origin.py",
    "web/backend/app/http_tuning.py",
    "web/backend/app/matrix_preview.py",
    "web/backend/app/env_guard.py",
)

#: 判别力口径（= runner ``_MODULES[*]["tests"]``）。**删一个测试文件 = 缩小口径**
#: ⇒ 必须同改此处（可见 diff），且重跑基线；否则本守卫判红。
EXPECTED_TESTS = {
    # 【§472】scheduler 的判据在 test_schedule（线程面 + HTTP 面）；tplconfig 的判据分散在
    #   四套里 —— **`test_secret_masking.py` 是它的专属套件**（首跑漏掉它，掩码一类全"存活"）。
    "web/backend/app/scheduler.py": ("web/backend/tests/test_schedule.py",),
    # 【§489 续记】engine 的判据分散在五套：produced（产物登记/参数接线，本轮主要扩这里）、
    #   timeout（A2 超时与心跳）、events_ring（事件环）、tee_router（并发日志路由）、
    #   api_contract（后端契约，白名单与开关语义）。
    "web/backend/app/engine.py": (
        "web/backend/tests/test_engine_produced.py",
        "web/backend/tests/test_task_timeout.py",
        "web/backend/tests/test_events_ring.py",
        "web/backend/tests/test_tee_router_concurrency.py",
        "web/backend/tests/test_api_contract.py",
    ),
    # 【2026-12-31 A4p】engine_runtime 判别面与 engine 同源（事件环/超时/SSE/契约五套）。
    "web/backend/app/engine_runtime.py": (
        "web/backend/tests/test_engine_produced.py",
        "web/backend/tests/test_task_timeout.py",
        "web/backend/tests/test_events_ring.py",
        "web/backend/tests/test_tee_router_concurrency.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/engine_log.py": (
        "web/backend/tests/test_tee_router_concurrency.py",
        "web/backend/tests/test_engine_produced.py",
    ),
    "web/backend/app/engine_probe.py": (
        "web/backend/tests/test_engine_produced.py",
        "web/backend/tests/test_task_timeout.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/engine_com.py": (
        "web/backend/tests/test_engine_produced.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/engine_sim.py": (
        "web/backend/tests/test_engine_produced.py",
        "web/backend/tests/test_task_timeout.py",
    ),
    "web/backend/app/engine_registry.py": (
        "web/backend/tests/test_engine_produced.py",
        "web/backend/tests/test_task_timeout.py",
    ),
    "web/backend/app/tplconfig.py": (
        "web/backend/tests/test_tplconfig_random_params.py",
        "web/backend/tests/test_tplconfig_recognition_warnings.py",
        "web/backend/tests/test_config_validate_cross.py",
        "web/backend/tests/test_secret_masking.py",
    ),    # 【§471b】后端 app 第二批。
    # 【§473】store 判据分散在读缓存/事件分片/恢复三套 + 通用 API 契约；
    #   parser 的专属套件是 characterization，属性测试与 API 也吃它的结论；
    #   updates 与 updates_download 共用 test_update.py（同一条更新链的两侧）。
    "web/backend/app/store.py": (
        "web/backend/tests/test_store_read_cache.py",
        "web/backend/tests/test_store_events_split.py",
        "web/backend/tests/test_store_recovery.py",
        "web/backend/tests/test_perf_store.py",
        "web/backend/tests/test_api_contract.py",
    ),
    # 【2026-12-31 A4s】store_seed / store_bulk 判别面与 app_store 同源（五套）。
    "web/backend/app/store_seed.py": (
        "web/backend/tests/test_store_read_cache.py",
        "web/backend/tests/test_store_events_split.py",
        "web/backend/tests/test_store_recovery.py",
        "web/backend/tests/test_perf_store.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/store_bulk.py": (
        "web/backend/tests/test_store_read_cache.py",
        "web/backend/tests/test_store_events_split.py",
        "web/backend/tests/test_store_recovery.py",
        "web/backend/tests/test_perf_store.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/tpl_helpers.py": (
        "web/backend/tests/test_tplconfig_random_params.py",
        "web/backend/tests/test_tplconfig_recognition_warnings.py",
        "web/backend/tests/test_config_validate_cross.py",
        "web/backend/tests/test_secret_masking.py",
    ),
    "web/backend/app/event_store.py": (
        "web/backend/tests/test_store_events_split.py",
        "web/backend/tests/test_store_recovery.py",
        "web/backend/tests/test_perf_store.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/store_backup.py": (
        "web/backend/tests/test_store_recovery.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/parser.py": (
        "web/backend/tests/test_parser_characterization.py",
        "web/backend/tests/test_property_invariants.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/updates.py": ("web/backend/tests/test_update.py",),
    "web/backend/app/updates_download.py": ("web/backend/tests/test_update.py",),
    "web/backend/app/instancelock.py": (
        "web/backend/tests/test_instancelock_pid_state.py",
        "web/backend/tests/test_instancelock_race.py",
        "web/backend/tests/test_instancelock_cleanup_paths.py",
        "web/backend/tests/test_single_instance_failclosed.py",
    ),
    "web/backend/app/params.py": ("web/backend/tests/test_api_contract.py",),
    "web/backend/app/tplops.py": (
        "web/backend/tests/test_rerun_api.py",
        "web/backend/tests/test_api_contract.py",
    ),
    "web/backend/app/validator.py": ("web/backend/tests/test_api_contract.py",),
    # 【§471b】`config` 走**影子目录**（变异副本写在真实包目录里，跑完即删）：
    #   它的 `HERE = Path(__file__).parent` 决定 PROJECT_ROOT / TEMPLATE_DIRS，
    #   副本落到 %TEMP% 时模板扫描拿到空列表 ⇒ 对照组直接崩。
    "web/backend/app/config.py": ("web/backend/tests/test_api_contract.py",),    # 【§471】后端 app 第一批的判据都在 `web/backend/tests/`（契约套件）。
    "web/backend/app/status_labels.py": ("web/backend/tests/test_api_contract.py",),
    "web/backend/app/engine_modes.py": ("web/backend/tests/test_task_timeout.py",),
    "web/backend/app/tpl_moved.py": ("web/backend/tests/test_tpl_moved_fields.py",),
    "web/backend/app/com_visibility.py": ("web/backend/tests/test_com_visibility.py",),
    "web/backend/app/undo.py": (
        "web/backend/tests/test_api_contract.py",
        "web/backend/tests/test_hardening_p2.py",
        "web/backend/tests/test_undo_persistence.py",
    ),
    "web/backend/app/weather_offline.py": ("web/backend/tests/test_weather_fetch.py",),
    "web/backend/app/weather_fetch.py": (
        "web/backend/tests/test_weather_fetch.py",
        "web/backend/tests/test_weather_equivalence.py",
    ),
    "web/backend/app/updates_staging.py": ("web/backend/tests/test_update.py",),
    "web/backend/app/audit.py": ("web/backend/tests/test_audit_log.py",),    # 【§470】`utils/` 的判据就在各自的套件里（日志三套件共用 `log.py` 的判据面）。
    "src/monitor_tool/utils/log.py": (
        "tests/test_log_sanitize_rotate.py",
        "tests/test_log_redirect.py",
        "tests/test_log_structured.py",
    ),
    "src/monitor_tool/utils/log_redirect.py": (
        "tests/test_log_redirect.py",
    ),
    "src/monitor_tool/utils/logging_bridge.py": (
        "tests/test_logging_bridge.py",
    ),
    "src/monitor_tool/utils/paths.py": (
        "tests/test_utils_paths.py",
    ),
    "src/monitor_tool/utils/perf_probe.py": (
        "tests/test_perf_budget.py",
    ),
    "src/monitor_tool/utils/perf_switches.py": (
        "tests/test_perf_budget.py",
    ),
    # 【§470】`xmlguard` 的判据在**后端**属性测试里（DTD/实体与长度边界同属那条不变量）。
    "src/monitor_tool/utils/xmlguard.py": (
        "web/backend/tests/test_property_invariants.py",
    ),
    "src/monitor_tool/utils/authenticode.py": (
        "tests/test_signing.py",
    ),
    "src/monitor_tool/core/readback.py": (
        "tests/test_value_readback.py",
        "tests/test_readback_pure.py",
        "tests/test_readback_summary.py",
        "tests/test_readback_family_guard.py",
    ),
    "src/monitor_tool/core/readback_models.py": (
        "tests/test_value_readback.py",
        "tests/test_readback_pure.py",
        "tests/test_readback_summary.py",
        "tests/test_readback_family_guard.py",
    ),
    "src/monitor_tool/core/readback_advance.py": (
        "tests/test_readback_single_sheet_silent_skip.py",
    ),
    "src/monitor_tool/core/readback_pre.py": (
        "tests/test_readback_single_sheet_silent_skip.py",
    ),
    "src/monitor_tool/core/template_precheck.py": (
        "tests/test_template_precheck.py",
    ),
    "src/monitor_tool/core/weather_cache.py": (
        "tests/test_weather_cache_edges.py",
    ),
    "src/monitor_tool/core/limit_judge.py": (
        "tests/test_limit_judge.py",
        "tests/test_dual_limit_judgement.py",
    ),
    "src/monitor_tool/core/limit_parse.py": (
        "tests/test_limit_judge.py",
        "tests/test_dual_limit_judgement.py",
    ),
    # 【§431】只取纯 CPU 的行为套件；`verify_*_dual_track.py` 要 WPS，不能作为变异目标。
    "src/monitor_tool/core/dual_track.py": (
        "tests/test_dual_track.py",
    ),
    # 【§432】逐点生效层的判别面：表结构画像套件（字面量替换 / 行号漂移 / 缓存）
    #   + 抽样计划套件（按行夹取）；不拉 Web 契约与真机。
    "src/monitor_tool/core/point_effect.py": (
        "tests/test_sheet_profile.py",
        "tests/test_sampling_plan.py",
    ),
    # 【§434】CSV 解析/校验的判别面：表结构画像套件里的往返、空单元格、点号/副键核对。
    "src/monitor_tool/core/point_params.py": (
        "tests/test_sheet_profile.py",
    ),
    # 【§435】限差补偿的判别面：抽样计划套件（按行夹取 / 留痕 / 逐点覆盖都在这里）。
    "src/monitor_tool/core/limit_apply.py": (
        "tests/test_sampling_plan.py",
    ),
    # 【§436】块头行语义的专用套件（定位/写入/校验/降级 + 单一真源）。
    "src/monitor_tool/core/block_header.py": (
        "tests/test_block_header.py",
    ),
    # 【§437】B 轨填值的专用套件；它同时是 column_insert 的判别面（改测试要连带重跑）。
    "src/monitor_tool/core/column_prefill.py": (
        "tests/test_column_prefill.py",
    ),
    # 【§438】指纹读取层的形状矩阵与批量/逐格等价判据都在识别批量套件里。
    "src/monitor_tool/core/template_fingerprint.py": (
        "tests/test_template_recog_bulk.py",
    ),
    # 【§439】摘要文案的分支判据在回读摘要套件（RunResult 段）。
    "src/monitor_tool/core/run_result_summary.py": (
        "tests/test_readback_summary.py",
        # 【2026-12-11 · F1-5′】backup_warnings 的摘要消费判据。
        "tests/test_backup_failure_visibility.py",
    ),
    # 【§441】纯 JS 文本助手的行为判据已并入模板宏套件（含原有 brace_extract 用例）。
    "src/monitor_tool/core/template_js_text.py": (
        "tests/test_template_macro.py",
    ),
    # 【§442】天气上游纯计算判据并入天气同步套件（不改网络出口层）。
    "src/monitor_tool/core/weather_upstream.py": (
        "tests/test_weather_sync.py",
    ),
    # 【§443】偏好治理的 PII/迁移边界判据在专用行为套件。
    "src/monitor_tool/core/settings.py": (
        "tests/test_settings_behavior.py",
    ),
    # 【§444】OOXML 部件保全/宏回注/引用闸门的专用判据在保全套件。
    "src/monitor_tool/core/macro_patch.py": (
        "tests/test_write_parts_preserved.py",
    ),
    # 【2026-12-31 A4k】template_discovery 判别面 = 模板部件保全套件（含自动发现边界）。
    "src/monitor_tool/core/template_discovery.py": (
        "tests/test_write_parts_preserved.py",
    ),
    # 【2026-12-11】F1-2 拆分后的备份判别面（轮转保留 / 截断与完整性 / 部件保全）。
    "src/monitor_tool/core/auto_backup.py": (
        "tests/test_backup_retention.py",
        "tests/test_backup_truncated_source.py",
        "tests/test_write_parts_preserved.py",
    ),
    # 【§445】幻影列/规模护栏的阈值与便宜筛判据在规模预算套件。
    "src/monitor_tool/core/template_health.py": (
        "tests/test_scale_budget.py",
    ),
    # 【§446】序列号端点边界判据在天气日期对齐套件。
    "src/monitor_tool/core/date_conv.py": (
        "tests/test_weather_date_align.py",
    ),
    # 【§447】解压闸的等号侧判据在模块自动补全套件。
    "src/monitor_tool/core/zip_entries.py": (
        "tests/test_module_autofill.py",
    ),
    # 【§448】列换算边界判据在列插入套件（§128 · N2 已立）。
    "src/monitor_tool/core/column_ref.py": (
        "tests/test_column_insert.py",
    ),
    # 【§469】PDF 主链的判据分布在四个套件：UIA 假控件树在 uia_fallback，
    #   目标守卫/文件扫描在 pdf_target_guard，主线与失败路径各一处。
    "src/monitor_tool/wps/wps_pdf.py": (
        "tests/test_uia_fallback.py",
        "tests/test_pdf_target_guard.py",
        "tests/test_pdf_mainline_behavior.py",
        "tests/test_pdf_export_failure.py",
    ),
    # 【2026-12-31 A4v】wps_pdf 拆分后的判别面（同源四套）。
    "src/monitor_tool/wps/wps_pdf_uia.py": (
        "tests/test_pdf_export_failure.py",
        "tests/test_pdf_mainline_behavior.py",
        "tests/test_pdf_target_guard.py",
        "tests/test_uia_fallback.py",
    ),
    "src/monitor_tool/wps/wps_pdf_files.py": (
        "tests/test_pdf_export_failure.py",
        "tests/test_pdf_mainline_behavior.py",
        "tests/test_pdf_target_guard.py",
        "tests/test_uia_fallback.py",
    ),
    # 【§468】特征清单与 COM 封装的判据各回自己的套件。
    "src/monitor_tool/wps/wps_registry.py": (
        "tests/test_wps_registry.py",
    ),
    "src/monitor_tool/wps/wps_com.py": (
        "tests/test_safe_com_op_dismiss.py",
        "tests/test_wps_com_date_query.py",
        "tests/test_com_guard.py",
    ),
    # 【§467】窗口/看门狗判据分两个专属套件（行为 + 边界路径）。
    "src/monitor_tool/wps/wps_window.py": (
        "tests/test_wps_window_behavior.py",
        "tests/test_wps_window_edge_paths.py",
    ),
    # 【2026-12-31 A4u】wps_window_ui 判别面与 wps_window 同源（两套）。
    "src/monitor_tool/wps/wps_window_ui.py": (
        "tests/test_wps_window_behavior.py",
        "tests/test_wps_window_edge_paths.py",
    ),
    "src/monitor_tool/wps/wps_deadline.py": (
        "tests/test_wps_window_behavior.py",
        "tests/test_run_core_resilience.py",
    ),
    # 【§466】`core/` 之外的两个 wps 模块：判据就在它们各自的套件里
    #   （job_tree 还要算上"超时清场"接线在 com_guard 套件里的那部分）。
    "src/monitor_tool/wps/com_guard.py": (
        "tests/test_com_guard.py",
    ),
    # 【2026-12-31 A4m】com_state 判别面 = com_guard 行为套件。
    "src/monitor_tool/wps/com_state.py": (
        "tests/test_com_guard.py",
    ),
    "src/monitor_tool/wps/job_tree.py": (
        "tests/test_job_tree.py",
        "tests/test_com_guard.py",
    ),
    # 【§449】错误文案 / T1 状态各 1 条判据并入对应专用套件。
    "src/monitor_tool/core/errors.py": (
        "tests/test_app_helpers_user_text.py",
    ),
    "src/monitor_tool/core/run_result.py": (
        "tests/test_readback_summary.py",
    ),
    # 【§450】接管写回的纯函数判据在天气同步套件；UI 偏好在 GUI 逻辑套件。
    "src/monitor_tool/core/weather_takeover.py": (
        "tests/test_weather_sync.py",
    ),
    "src/monitor_tool/core/ui_prefs.py": (
        "tests/test_gui_logic.py",
    ),
    "src/monitor_tool/core/macro_columns.py": (
        "tests/test_run_core_pure.py",
    ),
    "src/monitor_tool/core/common.py": (
        "tests/test_backup_restore_safety.py",
    ),
    "src/monitor_tool/core/jsa_parts.py": (
        "tests/test_macro_rel_guard.py",
    ),
    "src/monitor_tool/core/template_steps_prefill_rows.py": (
        "tests/test_template_patch_steps.py",
    ),
    # 【§455】步骤 25 的专测（9 条 step25 用例 + 本轮补的 2 条）。
    "src/monitor_tool/core/template_steps_vectorize.py": (
        "tests/test_template_patch_steps.py",
    ),
    # 【§456】COM 适配层的判据在图表行在线套件（形状展平与调用点一致性同文件）。
    "src/monitor_tool/core/com_support.py": (
        "tests/test_chart_rows_online.py",
    ),
    # 【§459】天气格式的判据在天气同步套件（与回写/对齐同文件）。
    "src/monitor_tool/core/weather_format.py": (
        "tests/test_weather_sync.py",
    ),
    # 【§460】检测链的判据分两处：真模板主路径在 macro 套件，旧世代样本在 steps 套件。
    "src/monitor_tool/core/template_steps_detect.py": (
        "tests/test_template_macro.py",
        "tests/test_template_patch_steps.py",
    ),
    "src/monitor_tool/core/template_steps_extras.py": (
        "tests/test_template_macro.py",
        "tests/test_template_patch_steps.py",
    ),
    "src/monitor_tool/core/template_steps_writeback.py": (
        "tests/test_template_macro.py",
        "tests/test_template_patch_steps.py",
    ),
    "web/backend/app/netguard.py": (
        "web/backend/tests/test_netguard.py",
    ),
    "web/backend/app/pathguard.py": (
        "web/backend/tests/test_path_policy.py",
        "web/backend/tests/test_property_invariants.py",
    ),
    # 【§210 · W3-5②】日期链对齐：对齐本体 + 宏后收尾段（apply_after_macro）的判据都在这两个文件里
    "src/monitor_tool/core/weather_align.py": (
        "tests/test_weather_date_align.py",
        "tests/test_weather_sync.py",
    ),
    # 【§212】抽样内核的判别力口径：求值 / 写入计划 / fail-safe / 接线 四个面 +
    #   §212 新增的第 5 组边界判据就在 `test_sampling.py` 里。
    # 【2026-12-31 A4r】sampling 三块拆分后的判别面（同源五套）。
    "src/monitor_tool/core/sampling_parser.py": (
        "tests/test_sampling.py",
        "tests/test_sampling_apply.py",
        "tests/test_sampling_plan.py",
        "tests/test_sampling_fail_safe.py",
        "tests/test_sampling_wiring.py",
    ),
    "src/monitor_tool/core/sampling_eval.py": (
        "tests/test_sampling.py",
        "tests/test_sampling_apply.py",
        "tests/test_sampling_plan.py",
        "tests/test_sampling_fail_safe.py",
        "tests/test_sampling_wiring.py",
    ),
    "src/monitor_tool/core/sampling_shape.py": (
        "tests/test_sampling.py",
        "tests/test_sampling_apply.py",
        "tests/test_sampling_plan.py",
        "tests/test_sampling_fail_safe.py",
        "tests/test_sampling_wiring.py",
    ),
    # 【§393】日期清单的判据口径：解析/校验/去重/排序/取下一个 全在这一个文件里
    #   （§393 新增的区间边界三条 + 进位标志一条也在其中）。
    "src/monitor_tool/core/date_plan.py": (
        "tests/test_date_plan.py",
    ),
    # 【§395】逐轮编排的判别力口径：fake 主链路 + 韧性（先成后败/超时）+ PDF 命名 + 快照恢复。
    #   §395 新增的 7 条判据都落在 `test_run_core_fake.py`（套件数不变，用例数 74 ⇒ 81）。
    "src/monitor_tool/core/run_rounds.py": (
        "tests/test_run_core_fake.py",
        "tests/test_run_core_resilience.py",
        "tests/test_run_core_pdf_name.py",
        "tests/test_run_snapshot.py",
        # 【2026-12-11 · F1-5′】备份失败告警与去重的行为判据。
        "tests/test_backup_failure_visibility.py",
    ),
    # 【2026-12-31 A4o】run_rounds_pure 判别面与 run_rounds 同源（逐轮 fake/resilience/pdf-name/snapshot/备份告警）。
    "src/monitor_tool/core/run_rounds_pure.py": (
        "tests/test_run_core_fake.py",
        "tests/test_run_core_resilience.py",
        "tests/test_run_core_pdf_name.py",
        "tests/test_run_snapshot.py",
        "tests/test_backup_failure_visibility.py",
    ),
    # 【§396】参数值域校验的判别力口径：域校验专套（§389 补的 32 条）+ 跨端一致性 +
    #   配置随机参数 + 主链纯函数。§396 新增的 4 条分落在前两个文件里。
    "src/monitor_tool/core/config_validate.py": (
        "web/backend/tests/test_random_param_domain.py",
        "web/backend/tests/test_config_validate_cross.py",
        "web/backend/tests/test_tplconfig_random_params.py",
        "tests/test_run_core_pure.py",
    ),
    # 【§397】抽样计划的判别力口径：计划 / 应用 / fail-safe / 接线 四个套件。
    #   §397 新增的 9 条都在 `test_sampling_plan.py`（该文件同时是 `sampling` 模块的判别面
    #   ⇒ 改它必须**同时重跑 two 个模块**的基线，否则守卫按 sha256 判"基线陈旧"）。
    "src/monitor_tool/core/sampling_plan.py": (
        "tests/test_sampling_plan.py",
        "tests/test_sampling_apply.py",
        "tests/test_sampling_fail_safe.py",
        "tests/test_sampling_wiring.py",
    ),
    # 【§398】插列平移的判别力口径：插列本身 + 预填（两处都会碰护栏与平移）。
    "src/monitor_tool/core/column_insert.py": (
        "tests/test_column_insert.py",
        "tests/test_column_prefill.py",
    ),
    # 【§399】天气判据的判别力口径：回写本体 / 日期对齐 / 图表行在线取数（三个专套件）。
    #   ⚠ 刻意**不含** `test_run_core_fake.py`：它单文件 ~66s，拉进来会让每个变异体都付这笔钱，
    #   而它覆盖的天气路径已在 §395 的 `run_rounds` 试点里跑过。
    "src/monitor_tool/core/weather_sync.py": (
        "tests/test_weather_sync.py",
        "tests/test_weather_date_align.py",
        "tests/test_chart_rows_online.py",
    ),
    # 【2026-12-31 A4h】weather_verdict 的判别面与 weather_sync 同源（结论判定被三套专件覆盖）。
    "src/monitor_tool/core/weather_verdict.py": (
        "tests/test_weather_sync.py",
        "tests/test_weather_date_align.py",
        "tests/test_chart_rows_online.py",
    ),
    # 【§400】单趟链的判别面 = fake 主链路（单趟端到端驱动就在那里）。
    #   ⚠ 该文件同时是 `run_rounds` 的判别面 ⇒ 改它必须**两个模块一起重跑**（§397 记下的耦合）。
    "src/monitor_tool/core/run_single.py": (
        "tests/test_run_core_fake.py",
    ),
    # 【2026-12-31 A4l】run_single_common 判别面 = 单趟链 fake 驱动套件。
    "src/monitor_tool/core/run_single_common.py": (
        "tests/test_run_core_fake.py",
    ),
    # 【§401】开关同步的判别面 = 「开关写入不覆盖」+「COM 末行对齐」+「宏调用接线点」三套。
    #   ⚠ 前两个文件只服务本模块；`test_com_guard.py` 同时是 `com_guard` 的判别面，
    #   但 com_guard **尚未**进算子级目录（它自带 --selftest），故本轮无连带重跑。
    "src/monitor_tool/core/sheet_sync.py": (
        "tests/test_write_switches_no_overwrite.py",
        "tests/test_comsheet_maxrow_alignment.py",
        "tests/test_com_guard.py",
    ),
    # 【§402】平移链的判别面 = 预平移本体（含宏闸门/配对/两段式/校正/回滚）+ T1 端到端驱动。
    #   ⚠ `test_run_core_fake.py` 同时是 run_single / run_rounds / weather_sync 的判别面，
    #   但本轮改的是 `test_prefill_shift.py`（只服务本模块）⇒ 无需连带重跑。
    "src/monitor_tool/core/run_shift.py": (
        "tests/test_prefill_shift.py",
        "tests/test_run_core_fake.py",
    ),
    # 【2026-12-31 A4i】run_shift_plan 判别面与 run_shift 同源（预平移本体 + T1 端到端）。
    "src/monitor_tool/core/run_shift_plan.py": (
        "tests/test_prefill_shift.py",
        "tests/test_run_core_fake.py",
    ),
    # 【§403】体检/补全的判别面 = 主套件（建表/追加/改名/外链/部件不丢）+ 日报表发现 + 城市默认值。
    "src/monitor_tool/core/module_autofill.py": (
        "tests/test_module_autofill.py",
        "tests/test_daily_discovery.py",
        "tests/test_weather_city_nanjing.py",
    ),
    "src/monitor_tool/core/autofill_xml.py": (
        "tests/test_module_autofill.py",
        "tests/test_daily_discovery.py",
        "tests/test_weather_city_nanjing.py",
    ),
    "src/monitor_tool/core/weather_sheet_probe.py": (
        "tests/test_module_autofill.py",
        "tests/test_daily_discovery.py",
        "tests/test_weather_city_nanjing.py",
    ),
    # 【§404】重跑链的判别面 = 单元（快照/计划/恢复/文案）+ 后端 API 契约（两处各有一半语义）。
    "src/monitor_tool/core/rerun_period.py": (
        "tests/test_rerun_period.py",
        "web/backend/tests/test_rerun_api.py",
    ),
    # 【§405】注入链的判别面 = 写回后端 / 边界路径 / 参数完整性 / 写路径护栏四套。
    #   ⚠ 本模块 205 个变异体是本仓最大一批，跑一轮 ~3 分钟（不打 COM）。
    "src/monitor_tool/core/random_inject.py": (
        "tests/test_random_inject_write_backend.py",
        "tests/test_random_inject_edge_paths.py",
        "tests/test_param_integrity.py",
        "tests/test_write_path_guards.py",
    ),
    # 【2026-12-31 A4t】random_inject_detect / random_inject_plan 判别面与 random_inject 同源（四套）。
    "src/monitor_tool/core/random_inject_detect.py": (
        "tests/test_random_inject_write_backend.py",
        "tests/test_random_inject_edge_paths.py",
        "tests/test_param_integrity.py",
        "tests/test_write_path_guards.py",
    ),
    "src/monitor_tool/core/random_inject_plan.py": (
        "tests/test_random_inject_write_backend.py",
        "tests/test_random_inject_edge_paths.py",
        "tests/test_param_integrity.py",
        "tests/test_write_path_guards.py",
    ),
    "src/monitor_tool/core/random_param_domain.py": (
        "tests/test_random_inject_write_backend.py",
        "tests/test_random_inject_edge_paths.py",
        "tests/test_param_integrity.py",
        "tests/test_write_path_guards.py",
    ),
    # 【§406】十步判定的判别面 = 纯文本工具三态 + 各步 patched/already/锚点缺失。
    "src/monitor_tool/core/template_steps_prefill.py": (
        "tests/test_template_patch_steps.py",
        "tests/test_template_steps_split.py",
    ),
    # 【§407】编排层的判别面 = 韧性套件（开簿/保存闸门/看门狗收尾）+ 端到端 fake 驱动。
    #   ⚠ `test_run_core_fake.py` 同时是 run_single / run_rounds / weather_sync 的判别面；
    #   `test_run_core_resilience.py` 同时是 run_rounds 的判别面 ⇒ 本轮改它**连带重跑了 run_rounds**
    #   （40/43 与上次逐位相同，只有 sha 变）。
    "src/monitor_tool/core/run_session.py": (
        "tests/test_run_core_resilience.py",
        "tests/test_run_core_fake.py",
        # 【2026-12-11 · F1-5′】收尾保存的备份失败告警判据。
        "tests/test_backup_failure_visibility.py",
    ),
    # 【2026-12-31 A4w】run_session 拆分后的判别面（同源三套）。
    "src/monitor_tool/core/run_session_diag.py": (
        "tests/test_run_core_resilience.py",
        "tests/test_run_core_fake.py",
        "tests/test_backup_failure_visibility.py",
    ),
    "src/monitor_tool/core/run_session_finish.py": (
        "tests/test_run_core_resilience.py",
        "tests/test_run_core_fake.py",
        "tests/test_backup_failure_visibility.py",
    ),
    # 【§408】落盘层的判别面 = 宏完整性/修复主套件 + donor 信任 + donor 选择 +
    #   宏关系双形态 + 宏入口解析 + 受影响选择 + 依赖方向七套。
    "src/monitor_tool/core/template_patch.py": (
        "tests/test_template_macro.py",
        "tests/test_donor_integrity.py",
        "tests/test_macro_rel_guard.py",
        "tests/test_repair_donor_selection.py",
        "tests/test_resolve_macro_entry.py",
        "tests/test_affected_selection.py",
        "tests/test_dep_direction.py",
        "tests/test_wp07_template_donor.py",
    ),     # 【2026-12-31 A4q】template_patch_ops 判别面与 template_patch 同源（八套）。
    "src/monitor_tool/core/template_patch_ops.py": (
        "tests/test_template_macro.py",
        "tests/test_donor_integrity.py",
        "tests/test_macro_rel_guard.py",
        "tests/test_repair_donor_selection.py",
        "tests/test_resolve_macro_entry.py",
        "tests/test_affected_selection.py",
        "tests/test_dep_direction.py",
        "tests/test_wp07_template_donor.py",
    ),
   # 【§409】识别层判别面 = 6 套（宏丢失/只读等价/回读/静默异常 + 两套已存在的
    #   宏套件）。⚠ 后两套只在此**引用**、文件未改 ⇒ 不牵连 template_patch 基线。
    "src/monitor_tool/core/template_recog.py": (
        "tests/test_macro_lost.py",
        "tests/test_recognition_readonly_equivalence.py",
        "tests/test_readback_summary.py",
        "tests/test_silent_except_logging.py",
        "tests/test_template_macro.py",
        "tests/test_resolve_macro_entry.py",
    ),     # 【2026-12-31 A4n】template_macro_checks 判别面与 template_recog 同源（宏丢失/标记/解析六套）。
    "src/monitor_tool/core/template_macro_checks.py": (
        "tests/test_macro_lost.py",
        "tests/test_recognition_readonly_equivalence.py",
        "tests/test_readback_summary.py",
        "tests/test_silent_except_logging.py",
        "tests/test_template_macro.py",
        "tests/test_resolve_macro_entry.py",
    ),
   # 【§410】主入口判别面 = fake 端到端 + 纯函数 + PDF 名 + 开簿定位 + 僵尸诊断 +
    #   启动失败提示（web/backend 套件在变异试点的 pytest 根下收集失败，未纳入）。
    "src/monitor_tool/core/run_core.py": (
        "tests/test_run_core_fake.py",
        "tests/test_run_core_pure.py",
        "tests/test_run_core_pdf_name.py",
        "tests/test_find_open_workbook.py",
        "tests/test_zombie_diagnose.py",
        "tests/test_start_failure_hint.py",
        # 【A-37 · WP-07（2026-12-28）】新套件：_run_single/_prepare_execution 行覆盖前置 +
        # run_core 存活变异体击杀（独立文件，不改 test_run_core_fake.py ⇒ 不连锁作废别的基线）。
        "tests/test_wp07_coverage.py",
    ),
    # 【2026-12-31 A4x】run_core 拆分后的判别面（同源七套）。
    "src/monitor_tool/core/run_core_env.py": (
        "tests/test_run_core_fake.py",
        "tests/test_run_core_pure.py",
        "tests/test_run_core_pdf_name.py",
        "tests/test_find_open_workbook.py",
        "tests/test_zombie_diagnose.py",
        "tests/test_start_failure_hint.py",
        "tests/test_wp07_coverage.py",
    ),
    "src/monitor_tool/core/run_core_context.py": (
        "tests/test_run_core_fake.py",
        "tests/test_run_core_pure.py",
        "tests/test_run_core_pdf_name.py",
        "tests/test_find_open_workbook.py",
        "tests/test_zombie_diagnose.py",
        "tests/test_start_failure_hint.py",
        "tests/test_wp07_coverage.py",
    ),
    "src/monitor_tool/core/run_core_prep.py": (
        "tests/test_run_core_fake.py",
        "tests/test_run_core_pure.py",
        "tests/test_run_core_pdf_name.py",
        "tests/test_find_open_workbook.py",
        "tests/test_zombie_diagnose.py",
        "tests/test_start_failure_hint.py",
        "tests/test_wp07_coverage.py",
    ),
    "src/monitor_tool/core/template_bin.py": (
        "tests/test_template_macro.py",
        "tests/test_donor_integrity.py",
        "tests/test_macro_rel_guard.py",
        "tests/test_repair_donor_selection.py",
        "tests/test_resolve_macro_entry.py",
        "tests/test_wp07_template_donor.py",
    ),
    # 【§412】抽样落地的判别面 = 三套 A 层套件（写值/失效安全/接线）。
    #   ⚠ 三套同时是 sampling_plan 的判别面，但本轮只改 test_sampling_apply.py ⇒ 已连带重跑 sampling_plan。
    "src/monitor_tool/core/sampling_apply.py": (
        "tests/test_sampling_apply.py",
        "tests/test_sampling_fail_safe.py",
        "tests/test_sampling_wiring.py",
    ),
    # 【§413】备份链的判别面 = 六套（列举/摘要/恢复安全/轮转/时间轴文案/对话框分支）。
    #   ⚠ 本轮改的是 test_backup_describe.py —— 它不是任何既有模块的判别面 ⇒ 不牵连其它基线。
    # 【§414】计划生成器的判别面 = P1 链那一个套件（生成器 + 执行器同在一条链上；
    #   刻意**不新建套件** ⇒ 套件总数 134、文档里的指针与基线登记都不动）。
    "src/monitor_tool/core/formula_write_plan.py": (
        "tests/test_p1_formula_apply.py",
    ),
    # 【§415】表画像的判别面 = 结构检测那一套（45 ⇒ 50 例）。
    "src/monitor_tool/core/sheet_profile.py": (
        "tests/test_sheet_profile.py",
    ),
    # 【§416】图表源的判别面 = 在线路径那一套（17 ⇒ 20 例）。
    "src/monitor_tool/core/chart_rows.py": (
        "tests/test_chart_rows_online.py",
    ),
    # 【§417】点号扫描的判别面 = 新增的专属套件 + 结构画像套件（4 个纯函数在那里被覆盖）。
    "src/monitor_tool/core/point_scan.py": (
        "tests/test_point_scan.py",
        "tests/test_sheet_profile.py",
    ),
    # 【§418】天气收尾的判别面 = 两套天气套件（回写/激活 + 日期对齐）。
    #   ⚠ 本模块的判据写进 test_weather_sync.py ⇒ 该文件同时是 weather_align / weather_sync
    #     的判别面，两条基线按 sha256 作废后已重跑（0.9783 / 0.9474 逐位相同）。
    "src/monitor_tool/core/weather_post.py": (
        "tests/test_weather_sync.py",
        "tests/test_weather_date_align.py",
    ),
    # 【§419】参数归一的判别面 = 主链路纯函数那套（参数归一那一节 + 边界穷举）。
    #   ⚠ 该文件同时是 config_validate / run_core 的判别面 ⇒ 两条基线按 sha256 作废后重跑
    #     （0.9565 / 0.80 逐位相同）。
    "src/monitor_tool/core/run_params.py": (
        "tests/test_run_core_pure.py",
    ),
    # 【§420】抽样接线的判别面 = 接线专属套件（30 ⇒ 42 例）。
    #   ⚠ 该文件同时是 sampling / sampling_apply 的判别面 ⇒ 两条基线按 sha256 作废后
    #     重跑（0.9877 / 1.0 逐位相同）。
    "src/monitor_tool/core/sampling_wiring.py": (
        "tests/test_sampling_wiring.py",
    ),
    # 【§421】天气文本的判别面 = 码表/归一/风向那一套（10 例）。
    "src/monitor_tool/core/weather_text.py": (
        "tests/test_weather_text.py",
    ),
    # 【§422】合并探测的判别面 = 抽样落地那套（合并/常规两条路径的判据都在里面）。
    "src/monitor_tool/core/merge_probe.py": (
        "tests/test_sampling_apply.py",
    ),
    # 【§423】契约的判别面 = 契约专属套件（14 ⇒ 15 例）。
    "src/monitor_tool/core/template_contract.py": (
        "tests/test_template_contract.py",
    ),
    # 【§424】配置读写的判别面 = 保存链路 + 只读等价两条套件。
    "src/monitor_tool/core/config_io.py": (
        "tests/test_save_config_preserves_macro.py",
        "tests/test_recognition_readonly_equivalence.py",
    ),
    # 【§425】LET 参数的判别面 = 结构画像套件里的「LET 字面量读取」那一节。
    "src/monitor_tool/core/let_params.py": (
        "tests/test_sheet_profile.py",
    ),
    # 【§426】P1 执行器的判别面 = 计划生成器 + 执行器同一条 P1 套件。
    "src/monitor_tool/core/p1_formula_apply.py": (
        "tests/test_p1_formula_apply.py",
    ),
    # 【§427】运行记录的判别面 = 记录装配与落盘那套（10 ⇒ 11 例）。
    "src/monitor_tool/core/run_record.py": (
        "tests/test_run_record.py",
    ),
    "src/monitor_tool/core/backup.py": (
        "tests/test_backup_behavior.py",
        "tests/test_backup_describe.py",
        "tests/test_backup_restore_safety.py",
        "tests/test_backup_retention.py",
        "tests/test_backup_line_summary.py",
        "tests/test_backup_dialog_branches.py",
    ),
    # 【§496】形态检测器的判别面 = TM-01b 段（真模板 / 污染快照 / 合成边界）。
    #   ⚠ 这套测试同时是 `random_inject` 的判别面 ⇒ 在它里面加用例必须**连带重跑**
    #   `random_inject` 的基线（测试文件 sha 变了，守卫会逐条点名）。
    "src/monitor_tool/core/param_shape.py": (
        "tests/test_param_integrity.py",
    ),
    # 【§496】整簿扫描的判别面 = 预检接线套件（含「截断必须可见」那两条，只在这里取）。
    "src/monitor_tool/core/half_param_scan.py": (
        "tests/test_template_precheck.py",
    ),
    # 【§505】报警阈值读取的判别面 = 预检套件（经 template_precheck 的重导出链触达；
    #   与 half_param_scan 共用同一份文件 ⇒ 改它必须连带重跑两者）。
    "src/monitor_tool/core/alarm_check.py": (
        "tests/test_template_precheck.py",
    ),
    # 【2026-12-29 扩面】四个新增模块的专属目标测试（判据面只有这一份，改它必须重跑）。
    "web/backend/app/xlsx_limits.py": (
        "web/backend/tests/test_xlsx_limits.py",
    ),
    "web/backend/app/api/origin.py": (
        "web/backend/tests/test_origin_edges.py",
    ),
    "web/backend/app/http_tuning.py": (
        "web/backend/tests/test_http_tuning.py",
    ),
    "web/backend/app/matrix_preview.py": (
        "web/backend/tests/test_matrix_preview.py",
    ),
    "web/backend/app/env_guard.py": (
        "web/backend/tests/test_env_guard.py",
    ),
}

#: 分数下限（**只升不降**）。2026-10-30 实测 0.9744 / 0.9722 ⇒ 取 0.97；
#: 下调须在本处写明理由与证据（一次看得见的 diff）。
#: 【§189】netguard 7/7、pathguard 24/24 ⇒ 实测 **1.0000** ⇒ 下限取 0.98
#: （口径同前：分子分母都小，"再冒一个存活"就跌到 0.86 / 0.96 ⇒ 0.98 等价于
#:   「这两个入口模块一个存活变异体都不许留」）。
SCORE_FLOORS = {
    # 【§472】scheduler 33/33（1 条已知挂死已排除，分母同步）；tplconfig 48/51 = 0.9412
    #   ⇒ 下限 0.94：51×(1−0.94)=3.06 ⇒ 恰好容忍 3 条；再冒一条 47/51=0.9216 判红。
    "web/backend/app/scheduler.py": 1.0,
    # 2026-12-29 DEV-05：_truthy 去重（委托 core.config_validate）删掉 2 个已杀变异体（分母 51→49）；存活仍 3 条（均等价复核）⇒ 实测 46/49=0.9388，下限 0.94→0.93（26×? 49×(1-0.93)=3.43 ⇒ 仍精确容忍 3 条存活）。
    "web/backend/app/tplconfig.py": 0.95,  # A4e 拆分后 22/23=0.9565（1 条原等价复核）
    "web/backend/app/tpl_helpers.py": 0.92,  # A4e：24/26=0.9231（2 条原等价复核）；26×(1−0.92)=2.08 ⇒ 恰好容忍 2 条
    # 【§473】store 78/79 = 0.9873（余 1 条已写等价复核：裁剪等号侧实际 `del [:0]`）⇒ 下限 0.98；
    #   parser 67/71 = 0.9437（余 4 条均已写等价复核）⇒ 下限 0.94；updates 69/69 与
    #   updates_download 58/58 均零存活 ⇒ 下限 1.0。
    "web/backend/app/store.py": 1.0,
    "web/backend/app/store_seed.py": 1.0,
    "web/backend/app/store_bulk.py": 1.0,
    "web/backend/app/event_store.py": 0.95,   # 2026-12-30 A2：19/20=0.95（唯一存活为 MAX_EVENTS 恰好 600 的 `del [:0]` 等价体，已写复核）
    "web/backend/app/store_backup.py": 1.0,   # 2026-12-30 A2b：12/12 全杀
    "web/backend/app/parser.py": 0.94,
    "web/backend/app/updates.py": 1.0,
    "web/backend/app/updates_download.py": 1.0,    # 【§471b】instancelock 17/18 = 0.9444（1 条已写等价复核：`_pid_alive(None)` 恒 False）
    #   ⇒ 下限 0.94：18×(1−0.94)=1.08 ⇒ 恰好容忍 1 条；再冒一条 16/18=0.8889 判红。
    "web/backend/app/instancelock.py": 0.94,
    "web/backend/app/params.py": 1.0,
    "web/backend/app/tplops.py": 1.0,
    "web/backend/app/validator.py": 1.0,
    # 【§489 续记】engine 141/144 = 0.9792（余 3 条实测等价）⇒ 下限 **0.979**：
    #   144×(1−0.979)=3.02 ⇒ 恰好容忍 3 条；再冒一条 140/144=0.9722 < 0.979 判红。
    # TaskRuntime/A4 拆分后 63 计分体（62 杀 + 1 等价复核；另 2 条已知活锁排除），62/63=0.9841 ⇒ 下限 0.98。
    # 【2026-12-31 A4p】拆分后 engine 实测 40/40=1.0（下限保持 0.98）；engine_runtime 22/23=0.9565（1 条原等价复核）。
    "web/backend/app/engine.py": 0.98,
    "web/backend/app/engine_runtime.py": 0.95,
    "web/backend/app/engine_log.py": 1.0,
    "web/backend/app/engine_probe.py": 1.0,
    "web/backend/app/engine_com.py": 1.0,
    "web/backend/app/engine_sim.py": 1.0,
    "web/backend/app/engine_registry.py": 0.88,  # A4：8/9=0.8889（1 条边界等价复核）；9×(1−0.88)=1.08 ⇒ 恰好容忍 1 条
    "web/backend/app/config.py": 1.0,    # 【§471】后端 app 第一批 9 个模块全部 **1.0**（零存活）。
    "web/backend/app/status_labels.py": 1.0,
    "web/backend/app/engine_modes.py": 1.0,
    "web/backend/app/tpl_moved.py": 1.0,
    "web/backend/app/com_visibility.py": 1.0,
    "web/backend/app/undo.py": 1.0,
    "web/backend/app/weather_offline.py": 1.0,
    "web/backend/app/weather_fetch.py": 1.0,
    "web/backend/app/updates_staging.py": 1.0,
    "web/backend/app/audit.py": 1.0,    # 【§470】utils/：六个零容忍锁 1.0；两个带等价复核的按下限（恰好容忍现存存活数）。
    #   utils_log 41/42 = 0.9762 ⇒ 0.97（42×0.03=1.26 ⇒ 容忍 1 条；再冒一条 40/42=0.9524 判红）。
    #   utils_logging_bridge 7/8 = 0.875 ⇒ 0.87（8×0.13=1.04 ⇒ 容忍 1 条；6/8=0.75 判红）。
    "src/monitor_tool/utils/log.py": 0.97,
    "src/monitor_tool/utils/log_redirect.py": 1.0,
    "src/monitor_tool/utils/logging_bridge.py": 0.87,
    "src/monitor_tool/utils/paths.py": 1.0,
    "src/monitor_tool/utils/perf_probe.py": 1.0,
    "src/monitor_tool/utils/perf_switches.py": 1.0,
    "src/monitor_tool/utils/xmlguard.py": 1.0,
    "src/monitor_tool/utils/authenticode.py": 1.0,
    "src/monitor_tool/core/readback.py": 0.96,  # A4g 拆分后 59/61=0.9672（2 条原等价复核）；61×(1−0.96)=2.44 ⇒ 恰好容忍 2 条
    "src/monitor_tool/core/readback_models.py": 1.0,
    # 【§554 · QA-05】新登记 4 模块实测均 1.0000（零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/readback_advance.py": 1.0,
    "src/monitor_tool/core/readback_pre.py": 1.0,
    "src/monitor_tool/core/template_precheck.py": 1.0,
    "src/monitor_tool/core/weather_cache.py": 1.0,
    "src/monitor_tool/core/limit_judge.py": 0.94,  # A4b 拆分后 56/59=0.9492（3 条原有等价复核）；59×(1−0.94)=3.54 ⇒ 恰好容忍 3 条
    "src/monitor_tool/core/limit_parse.py": 1.0,
    # 【§431】dual_track 实测 49/52 = 0.9423（3 条已写等价复核正文）⇒ 下限取 0.94：
    #   52 × (1 − 0.94) = 3.12 ⇒ 反推可容忍存活数恰为 3；再冒第四条 ⇒ 48/52 = 0.9231 < 0.94 ⇒ 判红。
    "src/monitor_tool/core/dual_track.py": 0.94,
    # 【§432】point_effect 实测 **34/34 = 1.0000**（零存活）⇒ 下限锁 1.0：
    #   它的每个决策都是"改不改、改哪一格、留不留痕"，没有等价体的余地。
    "src/monitor_tool/core/point_effect.py": 1.0,
    # 【§434】point_params 实测 54/58 = 0.9310（4 条已写等价复核正文）⇒ 下限取 0.93：
    #   58 × (1 − 0.93) = 4.06 ⇒ 反推可容忍存活数恰为 4；再冒第五条 ⇒ 53/58 = 0.9138 < 0.93 ⇒ 判红。
    "src/monitor_tool/core/point_params.py": 0.93,
    # 【§435】limit_apply 实测 46/49 = 0.9388（3 条已写等价复核正文）⇒ 下限取 0.93：
    #   49 × (1 − 0.93) = 3.43 ⇒ 反推可容忍存活数恰为 3；再冒第四条 ⇒ 45/49 = 0.9184 < 0.93 ⇒ 判红。
    "src/monitor_tool/core/limit_apply.py": 0.93,
    # 【§436】block_header 实测 16/17 = 0.9412（1 条已写等价复核）⇒ 下限取 0.94：
    #   17 × (1 − 0.94) = 1.02 ⇒ 反推可容忍存活数恰为 1；再冒第二条 ⇒ 15/17 = 0.8824 < 0.94 ⇒ 判红。
    "src/monitor_tool/core/block_header.py": 0.94,
    # 【§437】column_prefill 实测 **16/16 = 1.0000**（零存活）⇒ 下限锁 1.0：
    #   每个决策都是"填不填、填哪列、前提够不够"，没有等价体余地。
    "src/monitor_tool/core/column_prefill.py": 1.0,
    # 【§438】template_fingerprint 实测 34/35 = 0.9714（1 条已写等价复核）⇒ 下限取 0.97：
    #   35 × (1 − 0.97) = 1.05 ⇒ 反推可容忍存活数恰为 1；再冒第二条 ⇒ 33/35 = 0.9429 < 0.97 ⇒ 判红。
    "src/monitor_tool/core/template_fingerprint.py": 0.97,
    # 【§439】run_result_summary 实测 **17/17 = 1.0000**（零存活）⇒ 下限锁 1.0：
    #   每个分支都是一句会被用户读到的结论，没有等价体余地。
    "src/monitor_tool/core/run_result_summary.py": 1.0,
    # 【§441】template_js_text 实测 27/34 = 0.7941（7 条已写等价复核）⇒ 下限取 0.79：
    #   34 × (1 − 0.79) = 7.14 ⇒ 反推可容忍存活数恰为 7；再冒第八条 ⇒ 26/34 = 0.7647 < 0.79 ⇒ 判红。
    "src/monitor_tool/core/template_js_text.py": 0.79,
    # 【§442】weather_upstream 实测 **32/32 = 1.0000**（零存活）⇒ 下限锁 1.0：
    #   URL/日期/端点/结论/缓存五组决策全部可离线判定，没有等价体余地。
    "src/monitor_tool/core/weather_upstream.py": 1.0,
    # 【§443】settings 实测 13/18 = 0.7222（5 条已写等价复核）⇒ 下限取 0.72：
    #   18 × (1 − 0.72) = 5.04 ⇒ 反推可容忍存活数恰为 5；再冒第六条 ⇒ 12/18 = 0.6667 < 0.72 ⇒ 判红。
    "src/monitor_tool/core/settings.py": 0.72,
    # 【§444】macro_patch 实测 70/79 = 0.8861（9 条已写等价复核）⇒ 下限取 0.88：
    #   79 × (1 − 0.88) = 9.48 ⇒ 反推可容忍存活数恰为 9；再冒第十条 ⇒ 69/79 = 0.8734 < 0.88 ⇒ 判红。
    # 【§462 · 扩目录 v2 后下调 0.88 ⇒ 0.87（一次看得见的 diff，理由与证据如下）】
    #   目录加了"方向翻转"（`<`→`>` 等）⇒ 本模块分母 79 ⇒ 82（+3），存活 9 ⇒ 10（+1）。
    #   新增的那 1 条是 `len(lost) > 8` 的**不可达边界**（以原包为基底写出 ⇒ `lost` 恒空，
    #   源码自带注释已登记"结构上恒真"），已写复核正文、不冒充等价。
    #   72/82 = 0.8780 ⇒ 82 × (1 − 0.87) = 10.66 ⇒ 反推可容忍存活数恰为 10（= 当前存活数）；
    #   再冒第十一条 ⇒ 71/82 = 0.8659 < 0.87 ⇒ 判红。**不是放宽判据能力，是分母变大。**
    # 【2026-12-31 A4k】拆分后 macro_patch 实测 51/56 = **0.9107**（5 条原等价/不可达复核留在原模块）：
    #   56 × (1 − 0.91) = 5.04 ⇒ 截断后容 5 个；再冒第六条 ⇒ 50/56 = 0.8929 < 0.91 ⇒ 判红。
    "src/monitor_tool/core/macro_patch.py": 0.91,
    # 【2026-12-31 A4k】template_discovery 实测 10/13 = **0.7692**（3 条原等价复核迁到新模块）：
    #   13 × (1 − 0.76) = 3.12 ⇒ 截断后容 3 个；再冒第四条 ⇒ 9/13 = 0.6923 < 0.76 ⇒ 判红。
    "src/monitor_tool/core/template_discovery.py": 0.76,
    # 【2026-12-11 · F1-2】auto_backup 实测 **20/20 = 1.0000**（零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/auto_backup.py": 1.0,
    # 【§445】template_health 实测 **18/18 = 1.0000**（零存活）⇒ 下限锁 1.0：
    #   双阈值/等号侧/便宜筛/昂贵 reader 调用与否全部可离线判定，无等价体余地。
    "src/monitor_tool/core/template_health.py": 1.0,
    # 【§446】date_conv 实测 **6/6 = 1.0000**（零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/date_conv.py": 1.0,
    # 【§447】zip_entries 实测 **5/5 = 1.0000**（零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/zip_entries.py": 1.0,
    # 【§448】column_ref 审计即 **2/2 = 1.0000** ⇒ 下限锁 1.0。
    "src/monitor_tool/core/column_ref.py": 1.0,
    # 【§469】wps_pdf 154/154（零存活）⇒ 下限锁 1.0。
    # 【2026-12-31 A4v】154→75+64+15，均零存活。
    "src/monitor_tool/wps/wps_pdf.py": 1.0,
    "src/monitor_tool/wps/wps_pdf_uia.py": 1.0,
    "src/monitor_tool/wps/wps_pdf_files.py": 1.0,
    # 【§468】wps_registry 26/26、wps_com 24/24（零存活）⇒ 下限均锁 1.0。
    "src/monitor_tool/wps/wps_registry.py": 1.0,
    "src/monitor_tool/wps/wps_com.py": 1.0,
    # 【§467】wps_window 实测 **85/90 = 0.9444**（5 条已写等价复核：
    #   一个正向按钮循环**结构上不可达**，四道前置过滤与下游 `_is_dialog` 的判据重叠）。
    #   下限取 0.94：90 × (1 − 0.94) = 5.4 ⇒ 恰好容忍这 5 条；再冒第六条 ⇒
    #   84/90 = 0.9333 < 0.94 ⇒ 判红。
    # 【2026-12-31 A4u】拆分后 wps_window 42/43=0.9767（1 条原等价复核）；wps_window_ui 41/45=0.9111（4 条原复核）。
    "src/monitor_tool/wps/wps_window.py": 0.97,
    "src/monitor_tool/wps/wps_window_ui.py": 0.91,
    "src/monitor_tool/wps/wps_deadline.py": 1.0,
    # 【§466】com_guard 35/35、job_tree 34/34（零存活）⇒ 下限均锁 1.0。
    "src/monitor_tool/wps/com_guard.py": 1.0,
    "src/monitor_tool/wps/com_state.py": 1.0,
    "src/monitor_tool/wps/job_tree.py": 1.0,
    # 【§449】errors 17/17、run_result 9/9（零存活）⇒ 下限均锁 1.0。
    "src/monitor_tool/core/errors.py": 1.0,
    "src/monitor_tool/core/run_result.py": 1.0,
    # 【§450】weather_takeover 18/18、ui_prefs 6/6（零存活）⇒ 下限均锁 1.0。
    "src/monitor_tool/core/weather_takeover.py": 1.0,
    "src/monitor_tool/core/ui_prefs.py": 1.0,
    # 【§452】macro_columns 4/4（零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/macro_columns.py": 1.0,
    # 【§453】common 3/3（零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/common.py": 1.0,
    # 【§454】jsa_parts / template_steps_prefill_rows 均 4/4（零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/jsa_parts.py": 1.0,
    "src/monitor_tool/core/template_steps_prefill_rows.py": 1.0,
    # 【§455】template_steps_vectorize 15/15（零存活）⇒ 下限锁 1.0：
    #   两个存活的 `or`/`and` 都已由"单锚点仍须补"与"留痕行不得复制"两条判据守住。
    "src/monitor_tool/core/template_steps_vectorize.py": 1.0,
    # 【§456】com_support 12/12（零存活）⇒ 下限锁 1.0：两个方向（有 COM / 无 COM）
    #   都写了断言，`not HAS_COM` 删与不删都必须被判红。
    "src/monitor_tool/core/com_support.py": 1.0,
    # 【§459】weather_format 实测 28/30 = 0.9333（2 条已写等价复核）⇒ 下限取 0.93：
    #   30 × (1 − 0.93) = 2.1 ⇒ 反推可容忍存活数恰为 2；再冒第三条 ⇒ 27/30 = 0.9 < 0.93 ⇒ 判红。
    "src/monitor_tool/core/weather_format.py": 0.93,
    # 【§460】template_steps_detect 28/28（零存活）⇒ 下限锁 1.0：
    #   两个方向都有判据（旧世代样本必须全 patched；缺锚点必须如实报 3/4 / skipped）。
    "src/monitor_tool/core/template_steps_detect.py": 1.0,
    # 【§461】extras 实测 15/16 = 0.9375（1 条已写等价复核：cut 的索引不可能为 0）⇒ 下限 0.93：
    #   16 × (1 − 0.93) = 1.12 ⇒ 反推可容忍存活数恰为 1；再冒一条 ⇒ 14/16 = 0.875 < 0.93 ⇒ 判红。
    "src/monitor_tool/core/template_steps_extras.py": 0.93,
    # 【§461】writeback 21/21（零存活）⇒ 下限 1.0。
    "src/monitor_tool/core/template_steps_writeback.py": 1.0,
    "web/backend/app/netguard.py": 0.98,
    "web/backend/app/pathguard.py": 0.98,
    # 【§210】weather_align 实测 44/45 = 0.9778 ⇒ 下限取 **0.97**：分母只有 45，
    #   "再多放走一个存活"就掉到 0.9556 ⇒ 0.97 等价于「这条链上的判据不许退化」，
    #   与 netguard / pathguard 那两格同一口径（小分母就按"一个都不许多丢"来定）。
    "src/monitor_tool/core/weather_align.py": 0.97,
    # 【§212】sampling 实测 161/163 = **0.9877** ⇒ 下限取 **0.9875**：
    #   163 × (1 − 0.9875) = 2.04 ⇒ 反推可容忍的存活数恰为 **2**（就是已写复核正文的那两条等价体）；
    #   再冒第三条存活 ⇒ 160/163 = 0.9816 < 0.9875 ⇒ 判红 ⇒ 与 netguard / pathguard / weather_align
    #   同一口径：**已认定等价的之外，一个都不许多留**。
    "src/monitor_tool/core/sampling_parser.py": 0.97,   # A4r：48/49 (1 条原等价复核)
    "src/monitor_tool/core/sampling_eval.py": 0.98,     # A4r：95/96 (1 条原等价复核)
    "src/monitor_tool/core/sampling_shape.py": 1.0,
    # 【§393】date_plan 实测 19/21 = **0.9048**（2 条已写等价复核正文）⇒ 下限取 **0.90**：
    #   21 × (1 − 0.90) = 2.1 ⇒ 反推可容忍存活数恰为 **2**；再冒第三条 ⇒ 18/21 = 0.8571 < 0.90 ⇒ 判红。
    #   与 sampling 同一口径：**已认定等价的之外，一个都不许多留**。
    "src/monitor_tool/core/date_plan.py": 0.90,
    # 【§395】run_rounds 实测 40/43 = **0.9302**（3 条已写等价复核正文）⇒ 下限取 **0.93**：
    #   43 × (1 − 0.93) = 3.01 ⇒ 反推可容忍存活数恰为 **3**；再冒第四条 ⇒ 39/43 = 0.9070 < 0.93 ⇒ 判红。
    # 【2026-12-31 A4o】拆分后 run_rounds 实测 38/40 = 0.95（2 条原等价复核留在原函数）⇒ 下限 0.95。
    "src/monitor_tool/core/run_rounds.py": 0.95,
    # run_rounds_pure 实测 16/17 = 0.9412（1 条原等价复核迁到新模块）⇒ 下限 0.94。
    "src/monitor_tool/core/run_rounds_pure.py": 0.94,
    # 【§396】config_validate 实测 44/46 = **0.9565**（2 条已写等价复核正文）⇒ 下限取 **0.95**：
    #   46 × (1 − 0.95) = 2.3 ⇒ 反推可容忍存活数恰为 **2**；再冒第三条 ⇒ 43/46 = 0.9348 < 0.95 ⇒ 判红。
    "src/monitor_tool/core/config_validate.py": 0.95,
    # 【§397】sampling_plan 实测 49/50 = **0.98**（1 条已写等价复核正文）⇒ 下限取 **0.97**：
    #   50 × (1 − 0.97) = 1.5 ⇒ 反推可容忍存活数恰为 **1**；再冒第二条 ⇒ 48/50 = 0.96 < 0.97 ⇒ 判红。
    "src/monitor_tool/core/sampling_plan.py": 0.97,
    # 【§398】column_insert 实测 **9/9 = 1.0000**（零存活）⇒ 下限锁 **1.0**：
    #   这是本仓第一条"一个存活都不许有"的模块 —— 它的每个决策都是"插/不插、平移/不平移"，
    #   没有等价体的余地；将来若冒出存活体，只许补判据，不许下调下限。
    "src/monitor_tool/core/column_insert.py": 1.0,
    # 【2026-12-31 A4h】拆分后 weather_sync 实测 40/43 = **0.9302**（3 条原等价复核已迁到新行号）：
    #   43 × (1 − 0.93) = 3.01 ⇒ 截断后容 3 个；再冒第四条 ⇒ 39/43 = 0.9069 < 0.93 ⇒ 判红。
    "src/monitor_tool/core/weather_sync.py": 0.93,
    "src/monitor_tool/core/weather_verdict.py": 1.0,
    # 【§400】run_single 实测 **25/25 = 1.0000**（零存活）⇒ 下限锁 **1.0**：
    #   它的每个决策都直接决定"写不写、算不算、报不报"，没有等价体的余地。
    "src/monitor_tool/core/run_single.py": 1.0,
    "src/monitor_tool/core/run_single_common.py": 1.0,
    # 【§401】实测 28/31 = 0.9032（3 个存活：cmp-001 与 bool-005 是等价体、
    #   cmp-011 是"有差异但无权威口径"的登记待决项）⇒ 下限 0.90 只容这 3 个。
    "src/monitor_tool/core/sheet_sync.py": 0.90,
    # 【2026-12-31 A4i】拆分后 run_shift 实测 27/29 = **0.9310**（2 条闸门不可达复核留在原函数）：
    #   29 × (1 − 0.93) = 2.03 ⇒ 截断后容 2 个；再冒第三条 ⇒ 26/29 = 0.8966 < 0.93 ⇒ 判红。
    "src/monitor_tool/core/run_shift.py": 0.93,
    # 【2026-12-31 A4i】run_shift_plan 实测 53/59 = **0.8983**（6 条原等价/不可达复核迁到新模块）：
    #   59 × (1 − 0.89) = 6.49 ⇒ 截断后容 6 个；再冒第七条 ⇒ 52/59 = 0.8814 < 0.89 ⇒ 判红。
    "src/monitor_tool/core/run_shift_plan.py": 0.89,
    # 【§403】实测 92/93 = 0.9892（1 个等价：外链部件名过滤的 or 版被 rels 缺失挡掉）。
    "src/monitor_tool/core/module_autofill.py": 1.0,   # A4f 拆分后 42/42 全杀
    "src/monitor_tool/core/autofill_xml.py": 0.94,  # A4f：18/19=0.9474（1 条原等价复核）；19×(1−0.94)=1.14 ⇒ 恰好容忍 1 条
    "src/monitor_tool/core/weather_sheet_probe.py": 1.0,
    # 【§404】实测 52/53 = 0.9811（1 个等价：`len(names) <= keep`→`<` 时切片恒空）。
    "src/monitor_tool/core/rerun_period.py": 0.98,
    # 【§405】实测 194/205 = 0.9463（8 等价 + 1 不可判据化 + 2 待决，均带探针证据）。
    #   下限 0.94 只容这 11 个 —— 本模块布尔类占 84/205，等价体比例天然高。
    # 【§463 v2 目录 + 一条恒真用例的修正】分母 205 ⇒ 222（方向翻转 +17），
    #   存活 11 ⇒ 11（`remaining <= 0` 那条原来记的"待决"其实**可判**：用例对着一个
    #   从未被 Dispatch 的 app 断言 ⇒ 恒真；改成 preset 通道后 `LtE->GtE` 立即被杀）。
    #   211/222 = 0.9505 ⇒ 下限 0.94 抬到 **0.95**：222 × (1 − 0.95) = 11.1 ⇒ 恰好容忍 11；
    #   12 条存活 ⇒ 210/222 = 0.9459 < 0.95 ⇒ 判红（**这条就是"用例退回恒真"的判据**）。
    # 【2026-12-31 A4t】拆分后 random_inject 17/17=1.0；detect 74/75=0.9867（1 条复核）；plan 44/46=0.9565（2 条复核）。
    "src/monitor_tool/core/random_inject.py": 1.0,
    "src/monitor_tool/core/random_inject_detect.py": 0.98,
    "src/monitor_tool/core/random_inject_plan.py": 0.95,
    "src/monitor_tool/core/random_param_domain.py": 0.90,  # A4c：76/84=0.9048（8 条原有等价复核）；84×(1−0.90)=8.4 ⇒ 恰好容忍 8 条
    # 【§406】实测 **42/42 = 1.0000**（零存活）⇒ 下限锁 1.0：每一步都是"注入/不注入"二选一，
    #   没有等价体的余地。将来若冒出存活体，**只许补判据、不许下调**。
    "src/monitor_tool/core/template_steps_prefill.py": 1.0,
    # 【§407】实测 70/73 = 0.9589（3 条复核：1 条等价-靠默认值、1 条不可达-靠文件系统精度、
    #   1 条等价-靠现表无单边界）⇒ 下限 0.95 只容这 3 个。
    # 【2026-12-31 A4w】拆分后 run_session 33/34=0.9706、diag 22/23=0.9565、finish 24/25=0.96（各 1 原复核）。
    "src/monitor_tool/core/run_session.py": 0.96,
    "src/monitor_tool/core/run_session_diag.py": 0.95,
    "src/monitor_tool/core/run_session_finish.py": 0.95,
    # 【§408】实测 84/85 = 0.9882（1 条工具侧不可判据化：not-016 的默认 donor 路径靠
    #   __file__ 推算，变异副本下路径不存在 ⇒ 生产真缺口被工具遮蔽）⇒ 下限 0.98。
    "src/monitor_tool/core/template_patch.py": 0.98,
    "src/monitor_tool/core/template_patch_ops.py": 1.0,
    "src/monitor_tool/core/template_bin.py": 1.0,
    # 【§409】实测 **72/72 = 1.0**（第六个零容忍模块）⇒ 下限锁 1.0。
    "src/monitor_tool/core/template_recog.py": 1.0,
    "src/monitor_tool/core/template_macro_checks.py": 1.0,
    # 【§410】实测 52/65 = 0.80；【§429】修好"种子静默归 0"后装配处少了 2 个 `or` 算子
    #   ⇒ **52/63 = 0.8254**（11 条复核：10 条沿用 + 1 条新等价体 bool-026）⇒ 下限仍 0.80。
    # 【A-37 · WP-07（2026-12-28）】超长函数拆分 + 新增前置判据（test_wp07_coverage.py）后
    #   重跑实测 **70/73 = 0.9589**（3 条存活：2 条待决测试缺口 + 1 条路径风险，均带复核正文）
    #   ⇒ 按拍板目标（≥0.90）与「只升不降」把下限从 0.80 抬到 **0.95**：
    #   73 × (1 − 0.95) = 3.65 ⇒ 恰容忍 3 个存活；再冒第 4 个 ⇒ 69/73 = 0.9452 < 0.95 判红。
    # 【2026-12-31 A4x】73→18+10+11+34；run_core 16/18=0.8889（2 条原复核）、prep 33/34、env/context 1.0。
    "src/monitor_tool/core/run_core.py": 0.88,
    "src/monitor_tool/core/run_core_env.py": 1.0,
    "src/monitor_tool/core/run_core_context.py": 1.0,
    "src/monitor_tool/core/run_core_prep.py": 0.96,
    # 【§412】实测 **40/40 = 1.0**（第七个零容忍模块）⇒ 下限锁 1.0。
    "src/monitor_tool/core/sampling_apply.py": 1.0,
    # 【§413】实测 **26/26 = 1.0**（第八个零容忍模块）⇒ 下限锁 1.0。
    #   它的每个决策都是"恢复到这一份 / 不恢复"或"覆盖前有没有先保全"，没有等价体余地；
    #   将来若冒存活体，只许补判据，不许下调下限（同 column_insert / run_single 口径）。
    "src/monitor_tool/core/backup.py": 1.0,
    # 【§414】实测 **33/33 = 1.0**（第九个零容忍模块）⇒ 下限锁 1.0。
    #   它的每个决策都是"这一格写不写、写成什么"，没有等价体余地。
    "src/monitor_tool/core/formula_write_plan.py": 1.0,
    # 【§415】实测 33/34 = 0.9706（1 条等价：`_append_col` 的 `first_date_col > 1`）⇒ 下限 0.97：
    #   34 × (1 − 0.97) = 1.02 ⇒ 反推可容忍存活数恰为 1；再冒第二条 ⇒ 32/34 = 0.9412 < 0.97。
    "src/monitor_tool/core/sheet_profile.py": 0.97,
    # 【§416】实测 27/30 = 0.90（3 条不可达：ctx.template_path 恒为 str ‖
    #   COM UsedRange 的 Column / Rows.Count ≥ 1 两条外部契约）⇒ 下限锁 0.90：
    #   30 × (1 − 0.90) = 3 ⇒ 反推可容忍存活数恰为 3；再冒第四条 ⇒ 判红。
    "src/monitor_tool/core/chart_rows.py": 0.90,
    # 【§417】实测 37/41 = 0.9024（1 等价 + 3 不可达，均带不变量名）⇒ 下限锁 0.90：
    #   41 × (1 − 0.90) = 4.1 ⇒ 反推可容忍存活数恰为 4；再冒第五条 ⇒ 判红。
    "src/monitor_tool/core/point_scan.py": 0.90,
    # 【§418】实测 **24/24 = 1.0**（第十个零容忍模块）⇒ 下限锁 1.0。
    #   它的每个决策都是"取数跳过还是回落 / 写不写上一期旧值 / 消息给不给用户"。
    "src/monitor_tool/core/weather_post.py": 1.0,
    # 【§419】实测 **28/28 = 1.0**（第十一个零容忍模块）⇒ 下限锁 1.0。
    #   每个决策都是"这个值收不收、收成什么"，没有等价体余地。
    "src/monitor_tool/core/run_params.py": 1.0,
    # 【§420】实测 50/57 = 0.8772（2 等价 + 4 不可达 + 1 等价）⇒ 下限 0.87：
    #   57 × (1 − 0.87) = 7.41 ⇒ 反推可容忍存活数恰为 7；再冒第八条 ⇒ 判红。
    "src/monitor_tool/core/sampling_wiring.py": 0.87,
    # 【§421】实测 12/14 = 0.8571（2 条已证等价）⇒ 下限 0.85：
    #   14 × (1 − 0.85) = 2.1 ⇒ 反推可容忍存活数恰为 2；再冒第三条 ⇒ 判红。
    "src/monitor_tool/core/weather_text.py": 0.85,
    # 【§422】实测 **4/4 = 1.0**（第十二个零容忍）⇒ 下限锁 1.0。
    #   它的每个决策都是"整块合并 / 无合并 / 混合回退"，没有等价体余地。
    "src/monitor_tool/core/merge_probe.py": 1.0,
    # 【§423】实测 8/10 = 0.80（2 条不可达：COM UsedRange 契约 ≥ 1）⇒ 下限 0.80。
    "src/monitor_tool/core/template_contract.py": 0.80,
    # 【§424】实测 13/18 = 0.7222（3 等价 + 1 不可达 + 1 等价）⇒ 下限 0.72：
    #   18 × (1 − 0.72) = 5.04 ⇒ 反推可容忍存活数恰为 5；再冒第六条 ⇒ 判红。
    "src/monitor_tool/core/config_io.py": 0.72,
    # 【§425】实测 8/9 = 0.8889（唯一存活体登记待决）⇒ 下限 0.88：
    #   9 × (1 − 0.88) = 1.08 ⇒ 反推可容忍存活数恰为 1。
    "src/monitor_tool/core/let_params.py": 0.88,
    # 【§426】实测 12/13 = 0.9231（唯一存活是批量形态等价体）⇒ 下限 0.92。
    "src/monitor_tool/core/p1_formula_apply.py": 0.92,
    # 【§427】实测 **12/12 = 1.0**（第十三个零容忍）⇒ 下限锁 1.0。
    "src/monitor_tool/core/run_record.py": 1.0,
    # 【§496】实测 29/30 = 0.9667（唯一存活是 `step_slot` 的 `or`→`and`，1183 条语料实测等价）
    #   ⇒ 下限 0.96：30×(1−0.96)=1.2 ⇒ 恰好容忍 1 条；再冒一条 28/30=0.9333 判红。
    "src/monitor_tool/core/param_shape.py": 0.96,
    # 【§496】实测 **5/5 = 1.0** ⇒ 下限锁 1.0（截断边界的 `>` 与 `>=` 只能二选一，已钉死）。
    "src/monitor_tool/core/half_param_scan.py": 1.0,
    # 【§505】实测 **13/13 = 1.0**（第二十三个零容忍；两条等号侧边界补判据后零存活）⇒ 下限锁 1.0。
    "src/monitor_tool/core/alarm_check.py": 1.0,
    # 【2026-12-29 扩面】四模块新登记即实测 1.0000（补边界判据后零存活）⇒ 下限锁 1.0。
    "web/backend/app/xlsx_limits.py": 1.0,
    "web/backend/app/api/origin.py": 1.0,
    "web/backend/app/http_tuning.py": 1.0,
    "web/backend/app/matrix_preview.py": 1.0,
    "web/backend/app/env_guard.py": 1.0,
}

#: 变异体个数下限（防目录被悄悄变窄：少一类算子 ⇒ 分母变小、分数变好看）。
MIN_MUTANTS = {
    # 【§472】并入时实测：scheduler **33**（34 个枚举体里 1 条按 known-hang 排除）、tplconfig 51。
    # 【2026-12-25 目标轮】33→**32**：_persist_status 下沉到 Store.update_schedule（锁内原子合并），
    #   原 `cur = store.settings().get("schedule") or {}` 的 1 个决策点消失 ⇒ 重跑实测 32 个。
    "web/backend/app/scheduler.py": 32,
    # 【§489 收尾】engine 并入时实测 **144** 计分体（145 个枚举体里 1 条按 known-hang 排除：
    #   `L519 LtE->GtE` 会把 `events_since` 变成真实活锁）。个 below 只准升不准降：
    #   少收一类算子 ⇒ 分母变小、分数变好看。
    # 【2026-12-25 目标轮】源补允许根复检/非正环境值后实测 150（155 枚举 − 5 known-hang）；
    #   下限仍取 144（只升不降；新基线 147/150）。
    # 【2026-12-31 A4p】63→40+23（事件/SSE/心跳移到 engine_runtime）。
    "web/backend/app/engine.py": 40,
    "web/backend/app/engine_runtime.py": 23,
    "web/backend/app/engine_log.py": 9, # 2026-12-30 A1 新登记（9/9 = 1.0）
    "web/backend/app/engine_probe.py": 13,
    "web/backend/app/engine_com.py": 35,
    "web/backend/app/engine_sim.py": 12, # 2026-12-30 TaskRuntime 拆分：72+13+35+12 = 132 保持原总量
    "web/backend/app/engine_registry.py": 9, # A4：72→63+9 总量不变
    "web/backend/app/tplconfig.py": 23,   # A4e：49→23+26（纯 helper 移到 tpl_helpers）
    "web/backend/app/tpl_helpers.py": 26,
    # 【§473】并入时实测：store 79 / parser 71 / updates 69 / updates_download 58（合计 277）。
    # 【2026-12-31 A4s】47→32+10+5（demo/migrate/bulk 移到 store_seed/store_bulk）。
    "web/backend/app/store.py": 32,
    "web/backend/app/store_seed.py": 10,
    "web/backend/app/store_bulk.py": 5,
    "web/backend/app/event_store.py": 20,
    "web/backend/app/store_backup.py": 12,
    "web/backend/app/parser.py": 71,
    "web/backend/app/updates.py": 69,
    "web/backend/app/updates_download.py": 58,    # 【§471b】并入时实测：instancelock 18 / params 22 / tplops 22 / validator 28 / config 31。
    "web/backend/app/instancelock.py": 18,
    "web/backend/app/params.py": 22,
    "web/backend/app/tplops.py": 22,
    "web/backend/app/validator.py": 28,
    "web/backend/app/config.py": 31,    # 【§471】并入时实测：status_labels 1 / engine_modes 1 / tpl_moved 1 / com_visibility 2 /
    #   undo 2 / weather_offline 4 / weather_fetch 9 / updates_staging 9 / audit 10（合计 39）。
    "web/backend/app/status_labels.py": 1,
    "web/backend/app/engine_modes.py": 1,
    "web/backend/app/tpl_moved.py": 1,
    "web/backend/app/com_visibility.py": 2,
    "web/backend/app/undo.py": 2,
    "web/backend/app/weather_offline.py": 4,
    "web/backend/app/weather_fetch.py": 9,
    "web/backend/app/updates_staging.py": 9,
    "web/backend/app/audit.py": 10,    # 【§470】并入时实测：log 42 / log_redirect 7 / logging_bridge 8 / paths 7 /
    #   perf_probe 10 / perf_switches 3 / xmlguard 5 / authenticode 14（合计 96）。
    "src/monitor_tool/utils/log.py": 43,   # 2026-12-29 OPS-11：_prune_crash_dumps 新增 1 个 and 变异体（42→43）
    "src/monitor_tool/utils/log_redirect.py": 7,
    "src/monitor_tool/utils/logging_bridge.py": 8,
    "src/monitor_tool/utils/paths.py": 7,
    "src/monitor_tool/utils/perf_probe.py": 10,
    "src/monitor_tool/utils/perf_switches.py": 3,
    "src/monitor_tool/utils/xmlguard.py": 5,
    "src/monitor_tool/utils/authenticode.py": 14,
    "src/monitor_tool/core/readback.py": 61,   # A4g：82→61+21（表头/模型移到 readback_models）
    "src/monitor_tool/core/readback_models.py": 21,
    "src/monitor_tool/core/readback_advance.py": 11,
    "src/monitor_tool/core/readback_pre.py": 1,
    "src/monitor_tool/core/template_precheck.py": 19,
    "src/monitor_tool/core/weather_cache.py": 24,
    # 2026-11-08 §281：108 → 107。生成列识别把 `"RAND" in v and "LET" in v`
    #   收成只判 `LET`（开种子后公式里没有 RAND）⇒ 少了一个 `and` 算子，
    #   变异体自然少 1 个。这是**真实收窄的正当减少**，不是算子目录被悄悄变窄。
    "src/monitor_tool/core/limit_judge.py": 59,   # A4b：122→59+63（解析段移到 limit_parse）
    "src/monitor_tool/core/limit_parse.py": 63,
    # 【§431】并入时实测 52 个（比较 31 / 布尔 12 / 去 not 9；三类算子都在）。
    "src/monitor_tool/core/dual_track.py": 52,
    # 【§432】并入时实测 34 个（比较 18 / 布尔 10 / 去 not 6；三类算子都在）。
    "src/monitor_tool/core/point_effect.py": 34,
    # 【§434】并入时实测 58 个（比较 28 / 布尔 22 / 去 not 8；三类算子都在）。
    "src/monitor_tool/core/point_params.py": 58,
    # 【§435】并入时实测 49 个（比较 29 / 布尔 13 / 去 not 7；三类算子都在）。
    "src/monitor_tool/core/limit_apply.py": 49,
    # 【§436】并入时实测 17 个（比较 8 / 布尔 6 / 去 not 3；三类算子都在）。
    "src/monitor_tool/core/block_header.py": 17,
    # 【§437】并入时实测 16 个（比较 / 布尔 / 去 not 三类都在；规模小、语义集中）。
    "src/monitor_tool/core/column_prefill.py": 16,
    # 【§438】并入时实测 35 个（比较 19 / 布尔 9 / 去 not 7；三类算子都在）。
    "src/monitor_tool/core/template_fingerprint.py": 35,
    # 【§439】并入时实测 17 个（比较 10 / 布尔 6 / 去 not 1）。
    "src/monitor_tool/core/run_result_summary.py": 17,
    # 【§441】并入时实测 34 个（比较 29 / 布尔 3 / 去 not 2）。
    "src/monitor_tool/core/template_js_text.py": 34,
    # 【§442】并入时实测 32 个（比较 15 / 布尔 10 / 去 not 7）。
    "src/monitor_tool/core/weather_upstream.py": 32,
    # 【§443】并入时实测 18 个（比较 8 / 布尔 7 / 去 not 3）。
    "src/monitor_tool/core/settings.py": 18,
    # 【§444】并入时实测 79 个（比较 40 / 布尔 24 / 去 not 15）。
    # 【2026-12-11 · F1-2】79 → **69**：备份创建/轮转/预运行快照搬到 auto_backup，
    #   约 10 个算子随代码走（不是目录变窄）；auto_backup 单独登记，总数不减。
    # 【2026-12-31 A4k】69→56+13（自动发现移到 template_discovery）。
    "src/monitor_tool/core/macro_patch.py": 56,
    "src/monitor_tool/core/template_discovery.py": 13,
    # 【2026-12-11 · F1-2】并入时实测 **20** 个（比较 9 / 布尔 6 / 去 not 5）；
    #   首跑 0.55 后补 5 条行为判据（protect 只保选中份 / 容量等号侧 / 最老即恢复源
    #   放回并停 / 缺失路径无目录副作用）⇒ 20/20 零存活。
    "src/monitor_tool/core/auto_backup.py": 20,
    # 【§445】并入时实测 18 个（比较 8 / 布尔 7 / 去 not 3）。
    "src/monitor_tool/core/template_health.py": 18,
    # 【§446】并入时实测 6 个（比较 6）。
    "src/monitor_tool/core/date_conv.py": 6,
    # 【§447】并入时实测 5 个（比较 5）。
    "src/monitor_tool/core/zip_entries.py": 5,
    # 【§448】并入时实测 2 个（比较 2）。
    "src/monitor_tool/core/column_ref.py": 2,
    # 【§469】并入时实测 154 个（比较 75 / 布尔 55 / 去 not 24）。
    # 【2026-12-31 A4v】154→75+64+15（UIA 交互/文件校验收尾拆分）。
    "src/monitor_tool/wps/wps_pdf.py": 15,
    "src/monitor_tool/wps/wps_pdf_uia.py": 75,
    "src/monitor_tool/wps/wps_pdf_files.py": 64,
    # 【§468】并入时实测 wps_registry 26（比较 12 / 布尔 9 / 去 not 5）
    #   与 wps_com 24（比较 10 / 布尔 9 / 去 not 5）。
    "src/monitor_tool/wps/wps_registry.py": 26,
    "src/monitor_tool/wps/wps_com.py": 24,
    # 【§467】并入时实测 90 个（比较 45 / 布尔 30 / 去 not 15）。
    # 【2026-12-31 A4u】88→43+45（窗口交互实现移到 wps_window_ui）。
    "src/monitor_tool/wps/wps_window.py": 43,
    "src/monitor_tool/wps/wps_window_ui.py": 45,
    "src/monitor_tool/wps/wps_deadline.py": 2,
    # 【§466】并入时实测 com_guard 35（比较 19 / 布尔 6 / 去 not 4…）
    #   与 job_tree 34（比较 24 / 布尔 7 / 去 not 3）。
    "src/monitor_tool/wps/com_guard.py": 29,   # A4m：32→29+3（超时/状态抽到 com_state）
    "src/monitor_tool/wps/com_state.py": 3,   # 2026-12-29 审阅 DEV-01：_env_timeout 改调 env_finite_float（该处 3 个比较/布尔变异体随代码移除，35→32；存活 0、score 1.0 不变）
    "src/monitor_tool/wps/job_tree.py": 34,
    # 【§449】并入时实测 errors 17 / run_result 9（比较 13 / 去 not 4 等）。
    "src/monitor_tool/core/errors.py": 17,
    "src/monitor_tool/core/run_result.py": 9,
    # 【§450】并入时实测 weather_takeover 18 / ui_prefs 6。
    "src/monitor_tool/core/weather_takeover.py": 18,
    "src/monitor_tool/core/ui_prefs.py": 6,
    # 【§452】并入时实测 4 个（比较 1 / 布尔 1 / 去 not 2）。
    "src/monitor_tool/core/macro_columns.py": 4,
    # 【§453】并入时实测 3 个（比较 1 / 去 not 2）。
    "src/monitor_tool/core/common.py": 3,
    # 【§454】并入时各实测 4 个。
    "src/monitor_tool/core/jsa_parts.py": 4,
    "src/monitor_tool/core/template_steps_prefill_rows.py": 4,
    # 【§455】并入时实测 15 个（比较 8 / 布尔 4 / 去 not 3；三类算子都在）。
    "src/monitor_tool/core/template_steps_vectorize.py": 15,
    # 【§456】并入时实测 12 个（比较 3 / 布尔 3 / 去 not 6）。
    "src/monitor_tool/core/com_support.py": 12,
    # 【§459】并入时实测 30 个（比较 16 / 布尔 7 / 去 not 7）。
    "src/monitor_tool/core/weather_format.py": 30,
    # 【§460】并入时实测 28 个（比较 20 / 布尔 5 / 去 not 3）。
    "src/monitor_tool/core/template_steps_detect.py": 28,
    # 【§461】并入时实测 16 个（比较 7 / 布尔 4 / 去 not 5）。
    "src/monitor_tool/core/template_steps_extras.py": 16,
    # 【§461】并入时实测 21 个（比较 12 / 布尔 6 / 去 not 3）。
    "src/monitor_tool/core/template_steps_writeback.py": 21,
    "web/backend/app/netguard.py": 7,
    "web/backend/app/pathguard.py": 24,
    # 【§210】并入时实测 45 个（比较运算 / and<->or / 去 not 三类都在）
    "src/monitor_tool/core/weather_align.py": 45,
    # 【§212】并入时实测 163 个（比较 137 ‖ 布尔 26 附近，三类算子都在；少一类算子就该掉）
    # 【2026-12-31 A4r】185→49+96+40。
    "src/monitor_tool/core/sampling_parser.py": 49,
    "src/monitor_tool/core/sampling_eval.py": 96,
    "src/monitor_tool/core/sampling_shape.py": 40,
    # 【§393】并入时实测 21 个（比较 14 ‖ 布尔 3 ‖ 去 not 4；三类算子都在）。
    #   注意：修 `_build` 进位标志那一行把原来的 `NotEq` 换成了 `Eq + and + not` ⇒ 个体数 18 ⇒ 21，
    #   这是**修法带来的自然增加**，不是算子目录被放宽。
    "src/monitor_tool/core/date_plan.py": 21,
    # 【§395】并入时实测 43 个（比较 14 ‖ 布尔 22 ‖ 去 not 7 附近，三类算子都在）。
    #   编排层布尔算子偏多是因为它大量使用「X or 默认」的兜底文案 —— 这批里有 10 条就落在这里。
    # 【2026-12-31 A4o】57→40+17（pure helper 移到 run_rounds_pure）。
    "src/monitor_tool/core/run_rounds.py": 40,
    "src/monitor_tool/core/run_rounds_pure.py": 17,
    # 【§396】并入时实测 46 个（比较 / 布尔 / 去 not 三类都在；值域判据密集，比较类占多数）。
    "src/monitor_tool/core/config_validate.py": 46,
    # 【§397】并入时实测 50 个（比较 / 布尔 / 去 not 三类都在；本期"兜底 `or`"占 12 条）。
    "src/monitor_tool/core/sampling_plan.py": 50,
    # 【§398】并入时实测 9 个（规模小、算子少；`cmp` 5 / `bool` 2 / `not` 2 附近）。
    "src/monitor_tool/core/column_insert.py": 9,
    # 【§399】并入时实测 57 个（比较 / 布尔 / 去 not 三类都在；本模块布尔类 25 个 ——
    #   "兜底默认值 + 三态判据"密集是它的特征）。
    "src/monitor_tool/core/weather_sync.py": 43,   # A4h：60→43+17（结论判定/文案移到 weather_verdict）
    "src/monitor_tool/core/weather_verdict.py": 17,
    # 【§400】并入时实测 25 个（规模小：4 个函数；比较 / 布尔 / 去 not 三类都在）。
    "src/monitor_tool/core/run_single.py": 17,   # A4l：25→17+8（计时器/外链刷新移到 run_single_common）
    "src/monitor_tool/core/run_single_common.py": 8,
    # 【§401】并入时实测 31 个（比较 9 / 布尔 8 / 去 not 5 / 其余 9）。
    "src/monitor_tool/core/sheet_sync.py": 31,
    # 【§402】并入时实测 78 个（比较 33 / 布尔 33 / 去 not 12）；A4i 拆分后 88→29+59。
    "src/monitor_tool/core/run_shift.py": 29,
    "src/monitor_tool/core/run_shift_plan.py": 59,
    # 【§403】并入时实测 93 个（比较 47 / 布尔 26 / 去 not 20）—— 迄今单体最多。
    "src/monitor_tool/core/module_autofill.py": 42,   # A4f：61→42+19（XML helper 移到 autofill_xml）
    "src/monitor_tool/core/autofill_xml.py": 19,
    "src/monitor_tool/core/weather_sheet_probe.py": 34,
    # 【§404】并入时实测 53 个（比较 19 / 布尔 25 / 去 not 9）。
    "src/monitor_tool/core/rerun_period.py": 53,
    # 【§405】并入时实测 205 个（比较 96 / 布尔 84 / 去 not 25）；
    #   另有 **1 个按死循环排除**（第 671 行 NotIn->In，理由见 runner 的 KNOWN_HANGS）。
    # 【§463】v2 目录（方向翻转）后 205 ⇒ 222。
    # 【2026-12-31 A4t】138→75+46+17（识别/计划层移到 random_inject_detect/random_inject_plan）。
    "src/monitor_tool/core/random_inject.py": 17,
    "src/monitor_tool/core/random_inject_detect.py": 75,
    "src/monitor_tool/core/random_inject_plan.py": 46,
    "src/monitor_tool/core/random_param_domain.py": 84,
    # 【§406】并入时实测 42 个（比较 25 / 布尔 14 / 去 not 3）。
    "src/monitor_tool/core/template_steps_prefill.py": 42,
    # 【§407】并入时实测 73 个（比较 42 / 布尔 23 / 去 not 8）。
    # 【2026-12-31 A4w】82→34+23+25（诊断/收尾层拆分）。
    "src/monitor_tool/core/run_session.py": 34,
    "src/monitor_tool/core/run_session_diag.py": 23,
    "src/monitor_tool/core/run_session_finish.py": 25,
    # 【§408】并入时实测 85 个（比较 30 / 布尔 32 / 去 not 23）。
    # 【2026-12-31 A4q】85→22+63（donor 注入/关系/verify/upgrade 移到 template_patch_ops）。
    "src/monitor_tool/core/template_patch.py": 22,
    "src/monitor_tool/core/template_patch_ops.py": 63,
    "src/monitor_tool/core/template_bin.py": 1,
    # 【§409】并入时实测 72 个（比较 36 / 布尔 25 / 去 not 11）。
    # 【2026-12-31 A4n】80→55+25（宏解析/标记校验移到 template_macro_checks）。
    "src/monitor_tool/core/template_recog.py": 55,
    "src/monitor_tool/core/template_macro_checks.py": 25,
    # 【§410】并入时实测 65 个（另有 1 条按 KNOWN_HANGS 排除）；【§429】63 个（装配处两处 `or` 收成一次归一调用）。
    # 【2026-12-31 A4x】73→18+10+11+34（环境/上下文/准备层拆分）。
    "src/monitor_tool/core/run_core.py": 18,
    "src/monitor_tool/core/run_core_env.py": 10,
    "src/monitor_tool/core/run_core_context.py": 11,
    "src/monitor_tool/core/run_core_prep.py": 34,
    # 【§412】并入时实测 40 个（比较 17 / 布尔 16 / 去 not 7）。
    "src/monitor_tool/core/sampling_apply.py": 40,
    # 【§413】并入时实测 26 个（比较 12 / 布尔 2 / 去 not 12）；
    #   本模块布尔算子少是因为它几乎没有"X or 默认"的兜底文案（只有两处 and 连接）。
    "src/monitor_tool/core/backup.py": 26,
    # 【§414】并入时实测 33 个（比较 22 / 布尔 7 / 去 not 4）。
    "src/monitor_tool/core/formula_write_plan.py": 33,
    # 【§415】并入时实测 34 个（比较 20 / 布尔 8 / 去 not 6）。
    "src/monitor_tool/core/sheet_profile.py": 34,
    # 【§416】并入时实测 30 个（比较 12 / 布尔 10 / 去 not 8）。
    "src/monitor_tool/core/chart_rows.py": 30,
    # 【§417】并入时实测 41 个（比较 24 / 布尔 13 / 去 not 4）。
    "src/monitor_tool/core/point_scan.py": 41,
    # 【§418】并入时实测 24 个（比较 9 / 布尔 11 / 去 not 4）。
    "src/monitor_tool/core/weather_post.py": 24,
    # 【§419】并入时实测 28 个（比较 9 / 布尔 14 / 去 not 5）。
    # 【§429】28 ⇒ 35：新增 `resolve_random_seed`（种子归一 + 非法值提示）的 7 个决策点，全部被杀。
    "src/monitor_tool/core/run_params.py": 35,
    # 【§420】并入时实测 57 个（比较 27 / 布尔 22 / 去 not 8）。
    "src/monitor_tool/core/sampling_wiring.py": 57,
    # 【§421】并入时实测 14 个（比较 4 / 布尔 8 / 去 not 4；表驱动的模块算子少）。
    "src/monitor_tool/core/weather_text.py": 14,
    # 【§422】并入时实测 4 个（比较 2 / 布尔 1 / 去 not 1）—— 本仓分母最小的一档。
    "src/monitor_tool/core/merge_probe.py": 4,
    # 【§423】并入时实测 10 个（比较 2 / 布尔 5 / 去 not 3）。
    "src/monitor_tool/core/template_contract.py": 10,
    # 【§424】并入时实测 18 个（比较 7 / 布尔 6 / 去 not 5）。
    "src/monitor_tool/core/config_io.py": 18,
    # 【§425】并入时实测 9 个（比较 3 / 布尔 5 / 去 not 1）。
    "src/monitor_tool/core/let_params.py": 9,
    # 【§426】并入时实测 13 个（比较 4 / 布尔 6 / 去 not 3）。
    "src/monitor_tool/core/p1_formula_apply.py": 13,
    # 【§427】并入时实测 12 个（比较 4 / 布尔 5 / 去 not 3）。
    "src/monitor_tool/core/run_record.py": 12,
    # 【§496】并入时实测 30 个（比较 20 / 布尔 6 / 去 not 4）—— 修 `_lim_step` 后
    #   新增 `_ceil_args` 与「步长位」判据，分母从 24 升到 30（只准升不准降）。
    "src/monitor_tool/core/param_shape.py": 30,
    # 【§496】并入时实测 5 个（比较 3 / 布尔 1 / 去 not 1）。
    "src/monitor_tool/core/half_param_scan.py": 5,
    # 【§505】并入时实测 13 个（比较 9 / 布尔 2 / 去 not 4；只读扫描模块，算子分布正常）。
    "src/monitor_tool/core/alarm_check.py": 13,
    # 【2026-12-29 扩面】实测：xlsx_limits 15 / origin 21 / http_tuning 55 / matrix_preview 42。
    "web/backend/app/xlsx_limits.py": 15,
    "web/backend/app/api/origin.py": 21,
    "web/backend/app/http_tuning.py": 55,
    "web/backend/app/matrix_preview.py": 42,
    "web/backend/app/env_guard.py": 13,
}

#: 存活变异体的复核结论最短长度（中文字符按 1 计）。门槛不为 0：``review`` 必须说明
#: **为什么等价**，一个字的占位符不算复核。
REVIEW_MIN_CHARS = 40


def _sha_of(path: str) -> str | None:
    """仓库相对路径 → sha256；文件不存在 ⇒ ``None``（由判据判红，不抛）。"""
    if _pilot is None:
        return None
    full = os.path.join(_ROOT, path.replace("/", os.sep))
    if not os.path.isfile(full):
        return None
    try:
        return _pilot._sha256(full)
    except OSError:
        return None


def _catalog_id() -> str:
    """runner 的目录标识（读不到 ⇒ 空串，由判据①判红）。"""
    return "" if _pilot is None else str(getattr(_pilot, "CATALOG_ID", ""))


def audit(data: object, sha_of, *, catalog_id: str | None = None,
          expected_modules=EXPECTED_MODULES, expected_tests=EXPECTED_TESTS,
          floors=SCORE_FLOORS, min_mutants=MIN_MUTANTS) -> list[str]:
    """生产判据（**唯一实现**：主流程与自检都走这里）。返回问题清单，空 = 通过。

    ``sha_of(path) -> str | None`` 用来注入哈希（自检用伪哈希，主流程读真实文件）；
    ``catalog_id=None`` ⇒ 取 runner 的真值（自检可显式传入，隔离 runner 可用性）。
    """
    problems: list[str] = []
    if catalog_id is None:
        catalog_id = _catalog_id()
        if not catalog_id:
            problems.append(
                "读不到 runner 的 CATALOG_ID（%s）—— 判据必须看得见被测物"
                % (_RUNNER_ERROR or "CATALOG_ID 为空"))
    if not isinstance(data, dict):
        return problems + ["基线不是 JSON 对象（%r）" % type(data).__name__]
    if data.get("schema") != 1:
        problems.append("基线 schema=%r，本守卫只认 1（格式变了必须同改守卫）"
                        % (data.get("schema"),))
    cat = data.get("catalog") or {}
    got_cat = str(cat.get("id") or "")
    if got_cat != catalog_id:
        problems.append("基线 catalog.id=%r ≠ runner 的 CATALOG_ID=%r —— "
                        "算子目录换版了却没重跑基线（新旧基线不是同一把尺子）"
                        % (got_cat, catalog_id))
    modules = data.get("modules")
    if not isinstance(modules, dict):
        return problems + ["基线缺少 modules 对象"]

    # ② 试点范围：恰为登记的模块集合
    have = set(modules)
    want = set(expected_modules)
    for path in sorted(want - have):
        problems.append("基线里**缺**登记的模块 %s —— 试点被悄悄缩小了？" % path)
    for path in sorted(have - want):
        problems.append("基线里多出未登记的模块 %s —— 加试点须同改 EXPECTED_MODULES" % path)

    for path in sorted(want & have):
        mod = modules[path] if isinstance(modules[path], dict) else {}
        problems.extend(_audit_module(path, mod, sha_of,
                                      expected_tests=expected_tests,
                                      floors=floors, min_mutants=min_mutants))
    return problems


def _audit_module(path: str, mod: dict, sha_of, *, expected_tests,
                  floors, min_mutants) -> list[str]:
    """单模块判据（③④⑤⑥）。返回问题清单。"""
    problems: list[str] = []
    # ③ 指纹新鲜：模块 + 每条测试文件
    if mod.get("module_sha256") != sha_of(path):
        problems.append("%s：源码 sha256 与基线不符 —— 基线的分数已过期，"
                        "请重跑 tools/_mutation_pilot.py 并复核新的存活变异体" % path)
    tests = mod.get("tests") or []
    if not isinstance(tests, list):
        tests = []
        problems.append("%s：tests 不是列表" % path)
    got_tests = [str(t.get("path") or "") for t in tests if isinstance(t, dict)]
    want_tests = list(expected_tests.get(path, ()))
    for t in sorted(set(want_tests) - set(got_tests)):
        problems.append("%s：基线的目标测试清单**缺** %s —— 判别力口径被悄悄缩小"
                        % (path, t))
    for t in sorted(set(got_tests) - set(want_tests)):
        problems.append("%s：基线里多出未登记的目标测试 %s" % (path, t))
    for t in tests:
        if not isinstance(t, dict):
            problems.append("%s：tests 里有非对象条目 %r" % (path, t))
            continue
        tp = str(t.get("path") or "")
        if tp in want_tests and t.get("sha256") != sha_of(tp):
            problems.append("%s：目标测试 %s 已改动（sha256 与基线不符）—— "
                            "分数说的是旧的测试集，请重跑基线" % (path, tp))

    # ④ 计数自洽
    mutants = mod.get("mutants") or []
    if not isinstance(mutants, list):
        mutants = []
        problems.append("%s：mutants 不是列表" % path)
    total = mod.get("total")
    killed = mod.get("killed")
    survived = mod.get("survived")
    error = mod.get("error")
    timeout = mod.get("timeout")
    counts = (killed, survived, error, timeout)
    if not all(isinstance(c, int) and c >= 0 for c in counts):
        problems.append("%s：计数不是非负整数（killed=%r survived=%r error=%r timeout=%r）"
                        % (path, killed, survived, error, timeout))
        counts = (0, 0, 0, 0)
        killed = survived = error = timeout = 0
    if total != len(mutants):
        problems.append("%s：total=%r ≠ 实有条目 %d" % (path, total, len(mutants)))
    if sum(counts) != len(mutants):
        problems.append("%s：killed+survived+error+timeout=%d ≠ 实有条目 %d"
                        % (path, sum(counts), len(mutants)))
    if error or timeout:
        problems.append("%s：error=%d / timeout=%d —— runner 自身的运行异常混进了基线"
                        "（本轮基线不成立，须重跑）" % (path, error, timeout))

    n_killed = n_survived = 0
    ids: set[str] = set()
    for m in mutants:
        if not isinstance(m, dict):
            problems.append("%s：mutant 条目不是对象 %r" % (path, m))
            continue
        mid = str(m.get("id") or "")
        status = str(m.get("status") or "")
        if not mid:
            problems.append("%s：有条目缺 id" % path)
        elif mid in ids:
            problems.append("%s：条目 id 重复：%s" % (path, mid))
        ids.add(mid)
        if status == "killed":
            n_killed += 1
        elif status == "survived":
            n_survived += 1
            review = str(m.get("review") or "").strip()
            if len(review) < REVIEW_MIN_CHARS:
                problems.append("%s：存活变异体 %s **没有合格的复核结论**"
                                "（review 长度 %d < %d）—— 没人看过的存活体就是"
                                "一个未复核的测试缺口" % (path, mid, len(review),
                                                          REVIEW_MIN_CHARS))
        else:
            problems.append("%s：条目 %s 的 status=%r（只允许 killed / survived）"
                            % (path, mid, status))
    if isinstance(killed, int) and n_killed != killed:
        problems.append("%s：killed=%d 与条目实数 %d 不符" % (path, killed, n_killed))
    if isinstance(survived, int) and n_survived != survived:
        problems.append("%s：survived=%d 与条目实数 %d 不符"
                        % (path, survived, n_survived))

    # ⑥ 分数与个数棘轮
    denom = n_killed + n_survived
    if denom <= 0:
        problems.append("%s：一个计分变异体都没有 —— 分数无从谈起" % path)
    else:
        score = round(n_killed / denom, 4)
        got_score = mod.get("score")
        if not isinstance(got_score, (int, float)) or abs(float(got_score) - score) > 1e-9:
            problems.append("%s：score=%r 与实测复算 %s 不符（手工改过？）"
                            % (path, got_score, score))
        floor = float(floors.get(path, 1.0))
        if score < floor:
            problems.append("%s：变异分数 %s **低于**登记下限 %s —— 变异分数棘轮只升不降。"
                            "要么补用例消灭存活体，要么属于等价体就写复核结论；"
                            "确需下调下限须先写明理由与证据，再显式改 SCORE_FLOORS"
                            % (path, score, floor))
    need = int(min_mutants.get(path, 0))
    n_total = len(mutants)
    if n_total < need:
        problems.append("%s：变异体只有 %d 个，低于登记下限 %d —— "
                        "算子目录被悄悄变窄？（分母变小分数会变好看）"
                        % (path, n_total, need))
    return problems


def _load(path: str) -> tuple[object | None, str]:
    """读基线 JSON → ``(data, "")`` 或 ``(None, 错误说明)``。"""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), ""
    except OSError as exc:
        return None, "读不到基线 %s：%r" % (path, exc)
    except ValueError as exc:
        return None, "基线 %s 不是合法 JSON：%r" % (path, exc)


def _synth_baseline(catalog_id: str, sha_of) -> dict:
    """造一份"好基线"（阈值/清单/模块集合全部取自生产常量，不另抄数字）。

    ★ 样本**必须**从生产登记派生：否则登记被下调时自检毫无反应
      （``_verify_cov_thresholds_locked`` 当年就是这样假绿的）。
    """
    # 样本**必须**从生产登记派生：否则登记被下调时自检毫无反应
    #   （``_verify_cov_thresholds_locked`` 当年就是这样假绿的）。
    # ⇒ 存活个数 = `按 floor 反推能容忍的存活数`：`total × (1 - SCORE_FLOORS[path])`。
    #   （§189 前这里写的是 `{模块[0]: 2, 模块[1]: 3}` 两个**手抄数字** —— 加第三个模块时
    #   它会以 KeyError 的形式当场报出来，而不是静默少测一个模块，这一点是好的；
    #   但手抄数字本身正是"登记与自检各说各话"的那种债，故改成派生。）
    survivors: dict[str, int] = {}
    for path in EXPECTED_MODULES:
        total = int(MIN_MUTANTS[path])
        # ⚠ 必须**截断**而不是四舍五入：「能容忍几个存活」是整数语义，
        #   `total × (1 − floor)` 里的小数部分代表"半个存活"——它不该被凑成一个。
        #   §397 实测：sampling_plan（total 50 / floor 0.97）算出 1.5，
        #   `round()` 凑成 2 ⇒ 合成样本的分数变成 0.96，**跌破它自己刚派生的下限 0.97**
        #   ⇒ 自检的"好基线必须判绿"这一格反而判红。改成 `int()` 后该样本只留 1 个存活，
        #   分数 0.98 ≥ 0.97，语义与登记一致（判据因此收紧，不是放宽）。
        allow = int(total * (1.0 - float(SCORE_FLOORS[path])))
        survivors[path] = max(0, min(total, allow))
    data = {"schema": 1,
            "catalog": {"id": catalog_id, "doc": "自检合成样本"},
            "tool": "tools/_mutation_pilot.py",
            "interpreter": "3.x",
            "modules": {}}
    for path in EXPECTED_MODULES:
        total = int(MIN_MUTANTS[path])
        n_surv = survivors[path]
        entries = []
        for i in range(1, total + 1):
            entry = {"id": "cmp-%03d" % i, "kind": "cmp", "line": i,
                     "detail": "Eq->NotEq", "status": "killed"}
            if i <= n_surv:
                entry["status"] = "survived"
                entry["review"] = ("合成复核：该比较算子在区间边界两侧取值相同，"
                                   "等价性由构造性论证给出（自检样本，仅用于验证判据）。")
            entries.append(entry)
        data["modules"][path] = {
            "module_sha256": sha_of(path),
            "target": "monitor_tool.core.x",
            "tests": [{"path": t, "sha256": sha_of(t)}
                      for t in EXPECTED_TESTS[path]],
            "total": total,
            "killed": total - n_surv,
            "survived": n_surv,
            "error": 0,
            "timeout": 0,
            "score": round((total - n_surv) / total, 4),
            "elapsed_seconds": 1.0,
            "mutants": entries,
        }
    return data


def _selftest() -> list[str]:
    """判别力自检：好基线判绿 + 每一类漂移都判红 + 现仓真实基线在场核账。"""
    import copy

    problems: list[str] = []
    cat = _catalog_id()
    if not cat:
        problems.append("runner CATALOG_ID 读不到：%s" % (_RUNNER_ERROR or "空"))
        cat = "自检占位目录"          # 继续跑注入用例（真值缺失已记为问题）

    fake_sha = _synth_sha
    good = _synth_baseline(cat, fake_sha)
    cases: list[tuple[str, bool, list[str]]] = []

    def _case(label: str, want_red: bool, mutate) -> None:
        data = copy.deepcopy(good)
        mutate(data)
        cases.append((label, want_red,
                      audit(data, fake_sha, catalog_id=cat)))

    _case("好基线 → 必须判绿", False, lambda d: None)
    _case("catalog.id 与 runner 不一致 → 必须判红", True,
          lambda d: d["catalog"].__setitem__("id", "另一把尺子"))
    _case("缺一个登记模块 → 必须判红", True,
          lambda d: d["modules"].pop(EXPECTED_MODULES[0]))
    _case("多一个未登记模块 → 必须判红", True,
          lambda d: d["modules"].__setitem__("src/monitor_tool/core/其它.py",
                                             copy.deepcopy(d["modules"][EXPECTED_MODULES[0]])))
    _case("模块源码改了而基线没重跑 → 必须判红", True,
          lambda d: d["modules"][EXPECTED_MODULES[0]].__setitem__(
              "module_sha256", "过期指纹"))
    _case("目标测试改了而基线没重跑 → 必须判红", True,
          lambda d: d["modules"][EXPECTED_MODULES[0]]["tests"][0].__setitem__(
              "sha256", "过期指纹"))
    _case("目标测试清单被删掉一条 → 必须判红", True,
          lambda d: d["modules"][EXPECTED_MODULES[0]]["tests"].pop())
    _case("存活体缺复核结论 → 必须判红", True,
          lambda d: _first_survivor(d)[1].__setitem__("review", ""))
    _case("复核结论只是占位符 → 必须判红", True,
          lambda d: _first_survivor(d)[1].__setitem__("review", "等价"))
    _case("分数低于登记下限 → 必须判红", True,
          lambda d: _force_survivors(d, EXPECTED_MODULES[0], 6))
    _case("counts 与条目数不符 → 必须判红", True,
          lambda d: d["modules"][EXPECTED_MODULES[0]].__setitem__(
              "total", d["modules"][EXPECTED_MODULES[0]]["total"] + 1))
    _case("条目 status 非法 → 必须判红", True,
          lambda d: d["modules"][EXPECTED_MODULES[0]]["mutants"][0].__setitem__(
              "status", "timeout"))
    _case("error/timeout 非零混进基线 → 必须判红", True,
          lambda d: _inject_error(d, EXPECTED_MODULES[0]))
    _case("变异体个数低于下限 → 必须判红", True,
          lambda d: _shrink(d, EXPECTED_MODULES[0]))
    _case("score 与复算不符（手工改过） → 必须判红", True,
          lambda d: d["modules"][EXPECTED_MODULES[0]].__setitem__("score", 0.99))

    bad = 0
    for label, want_red, got in cases:
        ok = bool(got) == want_red
        if not ok:
            bad += 1
        print("  [%s] %s（期望%s → 实际%s）"
              % ("OK " if ok else "NG ", label,
                 "判红" if want_red else "判绿", "判红" if got else "判绿"))
        if not ok:
            for p in got[:4]:
                print("        %s" % p)

    # 现仓在场核账：真实基线必须真的存在、真的过判据（自检同时验能力与现状）
    real, err = _load(os.path.join(_ROOT, BASELINE_REL))
    real_problems = [err] if err else audit(real, _sha_of, catalog_id=cat)
    ok = not real_problems
    if not ok:
        bad += 1
    print("  [%s] 现仓真实基线在场且通过判据（期望判绿 → 实际%s）"
          % ("OK " if ok else "NG ", "判红" if real_problems else "判绿"))
    for p in real_problems[:6]:
        print("        %s" % p)
    print("-" * 66)
    print("  判别力自检：%d / %d 通过" % (len(cases) + 1 - bad, len(cases) + 1))
    if bad:
        problems.append("判别力自检有 %d 项不符合预期" % bad)
    return problems


def _synth_sha(path: str) -> str:
    """自检用伪哈希（确定、可构造 ⇒ 不依赖磁盘）。"""
    return "synth-sha:" + path


def _first_survivor(data: dict) -> tuple[dict, dict]:
    """取第一个存活条目的 ``(模块, 条目)``（自检注入用）。"""
    mod = data["modules"][EXPECTED_MODULES[0]]
    for entry in mod["mutants"]:
        if entry.get("status") == "survived":
            return mod, entry
    raise RuntimeError("合成样本里没有存活变异体（自检构造错误）")


def _force_survivors(data: dict, path: str, n_surv: int) -> None:
    """把前 ``n_surv`` 个条目改成"已复核的存活体"并重算计数/分数（自检注入用）。"""
    mod = data["modules"][path]
    for i, entry in enumerate(mod["mutants"]):
        if i < n_surv:
            entry["status"] = "survived"
            entry["review"] = ("合成复核：批量注入用样本，说明文字足够长以通过"
                               "复核最短长度判据（自检样本）。")
        else:
            entry["status"] = "killed"
            entry.pop("review", None)
    total = len(mod["mutants"])
    mod["survived"] = n_surv
    mod["killed"] = total - n_surv
    mod["score"] = round((total - n_surv) / total, 4)


def _inject_error(data: dict, path: str) -> None:
    """塞一个 error 条目并同步计数（自检注入用）。"""
    mod = data["modules"][path]
    mod["mutants"].append({"id": "err-001", "kind": "cmp", "line": 1,
                           "detail": "注入", "status": "error"})
    mod["total"] = len(mod["mutants"])
    mod["error"] = 1


def _shrink(data: dict, path: str) -> None:
    """删掉一个 killed 条目（分数不变、个数跌破下限；自检注入用）。"""
    mod = data["modules"][path]
    for i in range(len(mod["mutants"]) - 1, -1, -1):
        if mod["mutants"][i].get("status") == "killed":
            mod["mutants"].pop(i)
            break
    mod["total"] = len(mod["mutants"])
    mod["killed"] = mod["killed"] - 1


def main(argv: list[str] | None = None) -> int:
    """命令行入口：校验基线（无参数）或做判别力自检（``--selftest``）。"""
    ap = argparse.ArgumentParser(description="W1-4 变异基线棘轮守卫")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    args = ap.parse_args(argv)

    print("===== _verify_mutation_baseline =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("----- 结果：PASS（注入的漂移全部判红；现仓基线在场且通过）-----")
        return 0

    if _pilot is None:
        print("  FAIL 读不到变异 runner（%s）—— 判据必须看得见被测物" % _RUNNER_ERROR)
        print("----- 结果：FAIL -----")
        return 1
    data, err = _load(os.path.join(_ROOT, BASELINE_REL))
    if err:
        print("  FAIL " + err)
        print("----- 结果：FAIL -----")
        return 1
    problems = audit(data, _sha_of)
    for path in EXPECTED_MODULES:
        mod = (data.get("modules") or {}).get(path) or {}
        print("  %s：score=%s（下限 %s）· %s/%s 计分 · 存活 %s 个（均已复核才计绿）"
              % (path, mod.get("score"), SCORE_FLOORS.get(path),
                 mod.get("killed"), (mod.get("killed") or 0) + (mod.get("survived") or 0),
                 mod.get("survived")))
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL（%d 项）-----" % len(problems))
        return 1
    print("----- 结果：PASS（基线新鲜、计数自洽、存活体全部有复核、分数不低于下限）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
