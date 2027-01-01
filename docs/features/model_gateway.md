# Model gateway management (structured endpoints, rotation, rate caps, self-metering) — 0.5.55

The 0.5.54 console could only express the failover chain as ONE text line
(`mycore.upstreams`) and had a single primary `base_url`/`model`; usage
numbers came from an external metrics source most end users do not run. This
car (owner directive 2026-10-27 #4) turns the Model card into a real
management panel — structured endpoints, per-key credential pools, candidate
rotation, sliding-window rate caps and a SELF-METERED usage/cost block — with
**no new process**: everything rides the existing failover kernel
(`mycore.modeltier` v2) and the console the product already ships.

Design source of truth: the owner's three decisions (2026-10-28) —
management panel (not a local proxy process), one slot per key, full feature
set in one car; product-native metering as the data source; dual-track
compatibility with the one-line spec.

## 1. Structured chain — `settings.mycore.endpoints`

```jsonc
"endpoints": [
  { "url": "https://api.example/v1",     // required, http(s)+host
    "model": "some-model",               // optional, inherits primary
    "keys": ["MODEL_UP_K1", "MODEL_UP_K2"] }  // optional slot names (<= 8)
]
```

* Grammar lives in `mycore.modeltier.parse_endpoints()` and answers with the
  same chat-safe `entry N` reasons as the one-line parser (never a URL, slot
  value or model id from the input).
* **Key allowlist is deliberately narrower than the one-line spec**:
  `MODEL_API_KEY | MODEL_UP_K[1-8]` only
  (`KEY_SLOT_ALLOW_RE`). `OPENAI_API_TOKEN` — the console's INBOUND `/v1`
  gate token — is excluded on purpose: it is never an outbound key, and
  every name in this list is a value this server may send to an
  operator-chosen external host. The one-line/env path keeps its
  operator-level grammar (any env-var name, except that same gate token) —
  a settings write can never aim a sensitive
  non-model slot (channel/bot/GH tokens) at an operator-chosen URL. This
  defense-in-depth boundary is stated, not accidental.
* Keys reuse `Upstream.key_env` verbatim (`",".join(keys)`), so chain /
  units / failover / health behave byte-identically downstream.

**Dual-track precedence** (`mycore.cli.resolve_model_config`):
`env MYCORE_UPSTREAMS` > `settings.mycore.endpoints` > `settings.mycore.upstreams`.
One PATCH carrying BOTH tracks non-empty is refused 400 (the console clears
the other side on save); a hand-edited document holding both loads fine and
`load_settings()` keeps both so the render matches cli's endpoints-win.

## 2. Rotation and rate caps

| Key | Values | Default |
|---|---|---|
| `mycore.rotation` | `""` / `ordered` / `round_robin` | `""` = today's primary-first order |
| `mycore.max_rpm` | int 0..1000 (0 = off) | 0 |
| `mycore.max_tpm` | int 0..10_000_000 (0 = off) | 0 |
| `mycore.endpoints[i].rpm` | int 0..1000, **optional** | absent = inherit `max_rpm` |
| `mycore.endpoints[i].tpm` | int 0..10_000_000, **optional** | absent = inherit `max_tpm` |

**Per-endpoint caps (v0.5.124).** A structured endpoint may carry its OWN
sliding-window thresholds. Three states, deliberately distinguishable:

| Declared on the entry | Meaning for that endpoint |
|---|---|
| field absent | **inherit** the global `mycore.max_rpm` / `max_tpm` |
| `rpm: N` / `tpm: M` (>0) | this endpoint's own cap, whatever the globals say |
| `rpm: 0` / `tpm: 0` | **no cap here** (exempt this endpoint, e.g. a local one) |

* One resolver decides everything — `ModelConfig.caps_for(base_url)`
  (declared wins, else the global knobs) feeds the candidate gate, the
  request counter and the token counter, so the three can never disagree.
  `ModelConfig.has_caps()` keeps a cap-free config byte-identical to the
  pre-0.5.55 wire (no window bookkeeping at all).
* Grammar lives in `modeltier.parse_endpoints()` (same chat-safe reasons as
  every other entry error; `bool` refused — `True` is not a cap). The server
  route validates through it, so `POST /api/settings` answers 400 for
  `rpm: true` / `rpm: 99999` naming the field.
* The primary endpoint and the one-line/env track keep the global knobs
  (they have no place to declare a cap); a per-endpoint cap only ever
  *narrows or exempts* a listed endpoint.
* Console: each route row carries its own `rpm` / `tpm` pair under the key
  chips (`.ep-caps`, `#epList .ep-cap-*`). Empty field = inherit, `0` = no
  cap, and only declared values enter the settings payload — an untouched
  row never invents a cap.
* `GET /api/mycore/endpoints` echoes `rpm`/`tpm` on the rows that declare
  them (numbers, never a URL); `GET /api/capabilities` carries
  `mycore.gateway.endpoint_caps_count` (a count, no values).

* **RotationState** (`modeltier`, process-shared, thread-safe): with
  `round_robin`, `ChatClient._candidates()` starts each call at the next
  offset of the surviving unit list — the chain walks instead of hammering
  the primary. `ordered`/`""` skips the rotation entirely (wire unchanged).
* **RateRegistry** (`modeltier`, mirrors `HealthRegistry`'s injectable
  clock): a 60s sliding window per **(endpoint, key slot)** for requests
  (counted at attempt start) and tokens (provider-reported, counted at
  success — never estimated). Caps are global knobs, windows are per unit,
  so one hot key does not starve another.
* Candidate filter order: cooling skip (v2) → rate skip → rotation. When
  EVERY remaining unit is at a cap, the **least-limited** one is still
  attempted — the same never-silent-stop rule as the cooldown path. Since
  v0.5.124 the skip/pressure comparison uses each unit's OWN thresholds
  (`caps_for`), so an exempt endpoint is never skipped and a capped one is
  never compared against a foreign limit.
* Honest scope: in-process only (no cross-process persistence), same as
  cooldown state.

## 3. Self-metered usage & cost — `mycore/meter.py`

Every chat attempt appends one JSONL row to
`<state>/model_usage/<UTC-day>.jsonl`: `{ts, day, ep, model, ok[, ms, in,
out, cached, err]}` — endpoint URL, model id and counts only; **no key
material can enter a row** (the source data never reaches the module).

* **Inert by default**: nothing is written until `activate()` runs from the
  three process entries (`mycore.service`, `mycore.cli`, `web.server`), so
  the offline suites have zero file side effects; `record()` on an inactive
  meter is a cheap no-op and every write is wrapped (a full disk drops a
  row, never breaks a call).
* Bounded: daily files, 90-day retention pruned on activate, 2048-char row
  cap, torn lines skipped on read.
* `meter.read(7)` aggregates requests/ok/fail/tokens per endpoint, model and
  day; rows that reported no usage are counted in `no_usage` — **never
  guessed as zero**.
* Prompt-cache accounting (G4, observe-only): a row carries the provider's
  own `cached` count when the response reported one; `meter.read()` sums
  those into `cached` and derives `cached_ratio = cached / in_tokens`. Both
  stay **null** while no row reported a cache count — a gateway that says
  nothing never becomes a measured 0% hit rate (a reported 0 is a fact and
  stays 0). We still send no cache directive of our own.
* `meter.estimate_cost(usage, pricing)` prices CNY per 1M tokens from
  `usage.model_pricing` (`{model_id | "default": {in, out}}`, exact match
  then default). A model with no price reports `cost: null` and is listed
  `unpriced` — the panel shows "no price configured" instead of inventing 0.
  Display currency conversion reuses the `/api/usage` FX machinery.

| Route | Gate | Contract |
|---|---|---|
| `GET /api/usage/self[?from=YYYY-MM-DD&to=YYYY-MM-DD]` | none (loopback) | `{available, window_days, requests, ok, fail, in/out/cached_tokens\|null, cached_ratio\|null, no_usage, by_endpoint[], by_model[], by_day{}, range:{from,to,clamped}\|null, pricing{configured,total_cny,per_model,unpriced}, display}`; `cached_tokens` and `cached_ratio` are the provider's own prompt-cache numbers and stay null when it reported none; both params travel together or neither — a malformed / impossible / inverted range → HTTP 400 `{ok:false, error}`; a span past the 90-day retention clamps the ask and reports `clamped:true`; no params → the historical 7-day face with `range:null`; inactive meter → `{available:false, reason}` |

The legacy `/api/usage` (external metrics + external pricing JSON) is
untouched — two sources, each honest about its own availability.

## 4. What left this machine, per turn (car V-8, 0.5.181)

Metering (`mycore/meter.py`) answers "how much did this install spend". It
cannot answer the question a person actually asks before trusting an agent:
**what did this turn send, and to whom?** `mycore/trust.py` answers that, and
answers only that.

* One `Turn` per console/desktop turn. `ChatClient(trust=turn)` books the
  attempt **before** the request leaves (so a failed attempt still reports the
  bytes it wrote) and adds the response body after the transport returns —
  both are the exact strings the transport moved, never a token-to-byte
  estimate.
* A loopback endpoint did not leave the machine: the receipt says
  `cloud: false` and names the host as `127.0.0.1`, instead of dressing a
  local call up as a cloud one.
* A size nobody measured is `null` + `""`, never `0 B`; a broken receipt can
  never break a call (every bookkeeping call is wrapped).
* Bounded: at most 16 attempts are remembered (`calls` still counts them all),
  so a failover chain cannot grow the receipt without limit.
* A turn with **no model call** (a zero-token state answer, a refusal, a tool
  that never reached a model) has **no receipt at all** — the surfaces hide the
  line rather than claim a request that never happened.

| Surface | Contract |
|---|---|
| `POST /api/chat` `done` frame | adds `trust: {calls, hosts[], cloud, sent_bytes, received_bytes, sent, received}` — `null` when no model call ran |
| console chat | one quiet line under the turn's meta line (`.chat-trust`): "left this machine: 12.3 kB to api.anthropic.com · 2 calls · 6.8 kB back" / zh "本轮外发：…"; hidden again on the next turn without a receipt |

The receipt carries a hostname, a call count and two byte sizes. It carries no
prompt, no answer, no path, no key, no port — and `host_of()` drops userinfo
and query strings before anything is recorded, so a URL with a credential
cannot leak one.

Gates: `test_trust_receipt` (core, 31 legs: formatting edges, host parsing,
local rules, aggregation, unknown-not-zero, the bounded list, the wire
bookings, a throwing receipt, both packs) · `TR1..TR16` (frontend, the line
painted, translated and cleared) · `V8-1..V8-8` (smoke, the real `done` frame,
its machine-readable shape and the zero-call `null`).

## 4. Faces

| Route | Gate | Contract |
|---|---|---|
| `GET /api/mycore/endpoints` | none (loopback) | `{source: env\|endpoints\|upstreams\|none\|invalid, endpoints:[{url, model, primary, keys:[{slot, set}]}], rotation, max_rpm, max_tpm, note, key_presence:{10 slots: bool}}` — slot NAMES + presence booleans only, values never |
| `GET /api/mycore/endpoints?view=cooldown` | none (loopback) | `{scope: "console-process", available, endpoints:[{index, slots:[{index, state[, label][, remaining_s]}]}]}`. Positions are 1-based; endpoint 1 is primary. Only catalog model slots have labels. No endpoint URLs, model IDs, custom slot names, or credential values. The full contract is in [endpoint_cooldown.md](endpoint_cooldown.md). |
| `POST /api/mycore/upstreams/test` | Bearer | now accepts `{url, slot}` — per-key probe of a model slot (`slot` alone → 400; non-model slot → 400; unset slot → 400). Capability is no more than save-then-test; the value resolves for ONE header in this frame (X5 rule unchanged) |
| `POST /api/secrets` | Bearer | additionally accepts `MODEL_UP_K[1-8]` (group `model`, value rule `^\S{8,}$`). **`GET /api/secrets` catalog unchanged (38 rows)** — the pool slots are managed from the Model panel, whose presence comes from `key_presence` |
| `POST /api/settings` | Bearer | `mycore.endpoints/rotation/max_rpm/max_tpm` + `usage.model_pricing` validated (`_validate_model_pricing`); bool rejected for the caps (`True` is not a cap) |
| `POST /api/models/discover` | Bearer | **D1 (round D)** `{base_url, api_key?}` → ONE read-only `GET {base}/models` → `{ok:true, base_url, count, total, truncated, auth, models:[{id}]}` \| `{ok:false, reason}`. `reason` is only an HTTP status, an exception class or a fixed guard word (`body-too-large` / `not-compatible` / `bad-url`); `base_url` is echoed WITHOUT userinfo/query/fragment |

### Settings → Model card

* **Endpoint manager**: one read-only PRIMARY row (its url/model live in the
  Kernel endpoint/model fields) + editable upstream rows — url, model, key
  chips (presence dot, click removes, `+ key slot…` select adds), per-row
  TEST (uses the row's first SET slot) and remove. Source chip:
  `ENV OVERRIDES` (read-only rows) / `CONFIG INVALID` (red + note) /
  `STRUCTURED` / `ONE-LINE`.
* **Key slot cooldowns** reads an on-open or manually refreshed snapshot for
  the effective configuration (not unsaved edits). `unobserved` means no
  backoff record in this process; `not-cooling` means the slot was observed
  but is not cooling, not that it is healthy. `cooling` includes seconds
  remaining at capture. An upstream with no explicit pool inherits the
  primary slot. The snapshot shares the actual registry used by web chat
  and the console's OpenAI-compatible handler: per-turn `ChatClient`
  instances default to the same module-level `SHARED_HEALTH`. Telegram,
  other service/CLI processes, and previous console processes are outside
  its scope. Reading does not call a provider, look up a key value, or
  change the registry. The `/api/status` aggregate remains unchanged.
* **KEY SLOTS** toggles the 10-slot pool: presence dots + a password input
  per slot writing through `POST /api/secrets` — the input is cleared the
  moment SET is pressed and the value never enters any other node (the UI
  probe greps the whole DOM for it).
* Rotation select + two cap inputs join the save payload only when they
  really changed (untouched form never rewrites the document).
* The old one-line field survives as a collapsed **Advanced** disclosure
  (same `#mycUpstreams` id — probes and old docs keep working).
* **Overview** gains a `SELF-METERED (7 DAYS)` block: requests / ok / fail /
  in / out / **cache read + cache hit** / cost chips + honest notes
  (unpriced models, no-usage count, truncation). Inactive meter = the whole
  block hidden, never fake zeros. The two cache chips (G4) show exactly what
  the provider reported: measured tokens and hit rate when it reports them,
  an em dash plus "provider reports no prompt-cache counts" when it does not
  — silence is never painted as a 0.
* **C2 B-1 (0.5.86) window controls** on that block: two UTC day inputs
  (apply on change) + `7 DAYS` / `30 DAYS` / `MONTH TO DATE` quick windows
  + `EXPORT JSON` (a local Blob of exactly the window on screen — no
  endpoint, no upload, no server-side file). The title, the `REQUESTS` /
  `COST` chip labels and the notes follow the window, so nothing ever
  claims "7 days" over a range; an over-wide ask reports `clamped:true`
  with the retained day count. Daily **budget rings** (guardrail USD/token
  caps from `GET /api/control`) sit under the block and are hidden entirely
  when both caps are 0 — an absent cap shows nothing, never a decorative
  0/0 ring; an unknown state draws the track only, with no invented arc.
* **DISCOVER MODELS (D1)** sits under the whitelist editor: an optional key
  (probe-only, never stored) + `DISCOVER` → checkboxes + select-all → `ADD`,
  which appends into the hidden `#mycModels` source field and rides the normal
  dirty → `#saveBtn` save (no write route of its own). The chips render the
  field and the manual add box writes through the same input event.

## 5. Gates (0.5.55)

`python3 -m mycore.tests.run` **2081/2081** (the `gw:` lane: grammar,
rotation, rate windows, meter rows/aggregation/cost, config precedence,
ChatClient gating) · `tests/web_console_p3.py` **432/432** (validation
matrix, mutex, secrets group, both new routes) · `tmp/e2e_gateway_ui.js`
**25/25** (manager round trips, knob persistence, pool write + DOM grep,
remove, self block, zh repaint, zero pageerror).

## 6. Model one-click discovery (D1, round D car 1)

`GET {base_url}/v1/models` is the OpenAI-compatible standard and **reads a
model directory — it never spends a token and never reaches a completion**
(design `ux_round2_design.md` §5.4).

* **Endpoint**: `POST /api/models/discover {base_url, api_key?}` behind the
  console Bearer. Guards: http(s) + host only · one fetch, ≤10s
  (`AIDOG_DISCOVER_TIMEOUT` is a clamped test seam) · response ≤1MB ·
  ≤200 models offered · log line carries counts only.
* **api_key, three rules** (in the code comments and the panel hint):
  inline key → that host's `Authorization` header only; empty key +
  `base_url == settings mycore.base_url` → the saved `MODEL_API_KEY` slot;
  empty key + any other endpoint → NO `Authorization` (an honest 401 then
  says a key is needed). The value is never echoed, never logged, never in
  an exception — and a reflecting endpoint cannot spell it back either (an id
  containing it is dropped like a malformed one).
* **Honest answers**: `401 → reason "HTTP 401"`, non-JSON → the exception
  class, non-list payload → `not-compatible`, >1MB → `body-too-large`;
  `count`/`total`/`truncated` make both the 200 cap and any filtered id
  visible instead of silent. A bare host falls back to `{base}/v1/models`.
* **Client**: `#discPanel` (key + DISCOVER + results + ADD) under the
  whitelist editor. Since the chips terminal state (round D car 2),
  `#mycModels` is the hidden source of truth under the chips + add box and
  `U6` adds through `#mycModelAdd`; every path — manual add, chip x, typed
  edit, discovery ADD — dispatches one `input` event, so the dirty flag, the
  sticky save bar and `saveSettings()` remain the single writer. The 32-entry
  ceiling is spoken (`only {n} added …`), never silent.

Gates: `python3 tmp/e2e_d1_discover.py` **37/37** (validation matrix, the
three key rules against a live mock, honest reasons, 1MB/timeout budgets,
cap + filters, `/v1` fallback, URL credential, zero-echo sweep + log sweep,
read-only proof, production byte identity) · `tmp/d1_ui_probe.js` **28/28**
(no-token honesty, key absent from DOM/storage, discovery dirties nothing,
ADD/dedup/chips/bar, checkbox skip, 32 cap, zh/en repaint, reload restores).

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **6710/6710** ·
  `python3 tests/web_console_p3.py` → **1450/1450** · `python3
  tests/frontend_touch4.py` → **250/250** (legs EC1–EC8: the per-endpoint cap
  pair renders, prefills a declared value, stays empty when inheriting, is
  read-only on the primary row, ships ONLY declared caps, and keeps an
  explicit 0 distinct from a cleared field) · locale packs **4235** keys per
  pack.

## Deliberately not in this car

* ~~per-endpoint rate limits~~ — **shipped in v0.5.124** (§2 above); the car
  that deferred them stated the seam, this one used it,
* cross-process persistence of rotation/rate windows (in-process, stated),
* any local proxy process (owner decision: panel, not gateway daemon),
* touching the one-line spec's permissive `key_env` grammar (operator-level
  trust, unchanged).


## Saved model routes, thinking depth, usage log and context ring (Phase D E-AIVY-9)

`mycore/modelux.py` stores model UX state under `<state>/modelux/`
(`modelux.json` + `usage.jsonl`, 0600 files, 0700 folders):

- **Saved routes**: `save_route` keeps multiple routes per provider, each
  with its own `name`, `base_url`, `model` and `key_slot` (an uppercase
  `KEY_SLOT` name; raw key values are refused with `raw_key_refused`),
  updating in place via `route_id`. Changing an address never borrows another
  route's key. `select_route` persists the global active route;
  `resolve_active` returns its public fields and slot name only.
  `list_routes` shows saved models and the active item; `pick_model` updates
  a route's model globally when active; `delete_route` clears the active id
  when needed. `fetch_models(route_id, fetcher)` uses an injected fetcher
  seam (no network without one → `fetch_unavailable`) receiving only public
  route fields, and stores up to 200 model ids.
- **Thinking depth**: five levels `default/off/low/medium/high` mapped to
  `None/none/low/medium/high`. `thinking_plan(model_support=False)` disables
  non-default options with an explicit explanation and falls back to default.
  `set_thinking_depth` validates the level; `begin_turn` snapshots route and
  thinking depth for the current turn (reused while active), so mid-turn
  changes affect only the next turn (`effective_next`), and `end_turn`
  clears the snapshot.
- **Usage / cache log**: `record_usage` appends metadata only (tokens,
  cache hits/creation, duration, ok, route/provider/model — never content or
  key material), bounded to 1000 rows. `usage_log` returns newest rows plus
  totals and cache hit rate; `clear_usage` empties the log.
- **Context ring**: `context_ring(used_tokens, limit_tokens)` returns
  percent, remaining tokens, a 20-cell ring string and state
  `ok|near|compact` plus `compact_due`, using the persisted threshold
  (`set_context_threshold`, 50..95, default 80; invalid input refused).
  `auto_summary` gives a bounded deterministic summary of long task text or
  message lists.
- **HTTP**: `GET /api/modelux` (read model; `?support=0` shows the
  unsupported-model plan) and Bearer `POST /api/modelux` (`save_route`,
  `select_route`, `delete_route`, `fetch_models`, `pick_model`,
  `set_thinking`, `set_context_threshold`, `record_usage`, `clear_usage`,
  `begin_turn`, `end_turn`, `context_ring`, `auto_summary`).
