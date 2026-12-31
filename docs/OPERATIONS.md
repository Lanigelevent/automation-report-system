# 运维手册（环境 / 命令 / 配置 / 发版）

> **权威范围**：环境与工具链要求、从零搭建、命令清单与风险标注、运行形态与数据落点、环境变量全集、汇总表配置键、备份与日志、发版流水线入口、自动更新配置与运维、代码签名摘要、CI 编排。
> **不是权威**：发版流水线**命令、判据与次序**的唯一权威是 `release/README.md`（内部记录，未随公开仓发布）（本文只给入口与次序坑）；测试分层与判据见 [TESTING.md](TESTING.md)；签名的完整操作手册原文在 `records/archive-2026-12-03-doc-restructure/签名与根证书部署.md`（内部记录，未随公开仓发布）。
> **合并说明**：2026-12-03 由《维护者指南》《用户手册》《自动更新配置与运维手册》《签名与根证书部署》《WPS 大版本升级应对预案》拆入合并；原文归档不删。

## 1. 环境与工具链（有硬要求）

| 项 | 要求 | 为什么 / 备注 |
|---|---|---|
| 解释器 | 工具脚本与 venv 自举用 `py -3`；**被测代码与门禁 pytest 用** `web/backend/.venv/Scripts/python.exe`（CI 全部用 venv，见 AGENTS「命令」节）；**构建 WebView 交付 spec 必须用** venv 解释器 | 裸 `python` 可能是无 tkinter 的托管版 ⇒ GUI 套件全红；用 `py -3` 构建 WebView spec 会**静默产出废 exe**（见 §8.2） |
| 环境清理 | 命令前置空赋值 `PYTHONPATH= py -3 ...` | 禁止 `env -u PYTHONPATH`（本机 shell 不支持） |
| 依赖 | `py -3 -m pip install -r requirements-dev.txt`（= 运行期 requirements.txt + pytest/ruff/mypy/pre-commit/pyinstaller） | 运行期：openpyxl / pywin32 / uiautomation / flask / pywebview / pythonnet |
| Web 依赖 | 装在 `web/backend/.venv`（`--system-site-packages`，继承系统 `win32com` / `openpyxl`） | 系统 `py -3` 没有 flask/pywebview/pythonnet，不能构建 WebView exe |
| Node.js | `^20.19.0 \|\| >=22.12.0`；产物**不入库** | 本机 node 可能不在 PATH（便携目录，`tools/dev.py` 自动定位）；Node 26 内置 Web Storage 会遮蔽 jsdom，`dev.py fe` 已自动注入 `--no-experimental-webstorage` |
| WPS | 已安装且启用宏 | JSA 宏为 WPS 专有；仅真机 E2E / UAT 需要，默认门禁（纯 CPU）不需要 |
| `data/` | 基准夹具目录，**不入库** | 全新 clone 缺失时相关套件会判红——环境缺失，不是代码缺陷；CI 由 ci.yml 注入 |
| 外部安全工具 | gitleaks / osv-scanner / OSV 快照不在仓里，但版本与 sha256 在 `tools/external_tools.json`（**本仓当前仅在按需手跑时使用，CI 阻断的是 detect-secrets / pip-audit / bandit；`tools/bin` 空时属未自举，不得当成已执行**）；同表还钉着测试专用的参照解析器 `lxml-ref`（只进测试子进程的 `sys.path`，**不进 venv、不进产品**） | `py -3 tools/_bootstrap_external_tools.py --check / --apply` 可重建；只修参照解析器：`--apply --only lxml-ref` |

**版本号现取**：`py -3 --version`、`node --version`、`git log --oneline -1`。本页刻意不抄具体版本（会漂）。

**会话态前置**：代理端口、临时二进制目录等属**会话级事实**，现取（`env | grep -i proxy`），不照抄手册旧值；`tools/bin/` 已被 `.gitignore`，但"忽略 ≠ 可缺"，用前 `--check`。

## 2. 从零搭建

```powershell
# ① 根环境（运行期 + 工具链）
py -3 -m pip install -r requirements-dev.txt
# ② 后端隔离 venv
py -3 -m venv --system-site-packages web/backend/.venv
web/backend/.venv/Scripts/python -m pip install -r web/backend/requirements.txt
# ③ 前端依赖
cd web/frontend; npm install; cd ../..
# ④（可选）按哈希锁安装，用于逐字节可复现/供应链校验
py -3 -m pip install --require-hashes -r requirements.lock
py -3 tools/_verify_requirements_lock.py
```

运行：

```powershell
py -3 src/app.py                        # 传统 Tkinter 兜底界面（第 4 层；WebView2 外壳入口是 web/desktop_shell.py）
# 兼容历史入口（shim）：py -3 src/自动添加监测数据_GUI.py
web/backend/.venv/Scripts/python web/backend/run.py --port 8770   # 纯后端
cd web/frontend; npm run dev            # Vite 5173，代理 /api → 8770
```

## 3. 命令清单与风险标注

统一入口 `py -3 tools/dev.py`（勿手写长命令；`py -3 tools/dev.py list` 看全集）。

| 命令 | 作用 | 风险 |
|---|---|---|
| `dev.py test` | 主套件（纯 CPU、无需 WPS；套件数以 `tests/run_all_tests.py::SUITES` 为准，现取） | 只读；有副作用（临时目录/日志） |
| `dev.py test --affected` | 按 git 变更集只跑相关套件（`--dry-run` 只看计划） | 只读；**SCOPED PASS ≠ 提交门禁** |
| `dev.py test --full` | 含真机 WPS E2E 与打包产物校验 | 驱动 WPS；需 `dist/*.exe`；真机纪律见 TESTING §4 |
| `dev.py gate` | 提交前门禁 = lint + 主套件 + 契约 + 守卫 | 只读为主；耗时长 |
| `dev.py contract` | 后端契约（不在主套件入口里；同机并发有互斥锁，抢不到 rc=2） | 只读 |
| `dev.py lint` | ruff F,I + mypy | 只读 |
| `dev.py fe` | 前端 tsc + eslint + vitest | 只读；需前端依赖 |
| `dev.py guards [--base <上一发版提交>]` | 全部静态/交付守卫（注册表 `tools/_guards.toml` 派生） | 只读；有 CI 产物时按 ci.yml 传参，缺产物显式 SKIP(2) |
| `dev.py precheck --base <上一发版提交> --keep` | 生成 CI 覆盖率/junit 产物并补跑 CI 专属判据 | 写覆盖率/junit 产物；`--keep` 保留供 guards 消费，默认判完即清 |
| `dev.py diffcov --base <上一发版提交>` | 本地复现 CI 增量覆盖率 | 只读；不给 `--base` 显式 SKIP(2) |
| `dev.py procs` | 列出**本仓**正在运行的进程 | 只读（作用域限定本仓） |
| `dev.py sync-fixtures` | CI 夹具镜像同步（默认只打印计划） | 加 `--apply` 才写盘（**有副作用**） |
| `dev.py build --version <年.月.日.HHMM>` | 前端构建 + PyInstaller（+ ISCC 安装器） | **有副作用**：覆盖 `dist/`、`build/` |
| `dev.py sign ...` | 对 `dist/*.exe` 签名并验签 | **有副作用**；fail-closed，无"警告但通过" |
| `py -3 tests/run_all_tests.py [--with-e2e --with-pack]` | 主入口（双通道判红） | 同 `dev.py test` |
| `py -3 tools/_smoke_exe.py 30` / `tools/_smoke_src.py 15` | exe / 源码启动冒烟（对拍可区分"打包问题 vs 代码问题"） | 起进程，**有副作用** |
| `py -3 tools/_verify_wps_idle.py` | WPS 是否空闲（只比映像名） | 只读 |
| `py -3 tools/runner_guard.py [--status]` | CI runner 守护（只读；`--ack` 解除挂起） | `--ack` **有副作用** |
| `web/backend/.venv/Scripts/python.exe tools/_visual_regression.py [--update --reason …]` | 视觉回归（`--update` 重建基线） | `--update` **有副作用** |
| `web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py` | 跨页交互 E2E（自起后端，沙箱模拟，不驱动 WPS） | 起本地服务 |
| `web/backend/.venv/Scripts/python.exe tools/_uat_keyboard.py` | 全键盘走查 K1~K12（需人先把后端起在 `--base`） | 只读 |
| `py -3 tools/_privacy_scan.py` | 交付面隐私扫描（报告模式） | 只读 |
| `py -3 tools/_write_e2e_evidence.py` | 真机证据写入（**带参** = 记录本轮；**无参** = 核查现状不写盘） | 带参**有副作用** |

退出码约定（全仓一致）：`0` 通过 / `1` 有失败 / `2` 守卫拒绝或显式 SKIP（**跳过不等于通过**）。

## 4. 运行形态与数据落点

两种交付形态**程序本体相同**，数据落盘位置不同（自动探测）：

| 形态 | 适合 | 数据落在哪 |
|---|---|---|
| 便携 exe（绿色版，主形态） | 换机 / 多工程并行 / 涉密离线 | `backups\` / `logs\` / `config\` 建在 exe 旁 |
| 安装器 exe | 单机长期使用、开始菜单/桌面快捷方式与卸载入口 | Program Files 不可写 ⇒ 回退 `%LOCALAPPDATA%\监测数据自动添加工具\` |

| 位置 | 内容 |
|---|---|
| `config/settings.json` | 界面与运行偏好：`pdf_mode`（`com`/`dialog`）、`config_mode`（`core`/`advanced`）、`export_pdf`、`pdf_append_date`、`rounds`、`sleep_scale`、`geometry` 等 |
| `backups\` | 备份双池（`.自动备份_<时间戳>.xlsm` 每次写盘前 · `.预运行_<时间戳>.xlsm` 每次运行前） |
| `logs\` | 运行日志与崩溃记录（已脱敏，8 MB 轮转）；真机证据 `e2e_evidence.json` |
| `%LOCALAPPDATA%\MonitorReportShell\` | 界面层任务记录与产物（`store.json` / `uploads\` / `reports\`） |
| `web/backend/.data` | 后端数据目录（安装版回退用户目录；`MONITOR_WEB_DATA` 可覆盖） |

⚠ **不要删/改名/移动安装目录的 `_internal` 文件夹**（程序运行组件都在里面；删了报「找不到 python314.dll」）。卸载走「设置 ⇒ 应用 ⇒ 卸载」或安装目录 `unins000.exe`，**不要只删 exe**。

### 4.1 Web 交付层（静态资源与响应策略）

- 文本响应按 `Accept-Encoding` 协商 gzip（≥1 KiB、level 6、`Vary: Accept-Encoding`、弱 ETag）；SSE、文件下载、已编码或压缩无收益的响应原样返回。静态文件的压缩结果按 ETag 做进程内 LRU 缓存（32 项、单项 ≤2 MiB）。
- `/assets/*`（文件名带内容哈希）命中时 `Cache-Control: public, max-age=31536000, immutable`；`/api/*` 与 `/healthz` 默认 `no-store`；HTML 文档 `no-cache`。缺失的 `/assets/*` 返回 404 JSON，不回落 HTML。
- 静态文件定位经 `werkzeug.safe_join` + `resolve/relative_to` 双重越界校验；静态资源与 API 响应统一补 `Cross-Origin-Resource-Policy: same-origin`、`X-Permitted-Cross-Domain-Policies: none`（实现：`web/backend/app/http_tuning.py`）。

## 5. 环境变量全集（交付件权威清单）

覆盖口径：交付件（`src/**` ‖ `web/backend/app/**` ‖ `web/backend/run.py` ‖ `web/desktop_shell.py`）里有真实读取点的每个 `MONITOR_` 变量都在表内；两侧漂移由 `tools/_verify_env_inventory.py` 双向判红（代码有表里无 ⇒ 漏项；表里有代码找不到 ⇒ 过期）。默认值一律以代码为准。**正常使用者一个都不该设。**

| 变量 | 取值 / 默认 | 读取处 | 什么时候要设它 |
|---|---|---|---|
| `MONITOR_WPS_MODE` | `auto`（默认）/ `com` / `simulated` | `web/backend/app/config.py` | 想在没装 WPS 的机器上看界面与流程 ⇒ `simulated`（产物与界面均标注） |
| `MONITOR_RANDOM_BACKEND` | `com`（默认）/ `openpyxl` | `src/monitor_tool/core/random_inject_plan.py` | WPS 异常时的止血回退；PDF 导出仍依赖 WPS |
| `MONITOR_P1_FORMULA_TAKEOVER` | `0`（默认关）/ `1` 打开 | `src/monitor_tool/core/p1_formula_apply.py` | P1 接管期灰度开关（两臂等价验收）；异常一律降级留痕 |
| `MONITOR_POINT_PARAMS` | 空（默认读 exe 旁配置目录 `point_params.csv`；可设绝对路径） | `src/monitor_tool/core/point_effect.py` | 逐测点参数配置位置；不设且文件不存在 ⇒ 全部沿用表级参数；文件非法 ⇒ 开 WPS 前就拒并点名行 |
| `MONITOR_WEATHER_TAKEOVER` | `1`（默认开，2026-11-07 起）/ `0` 关 | `web/backend/app/weather_fetch.py` | 天气数值由本工具向 Open-Meteo 取并覆盖宏写的那一行；关掉回到由宏取数。读不到站点坐标 ⇒ 不接管并说明；取不到 ⇒ 一格不写 |
| `MONITOR_COM_OP_TIMEOUT` | `180.0` 秒 | `src/monitor_tool/wps/com_state.py` | 单次 COM（保存/关闭/计算/导出）超时上限 |
| `MONITOR_COM_OPEN_TIMEOUT` | `300.0` 秒 | `src/monitor_tool/wps/com_state.py` | 打开工作簿上限（大表/网络盘） |
| `MONITOR_COM_MACRO_TIMEOUT` | `1200.0` 秒 | `src/monitor_tool/wps/com_state.py` | 一次宏调用上限 |
| `MONITOR_COM_CLEANUP_TIMEOUT` | `90.0` 秒 | `src/monitor_tool/wps/com_state.py` | 收尾探查/`Quit`；超时即放弃并如实留痕 |
| `MONITOR_WEB_HOST` | `127.0.0.1` | `web/backend/app/config.py` | 多机联调；改非回环地址**必须**同时配 token |
| `MONITOR_WEB_PORT` | `8770` | `web/backend/app/config.py` | 端口被占时改 |
| `MONITOR_WEB_DATA` | 安装版走用户目录，否则 `web/backend/.data` | `web/backend/app/config.py` | 想把任务记录与产物放别处（并行实例必须分开） |
| `MONITOR_WEB_SERVER` | `werkzeug`（默认）/ `waitress` | `web/backend/run.py` | 纯 Web 形态选 WSGI；`waitress` 需另装依赖 |
| `MONITOR_WEB_PATH_ROOTS` | `os.pathsep` 分隔的**绝对路径** | `web/backend/app/pathguard.py` | 交付目录不在默认允许根时显式登记（相对路径被静默跳过） |
| `MONITOR_API_TOKEN` | 由桌面外壳生成并注入 | 注入 `web/desktop_shell.py` ‖ 校验 `web/backend/app/api/__init__.py` | 手工起后端连 API 时才需要；`--no-token` 是显式逃生口 |
| `MONITOR_BOOTSTRAP_TOKEN` | 一次性引导令牌 | 注入 `web/desktop_shell.py` ‖ 校验 `web/backend/app/__init__.py` | 外壳首启给界面种凭证 cookie，不是长期口令 |
| `MONITOR_BOOTSTRAP_DEADLINE` | 不设（不过期）；外壳签发时设 `now+60s` | 注入 `web/desktop_shell.py` ‖ 校验 `web/backend/app/__init__.py` | 引导令牌绝对到期时刻（epoch 秒）；时标读不出来 = 当作过期（fail-closed） |
| `MONITOR_BOOTSTRAP_LOOPBACK_ONLY` | 不设；外壳签发时设 `1` | 注入 `web/desktop_shell.py` ‖ 校验 `web/backend/app/__init__.py` | `1` = 引导令牌只接受本机回环兑换 |
| `MONITOR_TRUSTED_HOSTS` | 逗号分隔主机名（默认只信回环） | `web/backend/app/api/__init__.py` | 允许局域网另一台机器访问时显式放行 |
| `MONITOR_READONLY` | 不设；`--allow-anonymous` 非回环启动时由 `run.py` 置 `1` | `web/backend/app/api/__init__.py` | 匿名只读演示：写操作（POST/PATCH/DELETE）一律 403 |
| `MONITOR_DEV_CORS` | 关（默认）/ `1` 打开 | `web/backend/app/api/origin.py` | 本地前端开发（Vite 5173 / 预览 4173）跨源联调 API 时显式打开；交付形态不需要 |
| `MONITOR_MAX_UPLOAD_MB` | `50` | `web/backend/app/config.py` | 现场要传更大原始数据时（超限入口即拒，不落盘） |
| `MONITOR_TASK_HEARTBEAT` | `5.0` 秒 | `web/backend/app/engine_probe.py` | 任务心跳间隔（四个 `MONITOR_TASK_*` 超时变量非正/非有限一律回落默认值） |
| `MONITOR_TASK_IDLE_TIMEOUT` | `1800.0` 秒 | `web/backend/app/engine_probe.py` | 无心跳即判死；机器很慢、任务被误判时调 |
| `MONITOR_TASK_TIMEOUT_FLOOR` | `14400.0` 秒 | `web/backend/app/engine_probe.py` | 任务级总超时下限 |
| `MONITOR_TASK_TIMEOUT_CAP` | `86400.0` 秒 | `web/backend/app/engine_probe.py` | 任务级总超时上限 |
| `MONITOR_SIM_SPEED` | `1.0` | `web/backend/app/engine_sim.py` | 沙箱模拟跑快/跑慢（诊断与自动化测试用） |
| `MONITOR_UPDATE_MANIFEST_URL` | 空 = 自动更新关闭 | `web/backend/app/updates.py` | 启用更新检查：指向 HTTPS 版本清单（见 §9） |
| `MONITOR_UPDATE_HOSTS` | 空 | `web/backend/app/updates.py` | 安装包放 CDN 时的主机白名单（不登记就下不动） |
| `MONITOR_UPDATE_SIGNER_THUMBPRINT` | 空 ⇒ 只能检查，下载与安装禁用 | `web/backend/app/updates.py` | 本地钉住的可信签名指纹（不能拿清单自证，fail-closed） |
| `MONITOR_UPDATE_DIR` | `<数据目录>/updates` | `web/backend/app/updates_staging.py` | 换暂存目录（下载件与 `pending.json` 落点） |
| `MONITOR_UPDATE_ALLOW_HTTP` | 关 | `web/backend/app/updates.py` | 只给本地开发；交付形态（FROZEN）误设也永不生效 |
| `MONITOR_SIGN_CHECK_PATH` | 由程序内部设置 | `src/monitor_tool/utils/authenticode.py` | ⚠ 不是使用者开关：程序传路径给验签脚本用（防引号注入） |
| `MONITOR_PERF_SINK` | 空（默认关） | `src/monitor_tool/utils/perf_probe.py` | 性能打点 JSONL 落盘目录；不设则探针零 I/O |
| `MONITOR_PERF_INJECT` | 空 | `src/monitor_tool/utils/perf_probe.py` | 仅供判别力自检（指定 tag 注入延迟）；生产绝不设置 |
| `MONITOR_PERF_OPTS` | 空（全部优化开关默认关） | `src/monitor_tool/utils/perf_switches.py` | 逗号分隔（`b2`/`c1`/`c2`/`c3`/`c4`/`b3`/`b5`）；只有真机 A/B 才逐条打开 |
| `MONITOR_PERF_ALL` | 空 | `src/monitor_tool/utils/perf_switches.py` | 设 `1` 一次打开全部优化开关（仅真机批次「全开臂」） |

非交付件范围：`tools/`、`tests/`、`web/backend/tests/`、`packaging/` 里的开发机/测试专用旋钮不在本表（如 `WB_RUN_LOG` 改运行日志路径、`WPS_JOB_KILL_ENABLED` 进程树强杀开关——后者**会杀用户文档**，默认关闭）。

⚠ `MONITOR_MAX_UPLOAD_MB` 与 `MONITOR_WPS_MODE` 由 `web/backend/app/env_guard.py` 解析：缺省/空白静默用默认值；非法、非正、非有限、超上限或枚举外的值会告警并回落默认（`50.0` / `auto`），配置错误不会导致后端导入期崩溃。

## 6. 汇总表配置键（`_WeatherConfig`，仅单趟模式按面板值写回）

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `GEN_PERIODS` | int | `1` | 连续生成期数；1=仅当期，>1 连续多期（上限 3650） |
| `GEN_INTERVAL_DAYS` | int | `1` | 相邻期间隔天数；1=每天，7=每周，30=每月。**逐轮模式的续列步长也读此项** |
| `GEN_START_DATE` | str | `""` | 留空=末期为今天往前递推；填 `YYYY-MM-DD` 则向后生成 |
| `GEN_DATE_LIST` | str | `""` | 精确日期清单（`;`/`,`/换行分隔）；**优先于**上面两项 |
| `SILENT_MODE` | bool | `false` | true=不弹完成提示并写运行日志 |
| `ENABLE_CAIYUN` / `ENABLE_QWEATHER` / `ENABLE_SENIVERSE` / `ENABLE_OPENMETEO` | bool | 以模板为准 | 四个天气厂商开关；「设置 → 天气与联网」可一键全开/全关 |

运行参数（`run_core`，非模板键）：`rounds` 1~365（解析失败或 <1 回退 1，>365 钳 365）、`pdf_mode` `com`/`dialog`（非法回落 `com`）、`recalc_mode` `full`/`auto`/`minimal`（非法回落 `full`；`auto`/`minimal` 在 WPS 非自动重算时自动升级为 `full`）、`sleep_scale` 0~10（inf/nan 回落 1.0）。

## 7. 备份、日志与隐私

- 备份双池（每次写盘前 / 每次运行前，各自轮转，见 USAGE §11）；「模板体检 / 自动补全」**写前备份失败 ⇒ 拒绝写入**。
- 一切落盘走 `utils/log.py::_disk_log`（自动脱敏 + 8MB 轮转）；日志路径可用 `WB_RUN_LOG` 改，不可写时永久降级到默认路径。
- 桌面应用日志统一经 `utils/applog.py::app_logger`（stdlib `logging`）输出：处理器在 emit 时取**当前** `sys.stdout/stderr`，兼容桌面 `_StampedRedirector`（时间戳+GUI 队列+落盘）与 Web `_TeeRouter`（SSE+落盘）的动态接管；`monitor_tool.app` 设 `propagate=False` 防 root 桥重复落盘。新增桌面代码不得直接 `print`（`_verify_observability_reachable` 硬门禁）。
- 崩溃兜底：顶层异常写 `<程序目录>/监测数据自动添加工具_崩溃日志.txt`（唯一要求用户回传的文件，写前脱敏）；致命信号转储 `logs/crash-<pid>.log`。
- 目录整体外发前跑 `py -3 tools/_privacy_scan.py` 确认交付面干净；`data/`、`logs/`、`dist/`、`build/` 均不入库。

## 8. 发版

### 8.1 版本号

唯一版本源：`src/monitor_tool/utils/version.py::__version__`（CalVer `年.月.日`）。exe 文件版本 = 前三段 + 构建时分 `年.月.日.HHMM`；GUI 展示回退值从 version 取值（ADR-5）。**发版只改一行**；判断"今天是否已发过版"用 `py -3 tools/release.py --plan-version`（读 git tag 创建日期）。

### 8.2 流水线入口与次序坑

权威命令表 = **`release/README.md`「发版流水线」节**（命令、判据、编号、次序都以它为准；本文不复述九步）。

> ⚠ **唯一要记住的次序坑**：⑨ 构建安装器**早于** ⑦ 打包——⑦ 的四件套白名单含安装器，`tools/release.py` 前置校验查不到安装器就直接中止（不静默降回三件套）。权威表次序是 …⑥ → ⑨ → ⑦ → ⑧。守卫 `tools/_verify_release_pipeline_single_source.py` 钉住其他文档只准指向权威表。
>
> ⚠ **两个 spec × 两个解释器**：`packaging/监测报表平台_WebView.spec` → `监测数据自动添加工具.exe`，**必须用 `web/backend/.venv/Scripts/python.exe`**；`packaging/监测数据自动添加工具.spec` → `…_Tkinter兜底版.exe`，用 `py -3`。用错解释器构建 WebView spec 会打出「能启动、一 import app 就崩」的废 exe（体积 ~22MB 掉到 ~15MB）；spec 已在求值期断言 flask/webview/clr 可导入。

- **安装器版本必须等于 exe 实际版本资源**（`dev.py build --version` 只喂 ISCC）：先构建 exe → 读实际版本 → 用该版本构建安装器 → 再跑第 ⑦ 步。
- **出包前 preflight**：`py -3 tools/release.py --preflight` 验「工作树干净 ‖ 真机与产物凭据新鲜（EXECUTED 且含 `--with-pack`）‖ 凭据背书的构建号 = 本次交付 ‖ 最后一次随包代码提交被凭据 head 覆盖」，不过就 REFUSE(2)；逃生口 `--force --force-reason 为什么`（缺理由同样拒，留痕 `logs/release_forced.jsonl`）。
- **不要手改 `release/README.md` 头行**（`最近正式发版：…` 是机器可解析形态，`release.py` 靠它插历史表；手改会造成自我取代并判红）。
- **出包后**：`dist/` 顶层只允许「交付 exe + 当版安装器」；历史安装器自动归档 `dist/archive/`；归档清理口径单源 `tools/_plan_archive_cleanup.py::KEEP_DIST/KEEP_RELEASE/KEEP_LOGS_DAYS`（`dist/archive` 留 5 版 · `release/archive` 留 3 版 · `logs/` 不删 · **`data/` 永不碰**）。
- **Defender 排除**是构建期临时手段：`一键添加Defender排除.bat`（1=添加 2=移除 3=查看），构建完成后建议撤除；目录级排除本身是供应链风险。
- **模板体检要进发版清单**：`py -3 tools/_verify_template_health.py` 检「幻影 UsedRange」（只能手跑，需 WPS + 用户模板）。
- **发版前手动 UAT 回归清单**：UAT-A/B/D、产品能力 C1–C11、`_fe_flow_e2e`、`_visual_regression`、`_uat_keyboard`、备份恢复演练的命令/口径/联动规则见 [TESTING.md](TESTING.md) §7.1。

## 9. 自动更新（配置与运维）

**当前状态**：未挂任何公开更新源 ⇒ 代码在、判据在、设置页那张卡在，但用户端拿不到更新——**设计内未启用**，不是回归。要启用需自备版本清单 + 可匿名下载安装包的静态托管（HTTPS 最理想）。

**做/不做**：检查 → 提示 → 下载并双验（SHA256 + Authenticode 签名人指纹，缺一不装）→ 暂存 → 用户确认后**退出时静默安装**。刻意不做：立即安装端点、静默检查/后台轮询、回滚、对外 SmartScreen 信誉。

**信任锚**：清单只提供期望值，不是信任锚；真判据 = 本地 `MONITOR_UPDATE_SIGNER_THUMBPRINT`（证书 SHA-1）；清单里声明的指纹只用于告警。更新源/指纹/主机白名单**只来自环境变量**，端点不接受请求体覆盖。

**配置**：`MONITOR_UPDATE_MANIFEST_URL`（HTTPS；本地开发可 `MONITOR_UPDATE_ALLOW_HTTP=1`，FROZEN 永不生效）、`MONITOR_UPDATE_SIGNER_THUMBPRINT`（40 位十六进制；缺失 ⇒ 只能检查不能下载）、`MONITOR_UPDATE_HOSTS`、`MONITOR_UPDATE_DIR`。`GET /api/update/status` 分开返回 `sourceConfigured`（可检查）与 `configured`/`installable`（可下载/安装）及 `reason`。

**清单契约**（UTF-8 JSON，`schema=1`；每次请求现拉，不猜不回落；上游坏值 502）：

```json
{
  "schema": 1,
  "latest": "2026.11.2.1530",
  "minSupported": "2026.10.1",
  "publishedAt": "2026-11-02T15:30:00+08:00",
  "notesUrl": "https://updates.example.internal/releases/2026.11.2.1530.html",
  "installer": {
    "url": "https://updates.example.internal/packages/监测数据自动添加工具_安装器_2026.11.2.1530.exe",
    "size": 48123456,
    "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "signature": { "thumbprint": "AB12…（可选，仅用于告警）" }
  }
}
```

逐字段判据：`schema` 必须 1；版本格式 `年.月.日[.HHMM]`（数值逐段比较，缺段补 0）；`notesUrl` 与 `installer.url` 的 host 均须 ∈ 清单主机 ∪ `MONITOR_UPDATE_HOSTS`；`size` 正整数 ≤ 512 MB（下载逐块核对且最终相等）；`sha256` 64 位十六进制；`signature` 给了但不是对象 ⇒ 502。上限：清单 ≤ 256 KB、拉取超时 20 s、下载连续 60 s 无数据才超时。

**界面语义（检查 ≠ 下载 ≠ 安装）**：下载前端窗口 10 分钟；「退出时安装」body 必须 `{"confirm": true}`，服务端置真前再复核（存在/大小/SHA256/签名）；取消先删标记再删安装包；坏记录（`broken`）与文件被清理都禁用安装并显示原因。

**退出安装生命周期**：确认后 `pending.json` 的 `installOnExit=true` → 外壳在**服务就绪之后**注册 `atexit` 钩子（`--selftest`/`--no-browser` 不注册）→ 退出时重新复核，失败则关标记、写 `lastError`、不启动安装器（绝不重试循环）→ 通过则 `Popen([安装器, "/SILENT", "/NORESTART", "/SUPPRESSMSGBOXES", "/FORCECLOSEAPPLICATIONS"])`，固定 argv、无 shell，先落盘标记再启动。钩子永不抛异常、不改变退出码。

**发版侧步骤**（8.1）：构建并签名 → 算 sha256/size → 上传安装包与发布说明 → 写清单（`minSupported` 只在确实不兼容时上调）→ 在装了根证书的客户机实测「检查 → 下载 → 退出安装」全链 → 再对外发布清单。

清单由现有发版产物生成器从**真实安装包**现场生成，不手写哈希：

```bash
py -3 tools/_gen_release_artifacts.py --update-manifest \
  --version 2026.12.5.2221 \
  --installer dist/监测数据自动添加工具_安装器_2026.12.5.2221.exe \
  --installer-url https://updates.example.test/packages/监测数据自动添加工具_安装器_2026.12.5.2221.exe \
  --notes-url https://updates.example.test/notes/2026.12.5.2221.html \
  --manifest-out docs/release/update-manifest_2026.12.5.2221.json
```

生成器只校验 HTTPS、版本形状、文件大小并计算 SHA256，**不会上传或发布**。公开清单主机与静态托管仍须运维提供；未配置 `MONITOR_UPDATE_MANIFEST_URL` 时客户端保持离线禁用。

⚠ **静默安装必须带 `/FORCECLOSEAPPLICATIONS`**：缺它时安装器对"无法自动关闭占用程序"默认 Abort、**退出码仍 0**、什么都没装（2026-10-31 真机升级轮实测）。此开关会结束**任何**占用目标文件的进程。

⚠ **仍未真跑的边界**：① 以 `.1716` 或后续版为 `latest` 的那一轮整链；② 非管理员、多用户共享机器；③ 叶证书到期/吊销后已下载未安装的旧包复验。三条属发版窗口才能补验的边界（不是工程待办）。

排障表见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md) §5。

## 10. 代码签名与内部根证书（摘要）

- 方案 C：内部 CA 代码签名（Authenticode + RFC3161 时间戳），**修**交付件可验签与审计；**不修**对外 SmartScreen 信誉、不保证消除 Defender `!ml` 误报。
- 材料生成：`tools/make_signing_cert.py`（默认目录 `%USERPROFILE%\monitor-signing`，已存在拒绝覆盖除非 `--force`）；只读核对 `--check`。
- 接线：Gitea secrets `SIGN_CERT_BASE64` / `SIGN_CERT_PASSWORD` + 变量 `SIGN_ENABLED=true`；runner 所在机 `LocalMachine\Root` 装根证书（未装 ⇒ `Get-AuthenticodeSignature` 返回 `UnknownError` ⇒ 双验失败；这是设计）。
- 本机签名：`py -3 tools/dev.py build --sign` 或 `dev.py sign`（叶证书在 `CurrentUser\My` 时自动走 `/sha1`，argv 无口令）；`--verify-only` 只核对；退出码 fail-closed。
- 完整操作手册（材料/接线/runner 前置/本地发版/客户端部署/轮换/排障/三步逐步执行清单）：`records/archive-2026-12-03-doc-restructure/签名与根证书部署.md`（历史快照）。

### 10.1 签名材料与灾难恢复（A-37 · WP-10，2026-12-28）

> 审查 R2-9：开发机 = self-hosted runner = 签名机 = 真机测试台（单机集中），而私钥备份 / 灾难恢复 / 换机迁移没有成文指引。
> 本节是**现行运维口径**（命令与判据以 `tools/make_signing_cert.py` / `tools/sign_dist.py` 为准；历史细节见上条归档手册）。

**① 材料清单（全部不入库；`.gitignore` 已兜底，但兜底不是许可）**

| 材料 | 是什么 | 在用位置 / 通道 | 丢失后果 |
|---|---|---|---|
| `ca.key` | 根 CA 私钥（RSA 3072） | `%USERPROFILE%\monitor-signing\`（**不入库**；2026-12-28 维护者决定本地自用不设离线备份） | 丢失则无法同根续签/轮换，只能重建新 CA；泄漏 = 可冒充发布者 |
| `ca.cer` | 根 CA 公钥证书 | 同目录；客户端/runner 部署信任用 | 新机无法部署根信任 |
| `signing.key` / `signing.csr` | 叶证书私钥 / 请求 | 同目录 | 只需重生成叶证书（CA 在即可） |
| `signing.cer` | 叶证书（EKU=codeSigning） | 同目录 | 同上 |
| `signing.pfx` | 叶证书 + 私钥 + 链（密码保护） | 同目录；**CI 用**经 base64 存 Gitea Secret `SIGN_CERT_BASE64` | CI 签名步失败（fail-closed） |
| PFX 口令 | 保护 PFX / Secret 的口令 | 只走环境变量 / 密码保管处（**绝不进 argv、日志、仓库**） | PFX 无法导入 |

- 本机在用形态（2026-12-27 现场页）：叶证书在 `CurrentUser\My`，`SIGN_CRED_FORM=KEYSTORE`，口令在
  `%USERPROFILE%\monitor-signing\`（**绝不打印/入库**）；叶证书 SHA1 指纹 `EA8E28D3FEB0374A0881E1C644D179B756A6E981`
  （与 `ci.yml` 的 `SIGN_EXPECT_THUMBPRINT` 同源）至 2029-10-31。
- 只读核对：`py -3 tools/make_signing_cert.py --out %USERPROFILE%\monitor-signing --check`（打印指纹，不打印口令）。

**② 保管口径（2026-12-28 维护者决定）**

- 项目**仅本地个人自用、无分发/商用计划** ⇒ **完全移除签名材料离线备份任务**：不要求离线副本 A/B、不建线下介质台账、不做 6 个月复核/回执。
- 材料一律不入库；Gitea Secrets `SIGN_CERT_BASE64` / `SIGN_CERT_PASSWORD` 只是 **CI 的在用通道，不是备份**。
- 若本机材料丢失：按 ③ 的恢复步骤参考处理；当前 `make_signing_cert.py` 重建会生成新的根 CA + 叶证书，需同步更新本机证书库、Gitea Secrets 与期望指纹。若日后改为对外分发，再恢复“≥2 份离线副本 + 口令与介质分离”的要求。

**③ 恢复步骤（换机 / 材料丢失 / 重装系统）**

1. 从离线备份拷回 `monitor-signing/` 五件套（`ca.cer` / `signing.cer` / `signing.key` / `signing.csr` / `signing.pfx`；
   若同时丢 `signing.*` 但 `ca.key` 在 ⇒ 用 `make_signing_cert.py --force` 重签叶证书，客户端**无需**重装根）。
2. 只读核对：`py -3 tools/make_signing_cert.py --out <恢复目录> --check`（链校验 `: OK` + 指纹与发布说明登记一致）。
3. 恢复本机签名凭据（二选一）：
   - 导入 PFX 到 `CurrentUser\My`（默认走 `/sha1`，argv 无口令）后设 `SIGN_CERT_FILE` + `SIGN_EXPECT_THUMBPRINT`；
   - 或直接 `set SIGN_CERT_PASSWORD=<口令>` + `dev.py sign --cert <...>\signing.pfx --expect-thumbprint <SHA1>`。
4. 换机/新 runner 还必须：`LocalMachine\Root` 部署 `ca.cer`（管理员执行 `tools\install_internal_ca.ps1 -CertPath ca.cer`）；
   Gitea Secrets 重填 `SIGN_CERT_BASE64` / `SIGN_CERT_PASSWORD`、变量 `SIGN_ENABLED=true`。
5. 行为验收（不是看配置文件）：`py -3 tools/dev.py sign --verify-only` 对现有产物验签 rc=0；
   真实发版后按 §8 做 **UAC 静默安装读回**（安装目录内 exe 的 `Get-AuthenticodeSignature` = Valid 且 sha 与 `dist/` 一致）。

**④ 轮换与吊销**

- 叶证书 3 年：到期前 60 天用**同一 CA** 重签并换 PFX/Secret；旧安装包带 RFC3161 时间戳仍有效。
- 根 CA 10 年：换根 = 所有客户端重新部署根证书；非必要不换。
- 私钥泄漏：① 立即删 Secrets、置 `SIGN_ENABLED=false` 停用 ② 生成新 CA/叶证书 ③ 客户端 `-Uninstall` 旧根并部署新根 ④ 发布说明写明指纹变更。
  内部 CA 无 CRL/OCSP，**吊销 = 换根 + 通知**（方案 C 固有边界，B-4 维持内部 CA）。

**⑤ 恢复演练留痕**

- 2026-12-28（A-37 · WP-10）已在**隔离临时目录**完成一次「生成 → 模拟备份 → 删材料 → 从备份恢复 → `--check` 链校验 + 指纹比对」演练
  （未触碰在用 `monitor-signing` 与证书库）；命令与读数记入 `records/开发日志.md` §535 与该日 `memory/会话日志/`。
- 演练节奏：离线备份任务已按维护者决定取消，不再设 6 个月复核要求；换机/轮换后可按需做恢复演练（不强制、不登记回执）。

**⑥ 自用场景决定（2026-12-28）**

- 维护者已确认：项目仅本地个人自用、无分发/商用计划 ⇒ **签名材料离线备份与核对任务完全移除**：不再设离线副本 A/B、线下介质台账、定期复核或回执要求。
- 本页 §10.1 ①–⑤ 保留作为材料清单、恢复步骤、轮换/吊销与历史演练的应急参考；当前不产生任何待办。

**公开镜像 GitHub Actions**：主仓 CI 以外，公开镜像 `Lanigelevent/automation-report-system` 由 GitHub Actions 跑轻量 `ci`（无 WPS/无 data）。核对读数用只读工具：

    web/backend/.venv/Scripts/python.exe tools/_github_actions_status.py --sha <完整 sha>
    web/backend/.venv/Scripts/python.exe tools/_github_actions_status.py --ref main

令牌按 `GITHUB_TOKEN` / `GH_TOKEN` → `GITHUB_TOKEN_FILE` → 主目录 `.workbuddy` 下 `secrets` 目录的 `github_token` 默认文件取（只进 Authorization 头，不打印）；退出码 `0=success / 1=失败或取消 / 2=不可判定（pending/无 run/仅 skipped/网络不通）`，**2 不等于通过**。出口走 `netguard.open_guarded`（显式放行 `api.github.com`）。

## 11. CI 编排（`.gitea/workflows/ci.yml`）

- push 触发：`gate-test` / `gate-static` / `gate-frontend` / `quick-gate`（三者互相无 `needs`，同一 runner 上可能并发 ⇒ 墙钟类用例必须留余量）。
- `release-gate`（构建 + 签名 + 真机 E2E + 打包校验）只在 `workflow_dispatch` 或夜间定时运行 ⇒ **push 的绿不等于签名/真机验过**。
- runner 是**共享**的（还跑别的仓）；依赖墙钟的用例超时先查签名与同机并发，别直接当"我的改动炸了"。
- `gate-test` 在统一测试门禁前经 `tools/ci_bootstrap_lxml.py` 自举外置参照解析器 `lxml-ref`（WP-04b，双哈希校验；失败即阻断）⇒ 外置 DTD 活性自证在 CI 上真跑。
- runner 由 `GiteaRunnerGuard` 每 5 分钟守护重拉；只读诊断 `py -3 tools/runner_guard.py [--status]`。🔴 **不要 `taskkill /im gitea-runner.exe`**（本机两套注册共用映像名，会带走正在跑活的实例）。

## 12. 明确禁令

| 禁令 | 后果 |
|---|---|
| **不要用 Excel 打开/另存汇总表** | Excel 不保留 `xl/JDEData.bin`，宏静默丢失 ⇒ 汇总表被破坏 |
| 不要对运行中的程序/exe 用 `taskkill /F` | 留挂起 WPS 与孤儿工作簿；用 PID 定向 + 正常退出路径 |
| 不要并发驱动 WPS（含真机批次与 CI 同时跑） | 抢 COM、同名冲突、互相破坏（TESTING §4） |
| 不要绕过写盘前占用拦截强行写 | `file_is_locked` 是设计行为 |
| 不要手工编辑主库 JSON / 手工删 `.instance.lock` | 损坏隔离与双持锁保护会失效 |
| 不手改 `release/README.md` 头行 | 发版链路当场失效（OPERATIONS §8.2） |
| 不把长期 token 放进查询串 / 不提交密钥 | 历史/日志/截图无法回收；进门禁判红 |
| `data/` 永不碰（清理/归档口径） | 用户业务数据红线 |