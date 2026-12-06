// Pages Function — GET /api/gh: the home page's GitHub pulse with true
// auto-sync (owner report, 2026-12-06: the bottom-of-page GitHub version
// could lag a release, because site/data/gh.json is written only when the
// site itself is deployed).
//
//   GET /api/gh -> 200, the exact /data/gh.json shape:
//     {fetched_at, repo, url, version, notes_teaser, stars, forks,
//      watchers, discussions}
//   GitHub unreachable / rate-limited / shape drift ->
//     the deploy-time static snapshot (/data/gh.json) — stale-but-honest:
//     it carries its own fetched_at, and it is VALIDATED before serving
//     (a malformed asset is a miss, never pulse data).
//   Neither available -> 503 {"error": ...}; the page hides the card and
//     never shows a made-up number (main.js contract unchanged).
//
// Design constraints (astra audit 2026-12-06, findings 1-3):
//   * unauthenticated GitHub REST only — no token at the edge, so this
//     public endpoint adds zero credential surface;
//   * edge TTL lives in the RESPONSE's Cache-Control (max-age=600 live,
//     60 for the snapshot fallback): Cloudflare's Cache API honors the
//     headers on the response passed to put(), not an options argument —
//     this is what actually bounds GitHub calls to ~6/hour/colo;
//   * one in-flight refresh per isolate + a failure cooldown: concurrent
//     cold reads share one GitHub burst, and a failing upstream is not
//     hammered by every page view;
//   * the cache key is a FIXED url — no request input can influence what
//     is stored for other visitors (no cache poisoning surface).

const API = "https://api.github.com";
const REPO = "AiDog-im/AiDog";
const LIVE_MAX_AGE_S = 600;   // edge TTL for a fresh pulse (in Cache-Control)
const SNAPSHOT_MAX_AGE_S = 60; // the fallback re-checks within a minute
const FAIL_COOLDOWN_MS = 60000;   // after a failed refresh, do not re-dial
const CACHELESS_GAP_MS = 60000;   // without a working cache, min gap between live attempts
const TIMEOUT_MS = 5000;

// One refresh per isolate at a time; every concurrent caller awaits the
// same promise (finding 2: two cold reads must not both dial GitHub).
let inflight = null;
let lastLiveFailAt = 0;
let lastLiveAttemptAt = 0;
let cacheAlive = true;

function isPulseShape(d) {
  if (!d || typeof d !== "object") return false;
  if (typeof d.fetched_at !== "string" || d.fetched_at.indexOf("T") < 0) {
    return false;
  }
  for (const k of ["stars", "forks", "watchers"]) {
    const v = d[k];
    if (typeof v !== "number" || !Number.isInteger(v) || v < 0) return false;
  }
  if (!(d.version === null || (typeof d.version === "string" && d.version))) {
    return false;
  }
  if (!(d.notes_teaser === null || typeof d.notes_teaser === "string")) {
    return false;
  }
  if (!(d.discussions === null ||
        (typeof d.discussions === "number" && Number.isInteger(d.discussions) &&
         d.discussions >= 0))) {
    return false;
  }
  return typeof d.repo === "string" && typeof d.url === "string";
}

async function gh(path) {
  const r = await fetch(API + path, {
    headers: {
      accept: "application/vnd.github+json",
      "user-agent": "aidog-site-pulse",
      "x-github-api-version": "2022-11-28",
    },
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!r.ok) {
    const err = new Error("github http " + r.status);
    err.status = r.status;
    throw err;
  }
  return r.json();
}

// First non-empty release-notes line, stripped and truncated exactly like
// the deploy-time snapshot in deploy/deploy_site.sh (stage 0) so the live
// path and the fallback render the same teaser for the same release.
function firstLine(body) {
  for (const raw of String(body || "").split("\n")) {
    const line = raw.trim().replace(/^#+/, "").replace(/^\*+/, "").trim();
    if (line) return line.length <= 181 ? line : line.slice(0, 180) + "\u2026";
  }
  return null;
}

async function livePulse() {
  const [repo, rel, disc] = await Promise.all([
    gh(`/repos/${REPO}`),
    gh(`/repos/${REPO}/releases/latest`).catch((e) => {
      if (e && e.status === 404) return null; // no release published yet: honest null
      throw e;
    }),
    gh(`/repos/${REPO}/discussions?per_page=100`).catch(() => null),
  ]);
  const version = rel
    ? String(rel.tag_name || "").replace(/^v/, "") || null
    : null;
  const discussions = Array.isArray(disc)
    ? (disc.length >= 100 ? null : disc.length)
    : null;
  const doc = {
    fetched_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
    repo: REPO,
    url: "https://github.com/" + REPO,
    version,
    notes_teaser: rel ? firstLine(rel.body) : null,
    stars: repo.stargazers_count,
    forks: repo.forks_count,
    watchers: repo.subscribers_count,
    discussions,
  };
  if (!isPulseShape(doc)) {
    // Shape drift must degrade to the dated snapshot, never to a zero.
    throw new Error("unexpected github shape");
  }
  return doc;
}

function pulseResponse(doc, source, maxAgeS) {
  return new Response(JSON.stringify(doc) + "\n", {
    status: 200,
    headers: {
      "content-type": "application/json; charset=utf-8",
      // THIS header IS the edge TTL: the Cache API honors the response's
      // Cache-Control on put() (see header note at the top of this file).
      // main.js fetches with cache:"no-cache", so browsers always revalidate
      // and a short client-facing age would buy nothing.
      "cache-control": "public, max-age=" + maxAgeS,
      "access-control-allow-origin": "*",
      "x-pulse-source": source,
    },
  });
}

// The deploy-time asset, validated: a malformed snapshot (200 with an empty
// object, HTML error page, missing counters) is a MISS, never pulse data
// (finding 3). Returns the parsed doc or null.
async function snapshotDoc(env, requestUrl) {
  try {
    if (!env || !env.ASSETS) return null;
    const snap = await env.ASSETS.fetch(new URL("/data/gh.json", requestUrl));
    if (!snap.ok) return null;
    const doc = await snap.json();
    return isPulseShape(doc) ? doc : null;
  } catch {
    return null;
  }
}

// One shared refresh per isolate; resolves to the validated doc and has
// already stored it in the edge cache (so a later cold read hits cache,
// not GitHub).
function sharedRefresh(cache, key) {
  lastLiveAttemptAt = Date.now();
  return livePulse().then(async (doc) => {
    try {
      if (cache) await cache.put(key, pulseResponse(doc, "live", LIVE_MAX_AGE_S));
    } catch {
      /* caching is an optimization, never a correctness requirement */
    }
    return doc;
  }, (e) => {
    lastLiveFailAt = Date.now();
    throw e;
  });
}

export async function onRequestGet({ request, env }) {
  // Fixed key across both site domains; caches.default may be unavailable
  // in some runtimes, in which case a gap rule below bounds the live path.
  const key = new Request("https://aidog.im/api/gh");
  const cache = typeof caches !== "undefined" ? caches.default : null;
  if (cache) {
    try {
      const hit = await cache.match(key);
      if (hit) return hit;
    } catch {
      cacheAlive = false; // sticky for this isolate: fall back to the gap rule
    }
  }

  const now = Date.now();
  const cooledDown = now - lastLiveFailAt < FAIL_COOLDOWN_MS;
  const cachelessGap = !cacheAlive && now - lastLiveAttemptAt < CACHELESS_GAP_MS;
  let liveDoc = null;
  if (!cooledDown && !cachelessGap) {
    if (!inflight) inflight = sharedRefresh(cache, key);
    const p = inflight;
    try {
      liveDoc = await p;
    } catch {
      /* fall through to the dated snapshot */
    } finally {
      if (inflight === p) inflight = null;
    }
    if (liveDoc) return pulseResponse(liveDoc, "live", LIVE_MAX_AGE_S);
  }

  // GitHub failed, is cooling down, or the cache is unavailable: the
  // deploy-time snapshot is the honest fallback — validated, dated, and
  // re-checked within a minute so a recovery is not held hostage to the
  // edge TTL.
  const snap = await snapshotDoc(env, request.url);
  if (snap) {
    const res = pulseResponse(snap, "snapshot", SNAPSHOT_MAX_AGE_S);
    if (cache) {
      try {
        await cache.put(key, res.clone());
      } catch {
        /* best effort */
      }
    }
    return res;
  }
  return new Response(JSON.stringify({ error: "pulse unavailable" }) + "\n", {
    status: 503,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}
