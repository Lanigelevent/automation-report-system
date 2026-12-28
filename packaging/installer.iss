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
;   · 版本单一源 = utils/version.py；本文件**不写兜底版本号**，构建时必须传 /DAppVersion=...（漏传即 #error 失败，A-37 WP-12）。
; ═════════════════════════════════════════════════════════════════════════

#ifndef AppVersion
  ; 【A-37 · WP-12（2026-12-28】本文件不再写死兜底版本号：
  ; 版本单一源 = src/monitor_tool/utils/version.py，构建时必须显式传 /DAppVersion=<年.月.日.HHMM>。
  ; 漏传 ⇒ 预处理期 #error 直接失败（维护者 §九·9 拍板接受「漏传版本即构建失败」）。
  #error AppVersion 未定义：请用 ISCC /DAppVersion=<年.月.日.HHMM> packaging\installer.iss 构建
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

; 【A-37 · WP-15（2026-12-28）】安装器检测 WebView2 运行时（缺失时提示，不阻断安装——
; 应用本身有四层渲染降级：WebView2 → 系统 Edge --app= → 仅后端 → 内置 Tk 界面）。
; 静默安装（WizardSilent）下不弹窗，只写 Log，避免阻塞 /SILENT 流水线。
[Code]
#include "webview2_check.iss"

procedure InitializeWizard();
var
  Ver: String;
begin
  Ver := DetectWebView2Version();
  Log('WebView2 Runtime version: ' + Ver);
  if (Ver = '') and (not WizardSilent()) then
    MsgBox('未检测到 Microsoft Edge WebView2 运行时。' + #13#10#13#10 +
      '本工具会按设计自动降级：优先使用系统 Edge 应用窗口，再降级到内置传统界面（功能一致）。' + #13#10 +
      '如需最佳界面体验，请先安装 Microsoft Edge WebView2 Runtime 后重新运行本安装程序。',
      mbInformation, MB_OK)
end;
