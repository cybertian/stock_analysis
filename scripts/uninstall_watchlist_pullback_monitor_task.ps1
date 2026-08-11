param(
    [string]$TaskName = "StockAgentWatchlistPullbackMonitor",
    [switch]$StopRunningProcess
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$TaskNames = @(
    $TaskName,
    "${TaskName}_Logon",
    "${TaskName}_0925",
    "${TaskName}_1255"
)

function Stop-StoredMonitorPid {
    param([string]$PidPath)

    if (-not (Test-Path $PidPath)) {
        return
    }

    try {
        $MonitorPid = [int](Get-Content $PidPath | Select-Object -First 1)
    }
    catch {
        Write-Output "removed invalid pid file: $PidPath"
        Remove-Item -Path $PidPath -Force
        return
    }

    $Process = Get-Process -Id $MonitorPid -ErrorAction SilentlyContinue
    if ($null -eq $Process) {
        Write-Output "monitor process is not running: pid=$MonitorPid"
        Remove-Item -Path $PidPath -Force
        return
    }

    $PidFileTime = (Get-Item $PidPath).LastWriteTime
    $ProcessStartTime = $null
    try {
        $ProcessStartTime = $Process.StartTime
    }
    catch {
        $ProcessStartTime = $null
    }

    if ($null -ne $ProcessStartTime -and $ProcessStartTime -gt $PidFileTime.AddSeconds(5)) {
        Write-Output "not stopping reused pid: pid=$MonitorPid process=$($Process.ProcessName) start=$($ProcessStartTime.ToString('o')) pid_file=$($PidFileTime.ToString('o'))"
        Remove-Item -Path $PidPath -Force
        return
    }

    Stop-Process -Id $MonitorPid
    Write-Output "stopped monitor process: pid=$MonitorPid"
    Remove-Item -Path $PidPath -Force
}

foreach ($Name in $TaskNames) {
    $Task = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if ($null -ne $Task) {
        Stop-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false
        Write-Output "unregistered scheduled task: $Name"
        continue
    }

    & schtasks.exe /Query /TN $Name *> $null
    if ($LASTEXITCODE -eq 0) {
        & schtasks.exe /End /TN $Name *> $null
        & schtasks.exe /Delete /TN $Name /F *> $null
        Write-Output "unregistered fallback scheduled task: $Name"
    }
    else {
        Write-Output "scheduled task not found: $Name"
    }
}

if ($StopRunningProcess) {
    foreach ($PidPath in @(
        (Join-Path $Root "data\watchlist\pullback_monitor_task.pid"),
        (Join-Path $Root "data\watchlist\pullback_monitor.pid")
    )) {
        Stop-StoredMonitorPid -PidPath $PidPath
    }
}
