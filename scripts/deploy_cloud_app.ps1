#Requires -Version 5.1
[CmdletBinding()]
param(
    [Alias("Host", "Server")]
    [string]$EcsHost = "",

    [string]$User = "root",
    [int]$SshPort = 22,
    [string]$RemoteRoot = "/opt/stock-app",
    [string]$IdentityFile = "",
    [string]$ConfigPath = ".cloud_deploy.json",

    [ValidateSet("all", "is_base_stock")]
    [string]$Universe = "all",

    [ValidateRange(1, 10)]
    [int]$Years = 2,

    [string]$ReleaseTag = "",

    [switch]$IncludeCode,
    [string]$CodeTag = "",
    [string]$ImageTag = "",

    [switch]$CodeOnly,
    [switch]$SkipBuildRelease,
    [switch]$Force,
    [switch]$NoHealthCheck,

    [string]$Python = ".venv\Scripts\python.exe",
    [string]$CloudOut = ".cloud_build\stock_app_cloud_latest"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-RepoPath {
    param([Parameter(Mandatory = $true)][string]$Path)
    if ([System.IO.Path]::IsPathRooted($Path)) {
        return $Path
    }
    return (Join-Path $script:RepoRoot $Path)
}

function Resolve-Tool {
    param(
        [string]$PreferredPath,
        [Parameter(Mandatory = $true)][string]$Name
    )
    if ($PreferredPath -and (Test-Path -LiteralPath $PreferredPath)) {
        return (Resolve-Path -LiteralPath $PreferredPath).Path
    }
    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        return $command.Source
    }
    throw "Required command not found: $Name"
}

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @()
    )
    Write-Host "==> $Label"
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE"
    }
}

function Invoke-RemoteScript {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string]$ScriptText,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $quotedArgs = ($Arguments | ForEach-Object { "'" + $_ + "'" }) -join " "
    $remoteCommand = 'tmp=$(mktemp /tmp/stock-app-deploy.XXXXXX); cat > "$tmp"; sed -i ''s/\r$//'' "$tmp"; bash "$tmp" ' + $quotedArgs + '; rc=$?; rm -f "$tmp"; exit $rc'
    Write-Host "==> $Label"
    $ScriptText | & $ssh @sshBase $remote $remoteCommand
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE"
    }
}

function Assert-Tag {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Value
    )
    if ($Value -notmatch '^[0-9A-Za-z_.-]+$') {
        throw "$Name may only contain letters, digits, dot, underscore, and dash: $Value"
    }
}

function Test-ConfigKey {
    param(
        [Parameter(Mandatory = $true)]$Config,
        [Parameter(Mandatory = $true)][string]$Key
    )
    return $Config.PSObject.Properties.Name -contains $Key
}

$script:RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$buildRoot = Join-Path $script:RepoRoot ".cloud_build"
New-Item -ItemType Directory -Force -Path $buildRoot | Out-Null

$configFile = Get-RepoPath $ConfigPath
if (Test-Path -LiteralPath $configFile) {
    $config = Get-Content -LiteralPath $configFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $PSBoundParameters.ContainsKey("EcsHost") -and (Test-ConfigKey $config "EcsHost")) {
        $EcsHost = [string]$config.EcsHost
    }
    if (-not $PSBoundParameters.ContainsKey("User") -and (Test-ConfigKey $config "User")) {
        $User = [string]$config.User
    }
    if (-not $PSBoundParameters.ContainsKey("SshPort") -and (Test-ConfigKey $config "SshPort")) {
        $SshPort = [int]$config.SshPort
    }
    if (-not $PSBoundParameters.ContainsKey("RemoteRoot") -and (Test-ConfigKey $config "RemoteRoot")) {
        $RemoteRoot = [string]$config.RemoteRoot
    }
    if (-not $PSBoundParameters.ContainsKey("IdentityFile") -and (Test-ConfigKey $config "IdentityFile")) {
        $IdentityFile = [string]$config.IdentityFile
    }
    if (-not $PSBoundParameters.ContainsKey("Universe") -and (Test-ConfigKey $config "Universe")) {
        $Universe = [string]$config.Universe
    }
    if (-not $PSBoundParameters.ContainsKey("Years") -and (Test-ConfigKey $config "Years")) {
        $Years = [int]$config.Years
    }
}

if ([string]::IsNullOrWhiteSpace($EcsHost)) {
    throw "EcsHost is required. Pass -Host <ecs-host-or-ip> or create .cloud_deploy.json."
}

if ($RemoteRoot -notmatch '^/[0-9A-Za-z._/-]+$') {
    throw "RemoteRoot must be an absolute Linux path without spaces or shell metacharacters: $RemoteRoot"
}

$pythonPath = Get-RepoPath $Python
if (-not (Test-Path -LiteralPath $pythonPath)) {
    $pythonPath = Resolve-Tool -Name $Python
} else {
    $pythonPath = (Resolve-Path -LiteralPath $pythonPath).Path
}

$windir = $env:WINDIR
$sshPreferred = if ($windir) { Join-Path $windir "System32\OpenSSH\ssh.exe" } else { "" }
$scpPreferred = if ($windir) { Join-Path $windir "System32\OpenSSH\scp.exe" } else { "" }
$tarPreferred = if ($windir) { Join-Path $windir "System32\tar.exe" } else { "" }

$ssh = Resolve-Tool -PreferredPath $sshPreferred -Name "ssh.exe"
$scp = Resolve-Tool -PreferredPath $scpPreferred -Name "scp.exe"
$tar = Resolve-Tool -PreferredPath $tarPreferred -Name "tar.exe"

if (-not [string]::IsNullOrWhiteSpace($IdentityFile)) {
    if ($IdentityFile.StartsWith("~")) {
        $IdentityFile = Join-Path $env:USERPROFILE $IdentityFile.Substring(1).TrimStart("\", "/")
    } elseif (-not [System.IO.Path]::IsPathRooted($IdentityFile)) {
        $IdentityFile = Get-RepoPath $IdentityFile
    }
    if (-not (Test-Path -LiteralPath $IdentityFile)) {
        throw "IdentityFile not found: $IdentityFile"
    }
    $IdentityFile = (Resolve-Path -LiteralPath $IdentityFile).Path
}

Push-Location $script:RepoRoot
try {
    if ($CodeOnly) {
        $IncludeCode = $true
        $SkipBuildRelease = $true
    }

    if (-not $CodeOnly -and -not $SkipBuildRelease) {
        Invoke-Native "Build cropped cloud release" $pythonPath @(
            "scripts\build_cloud_release.py",
            "--universe", $Universe,
            "--years", [string]$Years,
            "--out", $CloudOut
        )
    }

    $cloudOutPath = Get-RepoPath $CloudOut
    $dataArchive = $null
    if (-not $CodeOnly) {
        $manifestPath = Join-Path $cloudOutPath "manifest.json"
        if (-not (Test-Path -LiteralPath $manifestPath)) {
            throw "Manifest not found: $manifestPath. Run without -SkipBuildRelease first."
        }

        $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ([string]::IsNullOrWhiteSpace($ReleaseTag)) {
            $ReleaseTag = ([string]$manifest.latest_date).Replace("-", "")
        }
        Assert-Tag -Name "ReleaseTag" -Value $ReleaseTag
    } elseif (-not [string]::IsNullOrWhiteSpace($ReleaseTag)) {
        Assert-Tag -Name "ReleaseTag" -Value $ReleaseTag
    }

    if ($IncludeCode) {
        if ([string]::IsNullOrWhiteSpace($CodeTag)) {
            $CodeTag = Get-Date -Format "yyyyMMdd_HHmmss"
        }
        Assert-Tag -Name "CodeTag" -Value $CodeTag
        if ([string]::IsNullOrWhiteSpace($ImageTag)) {
            $ImageTag = $CodeTag
        }
        Assert-Tag -Name "ImageTag" -Value $ImageTag
    }

    if (-not $CodeOnly) {
        $dataArchive = Join-Path $buildRoot "stock_app_data_${ReleaseTag}.tar.gz"
        if (Test-Path -LiteralPath $dataArchive) {
            Remove-Item -LiteralPath $dataArchive -Force
        }
        Invoke-Native "Create data archive" $tar @(
            "-C", $cloudOutPath,
            "-czf", $dataArchive,
            "data", "outputs", "manifest.json"
        )
    }

    $codeArchive = $null
    if ($IncludeCode) {
        $codeArchive = Join-Path $buildRoot "stock_app_code_${CodeTag}.tar.gz"
        if (Test-Path -LiteralPath $codeArchive) {
            Remove-Item -LiteralPath $codeArchive -Force
        }
        Invoke-Native "Create code archive" $tar @(
            "-C", $script:RepoRoot,
            "-czf", $codeArchive,
            "Dockerfile",
            "requirements.txt",
            "stock_analysis_app",
            "scripts",
            "src",
            ".dockerignore"
        )
    }

    $remote = "$User@$EcsHost"
    $sshBase = @("-p", [string]$SshPort, "-o", "StrictHostKeyChecking=accept-new")
    $scpBase = @("-P", [string]$SshPort, "-o", "StrictHostKeyChecking=accept-new")
    if (-not [string]::IsNullOrWhiteSpace($IdentityFile)) {
        $sshBase += @("-i", $IdentityFile)
        $scpBase += @("-i", $IdentityFile)
    }
    $remoteIncoming = "${remote}:$RemoteRoot/incoming/"

    Invoke-Native "Ensure remote directories" $ssh ($sshBase + @(
        $remote,
        "mkdir -p '$RemoteRoot/incoming' '$RemoteRoot/releases' '$RemoteRoot/state' '$RemoteRoot/logs'"
    ))

    if (-not $CodeOnly) {
        Invoke-Native "Upload data archive" $scp ($scpBase + @($dataArchive, $remoteIncoming))
    }

    $forceFlag = if ($Force) { "true" } else { "false" }
    $noHealthFlag = if ($NoHealthCheck) { "true" } else { "false" }
    $remoteDataScript = @'
set -euo pipefail
release_tag="$1"
force="$2"
no_health="$3"
app_root="$4"

case "$app_root" in
  /opt/stock-app|/opt/stock-app/*) ;;
  *) echo "Refusing unexpected app root: $app_root" >&2; exit 64 ;;
esac

archive="$app_root/incoming/stock_app_data_${release_tag}.tar.gz"
release_dir="$app_root/releases/$release_tag"
stage_dir="${release_dir}.__stage_$$"
old_dir=""

test -f "$archive"
mkdir -p "$app_root/releases" "$app_root/state" "$app_root/logs"

if [ -e "$release_dir" ]; then
  if [ "$force" != "true" ]; then
    echo "$release_dir already exists. Re-run with -Force to replace it." >&2
    exit 65
  fi
fi

rm -rf "$stage_dir"
mkdir -p "$stage_dir"
tar -xzf "$archive" -C "$stage_dir"
test -f "$stage_dir/manifest.json"
test -d "$stage_dir/data"
test -d "$stage_dir/outputs"

if [ -e "$release_dir" ]; then
  old_dir="${release_dir}.__old_$(date +%Y%m%d%H%M%S)"
  mv "$release_dir" "$old_dir"
fi
mv "$stage_dir" "$release_dir"
ln -sfn "$release_dir" "$app_root/current"
echo "current -> $release_dir"

python3 - "$release_dir/manifest.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as f:
    manifest = json.load(f)
total_mb = manifest.get("total_size_bytes", 0) / 1024 / 1024
print(
    f"manifest latest_date={manifest.get('latest_date')} "
    f"stock_count={manifest.get('stock_count')} total_mb={total_mb:.2f}"
)
PY

if docker ps -a --format '{{.Names}}' | grep -qx stock-app; then
  docker restart stock-app >/dev/null
  echo "stock-app restarted"
  if [ "$no_health" != "true" ]; then
    healthy=false
    for _ in $(seq 1 60); do
      if curl -fsS http://127.0.0.1:8765/api/meta/status; then
        echo
        healthy=true
        break
      fi
      sleep 2
    done
    if [ "$healthy" != "true" ]; then
      echo "health check failed; last container logs:" >&2
      docker logs --tail 80 stock-app >&2 || true
      if [ -n "$old_dir" ] && [ -d "$old_dir" ]; then
        echo "rolling back to previous release" >&2
        rm -rf "$release_dir"
        mv "$old_dir" "$release_dir"
        ln -sfn "$release_dir" "$app_root/current"
        docker restart stock-app >/dev/null || true
      fi
      exit 66
    fi
  fi
else
  echo "stock-app container not found; data release is ready, but app was not restarted"
fi

if [ -n "$old_dir" ] && [ -d "$old_dir" ]; then
  rm -rf "$old_dir"
fi

find "$app_root/releases" -mindepth 1 -maxdepth 1 -type d \
  ! -name "$release_tag" \
  ! -name "$(basename "$release_dir")" \
  -exec rm -rf -- {} +
echo "old data releases cleaned; kept $release_dir"
'@

    if (-not $CodeOnly) {
        Invoke-RemoteScript "Activate data release on ECS" $remoteDataScript @($ReleaseTag, $forceFlag, $noHealthFlag, $RemoteRoot)
    }

    if ($IncludeCode) {
        Invoke-Native "Upload code archive" $scp ($scpBase + @($codeArchive, $remoteIncoming))

        $remoteCodeScript = @'
set -euo pipefail
code_tag="$1"
image_tag="$2"
force="$3"
no_health="$4"
app_root="$5"

case "$app_root" in
  /opt/stock-app|/opt/stock-app/*) ;;
  *) echo "Refusing unexpected app root: $app_root" >&2; exit 64 ;;
esac

archive="$app_root/incoming/stock_app_code_${code_tag}.tar.gz"
app_dir="$app_root/app_$code_tag"

test -f "$archive"
test -d "$app_root/current/data"
test -d "$app_root/current/outputs"

if [ -e "$app_dir" ]; then
  if [ "$force" = "true" ]; then
    rm -rf "$app_dir"
  else
    echo "$app_dir already exists. Re-run with -Force to replace it." >&2
    exit 67
  fi
fi

mkdir -p "$app_dir"
tar -xzf "$archive" -C "$app_dir"
ln -sfn "$app_dir" "$app_root/app_current"
echo "app_current -> $app_dir"

docker build -t "stock-app:$image_tag" "$app_root/app_current"
docker rm -f stock-app >/dev/null 2>&1 || true
docker run -d \
  --name stock-app \
  --restart unless-stopped \
  -p 127.0.0.1:8765:8765 \
  -v "$app_root/current/data:/app/data:ro" \
  -v "$app_root/current/outputs:/app/outputs:ro" \
  -v "$app_root/state:/app/state" \
  --log-opt max-size=20m \
  --log-opt max-file=3 \
  "stock-app:$image_tag" >/dev/null
echo "stock-app container recreated with image stock-app:$image_tag"

if [ "$no_health" != "true" ]; then
  for _ in $(seq 1 60); do
    if curl -fsS http://127.0.0.1:8765/api/meta/status; then
      echo
      break
    fi
    sleep 2
  done
  if ! curl -fsS http://127.0.0.1:8765/api/meta/status >/dev/null; then
    echo "health check failed; last container logs:" >&2
    docker logs --tail 80 stock-app >&2 || true
    exit 68
  fi
fi

find "$app_root" -mindepth 1 -maxdepth 1 -type d -name 'app_*' \
  ! -name "$(basename "$app_dir")" \
  -exec rm -rf -- {} +
docker images stock-app --format '{{.Repository}}:{{.Tag}}' \
  | grep -vx "stock-app:$image_tag" \
  | xargs -r docker rmi >/dev/null 2>&1 || true
echo "old code releases cleaned; kept $app_dir and image stock-app:$image_tag"
'@

        Invoke-RemoteScript "Deploy code and rebuild Docker image on ECS" $remoteCodeScript @($CodeTag, $ImageTag, $forceFlag, $noHealthFlag, $RemoteRoot)
    }

    Write-Host ""
    Write-Host "Deployment complete."
    if (-not $CodeOnly) {
        Write-Host "Release tag : $ReleaseTag"
        Write-Host "Data archive: $dataArchive"
    } else {
        Write-Host "Data release: unchanged"
    }
    if ($IncludeCode) {
        Write-Host "Code tag    : $CodeTag"
        Write-Host "Image tag   : $ImageTag"
    }
    Write-Host "URL         : http://${EcsHost}:7654/"
}
finally {
    Pop-Location
}
