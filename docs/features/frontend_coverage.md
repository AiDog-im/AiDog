# Frontend coverage matrix (console face, config carrier, evidence)

Status: **implemented** — frontend coverage car, release **0.5.39**, extended
by the activation & operations car, release **0.5.40** (§4).
This is the 31st capability page and the index that ties the three Phase-0
audits (`tmp/audit_backend.md`, `tmp/audit_frontend.md`,
`tmp/audit_features.md`) to what the console can actually do **after this
car**: every `POST /api/settings` key now has a control, every runtime
credential slot has an editor, and each claim below is backed by a named
automated leg.

Companion pages: [capabilities.md](capabilities.md) for the catalog
contract, [event_hooks.md](event_hooks.md), [channels.md](channels.md) and
[channels_domestic.md](channels_domestic.md) for the route contracts,
[exchanges.md](exchanges.md) for the order gate, [mcp.md](mcp.md),
[tool_toggles.md](tool_toggles.md), [terminal_backends.md](terminal_backends.md),
[context_files.md](context_files.md), [model_failover.md](model_failover.md),
[evolution_loop.md](evolution_loop.md), [natural_language_cron.md](natural_language_cron.md).

## How to read this table

| Column | Meaning |
|---|---|
| Config carrier | the concrete key / slot / env var the feature reads |
| Console state (after this car) | `configurable` = the console can change it · `read-only` = the console renders state but cannot change it (and that is by design) · `designed elsewhere` = the carrier is CLI/env by design — see the second table, **not** a console gap · `not applicable` = the feature has no config carrier to expose |
| E2E evidence | legs of `tmp/e2e_frontend_coverage.py` (backend, isolated profile — `L1..L8`) and `tmp/e2e_frontend_ui.js` (Playwright, isolated console — `U1..U8`), plus the activation car's `tmp/e2e_activation.py` (`L1..L10`) and `tmp/e2e_activation_ui.js` (`U0..U9`) — same letters, different file, so every cell names the file it means — plus the standing gate suites |

Values are compared inside the test process and never printed; no credential
value appears in any payload, DOM, log or failure detail.

## 1. Main matrix

| Feature | Config carrier (concrete keys / slots) | Console state (after this car) | E2E evidence | Notes |
|---|---|---|---|---|
| browser_automation | env `AIDOG_BROWSER_BIN` (binary resolution is designed-env — see §2); artifacts `data/browser/` | **read-only** — Overview `#capGrid` renders `browser.available` | `U5` (system card rows) · gates: `run.py::test_browser`, `tmp/e2e_car4b.py` | No settings key and no slot exist for the binary, by design |
| capabilities | none — read-only loopback catalog | **rendered** — Overview `#capGrid` (tools / skills / channels / hooks / cron / browser / terminal / local models / MCP / venues / web3 caps / env overrides), `env_overrides` + `mycore.known_tools` from 0.5.39; **0.5.40 adds `#doctorRunBtn` → `POST /api/doctor/run`** (summary + verbatim output) | `L1` `L3` `L5` (shape + zero-echo + env names) · `U5` (grid rows) · `tmp/e2e_activation.py` `L6` + `tmp/e2e_activation_ui.js` `U4` (doctor) · `tests/web_console_p3.py` | The catalog stays an unauthenticated endpoint; the console is now its display face *and* its self-check button |
| channels | settings `channels.{discord,slack,email,webhook,dingtalk,feishu,wechat,whatsapp,signal}` · slots `CHANNEL_DISCORD_TOKEN` `CHANNEL_SLACK_TOKEN` `CHANNEL_SMTP_USER/PASS` `CHANNEL_IMAP_USER/PASS` `CHANNEL_WEBHOOK_SECRET` `CHANNEL_WHATSAPP_TOKEN` `CHANNEL_SIGNAL_TOKEN` | **configurable** — Settings `#chanList` 9-route form + `#chanTest*` send test; slots in the credential editor | `L3` (row flips enabled/configured) · `L4` (409 disabled / 409 unconfigured) · `U1` (form → server read-back) · `U6` (zh) | Previously no `/api/channels` fetch and no slot face existed in the console |
| channels_domestic | settings `channels.{dingtalk,feishu,wechat}` · slots `CHANNEL_DINGTALK_WEBHOOK/SECRET` `CHANNEL_FEISHU_APP_ID/SECRET` `CHANNEL_WECHAT_APPID/SECRET` | **configurable** — same form + send test; slots editable | `L3` `L4` `U1` `U6` | Send reasons name slots/settings keys, never values |
| connectors | slots `LINEAR_API_KEY` `NOTION_API_KEY` · test seams env `AIDOG_LINEAR_URL` `AIDOG_NOTION_URL` | **configurable (credentials)** — both rows in the credential editor (`connectors` group); presence also in `capabilities.media.connectors` | `L1` (roundtrip + group listing) · `U2` (set/clear + DOM zero-echo) | Tool stays read-only search by design |
| console_chat | `WEB_TOKEN` (Settings → Access) · settings `mycore.{model,base_url,models,budget,…}` | **configurable** — 0.5.40 adds the `#mycModels` whitelist + `#mycBudget` editors, and a console save now preserves unknown stored keys | `tmp/e2e_activation.py` `L2` (schema matrix + raw consumer + unknown-key survival) · `tmp/e2e_activation_ui.js` `U6` (save → read-back) · `tests/web_console_p3.py`, `tmp/e2e_shell.js` | The chat model key resolves env → secrets slot now (`mycore/model.py::_headers`), so a console-written `MODEL_API_KEY` reaches the client — `tmp/e2e_activation.py` `L8` |
| context_files | env `AIDOG_CONTEXT_DIRS` > settings `mycore.context_dirs` | **configurable** — Settings `#mycContextDirs` (pathsep list) | `L3` (write → `GET /api/settings` + failover config) · `U1` (save payload) | Validator checks form only; existence is checked at turn time |
| display_currency | settings `currency` (`USD` `CNY` `EUR` `GBP` `JPY`) · `fx_rate` (CNY per display unit, `0` = auto) | **configurable** — Settings → Usage `#curSelect` + `#fxInput` + the scope note `ctl.currencyScope` | `tmp/e2e_settings_matrix.py` `L3` (per-key read-back + the `/api/usage` `display` block) · `tests/web_console_p3.py` currency legs (FX cache isolation, usage-cache refresh, missing price → null, 400 refusals) · `tmp/probe_currency_display.js` (24 Chromium checks) | Model and token costs follow the selected unit and carry its ISO code; guardrail budgets and exchange limits stay explicitly USD; a missing price or rate reads `?`, never `0`. See [display_currency.md](display_currency.md) |
| endpoint_cooldown | env `MYCORE_UPSTREAMS` > settings `mycore.upstreams` / `mycore.endpoints` · key slot names | **read-only** — Settings → Model → *Key slot cooldowns* (`#endpointCooldown` / `#modeltierBox`) from `GET /api/mycore/endpoints?view=cooldown` | `tests/endpoint_cooldown_regression.py` (offline: the exact shape, no-probe / no-credential asserts, another process stays invisible) · gates: `python3 -m mycore.tests.run` | Console-process scope only: `unobserved` / `not-cooling` / `cooling`. No probe, no URL, no credential; other services are not shown. See [endpoint_cooldown.md](endpoint_cooldown.md) |
| event_hooks | settings top-level `hooks` (6 events, `cmd` argv + `timeout`) | **configurable** — Settings `#hookList` editor (one row per event, argv-per-line, 1..30 s timeout, count chip) | `L3` (`hooks` write → `capabilities.hooks.events`) · `U1` (row → server read-back) · `U6` (zh) | Child process still gets only `PATH`/`HOME` — no credential ever crosses |
| evolution_loop | settings `evolution.{enabled,daily_at,weekly_day,monthly_day}` · CLI / TG triggers | **configurable** — EVOLUTION schedule editor (`#evoEnabled` `#evoDailyAt` `#evoWeeklyDay` `#evoMonthlyDay`) cross-checked against the active schedule | `L3` (write → `/api/evolution`) · `U3` (save → status line + read-back) | The partition used to be API-only: "the console settings page is the switch" is now literally true |
| exchanges | slots `OKX_API_KEY/SECRET/PASSPHRASE` `KRAKEN_API_KEY/SECRET` `BINANCE_API_KEY/SECRET` · settings `web3.{auto_usd_per_tx,auto_usd_daily}` | **configurable** — EXCHANGE approval panel (unchanged) + the new cap editor `#exCapPerTx` `#exCapDaily`; venue slots in the credential editor | `L1` (slot rows) `L3` (caps → `capabilities.web3`) · `U4` (save → chips + catalog) | Withdrawals / on-chain transfers remain absent by construction |
| execute_code | none — model tool bounded by the registry | **not applicable** — no settings key / slot exists to expose | not covered by this car · `run.py::test_execute_code` | Deliberately not a console feature |
| fleet_cards | state `<state>/fleet/` · `GET /api/fleet` + `GET /api/fleet/plans` · the existing Bearer plan decision | **read-only** — Stream view FLEETS board: `#fleetApprovals` (approvals) and `#fleetList` (terminal runs); the REVIEW button deep-links to the existing `#fleetPlanCard` sign-off panel | `tests/fleet_stream_browser.py` (fixture-routed browser, 320/390/1280 px, zh parity, zero write requests) · gates: `python3 -m mycore.tests.run` (`test_fleet_daily_cap`) | Approvals and terminal runs are separate cards — no inferred join, no task briefs, no new writes. See [fleet_cards.md](fleet_cards.md) |
| fleet_daily_cap | state `<state>/fleet/` + the shared lock `<state>/fleet/.lock` · module constant `mycore.fleet.MAX_ROWS_PER_DAY` (no settings key, no slot) | **read-only (no console control by design)** — the cap is enforced by the writers (console, service, CLI); the board shows only the bounded public projection | `python3 -m mycore.tests.run` (`test_fleet_daily_cap` — six independent writers stop at exactly 2000 rows; fail-closed on a contended lock, a missing locking backend, a permanent lock error and an unreadable day file) | The cap binds every writer that takes the lock — an older process in the fleet bypasses it; native Windows writes nothing. See [fleet_daily_cap.md](fleet_daily_cap.md) |
| image_generation | env `AIDOG_IMAGE_URL` > settings `media.image_*` · slot `IMAGE_API_KEY` (→ `MODEL_API_KEY`) | **configurable** — Settings → Media endpoint/model + `IMAGE_API_KEY` row in the credential editor | `L1` (slot listed + roundtrip) · `U2` (editor) | Panel 503 still shows the real reason verbatim |
| mcp | env `MYCORE_MCP` > settings `mycore.mcp` (JSON array ≤4000, `$SLOT` references) | **configurable** — Settings `#mycMcp` textarea | `L3` (write → `capabilities.mycore.mcp_servers.names`) | Server config never carries a credential value — slot names only |
| memory_and_routing | env `AIDOG_MEMORY_HOME/SRC` `AIDOG_SKILL_DIRS` · `deploy/memory_sources.local` · CLI `./aidog export\|import\|list` | **read-only** — memory gauges + skill gallery unchanged; `#capGrid` now adds the skill count | `U5` (skill-count row) · gates: `tests/skill_route_p4.py`, `tests/memory_persist_p4.py` | Budgets/console export UI is still an open checkbox in that page — this car did not claim it |
| memory_suppression | state `<state>/memforget/tombstones.jsonl` · CLI `python3 -m mycore.memforget` · `GET /api/memory/forget/preview` + `POST /api/memory/forget` (Bearer) | **console control (stage 3)** — per-entry FORGET with a preview gate and an explicit confirmation; writes a tombstone only — the ledger filters admission, the read paths and restores; the console has no forget button by design | gates: `python3 -m mycore.tests.run` (`test_memforget`) · `tests/web_console_p3.py` | Nothing is deleted; the set travels with a backup, so a restore cannot silently un-forget a source. See [memory_suppression.md](memory_suppression.md) |
| model_failover | env `MYCORE_UPSTREAMS` > settings `mycore.upstreams` · `key_env` slot names | **configurable** — Settings `#mycUpstreams` (grammar-validated) | `L3` (write → `upstreams_configured`) · `U1` (save payload) · `tmp/e2e_activation.py` `L8` (key: env wins → slot fallback → placeholder) | The development console shows per-slot cooldown observations from its own process. Telegram and CLI use separate health registries. Configured `key_env` slots resolve to the client (v0.5.40 fix). |
| natural_language_cron | state `<state>/cron_jobs.json` · CLI `python3 -m mycore.scheduler` · TG `/cron` · model tool `cron` | **list + create + delete + controls** — Overview `#cronList` from `GET /api/cron`; 0.5.40 adds a per-row `#cronDelBtn` (confirm → `POST /api/cron {action:"del"}`); 0.5.50 adds the cron create form (`POST /api/cron {action:"create"}`); 0.5.84 (C1) adds per-row pause/resume · run · catch-up buttons (`POST /api/cron {action:"pause"|"resume"|"run"|"catchup"}`) and row state markers (paused / catch-up off / run queued / missed) | `L6` (seed → count/fields → CLI delete) · `tmp/e2e_activation.py` `L7` (console del → count 0 → 404 → no `add`) · `U5` (list renders) · `tmp/e2e_activation_ui.js` `U5` (row disappears) | Job **creation** gained a console form in 0.5.50 (`POST /api/cron {action:"create"}`) writing through the SAME registry — the natural-language/CLI/Telegram paths are unchanged; the C1 controls write through the same scheduler helpers as `/cron`, the model tool and the CLI (one grammar, four entries) |
| openai_api_server | slot `OPENAI_API_TOKEN` (own line, independent of `WEB_TOKEN`) | **configurable (credential)** — `gateway` group row in the credential editor; 503/401 semantics unchanged | `L1` (slot listed + roundtrip) · `U2` (editor) | Gateway behavior itself is not a settings surface |
| profiles | env `AIDOG_PROFILE` `AIDOG_PROFILES_DIR` `AIDOG_MC_STATE` · CLI `aidog profile …` | **read-only** — profile name appended to the status line (unchanged) | not re-exercised by this car · `tests/profile_f.py`, `tmp/e2e_car_f.py` | Runtime path seam resolves at launch — a console switch would fork state |
| subagents | settings `mycore.models` (same whitelist as `/model`) · `delegate` tool | **configurable** — Settings `#mycModels` comma list (0.5.40, schema-validated ≤32 ids); the per-turn model choice stays in the picker/CLI | `tmp/e2e_activation.py` `L2` · `tmp/e2e_activation_ui.js` `U6` | Previously listed as "designed elsewhere" — the list itself is console-managed now |
| terminal_backends | settings `mycore.shell` (local / docker / ssh grammar) | **configurable** — Settings `#mycShell` | `L3` (write → `capabilities.terminal.backend`) · `U1` (field → read-back) | The raw spec never serializes into capabilities |
| tool_toggles | env `MYCORE_TOOLS_OFF` > settings `mycore.tools_off` (1..32) | **configurable** — Settings `#toolsOffList` checkbox grid rendered from `capabilities.mycore.known_tools` (32 names) | `L3` (write → `capabilities.tools` shrinks) | Unknown names are refused before any write |
| tts_engines | env `AIDOG_TTS_URL` > settings `media.tts_*` · slot `TTS_API_KEY` | **configurable** — Settings → Media engine/endpoint/model + `TTS_API_KEY` row | `L1` `U2` | `media.tts.byok` presence is now visible through the slot row |
| tts_request_lifecycle | settings `media.tts_base_url` / `media.tts_engine` · slot `TTS_API_KEY` · env `AIDOG_TTS_URL` · smoke opt-in `AIDOG_SMOKE_LIVE_VOICE=edge\|byok` | **configurable (endpoint + credential)** — Settings → Media voice endpoint/model + the `TTS_API_KEY` slot row; the browser notices use on-device voices only | `tests/tts_lifecycle_regression.py` (12 isolated tests: config, single-flight, cooldown, no retry, no relayed upstream body) · `tmp/e2e_frontend_coverage.py` `L1` (slot) · `tmp/e2e_frontend_ui.js` `U2` (editor) | BYOK needs its own endpoint and its own key — never the chat route and never `MODEL_API_KEY`. See [tts_request_lifecycle.md](tts_request_lifecycle.md) |
| voice_announcements | settings `voice_volume` `alert_preview` `sound` | **configurable** (unchanged) | not re-exercised by this car · `tests/web_console_p3.py` voice legs | — |
| voice_session | settings `media.stt_model` `media.wake_phrases` | **configurable** (unchanged) | not re-exercised by this car · `run.py::test_stt`, `tmp/e2e_car4c.py` | No credential slot exists for STT |
| zero_key_onboarding | env `AIDOG_LOCAL_MODEL_PROBES` · wizard writes `mycore.{base_url,model}` | **read-only** — detected-local-model count in `#capGrid`; since 0.5.40 the activation card reports endpoint reachability and deep-links the fix to `#mycUrl` | `U5` (system card rows) · `tmp/e2e_activation.py` `L1` + `tmp/e2e_activation_ui.js` `U1` (endpoint row → FIX) · gates: `run.py::test_localmodels`, `tmp/e2e_car4b.py` | Keyless adoption still happens through `aidog setup` — the console points at the place, it does not adopt |

## 2. Designed CLI/env — not console gaps

These carriers are CLI/env **by design**. Their absence from the console is a
documented boundary, not missing coverage (re-verified round B: the
`checkpoints` row has since gained a console *read/restore* face — 0.5.51 —
while its carrier itself stays CLI/env):

| Feature | Carrier (by design) | Console state | Notes |
|---|---|---|---|
| checkpoints | env `AIDOG_MC_STATE` · TG `/checkpoint` · CLI `python3 -m mycore.checkpoint --list/--restore` | **read-only list + restore action** since 0.5.51 (creation stays CLI/env) — Overview `#ckptList` renders id/when/size/relative path/hash only and `ckpt.restoreBtn` posts `POST /api/checkpoints {action:"restore"}` | Pre-write byte snapshots; snapshot **bytes** never render (§4) — the console may list and restore, it never displays a snapshot's contents |
| setup_wizard | CLI `aidog setup` writes 6 slots + `mycore.{base_url,model}` | designed elsewhere **+ console mirror (0.5.40)** — Overview `#actCard` renders the wizard's own `--check` semantics (required/format/endpoint/service, `ready` = the same 0/2/1 pending rule) with fix deep-links; the guided *writing* flow stays CLI | Guided CLI wizard, no GUI installer; zero-echo asserted by `tests/setup_wizard_b3.py`, pattern parity by `tmp/e2e_activation.py` `L1` and `tests/web_console_p3.py` |
| site_visibility | Cloudflare Pages + KV via `deploy/deploy_site.sh` | designed elsewhere | Marketing site is a separate surface with its own checks |
| desktop_client | env `AIDOG_REPO` `AIDOG_WEB_PORT` · `npx electron .` | designed elsewhere | The shell *hosts* the console; the HUD is its own page |
| acp | env `MYCORE_*` + `python3 -m mycore.acp` | designed elsewhere | Stdio JSON-RPC server for external ACP clients |
| memory export/import | CLI `./aidog export\|import\|list`, `python3 deploy/aidog_memory.py sync\|status` | designed elsewhere | File bundles are an operator action; the console shows state only |
| browser binary | env `AIDOG_BROWSER_BIN` (authoritative) → Playwright cache → `PATH` | designed elsewhere | Machine path read at tool registration; `#capGrid` shows availability only |

## 3. Console coverage after 0.5.39

**New endpoints**

| Endpoint | Auth | Contract |
|---|---|---|
| `GET /api/secrets` | loopback, optional `Bearer WEB_TOKEN` | `{"slots":[{name, group, set, length}], "writable": bool}` — 38 writable slots in eight groups (`core` `gateway` `web3` `channels` `media` `connectors` `connections` `backup`) plus `WEB_TOKEN` presence-only (`writable:false`); `length` is `null` unless a valid Bearer is supplied — invalid/absent token omits lengths, never a 401 |
| `POST /api/secrets` | `Bearer WEB_TOKEN` (503 when the slot is absent) | `{name, value}` → `{ok, changed, slot{name, group, set, length}}`; `value:""` clears; atomic own-line rewrite, mode 0600; 400 on unknown name / `WEB_TOKEN` / control chars / >4096 / leading-trailing whitespace — all before any write |
| `GET /api/cron` | loopback, no auth | `{"jobs":[{id,type,spec,text,kind,source,origin,created_at,last_fired,done,paused,catchup,missed,run_queued,due,next}], "count": N}` from the scheduler registry; fixed field whitelist (no absolute path), corrupt/absent file → `{"jobs":[],"count":0}`; the C1 control fields (0.5.84) are bools/`on|off` only |
| `GET /api/capabilities` (extended) | loopback, no auth | top-level `env_overrides` (env var **names** only) + `mycore.known_tools` (32 names, the checkbox grid source) |
| `GET /api/settings` (extended) | loopback, no auth | always carries the `evolution` (4 keys) and `hooks` partitions now — absence-as-default is gone |

**New controls**

| View | Control ids | Writes |
|---|---|---|
| Settings → Credentials | `#credList` rows (`data-slot`), `.cred-input` `.cred-set` `.cred-clear` `.cred-status`, `#credTokenHint` | `POST /api/secrets` |
| Settings → Channels | `#chanList` 9-route form (`[data-chan-route]`, `input.chan-enabled`, `[data-chan-field]`), `#chanTestRoute/#chanTestTarget/#chanTestText/#chanTestBtn/#chanTestMsg` | `POST /api/settings {channels}` + `POST /api/channels/send` |
| Settings → Event hooks | `#hookList` (`[data-hook-event]`, `.hook-cmd`, `.hook-timeout`, `[data-hook-count]`) | `POST /api/settings {hooks}` (dirty events only) |
| Settings → Usage | `#usageMetricsUrl` `#usagePricingCfg` `#usageLogDir` | `POST /api/settings {usage}` |
| Settings → Model | `#mycContextDirs` `#mycUpstreams` `#mycShell` `#mycMcp` `#toolsOffList` `#envOverrideChip` | `POST /api/settings {mycore}` |
| Evolution | `#evoEnabled` `#evoDailyAt` `#evoWeeklyDay` `#evoMonthlyDay` `#evoSaveBtn` `#evoSaveState` (+ `#evoCrossNote`) | `POST /api/settings {evolution}` |
| Exchange | `#exCapPerTx` `#exCapDaily` `#exCapSaveBtn` `#exCapState` (chips `#exThreshold` repaint) | `POST /api/settings {web3}` — both keys always |
| Overview | `#capGrid` (kv rows) · `#cronList` (read-only job rows) | none — display only |
| Help | — (static cards: Telegram commands from `cmd.help.body` · Console & CLI · Documentation links) | none — display only |

Only blocks the operator actually edited join the save payload (dirty
tracking), so the legacy 16-key payload keeps byte-identical behavior.

**Also from this car:** `secrets.env.example` now documents the 20 runtime
slots it was missing (`OPENAI_API_TOKEN`, `CHANNEL_WEBHOOK_SECRET` + 14
`CHANNEL_*`, `TTS_API_KEY`, `IMAGE_API_KEY`, `LINEAR_API_KEY`,
`NOTION_API_KEY`) plus `MYCORE_WD_CHAT` and `AIDOG_CF_DNS_TOKEN` as
commented, zero-value lines, and marks the dead legacy slots `# legacy — no
code reader`; `MYCORE_WD_CHAT` finally resolves at runtime (process env →
own-line slot → `""`, `mycore/envslots.py`).

**Credential-slot editor — security contract**

- **Echo = name + presence + length.** A slot value never serializes in a
  response, a log line, an error, an exception or the DOM. `GET` without a
  valid Bearer omits `length` entirely (presence stays readable like the rest
  of the catalog); `POST` answers `name/group/set/length` only.
- **Gate order:** `Bearer WEB_TOKEN` (503 slot missing / 401 mismatch) →
  body cap → name allowlist (unknown name / `WEB_TOKEN` not writable → 400)
  → value rules (single line, ≤4096, no surrounding whitespace) → atomic
  write. Nothing is written before every check passes.
- **Persistence:** own-line rewrite of `secrets.env` — every other line is
  preserved byte-exact, temp file in the same directory, `os.replace`, mode
  `0600`. `""` clears (the own-line reader treats empty as absent).
- **`WEB_TOKEN` is presence-only** (`writable:false`): the gate never rewrites
  itself — rotate it by hand (the UI hint says so).
- **Client side:** the input is cleared the moment the write is accepted, the
  value is never copied into another node, attribute, `localStorage` or
  payload, and the status line shows `name · N chars` / `empty` only.

## 4. Activation & operations (0.5.40)

The activation car gives the console the "am I ready?" face and the three
operator actions the 0.5.39 walkthrough still had to reach a terminal for.
Everything below is additive; the security contract of §3 is unchanged
(Bearer `WEB_TOKEN` on every write, values never serialized).

**New endpoints**

| Endpoint | Auth | Contract |
|---|---|---|
| `GET /api/setup` | loopback, no auth | `{"ready": bool, "items": [6 rows], "service": "running\|pending(fail-closed)\|stopped", "model": {endpoint, reachable}}`; fixed item order `web_token, model_key, tg_token, tg_allowlist, model_endpoint, service`; each row `{id, required, ok, fmt, state, hint, hint_en}` carries **presence/format words only** (`set\|empty\|invalid`, `reachable\|unreachable\|empty\|invalid`, service `running\|pending(fail-closed)\|stopped`); `fmt` is `null` only on the service row; an empty slot is `fmt:true, ok:false` (pending — mirrors `aidog setup --check`), a non-empty bad value is `fmt:false, state:invalid`; `ready` = every **required** row ok (the service row never counts — a bot may be deliberately off); `hint` is an i18n key (`act.hint.*`) plus an English fallback |
| `POST /api/service/restart` | `Bearer WEB_TOKEN` | `{target:"service"}` → 200 `{ok,target}`; **400** bad target · **409** `{error:"chat service not running under tmux", target}` when the session is absent · **500/504** start failures · 401/503. Restarts ONLY the chat-service tmux session (`aidog_svc`, or `aidog_svc_<profile>` + `profile_ctl.sh start <name>` for a named profile) — the console never restarts itself; logs carry session name + return code only |
| `POST /api/update/apply` | `Bearer WEB_TOKEN` | **202** `{ok,queued}` — `deploy/aidog_update.py apply` queued as a DETACHED child, output appended to `data/update_apply.log`; the console may die mid-apply (that is the design); the body is drained, never logged; the E2E only proves the 401 gate (apply is a release-time operation) |
| `GET /api/version?fresh=1` | loopback | same payload as the cached read, 300s cache bypassed for the CHECK button |
| `POST /api/doctor/run` | `Bearer WEB_TOKEN` | 200 `{checks, fail, warn, summary, rc, lines[:80]}` — doctor's own `N checks · X FAIL · Y WARN` line parsed verbatim; a non-zero exit is still 200 (FAIL/WARN are honest output, not an error); 504 on the 60s cap |
| `POST /api/cron {action:"del", id}` | `Bearer WEB_TOKEN` | 200 `{ok,id,count}` · **404** unknown id · **400** (bad `action` or invalid create fields; creation is available as `create` since 0.5.50 — natural-language/CLI/Telegram paths unchanged) · 401 |
| `POST /api/cron {action:"pause"|"resume"|"run", id}` + `{action:"catchup", id, value}` (0.5.84, C1) | `Bearer WEB_TOKEN` | 200 `{ok, job:<updated cron_row>, queued?:true}` — `run` sets `run_requested_at` (the SERVICE fires it at its next 60 s tick, hence `queued:true`) · **404** unknown id · **400** missing id or a catchup value other than `on|off` · 500 class-only on a persist failure |
| `POST /api/mycore/upstreams/test` (0.5.50, X5) | `Bearer WEB_TOKEN` | 200 per-endpoint `{name, ok, ms \| http \| error}` — real latency, failures reduced to an HTTP status or an exception **class** (never a URL or key); empty chain → neutral 200 |
| `GET /api/checkpoints` · `GET ?id=` (0.5.51, X10) | loopback read (no auth) | `{entries, count}` metadata only (id/when/path/size) — **snapshot bytes never rendered**; `?id=` non-numeric → 400, unknown → 404; empty store → honest empty list |
| `POST /api/checkpoints {action:"restore", id}` (0.5.51, X10) | `Bearer WEB_TOKEN` | 200 restore · **404** unknown id · **409** missing/corrupt snapshot (mycore's own message in `details[0]`) · 401; one stderr audit line per attempt |
| `GET /api/profiles` (0.5.51, X11) | loopback read (no auth) | read-only rows `{name, default, presence counts, port}` — **zero value echo** |
| `POST /api/profiles {action:"create"\|"rm", name}` (0.5.51, X11) | `Bearer WEB_TOKEN` | spawns `aidog_persist.py profile <action> <name>` (CLI = single source of truth); 400 reserved `default`/bad name (checked before spawn) · CLI refusal → non-200 with its **first line verbatim in `details[0]`** (rm has **no `--force`**: non-empty state refuses) · 401; every refusal writes an audit line |
| `POST /api/chat {action:"resume", id}` (0.5.52, X20) | `Bearer WEB_TOKEN` (inherited chat gate) | 200 `{ok, resumed, id, archived}` · honest no-op `resumed:false+reason` when already active · **400** missing/invalid/traversal id · **404** unknown · **500** class-level reason with the active path left intact (copy → rotate → atomic rename → drop source is crash-safe); one sanitized stderr audit line per request |
| `POST /api/chat {action:"rewind", id}` (0.5.84, C1) | `Bearer WEB_TOKEN` (inherited chat gate) | 200 `{ok, id, dropped, archived}` — truncate to `messages[:id]` (user row + tail dropped; pre-rewind transcript archived first, temp+rename crash-safe) · **400** non-int id or non-user target (fork instead) · **404** out of range · one sanitized stderr audit line (index only) |
| `POST /api/chat {action:"fork", id}` (0.5.84, C1) | `Bearer WEB_TOKEN` (inherited chat gate) | 200 `{ok, id, kept}` — NEW session `messages[:id+1]` (anchor included), live session byte-untouched, sid `<stem>.fork.<stamp>` (collision counter) · **400** non-int id · **404** out of range; one sanitized stderr audit line |
| `GET /api/chat/history` → `messages[].id` (0.5.84, C1) | loopback read (no auth) | absolute row index per message (the rewind/fork handle); ids renumber on clear/resume/fork → the client re-reads history after any of them; `done` SSE carries `ids:{user,assistant}` for the live turn (null when the append failed — never a guessed index) |

**Schema + bug fixes**

- `mycore.models` (≤32 single-line ids, `[]` legal = whitelist off) and
  `mycore.budget` (int 4000..1000000, bool refused) joined `MYCORE_KEYS`, so
  the raw-file consumers (`service._budget`, `service._allowed_models`,
  `subagent._allowed_models`) read the same document the console writes.
- **Settings write preserves unknown keys** (bug fix): the merge lands on the
  RAW parsed file document, never on `load_settings()`'s filtered view — a
  hand-written `zzz_custom` survives a console save while `GET` stays the
  validated view.
- **Model key resolution** (bug fix): `mycore/model.py::_headers` resolves
  `os.environ.get(name) or <own-line secrets slot>` — a key written through
  the console finally reaches the chat client. Env still wins, the loopback
  placeholder and the unauthenticated-remote rules are unchanged, and the
  value is never logged, repr'd or serialized.
- **Slot write formats**: `POST /api/secrets` checks the mirrored wizard
  pattern for `AIDOG_TG_ALLOWED_USERS` (`^\d+(,\d+)*$`; empty = clear, legal)
  and refuses with `invalid format for <slot> … (value not shown)` **before**
  writing. `SLOT_PATTERNS` are parity-tested against `deploy/aidog_setup.py
  SLOTS` so the server and the wizard cannot drift.

**New controls**

| View | Control ids | Writes |
|---|---|---|
| Overview → ACTIVATION (first card) | `#actCard` `#actBadge` `#actStart` `#actList [data-act-item]` `[data-act-fix]` `#actRecheck` `#actMsg` · bot block `#actBotState` `#svcRestartBtn` `#svcRestartMsg` | read `GET /api/setup` + `POST /api/service/restart` |
| topbar / update banner | `#updateCheckBtn` `#updToast` · `#updateApplyBtn` rendered **only** while `update_available === true` | `GET /api/version?fresh=1` + `POST /api/update/apply` |
| Overview → SYSTEM | `#doctorRunBtn` (disabled while running) `#doctorMsg` `#doctorOut` (≤80 lines, scrollable) | `POST /api/doctor/run` |
| Overview → CRON | per-row `#cronDelBtn[data-job]` (confirm) + the `cron.createHint` line + C1 control buttons `[data-cron-action]` (pause/resume · run · catch-up, 0.5.84) | `POST /api/cron {action:"del"}` and `{action:"pause"|"resume"|"run"|"catchup"}` |
| Settings → Model | `#mycModels` `#mycBudget` (join the payload only when dirty; budget is never sent empty) | `POST /api/settings {mycore}` |
| Settings → save row | `#saveState[data-restart-hint="1"]` (`ctl.restartSvcHint`) + `cred.restartHint` on the bot/allowlist credential rows | none — honest "restart to apply" semantics for registry-at-start keys |

**Fix deep-links** (`ACT_FIX` in `app.js`): slot rows → `?view=settings` +
scroll/focus to `#credList[data-slot=…]`, `model_endpoint` → `#mycUrl`,
`service` → `#svcRestartBtn`. `#actCard` stays hidden when `/api/setup` 404s
or returns a bad shape — an honest absence beats a guessed state — and the
restart flow polls `/api/status` up to 20s, rendering 409 / failure /
timeout as three distinct honest lines with the server error verbatim.

**Security contract (extended, never weakened)** — no credential value
serializes in `/api/setup`, in the doctor payload, in the restart/update
responses, or anywhere in the DOM (proved by sentinel sweeps); every new
write endpoint is Bearer-gated (`/api/setup` and `/api/version` stay
loopback reads); refusals name the slot/pattern/rule and never the value;
the restart handler logs a tmux session name and a return code only.

## 5. Evidence

- **`tmp/e2e_frontend_coverage.py`** — isolated profile (own `secrets.env` +
  settings copy + own port; production `secrets.env`/`web/settings.json`
  byte-compared in teardown), **62 checks · 8 legs**: L1 secrets roundtrip +
  zero-echo sweep (16) · L2 400/401/503 refusals (10) · L3 settings →
  behavior (14) · L4 channel send 409 both ways (4) · L5 `env_overrides`
  name-only (3) · L6 `/api/cron` seed/list/delete (7) · L7 `wd_chat_target`
  three states (3) · L8 production console healthy + files byte-identical
  (3). Run: `python3 tmp/e2e_frontend_coverage.py` (rc 0 = 0 fail).
- **`tmp/e2e_frontend_ui.js`** — Playwright against an isolated console
  spawned by the script: **45 checks · U0–U8** — settings save round trip,
  credential set/clear + DOM/storage value scan, evolution editor, exchange
  caps, `#capGrid`/`#cronList`, zh pack parity, **U8 the Backup & Restore
  card**: lazy CKX SDK injection, in-page round-trip verified before the
  `.ckx` download, preview → confirm restore of every section, wrong
  passphrase refused, no backup plaintext in web storage, zero
  `pageerror`, production health. Run: `PW_PATH=<playwright node path> node tmp/e2e_frontend_ui.js`.
- **`tmp/e2e_activation_ui.js`** — Playwright against an isolated **named**-
  profile console spawned by the script (so the RESTART button can only hit
  the absent `aidog_svc_<name>` session — it can never kill production):
  **50 checks · U0–U9** — activation card fresh → FIX deep-link → RE-CHECK,
  restart confirm → honest 409, update CHECK toast + hidden APPLY, doctor
  click → summary + running state, cron row delete, `#mycModels`/`#mycBudget`
  save → read-back + restart-hint chip, action buttons (channel SEND TEST
  409 detail, seeded plan APPROVE/REJECT flip, LEARN + REFLECT round trip),
  zh pack parity + DOM credential scan, zero `pageerror`, production health.
  Run: `PW_PATH=<playwright node path> node tmp/e2e_activation_ui.js`.
- **`tmp/e2e_activation.py`** (activation car, 0.5.40) — isolated profile,
  never production: **81 checks · 10 legs (L1–L10)** — L1 `/api/setup`
  fresh → filled (mock model endpoint) → invalid allowlist + wizard pattern
  parity (23) · L2 models/budget accept-reject matrix + raw-file consumer +
  unknown-key survival (13) · L3 allowlist format matrix + zero-echo sweep
  (9) · L4 restart 401/400/409 on a profile with no tmux session (5) · L5
  `?fresh=1` shape + apply 401 with the apply log untouched (5) · L6 doctor
  summary + no sentinel leak (5) · L7 cron seed → delete → 404 (7) · L8 model
  key env/slot/placeholder in-process (5) · L9 **production restart positive,
  run last, with `boot_services.sh start` recovery** (5) · L10 production
  health + byte identity (3). Run: `python3 tmp/e2e_activation.py` (rc 0 = 0
  fail).
- **`tmp/e2e_settings_matrix.py`** (settings-matrix addendum, 0.5.40
  close-out of reconcile §5) — isolated profile, never production: **57
  checks · 6 legs (L1–L6)** — L1 `mycore.base_url`/`mycore.model` write →
  live `/api/capabilities` `mycore.model` + a legal `upstreams` chain flips
  `upstreams_configured` + a grammar-broken one refused 400 with the exact
  rule (9) · L2 the 7 `media.*` keys → `capabilities.media` (`stt.model=small`,
  `tts.active=byok` + usable, `image.configured`) + `wake_phrases` read-back
  (7) · L3 the 7 top-level keys (`language` `refresh_sec` `sound`
  `voice_volume` `alert_preview` `currency` `fx_rate`) → per-key read-back
  + `/api/usage` `display_fx` CNY native path with the structure intact
  (12) · L4 `MODEL_API_KEY` / `CHANNEL_SLACK_TOKEN` / `TTS_API_KEY`
  set → length → clear (`set:false`) round trips with a zero-sentinel sweep
  over the responses and `/api/capabilities`, then a byte-restored
  `secrets.env` (16) · L5 `mycore.context_dirs` + `mycore.mcp` →
  `mcp_servers.count/names`, broken JSON 400, both cleared (9) · L6
  production health + `secrets.env`/`web/settings.json` byte identity (3).
  Run: `python3 tmp/e2e_settings_matrix.py` (rc 0 = 0 fail).
- **`tmp/e2e_settings_matrix_ui.js`** — Playwright against an isolated
  named-profile console spawned by the script: **20 checks · U0–U6** — U1
  `#mycContextDirs` + a legal `#mycMcp` array → SAVE → Bearer
  `GET /api/settings` read-back (+ the restart-hint chip), U2 a broken JSON
  array → the server's 400 detail rendered verbatim in `#saveState` with the
  store untouched (all-or-nothing), U3 zh repaint of the new and a
  pre-existing control, U4 no token/slot value in the DOM or any input
  value, U5 zero `pageerror`, U6 production console health. Run:
  `PW_PATH=<playwright node path> node tmp/e2e_settings_matrix_ui.js`.
- **`tmp/e2e_d1_discover.py`** (round D car 1, D1 model discovery) — isolated
  profile, never production: **37 checks · L1–L13 + teardown** — L1 gate and
  validation matrix (10) · L2–L4 the three `api_key` rules against a live mock,
  each proving the bearer reached ONLY the endpoint (7) · L5/L6 honest
  `HTTP 401` / `HTTP 404` / exception class / `not-compatible` (4) · L7/L8 the
  1MB body ceiling and the timeout promise (2) · L9 empty directory, the
  200-of-250 cap, and a malformed id plus a REFLECTED key dropped with honest
  counts (4) · L10/L11 the `{base}/v1/models` fallback and a URL-embedded
  credential that never comes back in the echo (2) · L12 zero-echo sweep over
  every shape + the reason grammar + the child's own log (4) · L13 read-only
  proof — the mock saw only `GET …/models`, never a POST (2) · teardown:
  production `secrets.env`/`web/settings.json` byte-identical + console healthy
  (2). Run: `python3 tmp/e2e_d1_discover.py` (rc 0 = 0 fail).
- **`tmp/d1_ui_probe.js`** — Playwright against the PRODUCTION console,
  non-destructive (the whitelist is edited in the page and never saved, so a
  reload restores it): **28 checks · L0/L1/S** — no-token honesty with zero
  endpoint hits, the key field never raising the save bar, the key absent from
  DOM and web storage, discovery itself dirtying nothing, pick → ADD → dedup →
  chips → the sticky bar naming the Model card, select-all, a result checkbox
  never raising the bar, chip removal through the same input event, the 32
  ceiling spoken, zh/en repaint of status + ADD + hint + label, reload
  restoring value/panel/dirty flags, served packs 1224/1224 with an English
  pack free of Chinese, zero `pageerror`, production health. Run:
  `PW_PATH=<playwright node path> node tmp/d1_ui_probe.js`.
- Standing gates (after the CKX-P2 agent-backup car): `mycore/tests/run.py` **2081** ·
  `tests/web_console_p3.py` **432** · `tests/ckx_roundtrip.mjs` **28** ·
  `tests/source_lang_check.py` **0/78**
  (locale packs **1224/1224**). The 0.5.39 baseline of this page was
  1168 · 197 · 480/480.
- **v0.5.103 additions** (the six surfaces this matrix now lists, each with
  its own capability page) — `tests/endpoint_cooldown_regression.py` (the
  cooldown read contract: exact shape, no probe, no credential, another
  process invisible) · `tests/fleet_stream_browser.py` (the Stream fleet
  cards: separate approval and execution cards, no inferred join, zero write
  requests) · `tests/tts_lifecycle_regression.py` (12 isolated TTS lifecycle
  tests) · `tmp/probe_currency_display.js` (24 Chromium checks of the
  display currency at 390 px) · the `test_memforget` leg of
  `mycore/tests/run.py` (the tombstone ledger) · the `test_fleet_daily_cap`
  leg of `mycore/tests/run.py` (the cross-process daily row cap: six writers
  stop at exactly 2000 rows). Released gate baseline:
  core **2859/2859** · console smoke **610/610** · locale packs
  **1827** keys per pack.

## 6. Round B re-verification (UX round 2, 2026-10-30)

`docs/design/ux_round2_design.md` B3 asked for a fresh column-by-column check
of "implemented ↔ configurable in the console". Method, machine-verified in
this session:

1. Every `#id` and class / `[data-*]` selector claimed in §1–§4 was resolved
   against the shipped `web/static/index.html` + `web/static/app.js`:
   **46/46 ids resolve** (`#cronDelBtn` exists as a per-row template string)
   and **12/12 selectors are still present**. No row claims a control that
   does not exist — the 0.5.39/0.5.40 half of the matrix is accurate.
2. Every capability page in `docs/features/` was matched against the matrix,
   and every feature shipped by cars 1–8 (all eight land in 0.5.58) was
   checked the same way: **5 capability pages had no row** (missions, model_gateway,
   sniff, skills_ecosystem, community_posting) and the post-0.5.40 cars were
   unlisted too — the matrix had simply stopped at 0.5.40. They now carry
   their row in §6.1.
3. **One stale row corrected:** §2 listed `checkpoints` as *designed
   elsewhere* (CLI/TG only), but since 0.5.51 the console renders `#ckptList`
   (metadata only) and posts `POST /api/checkpoints {action:"restore"}`.
   Snapshot **creation** is still CLI/TG by design — the row says so now.

**Gap outcome:** every gap this pass found is a *discoverability or design*
gap, not a missing editor, with one real exception (no one-click model
discovery — the whitelist is a manual text field; shipped as D1 in round D). §6.1 documents what was
implemented but never listed; §6.2 names what is still missing and which
round owns it.

### 6.1 Rows added — implemented + console-facing, previously unlisted

| Feature | Config carrier (concrete keys / slots) | Console state | E2E evidence | Notes |
|---|---|---|---|---|
| backup_ckx (CKX-P1, car 3; fourth section car CKX-P3) | browser-side vendored CKX SDK · `WEB_TOKEN` write gate · `<state>/backups/` | **configurable** — Settings `#backupCard`: **four** sections (`#bkSec` `#bkSet` `#bkMem` `#bkSkl`) + passphrase → in-page encrypt with a round-trip self-check → `.ckx` download; file + passphrase → `POST /api/backup/restore` (preview → confirm) | `tests/frontend_touch4.py` `test_backup_scope` BK1–BK10 · `tmp/e2e_frontend_ui.js` U8 · smoke `1.2b` / `1.2c` / `1.2c1` | plaintext crosses this browser and the local loopback only; the passphrase is never sent to the server |
| ckx_portability (car CKX-P3) | no console state — the bundle's fourth section (`data/skills`) and the headless leg | **configurable** — the card's skills box; a terminal does the rest (`aidog backup status\|make\|verify\|restore`, `mycore/ckxcross.py`) | smoke `1.2c1` + the CLI subprocess leg · core `test_ckxcross` | the target console must be running (one applier); no network beyond 127.0.0.1. See [ckx_portability.md](ckx_portability.md) |
| agent_backup (CKX-P2, car 8) | slot `AIDOG_CKX_PASSWORD` · cron job `ckx-backup` · local meter `<state>/ckx_calls.jsonl` · `mycore.mcp` ckx entry | **configurable** — the same card's AGENT BACKUP block (`#agSpec` `#agSched` `#agUnsched` `#agMcp` `#agReset`) + quota bar, all painted from `GET /api/backup/agent` | `tmp/e2e_car8_ui.js` **22/22** · smoke `1.2c2` | slot presence only, no value renders; the meter counts locally (warn 800 / refuse 1000) and upstream billing stays authoritative |
| guardrails (car 7, D11) | settings `guardrails.{usd_day, token_day}` | **configurable** — Settings `#guardCard` (`#grUsdDay` `#grTokenDay`) + live TODAY row from `GET /api/control` | `tmp/e2e_car7_ui.js` C4 (21/21) · smoke `car 7: guardrails settings block` | 0/0 = off, the documented default; grammar lives in `mycore.leash` |
| obedience_rules (car 7, D11) | settings `obedience.{rules, forbidden}` | **configurable** — Settings `#obedCard` (`#obRules` `#obForbidden`) | `tmp/e2e_car7_ui.js` C5/C6 · smoke `car 7: obedience settings block` | injected under the constitution; the conflict disclosure is part of the message |
| leash_control (car 7, D11) | runtime control state (`POST /api/control {action: stop|pause|resume}`) | **configurable (action, not a setting)** — `stop` cancels active Console Chat requests in this web process only; `pause`/`resume` use persisted cross-surface state. Overview `#ctlStopBtn` `#ctlPauseBtn` + `#tailState` chip | `tmp/e2e_car7_ui.js` C1–C3 · smoke `car 7: leash read face` + `POST /api/control gates` | fail-closed: pause refuses new turns until a human resumes; Console STOP never aborts Telegram turns |
| decision_routing (car 4, D6) | settings `decision.{enabled,url,…}` | **configurable** — Settings Model card `#decToggle` `#decUrl` `#decModel` `#decRouter` `#decStatus` | smoke `1.2d car 4 (D6) decision plane: settings row + intent route` | the four Jev call sites sit behind this switch |
| connections_bridge (car 6, D9/D10) | settings `bridge.{…}` · provider token slots (`connections` group) | **configurable** — Settings `#connectionsCard` (TEST per provider) + `#bridgeCard` (`#bridgeSave`, template download, status read) | smoke `car 6 (line 5 / D9): the bridge settings block + its two read-only routes` | the connector stays optional; the product never embeds it by default |
| model_gateway (0.5.55) | settings `mycore.endpoints` (+ existing `mycore.upstreams`) | **configurable** — Settings Model card endpoint manager `#mycEndpoints` `#epAddBtn` `#epSaveChk` + per-row TEST, source chip from `GET /api/mycore/endpoints` | `tmp/e2e_gateway_ui.js` **25/25** · smoke `v0.5.55 gateway car: structured endpoints + rotation + rate caps` | primary row stays read-only by design; env overrides are shown, never written |
| missions (0.5.44) | mission state + `POST /api/mission` actions | **configurable** — Settings `#missionCard` (start / pause / resume / stop, milestones, red lines) + Overview `#orchCard` read-only orchestration view | `tmp/e2e_mission.py` · `tmp/e2e_mission_orch.py` · `tmp/e2e_mission_pause.py` | a console `stop` never sends the final report (documented in missions.md) |
| sniff (SNIFF) | settings `mycore.sniff.{interval,quiet_hours,digest_cap,sources,rules}` | **configurable** — SNIFF board `#view-sniff`: add source / add rule / SWEEP NOW / PAUSE via `POST /api/sniff` | smoke `SNIFF car: the sense board partition` + `SNIFF board API: read model + the two write actions` | sources are read-only by construction — sensing never actuates |
| skills_ecosystem (car H) | settings `skills.disabled` · `data/skills/` one-click installs · staged `site/skills/packages/` · `outbound_proxy` settings block · `AIDOG_PROXY_AUTH` slot | **configurable** — Skills view: catalog browser (category chips + availability + **one-click INSTALL**) over `GET /api/skills/remote`, mounted armory with per-skill **switch + REMOVE** (`POST /api/skills/{install,uninstall,toggle}`); Settings `#proxyCard` (`outbound_proxy` + own SAVE + TEST via `POST /api/outbound_proxy/test` + credential slot row) | `tmp/e2e_skills_catalog.py` · `tmp/e2e_skills_remote.py` · `tmp/e2e_car_h.py` **65** · `tmp/e2e_skills_ui.js` **23** · `tmp/e2e_skills_parity.py` **68** | install = local copy of the staged official package (single source, zero network, no execution); disable keeps a skill mounted but unroutable; no console action ever writes the shipped `overlay/skills/` |
| community_posting (0.5.54) | `AIDOG_COMMUNITY_PAT` slot · `mycore.community` settings | **configurable** — Discussions view: `#commNew` → `POST /api/discussions/create`, `#commPost` → `POST /api/discussions/comment`, category list from `GET /api/discussions/categories` | smoke `0.5.54 in-app community car: routes, gates and slot verification` | a missing/unverified token disables posting honestly instead of failing silently |
| extensions (car 2, line 2 IA) | keyless quote sources · `#extIntent` → `POST /api/extensions/intent` · SNIFF links | **read-mostly** — Extensions tabs (Finance / Home / Vehicle): keyless quote probe + intent router; Home and Vehicle are links into the SNIFF board by ruling | smoke `Extensions car (Phase B): GET /api/quotes` + the `POST /api/extensions/intent` legs | no key is required for quotes; the two nav tabs are the thin path to SNIFF |
| model_discovery (D1, round D) | `POST /api/models/discover` behind `WEB_TOKEN` · `mycore.base_url` (which endpoint to read + when the saved key applies) · `mycore.models` (the whitelist it fills) · optional inline `api_key` (probe only, never stored) | **configurable** — Settings Model card `#discPanel`: `#discKey` + `#discBtn` → `#discOut` checkboxes + select-all → `#discAddBtn` appends into the hidden `#mycModels` source field; the chips (`#mycModelChips`) render it and the manual add box (`#mycModelAdd`) writes through the same input event | `tmp/e2e_d1_discover.py` **37/37** · `tmp/d1_ui_probe.js` **28/28** | reads `GET {base}/models` only — zero tokens, never a completion; key never echoed/logged/reflected; ≤10s · ≤1MB · ≤200 models; the 32-entry whitelist ceiling is spoken, and the write still rides `#saveBtn` |

### 6.2 Gaps found — none is a missing editor

| Gap | State today | Routed to |
|---|---|---|
| **No one-click model discovery** — `#mycModels` was a manual comma-separated list; `GET {base}/v1/models` was never used | **resolved by D1 + the chips terminal state (round D car 2)** — the DISCOVER panel sits under the whitelist editor; the visible field became chips + a manual add box (`#mycModelAdd`) with `#mycModels` kept as the hidden source of truth, so activation `U6` now adds through the box and every write still rides the existing save | shipped (`tmp/e2e_d1_discover.py` 37/37 · `tmp/d1_ui_probe.js` 28/28 · `tmp/e2e_activation_ui.js` U6 52) |
| **Skill installation lived only in the repo (the old read-only stance)** | **resolved by car H (owner brief 5.2)** — the Skills view now installs/switches/removes through the staged official packages (`POST /api/skills/*`), the gallery reports `source`+`enabled` from the router's own ladder, and the settings `skills.disabled` block is the switch | shipped (`tmp/e2e_car_h.py` 65 · `tmp/e2e_skills_ui.js` 23 · `tmp/e2e_skills_parity.py` 68) |
| **No usage-ledger toggle in the console**, and the site still promises "only if you opt in" | the collection pipeline itself does not exist yet | **D2** — ruling 1: the same car ships the toggle *and* rewrites `security.s4B` / `models.p1B`, or the site would publish a lie |
| **No `USER_curated` "what it knows about you" panel** | the file exists and the model edits it; no user-facing read surface | **D4** |
| **Tail / mood is a text chip** (`#tailState`), no state visual | text only | **D3** |
| Two-tier Settings (Guided/Advanced), sticky dirty-card save bar, plain-language Overview, ≥32 px controls / ≥11 px labels, title-case lint, ≤640 px row stacking, `credRow` placeholder truncation | audit P3, P6–P10 | **round C** (console half) |
| Home skills shelf contradicts `/skills`; models chart is a placeholder; `.reveal` needs JS; hero/quick-start rewrites | site side | **round C** (S1–S8, gated on the copy draft being approved first) |

Discoverability itself — the reason this round exists — was fixed in round B:
the Backup card now sits right after Console, belongs to the Credentials
filter too (`data-setgroup="general creds"`), carries the CKX
verified-integrator badge chained to `https://cryptokey.im/registry`, and
Overview has an OPEN pointer that reveals it. Proved by `tmp/ux2b_probe.js`
(12/12).

## 7. The command palette reaches inside Settings (0.5.125)

The console's Ctrl/Cmd+K palette used to answer three questions: which VIEW,
which MODEL, which ACTION. The owner's ask (2026-12-07) added a fourth: *where
in Settings is the thing I am looking for* — type `telegram` and every
Telegram setting is listed, press Enter and you are ON that control.

**Shape.** `web/static/app.js:15855-16070` is the whole seam, and it owns no
card list of its own:

| Piece | What it does |
|---|---|
| `cmdkCardRows()` `app.js:15870` | the searchable surface of one card: `.ctl-row` labels plus their control placeholders only (a `.stat-note` sentence would match everything) |
| `cmdkSettingsEntries()` `app.js:15939` | builds the index from the LIVE DOM at open time — one entry per `#view-settings .set-grid > .card`, one per row — so it follows the active locale pack for free and can never drift from the cards that actually exist |
| `cmdkGroupName()` `app.js:15891` | the card entry's hint is the card's own settings GROUP (`set.grp.*` / `set.group.model`), no new wording to maintain |
| `cmdkSettingsScore()` `app.js:16050` | Settings hits are matched LITERALLY, word by word (every typed word must be a substring, the whole phrase scores higher). The fuzzy subsequence scorer stays on views/models/actions, where short curated keys are the point — with it, `telegram` matched half the wall |
| `cmdkGotoSettings()` `app.js:15913` | `setView("settings")` → a card the Guided tier hides FLIPS the tier to advanced (and remembers it) → group chip and in-view search cleared → `applyTier()` + `setApplyFilter()` → `scrollIntoView` + a 2.2 s `.is-spot` ring (`style.css:3060`) → a row-level hit focuses that row's own control |
| `cmdkRender()` `app.js:16097,16109` | **an empty box runs `cmdkItems()` only** — the historical views → models → actions list, byte-for-byte — and Settings entries join only once something is typed. Row-level duplicates are capped at eight; the CARDS that match are never capped, because "where is it" is the answer |

**Aliases.** Six cards carry a `cmdk.alias.<cardId>` key (en + zh, `overlay/locales/*.json`):
`tgCard` `botmenuCard` `modelCard` `accessCard` `backupCard` `securityCard`.
That is how `api key`, `apikey`, `ckx` or `令牌` reach a card whose own title
uses different words. **The zh pack carries both vocabularies** (`telegram`
AND `电报`, `backup` AND `备份`), so a zh console answers an English query too;
the **en pack stays English-only** — `tests/source_lang_check.py` P11 fails the
build when a CJK value appears in `en.json`, and a search vocabulary is no
exception. Adding a seventh card is one key per pack, zero code.

**Evidence.** `tests/frontend_touch4.py` legs **CP1–CP8** (15 checks, cached
Chromium, API stubbed): the empty box is still views 9 / models 2 / actions 4
and clearing the box restores it byte-for-byte; `telegram` lists only
`Bot & Service` + `Telegram menu`, a ROW first; Enter closes the palette,
opens Settings and spotlights the card, and a row hit puts the caret in that
row's `input`; `orchestration` — hidden under Guided — is revealed by the
jump (tier flips to advanced, remembered); the zh alias `电报` finds
`机器人与服务`; the row list stops at eight; zero page errors.

**Not a second switchboard.** The palette renders no control of its own: it
navigates to the existing card and focuses the existing input, so every
write still goes through the one Settings save path.

## 8. The vertical scale (car CONSOLE-RHYTHM, 0.5.181)

The type scale retired its half-pixels in 0.5.127: 319 `font-size` declarations
collapsed into eight tokens, so 12.5px became *inexpressible*. The **vertical**
scale never got the same treatment, and it showed in the markup rather than in
the stylesheet: **33 inline `margin-top` values in six sizes** (6, 8, 10, 12, 14,
16) plus **five copies of the same dashed rule** written as three declarations
each. Two cards sitting side by side disagreed about how much air separates a
heading from its body, and nothing anywhere said why 14 was right in one place
and 12 in the next — it was a list of one-off decisions wearing the name of a
layout.

Three changes, none of them a redesign:

* **One scale: 0 / 8 / 12 / 16 / 24.** Every inline margin snapped to the nearest
  step (6→8, 10→12, 14→12), so the visible shift is at most 2px per gap and the
  page keeps its composition. A seventh number is now a gate failure rather than
  a matter of taste.
* **`.divider` replaces the dashed rule.** Five copies of
  `margin-top + padding-top + border-top: 1px dashed` became one class with the
  three declarations in one place; the sixth copy is now impossible to get wrong.
* **`tests/console_rhythm.py`** reads the markup: it names every off-scale
  margin with its count, refuses an inline dashed rule, and checks that
  `.divider` really declares the three things it promises (a class that paints
  nothing would be a name without a fact).

Measured, not asserted: eleven views captured before and after the change at
1440x900; differing pixels were 0.03–0.05% on Overview, Sniff, Skills and Help
and **1.19% on Settings** (the view with the most inline margins, i.e. where the
snapping actually moved something). What changed is the reason for a number, not
the page a person reads.
