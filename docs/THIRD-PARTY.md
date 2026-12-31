# 公开项目引用台账

> **权威范围**：本项目引用的全部公开项目、引用部分与仓库地址（唯一清单）。
> **不是权威**：依赖版本以 `requirements*.txt`、锁文件与 `web/frontend/package-lock.json` 为准；许可证全文以各上游仓库为准。
> **维护规则**：新增/升级依赖或引入代码、数据、模型时同批更新本表；移除时删行，不留死行。
> **原文出处**：本表取代了旧的 `开源项目引用记录.md`；后者作为记录原文归档在 `records/archive-2026-12-03-doc-restructure/开源项目引用记录.md`（只作追溯，不再编辑）。

## 1. 直接依赖与运行时依赖

| 公开项目 | 仓库地址 | 引用类型 | 引用部分 | 本项目位置/用途 | 许可证 | 依据 |
|---|---|---|---|---|---|---|
| openpyxl | https://github.com/theorchard/openpyxl | 直接依赖 | `openpyxl`（xlsx/xlsm 读写） | 保宏 zip 部件原地改写 | MIT | requirements.txt:23 |
| defusedxml | https://github.com/tiran/defusedxml | 直接依赖 | `defusedxml`（openpyxl 可选加速项，本项目显式钉版） | openpyxl 建树路径拒绝 DTD 实体声明（2026-12-27 显式声明，此前只靠 dev 传递依赖在场） | PSF-2.0 | requirements.txt:26 |
| pywin32 | https://github.com/mhammond/pywin32 | 直接依赖 | `win32com` | WPS COM 自动化 + Win32 进程/窗口判定 | PSF-2.0 | requirements.txt:24 |
| uiautomation | https://github.com/yinkaisheng/Python-UIAutomation-for-Windows | 直接依赖 | `uiautomation` | PDF 导出对话框 UIA 点击回退 | Apache-2.0 | requirements.txt:25 |
| Flask / Werkzeug / Waitress | https://github.com/pallets/flask | 直接依赖 | `flask`、`werkzeug`、`waitress` | 本地后端 API、WSGI（SSE 用 `send_bytes=1`） | BSD-3-Clause | requirements.txt:30,33,34 |
| pywebview / pythonnet | https://github.com/r0x0r/pywebview | 直接依赖 | WebView2 桌面壳桥接 | 四层降级首层 | BSD-3-Clause / MIT | requirements.txt:31,32 |
| PyInstaller | https://github.com/pyinstaller/pyinstaller | 直接依赖 | 打包器 | 出 `dist/*.exe`（hiddenimports 随版本漂移） | GPL-2.0 + 例外 | requirements-dev.txt:14；`packaging/*.spec` |
| pytest / pytest-cov / syrupy | https://github.com/pytest-dev/pytest | 直接依赖 | 测试、覆盖率、快照等价 | 测试与快照闸 | MIT / Apache-2.0 | requirements-dev.txt:17-23 |
| ruff / mypy / pre-commit | https://github.com/astral-sh/ruff | 直接依赖 | 静态检查、类型、钩子 | 静态门禁 | MIT | requirements-dev.txt:24-27 |
| pip-audit / bandit / detect-secrets / hypothesis | https://github.com/pypa/pip-audit | 直接依赖 | SCA、SAST、密钥扫描、属性测试 | 安全与测试门禁 | Apache-2.0 / MIT | requirements-dev.txt:28-40 |
| React / React DOM | https://github.com/facebook/react | 直接依赖 | `react`、`react-dom` 19 | Web 前端 UI 与状态 | MIT | web/frontend/package.json:17-18 |
| Vite / TypeScript / Tailwind / PostCSS / Autoprefixer | https://github.com/vitejs/vite | 直接依赖 | 构建与样式链 | 前端构建 | MIT | web/frontend/package.json:22-42 |
| Vitest / Testing Library / axe-core / jsdom | https://github.com/vitest-dev/vitest | 直接依赖 | 单测、组件测试、无障碍扫描 | 前端门禁 | MIT / MPL-2.0 | web/frontend/package.json:22-42 |
| Node.js（便携版） | https://github.com/nodejs/node | 运行时 | `node`/`npm` | `tools/dev.py fe` 调 Vite/Vitest | MIT | `tools/dev.py`；台账 §五 |
| Inno Setup | https://github.com/jrsoftware/issrc | 运行时 | ISCC 编译器 | 生成安装器 | Inno Setup License | `packaging/installer.iss` |
| Inno 简体中文语言包（kira-96） | https://github.com/kira-96/Inno-Setup-Chinese-Simplified-Translation | 代码·数据 | `ChineseSimplified.isl`（随包入库） | 安装器中文界面 | 随上游 | `packaging/ChineseSimplified.isl` |
| Playwright（Python） | https://github.com/microsoft/playwright-python | 测试工具（非交付） | `sync_playwright` 驱动系统 Edge | 视觉回归/跨页 E2E/全键盘走查的本机 UAT 依赖；2026-12-29 实测 venv 装 **1.66.1**（不入 `requirements*.txt` 契约、不进 exe/CI；缺包或产物旧时显式 rc=2 SKIP） | Apache-2.0 | `tools/_visual_regression.py`、`tools/_fe_flow_e2e.py`、`tools/_uat_keyboard.py` |
| gitleaks | https://github.com/gitleaks/gitleaks | 运行时 | CLI 密钥扫描 | 提交/CI 前扫描（`tools/bin` 为空，版本待复核） | MIT | 台账 §五 |
| osv-scanner | https://github.com/google/osv-scanner | 运行时 | 依赖漏洞扫描 | SCA 门禁 | Apache-2.0 | 台账 §五 |
| lxml | https://lxml.de | 仅测试参照 | `tests/test_xml_entity_hardening.py` 的「天真解析器」对照（外置 DTD 载荷活性自证，WP-04b） | 不进 venv、不进产品：自举到 `tools/bin/lxml-ref`（不入库），只在测试子进程里上 `sys.path` | BSD-3-Clause | `tools/external_tools.json`；台账 §〇〇 A-37 |
| PyMuPDF | https://github.com/pymupdf/PyMuPDF | 直接依赖 | `fitz` 抽 PDF 首页文本 | 测试判据（故意不入主清单，spec 排除打包） | AGPL-3.0 / 商业 | requirements-dev.txt:43-50 |

## 2. 代码 / 数据 / 模型级引用

| 公开项目 | 仓库地址 | 引用类型 | 引用部分 | 本项目位置/用途 | 许可证 | 依据 |
|---|---|---|---|---|---|---|
| Open-Meteo | https://github.com/open-meteo/open-meteo | 运行时 | 公开天气 API（`api.open-meteo.com`、`archive-api.open-meteo.com`） | 天气/历史天气兜底源 | AGPL-3.0（服务端）/ CC-BY-4.0（数据） | `core/weather_sync.py` |
| WPS Office（专有软件） | https://www.wps.cn/ | 运行时 | JSA 宏执行、PDF 导出渲染 | `src/monitor_tool/wps/*`、`core/com_support.py` | 商业许可 | README.md:19,42 |
| WebView2 运行时（闭源） | https://learn.microsoft.com/microsoft-edge/webview2/ | 运行时 | 桌面壳渲染 | `web/desktop_shell.py` | 微软许可 | README.md:73 |
| 彩云天气 / 和风天气 / 心知天气（商业 API） | https://www.caiyunapp.com/ | 运行时 | 付费天气源（优先级链前三位） | `core/constants.py:167-193` | 商业条款 | 同上 |

详细到模块/版本的四列台账（含更多地址与核验记录）见 `records/archive-2026-12-03-doc-restructure/开源项目引用记录.md` §二–§五；本表是日常唯一清单，原文只作溯源。

## 3. 仅参考设计 / 接口（无代码引入）

- Inno Setup 脚本结构、OSV 数据格式：按公开文档使用，不复制其实现。
- 天气 API 的供应商协议按各家公开文档对接。

## 4. ⚠ 待确认

| 项 | 现状 | 核实方法 |
|---|---|---|
| gitleaks / osv-scanner 版本 | `tools/bin` 在本工作树为空，台账记 8.30.1 / 2.7.1，无法本机复核 | 查 `tools/bin` 文件属性或重新下载记录 |
| WPS / WebView2 仓库地址 | 闭源软件，无公开仓库，表中给官网/文档站 | 无需补仓库；许可证以安装包 EULA 为准 |
| 前端实锁版本 | `package-lock.json` 实锁（如 PostCSS 8.5.33、Autoprefixer 10.6.1）与 package.json 区间不同 | 以 lock 文件与台账 §四 为准 |

## 5. 维护规则

- 引用范围：`requirements*.txt`、`web/frontend/package.json`、运行时外部程序与公开服务。
- 地址必须可点击；无法确认写 `⚠ 待确认` 并给核实方法，不得编造。
- 依赖变更与 `requirements*.txt`/lock 更新同批；本表与 [INDEX](INDEX.md) 同批登记。