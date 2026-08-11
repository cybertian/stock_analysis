param(
    [string]$TaskName = "StockAgentWslMonitors0900",
    [string]$Distro = "Ubuntu",
    [string]$WslProjectPath = "/mnt/c/Users/cyber/Documents/stock_agent",
    [string]$At = "09:00",
    [int]$IntervalSeconds = 60,
    [string]$WatchlistId = "watchlist-2",
    [double]$NearPct = 1.5,
    [int]$CooldownMinutes = 15,
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Runner = Join-Path $Root "scripts\run_wsl_monitors_task.ps1"

if (-not (Test-Path $Runner)) {
    throw "Runner script not found: $Runner"
}

$Argument = "-NoProfile -ExecutionPolicy Bypass -File `"$Runner`" -Distro `"$Distro`" -WslProjectPath `"$WslProjectPath`" -IntervalSeconds $IntervalSeconds -WatchlistId `"$WatchlistId`" -NearPct $NearPct -CooldownMinutes $CooldownMinutes"

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument $Argument `
    -WorkingDirectory $Root

$Triggers = @(
    (New-ScheduledTaskTrigger -AtLogOn),
    (New-ScheduledTaskTrigger -Daily -At $At)
)
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20)

$UserId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal `
    -UserId $UserId `
    -LogonType Interactive `
    -RunLevel Limited

$Description = "Start StockAgent WSL portfolio WeCom and Bark watchlist monitors at logon and every day at $At."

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
    if (
        $Distro -eq "Ubuntu" -and
        $WslProjectPath -eq "/mnt/c/Users/cyber/Documents/stock_agent" -and
        $IntervalSeconds -eq 60 -and
        $WatchlistId -eq "watchlist-2" -and
        $NearPct -eq 1.5 -and
        $CooldownMinutes -eq 15
    ) {
        $FallbackArgument = "-NoProfile -ExecutionPolicy Bypass -File `"$Runner`""
    }
    else {
        $FallbackArgument = $Argument
    }
    $TaskCommand = "powershell.exe $FallbackArgument"
    $LogonTaskName = if ($TaskName.EndsWith("0900")) {
        $TaskName.Substring(0, $TaskName.Length - 4) + "Logon"
    }
    else {
        "$TaskName-Logon"
    }

    & schtasks.exe /Create /TN $TaskName /TR $TaskCommand /SC DAILY /ST $At /F | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "schtasks.exe failed for $TaskName"
    }
    $PreviousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $LogonOutput = & schtasks.exe /Create /TN $LogonTaskName /TR $TaskCommand /SC ONLOGON /F 2>&1
    $LogonExitCode = $LASTEXITCODE
    $ErrorActionPreference = $PreviousErrorActionPreference
    if ($LogonExitCode -ne 0) {
        $StartupDir = [Environment]::GetFolderPath("Startup")
        if (-not $StartupDir) {
            throw "schtasks.exe failed for $LogonTaskName and Startup folder was not found"
        }
        $StartupCommand = Join-Path $StartupDir "StockAgentWslMonitors.cmd"
        Set-Content -Path $StartupCommand -Encoding ASCII -Value @(
            "@echo off",
            "powershell.exe $FallbackArgument"
        )
        Write-Output "schtasks.exe failed for $LogonTaskName; registered Startup fallback: $StartupCommand"
    }
    else {
        Write-Output "registered fallback scheduled task: $LogonTaskName"
    }
    if ($StartNow) {
        & schtasks.exe /Run /TN $TaskName | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "schtasks.exe failed to start $TaskName"
        }
    }
    Write-Output "registered fallback scheduled task: $TaskName"
}

Write-Output "user: $UserId"
Write-Output "runner: $Runner"
Write-Output "distro: $Distro"
Write-Output "wsl_project_path: $WslProjectPath"
Write-Output "time: $At"
Write-Output "watchlist_id: $WatchlistId"
Write-Output "interval_seconds: $IntervalSeconds"
