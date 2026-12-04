# MIGRATION · automation-report-system 文档合并记录（2026-12-03）

> **文件性质**：本次合并时点记录（非现行权威）；现行结构以 `docs/INDEX.md` 为准；后续已追加 `THIRD-PARTY.md` 与 `records/` 双件（开发日志/待办）。

> 依据：《通用说明文档编写手册》§十（合并与精简）、《文档包合并操作卡》automation 特例、样板 `docs-optimized/dev-agent/`。
> 执行范围：`<本机用户目录>\Desktop\docs-rebuild\automation-report-system`（独立 worktree；**未修改代码、未提交、未推送**）。
> 结论：说明性文档收敛为 **8 份日常文档**（INDEX / ARCHITECTURE / DECISIONS / OPERATIONS / USAGE / TESTING / CONTRIBUTING / TROUBLESHOOTING）+ README 双语 + `records/` 原文；旧 `docs/` 全部迁入 `records/`（记录类移入 `records/releases|reports|archive|memory`，说明性原文移入 `records/archive-2026-12-03-doc-restructure/`）。

## 1. 合并策略与数量变化

| 项 | 合并前 | 合并后 |
|---|---|---|
| 说明性文档 | `docs/` 根 62 份 + `analysis/` 15 份（含 181KB 索引、29 卷开发日志、10 份 ADR） | 8 份日常文档（+ README 双语 + 本 MIGRATION） |
| 追加型记录 | `docs/TODO.md`、`TODO_归档_已关闭.md`、`开发日志*.md`(30)、`release/`(398)、`reports/`(56+49 资产)、`archive/`(51)、`memory/会话日志`(16) | 原样在 `records/`（原文未改） |
| `docs/` 文件总数 | 631 | 9（8 份日常文档 + 本 MIGRATION；见 `ls docs`） |
| 发布说明 | 157 份（操作卡记 156 份，见 §4） | `records/releases/` 157 份 + `INDEX.md` 子索引 |

策略要点：**说明性可合并重写，追加型只迁移原文**；同一事实只保留一处正文，其余为指针；会变的数字一律改为现取命令；冲突用「⚠ 待确认」并给两种出处。

## 2. 文件级映射

### 2.1 说明性文档 → 8 份日常文档

| 原文件 | 新位置 | 处理 |
|---|---|---|
| `docs/项目总览.md` | `docs/ARCHITECTURE.md` §1–§7 | 合并；交付状态流水改为指针（历史快照在归档） |
| `docs/需求规格_监测数据自动添加工具.md` | `docs/ARCHITECTURE.md` §1/§2/§5/§7；`docs/USAGE.md` §9/§12；`docs/OPERATIONS.md` §5/§6 | 拆分合并；FR-01~FR-23 逐条定义保留在原文（归档） |
| `docs/兼容性评估_Excel与LibreOffice.md` | `docs/ARCHITECTURE.md` §5 | 结论与阻断机制合并 |
| `docs/ADR-1`~`ADR-10`（10 份） | `docs/DECISIONS.md`（索引+摘要） | 原文移入 `records/archive-2026-12-03-doc-restructure/` |
| `docs/维护者指南.md` | `docs/OPERATIONS.md` §1–§3/§7/§8/§12；`docs/TESTING.md` §1–§7；`docs/CONTRIBUTING.md` §7 | 拆分合并；「改动清单」保留 |
| `docs/用户手册.md` | `docs/USAGE.md` 全文；`docs/OPERATIONS.md` §4/§5 | 拆分合并；环境变量全集迁入 OPERATIONS |
| `docs/自动更新配置与运维手册.md` | `docs/OPERATIONS.md` §9；`docs/TROUBLESHOOTING.md` §7 | 拆分合并 |
| `docs/签名与根证书部署.md` | `docs/OPERATIONS.md` §10（摘要） | 摘要 + 指向归档原文 |
| `docs/WPS大版本升级应对预案.md` | `docs/TESTING.md` §8 | 执行清单与降级路径合并 |
| `docs/故障排查Runbook.md` | `docs/TROUBLESHOOTING.md` §1/§3–§8 | 全文合并（保留 CODE 锚点） |
| `docs/工程陷阱清单.md` | `docs/CONTRIBUTING.md` §11（机制 + A1~A34 索引）；`docs/TROUBLESHOOTING.md` §9（排障向稳定条目） | 索引/摘要进日常文档；全文归档 |
| `README_监测数据工具.md`（181KB 索引） | `docs/INDEX.md` | 导航/权威映射/取数命令重写；原文归档 |
| `docs/文档与记忆机制.md` | `docs/INDEX.md` §2/§4/§6 | 指针化；原文归档 |
| `docs/项目文档与记忆管理机制_通用规范.md` | `docs/INDEX.md` §6（引用） | 原文归档（外部规范原文） |
| `docs/质量流程手册_20261018.md` / `质量流程手册_第1章_框架与职责.md` | `docs/TESTING.md` §10（摘要） | 原文归档 |
| `docs/限差控制方案.md` / `软件接管方案_运算与回填.md` | `docs/ARCHITECTURE.md` §7（机制行）+ `docs/CONTRIBUTING.md` §7（改动联动） | 摘要；原文归档 |
| `docs/指南_变异基线登记与T6清债.md` | `docs/TESTING.md` §6 + `docs/CONTRIBUTING.md` §7 | 摘要；原文归档 |
| `docs/开源项目引用记录.md` / `归档去向对照表.md` | `docs/OPERATIONS.md` §1/§8（指针） | **仍以原文为权威台账**，原文归档（见待确认 #5） |
| `docs/analysis/`（15 份研究报告） | 无日常文档承接（按记录对待） | 原样移入 `records/archive-2026-12-03-doc-restructure/analysis/` |
| `docs/release/`、`docs/reports/`、`docs/archive/` | `records/releases/`、`records/reports/`、`records/archive/` | 原文迁移（不改写） |
| `docs/TODO.md`、`docs/TODO_归档_已关闭.md`、`docs/开发日志*.md`（30 份） | `records/` 根 | 原文迁移 |
| `memory/会话日志/`（16 份） | `records/memory/会话日志/` | **复制**（活动 append-only 目录保留原位） |
| `AGENTS.md`、`CONTRIBUTING.md`（仓根） | **保留原位**（权威原文）；读者视图 = `docs/CONTRIBUTING.md` | 不重写 |
| `web/README.md`（组件契约） | **保留原位** | 不合并（组件契约） |
| `memory/README.md`、`工作现场.md`、`口径与偏好.md` | **保留原位** | M1/M3 活跃记忆 |
| `README.md`（旧，51KB） | 被标准化 README 替换（链接改为仓内有效路径） | 旧内容被新 README 覆盖；历史见 git |

### 2.2 根目录 README 链接改动

| 原链接 | 新链接 |
|---|---|
| `docs/自动更新配置与运维手册.md` | `docs/OPERATIONS.md`（自动更新节） |
| `docs/用户手册.md` §11.1 | `docs/OPERATIONS.md`（环境变量全集节） |
| `docs/TODO.md` | `records/TODO.md` |
| `docs/开发日志.md` | `records/开发日志.md` |
| `docs/工程陷阱清单.md` | `docs/TROUBLESHOOTING.md` |
| 目录树 `docs/` 行 | 改为 8 份日常文档 + 新增 `records/` 行 |
| `release/README.md` | 不变（仓内存在） |
| `AGENTS.md`、`CONTRIBUTING.md`、`memory/工作现场.md`、`LICENSE` | 不变（仓内存在） |

## 3. 删除/压缩的重复内容（均可在原文中找回）

- 各文档的元信息块与「相关文档」表：复核规则由 `docs/INDEX.md` §6 统一声明。
- `README_监测数据工具.md` 的逐份登记清单：改由 `records/INDEX.md` 与 `releases/INDEX.md` 承接。
- 项目总览/维护者指南/用户手册之间重复的九步发版顺序、命令清单、套件数：收敛为「指向 `release/README.md` + 现取命令」。
- 需求规格与用户手册重复的运行参数表、PDF 命名、错误文案：只保留一处（USAGE §12、OPERATIONS §5/§6）。
- 工程陷阱清单的 A 类「判别力」全文列：保留索引与拦截机制，判别力细节留在原文。
- 用户手册逐版「本版要点」流水（约 160 行）：压缩为 v2026.12.3.1703 当前要点；逐版事实在 `records/releases/`。

## 4. 冲突与待确认项

1. **许可证冲突（最高优先）**：README（中英）按 2026-12-03「统一授权 Apache-2.0」写；本工作副本 `LICENSE` 仍是**专有 / 内部使用声明**。README、徽章、LICENSE 三者不一致。已在两版 README 许可证节标注「⚠ 待确认」，并以 LICENSE 文件为准；替换需维护者授权。
2. **需求规格「四条 vs 七条」→ 已裁定（2026-12-04 §509）**：以**表体为准（C1~C7 七条）**，标题「四条」为笔误；ARCHITECTURE §7.2 已改为裁定口径，原文属记录不改。
3. **ProgID 数量冲突（已按代码修正正文）**：需求规格 v3.6 §3.1 写「共 5 个（含 Kwps.Application / kwps.application）」，而当前 `core/constants.py::PROG_IDS` 只有 3 个且明确禁加 Kwps（2026-09-17 红线与硬规则测试）。ARCHITECTURE 按代码写 3 个并标注原文为历史口径。
4. **份数与操作卡不符（现取为准）**：发布说明实为 **157** 份（操作卡记 156）；`reports/` 顶层实为 **56** 份（任务书/索引记「51 份」是 2026-11-02 时点值，其后新增 5 份）。`records/INDEX.md` 与 `releases/INDEX.md` 都写现取命令。
5. **文件守卫锚点未重指**：`tools/_verify_doc_index.py`、`_verify_doc_links.py`、`_verify_doc_meta.py`、`_verify_devlog_volumes.py`、`_verify_runbook_anchors.py`、`_verify_env_inventory.py`、`_verify_bundle_budget.py` 等仍锚定旧 `docs/` 路径（如 `docs/用户手册.md` §11.1、`docs/故障排查Runbook.md`、`docs/开发日志.md`）。按合并规范「结构变更后判据锚点必须重指」，但这些属**代码修改**（本任务禁止），故记录为待办；在重指完成前，文档类守卫判红/判绿都不代表本包真实结构。
6. **历史快照时效**：`项目总览.md`、`README_监测数据工具.md` 等原文内的套件数/版本/交付状态是各自时点值（如 137/164 套件、v2026.10.22.1847 与 v2026.12.3.1703 并存）。合并文档一律改为现取，不继承旧值。
7. **`开源项目引用记录.md` 与 `归档去向对照表.md` → 已裁定（2026-12-04 §509）**：**保持归档**（凭据在 `records/`、守卫 `_verify_archive_scope_coverage` 直接读归档路径是既定口径，移回会牵动 docs 份数守卫且无收益）。现行摘要 = `docs/THIRD-PARTY.md`；归档口径原文在 `docs/INDEX.md` 指针段显式点名。
8. **`analysis/` 承接 → 已裁定（2026-12-04 §509）**：4 份仍为现行决策依据（T2 双轨等价闸设计 / engine 存活体复核 / 报警阈值改引用可行性 / 去WPS化可行性评估），权威原文留在归档原地，指针登记在 `docs/DECISIONS.md` §2.9；其余 11 份仅作历史。
9. **README 徽章**：许可证徽章与 LICENSE 不一致（见 #1）；平台/Python/WPS 徽章与构建文件一致，保留。
10. **`.gitea` 模板与 `web/README.md`**：属组件契约/协作资产，未并入 8 份；`docs/CONTRIBUTING.md` 只指路。

## 5. 验证结果

- **结构**：8 份日常文档 + INDEX + MIGRATION 全部 H1 唯一；标题层级无跳级（脚本核对）。
- **链接**：日常文档（README×2 + `docs/*.md`）相对链接**全部可达**（脚本逐条解析，见本次运行的校验输出：0 断链）；`records/` 历史链接按目录级豁免声明不保证可达（`records/INDEX.md` §3）。
- **事实抽检（≥5 处，均对照源码/文件）**：
  1. `ROUNDS_MAX = 365`（`src/monitor_tool/core/constants.py:136`）⇄ USAGE §5、ARCHITECTURE §2；
  2. `PROG_IDS` 3 项（`constants.py:152`）⇄ ARCHITECTURE §5（并纠正需求规格的 5 个旧口径）；
  3. `MONITOR_WEB_PORT` 默认 `8770`（`web/backend/app/config.py:156`）⇄ OPERATIONS §5；
  4. `KEEP_DIST = 5` / `KEEP_RELEASE = 3`（`tools/_plan_archive_cleanup.py:60-61`）⇄ OPERATIONS §8.2；
  5. `AUTO_BACKUP_KEEP = 30`（`src/monitor_tool/core/macro_patch.py:214`）⇄ USAGE §11；
  6. `一键添加Defender排除.bat` 存在 ⇄ OPERATIONS §8.2；
  7. `EXECUTED-PARTIAL` 判据存在（`tools/_verify_evidence_reconciliation.py:211`）⇄ TESTING §2；
  8. `dev.py gate = lint + test + contract + guards`（`tools/dev.py` 头部与子命令帮助）⇄ README 测试节。
- **门禁**：`py -3 tools/dev.py gate` 结果见 §7（未绕过、未放宽判据）。

## 6. 回滚方式

删除新 `docs/`、`records/`、`README.en.md` 并 `git checkout -- README.md` 即回到本 worktree 的原状（旧 docs 原文均在 `records/` 内，可直接移回；原仓库未改动、未提交、未推送）。

## 7. 门禁与校验运行记录

- **链接校验**：日常文档（`README.md`、`README.en.md`、`docs/*.md`，共 11 份）相对链接 **100 条，0 断链**（脚本逐条解析并检查目标存在；代码围栏与行内代码已剥离）。
- **结构校验**：11 份文档 H1 均唯一、标题层级无跳级、代码围栏成对（脚本核对，0 问题）。
- **`py -3 tools/dev.py gate`：未通过（rc=2，显式拒绝，非"通过"）**——首步即报：
  `[dev] 错误：找不到后端 venv 解释器：…\web\backend\.venv\Scripts\python.exe`
  原因：本 worktree 未创建 `web/backend/.venv`（该目录按 `.gitignore` 不入库），且 `py -3`（本机 3.15）未装 pytest/ruff，依赖不满足。**按纪律记录，未绕过、未放宽判据**。
  预期后续红项（本合并直接导致、需改代码重指锚点，本任务禁止）：`_verify_doc_index`（份数与路径）、`_verify_doc_links`（旧路径引用）、`_verify_doc_meta`（`FILES` 中的旧文档路径）、`_verify_devlog_volumes`（`docs/开发日志*.md` 已迁 `records/`）、`_verify_env_inventory`（权威清单随用户手册迁入 OPERATIONS）、`_verify_runbook_anchors`（Runbook 迁入 TROUBLESHOOTING）。
  复跑条件：创建 `web/backend/.venv`（`--system-site-packages`）并安装 `requirements-dev.txt` 后重跑 `py -3 tools/dev.py gate`；在此之前该门禁在本 worktree 无法给出有效结论。
## 8. 追加记录（2026-12-04）：README 十一章标准化 + 许可证同步

> 依据：《项目维护手册》README 编制操作卡（v3.6 §9）与《许可证同步操作卡》（2026-12-03 统一授权裁定）。

- **章节结构变更**（管理手册 §9.1 的 11 章固定骨架首次落地）：
  - `目录` 由第 1 章**后移为第 2 章**（顺序：项目简介 → 目录 → 适用场景 → 核心功能 → 安装与运行 → 配置说明 → 使用示例 → 目录结构 → 测试 → 贡献指南 → 许可证）；
  - 原 H2「关键决策」**降为 H3**，并入「核心功能」末尾（内容逐字保留；该章不在 11 章骨架内，不允许作为同级 H2 存在）；
  - 顶部补**语言切换入口**（H1 与徽章之间）：中文版指向 `../README.en.md`，英文版指向 `../README.md`；
  - 徽章改为**单行**（4 个：License / Platform / Python / WPS）；许可证徽章由 Apache-2.0 声明驱动，与替换后的 `LICENSE` 一致；本仓 CI 为 Gitea 内网，按规章**不挂 CI 徽章**，在「测试」节文字说明。
  - 两版同批修改、目录同步；锚点均为中文/英文标题归一形态（Gitea/GitHub 两端一致），`tools/_verify_doc_toc.py` 双向对账 PASS（实扫 2 份，20 条目录项）。
- **许可证同步（专有 → Apache-2.0）**：
  - `LICENSE` 以标准全文替换（201 行，版权行 `Copyright 2026 Lanigelevent`），旧专有声明不保留；
  - `web/frontend/package.json` 增 `"license": "Apache-2.0"`（构建清单四处同值）；
  - README 两版的许可证节与徽章同步；第三方依赖与其素材/业务数据不随代码授权，指向 `docs/THIRD-PARTY.md` 与 `requirements.txt`。
- **影响链接**：仅仓根两份 README 的目录锚点与供应商链接；其余文档对 README 的引用未变（`docs/OPERATIONS.md:4` 等指向 `release/README.md`，未受影响）。
- **门禁**：`dev.py guards` 55 PASS / 4 SKIP / 0 FAIL；`dev.py fe` 3 PASS；`_verify_doc_toc` / `_verify_doc_links` / `_verify_doc_meta` / `_verify_doc_index` / `_verify_bundle_budget` 全 PASS。

### 8.1 验收记录（2026-12-04 第二轮 · 按手册 v4.1 复核）

| 项 | 结果 |
|---|---|
| `tools/gen_readme_spec_table.py --check`（手册根） | PASS（v4.1，11 章） |
| `tools/check_manual_consistency.py`（手册根） | PASS（源 JSON ⇄ 规范 ⇄ 脚本一致） |
| `verify_readmes.py --self-test`（交付包） | 10/10 passed |
| `verify_readmes.py --root . --project automation-report-system` | **TOTAL ERRORS: 0**（两版各 21 条相对链接通过） |
| 结构 | 两版 H2=11：简介 / 目录 / 适用场景 / 核心功能 / 安装与运行 / 配置说明 / 使用示例 / 目录结构 / 测试 / 贡献指南 / 许可证 |
| 头部顺序 | H1（第 1 行）→ 徽章单行 4 个（第 3 行）→ 切换行（第 5 行，两项均为链接：简体中文指向 `../README.md`，English 指向 `../README.en.md`） |
| 目录 | 仅列 H2、不列自身；条目与标题逐字一致；锚点 = slug（英文第 5 章 `Installation & Usage` ⇒ `#installation--usage`） |
| 双语 | 中文版纯中文、英文版纯英文；英文 H1 用英文项目名；两版逐章对齐 |
| 术语对照 | `docs/CONTRIBUTING.md` §12（10 条中英对照，两版同译名） |
| 贡献指南必含项 | 分支/提交/门禁/评审 + issue 受理渠道 + 接收 PR + 行为准则/安全指针（§1/§6/§10） |
| 主体行数 | 中文 260 行 / 英文 258 行（≤300，代码块外 H1=1 / H2=11） |
| 仓库侧守卫 | `_verify_doc_toc`（2 份 / 20 条目录项）/ `doc_links` / `doc_meta` / `doc_index` / `bundle_budget` / `ledger_claims` 全 PASS，关键 `--selftest` 全过 |
| 渲染点验（Gitea） | ✅ **PASS（2026-12-04 §509 · 服务端渲染层）**：以 Basic 认证取仓库首页 HTML，按 `Accept-Language` 分取中英两版 ⇒ 两版均 **h2=11 · 目录条目=10 · 死锚 0 · 未覆盖 0 · 切换链接 2**（中文锚点经 URL 解码后与 `user-content-<标题>` 一一对应，英文版为 ASCII 直配）。复跑命令见下方「渲染点验复跑」。边界：未做视觉截图，点击行为是浏览器原生 `#fragment` 跳转（Gitea 不由 JS 改写锚点）⇒ 结构可达性已证，观感仍建议维护者扫一眼 |
| 渲染点验（GitHub） | 不适用：本仓无 GitHub 镜像（§9.6 单端） |

**渲染点验复跑**（Gitea，无需浏览器）：

```bash
# 依赖：本机 Gitea token 文件（Basic 认证用，值不落日志）
python - <<'PY'
import base64, re, urllib.request
from urllib.parse import unquote
tok = open(r"<用户目录>\.gitea_api_token", encoding="utf-8").read().strip()  # 换成维护者本机令牌路径
auth = base64.b64encode(("x:" + tok).encode()).decode()
url = "http://<gitea-host>:<port>/zcx/automation-report-system"
for lang, tag in (("zh-CN,zh;q=0.9", "zh"), ("en-US,en;q=0.9", "en")):
    h = urllib.request.urlopen(urllib.request.Request(
        url, headers={"Authorization": "Basic " + auth, "Accept-Language": lang}), timeout=25
    ).read().decode("utf-8", "replace")
    ids = re.findall(r'<h2[^>]*id="([^"]+)"', h)
    toc = [(unquote(a), t) for a, t in re.findall(r'<a href="#([^"]+)"[^>]*>([^<]{1,40})</a>', h) if a.startswith("user-content-")]
    print(tag, "h2=%d toc=%d dead=%s" % (len(ids), len(toc), [a for a, _ in toc if a not in ids] or "0"))
PY
```
