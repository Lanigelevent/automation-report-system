# 文档索引（唯一导航与权威映射）

> **权威范围**：日常文档导航与登记（八份日常 + 公开项目引用台账）。
> **不是权威**：事实正文在各文档与源码；记录原文在 `records/`。

> **性质**：`docs/` 树内唯一导航。回答「读哪份、哪份权威、旧文档去哪了」。
> 维护规则：同一事实只在权威处写正文，其余位置只放指针；失效/被取代的文档不删，原文进 `records/`（归档非删除）。
> **合并说明**：2026-12-03 本次合并由 60+ 份说明性文档收敛为 8 份日常文档 + `THIRD-PARTY.md` + `records/` 原文；映射见 §7 与 `MIGRATION-2026-12-03.md`（内部记录，未随公开仓发布）。

## 1. 阅读路径

| 你是 | 从这里开始 |
|---|---|
| **要用它**（最终用户） | 根 [README.md](../README.md) → [USAGE.md](USAGE.md) → 卡住查 [TROUBLESHOOTING.md](TROUBLESHOOTING.md) §2 |
| **要改它**（维护者） | [ARCHITECTURE.md](ARCHITECTURE.md) → [CONTRIBUTING.md](CONTRIBUTING.md) → [TESTING.md](TESTING.md) → [DECISIONS.md](DECISIONS.md) |
| **要装/发它**（发版执行者） | [OPERATIONS.md](OPERATIONS.md) → `release/README.md`（内部记录，未随公开仓发布） → [TROUBLESHOOTING.md](TROUBLESHOOTING.md) §7–§8 |
| **要评估它** | 根 README（边界）→ ARCHITECTURE §1/§8（局限）→ TESTING §9（门禁边界） |
| **接手** | 根 [AGENTS.md](../AGENTS.md) → `memory/工作现场.md`（内部记录，未随公开仓发布） → `records/TODO.md`（内部记录，未随公开仓发布） → `records/开发日志.md`（内部记录，未随公开仓发布） 最近一轮「诚实边界」 |

## 2. 文档地图与权威范围

| 文件 | 权威范围 | 不管什么 |
|---|---|---|
| [README.md](../README.md) / [README.en.md](../README.en.md) | 门面：定位、十节摘要、入口 | 命令细节、契约全文 |
| `docs/INDEX.md`（本页） | 导航、阅读路径、权威映射、取数命令、高频上下文、复核规则 | 技术事实 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 定位、术语、分层、组件、数据流、集成、硬约束、架构局限 | 命令与环境（OPERATIONS） |
| [DECISIONS.md](DECISIONS.md) | ADR-1~10 索引 + 摘要 + 状态规则 | 论证原文（records/archive-2026-12-03-doc-restructure/ADR-*.md） |
| [OPERATIONS.md](OPERATIONS.md) | 环境、搭建、命令风险、数据落点、环境变量全集、配置键、备份/日志、发版入口、自动更新、签名摘要、CI、禁令 | 测试判据（TESTING） |
| [USAGE.md](USAGE.md) | 双路径使用流程、界面、参数、测点页、随机模型、备份回滚、输出规范、错误文案、已知问题 | 环境搭建（OPERATIONS） |
| [TESTING.md](TESTING.md) | 测试分层、门禁判据、防假绿、真机纪律、守卫/覆盖率/变异、WPS 升级预案、覆盖边界 | 工程纪律（CONTRIBUTING） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 铁律、红线、作用域纪律、提交、改动联动清单、审查自查、注释规范、归档条款、安全、陷阱 A 类清单 | 技术机制（ARCHITECTURE） |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | 症状→定位→处置→预防、用户速查、更新/门禁排障、陷阱稳定条目 | 陷阱台账原文（records/archive-…/工程陷阱清单.md） |
| [THIRD-PARTY.md](THIRD-PARTY.md) | 公开项目引用台账：来源与仓库地址、引用部分、位置、许可证、依据 | 各上游条款与 lock |
| `MIGRATION-2026-12-03.md`（内部记录，未随公开仓发布） | 本次合并策略、文件映射、去重、待确认、验证、回滚 | 日常事实 |

**根目录保留的权威原文（不并入日常文档）**：

| 文件 | 角色 |
|---|---|
| [AGENTS.md](../AGENTS.md) | 会话约束/命令/真机 E2E 纪律/作用域纪律的**唯一权威正文**（docs/CONTRIBUTING.md 为读者视图） |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | 门禁/审查清单/注释规范/归档条款全文（docs/CONTRIBUTING.md 为摘要） |
| `release/README.md`（内部记录，未随公开仓发布） | 发版流水线命令、判据与次序的**唯一权威** |
| `memory/`（内部记录，未随公开仓发布） | 仓内跨会话记忆（M1 工作现场 / M3 口径与偏好 / M4 会话日志）；不复制 `docs/` 事实 |
| `web/README.md` | Web 组件契约（接口一览与运行方式），保留原位 |
| [LICENSE](../LICENSE) | 许可证全文（Apache-2.0，2026-12-04 已与两版 README / `package.json` 同步） |

## 3. 唯一权威映射（冲突裁决）

| 事实类别 | 唯一权威 |
|---|---|
| 项目定位、能力、术语、架构约束 | `docs/ARCHITECTURE.md`（需求逐条定义原文见归档的需求规格） |
| 决策论证与状态 | `records/archive-2026-12-03-doc-restructure/ADR-*.md`（索引见 DECISIONS） |
| 环境/命令/配置/环境变量/发版入口/自动更新 | `docs/OPERATIONS.md`（发版流水线次序以 `release/README.md` 为准） |
| 行为规则（铁律/红线/作用域/真机纪律） | 根 `AGENTS.md` 与根 `CONTRIBUTING.md` |
| 测试与门禁判据 | `docs/TESTING.md` + 代码实体（`SUITES`、`_guards.toml`、`ci.yml`） |
| 待办与路线 | `records/TODO.md`（唯一待办源）；已完成历史在 `records/TODO_归档_已关闭.md` |
| 逐轮历史 / 发布说明 / 报告 | `records/开发日志*.md`、`records/releases/`、`records/reports/` |
| 坑的现象/根因/对策 | `records/archive-2026-12-03-doc-restructure/工程陷阱清单.md`（排障向摘要见 TROUBLESHOOTING） |
| 引用台账 / 归档口径原文 | `records/archive-2026-12-03-doc-restructure/开源项目引用记录.md`（现行摘要 = [THIRD-PARTY.md](THIRD-PARTY.md)）· `…/归档去向对照表.md`（**归档口径守卫直接读它**，见 `tools/_verify_archive_scope_coverage.py`）—— 两者按记录归档、不再编辑（2026-12-04 §509 裁定） |
| 版本号 | `src/monitor_tool/utils/version.py`（唯一写死处） |
| 会变的数字 | 一律现取（§4），不抄数值 |

## 4. 取数命令（数字现取）

| 量 | 取数命令 |
|---|---|
| 版本（开发） | `grep __version__ src/monitor_tool/utils/version.py` |
| 最近正式发版 | 读 `release/README.md` 头行「最近正式发版：…」 |
| exe 构建版本 | 右键 exe → 属性 → 详细信息（`年.月.日.HHMM`） |
| 主套件数 / 完整门禁数 | `py -3 tools/dev.py test`（末行总判定）；权威清单 `tests/run_all_tests.py::SUITES` |
| 后端契约例数 | `py -3 tools/dev.py contract` |
| 守卫条数 | `py -3 tools/dev.py guards`；清单源 `tools/_guards.toml` |
| 环境变量全集对账 | `py -3 tools/_verify_env_inventory.py` |
| API 端点数 | `grep -rn '^@bp\.\(get\|post\|patch\|delete\|put\)("' web/backend/app/api/*.py \| wc -l`（守卫 `tools/_verify_web_readme.py` 钉住） |
| 覆盖率阈值 | 读 `.gitea/workflows/ci.yml` 的 `--cov-fail-under` |
| 变异基线 | `py -3 tools/_verify_mutation_baseline.py` |
| 真机证据 | `py -3 tools/_write_e2e_evidence.py`（**无参 = 只核查现状**） |
| CI 红绿（逐 job） | `py -3 tools/_gitea_ci_status.py`（`0` 成功 / `1` 失败 / `2` 不可判定） |
| 本仓进程 | `py -3 tools/dev.py procs` |
| WPS 空闲 | `py -3 tools/_verify_wps_idle.py` |
| 文档份数/断链 | `py -3 tools/_verify_doc_index.py`（登记完整）‖ `py -3 tools/_verify_doc_links.py`（全仓链接）；两者锚点已于 §503 重指到现行结构（旧 `docs/` 结构不再参与判定） |
| 最近提交 | `git log --oneline -1` |

## 5. 高频上下文（接手先读）

- **当前阶段**：以 `memory/工作现场.md` 与 `records/TODO.md` 为准；本页不抄快照。
- **活跃约束**：三条产品硬约束（日期不归工具管 / PDF 版式与人工一致 / 宏与部件不得销毁）+ 铁律 7 条 + 三条交付红线 + 作用域纪律（见 ARCHITECTURE §7、CONTRIBUTING §1–§3）。
- **每轮开局**：根 AGENTS → memory/工作现场 → records/TODO 进度块 → records/开发日志 最近一轮「诚实边界」。
- **每轮收官**：回填 TODO 与开发日志（按既有分卷规则搬卷）→ 更新 memory → 跑门禁 → 发版（按 release/README.md）。
- **最高频的坑**：同名文件不能同时打开；COM 会永久阻塞；夹具必须链接兼容；禁用 `taskkill /im`；`data/` 永不碰。
- **冻结层纪律**：`records/` 只增不改，不参与日常复核；会话结束时不得把历史记录当待办、不回改历史节。

## 6. 文档复核规则（合并版统一声明）

- **所有者**：维护者团队（原各文档「所有者/复核期限/上次复核」字段由本页统一声明，日常文档头注只保留权威范围/不是权威/合并说明三行）。
- **复核期限**：常用文档（README、INDEX、ARCHITECTURE、OPERATIONS、USAGE、CONTRIBUTING、TROUBLESHOOTING）**每次发版或结构变更后复核**；专题文档（DECISIONS、TESTING）**每季度或对应机制变更时复核**；`records/` **不参与日常复核**（目录级豁免）。
- **上次复核**：2026-12-03（本次合并）。
- **判据与文档的关系**：判据只验文本属性（链接、结构、字段），**不验句子是否为真**；§4 的数字以现取为准。

## 7. 取代关系（本次合并）

| 原文档（现位置） | 现在读哪里 |
|---|---|
| `项目总览.md`、`需求规格_监测数据自动添加工具.md`、`兼容性评估_Excel与LibreOffice.md` | `docs/ARCHITECTURE.md`；原文在 `records/archive-2026-12-03-doc-restructure/` |
| `ADR-1`~`ADR-10` | `docs/DECISIONS.md`（索引+摘要）；原文在同目录归档 |
| `维护者指南.md`、`自动更新配置与运维手册.md`、`签名与根证书部署.md` | `docs/OPERATIONS.md`（拆分合并）；原文归档 |
| `用户手册.md`（+ 需求规格 §6/§7） | `docs/USAGE.md`；原文归档 |
| `故障排查Runbook.md`、`工程陷阱清单.md`（稳定条目）、`WPS大版本升级应对预案.md` | `docs/TROUBLESHOOTING.md`（升级预案另见 TESTING §8）；原文归档 |
| `AGENTS.md`、`CONTRIBUTING.md` | 根原文保留（权威）；读者视图 `docs/CONTRIBUTING.md` |
| `README_监测数据工具.md`（181KB 索引） | 本页；原文归档 |
| `文档与记忆机制.md`、`项目文档与记忆管理机制_通用规范.md` | 本页 §2/§4/§6；原文归档 |
| `质量流程手册_20261018.md`、`质量流程手册_第1章_框架与职责.md` | `docs/TESTING.md` §10（摘要）；原文归档 |
| `限差控制方案.md`、`软件接管方案_运算与回填.md`、`指南_变异基线登记与T6清债.md`、`签名与根证书部署.md`、`开源项目引用记录.md`、`归档去向对照表.md` | 摘要进 OPERATIONS/TESTING；原文归档（`开源项目引用记录` 与 `归档去向对照表` 仍以原文为权威台账） |
| `docs/TODO.md`、`TODO_归档_已关闭.md`、`开发日志.md` + 卷1~29、`docs/release/`、`docs/reports/`、`docs/analysis/`、`docs/archive/` | `records/`（原文迁移，见 `records/INDEX.md`） |
| `memory/会话日志/` | 活动副本仍在 `memory/会话日志/`；冻结快照在 `records/memory/会话日志/` |

## 8. records 导航（只增不改）

完整清单与豁免声明见 `records/INDEX.md`（内部记录，未随公开仓发布）；发布说明子索引见 `records/releases/INDEX.md`（内部记录，未随公开仓发布）。

| 路径 | 内容 | 纪律 |
|---|---|---|
| `records/TODO.md` + `records/TODO_归档_已关闭.md` | 待办唯一源 + 已关闭历史台账 | 只追加；完成时回填判据 |
| `records/开发日志.md` + `records/开发日志_卷1~卷29.md` | 逐轮工作历史（主文件 + 29 卷） | 逐字冻结，不回改标题 |
| `records/releases/` | 172 份发布说明 + 135 份 SBOM + 136 份 SHA256SUMS（共 443 份） | 只增不改 |
| `records/reports/` | 65 份审查/验收/评审报告 + `icons/` 资产 49 份 | 只增不改 |
| `records/archive/` | 旧 `docs/archive/`（51 份，含 engineering-assurance 目录） | 冻结 |
| `records/memory/会话日志/` | 16 份按日会话日志快照 | 冻结（活动副本在 memory/） |
| `records/archive-2026-12-03-doc-restructure/` | 本次合并前的说明性文档原文 + 旧工具记忆归档（103 份，含 analysis/ 与 workbuddy-memory/） | 历史快照，不用于现场决策 |

> ⚠ **目录级豁免声明**：`records/` 内文件是**原文迁移**，其内部相对链接基于旧 `docs/` 结构，**不保证可达**；不参与日常复核；不得据其历史快照推断当前行为——当前事实以 `docs/` 与代码为准。

## 9. 新增/修改文档的纪律

1. 新事实先判定类型：说明性 → 并入 8 份日常之一（引用台账单独维护，不新增平行文档）；追加型记录 → 进 `records/`；组件契约 → 保留原位并登记。
2. 改结构/版本/命令时，同步顺序：权威源（代码/配置）→ 对应 `docs/` 正文 → 本页登记 → README（若引用）→ 判据锚点。
3. 归档走「`git mv` + 篇首迁入声明 + 登记本页与归档去向对照表」，不物理删除。
4. 文档类守卫的锚点已于 §503 全部重指到现行结构（`docs/` 逐份 + `records/` 目录级 + `records/releases/` 逐份）；`records/` 内部历史链接按目录级豁免，不参与判据。