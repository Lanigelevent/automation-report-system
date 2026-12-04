#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""前端 JS 产物体积预算（全部 chunk 之和）：**单一事实源** + 守卫（§129 轮 · 路线 1.3 · 台账 N9）。

守什么
------
N9 的案情是「同一个体积数字在三处各写一份，谁都不是真值」：源码注释写 **256**（并附
gzip **85**）、2026-10-17 的审查报告写 **272**、而**唯一被执行的判据**
（``tests/test_perf_budget.py::test_frontend_bundle_within_budget``）写 **320**
—— 比源码声明宽 25%。三处手抄、零机制 ⇒ 第四处再抄一个也不会有任何信号。
本文件把数字收成**一处**，并把「判据必须读常量」从"靠人自觉"变成可执行判据。

实跑取证（每次改基线都必须重跑构建，不许从日志抄数）
--------------------------------------------------
::

    node node_modules/vite/bin/vite.js build --outDir logs/_tmp/fe_out --emptyOutDir

* **2026-10-29**（首次立基线）：产物与磁盘上 01:16 发版构建**逐字节相同**
  （299418 字节 · sha256 前缀 ``67672f469247``）；
* **2026-10-30**（W1-6 前端批次一：命令面板 + 键盘地图 + 密度模式）：同一份源码
  **连跑两次**构建，两次产物互相逐字节相同，且与磁盘 static 产物一致
  （313644 字节 · sha256 前缀 ``715483a21d7b`` · gzip level 9 = 98830 字节）。

⇒ 同一份前端源码可复现 ⇒ 下面的基线不是抄来的数字。

2026-10-30 预算显式上调（300 → 316 KiB）的账
--------------------------------------------
W1-6 的三个新模块按 esbuild 归因合计约 **10.6 KiB**（命令面板 4.0 / 快捷键登记表
3.2 / 键盘地图 2.3 / 焦点陷阱 1.1；KiB），加上 App/Shell/Settings/主题的接线，
实测净增 **13.89 KiB** —— 而 300 KiB 预算对旧基线只剩 **7.58 KiB** 余量，二者不是
同一量级：想留在 300 KiB 内只能砍掉路线图要求的功能本身。故按本文件的口径
**显式上调预算并把基线回填到当轮实测**（= 看得见的 diff，不是静默漂移）：

* ``BUDGET_BYTES`` 300 → 316 KiB：316 是「实测 + 余量上限 10 KiB」允许的最大整 KiB，
  再宽一拍就撞不变量③（预算比实际宽 = N9 本体）；
* ``MEASURED_BYTES`` / ``MEASURED_GZIP_BYTES`` 回填为 2026-10-30 实测；
* 历史快照（台账 N9 案情、§129 轮开发日志、带日期的审查报告/发布说明）里的旧值
  **逐字保留**，由 D 通道的**有出处豁免**压住 —— 它们记录的是当日口径，不是现行值。

2026-10-30 预算显式上调（316 → 335 KiB）的账（W2-1 前端批次二）
--------------------------------------------------------------
W2-1 的四个前端能力（首启三步引导、导入页「按步骤」向导、进度环 + ETA、
结果摘要条）连同命令面板「重新查看上手引导」与任务列表空态直达，实测净增
**18.97 KiB**（306.29 → 325.27 KiB）；316 KiB 预算相对旧基线只剩 9.71 KiB，
装不下。按同一口径显式上调并把基线回填到当轮实测：

* ``BUDGET_BYTES`` 316 → 335 KiB（= 实测 + 余量上限 10 KiB 允许的最大整 KiB）；
* ``MEASURED_BYTES`` = 333072、gzip level 9 旁证 = 104098
  （sha256 前缀 ``1c864c91c61b``；同一份源码连跑两次构建逐字节相同）；
* W1-6 与更早的历史文案保留原值，由 D 通道的**有出处豁免**压住。

2026-10-30 基线回填（W2-5 crash 回路前端；**不上调预算**）
--------------------------------------------------------
W2-5 给前端加了「启动崩溃提示」：``CrashNotice.tsx``（横幅 + ``crashSignature``）
与 App 的启动扫描接线（``api.crashReports`` + 按签名忽略 + 诊断包导出复用）。
同一份源码连跑两次构建逐字节相同（340403 字节 · sha256 前缀 ``d2e1d0c71203`` ·
gzip level 9 = 106474 字节），相对 W2-1 基线净增 **7331 字节（7.16 KiB）**。
335 KiB 预算对旧基线（333072）尚有 9968 字节余量，装得下 ⇒ **预算不动**，
只把 ``MEASURED_BYTES`` / ``MEASURED_GZIP_BYTES`` 回填到当轮实测（= 看得见的 diff）。
回填后预算余量 2637 字节（2.57 KiB），三条不变量仍全部成立。

2026-10-31 预算显式上调（335 → 347 KiB）的账（W2-6 定时执行前端）
--------------------------------------------------------------
W2-6 给设置页加了「每日计划任务」子卡 ``ScheduleCard.tsx``（启用开关 + HH:MM
触发时刻 + 汇总表模板选择 + 轮数 K + PDF 开关 + 执行状态回显/刷新），连同
``Settings`` 的接线与 ``ScheduleSettings`` / ``ScheduleTask`` 类型。同一份源码
连跑两次构建逐字节相同（345256 字节 · sha256 前缀 ``de4b64198f57`` · gzip level 9
= 107714 字节），相对 W2-5 基线净增 **4853 字节（4.74 KiB）**。335 KiB 预算对
旧基线（340403）只剩 2637 字节余量，装不下 ⇒ 按同一口径显式上调并把基线回填到
当轮实测（= 看得见的 diff，不是静默漂移）：

* ``BUDGET_BYTES`` 335 → 347 KiB（= 实测 + 余量上限 10 KiB 允许的最大整 KiB）；
* ``MEASURED_BYTES`` = 345256、gzip level 9 旁证 = 107714；
* W2-5 与更早的历史文案保留原值，由 D 通道的**有出处豁免**压住。

2026-10-31 预算显式上调（347 → 358 KiB）的账（§152 孤儿上传件子卡 · C-9 收尾）
--------------------------------------------------------------
§152 给设置页加了「无人引用的上传件」子卡 ``UploadsOrphansCard.tsx``（扫描结论 +
在途件说明 + 一键清理确认框 + 删不掉时逐个回显原因），连同 ``Settings`` 的接线、
``api.uploadOrphans`` / ``api.cleanUploadOrphans`` 与 ``UploadOrphansPayload`` /
``UploadOrphanCleanResult`` 两个类型。同一份源码连跑两次干净构建（外加写入 static
的那一次）三份产物逐字节相同（357072 字节 · sha256 前缀 ``ec64f97fcc5b`` · gzip
level 9 = 110992 字节），相对 W2-6 基线净增 **11816 字节**。347 KiB 预算对旧基线
（345256）只剩 10072 字节余量，本轮要吃 11816 字节 ⇒ 装不下，按同一口径显式上调
并把基线回填到当轮实测（= 看得见的 diff，不是静默漂移）：

* ``BUDGET_BYTES`` 347 → 358 KiB（= 实测 + 余量上限 10 KiB 允许的最大整 KiB，
  回填后余量 9520 字节；再宽一拍就撞不变量③）；
* ``MEASURED_BYTES`` = 357072、gzip level 9 旁证 = 110992；
* W2-6 与更早的历史文案保留原值，由 D 通道的**有出处豁免**压住。

2026-11-11 上调（§295 逐测点参数界面 · 视觉复核轮）
------------------------------------------------------
本轮新增一级页面 `pages/Points.tsx`（按工作表分页的测点表格）+ 纯逻辑
`pages/pointsLogic.ts`（搜索 / 批量填充 / 变更摘要 / 数值校验）+ 新增
`getTemplatePointsConfig` 接口与 12 条行为判据组件。主 JS 由 357250 增至
**375887 字节**（相对 W3-1 基线 +18637），gzip level 9 = 117493。原 358 KiB 预算已装不下；
按本文件既有口径（实测 + 余量上限 10 KiB 的最大整 KiB）显式上调 358 → 377 KiB，
并把 MEASURED_* 回填到当轮实测。**不是误引入大依赖**：`package.json` 依赖清单未变，
增量全部来自本仓新增的页面与逻辑代码（Vite 产物名按内容派生，可逐字节复核）。

2026-11-04 基线回填（W3-1 · 开发日志 §204：**不上调预算**）
----------------------------------------------------------
本轮新增 `tools/_fe_flow_e2e.py`（前端跨页 E2E）后，第一跑抓出「设置 → 数据校验」子卡四处
PATCH 成功后没人请求定向重拉 ⇒ 开关弹回、阈值与台账跳回旧值（陷阱 A33）。修法动了
`components/ValidationCard.tsx`（四处 `onChanged?.(['settings'])` + 文档块）、
`pages/Settings.tsx`（把通道传到底）、`App.tsx`（`onChanged={onChangedScoped}` 接到定向重拉）。
同一份源码两次干净构建产物**同名同内容哈希**（`index-CjwOztDf.min.js` ⇒ vite 的文件名由内容
派生）⇒ 逐字节相同；实测 **357250 字节**（sha256 前缀 `462762fc25e1`）· gzip level 9 =
**111030 字节**，相对 W2-5 基线（357072）净增 **178 字节**。358 KiB 预算对当轮实测还剩
**9342 字节** 余量，装得下 ⇒ 按 2026-10-30 那条同一口径：**预算不动**，只把
``MEASURED_BYTES`` = 357250、``MEASURED_GZIP_BYTES`` = 111030、``BASELINE_AS_OF`` = 2026-11-04
回填到当轮实测（= 看得见的 diff，不是静默漂移）。⚠ 本轮触发这条的正是 **D 通道**：
开发日志抄了当轮实测 348.88 KiB 而基线常量还停在 348.70 ⇒ 判红 —— 「数字只许从单源派生」
在这里兑现了一次，不是误伤。

2026-11-13 口径扩展（路由级代码分割后）：入口单文件 ⇒ 全部 JS chunk 之和
--------------------------------------------------------------------------
本轮前端做了**路由级代码分割**（React.lazy：ImportData / TaskDetail / Points / Settings
按需加载，Dashboard 留入口）。直接后果：被管的「主 JS」从 381521 字节降到 227408
字节（首屏 -40%），但产物变成 6 个 chunk，总载荷 386406 字节（+4885，全部来自本轮
新增代码：分割接线 / 行 memo 化 / 图表键盘化 / GET 在途合并）。

⚠ 如果口径不改，会出现一个新的假绿洞：**往路由 chunk 里塞大依赖，入口永远不涨**
（比如只给测点页引一个图表库）—— 那正是 N9 要防的事，却被分割本身掩护了。
故本轮把口径从「入口单文件」显式扩为「**全部 JS chunk 之和**」，并把三条不变量
原样搬过来（预算/基线/余量仍只许有一处）：

* ``ARTIFACT_GLOB`` ``index-*.js`` ⇒ ``*.min.js``（覆盖入口 + 各路由/共享 chunk；
  CSS 产物是 ``.css`` 不在内，与改前一致）；
* ``BUDGET_BYTES`` 377 ⇒ 387 KiB（= 新基线 386406 字节 + 余量上限内的最大整 KiB；
  想再宽一拍就撞不变量③）；
* ``MEASURED_BYTES`` = 386406、``MEASURED_GZIP_BYTES`` = 127454（各 chunk 分别
  gzip level 9 后求和；``BASELINE_AS_OF`` = 2026-11-13）。
* 首屏口径另立判据不在本文件：入口 chunk 的大小由构建日志与 E2E 的产物新鲜度
  检查各自背书，本守卫管「总体积不偷涨」这一件事。

口径（N9 原文写「256KB 是否已是 gzip 后**未证实**」⇒ 本轮钉死）
--------------------------------------------------------------
* **判据口径 = 磁盘原始字节**，展示单位 KiB = 字节 ÷ 1024；
* gzip 只作**旁证**登记并单独核账，**不进预算** —— 它不是交付物的物理大小，且随压缩
  级别变（同一产物 level 6 = 96130 字节、level 9 = 94318 字节，两个数都「合法」）；
* ⚠ **不要**拿 vite 构建日志里的数当口径：它打印 ``282.78 kB``，既不是 299418÷1000
  也不是 ÷1024 —— 那是 **JS 字符串长度**折算（本仓 bundle 里有中文文案，一个汉字 3
  字节但只算 1 字符）⇒ 与磁盘字节必然差一万多字节。「三个数都叫 KB」正是 N9 的病根，
  所以口径必须钉死成「磁盘字节」这一种。

为什么体积闸不照抄行数闸的「顶格相等」
------------------------------------
``_verify_frozen_layer_budget`` / ``_verify_big_module_budget`` 用顶格相等（余量 = 隐式
上调）。体积闸**必须留余量**：产物字节数受 node/vite/rollup 版本与 minifier 细节影响，
卡到 0 会让「没有任何行为变化的重建」判红。⇒ 改成**有界余量**，并把核账做成三条：

1. 实测 > 预算 ⇒ **红**（真变大；想放行必须在单源**显式**上调预算 = 看得见的 diff）；
2. ｜实测 − 登记基线｜ > 余量上限 ⇒ **红**（单源已不描述现实：要么回填基线要么写理由）；
3. **预算 − 登记基线 > 余量上限 ⇒ 红** —— 这条才是 N9 本体：「把预算写得比实际宽一大截」
   （320 vs 实测 = 宽 9%；320 vs 源码声明 = 宽 25%）就是**不用改判据的隐式上调**。

⇒ 三条一起，「预算比实际宽」和「产物偷偷变大」两头都堵死，且不需要顶格相等那种
   对重建零容忍的口径。

六条通道（变异实证逐条指名「该由哪条咬」）
----------------------------------------
* **A 单源自洽** —— 纯常量核账，clean clone 也能判 ⇒ CI 静态 job 的牙齿在这里；
* **A′ 构建配置对账** —— 真读 ``web/frontend/vite.config.ts``：由 ``build.outDir`` +
  ``entryFileNames`` **推导**产物应落的目录与实际命名样例，与单源抄的 ``ASSETS_REL`` /
  ``ARTIFACT_GLOB`` 对账 ⇒ 不一致即红。这条堵的是 B 通道自己的假绿洞：口径抄错 ⇒
  目录永不存在 ⇒ B 永远 SKIP ⇒ 「判据不再执行」被读成「没超标」（§129 轮 D2 的 M5 同型）；
* **B 产物实测核账** —— 真读磁盘字节 + 真复算 gzip；**assets 目录不存在 ⇒ 显式 SKIP
  (rc=2)**（未构建不是通过），**目录在但 glob 打不到 ⇒ 红**（产物命名变化 = 判据失效，
  绝不把"扫不到"当成"没有超标"）；
* **C 判据读单源** —— AST 真解析 ``tests/test_perf_budget.py``：那条用例的比较运算里
  出现**数值字面量**当阈值 ⇒ 红；没有真 ``import`` 本单源 ⇒ 红；函数不在场 ⇒ 红；
* **D 数字复述核账** —— 锚点邻接扫描全仓活文本：凡把体积数字写进文字的地方，数字必须
  等于单源派生值 ⇒ 旧值/第三种值当场判红。配三道防恒真闸：扫描文件数**下限**（扫不到
  东西不算通过）、**豁免必须有出处**（理由为空即红）、**豁免陈旧即红**（前缀一次都没
  压制过判红 ⇒ 它挡的洞不存在，必须删）；
* **E ``--selftest``** —— 注入表 + **手写字面量**执行名册 + 登记与判定**绑成一次调用**
  （见 ``_INJECTIONS`` 上方注释：这三层是 §129 轮 D2/D3 的变异实证逼出来的口径）。

⚠ A′ / C / D 三条读文件文本 —— ADR-6 禁的是**用源码字面断言冒充行为判据**。这里 A′ 判的
对象是「单源抄的产物口径与构建配置是否同一事实」（对账，同 ``_verify_doc_meta`` 的
版本指针对账手法），C 判的是「判据自身有没有读单源」（结构判定，同
``_verify_ledger_claims`` 的 AST 接线格手法），D 判的对象**本来就是文字里的数字**；
而**行为内核** A/B（真常量核账 + 真读产物字节）不依赖这三条。

手跑：``py -3 -X utf8 tools/_verify_bundle_budget.py [--selftest] [--root DIR]``
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 默认 cp936，打印 ⇒/｜ 这类字符会 UnicodeEncodeError
# ⇒ 守卫「崩」与「判红」不可分。只把无法编码降级为替换符（不改编码本身）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import ast
import fnmatch
import glob
import gzip
import os
import posixpath
import re
import sys

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import _lib  # noqa: E402 — 守卫脚手架单源（§128 轮 · 台账 N5）

PROJECT_ROOT = os.path.dirname(_TOOLS_DIR)
MODULE_NAME = "_verify_bundle_budget"

# --------------------------------------------------------------------------- #
# ① 单一事实源：全仓**只有这里**写体积数字
# --------------------------------------------------------------------------- #

#: 展示口径：KiB = 字节 ÷ 1024（N9 的「三个数都叫 KB」就靠这一条钉死）。
SIZE_DIVISOR = 1024
#: 被管的产品：vite 构建后的**全部 JS chunk**（入口 + 路由/共享分块，2026-11-13
#: 起由「入口单文件」扩为总和 —— 理由见模块 docstring：只量入口会让「往路由块里
#: 塞大依赖」成为假绿洞）。产物命名见 ``web/frontend/vite.config.ts``。
ASSETS_REL = "web/backend/app/static/assets"
ARTIFACT_GLOB = "*.min.js"
#: **唯一生效预算**。改它 = 显式决策（CI 与本地都读这一个数）。
#: 2026-10-30：W1-6 前端批次一后由 300 显式上调到 316 KiB（理由见模块 docstring）。
#: 2026-10-30：W2-1 前端批次二后由 316 显式上调到 335 KiB（同上）。
#: 2026-10-31：W2-6 定时执行前端（ScheduleCard 子卡）后由 335 显式上调到 347 KiB（同上）。
#: 2026-10-31：§152 孤儿上传件子卡（UploadsOrphansCard，C-9 收尾）后由 347 显式上调到 358 KiB。
#: 2026-11-11：§295 逐测点参数页后由 358 显式上调到 377 KiB（同上）。
#: 2026-11-13：路由级代码分割后口径扩为「全部 JS chunk 之和」，由 377 显式上调到 387 KiB
#: （新基线 386406 字节 + 余量上限内的最大整 KiB；分割本身让首屏 -40%，总载荷 +4885）。
#: 2026-11-19：**工具链大版本升级**（React 18→19 / Tailwind 3→4 / Vite 5→8 Rolldown /
#: vitest 3→5 / TS 5→9 兼容线 6.0.3）后，6 个 chunk 之和 386824 ⇒ **470363**（+83539，
#: +21.6%）。这是**框架升级的必然代价**，不是误引入大依赖：`package.json` 的依赖清单
#: 只升了版本、没加新库；React 19 运行时与 Tailwind 4 的 CSS-first 引擎本身更重
#: （CSS 也由 61362 → 约 75KB）。换取的是：Rolldown 构建快 3 倍、TS 6 类型检查、
#: Vite 8 的原生能力。按"实测 + 余量上限 10 KiB 内最大整 KiB"规则，预算 387 → **469 KiB**。
BUDGET_BYTES = 469 * SIZE_DIVISOR
#: 登记当轮实测（2026-11-13 路由分割构建；**口径 = 全部 JS chunk 之和**，预算随之上调）。
#: 读数来自真跑 `vite build` 后逐文件累加（不是从日志抄），gzip 亦按守卫自己的口径
#: （各 chunk 分别 level 9 后求和）复算。同源码连跑两次构建产物逐字节相同。
#: 【§313 回填】改 `hooks.ts`（useAsync 返回值 useMemo 化）后重建产物，
#: 6 个 chunk 之和 386406 ⇒ **386436**（+30 字节，仅 hash 与几行代码变化），
#: 预算 387 KiB **未上调**；历史留痕里的旧数不回改。
#: 【§314 回填】改 `theme.tsx`（偏好写在途合并）与 `TemplateDataPreview.tsx`
#: （filteredDates useMemo）后重建 ⇒ 386436 ⇒ **386824**（+388 字节），
#: gzip9 127322 ⇒ **127475**；预算仍 387 KiB、未上调。
#: 【2026-11-19 工具链升级回填】React 19 + Tailwind 4 + Vite 8(Rolldown) 重建后实测
#: **470363** 字节（459.34 KiB）· gzip9 = **149082**（145.59 KiB）。读数来自真跑
#: `vite build` 后逐文件累加（守卫自己的口径），预算同步上调到 469 KiB（见上）。
MEASURED_BYTES = 470363
#: gzip 旁证的复算口径（不是预算口径，只是把"当时量到什么"锁住）。
GZIP_LEVEL = 9
MEASURED_GZIP_BYTES = 149082
#: 余量上限：预算高于基线、以及实测偏离基线，都不得超过它（防"隐式上调"与口径漂）。
MAX_SLACK_BYTES = 10 * SIZE_DIVISOR
#: 唯一被执行的判据落点（C 通道盯它读常量）。
JUDGE_REL = "tests/test_perf_budget.py"
JUDGE_FN = "test_frontend_bundle_within_budget"
BASELINE_AS_OF = "2026-11-19"
#: **产物口径的上游**：`ASSETS_REL` / `ARTIFACT_GLOB` 不是自创的，是抄这份配置的
#: `build.outDir` + `rollupOptions.output.entryFileNames`（glob 自 2026-11-13 起显式
#: 放宽到覆盖**全部** chunk —— 只按入口名匹配会让路由块里的膨胀逃过判据，理由见
#: 模块 docstring；命名模板本身仍由 A′ 通道逐字段对账）。抄错了必须被发现 ⇒ A′ 通道。
FE_CONFIG_REL = "web/frontend/vite.config.ts"
FE_CONFIG_DIR = "web/frontend"
#: vite 未显式指定 rollup input ⇒ 主入口取该 html，主 chunk 的 ``[name]`` 才是 "index"。
FE_ENTRY_HTML_REL = "web/frontend/index.html"


def kib(value: float) -> str:
    """字节 ⇒ KiB 展示串（口径唯一入口，测试与守卫都用它，别处不再写 ÷1024）。"""
    return "%.2f KiB" % (value / SIZE_DIVISOR)


def budget_kib() -> float:
    return BUDGET_BYTES / SIZE_DIVISOR


def measured_kib() -> float:
    return MEASURED_BYTES / SIZE_DIVISOR


def gzip_kib() -> float:
    return MEASURED_GZIP_BYTES / SIZE_DIVISOR


def slack_kib() -> float:
    return MAX_SLACK_BYTES / SIZE_DIVISOR


def allowed_kib_values() -> list:
    """D 通道的允许值集合：全部由单源**派生**，不另写常量（写死就又是第二个源）。"""
    return [budget_kib(), measured_kib(), gzip_kib(), slack_kib()]


# --------------------------------------------------------------------------- #
# ② A 通道：单源自洽（纯常量，不依赖磁盘与环境）
# --------------------------------------------------------------------------- #

def single_source_verdict(budget_bytes=None, measured_bytes=None,
                          measured_gzip_bytes=None, max_slack_bytes=None,
                          gzip_level=None) -> list:
    """单源三条不变量 + 字段合法性。``kwargs`` 只为自检注入用，默认取单源本身。

    ⚠ 自检注入走**这个函数**（生产判据），不在自检里另抄一遍比较 —— 抄一遍的话
      判据写错时自检照样绿（本仓反复在治的形态）。
    """
    budget_bytes = BUDGET_BYTES if budget_bytes is None else budget_bytes
    measured_bytes = MEASURED_BYTES if measured_bytes is None else measured_bytes
    measured_gzip_bytes = (MEASURED_GZIP_BYTES if measured_gzip_bytes is None
                           else measured_gzip_bytes)
    max_slack_bytes = MAX_SLACK_BYTES if max_slack_bytes is None else max_slack_bytes
    gzip_level = GZIP_LEVEL if gzip_level is None else gzip_level

    problems = []
    for name, val in (("BUDGET_BYTES", budget_bytes), ("MEASURED_BYTES", measured_bytes),
                      ("MEASURED_GZIP_BYTES", measured_gzip_bytes),
                      ("MAX_SLACK_BYTES", max_slack_bytes)):
        if not isinstance(val, int) or isinstance(val, bool) or val <= 0:
            problems.append("单源字段 %s=%r 不是正整数 ⇒ 口径已坏（宁可判红也不猜）" % (name, val))
    if not isinstance(gzip_level, int) or not 1 <= gzip_level <= 9:
        problems.append("单源 GZIP_LEVEL=%r 不在 1~9 ⇒ gzip 旁证不可复算" % (gzip_level,))
    if problems:
        return problems
    if measured_bytes > budget_bytes:
        problems.append("登记基线 %s **已超过**预算 %s ⇒ 单源自相矛盾（要么回填基线要么改预算）"
                        % (kib(measured_bytes), kib(budget_bytes)))
    if budget_bytes - measured_bytes > max_slack_bytes:
        problems.append("预算比登记基线宽 %s（上限 %s）⇒ 这就是「不用改判据的隐式上调」，"
                        "N9 的病根形态（当年判据写 320、源码声明写 256，宽 25%%）"
                        % (kib(budget_bytes - measured_bytes), kib(max_slack_bytes)))
    if max_slack_bytes > budget_bytes // 4:
        problems.append("余量上限 %s 大于预算的 1/4 ⇒ 预算退化成装饰（防恒真闸）"
                        % kib(max_slack_bytes))
    if measured_gzip_bytes >= measured_bytes:
        problems.append("gzip 旁证 %s ≥ 原始字节 %s ⇒ 两个口径填反了/填错了（旁证必须更小）"
                        % (kib(measured_gzip_bytes), kib(measured_bytes)))
    return problems


# --------------------------------------------------------------------------- #
# ②′ A′ 通道：构建配置对账（堵「单源抄错 ⇒ 目录不存在 ⇒ 静默 SKIP」这个假绿洞）
# --------------------------------------------------------------------------- #

#: TS 字符串字面量的三种定界符（单引号 / 双引号 / 反引号）。
_QUOTE_CHARS = "'\"`"
#: vite/rollup 的产物命名占位符：``[name]`` ``[hash]`` ``[format]`` ``[ext]`` 等。
_PLACEHOLDER_RE = re.compile(r"\[[a-zA-Z]+(?::[^\]]*)?\]")
#: 占位符 ⇒ 具体名样例（``[name]`` 取 index 的依据见 ``FE_ENTRY_HTML_REL`` 那条判据）。
_SAMPLE_FILL = {"[name]": "index", "[hash]": "a1b2c3d4", "[ext]": "css"}


def _ts_string_value(text: str, key: str):
    """从 TS/JS 源文本里取 ``key: '值'`` 的字符串字面量；取不到就返回 ``None``。

    只认**字面量**（值以三种引号之一开头）—— 写成变量/模板插值时推导不出来，
    由调用方 fail-closed 判红，绝不"猜一个口径"继续核账。
    """
    match = re.compile(r"\b" + re.escape(key) + r"\s*:\s*").search(text)
    if match is None:
        return None
    tail = text[match.end():]
    if not tail or tail[0] not in _QUOTE_CHARS:
        return None
    end = tail.find(tail[0], 1)
    return None if end < 0 else tail[1:end]


def config_verdict(config_text, assets_rel=None, artifact_glob=None,
                   config_dir=None, has_index_html=True) -> list:
    """A′ 判据本体：从构建配置推导「产物落在哪、叫什么」，与单源抄的两个值对账。

    为什么必须有这条：B 通道的口径是「assets 目录不存在 ⇒ 显式 SKIP」。若
    ``ASSETS_REL`` 本身抄错（或哪天构建输出真搬走），目录**永远**不存在 ⇒ 守卫与主
    套件用例**永远** SKIP ⇒ rc=2 被 CI 当"环境缺失"容忍，判据从此不再执行而无人报警
    —— 与 §129 轮 D2 的变异格 M5 同型。对账把它从"要靠人肉发现"变成"当场判红"。
    """
    assets_rel = ASSETS_REL if assets_rel is None else assets_rel
    artifact_glob = ARTIFACT_GLOB if artifact_glob is None else artifact_glob
    config_dir = FE_CONFIG_DIR if config_dir is None else config_dir

    if not config_text.strip():
        return ["构建配置 %s 读不到内容 ⇒ fail-closed 判红：单源的产物目录与命名此刻**无人"
                "对账**（「对不上」与「没得对」必须可区分，后者不是通过）" % FE_CONFIG_REL]

    out_dir = _ts_string_value(config_text, "outDir")
    entry_pattern = _ts_string_value(config_text, "entryFileNames")
    problems = []
    for field, value in (("build.outDir", out_dir),
                         ("rollupOptions.output.entryFileNames", entry_pattern)):
        if value is None:
            problems.append("%s 里找不到字符串字面量 %s ⇒ 单源抄的口径已不可由配置推导"
                            "（构建输出改成了变量/模板插值，或该字段被删）⇒ fail-closed 判红，"
                            "请**显式**改单源并写明理由" % (FE_CONFIG_REL, field))
    if problems:
        return problems

    base_dir = posixpath.normpath(posixpath.join(config_dir, out_dir))
    entry_dir = posixpath.dirname(entry_pattern)
    expected_dir = posixpath.normpath(posixpath.join(base_dir, entry_dir)) if entry_dir else base_dir
    if expected_dir != posixpath.normpath(assets_rel):
        problems.append("单源产物目录 %s 与构建配置推导出的 %s（outDir %s + 命名目录段 %s）"
                        "**不一致** ⇒ B 通道会去一个不存在的目录找产物 ⇒ 判据静默退化成 "
                        "SKIP（假绿洞），改配置就要同步改单源这一处"
                        % (assets_rel, expected_dir, out_dir, entry_dir or "（无）"))

    base_pattern = posixpath.basename(entry_pattern)
    sample = _PLACEHOLDER_RE.sub(lambda m: _SAMPLE_FILL.get(m.group(0), "x"), base_pattern)
    if not fnmatch.fnmatchcase(sample, artifact_glob):
        problems.append("单源产物命名 %s 匹配不到按配置推出的样例名 %s（配置模板 %s）⇒ "
                        "构建后按 glob 定位不到主 JS，本闸与主套件用例的判据静默失效"
                        % (artifact_glob, sample, base_pattern))
    if not has_index_html:
        problems.append("构建配置未显式指定 rollup input ⇒ 主 chunk 名取自入口 %s；"
                        "入口文件不在场 ⇒ 单源命名里 index 前缀的**依据**没了（fail-closed）"
                        % FE_ENTRY_HTML_REL)
    return problems


def config_problems(root: str) -> list:
    """A′ 总入口：真读构建配置与入口 html（clean clone 就在场 ⇒ CI 静态 job 有牙齿）。"""
    return config_verdict(
        _lib.read_rel(root, FE_CONFIG_REL.replace("/", os.sep)),
        has_index_html=os.path.isfile(
            os.path.join(root, *FE_ENTRY_HTML_REL.split("/"))))


# --------------------------------------------------------------------------- #
# ③ B 通道：产物实测核账（真读磁盘）
# --------------------------------------------------------------------------- #

def size_verdict(actual_bytes, budget_bytes=None, measured_bytes=None,
                 max_slack_bytes=None) -> list:
    """实测字节的两条核账：不得超预算、不得与登记基线脱钩。"""
    budget_bytes = BUDGET_BYTES if budget_bytes is None else budget_bytes
    measured_bytes = MEASURED_BYTES if measured_bytes is None else measured_bytes
    max_slack_bytes = MAX_SLACK_BYTES if max_slack_bytes is None else max_slack_bytes
    problems = []
    if actual_bytes > budget_bytes:
        problems.append("主 JS 产物实测 %s **超出预算** %s ⇒ 想放行就在单源显式上调 "
                        "BUDGET_BYTES 并写明理由（超的多半是误引入的大依赖）"
                        % (kib(actual_bytes), kib(budget_bytes)))
    if abs(actual_bytes - measured_bytes) > max_slack_bytes:
        problems.append("主 JS 产物实测 %s 与单源登记基线 %s 相差 %s（上限 %s）⇒ "
                        "单源已不描述现实：重建后回填 MEASURED_BYTES，或说明为什么差这么多"
                        % (kib(actual_bytes), kib(measured_bytes),
                           kib(abs(actual_bytes - measured_bytes)), kib(max_slack_bytes)))
    return problems


def gzip_verdict(actual_gzip_bytes, measured_gzip_bytes=None, max_slack_bytes=None) -> list:
    """gzip 旁证核账（口径漂移哨兵：有人把 gzip 数当基线填进来，这条咬）。"""
    measured_gzip_bytes = (MEASURED_GZIP_BYTES if measured_gzip_bytes is None
                           else measured_gzip_bytes)
    max_slack_bytes = MAX_SLACK_BYTES if max_slack_bytes is None else max_slack_bytes
    if abs(actual_gzip_bytes - measured_gzip_bytes) > max_slack_bytes:
        return ["gzip(level %d) 旁证实测 %s 与单源登记 %s 相差 %s（上限 %s）⇒ "
                "压缩口径或产物变了，旁证数字已失效"
                % (GZIP_LEVEL, kib(actual_gzip_bytes), kib(measured_gzip_bytes),
                   kib(abs(actual_gzip_bytes - measured_gzip_bytes)), kib(max_slack_bytes))]
    return []


def pick_artifacts(root: str) -> tuple:
    """定位被管产物（**全部** JS chunk，2026-11-13 起）。返回 ``(路径清单, 目录是否存在)``。"""
    assets = os.path.join(root, *ASSETS_REL.split("/"))
    if not os.path.isdir(assets):
        return [], False
    return sorted(glob.glob(os.path.join(assets, ARTIFACT_GLOB))), True


def total_size(paths: list) -> int:
    """全部 chunk 的磁盘字节之和（预算口径就是它，不是单个文件）。"""
    return sum(os.path.getsize(p) for p in paths)


def gzip_size(path: str) -> int:
    with open(path, "rb") as fh:
        return len(gzip.compress(fh.read(), GZIP_LEVEL))


def total_gzip(paths: list) -> int:
    """各 chunk 分别 gzip 后求和（旁证口径；分别压再相加 ≥ 压 concatenation，偏保守）。"""
    return sum(gzip_size(p) for p in paths)


def artifact_problems(root: str) -> tuple:
    """B 通道总入口。返回 ``(problems, skip_reason)``：

    * assets 目录**不存在** ⇒ 显式 SKIP（未构建是环境缺失，不是通过 ⇒ 退出码 2）；
    * 目录存在但 glob 打不到 ⇒ **红**（产物命名变化 = 判据静默失效，本仓最忌）。
    """
    paths, dir_exists = pick_artifacts(root)
    if not paths and not dir_exists:
        return [], ("%s 不存在 ⇒ 本机尚未构建前端产物（判据未执行，**不等于通过**）" % ASSETS_REL)
    if not paths:
        return ["%s 在位但按 %s **找不到产物** ⇒ 构建输出命名变了，而本闸与主套件用例"
                "都靠这个 glob 定位 ⇒ 判据已静默失效（宁可判红，也不当「没有超标」）"
                % (ASSETS_REL, ARTIFACT_GLOB)], ""
    problems = size_verdict(total_size(paths)) + gzip_verdict(total_gzip(paths))
    return problems, ""


def artifact_note(root: str) -> str:
    """产物实测的展示串（不参与判定，只让 PASS 行带上真实数字）。"""
    paths, _dir_exists = pick_artifacts(root)
    if not paths:
        return "本机未构建（显式 SKIP）"
    breakdown = " + ".join("%.1f" % (os.path.getsize(p) / SIZE_DIVISOR) for p in paths)
    return "实测 %s（%d 字节 = %s KiB）‖ gzip%d %s ‖ 预算 %s ‖ %d 个 chunk" % (
        kib(total_size(paths)), total_size(paths), breakdown, GZIP_LEVEL,
        kib(total_gzip(paths)), kib(BUDGET_BYTES), len(paths))


# --------------------------------------------------------------------------- #
# ④ C 通道：唯一被执行的判据必须**读单源**（AST 结构判定）
# --------------------------------------------------------------------------- #

def _imports_single_source(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == MODULE_NAME:
                    return True
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == MODULE_NAME:
            return True
    return False


def _numeric_literals_in_compare(fn_node: ast.AST) -> list:
    """用例函数里所有「出现在比较运算某一侧（含子表达式）的数值字面量」。

    取**严格**口径：整棵子树里任何 ``int/float`` 字面量都算 —— 这样
    ``assert size <= 300 * 1024`` 这种"绕过单源的算术"也照样咬（实测若不严格，
    它就是隐式第二源）。字符串常量不参与（报错文案里的数字不是阈值）。
    """
    found = []
    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Compare):
            continue
        for operand in [node.left] + list(node.comparators):
            for sub in ast.walk(operand):
                if (isinstance(sub, ast.Constant) and isinstance(sub.value, (int, float))
                        and not isinstance(sub.value, bool)):
                    found.append((node.lineno, sub.value))
    return found


def judge_verdict(src_text: str, rel: str = JUDGE_REL) -> list:
    """判据文件必须 ① 真 import 单源 ② 用例在场 ③ 阈值不是字面量。"""
    if not src_text.strip():
        return ["判据文件 %s 读不到内容 ⇒ fail-closed 判红（没有判据可比，"
                "绝不能当成「体积没问题」）" % rel]
    try:
        tree = ast.parse(src_text)
    except SyntaxError as exc:
        return ["判据文件 %s 解析失败 ⇒ fail-closed 判红（%s）" % (rel, exc)]
    problems = []
    if not _imports_single_source(tree):
        problems.append("%s 没有 import 单源 %s ⇒ 体积阈值又变成手抄数字（N9 的病根）"
                        % (rel, MODULE_NAME))
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == JUDGE_FN), None)
    if fn is None:
        problems.append("%s 里找不到用例 %s ⇒ 唯一被执行的体积判据没了" % (rel, JUDGE_FN))
        return problems
    hits = _numeric_literals_in_compare(fn)
    if hits:
        problems.append("%s 的 %s 把体积阈值写成**数值字面量**（第 %s 行：%s）⇒ "
                        "必须读单源常量（如 _bb.BUDGET_BYTES），否则两处数字必然再漂"
                        % (rel, JUDGE_FN,
                           "、".join(str(ln) for ln, _v in hits),
                           "、".join(str(v) for _ln, v in hits)))
    return problems


# --------------------------------------------------------------------------- #
# ⑤ D 通道：文字里的体积数字必须等于单源派生值（防「第四处再抄一个」）
# --------------------------------------------------------------------------- #

#: 扫描面：活代码 + 活文档。**产物本体**（static）不扫 —— 它的体积由 B 通道实测。
    # 【§502 文档重构】原这里的 6 条豁免（docs/TODO.md、docs/TODO_归档_已关闭.md、
    #   docs/开发日志_卷9/10/11/15.md）随文档重构整体迁入 records/，而 records/
    #   **不在本通道的复述扫描面内**（它是冻结的原文归档，不承担「不抄数」义务）
    #   ⇒ 这些键再也压不住任何判红，按「豁免陈旧」口径删除。若将来把 records/
    #   纳入面内，必须重新按实测定基线，而不是把旧键抄回来。
_RESTATE_ROOTS = ("src", "web/frontend/src", "web/backend/app", "tests", "tools", "docs",
                  "AGENTS.md", "CONTRIBUTING.md", "README.md")
_EXCLUDE_DIR_NAMES = frozenset({
    "node_modules", ".venv", "__pycache__", "coverage", "dist", "build", "data",
    "logs", "archive", "deliverables", "release", ".git", ".qoder", ".task", "static",
})
_TEXT_EXTS = (".py", ".md", ".ts", ".tsx", ".js", ".jsx", ".toml", ".yml", ".yaml",
              ".json", ".iss", ".txt")
#: 邻接锚点：只有「谈体积」的行才提数字要求（防把「日志尾部 256 KB」这类无关数字误判红）。
_ANCHOR_RE = re.compile(r"bundle|主 JS|JS 产物|体积预算|体积闸|index-\*\.js|图表库")
_NUM_UNIT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:KiB|kBi|kB|KB|Kb|kb)")
_TOLERANCE_KIB = 0.06
#: **增量口径**豁免：谈「某功能给 bundle 加了多少」的行，说的是 delta 而不是总额 ⇒
#: 不归 D 通道核账（否则会把「手写 SVG 增量 ≤8KB」这类设计约束当成总额复述判红）。
#: ⚠ 这是**口径边界**，不是逃生口：总额数字仍逐处核账；自检里有「增量行放行 ⇄
#:   同一行去掉增量措辞即判红」的**双向**格（见 ``_INJECTIONS`` 的「增量口径放行」
#:   与「增量行漏提仍判红」）。
_DELTA_RE = re.compile(r"增量|新增|\+\s*≤?\s*\d|delta", re.IGNORECASE)

#: **豁免必须有出处**：逐字保留旧值的「案情/快照」类文档。理由为空 ⇒ 红；
#: 前压制过一条判红才算命中，一次都没压住 ⇒ **豁免陈旧** ⇒ 红。
_EXEMPT = [
    # 【§380 轮】**同一套摩擦第五次踩实，但这次搬的是台账不是日志**：`docs/TODO.md` 的
    # 「四、已关闭」18 个 4.x 小节（634 行）被逐字迁到 `docs/TODO_归档_已关闭.md` ⇒
    # 本守卫按路径前缀豁免、新路径不在面内 ⇒ D 通道当场判红 3 条（277.9KB / 52.4KB / 90KB
    # 全在 4.x 的 bundle 体积记录行，当日口径为真）。⇒ 不是文字错了，是覆盖面少一处；
    # 登记这条带出处的豁免就是分卷的收尾动作（与 doc_meta 的历史行剥离、devlog 的名册同步
    # 是同一套「设计出来的摩擦」）。
    # 【2026-11-01 · §163 轮】**删掉一条陈旧豁免**（本守卫 D 通道自己判出来的，不是自愿）：
    # §152~§156 逐字搬进卷 11 之后，主文件里剩下的 §157~§162 已经没有一处需要这条豁免压住
    # ⇒「豁免陈旧：它挡的洞已不存在，删掉它（留着就等于给将来复述旧值开门）」。
    # 与下面卷 9 / 卷 10 / 卷 11 三条是同一套摩擦的两端：**搬卷 = 旧面变空 + 新面变窄**，
    # 两边都必须当场登记/清除，否则历史快照会掉出判据面。
    # 【2026-10-31 · §150 轮】**挪卷带来的连带**：本守卫按**路径前缀**豁免，而 §150 轮把
    # §139~§143 从主文件**逐字**搬进新卷 9 ⇒ 同一段历史文字换了文件就掉出豁免面 ⇒ D 通道
    # 5 条判红（316 / 325.27 / 335 / 329.98 KiB 都是当轮快照）。这不是文字错了，是**覆盖面
    # 少了一处**：搬卷必须同时在这里登记一条带出处的豁免（不登记 ⇒ 判红 ⇒ 逼出这次登记，
    # 与 `tools/_verify_devlog_volumes.py` 的名册同步是同一套「设计出来的摩擦」）。
    # 【2026-11-01 · §157 轮】**同一套摩擦第二次踩实**：主文件 1491/1500 撞顶 ⇒ §147~§151
    # 逐字搬进新卷 10 ⇒ 本守卫按路径前缀豁免、新路径不在面内 ⇒ D 通道当场判红 3 条
    # （344.65 / 107.17 / 347.00 KiB，全在 §149 那一轮的体积行，当日口径为真）。
    # ⇒ 不是文字错了，是覆盖面少一处；登记这条带出处的豁免就是本轮的正确收尾动作。
    # 【2026-11-01 · §163 轮】**同一套摩擦第三次踩实**：主文件 1449/1500 ⇒ §152~§156
    # 逐字搬进新卷 11 ⇒ 本守卫按路径前缀豁免、新路径不在面内 ⇒ D 通道会判红那些当轮快照体积。
    # ⇒ 不是文字错了，是覆盖面少一处；登记这条带出处的豁免就是搬卷的收尾动作。
    # 【2026-11-02 · §171 轮】**第四种形态（这次不判红，所以最容易漏）**：§157~§165 续搬进**同一个**卷 11
    # ⇒ 路径前缀**已经在面内** ⇒ D 通道照绿 ⇒ **守卫不会提醒你理由已经过时**
    #   （§157 那段 A9 叙事里的 344.65 / 107.17 / 347.00 KiB 就是这么被顺手盖住的）。
    # 处置两条：① 理由改成**实际覆盖面**（下表已改，14 轮）；② 实证它真的在承重 —— 删掉这条 ⇒
    #   D 通道当场判红 `docs/开发日志_卷11.md:69`（复述 347 KiB）、`豁免压制` 由 26 降到 25、
    #   还原后 5 PASS ⇒ 它不是「留着给将来抄旧值开门」的死条目。
    # 【2026-11-03 · §184 轮】第五次搬卷（立卷 12，搬 §166~§177）的一条**反向读数**：
    # 前三次搬卷都必须在这里登记一条带出处的豁免（不登记 ⇒ D 通道判红），这次**登记了反而判红**
    # ——「豁免「docs/开发日志_卷12.md」本轮一次都没压住」= 陈旧豁免那格自己咬人。
    # 真相是搬走的这 12 轮里**没有复述任何体积数字**（§166~§177 记的是守卫与判据，不是 KB）⇒
    # 覆盖面不需要扩。⇒ 已把那条豁免删掉；留这段注释是为了下一个搬卷的人不去"顺手补一条"。
    # 【§502 文档重构】原这里的两条（docs/analysis/后续路线_20261027.md 与 docs/reports/）
    #   已整体迁入 records/，不在本通道的扫描面内 ⇒ 按「豁免陈旧」口径删除
    #   （与上面 6 条同一理由；将来把 records/ 纳入面内须按实测重定基线）。
]

#: 扫描文件数下限（当轮实测 515）⇒ 路径写错 / 排除面过头导致扫描塌掉时**判红**，
#: 绝不把"一个文件都没扫"读成"没有复述"。
_MIN_SCAN_FILES = 480


def exempt_prefix_for(rel: str):
    for prefix, reason in _EXEMPT:
        if not reason.strip():
            continue
        norm = rel.replace(os.sep, "/")
        if norm == prefix or norm.startswith(prefix.rstrip("/") + "/"):
            return prefix
    return None


def restated_verdict(text: str, rel: str, allowed=None, stats=None) -> list:
    """行级：锚点与「数字 + KB 族单位」同时在场 ⇒ 该数字必须来自单源。

    ``stats``（可选）收三类计数：``anchor_lines``（锚点行）/ ``numbers``（提数字的行）
    / ``delta``（按**增量口径**放行的数字个数）⇒ 调用方**必须打印**它们，
    否则「放行」是静默的，与「根本没有东西需要放行」不可区分（本仓最忌的形态）。
    """
    allowed = allowed_kib_values() if allowed is None else allowed
    problems = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not _ANCHOR_RE.search(line):
            continue
        matches = list(_NUM_UNIT_RE.finditer(line))
        if not matches:
            continue
        if stats is not None:
            stats["anchor_lines"] = stats.get("anchor_lines", 0) + 1
            stats["numbers"] = stats.get("numbers", 0) + len(matches)
        if _DELTA_RE.search(line):
            if stats is not None:
                stats["delta"] = stats.get("delta", 0) + len(matches)
            continue
        for match in matches:
            value = float(match.group(1).replace(",", "."))
            if min(abs(value - a) for a in allowed) > _TOLERANCE_KIB:
                problems.append("%s:%d 文字里复述体积数字 %s（锚点行：%s）⇒ 与单源派生值"
                                "（预算 %s / 基线 %s / gzip %s / 余量 %s）都不符"
                                % (rel, lineno, match.group(0), line.strip()[:60],
                                   "%.2f" % budget_kib(), "%.2f" % measured_kib(),
                                   "%.2f" % gzip_kib(), "%.2f" % slack_kib()))
    return problems


def iter_scan_files(root: str):
    for rel_root in _RESTATE_ROOTS:
        abs_root = os.path.join(root, *rel_root.split("/"))
        if os.path.isfile(abs_root):
            yield rel_root, abs_root
            continue
        if not os.path.isdir(abs_root):
            continue
        for dirpath, dirnames, filenames in os.walk(abs_root):
            dirnames[:] = [d for d in dirnames if d not in _EXCLUDE_DIR_NAMES]
            for name in sorted(filenames):
                if not name.endswith(_TEXT_EXTS):
                    continue
                full = os.path.join(dirpath, name)
                yield os.path.relpath(full, root).replace(os.sep, "/"), full


def scan_floor_verdict(scanned: int, min_files: int = _MIN_SCAN_FILES) -> list:
    if scanned < min_files:
        return ["扫描面只有 %d 个文件（下限 %d）⇒ 扫描路径/排除面已坏，"
                "「没发现复述」不成立（fail-closed）" % (scanned, min_files)]
    return []


def exemption_verdict(hits: dict) -> list:
    """豁免体检：无出处 ⇒ 红；一次都没压住判红 ⇒ 陈旧 ⇒ 红。"""
    problems = []
    for prefix, reason in _EXEMPT:
        if not reason.strip():
            problems.append("豁免「%s」**没有出处**（理由为空）⇒ 豁免不能是逃生口" % prefix)
        elif not hits.get(prefix):
            problems.append("豁免「%s」本轮一次都没压住判红 ⇒ **豁免陈旧**："
                            "它挡的洞已不存在，删掉它（留着就等于给将来复述旧值开门）" % prefix)
    return problems


def restate_problems(root: str) -> tuple:
    """D 通道总入口。返回 ``(problems, 摘要 dict)``（摘要里的三类计数**必须打印**）。"""
    problems = []
    hits = {}
    stats = {"scanned": 0, "anchor_lines": 0, "numbers": 0, "delta": 0, "suppressed": 0}
    for rel, full in iter_scan_files(root):
        stats["scanned"] += 1
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            problems.append("%s 读失败 ⇒ fail-closed 判红（%s）" % (rel, exc))
            continue
        found = restated_verdict(text, rel, stats=stats)
        if not found:
            continue
        prefix = exempt_prefix_for(rel)
        if prefix:
            hits[prefix] = hits.get(prefix, 0) + 1
            stats["suppressed"] += len(found)
            continue
        problems.extend(found)
    problems.extend(scan_floor_verdict(stats["scanned"]))
    problems.extend(exemption_verdict(hits))
    stats["hits"] = hits
    return problems, stats


# --------------------------------------------------------------------------- #
# ⑥ E 通道：判别力自检（注入表 + 手写字面量名册 + 登记判定绑定）
# --------------------------------------------------------------------------- #

#: 合成样本：**故意**用字符串拼接写单位 —— 本文件自身也是 D 通道的扫描面，
#: 把「数字 + KB」原样写进来会被自己的判据咬，而豁免它等于给守卫自己开后门。
_UNIT = "K" + "B"
_SYNTH_CONST = (
    "import _verify_bundle_budget as _bb\n"
    "def %s():\n"
    "    size = getsize()\n"
    "    assert size <= _bb.BUDGET_BYTES, '超预算'\n" % JUDGE_FN
)
_SYNTH_LITERAL = _SYNTH_CONST.replace("_bb.BUDGET_BYTES", "%d" % BUDGET_BYTES)
_SYNTH_ARITH = _SYNTH_CONST.replace("_bb.BUDGET_BYTES", "300 * 1024")
_SYNTH_NO_IMPORT = _SYNTH_CONST.replace(
    "import _verify_bundle_budget as _bb\n", "import os\n")
_SYNTH_NO_FN = _SYNTH_CONST.replace(JUDGE_FN, "test_unrelated")

#: A′ 通道合成配置：与真实 ``vite.config.ts`` 同结构（同样只认字符串字面量）。
_CFG_OUTDIR = "outDir: '../backend/app/static'"
_CFG_ENTRY = "entryFileNames: 'assets/[name]-[hash].min.js'"
_SYNTH_CONFIG = (
    "export default defineConfig({\n"
    "  build: {\n"
    "    %s,\n"
    "    emptyOutDir: true,\n"
    "    rollupOptions: { output: {\n"
    "      %s,\n"
    "      chunkFileNames: 'assets/[name]-[hash].min.js',\n"
    "    } },\n"
    "  },\n"
    "})\n" % (_CFG_OUTDIR, _CFG_ENTRY)
)
#: 构建输出搬走（outDir 改口径）⇒ 单源目录必然对不上。
_SYNTH_CONFIG_MOVED = _SYNTH_CONFIG.replace(_CFG_OUTDIR, "outDir: 'dist'")
#: 命名去掉 hash ⇒ glob 里的 ``-`` 段没了，样例名匹配不上单源 glob。
_SYNTH_CONFIG_NOHASH = _SYNTH_CONFIG.replace(_CFG_ENTRY, "entryFileNames: 'assets/[name].js'")
_SYNTH_CONFIG_NO_OUTDIR = _SYNTH_CONFIG.replace(_CFG_OUTDIR, "sourcemap: false")
_SYNTH_CONFIG_NO_ENTRY = _SYNTH_CONFIG.replace(_CFG_ENTRY, "manualChunks: undefined")

_INJECTIONS = (
    ("单源自洽放行", lambda: single_source_verdict(), False),
    ("预算拉宽-N9本体", lambda: single_source_verdict(
        budget_bytes=MEASURED_BYTES + MAX_SLACK_BYTES + 1), True),
    ("预算低于基线", lambda: single_source_verdict(budget_bytes=MEASURED_BYTES - 1), True),
    ("余量上限荒谬", lambda: single_source_verdict(max_slack_bytes=BUDGET_BYTES), True),
    ("gzip口径填反", lambda: single_source_verdict(measured_gzip_bytes=MEASURED_BYTES), True),
    ("单源字段非正", lambda: single_source_verdict(measured_bytes=0), True),
    ("配置对账放行", lambda: config_verdict(_SYNTH_CONFIG), False),
    ("配置产物目录改口径", lambda: config_verdict(_SYNTH_CONFIG_MOVED), True),
    ("配置命名去hash", lambda: config_verdict(_SYNTH_CONFIG_NOHASH), True),
    ("配置缺outDir=红", lambda: config_verdict(_SYNTH_CONFIG_NO_OUTDIR), True),
    ("配置缺命名字段=红", lambda: config_verdict(_SYNTH_CONFIG_NO_ENTRY), True),
    ("配置空文本=红", lambda: config_verdict(""), True),
    ("入口HTML不在场", lambda: config_verdict(_SYNTH_CONFIG, has_index_html=False), True),
    ("实测=基线放行", lambda: size_verdict(MEASURED_BYTES), False),
    ("实测超预算", lambda: size_verdict(BUDGET_BYTES + 1), True),
    ("实测与基线脱钩", lambda: size_verdict(MEASURED_BYTES + MAX_SLACK_BYTES + 1), True),
    ("旁证放行", lambda: gzip_verdict(MEASURED_GZIP_BYTES), False),
    ("旁证脱钩", lambda: gzip_verdict(MEASURED_GZIP_BYTES + MAX_SLACK_BYTES + 1), True),
    ("判据读单源放行", lambda: judge_verdict(_SYNTH_CONST), False),
    ("判据写字面量", lambda: judge_verdict(_SYNTH_LITERAL), True),
    ("判据藏算术字面量", lambda: judge_verdict(_SYNTH_ARITH), True),
    ("判据不import单源", lambda: judge_verdict(_SYNTH_NO_IMPORT), True),
    ("判据函数被摘掉", lambda: judge_verdict(_SYNTH_NO_FN), True),
    ("判据文件空=红", lambda: judge_verdict(""), True),
    ("复述旧值", lambda: restated_verdict(
        "前端 bundle 预算当前 272 %s。" % _UNIT, "docs/x.md"), True),
    ("复述单源值放行", lambda: restated_verdict(
        "bundle 预算 %.0f %s。" % (budget_kib(), _UNIT), "docs/x.md"), False),
    ("无数字放行", lambda: restated_verdict(
        "bundle 预算见 tools/%s.py。" % MODULE_NAME, "docs/x.md"), False),
    ("锚点不邻接放行", lambda: restated_verdict(
        "日志尾部最多 256 %s（与本闸无关）。" % _UNIT, "web/backend/app/api/system.py"), False),
    ("增量口径放行", lambda: restated_verdict(
        "手写 SVG 图表库体积增量 ≤8 %s，不引依赖。" % _UNIT, "docs/x.md"), False),
    ("增量措辞去即红", lambda: restated_verdict(
        "手写 SVG 图表库体积 8 %s，不引依赖。" % _UNIT, "docs/x.md"), True),
    ("扫描面塌掉", lambda: scan_floor_verdict(0), True),
    ("豁免无出处", lambda: exemption_verdict_hijack(), True),
    ("豁免陈旧", lambda: exemption_verdict_stale(), True),
)


def exemption_verdict_stale() -> list:
    """注入「豁免一次都没压住」：追加一条**带理由**的合成豁免，用空 hits 判 ⇒ 必须红。

    ⚠ 与 `exemption_verdict_hijack` 同一理由：真实 `_EXEMPT` 可能为空（§503 后就是），
    不能靠"现有条目"来构造这一格，否则注入表在空列表下变成"预期红、实际绿"。
    """
    probe = ("__selftest_stale__", "自检：合成豁免（带理由）")
    _EXEMPT.append(probe)
    try:
        return exemption_verdict({})
    finally:
        _EXEMPT.pop()


def exemption_verdict_hijack() -> list:
    """注入「豁免理由被抹掉」：临时把 ``_EXEMPT`` 的第一条理由清空再还原。

    必须走生产函数（``exemption_verdict``）而不是在自检里另写一条比较 ——
    否则「判据跟着被测对象一起动 = 没有判据」（§129 轮 D2 的 M10 同款教训）。
    """
    # ⚠ 不能假设 `_EXEMPT[0]` 存在：2026-12-03 §503 文档重构把**全部**陈旧豁免清掉后
    #   列表为空 ⇒ 旧写法 `_EXEMPT[0]` 直接 IndexError，CI gate-static 当场红
    #   （本地 `dev.py guards` 走 plain 形态、不跑 --selftest，所以本地全绿看不见它）。
    #   ⇒ 改成**追加一条合成条目**并清空其理由：判的仍是「理由空白 ⇒ 不豁免」，
    #   与真实列表长度无关；finally 里 pop 掉，不留残留。
    probe = ("__selftest_no_reason__", "   ")
    _EXEMPT.append(probe)
    try:
        return exemption_verdict({probe[0]: 3})
    finally:
        _EXEMPT.pop()


#: 自检必须跑到的格：注入表 33 格 + 三道现仓在场核账。
#: ⚠ **必须是手写字面量，不许从 ``_INJECTIONS`` 生成** —— 从表生成的名册在「删掉表里
#: 一行」时永远不缺格（表少一行名册也少一格）⇒ 各条通道全绿（§129 轮 D2 变异实证 M10
#: 实测踩过）。核账格自己的 id 也写进名册 ⇒ 「摘掉某道核账的那次 `_check` 调用」
#: 会以「缺格」形式判红（M13 同款）；两道**名册核账**自己不登记、不进名册（自指）。
_INJECTION_CLASSES = (
    "单源自洽放行", "预算拉宽-N9本体", "预算低于基线", "余量上限荒谬", "gzip口径填反",
    "单源字段非正", "配置对账放行", "配置产物目录改口径", "配置命名去hash",
    "配置缺outDir=红", "配置缺命名字段=红", "配置空文本=红", "入口HTML不在场",
    "实测=基线放行", "实测超预算", "实测与基线脱钩", "旁证放行", "旁证脱钩",
    "判据读单源放行", "判据写字面量", "判据藏算术字面量", "判据不import单源",
    "判据函数被摘掉", "判据文件空=红", "复述旧值", "复述单源值放行", "无数字放行",
    "锚点不邻接放行", "增量口径放行", "增量措辞去即红", "扫描面塌掉", "豁免无出处", "豁免陈旧",
    "现仓判据在场核账", "现仓配置对账在场", "现仓豁免出处在场",
)


def _check(ran: set, problems: list, cid: str, ok: bool, msg: str) -> None:
    """核账格的**唯一写法**：登记与判定绑成一次调用。

    首版曾写成 ``ran.add(...)`` + ``if not ok: ...`` 两行 ⇒ 「只删 if 那行」仍然登记，
    摘掉判定没人管（§129 轮 D2 的 M13 实测）⇒ 绑成一个调用后，删调用即缺格。
    """
    ran.add(cid)
    if not ok:
        problems.append(msg)


def _selftest(root: str) -> list:
    problems = []
    ran = set()
    for cid, probe, want_red in _INJECTIONS:
        got = bool(probe())
        _check(ran, problems, cid, got == want_red,
               "注入「%s」判据与预期不符（预期判红=%s，实际判红=%s）⇒ 该格的判据被卸牙"
               "或生产判据被改坏" % (cid, want_red, got))
    # 真仓判据在自检里也必须零发现（否则"注入全绿、现状已坏"能被自检掩盖）
    live = judge_verdict(_lib.read_rel(root, JUDGE_REL.replace("/", os.sep), required=False))
    _check(ran, problems, "现仓判据在场核账", not live,
           "现仓 %s 未通过 C 通道：%s ⇒ 自检只验注入、不验现状 = 半条腿"
           % (JUDGE_REL, "；".join(live)))
    live_cfg = config_problems(root)
    _check(ran, problems, "现仓配置对账在场", not live_cfg,
           "现仓 %s 未通过 A′ 通道：%s ⇒ 单源抄的产物口径已与构建配置分叉"
           % (FE_CONFIG_REL, "；".join(live_cfg)))
    # 豁免表的**现状**也要有一格：注入格只验"抹掉理由会被抓"这个能力，验不了
    # 现表的理由有没有正在被抹掉 ⇒ 按"全部命中"喂进去，只剩「无出处」那一支会咬。
    live_exempt = exemption_verdict({p: 1 for p, _r in _EXEMPT})
    _check(ran, problems, "现仓豁免出处在场", not live_exempt,
           "现仓豁免表未通过出处核账：%s ⇒ 豁免必须有出处（自检只验能力不验现状 = 半条腿）"
           % "；".join(live_exempt))
    # ---- 名册核账（必须放在最后：前面每一格都要先登记上）----
    # ⚠ 这两道用**普通 append** 而不是 `_check`：它们自己不在名册里，若也登记就自指
    #   （"缺格"要先算、登记却在之后 ⇒ 永远缺自己的格）。口径与 §129 轮 D2 逐字同构。
    missed = [c for c in _INJECTION_CLASSES if c not in ran]
    if missed:
        problems.append("自检的注入名册缺格：%s ⇒ 这些格被删了或根本没跑到；"
                        "「摘掉一条断言」必须让自检变红，否则新立的口径没有牙齿" % missed)
    orphan = [c for c, _p, _w in _INJECTIONS if c not in _INJECTION_CLASSES]
    if orphan:
        problems.append("注入表里有格没进名册：%s ⇒ 名册不是从表生成的（故意的），"
                        "新增注入要同时补名册" % orphan)
    return problems


# --------------------------------------------------------------------------- #
# ⑦ 汇总与入口
# --------------------------------------------------------------------------- #

def channel_problems(root: str) -> list:
    """按通道返回 ``(通道名, problems, skip_reason)``。

    ⚠ 分通道出结果（而不是"一堆问题打一次"）是刻意的：PASS 行必须**只在**该通道
      真的零发现时才打 —— 否则「三条 PASS + 一条 FAIL」里那些 PASS 是白送的。
    """
    restate_found, info = restate_problems(root)
    art_problems, skip_reason = artifact_problems(root)
    return [
        ("A 单源自洽（预算/基线/余量三条不变量）", single_source_verdict(), ""),
        ("A′ 构建配置对账（%s ⇄ 单源目录/命名）" % FE_CONFIG_REL, config_problems(root), ""),
        ("B 产物实测核账（磁盘字节 + gzip 复算）", art_problems, skip_reason),
        ("C 判据读单源（AST：%s）" % JUDGE_REL,
         judge_verdict(_lib.read_rel(root, JUDGE_REL.replace("/", os.sep), required=False)), ""),
        ("D 数字复述核账（扫描 %d 文件 · 锚点提数字 %d 处 · 增量口径放行 %d 处 · "
         "豁免压制 %d 处）" % (info["scanned"], info["numbers"], info["delta"],
                              info["suppressed"]), restate_found, ""),
    ]


def check(root: str) -> tuple:
    """五条实体通道（A/A′/C/D 恒判，只有 B 需要产物）。返回 ``(problems, skips)``。"""
    problems, skips = [], []
    for _name, found, skip_reason in channel_problems(root):
        problems.extend(found)
        if skip_reason:
            skips.append(skip_reason)
    return problems, skips


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="前端 JS 产物体积预算（全部 chunk 之和）：单一事实源 + 守卫（N9）")
    ap.add_argument("--root", default=PROJECT_ROOT)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_bundle_budget =====")
    print("  单源：预算 %s（=%d 字节）‖ 登记基线 %s（=%d 字节 · %s 实测）‖ "
          "gzip%d 旁证 %s ‖ 余量上限 %s"
          % (kib(BUDGET_BYTES), BUDGET_BYTES, kib(MEASURED_BYTES), MEASURED_BYTES,
             BASELINE_AS_OF, GZIP_LEVEL, kib(MEASURED_GZIP_BYTES), kib(MAX_SLACK_BYTES)))
    print("  产物口径：%s / %s（A′ 通道与 %s 的 outDir + entryFileNames 逐字段对账）"
          % (ASSETS_REL, ARTIFACT_GLOB, FE_CONFIG_REL))

    if args.selftest:
        problems = _selftest(root)
        print("  判别力自检：注入表 %d 格逐格符合预期（注入与放行**双向**）✓ ‖ "
              "手写字面量名册 %d 格全部跑到（缺格/未入册均判红）✓ ‖ "
              "现仓在场三格（判据 / 配置对账 / 豁免出处）✓"
              % (len(_INJECTIONS), len(_INJECTION_CLASSES)))
        if problems:
            for line in problems:
                print("  FAIL  %s" % line)
            print("----- 结果：FAIL（%d 项）-----" % len(problems))
            return 1
        print("----- 结果：PASS -----")
        return 0

    for name, found, skip_reason in channel_problems(root):
        if found:
            for line in found:
                _lib.bad(name, line)
        elif skip_reason:
            _lib.skip("%s ⇒ %s" % (name, skip_reason))
        else:
            extra = "‖ %s" % artifact_note(root) if name.startswith("B") else ""
            _lib.ok("%s 零发现 %s" % (name, extra))
    passed, failed, skipped = _lib.counts()
    print("----- 结果：%d PASS / %d FAIL / %d SKIP -----" % (passed, failed, skipped))
    if failed:
        return 1
    if skipped:
        print("  ⇒ 环境缺失（未构建）⇒ 退出码 2：跳过**不等于通过**")
        return 2
    print("  ⇒ 体积口径只有单源一处；A/A′/C/D 四条通道恒判、B 已实跑 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
