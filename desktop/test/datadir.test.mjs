'use strict';
import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const {
  readHistory, rememberDir, dataSummary, previousDataDir, sameDir, isInstallDir,
} = require('../datadir.js');

function fakeFs({ files = {}, dirs = {}, sessions = {} } = {}) {
  const store = new Map(Object.entries(files));
  const dirSet = new Set(Object.keys(dirs).concat(Object.keys(sessions)));
  return {
    store,
    mkdirSync() {},
    renameSync(a, b) {
      store.set(path.posix.normalize(b), store.get(path.posix.normalize(a)));
      store.delete(path.posix.normalize(a));
    },
    writeFileSync(p, data) { store.set(String(p), String(data)); },
    readFileSync(p) {
      const v = store.get(String(p));
      if (v === undefined) throw new Error('enoent');
      return v;
    },
    existsSync(p) {
      const s = String(p);
      if (store.has(s) || dirSet.has(s)) return true;
      for (const d of dirSet) {
        if (d.startsWith(s + '/')) return true;
      }
      return false;
    },
    statSync(p) {
      if (!store.has(String(p))) throw new Error('enoent');
      return { size: String(store.get(String(p))).length };
    },
    readdirSync(p) {
      const pre = String(p) + '/';
      const out = [];
      for (const d of dirSet) {
        if (d.startsWith(pre)) out.push(d.slice(pre.length).split('/')[0]);
      }
      return out;
    },
  };
}

test('history remembers distinct dirs, newest first, bounded to five', () => {
  const fsFake = fakeFs();
  for (let i = 0; i < 7; i += 1) rememberDir('/u', `/repo-${i}`, fsFake);
  const h = readHistory('/u', fsFake);
  assert.equal(h.length, 5);
  assert.equal(h[0], '/repo-6');
  // same dir (case/separator variant) moves to the front without duplicating
  rememberDir('/u', '/REPO-3/', fsFake);
  const h2 = readHistory('/u', fsFake);
  assert.equal(h2.length, 5);
  assert.equal(h2[0], '/REPO-3/');
  assert.equal(h2.filter((d) => sameDir(d, '/repo-3')).length, 1);
});

test('history tolerates a corrupt or absent file', () => {
  const fsFake = fakeFs();
  assert.deepEqual(readHistory('/u', fsFake), []);
  fsFake.store.set('/u/data-dirs.json', '{not json');
  assert.deepEqual(readHistory('/u', fsFake), []);
  fsFake.store.set('/u/data-dirs.json', JSON.stringify({ dirs: ['', 4, '/ok'] }));
  assert.deepEqual(readHistory('/u', fsFake), ['/ok']);
});

test('dataSummary counts sessions and secrets but not a bare settings file', () => {
  const fsFake = fakeFs({
    dirs: {
      '/a/web/server.py': 1,
      '/a/web/settings.json': 1,
      '/b/web/server.py': 1,
      '/b/web/settings.json': 1,
      '/b/secrets.env': 1,
      '/c/web/server.py': 1,
      '/c/data/mycore_service/sessions/web.jsonl': 1,
      '/c/data/mycore_service/sessions/archive/old.jsonl': 1,
    },
  });
  fsFake.store.set('/b/secrets.env', 'WEB_TOKEN=x\n');
  fsFake.store.set('/c/data/mycore_service/sessions/web.jsonl', '{}');
  const a = dataSummary('/a', fsFake);
  const b = dataSummary('/b', fsFake);
  const c = dataSummary('/c', fsFake);
  assert.equal(a.hasData, false);
  assert.equal(b.secrets, true);
  assert.equal(b.hasData, true);
  assert.equal(c.sessions, 1, 'only root-level .jsonl files count');
  assert.equal(c.hasData, true);
});

test('previousDataDir points at an earlier data-bearing folder, skipping empty ones', () => {
  const fsFake = fakeFs({
    dirs: {
      '/old/web/server.py': 1,
      '/old/secrets.env': 1,
      '/old/data/mycore_service/sessions/web.jsonl': 1,
      '/empty/web/server.py': 1,
      '/new/web/server.py': 1,
    },
  });
  fsFake.store.set('/old/secrets.env', 'WEB_TOKEN=x\n');
  fsFake.store.set('/old/data/mycore_service/sessions/web.jsonl', '{}');
  // newest first: /empty has no data so it is skipped; /old has data
  fsFake.store.set('/u/data-dirs.json',
    JSON.stringify({ dirs: ['/empty', '/old', '/new'] }));
  assert.equal(previousDataDir('/new', '/u', fsFake), '/old');
  // current is the data dir itself -> no OTHER data-bearing folder remains
  assert.equal(previousDataDir('/old', '/u', fsFake), '');
  assert.equal(isInstallDir('/new', fsFake), true);
  assert.equal(isInstallDir('/missing', fsFake), false);
});
