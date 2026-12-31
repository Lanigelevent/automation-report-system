# 贡献与工程纪律

> **权威范围**：铁律、红线、作用域纪律、分支与提交、提交前门禁清单、改动联动清单（改 A 别忘 B）、审查自查、注释/docstring 规范、归档条款、安全约束、陷阱台账的机制与 A 类清单。
> **不是权威**：根 [AGENTS.md](../AGENTS.md)（会话约束/命令/真机纪律）与根 [CONTRIBUTING.md](../CONTRIBUTING.md)（门禁/审查/注释规范全文）仍是**权威原文**；本文是读者视图与摘要。陷阱原文（A1~A34 全文、B 类判据全文）在 `records/archive-2026-12-03-doc-restructure/工程陷阱清单.md`（内部记录，未随公开仓发布）。
> **合并说明**：2026-12-03 由 AGENTS + CONTRIBUTING + 工程陷阱清单摘要合并；原文归档不删。

## 1. 铁律（7 条，违反即回退）

1. **守卫必须"打坏它必红"**：任何守卫/判据都要有变异实证（改坏 ⇒ 判红 ⇒ 还原 ⇒ 复绿，逐字节还原）。
2. **禁"静默假绿"**：环境缺失要显式 SKIP（退出码 2）并说明，不得当"通过"；不得用"跳过"当"验过"。
3. **ADR-6**：禁新增"读源码文本做字面断言"的守卫；行为判据（真实调用/产物读回/数据级）优先。
4. **孤儿闸门**：`tests/` 与 `tools/` 下新的测试资产必须登记进 `run_all_tests.py`（`SUITES` / `_TOOLS_DECLARED`），否则主入口直接 REFUSE(2)。
5. **行为变更要显式更新对应测试/快照并写明理由**（T13）；改 `src/**` 或 `web/**` 后**发版前必须重建 exe + 安装器**（T6）。
6. **覆盖率棘轮只升不降**（阈值现读 ci.yml；2026-12-28 A-37 WP-11 第二步 src 86 / web 90）；**增量覆盖率**（本次变更行 ≥ 90%）才是"不误伤加代码"的那条。
7. 注释与文档用**中文**；新增函数/类必须写 docstring（pre-commit 会拦）。

## 2. 三条红线（交付相关，违反=用户拿到错的程序）

1. **改 `src/**` 或 `web/**` 任一源码后，交付前必须重建 exe（+安装器）**：前端改动是 `npm run build` **和**重新构建 exe 两步；改了不重建 = 用户手里的程序是旧的（"前端有、exe 没有"与"core 修了、exe 没有"都实测踩过）。
2. **构建 exe 必须用 venv 解释器**：
   ```
   PYTHONPATH= web/backend/.venv/Scripts/python.exe -m PyInstaller --clean --noconfirm "packaging/监测报表平台_WebView.spec"
   ```
   用系统 `py -3` 会**静默产出废 exe**（无 WebView2 窗口，而校验脚本仍报全绿）——本坑已发生两次。
3. **不要并发驱动 WPS**：真机 E2E 期间不要再跑其他 COM 联调；**不要用 `taskkill /F` 杀 exe**（会留挂起 WPS 与孤儿工作簿）。真机三条补充纪律：同名文件不能同时打开（单用例后完全关闭 WPS）；COM 调用会永久阻塞（每段 COM 走子线程超时护栏，超时即放弃并留痕）；夹具对必须"链接兼容"（否则内容级判据假红，是夹具的错不是产品的错）。

**新增纯静态守卫必须同时进 CI**（两处缺一判红）；**只处理本仓**（见 §3）。

## 3. 作用域纪律（本仓特有 · 事故驱动，硬性）

**只处理本仓。** 任何进程/文件枚举**必须限定在本仓路径之内**：

- ❌ 禁止系统级进程枚举后读 `CommandLine`（如 `Get-CimInstance Win32_Process` 全量）——会把同机其它项目的命令行与路径读进上下文。
- ✅ 看本仓进程：`py -3 tools/dev.py procs`；✅ 看 WPS 占用：`py -3 tools/_verify_wps_idle.py`（只比映像名）；✅ 看 CI runner：`py -3 tools/runner_guard.py`（只读）。
- 🔴 **不要 `taskkill /im gitea-runner.exe`**（本机两套注册共用同一映像名，会带走正在跑活的实例；实测 CI 空窗约 8 分钟）。
- ✅ 查本仓文件用仓库相对路径或 `git ls-files`；确需读仓库外的**已知**依赖（CI 夹具镜像、便携 node），**只读那一处**，不做目录级漫游。报告结论时不转述其它项目的存在、路径或参数。
- 工具侧回归防线：`tools/_verify_no_shell_exec.py` 的作用域维度。

## 4. 分支与提交

- **分支**：单主干 `master`，直接提交；不开长期分支（需要长期并行时另议）。
- **提交信息**：`<类型>(<范围>): <主题>` + 正文分条列点：
  ```
  fix(gate): 修 D7c 假红 —— 逐轮前置不满足时应跳过而非判红
  feat(packaging): 安装器随 zip 交付（四件套白名单）
  docs(manual): 补两种安装方式与数据落盘位置差异
  refactor(test): 结构守卫迁移为行为守卫（ADR-6 批次1）
  ```
  类型：`feat` / `fix` / `docs` / `refactor` / `test` / `ci` / `chore`。
- **一次一事**：每个提交只做一件事，便于回滚与定位。分支从 `master` 切出时遵循 conventional commits。

## 5. 提交前门禁（按顺序跑完再提交）

```bash
py -3 -m ruff check --select F,I         # 硬门禁：F + I 必须 0（2026-12-28 WP-06 起 tests/ tools/ 已纳入 include；fixture/副作用导入行内 noqa）
web/backend/.venv/Scripts/python.exe -m mypy   # 静态类型全量 0 issues（Tk 按 ADR-7 排除）
py -3 tests/run_all_tests.py             # 主套件（纯 CPU，不需 WPS；条数现取）
cd web/frontend && npx tsc --noEmit && npm run lint && npm run build   # 改了前端必须跑
py -3 tools/_verify_doc_meta.py --selftest     # 文档里的套件数/门禁数/契约数须与实际一致
web/backend/.venv/Scripts/python.exe -m pytest web/backend/tests -q    # 后端契约
```

改动涉及以下情况还须补跑真机门禁（本机装了 WPS 就能跑，别以"沙箱跑不了"为由跳过）：

```bash
py -3 tests/run_all_tests.py --with-e2e --with-pack
py -3 tests/run_all_tests.py --with-e2e --with-pack --with-web
```

所有 pytest 调用点**必须带 `--basetemp`**（父目录须已存在且**必须是绝对路径**——`C:pt_x` 是盘符相对路径，pytest 会按 CWD 解释并在仓根造临时目录）：否则 Windows 收尾期 `cleanup_dead_symlinks` 抛 `PermissionError` ⇒ 覆盖率棘轮被静默跳过。

## 6. 审查清单（提交前自查）

- [ ] 门禁全绿（§5）
- [ ] 改动的依据与结论有证据（实测输出、文件:行、git hash），不靠回忆
- [ ] 新增断言/守卫带判别力自检（注入缺陷必须判红）——否则可能是恒真断言
- [ ] **"没找到 / 计数为 0 / 不存在"类结论先自证匹配器**（V-1）：① 手写必中样本必须命中 ② 形近不该命中的必须不命中 ③ 再对真数据下结论（实例：`(?<![A-Z\$])` 同时排除了 `$` 前缀 ⇒ `$P2` 绝对引用一律漏检）
- [ ] **判据失效与结果不符分开报**（V-2）：解析不出/模块不存在/找不到赋值 ⇒ 报"判据失效"，不得当通过也不得混报成"结果不一致"
- [ ] **交付物新鲜度不能只看符号存在**：`verify_exe_pyz §2d` 是单方向增量检查（常量翻转/只改函数体/删除符号一律判绿）⇒ 此类改动用值级校验或行为判据
- [ ] 涉及文档：同步所有相关处（版本号、套件数、命令、路径），历史轮次记录保持原样
- [ ] 未新增"读源码文本做字面断言"的守卫（ADR-6）
- [ ] 提交信息符合 §4 格式

## 7. 改动清单：改 A 别忘了改 B

| 你做了什么 | 还必须做什么 | 不做的后果 |
|---|---|---|
| 新增 `monitor_tool` 子模块 | 在 `packaging/*.spec` 的 `hiddenimports` 登记（**含父包**） | PACK 门禁反向校验判红；打包后运行期 `ModuleNotFoundError` |
| 新增 `tests/test_*.py` / `verify_*.py` | 加进 `SUITES`（或文件内 `NOT_IN_SUITES` 说明）**＋ 文件末尾 `__main__` 入口** | 孤儿闸门 REFUSE；缺入口 ⇒ 主套件里零输出被判 EMPTY 红（两条入口结论相反） |
| 新增 `tools/_uat_*` / `_smoke_*` / `_verify_*` / `_golden_*` | 在 `tools/_guards.toml` 加一条（其余清单由它派生） | 孤儿闸门 REFUSE 或守卫静默失效 |
| 改 UI 颜色/字体 token | 只改 `ui/theme.py`（唯一源） | `test_token_single_source` 判红 |
| 改版本号 | 只改 `utils/version.py`（发版前**先提交 bump 再构建**） | 三源漂移；`_verify_dist_freshness` 判红（A10） |
| 改 `web/frontend/**` 源码 | `npx tsc --noEmit && npm run build`（产物落 `web/backend/app/static`，不入库；node 不在 PATH 时用便携版并先加 PATH） | exe 里的界面仍是旧代码 |
| 改 UI 文案/入口/路由/首启引导 | 同批更新 `tools/_fe_flow_e2e.py` 的 J4 锚点登记、`tools/_uat_keyboard.py` 探针、必要时 `_visual_regression.py --update --reason`；跑 TESTING §7.1 的三把 | 判据与真实界面脱节（2026-12-29 实测：iOS 改版后 fe_flow 10 项、keyboard 2 项假红） |
| 新增 local 守卫无 `--selftest` | 在 `tools/_guards.toml` 该条写 `selftest_waiver`（≥24 字理由：A 类需真机/产物、B 类脚本本体即注入实证） | `_verify_ci_static_guard_coverage` 判据 ⑦ 判红 |
| 新增/修改全局快捷键 | 只改 `lib/shortcuts.ts` 登记表 + `App.tsx` 的 `Record<ShortcutId,…>`；跑 `shortcuts.test.tsx` / `ShortcutMap.test.tsx` / `_uat_keyboard.py` | 漏绑 tsc 红；地图与绑定漂移；单键快捷键误抢输入框 |
| 改导入页「自由填写/按步骤」两模式 | 两者共用同一 `handleFiles`/`runValidate`/生成回调（向导只做编排）；跑 `ImportWizard.test.tsx` / `ImportData.test.tsx` / `_uat_keyboard.py`（K11） | 两套口径漂移；向导静默放过未校验批次 |
| 改桌面日志输出 | 用 `from monitor_tool.utils.applog import app_logger`（stdlib logging；勿直接 `print`）；处理器动态取当前 stdout/stderr，不得把 `sys.stdout` 缓存在 handler 里；需 stderr 时 `extra={"stream":"stderr"}`；跑 `test_logging_bridge.py` / `test_log_redirect.py` / `test_log_sanitize_rotate.py` | 桌面 GUI 队列/时间戳丢失、Web SSE 看不到日志、同一条重复落盘或测试捕获失效 |
| 改批量删除/撤销窗口 | 排程只在服务端 `web/backend/app/undo.py`（先摘条目再执行；待删除排程原子落盘到 store 同目录 `pending_deletes.json`，重启后未到期按原 token 恢复、已到期补执行、损坏状态不删任何数据）；前端只做乐观隐藏 + 5 秒 toast；跑契约 `-k batch_delete` | 撤销做成前端 setTimeout ⇒ 刷新即丢窗口；定时器照删；重启补删不得碰坏状态文件 |
| 改「设置 → 数据校验」子卡 | 四处保存都必须在 PATCH 成功后调 `onChanged(['settings'])` 走定向重拉；失败不得请求重拉也不许静默 | 后端已改、界面坚持说没改（陷阱 A33；E2E 第一跑抓到的正是这个） |
| 改前端主 JS 体积 | 重建前端后跑 `tools/_verify_bundle_budget.py`；变大须在单源显式上调预算并回填基线（写理由） | B 通道判红；偷偷放宽余量 = 病灶复发 |
| SVG 图表上色 | 走 `style={{…}}` 而非 `fill=`/`stroke=`（Chromium 对 SVG 表现属性里的 `var()` 一律无效）；主题变量是裸 RGB 三元组，必须包 `rgb(var(--c-*))` | 整图退化黑填充/无描边；DOM 断言全绿也抓不到，必须目视 |
| 改桌面/Web 共用运行参数口径 | 单一源改 `core/run_params.py` 的 `coerce_*` 纯函数；常量仍在 `core/constants.py` | 双端口径漂移（同一输入两边结果不同） |
| 给 JS 下发大整数 | 禁止 >2^53 的 number（JSON.parse 丢精度）；时间戳用字符串 | 保存/比对类功能静默失效 |
| 移动/重命名文件 | 全库 grep 硬编码路径；检查 `.spec` hiddenimports；修文档相对链接 | 导入失败/打包缺模块/文档断链 |
| 改 `wps/` 下模块 | 守依赖方向：只有 `wps_com` 可引用 `core.template_recog` | `test_dep_direction` 判红 |
| 写盘相关改动 | 走 `core/macro_patch` 的 zip 原地替换；写完回读对账验证 | 静默销毁图表/图片/跨表公式 |
| 改真机套件的日报表夹具 | 外链逻辑一律走 `tests/_daily_links.py`；跑 `tests/test_daily_link_repoint.py` | 两份解析口径漂移 ⇒ 夹具"看着对齐"实则没对齐 ⇒ 内容级判据假红 |
| 改 T1 预平移写路径 | 跑 `tests/test_prefill_shift.py`（含变异实证：写一维数组/丢 null 语义/漏「本期/上期」/乱配后缀/相同也写/读侧长度不补齐/布尔放宽/闸门 fail-open/状态两态） | 该路径是唯一"工具自己写值"的路径 ⇒ 写错就是「上次」列永久错值且无报错 |
| 改 T1 状态口径 | 三态必须可区分（`disabled/applied/fallback`）；`fallback ≠ disabled`；日志只在启用过时打印 | 两态会把"这轮没提速"读成"开着"⇒ 掩盖 |
| 改天气取数日期对齐（`core/weather_align.py` / `weather_sync.set_weather_date`） | 改上游输入格（「上次时间」）而非覆盖 B2（会把公式永久改成常量）；日期写**整数序列号**（`core/column_insert.date_serial`）；写完显式重算并读回；链解析不出 ⇒ 一格都别写并留痕；跑 `tests/test_weather_date_align.py` + 真机 `verify_weather_live.py` | 报告把上一趟的天气当本期报出；或把客户表日期格改成常量（A29/A-17） |
| 改自动更新退出安装链 | argv 必须含 `/SILENT /NORESTART /SUPPRESSMSGBOXES /FORCECLOSEAPPLICATIONS`；「已交给安装器」标记先落盘再 `Popen`；三处过期暂存自愈要一起改；跑 `test_update.py` | 程序退了版本没变而安装日志是绿的；同一个包装两遍；升级后界面还挂着可再点的「已下载」 |
| 改 CI 覆盖率步 | 同步改 TESTING §6 的命令与阈值（两处同形） | 本地全绿、push 被增量覆盖率顶红 |
| 回答「还剩多少待办」 | 先跑 `py -3 -X utf8 tools/_ledger_open_markers.py`，**再逐条现量**（磁盘/代码/凭据） | 只凭回忆报"开着 0 条"不成立；只靠脚本会把 ✅ 条目正文里的「未做」误报成待办 |
| 新增文档/搬卷/归档 | 登记索引；搬卷同步 `VOLUME_RELS`/`ROSTER_TEXT`/跳转表/卷一览/份数段；归档走 `git mv` + 篇首迁入声明 | 文档守卫判红；链接断 |

## 8. 注释与 docstring 规范（摘要）

- **一律中文**；API 名/模块名/路径/标准术语保留原文。写**为什么**，不复述做什么。
- **模块 docstring 强制**（现状 100%）：至少一句职责；绕坑/依赖方向关键位置/对外契约须补背景段（写坑的编号与代价）。
- **函数/类 docstring 分级**：强制 = 公开 API、≥10 行函数、含隐藏约束/顺序依赖/副作用、跨模块调用（点明副作用/前置条件/为何不能换顺序）；建议 = 5–10 行含分支；免写 = dunder/单行 getter/纯转发/回调/测试函数。判据：删掉它读者会不会少知道一件事。
- **行内注释必须写**：常量阈值来源、绕过具体缺陷的原因（附陷阱名或日期）、顺序不可交换、刻意的性能取舍。禁止逐字翻译代码。**新注释写自解释理由**：不写裸 `§123` 轮次引用当理由，说明为什么这样做/不这样做；轮次号只作可选附注。
- **两条硬约束**：ADR-7 冻结层（`app_window.py` + `app_helpers.py`）不得因注释增行（守卫只减不增）；注释与代码同批修改。
- docstring 覆盖率统计**刻意不进门禁**（可选手跑，脚本见根 CONTRIBUTING §6.6）。

## 9. 归档条款（依据 ADR-5）

1. **判"该不该归档"**：某一轮次的现场记录（评审快照、带日期报告、方案资料）⇒ 进归档区；长期权威（ADR、手册、索引、陷阱清单、本文件）⇒ 留在主干。
2. **怎么归档**：`git mv`（保历史）；正文原貌不回改，只在篇首加**迁入声明**（日期/去处/为什么/现行数字看哪）；同步登记索引与归档去向对照表。
3. **随迁两件必做**：文件深一层 ⇒ 文内相对链接补 `../`（历史文档里的行内提及按"历史保真"保留原样，由对照表解释）；索引份数与分量同批改。
4. 文档里的数字：能现取就写现取命令；必须写的数要落在 `_verify_doc_meta.py::FILES` 覆盖面上，且每加一个落点对每条声称形态各注入一次错误数字确认判红。

## 10. 安全约束（摘要）

- 本地 API 默认带 token（外壳生成并注入）；`--no-token` 是显式逃生口；长期 token 不进查询串。
- `dailyPath` / `pdfPath` 必须落在允许根内（`pathguard.py`；用户登记入口 = 设置页「允许的目录」）。
- 写盘一律 `allow_nan=False` 兜底；非有限值/非法类型在入口就 400，不静默落库。
- **HTTP 出口统一走 `netguard.py::open_guarded`**（scheme/host 白名单）；新增网络请求不得直连 `urlopen`；出口前做 IRI→URI 转义（`encode_iri`，中文安装包名必需，A26）。
- **入库字节里不许出现新的具名凭证**：`tools/_verify_secret_baseline.py` 扫 `git ls-files` ⇄ `.secrets.baseline`，新命中即判红；取数失败同样判红（**绝不读成 0 命中 = 干净**）。无法识别的形式的不透明随机串不在其覆盖面（由代码评审 + `bandit -ll` + `--require-hashes` 兜）。
- **XML 解析口径**：本工具不自行解析客户 XML——生产侧按字节+正则或交给 openpyxl（loader 层拒绝外部实体）。只有"自带解析器"的代码（如 `tools/` 下用 `xml.etree` 读宏容器）**必须先过** `utils/xmlguard.py::dtd_safe_bytes`；反向也重要：别把 `dtd_safe_bytes` 塞进字节路径（会让 `_sheet_names` 在含 DTD 的真实表上识别失败）。
- 缺陷/需求用 `.gitea/ISSUE_TEMPLATE/`；PR 填 `.gitea/PULL_REQUEST_TEMPLATE.md` 并附**门禁实测输出**。
- **安全披露**：发现安全问题时私下报告维护者（不要开公开 issue），处置记录在 `records/` 留痕且不含原凭据。

## 11. 陷阱台账：机制与 A 类清单（摘要）

**追加规则**：每条必须有"判据"（能据以做判断的东西），不接受"要小心/多注意"。A 类 = 能自动拦的（必须有守卫且**验证过它会红**）；B 类 = 只能靠判断的（写清"下次遇到什么情况、按什么判据处理"）。同一坑踩第二次必须升级（变 A 类或收紧判据）。

| # | 坑（摘要） | 拦截机制 |
|---|---|---|
| A1 | tests/tools 的 F821 无人守（曾因 ruff 排除这两目录 ⇒ 只有 pre-commit 拦 F401/F821） | 历史：pre-commit + CI 同改 `--select F401,F821`；2026-12-28 A-37·WP-06 扩面后 tests/tools 纳入 pyproject ruff include，由 F,I 硬门禁统一覆盖 |
| A2 | 交付前 exe 与安装器构建号不一致 | `_verify_dist_hygiene.py` |
| A3 | 覆盖率棘轮只降不升（阈值是装饰） | `_verify_frontend_coverage_ratchet.py` |
| A4 | 孤儿套件：新增测试忘登记 ⇒ "崩了还报 ALL PASS" | 孤儿闸门（增量 + 全量） |
| A5 | ADR-7 冻结层静默膨胀 | `_verify_frozen_layer_budget` |
| A6 | 文档数字与实际漂移 | `_verify_doc_meta.py`（含 `--selftest`） |
| A7 | 语法错误（半角引号破坏字符串、`\n` 写坏） | ruff / 编译 / pytest 收集 |
| A8 | 测试构建污染 `dist/` 与 `build/`（交付 exe 被换成测试件） | `_verify_dist_hygiene` / `_verify_exe_icon` / `_verify_dist_freshness` 三条同红 |
| A9 | 开发日志搬卷后体积守卫判红（豁免按路径前缀） | 搬卷须在 `_verify_bundle_budget.py::_EXEMPT` 登记带出处的一条 |
| A10 | 发版次序反了 ⇒ 发完版 `_verify_dist_freshness` 红 | 先提交 bump、再构建 |
| A11 | 盘符相对路径把 pytest `--basetemp` 拉进仓根 | `_verify_archive_scope_coverage` 抓仓根新目录 |
| A12 | 替换脚本手打 `\n` ⇒ CRLF 文档混合行尾 | 脚本只允许一个 NL 源；行尾纯度判据 |
| A13 | 逐字节 sha256 钉在工作树上 ⇒ 两台机器两种指纹（autocrlf） | 基线按入库字节；换机重跑 |
| A14 | 中文文案里写 ASCII 双引号 ⇒ Python 语法错（错误信息指向括号） | 中文文案一律用「」 |
| A15 | exe 版本号按字符串比前三段 ⇒ 日号 <10 假红 | 版本段按数值比 |
| A16 | 一次性测试 CA 复用生产主体 ⇒ 装正式根后签名套件整批假红 | 测试 CA 用独立主体 |
| A17 | 把环境提供的稳定性当判据输入 ⇒ CI 独有抖动（mtime 排序） | 不依赖 mtime/环境顺序 |
| A18 | 机器特定 env 键按 job 抄写 ⇒ 第三个消费者拿到空串而 YAML 合法 | env 收 workflow 级单处声明 + `_verify_ci_forms` |
| A19 | 把"这台机装了"当成"runner 看得见"（SYSTEM 身份） | `ISCC_EXE` 等 workflow 级显式声明 |
| A20 | `.ps1` 含中文无 BOM ⇒ PowerShell 5.1 报"语法错误" | UTF-8 BOM 或纯 ASCII |
| A21 | 参数值以 `-` 开头用空格形态传 ⇒ argparse 当选项（只在 CI 露头） | `--args` 只用 `=` 形态 |
| A22 | 测试复刻被测代码的错误写法 ⇒ 两边一起错、判据全绿 | 测试与实现不共享同一错误假设 |
| A23 | 判据依赖的工具链没进依赖清单 ⇒ 该判据在 CI 上从没可能绿 | 工具链进依赖清单/显式 SKIP |
| A24 | "整轮蒸发"对一致型守卫无感（只提交没日志轮次） | 台账进度行 + 体积族判据 |
| A25 | 表格单元格写裸竖线 ⇒ 内容把行劈成额外列 | `_verify_ledger_tables` 类表格形状守卫 |
| A26 | 出口层没做 IRI→URI 转义 ⇒ 中文安装包名下载 502，契约测试结构不可见 | `encode_iri` + 真起 127.0.0.1 的用例 |
| A27 | `open(p,'wb').write(旧+新)` ⇒ 参数一抛文件已被截断 0 字节 | 脚本化改文件先写临时文件再替换 |
| A28 | 清场把本轮自己的实验现场一起删了 | 实验目录唯一命名 + 保留窗口 |
| A29 | 往 xlsm 写日期写 `datetime` ⇒ 被 WPS 按 UTC 存成前一天 16:00 | 一律写整数序列号 `date_serial` |
| A30 | 临时改一格再用后还原 —— 先查这一格后来被谁读过 | 临时改动必须显式登记与回收 |
| A31 | 把语义版本当单调 bump ⇒ 同日第二发指向未来日期而三处守卫全绿 | 版本轴口径 = 发布日期，同日只换构建号 |
| A32 | 文档锚只认理想文案 ⇒ 声明从未被对账（或把后文数字当声明） | 每条锚加判别力注入 |
| A33 | 界面「保存成功」toast 与开关真实状态可以完全相反（PATCH 后未定向重拉） | 契约 + `_fe_flow_e2e.py` J3 对账 |
| A34 | 出包前手改 `release/README.md` 头行 ⇒ 历史表自我取代 | 指针升齐必须在 `release.py` 之后；三段一律不手改 |

**B 类（只能靠判断，摘要）**：B1「以为有问题」式误判；B2 排障时把关键证据过滤掉；B3 含引号/反引号/`$`/`\n` 的文本传解释器；B4 判据自身有盲区；B5 自检缺"不改也应绿"的负向对照；B6「技术上能合、边界上不该动」；B7 测试依赖墙钟；B9 并发写者（工作区出现"我没改过"的文件）；B10 解释器/环境口径混用；Windows 编码/PowerShell 度量（B-n1~n7）；真机 E2E 三个"绿而无效"（B-n8~n10）；以及 B-n11~n33 的判据失效族（0 命中可能没扫、读到输出 ≠ 读到被量的东西、等待预算 < 持锁时长、判据验渲染器不验现场等）。原文见归档陷阱清单；排障向稳定条目摘入 [TROUBLESHOOTING.md](TROUBLESHOOTING.md) §7。
## 12. 核心术语中英对照（README 双语同译名，规范 §9.3）

| 中文 | English | 说明 |
|---|---|---|
| 汇总表 | summary workbook | 按监测期追加日期列的主表 |
| 日报表 | daily report | 经外部链接联动取数的报告表 |
| 观测日期列 | observation-date column | 每期追加的一列日期与数据 |
| 宏补丁 | macro patch | 对 WPS JS 宏（JSA）的注入与幂等重打 |
| 回读对账 | read-back reconciliation | 写后逐格校验，未成功不显示「完成」 |
| 限差 | tolerance limit | 夹取与超限判定用的阈值 |
| 本次变化 | current change | 本次值 − 上次值 |
| 累计偏差 | cumulative deviation | 本次值 − 初始值 |
| 真机 E2E | device E2E | 真实 WPS + 真实工作簿的端到端用例 |
| 版式一致 | layout parity | 导出 PDF 与人工在 WPS 中导出的版式一致 |

> 术语首次出现可句末解释；两版 README 与 `docs/` 使用同译名；新增核心术语时同批补本表（5–20 条为宜）。
