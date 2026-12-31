#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""**超大模块家族**的行数预算闸（2026-10-24 · 评审报告 §八 P2「两个超大模块」）。

守什么
------
评审报告 §八 的 P2 结论原文：「`run_core.py` / `template_patch.py` 风险集中；
本轮 `run_core` 又增行」⇒ 建议「**行数预算闸**（不建议现在大重构）」。

⇒ 本守卫把那条建议落成**可执行判据**：受管模块**各自**的行数不得超过登记预算。
超预算 ⇒ 判红。

为什么是「只减不增」的棘轮（而不是「不超过 N 行」的静态上限）
----------------------------------------------------------
静态上限有个**已被本仓验证过的病**：预算与代码在**两个提交**里同步 ⇒ 谁先合谁绿，
另一个立刻判红（`tools/_verify_frozen_layer_budget.py` 的注释里记着这次事故：
`d7f0ba2` 加了 6 行真实修复却没同步预算 ⇒ master 上守卫一度判红）。

⇒ 本守卫沿用冻结层那条**已验证**的口径：
* **只允许调小**：重构/瘦身使行数下降 ⇒ 同步把预算调小（**锁定这次瘦身**）；
* 调大预算 = 一次**显式决策** ⇒ 必须在提交信息写明理由（不得默默长大）；
* 每个文件**单独**计预算 ⇒ 一个文件瘦身不能给另一个文件腾额度。

口径
----
* **物理行**（含空行与注释）—— 这两个模块的债包括注释堆积，故不剔除；
* 计数用本守卫自己的逐行迭代（`sum(1 for _ in f)`）⇒ 与 `wc -l` 可能差 1
  （文件末尾无换行时），**以本守卫口径为准**，勿用 `wc -l` 回填；
* 预算**按文件登记**（不是合计）—— 见上「单独计预算」。
* **顶格相等**（2026-10-29 · §129 轮 D2 起）：预算**既不许低于**实测（超了 ⇒ 判红），
  **也不许高于**实测（留余量 ⇒ 判红）。为什么把"留余量"也算红：余量就是
  「下次给这个文件加代码时**不用改字典**」的那笔**隐式上调**——棘轮若允许余量，
  「只允许调小」就是一句可以慢慢花掉的存款而不是约束。
  ⇒ 每条预算恒等于登记当轮的实测行数，**任何增长都必须是一次看得见的字典改动**。
* **管辖面自动发现**（同轮）：`src/monitor_tool/` 与 `web/backend/app/` 两棵树里
  任何 **≥ 250 行**的 ``.py`` **必须**在 ``BUDGETS`` 里登记 ⇒ §118 轮审查坐实的那个洞
  （「前 15 大模块里有 9 个不受任何行数预算闸管辖」）从此**结构上闭掉**，
  而不是靠人记得去登记。
  冻结层那两个文件（`app_window.py` / `app_helpers.py`）由
  ``tools/_verify_frozen_layer_budget.py`` 管 ⇒ **豁免**，但豁免**不是白名单**：
  本守卫**真 import 那个闸**读它的 ``FROZEN_FILES``——读不到、或该文件不在它的清单里
  ⇒ 判红（防「挂个豁免名册就把闸拆了」）。

判别力自检（--selftest）
------------------------
把预算收紧到「**实测** − 1」必须判红 —— 用实测而不是写死的常量，
否则实测一旦跌到常量下面，注入就永远不触发（自检反而报「守卫恒真」）。
同轮补两条**反向**注入：预算放宽到「实测 + 1」也必须判红（否则「只允许调小」
这句没有判据），以及「把某个受管文件从字典里删掉」必须被**自动发现**那条咬住。
⚠ 自检走**生产判据**（`budget_verdict` / `unregistered_big_modules`），
不是另抄一遍比较。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_big_module_budget.py [--selftest]``
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 控制台默认 cp936，打印 ✓/✗/⇒ 这类字符会
# UnicodeEncodeError ⇒ 守卫"崩"与"判红"不可分。只把"无法编码"降级为替换符。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import os
import sys

#: 【2026-10-24 建立时的实测值】逐文件预算（物理行）。
#: 上调本值 = 显式扩大这两个模块 ⇒ 必须在提交信息写明理由。
#:
#: ⚠ 与 ``wc -l`` 可能差 1（文件末尾无换行符时 wc -l 少计最后一行）
#:   ⇒ 预算以**本守卫自己的计数**为准，勿用 wc -l 回填，否则每次跑都差 1 造成假红。
#: 【建立时的实测】run_core.py = 3841 行；template_patch.py = 3419 行。
#:
#: 【2026-10-24 建立】为什么此刻才立这条闸：评审报告 §八 记着「本轮 run_core
#:   **又增行**」⇒ 说明它是**活文件**、且此前**没有任何机制**阻止它继续长
#:   （冻结层那条闸只管 Tk 兜底，管不到 core）。
#:
#: 【2026-10-24 · §96 上调：run_core 3841 → 3851（+10 行）】——**一次显式决策**：
#:   「重跑某一期」功能（评审 §八 剩下的 P3）需要 run_core 接入两处**接线**：
#:     ① 逐轮每轮之前留一份快照（回退点）；
#:     ② 打开汇总表之前先恢复到该快照（顺序：先关 WPS 里已打开的它，再覆盖文件）。
#:   判定与实现**全部下沉到新模块** ``core/rerun_period.py``（快照/计划/恢复约 400 行），
#:   run_core 里只剩「调用 + 两个字段 + 一个 ctx 槽位」共 10 行接线 ⇒ 已按本闸
#:   要求的「**先做结构拆分**，再显式上调」执行（不是把实现塞回 run_core）。
#:   ⚠ 下一次再想让 run_core 长大，必须**先拆模块**（把一整块职责搬出去），
#:     而不是继续往上贴接线。
#: 【2026-10-24 · §98 行数债轮】**预算下调**（把成果锁住）：
#:   · ``run_core.py`` 3851 → 3504 → **2924**（-927）：两次搬移
#:     ① ``RunConfig`` / ``RunResult`` / ``_STOP_REASON_TEXT`` / T1 状态三态 → ``core/run_result.py``；
#:     ② **T1 平移链**（计算模式治理 / 闸门 / 预平移 / 失败回退）→ ``core/run_shift.py``；
#:     ⚠ 其中 +2 行是**旧路径兼容**的再导出（`_GATE_KEYS` / `_MACRO_STEP_NAME_PATTERNS`：
#:       搬走后外部 `run_core._GATE_KEYS` 会 AttributeError ⇒ 在 run_core 的导入块里
#:       显式再导出 ⇒ **外部引用零改动**，代价是这两行 ⇒ 净收益仍 -927）。
#:   · ``template_patch.py`` 3419 → **2545**（-874）：**JSA 宏文本与版本标记**搬到新模块
#:     ``core/template_vba.py``（纯搬移，宏文本逐字未改；原模块显式导入 ⇒ 同名继续可见）。
#: ⇒ 「只减不增」的棘轮因此**真的锁住了这次成果**（不是空转的口号）。
#: ⚠ 下一次再想让这几个文件长大，同样必须**先拆模块**。
# 【2026-10-24 · §99 行数债轮】**新增登记拆出去的新模块**（同样是「只减不增」）：
#   · 拆分若不登记新模块，债只是**换了个文件**继续长 ⇒ 本闸必须把新模块一并锁住；
#   · ``run_result.py`` 408 行（RunConfig/RunResult/T1 三态）、``run_shift.py`` 643 行
#     （T1 平移链）、``template_vba.py`` 951 行（JSA 宏文本）；
#   · 五个文件的预算合计 = 2924 + 643 + 408 + 2545 + 951 = **7471 行**
#     （拆分前 run_core 3851 + template_patch 3419 = 7270 行 —— 拆分后**总量更大**，
#     因为新模块各自带 docstring/导入块；本闸管的是**每个文件不许长**，不是总量）。
# 【2026-10-24 · §100 行数债轮】**第三拆**：`template_patch.py` 2545 → **923**（-1622）：
#   把「JSA 补丁**步骤机**」（28 个同签名步骤 + 6 个 JS 辅助函数 + 9 个步骤常量 +
#   顺序表 `_PATCH_STEPS`，共 44 个顶层定义 / 1592 行）搬到新模块
#   ``core/template_steps.py``（1753 行）—— 纯搬移：**判定与注入文本逐字未改、
#   顺序表逐字未改**（顺序表一并搬来 ⇒ 顺序不可能漂移）。
#   ⚠ 留下的 895 行 = zip 原子重写 / 宏二进制注入 / Content_Types+rels 关系修复 /
#     校验与修复入口 —— 与「改 JS 文本」是**层次完全不同**的两种职责。
#   ⇒ 与 §98/§99 一样，新模块**一并登记**（不许「换个文件继续长」）：
#     六个受管文件的预算合计 = 2924 + 643 + 408 + 923 + 1753 + 951 = **7602 行**。
#   ⚠ 其中 template_patch 的 923 行含 **+28 行再导出**（28 个 `_step_*` 步骤函数）：
#     兼容门面 ``tools/template_macro.py`` 的契约是「把 SSOT 的**全部**符号（含私有名）
#     暴露为本模块属性」⇒ 步骤函数不在 template_patch 里可见 ⇒ 门面与旧导入方式会断
#     ⇒ 显式再导出（代价 +28 行，换来外部引用零改动）。
# 【2026-10-24 · §101 行数债轮】**第四拆**：`run_core.py` 2924 → **2491**（-433）：
#   把「单趟执行链」（_run_single + _drain_alerts + _StageTimer +
#   _update_links_to_summary + _recalc_daily，共 5 个定义 / 429 行）搬到新模块
#   ``core/run_single.py``（499 行）—— 纯搬移：判定/顺序/回退条件/**日志文案逐字未改**。
#   ⚠ 两处**有意的接口变更**（非行为变更）：``_run_single(ctx)`` → ``_run_single(ctx,
#     t1_enabled)`` —— T1 开关仍**留在 run_core**（单一真源；7 个真机套件直接给
#     它赋值 ⇒ 改归属会静默失效 ⇒ 双轨等价闸会变成恒绿记录）⇒ dispatch 处读取后显式传入。
#   ⇒ 七个受管文件的预算合计 = 2491 + 643 + 408 + 499 + 923 + 1753 + 951 = **7668 行**。
# 【2026-10-24 · §102 行数债轮】**第五拆**：`run_core.py` 2491 → **2053**（-438）：
#   把「逐轮执行链」搬到新模块 ``core/run_rounds.py``（504 行）——
#   9 个函数（_round_pdf_name / _round_append / _refresh_weather_for_round /
#   _round_refresh_daily / _round_export_pdf / _run_rounds / should_intermediate_save /
#   _maybe_intermediate_save / _refresh_disk_baseline）+ 3 个常量
#   （APPEND_NEXT_MACRO / INTERMEDIATE_SAVE_EVERY_ROUNDS / INTERMEDIATE_SAVE_EVERY_SECONDS），
#   共 11 个片段 / 427 行 —— 纯搬移：**判定、顺序、回退条件、日志文案逐字未改**。
#   ⚠ 逐轮链用到的 4 个**共享公共件**（_StageTimer / _drain_alerts / _recalc_daily /
#     _update_links_to_summary）现住在 core/run_single.py ⇒ 从那里 import
#     （依赖方向 run_rounds → run_single，单向 ⇒ 无环）。
#   ⇒ 八个受管文件的预算合计 = 2053 + 504 + 643 + 499 + 408 + 923 + 1753 + 951 = **7734 行**。
# 【2026-10-24 · §103 行数债轮】**第六拆**：`run_core.py` 2053 → **1084**（-969）：
#   把「**会话生命周期**」搬到新模块 ``core/run_session.py``（1035 行）——
#   14 个定义：会话生命周期 6 个（_open_session / _prepare_execution /
#   _pre_save_finish / _finalize_session / _wind_down / _start_watchdog）
#   + 开簿助手 6 个（_norm_path / _collect_open_failure_evidence /
#   _diagnose_open_failure / _find_same_basename_workbook / _find_open_workbook /
#   _file_is_locked）+ _clamp_gen_ints + _readback_target_names ——
#   纯搬移：**判定、顺序、回退条件、异常语义、日志文案逐字未改**。
#   ⚠ 开簿助手**必须同搬**：它们只被开簿链使用 ⇒ 留在 run_core 则本模块要反向
#     import run_core ⇒ 成环（ADR-3 破环）；同搬后依赖方向 **run_core → run_session**
#     （单向，已用 AST 双向闭合校验实证）。
#   ⇒ 九个受管文件的预算合计 = 1084 + 1035 + 504 + 643 + 499 + 408 + 923 + 1753 + 951
#     = **7800 行**。
# 【2026-10-25 · §105 行数债轮】**新登记** `core/column_insert.py`（T2 阶段 2 · B 层
#   切片①「新路径自己插列」的落点）：**债不能换个文件继续长** ⇒ 新模块一并锁住。
#   ⚠ 本轮**没有** src/ 之外的行为改动（该模块**默认关**，生产路径仍由宏插列）。
#   ⚠ 预算 174 → **180**：同轮把「序列号只算一次 + 返回文案用 %s」的加固补了进去
#   （原文案用 %d ⇒ 序列号一旦不是整数，**列已经插进去了却抛异常报失败**）。
#   本模块是**新文件**（非从别处搬来的存量）⇒ 上调不构成「给存量放水」。
#   ⚠ 预算 180 → **212**（2026-10-25 §107 轮 · T2 阶段 2 切片②）：同轮补上
#   **零参预填入口的调用面**（`prefill_new_column`：只调宏的零参包装，
#   **一条预填语义都不搬** ⇒ Python 侧不可能与宏「同一语义两处实现」）。
#   ⚠ 预算 1753 → **1851**（§107 轮）：`template_steps.py` 加了**一个补丁步**
#   （注入零参预填包装的 JSA + 幂等注入步）⇒ +98 行。
#   ⚠【2026-10-25 · §108 轮 · LINE-50】**拆了**：把「**注入什么**」（JSA 文本资产：
#   版本标记 + 被注入的宏文本）搬到新模块 `core/template_patch_jsa.py`（**217 行**）
#   ⇒ `template_steps.py` 1851 → **1683**（-168）。
#   ⇒ 拆法与本仓上一轮**同原则**（`template_patch.py` 拆出本模块时，分的是
#   「改 JS 文本」vs「改 .xlsm 包」；本次下沉一层，分的是「注入什么」vs「怎么注入」）。
#   ⇒ 方向单一（steps → jsa）⇒ 不成环；**外部引用零改动**（`core/template_patch.py`
#   从 `template_steps` 取的那 11 个名字，在本模块**仍可见** ⇒ 由 import 保持）。
#   ⇒ 行为中立判据：**黄金基线** `tools/_golden_patch_macro.py check`
#   （3 样本 × pass1/pass2，输出 JS 的 sha256 与报告逐键全等 ⇒ **逐字节一致**）。
# 【2026-10-25 · §110 轮 · T2 阶段 2 切片③】**新登记** `core/column_prefill.py`
#   （B 层填值落点）：债不能换个文件继续长 ⇒ 新模块一并锁住。
#   ⚠ 预算 212 → **215**（`column_insert.py`）：同轮**删掉**了切片②留下的
#     「调宏零参预填」调用面（-25 行）**并**补上「双块表拒绝插」护栏 + 说明（+28 行）
#     ⇒ 净 +3 行。**不是**给存量放水：删的是真代码、加的是真护栏。
# 【2026-10-25 · §115 轮 · A3 结构拆分】**新登记** `core/block_header.py`
#   （双块表块头行的定位/写入/校验 —— §114 轮 A3 新增语义，此前**内联在两个模块**里：
#   写入在 `column_insert.py`、定位与校验在 `column_prefill.py`
#   ⇒ 本仓头号禁忌「同一语义两处实现」⇒ 现全部下沉到本模块，那两个模块改为**导入调用**）。
#   ⚠ **本轮没有给任何受管模块放水**（先拆分 ⇒ 再登记 ⇒ 残余一律**下调**）：
#     · `column_insert.py` 240 → **215**（预算 215 **不变**：内联实现搬走 -28 行，
#       新的调用面与文档更正又加回 +3 行 ⇒ 净回到原预算 ⇒ **不需要上调**）；
#     · `column_prefill.py` 290 → **209**（预算 237 → **209**：**下调**，
#       锁定本次瘦身 —— 定位/校验两段搬走后本模块只留「填值」本身）。
#   ⇒ 三个受管文件的预算合计 = 215 + 209 + 167 = **591 行**
#     （拆分前 215 + 290 = 505 行 —— 拆分后总量**更大**，因为新模块自带 docstring
#     与导入块；本闸管的是**每个文件不许长**，不是总量）。
# 【2026-10-25 · §120 轮 · S6-4】**新登记**两个**后端**大模块：
#   `web/backend/app/engine.py`（1476 行 · 任务编排/SSE/审计）与
#   `web/backend/app/store.py`（1039 行 · 业务库/事件分片/快照/备份）。
#   ⚠ **为什么之前没登记**：本闸此前只管 core 的 13 个 + 冻结层 2 个 ⇒
#     **前 15 大模块里有 9 个不受任何行数预算闸管辖**（含这两个）⇒ 体量最大的
#     反而没人管（§118 轮审查坐实）。
#   ⚠ **为什么是「按今天的实测值登记」而不是「先拆小再登记」**：
#     棘轮的「先拆后登记」约束的是「**给已登记文件加代码** ⇒ 上调预算」；
#     而这里是**首次登记** ⇒ 把预算设成**今天的实测行数**= **零上调**
#     ⇒ 从此它们**不许长**（与先拆再登记**同一目的**，且**不碰后端核心逻辑**）。
#     ⇒ 将来若要给它们加代码 ⇒ **先拆分、再显式上调预算**（并写明理由）。
#   ⚠ 用**守卫自己的计数口径**（逐行迭代）取实测值，勿用 wc -l 回填。
# 【2026-10-29 · §129 轮 · D2 扩面】**管辖面从 15 个模块扩到 51 个**（路线 §1.1/D2）：
#   · `src/monitor_tool` 侧新登记 **25** 个、`web/backend/app` 侧新登记 **11** 个
#     （口径 = 两棵树里 **≥ 250 行**且未被登记的 `.py`；冻结层那两个由专属闸管 ⇒ 豁免）；
#   · ⚠ **路线文档原写「src 侧 10 个 / web 侧 18 个」是它当时的快照**：本轮按
#     **当前实测**重算（`random_inject.py` 已不是 1301 行的孤例、`api/system.py` 也在），
#     并改成「**自动发现**」⇒ 数字不再随代码漂（将来新增大模块直接判红，不必再数一遍）；
#   · **全部按登记当轮的实测值 = 零上调**（与 §120 轮 engine/store 同一做法）；
#     存量 15 条里 4 条**有余量**（`column_insert` 210/215、`engine` 1471/1476、
#     `template_patch_jsa` 216/217、`template_steps` 1681/1683）⇒ 本轮**收到实测**
#     （= 只调小，且是「锁定瘦身」，不是给存量放水）。
#   · 同轮立「**顶格相等**」口径：预算高于实测也判红（余量 = 隐式上调，见 docstring）。
#     ⇒ 于是本轮 N12 的 `chart_rows.py` 也被这条咬了一次：252 → **251**（把两条别名
#     导入从「一个括号里两项」改成「两行各一项」—— 这是 src/ 侧 ruff isort 的
#     `combine-as-imports=false` 要求的形态，`tests/` 不受 lint 覆盖所以看不出差别）
#     ⇒ 顶格口径下**任何**行数变化都必须在字典里留痕，包括"只是让 import 合法"。
#
# 【2026-10-30 · W0-3 / W0-2 显式上调（本轮不发版，**非放水**）】
#   本轮加的是**接线与安全边界**，不是业务逻辑；逐项说清来源：
#   · run_core +34：入口 reset_guard、AutomationSecurity 的 guarded 读写、
#     Workbooks.Open 护栏 + unwrap；
#   · run_session +34：_pre_save_finish 的 wedged 中止闸、_wind_down 的全跳过分支；
#   · run_single +26 / run_shift +14 / run_rounds +5 / sheet_sync +11：
#     Activate / Calculate / RefreshAll / Run 的护栏调用与超时文案；
#   · utils/log.py +67：凭证脱敏四类形态 + 当前进程凭证精确值兜底（安全 P3）；
#   · web/backend/app/__init__.py +1：一次性 ?bt= 消费路径的提示；
#   · 新登记：com_guard.py（W0-3 护栏本体）、wps_com.py（超时/重试收口后仍 ≥250）、
#     pathguard.py（绝对路径强制后 252 行，跨过 250 登记线）。
#   ⚠ 预算仍**顶格等于本轮实测**：任何后续增长必须再改一次字典（棘轮不解锁）。
#
# 【2026-10-30 · W2-2 批量删除 + 撤销窗口】三处字典改动，逐项说清**先拆后调**：
#   · `api/datasets.py` **不动预算（449）**：W2-2 的批量删除端点（93 行）**整块**
#     拆到新模块 `web/backend/app/api/datasets_batch.py`（109 行 < 250 登记线）
#     ⇒ 原模块回到 449 行、预算顶格不变；这是本闸要求的「先做结构拆分」。
#   · `store.py` 1039 → **1060（+21）**：新增 `delete_datasets(ids)` —— 批量删除的
#     **一次落盘**原语（撤销窗口到期后由接口层调用）。为什么没拆出去：它只碰
#     Store 私有状态（`_lock` / `_data` / `_flush`），拆成 mixin 要么引入跨模块
#     私有属性耦合，要么为 21 行造一层 `self: "Store"` 的 TYPE_CHECKING 转圈；
#     而退化成「接口层循环调 `delete_dataset`」会让 200 条批量触发 200 次全量落盘
#     （且中途失败留下半删状态）⇒ **显式上调**是这里更小的代价。上一次改动
#     datasets.py 的拆分已把本轮的「大块」按职责搬出去了。
#   · `app/__init__.py` 277 → **281（+4）**：按 app 注册延迟删除队列（import 1 行 +
#     extension 条目 1 行 + 说明注释 2 行）。契约测试靠 `_ctx()["undo"]` 取**各自**
#     实例 ⇒ 必须与 store/engine 同处注册；这 4 行是接线，不是业务逻辑。
#   · `wps/com_guard.py` 513 → **514（+1）**：`a757d31`（W0-3）登记时比实测少记 1 行
#     （HEAD 实测已是 514）⇒ 本轮门禁实测坐实这个**历史少计**，按「顶格相等」
#     回填到实测；不是新增功能、也不是给存量放水。
#
# 【2026-10-30 · W2-3 · §144 行数债轮】**第七拆**：`template_steps.py` 1681 → **166**
#   （-1515）：拆成「门面 + 6 个语义化子模块」，逐模块登记（债不换地方长）：
#     · `template_js_text.py` **209**（6 个 JS 文本/结构助手：`brace_extract` /
#       `_find_block` / `_replace_for_loop` / `dedup_top_functions` /
#       `hoist_nested_functions` / `strip_top_level_module_export`）；
#     · `template_steps_prefill.py` **466**（步骤 01–10：M1 / 预填 / 批量 / 日期表 /
#       速率 / 上次值 / 静默 / 开关缓存）；
#     · `template_steps_detect.py` **326**（步骤 11–18：检测批 / 块头 / 追加 / 过滤 /
#       上提 / 回退 / 静默修复 / 识别）；
#     · `template_steps_writeback.py` **354**（步骤 19–24：净化 / 批量结构 / 兼容助手 /
#       上次快照 / 上次整块 / 预填整块）；
#     · `template_steps_vectorize.py` **180**（步骤 25：速率整块写）；
#     · `template_steps_extras.py` **162**（步骤 26–29：块头回写 / 天气 ×2 / 零参预填）。
#   ⚠ **口径说明**：以上是 **ruff isort（`--select I --fix`）之后的实测值** —— 拆分
#     初稿的导入块有 5 处不合 `combine-as-imports=false`（各差 1 行），门面则少 1 行
#     （合并了同名导入）⇒ 与 §129 轮 `chart_rows.py` 那次同型：**合法 import 形态**
#     决定的差异，按顶格口径回填，不是给存量放水。
#   ⚠ **拆分口径**是「职责」不是「行数」：`template_js_text` 只做 JS 文本操作、不认识
#     任何一步；六个步骤模块**互不 import**（`tests/test_template_steps_split.py` 的
#     AST 判据钉死），只依赖「文本层 + 常量真源」⇒ 依赖是 DAG（门面是唯一根）。
#   ⚠ **门面 166 行不再含任何 def**（只有 import + 编排表 `_PATCH_STEPS`）——
#     所以 `verify_exe_pyz.py` 的**新鲜度清单必须登记六个子模块**（只登记门面 =
#     对「改了子模块却忘了重建 exe」恒绿）。
#   ⚠ **等价判据**（纯搬移，判定/注入文本/顺序逐字未改）：
#     黄金基线 `tools/_golden_patch_macro.py check`（3 样本 × pass1/pass2，输出 JS
#     sha256 + report 逐键全等）+ `test_template_macro.py` 43 例 + 新增结构契约
#     （顺序冻结 / 同一对象再导出 / 依赖单向）。
#   ⇒ 七个受管文件的预算合计 = 166 + 209 + 466 + 326 + 354 + 180 + 162 = **1863 行**
#     （拆分前单文件 1681 行 —— 拆分后总量**更大**，因为各模块自带 docstring 与
#     导入块；本闸管的是**每个文件不许长**，不是总量）。
#
# 【2026-10-30 · W2-3③ · §144 **web 侧**服务层正式化】三处下调 + 两个新登记，
#   全部 = 本轮实测（**零上调**，符合「先拆分、再登记预算」）：
#   · `api/system.py` 919 → **413**：维护动作（不可逆端点：清空 / 恢复 / 清理）
#     搬到新模块 `api/maintenance.py` **370**、台账导入（不可信客户文件解析、
#     公式注入防线）搬到新模块 `api/ledger.py` **179**。**纯搬移**：路由路径、
#     错误文案、审计事件名逐字未改 ⇒ 契约 640 例全绿即为等价判据。
#     ⚠ `ledger.py` 179 < 250 ⇒ 不登记；它跨过 250 时由**自动发现**判据咬住。
#   · `api/tasks.py` 410 → **225**：建任务编排整块下沉到 `services/tasks.py`
#     **251** ⇒ 路由只剩「取 body → 调服务 → 异常映射回 HTTP 状态码」。
#     ⚠ `services/tasks.py` 251 **恰好越过 250 登记线 ⇒ 必须登记**（否则下一次
#     往里加代码就无人管）；`params.py` **197** 与 `services/__init__.py` **10**
#     在线下，不登记（同 `ledger.py` 口径）。
#   · `api/common.py` 349 → **186**：参数归一（token→ptype/label 映射 /
#     `_clean_run_params` / `_clean_random_params`）搬到新模块 `params.py` **197**。
#     为什么**必须**搬而不是留在 common：服务层 `services/tasks.py` 要用它，而
#     「服务层 import 接口层」= 分层倒挂（services 不得依赖 Flask 形状层）。
#     ⚠ 两个清洗函数**必须同模块**：契约自检按模块属性打桩 `_clean_random_params`
#     并期望 `_clean_run_params` 看见它 —— 拆到两个模块会让打桩失效 ⇒ 自检变恒绿。
#   ⚠ 合计：拆分前 system 919 + tasks 410 + common 349 = **1678 行**；拆分后
#     413 + 370 + 179 + 225 + 251 + 197 + 10 = **1645 行**（少 33 行）。
#
# 【2026-10-30 · W2-5④ · §146 **崩溃回路下沉**】`api/maintenance.py` 370 → **373**：
#   W2-5 给 maintenance 加了「启动扫描 + 按内容判别真崩 vs 启动占位」后涨到 **525**、
#   撞穿预算（本闸判红，连带 `test_ci_only_guards_locally[超大模块行数预算]` 红）。
#   按本闸「**先做结构拆分**，再显式登记预算」的要求，把崩溃回路整块（`_CRASH_DUMP_RE`
#   / `_bytes_have_crash` / `_dump_has_crash` / `scan_crash_reports` / 启动扫描路由 +
#   新抽的 `collect_crash_dumps`）下沉到新模块 `api/crash.py` **199**；诊断包的崩溃收集
#   改调 `crash.collect_crash_dumps`（与启动扫描**同一谓词**，单一事实源）。
#   · **纯搬移**：路由 `/maintenance/crash-reports`、响应字段、错误文案逐字未改 ⇒
#     契约 656 例全绿即为等价判据（test_crash_reports 的 import 别名随符号归属改指 crash）。
#   · 拆出后 maintenance 实测 **373**（顶格相等）：相对 W2-3③ 的 370 净 **+3** =
#     拆分自身的 docstring 说明（+5）与 `from .crash import` helper（+1）、减去搬走的
#     `import re` / `from datetime import datetime`（-2）及诊断块③瘦身 —— **非功能增长**。
#   ⚠ `crash.py` 199 < 250 ⇒ 不登记（同 `ledger.py` / `params.py` 口径）；跨过 250 时
#     由**自动发现**判据咬住。
#
# 【2026-10-30 · W2-6② · §147 **每日计划任务（F-2）**】新增调度域 + 三处单源接线：
#   · **新模块** `app/scheduler.py` **340**（≥250 ⇒ 必须登记）：每日 HH:MM 调度
#     （惰性 daemon tick / 同日幂等 / 忙即跳过 / 留痕走 _disk_log）+ 设置校验
#     `clean_schedule`。到点**复用** `services.tasks.create_task`（不重写校验链）。
#   · `api/system.py` 413 → **426（+13）**：按本闸「先做结构拆分」要求，把 schedule
#     校验器（约 46 行）**下沉到调度域** `scheduler.clean_schedule`（与触发共用
#     DEFAULT_SCHEDULE/parse_hhmm 单一真源）；本模块只留**薄分派**（白名单 +1 键、
#     import +1、`if "schedule"` 校验分派 + reload 接线 ≈ +13）—— **非功能膨胀**，
#     而是新增一个设置字段在 HTTP 层不可省的接线（验证器本体已搬走）。
#   · `store.py` 1060 → **1064（+4）**：`_empty()` 引用 `DEFAULT_SCHEDULE` 单源
#     （import +1 / 默认键 +1 / 说明注释 +2）—— 不在两处各抄一份字面量。
#   · `app/__init__.py` 281 → **289（+8）**：按 app 注册 Scheduler（import +1 /
#     局部变量 + ctx 装配 + reload +3 / 惰性起线程说明注释 +3 / 空行 +1）。
#   ⚠ 契约 656 → **675（+19，test_schedule.py）** 全绿即为等价判据；调度语义
#     （到点/幂等/忙跳过/补跑/跨日/校验/线程生命周期）由确定性时钟注入钉死。
#
# 【2026-10-31 · W1-2 · §149 **自动更新（F-1）**】两个新模块**首登**：
#   · `app/updates.py` **350**：清单抓取/校验（schema、版本号、URL 白名单、SHA256、
#     大小上限）+ 版本比较 + 配置快照。**只读网络、不落盘** ⇒ 低风险半步；
#   · `app/updates_download.py` **412**：下载/暂存/双验（SHA256 + Authenticode 指纹）
#     + 退出安装。**写盘 + 起进程** ⇒ 高风险半边，独立注册以便各自受闸。
#   ⚠ 两者都是**新增职责**（不是从别的模块搬出来）⇒ 预算 = 首登实测值（顶格相等），
#     后续上调必须走「先拆模块」的既有纪律。
#   ⚠ `api/update.py`（82 行）/ `src/monitor_tool/utils/authenticode.py`（116 行）
#     均 < 250 ⇒ 不登记（同 `ledger.py` 口径）；跨过 250 时由自动发现咬住。
#
# 【2026-10-31 · §150 真机升级轮 · **显式上调**（本轮**没有**走「先拆模块」，理由写在下面，
#  不留「注释说过必须拆、结果没人拆也没人说」的缝）】
#   `app/updates_download.py` 412 → **463（+51）**：真机整链跑通后回写的三条缺陷修复
#   （argv 补 `/FORCECLOSEAPPLICATIONS` / 「已交给安装器」的标记**先写后启动** /
#   读·确认·退出**三处过期自愈**）= 代码 +25 行、把真机结论写成规范口径的
#   docstring 与行内注释 +26 行。
#   ⚠ **为什么不拆**（三点都要成立才算数，任一条将来变了就得重估）：
#     ① **证据形态**：本轮产出是**真机**结论，48 条契约用例钉的是**这份源码形状**
#        （argv 固定列表 / 先写后启动 / 三处自愈）。拆分会让「真机跑过的那份代码」
#        与仓库形态分开 ⇒ 要重新背书得再补一整轮真机升级（构建 A/B + 装 + 清场 ≈ 1 h），
#        本轮的**全部**工时就是那一轮；
#     ② 拆分真正的收益是**去掉三处重复的「暂存版本已过期」判据**（同一语义写三遍 =
#        本仓头号禁忌），那是**重构议题**、不含本轮缺陷 ⇒ 已登记为后续候选
#        （TODO **C-8**：下次要动这个文件时**先拆再写**，并把判据收成单源）；
#     ③ 顶格相等口径**不变**：463 = 本轮实测，**零余量** ⇒ 下次再涨仍必须先拆或再显式改字典。
#   ⚠ 本条**修订**上一条 §149 注释里那句「后续上调必须走先拆模块」的口径：纪律仍在，
#     但补上「例外要走显式登记 + 理由 + 把拆分本身挂账」这条出路（与 W0-3 `datasets.py`
#     的既有先例同一路数，不是给存量放水）。
#   【2026-11-02 · §168 · 上面 ② 那笔挂账的债**本轮还了**（C-8）】
#     `app/updates_staging.py`（**171** 行，< 250 ⇒ 按 `ledger.py` 同口径**不登记**）接走
#     「暂存记录层」：`pending.json` 的读 / 原子写 / 路径 / 文件名合法性 / 撤销，以及
#     **唯一一处**「这条记录还作不作数」的比较（`staleness_of` 返回**三态**）；
#     `app/updates_download.py` **463 → 428**（**同名再导出** ⇒ `api/update.py`、
#     `web/desktop_shell.py` 与两侧测试零改动）。③ 那条「顶格相等」口径不变：425 = 本轮实测。
#     ⚠ 三处调用点对「版本号读不出来」的处理**故意不同**（读侧照实暴露 / 确认侧原样抛
#       = fail-closed / 退出侧交给装机前双验）：差异留在调用点、比较收成一处 —— 重复最坏的
#       地方正是让**有意的**差异看起来像手滑。
#     🔴 拆分第一版曾让**三条既有契约用例同时变红**，原因不是逻辑错：它们靠给
#       `updates_download.current_version` 打桩来模拟「安装器已装好、本进程被强杀」，
#       比较一搬进新层 ⇒ **注入点跟着搬走了**。⇒ 修法是把运行版本改成**调用方显式交出的
#       入参**（`staleness_of(data, current)`）。「拆分不许挪走注入点」记在这儿，给下一个拆的人看。

# 【2026-12-26 · C-1 桌面端日志全量收敛】17 个受管模块各 +1/+2 行：新增
#   ``from monitor_tool.utils.applog import app_logger``（或 ruff I 排序后的导入行）
#   与 ``point_scan.py`` stderr 分支拆两行的 ``extra`` 参数；print→logger 本体逐行等量替换。
#   属显式变更（非隐式上调），逐项预算同步为当轮实测。
BUDGETS = {
    # 【§478 · G-4①】模板预检（宏部件 / 报警阈值对账 / 缺表）：登记当轮实测 286，**零上调**（初版 302，删掉与 K12 硬闸重复的宏部件检查后收紧）。
    # 体量的大头是三层 docstring（与 template_contract 的分工、三条边界、"读不到不阻断"的由来），
    # 每一段都是踩过之后的结论（首次接线把 error 判在"打不开"上 ⇒ 12 个假夹具用例当场全红）。
    # 【§492】286 → **257**：`read_alarm_thresholds` 下沉到 `alarm_check.py`、半参数化扫描下沉到 `half_param_scan.py`；预检本体只留薄包装与记账（棘轮只减不增）
    # 2026-12-26 A-2 缺口补齐（用户授权「补缺口并只读验证」，仍不接生产开关）：
    # 块表头行/文本日期表头归一化/表过滤判定进入计划层 ⇒ 新建登记并顶格锁实测 322。
    # 2026-12-27 336⇒349（+13 净值；与并发注释精简后 349）：与 MF_FixRateFormula 的
    #   headerRows 逐条件对齐（块头目标判据 / 行1范围无条件写时间与上次X / 数据行才补
    #   本次X与速率）；真机两臂暴露行24/47 差异后修正，计划 1919⇒1931 格差异 0。
    #   已评估拆分：逻辑同一函数且行数 <250 不拆，显式上调并留证。
    os.path.join("src", "monitor_tool", "core", "formula_write_plan.py"): 349,
    os.path.join("src", "monitor_tool", "core", "template_precheck.py"): 255,
    # 【2026-12-11 · F1-3】361⇒**367**（+6）：恢复前 zip 完整性校验的**接线**（校验本体已下沉
    #   `core/auto_backup.py::assert_backup_zip_intact`，本模块只留调用 + 两行归因）。
    #   同时把写前备份的导入从 macro_patch 改到新模块（单向依赖）。实施计划步骤 10。
    os.path.join("src", "monitor_tool", "core", "backup.py"): 367,
    os.path.join("src", "monitor_tool", "core", "block_header.py"): 167,
    os.path.join("src", "monitor_tool", "core", "chart_rows.py"): 251,
    # §186：日期⇄序列号搬去 `core/date_conv.py`（单源）⇒ 238 → 195（**调小**，锁住瘦身）
    os.path.join("src", "monitor_tool", "core", "column_insert.py"): 194,
    os.path.join("src", "monitor_tool", "core", "column_prefill.py"): 264,
    os.path.join("src", "monitor_tool", "core", "com_support.py"): 263,
    os.path.join("src", "monitor_tool", "core", "config_validate.py"): 326,  # 2026-11-16 287⇒311（+24）⇒**322**（+11：真机双限差套件抓出的口径修正——限差 >=0（0 合法，E2E 用它验证全夹）、步长 >0，拆成 _limit_tokens/_step_tokens 两口径并写明为何不能照抄逐点路径的 >0；加一条判据钉住「限差=0 合法」。原始需求在 code-review-param-integrity-2026-10-17.md 第2项）：表级限差/步长值域校验（_positive_tokens 从 _KIND_PARAMS 的 label 取「限差/步长」token，CorrectionStep=0 ⇒ CEILING(x,0)=0 静默失效、MaxDeviation<0 ⇒ 整表拉向 0）；口径与逐点 point_params._check_spec 严格 >0 一致，判据见 tests/test_run_core_pure.py 两条，变异实证注入去校验判红、还原复绿
    os.path.join("src", "monitor_tool", "core", "constants.py"): 356,
    os.path.join("src", "monitor_tool", "core", "dual_track.py"): 420,
    os.path.join("src", "monitor_tool", "core", "limit_judge.py"): 494,   # 2026-12-30 A4b：公式解析抽到 limit_parse.py（787⇒494）
    os.path.join("src", "monitor_tool", "core", "limit_parse.py"): 308,   # A4b 新登记（LimitSpec/parse_limit_spec 纯搬移）
    # §294 新建（自动发现规则：≥250 行必须登记）：限差夹取 + 运行前校验 + 留痕
    os.path.join("src", "monitor_tool", "core", "limit_apply.py"): 322,
    # §295 新建（自动发现规则）：逐测点参数（识别 / CSV 往返 / 配错即拒 / 行号漂移核对）
    # §385 314⇒323（+9）：NaN/inf 的 isfinite 防线——`>=`/`<=` 对 NaN 恒 False，
    #   报警线=nan 会绕过全部校验写盘并让超限静默漏检。放在公共校验层一处收口；
    #   9 行是同一函数内紧邻的字段循环 + 理由注释，拆 helper 反增跨模块维护面。
    os.path.join("src", "monitor_tool", "core", "point_params.py"): 323,
    # §295 生效层（逐点参数注入求值与夹取）
    os.path.join("src", "monitor_tool", "core", "point_effect.py"): 299,
    # §295 界面/接口的扫描与分组口径（openpyxl 适配 + 整簿扫描）
    os.path.join("src", "monitor_tool", "core", "point_scan.py"): 315,
    # §295 逐测点参数接口（HTTP 适配 + 落盘原子化）
    # §385 242⇒250（+8）：import math + JSON NaN/Infinity 入口拦截（Python json 默认接受，
    #   float() 不抛异常）；与 core 防线纵深，8 行就在解析循环内、拆开反而不读。
    os.path.join("web", "backend", "app", "api", "points.py"): 250,
    # 【2026-12-11 · F1-2/F1-4/行数债拆】604⇒**514**（-90）：备份创建/轮转/预运行快照整体
    #   搬到 `core/auto_backup.py`（只搬不改），本模块只留再导出 ⇒ 棘轮**调小**锁住瘦身。
    os.path.join("src", "monitor_tool", "core", "macro_patch.py"): 473,
    os.path.join("src", "monitor_tool", "core", "module_autofill.py"): 491,   # 2026-12-30 A4b：内容指纹/XML 读取 helper 抽到 weather_sheet_probe.py（849⇒679）
    os.path.join("src", "monitor_tool", "core", "weather_sheet_probe.py"): 199,
    os.path.join("src", "monitor_tool", "core", "autofill_xml.py"): 210,   # 2026-12-31 A4f 新登记（XML 写回/改名）   # A4b 新登记（纯搬移）
    os.path.join("src", "monitor_tool", "core", "random_inject.py"): 308,   # 2026-12-30 A4c：值域/输入归一/块参数健全性抽到 random_param_domain.py（1323⇒971）
    os.path.join("src", "monitor_tool", "core", "random_inject_detect.py"): 334,   # 2026-12-31 A4t 新登记（识别层）
    os.path.join("src", "monitor_tool", "core", "random_inject_plan.py"): 409,   # 2026-12-31 A4t 新登记（计划层）
    os.path.join("src", "monitor_tool", "core", "random_param_domain.py"): 406,   # A4c 新登记（值域四层函数 + 读路径降级闸门）  # 2026-11-16 1301⇒**1322**（+21）：参数写回跟随每表开关（产品拍板）——_plan_random_writes/_from_disk/write_in_session 各加可选 sheet_values；关掉的表不写、未登记表按 on（与 run_session 的 get(n,True) 同口径）；不传时**连参数都不出现**（兼容 11 处旧 lambda 桩）+ 判据 4 条，变异实证注入去过滤判红、还原复绿
    # 【2026-12-11 · F1-1′】662⇒**677**（+15）：对账新增「推进量」维度必需的三个接点
    #   （pre_last_date / not_advanced 字段、ok、参数、组装调用）。采集/口径/文案已分别拆到
    #   `readback_pre.py` / `readback_advance.py`；剩余净增是字段与接线本身。实施计划步骤 12。
    os.path.join("src", "monitor_tool", "core", "readback.py"): 498,
    os.path.join("src", "monitor_tool", "core", "readback_models.py"): 202,   # 2026-12-31 A4g 新登记（表头解析/报告模型）
    os.path.join("src", "monitor_tool", "core", "rerun_period.py"): 463,
    # 2026-12-25 目标轮 1143⇒1176（+33）：开簿前宏重打遇占用跳过 + 自动填充前模板已在 WPS 打开跳过 + start_app 后异常统一 _wind_down 清理（接线与注释）
    # 2026-12-27 1177⇒1252（+75）：竞品探测收紧为核对 LocalServer32 真实 EXCEL.EXE 路径
    #   （拒 WPS 抢注 Excel.Application 指向 et.exe）；纯注册表读取、无新依赖/无新模块。
    os.path.join("src", "monitor_tool", "core", "run_core.py"): 493,   # 【A-37 · WP-07（2026-12-28）】拆分 run_core（406→~120 行，7 个 helper）：净 -10 行（重排注释），预算随实测下调 1252⇒1242   # 【2026-12-11 · F1-1′】1133⇒1143（+10）：宏前日期值基线的一处接线（ctx 槽位 + 采集调用 + import）；采集本体在 readback_pre.py。 # §257 1118⇒1122：装配处多传一个注入回调 + 注释（A-29② 接线；数字取守卫打印的实测）；2026-11-16 1122⇒**1133**（+11）：_inject_random_values 两处调用按条件传 sheet_values（关掉的表不写随机参数，口径与 _readback_target_names 一致）+ 注释
    os.path.join("src", "monitor_tool", "core", "run_core_env.py"): 274,   # 2026-12-31 A4x 新登记（环境/注册表探测）
    os.path.join("src", "monitor_tool", "core", "run_core_context.py"): 391,   # 2026-12-31 A4x 新登记（RunHooks/_RunContext）
    os.path.join("src", "monitor_tool", "core", "run_core_prep.py"): 457,   # 2026-12-31 A4x 新登记（运行前准备）
    # 【§297 413 ⇒ 309】把 `summary_lines()` 整体拆到 `core/run_result_summary.py`
    #   （U-1 需要加「PDF 路径逐行进摘要」；摘要是只读展示逻辑，与数据契约无耦合）。
    #   ⇒ 模块回到 309，预算**顶格锁到实测**。
    # 【2026-12-11 · F1-5′】309⇒**316**（+7）：新增 `backup_warnings` 用户可见通道字段。
    #   与 template_warnings 分列（语义不同）；写前备份失败的摘要消费在 run_result_summary。
    os.path.join("src", "monitor_tool", "core", "run_result.py"): 316,
    # §186：`_refresh_weather_for_round` 改成「先对齐上游格、再退回直写」（A-17 修法）
    # §189：退回直写那支补「**被覆盖的公式要留痕 + 告诉用户怎么还原**」（A-17 剩余②）
    #       ⇒ 显式上调 529 → 541（+12：一段日志与一句用户提示；不新增分支、不改控制流。
    #       这一档增长没有可拆的结构 —— 要搬的就是"日志文案"本身，搬出去反而让调用点更难读）
    # §518：541 → 549（+8）：A-28 剩余边界接线。失败缓存识别/JSON 判定/COM 删除已整体
    #       下沉到新模块 core/weather_cache.py（127 行），本模块只留 import + 一次调用 + 留痕。
    # 【2026-12-11 · F1-5′】549⇒**561**（+12）：逐轮预运行/中间落盘两条备份失败告警进
    #   `backup_warnings`（与单趟同口径；print 通道保留）。实施计划步骤 8。
    # 2026-12-25 目标轮 561⇒590（+29）：逐轮非超时异常转 fatal_err + 中间落盘前后恢复/还原 SILENT_MODE（接线与注释）
    os.path.join("src", "monitor_tool", "core", "run_rounds.py"): 499,
    os.path.join("src", "monitor_tool", "core", "run_session.py"): 449,  # 【A-37 · WP-07（2026-12-28）】_prepare_execution（205 行）拆 3 个 helper：+17 行（helper docstring/return），预算顶格重标 1101⇒1118  # 【2026-12-11 · F1-5′/F1-1′】1093⇒1100（+7）：备份失败进 backup_warnings(2)+对账传 pre_last_dates(1)+import(1)+注释(3)。 # §300 1069→1084（+15）：A 档 1 import + 3 打点；C2 助手与 4 处接线；ruff I001 排序 +1；§317 1084→1088（+4 = 1 import + 1 取分 + 2 注释）：_prepare_execution 内同一工作簿原被全表枚举 6 遍（S5 三遍 + S5d build_view 三遍），改为一份 score_sheets 快照跨 S5/S5d 复用 ⇒ 6 遍降 2 遍；判据见 tests/test_template_recog_bulk.py 的 prepare_chain 用例。⚠ 加代码前已尽量压注释（首版 +6），若后续还要在此模块加分叉，应先做结构拆分而不是再上调；§337 1088⇒**1093**（+5）：S5 取分时一并收集 `_scores_failed`（1 行）+ build_view 传 `failed`（1 行）+ 3 行注释，与 template_recog 同批省掉 S5d 那次重复实算
    os.path.join("src", "monitor_tool", "core", "run_session_diag.py"): 272,   # 2026-12-31 A4w 新登记（诊断层）
    os.path.join("src", "monitor_tool", "core", "run_session_finish.py"): 470,   # 2026-12-31 A4w 新登记（收尾层）
    os.path.join("src", "monitor_tool", "core", "run_shift.py"): 376,   # 2026-12-31 A4i 658→313：预平移纯判定/列读写抽到 run_shift_plan.py（374）
    os.path.join("src", "monitor_tool", "core", "run_shift_plan.py"): 309,   # 2026-12-31 A4i 新登记
    # §186：单趟宏后新增「对齐取数日期 + 重取天气」一步（编排已搬去 weather_align.py，
    #       这里只剩调用与闭包）⇒ 显式上调 525 → 553（先拆分、后上调）
    os.path.join("src", "monitor_tool", "core", "run_single.py"): 460,   # 【A-37 · WP-07（2026-12-28）】_run_single（268 行）拆 5 个 helper：+27 行（docstring/return），预算顶格重标 512⇒539   # §300 482→502（+20）：A 档 1 import + 11 打点（不碰 _StageTimer ⇒ stdout 逐字不变）；B2/C4-a 宏边界两处缓存失效接线。§293 588⇒482（**瘦身**）：宏后天气整段（对齐→接管→回写→复核→回落，126 行）整体下沉到新模块 core/weather_post.py，判定链改成可单测的纯函数 weather_refresh_decision + 一次 run_post_macro_weather 调用。§292 584⇒588：宏后接入 P1 公式接管（+4 行 = 1 import + 1 注释 + 1 调用 + 1 空行）。§257 553⇒584：宏后插入天气接管段（默认不注入则不执行）（A-29② 接线；数字取守卫打印的实测）
    # 【§212】945 ⇒ 957：并入抽样内核的变异判据时，`postfix()` 的 `while accept_op("%") is not None`
    #   被改成**有界推进**（+3 行循环本体 ‖ +12 行说明）。不改的代价：那一形的退出判据被写反时
    #   既不消费 token 也不退出 ⇒ 变异体只能撞 `_TIMEOUT` 记成 `timeout`，而基线要求 error/timeout=0
    #   ⇒ 这一行的判别力**永远量不到**（`core/sampling.py` 也并不进试点）。既无新算法也无新分支
    #   ⇒ 本轮不为此拆 945 行的递归下降解析器（拆分会新增 import 面与回归面，与度量改动不同批做）；
    #   真要瘦身 = 独立一轮，按本文件头那句"先拆分、再上调"的顺序来。
    os.path.join("src", "monitor_tool", "core", "sampling.py"): 100,
    os.path.join("src", "monitor_tool", "core", "sampling_eval.py"): 431,   # 2026-12-31 A4r 新登记（求值内核）
    os.path.join("src", "monitor_tool", "core", "sampling_parser.py"): 286,   # 2026-12-31 A4r 新登记（词法/语法解析）
    os.path.join("src", "monitor_tool", "core", "sampling_apply.py"): 497,  # §300 C1 485→497（+12）：判定链已下沉 core/merge_probe.py，这里只留 2 import + 4 行接线 + 4 行薄 wrapper
    # §329 394⇒457（+63）：有效数据行过滤（防幻影 UsedRange 把 RAND 值写进空行）。
    #   row_filter 默认 None ⇒ 既有调用方/判据逐字不变；方向标签行不算数据行；fail-open 保真数据。
    os.path.join("src", "monitor_tool", "core", "sampling_plan.py"): 457,
    os.path.join("src", "monitor_tool", "core", "sampling_wiring.py"): 425,  # §300 C4-a 402→425（+23）：生成列定位缓存 + 把原定位逻辑原样抽成 _locate_source_column（严格等价）
    os.path.join("src", "monitor_tool", "core", "sheet_profile.py"): 351,
    os.path.join("src", "monitor_tool", "core", "sheet_sync.py"): 437,
    os.path.join("src", "monitor_tool", "core", "template_health.py"): 275,
    os.path.join("src", "monitor_tool", "core", "template_js_text.py"): 209,
    os.path.join("src", "monitor_tool", "core", "template_patch.py"): 448,   # 2026-12-31 A4d：bin 编解码/外壳重建抽到 template_bin.py（924⇒875）
    os.path.join("src", "monitor_tool", "core", "template_patch_ops.py"): 486,   # 2026-12-31 A4q 新登记（donor 注入/关系修复/verify/upgrade）
    os.path.join("src", "monitor_tool", "core", "template_bin.py"): 69,   # A4d 新登记（JDEData.bin 编解码纯函数）
    os.path.join("src", "monitor_tool", "core", "template_patch_jsa.py"): 216,
    os.path.join("src", "monitor_tool", "core", "template_recog.py"): 478,   # §316 666⇒706：新增 score_sheets 一次遍历打两类指纹 + 5 个探测函数加可选 scores 参数，消除 config_io 读/存配置的重复全表打分（3 遍⇒1 遍）；数字取守卫打印的实测；§318 706⇒721（+15）：_UNSET 哨兵区分「调用方没传」与「已探测、结论是没有」（此前共用 None ⇒ 无天气表的模板白跑 3 遍全表枚举）+ 回退表名从分数快照取（不再 _all_names 再枚举一遍）+ detect_data_sheets 文档；⚠ 本模块已连续两轮顶格，下一轮应先做结构拆分（指纹层下沉独立模块）再谈加代码；§320 721⇒**580**（-141，**下调**）：指纹读取层（COM 块规范化 / 单元格取值 / _col_a_sig / _config_hits / _weather_hits + 两个常量）整体下沉到新模块 `core/template_fingerprint.py`（190 行 < 250 免登记）；`_iter_sheets` 与 `_is_config_sheet`/`_is_weather_sheet` 薄壳**留在本模块**以保住既有 monkeypatch 语义（判据 patch 的是 template_recog._config_hits 这个绑定）；§337 580⇒**623**（+43）：`score_sheets` 加可选出参 `failed_out`（收集打分抛错的表名，返回值契约零变化）+ `detect_data_sheets` 加可选 `scores`/`failed`（吃快照省掉一次全表实算，failed 表仍抛错、没给 failed 时**回落实算**的 fail-closed）+ `_MIN_HITS` 常量把「实算」与「用分数判定」两条路径的阈值收成单源。实测 A/B（判定逐字相同）：10 表真模板 519⇒**285ms**（−45%）、3 表汇总表 249⇒**88ms**（−65%）；6 条判据并入 test_template_recog_bulk.py，两处变异各判红 2 条、字节级还原复绿
    # §330 166⇒175（+9）：新增补丁步 30 的 import 块(5)与编排表条目(5)。
    #   **已先做结构拆分**：步骤本体/标记/JS 全在新模块
    #   `template_steps_prefill_rows.py`（85 行，<250 免登记）。
    # 2026-12-27 175⇒178（+3）：A-2 接入补丁步 31 的 import(1) 与编排表条目(1)以及
    #   多出的分组行(1)；步骤本体在 `template_steps_extras.py`（预算内）⇒ 只加门面接线。
    os.path.join("src", "monitor_tool", "core", "template_steps.py"): 178,
    os.path.join("src", "monitor_tool", "core", "template_steps_detect.py"): 326,
    os.path.join("src", "monitor_tool", "core", "template_steps_extras.py"): 201,
    os.path.join("src", "monitor_tool", "core", "template_steps_prefill.py"): 466,
    os.path.join("src", "monitor_tool", "core", "template_steps_vectorize.py"): 180,
    os.path.join("src", "monitor_tool", "core", "template_steps_writeback.py"): 354,
    os.path.join("src", "monitor_tool", "core", "template_vba.py"): 951,
    # §186：`set_weather_date` 改「写整数序列号 + 补格式」并抽出 `date_column_index`（单源）
    # §189：直写前把**日期格原有的公式**抄进返回值（`overwrote_formula` / `overwrote_at`），
    #       让"链认不出 ⇒ 覆盖递推"这笔代价可审计、可还原（A-17 剩余②）
    #       ⇒ 显式上调 560 → 580（+20：4 行取证读 + 16 行**为什么不"写完自动还原"**的推导——
    #       那 16 行是本轮唯一的新知识，搬进 docstring 才有机会被下一个想还原的人读到；
    #       真正搬得动的候选是 `weather_*` 那族判据（约 150 行、无 COM 依赖），已登记日后可选）
    os.path.join("src", "monitor_tool", "core", "weather_sync.py"): 476,   # 2026-12-31 A4h 608→476：结论判定/用户文案/日期列 helper 抽到 weather_verdict.py（155 行，<250 免登记）
    # §186 **新登记**：A-17 修法的全部实现（链解析 / 对齐 / 编排 / 本期日期）
    os.path.join("src", "monitor_tool", "core", "weather_align.py"): 394,   # §293 392⇒394：`refresh=None` 这一形态要能被文案说清（"取数交由软件侧接管"），否则日志与实际动作相反；决策函数本身已搬去 core/weather_post.py（本文件净增 2 行）
    # 【§297 302 ⇒ 226】调色板数据面拆到 `ui/palette.py`（U-2/U-5 的设计令牌
    #   不再顶预算）；`theme` 模块 re-export `PALETTES`，消费方零改动。
    os.path.join("src", "monitor_tool", "ui", "theme.py"): 226,
    os.path.join("src", "monitor_tool", "utils", "log.py"): 391,   # 2026-12-29 审阅 OPS-11 377→391（+14）：enable_crash_dump 增 _prune_crash_dumps（保留最近 20 份 crash-*.log）
    os.path.join("src", "monitor_tool", "wps", "job_tree.py"): 306,   # 2026-12-29 审阅 SEC-03 295⇒306（+11）：新增 _system32_exe 绝对路径解析（防当前目录同名 exe 劫持 PATH 搜索）   # §375 新建：M1-a 路径1 WPS 家族进程树 Job 管控。双来源枚举交叉核对（tasklist CSV 精确 PID + Get-Process，fail-closed）+ 白名单 + flag 闸 + assign/kill + 离线判别力自检（合成进程，不碰真 WPS）；295 行含大段风险说明、docstring 与自检样本
    # 2026-12-25 目标轮 571⇒607（+36）：进程级卡死 worker 登记表（stuck_workers / has_stuck_worker）+ 超时分支登记（接线与注释）
    os.path.join("src", "monitor_tool", "wps", "com_guard.py"): 477,   # 2026-12-29 审阅 DEV-01 607⇒605（-2）：_env_timeout 改复用 env_finite_float 单一口径   # §369 514⇒559（+45）：S4「降级必须在任务事件流可见」的判定侧；§375 559⇒571（+12）：M1-a 超时清场接线 —— lazy import job_tree.kill_wps_tree + on_kill 落盘 + try 兜底（不阻断原 ComCallTimeout）；flag 闸在 job_tree 内部，默认关、行为零变化
    os.path.join("src", "monitor_tool", "wps", "wps_com.py"): 271,
    os.path.join("src", "monitor_tool", "wps", "wps_pdf.py"): 318,  # §300 C3 948→957（+9）：稳定判据超时即 False + 有效性与步长开关
    os.path.join("src", "monitor_tool", "wps", "wps_pdf_uia.py"): 383,   # 2026-12-31 A4v 新登记（UIA/窗口交互层）
    os.path.join("src", "monitor_tool", "wps", "wps_pdf_files.py"): 323,   # 2026-12-31 A4v 新登记（对话框/文件校验层）
    os.path.join("src", "monitor_tool", "wps", "wps_registry.py"): 407,
    os.path.join("src", "monitor_tool", "wps", "wps_window.py"): 489,   # 2026-12-31 A4d：deadline 常量/纯函数抽到 wps_deadline.py（988⇒924）
    os.path.join("src", "monitor_tool", "wps", "wps_window_ui.py"): 479,   # 2026-12-31 A4u 新登记（窗口枚举/弹窗识别/点击层）
    os.path.join("src", "monitor_tool", "wps", "wps_deadline.py"): 85,   # A4d 新登记（看门狗时限纯函数）
    os.path.join("web", "backend", "app", "__init__.py"): 358,   # 2026-12-29 审阅 SEC-06 339⇒358（+19）：新增 _asset_authorized；静态资源路由与 /healthz 纳入 token 守卫   # §538 WP-15：334⇒339（+5）—— `_build_csp` 冻结态不回退 unsafe-inline（新增 frozen 参数/分支 + docstring 口径）；见 docs/OPERATIONS 与开发日志 §538   # §369 289⇒328（+39）：S3 的两道闸（loopback_only 来源判定 + 到期时标判定，各含 docstring 与注释）；判定函数本身 ~6 行，其余是「为什么是开关而不是一律回环」的口径说明；2026-12-16 328⇒327：SPA 静态路由下沉 http_tuning（净瘦身 1 行），预算同步下调；2026-12-25 多轮审查轮 327⇒334（+7）：一次性 bootstrap 令牌消费加锁（import + 扩展槽 + 路由内 with 包住消费 + 理由注释）
    # 2026-12-25 目标轮 186⇒201（+15）：_inside_upload_dir 解析后上传目录边界 helper（替代字符串前缀 in parents）
    os.path.join("web", "backend", "app", "api", "common.py"): 201,
    # 2026-12-25 目标轮 449⇒458（+9）：上传边界改调 common._inside_upload_dir（ruff I001 要求的多行导入格式）
    os.path.join("web", "backend", "app", "api", "datasets.py"): 468,   # 2026-12-29 审阅 SEC-12 458⇒468（+10）：新增 Windows 保留设备名拒绝（CON/NUL/COM1…）
    os.path.join("web", "backend", "app", "api", "maintenance.py"): 405,   # §313 373⇒380：prune 攒 patch 一次批量落盘（+4 行理由注释、+2 行 patches、+1 行 if）；数字取守卫打印的实测；2026-12-25 审查轮 380⇒405（+25）：诊断包审计任务数 int 修复 + 结构化脱敏 helper 与 settings/notes 接线 + 恢复后孤儿任务收敛接线；新行均有契约用例
    # 2026-12-25 目标轮 426⇒433（+7）：schedule 改写走 store.update_schedule 原子合并 + 校验错误映射
    os.path.join("web", "backend", "app", "api", "system.py"): 492,   # 2026-12-29 审阅 OPS-11/PROD-09 471→492（+21）：/health 增 storeWritable/engineMode；_build_version + system/info buildVersion   # 2026-12-29 审阅 SEC-05 433⇒471（+38）：新增 _forbidden_root_reason 拒绝盘符根/系统目录进 pathRoots
    # 2026-12-25 目标轮 225⇒259（+34）：历史事件流并发订阅配额（上限 8 的计数/锁/释放）+ 历史回放按 seq 排序
    os.path.join("web", "backend", "app", "api", "tasks.py"): 267,   # 2026-12-29 审阅 SEC-08 259⇒267（+8）：下载前按 pathguard.output_roots 复验允许根
    # 2026-12-25 目标轮 251⇒293（+42）：ENGINE_COM 卡死 worker 409 拦截 + 规范化路径持久化 + runtime 创建/启动纳入建任务闸并失败回滚
    os.path.join("web", "backend", "app", "services", "tasks.py"): 331,  # 【A-37 · WP-07（2026-12-28）】create_task（234 行）拆 8 个 helper：+38 行（docstring/return），预算顶格重标 293⇒331
    # 2026-12-25 目标轮 642⇒651（+9）：restore / undo 的 FileBusy / RuntimeError 映射为 409
    # 2026-12-26 C-3/E14 收口：矩阵预览扫描/取值纯函数迁到 app/matrix_preview.py（107 行）
    # ⇒ templates.py 651⇒626（表头解析留在本模块以保住既有惰性导入登记面；预算锁住瘦身）
    os.path.join("web", "backend", "app", "api", "templates.py"): 458,   # 2026-12-31 A4j：矩阵解析/扫描/载荷抽到 template_matrix.py（541⇒458）；A4d：_scan_preview_window 抽到 template_preview.py（629⇒541）
    os.path.join("web", "backend", "app", "template_preview.py"): 98,   # A4d 新登记（窗口化预览扫描纯函数）
    os.path.join("web", "backend", "app", "config.py"): 290,   # 2026-12-16 287⇒290：环境变量解析护栏下沉 env_guard（+2 import、+1 空行），预算同步上调
    # 2026-12-25 目标轮 1489⇒1514（+25）：_env_float 非正值回退默认 + 执行前 pathguard 允许根复检 + 规范化路径写回
    os.path.join("web", "backend", "app", "engine.py"): 484,   # 2026-12-30 A1/A4 架构拆分：_RunLogTee/_TeeRouter/_TEE→engine_log、TaskRuntime 三块→engine_probe/com/sim、RuntimeRegistry→engine_registry（1362⇒806⇒694）；新模块单独登记预算
    os.path.join("web", "backend", "app", "engine_runtime.py"): 253,   # 2026-12-31 A4p 新登记（事件流/SSE/心跳 mixin）
    os.path.join("web", "backend", "app", "engine_log.py"): 200,   # 2026-12-30 A1 新登记（stdout 日志路由，纯搬移）
    os.path.join("web", "backend", "app", "engine_probe.py"): 176,   # 2026-12-30 TaskRuntime 拆分（策略/常量/探测）
    os.path.join("web", "backend", "app", "engine_com.py"): 318,   # 2026-12-30 TaskRuntime 拆分（COM 路径混入）
    os.path.join("web", "backend", "app", "engine_registry.py"): 134,   # 2026-12-30 A4 新登记（RuntimeRegistry 混入/提取）
    os.path.join("web", "backend", "app", "engine_sim.py"): 147,   # 2026-12-30 TaskRuntime 拆分（沙箱路径混入）   # 2026-12-29 审阅 DEV-01 1557⇒1545（-12）：_env_float 与 _run_simulated 的 env 解析改复用 env_finite_float 单一口径   # 【A-37 · WP-07（2026-12-28）】_run_com（229 行）拆 5 个 helper + _TeeRouter 去重：+38 行（docstring/return），预算顶格重标 1514⇒1552；两处延迟导入经 ruff I001 多行格式化 +5 行（1552⇒1557）；§257 1471⇒1475（天气接管回调）；§369 1475⇒1479（+4）：S4「COM 降级必须在任务事件流可见」的三处接线 —— attach/detach 各 1 行 + 任务起点 probe 1 行 + 1 行理由注释（判定逻辑全在 com_visibility，引擎只挂线）；2026-12-25 审查轮 1479⇒1489（+10）：_finish 先停并 join 巡检线程再写终态（堵超时覆盖终态竞态），配变异实证新判据   # §257 1471⇒1475（天气接管回调）；§369 1475⇒1479（+4）：S4「COM 降级必须在任务事件流可见」的三处接线 —— attach/detach 各 1 行 + 任务起点 probe 1 行 + 1 行理由注释（判定逻辑全在 com_visibility，引擎只挂线）；2026-12-25 审查轮 1479⇒1489（+10）：_finish 先停并 join 巡检线程再写终态（堵超时覆盖终态竞态），配变异实证新判据
    os.path.join("web", "backend", "app", "instancelock.py"): 287,   # 2026-12-29 审阅 SEC-01 257⇒287（+30）：抽 _load_kernel32() 用 WinDLL(use_last_error=True)+ctypes.get_last_error() 替代 ctypes.windll+GetLastError（错误码被覆盖⇒三态误判）；含 docstring 与 argtypes/restype 声明
    # 2026-12-25 目标轮 356⇒360（+4）：load_workbook 前 xlsx zip 限额预检接线
    # 2026-12-25 目标轮 356⇒360（+4）：zip 限额预检接线；随后 +1 为 ADR-3-lazy 标注 ⇒ 361
    os.path.join("web", "backend", "app", "parser.py"): 361,
    # 2026-12-25 目标轮 252⇒270（+18）：Windows 尾点/尾空格/ADS 组件拒绝与说明
    os.path.join("web", "backend", "app", "pathguard.py"): 270,
    # 2026-12-25 目标轮 340⇒338（-2，净瘦身）：_persist_status 改 store.update_schedule，顶格下调锁住
    os.path.join("web", "backend", "app", "scheduler.py"): 338,
    # 2026-12-25 目标轮 1103⇒1117（+14）：update_schedule 原子读改写落盘方法（与 _persist_status / PATCH settings 共用）
    os.path.join("web", "backend", "app", "store.py"): 498,   # 2026-12-30 A2/A2b 架构拆分：事件分片→event_store.py（1117⇒874），schema/初始状态→store_schema.py 与备份恢复→store_backup.py（874⇒633）；新模块单独登记预算
    os.path.join("web", "backend", "app", "store_schema.py"): 73,   # 2026-12-30 A2b 新登记（now_iso/SCHEMA_VERSION/_DEFAULT_RULES/_empty，纯搬移）
    os.path.join("web", "backend", "app", "store_backup.py"): 221,   # 2026-12-30 A2b 新登记（损坏隔离/滚动快照/health/restore 混入类，纯搬移）
    os.path.join("web", "backend", "app", "event_store.py"): 274,   # 2026-12-30 A2 新登记（事件分片混入类）   # §313 1064⇒1090：新增 update_datasets_bulk（与 delete_datasets 同口径，锁内一次改写 + 一次 _flush）；数字取守卫打印的实测；2026-12-16 1090⇒1073：原子 JSON/拷贝 I/O 抽到 file_io（净瘦身 17 行），预算同步下调；2026-12-25 审查轮 1073⇒1103（+30）：_flush finally 清缓存 / settings 深拷贝 / _update 落盘失败回滚 / restore_backup 归一化与事件缓存对齐 / 事件桶代际校验与 replace 同锁；新行均有回归用例
    os.path.join("web", "backend", "app", "tplconfig.py"): 492,   # 2026-12-31 A4e：纯掩码/字段/开关 helper 抽到 tpl_helpers.py（648⇒492）
    os.path.join("web", "backend", "app", "tpl_helpers.py"): 177,   # A4e 新登记（纯 helper）   # 2026-12-29 审阅 DEV-05 657→648（-9）：_truthy 改委托 core.config_validate 单一实现   # §264 ÒA-30Ó 642⇒645：目录里摘掉「已在别处有专用入口」的字段（登记表与构造函数已抽到新模块 tpl_moved.py ⇒ 结构拆分已做），本文件只多一个 import、一个空行与一个响应键；数字取守卫打印的实测；§318 645⇒654（+9）：_read_recognition 改用 score_sheets 一次打分供三个探测复用 + 传已算好的两个表名 ⇒ 全表遍历 7⇒2 遍、_read_recognition 端到端 672⇒352ms（受控 A/B，输出逐字相同）；§337 654⇒**657**（+3）：`score_sheets(failed_out=...)` 收集打分抛错的表名并交给 `detect_data_sheets(scores=, failed=)`，省掉那一次重复全表实算（与 template_recog 同批，A/B 读数见该行）
    # 2026-12-25 目标轮 298⇒321（+23）：_find_source_record 模板归属校验 + _ensure_template_free 占用检查 + restore/undo 接线
    # 2026-12-25 目标轮 298⇒321（+23）：还原/撤销占用检查接线；随后 +1 为 ADR-3-lazy 标注 ⇒ 322
    os.path.join("web", "backend", "app", "tplops.py"): 322,
    # 2026-12-25 目标轮 350⇒354（+4）：notesUrl 主机白名单校验（fail-closed）
    os.path.join("web", "backend", "app", "updates.py"): 354,
    # 【2026-12-02 · T6】`version.py` 251：版本号单一源（含历次 bump 的来龙去脉注释）。
    # 【2026-12-28 · A-37 发版】2026.12.28 bump 增一行来龙去脉注释 ⇒ 251→252（只加注释；发版列车重建 exe）。
    #   加了两行 bump 说明后跨过 250 阈值 ⇒ 按"顶格不增"登记，只减不增。
    os.path.join("src", "monitor_tool", "utils", "version.py"): 253,   # 2026-12-30 bump 2026.12.30 增一行来龙去脉注释（252→253；发版列车重建 exe）
    # 2026-12-25 目标轮 428⇒429（+1）：cancel_staged 透传 expected
    os.path.join("web", "backend", "app", "updates_download.py"): 429,
    os.path.join("web", "backend", "app", "weather_fetch.py"): 174,   # 2026-12-29 审阅 SEC-07 172⇒173（+1）：load_workbook 前统一 check_zip_limits 预检   # §300 B1 167→172（+5）：openpyxl 改函数内惰性导入 + 4 行理由注释（含 ADR-3-lazy 标记）；§260 首登：240⇒260（保留清单收成唯一真值源 retained_headers + archive 缺项的理由注释）；数字取守卫打印的实测：240⇒260（保留清单收成唯一真值源 retained_headers + archive 缺项的理由注释）；数字取守卫打印的实测
    # 【2026-12-30 A3 前端拆分】显式登记拆出模块（非自动发现树，防债换个文件继续长）：
    os.path.join("web", "frontend", "src", "App.tsx"): 297,
    os.path.join("web", "frontend", "src", "useTaskActions.ts"): 331,
    os.path.join("web", "frontend", "src", "useAppCommands.ts"): 62,
    os.path.join("web", "frontend", "src", "appHooks.ts"): 88,
    os.path.join("web", "frontend", "src", "appPages.tsx"): 90,
    os.path.join("web", "frontend", "src", "useSharedData.ts"): 98,
    # 【2026-12-30 前端组件拆分】图标目录自 ui.tsx 抽出（ui.tsx 再导出，导入面不变）：
    os.path.join("web", "frontend", "src", "components", "ui.tsx"): 371,   # A5：Button/ConfirmDialog/Hint 拆出，ui 再导出
    os.path.join("web", "frontend", "src", "components", "Button.tsx"): 26,
    os.path.join("web", "frontend", "src", "components", "ConfirmDialog.tsx"): 80,
    os.path.join("web", "frontend", "src", "components", "Hint.tsx"): 70,
    # 【2026-12-31 A4e】TemplateConfigPanel 状态机抽成 useTemplateConfigPanel：
    os.path.join("web", "frontend", "src", "components", "TemplateConfigPanel.tsx"): 427,
    os.path.join("web", "frontend", "src", "components", "useTemplateConfigPanel.ts"): 196,
    os.path.join("web", "frontend", "src", "components", "icons.tsx"): 198,
    # 【2026-12-30 前端页面拆分】ImportData.tsx 892→778（参数镜像/模板选中抽成纯 hook）：
    os.path.join("web", "frontend", "src", "pages", "ImportData.tsx"): 495,   # 2026-12-31 A4e：upload/delete/mapping 状态拆 hook（778⇒495）
    os.path.join("web", "frontend", "src", "pages", "useImportUpload.ts"): 199,
    os.path.join("web", "frontend", "src", "pages", "useDatasetDeletion.ts"): 110,
    os.path.join("web", "frontend", "src", "pages", "useColumnMapping.ts"): 47,
    os.path.join("web", "frontend", "src", "pages", "useImportRunParams.ts"): 108,
    os.path.join("web", "frontend", "src", "pages", "useImportTemplateSelection.ts"): 43,
    # 【2026-12-30 A4c 前端续拆】Shell 侧栏导航/折叠偏好与路由表拆到 ShellNav/shellRoutes：
    os.path.join("web", "frontend", "src", "components", "Shell.tsx"): 263,
    os.path.join("web", "frontend", "src", "components", "ShellNav.tsx"): 270,
    os.path.join("web", "frontend", "src", "components", "shellRoutes.ts"): 13,
    # 【2026-12-30 A4 前端续拆】SSE 流解析抽到 taskEvents.ts、PointRow 抽到独立组件：
    os.path.join("web", "frontend", "src", "lib", "api.ts"): 482,
    os.path.join("web", "frontend", "src", "lib", "http.ts"): 192,
    os.path.join("web", "frontend", "src", "lib", "taskEvents.ts"): 127,
    os.path.join("web", "frontend", "src", "pages", "PointRow.tsx"): 122,
    # 【2026-12-31 A4e】Points 状态机抽成 usePointsEditor：
    os.path.join("web", "frontend", "src", "pages", "Points.tsx"): 340,
    os.path.join("web", "frontend", "src", "pages", "usePointsEditor.ts"): 293,
}


def file_line_count(path: str) -> int:
    """一个文件的物理行数（缺失文件返回 -1 ⇒ 由调用方判红）。"""
    try:
        with open(path, "rb") as f:
            return sum(1 for _ in f)
    except OSError:
        return -1


#: 自动发现管辖面（§129 轮 D2）：这两棵树 = 本闸的**风险集中点全集**
#: （`tests/`、`tools/` 不在内：那里的体量由覆盖率/lint 与「守卫必须打坏必红」纪律管，
#:   不是"改一处会波及全链路"的那种**集中度**风险）。
_SCAN_ROOTS = (os.path.join("src", "monitor_tool"),
               os.path.join("web", "backend", "app"))
#: **≥ 该行数**的模块必须登记（250 = 本轮把存量 51 个模块一次登记齐的那条线；
#: 调**大**它 = 缩小管辖面 ⇒ 由 `_selftest` 的「扫描失效」注入负责判红）
_BIG_MIN_LINES = 250
#: 不在管辖树里、但由**别的闸**管的豁免文件（值为「谁在管它」）⇒ 见 `_other_gates()`
_EXEMPT_HINT = os.path.join("tools", "_verify_frozen_layer_budget.py")


def _other_gates(root: str) -> dict[str, str]:
    """**真 import** 冻结层那条闸，取它实际在管的文件清单 ⇒ 豁免**有出处**。

    fail-closed：那个模块读不到 / 没有 `FROZEN_FILES` / 值为空 ⇒ 返回 ``{"__err__": ...}``
    并由调用方**判红**（"豁免名册取不到"绝不等于"没有豁免"，否则删掉那个闸就能
    让 `app_window.py` 无人管辖而本守卫照样绿）。
    """
    import importlib.util

    path = os.path.join(root, _EXEMPT_HINT)
    if not os.path.isfile(path):
        return {"__err__": "豁免出处文件缺失：%s" % _EXEMPT_HINT}
    try:
        spec = importlib.util.spec_from_file_location("_flb_other_gate", path)
        if spec is None or spec.loader is None:
            return {"__err__": "无法构造 %s 的 import spec" % _EXEMPT_HINT}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as exc:  # noqa: BLE001 — 读不到出处就是红，不当"没这一格"
        return {"__err__": "加载 %s 失败：%r" % (_EXEMPT_HINT, exc)}
    files = tuple(getattr(mod, "FROZEN_FILES", ()) or ())
    if not files:
        return {"__err__": "%s 的 FROZEN_FILES 为空 ⇒ 豁免无出处" % _EXEMPT_HINT}
    return {f.replace(os.sep, "/"): "frozen_layer 闸" for f in files}


def unregistered_big_modules(root: str) -> list[str]:
    """管辖树里**行数达标却没登记**的模块（自动发现判据）。

    返回排序后的相对路径列表（空 = 管辖面完整）。
    ⚠ 扫描本身出任何岔子（树缺失 / 读不到文件）⇒ 一并**判红**（见 `scan_failures`）：
      "没扫到"不能当成"没有"，否则把 `_SCAN_ROOTS` 改错一个字符就是永久假绿。
    """
    missing, found = [], []
    registered = {rel.replace(os.sep, "/") for rel in BUDGETS}
    exempt = _other_gates(root)
    if "__err__" in exempt:
        return ["豁免出处失效：%s" % exempt["__err__"]]
    for sub in _SCAN_ROOTS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            missing.append(sub)
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames
                           if d not in ("__pycache__", ".venv", "node_modules")]
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if rel in registered or rel in exempt:
                    continue
                n = file_line_count(full)
                if n < 0:
                    missing.append(rel)
                elif n >= _BIG_MIN_LINES:
                    found.append("%s（%d 行 ≥ %d ⇒ 必须登记预算）"
                                 % (rel, n, _BIG_MIN_LINES))
    for rel in missing:
        found.append("管辖面扫描失效：%s 读不到 ⇒ 不能当「没有未登记模块」" % rel)
    return sorted(found)


def budget_verdict(actual: int, budget: int, name: str) -> str | None:
    """超预算判定（**生产判据的唯一实现**，main 与自检都走这里）。

    抽成函数是为了让自检能**直接调用被测逻辑**——自检里另抄一遍比较，
    等于「测试重写了一遍判据」⇒ 判据写错时自检照样绿。

    两个方向都管（§129 轮 D2 起 = 「顶格相等」口径）：
      · ``actual > budget`` ⇒ 模块**长大**了 ⇒ 判红（原来那半，棘轮的牙齿）；
      · ``budget > actual`` ⇒ 预算**留了余量** ⇒ 也判红：余量就是「下次加代码不用
        改字典」那笔**隐式上调**，也是瘦身没被锁住。确需瘦身 ⇒ 把预算**调到实测**。
    """
    if actual < 0:
        return "文件缺失或不可读：%s" % name
    if actual > budget:
        return ("%s 超预算：%d > %d。受管模块是**风险集中点**，"
                "只允许**瘦身**（拆模块/下沉 helper）；确需在模块内加代码时，"
                "先做结构拆分，再显式上调本文件预算并在提交信息写明理由。"
                % (name, actual, budget))
    if budget > actual:
        return ("%s 预算高于实测（留余量）：%d > %d ⇒ 「只允许调小」没被锁住。"
                "本闸口径是**顶格相等**：瘦身请把预算同步调到实测，"
                "别把余量留给下一次「不用改字典的加代码」。"
                % (name, budget, actual))
    return None


def missing_files(root: str) -> list[str]:
    return [rel for rel in BUDGETS
            if not os.path.isfile(os.path.join(root, rel))]


#: 自检的注入表（**数据驱动**）：每格 = (格名, 拿生产判据跑的函数, 该不该判红)。
#:
#: 为什么不写成三行 `if`：§129 轮 D2 变异实证 M10 实测出**自检自己没有守卫**——
#: 把「实测+1」那行断言摘掉（或改成恒假）后，四条通道**全绿**，也就是新立的
#: 「预算只允许调小（顶格相等）」口径可以被人**无声卸牙**（本体在现仓永远绿：
#: 51 条预算全顶格 ⇒ main 走不到「留余量」那一支）。做成表 + 结尾名册核账后，
#: 三种卸牙改法都被咬：
#:   · 删表里一行 ⇒ 名册缺格 ⇒ 红；
#:   · 翻转 `want_red`（把判红改成判绿）⇒ 与生产判据的真实结果对不上 ⇒ 红；
#:   · 摘掉循环里的断言/登记 ⇒ 名册缺格 ⇒ 红。
_INJECTIONS = (
    ("实测-1", lambda actual, name: budget_verdict(actual, actual - 1, name), True),
    ("预算=实测放行", lambda actual, name: budget_verdict(actual, actual, name), False),
    ("实测+1", lambda actual, name: budget_verdict(actual, actual + 1, name), True),
)

#: 自检必须跑到的格（注入表 + 存量核账）。
#: ⚠ **这张名册必须是手写的字面量，不许从 `_INJECTIONS` 生成** —— §129 轮 D2 变异
#:   实证第二轮实测：首版写成 `tuple(c for c, _f, _w in _INJECTIONS) + (…)`，结果
#:   M10「删掉注入表里的一行」四条通道**全绿**（表少一行 ⇒ 名册也少一格 ⇒ 永远不缺格），
#:   这正是本仓反复在治的「判据跟着被测对象一起动 = 没有判据」。写成字面量后：
#:   摘掉表里的行 ⇒ 那一格不再被登记 ⇒ 名册点名缺格 ⇒ 判红（M10 现在会咬）。
_INJECTION_CLASSES = (
    "实测-1",
    "预算=实测放行",
    "实测+1",
    "顶格相等核账",
    "逐模块循环完整核账",
    "现仓管辖面核账",
    "自动发现真注入",
    "豁免出处核账",
    "受管数下限核账",
    "登记阈值棘轮核账",
)


def _check(ran: set, problems: list, cid: str, ok: bool, msg: str) -> None:
    """核账格的**唯一写法**：登记与判定绑成一次调用。

    为什么不写成 `ran.add(cid)` + `if not ok: problems.append(...)` 两行：§129 轮
    D2 变异实证实测 —— 两行写法下「把 `if` 那一行删掉」仍会登记 ⇒ 名册不缺格 ⇒
    四条通道全绿（摘掉判据的牙齿没人管）。绑成一次调用后，摘掉判定 = 摘掉登记
    ⇒ 名册点名缺格 ⇒ 判红。
    """
    ran.add(cid)
    if not ok:
        problems.append(msg)


def _selftest(root: str) -> list[str]:
    """判别力：注入表每一格都必须符合预期 —— 否则相应那条判据是恒真的。

    ⚠ 必须用 ``actual - 1`` / ``actual + 1`` 而不是「写死的预算 ± 1」：后者是**常量**，
    一旦实测跌到它下面，注入就永远不触发，自检反而报「守卫恒真」。
    ⚠ 「未登记大模块」那一格走**真注入**（临时把字典里一条真登记删掉 ⇒ 自动发现
      必须当场把它抓回来），而不是只看"扫描返回空"：返回空既可能是"确实全登记了"，
      也可能是"扫描路径写错了"——两者在只看结果的判据里**长得一模一样**（= 假绿）。
    ⚠ **自检自己也要有判别力**：见上方 ``_INJECTIONS`` 表的注释（M10 逼出来的缺口）。
      名册是**行为判据**（数真跑过的格、比真跑出的结果），不读源码字面 ⇒ 合规 ADR-6。
    """
    problems: list[str] = []
    missing = missing_files(root)
    if missing:
        return ["判别力自检无法执行：目标文件缺失 %s" % missing]
    ran: set[str] = set()
    iterated = 0
    for rel, budget in BUDGETS.items():
        actual = file_line_count(os.path.join(root, rel))
        if actual <= 0:
            return ["判别力自检无法执行：%s 行数实测为 0" % rel]
        name = os.path.basename(rel)
        iterated += 1
        for cid, probe, want_red in _INJECTIONS:
            got = bool(probe(actual, name))
            _check(ran, problems, cid, got == want_red,
                   "注入「%s」判据与预期不符（预期判红=%s，实际判红=%s）：%s actual=%d "
                   "—— 该格的判据被卸牙或生产判据被改坏" % (cid, want_red, got, name, actual))
        # 存量口径：字典里的预算必须**顶格相等**（否则 main 会红 ⇒ 自检先说明根因）
        _check(ran, problems, "顶格相等核账", budget == actual,
               "预算与实测不顶格：%s budget=%d actual=%d" % (name, budget, actual))
    _check(ran, problems, "逐模块循环完整核账", iterated == len(BUDGETS),
           "自检只核了 %d 个受管模块，字典里有 %d 个 ⇒ 名册后半段从未被检查"
           % (iterated, len(BUDGETS)))

    # ---- 自动发现那一格：真注入（删掉一条登记 ⇒ 必须被抓住）----
    discovered_now = unregistered_big_modules(root)
    _check(ran, problems, "现仓管辖面核账", not discovered_now,
           "现仓管辖面不完整（main 会判红）：%s" % discovered_now[:3])
    victim = next((rel for rel in BUDGETS
                   if file_line_count(os.path.join(root, rel)) >= _BIG_MIN_LINES), None)
    if victim is None:
        _check(ran, problems, "自动发现真注入", False,
               "自检无法取证：受管模块里没有一条行数达到阈值 %d ⇒ "
               "「自动发现」这一格造不出注入" % _BIG_MIN_LINES)
    else:
        saved = BUDGETS.pop(victim)
        try:
            caught = unregistered_big_modules(root)
        finally:
            BUDGETS[victim] = saved
        _check(ran, problems, "自动发现真注入",
               bool(caught) and any(victim.replace(os.sep, "/") in c for c in caught),
               "把受管模块「%s」从字典里删掉后，自动发现没有当场抓回它（返回 %s）⇒ "
               "这一格恒绿或被改坏（管辖面形同虚设）" % (victim, caught[:2]))

    # ---- 豁免必须有出处（取不到出处 = 红，不当"没有豁免"）----
    gates = _other_gates(root)
    thin = [] if "__err__" in gates else [
        f for f in gates
        if file_line_count(os.path.join(root, f.replace("/", os.sep))) < _BIG_MIN_LINES]
    _check(ran, problems, "豁免出处核账",
           ("__err__" not in gates) and len(gates) >= 2 and not thin,
           "豁免出处不可用或名册异常：%s"
           % (gates.get("__err__")
              or ("只列出 %d 个文件（预期 ≥2）⇒ 名册被改小" % len(gates)
                  if len(gates) < 2
                  else "清单里有文件已**掉出**阈值 %d 行：%s ⇒ 豁免面比管辖面还宽，"
                       "请改由本闸直接登记" % (_BIG_MIN_LINES, thin))))
    _check(ran, problems, "受管数下限核账", len(BUDGETS) >= 51,
           "受管模块数倒退：%d < 51（§129 轮 D2 扩面后的下限）⇒ 有人从字典里删了登记项"
           % len(BUDGETS))
    # ⚠ 阈值本身也是**棘轮**：调小 = 扩大管辖面（欢迎）；调大 = 把还没登记的模块
    #   "合法地"划出管辖面 ⇒ 现仓两条管辖树里有 **6** 个 200~249 行的模块正卡在
    #   阈值下方（2026-10-29 实测，阈值降到 200 就会多出这 6 条）。
    #   上限写在这里并让它**判红**，是因为这条只能拿常量比常量 —— 扫描判据自己
    #   管不到"扫描线被抬高"这件事（抬高之后它当然是绿的）。要改这一行 = 显式决策。
    _check(ran, problems, "登记阈值棘轮核账", _BIG_MIN_LINES <= 250,
           "登记阈值被调大：%d > 250 ⇒ 管辖面**缩小**（阈值只允许调小）" % _BIG_MIN_LINES)
    # ---- 名册核账（必须放在最后：前面每一格都要先登记上）----
    missed = [c for c in _INJECTION_CLASSES if c not in ran]
    if missed:
        problems.append("自检的注入名册缺格：%s ⇒ 这些格被删了或根本没跑到；"
                        "「摘掉一条断言」必须让自检变红，否则新立的口径没有牙齿"
                        % missed)
    orphan = [c for c, _p, _w in _INJECTIONS if c not in _INJECTION_CLASSES]
    if orphan:
        problems.append("注入表里有格没进名册：%s ⇒ 名册不是从表生成的（故意的），"
                        "新增注入要同时补名册" % orphan)
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="超大模块家族（run_core / run_shift / run_result / "
                    "template_patch / template_vba）行数只减不增守卫")
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检（注入 实测-1 / 实测+1 / 删登记项 必须判红）")
    ap.add_argument("--root",
                    default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args(argv)

    print("===== _verify_big_module_budget =====")
    if args.selftest:
        problems = _selftest(args.root)
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：注入表逐格符合预期（%s）✓ ‖ 注入名册 %d 格全部跑到（缺格即判红）✓ "
              "‖ 删掉一条登记 ⇒ 自动发现当场抓回 ✓ ‖ 豁免出处可用且非空 ✓ ‖ 受管数 ≥51 ✓"
              % ("、".join("%s→%s" % (c, "判红" if w else "放行")
                          for c, _p, w in _INJECTIONS),
                 len(_INJECTION_CLASSES)))
        print("----- 结果：PASS -----")
        return 0

    missing = missing_files(args.root)
    if missing:
        print("  FAIL 目标文件缺失：%s" % missing)
        return 1
    bad = []
    detail = []
    for rel, budget in sorted(BUDGETS.items()):
        actual = file_line_count(os.path.join(args.root, rel))
        name = rel.replace(os.sep, "/")
        detail.append("%s=%d/%d" % (name, actual, budget))
        verdict = budget_verdict(actual, budget, name)
        if verdict:
            bad.append(verdict)
    print("  受管模块 %d 个（顶格相等：预算 == 实测 ⇒ 增长要改字典、瘦身要锁字典）："
          % len(BUDGETS))
    for line in detail:
        print("    %s" % line)
    unreg = unregistered_big_modules(args.root)
    if unreg:
        bad.append("管辖树（%s）里 **≥%d 行**却有模块未登记预算 ⇒ 体量最大的反而没人管：%s"
                   % (" / ".join(_SCAN_ROOTS), _BIG_MIN_LINES, unreg))
    else:
        print("  自动发现：管辖树内 ≥%d 行的模块**全部已登记**（未登记 = 判红）✓"
              % _BIG_MIN_LINES)
    for v in bad:
        print("  FAIL " + v)
    if bad:
        print("----- 结果：FAIL -----")
        return 1
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
