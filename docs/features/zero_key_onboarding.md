# Zero-Key Onboarding (Local Model Detection)

Status: shipped in car 4b (`mycore/localmodels.py`; wizard insertion in
`deploy/aidog_setup.py`, catalog block in `web/server.py` — see
[capabilities.md](capabilities.md)).

The setup wizard probes well-known **local, keyless** OpenAI-compatible model
servers on loopback so a first run can configure `mycore.base_url` +
`mycore.model` **with no API key at all** — the `MODEL_API_KEY` slot stays
empty, by construction.

## Probe table

| Server | Probe URL | Response shape | Adopted `base_url` |
|---|---|---|---|
| Ollama | `http://127.0.0.1:11434/api/tags` | own: `models[].name` | `http://127.0.0.1:11434/v1` |
| llama-server (llama.cpp) | `http://127.0.0.1:8080/v1/models` | OpenAI: `data[].id` | `http://127.0.0.1:8080/v1` |
| LM Studio | `http://127.0.0.1:1234/v1/models` | OpenAI: `data[].id` | `http://127.0.0.1:1234/v1` |

Per-endpoint rules:

- **0.5 s hard timeout per endpoint** — detection can never stall the wizard.
- **Proxies explicitly disabled** (`ProxyHandler({})`) — loopback detection
  stays direct even when the host exports `http_proxy`.
- **`probe()` never raises**: a refused connection, timeout, HTTP error, bad
  JSON, non-object payload, or missing/blank model id all count as "not
  detected" for that endpoint. `[]` means "nothing answered", not an error.

## `AIDOG_LOCAL_MODEL_PROBES` override

Comma-separated base URLs (e.g.
`http://127.0.0.1:18100/v1,http://127.0.0.1:18101/v1`). When present,
**only** those endpoints are probed — the three defaults are skipped — and
each is probed uniformly in the OpenAI shape (`GET <url>/models`, with an
already-`/models` URL passed through verbatim). Whitespace and empty items
are tolerated; every hit carries `kind: "local"`.

## Wizard insertion (interactive only)

Insertion point: **after `web/settings.json` is created from the template,
before the manual `base_url` prompt.**

| Step | Behavior |
|---|---|
| detect | `detect_local_model()` runs `probe()` — only when the module is importable, and never on `--check` / `--yes` (non-interactive paths skip detection entirely) |
| miss | one honest line: `no local model server detected (tried ollama :11434, llama-server :8080, lm-studio :1234)` — the tried-list names the override URLs when the env var is set. **Printed only when the probe module really imported** — the wizard never claims probes that did not run |
| hit | numbered list, one line per server (`kind base_url (model: …)`) + `use which? [enter = 1, 2..N, n = manual setup]` |
| adopt | **Enter = 1**; a valid pick writes `mycore.base_url` + `mycore.model` (other `mycore` keys preserved from the template), prints `using local model server: <url> (model: <m>) — no API key needed`, **skips the manual base_url/model prompts**, and `MODEL_API_KEY` remains empty |
| decline | `n` / invalid answer → falls through to the unchanged legacy manual prompt flow |

## Capabilities block

`GET /api/capabilities` → `local_models`:

```json
"local_models": {"count": 1,
  "detected": [{"kind": "ollama",
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "…"}]}
```

- Records carry **`kind` / `base_url` / `model` only** — three display fields,
  no credential material exists in the payload by construction.
- Default probes are **loopback-only** (`127.0.0.1`); if an operator ever put
  userinfo into an override URL, it is **stripped before serializing**.
- A probe failure inside the endpoint reports `{"count": 0, "detected": [],
  "note": "probe failed"}` — honest degradation, never a fabricated list.
- The endpoint's probes are the same 0.5 s/loopback ones, so the catalog read
  never adds meaningful latency.

## Security and honest boundaries

- **Zero-key by design**: local endpoints are keyless; no slot is read,
  written, or echoed — the wizard's confirmation line explicitly says "no API
  key needed", and `MODEL_API_KEY` is untouched (stays empty).
- **Never raises, never stalls**: bounded timeouts and blanket `except` in
  `probe()`; the wizard additionally guards the import.
- **No false claims**: the miss line is emitted only when detection actually
  ran; `--check`/`--yes` are byte-unchanged legacy paths (read-only /
  non-interactive).
- `describe()` renders `kind + base_url + model` and nothing else — no
  hostname credentials, no payload dumps.

## Testing evidence

- `mycore/tests/run.py::test_localmodels` — **13 offline checks** with an
  injected `_fetch` (**zero sockets**): both payload shapes, malformed
  payloads, the override list (comma/whitespace tolerance, `/models`
  normalization, `kind: local`), per-kind default probes with base_url
  mapping, blank model = not detected, never-raises legs, and `describe()`
  field discipline.
- `tests/setup_wizard_b3.py` — **19 checks** across two wizard legs (suite
  total **99/99**): (A) fake loopback server via `AIDOG_LOCAL_MODEL_PROBES` →
  detected line, numbered entry, Enter = 1 adoption written to settings,
  other keys preserved, `MODEL_API_KEY` still empty, confirmation printed,
  manual prompts absent, fast run, zero-echo; (B) all probes closed → one
  miss line naming the three defaults, legacy prompt sequence unchanged.
- `tests/web_console_p3.py` — the `local_models` catalog block (`count` ==
  `len(detected)`, record field types, loopback host per entry, no slot value
  anywhere in the catalog).
- Because every probe is loopback + 0.5 s, this whole surface is testable on a
  host **without Ollama installed** — the suites fake the endpoint instead of
  requiring the server; the live-wire leg lives in the repo-local E2E script
  `tmp/e2e_car4b.py` (tmp harness, outside the gate suites).
- **Console coverage (frontend car, 0.5.39)**: the detected-local-model
  count is rendered for the first time — Overview `#capGrid` shows
  `local_models.count` alongside the rest of the catalog (names/counts only,
  base URLs stripped by the endpoint itself). Adoption still happens through
  `aidog setup`, not the console.
  Evidence: `tmp/e2e_frontend_ui.js` `U5` — see
  [frontend_coverage.md](frontend_coverage.md).
- **Activation card (activation car, 0.5.40)**: adoption is still CLI, but
  the console now tells you *where you stand* — the ACTIVATION card reports
  the model endpoint row as `reachable / unreachable / empty / invalid`
  (probed against `<base_url>/models`) and its FIX button deep-links to
  `#mycUrl` in Settings, right next to the keyless hint (`act.hint.model_key`:
  "not needed for loopback endpoints").
  Evidence: `tmp/e2e_activation.py` `L1` (endpoint state + ready flip against
  a mock local endpoint) and `tmp/e2e_activation_ui.js` `U1` (card + FIX
  deep-link) — see [frontend_coverage.md](frontend_coverage.md) §4.

Suite totals after car G (v0.5.32): core **1020/1020**, smoke **165/165**, wizard
**99/99**.


## Simple home for first-time visitors (SSOT Phase A, 2026-12-29)

A plain visit to the console (no `?view=` deep link) now opens a short,
jargon-free home instead of the full 12-view console. Explicit `?view=...`
links and the full console are unchanged, so operator bookmarks and every
existing view keep working.

- **One thing to do**: one question ("What can I do for you?"), one input,
  Send and one voice button. Three short example chips fill that input; Enter
  or Send carries the request into the existing Chat turn (same session,
  same model/tools/approval path — no second chat implementation).
- **Three plain cards** read real state: In progress (`/api/control`
  running/tail), Needs you (gate/budget blocked — Review jumps to the
  approval surface; the button is hidden when nothing waits), Devices
  (`/api/voice` + `/api/computer/capability` readiness; Check opens Settings
  and scrolls to the Voice check card). Unknown/unreachable reads say
  "Checking…" or "Some setup needed", never a fake ready.
- **Quiet sidebar**: while simple mode is on only Home, Chat, Help and
  Settings stay visible; the write-target banner, tool strip, command
  palette, ops button and status jargon are hidden. One button reads
  "More settings" (`home.advanced`) and switches to the full console; once in
  the full console the same control reads "Simple mode" and stores the choice
  in `localStorage` (`aidog_simple_mode`, default on for plain visits).
- **Language**: all new copy lives in `overlay/locales/{en,zh}.json`
  (23 keys, concise sentences, no engineering terms). Switching language
  repaints the simple home and its switch label too.
- **Tests**: `tests/frontend_touch4.py` `test_simple_home` (SH-1…SH-7) proves
  the plain-visit landing, zero-jargon visible text, live status cards, chip
  fill + Enter into Chat, More settings toggle, zh copy and zero sideways
  scroll at 390px. Desktop suite stays 200/200; locale packs are 4002 keys.


## Three-step first-run guide (SSOT Phase A, E-UX-2, 2026-12-29)

When a plain visit opens the simple home and `/api/setup` reports the model is
not connected, a small centered guide opens itself (steps: brain → voice →
ready). It never opens when the setup read is unavailable; a `Later` choice is
stored in `aidog_onboard_later`, and finishing stores `aidog_onboard_done`.
The home footer's **Guide** link (`onb.guide`) can reopen it any time.

- **Step 1 — give AiDog a brain**: one short sentence plus live status from
  `/api/setup` (`Connected` / `Not connected yet`). The primary button says
  `Connect` and lands on the existing model field via `actFix`; when already
  connected it says `Next`.
- **Step 2 — let me hear you**: live status from `/api/voice`
  (`available` + `stt`). `Check voice` lands on the Settings Media card and
  scrolls to the Voice check card; `Skip` moves on; a ready voice shows `Next`.
  Voice stays optional — typing always works.
- **Step 3 — ready**: one sentence, one `Start` button; clicking closes the
  guide, remembers completion and focuses the one home input.
- **Zero jargon + short copy**: 17 keys (`onb.*`, en/zh), no API/token/endpoint
  words on the three screens; hidden state uses the native `hidden` attribute
  and Esc/backdrop/× mean `Later`. Reopening from **Guide** starts at step 2
  if the model is already connected, else step 1.
- **Tests**: `tests/frontend_touch4.py` `test_onboard_wizard` (OW-1…OW-7)
  covers auto-open, no-jargon copy, Later persistence across reload, Guide
  reopen, configured-model skip to step 2, Chinese copy, Skip/Start focus and
  localStorage completion. Locale packs: 4002 keys; frontend gate: 1536/1536.


## Three-row quick check panel (SSOT Phase A, E-UX-3, 2026-12-29)

The simple home's Devices card now opens a short centered **Quick check**
panel instead of jumping straight into advanced Settings. Three rows, all
reads the simple home already made, all in plain words:

- **Thinking** — `/api/setup` model reachability; `Ready` or `Not connected`
  with one `Fix` button that lands on the existing model field.
- **Voice** — `/api/voice` (`available` + `stt`); `Ready` or `Not ready` with
  `Check voice` (opens Settings Media and scrolls to the Voice check card).
- **Computer** — `/api/computer/capability` (`available`); `Ready` or `Not
  available` with one `Open` button (lands on the Eyes/desktop control card).
- Unknown reads show `Not sure yet` with no button; never a fake ready.
  `Check again` re-reads all three endpoints in place; Close / Esc / backdrop
  dismiss. Copy is 15 short `chk.*` keys in en+zh (packs 4002), with no
  API/token/endpoint/MCP/controller words on the panel.

Tests: `tests/frontend_touch4.py` `test_check_panel` (CK-1…CK-5) covers the
three rows, no-jargon copy, true re-read flipping voice to Not ready + fix
button, Close, Chinese names and zero page errors (frontend gate 1536/1536).
