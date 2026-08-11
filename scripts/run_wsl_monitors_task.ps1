param(
    [string]$Distro = "Ubuntu",
    [string]$WslProjectPath = "/mnt/c/Users/cyber/Documents/stock_agent",
    [int]$IntervalSeconds = 60,
    [string]$WatchlistId = "watchlist-2",
    [double]$NearPct = 1.5,
    [int]$CooldownMinutes = 15
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$LogDir = Join-Path $Root "data\wsl_monitors"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$Stdout = Join-Path $LogDir "wsl_task.out.log"
$Stderr = Join-Path $LogDir "wsl_task.err.log"
$Stamp = Get-Date -Format o
Add-Content -Path $Stdout -Encoding UTF8 -Value "$Stamp task invoking WSL distro=$Distro path=$WslProjectPath"

try {
    $PreviousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & wsl.exe `
        -d $Distro `
        --cd $WslProjectPath `
        --exec /usr/bin/env `
        "INTERVAL_SECONDS=$IntervalSeconds" `
        "WATCHLIST_ID=$WatchlistId" `
        "NEAR_PCT=$NearPct" `
        "COOLDOWN_MINUTES=$CooldownMinutes" `
        /bin/bash scripts/start_wsl_monitors.sh >> $Stdout 2>> $Stderr
    $ExitCode = $LASTEXITCODE
    $ErrorActionPreference = $PreviousErrorActionPreference
    Add-Content -Path $Stdout -Encoding UTF8 -Value "$(Get-Date -Format o) task finished exit=$ExitCode"
    exit $ExitCode
}
catch {
    if ($null -ne $PreviousErrorActionPreference) {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
    Add-Content -Path $Stderr -Encoding UTF8 -Value "$(Get-Date -Format o) $($_.Exception.Message)"
    throw
}
