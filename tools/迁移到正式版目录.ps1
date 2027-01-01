<#
  捷易理：把 RS 版正式转正 —— 目录名去掉 -RS、进程名统一成 Jeily.exe，老 PyQt 版归档成 Jeily-py。

  做的事（可重复执行，已改过的步骤自动跳过）：
    1. 停 JeilyService 服务、杀掉所有捷易理进程（等文件句柄放开）
    2. D:\Green_Softs\Jeily（老 PyQt 版）→ D:\Green_Softs\Jeily-py，里面的 Jeily.exe 顺手改名 Jeily-py.exe，
       免得跟正式版同名、被服务当成"GUI 已经在跑"
    3. D:\Green_Softs\Jeily-RS → D:\Green_Softs\Jeily
    4. 用刚编好的 target\release\Jeily.exe 覆盖部署目录里的同名文件
    5. 删掉 JeilyRS.exe / JeilyRS.old2.exe 这些旧名副本
    6. sc config 把服务的可执行路径改成 "D:\Green_Softs\Jeily\Jeily.exe" --service-run，再启动服务
    7. 清 HKCU Run 里 Jeily / JeilyRS / JieYiLi 这几个老的注册表自启项
    8. 桌面 / 开始菜单 / 启动文件夹里指向旧路径的快捷方式，就地改成新路径
    9. 打印核对结果（服务状态、进程、目录内容）

  用法：右键「使用 PowerShell 运行」，或
        pwsh -NoProfile -File .\tools\迁移到正式版目录.ps1
  需要管理员（会自己弹一次 UAC）。
#>

[CmdletBinding()]
param(
    # 新编出来的 exe；不给就只用部署目录里现有的那份
    [string]$BuiltExe = (Join-Path (Split-Path -Parent $PSScriptRoot) 'target\release\Jeily.exe'),
    # 失败时先别启服务，留着手工看
    [switch]$SkipStart
)

$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------- 自提权
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host '需要管理员权限，正在重新提权……' -ForegroundColor Yellow
    $ps = (Get-Process -Id $PID).Path
    $argline = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $PSCommandPath + '"'))
    if ($BuiltExe) { $argline += @('-BuiltExe', ('"' + $BuiltExe + '"')) }
    if ($SkipStart) { $argline += '-SkipStart' }
    Start-Process -FilePath $ps -ArgumentList $argline -Verb RunAs | Out-Null
    exit
}

# ---------------------------------------------------------------- 常量
$Svc     = 'JeilyService'
$NewDir  = 'D:\Green_Softs\Jeily'
$OldDir  = 'D:\Green_Softs\Jeily-RS'
$PyDir   = 'D:\Green_Softs\Jeily-py'
$RunKey  = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'

function Log($msg) { Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $msg) }
function Step($msg) { Write-Host ''; Write-Host ("=== " + $msg) -ForegroundColor Cyan }

# 提权后的窗口是独立的一个，把全过程同时记一份，便于事后核对
$logFile = 'D:\Green_Softs\Jeily迁移.log'
try { Start-Transcript -LiteralPath $logFile -Append -Force | Out-Null } catch { }

function Stop-Jeily {
    Log "停服务 $Svc"
    & sc.exe stop $Svc 2>&1 | Out-Null
    for ($i = 0; $i -lt 30; $i++) {
        $q = (& sc.exe query $Svc 2>&1) -join ' '
        if ($q -match 'STOPPED' -or $q -match '1060') { break }
        Start-Sleep -Milliseconds 500
    }
    Log '杀进程（GUI + 服务本体）'
    Get-Process -Name Jeily, JeilyRS -ErrorAction SilentlyContinue | ForEach-Object {
        try { $_.Kill(); Log ("  kill pid={0} {1}" -f $_.Id, $_.ProcessName) } catch { Log ("  kill 失败 pid={0}: {1}" -f $_.Id, $_.Exception.Message) }
    }
    # 文件句柄放开要一点时间
    for ($i = 0; $i -lt 20; $i++) {
        if (-not (Get-Process -Name Jeily, JeilyRS -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 300
    }
    Start-Sleep -Milliseconds 600
}

Step '1/9 停服务和进程'
Stop-Jeily

Step '2/9 老 PyQt 版目录归档成 Jeily-py'
if (Test-Path -LiteralPath $NewDir) {
    $isPyQt = Test-Path -LiteralPath (Join-Path $NewDir '_internal')
    if ($isPyQt) {
        if (Test-Path -LiteralPath $PyDir) {
            throw "$PyDir 已经存在，不敢动；请先确认哪一份是老 PyQt 版"
        }
        Log "  $NewDir （PyQt 版）→ $PyDir"
        Rename-Item -LiteralPath $NewDir -NewName 'Jeily-py'
        $pyExe = Join-Path $PyDir 'Jeily.exe'
        if (Test-Path -LiteralPath $pyExe) {
            Log '  老版 exe 改名 Jeily-py.exe（避免与正式版同名，被服务误判成 GUI 已开）'
            Rename-Item -LiteralPath $pyExe -NewName 'Jeily-py.exe'
        }
    } else {
        Log "  $NewDir 已是正式版目录，跳过"
    }
} else {
    Log "  $NewDir 不存在，跳过"
}

Step '3/9 Jeily-RS → Jeily'
if (Test-Path -LiteralPath $OldDir) {
    if (Test-Path -LiteralPath $NewDir) {
        throw "$NewDir 仍然存在，没地方改名，停下"
    }
    Log "  $OldDir → $NewDir"
    Rename-Item -LiteralPath $OldDir -NewName 'Jeily'
} else {
    Log "  $OldDir 不存在，跳过"
}

Step '4/9 部署最新 exe'
$target = Join-Path $NewDir 'Jeily.exe'
if ($BuiltExe -and (Test-Path -LiteralPath $BuiltExe)) {
    Log ("  {0} → {1}" -f $BuiltExe, $target)
    Copy-Item -LiteralPath $BuiltExe -Destination $target -Force
    $h = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
    Log ("  部署完成 SHA256 {0}，{1:N0} 字节" -f $h.Substring(0, 16), (Get-Item -LiteralPath $target).Length)
} else {
    Log "  没找到新编的 exe（$BuiltExe），沿用部署目录里现有的"
}

Step '5/9 清旧名副本'
foreach ($f in @('JeilyRS.exe', 'JeilyRS.old2.exe', 'JeilyRS.old.exe')) {
    $p = Join-Path $NewDir $f
    if (Test-Path -LiteralPath $p) {
        try { Remove-Item -LiteralPath $p -Force; Log "  删除 $f" }
        catch { Log ("  删不掉 $f（可能还有句柄，重启后再删）：" + $_.Exception.Message) }
    }
}

Step '6/9 改服务可执行路径并启动'
$binPath = '"' + $target + '" --service-run'
$qc = (& sc.exe qc $Svc 2>&1) -join "`n"
if ($qc -match '1060') {
    Log "  服务不存在，跳过（用户从面板勾「开机自启」时会重新装）"
} else {
    Log "  binPath = $binPath"
    & sc.exe config $Svc binPath= $binPath 2>&1 | Out-Null
    & sc.exe description $Svc '捷易理：开机或在当前用户会话被结束后自动拉起桌面面板，轮询 5 秒' 2>&1 | Out-Null
    if (-not $SkipStart) {
        & sc.exe start $Svc 2>&1 | Out-Null
        Start-Sleep -Seconds 2
        Log ("  " + ((& sc.exe query $Svc 2>&1) -join ' ' | ForEach-Object { $_.Trim() }))
    }
}

Step '7/9 清老注册表自启项'
foreach ($n in @('Jeily', 'JeilyRS', 'JieYiLi')) {
    $v = Get-ItemProperty -Path $RunKey -Name $n -ErrorAction SilentlyContinue
    if ($v) {
        Remove-ItemProperty -Path $RunKey -Name $n -ErrorAction SilentlyContinue
        Log "  清掉 Run\$n"
    }
}

Step '8/9 修快捷方式'
$W = New-Object -ComObject WScript.Shell
$roots = @(
    [Environment]::GetFolderPath('Desktop'),
    [Environment]::GetFolderPath('CommonDesktopDirectory'),
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    (Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs'),
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup')
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique
$fixed = 0
foreach ($root in $roots) {
    Get-ChildItem -LiteralPath $root -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        $lnk = $W.CreateShortcut($_.FullName)
        if ($lnk.TargetPath -like '*Jeily-RS*') {
            $lnk.TargetPath = $lnk.TargetPath -replace [regex]::Escape('Jeily-RS'), 'Jeily'
            if ($lnk.WorkingDirectory -like '*Jeily-RS*') {
                $lnk.WorkingDirectory = $lnk.WorkingDirectory -replace [regex]::Escape('Jeily-RS'), 'Jeily'
            }
            $lnk.Save()
            Log ("  改好 {0} → {1}" -f $_.FullName, $lnk.TargetPath)
            $script:fixed++
        }
    }
}
if ($fixed -eq 0) { Log '  没有指向旧路径的快捷方式' }

Step '9/9 核对'
Log "目录：$NewDir"
Get-ChildItem -LiteralPath $NewDir -Force |
    Where-Object { -not $_.PSIsContainer } |
    Select-Object Name, Length, LastWriteTime |
    Format-Table -AutoSize | Out-String | Write-Host
Log '服务：'
(& sc.exe qc $Svc 2>&1) | Out-String | Write-Host
Log '进程：'
Get-Process -Name Jeily, JeilyRS -ErrorAction SilentlyContinue |
    Select-Object Id, ProcessName, SessionId, StartTime |
    Format-Table -AutoSize | Out-String | Write-Host

Write-Host ''
Write-Host '完成。' -ForegroundColor Green
Write-Host '老 PyQt 版仍在 D:\Green_Softs\Jeily-py（Jeily-py.exe），不再更新，留着当备份。' -ForegroundColor DarkGray
try { Stop-Transcript | Out-Null } catch { }
