'use strict';
// Product-folder data guard (v0.5.218).
//
// The Desktop is a client: it remembers which product folder it follows, and
// all console data (settings, secrets, chat sessions) lives inside that
// folder. A machine with two product folders can silently look empty after
// switching folders. This module remembers folders this window has attached
// to successfully and reports one that still holds data, so the shell can
// tell the person where their data stayed. Pure Node (fs injected) for tests.

const path = require('path');

const HISTORY_FILE = 'data-dirs.json';
const MAX_ENTRIES = 5;

function normDir(p) {
  const s = String(p || '').trim();
  if (!s) return '';
  return path.resolve(s).replace(/[\\/]+$/, '').toLowerCase();
}

function sameDir(a, b) {
  const na = normDir(a), nb = normDir(b);
  return !!na && na === nb;
}

function readHistory(userData, fsLike) {
  const f = fsLike || require('fs');
  try {
    const raw = f.readFileSync(path.join(userData, HISTORY_FILE), 'utf8');
    const doc = JSON.parse(raw);
    const list = Array.isArray(doc && doc.dirs) ? doc.dirs : [];
    return list.filter((d) => typeof d === 'string' && d.trim());
  } catch (e) {
    return [];
  }
}

function writeHistory(userData, dirs, fsLike) {
  const f = fsLike || require('fs');
  try {
    f.mkdirSync(userData, { recursive: true });
    const tmp = path.join(userData, HISTORY_FILE + '.new');
    f.writeFileSync(tmp, JSON.stringify({ dirs }), 'utf8');
    f.renameSync(tmp, path.join(userData, HISTORY_FILE));
    return true;
  } catch (e) {
    return false;
  }
}

function rememberDir(userData, dir, fsLike) {
  if (!dir) return false;
  const f = fsLike || require('fs');
  const keep = readHistory(userData, f).filter((d) => !sameDir(d, dir));
  keep.unshift(String(dir));
  return writeHistory(userData, keep.slice(0, MAX_ENTRIES), f);
}

function countSessionFiles(dir, fsLike) {
  const f = fsLike || require('fs');
  const sdir = path.join(dir, 'data', 'mycore_service', 'sessions');
  try {
    const names = f.readdirSync(sdir);
    let n = 0;
    for (const name of names) {
      if (String(name).endsWith('.jsonl')) n += 1;
    }
    return n;
  } catch (e) {
    return 0;
  }
}

/** What console data a product folder visibly holds (filenames/counts only). */
function dataSummary(dir, fsLike) {
  const f = fsLike || require('fs');
  if (!dir) return { settings: false, secrets: false, sessions: 0, hasData: false };
  const exists = (p) => {
    try { return !!f.existsSync(p); } catch (e) { return false; }
  };
  const settings = exists(path.join(dir, 'web', 'settings.json'));
  let secrets = false;
  try {
    const st = f.statSync(path.join(dir, 'secrets.env'));
    secrets = !!st && (st.size === undefined || Number(st.size) > 0);
  } catch (e) {
    secrets = false;
  }
  const sessions = countSessionFiles(dir, f);
  return { settings, secrets, sessions, hasData: secrets || sessions > 0 };
}

/**
 * Find another remembered folder that still holds console data and differs
 * from the folder about to be used. Returns '' when there is nothing to warn
 * about. `currentDir` may be empty (e.g. no console answered).
 */
function previousDataDir(currentDir, userData, fsLike) {
  const f = fsLike || require('fs');
  const list = readHistory(userData, f);
  for (const dir of list) {
    if (!dir || sameDir(dir, currentDir)) continue;
    if (!isInstallDir(dir, f)) continue;
    if (dataSummary(dir, f).hasData) return dir;
  }
  return '';
}

function isInstallDir(dir, fsLike) {
  const f = fsLike || require('fs');
  try {
    return !!f.existsSync(path.join(dir, 'web', 'server.py'));
  } catch (e) {
    return false;
  }
}

module.exports = {
  HISTORY_FILE,
  normDir,
  sameDir,
  readHistory,
  rememberDir,
  dataSummary,
  previousDataDir,
  isInstallDir,
};
