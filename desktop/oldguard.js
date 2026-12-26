'use strict';
// Legacy Desktop guard + managed artifact cleanup (v0.5.214).
//
// AiDog Desktop builds before 0.5.213 never called Electron's single-instance
// lock, so launching an old downloaded exe or an old backup .app while the
// current app runs could still grow a second tray. The current app polls for
// those legacy processes and stops them (only exact AiDog Desktop legacy
// artifacts below 0.5.213 — never another process), and cleans only its own
// known backup folders. Pure logic with injected fs/runner so every rule is
// testable without Electron.

const path = require('path');
const selfupdate = require('./selfupdate.js');

const LOCK_VERSION = '0.5.213';
const LEGACY_ASSET_RE = /^aidog-desktop-(\d+\.\d+\.\d+)-win-x64\.exe$/i;
const BACKUP_APP_RE = /^AiDog Desktop-(\d+\.\d+\.\d+)-backup\.app$/;

function versionTuple(v) {
  const m = String(v || '').replace(/^v/, '').match(/\d+/g);
  if (!m || m.length < 3) return null;
  return m.slice(0, 3).map(Number);
}

function isLegacy(version) {
  const t = versionTuple(version);
  if (!t) return false;
  return selfupdate.newer(LOCK_VERSION, t.join('.'));
}

function assetVersion(name) {
  const m = LEGACY_ASSET_RE.exec(String(name || ''));
  return m ? m[1] : '';
}

function parsePsJson(text) {
  const raw = String(text || '').trim();
  if (!raw) return [];
  let doc;
  try { doc = JSON.parse(raw); } catch { return []; }
  const list = Array.isArray(doc) ? doc : [doc];
  const out = [];
  for (const row of list) {
    if (!row || typeof row !== 'object') continue;
    const pid = Number(row.ProcessId != null ? row.ProcessId : row.processId);
    if (!Number.isInteger(pid) || pid <= 0) continue;
    out.push({
      pid,
      name: String(row.Name || row.name || ''),
      command: String(row.CommandLine || row.commandLine || ''),
    });
  }
  return out;
}

function legacyWindowsTargets(rows, selfPid) {
  const out = [];
  for (const row of rows || []) {
    if (!row || row.pid === selfPid) continue;
    const ver = assetVersion(row.name);
    if (!ver || !isLegacy(ver)) continue;
    out.push({ pid: row.pid, name: row.name, version: ver, kind: 'win-legacy-asset' });
  }
  return out;
}

function parsePsOutput(text) {
  const rows = [];
  for (const line of String(text || '').split(/\r?\n/)) {
    const m = /^\s*(\d+)\s+(.*)$/.exec(line);
    if (!m) continue;
    const pid = Number(m[1]);
    if (!Number.isInteger(pid) || pid <= 0) continue;
    rows.push({ pid, command: m[2].trim() });
  }
  return rows;
}

/** Extract the .app bundle path from a macOS process command line. */
function macBundleFromCommand(command) {
  const m = /^(.*?\.app)\/Contents\/MacOS\//.exec(String(command || ''));
  return m ? m[1] : '';
}

function plistVersion(text) {
  const raw = String(text || '');
  const m = /<key>\s*CFBundleShortVersionString\s*<\/key>\s*<string>\s*([^<\s]+)\s*<\/string>/i.exec(raw);
  return m ? m[1].trim() : '';
}

function legacyMacTargets(rows, versionsByBundle, selfPid) {
  const out = [];
  const seen = new Set();
  for (const row of rows || []) {
    if (!row || row.pid === selfPid || seen.has(row.pid)) continue;
    const bundle = macBundleFromCommand(row.command);
    if (!bundle) continue;
    const ver = versionsByBundle && versionsByBundle[bundle];
    if (!ver || !isLegacy(ver)) continue;
    if (!/AiDog Desktop\.app$/i.test(bundle) && !backupAppVersion(path.basename(bundle))) {
      // Any bundle whose executable is named AiDog Desktop but whose version
      // is a legacy release is still our old product; kill only that pid.
      if (!/\/MacOS\/AiDog Desktop(?:\s|$)/.test(row.command)) continue;
    }
    seen.add(row.pid);
    out.push({ pid: row.pid, bundle, version: ver, kind: 'mac-legacy-bundle' });
  }
  return out;
}

function backupAppVersion(name) {
  const m = BACKUP_APP_RE.exec(String(name || ''));
  return m ? m[1] : '';
}

function cleanupArtifacts({ platform, home, localAppData, fs }) {
  const removed = [];
  if (!fs) return removed;
  const rm = (p) => {
    try {
      fs.rmSync(p, { recursive: true, force: true });
      removed.push(p);
    } catch { /* best effort */ }
  };
  if (platform === 'darwin' && home) {
    const apps = path.join(String(home), 'Applications');
    let names = [];
    try { names = fs.readdirSync(apps); } catch { names = []; }
    for (const name of names) {
      const ver = backupAppVersion(name);
      if (!ver || !isLegacy(ver)) continue;
      rm(path.join(apps, name));
    }
  }
  if (platform === 'win32' && localAppData) {
    const dir = path.join(String(localAppData), 'Programs', 'AiDog Desktop');
    let names = [];
    try { names = fs.readdirSync(dir); } catch { names = []; }
    for (const name of names) {
      if (/^AiDogDesktop\.exe\.(old|new)-/i.test(name)) rm(path.join(dir, name));
    }
  }
  return removed;
}

module.exports = {
  LOCK_VERSION,
  LEGACY_ASSET_RE,
  BACKUP_APP_RE,
  versionTuple,
  isLegacy,
  assetVersion,
  parsePsJson,
  legacyWindowsTargets,
  parsePsOutput,
  macBundleFromCommand,
  plistVersion,
  legacyMacTargets,
  backupAppVersion,
  cleanupArtifacts,
};
