$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PidPath = Join-Path $Root "data\portfolio\portfolio_monitor.pid"

if (-not (Test-Path $PidPath)) {
    Write-Output "portfolio risk monitor pid file not found"
    exit 0
}

$MonitorPid = [int](Get-Content $PidPath | Select-Object -First 1)
$Process = Get-Process -Id $MonitorPid -ErrorAction SilentlyContinue
if ($null -eq $Process) {
    Write-Output "portfolio risk monitor process is not running: pid=$MonitorPid"
    Remove-Item -Path $PidPath -Force
    exit 0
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
    exit 0
}

Stop-Process -Id $MonitorPid
Remove-Item -Path $PidPath -Force
Write-Output "portfolio risk monitor stopped: pid=$MonitorPid"
