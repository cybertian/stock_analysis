param(
    [string]$WatchlistId = "watchlist-2",
    [int]$IntervalSeconds = 60,
    [double]$NearPct = 1.5,
    [int]$CooldownMinutes = 15,
    [switch]$NoSend,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

$StateDir = Join-Path $Root "data\watchlist"
New-Item -ItemType Directory -Force -Path $StateDir | Out-Null

$Stdout = Join-Path $StateDir "pullback_monitor.out.log"
$Stderr = Join-Path $StateDir "pullback_monitor.err.log"
$PidPath = Join-Path $StateDir "pullback_monitor.pid"
$TaskPidPath = Join-Path $StateDir "pullback_monitor_task.pid"

function Get-LiveStoredPid {
    param([string]$ExistingPidPath)

    if (-not (Test-Path $ExistingPidPath)) {
        return $null
    }

    try {
        $ExistingPid = [int](Get-Content $ExistingPidPath | Select-Object -First 1)
    }
    catch {
        Write-Host "stale pid ignored: path=$ExistingPidPath reason=invalid_pid"
        Remove-Item -Path $ExistingPidPath -Force
        return $null
    }

    $ExistingProcess = Get-Process -Id $ExistingPid -ErrorAction SilentlyContinue
    if ($null -eq $ExistingProcess) {
        Write-Host "stale pid ignored: path=$ExistingPidPath pid=$ExistingPid reason=process_missing"
        Remove-Item -Path $ExistingPidPath -Force
        return $null
    }

    $PidFileTime = (Get-Item $ExistingPidPath).LastWriteTime
    $ProcessStartTime = $null
    try {
        $ProcessStartTime = $ExistingProcess.StartTime
    }
    catch {
        $ProcessStartTime = $null
    }

    if ($null -ne $ProcessStartTime -and $ProcessStartTime -gt $PidFileTime.AddSeconds(5)) {
        Write-Host "stale pid ignored: path=$ExistingPidPath pid=$ExistingPid process=$($ExistingProcess.ProcessName) start=$($ProcessStartTime.ToString('o')) pid_file=$($PidFileTime.ToString('o'))"
        Remove-Item -Path $ExistingPidPath -Force
        return $null
    }

    return $ExistingPid
}

foreach ($ExistingPidPath in @($PidPath, $TaskPidPath)) {
    $ExistingPid = Get-LiveStoredPid -ExistingPidPath $ExistingPidPath
    if ($null -ne $ExistingPid) {
        Write-Output "watchlist pullback monitor already running: pid=$ExistingPid"
        exit 0
    }
}

$Args = @(
    "scripts\watchlist_pullback_monitor.py",
    "--watchlist-id",
    "$WatchlistId",
    "--near-pct",
    "$NearPct",
    "--cooldown-minutes",
    "$CooldownMinutes",
    "monitor",
    "--interval-seconds",
    "$IntervalSeconds"
)
if ($NoSend) {
    $Args += "--no-send"
}
if ($Force) {
    $Args += "--force"
}

function Quote-PowerShellSingleArg([string]$Value) {
    return "'" + ($Value -replace "'", "''") + "'"
}

$QuotedArgs = ($Args | ForEach-Object { Quote-PowerShellSingleArg "$_" }) -join " "
$Command = "& $(Quote-PowerShellSingleArg $Python) $QuotedArgs >> $(Quote-PowerShellSingleArg $Stdout) 2>> $(Quote-PowerShellSingleArg $Stderr)"
$EncodedCommand = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($Command))

$StartInfo = [System.Diagnostics.ProcessStartInfo]::new()
$StartInfo.FileName = "powershell.exe"
$StartInfo.Arguments = "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $EncodedCommand"
$StartInfo.WorkingDirectory = $Root
$StartInfo.UseShellExecute = $true
$StartInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden

$Process = [System.Diagnostics.Process]::Start($StartInfo)

Set-Content -Path $PidPath -Value $Process.Id -Encoding ascii
Write-Output "watchlist pullback monitor started: pid=$($Process.Id)"
Write-Output "stdout: $Stdout"
Write-Output "stderr: $Stderr"
