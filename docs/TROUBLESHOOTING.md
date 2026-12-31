# 故障排查（Runbook）

> **权威范围**：症状 → 定位 → 处置 → 预防；用户视角速查；Web 服务 / 更新 / 门禁的排障；陷阱清单中**稳定、可复用**的排障判据。
> **不是权威**：完整陷阱台账（A1~A34 与 B 类全文）在 `records/archive-2026-12-03-doc-restructure/工程陷阱清单.md`（内部记录，未随公开仓发布）；自动更新全量契约见 [OPERATIONS.md](OPERATIONS.md) §9。
> **合并说明**：2026-12-03 由《故障排查 Runbook》《用户手册 §十》《自动更新手册 §九》《工程陷阱清单（稳定条目）》合并；原文归档不删。条目内 `<!-- CODE: … -->` 是代码锚点（供 `tools/_verify_runbook_anchors.py` 校验，改代码致锚点失效会判红）。

## 1. 先取证据（任何报障都先做这四步）

| # | 取证项 | 怎么拿 |
|---|---|---|
| 1 | **exe 版本** | 右键 exe → 属性 → 详细信息 → 文件版本（`年.月.日.HHMM`，前三段 = 发布版本） |
| 2 | **崩溃日志** | `<exe 或脚本所在目录>/监测数据自动添加工具_崩溃日志.txt`（唯一要求用户回传的文件，已脱敏） |
| 3 | **运行日志** | `<程序目录>/logs/`（8MB×3 轮转，已脱敏）；路径可被 `WB_RUN_LOG` 改写（不可写时自动降级回默认路径并留提示） |
| 4 | **WPS 版本** | WPS → 关于；或工具启动期预检输出 |

> W2-5 崩溃回路：致命信号退出会写 `logs/crash-<pid>.log`（含真栈），下次启动挂横幅「上次运行可能异常退出」，可一键导出**诊断包**（zip，已脱敏；只含本机日志尾部与环境清单，不上传）。正常启动也会写 `# 备注` 占位转储，**占位不算崩溃**（按内容判别真栈）。

## 2. 用户视角速查（装 / 跑 / 出错）

**先认清东西落在哪**（两种安装方式不同）：

| 你要找的东西 | 绿色版（exe 旁） | 安装版（Program Files 不可写 ⇒ 自动回退） |
|---|---|---|
| 表的备份（`*.自动备份_*` / `*.预运行_*`） | `backups\` | `%LOCALAPPDATA%\监测数据自动添加工具\backups\` |
| 运行日志 / 配置 | `logs\` 与 `config\` | `%LOCALAPPDATA%\监测数据自动添加工具\` 下同名目录 |
| 界面层任务记录、上传件、生成的报表与 PDF | `%LOCALAPPDATA%\MonitorReportShell\` | 同左 |

> 救数据时**两个地方都要看**：`监测数据自动添加工具\backups\` 里是**你的表**，`MonitorReportShell\` 里是**界面的账本**。

| 症状 | 先做这个 | 还不行 |
|---|---|---|
| 双击 exe 半天没窗口 | 现交付形态为 onedir（exe 旁边有 `_internal/` 文件夹），正常启动约 1 秒；超过约 15 秒仍无窗口就不正常 | 看是否被系统拦下（下一条）；仍无界面 ⇒ 导出诊断包发出去 |
| 「Windows 已保护你的电脑 / 未知发布者」 | 点「更多信息」→「仍要运行」。这是**内部签名的正常边界**：签名有效、文件没坏，只是本机没装本仓根证书 | 要彻底不弹提示由**管理员**装一次根证书（不是最终用户操作） |
| 属性页「数字签名」显示「证书链无法建立到受信任根」 | **不影响使用**，同上 | 让发你包的人装一次根证书 |
| 杀毒/Defender 报可疑或删文件 | 重新拿包并核对**数字签名**在不在 | 内部 CA 不在微软信任列表 ⇒ 需要发你包的人提供「一键添加Defender排除.bat」；不必自己找 |
| 打开后是传统界面 | 正常：本机没有 WebView2 也没有 Edge 运行时，自动降到第 4 层兜底界面，功能完全一致 | 想要 Web 界面就装 WebView2 运行时后重开 |
| 报「日报表 / PDF 路径不在允许的目录内」 | 设置页「允许的目录」卡逐行填目标目录并保存 | 确认目录存在且有写权限；仍报错 ⇒ 诊断包 |
| WPS 弹窗、宏跑到一半失败、或没反应 | **完全退出 WPS**（含托盘），只留要用的两个文件后重跑 | 用配置卡「修补宏」幂等重打（会先自动备份） |
| 跑完汇总表没多出新一期 | 先看「任务」页执行结论有没有红字；再确认宏还在（上一条） | 只想补这一期用「重跑某一期」，别整轮重跑 |
| 「天气」栏是空的 | **故意**：取不到就留空，工具不会拿上一期旧值冒充本期（摘要会明说） | 想彻底不联网出表：点「全部关闭天气 API」 |
| 「追加几期 / 日期清单」找不到在哪改 | 在「数据导入」页的配置卡中修改（不在设置页）；没有批次时默认展开，有批次时点「展开」 | — |
| 程序崩过或被强杀之后起不来 | 启动横幅会说明；先「导出诊断包」留现场，再正常启停一次（本版起残留半成品锁会被真正清掉） | 仍起不来 ⇒ 诊断包发给发你包的人 |
| 这次运行把表改坏了 | 「↺ 撤销本次运行」回到运行开始前；更早版本用「历史备份（N）」时间轴挑 | 恢复前会自动再备份当前版本 ⇒ 还能撤销这次撤销 |

> ⚠ 每次开工前确认三件事：① 同一份文件不要在 WPS 里打开两次；② 跑之前把别的 WPS 文档关掉；③ 日报表外链必须指向**你要用的那份**汇总表（移动/重命名后尤其要核对，否则日报表与 PDF 封面停在旧值）。

## 3. 启动与连接

### 3.1 exe 双击无反应 / 闪退

| 项 | 内容 |
|---|---|
| 可能原因 | ① 缺 VC 运行库/DLL；② 杀软拦截；③ 顶层异常（看崩溃日志） |
| 定位 | 查崩溃日志是否存在；`py -3 tools/_smoke_exe.py 30` 起 exe 观察；`tools/_smoke_src.py 15` 用源码跑同一流程对拍 |
| 处置 | 有崩溃日志 → 按日志定位；源码能起而 exe 不能 → 问题在**打包**（§5.1）；两者都不能 → 代码或环境 |
| 预防 | 发版流水线第 ④ 步（启动冒烟）必须跑 |

### 3.1a 正常关闭后出现 `crash-*.log`（`0x80010108`）/ 下次启动弹「上次运行可能异常退出」

| 项 | 内容 |
|---|---|
| 症状 | 关闭 exe 窗口后 `logs/crash-<pid>.log` 里出现 `Windows fatal exception: code 0x80010108`，栈尾线程为 `pythonnet.unload → clr_loader.types.ClrFunction.__call__`；下次启动因扫到真栈而挂崩溃提示横幅 |
| 根因（2026-12-29 取证） | WebView2 渲染层依赖 pythonnet/.NET；解释器退出时 pythonnet 的 `atexit unload` 在释放顺序中触发 `RPC_E_DISCONNECTED (0x80010108)`，faulthandler 把这次退出期异常写成转储。**不是业务代码崩溃**：任务结果、汇总表写入与 `window.json` 偏好已在关窗前落盘 |
| 修复（2026-12-30） | `web/desktop_shell.py` 登记正常退出标记：所有渲染层正常返回后，由**最后运行的 atexit 钩子**把退出期 CLR 断开噪音截回仅首行启动备注（占位不算崩溃）；真实运行期崩溃不设标记，转储与捕获能力原样保留。`faulthandler.disable()`/重定向 sink 对 Windows VEH 无效，已实测排除；源码模式关闭窗口验证转储仅剩 36 字节首行、退出码 0 |
| 处置 | 历史旧版本若仍出现该签名：先确认 `logs/监测数据自动添加工具_运行日志.txt` 与任务页结论正常、备份/产物完整；可忽略该转储；清理旧转储由 `enable_crash_dump` 自动只留最近 20 份。真崩溃仍以是否影响启动/数据为准 |

### 3.2 找不到 WPS / COM 初始化失败

| 项 | 内容 |
|---|---|
| 可能原因 | WPS 未安装、宏组件未装、ProgID 注册异常、WPS 正在弹升级窗口 |
| 定位 | 工具启动期有 WPS 预检；源码可跑 `core/run_core.py` 的 `_probe_wps_exe_candidates` |
| 处置 | 确认 WPS 表格可手工打开；重装/修复 WPS；确认未被精简版阉割宏组件 |
| 预防 | 只依赖 WPS（JSA 宏专有），Excel / LibreOffice 不可行（见 ARCHITECTURE §5） |

### 3.3 COM 初始化报 `gen_py ... has no attribute 'CLSIDToClassMap'`

| 项 | 内容 |
|---|---|
| 症状 | `AttributeError: module 'win32com.gen_py.<GUID>' has no attribute 'CLSIDToClassMap'`；发生在 `Dispatch/DispatchEx` 阶段，早于任何业务逻辑 |
| 根因 | pywin32 默认走早期绑定并缓存静态包装；本机生成物残缺即炸（WPS 类型库与当前 pywin32 包装不兼容） |
| 注意 | **删缓存无用**；报错完全不提 WPS，极易误诊 |
| 处置 | 已内置修复：`com_support.ensure_late_binding()` 把 `gencache.GetClassForCLSID` 换成返回 `dynamic.Dispatch` 的桩，全程晚期绑定；幂等、失败静默 |
| 验证 | 依赖 COM 的套件集体报上述错误 ⇒ 说明补丁被移除 |

> 实现细节（勿改）：必须返回 `dynamic.Dispatch(dispatch)`，不能裸返回 `CDispatch`（`CDispatch.__init__` 的 `olerepr` 是必填位置参数）。

### 3.4 运行卡住不动（进度条不走）

| 项 | 内容 |
|---|---|
| 可能原因 | WPS 弹了未被消纳的对话框（更新提示/宏警告/另存为确认），`app.Run` 被阻塞 |
| 定位 | 看 WPS 窗口是否有模态框；看门狗有硬 deadline（4 小时） |
| 处置 | 手工点掉弹窗；某类弹窗反复出现 ⇒ 补标题关键词到 `wps/wps_window.py` 白名单 |
| 预防 | 新增弹窗特征走 `wps/wps_registry.py` 的 profile（ADR-4），不要硬编码 |

## 4. 数据写入

### 4.1 写盘失败：提示文件被占用

| 项 | 内容 |
|---|---|
| 可能原因 | 汇总表正被 Excel/WPS/网盘同步客户端打开 |
| 定位 | 提示里给出占用线索；`file_is_locked` 前置拦截生效 |
| 处置 | 关闭占用程序（含网盘同步）后重试 |
| 预防 | 写盘前拦截是设计行为，**不要绕过它强行写** |

### 4.2 宏丢失 / 点运行宏没反应

| 项 | 内容 |
|---|---|
| 可能原因 | 汇总表曾被 **Excel 另存**（JSA 宏被丢弃） |
| 定位 | 日志提示「宏缺失/异常」 |
| 处置 | 点「修补宏…」一键重注入（幂等，SSOT 在 `core/template_patch.py`） |
| 预防 | 绝不用 Excel 打开/另存汇总表 |

### 4.3 随机数据没写进去 / 写入值不对

| 项 | 内容 |
|---|---|
| 可能原因 | ① 面板值与文件值相同 → 跳过写入（`newf == f`）；② COM 拒收带 `_xlfn.`/`_xlpm.` 前缀的公式；③ 合并单元格被 WPS 丢弃 |
| 定位 | 「显示高级选项」核对参数；看运行日志的写计划与回读对账结论 |
| 处置 | 前缀问题已由 `com_random_write` 剥离；合并格已由宏 V3 解析 `MergeArea` 左上格。仍异常 ⇒ `MONITOR_RANDOM_BACKEND=openpyxl` 回退后端对拍 |
| 预防 | 产物等价性由 `tests/verify_random_inject_equivalence.py`（E2E 组）守护 |

### 4.4 数据写坏了怎么回滚

| 项 | 内容 |
|---|---|
| 机制 | 两类受管备份：`.自动备份_<时间戳>`（每次写盘前，30 份/2GB/至少 5 份）、`.预运行_<时间戳>`（每次运行前，最近 5 份） |
| 处置 | ①「↺ 撤销本次运行」回退一步；②「历史备份…」时间轴任选一份恢复（可回到中间版本） |
| 注意 | 时间轴按**文件名时间戳**排序（不是 mtime），两类混排靠「类型」列区分 |
| 演练 | `py -3 tools/_uat_backup_restore_drill.py`（UAT 手跑项） |

## 5. 打包与分发

### 5.1 打包后运行报 `ModuleNotFoundError`

| 项 | 内容 |
|---|---|
| 可能原因 | 函数内懒加载的模块（openpyxl/uiautomation/各子模块）未被 PyInstaller 静态分析捕获 |
| 定位 | `PYTHONPATH= py -3 tests/verify_exe_pyz.py`（项数以实跑输出为准） |
| 处置 | 缺失模块加进 `packaging/*.spec` 的 `hiddenimports`——子模块与父包都要显式声明 |
| 预防 | 改 `.spec` 后跑 `py -3 tools/_verify_spec_paths.py`（秒级、无需 exe） |

> **禁止**用 grep 搜 exe 原始二进制判断模块在不在——字节码压在 zlib 压缩的 PYZ 里，明文必然搜不到。

### 5.2 界面发虚 / 文字模糊（高 DPI）

| 项 | 内容 |
|---|---|
| 原因 | exe 缺 PerMonitorV2 DPI 感知清单 |
| 定位 | `py -3 tools/_verify_manifest.py`，应 4 项 `[FOUND]`：dpiAware / dpiAwareness / PerMonitorV2 / gdiScaling |
| 处置 | 清单由 `.spec` 内嵌（`_APP_MANIFEST`），重打包 |
| 预防 | 发版流水线第 ⑤ 步必跑 |

### 5.3 PDF 导出失败 / 导出到错误位置

| 项 | 内容 |
|---|---|
| 机制 | 默认 `com`（比 `dialog` 快约 15×）；PDF 目标必须 `.pdf` 且校验魔数，拒绝覆盖非 PDF 文件 |
| 定位 | 看日志里的目标路径与拒绝原因 |
| 处置 | 修正输出路径；确需 UI 交互导出再切 `dialog`（依赖 UIA native DLL） |
| 预防 | 目标守卫由 `tests/test_pdf_target_guard.py` 守护 |

## 6. Web 服务与并发

> 桌面壳与源码直跑走同一套后端，症状与处置一致；桌面壳额外有单实例互斥体。

### 6.1 服务起不来：端口被占用

| 项 | 内容 |
|---|---|
| 症状 | `OSError: [WinError 10048]`；或桌面壳起来但页面打不开 |
| 定位 | `netstat -ano \| findstr :8770` 取 PID |
| 处置 | 换端口 `run.py --port 8781`；或结束残留进程。**不要**对桌面壳/服务 `taskkill /F`（会留挂起 WPS 与孤儿工作簿，见 6.4） |
| 预防 | 退出走正常路径（关窗口/Ctrl-C），让进程自己清理 COM 与锁 |

<!-- CODE: web/backend/run.py :: add_argument("--port" -->
<!-- CODE: web/backend/run.py :: def _serve( -->

### 6.2 启动被拒：「数据目录已被另一个实例占用」

| 项 | 内容 |
|---|---|
| 症状 | 打印 `数据目录已被另一个实例占用（PID xxxxx）…`，进程退出 |
| 根因 | 数据目录下有活锁 `.instance.lock` 且 PID 存活；两个服务各持内存快照，谁写盘谁用自己的旧快照整盘覆盖 ⇒ 另一方新增记录静默消失 |
| 定位 | 看 `.instance.lock`（内容即持锁 PID）；确认 PID 是否真在跑本服务 |
| 处置 | ① 真有两个实例 ⇒ 关多余那个；② 死进程留下的陈旧锁 ⇒ 下次启动原子接管（无需手工删）；③ 要并行 ⇒ `MONITOR_WEB_DATA` 指向不同目录 |
| 版本差异 | v2026.10.26.1318 起「占位后写 PID 失败」的半成品锁会被「先关句柄再删」真正清掉 |
| 预防 | 不要手工 `rm .instance.lock`；空/刚创建的文件判为「正在占位」而 fail-closed（防双持锁设计） |

<!-- CODE: web/backend/app/instancelock.py :: def acquire( -->
<!-- CODE: web/backend/app/instancelock.py :: def _occupied_msg( -->
<!-- CODE: web/backend/app/instancelock.py :: MONITOR_WEB_DATA -->

### 6.3 提交任务被拒：409「已有任务在执行」

| 项 | 内容 |
|---|---|
| 症状 | `POST /api/tasks` 409；真实模式「同一时间只能运行一个」，演练模式「同时最多运行 N 个」 |
| 根因 | 并发闸门：真实 WPS 模式只允许 1 个任务（同一实例不能被两个任务同时驱动） |
| 定位 | `GET /api/tasks` 看不处于终态的任务；提示已带「最早的是「任务名」」 |
| 处置 | 等当前任务完成，或 `POST /api/tasks/<id>/cancel` |
| 预防 | 该上限是**设计约束**（不是配置项），不要为并发调大真实模式上限 |

<!-- CODE: web/backend/app/services/tasks.py :: busy_message -->
<!-- CODE: web/backend/app/engine_modes.py :: def busy_message( -->
<!-- CODE: web/backend/app/engine_modes.py :: def max_concurrent( -->

### 6.4 打不开汇总表：提示「残留的 WPS 进程」

| 项 | 内容 |
|---|---|
| 症状 | 报「当前连到的是一个残留的 WPS 进程（无窗口的自动化实例）……」 |
| 根因 | 上次运行被异常中断/强杀留下无窗口自动化实例；其 `Workbooks` 集合已损坏，开簿即失败 |
| 定位 | 任务管理器找**没有主窗口**的 `wps.exe`/`et.exe`；日志有「Workbooks 集合不可用」类异常 |
| 处置 | 结束**那个无窗口的**进程后重试（有可见窗口的正常 WPS 勿动） |
| 预防 | 别对运行中的程序 `taskkill /F`；归因需三者同时成立（文件未被独占锁住 + Workbooks 集合不可用 + 无可见主窗口） |

<!-- CODE: src/monitor_tool/core/run_session_diag.py :: def _diagnose_open_failure( -->

### 6.5 打不开汇总表：报「WPS 自动化调用被中断」（`-2147352567`）

| 项 | 内容 |
|---|---|
| 症状 | 报错并自动附带现场信息（窗口句柄/已开簿数/集合是否损坏/文件是否被独占/存在与大小） |
| 根因 | **尚未定位**——自 2026-10-23 起多次登记、至今未复现；只在偶发时出现 |
| 定位 | 不用复现：报错已带现场 ⇒ 把整段报错反馈回来即可 |
| 处置 | 先关掉所有 WPS 窗口、结束**无窗口**的残留后重试；仍失败把整段报错反馈 |
| 预防 | 正常退出回收 COM；跑真机 E2E 时等上一套件完全退出（历史两次都出现在 E2E 批次内） |

<!-- CODE: src/monitor_tool/core/run_session_diag.py :: def _collect_open_failure_evidence( -->

### 6.6 任务进度条不动 / 事件流断流

| 项 | 内容 |
|---|---|
| 症状 | 任务在跑（状态在变）但界面事件不刷新；或刷新后事件重放错乱 |
| 根因 | SSE 流被中间层缓冲；或 `since` 游标传错 |
| 定位 | `curl -N "http://127.0.0.1:8770/api/tasks/<id>/events?since=0"` 看是否逐条出；看 `Content-Type: text/event-stream` |
| 处置 | ① `--server waitress` 必须 `send_bytes=1`（否则攒包再发）；② 断线重连原样回传最后收到的 `seq` 作 `since`（不要传 0）；③ `since` 非整数返回 400（显式校验） |
| 预防 | 前端不要用原生 `EventSource`（自动重连与"任务已结束"冲突），统一走 `lib/api.ts::streamTaskEvents` |

<!-- CODE: web/backend/app/api/tasks.py :: def task_events( -->
<!-- CODE: web/backend/app/api/tasks.py :: text/event-stream -->

### 6.7 界面提示「服务内部错误（ref=xxxxxxxx）」

| 项 | 内容 |
|---|---|
| 含义 | 后端未捕获异常的关联号；界面只给 `ref`（不泄漏堆栈），完整堆栈在服务端日志 |
| 定位 | 服务端日志搜 `API 未捕获异常 ref=<那串>` |
| 处置 | 按堆栈定位；`ref` 由 `id(exc)` 派生（不是 UUID），只保证同进程可关联 |
| 预防 | 已知会失败且可自救的情形应显式 4xx（如源文件非 zip → 400），不要漏到 500 |

<!-- CODE: web/backend/app/api/__init__.py :: API 未捕获异常 ref= -->

### 6.8 数据"丢了"：主库损坏与恢复

| 项 | 内容 |
|---|---|
| 症状 | 启动后数据为空；数据目录出现 `monitor.corrupt-<时间戳>.json` |
| 根因 | 主库 JSON 损坏 → 系统把损坏现场改名 `.corrupt-*` 隔离，并在主库位置落合法空库继续运行（现场保留且位置告知用户，不是静默丢数据） |
| 定位 | `GET /api/maintenance/store-health` 看健康度与隔离记录；`GET /api/maintenance/records` 看当前库 |
| 处置 | ① 手工检查 `.corrupt-*`；② `POST /api/maintenance/store/restore` 从可达备份恢复；③ 平时靠滚动快照兜底 |
| 预防 | 不要手工编辑主库 JSON；恢复类操作只在服务空闲时做 |

<!-- CODE: web/backend/app/store_backup.py :: def _quarantine_corrupt( -->
<!-- CODE: web/backend/app/api/maintenance.py :: /maintenance/store/restore -->
<!-- CODE: web/backend/app/api/maintenance.py :: def maintenance_store_health( -->

### 6.9 任务被拒：「真实 WPS 模式必须选择模板汇总表」

| 项 | 内容 |
|---|---|
| 根因 | 真实 COM 模式需要模板确定写哪张表；模板缺失/未选时前置拒绝（避免驱动 WPS 后才失败） |
| 定位 | `GET /api/templates` 看清单是否为空（模板目录见启动横幅）；确认请求体带 `templateId` |
| 处置 | 界面选模板，或把模板放进配置目录后刷新 |
| 预防 | 沙箱模拟模式不要求模板，故该错误只在真实模式出现 |

<!-- CODE: web/backend/app/services/tasks.py :: 真实 WPS 模式必须选择模板汇总表 -->

### 6.10 宏补丁缺失：表头写成日期对象 / 时区错位

| 项 | 内容 |
|---|---|
| 症状 | 追加日期列显示成数字序列号或时区偏移；或写回校验报"宏修补件缺失" |
| 根因 | 模板宏缺 `[TZFIX-BATCH-V1]`（表头必须写序列号，写 JS 日期会被 WPS 时区处理错）或依赖函数 `_mfDateToSerial` |
| 定位 | 搜宏是否含 `[TZFIX-BATCH-V1]` 与 `_mfDateToSerial`；`core/common.py` 健康清单点名「缺少时区修复」 |
| 处置 | 用工具重新注入/修复宏（zip 原地替换，不销毁部件）；不要手工改宏代码块顺序 |
| 预防 | 同族标记 `[TZFIX-BATCH-V1]` / `[PREV-VALUE-V1]` / `[BLOCK-HDR-V1]` / `[FIX-RATE-V2]` 缺失都会被点名 |

<!-- CODE: src/monitor_tool/core/common.py :: [TZFIX-BATCH-V1] -->
<!-- CODE: src/monitor_tool/core/template_steps.py :: _mfDateToSerial -->

### 6.11 界面白屏、控制台报 CSP 拦截自家脚本

| 项 | 内容 |
|---|---|
| 症状 | 白屏；控制台 `Refused to execute inline script … Content Security Policy` |
| 根因 | CSP `script-src` hash 与页面内联脚本不一致。2026-10-16 起 hash 由服务启动时从 `static/index.html` 实时算出；仍出现多半是**产物与源码不同步**（改了 `web/frontend/index.html` 却忘了 `npm run build`） |
| 定位 | 比对响应头 `sha256-…` 与 `static/index.html` 内联脚本重算值；契约用例 `test_csp_hash_matches_built_fouc_script` 会抓 |
| 处置 | 重新 `npm run build` 并重启服务（产物不入库，出包前必须本机构建） |
| 预防 | 改首屏内联脚本必须重建产物——与"改 src/web 必须重建 exe"同一条红线 |

<!-- CODE: web/backend/app/__init__.py :: def _build_csp( -->

### 6.12 批次删掉了、上传件却还在盘上（`uploads/` 只增不减）

| 项 | 内容 |
|---|---|
| 症状 | 撤销窗口过后批次列表已无该记录，但 `uploads/` 下同名文件仍在 |
| 根因 | 真实删除在 `UndoQueue` 的 Timer 线程里：先摘记录后删文件；文件被占用/权限不足时 `unlink` 抛错（§151 前静默，现落运行日志） |
| 定位 | 日志搜 `批量删除：记录已摘，但`（点名删不掉的文件与错误类型）；`GET /api/datasets` 确认记录已消失 |
| 处置 | 首选设置页「无人引用的上传件」卡（只读扫描 → 确认后清理；删不掉逐个回显原因）；无界面时关闭占用程序后手工删 |
| 预防 | `uploads` prune 只认批次记录里有 `storedPath` 的条目 ⇒ 记录一摘文件落在 prune 视野外，故另立按目录判定的 orphan 域；**仍不做自动补删**（TODO C-9） |

<!-- CODE: web/backend/app/api/datasets_batch.py :: 批量删除：记录已摘，但 -->
<!-- CODE: web/backend/app/api/datasets_batch.py :: def _report_purge_file_errors( -->
<!-- CODE: web/backend/app/api/uploads_orphans.py :: def scan_upload_orphans( -->
<!-- CODE: web/frontend/src/components/UploadsOrphansCard.tsx :: 无人引用的上传件 -->

## 7. 自动更新链路

| 症状 | 可能原因 | 处置 |
|---|---|---|
| 设置页显示「未配置更新源」 | `MONITOR_UPDATE_MANIFEST_URL` 未设/为空（当前发布形态本就没有公共源 ⇒ 显示「未启用」是设计内） | 设好环境变量并**重启**外壳 |
| 能检查、不能下载 | 未设或格式错的 `MONITOR_UPDATE_SIGNER_THUMBPRINT` | 按证书 SHA-1 指纹填写（40 位十六进制） |
| 检查 502「拉取版本清单失败」 | 主机不可达/TLS 失败/非 JSON/超 256 KB | 本机浏览器打清单地址；查 `netguard` 白名单 |
| 502「安装包主机不在允许列表」 | `installer.url` 的 host 未登记 | 在 `MONITOR_UPDATE_HOSTS` 增加该 CDN 主机 |
| 下载 422「SHA256 不符」 | 包被替换/清单哈希旧/上传损坏 | 重算并更新清单；不要绕过校验 |
| 下载 422「签名校验不通过：不受信任」 | 客户机未装根证书，或包不是本 CA 签的 | 装根证书（OPERATIONS §10）；核对指纹 |
| 下载 422「签名指纹不符」 | 包由别的证书签的 | 用发版签名器重签 |
| 确认时 422「暂存安装包签名人与下载时记录的不一致」 | 暂存文件被替换 | 取消暂存并重新下载 |
| 退出后没安装 | 未确认/复核失败/安装器启动失败 | 看磁盘日志 `[更新] …` 与设置页 `lastError` |
| 安装器弹窗要求交互 | 传参被改坏 | argv 固定 `/SILENT /NORESTART /SUPPRESSMSGBOXES /FORCECLOSEAPPLICATIONS`，不要手工换参数 |
| 下载 502 且原因含 `UnicodeEncodeError: 'ascii' codec…` | 安装包 URL 有中文而客户端早于 §175（无 IRI→URI 转义） | 给那一代客户端改纯 ASCII（或预先转义）地址 |
| 升级成功但界面还挂着「已下载」 | 被强杀留下的旧暂存标记 | 新版本首次启动会自愈清除（日志 `[更新] 暂存的更新 X 不新于当前 X ⇒ 已清除过期标记`），不是文件丢失 |

## 8. 测试门禁异常（维护者）

### 8.1 门禁显示 `REFUSE`（退出码 2）

| 项 | 内容 |
|---|---|
| 含义 | 守卫拒绝，不是测试失败 |
| 两类原因 | ① 孤儿套件（`tests/`/`tools/` 有文件未被任何清单收录）；② 变异残留（源码留着 `MUTATION-TEST`） |
| 处置 | ① 加进 `SUITES` 或 `_TOOLS_DECLARED` / 文件内 `NOT_IN_SUITES`；② 还原变异标记 |

### 8.2 怀疑「假绿」或「假红」

| 现象 | 排查 |
|---|---|
| 全绿但功能明显坏了 | 检查套件是否漏收（孤儿闸门覆盖到没）；检查是否漏写 `sys.exit`（双通道判红即为此设） |
| 大面积同时红 | 多半是依赖缺失（tkinter/pywin32）或环境未清 `PYTHONPATH`，与改动无关 |
| 只有 GUI 相关套件红 | 确认用 `py -3`（含 tkinter），不是裸 `python` |
| 改了版本号后 `test_token_single_source` 红 | 版本断言是同源断言：改版本请改 `version.py` |

### 8.3 真机 E2E 批次超时 / 卡在某个套件毫无进展

| 现象 | 根因 | 处置 |
|---|---|---|
| 某真机套件卡住不动，日志停在宏阶段几分钟前 | **COM 调用会永久阻塞**（不是慢） | ① 先查 WPS 残留（`py -3 tools/_verify_wps_idle.py`），别先怀疑代码；② 每段 COM 走 `_guarded` 子线程护栏 |
| 「同名文件冲突」/ WPS 弹「已打开，是否重新打开」 | 生产侧故意不关汇总表 ⇒ 实例跨用例存活 ⇒ 同名冲突 | 每个真机用例后完全关闭 WPS（`quiesce_wps`）；只结束无可见窗口的僵尸 |
| 批次跑到一半 WPS 弹窗挡住 | 模态弹窗 ⇒ 所有 COM 挂死 | 手工关弹窗；批量前先确认空闲 |

### 8.4 内容级判据判红：PDF 封面日期不前进 / 变成 `#REF!`

| 现象 | 含义 | 处置 |
|---|---|---|
| `[link:…] 链接已对齐 0 条（仍有 1 条未对齐）` | **夹具**没把日报表外链指到本次汇总表副本 ⇒ 封面停旧值 | 夹具问题，不是产品缺陷；修法见 TESTING §4（主动重定向 rels） |
| `链接已对齐 1 条` 但封面 `#REF!` | 被链接的汇总表没有日报表公式引用的表（兜底模板缺「垂直位移/水平位移/天气查询」） | 判据前提不成立（夹具不兼容）⇒ 换链接兼容的夹具 |
| 套件红但没有 `[link:…]` 线索 | 别的根因 | 先看它自己的 `FAIL` 行（runner 只回传最后 6 行 ⇒ 单跑该套件看全文） |

### 8.5 真机 E2E 证据文件是 SKIPPED

| 项 | 内容 |
|---|---|
| 含义 | verdict=SKIPPED ⇒ 本轮没有真机证据，**绝不可读成"通过"** |
| 处置 ① | 跑完整批次取 rc=0（空机器，期间不跑主套件/构建/其它真机套件） |
| 处置 ② | 拿到 rc=0 后写证据：`tools/_write_e2e_evidence.py --rc 0 --args="--with-e2e --with-pack" --event manual-local` |
| ⚠ 两个角色 | 带参 = 记录本轮；无参 = 核查现状（不写盘）。别用无参去"补"证据 |
| 门禁为何红 | 无参运行作为交付守卫 ⇒ 已有 EXECUTED 绿且不改文件；没有才按"跳过"要求登记四要素凭据 |
| 夜间 schedule 仍红 | PACK-only 那夜红在最后证据检查 ⇒ 设计如此（确实没有真机凭据）；出路：跑一次真机，或登记 `E2E_SKIP_DECLARED` 四要素（when 到期自动转红） |
| 清 WPS 纪律 | 按 PID 定向（`quiesce_test_copies`），**禁止 `taskkill /im`**；复验要过两问（idle 且 ProgID 可解析） |

### 8.6 CI job 长时间 pending / 发版门禁没有读数

| 项 | 内容 |
|---|---|
| 先分清 | ① runner 掉了 ⇒ job 永远 pending 且没人会响；② runner 活着但那一格没跑 ⇒ `release-gate` 的 `if` 是 `workflow_dispatch ‖ schedule`，普通 push 结构性跑不到签名/真机格 ⇒ **push 的绿 ≠ 签名验过** |
| 一条命令定性 | `py -3 tools/runner_guard.py` ⇒ `ALIVE` / `DEAD`（该拉起，rc=1）/ `STUCK`（守护已停手，需人看）/ `probe-error`（不可判定，不猜） |
| 现场读数 | `py -3 tools/runner_guard.py --status`；任务在不在：`powershell -NoProfile -ExecutionPolicy Bypass -File tools/install_runner_guard.ps1 -Check` |
| 处置 | 正常情况下不用人动手（每 5 分钟自动重拉）；`STUCK` 先读 `daemon.err.log` 找根因，修好再 `--ack` |
| 🔴 不许做 | **不要 `taskkill /im gitea-runner.exe`**（两套注册共用映像名，会带走正在跑活的实例）；要停就 `install_runner_guard.ps1 -Uninstall` |

### 8.7 真机套件判红了，现场还在不在

| 项 | 内容 |
|---|---|
| 一条命令定性 | 看批次日志末尾 `[CLEAN] 真机夹具临时目录：… 保留现场 M 个` ⇒ M>0 = 本轮造的目录都在，路径列在下面 |
| 现场在哪 | 当前身份临时目录（`%TEMP%`）下 `_e2e_` 前缀目录 |
| 处置 | 取证完不用手工清：下一次**全绿**的真机批次收尾会清掉（窗口 = 一轮）；急着清用 `cleanup_temp_workdirs()` |
| 边界 | 只有真机套件 FAIL 触发保留；删除射程不超出「临时目录 + 本仓前缀 + 是目录」；被 WPS 占着删不掉的如实计入 failed |

## 9. 陷阱清单：排障向稳定条目

| 现象 | 根因（机制层） | 判据 / 处置 | 出处 |
|---|---|---|---|
| 手改 `release/README.md` 头行后发版历史表出现「自我取代」 | `release.py` 把头行当"旧版本"读，出包时插历史表 | 头行/历史表三段一律不手改；指针升齐在 `release.py` 之后做 | A34 |
| 中文安装包 URL 下载 502（`UnicodeEncodeError: 'ascii'`） | 出口层未做 IRI→URI 转义；契约测试结构不可见 | 给旧客户端纯 ASCII 地址；改出口层须真起 127.0.0.1 用例证明 | A26 |
| 往 xlsm 写日期后被 WPS 存成「前一天 16:00」 | 写 `datetime` 被按 UTC 处理 | 一律写整数序列号（`core/column_insert.date_serial`），写完重算并读回核对 | A29 |
| 界面点「保存」成功但开关弹回旧状态 | PATCH 后未定向重拉；卡片显示值来自 props | PATCH 成功后调 `onChanged(['settings'])`；跑 `_fe_flow_e2e.py` J3 | A33 |
| 守卫报「0 命中」但实际没扫 | 引擎读文件未钉编码 ⇒ 含中文 UTF-8 文件被整文件静默丢弃 | 子进程钉 `PYTHONUTF8=1`；「0 命中」不等于没命中，先自证匹配器 | B-n22 |
| 判据「读到了输出」但没读到被量的东西 ⇒ 恒真 | 把命令输出存在当成事实 | 判据必须指向被测量的对象本身；加判别力注入 | B-n27 |
| 等待预算比持锁时长还长 ⇒ 判据自造假红 | 装置侧与测试侧两个数配错 | 断言「B 存活时长 > A 等待预算」并写成会红的用例 | B-n33 |
| 临时改一格后"用后还原"仍出事 | 还原前该格已被别的读取者消费 | 临时改动必须显式登记与回收，先查读取者 | A30 |
| 清场把本轮自己的实验现场删了 | 按前缀扫临时目录的收尾 | 实验目录唯一命名 + 保留窗口 | A28 |
| 逐字节 sha256 在两台机器不同 | `.gitattributes * text=auto` + 系统 autocrlf ⇒ 检出 CRLF/LF 不同 | 基线按入库字节钉，换机重跑生成 | A13 |
| 文档/脚本出现混合行尾 | 替换脚本一处手打 `\n` | 脚本只允许一个 NL 源；用 `newline=""` 读校验 | A12 |
| Python 报「括号不匹配」但括号是对的 | 中文文案里写了 ASCII 双引号破坏字符串 | 中文文案一律用「」 | A14 |
| `pytest --basetemp` 在仓根造出临时目录 | `os.path.join("C:","x")` = 盘符相对路径 | `--basetemp` 必须是**绝对路径**且父目录存在 | A11 |

> B 类通则（判断型，原文见归档）：① 「以为有问题」先做正例对照；② 排障别先把关键证据过滤掉；③ 含引号/反引号/`$`/`\n` 的文本传给解释器前先降险；④ 判据自身可能有盲区，先证明匹配器；⑤ 自检要有「不改也应绿」的负向对照；⑥ 测试别依赖墙钟；⑦ 解释器/环境口径先统一；⑧ 看见"我没改过"的文件先查并发写者。

## 10. 上报问题时请附

1. exe 文件版本（属性 → 详细信息）
2. `监测数据自动添加工具_崩溃日志.txt`（如有）
3. `logs/` 下最近的运行日志
4. WPS 版本 + Windows 版本 + 显示器缩放比例
5. 复现步骤（点到哪一步出问题），以及是否刚升级过 WPS

## 11. 相关文档

| 需求 | 去哪看 |
|---|---|
| 机制原理与改动禁忌 | [CONTRIBUTING.md](CONTRIBUTING.md)、[ARCHITECTURE.md](ARCHITECTURE.md) §7 |
| 环境、命令与配置 | [OPERATIONS.md](OPERATIONS.md) |
| 测试门禁与真机纪律 | [TESTING.md](TESTING.md) |
| 发版流水线权威命令 | `release/README.md`（内部记录，未随公开仓发布） |
| 最终用户操作 | [USAGE.md](USAGE.md) |