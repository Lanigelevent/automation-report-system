# AGENTS.md

WPS/Excel 自动化桌面工具：**汇总表自动追加监测数据 + 日报表联动 + PDF 导出**。
交付物是 Windows 桌面 exe（PyInstaller + WebView2 外壳），界面为 Web 前端，后端 Flask。

## 命令（统一入口：`tools/dev.py`，勿手写长命令）

```bash
py -3 tools/dev.py list        # 全部子命令
py -3 tools/dev.py gate        # 提交前门禁 = lint + test + contract + guards
py -3 tools/dev.py test        # 主套件（147 套件）
py -3 tools/dev.py test --affected   # 日常迭代：按 git 变更集只跑相关套件（SCOPED PASS，**不是**提交门禁）
py -3 tools/dev.py contract    # 后端契约（1029 例）
py -3 tools/dev.py lint        # ruff F,I + mypy
py -3 tools/dev.py fe          # 前端 tsc + eslint + vitest
py -3 tools/dev.py guards      # 全部守卫（文档 / 产物 / 台账对账；按需手跑的一类不在此列）
py -3 tools/dev.py precheck --base <上一发版提交> --keep   # 生成 CI 覆盖率/junit 产物并补跑 CI 专属判据
py -3 tools/dev.py guards --base <上一发版提交>   # 有产物时按 ci.yml 传参跑增量覆盖率/执行计数；缺产物仍显式 SKIP
py -3 tools/dev.py diffcov --base <上一发版提交>   # 本地复现 CI 的增量覆盖率（阈值读自 ci.yml）
py -3 tools/dev.py procs       # 列出**本仓**正在运行的进程（见下「作用域纪律」）
py -3 tools/dev.py sync-fixtures  # CI 夹具镜像显式同步：默认只打印计划，加 --apply 才写（§159 · 拍板口径=人触发）
py -3 tools/dev.py assertions  # 判据判别力核对（断言级：还原绿 + 注入红 + 变异确已生效；§499/§500 手跑，**不进门禁**）
py -3 tools/dev.py build --version <年.月.日.HHMM>   # 前端构建 + PyInstaller（+ ISCC 安装器）
```

- 解释器固定用 `web/backend/.venv/Scripts/python.exe`（2026-12-27 实测 3.14.9；**小版本以 venv 实测为准，不在此写死**）。
  `py -3` 只用于建 venv / 跑 tools 脚本 —— 它解析到的是**系统** Python（2026-12-27 实测 3.15.2），与 venv 不是同一
  小版本，别拿它的运行结果代表被测代码。
- Node **不在 PATH**：便携目录 `<本机用户目录>\AppData\Local\node-portable\node-v26.13.1-win-x64\node.exe`（`tools/dev.py` 会自动定位；Node 26 内置 Web Storage 会遮蔽 jsdom，`dev.py fe` 已对 major≥25 自动注入 `--no-experimental-webstorage`）。
- 所有 pytest 调用点**必须带 `--basetemp`**（父目录须已存在）：否则 Windows 收尾期
  `cleanup_dead_symlinks` 抛 `PermissionError` ⇒ `pytest_terminal_summary` 永不执行 ⇒ **覆盖率棘轮被静默跳过**。
  🔴 **basetemp 放用户 Temp，绝不放盘根**（如 `--basetemp="$LOCALAPPDATA/Temp/pt_x"`；Git Bash 写
  `/c/Users/<用户>/AppData/Local/Temp/pt_x`）。实测（§512）：放 `C:/pt_x` 时安全软件会在
  `store.tmp → store.json` 的 `os.replace` 上持有句柄 ⇒ **WinError 5 拒绝访问** ⇒ 任务直接 failed；
  同一用例放用户 Temp 下 29s 稳定通过、盘根下 8s 稳定失败 ⇒ 是**路径**问题，不是产品缺陷；
  别为此给 `store._flush` 加"替换重试"（那只会把真问题藏起来）。

## 真机 E2E 纪律（2026-10-20 立 · 每个真机用例都必须遵守）

🔴 **同名文件不能同时打开 —— 会导致 WPS 报错；单个测试完毕后必须先完全关闭 WPS
进程，再进行下一步测试。**（用户明确要求，跨会话必须记住）

🔑 **「授权跑真机」= 同时授权独占 WPS**（2026-11-02 当场指令，跨会话有效）：维护者批准真机测试时，
已包含「关掉现有 WPS 家族进程」这件事，不必回来再确认；但**只**覆盖 WPS 家族，且必须**按 PID 定向**
收尾（先 `tasklist` / `Get-Process` 取 PID ⇒ `taskkill /PID`），**禁止** `taskkill /im` 按映像名广播
（A19 第五张脸：本机两套 CI runner 注册共用同一映像名）。收完必须重读 `_verify_wps_idle.py` 自证。

- **每个真机用例结束即完全关闭 WPS**：用 `tests/_wps_quiesce.py::quiesce_wps`（关
  **本测试的**工作簿 ⇒ 实例**空了**才 `Quit` ⇒ 等它真退出）。生产侧**故意**不关汇总表
  （用户要在 WPS 里看结果）⇒ WPS 实例跨用例存活 ⇒ 下一用例打开**同名**文件即触发冲突
  ⇒ 整个批次一路挂到超时上限。
- **COM 调用会永久阻塞**（WPS 忙 / 有模态弹窗时）⇒ 真机代码里的每段 COM 都必须走
  **子线程超时护栏**（`tests/_wps_quiesce.py::_guarded`），**超时即放弃并如实留痕**
  ——绝不允许"负责清理"的助手把自己挂死。
- **不得并发驱动 WPS**；真机批次期间**不得**并行跑主套件 / 构建 / 其它真机套件。
- **夹具对必须"链接兼容"**：日报表的外链（`xl/externalLinks/_rels/*.rels` 的
  `Target`）必须指向本次汇总表副本，否则 PDF 封面停在旧值 ⇒ 内容级判据**假红**。
  兜底对（`data/templates/模板.xlsm` + `data/日报表.xlsm`）**不兼容**（缺封面公式
  引用的「垂直位移/水平位移/天气查询」）⇒ 真机套件会**按"链接兼容"挑夹具对**。
- **夹具副本必须唯一命名**（2026-10-23 起，§4.2 的**预防层**）：真机副本一律用
  `tests/_e2e_fixture.py::make_pair` / `copy_unique` 造，**不许**自己 `copy2` 成
  `汇总表.xlsm` / `日报表.xlsm` 这类固定名 ⇒ 跨套件（及同套件内多次）撞名 ⇒
  WPS 同名冲突 ⇒ COM 永久阻塞 ⇒ 整批挂到超时上限。
  副本**不许落在基准目录**（`data/fixtures/_测试基准/`）⇒ 崩了会给下个套件留
  "基准污染"现场 ⇒ 假红记在别人头上。
- **开工前先 `py -3 tools/dev.py procs`**：确认本仓**没有残留批次**在跑 ——
  真机批次与主套件并发会把失败现场落在别处（实测踩过：上一轮的 `--with-e2e`
  批次与本轮主套件撞车）。
- **开工前还要确认「没有残留的 WPS 实例」**（2026-10-24 实测踩过，§101 轮）：
  真机批次**跑完必然留下一个 WPS 实例**（生产侧**故意**不关汇总表，用户要在 WPS 里
  看结果）⇒ 下一轮开跑时它还活着 ⇒ 打开**同名**文件的套件直接撞车 ⇒
  症状是「RPC 服务器不可用 / 实例里还有未关闭的工作簿 / 未追加新日期」，
  **与真实原因完全无关** ⇒ 极易误判成「我的改动炸了」。
  ⇒ 开跑前：`py -3 tools/_verify_wps_idle.py`（BUSY 时用
  `tests/_wps_quiesce.py::quiesce_test_copies` 清掉**临时目录里的测试副本**，
  绝不误关用户自己的文档）。
- **同机只准跑一个真机批次**（2026-10-23 起，批次自带**互斥锁**）：带 `--with-e2e`
  开跑会抢 `logs/.e2e_batch.lock`（Windows 文件锁，进程崩溃自动释放）⇒
  抢不到 ⇒ **退出码 2 + 响亮报错**。两个批次并发会**互相破坏**（抢 COM +
  共用同一条残留清理层 ⇒ A 会关掉 B 正开着的副本）⇒ 现象是「整批红、单跑绿」
  且**失败套件会游走**。
- **失败套件的现场不会被自己扫掉**（2026-11-02 §172 起，是**机制**不是纪律）：批次收尾那句
  `[CLEAN] 真机夹具临时目录` 在**本轮有真机套件判红**时保留本轮新造的目录（更早的照删，窗口 = 一轮），
  并把路径列进日志。⇒ 整批红要取证：**先读日志里的保留路径**，别急着重跑（重跑会覆盖证据、也会把现场清掉）。
- **证据链**：`logs/e2e_evidence.json` 是判定凭据 —— 真机批次 rc=0 后用 `tools/_write_e2e_evidence.py --rc 0 --args="--with-e2e --with-pack" --event manual-local`
  写入（verdict=EXECUTED；**`--args` 只用 `=` 形态**，值以 `-` 开头时空格形态会被 argparse 拒掉，§165 A-6）；**无参**运行该工具 = 核查现状（不写盘）。
  ⚠ **verdict 是四态**（§368 · 路线图 S5）：`EXECUTED` / `EXECUTED-PARTIAL`（rc=0 但**有套件被跳过**
  ⇒ 凭据带 `skippedSuites`，**不是全绿**，`_verify_pack_freshness` F2 会拒）/ `EXECUTED-FAILED` / `SKIPPED`。
  ⚠ "没跑过"与"跑过但被跳过"必须**可区分**（SKIPPED ≠ 通过）。
  ⚠ **写入时机**：必须在**真机批次之后、任何主套件重跑之前**写 —— 主套件会覆盖
  `logs/e2e_run_records.json`（写成 `withE2E=false` 的版本）⇒ 此时再带参重写证据，
  工具的「记录与本轮不符」判据会把逐套件摘要置为**不予采信**（证据文件被降级）。
- **整批红 ≠ 我的改动炸了**（2026-10-24 §103 轮立的纪律）：真机批次有套件红时，
  **先取证再定性**，三问缺一不可：① 失败**签名**是不是同一种（COM 层错误码 vs
  断言失败）② **基线上能不能复现**（把改动临时换回旧版单跑同套件）③ 历史失败档案
  里有没有**同签名的旧记录**。§103 轮的两个红套件（`-2147023170` WPS 进程中途死掉）
  三问全指向「与本轮无关」⇒ 清场（`quiesce_test_copies` + `_verify_wps_idle`）后重跑一次过。

## 目录

- `src/monitor_tool/` — 业务实现（唯一真值源；桌面版与 Web 后端共用）
- `web/backend/app/` — Flask 后端（`api/` 按域分包）；`web/desktop_shell.py` — 桌面外壳
- `web/frontend/src/` — React 前端
- `tests/` — 主套件（`run_all_tests.py::SUITES` 是**权威清单**）；`tools/` — 守卫与 UAT 脚本
- `docs/` — 现行手册（INDEX / ARCHITECTURE / OPERATIONS / USAGE / TESTING / CONTRIBUTING / TROUBLESHOOTING / DECISIONS + MIGRATION / THIRD-PARTY）；`packaging/` — PyInstaller spec + Inno Setup；`data/`、`archive/` — **用户业务数据，不入库**
- `memory/` — **仓内跨会话记忆目录**（接手对接材料之一，2026-10-31 起）：`README.md` 管职责与生命周期、
  `工作现场.md` 管本机现场与在飞/受阻、`口径与偏好.md` 管维护者口径、`会话日志/` 按日 append-only。
  ⚠ 它**不复制** `docs/` 与 git 的权威事实（M2/M3 规则/M4 结论仍归陷阱清单、AGENTS、提交信息）；
  工具自带的仓外记忆是**副本**，冲突以仓内为准。
- **接手顺序**：本文件 → `memory/README.md` + `memory/工作现场.md` → `records/TODO.md` 进度块 →
  `records/开发日志.md` 最近一轮的「诚实边界」；文档职责映射与数字现取命令见 `docs/INDEX.md` §2/§4/§6
  （归档原文：`records/archive-2026-12-03-doc-restructure/文档与记忆机制.md`）。

## 铁律

1. **守卫必须"打坏它必红"**：任何守卫/判据都要有**变异实证**（改坏 ⇒ 判红 ⇒ 还原 ⇒ 复绿）。
2. **禁"静默假绿"**：环境缺失要显式 SKIP（退出码 2）并说明，不得当"通过"；不得用"跳过"当"验过"。
   **用例级跳过同样须凭据**（A-37 · WP-05）：CI 通道认「文案内联四要素」或 `tests/_skip_declared.py::SKIP_SITES` 里登记的已知跳过点（到期作废），本地通道只认内联四要素；无凭据的跳过两条通道都判红（`docs/TESTING.md` §3·4）。
3. **ADR-6**：禁新增"读源码文本做字面断言"的守卫；**行为判据**（真实调用/产物读回/数据级）优先。
4. **孤儿闸门**：`tests/` 与 `tools/` 下新的测试资产必须登记进 `run_all_tests.py`（`SUITES` / `_TOOLS_DECLARED`），否则主入口直接 REFUSE(2)。
5. **行为变更要显式更新对应测试/快照并写明理由**（T13）；改 `src/**` 或 `web/**` 后**发版前必须重建 exe + 安装器**（T6）。
6. **覆盖率棘轮只升不降**（src 86 / web 90；§209 由 74 升上来，2026-12-28 A-37 WP-11 分两步上调，实测来源写在 ci.yml 的注释里）；**增量覆盖率**（本次变更行 ≥ 90%）才是"不误伤加代码"的那条。
7. 注释与文档用**中文**；新增函数/类必须写 docstring（CONTRIBUTING §6.3，pre-commit 会拦）。

## 作用域纪律（本仓特有 · 事故驱动，**硬性**）

**只处理本仓。** 任何进程/文件枚举**必须限定在本仓路径之内**：

- ❌ 禁止系统级进程枚举后读 `CommandLine`（如 `Get-CimInstance Win32_Process` 全量 + 选 `CommandLine`）——
  那会把**同机其它项目的进程命令行与路径**一并读进上下文。**本仓没有理由知道别的项目在跑什么。**
- ✅ 要看本仓的进程：`py -3 tools/dev.py procs`（过滤写在查询里，输出只含本仓）。
- ✅ 要看 WPS 是否被占用：`py -3 tools/_verify_wps_idle.py`（只比**映像名**，连命令行都不读）。
  ⚠ §163 起这条探针答**两问**：空闲之后还查 WPS 表格 ProgID 在不在**当前身份**的 HKCR ⇒ `WPS_IDLE=NOT_DRIVEABLE` + rc=1 是「这个会话结构性起不来 WPS」（runner 身份问题），**不是代码问题** —— 别为此放宽判据或改真机套件，见 records/archive-2026-12-03-doc-restructure/签名与根证书部署.md §3.3b。
- ✅ 要看 CI runner 在不在（§165 起）：`py -3 tools/runner_guard.py`（**只读**，两条独立信号；`--status` 看留痕）。
  🔴 **不要** `taskkill /im gitea-runner.exe`：本机两套注册**共用同一映像名**，按映像名杀会带走正在跑活的实例
  （实测 CI 空窗 8 分钟，陷阱清单 A19 第五张脸）。重拉由 `GiteaRunnerGuard` 任务负责，人工只 `--ack` / `-Uninstall`。
- ✅ 查本仓文件：用仓库相对路径或 `git ls-files`；确需读仓库外的**已知**依赖（如 CI 夹具镜像
  `<本机用户目录>\<ci-fixtures>\data`、便携 node），**只读那一处**，不做目录级漫游。
- 报告结论时**不要**转述其它项目的存在、路径或参数。

## 提交

- 分支从 `master` 切出；提交信息用 conventional commits（`feat:` / `fix:` / `docs:` / `refactor:`）。
- pre-commit 会拦：ruff、孤儿套件、tests/tools 死导入（F401）与未定义名（F821）、docstring 增量。
- 不要提交密钥；`data/`、`logs/`、`dist/`、`build/` 均不入库。

## 安全

- 交付 exe 的本地 API **默认带 token**（`web/desktop_shell.py` 生成并注入 `MONITOR_API_TOKEN`）；`--no-token` 是显式逃生口。
- `dailyPath` / `pdfPath` 必须落在**允许根**之内（`web/backend/app/pathguard.py`；用户登记入口 = 设置页「允许的目录」）。
- 写盘一律 `allow_nan=False` 兜底；非有限值/非法类型在**入口**就 400，不静默落库。
- **HTTP 出口统一走 `web/backend/app/netguard.py::open_guarded`**（scheme/host 白名单；本机自起后端 / 维护者 Gitea，见 `.mimosa/security-policy.json` 的威胁模型）。新增网络请求不得直连 `urlopen`。
  ⚠ 出口前还要做 **IRI→URI 转义**（同文件 `encode_iri`，§175）：交付的安装包文件名本身是中文 ⇒ 未转义的地址会被
  `http.client` 按 ascii 编请求行当场 `UnicodeEncodeError`（502），而**替身网络层看不见这一层**（陷阱 A26）；
  改这一层必须用**真起 127.0.0.1 服务器**的用例证明（`web/backend/tests/test_netguard.py`，服务器形状在 `conftest.py`）。
- **入库字节里不许出现新的具名凭证**（§213 W3-6 起进门禁）：`tools/_verify_secret_baseline.py` 扫 `git ls-files`（减生成物）⇄ 仓内已审计基线 `.secrets.baseline` 对账，**新命中即判红**并逐条点名；取数失败（CLI rc≠0 / 输出非 JSON / 无 `results` 键）同样判红，**绝不读成「0 命中 = 干净」**。
  ⚠ 这条判据自带一个坑：detect-secrets 用裸 `open()` 读文件 ⇒ 子进程不钉 `PYTHONUTF8=1` 时，**含中文的 UTF-8 文件被整文件静默丢弃**（同批字节 0 命中 vs 4 命中，陷阱 B-n22）。
  ⚠ 覆盖面口径（§511）：两个通用高熵插件**已开启** ⇒「无具名格式的不透明随机串」在覆盖面内；清单类漂移由**生成物桶**（`GENERATED_BUCKETS`，按整文件 sha256 比对）吸收，桶只放过高熵类型、出现具名关键词照样判红；桶只准登记「内容是哈希/清单」的文件。只扫当前工作树，不扫 git 历史。新增假阳性要**逐条读原文**审计进基线（引擎报的行号是 YAML transformer 流的行号，指原文会指错）。
- **本工具不自行解析客户 XML**（§179 取证结论，来源 = 审查报告 H2 ⇒ 台账 A-9；旧版本这条写的是"解析前必须过 `xmlguard`"，而生产里它零调用点 = 声明比实现大）。
  客户 `.xlsm` 部件在生产侧只有两种走法，两条都不需要那层守卫：
  ① **按字节 + 正则**（`src/monitor_tool/core/module_autofill.py`、`core/macro_patch.py`、`core/template_patch.py` 等）
     ⇒ 不建 XML 树、没有实体解析器 ⇒ DTD/实体类攻击面**结构上不成立**（一手探针：喂含
     `<!ENTITY xxe SYSTEM "file://…">` 的部件，`_sheet_names` 只是把 `&xxe;` 当字面量读出来）。
  ② **交给 openpyxl 建树**（`load_workbook` 共 23 处 / 14 个文件）⇒ 由库在 loader 层拒绝。
     **加固依赖已显式声明**（2026-12-27 §530 · A-37 的 WP-04）：`requirements.txt` 运行期段钉 `defusedxml==0.7.1`，
     openpyxl 有它时**一见实体声明就拒**；交付 exe 的 PYZ 里含 defusedxml、不含 lxml（`tests/verify_exe_pyz.py`
     把这两点钉成产物级判据）；无 DTD 的正常部件照旧打开。
     ⚠ **回落路径不等价**（两个 spec 显式排除 `lxml`；`defusedxml` 缺席或被 `OPENPYXL_DEFUSEDXML` 关掉时 openpyxl
     回落标准库）：外部实体与 10⁷ 倍实体放大**仍然被拒**，但 10⁴ 倍的内部实体展开会**照常执行**（2026-12-27 实测：
     200 万字符、调用不报错），只靠 expat 的放大上限兜底。此前它进包只是因为 dev 传递依赖「碰巧在场」。
     行为用例：`tests/test_xml_entity_hardening.py`（三种环境 × 五个载荷，经台账导入的上传字节路径；载荷自带
     「活」自证）。外置 DTD 形态由 **WP-04b**（2026-12-28）覆盖：参照解析器 lxml（libxml2）读得出诱饵、
     生产三种环境全拒。🔴 **lxml 不进主 venv、不进产品**——openpyxl 一见到它就切到 `LXML` 模式 ⇒ 全套测试换
     解析器；它经 `tools/external_tools.json` 哈希钉死、自举到 `tools/bin/lxml-ref`（不入库），**只在测试
     子进程的 `sys.path` 里出现**。未自举时「活性」那条用例带内联四要素跳过（显式跳过，不是验过）；
     `py -3 tools/_bootstrap_external_tools.py --apply --only lxml-ref` 可重建。
  ⇒ **真正适用这条的是"自带解析器"的代码**：`tools/_verify_random_com.py` 之类要用 `xml.etree` 读宏容器时，
  **必须先过 `src/monitor_tool/utils/xmlguard.py::dtd_safe_bytes`**（拒 DTD/实体声明 + 限长）；
  新增任何直读 XML 的代码（含 `tools/`）同此口径。普查依据：`data/` 下 316 份 xlsm/xlsx、
  7687 个 xml/rels 部件，`<!DOCTYPE` / `<!ENTITY` 命中 **0**。
  ⚠ 反向也一样重要：**别为了"看着合规"把 `dtd_safe_bytes` 塞进 ① 那批字节路径**——那会让
  `_sheet_names` 在含 DTD 的真实表上识别失败 ⇒ 重复建表、宏把天气写进空表
  （同款事故记在 `module_autofill.py:215-222`）。同片代码里真缺的三条（zip 条目解压前无大小上限、
  客户 Relationship/Override 原文被搬进出品件、`_add_sheet` 缺"识别失败即拒补全"）已立 **A-16** 并于
  2026-11-04 §187 闭环（`core/zip_entries.py` 解压前双闸 / `core/jsa_parts.py` 注册项净化 / autofill 弱候选拒建）。
