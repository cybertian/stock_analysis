param(
    [int]$IntervalSeconds = 60,
    [switch]$NoSend,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

$StateDir = Join-Path $Root "data\portfolio"
New-Item -ItemType Directory -Force -Path $StateDir | Out-Null

$TaskPidPath = Join-Path $StateDir "portfolio_monitor_task.pid"
$ManualPidPath = Join-Path $StateDir "portfolio_monitor.pid"
$Stdout = Join-Path $StateDir "portfolio_monitor_task.out.log"
$Stderr = Join-Path $StateDir "portfolio_monitor_task.err.log"

function Get-LiveStoredPid {
    param(
        [string]$PidPath,
        [string]$LogPath
    )

    if (-not (Test-Path $PidPath)) {
        return $null
    }

    try {
        $ExistingPid = [int](Get-Content $PidPath | Select-Object -First 1)
    }
    catch {
        Add-Content -Path $LogPath -Encoding Unicode -Value "$(Get-Date -Format o) stale pid ignored: path=$PidPath reason=invalid_pid"
        Remove-Item -Path $PidPath -Force
        return $null
    }

    if ($ExistingPid -eq $PID) {
        return $null
    }

    $ExistingProcess = Get-Process -Id $ExistingPid -ErrorAction SilentlyContinue
    if ($null -eq $ExistingProcess) {
        Add-Content -Path $LogPath -Encoding Unicode -Value "$(Get-Date -Format o) stale pid ignored: path=$PidPath pid=$ExistingPid reason=process_missing"
        Remove-Item -Path $PidPath -Force
        return $null
    }

    $PidFileTime = (Get-Item $PidPath).LastWriteTime
    $ProcessStartTime = $null
    try {
        $ProcessStartTime = $ExistingProcess.StartTime
    }
    catch {
        $ProcessStartTime = $null
    }

    if ($null -ne $ProcessStartTime -and $ProcessStartTime -gt $PidFileTime.AddSeconds(5)) {
        Add-Content -Path $LogPath -Encoding Unicode -Value "$(Get-Date -Format o) stale pid ignored: path=$PidPath pid=$ExistingPid process=$($ExistingProcess.ProcessName) start=$($ProcessStartTime.ToString('o')) pid_file=$($PidFileTime.ToString('o'))"
        Remove-Item -Path $PidPath -Force
        return $null
    }

    return $ExistingPid
}

foreach ($PidPath in @($ManualPidPath, $TaskPidPath)) {
    $ExistingPid = Get-LiveStoredPid -PidPath $PidPath -LogPath $Stdout
    if ($null -ne $ExistingPid) {
        Add-Content -Path $Stdout -Encoding Unicode -Value "$(Get-Date -Format o) monitor already running: pid=$ExistingPid"
        exit 0
    }
}

Set-Content -Path $TaskPidPath -Value $PID -Encoding ascii
Add-Content -Path $Stdout -Encoding Unicode -Value "$(Get-Date -Format o) task monitor starting: pid=$PID interval=$IntervalSeconds"

$Args = @(
    "scripts\portfolio_risk_monitor.py",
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

try {
    & $Python @Args >> $Stdout 2>> $Stderr
    exit $LASTEXITCODE
}
finally {
    Add-Content -Path $Stdout -Encoding Unicode -Value "$(Get-Date -Format o) task monitor stopped: pid=$PID"
    if (Test-Path $TaskPidPath) {
        Remove-Item -Path $TaskPidPath -Force
    }
}
