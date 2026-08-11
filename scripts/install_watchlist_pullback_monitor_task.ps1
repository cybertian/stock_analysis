param(
    [string]$TaskName = "StockAgentWatchlistPullbackMonitor",
    [string]$WatchlistId = "watchlist-2",
    [int]$IntervalSeconds = 60,
    [double]$NearPct = 1.5,
    [int]$CooldownMinutes = 15,
    [switch]$NoSend,
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Runner = Join-Path $Root "scripts\run_watchlist_pullback_monitor_task.ps1"

if (-not (Test-Path $Runner)) {
    throw "Runner script not found: $Runner"
}

$Argument = "-NoProfile -ExecutionPolicy Bypass -File `"$Runner`" -WatchlistId `"$WatchlistId`" -IntervalSeconds $IntervalSeconds -NearPct $NearPct -CooldownMinutes $CooldownMinutes"
if ($NoSend) {
    $Argument += " -NoSend"
}

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument $Argument `
    -WorkingDirectory $Root

$Weekdays = @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
$Triggers = @()
$Triggers += New-ScheduledTaskTrigger -AtLogOn
$Triggers += New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At "09:25"
$Triggers += New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At "12:55"

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0)

$UserId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal `
    -UserId $UserId `
    -LogonType Interactive `
    -RunLevel Limited

$Description = "StockAgent custom watchlist EMA/AVWAP pullback monitor. Reads stock_analysis_app watchlists and anchors; sends Bark alerts during A-share trading windows."

try {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Triggers `
        -Settings $Settings `
        -Principal $Principal `
        -Description $Description `
        -Force | Out-Null

    if ($StartNow) {
        Start-ScheduledTask -TaskName $TaskName
    }

    Write-Output "registered scheduled task: $TaskName"
}
catch {
    Write-Output "Register-ScheduledTask failed, falling back to schtasks.exe: $($_.Exception.Message)"

    $TaskCommand = "powershell.exe $Argument"
    $CommonArgs = @("/F")
    $FallbackTasks = @(
        @{ Name = "${TaskName}_Logon"; Args = @("/Create", "/TN", "${TaskName}_Logon", "/TR", $TaskCommand, "/SC", "ONLOGON") + $CommonArgs },
        @{ Name = "${TaskName}_0925"; Args = @("/Create", "/TN", "${TaskName}_0925", "/TR", $TaskCommand, "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI", "/ST", "09:25") + $CommonArgs },
        @{ Name = "${TaskName}_1255"; Args = @("/Create", "/TN", "${TaskName}_1255", "/TR", $TaskCommand, "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI", "/ST", "12:55") + $CommonArgs }
    )

    foreach ($Task in $FallbackTasks) {
        & schtasks.exe @($Task.Args) | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "schtasks.exe failed for $($Task.Name)"
        }
        Write-Output "registered fallback scheduled task: $($Task.Name)"
    }

    if ($StartNow) {
        & schtasks.exe /Run /TN "${TaskName}_Logon" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "schtasks.exe failed to start ${TaskName}_Logon"
        }
        Write-Output "started fallback task: ${TaskName}_Logon"
    }
}

Write-Output "user: $UserId"
Write-Output "runner: $Runner"
Write-Output "watchlist_id: $WatchlistId"
Write-Output "interval_seconds: $IntervalSeconds"
Write-Output "near_pct: $NearPct"
Write-Output "cooldown_minutes: $CooldownMinutes"
Write-Output "send_bark: $(-not $NoSend)"
