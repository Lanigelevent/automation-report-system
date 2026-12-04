<#
.SYNOPSIS
    把签名 PFX 导入**当前用户**的证书库，让 tools/sign_dist.py 改走 `signtool /sha1 <指纹>`
    —— 命令行里**不再出现 PFX 口令**（§179 A-8；审查报告条目 H1）。

.DESCRIPTION
    旧形态 `sign /f <pfx> /p <口令>` 会把口令留在子进程 argv 里，本机任意进程读
    `Win32_Process.CommandLine` 就能拿到；`sign_dist.py` 的 docstring 早就写了「口令只从
    环境变量读、不落 argv」，但实现没做到 —— 本脚本把"做到"补齐，`sign_dist` 会在库里
    有这枚证书时自动切到 /sha1，否则退回旧形态并大声打 `SIGN_CRED_FORM=ARGV`。

    口令**只**在进程内被转成 SecureString（`ConvertTo-SecureString -AsPlainText -Force`），
    不进 argv、不回显、不落盘。默认从 `-PasswordFile` 读，读不到才用环境变量。

    ⚠ 需要管理员吗？通常**不需要**：`Cert:\CurrentUser\My` 是当前身份自己的库。
      要管理员的是"装根证书"（`LocalMachine\Root` ⇒ 另脚本 `install_internal_ca.ps1`）。
      若你的机器策略要求 PIN/ACL 才弹提示，那是策略的事，不是本脚本的默认路径。

.PARAMETER Remove
    回退：从库里删掉这枚证书（`sign_dist` 随即自动退回旧形态 ⇒ 发版不会中断）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\setup_signing_keystore.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\setup_signing_keystore.ps1 -Check
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\setup_signing_keystore.ps1 -Remove
#>
[CmdletBinding()]
param(
    [string]$PfxPath = (Join-Path $env:USERPROFILE 'monitor-signing\signing.pfx'),
    [string]$PasswordFile = (Join-Path $env:USERPROFILE 'monitor-signing\.pfx-password'),
    [string]$Thumbprint = 'EA8E28D3FEB0374A0881E1C644D179B756A6E981',
    [switch]$Check,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'
$store = 'Cert:\CurrentUser\My'
function Test-InStore {
    $null -ne (Get-ChildItem $store -ErrorAction SilentlyContinue |
               Where-Object { $_.Thumbprint -eq $Thumbprint } | Select-Object -First 1)
}

if ($Check) {
    if (Test-InStore) { Write-Host ('KEYSTORE=PRESENT ' + $Thumbprint); exit 0 }
    Write-Host ('KEYSTORE=ABSENT ' + $Thumbprint + ' —— 跑本脚本（不带 -Check）即可导入')
    exit 2
}

if ($Remove) {
    Get-ChildItem $store -ErrorAction SilentlyContinue |
        Where-Object { $_.Thumbprint -eq $Thumbprint } |
        Remove-Item -Force
    Write-Host 'KEYSTORE=REMOVED —— sign_dist 会自动退回 /f + /p 形态（会打 SIGN_CRED_FORM=ARGV）'
    exit 0
}

if (Test-InStore) {
    Write-Host ('KEYSTORE=PRESENT（已在库里，幂等退出）' + $Thumbprint)
    exit 0
}

if (-not (Test-Path -LiteralPath $PfxPath)) {
    Write-Error ("找不到 PFX：$PfxPath —— 用 -PfxPath 指到真实路径（本仓约定放 %USERPROFILE%\monitor-signing）")
    exit 2
}

$plain = $null
if (Test-Path -LiteralPath $PasswordFile) {
    $plain = (Get-Content -LiteralPath $PasswordFile -Raw).Trim()
} elseif ($env:SIGN_CERT_PASSWORD) {
    $plain = $env:SIGN_CERT_PASSWORD
}
if (-not $plain) {
    Write-Error '读不到口令（既没有口令文件也没有 SIGN_CERT_PASSWORD）—— 不会因此把口令写进任何命令行参数'
    exit 2
}
$secure = ConvertTo-SecureString $plain -AsPlainText -Force
$plain = $null

try {
    Import-PfxCertificate -FilePath $PfxPath -CertStoreLocation $store -Password $secure |
        Select-Object Thumbprint, NotAfter, PSParentPath | Format-List
} finally {
    $secure = $null
}

if (-not (Test-InStore)) {
    Write-Error '导入后库里仍查不到这枚指纹 —— 不要用旧形态蒙着跑，先看清为什么没进去'
    exit 1
}
Write-Host 'KEYSTORE=IMPORTED —— 下一步：dev.py build --sign 会走 /sha1（argv 不含口令），签名读数里应有 SIGN_CRED_FORM=KEYSTORE'
