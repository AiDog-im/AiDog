'use strict';
// Stable resident Windows executable for the AiDog Desktop shell.
//
// Release assets keep versioned names (aidog-desktop-<ver>-win-x64.exe) so a
// download is unambiguous, but the product that runs every day lives at one
// fixed path per user:
//
//   %LOCALAPPDATA%\Programs\AiDog Desktop\AiDogDesktop.exe
//
// A versioned download acts as an installer/launcher: the first launch copies
// it into the stable path (newer version wins; an older download never
// downgrades an installed newer resident), then relaunches the stable exe.
// Self-update replaces the stable exe only, so shortcuts, login items and the
// user's mental model stay valid across releases.
//
// Pure Node (fs injected) so every decision is testable without Electron.

const path = require('path');
const selfupdate = require('./selfupdate.js');

const RESIDENT_NAME = 'AiDogDesktop.exe';
const VERSION_FILE = 'version.txt';

function normalize(p) {
  return String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
}

function pathsFor({ platform, env, home }) {
  if (platform !== 'win32') {
    return { dir: '', exe: '', version: '', platform };
  }
  const e = env || {};
  const W = path.win32;
  const local = e.LOCALAPPDATA || W.join(home || e.USERPROFILE || '', 'AppData', 'Local');
  const dir = W.join(local, 'Programs', 'AiDog Desktop');
  return {
    platform,
    dir,
    exe: W.join(dir, RESIDENT_NAME),
    version: W.join(dir, VERSION_FILE),
  };
}

function readVersion(paths, fs) {
  try {
    return String(fs.readFileSync(paths.version, 'utf8') || '').trim();
  } catch {
    return '';
  }
}

function writeVersion(paths, version, fs) {
  try {
    fs.mkdirSync(paths.dir, { recursive: true });
    fs.writeFileSync(paths.version, String(version || '').trim() + '\n', 'utf8');
    return true;
  } catch {
    return false;
  }
}

function sourceExe({ portableFile, execPath }) {
  return String(portableFile || execPath || '').trim();
}

function planBootstrap({ platform, isPackaged, version, portableFile, execPath,
  paths, fs }) {
  if (platform !== 'win32' || !isPackaged) {
    return { action: 'run-here', reason: 'not-windows-packaged' };
  }
  if (!paths || !paths.exe) {
    return { action: 'run-here', reason: 'no-resident-path' };
  }
  const src = sourceExe({ portableFile, execPath });
  if (!src) return { action: 'run-here', reason: 'no-source-exe' };
  if (normalize(src) === normalize(paths.exe)) {
    return { action: 'run-here', reason: 'already-resident', syncVersion: true };
  }
  let exists = false;
  try { exists = !!fs.existsSync(paths.exe); } catch { exists = false; }
  const installed = exists ? readVersion(paths, fs) : '';
  if (!exists || selfupdate.newer(version, installed)) {
    return {
      action: 'install-and-restart',
      source: src,
      target: paths.exe,
      version: String(version || '').trim(),
    };
  }
  return { action: 'restart-resident', target: paths.exe, installed };
}

function installResident({ source, paths, version, fs }) {
  if (!source) throw new Error('no source executable');
  fs.mkdirSync(paths.dir, { recursive: true });
  const stamp = `${process.pid || 0}-${Date.now()}`;
  const tmp = `${paths.exe}.new-${stamp}`;
  const old = `${paths.exe}.old-${stamp}`;
  try {
    fs.copyFileSync(source, tmp);
  } catch (err) {
    throw new Error(`copy failed: ${err && err.message ? err.message : err}`);
  }
  let hadOld = false;
  try {
    if (fs.existsSync(paths.exe)) {
      fs.renameSync(paths.exe, old);
      hadOld = true;
    }
    fs.renameSync(tmp, paths.exe);
  } catch (err) {
    try { if (fs.existsSync(tmp)) fs.unlinkSync(tmp); } catch { /* best effort */ }
    if (hadOld) {
      try { fs.renameSync(old, paths.exe); } catch { /* leave backup */ }
    }
    throw new Error(`install failed: ${err && err.message ? err.message : err}`);
  }
  try { if (hadOld) fs.unlinkSync(old); } catch { /* best effort */ }
  writeVersion(paths, version, fs);
  return { exe: paths.exe, version: String(version || '').trim() };
}

module.exports = {
  RESIDENT_NAME,
  VERSION_FILE,
  normalize,
  pathsFor,
  readVersion,
  writeVersion,
  sourceExe,
  planBootstrap,
  installResident,
};
