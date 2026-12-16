; ═══ 监测数据自动添加工具 · Windows 安装器（Inno Setup 6）═════════════════
; 工具链：Inno Setup 6.7+（winget install JRSoftware.InnoSetup，
;         本机 ISCC = %LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe）
; 构建：  ISCC packaging\installer.iss
;         换版本：ISCC /DAppVersion=2026.9.26 packaging\installer.iss
; ⚠ **Git Bash 下必须加 MSYS_NO_PATHCONV=1**（实测踩坑）：MSYS 会把
;   `/DAppVersion=...` 当路径做转换，ISCC 报
;   "You may not specify more than one script filename" 而失败。
;   Git Bash 正确写法：
;     MSYS_NO_PATHCONV=1 ISCC "/DAppVersion=<版本>" packaging\installer.iss
;   cmd / PowerShell 无此问题，直接 ISCC /DAppVersion=<版本> packaging\installer.iss
; ⚠ 随 zip 交付时（2026-09-28 起第 ⑦ 步为四件套白名单），版本须与 zip 全版本一致：
;   产物名必须是 `监测数据自动添加工具_安装器_<年.月.日.HHMM>.exe`。
; 前置：  PyInstaller 已出包（dist/监测数据自动添加工具.exe，WebView spec）
; 产物：  dist/监测数据自动添加工具_安装器_<版本>.exe
;
; 决策记录（2026-09-26，老大拍板「安装器要做」）：
;   · 形态 = 单 exe 安装包（装 Program Files + 开始菜单/桌面快捷方式 + 卸载器）。
;   · 【2026-10-31 更新】签名与自动更新均已立项并落地：签名见 W1-1（内部 CA，
;     `tools/sign_dist.py` 签 `dist/` 产物）；自动更新见 W1-2 —— 本安装器**无需改动**
;     即兼容静默安装：桌面外壳在退出前以固定 argv 拉起
;     `安装器 /SILENT /NORESTART /SUPPRESSMSGBOXES`（见 `app/updates_download.py`
;     的 `apply_pending_at_exit`），Inno Setup 原生支持 `/SILENT`。
;     更新包选择与校验（SHA256 + Authenticode 双验）全在应用侧，**不在本脚本内**。
;   · **用户数据绝不随卸载删除**：运行期数据在
;     %LOCALAPPDATA%\MonitorReportShell（store.json / uploads / reports / backups），
;     属用户业务数据，卸载只移除程序本体。
;   · 版本单一源仍是 utils/version.py —— 本文件默认值仅为兜底，
;     发版时用 /DAppVersion=... 传入，**禁止**两处各自漂移。
; ═════════════════════════════════════════════════════════════════════════

#ifndef AppVersion
  ; 与 src/monitor_tool/utils/version.py 的 __version__ 同源（三段式）。
  ; ⚠ 本值**只能手工同步**，故由 tools/_verify_installer_version.py 在 CI 阻断漂移
  ;   （S18 · 2026-10-15）：建守卫时此处为 2026.9.25，比单一源落后 19 天且无人察觉。
  ;   改了 version.py 的 __version__ 记得回来改这一行（或直接用 /DAppVersion= 覆盖）。
  ;   【2026-07-20】随 2026.10.20 同步（本轮改了随 exe 发布的代码 ⇒ 必须重建安装器）。
  ; 【2026-10-21】随 2026.10.21 同步（A 层切片②接线 + 开关升档为默认开 ⇒
  ;   生产行为有一处**用户可见**变化 ⇒ 必须重建安装器）。
  ; 【2026-11-21 · §383】随 2026.11.21 同步（仅 FE-1 依赖修正 + 前端测试/注释，无功能变化）。
  ; 【2026-10-23】随 2026.10.23 同步（天气根因修复轮：跑宏前激活天气表 +
  ;   实体解码 + 外链缓存表名同步 ⇒ 报告天气从「恒为空」变为真实值）。
  ; 【2026-10-24】随 2026.10.24 同步（日报表**内容级发现**轮：日报表不再必须
  ;   改名（含「日报表/日报」字样）才能被扫到 ⇒ 生产行为有**用户可见**变化）。
  ;   【2026-10-25】随 2026.10.25 同步（T2 阶段 2 · B 层切片①：新路径自己插列
  ;   **默认关** ⇒ 生产行为**逐字未变**；但改了随 exe 发布的代码 ⇒ 仍须重建安装器）。
  ;   【2026-10-26】随 2026.10.26 同步（§120 轮：模板 autofill 写前备份**失败即拒绝
  ;   写入** ⇒ **保护性收紧**，属用户可见行为变化）。
  ;   【2026-10-27】随 2026.10.27 同步（§125 轮：Mimosa L3 门清零 ⇒ 新增 HTTP 出口
  ;   白名单 / 不可信 XML 拒 DTD / 运行记录文件名纯名化 ⇒ **三处收紧**，其中
  ;   「HTTP 出口只放行本机后端与维护者 Gitea」属**用户可见**行为变化）。
  ;   ⚠ 这一行**必须与 `src/monitor_tool/utils/version.py` 的 `__version__` 一致**
  ;   （守卫 `tools/_verify_installer_version.py` 逐字比对 ⇒ 漏改即判红）。
  ;   ⚠ **跨零点发版时别忘了改它**：只 bump version.py 会让安装器兜底版本落后
  ;   ⇒ 「最近正式发版」的解析会指向旧版本（§120 轮真机批次实测踩到）。
  ;   ⚠【2026-10-27 实测】§125 轮只 bump 了 version.py、**漏了这一行** ⇒
  ;   `test_ci_only_guards_locally` 的「安装器兜底版本与单一源一致性」当场判红
  ;   ⇒ **守卫又一次替人抓到了漂移**（实际安装器用的是产物真值，不受影响）。
  ;   【2026-10-29】随 2026.10.29 同步（§128 轮：规范债 N1–N8 闭合 ⇒ 新增
  ;   `core/column_ref.py` 随 exe 发布 ⇒ 运行时行为**逐字未变**，但代码变了 ⇒ 重建安装器。
  ;   ⚠ 本轮**同一提交里同时改了两处**（version.py + 这一行），正是为了不再踩上面
  ;   §125 轮那次漏改 ⇒ 发版前先跑 `tools/_verify_installer_version.py` 自证一致）。
  ;   【2026-10-30】随 2026.10.30 同步（§129–§133 规范债收口：随 exe 发布的代码有三笔——
  ;   N11 小写 OFFSET 引用不再静默算错列 / N12 日期序列号区间接单源（对齐宏）/
  ;   N9 LineChart 仅注释 ⇒ 前端产物逐字节相同 ⇒ 仍需重建安装器）。
  ;   【2026-10-31】随 2026.10.31 同步（§153 轮**功能大版**：Wave 0/1/2 一次出包 —— 定时执行 /
  ;   自动更新 / 批量删除+撤销 / 崩溃回路 / 首启引导与导入向导与命令面板 / 孤儿上传件清理 /
  ;   签名与验签 helper ⇒ 前后端代码与前端产物都变了 ⇒ 重建 exe + 安装器；T6 债就此结清）。
  ;   【2026-11-01】随 2026.11.01 同步（本仓**第一个正式签名件**：签名运维三步落地 ⇒ exe 与
  ;   安装器带 Authenticode 签名 + 时间戳。随包代码相对 2026.10.31 只有 netguard 的注释/行级
  ;   `# nosec`（§160）⇒ 行为逐字未变，但改了随 exe 发布的文件 **必须**重建 exe + 安装器）。
  ;   【2026-11-07】随 2026.11.07 同步（§254~§260 天气软件接管链路首次进交付字节：
  ;   纯计算/格式/写侧三个新 core 模块 + weather_sync 判据认软件成功结论 + web 层生产取数
  ;   与 run_single 注入回调；**运行期开关 MONITOR_WEATHER_TAKEOVER 默认 0** ⇒ 生产行为逐字未变，
  ;   但改了随 exe 发布的代码 ⇒ 仍须重建 exe + 安装器（T6 第九笔就此结清）。
  ;   【2026-11-22】随 2026.11.22 同步（§386 toast 多行报错变体 + 补 toast 组件测试 ⇒
  ;   前端产物变了 ⇒ 重建安装器）。
  ;   🔴 **bump 版本是三步、不是一步**：① `version.py` 的 `__version__` ② 本行 AppVersion
  ;   ③ 文档「当前开发版本」指针。§383 与 §386 **连着两轮都漏了 ②**，两次都是到 `dev.py gate`
  ;   才发现 —— 那时 exe 已重建完，等于白跑一次构建。⇒ bump 完**立刻**跑
  ;   `py -3 -X utf8 tools/_verify_installer_version.py`（毫秒级，纯文本比对）自证一致。
  ;   【2026-12-03 · §496】同步到 2026.12.3：TM-01b 步长判据修正（只改一半的半参数化不再漏判）
  ;   ⇒ `core/param_shape.py` 变了 ⇒ 必须重建 exe 与安装器（清 T6 债）。
  #define AppVersion "2026.12.16"
#endif

#define AppName "监测数据自动添加工具"
#define AppExe "监测数据自动添加工具.exe"
#define AppPublisher "工程监测"

[Setup]
; AppId 必须固定：重复安装/升级靠它识别为同一程序；换值 = 被当成另一款软件
AppId={{7C1E2A58-3F6B-4D29-9B47-8A0E5C6D1F30}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=..\dist
OutputBaseFilename={#AppName}_安装器_{#AppVersion}
SetupIconFile=app.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; 装入 Program Files 需要管理员；失败时用户可改用便携 zip（release/ 内并存）
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
ShowLanguageDialog=no
DisableProgramGroupPage=yes

[Languages]
; 2026-09-28 落地：简体中文语言包经 jsDelivr 从 kira-96/Inno-Setup-Chinese-Simplified-Translation
; @6.5.0+ 下载（20.9KB，UTF-8 BOM，适配 Inno 6.5+；本机 6.7.3 ✓），已入库 packaging/（自包含，
; 换机不依赖本机 Inno 语言目录）。
; 之前四路失败根因：issrc 仓库的分支是 **master** 不是 main（此前按 main 拉 raw 必 404）。
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加任务："

[Files]
; 【2026-11-17 §344 onedir】交付形态从"单个 exe"变成"exe + 同级 _internal/"。
; exe 依赖 _internal 里的 dll/pyd/datas（这正是免掉每次启动自解压的原因）⇒
; 必须整目录递归装上，只装 exe 的话用户点开就报「找不到 python314.dll」。
; ⚠ 不用 "..\dist\*" 整目录：那样会把 dist/archive/（含历史 exe 与隔离物）也装进去。
Source: "..\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "立即运行 {#AppName}"; Flags: nowait postinstall skipifsilent runasoriginaluser
; runasoriginaluser（2026-10-04 R1）：安装器提权运行，「立即运行」若继承管理员令牌，WPS COM 被提权驱动、拖拽受 UIPI 限制、%LOCALAPPDATA% 数据可能归错主 —— 必须回落到原始用户身份

; 刻意**没有** [UninstallDelete] / [InstallDelete] 段：
; 卸载只移除程序本体，%LOCALAPPDATA%\MonitorReportShell 下的用户数据一律保留。
