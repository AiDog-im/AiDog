import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import fs from 'node:fs';
import os from 'node:os';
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

test('win32: a healthy console attaches; a down one starts the install, never two', async () => {
  // healthy -> the client attaches and starts nothing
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

  // down -> the client starts the console OF THAT INSTALL (car HUB-7: the
  // install is the brain, and the window is allowed to wake it up)
  const down = makeFetch({ healthyAfter: Number.MAX_SAFE_INTEGER });
  const downSpawn = makeSpawn();
  await assert.rejects(
    () => ensureConsole({
      repo: '/some/repo',
      base: BASE,
      platform: 'win32',
      fetchImpl: down.fn,
      spawnImpl: downSpawn.fn,
      logger: silent,
      readyTimeoutMs: 10,
      readyIntervalMs: 2,
    }),
    (err) => err.code === 'no-console'
  );
  assert.equal(downSpawn.state.calls.length, 1);
  assert.equal(downSpawn.state.calls[0].args[0], 'server.py');
  assert.equal(downSpawn.state.calls[0].opts.cwd, path.join('/some/repo', 'web'));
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
    /did not answer/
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
    /install the product first/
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

function encryptFixtureV3(text, password) {
  const salt = crypto.randomBytes(16);
  const iv = crypto.randomBytes(12);
  const meta = Buffer.from('{}');
  const km = crypto.createHash('sha256').update(password, 'utf8').digest();
  const key = crypto.pbkdf2Sync(km, salt, 1000, 32, 'sha256');
  const c = crypto.createCipheriv('aes-256-gcm', key, iv);
  const ct = Buffer.concat([c.update(Buffer.from(text, 'utf8')), c.final()]);
  const head = Buffer.alloc(41);
  head.write('SAFE', 0, 'latin1');
  head[4] = 3;
  head.writeUInt32LE(1000, 5);
  salt.copy(head, 9);
  iv.copy(head, 25);
  head.writeUInt32LE(meta.length, 37);
  return Buffer.concat([head, meta, ct, c.getAuthTag()]);
}

test('W4-02: an encrypted store is unlocked in memory and verifies the listener', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-sup-'));
  try {
    fs.writeFileSync(path.join(tmp, 'secrets.env'),
      encryptFixtureV3('WEB_TOKEN=enc-tok-1\n', 'pw-enc'));
    const pass = path.join(tmp, 'pass');
    fs.writeFileSync(pass, 'pw-enc\n', { mode: 0o600 });
    const f = makeSignedFetch({ token: 'enc-tok-1', good: true });
    const ok = await verifyConsole({
      base: BASE, repo: tmp,
      env: { AIDOG_SECRETS_PASSPHRASE_FILE: pass },
      fetchImpl: f.fn, logger: () => {},
    });
    assert.equal(ok, true);
    assert.equal(f.seen.length, 1);
    assert.ok(f.seen[0].includes('nonce='), f.seen[0]);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('W4-02: a locked encrypted store is refused (fail-closed, no skip)', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-sup-'));
  try {
    fs.writeFileSync(path.join(tmp, 'secrets.env'), Buffer.from('SAFE\x03\x00\x00\x00\x00'));
    const f = makeSignedFetch({ token: 'sekrit', good: true });
    const logs = [];
    const ok = await verifyConsole({
      base: BASE, repo: tmp,
      env: { AIDOG_SECRETS_PASSPHRASE_FILE: path.join(tmp, 'absent-pass') },
      fetchImpl: f.fn, logger: (m) => logs.push(m),
    });
    assert.equal(ok, false);
    assert.equal(f.seen.length, 0);
    assert.ok(logs.join(' ').includes('encrypted'));
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// ---- car HUB-7: the desktop is a CLIENT of the local install ----------

const {
  isInstall,
  discoverInstall,
  consoleCommand,
  candidateRoots,
  readRemembered,
  rememberInstall,
} = require('../install.js');

// Minimal in-memory filesystem: enough for statSync/readFileSync/readdirSync.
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
    readdirSync(p) {
      const s = String(p);
      const out = [];
      for (const d of dirSet) {
        const parent = path.dirname(d);
        if (parent === s) out.push(path.basename(d));
      }
      for (const f of Object.keys(files)) {
        const parent = path.dirname(f);
        if (parent === s) out.push(path.basename(f));
      }
      return out;
    },
    mkdirSync() {},
    writeFileSync(p, body) {
      files[String(p)] = body;
      return true;
    },
  };
}

const INSTALL_DIR = '/home/u/Downloads/aidog-portable-windows-x64';
const INSTALL_FILES = {
  [path.join(INSTALL_DIR, 'web', 'server.py')]: '# server\n',
  [path.join(INSTALL_DIR, 'VERSION')]: '0.5.167\n',
};
const INSTALL_DIRS = [INSTALL_DIR, path.join(INSTALL_DIR, 'web'), path.join(INSTALL_DIR, 'runtime')];
const PORTABLE_RUNTIME = { [path.join(INSTALL_DIR, 'runtime', 'python.exe')]: 'MZ' };

function installedFs(extra = {}) {
  return makeFs({
    dirs: [...INSTALL_DIRS, ...(extra.dirs || [])],
    files: { ...INSTALL_FILES, ...(extra.files || {}) },
  });
}

test('HUB-7: a folder with web/server.py is an install; anything else is not', () => {
  const f = installedFs();
  assert.equal(isInstall(INSTALL_DIR, f), true);
  assert.equal(isInstall(path.join(INSTALL_DIR, 'web'), f), false);
  assert.equal(isInstall('', f), false);
  assert.equal(isInstall('/nope', f), false);
});

test('HUB-7: AIDOG_REPO beats every guess (the operator said so)', () => {
  const f = installedFs();
  const roots = candidateRoots({
    env: { AIDOG_REPO: INSTALL_DIR },
    exeDir: '/opt/app',
    userData: '/home/u/.config/aidog-desktop',
    home: '/home/u',
    platform: 'win32',
    fsLike: f,
  });
  assert.equal(roots[0], INSTALL_DIR);
  assert.equal(discoverInstall({ env: { AIDOG_REPO: INSTALL_DIR }, fsLike: f }).dir, INSTALL_DIR);
});

test('HUB-7: the folder remembered from last time is second in line', () => {
  const f = installedFs();
  rememberInstall('/home/u/.config/aidog-desktop', INSTALL_DIR, f);
  assert.equal(readRemembered('/home/u/.config/aidog-desktop', f), INSTALL_DIR);
  const roots = candidateRoots({
    env: {},
    exeDir: '/opt/app',
    userData: '/home/u/.config/aidog-desktop',
    home: '/home/u',
    platform: 'win32',
    fsLike: f,
  });
  assert.equal(roots[0], INSTALL_DIR);
});

test('HUB-7: a portable folder beside the exe or under Downloads is found', () => {
  const beside = installedFs();
  const roots1 = candidateRoots({
    env: {},
    exeDir: path.dirname(INSTALL_DIR), // the exe sits inside Downloads
    userData: '',
    home: '/home/u',
    platform: 'win32',
    fsLike: beside,
  });
  assert.ok(roots1.includes(INSTALL_DIR), roots1.join(' , '));

  const downloads = installedFs();
  const found = discoverInstall({
    env: {},
    home: '/home/u',
    platform: 'win32',
    fsLike: downloads,
  });
  assert.equal(found.dir, INSTALL_DIR);
  assert.equal(found.version, '0.5.167');
});

test('HUB-7: nothing installed -> null (the window must say install first)', () => {
  const f = makeFs({ dirs: ['/home/u'], files: {} });
  assert.equal(discoverInstall({ env: {}, home: '/home/u', platform: 'win32', fsLike: f }), null);
});

test('HUB-7: a portable install runs on its own interpreter (no PATH needed)', () => {
  const f = installedFs({ files: PORTABLE_RUNTIME });
  const cmd = consoleCommand(INSTALL_DIR, { platform: 'win32', fsLike: f });
  assert.equal(cmd.runtime, 'bundled');
  assert.equal(cmd.cmd, path.join(INSTALL_DIR, 'runtime', 'python.exe'));
  assert.deepEqual(cmd.args, ['server.py']);
  assert.equal(cmd.cwd, path.join(INSTALL_DIR, 'web'));
});

test('HUB-7: a source install uses the system interpreter', () => {
  const f = installedFs();
  const win = consoleCommand(INSTALL_DIR, { platform: 'win32', fsLike: f });
  assert.equal(win.runtime, 'system');
  assert.equal(win.cmd, 'python');
  const unix = consoleCommand(INSTALL_DIR, { platform: 'linux', fsLike: f });
  assert.equal(unix.cmd, 'python3');
});

test('HUB-7: no install and nothing listening -> no-install, never a silent window', async () => {
  const fetchFake = makeFetch({ healthyAfter: 99 });
  await assert.rejects(
    () => ensureConsole({ repo: null, base: BASE, spawnSpecs: [], fetchImpl: fetchFake.fn }),
    (err) => err.code === 'no-install' && /client/i.test(err.message)
  );
});

test('HUB-7: a healthy console still wins -- the client never starts a second one', async () => {
  const fetchFake = makeFetch({ healthyAfter: 1 });
  const spawnFake = makeSpawn();
  const res = await ensureConsole({
    repo: null,
    base: BASE,
    spawnSpecs: [{ cmd: 'python', args: ['server.py'], cwd: '/x/web', name: 'x' }],
    fetchImpl: fetchFake.fn,
    spawnImpl: spawnFake.fn,
  });
  assert.equal(res.mode, 'attached');
  assert.equal(spawnFake.state.calls.length, 0);
});

test('HUB-7: an install found but never healthy -> no-console, child killed', async () => {
  const fetchFake = makeFetch({ healthyAfter: 99 });
  const spawnFake = makeSpawn();
  await assert.rejects(
    () =>
      ensureConsole({
        repo: null,
        base: BASE,
        spawnSpecs: [{ cmd: 'python', args: ['server.py'], cwd: '/x/web', name: 'AiDog 0.5.167' }],
        fetchImpl: fetchFake.fn,
        spawnImpl: spawnFake.fn,
        readyTimeoutMs: 1,
        readyIntervalMs: 1,
      }),
    (err) => err.code === 'no-console'
  );
  assert.equal(spawnFake.state.calls.length, 1);
  assert.equal(spawnFake.state.calls[0].child.killed, true);
});

test('HUB-7: the second install is tried when the first one cannot start', async () => {
  const first = makeChild();
  const calls = [];
  // Healthy only once the SECOND spec has been spawned: the first install is
  // genuinely dead, so the loop must move on instead of waiting forever.
  const fetchFake = async () => ({ ok: calls.length >= 2, status: 200 });
  const spawnFake = (cmd, args, opts) => {
    calls.push({ cmd, args, opts });
    return makeChild();
  };
  const res = await ensureConsole({
    repo: null,
    base: BASE,
    spawnSpecs: [
      { cmd: 'broken', args: [], cwd: '/a', name: 'first' },
      { cmd: 'python', args: ['server.py'], cwd: '/b/web', name: 'second' },
    ],
    fetchImpl: fetchFake,
    spawnImpl: spawnFake,
    readyTimeoutMs: 40,
    readyIntervalMs: 1,
    env: {},
  });
  assert.equal(res.mode, 'spawned');
  assert.equal(calls.length, 2);
  assert.equal(calls[1].cmd, 'python');
  void first;
});

test('HUB-7: the spawned child gets the console port, utf-8 and no PYTHONHOME', async () => {
  const fetchFake = makeFetch({ healthyAfter: 2 });
  const spawnFake = makeSpawn();
  await ensureConsole({
    repo: null,
    base: BASE,
    spawnSpecs: [{ cmd: 'python', args: ['server.py'], cwd: '/x/web', name: 'x' }],
    fetchImpl: fetchFake.fn,
    spawnImpl: spawnFake.fn,
    env: { AIDOG_WEB_PORT: '19167', PYTHONHOME: '/embed' },
  });
  const env = spawnFake.state.calls[0].opts.env;
  assert.equal(env.AIDOG_WEB_PORT, '19167');
  assert.equal(env.PYTHONUTF8, '1');
  assert.equal(env.PYTHONIOENCODING, 'utf-8');
  assert.equal('PYTHONHOME' in env, false);
});

// ---- car HUB-7: the packaging contract --------------------------------

const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..', '..');

test('HUB-7: the package ships no console and no extraResources', () => {
  const pkg = JSON.parse(
    require('node:fs').readFileSync(path.join(repoRoot, 'desktop', 'package.json'), 'utf8')
  );
  assert.equal(pkg.build.win.extraResources, undefined);
  for (const f of ['install.js', 'setup.html', 'door.js', 'trayhint.js', 'traycopy.js']) {
    assert.ok(pkg.build.files.includes(f), `${f} must ship with the client`);
  }
  assert.equal(require('node:fs').existsSync(path.join(repoRoot, 'desktop', 'console-win')), false);
});

test('HUB-7: the portable pack runs the client-only guard before packing', () => {
  const pkg = JSON.parse(
    require('node:fs').readFileSync(path.join(repoRoot, 'desktop', 'package.json'), 'utf8')
  );
  const script = pkg.scripts['pack:win:portable'];
  assert.ok(script.includes('require-client-only.mjs'), script);
  assert.ok(script.indexOf('require-client-only.mjs') < script.indexOf('electron-builder'), script);
});

test('fallback port recorded by the server is followed', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-sp-'));
  fs.mkdirSync(path.join(dir, 'state'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'state', 'console.port'), '19168\n', 'utf8');
  const seen = [];
  const fetchFake = async (url) => {
    seen.push(url);
    return { ok: url.startsWith('http://127.0.0.1:19168/'), status: 200 };
  };
  const res = await ensureConsole({
    repo: dir,
    base: 'http://127.0.0.1:19167',
    fetchImpl: fetchFake,
    spawnImpl: makeSpawn().fn,
    logger: silent,
  });
  assert.equal(res.mode, 'attached');
  assert.equal(res.base, 'http://127.0.0.1:19168');
  assert.ok(seen.includes('http://127.0.0.1:19168/api/health'));
  fs.rmSync(dir, { recursive: true, force: true });
});

test('spawn failure records the child log next to the install', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-sp-'));
  const fetchFake = makeFetch({ healthyAfter: Number.MAX_SAFE_INTEGER });
  const spawnFake = makeSpawn();
  await assert.rejects(
    () => ensureConsole({
      repo: dir,
      base: BASE,
      spawnSpecs: [{ cmd: 'python', args: ['server.py'], cwd: path.join(dir, 'web'), name: 'AiDog test' }],
      fetchImpl: fetchFake.fn,
      spawnImpl: spawnFake.fn,
      logger: silent,
      readyTimeoutMs: 10,
      readyIntervalMs: 2,
    }),
    (err) => err.code === 'no-console'
  );
  const call = spawnFake.state.calls[0];
  assert.ok(Array.isArray(call.opts.stdio), 'stdio is explicit');
  assert.ok(fs.existsSync(path.join(dir, 'state', 'console.log')), 'console.log created');
  fs.rmSync(dir, { recursive: true, force: true });
});

test('verifyConsole refuses a listener whose /api/health repo differs', async () => {
  const fetchImpl = async () => ({
    ok: true,
    json: async () => ({ status: 'ok', version: '0.7.4', repo: '/other/repo' }),
  });
  const ok = await verifyConsole({
    base: BASE, repo: '/wanted/repo', fetchImpl,
    readToken: () => 'test-token', logger: silent,
  });
  assert.equal(ok, false);
});

test('HUB-7: macOS/Linux portable uses runtime/bin/python3', () => {
  const f = installedFs({ files: { [path.join(INSTALL_DIR, 'runtime', 'bin', 'python3')]: '' } });
  const cmd = consoleCommand(INSTALL_DIR, { platform: 'darwin', fsLike: f });
  assert.equal(cmd.runtime, 'bundled');
  assert.equal(cmd.cmd, path.join(INSTALL_DIR, 'runtime', 'bin', 'python3'));
});
