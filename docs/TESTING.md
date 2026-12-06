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

- **总量棘轮只升不降**：阈值现读 `.gitea/workflows/ci.yml` 的 `--cov-fail-under`（2026-12 文档记载 src 76 / web 85；§209 由 74 升上来）。**增量覆盖率（本次变更行 ≥ 90%）**默认只在 CI 执行；本地必须先产 CI 同形态产物，再由 `guards --base` 消费（陷阱 B-n17）。
- 本地全量补跑：先 `py -3 tools/dev.py precheck --base <上一发版提交> --keep`，再 `py -3 tools/dev.py guards --base <上一发版提交>`。`precheck` 按 ci.yml 单源生成三份 coverage JSON 与两份 junit，并逐条执行增量覆盖率、冻结层覆盖率、执行计数；产物缺失时 guards 仍显式 SKIP(2)，不会伪造 PASS。基线要取上一发版提交，不是 `HEAD~1`。
- 单路复现：`py -3 tools/dev.py diffcov --base <上一发版提交>`；契约/外壳两路用 `--scope web/backend/app` / `--scope desktop_shell`。
- 逐文件下限由 `tools/_verify_frozen_layer_coverage.py::FILE_FLOORS` 判（唯一真值源，现值以文件为准）；冻结层（`app_window.py`/`app_helpers.py`）行数预算只减不增。
- **变异基线**：`tools/_mutation_baseline.json`；给新模块登记要动三处 `EXPECTED_MODULES` / `EXPECTED_TESTS` / `SCORE_FLOORS`（另加 `MIN_MUTANTS`），登记后**本体与 `--selftest` 都要跑**。分数与杀死数只升不降；survived 必须写 ≥40 字等价理由且**实测**不能推演。详见 `records/archive-2026-12-03-doc-restructure/指南_变异基线登记与T6清债.md`。

## 7. 前端与浏览器级验证

- CI 阻断：`tsc --noEmit` + ESLint 9 + `vitest`（数字以 `npm test` 输出为准，不抄）。
- 本机三把（都**不在 CI**，需本机 Edge + 构建产物）：
  - `web/backend/.venv/Scripts/python.exe tools/_visual_regression.py`：5 场景 × 2 主题逐像素比对（阈值 8 灰阶 / 5e-5）；有意变更才 `--update --reason "为什么改"`（理由进 `logs/visual_env/update_history.jsonl`）；源码改了没重建前端 ⇒ rc=2。
  - `web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py`：自起后端（`--demo --wps simulated`，绝不驱动 WPS），J1 生成全旅程 / J2 跨页与持久 / J3 设置跨层对账（§216 起含 J4 键盘可达与焦点顺序）。
  - `web/backend/.venv/Scripts/python.exe tools/_uat_keyboard.py`：真实按键走查 K1~K12（需人先把后端起在 `--base`）。
- 缺 Edge / 缺 Playwright / 前端未构建或产物比源码旧 ⇒ **rc=2 显式跳过**，不当通过。
- 改 `web/frontend/**` 后建议三把一起跑；视觉基线按默认「舒适」密度截图，改密度令牌默认值会让基线全变。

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
| 4 | **函数级延迟 import 未清零**（白名单门禁；处数以守卫实时统计为准） | `py -3 -m pytest tests/test_dep_direction.py -k g3b -s`（须带 `-s`） |
| 5 | ~~桌面↔Web 配置校验口径~~ **已收敛**（`core/config_validate` 单一源） | `pytest web/backend/tests/test_config_validate_cross.py` |
| 6 | ~~每表随机参数 token 值域~~ **已收敛**（`RANDOM_PARAM_DOMAIN` 单一源） | `pytest web/backend/tests/test_random_param_domain.py` |

**判据只验文本属性，不验句子是否为真**：门禁全绿不等于文档/行为为真；合并或重写文档后必须抽查枚举名、退出码、命令参数与源码一致。"低报覆盖同样是失真"——已收敛项不得再说成"无覆盖"。

## 10. 质量流程参考（摘要）

《质量流程手册》（2026-10-18，规则集 T1~T14e）与《第 1 章 框架与职责》（Proposed）定义了「谁、在什么阶段、必须做什么、做到什么算过、凭什么证据」。其核心规则与本页一致：判据必须有判别力自检；端到端真跑不可替代；发现"0 命中"先自证匹配器；判据失效与结果不符分开报。原文：`records/archive-2026-12-03-doc-restructure/质量流程手册_20261018.md`、`质量流程手册_第1章_框架与职责.md`。

## 11. 门禁异常处置

- `REFUSE`（rc=2）：孤儿套件 ⇒ 登记 `SUITES` 或 `_TOOLS_DECLARED` / 文件内 `NOT_IN_SUITES`；变异残留 ⇒ 还原 `MUTATION-TEST` 标记。
- 怀疑假绿/假红、真机批次超时、证据 SKIPPED、CI pending：见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md) §6。