'use strict';
// Console supervisor for the I'm AiDog desktop shell.
// Pure Node -- NO Electron imports. Probe GET {base}/api/health:
//   healthy  -> { mode: 'attached', base }          (never killed by us)
//   unhealthy -> spawn `python3 server.py` (cwd <repo>/web), poll health
//                up to ~10s -> { mode: 'spawned', base, child }
//   failure -> throws with a clear message.
// Wrap-up audit W4-02: a healthy probe is NOT enough -- a hostile local
// listener can steal the port and answer 200. Before the shell loads the
// console origin (whose localStorage holds WEB_TOKEN) it requires the
// listener to prove it knows WEB_TOKEN: GET /api/health?nonce=<hex> must
// come back with sig = HMAC-SHA256(WEB_TOKEN, nonce). The shell reads the
// token from the SAME file the console does (never echoed, never sent), a
// hostile listener cannot forge the sig, and a replay dies on the fresh
// nonce. Installations with no WEB_TOKEN yet (fresh provision) skip the
// check -- there is no token in localStorage to steal either.
// All collaborators are injectable (fetchImpl / spawnImpl / readToken /
// logger) so node --test can exercise every branch with fakes -- no real
// ports and no real secrets.env.

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { baseUrl, portFromEnv, readPinnedPort } = require('./repo');

const PROBE_TIMEOUT_MS = 1500;
const READY_TIMEOUT_MS = 10000;
const READY_INTERVAL_MS = 250;

// Car HUB-5: a packaged Windows shell CARRIES its console at
// <resources>/console (a portable folder: runtime/python.exe, web/server.py,
// VERSION). The program is installed once into <userData>/console and run
// THERE, because a portable exe unpacks to a temp directory that dies with
// the process -- running it in place would lose the model key, the sessions
// and every setting between two launches.
//
// What an upgrade must never overwrite: the person's data. The copy filter
// below keeps these paths out of every refresh (the program files around them
// are replaced wholesale, so a new VERSION ships new code plus the old
// profiles).
const CONSOLE_DIR = 'console';
const DATA_KEEP = [
  'state',
  'profiles',
  'secrets.env',
  'web/settings.json',
  'web/port.local',
];

function defaultLogger() {
  /* silent by default */
}

// Own-line WEB_TOKEN read from <repo>/secrets.env -- mirrors web/server.py
// _slot_value and lib/profile_paths.secrets_path (AIDOG_PROFILE ->
// <profiles>/<name>/secrets.env, invalid name fails closed to "no token"
// exactly like profile_paths.ProfileError refuses to resolve). Returns null
// when the file or the slot is absent/unreadable; the value never leaves
// this function except as the verifyConsole key.
function readWebToken(repo, env, fsLike) {
  try {
    const f = fsLike || fs;
    const e = env || {};
    const prof = String(e.AIDOG_PROFILE || '').trim();
    let file;
    if (prof) {
      if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(prof)) return null;
      const root = String(e.AIDOG_PROFILES_DIR || '').trim() ||
        path.join(repo, 'profiles');
      file = path.join(root, prof, 'secrets.env');
    } else {
      file = path.join(repo, 'secrets.env');
    }
    const m = /^WEB_TOKEN=(\S[^\r\n]*)$/m.exec(f.readFileSync(file, 'utf8'));
    return m ? m[1].trim() : null;
  } catch {
    return null;
  }
}

// Challenge-response against {base}/api/health?nonce=<hex> (see header).
// Resolves true when the listener proved knowledge of WEB_TOKEN, when no
// token is configured (nothing to protect), or when no repo is known (the
// file cannot be located -- production always passes a resolved repo).
async function verifyConsole({ base, repo, env, fetchImpl, readToken, logger }) {
  let token = null;
  if (readToken) {
    token = readToken(repo, env);
  } else if (repo) {
    token = readWebToken(repo, env);
  }
  if (!token) return true; // fresh install: no token -> no sig expected
  const nonce = crypto.randomBytes(16).toString('hex');
  try {
    const res = await fetchImpl(`${base}/api/health?nonce=${nonce}`, {
      method: 'GET',
      signal: AbortSignal.timeout(PROBE_TIMEOUT_MS),
    });
    if (!res || !res.ok) return false;
    const body = await res.json();
    const expect = crypto.createHmac('sha256', token).update(nonce).digest('hex');
    const got = body && typeof body.sig === 'string' ? body.sig : '';
    const ok = got.length === expect.length &&
      crypto.timingSafeEqual(Buffer.from(got), Buffer.from(expect));
    if (!ok && logger) logger(`console at ${base} failed the health signature check -- refusing to attach`);
    return ok;
  } catch {
    return false;
  }
}

// Probe + verify in one verdict (both attach and spawn-poll use THIS).
async function healthy(base, opts) {
  if (!(await probeHealth(base, opts.fetchImpl))) return false;
  return verifyConsole({
    base,
    repo: opts.repo,
    env: opts.env,
    fetchImpl: opts.fetchImpl,
    readToken: opts.readToken,
    logger: opts.logger,
  });
}

// Probe {base}/api/health. Resolves true only on a 2xx JSON-ish answer.
async function probeHealth(base, fetchImpl) {
  try {
    const res = await fetchImpl(`${base}/api/health`, {
      method: 'GET',
      signal: AbortSignal.timeout(PROBE_TIMEOUT_MS),
    });
    return !!(res && res.ok);
  } catch {
    return false;
  }
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function isDir(p, fsLike) {
  try {
    return fsLike.statSync(p).isDirectory();
  } catch {
    return false;
  }
}

function isFile(p, fsLike) {
  try {
    return fsLike.statSync(p).isFile();
  } catch {
    return false;
  }
}

// VERSION of a portable folder, '' when absent/unreadable. Two different
// strings mean "this build ships a different console" -- the copy predicate.
function folderVersion(dir, fsLike) {
  try {
    return String(fsLike.readFileSync(path.join(dir, 'VERSION'), 'utf8')).trim();
  } catch {
    return '';
  }
}

/**
 * bundledConsolePlan({ resourcesPath, userData, fsLike }) -> null | {src, dst, copy}
 * - null when this build carries no usable console (dev tree, mac app today);
 *   the caller then falls back to attach-only, which stays the honest answer
 *   for a build that really does not have one.
 * - copy: true when <userData>/console is missing/partial or carries another
 *   VERSION (first run, or an upgraded window).
 */
function bundledConsolePlan({ resourcesPath, userData, fsLike } = {}) {
  const f = fsLike || fs;
  const rs = String(resourcesPath || '').trim();
  const ud = String(userData || '').trim();
  if (!rs || !ud) return null;
  const src = path.join(rs, CONSOLE_DIR);
  const runtime = path.join(src, 'runtime', 'python.exe');
  if (!isDir(src, f) || !isFile(path.join(src, 'web', 'server.py'), f) || !isFile(runtime, f)) {
    return null;
  }
  const dst = path.join(ud, CONSOLE_DIR);
  const complete =
    isFile(path.join(dst, 'web', 'server.py'), f) &&
    isFile(path.join(dst, 'runtime', 'python.exe'), f);
  const copy = !complete || folderVersion(dst, f) !== folderVersion(src, f);
  return { src, dst, copy };
}

// Copy filter for one bundled folder: keep the program, never the person.
// Paths are compared repo-relative and POSIX-normalised so the same filter
// holds on every platform.
function bundledKeepFilter(src) {
  const root = path.resolve(src);
  return (source) => {
    const rel = path.relative(root, path.resolve(source)).split(path.sep).join('/');
    if (!rel) return true;
    return !DATA_KEEP.some((keep) => rel === keep || rel.startsWith(`${keep}/`));
  };
}

function defaultCopier(src, dst, filter) {
  fs.mkdirSync(dst, { recursive: true });
  fs.cpSync(src, dst, { recursive: true, force: true, filter });
}

/**
 * ensureConsole({ repo, base, fetchImpl, spawnImpl, logger, readyTimeoutMs, readyIntervalMs,
 *                 platform, bundled, resourcesPath, userData, fs, copier })
 * - base: optional override; default derived from AIDOG_WEB_PORT of process.env.
 * - bundled: pass a plan (or null) to skip resolution; omitted = resolve from
 *   resourcesPath/userData (car HUB-5).
 * Returns { mode, base, child? } -- child only when mode === 'spawned'.
 */
async function ensureConsole(opts = {}) {
  const env = opts.env || process.env;
  const fetchImpl = opts.fetchImpl || ((...a) => fetch(...a));
  const spawnImpl = opts.spawnImpl || require('child_process').spawn;
  const logger = opts.logger || defaultLogger;
  // Car A2: the shell follows the SAME port chain as the server (env >
  // <repo>/web/port.local > 19167), so an operator who pinned the port in
  // the settings card gets an attach/spawn on that exact port.
  const pinned = opts.repo ? readPinnedPort(opts.repo) : null;
  const base = opts.base || baseUrl(env, pinned);
  const repo = opts.repo;
  const platform = opts.platform || process.platform;
  const readyTimeoutMs = opts.readyTimeoutMs ?? READY_TIMEOUT_MS;
  const readyIntervalMs = opts.readyIntervalMs ?? READY_INTERVAL_MS;

  if (await healthy(base, { repo, env, fetchImpl, readToken: opts.readToken, logger })) {
    logger(`console healthy at ${base} -- attaching`);
    return { mode: 'attached', base };
  }

  // A console this build carries beats the build's own limitation: install it
  // (first run / new VERSION) and run it from <userData>/console, where its
  // settings, secrets and sessions survive the next launch. An already-healthy
  // listener above always wins -- the window never starts a second console.
  const childEnv = { ...env, AIDOG_WEB_PORT: portFromEnv(env, pinned) };
  let spec = null;
  if (platform === 'win32') {
    const plan = 'bundled' in opts
      ? opts.bundled
      : bundledConsolePlan({ resourcesPath: opts.resourcesPath, userData: opts.userData, fs: opts.fs });
    if (plan) {
      if (plan.copy) {
        logger(`installing the console this build carries into ${plan.dst}`);
        (opts.copier || defaultCopier)(plan.src, plan.dst, bundledKeepFilter(plan.src));
      }
      // An embeddable Windows runtime must not inherit PYTHONHOME, and the
      // console's own logs are UTF-8 regardless of the system code page.
      childEnv.PYTHONUTF8 = '1';
      childEnv.PYTHONIOENCODING = 'utf-8';
      delete childEnv.PYTHONHOME;
      spec = {
        cmd: path.join(plan.dst, 'runtime', 'python.exe'),
        args: ['server.py'],
        cwd: path.join(plan.dst, 'web'),
      };
    }
  }

  if (!spec) {
    if (!repo) {
      throw new Error(
        `Local console at ${base} is not reachable and no install directory is known to start one.`
      );
    }
    // Car J (owner #5) stays the honest answer for a Windows build that
    // carries no console: there is no python3 stack on the box to call.
    if (platform === 'win32') {
      throw new Error(
        `Local console at ${base} is not running. This Windows build carries no console, so the ` +
        `window only attaches: start the console where it runs (WSL2: bash deploy/boot_services.sh) ` +
        `or point AIDOG_WEB_PORT at a running one, then reopen.`
      );
    }
    logger(`console unhealthy at ${base} -- spawning python3 server.py in ${repo}/web`);
    spec = { cmd: 'python3', args: ['server.py'], cwd: path.join(repo, 'web') };
  }

  const child = spawnImpl(spec.cmd, spec.args, {
    cwd: spec.cwd,
    env: childEnv,
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  child.on?.('error', (err) => logger(`spawn error: ${err.message}`));

  const deadline = Date.now() + readyTimeoutMs;
  for (;;) {
    if (await healthy(base, { repo, env, fetchImpl, readToken: opts.readToken, logger })) {
      return { mode: 'spawned', base, child };
    }
    if (Date.now() >= deadline) {
      try {
        child.kill();
      } catch {
        /* best effort */
      }
      throw new Error(
        `Spawned console in ${repo}/web did not become healthy at ${base} within ${readyTimeoutMs}ms.`
      );
    }
    await sleep(readyIntervalMs);
  }
}

/**
 * stopSpawned(state) -- kills ONLY a child this shell spawned.
 * `state` is the object returned by ensureConsole; attached mode (no child)
 * is a no-op by design: never touch a pre-existing server.
 */
function stopSpawned(state) {
  if (!state || state.mode !== 'spawned' || !state.child) return false;
  try {
    state.child.kill();
    return true;
  } catch {
    return false;
  }
}

module.exports = {
  ensureConsole,
  stopSpawned,
  probeHealth,
  verifyConsole,
  readWebToken,
  bundledConsolePlan,
  bundledKeepFilter,
  DATA_KEEP,
  CONSOLE_DIR,
  PROBE_TIMEOUT_MS,
  READY_TIMEOUT_MS,
};
