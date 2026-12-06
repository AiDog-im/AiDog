// Offline contract test for the pulse auto-sync Pages Function
// (site/functions/api/gh.js). No network: global fetch, Date.now, the edge
// cache and env.ASSETS are all replaced with in-memory doubles, so this
// runs in CI and on the deploy machine alike.
//
//   node tests/site_pulse.mjs     (rc 0 = all pass)
//
// Covers (astra audit 2026-12-06, findings 1/2/3/5): live shape + teaser
// parity with the deploy snapshot, edge TTL from the RESPONSE's
// Cache-Control (the Cloudflare Cache API contract) with expiry, in-flight
// coalescing (one GitHub burst for concurrent cold reads), failure
// cooldown, honest 404-release null, shape drift degrading to the dated
// snapshot, validated-snapshot-only fallback, and the honest uncached 503.
import assert from "node:assert/strict";
import { readdirSync } from "node:fs";
import { join } from "node:path";

const REPO_URL = "https://api.github.com/repos/AiDog-im/AiDog";
const REL_URL = REPO_URL + "/releases/latest";
const DISC_URL = REPO_URL + "/discussions?per_page=100";
const CACHE_KEY = "https://aidog.im/api/gh";

// Controllable clock: the function reads Date.now() for TTL/cooldown rules.
const T0 = 1_800_000_000_000;
let now = T0;
const realDateNow = Date.now;
Date.now = () => now;
const advance = (ms) => { now += ms; };

const state = {
  fetches: [],
  repo: { stargazers_count: 5, forks_count: 0, subscribers_count: 0 },
  release: { tag_name: "v0.5.121", body: "## Release notes line one\n\nsecond block" },
  discussions: new Array(8).fill({ number: 1 }),
  githubDown: false,
  snapshot: null, // text served by env.ASSETS; null = snapshot missing
  snapshotInvalid: false, // serve a 200 with a WRONG shape
  snapshotDown: false,
  store: new Map(), // url -> {body, status, headers, expiresAt}
};

function parseMaxAge(headers) {
  const m = /max-age=(\d+)/.exec(headers["cache-control"] || "");
  return m ? Number(m[1]) : null;
}

globalThis.fetch = async (url) => {
  const u = String(url);
  state.fetches.push(u);
  if (state.githubDown) throw new Error("network down");
  const json = (body, status = 200) =>
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    });
  if (u === REL_URL) {
    if (state.release === null) return json({}, 404);
    return json(state.release);
  }
  if (u === DISC_URL) return json(state.discussions);
  if (u === REPO_URL) return json(state.repo);
  throw new Error("unexpected fetch: " + u);
};

globalThis.caches = {
  default: {
    async match(key) {
      const hit = state.store.get(String(key.url));
      if (!hit) return undefined;
      if (hit.expiresAt !== null && now >= hit.expiresAt) {
        state.store.delete(String(key.url)); // expired, like the edge
        return undefined;
      }
      return new Response(hit.body, { status: hit.status, headers: hit.headers });
    },
    async put(key, res) {
      // Cloudflare's Cache API honors the response's Cache-Control — an
      // options argument is NOT the TTL mechanism (docs, runtime-apis/cache).
      const headers = Object.fromEntries(res.headers);
      const maxAge = parseMaxAge(headers);
      state.store.set(String(key.url), {
        body: await res.text(),
        status: res.status,
        headers,
        expiresAt: maxAge === null ? null : now + maxAge * 1000,
      });
    },
  },
};

const env = {
  ASSETS: {
    async fetch() {
      if (state.snapshotDown) throw new Error("assets down");
      if (state.snapshot === null) return new Response("missing", { status: 404 });
      if (state.snapshotInvalid) {
        return new Response("{}", {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(state.snapshot, {
        status: 200,
        headers: { "content-type": "application/json; charset=utf-8" },
      });
    },
  },
};

const { onRequestGet } = await import("../site/functions/api/gh.js");
const req = new Request("https://aidog.im/api/gh");
const call = () => onRequestGet({ request: req, env });

const VALID_SNAPSHOT = JSON.stringify({
  fetched_at: "2026-12-06T01:04:31Z",
  repo: "AiDog-im/AiDog",
  url: "https://github.com/AiDog-im/AiDog",
  version: "0.5.120",
  notes_teaser: "old",
  stars: 5,
  forks: 0,
  watchers: 0,
  discussions: 8,
});

function reset({ keepClock = false } = {}) {
  state.fetches = [];
  state.store = new Map();
  state.githubDown = false;
  state.snapshot = null;
  state.snapshotInvalid = false;
  state.snapshotDown = false;
  state.release = { tag_name: "v0.5.121", body: "## Release notes line one\n\nsecond block" };
  state.discussions = new Array(8).fill({ number: 1 });
  state.repo = { stargazers_count: 5, forks_count: 0, subscribers_count: 0 };
  // Jump far ahead so a prior scenario's cooldown/TTL never bleeds in.
  if (!keepClock) advance(10 * 60 * 1000);
}

/* 1. live path: exact /data/gh.json shape, source header, TTL in headers */
reset();
{
  const res = await call();
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-pulse-source"), "live");
  assert.equal(res.headers.get("cache-control"), "public, max-age=600");
  const d = await res.json();
  assert.equal(d.version, "0.5.121");
  assert.equal(d.notes_teaser, "Release notes line one"); // "# " stripped, like deploy
  assert.equal(d.stars, 5);
  assert.equal(d.forks, 0);
  assert.equal(d.watchers, 0);
  assert.equal(d.discussions, 8);
  assert.equal(d.repo, "AiDog-im/AiDog");
  assert.match(d.fetched_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
  assert.equal(state.fetches.length, 3);
}

/* 2. edge cache: a second call never touches GitHub */
{
  const before = state.fetches.length;
  const res = await call();
  assert.equal(res.headers.get("x-pulse-source"), "live");
  assert.equal((await res.json()).version, "0.5.121");
  assert.equal(state.fetches.length, before, "cache hit must not refetch GitHub");
}

/* 3. TTL comes from the stored Cache-Control: past600s the cache is cold
      and the function refreshes from GitHub again */
{
  advance(601 * 1000);
  const before = state.fetches.length;
  const res = await call();
  assert.equal(res.headers.get("x-pulse-source"), "live");
  assert.equal(state.fetches.length, before + 3, "expired entry must refetch");
  assert.equal((await res.json()).version, "0.5.121");
}

/* 4. teaser truncation parity (180 chars + ellipsis, like deploy stage 0) */
reset();
{
  state.release = { tag_name: "v0.5.120", body: "x".repeat(200) };
  const d = await (await call()).json();
  assert.equal(d.notes_teaser.length, 181);
  assert.ok(d.notes_teaser.endsWith("\u2026"));
}

/* 5. no release published yet -> honest null, still live */
reset();
{
  state.release = null;
  const res = await call();
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-pulse-source"), "live");
  const d = await res.json();
  assert.equal(d.version, null);
  assert.equal(d.notes_teaser, null);
}

/* 6. discussions full page -> honest null, never a guessed total */
reset();
{
  state.discussions = new Array(100).fill({ number: 1 });
  const d = await (await call()).json();
  assert.equal(d.discussions, null);
}

/* 7. shape drift (missing counter) -> dated snapshot, never a fabricated 0 */
reset();
{
  state.repo = {};
  state.snapshot = VALID_SNAPSHOT;
  const res = await call();
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-pulse-source"), "snapshot");
  assert.equal(res.headers.get("cache-control"), "public, max-age=60");
  const d = await res.json();
  assert.equal(d.version, "0.5.120");
  assert.match(d.fetched_at, /^2026-12-06/); // stale-but-honest: own date
}

/* 8. GitHub down -> snapshot fallback (network-failure flavour) */
reset();
{
  state.githubDown = true;
  state.snapshot = VALID_SNAPSHOT;
  const res = await call();
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-pulse-source"), "snapshot");
  assert.equal((await res.json()).version, "0.5.120");
  // the fallback is cached (60s) and a repeat call is served from it
  const before = state.fetches.length;
  const again = await call();
  assert.equal(again.headers.get("x-pulse-source"), "snapshot");
  assert.equal(state.fetches.length, before, "cached fallback must not re-dial");
}

/* 9. failure cooldown: after a failed live attempt with NO snapshot, an
      immediate retry does not hammer GitHub (finding 2) */
reset();
{
  state.githubDown = true;
  state.snapshot = null;
  const res1 = await call();
  assert.equal(res1.status, 503);
  const burst = state.fetches.length;
  assert.ok(burst > 0, "the first call attempted GitHub");
  const res2 = await call();
  assert.equal(res2.status, 503);
  assert.equal(state.fetches.length, burst, "cooldown must block a re-dial");
  assert.equal(state.store.size, 0, "a 503 is never cached as data");
  // after the60s cooldown the live path is tried again
  advance(61 * 1000);
  await call();
  assert.ok(state.fetches.length > burst, "cooldown expiry re-enables live");
}

/* 10. malformed snapshot (200 with the wrong shape) is a MISS -> 503,
       never pulse data (finding 3) */
reset();
{
  state.githubDown = true;
  state.snapshotInvalid = true;
  const res = await call();
  assert.equal(res.status, 503);
  const d = await res.json();
  assert.ok(d.error);
  assert.equal(d.version, undefined);
}

/* 11. concurrent cold reads coalesce into ONE GitHub burst (finding 2) */
reset();
{
  const before = state.fetches.length;
  const [a, b] = await Promise.all([call(), call()]);
  assert.equal(a.headers.get("x-pulse-source"), "live");
  assert.equal(b.headers.get("x-pulse-source"), "live");
  assert.equal(state.fetches.length, before + 3,
    "two concurrent misses must share one refresh");
  assert.equal((await a.json()).version, "0.5.121");
  assert.equal((await b.json()).version, "0.5.121");
}

Date.now = realDateNow;
console.log(
  "PASS pulse live shape, teaser parity, header TTL expiry, coalescing, " +
    "cooldown, honest nulls, validated snapshot fallback and honest 503"
);
