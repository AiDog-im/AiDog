import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const fetchMod = require('../fetch.js');

// Car HUB-12: the window installs the product itself.
//
// HUB-7's rule is not weakened by this car -- the desktop still carries no
// console and copies none; it FETCHES the ordinary portable folder once, into
// the folder discovery already looks at first, and then follows that install
// like any other. These legs pin the decisions that make that safe:
//   - the asset is chosen by THIS machine (an Intel Mac must never be handed
//     the arm64 build: it installs, then refuses to start);
//   - an occupied target is a REFUSAL, because this writes into a home folder
//     and it is not the updater;
//   - a download that is not a zip is caught before anything is unpacked;
//   - a failure leaves nothing behind and names its stage.

const ZIP = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0, 0]);

// Legs that drive one road on purpose still have to answer for the other.
const noApiRoad = async () => {
  throw new Error('api road not part of this leg');
};

// A tiny in-memory filesystem: enough of the surface fetch.js uses, with the
// same throw-on-missing behaviour, so the module's own error paths are real.
function fakeFs(seed = {}) {
  const dirs = new Set([path.sep]);
  const files = new Map();
  const head = new Map();
  const parentOf = (p) => (path.dirname(p) === p ? '' : path.dirname(p));
  for (const [p, content] of Object.entries(seed)) {
    if (content === null) {
      dirs.add(p);
    } else {
      files.set(p, String(content));
      head.set(p, ZIP);
    }
    // a seeded path implies its parent folders exist, as on a real disk
    for (let cur = parentOf(p); cur && cur !== path.sep && !dirs.has(cur); cur = parentOf(cur)) {
      dirs.add(cur);
    }
  }
  return {
    dirs,
    files,
    removed: [],
    renamed: [],
    mkdirSync(p) {
      let cur = p;
      const chain = [];
      while (cur && cur !== path.sep && !dirs.has(cur)) {
        chain.push(cur);
        cur = parentOf(cur);
      }
      for (const d of chain.reverse()) dirs.add(d);
    },
    readdirSync(p) {
      if (!dirs.has(p)) {
        const err = new Error('ENOENT: ' + p);
        err.code = 'ENOENT';
        throw err;
      }
      const names = new Set();
      for (const d of dirs) {
        if (d !== p && parentOf(d) === p) names.add(path.basename(d));
      }
      for (const f of files.keys()) {
        if (parentOf(f) === p) names.add(path.basename(f));
      }
      return [...names];
    },
    statSync(p) {
      if (dirs.has(p)) return { isFile: () => false, isDirectory: () => true };
      if (files.has(p)) return { isFile: () => true, isDirectory: () => false };
      const err = new Error('ENOENT: ' + p);
      err.code = 'ENOENT';
      throw err;
    },
    existsSync(p) {
      return dirs.has(p) || files.has(p);
    },
    rmdirSync(p) {
      dirs.delete(p);
    },
    rmSync(p) {
      this.removed.push(p);
      for (const d of [...dirs]) {
        if (d === p || d.startsWith(p + path.sep)) dirs.delete(d);
      }
      for (const f of [...files.keys()]) {
        if (f === p || f.startsWith(p + path.sep)) files.delete(f);
      }
    },
    renameSync(from, to) {
      this.renamed.push([from, to]);
      for (const d of [...dirs]) {
        if (d === from || d.startsWith(from + path.sep)) {
          dirs.delete(d);
          dirs.add(to + d.slice(from.length));
        }
      }
      for (const f of [...files.keys()]) {
        if (f === from || f.startsWith(from + path.sep)) {
          const content = files.get(f);
          const nextHead = head.get(f);
          files.delete(f);
          files.set(to + f.slice(from.length), content);
          head.set(to + f.slice(from.length), nextHead);
        }
      }
    },
    openSync(p) {
      if (!files.has(p)) {
        const err = new Error('ENOENT: ' + p);
        err.code = 'ENOENT';
        throw err;
      }
      return p;
    },
    readSync(_fd, buf) {
      const bytes = head.get(_fd) || ZIP;
      bytes.copy(buf, 0, 0, Math.min(bytes.length, buf.length));
      return Math.min(bytes.length, buf.length);
    },
    closeSync() {},
  };
}

const HOME = path.join(path.sep, 'home', 'mac');
const TARGET = path.join(HOME, 'AiDog');

test('HUB-12: the asset follows this machine, not the newest release', () => {
  assert.equal(fetchMod.assetFor('darwin', 'arm64'), 'aidog-portable-macos.zip');
  assert.equal(fetchMod.assetFor('darwin', 'x64'), 'aidog-portable-macos-x64.zip');
  assert.equal(fetchMod.assetFor('win32', 'x64'), 'aidog-portable-windows.zip');
  assert.equal(fetchMod.assetFor('linux', 'x64'), 'aidog-portable-linux.zip');
});

test('HUB-12: an Intel Mac is never handed the arm64 build', () => {
  const intel = fetchMod.plan({ platform: 'darwin', arch: 'x64', env: { HOME: HOME } });
  const apple = fetchMod.plan({ platform: 'darwin', arch: 'arm64', env: { HOME: HOME } });
  assert.notEqual(intel.name, apple.name);
  assert.match(intel.name, /x64/);
});

test('HUB-12: the URL is the release redirect, so the window never parses a release list', () => {
  const p = fetchMod.plan({ platform: 'darwin', arch: 'arm64', env: { HOME: HOME } });
  assert.equal(p.url, `https://github.com/AiDog-im/AiDog/releases/latest/download/${p.name}`);
  assert.equal(p.dir, TARGET);
});

test('HUB-12: the target is the folder discovery already prefers (~/AiDog)', () => {
  assert.equal(fetchMod.targetDir({ HOME: HOME }), TARGET);
  assert.equal(fetchMod.targetDir({ USERPROFILE: 'C:\\Users\\mac' }, ''), path.join('C:\\Users\\mac', 'AiDog'));
});

test('HUB-12: an occupied target is a REFUSAL, never a merge', async () => {
  const fsLike = fakeFs({ [path.join(TARGET, 'VERSION')]: '0.5.172' });
  let downloaded = false;
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'a.zip', url: 'u' },
    fsLike,
    api: noApiRoad,
    download: async () => { downloaded = true; },
    run: () => true,
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, 'exists');
  assert.equal(downloaded, false, 'nothing may be downloaded over an existing install');
  assert.equal(fsLike.renamed.length, 0);
});

test('HUB-12: a full install downloads, unpacks, moves the product into place', async () => {
  const fsLike = fakeFs();
  const stages = [];
  const ran = [];
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'aidog-portable-macos.zip', url: 'u' },
    fsLike,
    api: noApiRoad,
    download: async (url, dest, onProgress) => {
      fsLike.files.set(dest, 'zip');
      if (onProgress) onProgress(ZIP.length, ZIP.length);
    },
    run: (cmd, args) => {
      ran.push(cmd);
      // unpack: the archive holds one folder, named after the OS
      const dest = args[args.length - 1];
      const inner = path.join(dest, 'aidog-portable-macos');
      fsLike.mkdirSync(inner);
      fsLike.files.set(path.join(inner, 'web', 'server.py'), 'print(1)');
      fsLike.dirs.add(path.join(inner, 'web'));
      fsLike.files.set(path.join(inner, 'VERSION'), '0.5.173');
      return true;
    },
    onStage: (s) => stages.push(s.stage),
  });
  assert.equal(res.ok, true, JSON.stringify(res));
  assert.equal(res.dir, TARGET);
  assert.deepEqual(ran, ['unzip'], 'the first extractor that works is the one used');
  assert.equal(fsLike.files.get(path.join(TARGET, 'web', 'server.py')), 'print(1)');
  assert.equal(fsLike.files.get(path.join(TARGET, 'VERSION')), '0.5.173');
  // progress callbacks repeat 'download'; the transitions themselves are once
  const order = stages.filter((s, i) => s !== stages[i - 1]);
  assert.deepEqual(order, ['target', 'download', 'unpack', 'done']);
  // the work folder is gone once the product has landed
  assert.ok(fsLike.removed.some((p) => p.includes('.aidog-install-')));
});

test('HUB-12: a second extractor is tried when the first is missing on this machine', async () => {
  const fsLike = fakeFs();
  const ran = [];
  const res = await fetchMod.install({
    plan: { platform: 'win32', arch: 'x64', dir: TARGET, name: 'w.zip', url: 'u' },
    fsLike,
    api: noApiRoad,
    download: async (url, dest) => {
      fsLike.files.set(dest, 'zip');
    },
    run: (cmd, args) => {
      ran.push(cmd);
      if (cmd === 'tar') {
        const dest = args[args.length - 1];
        const inner = path.join(dest, 'aidog-portable-windows');
        fsLike.mkdirSync(inner);
        fsLike.dirs.add(path.join(inner, 'web'));
        fsLike.files.set(path.join(inner, 'web', 'server.py'), 'print(1)');
        return true;
      }
      return false;
    },
  });
  assert.equal(res.ok, true, JSON.stringify(res));
  assert.deepEqual(ran, ['tar'], 'win32 asks tar first, which is the bsdtar Windows ships');
});

test('HUB-12: an HTML error page is not an archive, and says so', async () => {
  const fsLike = fakeFs();
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'a.zip', url: 'u' },
    fsLike,
    api: noApiRoad,
    download: async (url, dest) => {
      fsLike.files.set(dest, '<html>proxy says no</html>');
      fsLike.readSync = (_fd, buf) => {
        Buffer.from('<!ht').copy(buf, 0);
        return 4;
      };
    },
    run: () => {
      throw new Error('must not unpack a page');
    },
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, 'archive');
  assert.match(res.detail, /not a zip/);
});

test('HUB-12: a failed download leaves no half-install behind', async () => {
  const fsLike = fakeFs();
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'a.zip', url: 'u' },
    fsLike,
    api: noApiRoad,
    download: async () => {
      throw new Error('socket hang up');
    },
    run: () => true,
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, 'download');
  assert.match(res.detail, /direct: socket hang up/);
  assert.match(res.detail, /api: api road not part of this leg/);
  assert.equal(fsLike.existsSync(TARGET), false, 'the target is never created by a failure');
  assert.ok(fsLike.removed.some((p) => p.includes('.aidog-install-')));
});

test('HUB-12: an archive without web/server.py is refused, not installed', async () => {
  const fsLike = fakeFs();
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'a.zip', url: 'u' },
    fsLike,
    api: noApiRoad,
    download: async (url, dest) => {
      fsLike.files.set(dest, 'zip');
    },
    run: (cmd, args) => {
      fsLike.mkdirSync(args[args.length - 1]);
      return true;
    },
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, 'no-product');
  assert.equal(fsLike.existsSync(TARGET), false);
});

test('HUB-12: an empty target folder is re-used, not reported as occupied', async () => {
  const fsLike = fakeFs({ [TARGET]: null });
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'a.zip', url: 'u' },
    fsLike,
    api: noApiRoad,
    download: async (url, dest) => {
      fsLike.files.set(dest, 'zip');
    },
    run: (cmd, args) => {
      const dest = args[args.length - 1];
      const inner = path.join(dest, 'aidog-portable-macos');
      fsLike.mkdirSync(inner);
      fsLike.dirs.add(path.join(inner, 'web'));
      fsLike.files.set(path.join(inner, 'web', 'server.py'), 'print(1)');
      return true;
    },
  });
  assert.equal(res.ok, true, JSON.stringify(res));
  assert.ok(fsLike.files.has(path.join(TARGET, 'web', 'server.py')));
});

// ---------------------------------------------------------------------------
// The downloader itself. Loopback only: a node http server, no network.
// ---------------------------------------------------------------------------

import http from 'node:http';
import fsReal from 'node:fs';
import os from 'node:os';

function serve(handler) {
  const server = http.createServer(handler);
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      resolve({
        url: `http://127.0.0.1:${server.address().port}`,
        close: () => server.close(),
      });
    });
  });
}

test('HUB-12: the downloader streams a real body to disk and counts the bytes', async () => {
  const body = Buffer.alloc(4096, 7);
  const site = await serve((req, res) => {
    res.writeHead(200, { 'content-length': body.length });
    res.end(body);
  });
  const dir = fsReal.mkdtempSync(path.join(os.tmpdir(), 'hub12-dl-'));
  const dest = path.join(dir, 'asset.zip');
  const seen = [];
  try {
    const wrote = await fetchMod.downloadTo(site.url + '/asset.zip', dest,
      (got, total) => seen.push([got, total]));
    const onDisk = fsReal.readFileSync(dest);
    assert.equal(wrote, body.length);
    assert.equal(onDisk.length, body.length);
    assert.equal(seen.length, 1);
    assert.deepEqual(seen[0], [body.length, body.length]);
  } finally {
    site.close();
    fsReal.rmSync(dir, { recursive: true, force: true });
  }
});

test('HUB-12: the downloader follows the release redirect the product relies on', async () => {
  const body = Buffer.from('PK\x03\x04 payload');
  const target = await serve((req, res) => {
    res.writeHead(200, { 'content-length': body.length });
    res.end(body);
  });
  const front = await serve((req, res) => {
    res.writeHead(302, { location: target.url + '/real.zip' });
    res.end();
  });
  const dir = fsReal.mkdtempSync(path.join(os.tmpdir(), 'hub12-redir-'));
  const dest = path.join(dir, 'asset.zip');
  try {
    await fetchMod.downloadTo(front.url + '/latest/download/asset.zip', dest);
    assert.equal(fsReal.readFileSync(dest).toString(), body.toString());
  } finally {
    front.close();
    target.close();
    fsReal.rmSync(dir, { recursive: true, force: true });
  }
});

test('HUB-12: a 404 fails loudly and writes no file at all', async () => {
  const site = await serve((req, res) => {
    res.writeHead(404);
    res.end('not here');
  });
  const dir = fsReal.mkdtempSync(path.join(os.tmpdir(), 'hub12-404-'));
  const dest = path.join(dir, 'asset.zip');
  try {
    await assert.rejects(() => fetchMod.downloadTo(site.url + '/nope.zip', dest), /HTTP 404/);
    assert.equal(fsReal.existsSync(dest), false, 'nothing is created before the archive is known good');
    let aborted = false;
    const hangFetch = (_url, init) => new Promise((_resolve, reject) => {
      init.signal.addEventListener('abort', () => {
        aborted = true;
        reject(new Error('aborted'));
      });
    });
    await assert.rejects(
      () => fetchMod.downloadTo('http://stall.invalid/x.zip', dest, null,
        { fetch: hangFetch, timeoutMs: 40 }),
      /download timed out/);
    assert.equal(aborted, true, 'a stalled download must abort instead of hanging busy');
    assert.equal(fsReal.existsSync(dest), false);
  } finally {
    site.close();
    fsReal.rmSync(dir, { recursive: true, force: true });
  }
});

// ---------------------------------------------------------------------------
// Car HUB-13: two roads, because `github.com` is the part that fails.
// ---------------------------------------------------------------------------

test('HUB-13: the direct road is tried first and a success never touches the api', async () => {
  const fsLike = fakeFs();
  const order = [];
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'a.zip', url: 'https://example.invalid/a.zip' },
    fsLike,
    download: async (url, dest) => {
      order.push(['direct', url]);
      fsLike.files.set(dest, 'zip');
    },
    api: async (name) => {
      order.push(['api', name]);
      throw new Error('should not be reached');
    },
    run: (cmd, args) => {
      const dest = args[args.length - 1];
      const inner = path.join(dest, 'aidog-portable-macos');
      fsLike.mkdirSync(inner);
      fsLike.files.set(path.join(inner, 'web', 'server.py'), 'print(1)');
      return true;
    },
  });
  assert.equal(res.ok, true, JSON.stringify(res));
  assert.deepEqual(order, [['direct', 'https://example.invalid/a.zip']]);
});

test('HUB-13: when the direct road fails the api road finishes the install', async () => {
  const fsLike = fakeFs();
  const asked = [];
  const res = await fetchMod.install({
    plan: { platform: 'darwin', arch: 'arm64', dir: TARGET, name: 'aidog-portable-macos.zip', url: 'u' },
    fsLike,
    download: async () => {
      throw new Error('ETIMEDOUT');
    },
    api: async (name, dest, onProgress) => {
      asked.push(name);
      fsLike.files.set(dest, 'zip');
      if (onProgress) onProgress(ZIP.length, ZIP.length);
    },
    run: (cmd, args) => {
      const dest = args[args.length - 1];
      const inner = path.join(dest, 'aidog-portable-macos');
      fsLike.mkdirSync(inner);
      fsLike.files.set(path.join(inner, 'web', 'server.py'), 'print(1)');
      fsLike.files.set(path.join(inner, 'VERSION'), '0.5.175');
      return true;
    },
  });
  assert.equal(res.ok, true, JSON.stringify(res));
  assert.deepEqual(asked, ['aidog-portable-macos.zip'], 'the api road is asked for THIS machine asset');
  assert.equal(fsLike.files.get(path.join(TARGET, 'VERSION')), '0.5.175');
  assert.ok(res.dir === TARGET);
});

test('HUB-13: both roads failing names each one, and leaves nothing behind', async () => {
  const fsLike = fakeFs();
  const res = await fetchMod.install({
    plan: { platform: 'win32', arch: 'x64', dir: TARGET, name: 'a.zip', url: 'u' },
    fsLike,
    download: async () => {
      throw new Error('ECONNRESET');
    },
    api: async () => {
      throw new Error('HTTP 403');
    },
    run: () => true,
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, 'download');
  assert.match(res.detail, /direct: ECONNRESET/);
  assert.match(res.detail, /api: HTTP 403/);
  assert.equal(fsLike.existsSync(TARGET), false);
  assert.ok(fsLike.removed.some((p) => p.includes('.aidog-install-')));
});

test('HUB-13: the api road resolves the asset by name, then streams it as bytes', async () => {
  const body = Buffer.concat([ZIP, Buffer.alloc(2048, 3)]);
  const seen = [];
  const site = await serve((req, res) => {
    seen.push([req.url, req.headers.accept, req.headers.authorization]);
    if (req.url === '/latest') {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({
        tag_name: 'v0.5.175',
        assets: [
          { id: 11, name: 'aidog-portable-linux.zip' },
          { id: 22, name: 'aidog-portable-macos.zip' },
        ],
      }));
      return;
    }
    if (req.url === '/assets/22') {
      res.writeHead(302, { location: site.url + '/blob/22' });
      res.end();
      return;
    }
    if (req.url === '/blob/22') {
      res.writeHead(200, { 'content-length': body.length });
      res.end(body);
      return;
    }
    res.writeHead(404);
    res.end('no');
  });
  const dir = fsReal.mkdtempSync(path.join(os.tmpdir(), 'hub13-api-'));
  const dest = path.join(dir, 'asset.zip');
  const progress = [];
  try {
    const wrote = await fetchMod.apiDownload(
      'aidog-portable-macos.zip',
      dest,
      (got, total) => progress.push([got, total]),
      (url, init) => fetch(String(url).replace(fetchMod.API_ROOT, site.url), init),
    );
    assert.equal(wrote, body.length);
    assert.equal(fsReal.readFileSync(dest).length, body.length);
    assert.equal(seen[0][0], '/latest');
    assert.match(String(seen[0][1]), /github/);
    assert.equal(seen[1][0], '/assets/22', 'the id comes from the name, not from a guess');
    assert.equal(seen[1][1], 'application/octet-stream', 'the API only streams with that Accept');
    assert.equal(seen[2][0], '/blob/22', 'the redirect is followed');
    assert.deepEqual(progress.at(-1), [body.length, body.length]);
  } finally {
    site.close();
    fsReal.rmSync(dir, { recursive: true, force: true });
  }
});

test('HUB-13: the api road refuses when the current release does not list the asset', async () => {
  const site = await serve((req, res) => {
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ assets: [{ id: 1, name: 'something-else.zip' }] }));
  });
  const dir = fsReal.mkdtempSync(path.join(os.tmpdir(), 'hub13-miss-'));
  try {
    await assert.rejects(
      () => fetchMod.apiDownload('aidog-portable-macos.zip', path.join(dir, 'a.zip'), null,
        (url, init) => fetch(String(url).replace(fetchMod.API_ROOT, site.url), init)),
      /is not in the latest release/,
    );
    assert.equal(fsReal.existsSync(path.join(dir, 'a.zip')), false);
  } finally {
    site.close();
    fsReal.rmSync(dir, { recursive: true, force: true });
  }
});
