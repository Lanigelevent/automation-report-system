# 测试与门禁

> **权威范围**：测试分层与入口、通过判据与退出码、防假绿机制、真机 E2E 纪律、守卫注册表与判别力要求、覆盖率/变异口径、前端与浏览器级验证、WPS 大版本升级预案、门禁覆盖边界。
> **不是权威**：套件/契约/覆盖率的具体数字一律**现取**（`tests/run_all_tests.py::SUITES`、`py -3 tools/dev.py contract`、`ci.yml`）；命令环境见 [OPERATIONS.md](OPERATIONS.md)。
> **合并说明**：2026-12-03 由《维护者指南》《CONTRIBUTING》《WPS 大版本升级应对预案》《质量流程手册》摘要合并；原文归档不删。

## 1. 测试分层与入口

| 层 | 命令 | 说明 |
|---|---|---|
| 提交门禁 | `py -3 tools/dev.py gate` | lint + 主套件 + 契约 + 静态守卫（4 段；末行 `N PASS / M SKIP / K FAIL`） |
| 主套件 | `py -3 tests/run_all_tests.py` | 默认纯 CPU、无需 WPS；**套件清单以 `SUITES` 为权威**（条数现取，不抄） |
| 完整门禁 | `py -3 tests/run_all_tests.py --with-e2e --with-pack` | 含真机 WPS E2E（COM/外壳）与 2 个打包校验（PYZ 符号 + exe 内容级），需 WPS 与 `dist/*.exe` |
| 后端契约 | `web/backend/.venv/Scripts/python.exe -m pytest web/backend/tests -q`（或 `dev.py contract`） | 不在主套件入口里；同机并发有互斥锁（抢不到 rc=2） |
| 前端 | `py -3 tools/dev.py fe`（tsc + eslint + vitest） | CI 阻断 |
| 静态守卫 | `py -3 tools/dev.py guards [--base <上一发版提交>]` | 派生自注册表 `tools/_guards.toml`；有 CI 产物时自动按 ci.yml 传参，缺产物仍显式 SKIP(2) |
| CI 专属补跑 | `py -3 tools/dev.py precheck --base <上一发版提交> --keep` | 生成三份 coverage JSON 与两份 junit，并补跑增量覆盖率、冻结层、执行计数；`--keep` 供后续 guards 消费 |
| 增量覆盖率 | `py -3 tools/dev.py diffcov --base <上一发版提交>` | 本地复现 CI 的增量覆盖率（阈值读自 ci.yml） |

改哪里跑什么、断言数/覆盖率一律**现取**——本页不抄具体数字（会漂）。

## 2. 通过判据与退出码

- 退出码 `0` 通过 / `1` 有失败 / `2` 守卫拒绝（变异残留 / 孤儿套件未登记）或显式 SKIP。
- **显式 SKIP 会打印原因，跳过不等于通过**；"没跑过"与"跑过但被跳过"必须可区分（SKIPPED ≠ 通过）。
- **双通道判红**：既看退出码，也解析输出里的 `N PASS / M FAIL` 计数（防套件漏写 `sys.exit`）。
- 真机证据 `logs/e2e_evidence.json` 的 `verdict` 四态：`EXECUTED` / `EXECUTED-PARTIAL`（rc=0 但有套件被跳过，不是全绿，`_verify_pack_freshness` F2 会拒）/ `EXECUTED-FAILED` / `SKIPPED`。
- CI（`.gitea/workflows/ci.yml`）：push 跑 `gate-test` / `gate-static` / `gate-frontend` / `quick-gate`；`release-gate`（构建+签名+真机 E2E+打包校验）只在 `workflow_dispatch` 或夜间定时运行 ⇒ **push 的绿 ≠ 签名/真机验过**。

### 2.1 两份 CI 的分工（A-37 · WP-08，2026-12-28）

| 配置 | 触发与运行器 | 跑什么 | 绿标含义 / 刻意不跑 |
|---|---|---|---|
| 主仓 `.gitea/workflows/ci.yml` | push(master) / PR / `workflow_dispatch` / 夜间 schedule；自托管 Windows runner（`self-hosted`，host 模式） | push：`gate-test`（主套件+契约覆盖率、属性深度、变异棘轮、冻结层、增量覆盖）、`gate-static`（60 静态守卫、SAST/pip-audit/密钥基线）、`gate-frontend`（tsc/eslint/vitest/覆盖率/npm audit）、`quick-gate`（聚合）；`release-gate`（dispatch/schedule）：构建 exe+安装器、签名（SIGN_ENABLED）、WPS 探针、真机 E2E×5 + PACK | 主仓绿 = 本机真实环境全门禁；真机 E2E/PACK 只在 `release-gate` 跑，push 绿 ≠ 签名/真机验过 |
| 公开镜像 `packaging/public-mirror/.github/workflows/ci.yml` | 镜像仓 push(main)/PR/dispatch；GitHub-hosted `windows-latest` + `ubuntu-latest` | `python`：ruff(F,I) + 纯逻辑白名单单测（无 WPS/无 data/）；`frontend`：tsc/eslint + 纯逻辑 vitest 子集 | 镜像绿 = 无 WPS 环境可 lint/可跑纯逻辑/可构建前端；不含真机 E2E、业务数据、变异基线、覆盖率棘轮、打包校验（真机验证只在主仓） |

**ci.yml 瘦身结构（WP-08）**：叙事注释逐行迁出到 `records/reports/ci_yml_叙事注释归档_20261228.md`（按 job/step 归档，原文保留）。内联脚本下沉 `tools/`：`ci_venv_bootstrap.py`（后端 venv 自举，5 处复用）、`ci_inject_fixtures.py`（基准夹具注入，4 处复用）、`ci_frontend_build.sh` / `ci_frontend_test.sh` / `ci_frontend_coverage.sh` / `ci_frontend_release_build.sh`（前端四步）、`ci_build_installer.sh`（ISCC 暂存/校验/搬运）、`ci_wps_probe.sh`（WPS 占用+可驱动性探针）。⚠ 改 ci.yml 前先查读取面（方案写 29，现取 **31** 个引用文件：`tests/run_all_tests.py` / `tests/test_affected_selection.py` / `tests/test_ci_only_guards_locally.py` / `tests/test_gate_coverage.py` / `tests/test_signing.py` / `tools/_gitea_ci_status.py` / `tools/_guard_registry.py` / `tools/_guards.toml` / `tools/_mutation_pilot.py` / `tools/_no_mojibake.py` / `tools/_publish_public.py` / `tools/_verify_archive_scope_coverage.py` / `tools/_verify_channel_reconciliation.py` / `tools/_verify_ci_fixture_sync.py` / `tools/_verify_ci_forms.py` / `tools/_verify_ci_static_guard_coverage.py` / `tools/_verify_cov_thresholds_locked.py` / `tools/_verify_devlog_volumes.py` / `tools/_verify_doc_links.py` / `tools/_verify_doc_meta.py` / `tools/_verify_doc_meta_suite_discriminates.py` / `tools/_verify_frontend_coverage_ratchet.py` / `tools/_verify_frozen_layer_coverage.py` / `tools/_verify_ledger_claims.py` / `tools/_verify_pack_freshness.py` / `tools/_verify_pinned_deps.py` / `tools/_verify_secret_baseline.py` / `tools/_verify_wps_idle.py` / `tools/_write_e2e_evidence.py` / `tools/dev.py` / `tools/sign_dist.py`）——`dev.py precheck` 依赖 `-m pytest --cov=... --cov-report=json` 与 `_verify_diff_coverage.py` 行保持内联；`_verify_ci_forms` 依赖静态守卫步骤形态与签名步 `--expect-thumbprint`；`_verify_ci_static_guard_coverage` 依赖非注释行里的静态守卫脚本名；`_verify_pinned_deps` 同时审计 `ci_venv_bootstrap.py` 的 lock+hash 字面量；`_verify_pack_freshness` 解析 `release-gate` 的 `if` 与两处 `args=`。

### 2.2 本地守卫分级（43 条 local，逐条评审）

> 级别含义：**A** = 真机/产物/外部环境依赖（本地、发版前或夜间）；**B** = 一次性判别力实证（注入/变异/恢复演练，改对应判据时手跑）；**C** = 业务数据/模板对账（依赖 `data/` 或真产物；模板变更时手跑）；**D** = 开发期钩子/外部工具与取证（pre-commit、自举、安全取证/同步器）。注册表 `tools/_guards.toml` 的每条 `scope = "local"` 都带 `grade` 字段（43/43），与下表同源。
> 分级口径：**不强行把 A 类挪进 CI**（需要真机 WPS/浏览器/dist/业务数据，CI 上必然假绿或长期 SKIP）；B 类是「判据自身的判别力证明」，属建立/变更时手跑；C 类可在模板变更时本地对账，其中可由 `_verify_data_selfcheck` 覆盖的纯模板子集已在 `gate-static`；D 类服务于开发期/安全取证。CI 常驻的 60 条 static 守卫保持不动。
> 判别力凭据：static 60/60 带 `--selftest`；local 43 条中 21 条带 `--selftest`，其余 22 条在 `tools/_guards.toml` 逐条带 `selftest_waiver`（≥24 字：A 类需真机/产物/环境手跑，或 B 类脚本本体即一次注入→判红→还原实证），由 `_verify_ci_static_guard_coverage.py` 判据 ⑦ 强制（缺理由必红）。

| 级别 | 守卫 | 依据（首句） |
|---|---|---|
| C | `_verify_p1_write_plan` | P1 写入计划对账（2026-11-09 §290 建立 / §291 归因纠正）：把 MF_FixRateFormula 该写的每个格… |
| C | `_verify_fix_rate` | MF_FixRateFormula 规则对账（2026-11-08 §285）：把宏第三件算法搬成纯函数，与真跑过的表逐格比公式文本 |
| B | `_verify_fill_plan` | 预填/滚动计划的判别力自检（2026-11-08 §283）：把宏 _mfShiftCurrentToPrevious / _mfPre… |
| C | `_verify_formula_eval` | 公式复算判据：用受限求值器（_formula_eval.py，支持四则/幂/括号/引用/区间/ABS/ROUND/SIGN/CEILIN… |
| C | `_verify_gen_value_oracle` | 生成值复算器（只读）：自检 4 条（种子可复现 / 换行不同 / RAND 形态如实返回算不了 / 种子化可复算且落盘值落在噪声区间内）… |
| C | `_verify_derived_delta` | 派生量逐值对账：解析模板各表第 2 行的变化量（=(X2-Y2)*k）与速率（=N2/(U2-T2)）公式，用缓存值算一遍并与模板缓存逐… |
| C | `_verify_alert_limits` | 报警阈值基线对账：解析模板各表第 2 行的 IF(AND(x>=lo,x<=hi),正常,累计\|速率报警) 公式，与 tools/_al… |
| C | `_verify_weather_tables_sync` | 天气码表对账：src/monitor_tool/core/weather_text.py 的 WMO_CN / DESC_STANDAR… |
| C | `_verify_sheet_profile` | 表结构画像纯函数探针：--selftest 14 格（日期归一 / 四族判定 / 连续段裁剪 / 追加列退化） |
| B | `_verify_refactor_equivalence` | 需 --before <重构前 worktree>（git worktree add --detach 造） |
| A | `_verify_template_health` | 模板体检（幻影 UsedRange：WPS UsedRange 列数 vs openpyxl 内容列数） |
| A | `_verify_manifest` | 需 dist/*.exe |
| B | `_verify_s10_discriminates` | S10 上传名分配判别力独立复核（注入去 O_EXCL，ast.parse 校验 + no:cacheprovider，须 3 条判红）… |
| B | `_verify_settings_test_discriminates` | Settings.tsx 测试判别力（逐个注入缺陷→vitest 判红→还原→复绿 |
| B | `_verify_doc_meta_suite_discriminates` | P0-3 套件数漂移端到端判别力：把磁盘真实行改回陈旧数字后守卫必须判红 |
| B | `_verify_doc_meta_version_discriminates` | P0-1 版本指针三轴端到端判别力：改坏真实行后守卫必须判红 |
| B | `_verify_frontend_coverage_ratchet` | 证明前端覆盖率阈值真的会阻断（注入抬到 99 → vitest 必红 → 还原复绿） |
| A | `_verify_theme_switch` | UAT-E，需 tkinter GUI 真机跑（验主题切换运行时生效） |
| A | `_verify_ui_hierarchy` | UAT-F，需 tkinter GUI 真机跑（验视觉层级落地） |
| D | `_verify_docstring_new_defs` | docstring 增量守卫（本次暂存新增的函数/类按 CONTRIBUTING §6.3 判定 |
| A | `_verify_webview_exe` | A2 外壳 exe 验收，需 dist/监测数据自动添加工具.exe（先跑 PyInstaller 的 WebView spec） |
| A | `_verify_ui_web` | Web 面板 UI 门禁（布局溢出/可访问名/真渲染/引擎徽标 + 对比度硬门禁），需先起后端 |
| A | `_verify_web_rounds` | Web 侧真机逐轮+PDF 端到端（需后端 --wps com + 真机 WPS，约 30s） |
| A | `_verify_res_matrix` | 分辨率×比例矩阵门禁（29 档，需先起后端 + 本机 Edge，约 1 分钟） |
| A | `_verify_random_com` | 每表参数真机 COM 写回闸门（需真机 WPS，约 10s） |
| A | `_verify_dual_track_equivalence` | 双轨等价闸 CLI（T2 阶段 0）：比较两条产出路径的产品 |
| A | `_verify_acceptance_ws_e2e` | 验收补验 5 条真机项（A4/A5/A6/A11/A12，需真机 WPS，约 1 分钟） |
| A | `_verify_concurrency_limits` | 并发与边界 UAT（并发建任务/上传、大文件、超长名，约 20s） |
| A | `_verify_ui_interactions` | 界面真点击走查（11 段交互因果；默认自起隔离演示后端并清空演示批次，I4 空态可重复；venv 解释器，约 16s） |
| A | `_verify_failure_modes` | 失败模式与剩余能力面（A 段需 pywebview，约 30s） |
| A | `_verify_remaining_aspects` | 最后一批未覆盖项 G1-G5（需 venv 解释器 + 后端，约 45s） |
| A | `_verify_icon_contrast` | 图标对比度门禁（WCAG 2.1，需隔离 venv 的 Pillow） |
| A | `_verify_shell_wps_e2e` | A2 外壳→真机 WPS 端到端（外壳链路，需 --wps com 起后端） |
| A | `_visual_regression` | 视觉回归 runner（W1-5）：Playwright + 系统 Edge 截图 5 场景×2 主题，与 tests/visual_b… |
| D | `_sync_ci_fixtures` | CI 基准夹具镜像的显式同步器（§159，dev.py sync-fixtures 透传）：plan()/apply_sync() 用守… |
| D | `_verify_weather_upstream` | 真机批次判红时的第一步取证 + 「上游恢复了没有」的判定：判据 = HTTP 200 且 daily 里有非 null 值 |
| A | `_fe_flow_e2e` | 前端跨页交互 E2E（W3-1 ‖ §216 加 J4）：自起后端（--demo --wps simulated，绝不驱动 WPS）+ … |
| A | `_verify_pdf_fidelity` | 路线图 S8 / 手册 T05（§370 建立）：把『PDF 与人工导出像素差 0.0000%』从一次性实测升级成可重复判据 |
| D | `_bootstrap_external_tools` | §372 修 §371 查出的『目录曾经在过』病根：把 gitleaks/osv-scanner 从会话态 tools/bin/ 变成入… |
| D | `_verify_gitleaks` | 路线图 S7 / 手册 T08（§372 建立）：补 detect-secrets 当初关掉两个高熵插件时留下的『无具名格式不透明串』盲… |
| D | `_verify_osv` | 路线图 S6 / 手册 T06（§373 建立）：完全离线扫依赖漏洞 |
| D | `_probe_job_object` | §374 把『win32job KILL_ON_JOB_CLOSE 能否杀整棵 WPS 树』做成可复现机器判据 |
| A | `_verify_m1a_live` | §375 真机闭环：独占 WPS 下验证超时清场能秒级 kill WPS 进程树 |

## 3. 防假绿机制（别绕过）

1. **孤儿闸门**：`tests/` 与 `tools/` 下未被任何清单收录的测试资产 ⇒ `run_all_tests.py` 直接 `REFUSE(2)`。新增 `tests/test_*.py` 必须登记 `SUITES`（或文件内加 `NOT_IN_SUITES` 说明）**并在文件末尾加 `__main__` 入口**（缺入口 ⇒ 主套件里该套件零输出被判 EMPTY 红，而 `pytest tests` 聚合数照样正常）。
2. **变异残留前置**：开跑前检查源码里有没有 `MUTATION-TEST` 残留标记，有则拒跑。
3. **跳过凭据**：整文件被跳过时必须登记，否则判红。**两条通道先选对**：

| | 通道一：登记表 | 通道二：内联凭据（跟着 skip 文案走） |
|---|---|---|
| 适用 | 该文件在**任何环境**都全跳过（纯环境专用） | 同一文件在 A 环境执行、在 B 环境全跳过（典型：CI runner 无 WPS） |
| 填在哪 | `tests/_skip_declared.py::SKIP_DECLARED`（键=仓库相对路径） | 不用填——`tests/conftest.py` 自动把 WPS-COM 环境失败转成 skip，四要素内联进文案 |
| 判定 | `skip_declared_verdict()` | `skip_reason_verdict()`（读文案里四个标记词） |
| 四要素 | `reason`（必须环境类）/ `who` / `compensation` / `when`（到期失效） | 文案里 `原因=` / `责任人=` / `补跑=` / `复核=` |

- 选错后果：拿通道一登记"只在本机全跳过"的文件 ⇒ 开发机反向校验判红（越登记越红）；手工写 skip 却漏标记 ⇒ CI 判"凭据不齐"。
- 凭据**双向校验**：登记了但其实执行了 ⇒ 判红（陈旧凭据必须清掉）；真全跳了但没登记 ⇒ 判红。`when` 到期即失效。

4. **部分跳过也要凭据**（2026-12-27 · A-37 的 WP-05）：文件里**有用例执行、也有用例被跳过**时，每一条 skip 都得有凭据，否则判红。此前只要有一条执行就算绿——新加一个 `skipif` 就能把一条用例永远静默跳过，而门禁照绿。

| | CI 通道（`tools/_verify_ci_executed_count.py` 读 junit） | 本地通道（`run_all_tests.py::run_one` 读 `-rs` 摘要） |
|---|---|---|
| 认什么 | 文案内联四要素，**或** `tests/_skip_declared.py::SKIP_SITES` 里登记的已知跳过点（键 `文件::用例名`；所在组的 `when` 到期作废） | 文案内联四要素，或 `SKIP_REASON_PREFIXES` 里登记过的文案前缀 |
| 为什么不一样 | junit 带用例名，查得了表 | 摘要只有 `文件:行号`，查不了表——本机看得见、当场修 |
| 新加跳过点 | 判红；要放行就登记进 `SKIP_SITES`（写清归哪一组）或把四要素内联进文案 | 判红；把四要素内联进文案 |

- 存量 97 个跳过点 / 46 个文件已按 AST 盘点登记（117 个用例键、6 组）。`tests/test_inline_skip_credential.py` 带一条反向校验：登记指向的用例改名或删除 ⇒ 判红。
- 常驻 skip 已清零：`tests/test_dep_direction.py` 的磁盘级自检不再进默认收集（`--selftest` 或 `DEP_DIRECTION_SELFTEST=1` 时才成为用例）⇒ 主套件在本机恒为 0 skipped。
- 测试专用的**外部参照工具**（2026-12-28 · WP-04b）：`tests/test_xml_entity_hardening.py` 的参照解析器 lxml 钉在 `tools/external_tools.json`，自举到 `tools/bin/lxml-ref`（不入库）。它🔴**不进 venv、不进产品**（openpyxl 见到 lxml 就换解析器），只在测试子进程的 `sys.path` 里出现；未自举时该用例带内联四要素跳过（两条通道都认），目录在场但被换过（`HASH_MISMATCH`）则判红。**CI**：`gate-test` 在统一测试门禁前执行 `tools/ci_bootstrap_lxml.py`（内部调用 `_bootstrap_external_tools.ensure("lxml-ref")`，只认 READY，失败即阻断）⇒ CI 上活性用例真跑，不再固定跳过；本地开发机未自举时仍按内联四要素显式跳过。`tools/bin` 是不入库的外部工具落点，bandit（CI 的 SAST 步与本地消费者）用 `-x tools/bin` 跳过它——扫的是本仓代码，不是第三方包。

## 4. 真机 E2E 纪律（每个真机用例都必须遵守）

🔴 **同名文件不能同时打开**（WPS 报错）；**单个真机用例结束即完全关闭 WPS**（`tests/_wps_quiesce.py::quiesce_wps`：关本测试的工作簿 ⇒ 实例空了才 `Quit`）。生产侧**故意**不关汇总表 ⇒ 实例跨用例存活 ⇒ 同名冲突 ⇒ 整批挂到超时上限。

- **COM 调用会永久阻塞**（WPS 忙/有模态弹窗时）⇒ 真机代码每段 COM 都走子线程超时护栏（`_guarded`），超时即放弃并如实留痕。
- **不得并发驱动 WPS**；真机批次期间不得并行跑主套件/构建/其它真机套件。开工前 `py -3 tools/dev.py procs` 看本仓残留，`py -3 tools/_verify_wps_idle.py` 看 WPS 是否空闲（只比映像名；`WPS_IDLE=NOT_DRIVEABLE` + rc=1 是 runner 身份问题，不是代码问题）。
- **夹具副本必须唯一命名**（`tests/_e2e_fixture.py::make_pair`/`copy_unique`；不许 `copy2` 成 `汇总表.xlsm`/`日报表.xlsm` 固定名；副本不落基准目录）。
- **夹具对必须"链接兼容"**：日报表外链（`xl/externalLinks/_rels/*.rels` 的 `Target`）必须指向本次汇总表副本；`tests/_daily_links.py::repoint_daily_links` 纯 zip 零 COM 重定向。只改陈旧外链、`xlPathMissing` 断链绝不改、只改 `Target` 属性、目标是**规范名**（创建时冻结）。
- **同机只准一个真机批次**：带 `--with-e2e` 开跑抢 `logs/.e2e_batch.lock`（Windows 文件锁），抢不到 **rc=2 响亮拒绝**。并发会互相破坏（抢 COM + 共用残留清理层 ⇒ 整批红、单跑绿、失败套件游走）。
- **失败现场保留**：批次收尾 `[CLEAN]` 在本轮有真机套件判红时保留本轮新造的临时目录（窗口 = 一轮）并把路径列进日志；取证先读日志，别急着重跑。
- **证据链顺序**：真机批次 → 立刻写证据（`tools/_write_e2e_evidence.py --rc 0 --args="--with-e2e --with-pack" --event manual-local`，`--args` 只用 `=` 形态）→ 再跑门禁/主套件；主套件会覆盖 `logs/e2e_run_records.json`，此时再写证据会被降级为"不予采信"。**无参**运行该工具 = 核查现状（不写盘）。
- **整批红 ≠ 你的改动炸了**：先取证再定性——① 失败签名是否同一种（COM 错误码 vs 断言失败）② 基线上能否复现 ③ 历史失败档案有无同签名旧记录。

## 5. 守卫体系

- **单一注册表**：`tools/_guards.toml`（`[[guard]] id/path/purpose/scope/selftest/local_consumer`）。新增守卫 = 在注册表加一条；孤儿闸门登记、CI 静态守卫清单、本地消费者表都由它派生。
- **新增纯静态守卫必须同时进 CI**：① 加进 `.gitea/workflows/ci.yml` 的阻断步 **且** ② 加进 `tools/_verify_ci_static_guard_coverage.py` 的 `CI_STATIC_GUARDS` 清单——两处缺一，该守卫自身判红。"不在 CI 的守卫等于没有守卫"。
- **判别力实证（铁律）**：任何守卫/判据都要"打坏它必红"：注入缺陷 ⇒ 判红 ⇒ 还原 ⇒ 复绿（逐字节还原，sha256 相同）。没验证过会红的守卫等于没有守卫。
- **禁止新增"读源码文本做字面断言"的守卫**（ADR-6）：行为判据（真实调用/产物读回/数据级）优先；确有价值的字面断言须注明「行为等价断言已由 X 覆盖」。
- 守卫红先判断**文档错还是判据错**：判据错就改判据并补反向对照；文档错就改文档，**不许放宽判据来"通过"**。

## 6. 覆盖率与变异

- **总量棘轮只升不降**：阈值现读 `.gitea/workflows/ci.yml` 的 `--cov-fail-under`（2026-12-28 A-37 WP-11 第二步 src 86 / web 90；§209 由 74 升上来）。**增量覆盖率（本次变更行 ≥ 90%）**默认只在 CI 执行；本地必须先产 CI 同形态产物，再由 `guards --base` 消费（陷阱 B-n17）。
- 本地全量补跑：先 `py -3 tools/dev.py precheck --base <上一发版提交> --keep`，再 `py -3 tools/dev.py guards --base <上一发版提交>`。`precheck` 按 ci.yml 单源生成三份 coverage JSON 与两份 junit，并逐条执行增量覆盖率、冻结层覆盖率、执行计数；产物缺失时 guards 仍显式 SKIP(2)，不会伪造 PASS。基线要取上一发版提交，不是 `HEAD~1`。
- 单路复现：`py -3 tools/dev.py diffcov --base <上一发版提交>`；契约/外壳两路用 `--scope web/backend/app` / `--scope desktop_shell`。
- 逐文件下限由 `tools/_verify_frozen_layer_coverage.py::FILE_FLOORS` 判（唯一真值源，现值以文件为准）；冻结层（`app_window.py`/`app_helpers.py`）行数预算只减不增。
- **变异基线**：`tools/_mutation_baseline.json`；给新模块登记要动三处 `EXPECTED_MODULES` / `EXPECTED_TESTS` / `SCORE_FLOORS`（另加 `MIN_MUTANTS`），登记后**本体与 `--selftest` 都要跑**。分数与杀死数只升不降；survived 必须写 ≥40 字等价理由且**实测**不能推演。详见 `records/archive-2026-12-03-doc-restructure/指南_变异基线登记与T6清债.md`。
  - ⚠ **算子覆盖面如实口径**（2026-12-29 审阅）：目录只含决策运算符（比较 / 布尔 / not）与方向翻转，不含算术运算符与数字字面量 ⇒ 得分是**这批算子**的判别力，不是通用变异覆盖率；共登记 **155 模块 / 4282 变异体 / 4155 杀（97.03%）**：§554 补登 `readback_advance`/`readback_pre`/`template_precheck`/`weather_cache`；2026-12-29 扩面登记 `xlsx_limits`/`origin`/`http_tuning`/`matrix_preview`/`env_guard`（五模块补边界判据后均实测 1.0）；2026-12-31 A1/A2/A4/A4b/A4c/A4d/A4e/A4f/A4g/A4h/A4i/A4k/A4l/A4m/A4n/A4o/A4p/A4q/A4r/A4s/A4t/A4u/A4v/A4w/A4x 架构拆分将 `engine_log`/`engine_probe`/`engine_com`/`engine_sim`/`engine_registry`/`event_store`/`store_backup`/`weather_sheet_probe`/`limit_parse`/`random_param_domain`/`template_bin`/`wps_deadline`/`tpl_helpers`/`weather_verdict`/`run_shift_plan`/`template_discovery`/`run_single_common`/`com_state`/`template_macro_checks`/`run_rounds_pure`/`engine_runtime`/`template_patch_ops`/`sampling_parser`/`sampling_eval`/`sampling_shape`/`store_seed`/`store_bulk`/`random_inject_detect`/`random_inject_plan`/`wps_window_ui`/`wps_pdf_uia`/`wps_pdf_files`/`run_session_diag`/`run_session_finish`/`run_core_env`/`run_core_context`/`run_core_prep` 单列（engine 141→63+9+13+35+12+9+23、store 79→47+12+20、module_autofill 95→61+34、limit_judge 122→59+63、random_inject 222→138+84→17+75+46、template_patch 86→85+1→22+63、wps_window 90→88+2→43+45、tplconfig 49→23+26、module_autofill 61→42+19、readback 82→61+21、weather_sync 60→43+17、run_shift 88→29+59、macro_patch 69→56+13、run_single 25→17+8、com_guard 32→29+3、template_recog 80→55+25、run_rounds 57→40+17、engine 63→40+23、template_patch 85→22+63、sampling 185→49+96+40、store 47→32+10+5、random_inject 138→17+75+46、wps_window 88→43+45、wps_pdf 154→75+64+15、run_session 82→34+23+25、run_core 73→18+10+11+34，总量不变）；其余 core 模块（如 `constants`/`template_patch_jsa`/`template_steps`/`template_vba`）在该算子目录下 0 变异体（无决策算子）⇒ 不构成缺口。

- ⚠ **本地 pre-commit 的范围**（QA-08）：自动钩子只拦静态快检（ruff F,I / 孤儿 / docstring / 编码 / 配色 / secret）；**不跑 pytest**，eslint/tsc 为 pre-commit 的 manual 阶段（本机 node 便携不在 PATH）。行为回归以 CI `gate-test`/`gate-frontend` 或本地 `py -3 tools/dev.py gate` / `fe` 为准；提交前请显式跑门禁。

## 7. 前端与浏览器级验证

- CI 阻断：`tsc --noEmit` + ESLint（版本以 `web/frontend/package.json` 为准）+ `vitest`（数字以 `npm test` 输出为准，不抄）。
- 本机三把（都**不在 CI**，需本机 Edge + 构建产物）：
  - `web/backend/.venv/Scripts/python.exe tools/_visual_regression.py`：5 场景 × 2 主题逐像素比对（阈值 8 灰阶 / 5e-5）；有意变更才 `--update --reason "为什么改"`（理由进 `logs/visual_env/update_history.jsonl`）；源码改了没重建前端 ⇒ rc=2。
  - `web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py`：自起后端（`--demo --wps simulated`，绝不驱动 WPS），J1 生成全旅程 / J2 跨页与持久 / J3 设置跨层对账（§216 起含 J4 键盘可达与焦点顺序）。
  - `web/backend/.venv/Scripts/python.exe tools/_uat_keyboard.py`：真实按键走查 K1~K12（需人先把后端起在 `--base`）。
- 缺 Edge / 缺 Playwright / 前端未构建或产物比源码旧 ⇒ **rc=2 显式跳过**，不当通过。
- 改 `web/frontend/**` 后建议三把一起跑；视觉基线按默认「舒适」密度截图，改密度令牌默认值会让基线全变。


### 7.1 发版前手动 UAT 回归清单（2026-12-29 建立）

个人开源自用口径下没有外部用户反馈通道，发版前在本机按以下组合留证；结果写入发布说明的「验证/诚实边界」或 `records/开发日志.md`。**任何一项 FAIL 先分诊**：UI 改版/文案变化导致的登记表或探针漂移 ⇒ 同批更新判据（不得放宽）；产品回归 ⇒ 阻断发版。

| 项 | 命令 / 前置 | 验收口径（2026-12-29 实测：`v2026.12.29.2016` / `41e85622`） |
|---|---|---|
| UAT-A exe 首启 | `web/backend/.venv/Scripts/python.exe tools/_uat_exe_first_launch.py`（需 `dist/*.exe`） | 主窗口出现 / 进程存活 / store.json / 自然退出 / window.json；**5 PASS / 0 FAIL / 2 显式 SKIP**（SKIP 有定向覆盖） |
| UAT-B 真实用户旅程 | `web/backend/.venv/Scripts/python.exe tools/_uat_user_journey.py`（需真机 WPS） | 选文件→跑轮→PDF→预运行/自动备份→撤销字节级回运行前；**17 PASS / 0 FAIL**；跑后 `tests/_wps_quiesce.py` 收尾并 `_verify_wps_idle.py` 自证 |
| UAT-D 小屏 GUI | `web/backend/.venv/Scripts/python.exe tools/_uat_small_screen.py`（tkinter） | 16 PASS / 0 FAIL |
| 产品能力 HTTP C1–C11 | 临时数据目录起 `--wps simulated` 后端 → `tools/_uat_product_capability.py --base` | **30 PASS / 0 FAIL**（C7 已登记产物可下在短流程无终态任务时只给信息提示，由 UAT-B/J1-9 覆盖） |
| 前端跨页 E2E | `web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py` | J1–J4 **36 PASS / 0 FAIL**；改 UI/路由/文案后必须同步 J4 登记表（`KB_SHELL_ANCHORS`/`KB_ROUTE_ANCHORS`）并跑 `--selftest`（现 **18/18**） |
| 视觉回归 | `web/backend/.venv/Scripts/python.exe tools/_visual_regression.py` | 5 场景 × 2 主题 **10 PASS**；有意变更才 `--update --reason` |
| 全键盘走查 | 临时数据目录起后端 → `tools/_uat_keyboard.py --base` | K1–K12 + S1 **13 PASS / 0 FAIL**；改快捷键/文案/焦点顺序后同步 K 探针 |
| 备份恢复演练 | `web/backend/.venv/Scripts/python.exe tools/_uat_backup_restore_drill.py`（需 WPS；需当前文件 ≠ 最新 `.预运行_` 快照） | **9 PASS / 0 FAIL**；UAT-B 结束会撤销回运行前，故演练前须先把同一轮的真实自动备份覆盖当前文件制造“跑完发现跑错了”现场 |

- **UAT-C 已退役**（WebView 形态下 Win32 定位失效）；覆盖由 UAT-A + `_verify_shell_wps_e2e.py` + `_verify_webview_exe.py` 承接。
- **联动硬规则**：改 `web/frontend/**` 的文案、入口、路由、折叠/引导逻辑 ⇒ 同批跑 `_fe_flow_e2e` + `_uat_keyboard` + `_visual_regression`，并更新三者的登记表/探针/基线；改 `src/**` 或 `web/**` ⇒ 发版前重建 exe 后再跑 UAT-A/B/D（T6）。
- **测试隔离**：主套件 `tests/conftest.py` 自动把 `monitor_tool.core.settings.SETTINGS_PATH` 重定向到临时目录；新增测试不得写真实 `config/settings.json`。
- **UAT 依赖口径**：本机 UAT 所需 Playwright 实测 `1.66.1`（装在 `web/backend/.venv`，不入依赖契约/不进产品/不进 CI）；缺包、缺 Edge、前端产物过期一律 rc=2 显式跳过。依赖安全/新鲜度按季度用 CI 的 `pip-audit`/`npm_audit` 复核一次并记录。
- **夜间定时 CI**：`on.schedule`（`cron: '0 18 * * *'`）已实测会触发（run 6185，2026-12-29 02:00 +08）；首班失败已分诊为两项非产品缺陷——自托管 runner 上 vitest 默认 forks 并发 worker 启动超时（已限制 `--maxWorkers=4`）与 `test_soak_longrun` 终态状态可见早于事件分片刷盘的测试竞态（已改为等待分片落盘）。下一班观察待次日复核。

### 7.2 自用 dogfooding 记录模板（每版至少一次）

```
日期/版本：2026-__. __.__ / 构建 ____
场景（选一）：完整跑一期 / 重跑某一期 / 撤销本次运行 / 查看 PDF / 设置与快捷键 / 低分辨率
操作步骤：
耗时与观感（哪一步慢/卡/困惑）：
期望 vs 实际：
可复现性：必现 / 偶发（次数）
结论：无问题 / 记入 TODO / 阻断发版
```

- 每次发版后至少完成 1 条真实使用记录（含真机模板完整跑一次、检查 PDF 与撤销/重跑至少一项）；记录放在 `records/开发日志.md` 或 `memory/会话日志/`，每月回看并转成 TODO。无新增问题也要写一句「本版无新增问题」。

### 7.3 周期复验节奏

- **每次 UI/文案/路由改动**：`_fe_flow_e2e` + `_uat_keyboard` + `_visual_regression`（联动规则见 §7.1）。
- **每次发版**：§7.1 全套 + `python -m pytest tests/test_soak_longrun.py`（本机约 13s，防事件分片/资源回归）。
- **每月**（或 runner 环境变更后）：`py -3 tools/dev.py precheck --base <上一发版提交> --keep` → `guards --base <上一发版提交>`；重跑 UAT/视觉/备份演练；按季度用 `pip-audit` / `tools/npm_audit.py` 复核依赖安全与新鲜度并记录。
- **每季度/换机**：重跑一次本清单并把结果写入开发日志；依赖升级必须显式变更 + 跑门禁（不接受顺手升级）。

## 8. WPS 大版本升级预案

**何时必须执行**：WPS 大版本升级 / 换机重装 WPS / 小版本更新且用户报告「结果不对、公式变了、PDF 版式变了」。征兆：PDF 版式与人工不一致、追加日期列公式与以往不同、回读对账报公式不符、日志出现 `0x800a03ec` 类 COM 错误。

```bash
# ① 全量回归（纯 CPU、无需 WPS）
PYTHONPATH= py -3 tests/run_all_tests.py
# ② 真机 E2E（核心判据）
PYTHONPATH= py -3 tests/run_all_tests.py --with-e2e
# ③ 真机 COM 写回闸门（每表参数 COM 写回，约 10s）
PYTHONPATH= py -3 tools/_verify_random_com.py
# ④ 外壳链路端到端（先起 com 模式后端，再指向它；该脚本没有 --wps 参数）
web/backend/.venv/Scripts/python.exe web/backend/run.py --port 8790 --wps com
PYTHONPATH= py -3 tools/_verify_shell_wps_e2e.py --base http://127.0.0.1:8790 --rounds 2 --pdf
# 跑完停掉 8790 后端（勿 taskkill 强杀 exe，会留挂起 WPS）
```

**判定**：② 中「E2E 随机注入等价(openpyxl↔COM)」必须 **6 表 / 42 参数逐格等价**（TOL=1e-9）；③④ 全绿。任一项失败 ⇒ 进入降级并**立即停止对外发版**。

**降级路径**（止血不是修复）：`set MONITOR_RANDOM_BACKEND=openpyxl`（仅 `"openpyxl"` 触发回退，其它值按默认 COM）。随机注入可回退，但 **PDF 导出仍依赖 WPS**（无降级开关）⇒ 降级期间只保证数据能写进去、不保证 PDF 产出。降级后记录 WPS 版本与失败现象、回退 WPS 或等修复；恢复前重跑清单全绿才取消降级。

> WPS 升级后三个"假红"来源（真机纪律，见 §4）：同名文件冲突、COM 永久阻塞、夹具不"链接兼容"。判红先查这三样，别先怀疑代码。

## 9. 门禁「全绿」实际不覆盖什么（对外表述务必带上）

| # | 不覆盖 | 怎么单独验 |
|---|---|---|
| 1 | **Web 后端契约**（不在统一入口、也不在孤儿扫描根内；项数现取 `dev.py contract`） | `py -3 tools/dev.py contract` |
| 2 | **前端组件行为未全覆盖**；浏览器级三把都不在 CI | `cd web/frontend && npx tsc --noEmit && npm run lint && npm test` ‖ 本机跑 §7 三把 |
| 3 | **打包产物 exe**（push 门禁不构建产物；只有 `release-gate` 跑 `--with-pack`） | `tests/verify_exe_pyz.py` ‖ `dev.py test --full` |
| 4 | **函数级延迟 import 未清零**（白名单门禁；处数以守卫实时统计为准） | `py -3 -m pytest tests/test_dep_direction.py -k g3b -s`（须带 `-s`）；磁盘级判别力自检另需 `DEP_DIRECTION_SELFTEST=1`（2026-12-27 起不进默认收集） |
| 5 | ~~桌面↔Web 配置校验口径~~ **已收敛**（`core/config_validate` 单一源） | `pytest web/backend/tests/test_config_validate_cross.py` |
| 6 | ~~每表随机参数 token 值域~~ **已收敛**（`RANDOM_PARAM_DOMAIN` 单一源） | `pytest web/backend/tests/test_random_param_domain.py` |

**判据只验文本属性，不验句子是否为真**：门禁全绿不等于文档/行为为真；合并或重写文档后必须抽查枚举名、退出码、命令参数与源码一致。"低报覆盖同样是失真"——已收敛项不得再说成"无覆盖"。

## 10. 质量流程参考（摘要）

《质量流程手册》（2026-10-18，规则集 T1~T14e）与《第 1 章 框架与职责》（Proposed）定义了「谁、在什么阶段、必须做什么、做到什么算过、凭什么证据」。其核心规则与本页一致：判据必须有判别力自检；端到端真跑不可替代；发现"0 命中"先自证匹配器；判据失效与结果不符分开报。原文：`records/archive-2026-12-03-doc-restructure/质量流程手册_20261018.md`、`质量流程手册_第1章_框架与职责.md`。

## 11. 门禁异常处置

- `REFUSE`（rc=2）：孤儿套件 ⇒ 登记 `SUITES` 或 `_TOOLS_DECLARED` / 文件内 `NOT_IN_SUITES`；变异残留 ⇒ 还原 `MUTATION-TEST` 标记。
- 怀疑假绿/假红、真机批次超时、证据 SKIPPED、CI pending：见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md) §6。