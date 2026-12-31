# 架构与需求概览

> **权威范围**：项目定位、边界、术语、分层与组件职责、一次运行的数据流、外部集成、硬约束、已知架构局限。
> **不是权威**：命令与环境见 [OPERATIONS.md](OPERATIONS.md)；门禁与套件见 [TESTING.md](TESTING.md)；需求逐条定义（FR-01~FR-23、C1~C7、§6~§9）原文在 `records/archive-2026-12-03-doc-restructure/需求规格_监测数据自动添加工具.md`（内部记录，未随公开仓发布）（历史快照）。
> **合并说明**：2026-12-03 由《项目总览》《需求规格 v3.6》《兼容性评估》合并重写；原文归档不删。

## 1. 定位与边界

**一句话**：在 WPS 表格中，对「汇总表」按配置追加一期或多期监测观测日期列，令「日报表」通过外部链接自动取到新数据，并按轮次导出与人工操作版式完全一致的 PDF（来源：需求规格 §1、项目总览 §一）。

**解决什么**：

- 把每天手工「加一列日期 + 抄数」变成一键完成（含多峰高斯随机数据注入）。
- 日报表联动刷新，逐轮导出带日期的 PDF。
- 数据接入产品线：现场原始数据上传 → 校验 → 列映射 → 数据快照 / 历史曲线 → 生成报表。

**明确不做**（需求规格 §1.2、§11）：

- 不解析、不校验、不生成任何业务日期（日期由汇总表内公式与宏自动续列决定）。
- 不生成方案/报告文档（代码中无 docx 生成能力）；不重写模板结构。
- 不做跨平台：不支持非 Windows、无 WPS（含 JSA 宏）的环境；Excel / LibreOffice 属架构层面硬阻断（见 §6）。
- 不做多实例并发调度；默认不联网。天气接管与汇总表内嵌 JSA 宏的天气 API 可一键全关，自动更新仅在配置更新源后启用。

**读者与场景**：实验室/监测站人员（最终用户）、维护者、发版执行者、排障者。

**运行环境前提**：Windows 10/11；WPS 表格（启用 JSA 宏）；Python 3.13+（`py -3`）与 Node.js `^20.19.0 || >=22.12.0` 仅开发/构建需要；桌面壳依赖 WebView2（缺失自动降级，见 §7）。

## 2. 术语表

| 术语 | 定义 |
|---|---|
| **汇总表** | 数据源工作簿（`.xlsm`，历史称「模板」）。内嵌 JSA 宏，含配置表 `_WeatherConfig` 与 10 张监测表 |
| **日报表** | 报告工作簿（`.xlsm`）。通过外部链接 `=[2]<表名>!<单元格>` 引用汇总表，自身不含监测原始数据 |
| **配置表** | 汇总表内名为 `_WeatherConfig` 的工作表，存放全部运行参数与工作表开关 |
| **单趟模式** | 宏一次批量追加所有日期列（`GEN_PERIODS>1`），随后导出 1 份 PDF |
| **逐轮模式** | 循环 K 次「追加下一期 → 联动刷新 → 导出 PDF」，每轮产出 1 份带日期的 PDF |
| **轮数 K** | 用户指定循环次数，整数 ≥1；超过 `ROUNDS_MAX=365` 钳到 365。K=1 或 K≥2 但不导出 PDF 时退化为单趟模式 |
| **自动续列** | 宏 `MF_AppendNextDateColumn()` 基于各监测表已有最大日期 + 配置间隔追加下一期 |
| **数据批次** | 用户上传的一份现场原始数据（内部存储历史称「数据集」） |
| **数据快照 / 历史曲线** | 只读浏览汇总表监测表末尾 N 行；`?mode=matrix` 的曲线/表格双视图 |
| **A 层自算抽样** | 工具接管部分监测表本期抽样值，算好后写常量（灰度名单：垂直位移 / 水平位移 / 坑外水位） |
| **T1 预平移** | 宏期 MANUAL + Python 预平移（唯一"工具自己写值"的路径），状态三态 `disabled/applied/fallback` |

## 3. 分层与组件

| 层/组件 | 职责 | 不负责什么 |
|---|---|---|
| `src/monitor_tool/core/` | 业务核心+**执行编排层**：模板识别、宏补丁（SSOT）、日期列、随机注入、PDF 导出、回读对账、会话/单趟/逐轮/T1 执行链（run_session/run_core 等编排 wps 层 COM 调用 —— 与 wps 并非单向纯隔离，见 §8 局限） | UI 呈现、网络服务 |
| `src/monitor_tool/wps/` | WPS 集成：COM 包装与超时护栏、弹窗看门狗、PDF、窗口特征注册表（`wps_registry.py`） | 业务判定 |
| `src/monitor_tool/ui/` | 主题 token 唯一源（`theme.py`，ADR-2）与少量 UI 组件（如 `backup_dialog.py`）；**Tk 兜底主窗实际位于包根** `src/monitor_tool/app_window.py` / `app_helpers.py`（ADR-7） | 业务逻辑 |
| `src/monitor_tool/utils/` | 底座：路径、日志（脱敏+轮转）、计时、COM HRESULT、`version.py`（版本唯一源）、`xmlguard.py` | 依赖上层任何包 |
| `web/backend/` | Flask 后端：任务编排（直接调用既有 `run_core`）、数据集解析/校验、SSE 进度、报表产物、安全治理（`netguard`/`pathguard`/token）、HTTP 交付调优（gzip/缓存/安全头） | 重写业务规则（一律复用 core） |
| `web/frontend/` | React 19 + TS + Tailwind；构建产物落 `web/backend/app/static`（不入库） | 被单独交付（随 exe 打包） |
| `web/desktop_shell.py` | exe 真正入口：起本地服务 → 建窗（WebView2）→ 四层降级；单实例、几何记忆、关窗保护、token 注入 | 业务实现 |
| `src/monitor_tool/app_window.py` | Tkinter 兜底界面（ADR-7：只保可开，不保功能对齐） | 默认交付形态 |
| `tests/` | 主套件；`run_all_tests.py::SUITES` 是权威清单（数字现取，不抄） | 生产代码 |
| `tools/` | 守卫、发版流水线、UAT；`dev.py` 为命令统一入口；`tools/_guards.toml` 是守卫注册表 | 随 exe 交付 |
| `packaging/` | PyInstaller spec + Inno Setup 安装器 | 业务逻辑 |
| `release/` | 发布物索引与流水线权威命令表（`release/README.md` 已入库） | 源码 |
| `memory/` | 仓内跨会话记忆（现场 / 口径 / 会话日志），不复制 `docs/` 事实 | 权威技术事实 |

依据：项目总览 §二/§三、维护者指南 §二、需求规格 §3.1。模块清单现取：`ls src/monitor_tool/core/*.py`。

## 4. 一次典型运行的数据流

Web 界面经 `POST /api/tasks` → 任务线程（COM 串行化 + CoInitialize）→ `engine._run_com` → 同一 `run_core`；桌面兜底与 Web 共用业务核心（项目总览 §四）。

1. **前置校验**（启动 WPS 之前）：K12 宏丢失硬校验 → TZFIX 修复标记预检（缺失仅告警）→ 占用/只读检查 → 随机参数在 `run_core` 会话内写回（ADR-1：隔离实例 `DispatchEx` 仅用于离线保存路径）。
2. **会话建立**：`Dispatch` WPS（复用已开实例，绝不重复 Open）→ 打开汇总表 → 打开日报表 → 看门狗线程（PID 会话归属 + 弹窗消纳留痕）→ mtime/size 快照。
3. **配置写回**：面板值 → `_WeatherConfig`（更新+补全）+ 工作表开关区块（仅单趟模式；逐轮模式完全不触碰日期生成参数）。
4. **宏执行**：逐轮模式循环 K 次 `MF_AppendNextDateColumn()` → 每轮联动刷新日报表 → 导出带当日日期的 PDF（重名守卫）；单趟模式执行 `一键合并执行`。静默模式强制开启。

> 宏契约（需求规格 §8.1）：`MF_AppendNextDateColumn()` 对 **10 张规范表**各追加 1 列——地表垂直位移、墙顶垂直位移、墙顶水平位移、立柱垂直位移、立柱水平位移、坑外水位、墙身测斜、支撑轴力、水压力、地墙应力；续列算法 = max(各表已有最大日期) + `GEN_INTERVAL_DAYS` 天，日期已存在则跳过该表；表级跳过条件 = `MF_IsSheetEnabled` 为假 / `openSheet` 或 `MF_DetectSheet` 抛错 / 无日期列 / 日期解析失败。
5. **落盘**：写前自动备份 → mtime 外部改动校验（命中即中止）→ 保存汇总表 → 日报表（独立写前备份）→ 仅关闭已保存的工作簿（C5）。
6. **回读对账**：openpyxl 只读回读，逐张启用监测表核对日期表头最末列，与宏返回的最末追加日期比对。
7. **收尾**：`RunResult` 结构化摘要（模式/轮数/日期区间/结束原因/PDF/保存/对账/K8 弹窗留痕）→ 日志 + 三档弹窗（ok/zero/warn）；有残留工作簿则不退出（C6）。

### 4.1 数据接入线（前道工序）

`上传数据 → 数据校验 → 生成报表`：解析（`parser.py`）→ 校验（`validator.py`，阈值/缺列/台账比对）→ 列映射（自动建议 + 确认即学习）→ 数据快照/历史曲线（只读、不驱动 WPS）→ 任务生成（与主线共用同一引擎）。需求定义 FR-17~FR-23 原文见归档的需求规格 §5。

## 5. 外部依赖与集成点

| 依赖 | 用途 | 约束 |
|---|---|---|
| WPS 表格（COM） | 打开/宏调用/保存/导出 | ProgID 白名单 `Ket.Application` → `ET.Application` → `et.application`（`core/constants.py::PROG_IDS`，只允许表格类）。⚠ **红线：不要再加入 `Kwps.Application` / `kwps.application`**——三者 LocalServer32 指向同一个 `wps.exe`，dispatch 到文字版会让表格专有属性报 `AttributeError`（2026-09-17 已删除这两项并由硬规则测试守住）。⚠ 需求规格 v3.6 §3.1 仍写「共 5 个」，为历史口径，与当前代码冲突——以代码为准 |
| 汇总表内嵌 JSA 宏 | 追加日期列、预填随机数据、识别表结构——**宏是数据引擎本体** | 宏存于 `xl/JDEData.bin`；Excel 另存会静默剥离 |
| openpyxl | 配置回写、离线保存、只读回读、解析上传件 | 不得 `wb.save()` 覆盖含宏工作簿（见 §8） |
| WebView2 / Edge | 桌面壳渲染（四层降级） | 缺失自动降级，功能一致 |
| Flask / waitress | 本地后端服务 | 默认 `127.0.0.1:8770`，带 token |
| 天气 API（彩云/和风/心知/Open-Meteo） | 宏内天气取数；2026-11-07 起工具也可自取（`MONITOR_WEATHER_TAKEOVER`） | 可一键全关；协议键见 OPERATIONS §5 |
| Node.js | 前端构建（产物不入库） | 出包前必须本机构建 |

**Excel / LibreOffice 不可用**（兼容性评估）：JSA 宏为 WPS 专有、Excel 读不到 `JDEData.bin`、LibreOffice 无 COM/JSA——脚本语言层与接口层硬阻断，不可用兼容层绕过；启动失败时工具按本机环境给出归因（`run_core._start_failure_hint`）。

> **发布/构建/DELIVER 的命令表**：权威在 ``release/README.md``（内部记录，未随公开仓发布） 的「发版流水线」节
> （命令、判据、编号与次序都以它为准；本文与 `docs/OPERATIONS.md` **均不复述九步**）。任何本文件
> 里出现的构建命令都只是示例，冲突时**以 `release/README.md` 为准**。

## 6. 部署与运行拓扑

- **便携 exe（绿色版，主形态）**：解压即用，`backups\`/`logs\`/`config\` 建在 exe 旁。
- **安装器 exe**：装 Program Files + 快捷方式 + 卸载器；Program Files 不可写时数据回退 `%LOCALAPPDATA%\监测数据自动添加工具\`；卸载不删用户数据。⚠ **不要删/改名/移动安装目录的 `_internal` 文件夹**（v2026.11.17 起形态；删了报 `找不到 python314.dll`）。
- **Web 形态**：源码直跑 `web/backend/run.py` + 前端 dev server；浏览器访问 `http://127.0.0.1:8770`。
- 数据落点、备份池与日志轮转的细节见 [OPERATIONS.md](OPERATIONS.md) §4、§7。

## 7. 关键设计约束（硬约束）

### 7.1 三条产品硬约束（README / 需求规格口径）

| 约束 | 含义与代价 |
|---|---|
| 日期不归本工具管 | 不读取、不计算、不写入任何日期值；日期由汇总表内公式与宏自动续列决定，换模板不用改代码 |
| PDF 版式必须与人工一致 | 默认 COM `ExportAsFixedFormat` 直出（无弹窗、不抢焦点）；同一 WPS 渲染引擎实测 8/8 页方向一致、像素差 0.0000%；`dialog` 保留为可选校验路径 |
| 宏与部件不得被销毁 | 写盘走 zip 原地替换；绝不 `wb.save()` 覆盖含图表/宏的工作簿（会静默剥离宏与 JDEData） |

### 7.2 工程侧不可违反的约束（需求规格 §3.2，编号 C1~C7）

| ID | 约束 | 违反后果 |
|---|---|---|
| C1 | 汇总表与日报表必须在同一 WPS 实例内同时打开并来回 `Activate` | 外部链接失效 → 列偏移 |
| C2 | 禁止"先关汇总表、再单独开日报表" | 列偏移复现 |
| C3 | PDF 只走 WPS 原生引擎，禁止第三方转换 | 换引擎即换渲染，分页与字体度量偏差 |
| C4 | 运行时 GUI 不得 `import dev_tools` | 破坏 exe 单文件自包含 |
| C5 | 保存失败的工作簿一律不关闭 | 把"保存失败"升级为"数据丢失" |
| C6 | 退出前检查 `app.Workbooks.Count`，仅当无残留工作簿才 `Quit()` | 连带关闭用户自己的文档 |
| C7 | 配置与日志写入失败必须告警，不得静默 `pass` | 用户误以为已保存 |

> **口径已裁定（2026-12-04 · §509）**：需求规格 §3.2 标题写「四条不可违反的约束」，表内实列 **C1~C7 共七条** —— 以**表体为准（七条）**，标题中的「四条」是笔误。原文属记录（只增不改），故在本文注明而不改归档；引用该节时一律按 C1~C7 七条计。

### 7.3 机制护栏（改动前必读，权威实现见源码）

| 机制 | 要点 | 权威实现 |
|---|---|---|
| 写后端 | 运行路径随机注入默认走 COM；`MONITOR_RANDOM_BACKEND=openpyxl` 可回退；两后端共用写计划单源 | `core/random_inject.py`、ADR-1 |
| 宏保全 | zip 原地替换「数据三件套」，保留 workbook/Content_Types/rels，排除 `xl/worksheets/_rels/`，回插 drawing 引用 | `core/macro_patch.py` |
| 弹窗看门狗 | 只操作 WPS 自身进程（映像名白名单）；消纳前留痕；标题含「错误/失败」拒绝自动确认 | `wps/wps_window.py` |
| 回读对账 | 写入后只读回读比对，失败收敛为 `report.error`，绝不抛错阻断 | `core/readback.py` |
| 限差判官 | 只判「夹取概率」与「落盘值自洽性」；不判"本轮是否施加了修正"（回读侧可证不可判定）；观察期只报告 | `core/limit_judge.py` |
| 规模护栏 | 跑前预算 G1 幻影列 / G2 公式总量 / G3 写入量，阈值取生产实测 2 倍，只告警不改 outcome | `core/template_health.py` |
| 双轨等价闸 | 确定性格（表头+上期列）精确相等；抽样格只统计等价（3×标准误） | `core/dual_track.py` |
| T1 三态 | `disabled/applied/fallback` 必须可区分；日志只在启用过时打印 | `core/run_core.py` |
| 备份轮转 | `.自动备份_`（写盘前，30 份/2GB/至少 5 份）、`.预运行_`（运行前 5 份） | `core/macro_patch.py` |
| 日志 | 落盘必脱敏、8MB 轮转；不可写永久降级到默认路径 | `utils/log.py` |
| 崩溃兜底 | 顶层异常写 `监测数据自动添加工具_崩溃日志.txt`（唯一要求用户回传的文件） | `src/app.py` |
| HTTP 交付与缓存 | 文本响应 gzip 协商 + 静态资源 ETag 压缩 LRU + 哈希资源强缓存 + API no-store；缺失 `/assets/*` 404；静态路径越界校验 | `web/backend/app/http_tuning.py` |
| 持久化原子写 | 主库/快照/事件分片统一严格 JSON（拒绝 NaN/Infinity）+ 临时件替换/失败清理/恢复回滚；2026-12-30 拆分：`store_schema.py`（schema/初始状态）、`store_backup.py`（损坏隔离/滚动快照/store_health/restore 混入类）、`event_store.py`（事件分片混入类） | `web/backend/app/store.py`、`web/backend/app/store_schema.py`、`web/backend/app/store_backup.py`、`web/backend/app/event_store.py`、`web/backend/app/file_io.py` |
| 日志路由（2026-12-30 拆分） | `_RunLogTee` 投任务事件流；`_TeeRouter` 进程级 stdout 按线程路由 + 引用计数装卸（engine 显式再导出） | `web/backend/app/engine_log.py`、`web/backend/app/engine.py` |
| 任务运行时（2026-12-30 拆分） | engine 1362→694 行：探测/超时/常量 → engine_probe；COM 执行路径 → ComRuntimeMixin；沙箱路径 → SimRuntimeMixin；运行时注册表/终态清扫 → engine_registry；TaskRuntime 只留生命周期/事件/心跳/收尾编排 | `web/backend/app/engine_probe.py`、`web/backend/app/engine_com.py`、`web/backend/app/engine_sim.py`、`web/backend/app/engine_registry.py`、`web/backend/app/engine.py` |
| 崩溃转储干净退出 | 正常关闭所有渲染层后末位 atexit 钩子把 pythonnet unload 退出噪音截回首行备注；真实崩溃保留 | `web/desktop_shell.py`、`utils/log.py` |
| 环境变量护栏 | 非法/非有限/超限/枚举外配置告警并回落默认，配置问题不让后端导入期崩溃 | `web/backend/app/env_guard.py`、`web/backend/app/config.py` |
| 路径策略 | `dailyPath`/`pdfPath` 必须落在允许根，否则 400；`resolve()+is_relative_to` 归一 | `web/backend/app/pathguard.py` |
| 本地 API 鉴权 | 默认生成 `MONITOR_API_TOKEN` 注入；长期 token 不进查询串，URL 只收一次性 `?bt=` | `web/desktop_shell.py`、`api/__init__.py` |

## 8. 已知架构性局限（诚实清单）

1. **真机链路依赖 WPS**：「版式与人工一致」靠 WPS 渲染引擎，进不了 push 门禁；`release-gate` 只在手动/夜间跑真机；CI 绿 ≠ 真机验过（证据见 `logs/e2e_evidence.json` 的 `verdict`）。
2. **自动更新未启用**：代码与判据在且 fail-closed，但没有公开清单主机——设计内未启用（见 OPERATIONS §9）。
3. **对外信任靠内部可信链**：内部 CA 压不住 SmartScreen「未知发布者」；对外信任走 GPO 根证书分发 + 内部可信源 + SHA256 清单。
4. **浏览器级验证不在 CI**：视觉回归、全键盘走查、跨页 E2E 需本机 Edge + 构建产物（TESTING §7）。
5. **只按既有模板工作**：不重写模板结构、不生成方案文档。
6. **A 层接管列「钉死」**：被接管的本期抽样列公式被替换为常量，改模板参数后该列不再重算（已登记为已知且接受的取舍）；遇到需重算用「重跑某一期」。行为判据见 `tests/test_sampling_apply.py::test_takeover_target_stays_constant_when_template_parameters_change`。
7. **`.1606` 构建不得分发**：该构建 A 层写错列（真机 48 格中 43 格不一致），已在 `.2251` 修好接线且开关默认关；`.1606` 产物仅作归档，发版入口与 dist 卫生守卫均显式拒绝。

## 9. 决策与原文指针

- 十份架构决策（ADR-1~ADR-10）的索引与摘要见 [DECISIONS.md](DECISIONS.md)；论证原文在 `records/archive-2026-12-03-doc-restructure/ADR-*.md`。
- 需求规格全文（FR 定义、参数规范、接口契约、验收清单）：`records/archive-2026-12-03-doc-restructure/需求规格_监测数据自动添加工具.md`。
- 系统地图原文（含逐版交付状态）：`records/archive-2026-12-03-doc-restructure/项目总览.md`（历史快照，不用于现场决策）。
- 兼容性评估原文：`records/archive-2026-12-03-doc-restructure/兼容性评估_Excel与LibreOffice.md`。