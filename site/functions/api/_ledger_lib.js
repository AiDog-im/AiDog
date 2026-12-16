// Shared helpers for the D2 usage-ledger Pages Functions.
// (Underscore prefix = not a route; imported by ledger.js / stats.js and by
// the offline node probe tmp/d2_lib_probe.mjs.)
//
// The privacy whitelist is enforced HERE, once, for every writer:
// a report is exactly {v, install_id, day, requests, tokens{in,out},
// models[{model,requests,in,out}], scenarios{chat,coding,research,voice,
// publishing}}. Unknown keys are dropped, wrong types are refused. Prompts,
// file names, paths, URLs and credentials have no representation in this
// schema at all (docs/design/usage_ledger_design.md §5).

export const SCENARIOS = ["chat", "coding", "research", "voice", "publishing"];
export const MODELS_MAX = 32;
export const MODEL_NAME_MAX = 100;
export const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
export const INSTALL_ID_RE = /^[A-Za-z0-9_-]{8,64}$/;

export function json(body, status) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "access-control-allow-origin": "*"
    }
  });
}

function boundedInt(value, min, max) {
  return typeof value === "number" && Number.isInteger(value) &&
    value >= min && value <= max;
}

// Day window: reports for a real date, never in the future (+1d slack for
// UTC edges), never older than 400 days (client retention is 90).
export function dayOk(day, nowMs) {
  if (typeof day !== "string" || !DAY_RE.test(day)) return false;
  const t = Date.parse(day + "T00:00:00Z");
  if (!Number.isFinite(t)) return false;
  return t <= nowMs + 86400000 && t >= nowMs - 400 * 86400000;
}

// Strict whitelist validation -> {ok:true, value} | {ok:false, error}.
export function validateReport(doc, nowMs) {
  nowMs = typeof nowMs === "number" ? nowMs : Date.now();
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) {
    return { ok: false, error: "report must be an object" };
  }
  if (doc.v !== 1) return { ok: false, error: "unsupported report version" };
  if (typeof doc.install_id !== "string" || !INSTALL_ID_RE.test(doc.install_id)) {
    return { ok: false, error: "bad install_id" };
  }
  if (!dayOk(doc.day, nowMs)) return { ok: false, error: "bad day" };
  if (!boundedInt(doc.requests, 0, 10000000)) {
    return { ok: false, error: "bad requests" };
  }
  const tok = doc.tokens;
  if (!tok || typeof tok !== "object" ||
      !boundedInt(tok.in, 0, 1e15) || !boundedInt(tok.out, 0, 1e15)) {
    return { ok: false, error: "bad tokens" };
  }
  const models = [];
  if (!Array.isArray(doc.models) || doc.models.length > MODELS_MAX) {
    return { ok: false, error: "bad models" };
  }
  for (const m of doc.models) {
    if (!m || typeof m !== "object" || Array.isArray(m)) {
      return { ok: false, error: "bad model row" };
    }
    if (typeof m.model !== "string" || m.model.length === 0 ||
        m.model.length > MODEL_NAME_MAX) {
      return { ok: false, error: "bad model name" };
    }
    if (!boundedInt(m.requests, 0, 10000000) ||
        !boundedInt(m.in, 0, 1e15) || !boundedInt(m.out, 0, 1e15)) {
      return { ok: false, error: "bad model counts" };
    }
    models.push({ model: m.model, requests: m.requests, in: m.in, out: m.out });
  }
  const scenarios = {};
  for (const key of SCENARIOS) scenarios[key] = 0;
  if (doc.scenarios !== undefined) {
    const sc = doc.scenarios;
    if (!sc || typeof sc !== "object" || Array.isArray(sc)) {
      return { ok: false, error: "bad scenarios" };
    }
    for (const key of SCENARIOS) {
      if (sc[key] === undefined) continue;
      if (!boundedInt(sc[key], 0, 1e9)) return { ok: false, error: "bad scenario count" };
      scenarios[key] = sc[key];
    }
  }
  return {
    ok: true,
    value: {
      v: 1,
      install_id: doc.install_id,
      day: doc.day,
      requests: doc.requests,
      tokens: { in: tok.in, out: tok.out },
      models,
      scenarios
    }
  };
}

// Aggregates exclude canary rows: verification probes own install ids that
// start with "_" (reserved by convention, documented in the design doc).
export const REAL_ROW = "substr(install_id, 1, 1) <> '_'";
export const PROBE_ROW = "substr(install_id, 1, 1) = '_'";

// ---- edge cache (ops car, 2026-12-14) --------------------------------------
// D1 bills ROW READS, and every cold /api/stats call scans the ledger table
// (aggregates + a 5000-row model read). The per-isolate cache below only helps
// a warm isolate, and Cloudflare runs many; a crawler could therefore turn one
// URL into thousands of full scans. A real account elsewhere blew its free
// 5,000,000-row/day budget this way. One shared edge entry per URL per TTL
// fixes it at the layer that sees all requests.
//
// Keyed on the fixed production origin on purpose: the same site answers on
// aidog.im and on the pages.dev host, and they must not each hold a copy.
const EDGE_ORIGIN = "https://aidog.im";

export async function edgeCached(request, ttlSeconds, produce) {
  const cache = typeof caches !== "undefined" ? caches.default : null;
  if (!cache) return produce();
  let path = "/";
  try {
    path = new URL(request.url).pathname;
  } catch (err) {
    return produce();
  }
  const key = new Request(EDGE_ORIGIN + path);
  try {
    const hit = await cache.match(key);
    if (hit) {
      // Tell the truth about where this answer came from — the deploy check
      // and any future on-call both need to see a hit, not infer one.
      const out = new Response(hit.body, hit);
      out.headers.set("x-edge-cache", "hit");
      return out;
    }
  } catch (err) {
    /* cache unavailable in this runtime: serve fresh, never fail the request */
  }
  const res = await produce();
  if (res && res.status === 200) {
    // The caller is a browser or a monitor; both may hold it too.
    try {
      res.headers.set("Cache-Control", "public, max-age=" + ttlSeconds);
    } catch (err) {
      /* immutable headers: the edge copy below still gets them */
    }
    try {
      const copy = new Response(res.clone().body, res);
      copy.headers.set("Cache-Control", "public, max-age=" + ttlSeconds);
      copy.headers.set("x-edge-cache", "miss");
      await cache.put(key, copy);
    } catch (err) {
      /* a failed put must never fail the read */
    }
  }
  return res;
}
