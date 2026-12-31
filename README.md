# 监测数据自动添加工具

![License](https://img.shields.io/badge/license-Apache--2.0-blue) ![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4) ![Python](https://img.shields.io/badge/python-3.13%2B-3776AB) ![WPS](https://img.shields.io/badge/WPS-JSA%20%E5%AE%8F%E6%94%AF%E6%8C%81-orange)

[简体中文](README.md) | [English](README.en.md)

## 项目简介

每天一期的监测数据，不用再手工往 Excel 里加列：选好表、点一次「运行」，汇总表自动多一期、日报表自动联动、每期 PDF 自动导出（版式与手工导出完全一致）。

技术上它是一个 Windows 桌面工具：识别监测报表模板 → 注入/幂等修补 WPS JS 宏（JSA）→ 按配置追加监测日期列 → 日报表经外部链接联动 → 导出与人工操作版式一致的 PDF。

能力边界（务必先读）：本工具**不生成方案/报告文档**（代码中无任何 docx 生成能力）。它做的是「让汇总表多出一期数据 + 让日报表取到新数据 + 导出与人工版式一致的 PDF」；方案文档由工程师基于产出编制。

| 关键事实 | 值 |
|---|---|
| 平台 | Windows 10/11；单机桌面件（便携 exe 或安装器），无服务端依赖 |
| 依赖 | WPS Office（含 JSA 宏）用于真机链路；日常开发与默认门禁不需要 WPS |
| 网络 | 默认不联网；天气接管与汇总表宏的天气 API 可一键全关，自动更新仅在配置更新源后启用 |
| 性质 / 许可 | **Apache-2.0**（2026-12-03 统一授权；全文见 [LICENSE](LICENSE)） |

## 目录

- [项目简介](#项目简介)
- [适用场景](#适用场景)
- [核心功能](#核心功能)
- [安装与运行](#安装与运行)
- [配置说明](#配置说明)
- [使用示例](#使用示例)
- [目录结构](#目录结构)
- [测试](#测试)
- [贡献指南](#贡献指南)
- [许可证](#许可证)

## 适用场景

**适合**：

- 基坑 / 管廊 / 隧道变形监测的日报、期报批量生成。
- 已有「汇总表 + 日报表」模板、每期只需追加新观测日期列的单位。
- 涉密 / 离线环境（关闭全部天气 API 且不配置更新源即可纯本地运行）。

**不适合**：

- 非 Windows 或未装 WPS（含 JSA 宏支持）的环境。
- 期望「输入数据 → 直接产出方案 Word」。
- 需要重写模板结构（本工具只按既有模板的公式与宏工作）。

### 与其它监测系统的分工（边界声明）

本工具**只做报表末端自动化**，不是监测平台。选型前请对照下表，避免错配期望：

| 环节 | 本工具 | 典型承担者 |
|---|---|---|
| 传感器采集 / 数据入库（Modbus、RS485、MQTT、时序库） | ❌ 不做 | 采集侧软件（如 DMPACK、OpenADMS 一类）或厂商采集网关 |
| 多用户 / 权限 / 分级报警推送 | ❌ 不做 | 商业监测平台（如 ARGUS 一类）、自建 B/S 系统 |
| 变形量计算与限差判定 | ✅ 做（在既有模板公式内写入参数并重算，不另建算路） | — |
| 汇总表按期追加列 / 日报表联动 / 版式一致 PDF | ✅ 做（本工具主体） | 人工逐期操作，或定制的 VBA / 脚本 |
| 方案 / 报告文档撰写 | ❌ 不做 | 工程师撰写，本工具只产出表与 PDF |

一句话：**上游系统把数据算进汇总表，本工具负责"按期把表推进一期、并导出与人工一致的 PDF"**。已有采集/分析平台时，本工具可作为其下游的报表发布环节；没有时，它也不会替您采集。

### 三条硬约束

| 约束 | 含义与代价 |
|---|---|
| 日期不归本工具管 | 不读取、不计算、不写入任何日期值；日期由汇总表内公式与宏自动续列决定，换模板不用改代码 |
| PDF 版式必须与人工一致 | 默认走 COM `ExportAsFixedFormat` 直出（无弹窗、不抢焦点）；同一 WPS 渲染引擎下实测与原生对话框导出 8/8 页方向一致、像素差 0.0000%；`dialog` 保留为可选校验路径 |
| 宏与部件不得被销毁 | 写盘走 zip 原地替换，绝不 `wb.save()` 直接覆盖含图表/宏的工作簿（会静默剥离宏与 JDEData） |

## 核心功能

| 能力 | 具体行为 | 代码落点 |
|---|---|---|
| 模板识别 | 发现并识别汇总表/日报表与各数据页角色；未登记的角色拒绝算、不猜 | `src/monitor_tool/core/template_patch.py` |
| 宏注入与幂等重打 | 注入 WPS JS 宏；重打走幂等标记，同一模板反复处理不产生重复代码；运行前硬校验宏存在 | `core/macro_patch.py` |
| 配置写回 | 面板参数写回 `_WeatherConfig`，并同步各表的工作表级开关 | `core/config_io.py` |
| 追加日期列与联动 | 追加 N 期观测日期列 → 打开日报表 → 刷新外部链接 → 保存 | `core/module_autofill.py` / `core/run_shift.py` |
| 随机数据注入 | 按各表参数族（噪声区间/容差/步长/单位）注入；公式解析只认完全理解的形态 | `core/random_inject.py` / `core/limit_judge.py` |
| PDF 导出 | 复用 WPS 原生「输出为 PDF」链路以保住自动纵横向；支持逐轮导出 | `wps/wps_pdf.py`（经 COM 子线程超时护栏） |
| 回读对账 | 写后回读逐格校验，未追加或部分失败绝不显示「完成」 | `core/readback.py` |

### 已知限制

| 限制 | 含义 | 现状 / 怎么核 |
|---|---|---|
| 真机链路依赖 WPS | 「版式与人工一致」靠 WPS 渲染引擎，进不了 push 门禁 | `release-gate` 只在手动/夜间定时跑真机；CI 绿 ≠ 真机验过；读数看 `logs/e2e_evidence.json` 的 `verdict` |
| 自动更新未启用 | 代码与判据都在且 fail-closed，但没有公开的清单主机 | 设计内未启用；启用步骤见 [OPERATIONS.md 的自动更新节](docs/OPERATIONS.md) |
| 对外信任靠内部可信链 | 内部 CA 压不住 SmartScreen「未知发布者」，EV 证书自 2024-08 起也不再绕过 | 对外信任走 GPO 根证书分发 + 内部可信源 + SHA256 清单；首次运行可能有一次提示 |
| 浏览器级验证不在 CI | 视觉回归、全键盘走查、跨页交互 E2E 都需本机 Edge + 构建产物 | 本机跑 `tools/_visual_regression.py` / `_uat_keyboard.py` / `_fe_flow_e2e.py`；基线在 `tests/visual_baseline/` |
| 只按既有模板工作 | 不重写模板结构、不生成方案文档、不支持非 Windows/无 WPS 环境 | 见上文「适用场景」 |

### 关键决策

> 两条**已拍板**的口径，改动前先读本节；决策过程见 `docs/DECISIONS.md` 与 `records/` 中的对应轮次。

- **PDF 导出默认 COM 直出**（同一 WPS 渲染引擎，经 `ExportAsFixedFormat` 直出、不经「输出为 PDF」对话框）：与手工在 WPS 里「输出为 PDF」逐页一致（实测像素差 0.0000%）；
  `dialog`（原生对话框）仅作可选校验路径，不参与自动化批次。—— 维护者 2026-11-19 拍板。
- **代码签名不采购 EV**：EV 证书自 2024-08 起不再绕过 SmartScreen（微软官方口径），买它也不消提示；
  对外信任改走「内部 CA + GPO 根证书分发 + SHA256 清单 + 内部可信源」。—— 2026-11-12 拍板、2026-11-20 前提更正。

## 安装与运行

### 环境要求

| 项 | 要求 | 说明 |
|---|---|---|
| 操作系统 | Windows 10/11 | 桌面壳依赖 WebView2 |
| WPS | 含 JSA 宏支持 | 仅真机 E2E / UAT 需要；日常开发与默认门禁不需要 |
| Python | 3.13+，一律 `py -3` | 后端 venv 必须 `--system-site-packages`，以继承系统 `win32com` / `openpyxl` |
| Node.js | `^20.19.0 \|\| >=22.12.0` | 前端产物不入库，出包前必须本机构建；具体约束见 `web/frontend/package.json` |

### 最短路径（拿到交付包之后）

1. 解压 → 双击 `监测数据自动添加工具.exe`。
2. 选左侧「数据导入」→ 在配置卡里核对追加几期 / 间隔 / 起始日期 / 日期清单、是否导出 PDF、日报表路径与 PDF 路径。
3. 回「工作台」，点「直接用汇总表生成」（旁边有汇总表下拉）。
4. 读结果摘要：完成轮数、追加日期区间、PDF 份数、保存状态、回读对账结论。

> 传统桌面界面（第 4 层渲染兜底）仍保留「选汇总表 → 选日报表 → 点『▶ 运行』」的旧流程，仅在 WebView2 / Edge 都不可用时使用。

不装 WPS 的机器也能先看界面：设 `MONITOR_WPS_MODE=simulated`（产物与界面都会标注模拟，不冒充真执行）。

两种形态的程序本体相同，只有数据落盘位置不同（自动探测）：

| 形态 | 适合 | 数据落在哪 |
|---|---|---|
| 便携 exe（绿色版，推荐） | 换机 / 多工程并行 / 涉密离线 | `backups\` / `logs\` / `config\` 建在 exe 旁边 |
| 安装器 exe | 单机长期使用、要开始菜单/桌面快捷方式与卸载入口 | Program Files 不可写时自动回退到 `%LOCALAPPDATA%\监测数据自动添加工具\` |

交付包由维护者按发版流水线产出（当版 zip 与 sha256 见 `release/README.md`（内部记录，未随公开仓发布））；本仓不提供下载镜像。卸载安装版不会删除监测数据与备份。

### 源码方式运行

```powershell
py -3 -m pip install -r requirements.txt
py -3 src/app.py                        # 桌面版（WebView2 外壳）
# 兼容历史入口（shim）：py -3 src/自动添加监测数据_GUI.py
```

开发环境（完整链路）：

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

## 配置说明

### 数据落点

| 位置 | 存放内容 |
|---|---|
| `config/settings.json` | 界面与运行偏好：`pdf_mode`（`com`/`dialog`）、`config_mode`（`core`/`advanced`）、`export_pdf`、`pdf_append_date`、`rounds`、`sleep_scale`、`geometry` 等 |
| `backups\` | 备份双池（自动备份 30 份 / 预运行 5 份，各自轮转） |
| `logs\` | 运行日志与崩溃记录（已脱敏，按 8 MB 轮转）；真机凭据 `e2e_evidence.json` |
| `%LOCALAPPDATA%\MonitorReportShell\` | 界面层任务记录与产物（`store.json` / `uploads\` / `reports\`） |
| `web/backend/.data` | 后端数据目录（安装版按用户目录回退；可用 `MONITOR_WEB_DATA` 覆盖） |

### 环境变量（常用项）

完整清单以 [OPERATIONS.md 的「环境变量全集」节](docs/OPERATIONS.md)为权威，两侧漂移由 `tools/_verify_env_inventory.py` 双向判红。

| 变量 | 取值 / 默认 | 说明 |
|---|---|---|
| `MONITOR_WPS_MODE` | `auto`（默认）/ `com` / `simulated` | 执行引擎；`simulated` 是沙箱模拟，产物与界面均标注 |
| `MONITOR_RANDOM_BACKEND` | `com`（默认）/ `openpyxl` | 随机注入写后端；`openpyxl` 仅作 WPS 异常时的止血回退（PDF 导出仍依赖 WPS） |
| `MONITOR_WEB_HOST` / `MONITOR_WEB_PORT` | `127.0.0.1` / `8770` | 后端监听地址与端口 |
| `MONITOR_API_TOKEN` | 由桌面外壳生成并注入 | 本地 API 鉴权令牌；默认带 token，`--no-token` 是显式逃生口 |
| `MONITOR_MAX_UPLOAD_MB` | `50` | 上传体积上限（入口即拒，不落盘） |
| `MONITOR_COM_*_TIMEOUT` | 见 `src/monitor_tool/wps/com_guard.py` | COM 子线程超时护栏族；超时即放弃并如实留痕 |

### 安全约束

- 工具默认不联网；天气接管（默认开启）与汇总表宏的天气 API 可在「天气与联网」页全部关闭，自动更新仅在配置更新源后启用。后端出口统一走 `netguard`（scheme/host 白名单）。
- 本地 API 默认带 token，只信任回环主机；局域网访问须显式 `MONITOR_TRUSTED_HOSTS`。
- 一切写盘受 `pathguard` 约束；越界路径直接 400。
- exe 与安装器带 Authenticode 签名 + RFC3161 时间戳；自动更新按 SHA256 + 本地钉住的签名指纹双验。

## 使用示例

**示例 1：提交前门禁**

```powershell
py -3 tools/dev.py gate
# 预期末行：4 PASS / 0 SKIP / 0 FAIL（lint + 主套件 + 契约 + 守卫）
```

**示例 2：日常迭代只跑相关套件**

```powershell
py -3 tools/dev.py test --affected   # 按 git 变更集只跑相关套件，不是提交门禁
py -3 tools/dev.py contract          # 后端契约（不在主套件入口里）
py -3 tools/dev.py fe                # 前端 tsc + eslint + vitest
```

**示例 3：浏览器里看 Web 版**

```powershell
# 终端 A：起后端
web/backend/.venv/Scripts/python web/backend/run.py --port 8770
# 终端 B：前端开发服务器
cd web/frontend; npm run dev          # Vite 5173，代理 /api → 8770
```

**示例 4：出包与签名**

```powershell
py -3 tools/dev.py build --version <年.月.日.HHMM>
py -3 tools/dev.py sign ...
```

## 目录结构

```text
自动化报告生成系统/
├─ src/                         业务唯一真值源（桌面版与 Web 后端共用）
│   ├─ app.py                   源码直跑入口
│   └─ monitor_tool/
│       ├─ core/                主链路：模板识别、宏补丁、日期列、随机注入、PDF、回读
│       ├─ wps/                 COM 子线程超时护栏与窗口特征
│       ├─ ui/                  主题、控件、token 单一源
│       └─ utils/               日志脱敏、路径守卫、version.py（版本号唯一源）
├─ web/
│   ├─ desktop_shell.py         WebView2 外壳 + API token 注入
│   ├─ backend/                 Flask API、安全治理、任务调度（tests 为契约测试）
│   └─ frontend/                React + TS + Tailwind（构建产物不入库）
├─ tests/                       主套件；run_all_tests.py::SUITES 是权威清单
│   └─ visual_baseline/         视觉回归基线
├─ tools/                       守卫、发版流水线、UAT；dev.py 是命令统一入口
├─ packaging/                   PyInstaller spec + Inno Setup 安装器
├─ docs/                        8 份日常文档（INDEX/ARCHITECTURE/DECISIONS/OPERATIONS/USAGE/TESTING/CONTRIBUTING/TROUBLESHOOTING）
├─ records/                     追加型记录原文（TODO、开发日志主文件+卷1~29、发布说明、报告、归档）
├─ memory/                      仓内跨会话记忆（工作现场 / 口径与偏好 / 会话日志）
├─ release/                     发布物索引与历史版本表（发版流水线权威命令表）
└─ .gitea/workflows/ci.yml      CI 编排
```

## 测试

| 层级 | 命令 | 说明 |
|---|---|---|
| 提交门禁 | `py -3 tools/dev.py gate` | lint + 主套件 + 契约 + 静态守卫 |
| 主套件 | `py -3 tests/run_all_tests.py` | 默认纯 CPU、无需 WPS；套件清单以 `SUITES` 为准 |
| 后端契约 | `web/backend/.venv/Scripts/python -m pytest web/backend/tests -q` | 不在主套件入口里 |
| 前端 | `py -3 tools/dev.py fe` | tsc + eslint + vitest |
| 完整门禁 | `py -3 tools/dev.py test --full` | 含真机 WPS E2E 与打包产物校验（需 WPS 与 `dist/*.exe`） |
| 静态守卫 | `py -3 tools/dev.py guards` | 注册表 `tools/_guards.toml` 派生 |

通过判据：退出码 `0` 通过 / `1` 有失败 / `2` 守卫拒绝（变异残留或孤儿套件未登记）。显式 SKIP 会打印原因，**跳过不等于通过**；真机证据看 `e2e_evidence.json` 的 `verdict`（`EXECUTED` 才是跑过，`SKIPPED` 是本轮没跑）。详细判据与覆盖边界见 [TESTING.md](docs/TESTING.md)。

CI（`.gitea/workflows/ci.yml`（内部记录，未随公开仓发布））：`gate-test` / `gate-static` / `gate-frontend` / `quick-gate` 在 push 时运行；`release-gate`（构建 + 签名 + 真机 E2E + 打包校验）只在 `workflow_dispatch` 或夜间定时运行。

## 贡献指南

- 分支从 `master` 切出；提交信息用 conventional commits（`feat:` / `fix:` / `docs:` / `refactor:`）。
- pre-commit 拦截 ruff（F,I）、孤儿套件、`tests/tools` 死导入与未定义名、docstring 增量、U+FFFD。
- **提问与缺陷**：用 ``.gitea/ISSUE_TEMPLATE/``（内部记录，未随公开仓发布） 提交（issue 是唯一受理渠道）。
- **接收 PR**：接收；PR 填 ``.gitea/PULL_REQUEST_TEMPLATE.md``（内部记录，未随公开仓发布） 并附门禁实测输出。
- **行为准则与安全**：协作要求见 [CONTRIBUTING.md](docs/CONTRIBUTING.md) §1 铁律与 §6 审查清单；安全约束与披露口径见同文件 §10（安全问题请私下报告维护者，不要开公开 issue）。
- 三条红线（全文见 [CONTRIBUTING.md §二](docs/CONTRIBUTING.md)）：构建 exe 必须用 `web/backend/.venv/Scripts/python.exe`（用系统 `py -3` 会静默产出废 exe）；不要并发驱动 WPS；新增断言/守卫必须带判别力自检。
- 接手顺序：[AGENTS.md](AGENTS.md) → `memory/工作现场.md`（内部记录，未随公开仓发布） → `records/TODO.md`（内部记录，未随公开仓发布） → `records/开发日志.md`（内部记录，未随公开仓发布）。反复踩过的坑先查 [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。
- 日常文档入口：[docs/INDEX.md](docs/INDEX.md)。

## 许可证

**Apache License 2.0**：允许在遵守许可证条款（保留版权与许可声明、标明修改）的前提下使用、修改与分发，全文见 [LICENSE](LICENSE)。

第三方依赖各按其自身许可证执行，清单见 [docs/THIRD-PARTY.md](docs/THIRD-PARTY.md) 与 [requirements.txt](requirements.txt)；第三方素材与业务数据不随本仓代码许可证一并授权。
