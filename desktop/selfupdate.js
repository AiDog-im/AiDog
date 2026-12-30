'use strict';
// Self-update decisions for the AiDog Desktop shell (car VOICE-5).
//
// The product folder upgrades itself (stage -> activate); the Electron shell
// around it has its own artifact per OS/arch. This module is pure Node so
// every decision (which artifact, whether an update is newer, which swap
// script is written) can be tested without Electron or a network.
//
// Two swap scripts exist because Windows locks a running .exe while macOS can
// move a running .app aside: both wait for THIS process to exit, replace the
// installed artifact at its own path, and relaunch it once.

const path = require('path');

function semver(v) {
  const parts = String(v || '').replace(/^v/, '').match(/\d+/g) || [];
  return parts.slice(0, 3).map((n) => Number(n));
}

function newer(a, b) {
  const x = semver(a), y = semver(b);
  for (let i = 0; i < 3; i += 1) {
    const p = x[i] || 0, q = y[i] || 0;
    if (p !== q) return p > q;
  }
  return false;
}

function needsShellUpdate(current, latest) {
  if (!latest) return false;
  return newer(latest, current);
}

// The published Desktop shell artifacts (electron-builder artifactName):
//   win portable: aidog-desktop-<v>-win-x64.exe
//   mac arm64:    aidog-desktop-<v>-mac-arm64.zip
//   mac x64:      aidog-desktop-<v>-mac-x64.zip
function shellAsset(platform, arch, version) {
  const v = String(version || '').trim();
  if (!v) return '';
  if (platform === 'win32' && arch === 'x64') {
    return `aidog-desktop-${v}-win-x64.exe`;
  }
  if (platform === 'darwin') {
    const a = arch === 'arm64' ? 'arm64' : 'x64';
    return `aidog-desktop-${v}-mac-${a}.zip`;
  }
  return '';
}

function shellDownloadUrls(asset, version) {
  const slug = 'AiDog-im/AiDog';
  const urls = [];
  if (version) {
    urls.push(`https://github.com/${slug}/releases/download/v${version}/${asset}`);
  }
  urls.push(`https://github.com/${slug}/releases/latest/download/${asset}`);
  return urls;
}

// /Users/mac/Applications/AiDog Desktop.app/Contents/MacOS/AiDog Desktop
// -> /Users/mac/Applications/AiDog Desktop.app
function bundlePathFromExec(execPath) {
  return path.dirname(path.dirname(path.dirname(String(execPath || ''))));
}

function shQuote(s) {
  return "'" + String(s == null ? '' : s).replace(/'/g, "'\\''") + "'";
}

function psQuote(s) {
  return "'" + String(s == null ? '' : s).replace(/'/g, "''") + "'";
}

function macHelperScript({ pid, target, newApp }) {
  const q = shQuote;
  return `#!/bin/sh
# AiDog Desktop self-update helper (written by the running app)
PID=${Number(pid) || 0}
TARGET=${q(target)}
NEW=${q(newApp)}
BACKUP="\${TARGET}.aidog-old-$$"
i=0
while [ "$i" -lt 300 ]; do
  if ! kill -0 "$PID" 2>/dev/null; then break; fi
  sleep 0.2
  i=$((i + 1))
done
sleep 0.6
if mv "$TARGET" "$BACKUP" 2>/dev/null; then
  if ditto "$NEW" "$TARGET" 2>/dev/null; then
    xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null || true
    rm -rf "$BACKUP"
    open -n "$TARGET" >/dev/null 2>&1 || true
    rm -rf "$NEW"
    exit 0
  fi
  mv "$BACKUP" "$TARGET" 2>/dev/null || true
fi
# Fallback when the original bundle is not writable (e.g. a locked /Applications)
mkdir -p "$HOME/Applications" 2>/dev/null || true
FALLBACK="$HOME/Applications/AiDog Desktop.app"
rm -rf "$FALLBACK" 2>/dev/null || true
if ditto "$NEW" "$FALLBACK" 2>/dev/null; then
  xattr -dr com.apple.quarantine "$FALLBACK" 2>/dev/null || true
  open -n "$FALLBACK" >/dev/null 2>&1 || true
  rm -rf "$NEW"
  exit 0
fi
exit 1
`;
}

function winHelperScript({ pid, target, newExe, versionFile, version }) {
  const q = psQuote;
  const writeVer = (versionFile && version)
    ? `Set-Content -LiteralPath ${q(versionFile)} -Value ${q(version)} -NoNewline -ErrorAction SilentlyContinue\n`
    : '';
  return `$ErrorActionPreference = 'SilentlyContinue'
$log = "$env:TEMP\\aidog-shell-update.log"
"started pid=${Number(pid) || 0} target=${q(target)}" | Add-Content -LiteralPath $log
$oldPid = ${Number(pid) || 0}
try { Wait-Process -Id $oldPid -Timeout 60 -ErrorAction SilentlyContinue } catch {}
for ($i = 0; $i -lt 240; $i++) {
  if (-not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) { break }
  Start-Sleep -Milliseconds 250
}
Start-Sleep -Milliseconds 900
$target = ${q(target)}
$new = ${q(newExe)}
$backup = "$target.aidog-old"
for ($i = 0; $i -lt 20; $i++) {
  if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Force -Recurse }
  try { Move-Item -LiteralPath $target -Destination $backup -Force -ErrorAction Stop; break } catch { Start-Sleep -Milliseconds 300 }
}
if (-not (Test-Path -LiteralPath $backup)) { "move-old-failed" | Add-Content -LiteralPath $log; exit 1 }
$moved = $false
for ($i = 0; $i -lt 20; $i++) {
  try { Move-Item -LiteralPath $new -Destination $target -Force -ErrorAction Stop; $moved = $true; break } catch { Start-Sleep -Milliseconds 300 }
}
if (-not $moved) {
  try { Move-Item -LiteralPath $backup -Destination $target -Force } catch {}
  "move-new-failed" | Add-Content -LiteralPath $log
  exit 1
}
${writeVer}$launched = $false
try {
  Start-Process -FilePath $target -WorkingDirectory (Split-Path -Parent $target) -ErrorAction Stop
  $launched = $true
} catch {
  try {
    & cmd.exe /c start "" "$target"
    $launched = $true
  } catch {}
}
if ($launched) { "launched" | Add-Content -LiteralPath $log } else { "start-failed" | Add-Content -LiteralPath $log }
"done" | Add-Content -LiteralPath $log
Remove-Item -LiteralPath $backup -Force -Recurse
Remove-Item -LiteralPath $PSCommandPath -Force
exit 0
`;
}

module.exports = {
  semver,
  newer,
  needsShellUpdate,
  shellAsset,
  shellDownloadUrls,
  bundlePathFromExec,
  shQuote,
  psQuote,
  macHelperScript,
  winHelperScript,
};
