# =============================================================================
# 安装「交互式 Gitea runner 的守护重拉」计划任务（§165）
#
# 为什么需要它：§163 把 runner 迁回交互式会话（真机 WPS 那一格结构性打通），代价是
# **没有守护重拉** —— `gitea-runner.exe daemon` 一旦退出，CI 的 job 只会一直 pending，
# 没有任何地方会响，直到有人手工发现「进程不在了」再去跑那条 launcher。本脚本把那一格
# 变成机器：每 $EveryMinutes 分钟经无黑窗启动器跑一轮守护（§348）——
#   任务动作 = pythonw.exe tools\runner_guard_hidden_launcher.py --instance-dir <dir>；
#   启动器内部再以 CREATE_NO_WINDOW 调 runner_guard.py --once 并把 stdout/stderr 并入日志。
#   ⚠ 绝不能退回 python.exe 直调（console 子系统每轮弹黑窗，§348 用户报告）。
#
# 设计要点（与 install_boot_task.ps1 同一套手感，但三条红线不同）：
#  1. **不碰正在跑的实例**：守护只做「两条信号都说死才拉起」，永不 taskkill（A19 第五张脸
#     —— 上一轮按映像名杀，带走了正在跑活的实例，CI 空窗约 8 分钟）。
#  2. **会停手**：窗口内重拉到上限 ⇒ STUCK 并退出码 3，不再自动试。上一代 `GiteaRunnerGuard`
#     留下 663 条 `unregistered runner` 就是「没人看的死循环」⇒ 这一版有上限、有留痕、有测试。
#  3. **不抢真机批次**：本仓 `logs/.e2e_batch.lock` 被占 ⇒ 推迟（AGENTS 真机纪律）。
#  4. 幂等：同名任务已存在则先删再建。`-Uninstall` 一条命令回退；`-Check` 只读核查。
#  5. 以**当前交互用户**身份跑（非最高权限）⇒ 与 runner 同一会话，看得见 WPS 与按用户装的
#     东西；这也是为什么它不需要管理员。
#  6. 装完**立即跑一次并回读**（任务上次结果 + 守护留痕），不把「装好了」当结论。
#
# 日志：逐行 Add-Content（不依赖 Start-Transcript —— 提权 + -File 下不可靠，前作已踩过）。
# =============================================================================

[CmdletBinding()]
param(
    [string]$TaskName = 'GiteaRunnerGuard',
    [string]$InstanceDir = 'C:\Users\ZCX\toolchain\act_runner_global',
    [string]$RepoDir = '',
    [string]$PythonExe = '',
    [int]$EveryMinutes = 5,
    [switch]$Uninstall,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }  # 控制台别把中文 Say 打成乱码

if (-not $RepoDir) {
    # 默认：本脚本就在 <repo>\tools\ 下 ⇒ 上一级就是仓库根（不写死用户名/盘符）
    $RepoDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}
$ScriptPath = Join-Path $RepoDir 'tools\runner_guard.py'
$LauncherPath = Join-Path $RepoDir 'tools\runner_guard_hidden_launcher.py'
# pythonw.exe 与 console python.exe 同目录；§348 用它消除每轮黑窗。
$PythonwExe = ''
$GuardLog = Join-Path $InstanceDir 'guard.log'
$InstallLog = Join-Path $InstanceDir 'install_runner_guard.log'

function Say($m) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $m
    Write-Output $line
    try { Add-Content -Path $InstallLog -Value $line -Encoding UTF8 } catch { }
}

# ---- -Check：只读，什么都不改 ----------------------------------------------
if ($Check) {
    Say "[检查] 任务 '$TaskName'"
    $t = $null
    try { $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop } catch { Say "[检查] 未注册（Get-ScheduledTask 查无此名）" }
    if ($t) {
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Say ("[检查] State={0} 上次运行={1} 上次结果={2}" -f $t.State, $info.LastRunTime, $info.LastTaskResult)
        Say ("[检查] Action={0} {1}" -f $t.Actions[0].Execute, $t.Actions[0].Arguments)
        Say ("[检查] Principal={0}/{1} 触发器数={2}" -f $t.Principal.UserId, $t.Principal.LogonType, $t.Triggers.Count)
    }
    Say ("[检查] runner_guard.py={0}  无黑窗启动器={1}  实例目录={2}" -f (Test-Path $ScriptPath), (Test-Path $LauncherPath), (Test-Path $InstanceDir))
    Say ("[检查] 期望任务动作 = pythonw.exe + runner_guard_hidden_launcher.py（§348）")
    if (Test-Path $ScriptPath) {
        $py = if ($PythonExe) { $PythonExe } else { (Get-Command py.exe -ErrorAction SilentlyContinue).Source }
        if (-not $py) { $py = 'py' }
        Say "[检查] 现跑一轮只读核查（--check，不动盘）："
        & $py -3 -X utf8 $ScriptPath --check
        Say "[检查] 守护退出码 = $LASTEXITCODE"
    }
    exit 0
}

# ---- -Uninstall：一条命令回退 ----------------------------------------------
if ($Uninstall) {
    try {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Say "[卸载] 任务 '$TaskName' 已删除（守护不再自动跑；runner 本体不受影响）"
    } catch {
        Say "[卸载] 删除失败或本就不存在：$($_.Exception.Message)"
    }
    Say "[卸载] 留痕与状态仍在 $InstanceDir（guard.log / guard_state.json），要清就手工删"
    exit 0
}

# ---- 0) 前置检查 -----------------------------------------------------------
Say "=== install_runner_guard.ps1 启动 ==="
Say "[检查] RepoDir=$RepoDir"
Say "[检查] InstanceDir=$InstanceDir  守护脚本=$ScriptPath"
if (-not (Test-Path $ScriptPath)) { Say "[中止] 守护脚本不在预期位置 ⇒ 不装（装了也只会天天报错）"; exit 11 }
if (-not (Test-Path $LauncherPath)) { Say "[中止] 无黑窗启动器不在预期位置：$LauncherPath"; exit 18 }
if (-not (Test-Path $InstanceDir)) { Say "[中止] 实例目录不存在：$InstanceDir"; exit 12 }

if (-not $PythonExe) {
    # 计划任务里不能用 `py`（那是 App Path 上的 shim，非登录会话未必解析得到）⇒ 取真映像
    $base = 'py'
    try {
        $json = & py -3 -c "import sys,os;print(sys._base_executable or sys.executable)" 2>$null
        if ($json) { $base = ($json -split "`n")[0].Trim() }
    } catch { }
    if (Test-Path $base) { $PythonExe = $base } else {
        $found = (Get-Command py.exe -ErrorAction SilentlyContinue).Source
        if ($found) { $PythonExe = $found } else { Say "[中止] 找不到可用的 Python 解释器"; exit 13 }
    }
}
Say "[解释器] $PythonExe"
if (-not (Test-Path $PythonExe)) { Say "[中止] 解释器路径不存在"; exit 14 }
$PythonwExe = Join-Path (Split-Path -Parent $PythonExe) 'pythonw.exe'
if (-not (Test-Path $PythonwExe)) { Say "[中止] 找不到 pythonw.exe：$PythonwExe ⇒ 拒绝安装（console python 会每轮弹黑窗）"; exit 19 }
Say "[解释器-无窗] $PythonwExe"

Say "[路径] 任务动作里用**长路径**（含非 ASCII 目录名）⇒ 下面「立即跑一次 + 读守护留痕」就是证明它真解析得到"

# ---- 1) 幂等清理 -----------------------------------------------------------
try {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    Say "[清理] 同名任务已存在（State=$($existing.State)），删除后重建"
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
} catch { Say "[清理] 无同名任务" }

# ---- 2) 注册任务（走 schtasks ⇒ **不需要管理员**）--------------------------
# ⚠ 为什么不用 Register-ScheduledTask：实测非管理员下它回 `Access is denied`
#   (HRESULT 0x80070005)，而 `schtasks /create` 同一台机、同一身份**能建**（§165 实测）。
#   建出来的任务形态正好是我们要的：LogonType=Interactive / RunLevel=Limited /
#   Repetition=PT5M 且 Duration 为空（= 无限重复）/ MultipleInstances=IgnoreNew（默认）。
# ⚠ schtasks 这条路带不上 Description ⇒ 「这条任务是干什么的」由本脚本抬头、
#   tools/runner_guard.py 抬头与《签名与根证书部署》§3.3d 三处承载（不靠任务注释活着）。
$tr = '"{0}" "{1}" --instance-dir "{2}"' -f $PythonwExe, $LauncherPath, $InstanceDir
Say ("[构造] /tr = {0}" -f $tr)
& schtasks /create /tn $TaskName /f /sc minute /mo $EveryMinutes /tr $tr | ForEach-Object { Say "[create] $_" }
if ($LASTEXITCODE -ne 0) { Say "[中止] schtasks /create 退出码 $LASTEXITCODE"; exit 15 }
Say "[安装] 任务 '$TaskName' 已注册（每 $EveryMinutes 分钟一轮）"

# ---- 3) 回读自检 -----------------------------------------------------------
$t = Get-ScheduledTask -TaskName $TaskName
$info = Get-ScheduledTaskInfo -TaskName $TaskName
Say ("[回读] State={0} Principal={1}/{2} 重复={3} (Duration={4} ⇒ 空=无限)" -f `
    $t.State, $t.Principal.LogonType, $t.Principal.RunLevel,
    $t.Triggers[0].Repetition.Interval, $t.Triggers[0].Repetition.Duration)
Say ("[回读] MultipleInstances={0} 动作={1}" -f $t.Settings.MultipleInstances, $t.Actions[0].Value)

# ---- 4) 立即跑一次并验证（不把「注册成功」当结论）---------------------------
Say "[启动] 立即触发一次"
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 12
$info = Get-ScheduledTaskInfo -TaskName $TaskName
Say ("[验证] 任务 LastRunTime={0} LastTaskResult={1}（0=成功；267009=仍在跑；1=脚本判到需要人看）" -f $info.LastRunTime, $info.LastTaskResult)
if (Test-Path $GuardLog) {
    Say "[验证] 守护留痕末尾："
    Get-Content $GuardLog -Tail 3 -Encoding UTF8 | ForEach-Object { Say ("   " + $_) }
} else {
    Say "[验证] ⚠ guard.log 还没生成 ⇒ 任务多半没真跑起来（看上一条 LastTaskResult）"
}
Say "[完成] 之后 runner 崩了最坏 ${EveryMinutes} 分钟内自动复活（经无黑窗启动器，§348）；停手口径见 tools/runner_guard.py 抬头"
Say "       回退：powershell -File install_runner_guard.ps1 -Uninstall"
exit 0
