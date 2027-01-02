'use strict';
// The window puts the product on this machine itself (car HUB-12).
//
// Car HUB-7 settled the shape: the desktop is a CLIENT. It carries no console,
// copies none, and never invents a second settings file -- because two copies
// drift and the one inside an installer is the one nobody updates.
//
// That ruling left one honest gap, and this module closes it without breaking
// the rule: a person who has just downloaded the WINDOW still has to find the
// product, unzip it somewhere sensible and point the window at it. So the
// window downloads the product ONCE, into the folder it already looks in
// first (`~/AiDog`), and then follows it like any other install. The install
// it fetches is a normal portable folder -- the same artifact a person could
// unzip by hand -- so there is still exactly one brain, updates still work,
// and nothing inside the app is a copy.
//
// Pure Node (no Electron imports) so node --test can drive every decision
// with an injected fs, an injected extractor and an injected downloader.
//
// Decisions worth keeping:
//   - the asset is chosen by THIS machine's platform and architecture, never
//     by the newest release's file list (an Intel Mac must not be handed the
//     arm64 build, which would install and then refuse to start);
//   - `releases/latest/download/<asset>` is a redirect to the current release,
//     so the window never needs to parse a release list to stay correct;
//   - but one road is not enough (car HUB-13): on networks where `github.com`
//     itself is slow or blocked -- a very common situation for exactly the
//     people this button exists for -- the redirect never resolves. So after
//     that road fails, the window asks `api.github.com` for the same asset and
//     downloads it through the API (a different host, the same bytes). Both
//     roads failing is reported with each road's own reason, because "download
//     failed" is not something a person or a supporter can act on;
//   - an existing non-empty target is a REFUSAL, never a merge: this tool
//     writes into a person's home directory, and it is not the updater;
//   - the download is unpacked beside the target (same filesystem) and only
//     renamed into place once the archive checks out, so a half-download can
//     never look like an install;
//   - a failure cleans up after itself and says which stage failed in the
//     product's own words, because "install failed" is not something a person
//     can act on.

const path = require('path');
const fs = require('fs');
const os = require('os');
const { spawnSync } = require('child_process');

const SLUG = 'AiDog-im/AiDog';
const RELEASES = `https://github.com/${SLUG}/releases/latest/download`;
// The API answers on a different host, which is the whole point of the second
// road below.
const API_ROOT = `https://api.github.com/repos/${SLUG}/releases`;

// The console artifacts this project publishes, one per machine it can run on
// (deploy/portable/build.py, docs/features/portable_build.md §3).
function assetFor(platform, arch) {
  if (platform === 'darwin') {
    return arch === 'arm64' ? 'aidog-portable-macos.zip' : 'aidog-portable-macos-x64.zip';
  }
  if (platform === 'win32') return 'aidog-portable-windows.zip';
  return 'aidog-portable-linux.zip';
}

function assetUrl(name, base) {
  return `${base || RELEASES}/${name}`;
}

// Where the product goes: the per-user folder install.js already prefers, so a
// hand-unzipped install at the same path is simply found, never clobbered.
function targetDir(env, homedir) {
  const home =
    (env && (env.HOME || env.USERPROFILE)) ||
    homedir ||
    os.homedir();
  return path.join(String(home), 'AiDog');
}

function plan(opts = {}) {
  const platform = opts.platform || process.platform;
  const arch = opts.arch || process.arch;
  const name = assetFor(platform, arch);
  return {
    platform,
    arch,
    name,
    url: assetUrl(name, opts.base),
    dir: opts.dir || targetDir(opts.env, opts.homedir),
  };
}

// How to unpack a zip with what the machine already has. `unzip` is present on
// macOS and Linux; Windows 10 1803+ ships bsdtar as `tar.exe`, which reads zip
// natively. Both are asked for quiet extraction; the caller tries them in order
// and only believes a zero exit code.
function extractors(platform, zip, dest) {
  if (platform === 'win32') {
    return [
      { cmd: 'tar', args: ['-xf', zip, '-C', dest] },
      { cmd: 'powershell', args: ['-NoProfile', '-Command',
        `Expand-Archive -LiteralPath '${zip.replace(/'/g, "''")}' -DestinationPath '${dest.replace(/'/g, "''")}' -Force`] },
    ];
  }
  return [
    { cmd: 'unzip', args: ['-q', '-o', zip, '-d', dest] },
    { cmd: 'tar', args: ['-xf', zip, '-C', dest] },
  ];
}

function isNonEmptyDir(dir, fsLike) {
  const f = fsLike || fs;
  try {
    return f.readdirSync(dir).length > 0;
  } catch {
    return false; // absent (or unreadable) is not "occupied"
  }
}

// A zip starts with PK\x03\x04 (or PK\x05\x06 when empty). Checking the first
// bytes catches the classic failure of a download that was really an HTML
// error page, before anything is unpacked or moved.
function head(pathName, fsLike) {
  const f = fsLike || fs;
  try {
    const fd = f.openSync(pathName, 'r');
    try {
      const buf = Buffer.alloc(4);
      const read = f.readSync(fd, buf, 0, 4, 0);
      return buf.subarray(0, read);
    } finally {
      f.closeSync(fd);
    }
  } catch {
    return Buffer.alloc(0);
  }
}

function looksLikeZip(pathName, fsLike) {
  const bytes = head(pathName, fsLike);
  return bytes.length >= 2 && bytes[0] === 0x50 && bytes[1] === 0x4b;
}

// The archive holds one top-level folder (deploy/portable/build.py names it
// after the OS). Find it; also accept an archive whose root IS the product.
function productRoot(dir, fsLike) {
  const f = fsLike || fs;
  try {
    if (f.statSync(path.join(dir, 'web', 'server.py')).isFile()) return dir;
  } catch {
    /* keep looking */
  }
  let names = [];
  try {
    names = f.readdirSync(dir);
  } catch {
    return '';
  }
  const dirs = names.filter((name) => {
    try {
      return f.statSync(path.join(dir, name)).isDirectory();
    } catch {
      return false;
    }
  });
  for (const name of dirs) {
    const child = path.join(dir, name);
    try {
      if (f.statSync(path.join(child, 'web', 'server.py')).isFile()) return child;
    } catch {
      /* next */
    }
  }
  return '';
}

// The download itself: Node's fetch follows the `releases/latest/download/...`
// redirect by itself, so the window never has to know which release is current
// -- the release is the answer. Bytes are reported as they land, because the
// install screen shows real megabytes rather than a spinner.
async function downloadTo(url, dest, onProgress, opts = {}) {
  const doFetch = opts.fetch || fetch;
  const timeoutMs = Number(opts.timeoutMs || opts.idleMs || 30000);
  const controller = new AbortController();
  let timedOut = false;
  let timer = setTimeout(() => {
    timedOut = true;
    try { controller.abort(); } catch { /* already aborted */ }
  }, timeoutMs);
  const refresh = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      timedOut = true;
      try { controller.abort(); } catch { /* already aborted */ }
    }, timeoutMs);
  };
  try {
    const res = await doFetch(url, {
      redirect: 'follow',
      headers: opts.headers,
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    refresh();
    const total = Number(res.headers.get('content-length') || 0);
    const out = fs.createWriteStream(dest);
    let got = 0;
    try {
      for await (const chunk of res.body) {
        refresh();
        got += chunk.length;
        if (!out.write(chunk)) {
          await new Promise((resolve) => out.once('drain', resolve));
        }
        if (onProgress) onProgress(got, total);
      }
      await new Promise((resolve, reject) => {
        out.end((err) => (err ? reject(err) : resolve()));
      });
    } catch (err) {
      try {
        out.destroy();
      } catch {
        /* already closed */
      }
      throw err;
    }
    return got;
  } catch (err) {
    if (timedOut) {
      throw new Error(`download timed out after ${Math.round(timeoutMs / 1000)}s`);
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

// Road two: ask the API which asset is in the latest release, then stream that
// asset through the API endpoint. Not a mirror and not a second product -- the
// same bytes from a host that is not `github.com`, which is the part that
// fails when a network blocks or throttles that one name.
async function apiDownload(name, dest, onProgress, doFetch) {
  const f = doFetch || fetch;
  const list = await f(`${API_ROOT}/latest`, {
    redirect: 'follow',
    headers: { Accept: 'application/vnd.github+json' },
  });
  if (!list.ok) throw new Error(`release list: HTTP ${list.status}`);
  const data = await list.json();
  const asset = (data.assets || []).find((a) => a.name === name);
  if (!asset || !asset.id) throw new Error(`${name} is not in the latest release`);
  return downloadTo(`${API_ROOT}/assets/${asset.id}`, dest, onProgress, {
    fetch: f,
    headers: { Accept: 'application/octet-stream' },
  });
}

function cleanup(p, fsLike) {
  const f = fsLike || fs;
  try {
    f.rmSync(p, { recursive: true, force: true });
  } catch {
    /* a leftover temp folder is not worth failing the install over */
  }
}

/**
 * install({plan, fsLike, download, run, onStage, tmpParent})
 *
 * download(url, destFile, onProgress) -> Promise  (bytes written, total)
 * run(cmd, args) -> boolean                        (true on exit code 0)
 * onStage({stage, detail})                         (target|download|unpack|done)
 *
 * Resolves { ok: true, dir } or { ok: false, reason, detail } where reason is
 * one of: exists | download | archive | unpack | move | no-product.
 */
async function install(opts = {}) {
  const f = opts.fsLike || fs;
  const p = opts.plan || plan(opts);
  const stage = opts.onStage || (() => {});
  const download = opts.download || downloadTo;
  const run = opts.run || ((cmd, args) =>
    spawnSync(cmd, args, { stdio: 'ignore' }).status === 0);

  stage({ stage: 'target', detail: p.dir });
  if (isNonEmptyDir(p.dir, f)) {
    return {
      ok: false,
      reason: 'exists',
      detail: `${p.dir} already has files. This window installs once; it never merges into an existing folder.`,
    };
  }

  // Same filesystem as the target, so the final move is a rename: a install
  // that is half-moved is not a state anybody has to reason about.
  const parent = opts.tmpParent || path.dirname(p.dir);
  const work = path.join(
    parent,
    `.aidog-install-${p.name.replace(/[^a-z0-9.]+/gi, '-')}-${Date.now().toString(36)}`
  );
  const zip = path.join(work, p.name);
  const unpacked = path.join(work, 'unpacked');
  try {
    f.mkdirSync(work, { recursive: true });
    f.mkdirSync(unpacked, { recursive: true });
  } catch (err) {
    cleanup(work, f);
    return { ok: false, reason: 'target', detail: err.message };
  }

  const progress = (got, total) => stage({ stage: 'download', got, total });
  const api = opts.api || apiDownload;
  const roads = opts.roads || [
    { label: 'direct', go: () => download(p.url, zip, progress) },
    { label: 'api', go: () => api(p.name, zip, progress, opts.fetch) },
  ];
  const failures = [];
  let landed = false;
  for (const road of roads) {
    stage({ stage: 'download', detail: p.url, road: road.label });
    try {
      await road.go();
      landed = true;
      break;
    } catch (err) {
      failures.push(`${road.label}: ${(err && err.message) || err}`);
      try {
        f.rmSync(zip, { force: true });
      } catch {
        /* the next road writes this name again */
      }
    }
  }
  if (!landed) {
    cleanup(work, f);
    return { ok: false, reason: 'download', detail: failures.join(' | ') };
  }
  if (!looksLikeZip(zip, f)) {
    cleanup(work, f);
    return {
      ok: false,
      reason: 'archive',
      detail: 'What arrived is not a zip archive (a proxy or a login page answered instead).',
    };
  }

  stage({ stage: 'unpack', detail: p.name });
  let unpackedOk = false;
  for (const step of extractors(p.platform, zip, unpacked)) {
    if (run(step.cmd, step.args)) {
      unpackedOk = true;
      break;
    }
  }
  if (!unpackedOk) {
    cleanup(work, f);
    return {
      ok: false,
      reason: 'unpack',
      detail: 'Neither unzip nor tar could open the archive on this machine.',
    };
  }

  const root = productRoot(unpacked, f);
  if (!root) {
    cleanup(work, f);
    return {
      ok: false,
      reason: 'no-product',
      detail: 'The archive did not contain web/server.py, so it is not the product.',
    };
  }

  try {
    f.mkdirSync(parent, { recursive: true });
    if (f.existsSync(p.dir)) f.rmdirSync(p.dir); // empty, proven above
    f.renameSync(root, p.dir);
  } catch (err) {
    cleanup(work, f);
    return { ok: false, reason: 'move', detail: err.message };
  }
  cleanup(work, f);
  stage({ stage: 'done', detail: p.dir });
  return { ok: true, dir: p.dir, name: p.name };
}

module.exports = {
  RELEASES,
  API_ROOT,
  assetFor,
  assetUrl,
  targetDir,
  plan,
  extractors,
  looksLikeZip,
  productRoot,
  isNonEmptyDir,
  downloadTo,
  apiDownload,
  install,
};
