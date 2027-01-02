'use strict';
// Where is the local I'm AiDog install? (Car HUB-7)
//
// The owner's ruling of 2026-12-11 replaced the "the window carries its own
// console" experiment: **the desktop is a client**. One brain, one install;
// the window never ships a second copy of it, because two copies drift, and
// the one inside an installer is the one nobody updates.
//
// This module answers two questions and nothing else:
//   discoverInstall()  -- which folder is the product, if any?
//   consoleCommand()   -- how do we start that folder's console?
//
// Pure Node (no Electron imports) so node --test can drive it with an
// injected fs and a hand-written candidate list.

const path = require('path');
const fs = require('fs');

// A folder is an install when it has the console entry point. VERSION is read
// for the message the window shows, never required to be present.
function isInstall(dir, fsLike) {
  const f = fsLike || fs;
  if (!dir) return false;
  try {
    return f.statSync(path.join(dir, 'web', 'server.py')).isFile();
  } catch {
    return false;
  }
}

function folderVersion(dir, fsLike) {
  const f = fsLike || fs;
  try {
    return String(f.readFileSync(path.join(dir, 'VERSION'), 'utf8')).trim();
  } catch {
    return '';
  }
}

// One level of "aidog-portable-*" folders under a root: the shape a person
// gets from unzipping our own portable download, which is the most likely
// place the product already is on a machine that has never installed it.
function portableChildren(root, fsLike) {
  const f = fsLike || fs;
  try {
    return f
      .readdirSync(root)
      .filter((name) => /^aidog/i.test(name))
      .map((name) => path.join(root, name));
  } catch {
    return [];
  }
}

function joinEnv(env, key) {
  const raw = env && env[key];
  return raw && String(raw).trim() ? String(raw).trim() : '';
}

/**
 * candidateRoots({ env, exeDir, userData, home, platform, fsLike })
 * The ORDER is the contract: an explicit word from the operator beats a
 * remembered folder, which beats a guess, which beats a download folder.
 */
function candidateRoots(opts = {}) {
  const env = opts.env || {};
  const fsLike = opts.fsLike || fs;
  const platform = opts.platform || process.platform;
  const home = opts.home || joinEnv(env, 'USERPROFILE') || joinEnv(env, 'HOME') || '';
  const list = [];

  // 1. the operator said so
  for (const key of ['AIDOG_REPO', 'AIDOG_HOME']) {
    const v = joinEnv(env, key);
    if (v) list.push(v);
  }

  // 2. the folders this window used last time (file picker/install + console cache)
  if (opts.userData) {
    const remembered = readRemembered(opts.userData, fsLike);
    if (remembered) list.push(remembered);
    const cached = readRepoCache(opts.userData, fsLike);
    if (cached) list.push(cached);
  }

  // 2b. the original portable exe location (electron-builder extracts the
  // running app to %TEMP%; these env vars still name where the .exe lives).
  const pExe = joinEnv(env, 'PORTABLE_EXECUTABLE_FILE');
  const pDir = joinEnv(env, 'PORTABLE_EXECUTABLE_DIR') || (pExe ? path.dirname(pExe) : '');
  for (const base of [pDir, opts.exeDir]) {
    if (!base) continue;
    let cur = base;
    for (let i = 0; i < 3; i += 1) {
      list.push(path.join(cur, 'AiDog'));
      list.push(path.join(cur, 'console'));
      list.push(...portableChildren(cur, fsLike));
      list.push(cur);
      const up = path.dirname(cur);
      if (!up || up === cur) break;
      cur = up;
    }
  }

  // 4. the conventional place for a per-user app on this platform
  const localApp = joinEnv(env, 'LOCALAPPDATA');
  if (platform === 'win32' && localApp) {
    list.push(path.join(localApp, 'Programs', 'AiDog'));
    list.push(path.join(localApp, 'Programs', 'AiDog', 'console'));
    list.push(path.join(localApp, 'AiDog'));
    list.push(path.join(localApp, 'AiDog', 'console'));
  }
  if (home) {
    list.push(path.join(home, 'AiDog'));
    list.push(path.join(home, 'aidog'));
    // AiBOX's per-user native macOS install target (and the Linux user dir).
    if (platform === 'darwin') {
      list.push(path.join(home, 'Applications', 'AiDog'));
      list.push(path.join(home, 'Applications', 'AiDog', 'console'));
    }
    if (platform === 'linux') {
      list.push(path.join(home, '.local', 'share', 'AiDog'));
      list.push(path.join(home, '.local', 'share', 'aidog'));
    }
    list.push(...portableChildren(path.join(home, 'Downloads'), fsLike));
  }

  // de-dupe, keep order, drop empties
  const seen = new Set();
  return list.filter((d) => d && !seen.has(d) && seen.add(d));
}

function discoverInstall(opts = {}) {
  const fsLike = opts.fsLike || fs;
  for (const dir of candidateRoots({ ...opts, fsLike })) {
    if (isInstall(dir, fsLike)) {
      return { dir, version: folderVersion(dir, fsLike) };
    }
  }
  return null;
}

/**
 * consoleCommand(dir, { platform, fsLike })
 * - a portable install carries its own interpreter: use it (no PATH needed)
 * - a source install has only web/server.py: the system interpreter runs it
 * Returns { cmd, args, cwd, runtime } where runtime is 'bundled' or 'system'.
 */
function consoleCommand(dir, opts = {}) {
  const f = opts.fsLike || fs;
  const platform = opts.platform || process.platform;
  const exe = platform === 'win32' ? 'python.exe' : 'python3';
  const bundled = platform === 'win32'
    ? path.join(dir, 'runtime', exe)
    : path.join(dir, 'runtime', 'bin', exe);
  let hasBundled = false;
  try {
    hasBundled = f.statSync(bundled).isFile();
  } catch {
    hasBundled = false;
  }
  if (hasBundled) {
    return { cmd: bundled, args: ['server.py'], cwd: path.join(dir, 'web'), runtime: 'bundled' };
  }
  const cmd = platform === 'win32' ? 'python' : 'python3';
  return { cmd, args: ['server.py'], cwd: path.join(dir, 'web'), runtime: 'system' };
}

// The console resolver writes repo-cache.json; discovery kept a second
// memory (install.json). Read both so the two can never disagree.
function readRepoCache(userData, fsLike) {
  const f = fsLike || fs;
  try {
    const parsed = JSON.parse(f.readFileSync(path.join(userData, 'repo-cache.json'), 'utf8'));
    return typeof parsed.repo === 'string' && parsed.repo ? parsed.repo : '';
  } catch {
    return '';
  }
}

// The remembered folder is a convenience, never a promise: a stale one is
// skipped by isInstall() like any other candidate.
function rememberedPath(userData) {
  return path.join(userData, 'install.json');
}

function readRemembered(userData, fsLike) {
  const f = fsLike || fs;
  try {
    const parsed = JSON.parse(f.readFileSync(rememberedPath(userData), 'utf8'));
    return typeof parsed.dir === 'string' && parsed.dir ? parsed.dir : '';
  } catch {
    return '';
  }
}

function rememberInstall(userData, dir, fsLike) {
  const f = fsLike || fs;
  try {
    f.mkdirSync(userData, { recursive: true });
    f.writeFileSync(rememberedPath(userData), JSON.stringify({ dir }), 'utf8');
    return true;
  } catch {
    return false;
  }
}

module.exports = {
  isInstall,
  folderVersion,
  portableChildren,
  candidateRoots,
  discoverInstall,
  consoleCommand,
  rememberedPath,
  readRepoCache,
  readRemembered,
  rememberInstall,
};
