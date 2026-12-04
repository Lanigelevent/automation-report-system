#requires -Version 5.1
<#
.SYNOPSIS
    把内部 CA 根证书部署到本机受信任根存储（W1-1 · 方案 C 的客户端侧步骤）。

.DESCRIPTION
    内部 CA 自签的 exe，在**未部署根证书**的机器上仍会被 Windows 判为
    「未知发布者」；signtool verify /pa 也会报 0x800B010A（链无法上溯到受信任根）。
    本脚本做两件事之一：

      -Check    只读核对：根证书是否已装进 LocalMachine\Root（**不需要管理员**）
      -Uninstall 从 LocalMachine\Root 移除（需要管理员）

    缺省动作为安装（需要管理员）。安装前会校验该证书**确实是 CA**（CA:TRUE）——
    把叶证书塞进根存储是最常见的误操作，那会让该证书签的任何东西都被无条件信任。

    ⚠ 信任根证书 = 信任该 CA 签发的**所有**证书。脚本只接受 .cer（公钥），
      私钥（.key / .pfx）**永远不应**出现在客户端。

.PARAMETER CertPath
    根证书文件（ca.cer，由 tools/make_signing_cert.py 生成）。

.PARAMETER Check
    只读核对安装状态。退出码：0 = 已安装；2 = **未安装**（显式可区分，不是"通过"）。

.PARAMETER Uninstall
    按证书指纹从 LocalMachine\Root 移除。

.EXAMPLE
    # 管理员 PowerShell
    powershell -ExecutionPolicy Bypass -File tools\install_internal_ca.ps1 -CertPath C:\signing\ca.cer

.EXAMPLE
    # 任意用户：核对是否已部署
    powershell -ExecutionPolicy Bypass -File tools\install_internal_ca.ps1 -CertPath C:\signing\ca.cer -Check
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CertPath,
    [switch]$Check,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-CertFromFile {
    if (-not (Test-Path -LiteralPath $CertPath -PathType Leaf)) {
        Write-Error "找不到证书文件：$CertPath"
        exit 1
    }
    return [System.Security.Cryptography.X509Certificates.X509Certificate2]::new((Resolve-Path -LiteralPath $CertPath).Path)
}

function Test-IsCa {
    param([System.Security.Cryptography.X509Certificates.X509Certificate2]$Cert)
    foreach ($ext in $Cert.Extensions) {
        if ($ext -is [System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]) {
            return $ext.CertificateAuthority
        }
    }
    return $false
}

function Get-RootMatches {
    param([string]$Thumbprint)
    $store = [System.Security.Cryptography.X509Certificates.X509Store]::new('Root', [System.Security.Cryptography.X509Certificates.StoreLocation]::LocalMachine)
    try {
        $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadOnly)
        return @($store.Certificates | Where-Object { $_.Thumbprint -eq $Thumbprint })
    } finally {
        $store.Close()
    }
}

$cert = Get-CertFromFile
$thumb = $cert.Thumbprint
Write-Host "证书主体：$($cert.Subject)"
Write-Host "有效期至：$($cert.NotAfter.ToString('yyyy-MM-dd HH:mm:ss'))"
Write-Host "SHA256  ：$thumb"

if (-not (Test-IsCa $cert)) {
    Write-Error "该证书不是 CA（缺少 CA:TRUE）—— 拒绝把它装进根存储。请使用 make_signing_cert.py 产出的 ca.cer。"
    exit 1
}

# ⚠ 变量名不用 $matches：它是 PowerShell 的自动变量（-match 的结果），
# 同名赋值会覆盖它，后续任何正则匹配都会读到被污染的旧值。
$foundRoots = Get-RootMatches -Thumbprint $thumb

if ($Check) {
    if ($foundRoots.Count -gt 0) {
        Write-Host "STATUS=INSTALLED（LocalMachine\Root 已存在该根证书）"
        exit 0
    }
    Write-Host "STATUS=NOT_INSTALLED（未部署 ⇒ 签名验签会报 0x800B010A）"
    exit 2
}

if (-not (Test-IsAdmin)) {
    Write-Error "安装/移除根证书需要管理员权限。请以「管理员」身份重开 PowerShell 后重试：`n  powershell -ExecutionPolicy Bypass -File tools\install_internal_ca.ps1 -CertPath $CertPath"
    exit 1
}

if ($Uninstall) {
    if ($foundRoots.Count -eq 0) {
        Write-Host "STATUS=NOT_INSTALLED（无需移除）"
        exit 0
    }
    $store = [System.Security.Cryptography.X509Certificates.X509Store]::new('Root', [System.Security.Cryptography.X509Certificates.StoreLocation]::LocalMachine)
    try {
        $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
        foreach ($m in $foundRoots) { $store.Remove($m) }
    } finally {
        $store.Close()
    }
    $left = Get-RootMatches -Thumbprint $thumb
    if ($left.Count -gt 0) {
        Write-Error "REMOVE_FAILED：移除后仍存在 $($left.Count) 份"
        exit 1
    }
    Write-Host "STATUS=REMOVED（LocalMachine\Root 里的该根证书已移除）"
    exit 0
}

# 安装：LocalMachine\Root（对全部用户生效；需要管理员）
$store = [System.Security.Cryptography.X509Certificates.X509Store]::new('Root', [System.Security.Cryptography.X509Certificates.StoreLocation]::LocalMachine)
try {
    $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
    $store.Add($cert)
} finally {
    $store.Close()
}
$after = Get-RootMatches -Thumbprint $thumb
if ($after.Count -eq 0) {
    Write-Error "IMPORT_FAILED：写入后读回不到该证书"
    exit 1
}
Write-Host "STATUS=INSTALLED（读回复核通过；此后本机 signtool verify /pa 应可通过）"
exit 0
