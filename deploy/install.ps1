#requires -Version 5.1
<#
.SYNOPSIS
  Install or upgrade I'm AiDog natively on Windows (no WSL2, no admin rights).

.DESCRIPTION
  Extracts the official portable Windows ZIP into a per-user folder, keeps
  user data (state/, profiles/, data/, secrets.env, web/settings.json,
  *.local) across upgrades, and verifies the bundled console. AiBOX can pass
  the already-downloaded ZIP with -ZipPath and its SHA-256 with -Sha256.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File deploy\install.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File deploy\install.ps1 -Check
  powershell -NoProfile -ExecutionPolicy Bypass -File deploy\install.ps1 -ZipPath "$env:USERPROFILE\.aibox\cache\downloads\<sha256>.zip" -Sha256 <sha256>
#>
[CmdletBinding()]
param(
  [string]$Version = "",
  [string]$InstallDir = "",
  [string]$ZipPath = "",
  [string]$Sha256 = "",
  [string]$DownloadBase = "https://github.com/AiDog-im/AiDog/releases/download",
  [switch]$Check,
  [switch]$NoShortcut,
  [switch]$NoVerify,
  [switch]$Launch
)

$ErrorActionPreference = "Stop"
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
} catch { }

function Write-Step([string]$message) {
  Write-Host ("[aidog-install] " + $message)
}
function Fail([string]$message, [int]$code = 1) {
  [Console]::Error.WriteLine("[aidog-install] ERROR: " + $message)
  exit $code
}
function Resolve-InstallDir([string]$value) {
  if ([string]::IsNullOrWhiteSpace($value)) {
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
      return (Join-Path $env:LOCALAPPDATA "Programs\AiDog")
    }
    return (Join-Path $env:USERPROFILE "AiDog")
  }
  return [System.IO.Path]::GetFullPath($value)
}
function Test-InstallFolder([string]$dir) {
  if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $false }
  $needed = @("VERSION", "Start AiDog.cmd", "launch.py", "runtime\python.exe", "web\server.py")
  foreach ($rel in $needed) {
    if (-not (Test-Path -LiteralPath (Join-Path $dir $rel))) { return $false }
  }
  return $true
}
function Get-InstalledVersion([string]$dir) {
  $f = Join-Path $dir "VERSION"
  if (Test-Path -LiteralPath $f) { return ((Get-Content -LiteralPath $f -Raw).Trim()) }
  return "unknown"
}
function Resolve-Version([string]$value) {
  if (-not [string]::IsNullOrWhiteSpace($value)) { return $value.Trim().TrimStart("v") }
  if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) {
    $local = Join-Path (Split-Path -Parent $PSScriptRoot) "VERSION"
    if (Test-Path -LiteralPath $local) {
      return ((Get-Content -LiteralPath $local -Raw).Trim().TrimStart("v"))
    }
  }
  Write-Step "no -Version given; reading the latest public release"
  $headers = @{ "User-Agent" = "aidog-install-ps1" }
  $doc = Invoke-RestMethod -Uri "https://api.github.com/repos/AiDog-im/AiDog/releases/latest" -Headers $headers -TimeoutSec 30
  if ($null -eq $doc -or [string]::IsNullOrWhiteSpace([string]$doc.tag_name)) {
    Fail "could not resolve the latest release; pass -Version explicitly"
  }
  return ([string]$doc.tag_name).Trim().TrimStart("v")
}
function Copy-PreservedData([string]$oldDir, [string]$newDir) {
  $dirs = @("state", "profiles", "data")
  foreach ($name in $dirs) {
    $src = Join-Path $oldDir $name
    if (Test-Path -LiteralPath $src -PathType Container) {
      $dst = Join-Path $newDir $name
      New-Item -ItemType Directory -Force -Path $dst | Out-Null
      Get-ChildItem -LiteralPath $src -Force -ErrorAction SilentlyContinue | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $dst -Recurse -Force -ErrorAction SilentlyContinue
      }
    }
  }
  $files = @("secrets.env", "web\settings.json")
  foreach ($rel in $files) {
    $src = Join-Path $oldDir $rel
    if (Test-Path -LiteralPath $src -PathType Leaf) {
      $dst = Join-Path $newDir $rel
      $parent = Split-Path -Parent $dst
      if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
      Copy-Item -LiteralPath $src -Destination $dst -Force
    }
  }
  $oldDeploy = Join-Path $oldDir "deploy"
  if (Test-Path -LiteralPath $oldDeploy -PathType Container) {
    $newDeploy = Join-Path $newDir "deploy"
    New-Item -ItemType Directory -Force -Path $newDeploy | Out-Null
    Get-ChildItem -LiteralPath $oldDeploy -Filter "*.local" -File -Force -ErrorAction SilentlyContinue | ForEach-Object {
      Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $newDeploy $_.Name) -Force
    }
  }
  Get-ChildItem -LiteralPath $oldDir -Filter "*.local" -File -Force -ErrorAction SilentlyContinue | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $newDir $_.Name) -Force
  }
}
function Stop-InstalledProcesses([string]$dir) {
  try {
    $prefix = [System.IO.Path]::GetFullPath($dir).TrimEnd("\") + "\"
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
      $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
    }
    foreach ($p in $procs) {
      Write-Step ("stopping running process from the install folder (pid " + $p.ProcessId + ")")
      Stop-Process -Id ([int]$p.ProcessId) -Force -ErrorAction SilentlyContinue
    }
    if ($procs) { Start-Sleep -Milliseconds 600 }
  } catch { }
}
function New-StartMenuShortcut([string]$dir) {
  try {
    $programs = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    New-Item -ItemType Directory -Force -Path $programs | Out-Null
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut((Join-Path $programs "AiDog.lnk"))
    $lnk.TargetPath = Join-Path $dir "Start AiDog.cmd"
    $lnk.WorkingDirectory = $dir
    $lnk.Description = "I'm AiDog"
    $lnk.Save()
    Write-Step "Start Menu shortcut created"
  } catch {
    Write-Step "could not create Start Menu shortcut (not fatal)"
  }
}

$target = Resolve-InstallDir $InstallDir

if ($Check) {
  if (Test-InstallFolder $target) {
    $current = Get-InstalledVersion $target
    Write-Host ("AIDOG_INSTALL_CHECK ok=true version=" + $current + " path=" + $target)
    exit 0
  }
  Write-Host ("AIDOG_INSTALL_CHECK ok=false path=" + $target)
  exit 1
}

if ([string]::IsNullOrWhiteSpace($Version)) { $Version = Resolve-Version $Version }
if (-not [string]::IsNullOrWhiteSpace($Sha256)) { $Sha256 = $Sha256.Trim().ToLowerInvariant() }

$downloaded = $false
$zip = $ZipPath
if ([string]::IsNullOrWhiteSpace($zip)) {
  if (-not [string]::IsNullOrWhiteSpace($Sha256)) {
    $cacheRoot = $env:AIBOX_CACHE_DIR
    if ([string]::IsNullOrWhiteSpace($cacheRoot)) {
      $cacheRoot = Join-Path $env:USERPROFILE ".aibox\cache\downloads"
    }
    $cached = Join-Path $cacheRoot ($Sha256 + ".zip")
    if (Test-Path -LiteralPath $cached -PathType Leaf) {
      $zip = $cached
      Write-Step "using cached release archive from AiBOX cache"
    }
  }
  if ([string]::IsNullOrWhiteSpace($zip)) {
    $url = $DownloadBase.TrimEnd("/") + "/v" + $Version + "/aidog-portable-windows.zip"
    $zip = Join-Path $env:TEMP ("aidog-portable-windows-" + $Version + ".zip")
    Write-Step ("downloading " + $url)
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip -TimeoutSec 600
    $downloaded = $true
  }
}
if (-not (Test-Path -LiteralPath $zip -PathType Leaf)) { Fail ("archive not found: " + $zip) }
if (-not [string]::IsNullOrWhiteSpace($Sha256)) {
  $actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($actual -ne $Sha256) { Fail ("SHA-256 mismatch: expected " + $Sha256 + " got " + $actual) }
  Write-Step "archive SHA-256 verified"
}

$parent = Split-Path -Parent $target
if (-not [string]::IsNullOrWhiteSpace($parent)) {
  New-Item -ItemType Directory -Force -Path $parent | Out-Null
}
$stage = Join-Path $parent (".aidog-stage-" + [guid]::NewGuid().ToString("N"))
$backup = Join-Path $parent (".aidog-backup-" + [guid]::NewGuid().ToString("N"))
try {
  New-Item -ItemType Directory -Force -Path $stage | Out-Null
  Write-Step "extracting release archive"
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $stage)
  $root = $null
  if (Test-Path -LiteralPath (Join-Path $stage "VERSION")) {
    $root = $stage
  } else {
    $dirs = Get-ChildItem -LiteralPath $stage -Directory | Where-Object {
      Test-Path -LiteralPath (Join-Path $_.FullName "VERSION")
    }
    if ($dirs) { $root = @($dirs)[0].FullName }
  }
  if ([string]::IsNullOrWhiteSpace($root)) { Fail "archive does not contain an AiDog portable folder" }
  if (-not (Test-InstallFolder $root)) { Fail "archive is missing required portable files" }
  $newVersion = Get-InstalledVersion $root
  if (-not [string]::IsNullOrWhiteSpace($Version) -and $newVersion -ne $Version) {
    Fail ("archive version " + $newVersion + " does not match requested " + $Version)
  }
  $hadOld = Test-Path -LiteralPath $target -PathType Container
  if ($hadOld) {
    Stop-InstalledProcesses $target
    Copy-PreservedData $target $root
    Write-Step "preserving existing user data"
    Move-Item -LiteralPath $target -Destination $backup
  }
  try {
    Move-Item -LiteralPath $root -Destination $target
  } catch {
    if ($hadOld -and (Test-Path -LiteralPath $backup)) {
      Move-Item -LiteralPath $backup -Destination $target -ErrorAction SilentlyContinue
    }
    Fail ("could not activate the new install folder: " + $_.Exception.Message)
  }
  if (Test-Path -LiteralPath $backup) {
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
  }
  if (-not $NoShortcut) { New-StartMenuShortcut $target }
  if (-not $NoVerify) {
    Write-Step "verifying the bundled console"
    $py = Join-Path $target "runtime\python.exe"
    $launcherPy = Join-Path $target "launch.py"
    $verify = Start-Process -FilePath $py -ArgumentList @($launcherPy, "--check", "--no-browser") -WorkingDirectory $target -Wait -PassThru -WindowStyle Hidden
    if ($verify.ExitCode -ne 0) {
      Fail ("console self-check failed with exit code " + $verify.ExitCode + "; see " + (Join-Path $target "state\console.log"))
    }
  }
  Write-Host ("AIDOG_INSTALL_OK version=" + $newVersion + " path=" + $target)
  Write-Host ("AIDOG_INSTALL_NEXT run: " + (Join-Path $target "Start AiDog.cmd"))
  if ($Launch) {
    Start-Process -FilePath "cmd.exe" -ArgumentList @("/c", ('"' + (Join-Path $target "Start AiDog.cmd") + '"')) -WorkingDirectory $target | Out-Null
  }
  exit 0
} finally {
  if (Test-Path -LiteralPath $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
  }
  if ($downloaded -and (Test-Path -LiteralPath $zip)) {
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
  }
}
