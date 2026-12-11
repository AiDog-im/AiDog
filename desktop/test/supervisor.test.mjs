import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { EventEmitter } from 'node:events';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { ensureConsole, stopSpawned, verifyConsole, readWebToken } = require('../supervisor.js');
const crypto = require('node:crypto');

// ---- fakes -------------------------------------------------------------

// fetch fake: healthy only after `healthyAfter` total calls (>=1 means first
// call is unhealthy). Call count shared via the returned handle.
function makeFetch({ healthyAfter = 1, ok = true } = {}) {
  const state = { calls: 0 };
  const fn = async () => {
    state.calls += 1;
    return { ok: state.calls >= healthyAfter && ok, status: 200 };
  };
  return { fn, state };
}

function makeChild() {
  const child = new EventEmitter();
  child.killed = false;
  child.kill = () => {
    child.killed = true;
    return true;
  };
  return child;
}

function makeSpawn() {
  const state = { calls: [] };
  const fn = (cmd, args, opts) => {
    const child = makeChild();
    state.calls.push({ cmd, args, opts, child });
    return child;
  };
  return { fn, state };
}

const silent = () => {};
const BASE = 'http://127.0.0.1:18790';

// ---- attach ------------------------------------------------------------

test('probe healthy -> attached (no spawn)', async () => {
  const fetchFake = makeFetch({ healthyAfter: 1 });
  const spawnFake = makeSpawn();
  const res = await ensureConsole({
    repo: '/some/repo',
    base: BASE,
    fetchImpl: fetchFake.fn,
    spawnImpl: spawnFake.fn,
    logger: silent,
  });
  assert.equal(res.mode, 'attached');
  assert.equal(res.base, BASE);
  assert.equal(spawnFake.state.calls.length, 0);
  assert.equal(res.child, undefined);
});

test('probe healthy hits GET {base}/api/health', async () => {
  const seen = [];
  const fetchFake = makeFetch({ healthyAfter: 1 });
  const spy = async (url, init) => {
    seen.push({ url, method: init && init.method });
    return fetchFake.fn(url, init);
  };
  await ensureConsole({
    repo: '/some/repo',
    base: BASE,
    fetchImpl: spy,
    spawnImpl: makeSpawn().fn,
    logger: silent,
  });
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, `${BASE}/api/health`);
  assert.equal(seen[0].method, 'GET');
});

// ---- win32 attach-only (car J) ----------------------------------------

test('win32: healthy console still attaches; down console fails fast, never spawns', async () => {
  // healthy -> the platform gate must not shadow the attach path
  const up = makeFetch({ healthyAfter: 1 });
  const upSpawn = makeSpawn();
  const attached = await ensureConsole({
    repo: '/some/repo',
    base: BASE,
    platform: 'win32',
    fetchImpl: up.fn,
    spawnImpl: upSpawn.fn,
    logger: silent,
  });
  assert.equal(attached.mode, 'attached');
  assert.equal(upSpawn.state.calls.length, 0);

  // down -> honest attach-only error before any spawn or 10s poll
  const down = makeFetch({ healthyAfter: Infinity });
  const downSpawn = makeSpawn();
  await assert.rejects(
    () => ensureConsole({
      repo: '/some/repo',
      base: BASE,
      platform: 'win32',
      fetchImpl: down.fn,
      spawnImpl: downSpawn.fn,
      logger: silent,
    }),
    /only attaches/
  );
  assert.equal(downSpawn.state.calls.length, 0);
  assert.equal(down.state.calls, 1); // one probe, then the honest throw
});

// ---- spawn -------------------------------------------------------------

test('probe unhealthy -> spawn python3 server.py in {repo}/web, then healthy', async () => {
  const fetchFake = makeFetch({ healthyAfter: 4 }); // 3 failures then OK
  const spawnFake = makeSpawn();
  const res = await ensureConsole({
    repo: '/some/repo',
    base: BASE,
    platform: 'linux',           // car J: spawn legs are platform-explicit
    env: { AIDOG_WEB_PORT: '18790' },
    fetchImpl: fetchFake.fn,
    spawnImpl: spawnFake.fn,
    logger: silent,
    readyIntervalMs: 5,
  });
  assert.equal(res.mode, 'spawned');
  assert.equal(res.base, BASE);
  assert.equal(spawnFake.state.calls.length, 1);
  const call = spawnFake.state.calls[0];
  assert.equal(call.cmd, 'python3');
  assert.deepEqual(call.args, ['server.py']);
  assert.equal(call.opts.cwd, require('node:path').join('/some/repo', 'web'));
  assert.equal(call.opts.env.AIDOG_WEB_PORT, '18790');
  assert.equal(res.child, call.child);
  assert.equal(fetchFake.state.calls, 4);
});

test('base port derives from AIDOG_WEB_PORT when no base override', async () => {
  const fetchFake = makeFetch({ healthyAfter: 1 });
  const seen = [];
  const spy = async (url, init) => {
    seen.push(url);
    return fetchFake.fn(url, init);
  };
  const res = await ensureConsole({
    repo: '/some/repo',
    env: { AIDOG_WEB_PORT: '18791' },
    fetchImpl: spy,
    spawnImpl: makeSpawn().fn,
    logger: silent,
  });
  assert.equal(res.base, 'http://127.0.0.1:18791');
  assert.equal(seen[0], 'http://127.0.0.1:18791/api/health');
});

// ---- timeout -----------------------------------------------------------

test('spawn never becomes healthy -> throws, child killed', async () => {
  const fetchFake = makeFetch({ healthyAfter: Number.MAX_SAFE_INTEGER });
  const spawnFake = makeSpawn();
  await assert.rejects(
    () =>
      ensureConsole({
        repo: '/some/repo',
        base: BASE,
        platform: 'linux',       // car J: spawn legs are platform-explicit
        fetchImpl: fetchFake.fn,
        spawnImpl: spawnFake.fn,
        logger: silent,
        readyTimeoutMs: 30,
        readyIntervalMs: 5,
      }),
    /did not become healthy/
  );
  assert.equal(spawnFake.state.calls.length, 1);
  assert.equal(spawnFake.state.calls[0].child.killed, true);
});

test('unhealthy + no repo -> throws clear message, nothing spawned', async () => {
  const spawnFake = makeSpawn();
  await assert.rejects(
    () =>
      ensureConsole({
        repo: null,
        base: BASE,
        fetchImpl: makeFetch({ healthyAfter: Number.MAX_SAFE_INTEGER }).fn,
        spawnImpl: spawnFake.fn,
        logger: silent,
      }),
    /no install directory/
  );
  assert.equal(spawnFake.state.calls.length, 0);
});

// ---- stopSpawned -------------------------------------------------------

test('stopSpawned kills only a spawned child', async () => {
  const res = await ensureConsole({
    repo: '/some/repo',
    base: BASE,
    platform: 'linux',           // car J: spawn legs are platform-explicit
    fetchImpl: makeFetch({ healthyAfter: 2 }).fn,
    spawnImpl: makeSpawn().fn,
    logger: silent,
    readyIntervalMs: 5,
  });
  assert.equal(res.mode, 'spawned');
  assert.equal(stopSpawned(res), true);
  assert.equal(res.child.killed, true);
});

test('stopSpawned in attached mode is a no-op', async () => {
  const res = await ensureConsole({
    repo: '/some/repo',
    base: BASE,
    fetchImpl: makeFetch({ healthyAfter: 1 }).fn,
    spawnImpl: makeSpawn().fn,
    logger: silent,
  });
  assert.equal(res.mode, 'attached');
  assert.equal(stopSpawned(res), false);
  assert.equal(stopSpawned(null), false);
  assert.equal(stopSpawned({ mode: 'attached', base: BASE }), false);
});

// ---- W4-02: health signature verification -------------------------------

// fetch fake that answers BOTH plain health and ?nonce= health: the nonce
// leg returns `sig` computed with `token` (a correct listener) or a wrong
// one (a hostile listener that stole the port).
function makeSignedFetch({ token = 'test-token', good = true } = {}) {
  const seen = [];
  const fn = async (url, init) => {
    seen.push(String(url));
    const u = new URL(String(url));
    const nonce = u.searchParams.get('nonce');
    let body = { status: 'ok', version: '0.0.0', ts: 1 };
    if (nonce) {
      const key = good ? token : 'attacker-guess';
      body.sig = crypto.createHmac('sha256', key).update(nonce).digest('hex');
    }
    return { ok: true, status: 200, json: async () => body };
  };
  return { fn, seen };
}

test('W4-02: valid health signature verifies -> console accepted', async () => {
  const f = makeSignedFetch({ token: 'sekrit', good: true });
  const ok = await verifyConsole({
    base: BASE, repo: '/r', fetchImpl: f.fn,
    readToken: () => 'sekrit', logger: silent,
  });
  assert.equal(ok, true);
  assert.equal(f.seen.length, 1);
  assert.ok(f.seen[0].includes('nonce='), f.seen[0]);
});

test('W4-02: hostile listener (wrong sig) is refused', async () => {
  const f = makeSignedFetch({ token: 'sekrit', good: false });
  const ok = await verifyConsole({
    base: BASE, repo: '/r', fetchImpl: f.fn,
    readToken: () => 'sekrit', logger: silent,
  });
  assert.equal(ok, false);
});

test('W4-02: listener that omits the sig entirely is refused', async () => {
  const fetchFake = async () => ({
    ok: true, status: 200, json: async () => ({ status: 'ok' }),
  });
  const ok = await verifyConsole({
    base: BASE, repo: '/r', fetchImpl: fetchFake,
    readToken: () => 'sekrit', logger: silent,
  });
  assert.equal(ok, false);
});

test('W4-02: no WEB_TOKEN configured (fresh install) skips the check', async () => {
  let called = false;
  const fetchFake = async () => { called = true; throw new Error('must not fetch'); };
  const ok = await verifyConsole({
    base: BASE, repo: '/r', fetchImpl: fetchFake,
    readToken: () => null, logger: silent,
  });
  assert.equal(ok, true);
  assert.equal(called, false);
});

test('W4-02: readWebToken parses the own-line slot (profile-aware)', () => {
  const fsFake = {
    readFileSync(p) {
      // Windows hands us backslashes: normalise before matching, or every
      // profile-aware case silently falls through to the base slot
      const posix = String(p).split(path.sep).join('/');
      if (posix.endsWith('profiles/beta/secrets.env'))
        return 'A=x\nWEB_TOKEN=abc123\nZ=y\n';
      if (posix.endsWith('secrets.env')) return 'WEB_TOKEN=base-token\n';
      throw new Error('enoent');
    },
  };
  assert.equal(readWebToken('/r', {}, fsFake), 'base-token');
  assert.equal(readWebToken('/r', { AIDOG_PROFILE: 'beta' }, fsFake), 'abc123');
  // invalid profile name fails closed -> null (never another profile's brain)
  assert.equal(readWebToken('/r', { AIDOG_PROFILE: '../evil' }, fsFake), null);
  // missing file -> null (fresh install)
  const none = { readFileSync() { throw new Error('enoent'); } };
  assert.equal(readWebToken('/r', {}, none), null);
});

// ---- car HUB-5: the window can carry its own console (Windows) ----------

const {
  bundledConsolePlan,
  bundledKeepFilter,
  DATA_KEEP,
  CONSOLE_DIR: CONSOLE_DIR_NAME,
} = require('../supervisor.js');

// Minimal in-memory filesystem: enough for statSync/readFileSync.
function makeFs({ dirs = [], files = {} } = {}) {
  const dirSet = new Set(dirs);
  return {
    dirSet,
    files,
    statSync(p) {
      const s = String(p);
      if (dirSet.has(s)) return { isDirectory: () => true, isFile: () => false };
      if (Object.prototype.hasOwnProperty.call(files, s)) {
        return { isDirectory: () => false, isFile: () => true };
      }
      throw new Error(`enoent: ${s}`);
    },
    readFileSync(p) {
      const s = String(p);
      if (Object.prototype.hasOwnProperty.call(files, s)) return files[s];
      throw new Error(`enoent: ${s}`);
    },
  };
}

const RS = '/opt/AiDog/resources';
const UD = '/home/u/.config/aidog-desktop';
const SRC = path.join(RS, 'console');
const DST = path.join(UD, 'console');

function srcTree(version) {
  return {
    dirs: [SRC, path.join(SRC, 'web'), path.join(SRC, 'runtime')],
    files: {
      [path.join(SRC, 'web', 'server.py')]: '# server\n',
      [path.join(SRC, 'runtime', 'python.exe')]: 'MZ',
      [path.join(SRC, 'VERSION')]: `${version}\n`,
    },
  };
}

test('HUB-5: no resourcesPath/userData -> no bundled plan', () => {
  assert.equal(bundledConsolePlan({}), null);
  assert.equal(bundledConsolePlan({ resourcesPath: RS }), null);
  assert.equal(bundledConsolePlan({ userData: UD }), null);
});

test('HUB-5: dev tree (no console/ folder) -> null, attach-only stays honest', () => {
  const f = makeFs({ dirs: [RS], files: {} });
  assert.equal(bundledConsolePlan({ resourcesPath: RS, userData: UD, fsLike: f }), null);
});

test('HUB-5: console/ without a runtime or server -> null (never half a console)', () => {
  const noRuntime = makeFs({
    dirs: [SRC, path.join(SRC, 'web')],
    files: { [path.join(SRC, 'web', 'server.py')]: '# server\n' },
  });
  assert.equal(bundledConsolePlan({ resourcesPath: RS, userData: UD, fsLike: noRuntime }), null);
  const noServer = makeFs({
    dirs: [SRC, path.join(SRC, 'runtime')],
    files: { [path.join(SRC, 'runtime', 'python.exe')]: 'MZ' },
  });
  assert.equal(bundledConsolePlan({ resourcesPath: RS, userData: UD, fsLike: noServer }), null);
});

test('HUB-5: first run -> copy into <userData>/console', () => {
  const f = makeFs(srcTree('0.5.165'));
  const plan = bundledConsolePlan({ resourcesPath: RS, userData: UD, fsLike: f });
  assert.deepEqual(plan, { src: SRC, dst: DST, copy: true });
});

test('HUB-5: same VERSION installed -> no copy (program files are already there)', () => {
  const t = srcTree('0.5.165');
  const f = makeFs({
    dirs: [...t.dirs, DST, path.join(DST, 'web'), path.join(DST, 'runtime')],
    files: {
      ...t.files,
      [path.join(DST, 'web', 'server.py')]: '# old server\n',
      [path.join(DST, 'runtime', 'python.exe')]: 'MZ',
      [path.join(DST, 'VERSION')]: '0.5.165\n',
    },
  });
  const plan = bundledConsolePlan({ resourcesPath: RS, userData: UD, fsLike: f });
  assert.equal(plan.copy, false);
});

test('HUB-5: new VERSION -> copy again (code refreshed, data kept)', () => {
  const t = srcTree('0.5.166');
  const f = makeFs({
    dirs: [...t.dirs, DST, path.join(DST, 'web'), path.join(DST, 'runtime')],
    files: {
      ...t.files,
      [path.join(DST, 'web', 'server.py')]: '# old server\n',
      [path.join(DST, 'runtime', 'python.exe')]: 'MZ',
      [path.join(DST, 'VERSION')]: '0.5.165\n',
    },
  });
  assert.equal(bundledConsolePlan({ resourcesPath: RS, userData: UD, fsLike: f }).copy, true);
});

test('HUB-5: an installed console whose runtime went missing is reinstalled', () => {
  const t = srcTree('0.5.165');
  const f = makeFs({
    dirs: [...t.dirs, DST, path.join(DST, 'web')],
    files: {
      ...t.files,
      [path.join(DST, 'web', 'server.py')]: '# old server\n',
      [path.join(DST, 'VERSION')]: '0.5.165\n',
    },
  });
  assert.equal(bundledConsolePlan({ resourcesPath: RS, userData: UD, fsLike: f }).copy, true);
});

test('HUB-5: the copy filter never overwrites the person', () => {
  const keep = bundledKeepFilter(SRC);
  for (const kept of DATA_KEEP) {
    assert.equal(keep(path.join(SRC, kept)), false, kept);
    assert.equal(keep(path.join(SRC, kept, 'deeper', 'x.json')), false, `${kept}/deeper`);
  }
  for (const program of ['VERSION', 'web/server.py', 'runtime/python.exe', 'launch.py', 'desktop/app/app.js']) {
    assert.equal(keep(path.join(SRC, program)), true, program);
  }
  assert.equal(keep(SRC), true); // the root itself is always walked
});

test('HUB-5: win32 + bundled console -> installs it, then spawns its runtime', async () => {
  const fetchFake = makeFetch({ healthyAfter: 3 });
  const spawnFake = makeSpawn();
  const copied = [];
  const res = await ensureConsole({
    repo: null,                       // a bare Windows box has no install dir
    base: BASE,
    platform: 'win32',
    env: { AIDOG_WEB_PORT: '18790', PYTHONHOME: '/somewhere/else' },
    bundled: { src: SRC, dst: DST, copy: true },
    copier: (src, dst, filter) => copied.push({ src, dst, filter }),
    fetchImpl: fetchFake.fn,
    spawnImpl: spawnFake.fn,
    logger: silent,
    readyIntervalMs: 5,
  });
  assert.equal(res.mode, 'spawned');
  // copy happened once, with the keep-the-person filter
  assert.equal(copied.length, 1);
  assert.equal(copied[0].src, SRC);
  assert.equal(copied[0].dst, DST);
  assert.equal(copied[0].filter(path.join(SRC, 'secrets.env')), false);
  // and the console it runs is the installed one, from its own runtime
  const call = spawnFake.state.calls[0];
  assert.equal(call.cmd, path.join(DST, 'runtime', 'python.exe'));
  assert.deepEqual(call.args, ['server.py']);
  assert.equal(call.opts.cwd, path.join(DST, 'web'));
  assert.equal(call.opts.env.AIDOG_WEB_PORT, '18790');
  assert.equal(call.opts.env.PYTHONUTF8, '1');
  assert.equal(call.opts.env.PYTHONHOME, undefined);
  assert.equal(res.child, call.child);
});

test('HUB-5: installed and current -> no copy, still the bundled runtime', async () => {
  const spawnFake = makeSpawn();
  let copies = 0;
  const res = await ensureConsole({
    repo: null,
    base: BASE,
    platform: 'win32',
    bundled: { src: SRC, dst: DST, copy: false },
    copier: () => { copies += 1; },
    fetchImpl: makeFetch({ healthyAfter: 2 }).fn,
    spawnImpl: spawnFake.fn,
    logger: silent,
    readyIntervalMs: 5,
  });
  assert.equal(res.mode, 'spawned');
  assert.equal(copies, 0);
  assert.equal(spawnFake.state.calls[0].cmd, path.join(DST, 'runtime', 'python.exe'));
});

test('HUB-5: a healthy console still wins over the bundled copy (never two)', async () => {
  const spawnFake = makeSpawn();
  let copies = 0;
  const res = await ensureConsole({
    repo: null,
    base: BASE,
    platform: 'win32',
    bundled: { src: SRC, dst: DST, copy: true },
    copier: () => { copies += 1; },
    fetchImpl: makeFetch({ healthyAfter: 1 }).fn,
    spawnImpl: spawnFake.fn,
    logger: silent,
  });
  assert.equal(res.mode, 'attached');
  assert.equal(copies, 0);
  assert.equal(spawnFake.state.calls.length, 0);
});

test('HUB-5: win32 without a bundled console keeps the honest attach-only error', async () => {
  const spawnFake = makeSpawn();
  await assert.rejects(
    () => ensureConsole({
      repo: '/some/repo',
      base: BASE,
      platform: 'win32',
      bundled: null,
      fetchImpl: makeFetch({ healthyAfter: Number.MAX_SAFE_INTEGER }).fn,
      spawnImpl: spawnFake.fn,
      logger: silent,
    }),
    /only attaches/
  );
  assert.equal(spawnFake.state.calls.length, 0);
});

test('HUB-5: a bundled console that never gets healthy is killed', async () => {
  const spawnFake = makeSpawn();
  await assert.rejects(
    () => ensureConsole({
      repo: null,
      base: BASE,
      platform: 'win32',
      bundled: { src: SRC, dst: DST, copy: false },
      copier: () => {},
      fetchImpl: makeFetch({ healthyAfter: Number.MAX_SAFE_INTEGER }).fn,
      spawnImpl: spawnFake.fn,
      logger: silent,
      readyTimeoutMs: 30,
      readyIntervalMs: 5,
    }),
    /did not become healthy/
  );
  assert.equal(spawnFake.state.calls[0].child.killed, true);
});

// ---- car HUB-5: the packaging contract --------------------------------

// The supervisor looks for <resources>/console/{web/server.py,runtime/python.exe}.
// If the packer's extraResources ever stop matching that shape, the Windows
// shell ships attach-only again and nobody notices until a user on a bare box
// cannot start a console -- hence this leg reads the real package.json.
test('HUB-5: package.json ships a console folder at <resources>/console', () => {
  const fs = require('node:fs');
  const pkg = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, '..', 'package.json'), 'utf8'));
  const win = pkg.build && pkg.build.win;
  assert.ok(win && Array.isArray(win.extraResources), 'win.extraResources must exist');
  const entry = win.extraResources.find((e) => e && e.to === 'console');
  assert.ok(entry, 'an extraResources entry must land at to="console"');
  assert.equal(typeof entry.from, 'string');
  // The staged folder is a build input, never a tracked one.
  const gi = fs.readFileSync(path.join(import.meta.dirname, '..', '..', '.gitignore'), 'utf8');
  assert.ok(gi.includes('desktop/console-win/'), 'the staged console folder must be gitignored');
  // And the supervisor must agree on the folder name.
  assert.equal(CONSOLE_DIR_NAME, 'console');
});
