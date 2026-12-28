#!/usr/bin/env python3
"""I'm AiDog web console — zero-dependency (stdlib only) status/settings server.

Concept: MCU-style status surfaces (stance sensing, protocols, live panels).
Style tokens: extracted from aidog.im (owner directive: style reference only).
Security (P3):
  - binds loopback only;
  - write routes require `Authorization: Bearer <WEB_TOKEN>` (slot in secrets.env,
    value never echoed, never logged, never serialized);
  - settings pass a strict allow-list schema before they are persisted;
  - status probes are presence/boolean only; secrets never serialize.
Routes:
  GET  /                        -> static/index.html
  GET  /static/<file>           -> assets
  GET  /api/health              -> liveness + version
  GET  /api/status              -> aggregated status panels + advisory level
  GET  /api/config              -> sanitized config view (no credential values)
  GET  /api/settings            -> console settings document (no secrets;
                                   P1-1: a literal MCP header value and the
                                   mycore.base_url query are projected as
                                   `<redacted>` — the placeholder is also the
                                   write-back sentinel "keep the stored value")
  POST /api/settings            -> Bearer WEB_TOKEN; validated merge; idempotent
  GET  /api/backup/export       -> Bearer WEB_TOKEN (REQUIRED — there is no
                                   anonymous read here); ?include=
                                   secrets,settings,memory,skills (default =
                                   all four) -> {ok, schema, schemaVersion,
                                   created, payload}. THE ONLY route in this
                                   server that returns a credential slot
                                   VALUE (CKX-P1 / D4): WEB_TOKEN is never
                                   included, only allow-listed slots ride,
                                   and neither the payload nor this response
                                   is ever written to a log line. The
                                   `skills` section (car CKX-P3) is the user's
                                   own `data/skills` layer — machine-level,
                                   bounded, metadata-only provenance
  POST /api/backup/restore      -> Bearer WEB_TOKEN; {schema, schemaVersion,
                                   payload, apply:{secrets,settings,memory,
                                   skills}} -> honest per-section result (200
                                   all applied · 503 partial, with per-slot /
                                   per-file / per-skill reasons · 400 envelope
                                   shape or schema/version mismatch — nothing
                                   written). The headless leg that posts here
                                   is mycore/ckxcross.py (docs/features/
                                   ckx_portability.md)
  GET  /api/backup/agent        -> CKX-P2 agent-backup status: node runtime,
                                   passphrase slot PRESENCE, local call meter,
                                   schedule row, MCP switch (names/numbers only
                                   -- never a slot value, never a file path)
  POST /api/backup/agent        -> Bearer; {action: schedule | unschedule |
                                   quota_reset | mcp_on | mcp_off[, spec]}.
                                   schedule/unschedule run through the SAME
                                   scheduler grammar as /api/cron; mcp_on/off
                                   rewrite only the `ckx` entry of mycore.mcp
                                   and leave every other server untouched
  GET  /api/usage               -> model-channel usage/cost aggregation (cached)
  GET  /api/events              -> sanitized recent event stream
  GET  /api/evolution           -> evolution loop status (schedule/state/log tail)
  POST /api/learn               -> Bearer; lint+pre-screen, writes a skill or
                                   memory artifact (evolution loop console leg)
  POST /api/evolution           -> Bearer; {action:"reflect", period} generates
                                   the period skeleton (same core as /reflect)
  POST /api/chat                -> Bearer; {text, model?, image?} streams an
                                   agent turn as SSE (meta/delta/tool/done/error);
                                   {action:"clear"} archives the console session;
                                   optional `model` is whitelist-gated (400 on
                                   an unknown id — the TG /model rule);
                                   optional `image` (X16) is one
                                   data:image/(png|jpeg|webp);base64 URL of at
                                   most 1.5M chars riding THIS turn only (400
                                   bad shape / 413 over the body cap; a
                                   non-multimodal endpoint surfaces an honest
                                   vision-rejection note in `done.text`)
  GET  /api/channels            -> channel adapter status (list of {name,
                                   enabled, configured, ...}; empty list +
                                   "note" when the channel module is absent) and
                                   read-only inbound webhook facts ("webhook":
                                   {url, secret_configured} — never a value)
  POST /api/channels/webhook    -> Bearer CHANNEL_WEBHOOK_SECRET; {text,
                                   sender?} -> one in-process turn ->
                                   {ok, reply} (no SSE, own session)
  POST /api/channels/send       -> Bearer WEB_TOKEN; {route, target, text}
                                   -> {ok} (200) | {error, details} (400) |
                                   {ok:false, error} (409/502/503)
  GET  /v1/models               -> OpenAI-style model list (Bearer gate on the
                                   dedicated OPENAI_API_TOKEN slot)
  POST /v1/chat/completions     -> OpenAI-style completion over the same agent
                                   loop as /api/chat (stream + non-stream,
                                   stateless, no client-side tool execution)
  GET  /api/capabilities        -> read-only capability catalog (tools, skills,
                                   channels, hooks, cron, browser, terminal,
                                   local models; no auth, no secrets) + the
                                   `exchange` block (W1: venue rows + tools)
                                   P1-5: the tool list is served from the
                                   in-process registry SNAPSHOT (60s TTL); only
                                   a valid WEB_TOKEN Bearer makes this rebuild
                                   the live registry (the MCP attach handshake)
  GET  /api/setup               -> activation checklist (required slots + model
                                   endpoint + service; presence/booleans only,
                                   loopback read, no auth)
  POST /api/service/restart     -> Bearer; {target:"service"} restarts the chat
                                   service tmux session only — never this console
                                   (400 bad target / 409 no session)
  POST /api/update/apply        -> Bearer; queues aidog_update.py apply in a
                                   detached child -> 202 (log: data/update_apply.log)
  POST /api/doctor/run          -> Bearer; runs deploy/aidog_doctor.py once ->
                                   {checks, fail, warn, summary, lines} (200 even
                                   on a non-zero exit: FAIL/WARN are honest output)
  POST /api/cron                -> Bearer; {action:"del", id} deletes one job
                                   (404 unknown id) | {action:"create", name,
                                   schedule, prompt, kind?} creates one through
                                   the SAME registry/grammar as NL + CLI
                                   (400 on a bad spec/name/size)
  POST /api/mycore/upstreams/test
                               -> Bearer; {url?} one 5s connectivity probe per
                                   configured failover endpoint -> [{name, ok,
                                   latency_ms, error_class}] — exception class /
                                   HTTP status only: never a URL query, a body
                                   or a key
  POST /api/models/discover    -> Bearer; {base_url, api_key? | slot?} ONE
                                   read-only
                                   GET of that endpoint's model directory
                                   (the OpenAI-compatible /models read — never
                                   a completion, zero tokens) -> {ok:true,
                                   base_url, count, total, truncated, auth,
                                   models:[{id}]} | {ok:false, reason} where
                                   reason is an HTTP status, an exception class
                                   or a fixed guard word — never the URL, never
                                   the key, never a response body
  GET  /api/mission             -> mission board (0.5.44): {reporting, active,
                                   recent}; fail-soft empty structure, no auth,
                                   no credential/origin/manifest fields.
                                   Car 2: ?id=<mid> -> {mission: row + plan
                                   (or null) + events (tail 20, scrubbed) +
                                   budget + budget_used}; 404 unknown id;
                                   WITHOUT id the list shape is unchanged
  GET  /api/fleet               -> local-only read model: recent clone fleets,
                                   bounded rows, no auth, fail-soft empty
  GET  /api/fleet/plans          -> the owner's sign-off queue for a
                                   WRITE-capable clone fleet (read-only list)
  POST /api/fleet/plans/<id>    -> Bearer; {action: approve|reject|cancel}
                                   -> one approval serves ONE dispatch
  POST /api/mission             -> Bearer; {action: start|stop|pause|resume,
                                   goal?, id?, reporting?, budget?, deadline?,
                                   redlines?, deliverable?} -> mission
                                   row (400 validation / 404 unknown id / 409
                                   conflict — one active mission at a time;
                                   start's budget{max_slices, max_wall_hours,
                                   max_daily_model_calls} freezes into the
                                   mission, defaults = settings at start time;
                                   car 3: optional deadline (ISO8601, future)
                                   / redlines (<=500) / deliverable (<=200) —
                                   all null when absent, injected into the
                                   plan/slice prompts)
  GET  /api/sniff               -> SNIFF car (SENSE board): {enabled, pause,
                                   interval_s, quiet_hours, digest_cap,
                                   config_error, last_swept, sources[] (honest
                                   status/reads/age), rules[], rule_errors,
                                   findings[] newest-first + findings_total,
                                   read_only}; loopback, no auth (mission
                                   GET parity), slot NAMES only, payloads
                                   already field-whitelisted by mycore.sniff
  POST /api/sniff               -> Bearer; {action: sweep|ack, signature?} —
                                   sweep = ONE read-only sweep now (force
                                   beats the interval gate, the per-source
                                   rate cap still applies); ack = mark a
                                   finding acknowledged in the local log
                                   (400 bad action/signature, 404 unknown
                                   signature). No actuation surface exists.
  GET  /api/proactive           -> PROACTIVE card (car P-A2): the parsed
                                   budget block {config{enabled, quiet_hours,
                                   daily_cap, min_interval_s, mode,
                                   checkin_at, tags, mute_tags, channel},
                                   config_error, budget{day, used, cap,
                                   streak, quiet, reason, next_eligible_s},
                                   muted[], tags[], read_only}; loopback, no
                                   auth (sniff/profiling parity); the numbers
                                   come from the SAME module the gate uses
  POST /api/proactive           -> Bearer; {action: more|mute, tag} — mute
                                   adds the slug to mycore.proactive.mute_tags
                                   (dedup, order kept), more removes it; 400
                                   unknown action / bad slug (shape only, no
                                   value echo) -> {ok, muted[], changed}
  GET  /api/exchange/quote      -> READ-ONLY public market probe: venue +
                                   optional symbol -> {venue, symbol, lines};
                                   own 10/60s sliding window -> 429
  GET  /api/companion           -> the companion strip's ONE state (car
                                   A-6): {state in thinking|watching|waiting|
                                   asleep|awake, reason, facts{console_turns,
                                   service_turn, mission_running,
                                   watch_targets, jobs, brain, channel,
                                   last_turn_age_s}, read_only}; loopback, no
                                   auth (status parity), counters/booleans
                                   only — never a path, URL, chat id or
                                   message; never dials the model (the brain
                                   fact is the cached `brain_facts()` rule)
  GET  /api/federation         -> FRIENDS card (car F, F3): {config (the
                                   validated mycore.federation block),
                                   config_error, address (MY aidog:
                                   address, "" before GENERATE), invite (one
                                   pasteable pairing line), key_present,
                                   peers[{addr, name, policy, host, added,
                                   rows, last}], listening, bound, audit[],
                                   read_only}; loopback, no auth; NO branch
                                   ever returns a private key or a message
                                   body
  POST /api/federation         -> Bearer; {action: generate|save|pair|
                                   remove|policy|send} — generate reads the
                                   identity ONCE into secrets.env; save
                                   writes the whole block through the ONE
                                   settings writer; pair parses ONE
                                   invitation line into a peer row; send is
                                   the owner's own SEND (no agent path
                                   reaches it) -> 400 shape-only naming the
                                   field, 409 already paired (no value is
                                   ever echoed)
  GET  /api/exchange/scope      -> the OBSERVED key scope (audit #11
                                   candidate 1): the venue is asked, with the
                                   owner's own key, what that key is granted ->
                                   {venue, observed{state, grants, detail},
                                   requested{uses, order_path}, flags[]}.
                                   Bearer WEB_TOKEN REQUIRED (P1-3: every
                                   probe is signed with an owner credential)
                                   READ-ONLY by construction (three
                                   account-permission queries; no order, no
                                   transfer, no key echo); whitelisted fields
                                   only; unknown venue -> 400; no key -> 200
                                   with state 'not_configured' (nothing is
                                   sent); own 6/60s sliding window -> 429
  GET  /api/exchange/plans      -> stored W2 order plans (read, no auth —
                                   same contract as every GET; fail-soft 503)
  GET  /api/quotes              -> Extensions car (Phase B): keyless READ-ONLY
                                   quotes, market=cn|us + symbol ->
                                   {ok, market, symbol, name, price, change,
                                   pct, currency, ts, source}; cn = Sina
                                   (GBK wire + mandatory Referer), us = Yahoo
                                   chart JSON. Honest failures: 400 bad
                                   market/symbol, 404 unknown symbol, 502/504
                                   upstream trouble (never a fabricated
                                   number), own 10/60s window -> 429;
                                   AIDOG_QUOTES_URL = offline mock seam
  POST /api/exchange/plans/<id>  -> Bearer WEB_TOKEN; {action: approve|reject|
                                   cancel} -> {plan} | 400 invalid action |
                                   404 unknown plan id (the ONLY approval
                                   surface: the model has no such route)
  GET  /api/agent/settings-plans -> car C: the owner-facing proposal list,
                                   newest first, each pending row carrying
                                   a DRY validation verdict (the same
                                   validator a hand-typed save runs)
  POST /api/agent/settings-plans/<id>
                                   -> Bearer WEB_TOKEN; {action: approve|
                                   reject} -> approve re-validates the
                                   stored patch and applies it through the
                                   SAME write core as POST /api/settings;
                                   invalid plan = 400 (stays pending) |
                                   404 unknown id | 409 already closed
  GET  /api/recovery           -> car K: the recovery center's read face —
                                   watchdog/escalation, settings-file
                                   sanity, console restart counters, clock
                                   skew, retired leftovers, old-log sizes,
                                   proxy mode, dirty-tree names (diagnosis
                                   ONLY — this product never auto-cleans)
  POST /api/service/restart {target:"watchdog"|"console"}
                                   -> car K B1/B3: recycle the watchdog
                                   session (detached + answered) | restart
                                   the console (202 FIRST, then this
                                   process dies and boot brings it back)
  POST /api/recovery/watchdog/retry {target}
                                   -> car K B2: queue the watchdog's command
                                   file (consumed at its next cycle start);
                                   409 when the target is healthy
  POST /api/recovery/cleanup {kind:"logs"}
                                   -> car K B7: delete OUR *.log artifacts
                                   older than 7 days (data/ + deploy/ only)
  POST /api/recovery/leftovers -> car K B5: kill ONLY the two retired
                                   transition-era sessions (aidog_gw/wd)
  POST /api/recovery/proxy {mode:"direct"|"default"}
                                   -> car K B4: write/clear deploy/
                                   proxy.local (direct mode); honest
                                   restart_required — applies on restart
  GET  /api/journey           -> car D: the adoption ladder (L0–L4) + the
                                   five ritual moments, computed from the
                                   owner's LOCAL state only — no new
                                   telemetry, no credential ever echoed
  POST /api/extensions/intent    -> Bearer WEB_TOKEN; {text} -> car 4 call
                                   site 1: which Extensions tab owns the
                                   request (Jev choice over finance/home/
                                   vehicle). 200 {available:true, tab,
                                   confidence, source} | 200 {available:false,
                                   reason: WORD} (off / no_key / unreachable /
                                   upstream — an honest "no fast path", never
                                   a guessed tab) | 400 bad text | 401
  GET  /api/chat/history        -> current console session (read, loopback)
  GET  /api/voice               -> voice engine capability (edge-tts presence),
                                   the active cast/tone + their tones/style,
                                   the probed voice count, and the cast
                                   catalog ({casts: [{id, gender, tones}]})
  POST /api/say                 -> synthesize speech -> audio/mpeg (cached,
                                   rate-limited, sanitized, JSON-only origin-guarded;
                                   optional {engine: edge|byok}, default = the
                                   settings media.tts_engine choice;
                                   the byok leg spends the OWNER's TTS
                                   credential -> WEB_TOKEN Bearer required,
                                   the keyless edge leg stays open (P1-3))
  POST /api/stt                 -> local speech-to-text: audio/* body on the
                                   independent STT_MAX_BODY budget, same loopback
                                   origin guard + own sliding rate window ->
                                   {text, language, duration} (honest 503/422)
  POST /api/image               -> Bearer WEB_TOKEN; {prompt, size?} ->
                                   {images: [{name, url}]} via imagegen (honest 503)
  GET  /api/media/<name>        -> one generated image from data/images/ (strict
                                   name whitelist, no traversal)
  GET  /api/artifacts           -> X17 gallery: generated-image catalog
                                   {images[{name, url, size, when, ext}],
                                   count, limit, offset, truncated} — newest
                                   first, bounded pages (?limit/?offset), an
                                   honest empty 200 when nothing was
                                   generated, 503 when the dir is unreadable
  GET  /api/sessions            -> X13 read face: {sessions[{id, when, size,
                                   summary[, hits, partial]}], count,
                                   truncated, limit, search?{q, method:
                                   "fts5", engine, fallback,
                                   case_insensitive}, prune{enabled, days,
                                   removed, kept, freed, errors, ran_at,
                                   advisory},
                                   advisory is one-shown per process; ?q= is
                                   real FTS5 full-text search over a lazily
                                   synced persistent index (BM25 order),
                                   honestly degrading to a labelled substring
                                   scan (method "substring", fallback true,
                                   reason fts5_unavailable|
                                   index_unusable|unindexable_query),
                                   ?limit= 1..500;
                                   ?id=<sid>&format=json|md exports ONE
                                   session as an attachment (400 bad id/
                                   format, 404 unknown id) — message content
                                   only, never a credential slot value
  GET  /api/discussions         -> community panel: the product repo's GitHub
                                   Discussions (anonymous REST read, 600s
                                   module cache, ?fresh=1 busts it):
                                   {available, discussions[{number, title,
                                   category, author, comments, updated_at,
                                   url}], checked_at[, reason]} — every
                                   failure answers 200 with available:false
                                   and a category-word reason only
                                   (not_public_yet | not_enabled |
                                   rate_limited | upstream_error | network):
                                   never a URL, an exception string, or a
                                   credential. While the repo is private this
                                   is the DESIGN state, not an error.
  GET  /api/discussions/categories
                                   -> {available, categories[{id, name,
                                   slug}], checked_at[, reason]} — the post
                                   composer's category list (GraphQL, so it
                                   needs AIDOG_COMMUNITY_PAT; without it the
                                   honest reason no_token|no_scope ships and
                                   the UI shows the setup hint)
  GET  /api/discussions/replies?number=N
                                   -> {available, number, replies[{id,
                                   author, body, created_at}], checked_at[,
                                   reason]} — anonymous REST read of one
                                   thread (public repo; 400 bad number)
  POST /api/discussions/create    -> Bearer; {title, body, category} ->
                                   {ok, number, url} | 400 validation |
                                   404 unknown category/discussion | 409
                                   not configured (reason no_token|no_scope)
                                   | 429 (reason busy|rate_limited, retry_s)
                                   | 502 (reason network|upstream_error)
  POST /api/discussions/comment   -> Bearer; {number, body} ->
                                   {ok, number, comment_id} — same ladder;
                                   writes share mycore.community's 30s
                                   interval + 120/2000 char caps with the
                                   agent's community_post tool
  POST /api/slots/verify          -> Bearer; {name} | {all:true} ->
                                   {results[{name, group, set, level:
                                   format|live, ok, reason, detail}]} — one
                                   credential check per row: shape rules
                                   everywhere, a real remote probe for the
                                   slots that have one (community PAT ->
                                   GitHub Discussions scope, GH PAT ->
                                   /user, bot token -> getMe, model key ->
                                   GET {base}/models). Values are never
                                   echoed; unset slots answer ok:null /
                                   reason not_set (honest, not a failure)
  GET  /api/skills/remote       -> official skills catalog (car 4, 0.5.47):
                                   {source: remote|cache|unavailable,
                                   fetched_at, count, skills[7-field rows]};
                                   5s fetch ceiling + 60s cache, fail-soft
                                   ladder (bundled site copy, then an honest
                                   empty 200 — never 5xx), loopback read,
                                   no auth (same contract as GET /api/mission)
  POST /api/skills/install     -> Bearer; {slug} — car H §3.2 one-click
                                   install (owner rulings Q1=A staged source,
                                   Q2=A one click): copies the staged package
                                   shipped with this release into
                                   data/skills — no network, no execution;
                                   400 bad slug / 404 not in the catalog /
                                   409 bundled, already-installed or package
                                   missing; success answers
                                   {ok, slug, files, source:"staged"}
  POST /api/skills/uninstall   -> Bearer; {slug} — deletes ONLY under
                                   data/skills (root-checked; the shipped
                                   overlay is untouchable by construction);
                                   404 when not installed
  POST /api/skills/toggle      -> Bearer; {slug, enabled} — writes the
                                   settings `skills.disabled` list through
                                   the settings grammar and the single file
                                   writer (idempotent; 400 on a bad
                                   slug/flag or a full list)
  POST /api/outbound_proxy/test -> Bearer; — car H §3.4 (Q3=A): fetch the
                                   owned catalog endpoint THROUGH the
                                   configured proxy, 8s ceiling ->
                                   {ok, reason_word, ms}; off ->
                                   "disabled", unusable URL -> "bad_url",
                                   transport failure -> refused/timeout/
                                   tls/dns/unreachable; the URL itself is
                                   never echoed
  GET  /api/checkpoints        -> X10 read face (Wave 5): metadata-only
                                   checkpoint catalog {entries[{id, ts, when,
                                   path, file, size, sha256}], count} — a
                                   snapshot BYTE never leaves
                                   mycore.checkpoint; ?id=<n> -> {entry} |
                                   400 non-numeric id | 404 unknown id;
                                   fail-soft empty 200, loopback, no auth
  POST /api/checkpoints        -> Bearer; {action:"restore", id} mirrors the
                                   CLI `--restore` one for one (400 bad
                                   shape, 404 unknown id, 409 missing/corrupt
                                   snapshot with mycore's own message in
                                   details[0]); one audit line per attempt
  GET  /api/profiles           -> X11 read face: {profiles[{name, default,
                                   active, secrets, settings, web_port,
                                   state_dir, state_files, can_remove}],
                                   count, active, profiles_root} — presence /
                                   counts / port only (an absent credential is
                                   false, never a redacted string)
  POST /api/profiles           -> Bearer; {action:"create"|"rm", name} runs
                                   the `aidog profile` CLI rules verbatim
                                   (400 invalid/reserved name, duplicate, or a
                                   state-file guard — NO --force on this
                                   route, the default profile is refused
                                   before any subprocess runs)
  GET  /api/memory             -> the read-only browsable view of the memory
                                   slots (local-only, no auth): every
                                   entry carries its provenance — the
                                   admission channel (curated:memory |
                                   curated:user | learned) and the opaque
                                   source id (mycore.memforget.source_id)
                                   of the text it owns, its bounded
                                   revision history and, when the text it
                                   now holds was never recorded by the
                                   product (a direct file edit), the
                                   `external` marker
  GET  /api/memory/forget/preview
                               -> READ-ONLY (no auth, like the other read
                                   faces): ?slot=memory|user|learned &title=
                                   -> {slot, title, channel, source_id,
                                   entries, affects{injection, memory_view,
                                   profile_coverage}, limits} — what a forget
                                   WOULD do and nothing more: counts, the
                                   opaque id, the channel, the honest D10
                                   limits. Never the entry text, never a file
                                   path, never a credential. 400 unknown slot
                                   | 404 unknown title (never a silent empty)
  POST /api/memory/forget     -> Bearer WEB_TOKEN; {slot, title} -> {ok, id,
                                   channel, already, limits}. Records a
                                   TOMBSTONE (D1): NOTHING is deleted, the
                                   source stays in its file and the read
                                   paths drop it from the next request on (no
                                   restart). A repeat is a no-op that reports
                                   already=true. 400 bad shape | 404 unknown
                                   slot or title
  GET  /api/profiling/forget/preview
                               -> READ-ONLY (no auth, like the other read
                                   faces): ?source=<src_…> -> {source_id,
                                   channel, items, affects{profile, score,
                                   coverage}, limits} — what a forget of one
                                   DERIVED profile item WOULD do and nothing
                                   more: the opaque id, the channel, the
                                   counts, the honest D10 limits. Never the
                                   token text, never an excerpt, never a file
                                   path, never a credential. 400 missing or
                                   malformed id | 404 unknown id
  POST /api/profiling/forget  -> Bearer WEB_TOKEN; {source_id} -> {ok, id,
                                   channel, already, limits}. Records a
                                   TOMBSTONE for one derived owner-profile
                                   item: NOTHING is deleted (the transcript
                                   row stays in the session file), the item
                                   leaves the derived profile at once and a
                                   re-analysis cannot reintroduce it. A
                                   repeat is a no-op that reports already=
                                   true. 400 bad shape | 404 unknown id |
                                   409 the ledger refused the write
  GET  /api/sessions/forget/preview
                               -> READ-ONLY (no auth, like the other read
                                   faces): ?source=<src_…> -> {source_id,
                                   channel, items, affects{recall,
                                   session_list, profile}, limits} — what a
                                   forget of one TRANSCRIPT MESSAGE WOULD do
                                   and nothing more: the opaque id, the
                                   channel, the counts, the honest D10
                                   limits. Never the message text, never a
                                   file path, never a credential. 400 missing
                                   or malformed id | 404 unknown or
                                   out-of-window id (never a guess)
  POST /api/sessions/forget   -> Bearer WEB_TOKEN; {source_id} -> {ok, id,
                                   channel, already, limits}. Records a
                                   TOMBSTONE for one transcript message: the
                                   transcript file is NEVER rewritten (D31),
                                   the message leaves the search, the
                                   fold-time recall, the session list, the
                                   export and the owner profile. A repeat is
                                   a no-op that reports already=true. 400 bad
                                   shape | 404 unknown or out-of-window id |
                                   409 the ledger refused the write
  GET  /static/i18n/<lang>.json -> locale packs served from the SSOT
                                   overlay/locales/ (en default, zh switchable)
"""
from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent
REPO = WEB_DIR.parent
STATIC = WEB_DIR / "static"
# Car HUB-2: the desktop app's own static tree. It is served from this same
# loopback origin (so the browser token, the locale packs and every /api route
# are shared with the console) but it is a separate surface: the window the
# owner keeps open all day, not a second copy of the console.
DESKTOP_APP = REPO / "desktop" / "app"

# Locale packs: single source of truth = overlay/locales/*.json, discovered by
# the stdlib-only loader. The repo root goes to the FRONT of sys.path so this
# vendored copy always wins.
if str(REPO) in sys.path:
    sys.path.remove(str(REPO))
sys.path.insert(0, str(REPO))
from lib import i18n  # noqa: E402
from lib import profile_paths  # noqa: E402  (car F §13.1: per-profile path seams)
from lib import skill_route  # noqa: E402  (car H §3.2: gallery roots follow the router's ladder)
from mycore import (bridge, chatbudget, checkin, checkpoint, cli, decision, evolution, federation, hooks, leash,  # noqa: E402  (X10 snapshots + config + MCP/ hooks/ terminal/ mission grammar/ sniff grammar/ profiling grammar/ search + push grammar/ decision client/ bridge grammar/ car-7 leash grammar/ D2 ledger grammar + car-E security self-check; car B-3: per-chat attribution)
                    conversation, ledger, mission, mcp, modeltier, pipeline,
                    proactive, profiling, propush,
                    prosearch, security, sniff, terminal, tts, voicecast)  # noqa: E402  (X10 snapshots + config + MCP/ hooks/ terminal/ mission grammar/ sniff grammar/ profiling grammar/ decision client/ bridge grammar/ car-7 leash grammar/ D2 ledger grammar + car-E security self-check)
from mycore import meter as model_meter  # noqa: E402  (v0.5.55 self-metering)
from mycore import netguard  # noqa: E402  (P1-2: credential redirects stay on-origin)
from mycore import memforget  # noqa: E402  (memory suppression ledger, D5/D6)
from mycore import menuusage  # noqa: E402  (car N-B: the local action counter)
from mycore import tokenecon  # noqa: E402  (car A-5: zero-token facts + lazy tools)
from mycore import presence  # noqa: E402  (car A-6: the companion's one state)
from mycore import memorylog  # noqa: E402  (batch 4-3: the memory revision timeline)
from mycore import continuity as continuity_mod  # noqa: E402  (car B-4: cross-terminal pick-up)
from mycore import secrets_store  # noqa: E402  (E2: secrets.env at-rest state)
from mycore import migrate as migrate_mod  # noqa: E402  (car B-7: bring another agent's memory over)
from mycore import bridges as bridges_mod  # noqa: E402  (car AD-1: shared-thread grammar, one rule set)
from mycore.assembly import (build_system_stack,  # noqa: E402
                              resolve_context_dirs, resolve_user_rules,
                              resolve_capability_path, resolve_cast_style,
                              resolve_peer_rule,
                              DEFAULT_OBEDIENCE, validate_obedience)
from mycore.compact import compact as _fold_context, measure  # noqa: E402  (X14: the loop's own payload metric + its own fold)
from mycore.loop import run_turn, run_turn_bounded  # noqa: E402
from mycore.steer import SteerQueue, SteerError  # noqa: E402 (batch 4-2: queueing steering)
from mycore.model import (ChatClient, effective_timeout,  # noqa: E402
                          public_error_class)
from mycore import failurecopy  # noqa: E402  (car U-1: what a model failure MEANS)
from mycore import away as away_mod  # noqa: E402  (car V-4: nobody is watching)
from mycore import ladder as ladder_mod  # noqa: E402  (car V-1: the action ladder)
from mycore import broker as broker_mod  # noqa: E402  (car V-2: the approval broker)
from mycore import route as route_mod  # noqa: E402  (car V-3: the router)
from mycore import eyes as eyes_mod  # noqa: E402  (car V-7a: eyes, no hands)
from mycore import routine as routine_mod  # noqa: E402  (car V-5: learned presses)
from mycore import home as home_mod  # noqa: E402  (car HOME-1: the house, read only)
from mycore import aipay as aipay_mod  # noqa: E402  (AI wallet: bounded auto top-up + receiving)
from mycore import filepeek as filepeek_mod  # noqa: E402  (car STUDIO-1: one text file, one read)
from mycore import taskstate  # noqa: E402  (P1-1: structured task state / compaction preflight)
from mycore import subagent_durable  # noqa: E402  (P1-2: durable subagent settings)
from mycore import machines as machines_mod  # noqa: E402  (P1-3: named machines)
from mycore import selfrepair as selfrepair_mod  # noqa: E402  (P1-4: job self-repair)
from mycore import skillguard  # noqa: E402  (P1-5: skill pre-install review)
from mycore import cachelife  # noqa: E402  (P2-2: prompt-cache lifecycle)
from mycore import sideask  # noqa: E402  (P2-3: side questions)
from mycore import jobsuggest  # noqa: E402  (P2-5: schedule suggestion cards)
from mycore import eventbatch  # noqa: E402  (P2-6: scheduler jitter / batch window)
from mycore import routinereview  # noqa: E402  (P2-7: automation instruction review)
from mycore import suggest as suggest_mod  # noqa: E402  (P2-8: next-step / completion)
from mycore import voice_session  # noqa: E402  (realtime half-duplex voice session)
from mycore import ratelimit as ratelimit_mod  # noqa: E402  (P2-1 web continuation)
from mycore import stategc  # noqa: E402  (P3 state retention)
from mycore import computer_use  # noqa: E402  (desktop batch plans, gated)
from mycore.service import (read_lang_file,  # noqa: E402  (0.5.122 bridge)
                            state_dir as mycore_state_dir,  # noqa: E402
                            menu_preview,  # noqa: E402 (car N-C preview)
                            BOT_COMMANDS)
from mycore.session import (Session, export_session, list_sessions,  # noqa: E402
                             prune_old, read_head, read_page, session_file,
                             write_session_file,
                             find_message_by_source_id,
                             message_is_visible, message_suppression,
                             visible_session_messages)
from mycore import recall as session_recall  # noqa: E402 (batch 4 item 1)
from mycore.tools import (KNOWN_TOOL_NAMES, build_registry,  # noqa: E402
                          resolve_disabled_tools, outbound_probe,
                          outbound_validate)
from mycore.x402 import x402_validate  # noqa: E402 (W3: grammar by the read)
def _resolve_web_port() -> tuple[int, str]:
    """Car A2 (port standard, owner decree 2026-11-01): the console port is a
    machine-local setting with one product default (19167). Resolution order:
      1. AIDOG_WEB_PORT env        — operator/automation override (highest)
      2. web/port.local            — one integer line, written by the
                                     settings card behind the Bearer gate
      3. 19167                     — the product default
    Returns (port, source) so /api/console can tell the UI the truth about
    where the running port came from.

    Audit P2: the env override obeys the SAME range rule as the file
    (1024..65535) and the same fall-through — a corrupt or out-of-range
    value (``0``, ``65536``, ``-1``) is not a port, so it resolves to the
    next source instead of binding a broken socket later: ``0`` used to
    build a ``:0`` URL the UI would hand out, ``65536`` used to parse and
    then fail at bind time. One honest log line per refusal, no value echo
    needed (the operator set it)."""
    env = os.environ.get("AIDOG_WEB_PORT", "").strip()
    if env:
        try:
            port = int(env)
        except ValueError:
            port = -1   # a corrupt override must not brick the console
        if 1024 <= port <= 65535:
            return port, "env"
        sys.stderr.write("web port: AIDOG_WEB_PORT must be an integer in "
                         "1024..65535; override ignored\n")
    try:
        pinned = int((WEB_DIR / "port.local").read_text(encoding="utf-8").strip())
        if 1024 <= pinned <= 65535:
            return pinned, "file"
    except (OSError, ValueError):
        pass
    return 19167, "default"


_WEB_PORT = _resolve_web_port()     # resolved ONCE: one log line, one truth
HOST, PORT = "127.0.0.1", _WEB_PORT[0]
PORT_SOURCE = _WEB_PORT[1]
try:
    VERSION = (REPO / "VERSION").read_text(encoding="utf-8").strip()  # single source of truth
except OSError:
    VERSION = "0.0.0"
# Car F (§13.1): per-profile path seams — AIDOG_PROFILE unset = these resolve
# to the exact pre-car-F paths (byte-identical legacy behavior). Every read
# point below (load_settings, POST /api/settings, _slot_value, voice/image
# credentials, media listing) follows through these names.
SECRETS = profile_paths.secrets_path(REPO)
# Car T-1: the file the console creates on a folder that has none (the portable
# build ships no secrets.env at all). Comments only — credentials follow.
FIRST_SECRETS_HEADER = (
    "# I'm AiDog credentials — created by the console on first start.\n"
    "# One KEY=value per line; comments live on their own line. The product\n"
    "# reports slot NAMES only and never prints a value.\n"
)
_token_mint_lock = threading.Lock()
SETTINGS_FILE = profile_paths.settings_path(REPO)
STATE_FILE = WEB_DIR / ".state.json"  # runtime state (gitignored): boot history
MAX_BODY = 16384
# Car 4c media face: binary payloads carry their OWN budgets — a voice note or
# a generated image is not JSON, and the transcriber enforces its own limits.
STT_MAX_BODY = 2_000_000        # raw audio bytes per /api/stt request
STT_MAX_DURATION = 60           # decoded seconds accepted (transcriber cap)
IMAGE_MAX_PROMPT = 2000         # chars in one image trial prompt
IMAGE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")   # served-file whitelist
MEDIA_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}
MEDIA_DIR = profile_paths.media_dir(REPO)  # imagegen's output dir (read-only here)
CHAT_MAX_CHARS = 4000                 # one console chat message (input cap)
CHAT_HISTORY_CAP = 2000               # per-message chars returned by /history
CHAT_HISTORY_LIMIT = 200              # GET /api/chat/history default page
CHAT_HISTORY_LIMIT_MAX = 500          # hard cap on ?limit= (batch 4 item 4)
CHAT_SESSION_NAME = "web"             # console session file stem (numeric
                                      # chat_ids belong to the TG service)
# Wave 6 delta2 (X12/X13/X16/X17): caps for the session/gallery/vision faces.
SESSION_LIST_LIMIT = 200          # GET /api/sessions default page size
SESSION_LIST_MAX = 500            # hard cap on ?limit=
SESSION_OFFSET_MAX = 1_000_000    # hard cap on ?offset= (bounds the slice)
SESSIONS_Q_MAX = 200              # chars in ?q= (FTS5 search, honest
                                  # substring fallback — mycore.session)
SESSION_RECALL_LIMIT = 20         # message-level cross-session hits returned
                                  # alongside ?q= (mycore.recall)
ARTIFACTS_LIMIT = 60              # GET /api/artifacts default page size
ARTIFACTS_MAX = 200               # hard cap on ?limit=
CHAT_BODY_MAX = 2_000_000         # chat POST body budget (X16 image attach;
                                  # the TEXT cap stays CHAT_MAX_CHARS=4000)
VISION_MAX_CHARS = 1_500_000      # chars in one data-URL image attachment
VISION_URL_RE = re.compile(
    r"^data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]{64,}={0,2}$")
PRUNE_DAYS_MAX = 3650             # mycore.session_prune_days bounds (0 = off)
DISK_LOW_FREE = 1024 ** 3         # X12 advisory: under 1 GiB free = warn once
REASONING_EFFORTS = ("", "low", "medium", "high")  # X15 enum ("" = off)
# Wave 3 backend (X5/X9/X14): caps for the new read/create faces.
UPSTREAM_TEST_TIMEOUT = 5.0           # seconds allowed to ONE endpoint probe
UPSTREAM_TEST_URL_MAX = 2048          # chars in an ad-hoc probe url
# Round D car 1 (D1 model one-click discovery): budgets for ONE read-only
# GET {base}/models. The 10s/1MB/200 ceilings are promises, not estimates —
# the timeout reader below clamps any seam back under the same ceiling.
DISCOVER_TIMEOUT_MAX = 10.0           # seconds for one discovery fetch
DISCOVER_TIMEOUT_MIN = 0.2            # floor (a seam may speed tests up)
DISCOVER_BODY_MAX = 1_048_576         # response body cap: 1 MiB + 1 byte read
DISCOVER_MODELS_MAX = 200             # honest cap on the returned model list
DISCOVER_KEY_MAX = 512                # chars in an inline api_key
# Owner 2026-11-10 (model-config UX fix): the directory GET is sent with a
# BROWSER-shaped agent — some relays/CDNs refuse a non-browser UA outright.
# It carries no credential, and ONLY the discovery path uses it (the other
# console fetches keep their own UA).
DISCOVER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/126.0.0.0 Safari/537.36")
CRON_PROMPT_MAX = 4096                # chars in a console-created job body
                                      # (the registry's own MAX_TEXT=4000
                                      # still applies inside create_job)
# Wave 5 delta1 (X10 checkpoints + X11 profiles): the profile name grammar is
# the SAME rule lib/profile_paths and aidog_persist enforce (three call sites,
# one rule — the CLI re-checks it anyway, this copy only saves a subprocess on
# an obviously bad name). Reserved names are never creatable, never removable.
PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
PROFILE_RESERVED = ("default", "profile")
_state_lock = threading.Lock()
# Mission board mutations (0.5.44): the console is a ThreadingHTTPServer, so
# read-modify-write on the registry runs under one lock (single active mission
# by construction — two concurrent starts must not both win).
_mission_lock = threading.Lock()


def _load_shim() -> dict:
    """Parse deploy/upstream_shim.env — the single file that may name the
    transitional upstream kernel; this console keeps zero upstream names of
    its own (deleted wholesale at the mycore swap)."""
    out: dict = {}
    try:
        text = (REPO / "deploy/upstream_shim.env").read_text()
    except OSError:
        return out
    for line in text.splitlines():
        m = re.match(r'^\s*export\s+([A-Z0-9_]+)="([^"]*)"\s*$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


SHIM = _load_shim()
PROFILE = Path(SHIM.get("AIDOG_PROFILE_DIR") or "/nonexistent")
KERNEL_CMD = SHIM.get("AIDOG_KERNEL_CMD") or ""
KERNEL_VERSION_CMD = SHIM.get("AIDOG_KERNEL_VERSION_CMD") or ""
_BRAND = SHIM.get("AIDOG_UPSTREAM_BRAND") or ""
_BRAND_RE = re.compile(rf"(?i)\b{re.escape(_BRAND)}\b") if _BRAND else None

# ------------------------------------------------------ P5-3 phase resolver --
# Phase-aware observability: the transition wiring (this shim file + the
# profile dir it points at) is the live brain until the mycore swap (P5-5)
# deletes it in the same car. SHIM_PRESENT is the single resolver; every
# shim/profile-dependent read below consults it and falls back to honest
# mycore-only facts when the wiring is gone (never an exception).
SHIM_PRESENT = (REPO / "deploy/upstream_shim.env").exists()

# mycore runtime probes (read-only, repo-relative): the chat service and its
# watchdog live beside the transition stack today and are the sole source
# after the swap. No restarts, no credentials, no machine paths in output.
MYCORE_STATE_DIR = profile_paths.state_dir(REPO)   # per-profile state root (env AIDOG_MC_STATE wins)
MYCORE_LANG_FILE = "lang.json"     # the bot's reply language (0.5.122 bridge)


def _mirror_lang_to_service(code: object) -> None:
    """Copy a console language pick into the bot's `<state>/lang.json`.

    The two surfaces keep their OWN stores (console: settings.language, bot:
    lang.json) — this is the one hand-off, and it only ever happens when the
    console's pick actually CHANGED. Fail-soft by contract: an unknown pack
    (a hand-edited settings.json) changes nothing, and any filesystem problem
    is one stderr line — the settings save has already succeeded.
    """
    if not isinstance(code, str) or not i18n.has_lang(code):
        return
    try:
        state = mycore_state_dir()
        state.mkdir(parents=True, exist_ok=True)
        target = state / MYCORE_LANG_FILE
        try:
            current = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = None
        if isinstance(current, dict) and current.get("lang") == code:
            return
        import tempfile
        fd, tmp = tempfile.mkstemp(dir=str(state), prefix=".lang-",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"lang": code}) + "\n")
            os.replace(tmp, target)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        sys.stderr.write(f"language mirrored to the chat service ({code})\n")
    except OSError as e:  # noqa: BLE001
        sys.stderr.write(f"language mirror failed: {type(e).__name__}\n")
MYCORE_PIDFILE = MYCORE_STATE_DIR / "mycore_service.pid"
MYCORE_SERVICE_LOG = MYCORE_STATE_DIR / "service.log"
MYCORE_WD_LOG = REPO / "data" / "mycore_watchdog.log"
MYCORE_WD_STATE = REPO / "deploy" / "watchdog.mycore.local.state.json"
MYCORE_WD_PROC = r"python3 -m mycore\.watchdog"
MYCORE_WD_FRESH_SEC = 300          # state file must be younger than 5 min
# The event name may contain UNDERSCORES (POLL_RECOVER, POLL_ERR, ...). A
# trailing \b after [A-Za-z]+ never matches an underscore (it is a word
# character), which left the panel's last event empty for the most common
# events. The name is matched as a whole token instead.
SERVICE_LINE_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\s+([A-Za-z][A-Za-z0-9_]*)")
SERVICE_EVENT_LEVEL = {"ABORT": "urgent", "ERROR": "urgent", "CRITICAL": "urgent",
                       "WARN": "warn", "WARNING": "warn",
                       "FLEET": "info"}
# Poll health is separate from process liveness: a running service whose
# getUpdates loop keeps failing/aborting is not a working Telegram channel.
# A long poll returns every ~30s, so 120s without a logged success is stale.
MYCORE_POLL_STALE_SEC = 120
SERVICE_POLL_OK = ("POLL_OK", "POLL_RECOVER")

# Console defaults are deployment-neutral on purpose: personal data-source paths
# live in web/settings.json (gitignored) and are edited through POST /api/settings.
DEFAULT_SETTINGS: dict = {
    "language": "en",
    "refresh_sec": 10,
    "sound": False,
    "voice_volume": 80,
    "alert_preview": "off",
    # Display currency (owner 2026-10-18): default $ /USD; costs are computed
    # in source CNY and converted with auto FX (free daily endpoint) or a
    # manual rate (`fx_rate` = CNY per 1 display unit; 0 = auto).
    "currency": "USD",
    "fx_rate": 0.0,
    # mycore kernel model (owner 2026-10-18): test default = local gateway
    # group E + mimo-v2.6-flash; user-configurable via CONSOLE (P4-1b),
    # env MYCORE_BASE_URL / MYCORE_MODEL still override at call time.
    "mycore": {"base_url": "http://127.0.0.1:3460/v1",
               "model": "mimo-v2.6-flash",
               # v0.5.55 gateway panel: absent == these defaults == today's
               # behavior (empty chain extras, fixed order, no rate caps).
               "endpoints": [], "rotation": "", "max_rpm": 0, "max_tpm": 0,
               # SNIFF car: the sense board partition (always present so the
               # console renders it without an absence check). Fresh lists —
               # the module constant's own lists are never shared here.
               "sniff": {**sniff.DEFAULT_SETTINGS,
                         "sources": [], "rules": []},
               # Car A-3: the observation budget (docs/design/
               # proactive_service_design.md). The constraint ships ON and
               # the feature OFF: a fresh install bounds unprompted speech
               # without ever starting a conversation on its own. Fresh
               # lists — the module constant's own lists are never shared.
               "proactive": {**proactive.DEFAULT_SETTINGS,
                             "tags": [], "mute_tags": []},
               # Car A-4/V-A: how the dog answers (text vs voice per channel
               # and input kind) and who it sounds like. The matrix ships at
               # "answer a voice note in kind" and "a typed message stays
               # text"; the persona is one of the six verified built-ins.
               "conversation": conversation.parse_config(None),
               # Car N-B: the usage counter + the adaptive-menu switches.
               # `record` ships ON (a local counter, no content, no egress),
               # `auto_add` ships OFF (acting on a habit is the proactive
               # half and must be opted into). No lists to copy here.
               "menu": dict(menuusage.DEFAULT_SETTINGS),
               # Car A-5: the token-economy switches. `zero_token` and
               # `digest` ship ON (they only make the product answer state
               # questions for free and stop the model probing local
               # directories); `lazy_tools` ships ON above the threshold — a
               # small registry is always fully advertised. No lists here.
               "tokenecon": dict(tokenecon.DEFAULT_SETTINGS),
               # Car B-3: the per-chat spend cap (docs/design/
               # chat_budget_design.md). Shipped OFF — enabled=false, both
               # caps 0 — so a fresh install spends exactly as today. Fresh
               # lists: the module constant's own list is never shared.
               "leash": {"chat_caps": {**leash.DEFAULT_CHAT_CAPS,
                                        "exempt": []}},
               # Car F (F1): cross-instance federation. Shipped OFF with no
               # peers: nothing is reachable and (until F2) no socket exists.
               # The peer list is settings (design section 4); the module only
               # validates it and returns, so there is one writer.
               "federation": federation.parse_config(None),
               # Car 4 (D6) decision endpoint row: OFF by default = every
               # Jev call site keeps today's behavior byte-for-byte. The KEY
               # is deliberately NOT a settings field — it lives in the
               # DECISION_API_KEY slot (presence-only everywhere), so a
               # settings write can never aim another slot at an external
               # service. Empty url/model = the vendor defaults.
               "decision": {"enabled": False, "url": "", "model": "",
                            "router_model": ""},
               # Car C (agent foundation): sub-agent bounds — absent ==
               # these defaults == today's shipped behavior (3 parallel, 12
               # iters). Live: mycore.subagent reads them per delegate call.
               "subagent": {"max_parallel": 3, "max_iters": 12},
               "cache_life": dict(cachelife.DEFAULTS),
               "compaction": dict(taskstate.DEFAULTS),
               # G2 scheduled auto-apply: shipped OFF (fail-closed) — the
               # daily service leg only ever applies when this is an
               # explicit true. Absent key == today's behavior byte-for-byte.
               "update": {"auto_apply": False},
               # Security car H: http_fetch's private-address switch —
               # shipped FALSE (fail-closed): loopback/RFC1918/link-local/
               # shared/reserved targets are refused on every leg. TRUE is
               # the OWNER's explicit action to allow them (a local fixture,
               # a LAN service); the value is a plain boolean and the only
               # surface that carries it is the settings document itself.
               "http_fetch": {"allow_private": False}},
    "usage": {"metrics_url": "http://127.0.0.1:3456/metrics",
              "pricing_config": "", "log_dir": "", "model_pricing": {}},
    # Inbound/outbound channel adapters (car C): non-secret config only —
    # credentials live in secrets.env slots (CHANNEL_*), never here.
    "channels": {
        "discord": {"enabled": False, "allow": [], "channel_ids": []},
        "slack": {"enabled": False, "allow": [], "channel_ids": []},
        "email": {"enabled": False, "allow": [], "to": "", "from": "",
                  "smtp_host": "", "smtp_port": 587, "smtp_ssl": False,
                  "imap_host": "", "imap_port": 993},
        "webhook": {"enabled": False, "url": ""},
        "dingtalk": {"enabled": False},
        "feishu": {"enabled": False, "allow": [], "chat_ids": []},
        "wechat": {"enabled": False},
        "whatsapp": {"enabled": False, "phone_number_id": ""},
        "signal": {"enabled": False, "url": "", "allow": []},
    },
    # Media face (car 4c): console voice/image configuration — non-secret only
    # (credential slots TTS_API_KEY / IMAGE_API_KEY live in secrets.env and
    # never serialize). Wake phrases are user data with a bilingual default;
    # the zh phrase is \u-escaped so this source file stays ASCII per the
    # source-language lint (locale packs are the only CJK-bearing files).
    "media": {"image_base_url": "", "image_model": "", "tts_base_url": "", "tts_model": "",
              "stt_engine": "auto", "stt_model": "auto", "stt_language": "auto",
              "tts_engine": "edge",
              "wake_phrases": ["hey aidog"]},
    # W2 Web3 auto-approval caps (owner decree 2026-10-25): FAIL-CLOSED
    # zeros — 0 means nothing approves itself, so every plan waits for the
    # owner in the console. Non-secret numbers; mycore.exchanges.thresholds
    # re-validates them on every read and collapses anything unusable to 0.
    "web3": {"auto_usd_per_tx": 0.0, "auto_usd_daily": 0.0},
    # Evolution loop schedule (frontend coverage 1.5): a copy of
    # mycore.evolution.DEFAULT_SETTINGS — that constant stays the source of
    # truth (copied, never invented) and this partition is always present in
    # GET /api/settings so the console never has to treat absence as default.
    "evolution": dict(evolution.DEFAULT_SETTINGS),
    # Anonymous usage ledger (D2 car): a copy of mycore.ledger.DEFAULT_
    # SETTINGS — the constant stays the source of truth; the block is always
    # present so the console card renders without an absence check. Module
    # default is OFF with an empty endpoint (fail-closed); the product seed
    # (web/settings.example.json) is what makes fresh installs report.
    "ledger": dict(ledger.DEFAULT_SETTINGS),
    # Mission reporting tier (0.5.44): a copy of mycore.mission.DEFAULT_
    # SETTINGS — the constant stays the source of truth; the partition is
    # always present so the console renders the tier without an absence check.
    "mission": {**mission.DEFAULT_SETTINGS,
                "max_continue": mission.CONTINUE_DEFAULT},
    # Outbound proxy (car H §3.4, ruling Q3=A): opt-in routing of aidog's own
    # http_fetch through a self-hosted proxy. Grammar lives in mycore.tools
    # (outbound_validate) next to the runtime read; shipped OFF = stock
    # direct behavior byte-identical.
    "outbound_proxy": {"enabled": False, "url": ""},
    # W3 x402 read-only dry run (owner decree: dry run first): the ONE
    # switch plus the owner's endpoint allow-list. Grammar lives in
    # mycore.x402 (x402_validate) next to the runtime read; shipped OFF
    # with an empty list = zero x402 requests, fail-closed (a malformed
    # block collapses to off at read time too).
    "x402": {"enabled": False, "endpoints": []},
    # Bridge partition (car 6, line 5 / D9): a copy of mycore.bridge.
    # DEFAULT_SETTINGS — the constant is the source of truth and the block is
    # always present so the console renders the card without an absence check.
    # Fail-closed by construction: enabled=false and an empty allow-list
    # route nothing.
    "bridge": dict(bridge.DEFAULT_SETTINGS),
    # Event hooks partition (car 4a): {} = no hook configured. Present by
    # default for the same reason — the editor renders an honest empty set.
    "hooks": {},
    # Guardrails partition (car 7, D11 restraint): a copy of mycore.leash.
    # DEFAULT_GUARDRAILS — the constant stays the source of truth and the
    # block is always present so the console renders the card without an
    # absence check. Both caps 0 = OFF (opt-in): today's behavior unchanged.
    "guardrails": dict(leash.DEFAULT_GUARDRAILS),
    # Obedience partition (car 7, D11 obedience): a copy of mycore.assembly.
    # DEFAULT_OBEDIENCE — empty lists = nothing injected into the stack
    # (the pre-car-7 system stack stays byte-for-byte).
    "obedience": dict(DEFAULT_OBEDIENCE),
    # Car H (§3.2): the skills partition — the owner's switch-off list.
    # The console toggle writes it through the settings grammar, skill_route
    # reads it fail-soft. Absent == [] == every mounted skill enabled.
    "skills": {"disabled": [], "revoked": []},
    # Car D (novice onboarding, owner feedback #10): the Extensions board is
    # USER-curated — categories appear only when the owner adds them (a
    # preset example is inert until adopted). Empty = the shipped Finance
    # tab only; the console renders the composer without an absence check.
    "extensions": {"categories": []},
    # Car I (owner #16): the explicit feature-visibility region. Absent ==
    # global == shipped behavior byte-for-byte; only the console Region card
    # and the setup wizard write it, and the value never leaves the machine
    # (zero detection, zero upload — owner ruling 2026-11-03).
    "region": {"code": "global"},
    # Discoverability car: the TG command-menu partition — enabled ON by
    # default (the shipped menu IS the product's discoverability surface),
    # `commands` absent = publish all 11 BOT_COMMANDS. The service reads the
    # LIVE file once at poll-loop start; enabled=false clears the menu there.
    "botmenu": {"enabled": True},
    # Pipeline car (owner concept: acquiring customers automatically): a copy
    # of mycore.pipeline.DEFAULT_SETTINGS — that constant stays the source of
    # truth and the block is always present so the console renders the controls
    # without an absence check. Shipped OFF: the kill switch is the default, and
    # `physical_address` must be filled before any message may be sent.
    "pipeline": dict(pipeline.DEFAULT_SETTINGS),
    # AiDog Desktop (car HUB-2): which of the four window layouts the desktop
    # shell opens. The app writes this one key; `presence` is the shipped
    # default (the owner's 2026-12-11 ruling: the tray companion is the
    # everyday face, the other three are a choice).
    # Car VOICE-1: `input` is the window's own modality memory -- "voice"
    # records the last choice; `auto_listen` is the separate, explicit switch
    # that lets the microphone open on launch (default false: a remembered
    # modality alone never spends model tokens from ambient sound).
    "desktop": {"mode": "presence", "input": "text", "auto_listen": False},
    # Car V-4 (Away mode): when nobody is watching the console, a finished
    # turn is handed to the chat service, which speaks it to the owner's
    # phone. ON by default — an install with a phone should reach that phone
    # without being taught to — and `false` is the one kill switch.
    "away": dict(away_mod.AWAY_DEFAULTS),
    # Car V-1 (action ladder): the ledger of which means worked for which
    # task. ON by default — it costs nothing until a caller asks it a
    # question — and `false` is the one kill switch (the tool then refuses
    # honestly instead of quietly forgetting).
    "ladder": dict(ladder_mod.LADDER_DEFAULTS),
    # Car V-2 (approval broker): a money approval needs a signature from a
    # terminal, so the console's approve button asks for one instead of
    # deciding. ON by default (gate="money") — an install that can move money
    # should ask a person the first time; `enabled: false` or `gate: "off"`
    # is the documented, deliberate way to run without it.
    "broker": dict(broker_mod.DEFAULTS),
    # Car V-7a (the eyes): read the focused window's accessibility tree. OFF
    # until a person turns it on — other applications' text is a permission, not
    # a feature. There is no hand in this build: nothing here can click, type or
    # take a screenshot (asserted against mycore/eyes.py by the core suite).
    "eyes": dict(eyes_mod.EYES_DEFAULTS),
    # Car V-3 (routing slots): which of three minds answers which question.
    # `enabled` ships ON and `cheap_model` ships EMPTY — the policy is inert
    # until the owner names a second model, so a fresh install spends exactly
    # as much as before (see mycore.route.armed).
    "route": dict(route_mod.DEFAULT_SETTINGS),
    # Car HOME-1 (the house): one Home Assistant address, read on demand and
    # never written to. OFF with no address — a card that reads a house nobody
    # pointed it at would be a card that guesses. The token is NOT here: it
    # lives in the HA_TOKEN slot, so the settings file stays credential-free
    # (the `settings get` invariant) and the same slot feeds a SENSE source.
    "home": dict(home_mod.DEFAULT_SETTINGS),
    # P1-3 named remote machines: policy is settings, registry/keys live in
    # the profile state dir and secrets.env slots (never in settings).
    "machines": dict(machines_mod.DEFAULTS),
    "aipay": json.loads(json.dumps(aipay_mod.DEFAULT_SETTINGS)),
    # Car ANNOUNCE-1: which release note this person has already read. ONE
    # version string ("" = none), written when they close the banner or the
    # note itself. It lives in settings — not in the browser's session — so
    # "do not show me this one again" survives a closed tab, and the NEXT
    # release announces itself because the stored word stops matching.
    "update": {"dismissed": "", "auto": True, "interval_hours": 6},
    "scheduler": dict(eventbatch.DEFAULTS),
    "routinereview": dict(routinereview.DEFAULTS),
    "suggestions": dict(suggest_mod.DEFAULTS),
    "computer_use": dict(computer_use.DEFAULTS),
    "delegation": dict(subagent_durable.DEFAULTS),
}

# Car HUB-2: the four layouts AiDog Desktop can wear. The first one is the
# default; an unknown word is refused by the settings grammar rather than
# silently ignored, so a corrupted file cannot leave the app with no layout.
DESKTOP_MODES = ("presence", "cockpit", "deck", "studio")
# Car VOICE-1: the two ways the window's conversation may start. A closed set
# for the same reason as the layouts -- a typo must be refused, not guessed
# into either a dead microphone or an unexpected one.
DESKTOP_INPUTS = ("voice", "text")
# The Need-A partitions (owner profiling, outer-web search) live INSIDE the
# `mycore` block — `mycore.profiling` and `mycore.search` are the only
# readers (mycore/profiling.py:settings_block, mycore/prosearch.py:settings_block)
# and `MYCORE_KEYS` carries them. An earlier revision ALSO put copies of them
# at the top level; those copies were dead (nothing read them) and, because
# `ALLOWED_TOP` does not list them, they made `validate_settings_patch`
# reject the whole default document — which broke the BACKUP/RESTORE settings
# section permanently (the restore endpoint answers 503 for any settings
# payload). The ckx round-trip gate is the one that catches it.
ALLOWED_TOP = ("language", "refresh_sec", "sound", "voice_volume",
               "alert_preview", "currency", "fx_rate", "mycore", "usage",
               "evolution", "channels", "hooks", "media", "web3", "mission",
               "bridge", "guardrails", "obedience", "ledger", "extensions",
               "skills", "outbound_proxy", "region", "botmenu",
               "pipeline", "x402", "desktop", "away", "ladder", "broker",
               "update", "route", "eyes", "home", "aipay", "machines",
               "scheduler", "routinereview", "suggestions", "computer_use",
               "delegation")
# Car I: the only legal region.code values (explicit owner choice, never a
# detected value — see the DEFAULT_SETTINGS note).
REGION_CODES = ("global", "cn")
# Car ANNOUNCE-1: what `settings.update.dismissed` may hold — empty (nothing
# dismissed) or one version token. Deliberately not a strict semver: the gate's
# job is to refuse a sentence or an object, not to argue about suffixes.
DISMISSED_RE = re.compile(r"^$|^[0-9A-Za-z][0-9A-Za-z.+-]{0,39}$")
def _broker_exchange_fields(plan: dict) -> dict:
    """The fields an exchange approval is bound to (car V-2).

    Deliberately a SMALL, number-only subset: approving `pl_ab12` for 0.01
    BTC must not be able to approve 1 BTC, another venue or another side, so
    every value that decides what moves is in the digest. Timestamps and
    counters stay out — they change without changing the decision."""
    fields: dict = {}
    for key in ("id", "venue", "side", "symbol", "order_type", "qty",
                "price", "notional_usd"):
        val = plan.get(key)
        fields[key] = val if isinstance(val, (str, int, float)) \
            and not isinstance(val, bool) else None
    return fields


def _broker_exchange_summary(plan: dict) -> str:
    """One line a person can judge at a glance in `aidog broker list`."""
    venue = str(plan.get("venue") or "?").upper()
    side = str(plan.get("side") or "?").upper()
    symbol = str(plan.get("symbol") or "?")
    notional = plan.get("notional_usd")
    qty = plan.get("qty")
    parts = [venue, side, symbol]
    if isinstance(qty, (int, float)) and not isinstance(qty, bool):
        parts.append(f"qty {qty:g}")
    if isinstance(notional, (int, float)) and not isinstance(notional, bool):
        parts.append(f"~${notional:,.2f}")
    return " ".join(parts)


USAGE_KEYS = ("metrics_url", "pricing_config", "log_dir", "model_pricing")
MYCORE_KEYS = ("base_url", "model", "context_dirs", "upstreams", "mcp",
               "mcp_official", "shell",
               "tools_off", "models", "budget", "session_prune_days",
               "reasoning_effort", "endpoints", "rotation", "max_rpm",
               "max_tpm", "sniff", "decision", "subagent", "timeout",
               "compaction", "cache_life",
               "max_tokens", "run_deadline", "allowed_roots", "profiling",
               "search", "fleet", "update", "http_fetch", "proactive",
               "conversation", "menu", "tokenecon", "leash", "federation")
# Pipeline car: the six writable fields of the acquisition-pipeline controls
# card (mycore.pipeline.py owns the bounds; this tuple owns the field set).
PIPELINE_KEYS = ("enabled", "auto_source", "interval_min", "daily_cap",
                 "from_name", "physical_address", "opt_out_note",
                 # the drafting brain (design D1/D2): the mode and the
                 # money-burn cap. Both are in mycore.pipeline's
                 # DEFAULT_SETTINGS, so the validator accepts them.
                 "drafting", "model_drafts_per_day")
# Car 4 (D6): fields the mycore.decision block accepts — the key slot is NOT
# one of them (see the DEFAULT_SETTINGS note).
DECISION_KEYS = ("enabled", "url", "model", "router_model")
# The intent route only ever forwards a short excerpt (mycore.decision slices
# to 1200 chars before the wire); this is the request-side cap.
INTENT_TEXT_MAX = 2000
# v0.5.55: structured endpoint slots the console form may reference — the
# SAME allowlist mycore.modeltier enforces at parse time (single source of
# truth is the regex; this tuple only documents it for the route layer).
# P1-4: OPENAI_API_TOKEN is deliberately NOT in this list. It is the
# INBOUND /v1 gate token (this server's own Bearer), while every name here
# is OUTBOUND surface: the value is resolved and sent to an
# operator-chosen external host (discover, the per-key probe, the failover
# chain). Sending the inbound gate token to a third party is exactly the
# confusion this removes; the /v1 gate itself is untouched.
MODEL_KEY_SLOTS = ("MODEL_API_KEY",
                   "MODEL_UP_K1", "MODEL_UP_K2", "MODEL_UP_K3", "MODEL_UP_K4",
                   "MODEL_UP_K5", "MODEL_UP_K6", "MODEL_UP_K7", "MODEL_UP_K8")
MODEL_KEY_SLOT_RE = re.compile(r"^(?:MODEL_API_KEY|MODEL_UP_K[1-8])$")
# Car D (novice onboarding #10): the user-curated Extensions board bound.
EXT_CATEGORIES_MAX = 8
MYCORE_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$")
# Audit P2: `.match()` + a trailing `$` still accepted a string whose ONLY
# trailing character is a newline (`$` matches before a final `\n`), so
# `"demo\n"` passed the settings gate and reached the store. `fullmatch`
# closes exactly that hole and changes nothing else: every model id the
# class already allowed (letters, digits, `.`, `_`, `:`, `/`, `-`) still
# matches — `re.fullmatch(r'…$', s) is re.match(r'…\Z', s)`.
# Verified before the switch: fullmatch("demo\n") -> None,
# fullmatch("openrouter/gpt-x") -> match.
# mycore.models / mycore.budget join the schema (activation car §1.6): the
# raw-file consumers (service._allowed_models / service._budget /
# subagent._allowed_models / acp) read the SAME document the console writes,
# so validating them here keeps the console view and the runtime view in
# agreement. `[]` is legal (= whitelist off, honest); budget stays OUT of
# DEFAULT_SETTINGS on purpose — absent = cli default, exactly as before.
MODELS_MAX = 32
MODEL_ID_MAX = 128
BUDGET_MIN, BUDGET_MAX = 4000, 1000000
# Per-tool kill switch (v0.5.32): each mycore.tools_off entry is one tool
# name — lowercase snake, bounded at 40 chars (mirrors the name grammar the
# registry itself uses). The KNOWN_TOOL_NAMES membership check lives in the
# branch below (import is fail-closed: an unavailable catalog refuses writes).
TOOLS_OFF_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
TOOLS_OFF_MAX = 32
# File transfer car (0.5.90): mycore.allowed_roots = EXTRA directories the
# file/write tools may touch beyond the built-in repo + system-temp pair.
# Bounded (a roots list is a policy, not a shopping list); absent key = the
# default pair byte-identical (mycore.tools._settings_extra_roots -> ()).
ROOTS_MAX = 16
# Supported UI languages = the discovered locale packs (overlay/locales/*);
# fallback keeps validation sane if the packs are ever unreadable.
LANGS = tuple(i18n.languages()) or ("en", "zh")
ALERT_PREVIEWS = ("off", "warn", "urgent")
CURRENCY_SYM = {"USD": "$", "CNY": "¥", "EUR": "€", "GBP": "£", "JPY": "¥"}
CURRENCIES = tuple(CURRENCY_SYM)
# Channel adapter config partition (car C): per-channel allow-lists and the
# field schema validated by validate_settings_patch (all-or-nothing).
CHANNEL_KEYS = ("discord", "slack", "email", "webhook",
                "dingtalk", "feishu", "wechat", "whatsapp", "signal")
_CHANNEL_SCHEMA = {
    "discord": ("enabled", "allow", "channel_ids"),
    "slack": ("enabled", "allow", "channel_ids"),
    "email": ("enabled", "allow", "to", "from", "smtp_host", "smtp_port",
              "smtp_ssl", "imap_host", "imap_port"),
    "webhook": ("enabled", "url"),
    "dingtalk": ("enabled",),
    "feishu": ("enabled", "allow", "chat_ids"),
    "wechat": ("enabled",),
    "whatsapp": ("enabled", "phone_number_id"),
    # signal carries `allow`: its inbound leg is real (daemon polling), and
    # the service gate is fail-closed on channels.signal.allow (empty/absent
    # = deny every sender), so the list must be writable here.
    "signal": ("enabled", "url", "allow"),
}
# Media partition (car 4c): field schema validated like the other blocks —
# URLs must be http(s)+host (empty = off), models/engines are closed enums,
# wake phrases are a short list of single-line strings.
MEDIA_KEYS = ("image_base_url", "image_model", "tts_base_url", "tts_model",
              "stt_engine", "stt_model", "stt_language", "tts_engine",
              "wake_phrases")
# W2 Web3 partition: the two auto-approval caps, all-or-nothing like every
# other block (both keys or neither), numbers only, bounded by the same
# THRESHOLD_MAX_USD mycore.exchanges applies at read time.
WEB3_KEYS = ("auto_usd_per_tx", "auto_usd_daily")
WEB3_CAP_USD = 1000000
# car VOICE-2: `auto` = SenseVoice when its weights are installed, else the
# largest whisper weight on disk. A reader may name a specific engine too —
# then a missing engine is an honest 503 "install it", never a silent fallback.
STT_ENGINES = ("auto", "sensevoice", "whisper")
STT_MODELS = ("auto", "tiny", "base", "small")
# Spoken language hint (whisper only; SenseVoice detects it). `auto` is the
# default because a console language is not a speech language.
STT_LANGUAGES = ("auto", "zh", "en", "ja", "ko", "yue")
TTS_ENGINES = ("edge", "byok")
WAKE_PHRASES_MAX = 3
WAKE_PHRASE_MAX_LEN = 64

# ------------------------------------------- credential-slot catalog (1.1) ---
# Console-editable secrets.env slots: fixed allowlist, grouped for the
# settings credential editor. Anything not listed here (owner infra slots
# AIDOG_CF_* / AIDOG_R2_*, legacy dead slots) is NOT console-writable and is
# never listed — deny by default. WEB_TOKEN is presence-only: the gate must
# not rewrite itself (rotate it by hand), so it is listed but not writable.
SECRET_GROUPS: dict = {
    "core": ("MODEL_API_KEY", "MYCORE_TG_TOKEN", "AIDOG_TG_ALLOWED_USERS",
             "AIDOG_GH_PAT", "AIDOG_COMMUNITY_PAT", "MYCORE_WD_CHAT"),
    "gateway": ("OPENAI_API_TOKEN", "DECISION_API_KEY"),
    "web3": ("OKX_API_KEY", "OKX_API_SECRET", "OKX_API_PASSPHRASE",
             "KRAKEN_API_KEY", "KRAKEN_API_SECRET",
             "BINANCE_API_KEY", "BINANCE_API_SECRET"),
    "channels": ("CHANNEL_WEBHOOK_SECRET", "CHANNEL_DISCORD_TOKEN",
                 "CHANNEL_SLACK_TOKEN", "CHANNEL_SMTP_USER", "CHANNEL_SMTP_PASS",
                 "CHANNEL_IMAP_USER", "CHANNEL_IMAP_PASS",
                 "CHANNEL_DINGTALK_WEBHOOK", "CHANNEL_DINGTALK_SECRET",
                 "CHANNEL_FEISHU_APP_ID", "CHANNEL_FEISHU_APP_SECRET",
                 "CHANNEL_WECHAT_APPID", "CHANNEL_WECHAT_APP_SECRET",
                 "CHANNEL_WHATSAPP_TOKEN", "CHANNEL_SIGNAL_TOKEN"),
    "media": ("TTS_API_KEY", "IMAGE_API_KEY", "PEXELS_API_KEY", "MPT_LLM_API_KEY"),
    "connectors": ("LINEAR_API_KEY", "NOTION_API_KEY"),
    # Car 6 (D10): the Connections card — provider tokens with a READ-ONLY
    # default posture. Named after the upstream's own env-var names so an
    # operator can export the same value for wrangler / gh without invention.
    # Car H adds AIDOG_PROXY_AUTH (proxy auth for the outbound-proxy seam):
    # a CONNECTIONS-group slot rendered by the Outbound proxy card — the
    # settings file itself must hold no credentials (the `settings get`
    # invariant), so the auth lives here, presence/listen-only everywhere.
    "connections": ("CLOUDFLARE_API_TOKEN", "GITHUB_TOKEN",
                    "AIDOG_PROXY_AUTH",
                    # Car HOME-1: the Home Assistant long-lived token. A curated
                    # slot because the SENSE board's `home` source names it too
                    # (`HA_TOKEN` is the product's own placeholder), so ONE
                    # token feeds both the house card and a sweep — and a person
                    # can paste it in the console instead of hand-editing
                    # secrets.env. Presence/listen-only like every row here.
                    "HA_TOKEN"),
    # Car 8 (CKX-P2): the agent-backup passphrase. Presence-only like every
    # other row here; its VALUE never enters a response, a log line, argv or
    # the model context — mycore.ckxbackup hands it to ONE child environment.
    "backup": ("AIDOG_CKX_PASSWORD",),
    # AI wallet: the sub-wallet package passphrase (presence-only everywhere)
    # and the optional cloud-merchant API key. Approval-key material and
    # wallet recovery phrases are deliberately absent from this catalogue.
    "aipay": ("AIPAY_SUBWALLET_PASSPHRASE", "AIPAY_API_KEY", "AIPAY_WEBHOOK_SECRET"),
}
SECRET_SLOTS: dict = {name: group for group, names in SECRET_GROUPS.items()
                      for name in names}          # 39 editable slots
SECRET_PRESENCE_ONLY = ("WEB_TOKEN",)             # listed, never writable
SECRET_VALUE_MAX = 4096                           # chars, one line

# ------------------------------------- backup / restore plane (CKX-P1 / D4) ---
# The console's OWN encrypted backup surface (car 3). An export is the ONE
# place in this server where a credential slot VALUE leaves the process, so
# every rule below exists to keep that fact narrow, explicit and un-loggable:
# the value goes straight from the reader into the response document and
# never into a log line, an exception or a status string.
BACKUP_SCHEMA = "aidog.backup.v1"         # envelope marker (the CKX meta id)
BACKUP_SCHEMA_VERSION = "1"
BACKUP_INCLUDES = ("secrets", "settings", "memory", "skills")
# Fixed memory slot names — a restore can NEVER address an arbitrary path.
BACKUP_MEMORY_FILES = ("MEMORY_curated.md", "USER_curated.md",
                       "EVOLUTION_learned.md")
# Batch 4-3: the timeline slot label each fixed memory file maps to (the
# same labels the memory view and the forget control use).
BACKUP_MEMORY_SLOTS = {BACKUP_MEMORY_FILES[0]: "memory",
                       BACKUP_MEMORY_FILES[1]: "user",
                       BACKUP_MEMORY_FILES[2]: "learned"}
BACKUP_MEMORY_MAX_BYTES = 512 * 1024      # per memory slot, in BOTH directions
BACKUP_MAX_BODY = 4 * 1024 * 1024         # restore body budget: a whole
                                           # payload rides in on one request
# Exportable slots = the 38 catalog slots + the model-key pool slots that
# are NOT catalogued (writable by POST /api/secrets but not listed): the two
# overlap names are dropped, so the union is 47 today. WEB_TOKEN is
# presence-only and therefore can never appear in a backup.
BACKUP_SECRET_SLOTS = tuple(SECRET_SLOTS) + tuple(
    name for name in MODEL_KEY_SLOTS if name not in SECRET_SLOTS)

# ---------------------------------------- activation checklist formats (§1.1) ---
# Format rules reported by GET /api/setup. Each pattern MIRRORS one entry of
# `deploy/aidog_setup.py` SLOTS — the wizard is the source of truth for "is
# this slot filled correctly" — and tests/web_console_p3.py imports the wizard
# module and asserts these strings are byte-equal to the wizard's compiled
# patterns, so the two definitions cannot drift apart.
SLOT_PATTERNS: dict = {
    "WEB_TOKEN": r"^\S{16,}$",
    "MYCORE_TG_TOKEN": r"^\d{4,}:[A-Za-z0-9_-]{20,}$",
    "AIDOG_TG_ALLOWED_USERS": r"^\d+(,\d+)*$",
    # Owner ruling (2026-11-01): ANY provider's key is welcome — the old
    # 8+ floor refused legitimate short keys (local gateways, one-api
    # tokens). One line, no spaces, non-empty; empty = keyless endpoint.
    "MODEL_API_KEY": r"^\S+$",
}
# The wizard's required set (aidog_setup --check pending semantics).
REQUIRED_SLOTS = ("WEB_TOKEN", "MYCORE_TG_TOKEN", "AIDOG_TG_ALLOWED_USERS")
# Car I (Q5 ruling): under region.code == "cn" these two Telegram slots drop
# OUT of the required set (a Feishu/DingTalk-only install reaches ready).
# REQUIRED_SLOTS itself stays untouched so every pre-car-I probe keeps pinning
# the same tuple — requiredness is DERIVED per request in collect_setup and
# mirrored by the wizard's --check.
TG_SLOTS_OPTIONAL_UNDER_CN = ("MYCORE_TG_TOKEN", "AIDOG_TG_ALLOWED_USERS")
# Fixed checklist order: (item id, slot name, i18n hint key, English fallback).
# The server sends the KEY for the locale pack plus a short English fallback so
# the row is readable even before the pack carries the translation.
SETUP_ITEMS: tuple = (
    ("web_token", "WEB_TOKEN", "act.hint.web_token",
     "the console write token \u2014 CREATE MY KEY below when this folder has "
     "none, otherwise paste WEB_TOKEN from secrets.env"),
    ("model_key", "MODEL_API_KEY", "act.hint.model_key",
     "not needed for loopback endpoints"),
    ("tg_token", "MYCORE_TG_TOKEN", "act.hint.tg_token",
     "Telegram bot token from @BotFather (123456789:AA...)"),
    ("tg_allowlist", "AIDOG_TG_ALLOWED_USERS", "act.hint.tg_allowlist",
     "numeric Telegram user ids, comma-separated (fail-closed while empty)"),
)
# Slots whose VALUE is format-checked on a console write (activation car
# §1.9) — a mirrored wizard pattern, extendable per slot. Empty = clear and
# is legal for every slot; the value itself is never echoed in the refusal.
SLOT_WRITE_PATTERNS: dict = {
    "AIDOG_TG_ALLOWED_USERS": SLOT_PATTERNS["AIDOG_TG_ALLOWED_USERS"],
    # P1-4: OPENAI_API_TOKEN left the outbound MODEL_KEY_SLOT_RE, so its
    # one-line shape rule is stated here explicitly — byte-identical to the
    # model-key rule it used to inherit (a write refuses a value with
    # whitespace; the value itself is never echoed).
    "OPENAI_API_TOKEN": r"^\S+$",
    "PEXELS_API_KEY": r"^\S+$",
    "MPT_LLM_API_KEY": r"^\S+$",
}
# Env-var NAMES the operator may export into the console process; only the
# names ever serialize into /api/capabilities (the value may be a URL with
# embedded credentials or a model list).
ENV_OVERRIDE_VARS = ("MYCORE_BASE_URL", "MYCORE_MODEL", "MYCORE_UPSTREAMS",
                     "MYCORE_MCP", "MYCORE_TOOLS_OFF", "AIDOG_CONTEXT_DIRS",
                     "AIDOG_IMAGE_URL", "AIDOG_TTS_URL")

# ---------------------------------------------------------------- helpers ----

# Car HUB-4: the only tool ARGUMENT a window may draw.
TOOL_PATH_MAX = 512


def _tool_path_hint(args) -> str:
    """The one argument a tool card may name, or "" when it must not.

    A tool call's arguments can carry machine paths, commands and credentials,
    so the stream ships NONE of them — except a `path` that stays inside the
    repository, which the operator already typed into the conversation. Every
    other shape (absolute path, URL, NUL, ../-escape, over-long string) is
    dropped rather than sanitised: the card then says just the tool's name.
    """
    if not isinstance(args, dict):
        return ""
    raw = args.get("path")
    if not isinstance(raw, str) or not raw or len(raw) > TOOL_PATH_MAX:
        return ""
    if "\x00" in raw or "://" in raw:
        return ""
    try:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = REPO / candidate
        rel = candidate.resolve().relative_to(REPO.resolve())
    except (OSError, ValueError):
        return ""
    return rel.as_posix() if rel.parts else ""


def proc_alive(pattern: str) -> bool:
    if not pattern:
        return False
    try:
        return subprocess.run(["pgrep", "-f", pattern], capture_output=True, timeout=5).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    """TCP connect probe. `host` defaults to loopback (the historical
    behaviour) — endpoint_reachable passes the REAL endpoint host, because
    a remote gateway's open port is never visible on 127.0.0.1 (user report
    #20: the port fallback always said False for a remote base).

    Never raises: endpoint_reachable's contract is "an unparsable URL is
    simply unreachable", so a sandbox/audit hook that refuses the socket
    must read as CLOSED, not crash the read route that asked."""
    try:
        with socket.socket() as s:
            s.settimeout(1.5)
            return s.connect_ex((host, port)) == 0
    except OSError:
        return False


def _model_panel(cfg_bits: dict) -> dict:
    """Model channel panel — a REACHABLE endpoint is not a working model.

    The old probe asked GET /models for HTTP 200; any auth-refusing endpoint
    answered 401 and was reported as a fault while chat worked (owner report
    2026-12-28). The probe now resolves the FIRST model unit the same way
    ChatClient does (env > settings > defaults, envslots/secrets.env key)
    and makes one bounded chat-completions call. Any HTTP answer with a
    JSON body that is not a 401/403/404/405/5xx outage counts as reachable
    (a 400 validation reply still proves the channel answers); transport
    failure, auth refusal or an outage is `down` with a sanitized detail.
    The key value never enters the detail."""
    from mycore import cli as _cli, model as _model, envslots as _slot
    try:
        cfg = _cli.resolve_model_config()
        units = cfg.units() if hasattr(cfg, "units") else ()
        unit = units[0] if units else (cfg.base_url, cfg.api_key_env, cfg.model)
        base_url, key_slot, model = (str(unit[0] or "").rstrip("/"),
                                     str(unit[1] or ""),
                                     str(unit[2] or ""))
    except Exception as e:  # noqa: BLE001 — a bad config is an honest down
        return {"id": "model", "state": "down",
                "detail": f"config unavailable ({type(e).__name__})"}
    if not base_url.lower().startswith(("http://", "https://")):
        return {"id": "model", "state": "down",
                "detail": "endpoint is not an http(s) URL"}
    key = ""
    for slot in [x for x in key_slot.split(",") if x]:
        try:
            if os.environ.get(slot):
                key = os.environ[slot]
                break
            got = _slot.slot_value(slot)
            if got:
                key = got
                break
        except Exception:  # noqa: BLE001 — absence is the normal case
            continue
    if not key:
        try:
            key = read_env_slot("MODEL_API_KEY") or ""
        except Exception:  # noqa: BLE001
            key = ""
    url = base_url + "/chat/completions"
    payload = json.dumps({"model": model or "probe", "max_tokens": 1,
                          "messages": [{"role": "user", "content": "hi"}]}
                         ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    last = ""
    for attempt in (0, 1):
        req = urllib.request.Request(url, data=payload, headers=headers,
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=6.0) as r:
                body = r.read(2048)
                return {"id": "model", "state": "up",
                        "detail": f"{base_url} model={model} "
                                  f"answered HTTP {r.status}"}
        except urllib.error.HTTPError as e:
            code = int(getattr(e, "code", 0) or 0)
            if code in (400, 422, 200):
                return {"id": "model", "state": "up",
                        "detail": f"{base_url} model={model} "
                                  f"answered HTTP {code} (reachable)"}
            if code in (401, 403):
                return {"id": "model", "state": "down",
                        "detail": f"{base_url} refused the key (HTTP {code})"}
            if code == 404:
                return {"id": "model", "state": "down",
                        "detail": f"{base_url} has no chat/completions "
                                  f"(HTTP 404) — check the endpoint path"}
            last = f"HTTP {code}"
        except Exception as e:  # noqa: BLE001 — transport failure
            last = type(e).__name__
        if attempt == 0:
            time.sleep(0.4)
    return {"id": "model", "state": "down",
            "detail": f"{base_url} unreachable ({last or 'no answer'})"}


def http_status(url: str, timeout: float = 2.5) -> int | None:
    for attempt in (0, 1):  # first call in a fresh process can flake (observed P2)
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return r.status
        except Exception:  # noqa: BLE001
            if attempt == 0:
                time.sleep(0.4)
                continue
            return None
    return None


def fetch_text(url: str, timeout: float = 2.5) -> str | None:
    """GET a loopback text resource with one retry (same flake policy as http_status)."""
    for attempt in (0, 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            if attempt == 0:
                time.sleep(0.4)
                continue
            return None
    return None


def read_env_slot(name: str) -> str | None:
    """Own-line read of one slot from secrets.env — the value is never logged.

    E2: the store text comes through the ONE shared reader — plaintext as-is
    (byte-identical historical reads), decrypted in memory when the store is
    encrypted, "" when locked (fail-closed absence; `secrets_store.state()`
    is how a surface tells locked from unset — never a plaintext fallback)."""
    return _slot_from_text(secrets_store.secrets_text(SECRETS), name)


def _slot_from_text(text: str, key: str) -> str | None:
    """Own-line slot match over already-read text (glue-pit safe). The value
    stays inside the caller's presence check — it never reaches any output."""
    m = re.search(rf"(?m)^{re.escape(key)}=(\S[^\r\n]*)$", text)
    return m.group(1).strip() if m else None


def _slot_value(path: Path, key: str) -> str | None:
    """Own-line slot read from any env-style file (glue-pit safe). The value
    stays inside the caller's presence check — it never reaches any output."""
    try:
        text = path.read_text()
    except OSError:
        return None
    return _slot_from_text(text, key)


def _read_text(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""


class SecretsStoreError(RuntimeError):
    """E2 write refusal with a chat-safe reason word only (never a value,
    never the passphrase): `store locked` (encrypted and no usable
    passphrase — rule3, the caller must NOT fall back to plaintext) or
    `encrypt unavailable` (unlock worked but the CKX child cannot run)."""


def write_env_slot(name: str, value: str) -> bool:
    """Own-line atomic write of one secrets.env slot (frontend coverage 1.2).
    Returns True only when the stored value actually changed (idempotent).

    Every OTHER line of the file is preserved byte-exact: the edit happens on
    the raw bytes, the temp file lands in the same directory and
    `os.replace` swaps it in, then mode 0600 is enforced. `value` stays
    inside this frame — it never reaches a log line, response or exception;
    failures surface as OSError to the caller, which maps them to a
    type-name-only error.

    E2 (opt-in): a PLAIN store keeps this exact byte path (default-off rule
    4). An ENCRYPTED store is decrypted into memory first, edited there and
    re-encrypted before the atomic replace — plaintext never lands on disk
    (rule 2); locked raises SecretsStoreError("store locked") instead of
    ever writing plaintext (rule 3).
    """
    path = SECRETS
    encrypted = secrets_store.detect(path) == "encrypted"
    if encrypted:
        if secrets_store.is_locked(path):
            raise SecretsStoreError("store locked")
        raw = secrets_store.secrets_text(path).encode("utf-8")
    else:
        raw = path.read_bytes() if path.exists() else b""
    new_val = value.encode("utf-8")
    # Line detection allows the EMPTY value (`NAME=`): an existing placeholder
    # line is replaced in place, never duplicated by an append.
    line_re = re.compile(rb"(?m)^" + re.escape(name.encode("ascii"))
                         + rb"=([^\r\n]*)$")
    hit = line_re.search(raw)
    if hit:
        if hit.group(1) == new_val:
            return False                      # already stored — no write
        updated = raw[:hit.start(1)] + new_val + raw[hit.end(1):]
    else:
        sep = b"" if (not raw or raw.endswith(b"\n")) else b"\n"
        updated = raw + sep + name.encode("ascii") + b"=" + new_val + b"\n"
    plain_text = None
    if encrypted:
        plain_text = updated.decode("utf-8")   # the edited plaintext (memory)
        blob = secrets_store.encrypt_bytes(updated)
        if blob is None:
            # unlocked at read time but no usable passphrase/child now:
            # refuse rather than write plaintext (rule 3).
            raise SecretsStoreError("encrypt unavailable")
        updated = blob
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, updated, chmod=0o600)
    if plain_text is not None:
        # refresh the in-process snapshot: later reads must see THIS write
        # (single-writer discipline), never the pre-write plaintext.
        secrets_store.set_text(path, plain_text)
    return True


# ------------------------------------------ backup / restore (CKX-P1) --------

class BackupReadError(RuntimeError):
    """A backup section could not be READ. Carries an HTTP status and a reason
    WORD only — never a path, never a slot value."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


def backup_memory_paths() -> dict:
    """The three backupable memory slots, resolved through the ACTIVE profile
    (default profile = the pre-car-F overlay/memory paths)."""
    slots = profile_paths.memory_slots()
    return {BACKUP_MEMORY_FILES[0]: slots[0],
            BACKUP_MEMORY_FILES[1]: slots[1],
            BACKUP_MEMORY_FILES[2]: profile_paths.learned_path()}


def backup_payload(include) -> dict:
    """Build one export payload for `include` (a subset of BACKUP_INCLUDES).

    Sections absent from `include` are absent from the result. Only existing,
    non-empty memory slots ride; a section that cannot be read honestly raises
    BackupReadError instead of shipping a half-truth. This function writes
    NOTHING to a log — the values it reads stay inside the caller's response."""
    payload: dict = {}
    if "secrets" in include:
        secrets: dict = {}
        for name in BACKUP_SECRET_SLOTS:
            value = read_env_slot(name)
            if value:
                secrets[name] = value
        payload["secrets"] = secrets
    if "settings" in include:
        payload["settings"] = load_settings()
    if "memory" in include:
        mem: dict = {}
        for name, path in backup_memory_paths().items():
            try:
                raw = path.read_bytes()
            except FileNotFoundError:
                continue
            except OSError:
                raise BackupReadError(503, "memory slot unreadable") from None
            if not raw:
                continue
            if len(raw) > BACKUP_MEMORY_MAX_BYTES:
                raise BackupReadError(503, "memory slot over the backup cap")
            try:
                mem[name] = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise BackupReadError(503, "memory slot is not utf-8") from None
        payload["memory"] = mem
        # D6: the suppression set rides ALONG with the memory section, so a
        # restore on another machine keeps the suppression instead of
        # silently un-forgetting a source. It is omitted when nothing was
        # forgotten — the payload stays byte-identical to the old shape.
        try:
            rows = memforget.load_rows()
        except memforget.LedgerUnavailable:
            raise BackupReadError(503, memforget.LEDGER_UNAVAILABLE) from None
        if rows:
            payload["tombstones"] = rows
    if "skills" in include:
        skills, skipped = backup_skills_payload()
        payload["skills"] = skills
        # Absent when nothing was skipped, so the envelope keeps its old
        # byte shape for a machine with no unusual skill.
        if skipped:
            payload["skills_skipped"] = skipped
    return payload


def _slot_format_reason(name: str) -> str:
    """Plain-words explanation of a slot's shape rule — names the RULE, never
    the value and never the raw regex (owner ask 2026-11-01: a refusal must
    be actionable, and ANY provider's key is welcome)."""
    if MODEL_KEY_SLOT_RE.match(name):
        return ("one line without spaces — any provider's key works; "
                "leave the slot empty when the endpoint needs none")
    if name == "OPENAI_API_TOKEN":
        # Same words as the model-key rule it used to inherit (P1-4): the
        # inbound gate token keeps its exact write contract.
        return ("one line without spaces — any provider's key works; "
                "leave the slot empty when the endpoint needs none")
    if name == "AIDOG_TG_ALLOWED_USERS":
        return "digits and commas only (e.g. 123456789, or 111,222)"
    return "does not match the slot format"


def _backup_secret_reason(name: str, value: str) -> str:
    """The SAME value rules POST /api/secrets enforces (length, one line, no
    edge whitespace, per-slot shape) as a reason WORD — the value itself is
    never echoed into the reason."""
    if len(value) > SECRET_VALUE_MAX:
        return f"value too long (max {SECRET_VALUE_MAX} chars)"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return "value must be a single line (no control characters)"
    if value != value.strip():
        return "value must not start or end with whitespace"
    fmt_pat = SLOT_WRITE_PATTERNS.get(name)
    if fmt_pat is None and MODEL_KEY_SLOT_RE.match(name):
        fmt_pat = SLOT_PATTERNS["MODEL_API_KEY"]
    if value and fmt_pat and not re.match(fmt_pat, value):
        return _slot_format_reason(name)
    return ""


def backup_apply_secrets(doc: dict) -> dict:
    """Apply one secrets section slot BY slot: a refusal never stops the other
    slots (the honest partial report the restore contract promises). Log lines
    carry names and counts only — never a value."""
    names: list[str] = []
    failed: list[dict] = []
    for name, value in doc.items():
        if not isinstance(name, str) or not isinstance(value, str):
            failed.append({"name": str(name)[:64], "reason": "invalid entry"})
            continue
        group = SECRET_SLOTS.get(name)
        if group is None and MODEL_KEY_SLOT_RE.match(name):
            group = "model"            # the 8 pool slots ride a backup too
        if group is None:
            failed.append({"name": name[:64],
                           "reason": ("slot is not writable"
                                      if name in SECRET_PRESENCE_ONLY
                                      else "unknown slot")})
            continue
        reason = _backup_secret_reason(name, value)
        if reason:
            failed.append({"name": name, "reason": reason})
            continue
        try:
            write_env_slot(name, value)
        except SecretsStoreError as e:  # E2: locked store — reason word only
            failed.append({"name": name, "reason": str(e)})
            continue
        except OSError as e:  # noqa: BLE001 — type name only, never a value
            failed.append({"name": name,
                           "reason": f"persist failed: {type(e).__name__}"})
            continue
        names.append(name)
    sys.stderr.write(f"backup restore secrets set={len(names)} "
                     f"failed={len(failed)}\n")
    return {"set": len(names), "names": names, "failed": failed}


def backup_apply_settings(doc: dict) -> dict:
    """Apply one settings section through the EXISTING all-or-nothing
    validator (no second settings grammar exists), merged onto the RAW stored
    document exactly like POST /api/settings.

    Audit P2-⑦: a restore runs the SAME two write guards a hand-typed save
    runs — the literal MCP credential refusal and the sentinel resolve
    (destination-bound) — so a backup can never smuggle a literal secret
    past the console's own rule, nor clobber a stored credential with the
    projection's placeholder."""
    detail = _reject_literal_mcp_headers(doc)
    if detail:
        return {"applied": False, "changed": [], "errors": [detail]}
    clean, errors = validate_settings_patch(doc)
    if errors:
        return {"applied": False, "changed": [], "errors": errors}
    try:
        stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    clean, redact_err = _unredact_settings_patch(clean, stored)
    if redact_err:
        return {"applied": False, "changed": [], "errors": [redact_err]}
    merged = deep_merge(stored, clean)
    persisted = merged != stored
    if persisted:
        try:
            atomic_write_json(SETTINGS_FILE, merged)
        except OSError as e:  # noqa: BLE001 — type name only
            return {"applied": False, "changed": [],
                    "errors": [f"persist failed: {type(e).__name__}"]}
        sys.stderr.write(f"backup restore settings "
                         f"keys={','.join(sorted(clean))}\n")
        mc_patch = clean.get("mycore")
        if isinstance(mc_patch, dict) and "session_prune_days" in mc_patch:
            session_prune_view(force=True)
        if {"currency", "fx_rate", "usage"} & set(clean):
            with _usage_lock:
                _usage_cache["ts"], _usage_cache["data"] = 0.0, None
    return {"applied": True, "changed": sorted(clean), "persisted": persisted}


def _memory_entry_levels(channel: str) -> tuple[int, int]:
    """The heading levels that delimit one stored entry of a memory slot.

    Mirrors the rule mycore.memforget applies when it drops a suppressed
    entry: the learned slot is written as "## <date> (learn)" entries (level
    2 only), a curated file is human-authored and may nest headings (levels
    1-6). The suppression COUNTS below must name the SAME entries the filter
    drops, so the rule is stated once, here, next to the counting."""
    return (2, 2) if channel == memforget.CHANNEL_LEARNED else (1, 6)


def _suppressed_entry_counts(path: Path, text: str, kept: str,
                             local: memforget.TombstoneSet,
                             incoming: memforget.TombstoneSet,
                             effective: memforget.TombstoneSet) -> tuple[int, int, int, bool]:
    """How many stored entries each suppression set removes from one slot.

    Returns (by the LOCAL ledger, by the TRAVELLING set, merged, exact).
    The merged count is the number of DISTINCT entries filtered, so it can
    be lower than the sum of the two sets when both match the same entry.
    Counts only — never an id, an excerpt, a path or a credential.

    `exact` says whether the merged count reconciles with the filter's own
    output (`kept` is what the filter wrote). It is False only when the
    stored file nests headings in a way this build does not count the same
    way the filter does; the caller then says so instead of reporting a
    number it cannot back up."""
    if not text:
        return (0, 0, 0, True)
    channel = memforget.channel_for_path(path)
    min_level, max_level = _memory_entry_levels(channel)
    _, chunks = memforget.split_sections(text, min_level, max_level)
    _, kept_chunks = memforget.split_sections(kept, min_level, max_level)
    by_local = 0
    by_travelling = 0
    by_merged = 0
    for chunk in chunks:
        body = chunk["body"]
        if effective.contains_section(channel, body):
            by_merged += 1
        if local.contains_section(channel, body):
            by_local += 1
        if incoming.contains_section(channel, body):
            by_travelling += 1
    dropped = len(chunks) - len(kept_chunks)
    return (by_local, by_travelling, by_merged, dropped == by_merged)


def _count_phrase(count: int) -> str:
    """A plain count of entries ("1 entry" / "0 entries")."""
    return f"{count} entry" if count == 1 else f"{count} entries"


def _suppression_note(applied: bool, local_hits: int, travelling_hits: int,
                      merged_hits: int) -> str:
    """One plain-English line about the suppression a restore applied.

    The line is a STATEMENT, never a promise: with no set in force it says
    so outright, so a restore that silently dropped nothing is never read
    as a clean restore."""
    if not applied:
        return ("no suppression set applied. The backup carried no suppression "
                "set and this profile's suppression ledger is empty, so "
                "nothing could be filtered.")
    if merged_hits == 0:
        return ("suppression applied, but no restored entry matched it, so "
                "nothing was filtered.")
    return (f"suppression applied. {_count_phrase(merged_hits)} filtered in "
            f"total: {_count_phrase(local_hits)} by this profile's ledger, "
            f"{_count_phrase(travelling_hits)} by the set that travelled with "
            f"the backup.")


def _cross_machine_warning() -> str:
    """The honest cross-machine limit, in one line the operator can act on.

    A restore into a profile with an EMPTY ledger, from a payload that
    carries NO suppression set, cannot know about a suppression made
    elsewhere — the set that travels with a backup did not exist yet when
    the backup was taken. The product states that limit instead of
    pretending the restore was clean."""
    return ("the restored memory was not filtered. This backup carried no "
            "suppression set and this profile's suppression ledger is empty, "
            "so a source forgotten elsewhere could not be kept out. Export a "
            "new backup after a forget, so the suppression travels with it.")


def backup_apply_memory(doc: dict, tombstones: list | None = None) -> dict:
    """Write the three fixed memory slots (never an arbitrary path), each
    capped and written atomically; a refusal is reported per file and the
    remaining files still land.

    Every restored file is filtered through the suppression set FIRST (D5):
    the local tombstones plus the set that travelled with the backup (D6).
    A restore therefore cannot reintroduce a forgotten source, and the
    travelling set is merged into the local ledger so the suppression
    outlives the restore. With no tombstones the filter is the identity
    and the written bytes are exactly the payload's bytes.

    The response says what the suppression ACTUALLY did (D17): how many
    entries the local ledger filtered, how many the travelling set
    filtered, how many entries were filtered in total, whether any set was
    in force at all, and the honest cross-machine limit when neither a
    travelling set nor a local ledger was there to filter with (D18).
    Counts and plain words only — never an id, an excerpt, a path or a
    credential. The keys are ADDITIVE, so an older reader of this response
    keeps working unchanged."""
    paths = backup_memory_paths()
    unreadable_set = tombstones is not None and not isinstance(tombstones, list)
    incoming = memforget.TombstoneSet.from_rows(
        row for row in (tombstones if isinstance(tombstones, list) else [])
        if isinstance(row, dict))
    try:
        local = memforget.load_set()
    except memforget.LedgerUnavailable:
        return {"files": [], "bytes": 0, "suppression": {"status": "unavailable"},
                "failed": [{"name": "memory", "reason": memforget.LEDGER_UNAVAILABLE}]}
    effective = local.merged(incoming)
    files: list[str] = []
    failed: list[dict] = []
    total = 0
    filtered_local = 0
    filtered_travelling = 0
    filtered_merged = 0
    counts_exact = True
    for name, text in doc.items():
        path = paths.get(name) if isinstance(name, str) else None
        if path is None:
            failed.append({"name": str(name)[:64],
                           "reason": "unknown memory slot"})
            continue
        if not isinstance(text, str):
            failed.append({"name": name, "reason": "content must be a string"})
            continue
        data = text.encode("utf-8")
        if len(data) > BACKUP_MEMORY_MAX_BYTES:
            failed.append({"name": name,
                           "reason": f"over the {BACKUP_MEMORY_MAX_BYTES} byte cap"})
            continue
        kept_text = memforget.filter_slot(path, text, tombstones=effective)
        counts = _suppressed_entry_counts(path, text, kept_text, local,
                                          incoming, effective)
        data = kept_text.encode("utf-8")
        # Batch 4-3 (memory timeline): what this slot held BEFORE the
        # overwrite. None means the prior state is unknown (unreadable):
        # record nothing rather than invent a revision. Read before the
        # write; the record below is side-band and fail-soft.
        try:
            old_text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            old_text = ""
        except (OSError, ValueError):
            old_text = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if name == BACKUP_MEMORY_FILES[2]:
                # The learned slot is written by the /learn path too, which
                # appends to it under the evolution mutation lock. The
                # restore takes the SAME lock (one implementation, one lock
                # inode), so the two can never interleave: either the
                # learn lands first and the restore overwrites it (the
                # restore's whole-file contract, unchanged), or the restore
                # lands first and the learn appends after it — the learned
                # entry survives. A lock that cannot be taken is refused
                # HONESTLY: this file is not written and the refusal is
                # reported per file, while the other slots still land.
                with evolution.mutation_lock(path, evolution.REPO):
                    _atomic_write(path, data, chmod=0o644)
            else:
                _atomic_write(path, data, chmod=0o644)
        except evolution.EvolutionLockError:
            failed.append({"name": name,
                           "reason": "the learned-memory lock is held by "
                                     "another writer — this file was not "
                                     "written"})
            continue
        except OSError as e:  # noqa: BLE001 — type name only
            failed.append({"name": name,
                           "reason": f"persist failed: {type(e).__name__}"})
            continue
        files.append(name)
        # Batch 4-3 (memory timeline): a restore OVERWRITES the slot, so
        # record the entries whose stored form changed — side-band only,
        # fail-soft (memorylog never raises), and only for titles the
        # FILTERED payload still holds: a section the suppression filter
        # removed never enters the log.
        if old_text is not None:
            memorylog.record_slot_write(BACKUP_MEMORY_SLOTS.get(name, ""),
                                        old_text, kept_text, "restore")
        total += len(data)
        filtered_local += counts[0]
        filtered_travelling += counts[1]
        filtered_merged += counts[2]
        counts_exact = counts_exact and counts[3]
    tombstone_result = None
    if incoming:
        try:
            tombstone_result = memforget.import_rows(incoming.rows)
        except memforget.MemforgetError as e:
            tombstone_result = {"imported": 0, "skipped": 0,
                                "error": str(e)[:80]}
            failed.append({"name": "tombstones",
                           "reason": "persist failed: MemforgetError"})
    sys.stderr.write(f"backup restore memory files={len(files)} "
                     f"bytes={total} failed={len(failed)} "
                     f"tombstones={(tombstone_result or {}).get('imported', 0)} "
                     f"filtered_local={filtered_local} "
                     f"filtered_travelling={filtered_travelling} "
                     f"filtered_merged={filtered_merged} "
                     f"counts_exact={counts_exact}\n")
    out = {"files": files, "bytes": total, "failed": failed}
    if tombstone_result is not None:
        out["tombstones"] = tombstone_result
    warnings: list[str] = []
    if unreadable_set:
        warnings.append("the backup carried a suppression set this product "
                        "could not read, so none of it was applied.")
    if not counts_exact:
        warnings.append("the filtered count could not be reconciled with the "
                        "filter's own output (the stored file nests headings "
                        "in a way this build counts differently) — treat the "
                        "filtered count as a floor, not a total.")
    if files and not effective:
        # Nothing was in force to filter with: the payload carried no set
        # and this profile's ledger is empty (D18).
        warnings.append(_cross_machine_warning())
    out["suppression"] = {
        "applied": bool(effective),
        "filtered_local": filtered_local,
        "filtered_travelling": filtered_travelling,
        "filtered_merged": filtered_merged,
        "counts_exact": counts_exact,
        "local_set_size": len(local.ids),
        "travelling_set_size": len(incoming.ids),
        "note": _suppression_note(bool(effective), filtered_local,
                                  filtered_travelling, filtered_merged),
    }
    out["warnings"] = warnings
    return out


# ------------------------------------- installed skills in the bundle (CKX-P3) --
# Car CKX-P3 (CKX portability, design `ckx_cross_machine_design.md` D5): the
# user's own installed-skill layer rides along. `data/skills/<slug>/` is what
# the one-click gallery and another agent's import write; it is NOT
# reproducible from the repository, so a bundle that drops it is not a
# migration. Skills are MACHINE-level (shared by every profile) while the
# other three sections are profile-scoped — stated in the feature doc, not
# hidden. The bounds keep one restore inside the 4 MiB body budget the
# channel already has (memory may take 1.5 MiB, skills at most 1 MiB more).
BACKUP_SKILLS_MAX = 40                     # one bundle never stages a catalog
BACKUP_SKILL_MAX_BYTES = 128 * 1024        # one SKILL.md body
BACKUP_SKILLS_TOTAL_BYTES = 1024 * 1024    # all skill text in one bundle
BACKUP_PROVENANCE_MAX_BYTES = 4096         # a provenance record is metadata
# The install folder's own name grammar (mycore.migrate.slugify output plus
# the gallery's slugs). Deliberately NOT the neighbouring SKILL_SLUG_RE: that
# one describes extension categories and is stricter; one name, one meaning.
BACKUP_SKILL_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def backup_skills_root() -> Path:
    """Where one-click installs live: `<repo>/data/skills` (the router's
    install rung). Resolved from REPO — the console's cwd is not the repo."""
    return REPO / "data" / "skills"


def _backup_provenance_stub(path: Path) -> dict:
    """A skill's `PROVENANCE.json` as a dict, or {} when absent/unreadable/
    oversized/not an object. Metadata only — never a reason to fail a backup."""
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    if not raw or len(raw) > BACKUP_PROVENANCE_MAX_BYTES:
        return {}
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def backup_skills_payload() -> tuple[dict, int]:
    """-> ({slug: {skill, provenance?}}, skipped_count) for the export.

    Only `SKILL.md` (+ an optional small `PROVENANCE.json`) rides. An entry
    that is unreadable, not utf-8 or over a cap is SKIPPED and counted — a
    backup must never fail because one skill is unusual — and the count
    travels inside the envelope so the restore receipt can say so instead of
    pretending the bundle is complete."""
    out: dict = {}
    skipped = 0
    root = backup_skills_root()
    try:
        entries = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return out, 0
    total = 0
    for child in entries:
        slug = child.name
        if not BACKUP_SKILL_SLUG_RE.match(slug):
            skipped += 1
            continue
        body = child / "SKILL.md"
        if not body.is_file():
            continue                     # a folder without a body is not a skill
        try:
            raw = body.read_bytes()
        except OSError:
            skipped += 1
            continue
        if (not raw or len(raw) > BACKUP_SKILL_MAX_BYTES
                or total + len(raw) > BACKUP_SKILLS_TOTAL_BYTES
                or len(out) >= BACKUP_SKILLS_MAX):
            skipped += 1
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            skipped += 1
            continue
        total += len(raw)
        row: dict = {"skill": text}
        prov = _backup_provenance_stub(child / "PROVENANCE.json")
        if prov:
            row["provenance"] = prov
        out[slug] = row
    return out, skipped


def backup_apply_skills(doc: dict) -> dict:
    """Apply one skills section, slug by slug — the honest partial contract.

    Never overwrites: a slug that already exists in `data/skills` is reported
    as `present` and left byte-for-byte alone. A body whose lint rules name a
    secret shape is REFUSED by rule name (a restored skill is model-facing
    instruction, so publishing a credential through it is exactly the case
    the import path already refuses). Log lines carry counts and slugs only."""
    written: list[str] = []
    present: list[str] = []
    failed: list[dict] = []
    root = backup_skills_root()
    for slug, entry in doc.items():
        if not isinstance(slug, str) or not BACKUP_SKILL_SLUG_RE.match(slug):
            failed.append({"slug": str(slug)[:64], "reason": "invalid skill name"})
            continue
        if not isinstance(entry, dict):
            failed.append({"slug": slug, "reason": "invalid entry"})
            continue
        text = entry.get("skill")
        if not isinstance(text, str) or not text.strip():
            failed.append({"slug": slug, "reason": "empty body"})
            continue
        data = text.encode("utf-8")
        if len(data) > BACKUP_SKILL_MAX_BYTES:
            failed.append({"slug": slug,
                           "reason": f"over the {BACKUP_SKILL_MAX_BYTES} byte cap"})
            continue
        rules = evolution.lint_text(text)
        secret = sorted(r for r in rules if r in migrate_mod.SECRET_RULES)
        if secret:
            failed.append({"slug": slug,
                           "reason": "secret shape: " + ", ".join(secret)})
            continue
        dest = root / slug
        if dest.exists():
            present.append(slug)
            continue
        try:
            dest.mkdir(parents=True, exist_ok=True)
            _atomic_write(dest / "SKILL.md", data, chmod=0o644)
        except OSError as e:  # noqa: BLE001 — type name only
            failed.append({"slug": slug,
                           "reason": f"persist failed: {type(e).__name__}"})
            continue
        prov = dict(entry.get("provenance") or {}) \
            if isinstance(entry.get("provenance"), dict) else {}
        if len(json.dumps(prov).encode("utf-8")) > BACKUP_PROVENANCE_MAX_BYTES:
            prov = {}
        prov.update({"restored": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "sha256_12": hashlib.sha256(data).hexdigest()[:12],
                     "tool": "aidog backup restore"})
        try:
            _atomic_write(dest / "PROVENANCE.json",
                          json.dumps(prov, indent=2, sort_keys=True).encode("utf-8"),
                          chmod=0o644)
        except OSError:
            pass                         # the body landed; provenance is metadata
        written.append(slug)
    sys.stderr.write(f"backup restore skills written={len(written)} "
                     f"present={len(present)} failed={len(failed)}\n")
    return {"written": written, "present": present, "failed": failed}


# --------------------------------------------------- mycore runtime probes ---

def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _pid_live(pid: int | None, marker: str) -> bool:
    """Liveness via /proc with an identity check (guards against pid reuse).
    Read-only observation: nothing is ever restarted from this module.
    On platforms without /proc (macOS/Windows) fall back to ps/ctypes so the
    status panel reflects a natively-started service too."""
    if not pid or pid <= 1:
        return False
    if Path("/proc").is_dir():
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
        except OSError:
            return False
        return marker in cmd
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == 259
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return False
    try:
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and marker in out.stdout:
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _service_provisioned() -> bool:
    """Fail-closed provisioning signals: dedicated poll-token slot + owner
    allowlist. Presence only; no value is ever echoed or serialized."""
    token_ok = bool(read_env_slot("MYCORE_TG_TOKEN"))
    allow_ok = bool((os.environ.get("AIDOG_TG_ALLOWED_USERS") or "").strip())
    if not allow_ok and SHIM_PRESENT:
        allow_ok = bool(_slot_value(PROFILE / ".env", "TELEGRAM_ALLOWED_USERS"))
    return token_ok and allow_ok


def _iso_epoch(iso: str) -> float | None:
    try:
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _mycore_poll_facts(lines: list[str], running: bool,
                       now: float | None = None) -> dict:
    """Derive Telegram poll health from the service's own event log.

    Closed states: ok | failing | starting | n/a | unknown.
      - failing: the latest poll event is POLL_ERR, or the last success is
        older than MYCORE_POLL_STALE_SEC (process alive but channel dead).
      - ok: the current run logged a poll success within the stale window.
      - n/a: service is not running, or the run is channel-only.
      - starting: a fresh run has not completed its first fetch yet.
    No error text or URL is returned, only timestamps/counts/state.
    """
    now = time.time() if now is None else now
    poll = {"state": "unknown", "errors": 0, "last_ok_at": None,
            "last_ok_age_sec": None, "last_err_at": None,
            "last_event_at": None}
    run_start = None
    mode = ""
    latest_kind = None          # "ok" | "err" | None within the current run
    run_ok_ts = None
    run_activity_ts = None      # last service event after run start
    run_errors = 0
    last_ok_ts = last_ok_iso = None
    last_event_iso = None
    for line in lines:
        m = SERVICE_LINE_RE.match(line)
        if not m:
            continue
        iso, ev = m.group(1), m.group(2).upper()
        ts = _iso_epoch(iso)
        if ts is None:
            continue
        body = line[m.end():].strip()
        if ev not in ("START", "LOOP_START"):
            if run_start is not None and ts >= run_start:
                run_activity_ts = ts
        if ev == "START":
            run_start = ts
            mode = ""
            latest_kind = None
            run_ok_ts = None
            run_activity_ts = None
            run_errors = 0
            last_event_iso = iso
        elif ev == "LOOP_START":
            mm = re.search(r"\bmode=(\S+)", body)
            mode = mm.group(1).lower() if mm else ""
            if "channel-only" in body:
                mode = "channel-only"
            last_event_iso = iso
        elif ev in SERVICE_POLL_OK:
            last_ok_ts, last_ok_iso = ts, iso
            latest_kind = "ok"
            run_ok_ts = ts
            run_errors = 0
            last_event_iso = iso
        elif ev == "POLL_ERR":
            mm = re.search(r"\bn=(\d+)", body)
            run_errors = int(mm.group(1)) if mm else 1
            latest_kind = "err"
            poll["last_err_at"] = iso
            last_event_iso = iso
        elif ev == "ABORT":
            last_event_iso = iso
    if last_event_iso:
        poll["last_event_at"] = last_event_iso
    if last_ok_ts is not None:
        poll["last_ok_at"] = last_ok_iso
        poll["last_ok_age_sec"] = max(0, int(now - last_ok_ts))
    if not running:
        poll["state"] = "n/a"
        return poll
    if mode == "channel-only":
        poll["state"] = "n/a"
        return poll
    if latest_kind == "err":
        poll["state"] = "failing"
        poll["errors"] = run_errors
    elif latest_kind == "ok" and run_ok_ts is not None:
        # A single-threaded loop spends long turns off the poll call: service
        # log activity after the last successful fetch proves it is working, so
        # only silence past the stale window counts as a stalled poll loop.
        alive_ts = max(run_ok_ts, run_activity_ts or run_ok_ts)
        if now - alive_ts <= MYCORE_POLL_STALE_SEC:
            poll["state"] = "ok"
        else:
            poll["state"] = "failing"
    elif run_start is not None:
        poll["state"] = ("starting" if now - run_start <= MYCORE_POLL_STALE_SEC
                         else "failing")
    # no run marker at all: unknown (never guess healthy)
    return poll


def mycore_service_facts() -> dict:
    """Chat-service observability: state in running | pending(fail-closed) |
    stopped, pid liveness via /proc, service.log tail-line count + last event
    code, and derived Telegram poll health. No paths, no credentials in the
    returned document."""
    pid = _read_pid(MYCORE_PIDFILE)
    running = _pid_live(pid, "mycore.service")
    state = ("running" if running
             else "stopped" if _service_provisioned()
             else "pending(fail-closed)")
    facts: dict = {"state": state, "pid": pid if running else None,
                   "log_lines": 0, "last_event": None, "last_event_at": None,
                   "poll": {"state": "unknown", "errors": 0, "last_ok_at": None,
                            "last_ok_age_sec": None, "last_err_at": None,
                            "last_event_at": None}}
    if state == "pending(fail-closed)":
        missing = []
        if not read_env_slot("MYCORE_TG_TOKEN"):
            missing.append("Telegram bot token (MYCORE_TG_TOKEN)")
        if not (os.environ.get("AIDOG_TG_ALLOWED_USERS")
                or read_env_slot("AIDOG_TG_ALLOWED_USERS")):
            missing.append("owner allowlist (AIDOG_TG_ALLOWED_USERS)")
        facts["pending_reason"] = (
            "not configured: " + ", ".join(missing)
            if missing else "not started (open Setup / RESTORE)")
        facts["pending_missing"] = missing
    tail = _tail_text(MYCORE_SERVICE_LOG, 65536)   # tail window = tail-count
    lines = [ln for ln in tail.splitlines() if ln.strip()]
    facts["log_lines"] = len(lines)
    if lines:
        m = SERVICE_LINE_RE.match(lines[-1])
        if m:
            facts["last_event_at"], facts["last_event"] = m.group(1), m.group(2).upper()
    facts["poll"] = _mycore_poll_facts(lines, running)
    return facts


def mycore_service_detail(facts: dict) -> str:
    bits = [f"mycore service: {facts['state']}"]
    if facts.get("pending_reason"):
        bits.append(str(facts["pending_reason"]))
    if facts.get("pid"):
        bits.append(f"pid {facts['pid']}")
    poll = facts.get("poll") or {}
    ps = poll.get("state")
    age = poll.get("last_ok_age_sec")
    if ps == "ok":
        bits.append("poll ok" + (f", last success {age}s ago" if age is not None else ""))
    elif ps == "failing":
        errs = poll.get("errors") or 0
        bits.append(f"poll failing ({errs} consecutive errors)" if errs
                    else "poll failing (stale)")
        bits.append(f"last success {age}s ago" if age is not None
                    else "no successful poll in log")
    elif ps == "starting":
        bits.append("poll starting")
    elif ps == "n/a":
        bits.append("poll n/a")
    else:
        bits.append("poll unknown")
    if facts.get("last_event"):
        bits.append(f"last {facts['last_event']}")
    return ", ".join(bits)


def _telegram_panel(svc: dict) -> dict:
    """Telegram panel from poll health post-swap — a live process with a dead
    getUpdates loop is DOWN, not up/unknown. Legacy phase keeps its log probe."""
    if SHIM_PRESENT:
        return {"id": "telegram", "state": "up" if tg_polling(svc) else "unknown"}
    if svc.get("state") != "running":
        return {"id": "telegram", "state": "unknown",
                "detail": f"mycore service: {svc.get('state')}"}
    poll = svc.get("poll") or {}
    ps = poll.get("state")
    age = poll.get("last_ok_age_sec")
    if ps == "ok":
        state = "up"
        detail = ("mycore service: running, poll ok"
                  + (f", last success {age}s ago" if age is not None else ""))
    elif ps == "failing":
        state = "down"
        errs = poll.get("errors") or 0
        detail = ("mycore service: running, poll failing ("
                  + (f"{errs} consecutive errors)" if errs else "stale)")
                  + (f", last success {age}s ago" if age is not None
                     else ", no successful poll in log"))
    elif ps == "starting":
        state = "unknown"
        detail = "mycore service: running, poll starting (no completed fetch yet)"
    else:
        state = "unknown"
        detail = "mycore service: running, poll n/a"
    return {"id": "telegram", "state": state, "detail": detail[:240]}


def _watchdog_pidfile_alive() -> bool:
    try:
        pid = int((REPO / "data" / "mycore_watchdog.pid").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return False
    return _pid_live(pid, "mycore.watchdog")


def mycore_watchdog_facts() -> dict:
    """Watchdog observability: process liveness, state-file freshness
    (< MYCORE_WD_FRESH_SEC), per-target verdicts, last sanitized log line."""
    facts: dict = {"process": bool(proc_alive(MYCORE_WD_PROC) or _watchdog_pidfile_alive()),
                   "state": "unknown",
                   "targets": {}, "age_sec": None, "last": None, "detail": "",
                   "escalation": {"level": 0, "target": "", "reason": ""}}
    try:
        facts["age_sec"] = round(time.time() - MYCORE_WD_STATE.stat().st_mtime)
        doc = json.loads(MYCORE_WD_STATE.read_text())
        tg = doc.get("targets") if isinstance(doc, dict) else None
        if isinstance(tg, dict):
            for name, entry in tg.items():
                facts["targets"][str(name)[:32]] = (
                    str(entry.get("state") or "unknown")[:16]
                    if isinstance(entry, dict) else "unknown")
        # Car 7 (D11): the escalation verdict the tail row / status panel
        # renders — highest live level across targets (0 = clear).
        esc = {"level": 0, "target": "", "reason": ""}
        if isinstance(tg, dict):
            for name, entry in tg.items():
                if isinstance(entry, dict):
                    lvl = entry.get("esc_level")
                    if isinstance(lvl, int) and not isinstance(lvl, bool) \
                            and lvl > esc["level"]:
                        esc = {"level": lvl, "target": str(name)[:32],
                               "reason": ""}
        recs = doc.get("escalations") if isinstance(doc, dict) else None
        if isinstance(recs, list) and recs and isinstance(recs[-1], dict) \
                and esc["level"] > 0:
            esc["reason"] = str(recs[-1].get("reason") or "")[:120]
        facts["escalation"] = esc
    except (OSError, ValueError, TypeError):
        pass
    lines = [ln for ln in _tail_text(MYCORE_WD_LOG, 16384).splitlines() if ln.strip()]
    if lines:
        facts["last"] = sanitize_event_text(lines[-1])
    age, targets = facts["age_sec"], facts["targets"]
    if not facts["process"]:
        facts["state"] = "down"
    elif age is None or age > MYCORE_WD_FRESH_SEC or not targets:
        facts["state"] = "unknown"
    elif any(v == "down" for v in targets.values()):
        facts["state"] = "down"
    else:
        facts["state"] = "up"
    detail = f"mycore wd: {facts['state']}"
    if age is not None:
        detail += f", state age {age}s"
    if facts["last"]:
        detail += f" · {facts['last']}"
    facts["detail"] = detail[:160]
    return facts


def tg_polling(svc: dict | None = None) -> bool:
    """Telegram panel: gateway alive AND the log shows a live polling session.
    Window widened to 128KB (observed 2026-10-18: a 4000-char tail slid past
    the single Connected marker while the session was actually healthy).
    Fresh reconnect blips (<60s old) report not-polling so an outage in
    progress is not painted green; a give-up marker (attempt 10/10) keeps the
    panel down until a new Connected line appears."""
    if not SHIM_PRESENT:
        # Post-swap: the gateway log is gone; the mycore service is the poller.
        # Process liveness alone is not enough: the poll loop must have
        # completed a fetch inside the stale window.
        facts = svc if svc is not None else mycore_service_facts()
        return (facts.get("state") == "running"
                and (facts.get("poll") or {}).get("state") == "ok")
    if not proc_alive(KERNEL_CMD):
        return False
    try:
        with open(PROFILE / "logs/gateway_run.log", "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 131072))  # last 128KB
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    if "Connected to Telegram (polling mode)" not in tail:
        return False
    last_err: tuple[float, str] | None = None
    for m in re.finditer(
            r"(?m)^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \w+ [\w.]+: "
            r".*Telegram network error.*$", tail):
        try:
            ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            continue
        last_err = (ts, m.group(0))
    if last_err:
        ts, line = last_err
        if "attempt 10/10" in line:
            return False                      # adapter gave up — stay down
        if time.time() - ts <= 60:
            return False                      # reconnect in progress, honest
    return True


def read_config_bits() -> dict:
    """Sanitized parse of the runtime config — presence/booleans only, no secrets.
    Phase-aware: the profile config while the shim exists; the product's own
    web/settings.json mycore block after the swap (the profile indirection is
    deleted in the P5-5 car, and the view must degrade to product config —
    never to an error document)."""
    if not SHIM_PRESENT:
        return _mycore_config_bits()
    out: dict = {}
    try:
        text = (PROFILE / "config.yaml").read_text()
    except OSError:
        return {"error": "config unreadable"}
    out["model_provider"] = (re.search(r'(?m)^  provider: "?([^"\n]+)"?$', text) or [None, None])[1]
    out["model_base_url"] = (re.search(r'(?m)^  base_url: (\S+)$', text) or [None, None])[1]
    out["model_default"] = (re.search(r'(?m)^  default: "?([^"\n]+)"?$', text) or [None, None])[1]
    out["fallback_enabled"] = bool(re.search(r"(?m)^fallback_providers:", text))
    out["telemetry_off"] = bool(re.search(r"(?ms)^telemetry:\n  shared_metrics:\n    enabled: false", text))
    out["standalone_shim"] = bool(re.search(r"(?m)^  standalone: true$", text))
    # skills external dirs: scan past the exact key (commented examples skipped),
    # same convention as aidog_doctor's config.skills.external_dirs check
    dirs: list[str] = []
    in_ext = False
    for ln in text.splitlines():
        s = ln.strip()
        if not in_ext:
            if s == "external_dirs:":
                in_ext = True
            continue
        if s.startswith("- "):
            dirs.append(s[2:].strip())
        elif s and not s.startswith("#"):
            break
    out["external_skill_dirs"] = dirs[:8]
    return out


def _mycore_config_bits() -> dict:
    """Post-swap config view: the mycore block of web/settings.json (merged over
    defaults). URLs/model ids only — credentials never serialize. fallback is
    reported from OUR failover chain (mycore.upstreams — the Tier C leg; the
    local gateway's key pool still sits behind the primary endpoint),
    telemetry is off because no upstream telemetry subsystem exists once the
    transition wiring is deleted."""
    mc = load_settings().get("mycore")
    mc = mc if isinstance(mc, dict) else {}
    ups = mc.get("upstreams")
    return {"source": "settings.mycore",
            "model_provider": None,
            "model_base_url": mc.get("base_url"),
            "model_default": mc.get("model"),
            "fallback_enabled": bool(isinstance(ups, str) and ups.strip()),
            "telemetry_off": True,
            "standalone_shim": False,
            "external_skill_dirs": []}


# --------------------------------------------------------------- settings ----


# Car AD-1: the `channels.bridges` grammar, as a closed vocabulary of
# refusals. The RULE lives in mycore.bridges.normalize (the same function the
# service and the console read), so a definition the console can save is
# exactly one the service can honour — there is no second rule set to drift.
_BRIDGE_PROBLEM_TEXT = {
    "bad_bridge": "each entry must be an object with name, members and mirror",
    "bad_name": "a name is 1-24 ASCII letters, digits, '-' or '_' and starts "
                "with a letter or digit",
    "dup_name": "two shared threads cannot share a name",
    "bad_members": "members must be a list of 2-6 entries",
    "bad_member": "each member must be route:target with a known route "
                  "(telegram, discord, slack, email, webhook, dingtalk, "
                  "feishu, wechat, whatsapp, signal)",
    "dup_member": "a member cannot appear twice in one shared thread",
    "one_bridge": "a member can belong to only one shared thread",
    "bad_mirror": 'mirror must be "turn" or "off"',
    "unknown_key": "a shared thread has exactly three keys: name, members, "
                   "mirror",
    "too_many": "at most 8 shared threads",
}


def _validate_bridges(raw: object) -> tuple[list | None, list[str]]:
    """Validate + normalize `channels.bridges`; returns (clean, errors).

    A definition the grammar refuses is named by KIND (its closed word) and by
    its own name — never by a member id, and never by inventing a rule the
    module does not apply. An unknown kind prints itself, the same
    print-the-server's-own-word discipline car AA-1 set for topology.
    """
    if not isinstance(raw, list):
        # None = store nothing (a refused write leaves the stored block
        # untouched); an EMPTY list is different and legitimate — it removes
        # the last shared thread.
        return None, ["channels.bridges must be a list of shared-thread definitions"]
    verdict = bridges_mod.normalize({"bridges": raw})
    errors: list[str] = []
    for prob in verdict.get("problems") or []:
        kind = str(prob.get("kind") or "")
        text = _BRIDGE_PROBLEM_TEXT.get(kind, kind)
        name = str(prob.get("name") or "")
        errors.append("channels.bridges: " + text
                      + (f" (shared thread: {name})" if name else ""))
    return list(verdict.get("bridges") or []), errors


def deep_merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for key, val in patch.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], val)
        else:
            out[key] = val
    return out


def _is_loopback_http(url: str) -> bool:
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")


def _url_has_userinfo(url: str) -> bool:
    """True when an http(s) URL embeds userinfo (user:pass@host). Settings
    must never hold credentials (the settings-get invariant — outbound_
    validate already refuses userinfo for the proxy block): every OTHER
    persisted URL field refuses it the same way (wrap-up audit W2-01).
    Unparseable input is REFUSED too (W5a-01): a structurally broken
    authority (e.g. an unclosed IPv6 bracket) makes urlsplit raise, and the
    shape checks ahead of this helper do not guarantee parseability —
    returning False there would wave a credential-bearing string through."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return True
    return parts.username is not None or parts.password is not None


def _validate_model_pricing(val) -> str:
    """usage.model_pricing shape check (v0.5.55). Returns "" when clean,
    else the refusal reason (safe: field names and limits only).

    Grammar: {model_id | "default": {"in": number >= 0, "out": number >= 0}}
    with at most 64 entries; keys <= 100 chars; CNY per 1M tokens (the same
    unit mycore.meter.estimate_cost consumes). Empty dict = table off."""
    if not isinstance(val, dict):
        return "must be an object {model_or_default: {in, out}}"
    if len(val) > 64:
        return "at most 64 entries"
    for name, row in val.items():
        if not isinstance(name, str) or not name or len(name) > 100:
            return "keys must be non-empty strings of at most 100 chars"
        if not isinstance(row, dict):
            return f"{name}: must be an object with in/out"
        unknown = [k for k in row if k not in ("in", "out")]
        if unknown:
            return f"{name}: unknown field"
        for side in ("in", "out"):
            if side not in row:
                return f"{name}: missing {side}"
            p = row[side]
            if isinstance(p, bool) or not isinstance(p, (int, float)) \
                    or not 0 <= p <= 1_000_000:
                return f"{name}: {side} must be a number in 0..1000000"
    return ""


def validate_settings_patch(patch) -> tuple[dict, list[str]]:
    """Allow-list validation. Returns (clean patch, errors); all-or-nothing."""
    if not isinstance(patch, dict):
        return {}, ["body must be a JSON object"]
    errors: list[str] = []
    clean: dict = {}
    for key in patch:
        if key not in ALLOWED_TOP:
            errors.append(f"unknown key: {key}")
    if "language" in patch:
        if patch["language"] in LANGS:
            clean["language"] = patch["language"]
        else:
            errors.append("language must be one of: " + "|".join(LANGS))
    if "refresh_sec" in patch:
        val = patch["refresh_sec"]
        if isinstance(val, bool) or not isinstance(val, int) or not 5 <= val <= 300:
            errors.append("refresh_sec must be an integer in 5..300")
        else:
            clean["refresh_sec"] = val
    if "sound" in patch:
        if isinstance(patch["sound"], bool):
            clean["sound"] = patch["sound"]
        else:
            errors.append("sound must be a boolean")
    if "voice_volume" in patch:
        val = patch["voice_volume"]
        if isinstance(val, bool) or not isinstance(val, int) or not 0 <= val <= 100:
            errors.append("voice_volume must be an integer in 0..100")
        else:
            clean["voice_volume"] = val
    if "alert_preview" in patch:
        if patch["alert_preview"] in ALERT_PREVIEWS:
            clean["alert_preview"] = patch["alert_preview"]
        else:
            errors.append("alert_preview must be one of: " + "|".join(ALERT_PREVIEWS))
    if "currency" in patch:
        if patch["currency"] in CURRENCIES:
            clean["currency"] = patch["currency"]
        else:
            errors.append("currency must be one of: " + "|".join(CURRENCIES))
    if "fx_rate" in patch:
        val = patch["fx_rate"]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not 0 <= val <= 100000:
            errors.append("fx_rate must be a number in 0..100000 (0 = auto, else CNY per display unit)")
        else:
            clean["fx_rate"] = float(val)
    if "region" in patch:
        # Car I (owner #16): the feature-visibility region — a one-key enum
        # partition. Refusals name the field and the allowed set only (the
        # word-only contract every other leg follows).
        reg = patch["region"]
        if not isinstance(reg, dict):
            errors.append("region must be an object")
        elif set(reg) - {"code"}:
            errors.append("unknown region key: "
                          + ", ".join(sorted(set(reg) - {"code"})))
        elif not isinstance(reg.get("code"), str) or \
                reg.get("code") not in REGION_CODES:
            errors.append("region.code must be one of: "
                          + "|".join(REGION_CODES))
        else:
            clean["region"] = {"code": reg["code"]}
    if "desktop" in patch:
        # Car HUB-2: the desktop layout key. One word from a closed set — a
        # typo is refused instead of quietly leaving the window with no shell.
        dt = patch["desktop"]
        if not isinstance(dt, dict):
            errors.append("desktop must be an object")
        else:
            dt_unknown = set(dt) - {"mode", "input", "auto_listen"}
            if dt_unknown:
                errors.append("unknown desktop key: "
                              + ", ".join(sorted(dt_unknown)))
            clean_dt: dict = {}
            if "mode" in dt:
                if dt["mode"] in DESKTOP_MODES:
                    clean_dt["mode"] = dt["mode"]
                else:
                    errors.append("desktop.mode must be one of: "
                                  + "|".join(DESKTOP_MODES))
            if "input" in dt:
                if dt["input"] in DESKTOP_INPUTS:
                    clean_dt["input"] = dt["input"]
                else:
                    errors.append("desktop.input must be one of: "
                                  + "|".join(DESKTOP_INPUTS))
            if "auto_listen" in dt:
                if isinstance(dt["auto_listen"], bool):
                    clean_dt["auto_listen"] = dt["auto_listen"]
                else:
                    errors.append("desktop.auto_listen must be true/false")
            if clean_dt:
                clean["desktop"] = clean_dt
    if "away" in patch:
        # Car V-4: one boolean kill switch. The grammar is the module's own
        # (`mycore.away.settings_block`), so the console, the tool and the
        # service cannot disagree about what a legal block is.
        aw_clean, aw_err = away_mod.settings_block(patch["away"])
        if aw_err:
            errors.append(aw_err)
        else:
            clean["away"] = aw_clean
    if "ladder" in patch:
        # Car V-1: same contract — the grammar lives in `mycore.ladder` so the
        # console write and the tool's own read cannot drift apart.
        ld_clean, ld_err = ladder_mod.settings_block(patch["ladder"])
        if ld_err:
            errors.append(ld_err)
        else:
            clean["ladder"] = ld_clean
    if "broker" in patch:
        # Car V-2: the grammar lives in `mycore.broker` — the console write and
        # the CLI read must not be able to disagree about what is legal.
        bk_clean, bk_err = broker_mod.settings_block(patch["broker"])
        if bk_err:
            errors.append(bk_err)
        else:
            clean["broker"] = bk_clean
    if "eyes" in patch:
        # Car V-7a: one boolean, and the grammar is `mycore.eyes`'s own — the
        # console write and the tool's read cannot disagree about what is legal.
        ey_clean, ey_err = eyes_mod.settings_block(patch["eyes"])
        if ey_err:
            errors.append(ey_err)
        else:
            clean["eyes"] = ey_clean
    if "route" in patch:
        # Car V-3: same contract — the grammar lives in `mycore.route`, so the
        # console write, the tool's read and the turn's own decision cannot
        # drift apart about what a legal block is.
        rt_clean, rt_err = route_mod.settings_block(patch["route"])
        if rt_err:
            errors.append(rt_err)
        else:
            clean["route"] = rt_clean
    if "home" in patch:
        # Car HOME-1: the house's address and the switch, and nothing else.
        # The grammar lives in `mycore.home`, so the console write and the read
        # face cannot disagree about what a legal address is; the token is not
        # a field here at all (HA_TOKEN is a credential slot).
        hm_clean, hm_err = home_mod.settings_block(patch["home"])
        if hm_err:
            errors.append(hm_err)
        else:
            clean["home"] = hm_clean
    if "machines" in patch:
        m_clean, m_err = machines_mod.settings_block(patch["machines"])
        if m_err:
            errors.append(f"machines: {m_err}")
        else:
            clean["machines"] = m_clean
    if "scheduler" in patch:
        sc_clean, sc_err = eventbatch.settings_block(patch["scheduler"])
        if sc_err:
            errors.append(sc_err)
        else:
            clean["scheduler"] = sc_clean
    if "routinereview" in patch:
        rv_clean, rv_err = routinereview.settings_block(patch["routinereview"])
        if rv_err:
            errors.append(rv_err)
        else:
            clean["routinereview"] = rv_clean
    if "suggestions" in patch:
        sg_clean, sg_err = suggest_mod.settings_block(patch["suggestions"])
        if sg_err:
            errors.append(sg_err)
        else:
            clean["suggestions"] = sg_clean
    if "computer_use" in patch:
        cu_clean, cu_err = computer_use.settings_block(patch["computer_use"])
        if cu_err:
            errors.append(cu_err)
        else:
            clean["computer_use"] = cu_clean
    if "delegation" in patch:
        dg = patch["delegation"]
        if not isinstance(dg, dict):
            errors.append("delegation must be an object")
        else:
            unknown = [k for k in dg if k not in subagent_durable.DEFAULTS]
            if unknown:
                errors.append("unknown delegation key: " + str(unknown[0])[:40])
            else:
                dblock = {}
                bad = ""
                if "auto_resume" in dg and not isinstance(dg["auto_resume"], bool):
                    bad = "delegation.auto_resume must be true|false"
                elif "auto_resume" in dg:
                    dblock["auto_resume"] = dg["auto_resume"]
                for field, (lo, hi) in (("auto_resume_max", (1, 5)),
                                        ("spend_ceiling_tokens", (0, 5_000_000)),
                                        ("max_queue", (0, 32))):
                    if field in dg and not bad:
                        v = dg[field]
                        if isinstance(v, bool) or not isinstance(v, int) \
                                or not lo <= v <= hi:
                            bad = f"delegation.{field} must be an integer in {lo}..{hi}"
                        else:
                            dblock[field] = v
                if bad:
                    errors.append(bad)
                else:
                    clean["delegation"] = dblock
    if "aipay" in patch:
        # AI wallet: strict grammar (unknown keys refused by name). The AIPAY
        # runtime and TokensHubs checks resolve independently at call time.
        ap_clean, ap_err = aipay_mod.settings_block(patch["aipay"])
        if ap_err:
            errors.append(ap_err)
        else:
            clean["aipay"] = ap_clean
    if "update" in patch:
        # Car ANNOUNCE-1: the banner's memory — ONE field, a version string.
        # Grammar: object shape, unknown keys refused, and the value must look
        # like a version (or be empty, meaning "nothing dismissed"); a hand
        # edit or a typo cannot leave the banner permanently silenced.
        up = patch["update"]
        if not isinstance(up, dict):
            errors.append("update must be an object")
        else:
            up_unknown = set(up) - {"dismissed", "auto", "interval_hours"}
            if up_unknown:
                errors.append("unknown update key: "
                              + ", ".join(sorted(up_unknown)))
            else:
                clean_up: dict = {}
                if "dismissed" in up:
                    val = up["dismissed"]
                    if not isinstance(val, str) or not DISMISSED_RE.match(val):
                        errors.append("update.dismissed must be a version string "
                                      "(e.g. 0.5.181) or empty")
                    else:
                        clean_up["dismissed"] = val
                if "auto" in up:
                    val = up["auto"]
                    if not isinstance(val, bool):
                        errors.append("update.auto must be true or false")
                    else:
                        clean_up["auto"] = val
                if "interval_hours" in up:
                    val = up["interval_hours"]
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not 1 <= val <= 24:
                        errors.append(
                            "update.interval_hours must be an integer in 1..24")
                    else:
                        clean_up["interval_hours"] = val
                if clean_up:
                    clean["update"] = clean_up
    if "botmenu" in patch:
        # Discoverability car: the Telegram command-menu partition — an
        # object with the two known keys only; refusals name the field and
        # the allowed set (the word-only contract every other leg follows).
        bm = patch["botmenu"]
        if not isinstance(bm, dict):
            errors.append("botmenu must be an object")
        else:
            bm_unknown = set(bm) - {"enabled", "commands"}
            if bm_unknown:
                errors.append("unknown botmenu key: "
                              + ", ".join(sorted(bm_unknown)))
            clean_bm: dict = {}
            if "enabled" in bm:
                if isinstance(bm["enabled"], bool):
                    clean_bm["enabled"] = bm["enabled"]
                else:
                    errors.append("botmenu.enabled must be a boolean")
            if "commands" in bm:
                cmds = bm["commands"]
                if not isinstance(cmds, list):
                    errors.append("botmenu.commands must be a list")
                elif len(cmds) > len(BOT_COMMANDS):
                    errors.append(
                        f"botmenu.commands: at most {len(BOT_COMMANDS)} entries")
                else:
                    bad = [c for c in cmds
                           if not isinstance(c, str) or c not in BOT_COMMANDS]
                    if bad:
                        errors.append("botmenu.commands: unknown command: "
                                      + ", ".join(str(c)[:32] for c in bad[:4]))
                    elif len(set(cmds)) != len(cmds):
                        errors.append("botmenu.commands: duplicate command")
                    else:
                        # empty list is legal: publish every command
                        clean_bm["commands"] = list(cmds)
            if clean_bm:
                clean["botmenu"] = clean_bm
    if "pipeline" in patch:
        # Pipeline car: {enabled, auto_source, interval_min, daily_cap,
        # from_name, physical_address, opt_out_note}. Partial patches are
        # legal (it is a controls card, not an all-or-nothing cap pair); every
        # field is bounded and a text field is one line — a newline would be a
        # header/body injection vector in an outbound message.
        pl_block = patch["pipeline"]
        if not isinstance(pl_block, dict):
            errors.append("pipeline must be an object")
        else:
            before_pl = len(errors)
            clean_pl: dict = {}
            for key in pl_block:
                if key not in PIPELINE_KEYS:
                    errors.append(f"unknown pipeline key: {key}")
                    continue
                val = pl_block[key]
                if key in ("enabled", "auto_source"):
                    if isinstance(val, bool):
                        clean_pl[key] = val
                    else:
                        errors.append(f"pipeline.{key} must be a boolean")
                    continue
                if key == "interval_min":
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not pipeline.ENABLED_MIN <= val <= pipeline.ENABLED_MAX:
                        errors.append("pipeline.interval_min must be an integer in "
                                      f"{pipeline.ENABLED_MIN}..{pipeline.ENABLED_MAX}")
                        continue
                    clean_pl[key] = val
                    continue
                if key == "daily_cap":
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not pipeline.CAP_MIN <= val <= pipeline.CAP_MAX:
                        errors.append("pipeline.daily_cap must be an integer in "
                                      f"{pipeline.CAP_MIN}..{pipeline.CAP_MAX}")
                        continue
                    clean_pl[key] = val
                    continue
                if key == "drafting":
                    # the drafting brain's mode: exactly two modes, and
                    # anything else is refused rather than silently treated
                    # as the template.
                    if val in ("template", "model"):
                        clean_pl[key] = val
                    else:
                        errors.append("pipeline.drafting must be 'template' "
                                      "or 'model'")
                    continue
                if key == "model_drafts_per_day":
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not 0 <= val <= pipeline.CAP_MAX:
                        errors.append("pipeline.model_drafts_per_day must be "
                                      f"an integer in 0..{pipeline.CAP_MAX}")
                        continue
                    clean_pl[key] = val
                    continue
                cap = {"from_name": pipeline.FROM_NAME_MAX,
                       "physical_address": pipeline.ADDRESS_MAX,
                       "opt_out_note": pipeline.OPT_OUT_MAX}[key]
                if not isinstance(val, str) or len(val) > cap \
                        or "\x00" in val or "\n" in val or "\r" in val:
                    errors.append(f"pipeline.{key} must be one line of at most "
                                  f"{cap} chars")
                    continue
                clean_pl[key] = val
            if clean_pl and len(errors) == before_pl:
                clean["pipeline"] = clean_pl
    if "mycore" in patch:
        mc = patch["mycore"]
        if not isinstance(mc, dict):
            errors.append("mycore must be an object")
        else:
            clean_mc: dict = {}
            for key in mc:
                if key not in MYCORE_KEYS:
                    errors.append(f"unknown mycore key: {key}")
                    continue
                val = mc[key]
                if key == "context_dirs":
                    # os.pathsep-separated project-context dirs; empty = off
                    # (car 1-D1). Single line only — a dir list is one string.
                    if not isinstance(val, str) or len(val) > 256 or "\x00" in val \
                            or "\n" in val or "\r" in val:
                        errors.append("mycore.context_dirs must be one line of at most "
                                      "256 chars (dirs separated by the os pathsep; "
                                      "empty = off)")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "upstreams":
                    # failover chain (car 1-D4): url[|key_env[|model]] entries
                    # separated by commas; empty = off. Grammar lives in
                    # mycore.modeltier — the validator reports its exact reason.
                    if not isinstance(val, str) or len(val) > modeltier.MAX_SPEC_CHARS \
                            or "\x00" in val or "\n" in val or "\r" in val:
                        errors.append("mycore.upstreams must be one line of at most "
                                      f"{modeltier.MAX_SPEC_CHARS} chars "
                                      "(empty = off)")
                        continue
                    if val.strip():
                        try:
                            modeltier.parse_upstreams(val)
                        except ValueError as e:
                            errors.append(f"mycore.upstreams: {e}")
                            continue
                    clean_mc[key] = val
                    continue
                if key == "mcp":
                    # MCP servers (car 2-D5): JSON array, empty = off. The
                    # grammar lives in mycore.mcp — the validator reports its
                    # exact reason; secrets are env SLOT names, never values.
                    if not isinstance(val, str) or len(val) > mcp.MAX_CONFIG_CHARS \
                            or "\x00" in val or "\n" in val or "\r" in val:
                        errors.append("mycore.mcp must be one line of at most "
                                      f"{mcp.MAX_CONFIG_CHARS} chars (empty = off)")
                        continue
                    if val.strip():
                        try:
                            mcp.parse_config(val)
                        except ValueError as e:
                            errors.append(f"mycore.mcp: {e}")
                            continue
                    clean_mc[key] = val
                    continue
                if key == "mcp_official":
                    # Official (first-party) MCP mounts, phase-2 opt-in:
                    # comma-separated ids from the CLOSED mycore.OFFICIAL_
                    # PRESETS registry; empty = off (default). The grammar
                    # lives in mycore.mcp — the validator reports its exact
                    # reason, and an unregistered name (the community-MCP
                    # ban) is refused here before any runtime I/O.
                    if not isinstance(val, str) or len(val) > mcp.MAX_OFFICIAL_CHARS \
                            or "\x00" in val or "\n" in val or "\r" in val:
                        errors.append("mycore.mcp_official must be one line of "
                                      f"at most {mcp.MAX_OFFICIAL_CHARS} chars "
                                      "(empty = off)")
                        continue
                    if val.strip():
                        try:
                            mcp.parse_official_mounts(val)
                        except ValueError as e:
                            errors.append(f"mycore.mcp_official: {e}")
                            continue
                    clean_mc[key] = val
                    continue
                if key == "shell":
                    # terminal backend (car 4b-B): one line, grammar lives in
                    # mycore.terminal — the validator reports its exact reason.
                    if not isinstance(val, str) or len(val) > terminal.MAX_SPEC_CHARS \
                            or "\x00" in val or "\n" in val or "\r" in val:
                        errors.append("mycore.shell must be one line of at most "
                                      f"{terminal.MAX_SPEC_CHARS} chars (empty = local)")
                        continue
                    try:
                        terminal.parse(val)
                    except ValueError as e:
                        errors.append(f"mycore.shell: {e}")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "tools_off":
                    # Per-tool kill switch (v0.5.32, docs/features/
                    # tool_toggles.md): a bounded list of KNOWN tool names.
                    # Fail-closed: wrong shape, bad grammar, duplicates and
                    # unknown names are all refused; only the offending tool
                    # name is ever echoed back (never a value, never a secret).
                    if not isinstance(val, list) or not 1 <= len(val) <= TOOLS_OFF_MAX:
                        errors.append(f"mycore.tools_off must be a list of 1..{TOOLS_OFF_MAX} tool names")
                        continue
                    try:
                        from mycore.tools import KNOWN_TOOL_NAMES
                    except Exception:  # noqa: BLE001 — fail closed, name only
                        errors.append("mycore.tools_off unavailable")
                        continue
                    seen: set = set()
                    bad: str | None = None
                    for item in val:
                        if not isinstance(item, str) or not TOOLS_OFF_NAME_RE.match(item):
                            bad = item if isinstance(item, str) else ""
                            errors.append("mycore.tools_off entries must match "
                                          f"[a-z][a-z0-9_]{{0,39}} (got {bad[:40]!r})")
                            break
                        if item in seen:
                            bad = item
                            errors.append(f"mycore.tools_off duplicate entry: {item}")
                            break
                        if item not in KNOWN_TOOL_NAMES:
                            bad = item
                            errors.append(f"mycore.tools_off unknown tool: {item}")
                            break
                        seen.add(item)
                    if bad is None:
                        clean_mc[key] = val
                    continue
                if key == "models":
                    # per-task /model whitelist (activation car §1.6): a bounded
                    # list of model IDS; [] = whitelist off (honest). bools are
                    # not lists; entries are single-line, never secrets.
                    if isinstance(val, bool) or not isinstance(val, list):
                        errors.append("mycore.models must be a list of model ids")
                        continue
                    if len(val) > MODELS_MAX:
                        errors.append(
                            f"mycore.models holds at most {MODELS_MAX} entries")
                        continue
                    bad_model: str | None = None
                    for item in val:
                        if not isinstance(item, str):
                            bad_model = "non-string entry"
                            break
                        if not item or item != item.strip() \
                                or len(item) > MODEL_ID_MAX \
                                or any(ord(c) < 32 or ord(c) == 127 for c in item):
                            bad_model = item[:40] or "empty"
                            break
                    if bad_model is not None:
                        errors.append(
                            "mycore.models entries must be non-empty single-line "
                            f"strings of at most {MODEL_ID_MAX} chars "
                            f"(first bad: {bad_model!r})")
                        continue
                    clean_mc[key] = list(val)
                    continue
                if key == "budget":
                    # compaction budget in chars (activation car §1.6): int only
                    # (bool refused), bounded; absent = cli default.
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not BUDGET_MIN <= val <= BUDGET_MAX:
                        errors.append(
                            f"mycore.budget must be an integer in "
                            f"{BUDGET_MIN}..{BUDGET_MAX}")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "session_prune_days":
                    # X12: opt-in session auto-prune age in days; 0/absent =
                    # off (same opt-in stance as upstream). int only, bounded.
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not 0 <= val <= PRUNE_DAYS_MAX:
                        errors.append(
                            f"mycore.session_prune_days must be an integer in "
                            f"0..{PRUNE_DAYS_MAX} (0 = off)")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "reasoning_effort":
                    # X15: opt-in per-model request param passthrough. Closed
                    # enum, "" = off = the pre-X15 wire byte-for-byte; raw
                    # hand-edited junk is ignored by cli.resolve_model_config.
                    if not isinstance(val, str) or val not in REASONING_EFFORTS:
                        errors.append(
                            "mycore.reasoning_effort must be one of: "
                            + "|".join(e or "(empty)"
                                      for e in REASONING_EFFORTS))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "timeout":
                    # backlog (owner 2026-11-02): per-request model timeout in
                    # seconds — the slow-upstream wait knob (chat/TG used to
                    # block for the full DEFAULT_TIMEOUT). Closed range; the
                    # absent key keeps DEFAULT_TIMEOUT byte-identically.
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not 5 <= val <= 600:
                        errors.append(
                            "mycore.timeout must be an integer of 5..600 seconds")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "allowed_roots":
                    # file transfer car (0.5.90): EXTRA allowed roots for the
                    # file/write tools beyond the built-in repo + temp pair.
                    # Bounded list of non-empty single-line path strings,
                    # normalized (~ expanded, made absolute); the absent key
                    # keeps DEFAULT_ALLOWED_ROOTS byte-identical.
                    if not isinstance(val, list) or not 1 <= len(val) <= ROOTS_MAX:
                        errors.append(
                            "mycore.allowed_roots must be a list of "
                            f"1..{ROOTS_MAX} path strings")
                        continue
                    clean_roots: list[str] = []
                    bad_root: str | None = None
                    for item in val:
                        if not isinstance(item, str) or not item.strip() \
                                or "\x00" in item or "\n" in item or "\r" in item:
                            bad_root = item if isinstance(item, str) else ""
                            break
                        try:
                            norm = os.path.abspath(os.path.expanduser(item.strip()))
                        except (OSError, ValueError):
                            bad_root = item[:40]
                            break
                        clean_roots.append(norm)
                    if bad_root is not None:
                        errors.append(
                            "mycore.allowed_roots entries must be non-empty "
                            "single-line path strings "
                            f"(first bad: {bad_root[:40]!r})")
                        continue
                    clean_mc[key] = clean_roots
                    continue
                if key == "max_tokens":
                    # console fix car (owner 2026-11-05): per-request OUTPUT
                    # cap — the hardcoded 4096 clipped long replies
                    # mid-sentence (model_usage out:4096). Closed range; the
                    # absent key keeps ModelConfig.max_tokens (4096)
                    # byte-identical.
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not 128 <= val <= 65536:
                        errors.append(
                            "mycore.max_tokens must be an integer of 128..65536")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "run_deadline":
                    # long-task rules (owner2026-11-07, L3): turn wall-
                    # clock ceiling —0 = off; the absent key keeps the cli
                    # default (1800s). Closed range, bool refused like its
                    # siblings.
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not 0 <= val <= 86400:
                        errors.append(
                            "mycore.run_deadline must be an integer of "
                            "0..86400 seconds (0 = off)")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "sniff":
                    # SNIFF car: the sense board's settings partition.
                    # Grammar lives in mycore.sniff.parse_config (first error,
                    # chat-safe; slot NAMES only — the slot regex refuses a
                    # credential value and the message never echoes one).
                    if not isinstance(val, dict):
                        errors.append("mycore.sniff must be an object")
                        continue
                    try:
                        sniff.parse_config(val)
                    except sniff.SniffError as e:
                        errors.append(f"mycore.sniff: {e}")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "search":
                    # Need-A P1: the outer-web search partition. Grammar
                    # lives in mycore.prosearch.parse_config (first error,
                    # shape-only: the partition has NO credential field at
                    # all, so a value-shaped field is an unknown field).
                    if not isinstance(val, dict):
                        errors.append("mycore.search must be an object")
                        continue
                    try:
                        prosearch.parse_config(val)
                    except prosearch.SearchError as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "conversation":
                    # Car A-4/V-A: the reply matrix plus the voice cast. One
                    # grammar (mycore.conversation.parse_config) owns both,
                    # so the console writes one document and one writer.
                    if not isinstance(val, dict):
                        errors.append("mycore.conversation must be an object")
                        continue
                    try:
                        conversation.parse_config(val)
                    except (conversation.ConversationError,
                            voicecast.VoicecastError) as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "menu":
                    # Car N-B: the usage counter and the two adaptive
                    # switches. Grammar lives in mycore.menuusage.parse_config
                    # (first error, shape-only, closed ranges). The runtime
                    # leg reads the SAME block through safe_config, so a
                    # hand-edited file still yields a bounded counter.
                    if not isinstance(val, dict):
                        errors.append("mycore.menu must be an object")
                        continue
                    try:
                        menuusage.parse_config(val)
                    except menuusage.MenuUsageError as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "tokenecon":
                    # Car A-5: the token-economy switches. Grammar lives in
                    # mycore.tokenecon.parse_config (first error, shape-only:
                    # booleans plus two closed ranges — no credential, no
                    # content, no list). The runtime legs read the SAME block
                    # through safe_config, so a hand-edited file collapses to
                    # the documented defaults instead of crashing a turn.
                    if not isinstance(val, dict):
                        errors.append("mycore.tokenecon must be an object")
                        continue
                    try:
                        tokenecon.parse_config(val)
                    except tokenecon.TokenEconError as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "federation":
                    # Car F (F1): cross-instance federation. Grammar lives in
                    # mycore.federation.parse_config (first error, shape only:
                    # no key, no address value, no free text echoed). The gate
                    # reads the SAME block fail-soft, so a hand-edited file
                    # collapses to the shipped OFF state.
                    if not isinstance(val, dict):
                        errors.append("mycore.federation must be an object")
                        continue
                    try:
                        federation.parse_config(val)
                    except federation.FedError as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "leash":
                    # Car B-3: the per-chat spend cap. Grammar lives in
                    # mycore.leash.parse_config (first error, shape-only: one
                    # boolean, two closed ranges and the closed exempt key
                    # set — no credential, no chat id, no free text). The
                    # runtime gate reads the SAME block fail-soft, so a
                    # hand-edited file collapses to the shipped OFF state.
                    if not isinstance(val, dict):
                        errors.append("mycore.leash must be an object")
                        continue
                    try:
                        leash.parse_config(val)
                    except leash.LeashConfigError as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "proactive":
                    # Car A-3: the observation budget. Grammar lives in
                    # mycore.proactive.parse_config (first error, shape-only:
                    # no credential, no content). The runtime leg reads the
                    # SAME block through safe_config, so a hand-edited file
                    # still yields a bounded product.
                    if not isinstance(val, dict):
                        errors.append("mycore.proactive must be an object")
                        continue
                    try:
                        proactive.parse_config(val)
                    except proactive.ProactiveError as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "profiling":
                    # Need-A: the owner-profiling partition. Grammar lives in
                    # mycore.profiling.parse_config (first error, shape-only:
                    # the block holds no credential at all).
                    if not isinstance(val, dict):
                        errors.append("mycore.profiling must be an object")
                        continue
                    try:
                        profiling.parse_config(val)
                    except profiling.ProfilingError as e:
                        errors.append(str(e))
                        continue
                    clean_mc[key] = val
                    continue
                if key == "decision":
                    # Car 4 (D6): the decision endpoint row. Grammar lives
                    # here (all-or-nothing like every other mycore key) —
                    # `enabled` must be a boolean, url/model/router_model
                    # are single-line bounded strings with the same shape
                    # rules the router client enforces. NO key field exists,
                    # by design: the credential is the DECISION_API_KEY slot.
                    if not isinstance(val, dict):
                        errors.append("mycore.decision must be an object")
                        continue
                    unknown = [k for k in val if k not in DECISION_KEYS]
                    if unknown:
                        errors.append("unknown mycore.decision key: "
                                      f"{str(unknown[0])[:40]}")
                        continue
                    block: dict = {}
                    bad = ""
                    if "enabled" in val:
                        if not isinstance(val["enabled"], bool):
                            bad = "enabled must be a boolean"
                        else:
                            block["enabled"] = val["enabled"]
                    for field in ("url", "model", "router_model"):
                        if bad or field not in val:
                            continue
                        value = val[field]
                        if value is None:
                            value = ""
                        if (not isinstance(value, str) or len(value) > 200
                                or "\n" in value or "\r" in value):
                            bad = (f"{field} must be a single line of at most "
                                   "200 chars")
                        elif field == "url" and value and not re.match(
                                r"^https?://[^/\s?#]+", value):
                            bad = "url must be an http(s) base URL"
                        elif field == "url" and value and _url_has_userinfo(value):
                            bad = ("url must not embed credentials "
                                   "(use a secrets slot)")
                        elif field != "url" and value and not MYCORE_MODEL_RE.fullmatch(value):
                            bad = f"{field} must be a model id"
                        else:
                            block[field] = value
                    if bad:
                        errors.append(f"mycore.decision: {bad}")
                        continue
                    clean_mc[key] = block
                    continue
                if key == "fleet":
                    # Need-B P1a: the auto-split mode of the decision key.
                    # off = the band is not computed; advise (default) = the
                    # band is computed and reported but never refuses;
                    # enforce = a fan-out wider than the band justifies is
                    # refused with the reason. One key, three honest modes.
                    if not isinstance(val, dict):
                        errors.append("mycore.fleet must be an object")
                        continue
                    unknown = [k for k in val
                               if k not in ("auto_split", "require_signoff")]
                    if unknown:
                        errors.append("unknown mycore.fleet key: "
                                      f"{str(unknown[0])[:40]}")
                        continue
                    block = {}
                    mode = val.get("auto_split")
                    if mode is not None:
                        if not isinstance(mode, str) or mode.strip().lower() \
                                not in ("off", "advise", "enforce"):
                            errors.append("mycore.fleet.auto_split must be "
                                          "one of: off | advise | enforce")
                            continue
                        block["auto_split"] = mode.strip().lower()
                    signoff = val.get("require_signoff")
                    if signoff is not None:
                        if not isinstance(signoff, str) \
                                or signoff.strip().lower() not in (
                                    "off", "roles", "writes"):
                            errors.append("mycore.fleet.require_signoff must "
                                          "be one of: off | roles | writes")
                            continue
                        block["require_signoff"] = signoff.strip().lower()
                    clean_mc[key] = block
                    continue
                if key == "subagent":
                    # Car C (agent foundation): sub-agent bounds. Both keys
                    # optional inside the block (a partial patch deep-merges);
                    # each value is an int inside the shipped safety range —
                    # the range IS the product's promise (never unbounded
                    # parallelism, never an unbounded sub-turn).
                    if not isinstance(val, dict):
                        errors.append("mycore.subagent must be an object")
                        continue
                    unknown = [k for k in val
                               if k not in ("max_parallel", "max_iters")]
                    if unknown:
                        errors.append("unknown mycore.subagent key: "
                                      f"{str(unknown[0])[:40]}")
                        continue
                    block = {}
                    bad = ""
                    bounds = {"max_parallel": (1, 5), "max_iters": (1, 25)}
                    for field, (lo, hi) in bounds.items():
                        if field not in val or bad:
                            continue
                        v = val[field]
                        if isinstance(v, bool) or not isinstance(v, int) \
                                or not lo <= v <= hi:
                            bad = f"{field} must be an integer in {lo}..{hi}"
                            break
                        block[field] = v
                    if bad:
                        errors.append(f"mycore.subagent: {bad}")
                        continue
                    clean_mc[key] = block
                    continue
                if key == "cache_life":
                    if not isinstance(val, dict):
                        errors.append("mycore.cache_life must be an object")
                        continue
                    unknown = [k for k in val if k not in cachelife.DEFAULTS]
                    if unknown:
                        errors.append("unknown mycore.cache_life key: "
                                      f"{str(unknown[0])[:40]}")
                        continue
                    block = {}
                    bad = ""
                    if "enabled" in val:
                        if not isinstance(val["enabled"], bool):
                            bad = "enabled must be a boolean"
                        else:
                            block["enabled"] = val["enabled"]
                    if "ttl_sec" in val and not bad:
                        v = val["ttl_sec"]
                        if isinstance(v, bool) or not isinstance(v, int) \
                                or not 30 <= v <= 3600:
                            bad = "ttl_sec must be an integer in 30..3600"
                        else:
                            block["ttl_sec"] = v
                    if "early_ratio" in val and not bad:
                        v = val["early_ratio"]
                        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                                or not 0.2 <= v <= 0.95:
                            bad = "early_ratio must be a number in 0.2..0.95"
                        else:
                            block["early_ratio"] = float(v)
                    if bad:
                        errors.append(f"mycore.cache_life: {bad}")
                        continue
                    clean_mc[key] = block
                    continue
                if key == "compaction":
                    if not isinstance(val, dict):
                        errors.append("mycore.compaction must be an object")
                        continue
                    unknown = [k for k in val if k not in taskstate.DEFAULTS]
                    if unknown:
                        errors.append("unknown mycore.compaction key: "
                                      f"{str(unknown[0])[:40]}")
                        continue
                    block = {}
                    bad = ""
                    for field in ("enabled", "preflight"):
                        if field in val:
                            if not isinstance(val[field], bool):
                                bad = f"{field} must be a boolean"
                                break
                            block[field] = val[field]
                    if not bad:
                        for field, (lo, hi) in (("state_max_chars", (200, 6000)),
                                                ("artifacts_max", (1, 100))):
                            if field not in val:
                                continue
                            v = val[field]
                            if isinstance(v, bool) or not isinstance(v, int) \
                                    or not lo <= v <= hi:
                                bad = f"{field} must be an integer in {lo}..{hi}"
                                break
                            block[field] = v
                    if not bad and "prepare_ratio" in val:
                        v = val["prepare_ratio"]
                        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                                or not 0.3 <= v <= 0.98:
                            bad = "prepare_ratio must be a number in 0.3..0.98"
                        else:
                            block["prepare_ratio"] = float(v)
                    if bad:
                        errors.append(f"mycore.compaction: {bad}")
                        continue
                    clean_mc[key] = block
                    continue
                if key == "update":
                    # G2 scheduled auto-apply: one boolean, default OFF
                    # (fail-closed — the daily leg reads only an explicit
                    # true as enabled; absence keeps today's behavior).
                    if not isinstance(val, dict):
                        errors.append("mycore.update must be an object")
                        continue
                    unknown = [k for k in val if k not in ("auto_apply",)]
                    if unknown:
                        errors.append("unknown mycore.update key: "
                                      f"{str(unknown[0])[:40]}")
                        continue
                    block = {}
                    if "auto_apply" in val:
                        if not isinstance(val["auto_apply"], bool):
                            errors.append(
                                "mycore.update.auto_apply must be a boolean")
                            continue
                        block["auto_apply"] = val["auto_apply"]
                    clean_mc[key] = block
                    continue
                if key == "http_fetch":
                    # Security car H: one boolean — the owner's explicit
                    # opt-in for private (loopback/LAN) fetch targets.
                    # Fail-closed grammar like every other block: object
                    # shape, unknown keys, non-boolean values all refused;
                    # the value is a boolean in the settings document and
                    # no other surface carries it.
                    if not isinstance(val, dict):
                        errors.append("mycore.http_fetch must be an object")
                        continue
                    unknown = [k for k in val if k not in ("allow_private",)]
                    if unknown:
                        errors.append("unknown mycore.http_fetch key: "
                                      f"{str(unknown[0])[:40]}")
                        continue
                    block = {}
                    if "allow_private" in val:
                        if not isinstance(val["allow_private"], bool):
                            errors.append("mycore.http_fetch.allow_private "
                                          "must be a boolean")
                            continue
                        block["allow_private"] = val["allow_private"]
                    clean_mc[key] = block
                    continue
                if key == "endpoints":
                    # v0.5.55 structured chain: grammar lives in
                    # mycore.modeltier.parse_endpoints (the validator reports
                    # its exact chat-safe reason). A BOTH-non-empty check runs
                    # after the loop (one error, order-independent) — for a
                    # POST patch the 400 refuses the write; for load_settings
                    # (hand-edited document) the errors are ignored and BOTH
                    # tracks survive into clean, matching cli's endpoints-
                    # win precedence instead of silently dropping one side.
                    try:
                        modeltier.parse_endpoints(val)
                    except ValueError as e:
                        errors.append(f"mycore.endpoints: {e}")
                        continue
                    clean_mc[key] = val
                    continue
                if key == "rotation":
                    # candidate ordering: ""/ordered = the historical fixed
                    # order, round_robin = walking start offset.
                    if not isinstance(val, str) or val not in (
                            "", "ordered", "round_robin"):
                        errors.append(
                            "mycore.rotation must be one of: (empty)|ordered|"
                            "round_robin")
                        continue
                    clean_mc[key] = val
                    continue
                if key in ("max_rpm", "max_tpm"):
                    # global sliding-window caps (0 = off). bool is an int
                    # subclass — rejected explicitly (True is not a cap).
                    ceiling = (modeltier.MAX_RPM if key == "max_rpm"
                               else modeltier.MAX_TPM)
                    if isinstance(val, bool) or not isinstance(val, int) \
                            or not 0 <= val <= ceiling:
                        errors.append(
                            f"mycore.{key} must be an integer in 0..{ceiling} "
                            "(0 = off)")
                        continue
                    clean_mc[key] = val
                    continue
                if not isinstance(val, str) or not val or len(val) > 256 or "\x00" in val:
                    errors.append(f"mycore.{key} must be a non-empty string of at most 256 chars")
                    continue
                if key == "base_url":
                    try:
                        parts = urllib.parse.urlparse(val)
                    except ValueError:
                        # W5a-01: a structurally broken authority fails the
                        # shape check here — it never escapes as a 500
                        errors.append("mycore.base_url must be an http(s) URL with a host")
                        continue
                    if parts.scheme not in ("http", "https") or not parts.hostname:
                        errors.append("mycore.base_url must be an http(s) URL with a host")
                        continue
                    if parts.username or parts.password:
                        errors.append("mycore.base_url must not embed credentials "
                                      "(use the MODEL_API_KEY slot)")
                        continue
                if key == "model" and not MYCORE_MODEL_RE.fullmatch(val):
                    errors.append("mycore.model must match [A-Za-z0-9._:/-] (1..100 chars)")
                    continue
                clean_mc[key] = val
            # v0.5.55 dual-track mutex: ONE non-empty chain representation per
            # write. A POST carrying both is refused (400, order-independent);
            # load_settings ignores errors, so a hand-edited document keeping
            # both still loads and cli.resolve prefers `endpoints` — the same
            # precedence collect_endpoints() renders.
            _mc_ep = mc.get("endpoints")
            _mc_up = mc.get("upstreams")
            if _mc_ep and isinstance(_mc_up, str) and _mc_up.strip():
                errors.append(
                    "mycore.endpoints and mycore.upstreams are two "
                    "representations of the chain — send only one "
                    "non-empty (the console clears the other on save)")
            if clean_mc:
                clean["mycore"] = clean_mc
    if "usage" in patch:
        usage = patch["usage"]
        if not isinstance(usage, dict):
            errors.append("usage must be an object")
        else:
            clean_usage: dict = {}
            for key in usage:
                if key not in USAGE_KEYS:
                    errors.append(f"unknown usage key: {key}")
                    continue
                val = usage[key]
                if key == "model_pricing":
                    # v0.5.55: per-model CNY price table for the self-metered
                    # panel — {model_id|"default": {"in": ¥/1M, "out": ¥/1M}}.
                    # Unknown fields / non-numeric prices are refused here so
                    # estimate_cost() only ever sees clean numbers.
                    err = _validate_model_pricing(val)
                    if err:
                        errors.append(f"usage.model_pricing: {err}")
                        continue
                    clean_usage[key] = val
                    continue
                if not isinstance(val, str) or len(val) > 512 or "\x00" in val:
                    errors.append(f"usage.{key} must be a string of at most 512 chars")
                    continue
                if key == "metrics_url" and val and not _is_loopback_http(val):
                    errors.append("usage.metrics_url must be an http loopback URL (127.0.0.1/localhost)")
                    continue
                if key == "metrics_url" and val and _url_has_userinfo(val):
                    errors.append("usage.metrics_url must not embed credentials")
                    continue
                if key in ("pricing_config", "log_dir") and val and not val.startswith("/"):
                    errors.append(f"usage.{key} must be an absolute path")
                    continue
                clean_usage[key] = val
            if clean_usage:
                clean["usage"] = clean_usage
    if "channels" in patch:
        chans = patch["channels"]
        if not isinstance(chans, dict):
            errors.append("channels must be an object")
        else:
            clean_ch: dict = {}
            for name in chans:
                if name == "bridges":
                    # Car AD-1: `bridges` is not a route — it is the shared-
                    # thread block, validated below by the module's own rules.
                    continue
                if name not in CHANNEL_KEYS:
                    errors.append(f"unknown channels key: {name}")
                    continue
                sub = chans[name]
                if not isinstance(sub, dict):
                    errors.append(f"channels.{name} must be an object")
                    continue
                clean_sub: dict = {}
                for key in sub:
                    if key not in _CHANNEL_SCHEMA[name]:
                        errors.append(f"unknown channels.{name} key: {key}")
                        continue
                    val = sub[key]
                    if key in ("enabled", "smtp_ssl"):
                        if not isinstance(val, bool):
                            errors.append(f"channels.{name}.{key} must be a boolean")
                            continue
                        clean_sub[key] = val
                    elif key in ("allow", "channel_ids", "chat_ids"):
                        # sender/channel allow-lists: fail-closed when empty;
                        # entries are single-line id strings, never secrets.
                        if not isinstance(val, list):
                            errors.append(f"channels.{name}.{key} must be a list of strings")
                            continue
                        if len(val) > 256:
                            errors.append(f"channels.{name}.{key} holds at most 256 entries")
                            continue
                        if any(not isinstance(i, str) or len(i) > 256 or "\x00" in i
                               or "\n" in i or "\r" in i for i in val):
                            errors.append(f"channels.{name}.{key} entries must be "
                                          "single-line strings of at most 256 chars")
                            continue
                        # 0.5.87 (Mac user report, problem 7): a Feishu
                        # allowlist entry starting with `cli_` is the APP's
                        # own sender id — every message the bot sends would
                        # match it and be answered again, forever. Refused
                        # at save time with an actionable reason instead of
                        # being discovered as an infinite reply loop.
                        if (name == "feishu" and key == "allow"
                                and any(isinstance(i, str) and i.startswith("cli_")
                                        for i in val)):
                            errors.append(
                                "channels.feishu.allow: an entry starting with "
                                "'cli_' is the bot's own app id, which would make "
                                "it answer itself forever — list the human open_ids "
                                "(ou_...) instead")
                            continue
                        clean_sub[key] = list(val)
                    elif key in ("smtp_port", "imap_port"):
                        if isinstance(val, bool) or not isinstance(val, int) \
                                or not 1 <= val <= 65535:
                            errors.append(f"channels.{name}.{key} must be an integer in 1..65535")
                            continue
                        clean_sub[key] = val
                    else:  # string fields: to / from / hosts / url / ids
                        if not isinstance(val, str) or len(val) > 512 \
                                or "\x00" in val or "\n" in val or "\r" in val:
                            errors.append(f"channels.{name}.{key} must be a single-line "
                                          "string of at most 512 chars")
                            continue
                        if key == "phone_number_id" and len(val) > 64:
                            errors.append(f"channels.{name}.{key} must be at most "
                                          "64 chars")
                            continue
                        if key == "url" and val:
                            try:
                                parts = urllib.parse.urlparse(val)
                            except ValueError:  # W5a-01: shape, not a 500
                                errors.append(f"channels.{name}.url must be an http(s) URL "
                                              "(empty = off)")
                                continue
                            if parts.scheme not in ("http", "https") or not parts.hostname:
                                errors.append(f"channels.{name}.url must be an http(s) URL "
                                              "(empty = off)")
                                continue
                            if parts.username or parts.password:
                                errors.append(f"channels.{name}.url must not "
                                              "embed credentials")
                                continue
                        clean_sub[key] = val
                if clean_sub:
                    clean_ch[name] = clean_sub
            if "bridges" in chans:
                clean_bridges, bridge_errors = _validate_bridges(chans["bridges"])
                errors.extend(bridge_errors)
                if clean_bridges is not None:
                    # An explicit list (even empty) is stored as given:
                    # removing the last shared thread must persist, and
                    # deep_merge replaces a list wholesale.
                    clean_ch["bridges"] = clean_bridges
            if clean_ch:
                clean["channels"] = clean_ch
    if "media" in patch:
        med = patch["media"]
        if not isinstance(med, dict):
            errors.append("media must be an object")
        else:
            clean_med: dict = {}
            for key in med:
                if key not in MEDIA_KEYS:
                    errors.append(f"unknown media key: {key}")
                    continue
                val = med[key]
                if key in ("image_base_url", "tts_base_url"):
                    if not isinstance(val, str) or len(val) > 256 \
                            or "\x00" in val or "\n" in val or "\r" in val:
                        errors.append(f"media.{key} must be a single-line string "
                                      "of at most 256 chars (empty = off)")
                        continue
                    if val:
                        try:
                            parts = urllib.parse.urlparse(val)
                        except ValueError:  # W5a-01: shape, not a 500
                            errors.append(f"media.{key} must be an http(s) URL with a "
                                          "host (empty = off)")
                            continue
                        if parts.scheme not in ("http", "https") or not parts.hostname:
                            errors.append(f"media.{key} must be an http(s) URL with a "
                                          "host (empty = off)")
                            continue
                        if parts.username or parts.password:
                            errors.append(f"media.{key} must not embed credentials")
                            continue
                    clean_med[key] = val
                elif key == "tts_model" or key == "image_model":
                    if not isinstance(val, str) or len(val) > 64 \
                            or "\x00" in val or "\n" in val or "\r" in val:
                        errors.append(f"media.{key} must be a single-line string "
                                      "of at most 64 chars (empty = engine default)")
                        continue
                    clean_med[key] = val
                elif key == "stt_model":
                    if val not in STT_MODELS:
                        errors.append("media.stt_model must be one of: "
                                      + "|".join(STT_MODELS))
                        continue
                    clean_med[key] = val
                elif key == "stt_engine":
                    if val not in STT_ENGINES:
                        errors.append("media.stt_engine must be one of: "
                                      + "|".join(STT_ENGINES))
                        continue
                    clean_med[key] = val
                elif key == "stt_language":
                    if val not in STT_LANGUAGES:
                        errors.append("media.stt_language must be one of: "
                                      + "|".join(STT_LANGUAGES))
                        continue
                    clean_med[key] = val
                elif key == "tts_engine":
                    if val not in TTS_ENGINES:
                        errors.append("media.tts_engine must be one of: "
                                      + "|".join(TTS_ENGINES))
                        continue
                    clean_med[key] = val
                elif key == "wake_phrases":
                    if not isinstance(val, list) or len(val) > WAKE_PHRASES_MAX:
                        errors.append("media.wake_phrases must be a list of at most "
                                      f"{WAKE_PHRASES_MAX} phrases")
                        continue
                    if any(not isinstance(p, str) or not p.strip()
                           or len(p) > WAKE_PHRASE_MAX_LEN or "\x00" in p
                           or "\n" in p or "\r" in p for p in val):
                        errors.append("media.wake_phrases entries must be non-empty "
                                      "single-line strings of at most "
                                      f"{WAKE_PHRASE_MAX_LEN} chars")
                        continue
                    clean_med[key] = [p.strip() for p in val]
            if clean_med:
                clean["media"] = clean_med
    if "web3" in patch:
        # W2 auto-approval caps: all-or-nothing (both keys or neither),
        # numbers only (bools refused), bounded 0..1000000 USD. 0 is legal
        # and means "nothing auto-approves" — the fail-closed default.
        w3 = patch["web3"]
        if not isinstance(w3, dict):
            errors.append("web3 must be an object")
        else:
            before_w3 = len(errors)
            missing_w3 = [k for k in WEB3_KEYS if k not in w3]
            if missing_w3:
                errors.append("web3 must set both keys: "
                              + "|".join(WEB3_KEYS))
            clean_w3: dict = {}
            for key in w3:
                if key not in WEB3_KEYS:
                    errors.append(f"unknown web3 key: {key}")
                    continue
                val = w3[key]
                if isinstance(val, bool) or not isinstance(val, (int, float)) \
                        or not (0 <= val <= WEB3_CAP_USD):
                    errors.append(f"web3.{key} must be a number in "
                                  f"0..{WEB3_CAP_USD}")
                    continue
                clean_w3[key] = float(val)
            if len(clean_w3) == len(WEB3_KEYS) and len(errors) == before_w3:
                clean["web3"] = clean_w3
    if "ledger" in patch:
        # D2 anonymous usage reporting: {enabled: bool, endpoint: string}.
        # Endpoint is empty (= never sends) or an http(s) URL, capped; the
        # enabled flag must be a real bool so "1"/"yes" can never smuggle
        # the switch on.
        led = patch["ledger"]
        if not isinstance(led, dict):
            errors.append("ledger must be an object")
        else:
            before_led = len(errors)
            clean_led: dict = {}
            for key in led:
                if key not in ("enabled", "endpoint"):
                    errors.append(f"unknown ledger key: {key}")
                    continue
                val = led[key]
                if key == "enabled":
                    if not isinstance(val, bool):
                        errors.append("ledger.enabled must be a boolean")
                        continue
                    clean_led["enabled"] = val
                else:
                    if not isinstance(val, str) or len(val) > ledger.ENDPOINT_MAX:
                        errors.append("ledger.endpoint must be a string of at most "
                                      f"{ledger.ENDPOINT_MAX} chars")
                        continue
                    val = val.strip()
                    if val and not val.startswith(("https://", "http://")):
                        errors.append("ledger.endpoint must be empty or an http(s) URL")
                        continue
                    if val and _url_has_userinfo(val):
                        errors.append("ledger.endpoint must not embed credentials")
                        continue
                    clean_led["endpoint"] = val
            if len(clean_led) == len(led) and len(errors) == before_led:
                clean["ledger"] = clean_led
    if "evolution" in patch:
        clean_evo, evo_errors = evolution.validate_evolution_settings(
            patch["evolution"])
        errors.extend(evo_errors)
        if clean_evo:
            clean["evolution"] = clean_evo
    if "mission" in patch:
        # Mission partition (0.5.44): grammar lives in mycore.mission — one
        # source of truth for write validation and load (evolution parity).
        clean_mis, mis_errors = mission.validate_mission_settings(patch["mission"])
        errors.extend(mis_errors)
        if clean_mis:
            clean["mission"] = clean_mis
    if "bridge" in patch:
        # User-owned bridge (car 6, D9): the grammar lives in mycore.bridge —
        # one source of truth for the console write path and the runtime read.
        clean_bridge, bridge_errors = bridge.validate(patch["bridge"])
        errors.extend(bridge_errors)
        if clean_bridge:
            clean["bridge"] = clean_bridge
    if "hooks" in patch:
        # Event hooks partition (car 4a): schema + argv[0] existence live in
        # mycore.hooks — one source of truth for write validation and load.
        clean_hooks, hook_errors = hooks.validate_hooks(patch["hooks"])
        errors.extend(hook_errors)
        if clean_hooks:
            clean["hooks"] = clean_hooks
    if "guardrails" in patch:
        # Guardrails partition (car 7, D11 restraint): the grammar lives in
        # mycore.leash — one source of truth for the console write path and
        # the runtime gate. 0 = off; the offending value is never echoed.
        clean_guard, guard_errors = leash.validate_guardrails(patch["guardrails"])
        errors.extend(guard_errors)
        if clean_guard:
            clean["guardrails"] = clean_guard
    if "obedience" in patch:
        # Obedience partition (car 7, D11 obedience): grammar + priority wording
        # live in mycore.assembly — one source of truth for the write path
        # and the stack builder. Entry VALUES are never echoed.
        clean_obs, obs_errors = validate_obedience(patch["obedience"])
        errors.extend(obs_errors)
        if clean_obs:
            clean["obedience"] = clean_obs
    if "skills" in patch:
        # Car H (§3.2) + P1-5: disabled (toggle off) and revoked (hard deny).
        sk = patch["skills"]
        if not isinstance(sk, dict):
            errors.append("skills must be an object")
        elif set(sk) - {"disabled", "revoked"}:
            errors.append("skills accepts only the disabled and revoked fields")
        else:
            clean_sk, sk_err = skillguard.validate_policy(
                sk.get("disabled"), sk.get("revoked"))
            if sk_err:
                errors.append(sk_err)
            elif clean_sk:
                base = clean.get("skills") if isinstance(clean.get("skills"), dict) else {}
                clean["skills"] = {**base, **clean_sk}
    if "x402" in patch:
        # W3 x402 dry run: grammar lives in mycore.x402 next to the runtime
        # read (outbound_validate precedent). Endpoint values are never
        # echoed — owner config stays out of error text.
        clean_x, x_errors = x402_validate(patch["x402"])
        errors.extend(x_errors)
        if clean_x:
            clean["x402"] = clean_x
    if "extensions" in patch:
        # Car D (novice onboarding #10): the user-curated Extensions
        # categories. Grammar: {categories: [{id: a-z0-9- slug, name: one
        # line}]}, at most EXT_CATEGORIES_MAX, ids unique — a preset id is
        # just an id (adoption is the owner's explicit console action).
        ext = patch["extensions"]
        if not isinstance(ext, dict):
            errors.append("extensions must be an object")
        else:
            unknown = [k for k in ext if k != "categories"]
            if unknown:
                errors.append("unknown extensions key: "
                              f"{str(unknown[0])[:40]}")
            cats = ext.get("categories", [])
            if not isinstance(cats, list):
                errors.append("extensions.categories must be a list")
            elif len(cats) > EXT_CATEGORIES_MAX:
                errors.append("extensions.categories: at most "
                              f"{EXT_CATEGORIES_MAX} categories")
            else:
                clean_cats: list[dict] = []
                seen_ids: set = set()
                bad = ""
                for row in cats:
                    if not isinstance(row, dict):
                        bad = "every category must be an object"
                        break
                    cid = row.get("id")
                    name = row.get("name")
                    if not isinstance(cid, str) or not re.match(
                            r"^[a-z0-9-]{1,32}$", cid):
                        bad = ("category id must be a lowercase slug "
                               "(a-z0-9-, max 32)")
                        break
                    if cid in seen_ids:
                        bad = f"duplicate category id: {cid[:32]}"
                        break
                    if not isinstance(name, str) or not name.strip() \
                            or len(name) > 40 or "\n" in name or "\r" in name:
                        bad = ("category name must be one line of at most "
                               "40 chars")
                        break
                    seen_ids.add(cid)
                    clean_cats.append({"id": cid, "name": name.strip()})
                if bad:
                    errors.append(f"extensions: {bad}")
                else:
                    clean["extensions"] = {"categories": clean_cats}
    return clean, errors


def service_reply_language() -> str | None:
    """The chat service's own reply language (`<state>/lang.json`), or None.

    Read-only and fail-soft: that file belongs to the BOT (it is what `/lang`
    and the bot menu write). The console PROJECTS it into the settings view so
    the two surfaces show ONE language instead of two stores that drift — a
    projection, never a write, so no console read can ever clobber a save.
    """
    return read_lang_file(mycore_state_dir() / MYCORE_LANG_FILE)


def load_settings() -> dict:
    """Defaults overlaid with the persisted document; invalid entries dropped.

    0.5.122: the chat service's language wins when it has one — the console
    then DISPLAYS the language the bot actually answers in, and the next save
    writes it back to the stored document (one choice, two surfaces).
    """
    try:
        stored = json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    clean, _ = validate_settings_patch(stored)
    merged = deep_merge(DEFAULT_SETTINGS, clean)
    shared = service_reply_language()
    if shared:
        merged["language"] = shared
    return merged


# ------------------------------------- P1-1 read-side credential projection --
# The GET-class settings surfaces (/api/settings, /api/config, /api/status's
# `config`) are loopback reads WITHOUT a token, so a same-host process can
# open them. Three things in the stored document must never ride along:
#   * a LITERAL credential in an MCP HTTP header — a `$SLOT` reference is a
#     NAME (never redacted, never refused: the console keeps editing it);
#   * a LITERAL value in a stdio MCP `env` block (G-car P1-① — blanket,
#     only a `$SLOT` NAME stays visible);
#   * the QUERY STRING of mycore.base_url, where a signed URL keeps its
#     signature.
# The placeholder doubles as a WRITE-BACK sentinel: a save that ships
# `<redacted>` back means "keep the stored value" (_unredact_settings_patch),
# so a projection can never clobber a real credential with its own display
# form. `mcp_headers_redacted` / `base_url_query_redacted` are the honest
# markers: present (true) only when this response actually redacted one.
# G-car P1-① adds `mcp_env_redacted` for the stdio `env` half — its OWN
# name, never the headers name: a different stored family, a different
# restore key, an honest marker per half.
# D-1 (car D) adds the four remaining URL families — channels.webhook.url
# (query AND the credential-in-path webhook shapes), media.*_base_url,
# ledger.endpoint, usage.metrics_url — with per-family `*_redacted` markers.
# E-car closes the two gaps those left: a webhook's WHOLE path is opaque on
# every host (P1-1, no vendor guessing), and an MCP entry's own `url` query
# is projected too (P1-2). Security car H adds channels.signal.url (query
# only — a signal-cli daemon URL keeps its path visible, its query is where
# a signature would sit) under `signal_url_query_redacted`.
REDACTED = "<redacted>"
REDACTED_MARKER = "mcp_headers_redacted"

# Header names whose VALUE is a credential by construction (lower-cased).
SENSITIVE_MCP_HEADERS = frozenset({
    "authorization", "proxy-authorization", "x-api-key", "api-key", "apikey",
    "x-goog-api-key", "x-auth-token", "x-access-token", "x-session-token",
    "mcp-session-id", "cookie",
})
_SLOT_REF_RE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]*$")
# A media type (`application/json`, `text/event-stream`) is a protocol
# literal, never a credential — it must not trip the value-shape rule. The
# parameter suffix belongs to the SAME shape only when it is actually
# parameter-shaped: `; name=value` segments (optionally quoted values),
# nothing else. Ship-gate-2: the old `;.*` tail accepted ANY text after the
# first semicolon, so `vendor/v1; Bearer <token>` rode through as "media
# type" on both faces. fullmatch (not match) so a trailing newline cannot
# hide outside the `$` anchor.
_MEDIA_TYPE_RE = re.compile(
    r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+"
    r"(?:\s*;\s*[A-Za-z0-9!#$&^_.+-]+\s*=\s*"
    r"(?:\"[^\"]*\"|[^\s;]+))*$")


def _mcp_header_is_secret(name: str, value: str) -> bool:
    """True when an MCP header value is a CREDENTIAL sitting in the stored
    document. Judged two ways: a sensitive header name always is; any other
    header is when its value LOOKS like a literal credential — >=8 chars, not
    a `$SLOT` name (a NAME is never a secret), not a media type. The
    projection's own placeholder is never a secret either.

    G-car P1-②: the old rule also excluded ANY value containing whitespace,
    which let `Bearer <token>` — the canonical credential SPELLING — through
    as "not a secret" on both faces (read: echoed in the clear; write:
    accepted). Whitespace is no longer an exemption; only a media-type shape
    (`type/subtype`, with its optional parameter suffix) and a short value
    (<8 chars, e.g. `gzip`, `br`) are.

    THIS ONE PREDICATE drives both faces: the read projection
    (`_redact_mcp_config`) and the Car-A write refusal
    (`_reject_literal_mcp_headers`). Same verdict, two faces — a value it
    calls a secret is hidden on GET and refused on POST."""
    if not isinstance(value, str) or not value:
        return False
    if value == REDACTED or _SLOT_REF_RE.match(value):
        return False
    if str(name).lower() in SENSITIVE_MCP_HEADERS:
        return True
    if len(value) < 8 or _MEDIA_TYPE_RE.fullmatch(value):
        return False
    return True


def _redact_mcp_config(raw) -> tuple[str, bool, bool, bool]:
    """(projected JSON text, headers_redacted, urls_redacted, env_redacted)
    for a `mycore.mcp` document. Every entry carries its credential in the
    headers AND possibly in its `url` query (E-car P1-2: a signed MCP
    endpoint is a credential in the query, and a tokenless settings read
    must not echo it), so both halves are projected here and reported
    separately — the honest marker names the half actually redacted.
    Unparseable input and a parsed non-list document are projected as a
    whole (the writer refuses both shapes; a tokenless read never echoes
    text the product could not have written).

    G-car P1-① (env): a stdio entry's `env` block is the CONFIG CARRIER we
    hand to the child process (`mycore.mcp` resolves `$SLOT` names there at
    spawn time), so EVERY value that is not a `$SLOT` NAME is projected —
    blanket, with no shape guessing: a 4-char env value can be a secret and
    the block carries no header to key a name rule off. Reported as its own
    4th bit so `project_settings` can set the honest `mcp_env_redacted`
    marker instead of borrowing the headers name.

    THE ASYMMETRY IS DELIBERATE: the write face accepts a literal env value
    (`_reject_literal_mcp_headers` covers headers only) while this read face
    never echoes one. `env` legitimately carries non-secret configuration
    (flags, paths, locale) that the operator must be able to type in, and
    refusing literals there would buy no read-side safety — the projection
    above already guarantees the value never rides a tokenless response.
    A save that echoes the projection back restores the stored value in
    `_unredact_mcp`, so a stored literal can never be clobbered by its own
    display form.

    F-car P1-2 (read): a document with a REPEATED member is checked
    against the object `json.loads` actually keeps (last spelling wins) and
    then RE-SERIALIZED — never echoed as raw text. The old "nothing
    changed, return the raw string" shortcut was the leak: the first
    `url` member's signature was gone from the parsed object but still
    sitting in the text we handed back."""
    if not isinstance(raw, str) or not raw.strip():
        return raw, False, False, False
    dup = {"n": 0}

    def _count_dups(pairs):
        keys = [k for k, _v in pairs]
        if len(keys) != len(set(keys)):
            dup["n"] += 1
        return dict(pairs)

    try:
        doc = json.loads(raw, object_pairs_hook=_count_dups)
    except ValueError:
        # Unparseable legacy/hand-edited text can contain ANYTHING,
        # including a credential, and the writer refuses this shape — so a
        # tokenless read must not echo it either. Project the whole field:
        # the write path fails closed on it and never persists the
        # placeholder as configuration.
        return REDACTED, True, False, False
    if not isinstance(doc, list):
        # Same rule for a parsed non-list document: not a configuration
        # this product can have written, therefore not safe to serve.
        return REDACTED, True, False, False
    headers_changed = False
    urls_changed = False
    env_changed = False
    for entry in doc:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if isinstance(url, str):
            new_url, redacted = _redact_url_query(url)
            if redacted:
                entry["url"] = new_url
                urls_changed = True
        headers = entry.get("headers")
        if isinstance(headers, dict):
            for key, value in list(headers.items()):
                if isinstance(value, str) and _mcp_header_is_secret(key,
                                                                   value):
                    headers[key] = REDACTED
                    headers_changed = True
        # G-car P1-①: the stdio `env` half. Blanket, as documented above —
        # only a `$SLOT` NAME (and a placeholder already sitting there) is
        # kept; every other value, whatever its shape or length, is hidden.
        env = entry.get("env")
        if isinstance(env, dict):
            for key, value in list(env.items()):
                if isinstance(value, str) and (
                        value == REDACTED or _SLOT_REF_RE.match(value)):
                    continue              # a slot NAME is not a credential
                env[key] = REDACTED
                env_changed = True
    if not (headers_changed or urls_changed or env_changed or dup["n"]):
        return raw, False, False, False
    return (json.dumps(doc, ensure_ascii=False), headers_changed,
            urls_changed, env_changed)


def _redact_url_query(url) -> tuple[str, bool]:
    """`http://h/p?sig=x` -> `http://h/p?<redacted>`: the query string is
    the part of a URL a signature rides in. No query = unchanged.

    F-car P1-1 (read): a URL the parser REFUSES (an unclosed IPv6 literal,
    for instance) is NEVER echoed — the query we could not split off may
    well be a signature, so the whole value falls back to the conservative
    placeholder and the raw text stays out of the response."""
    if not isinstance(url, str) or not url:
        return url, False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return REDACTED, True
    if not parts.query or parts.query == REDACTED:
        return url, False
    return (urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                     REDACTED, parts.fragment)), True)


def _marker_in(text) -> bool:
    """True when the projection's sentinel sits in `text` — raw OR
    percent-decoded. `abc%3Credacted%3E` spells the same placeholder and
    must never be persisted as data (audit P2-③), so the decoded form
    counts too."""
    if not isinstance(text, str) or not text:
        return False
    if REDACTED in text:
        return True
    return REDACTED in urllib.parse.unquote(text)


def _placeholder_shape_error(url, *, field: str,
                             allow_path: bool = False) -> str | None:
    """Refuse a sentinel sitting anywhere the projection never puts one
    (audit P2-③ + F-car P2-2). Allowed positions are the WHOLE query
    string and — only for a field whose projection actually hides a path
    (`allow_path`, i.e. channels.webhook.url) — the WHOLE path. A query
    that merely CONTAINS the marker, a path spelling that is not the whole
    path, a marker in the netloc or in the fragment is a non-canonical
    spelling, refused with the RULE (never a URL). Returns None when every
    sentinel is where it belongs."""
    if not isinstance(url, str) or not _marker_in(url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
    except (ValueError, AttributeError):
        return (f"{field} carries the redacted placeholder in an "
                "unsupported position — re-enter the value")
    if _marker_in(parts.query) and parts.query != REDACTED:
        return (f"{field}: the redacted placeholder is only allowed as "
                "the whole query string")
    if _marker_in(parts.path):
        path = parts.path
        if not allow_path:
            # F-car P2-2: only the webhook projection ever hides a path —
            # media/ledger/metrics/upstreams/base_url/mcp must never accept
            # a path-shaped marker (it would be silently swallowed).
            return (f"{field}: the redacted placeholder is only allowed "
                    "as the whole query string")
        if path != REDACTED and path != "/" + REDACTED:
            return (f"{field}: the redacted placeholder is only allowed "
                    "as the whole path")
    if _marker_in(parts.scheme) or _marker_in(parts.netloc) \
            or _marker_in(parts.fragment):
        return (f"{field}: the redacted placeholder is only allowed as "
                + ("the whole query string"
                   if not allow_path else
                   "the whole path or the whole query string"))
    return None


def _redact_webhook_path(url) -> tuple[str, bool]:
    """E-car P1-1: the WHOLE path of `channels.webhook.url` is an opaque
    value. The old rule guessed at two named vendors (Slack/Discord) and
    left every other provider's path credential in the clear — Feishu,
    DingTalk and self-hosted webhook tails are path-shaped secrets too,
    and a tokenless settings read cannot tell a credential from
    `/metrics`. So the projection no longer guesses: for any http(s) URL
    it answers `origin + /<redacted>` (origin = scheme+host+port), which
    keeps the destination comparable on write-back restore while hiding
    the whole tail. An already-projected path is returned unchanged; a
    non-http URL is left alone (the settings validator owns that error).

    F-car P1-1/P1-3 (read): a URL the parser REFUSES is never echoed (the
    whole value falls back to the placeholder — we cannot know which part
    of it is the credential), and a FRAGMENT never rides a projection: the
    path and the query are already placeholderized, the `#tail` was the one
    part still going out in the clear."""
    if not isinstance(url, str) or not url:
        return url, False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return REDACTED, True
    if (parts.scheme or "").lower() not in ("http", "https") \
            or not parts.hostname:
        return url, False
    path = parts.path if parts.path in ("/" + REDACTED, REDACTED) \
        else "/" + REDACTED
    # F-car P1-3: no fragment on the way out. The sender reads the STORED
    # document, so dropping it here costs delivery nothing (a fragment is
    # never transmitted over HTTP anyway) and the write-back restore puts
    # the stored one back.
    out = urllib.parse.urlunsplit((parts.scheme, parts.netloc, path,
                                   parts.query, ""))
    return out, out != url


def _project_webhook_url(url) -> tuple[str, bool, bool]:
    """(projected, query_redacted, path_redacted) for the one webhook URL
    the settings shape stores. Both halves compose on the same value: the
    query is a signature wherever it appears, and the path is an opaque
    credential on EVERY host (not only the two vendors car D knew)."""
    out, q_red = _redact_url_query(url)
    out, p_red = _redact_webhook_path(out)
    return out, q_red, p_red


# The one-line chain (`mycore.upstreams`) splits entries on a comma that is
# followed by an http(s) scheme — the SAME rule mycore.modeltier parses with
# (a comma inside a URL's query is entry data, never a separator).
_UPSTREAM_ENTRY_SPLIT_RE = re.compile(r",\s*(?=(?:https?)://)", re.IGNORECASE)


def _url_destination(url) -> tuple[str, str, int] | None:
    """(scheme, host, effective port) of an http(s) URL — WHERE a request
    carrying this URL would be delivered. None = there is no destination we
    can reason about (a non-http scheme, no host, a malformed port); the
    restore paths treat None as CHANGED, so a `<redacted>` placeholder is
    never resolved onto an unknown target (audit P1-④)."""
    if not isinstance(url, str) or not url:
        return None
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except (ValueError, AttributeError):
        return None
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def _redact_upstreams(spec) -> tuple[str, bool]:
    """`mycore.upstreams` (the one-line chain) with EVERY entry's query
    projected — the settings shape carries endpoint URLs on this track too
    (audit P1-①), and `/api/mycore/endpoints` already projected the rows
    this line resolves to. No query anywhere = unchanged. F-car P1-1: an
    entry the URL parser refuses is replaced by the whole placeholder
    rather than echoed."""
    if not isinstance(spec, str) or not spec:
        return spec, False
    changed = False
    out: list[str] = []
    for entry in _UPSTREAM_ENTRY_SPLIT_RE.split(spec):
        parts = entry.split("|")
        url, redacted = _redact_url_query(parts[0])
        if redacted:
            parts[0] = url
            changed = True
        out.append("|".join(parts))
    return (",".join(out), True) if changed else (spec, False)


def project_settings(doc) -> dict:
    """Read-side projection for GET-class settings responses (copy in,
    never mutates the caller's document — internal readers keep the real
    values they need to run).

    Every URL the settings shape can carry has its QUERY STRING replaced by
    the `<redacted>` sentinel (audit P1-①: base_url, the structured
    `endpoints[]` rows, the one-line `upstreams` track, the decision
    endpoint URL, and the literal MCP headers handled by
    `_redact_mcp_config`). D-1 (car D) extends the same rule to the four
    remaining URL families — channels.webhook.url (query AND the
    credential-in-PATH webhook shapes), media.image_base_url /
    media.tts_base_url, ledger.endpoint, usage.metrics_url. The sentinel
    doubles as the write-back "keep the stored value" marker resolved by
    `_unredact_settings_patch`."""
    if not isinstance(doc, dict):
        return doc
    out = json.loads(json.dumps(doc))       # deep copy, JSON-safe
    mc = out.get("mycore")
    if isinstance(mc, dict):
        if "mcp" in mc:
            raw_mcp = mc.get("mcp")
            text, h_red, u_red, e_red = _redact_mcp_config(raw_mcp)
            if h_red:
                out[REDACTED_MARKER] = True
            if u_red:
                out["mcp_urls_query_redacted"] = True
            if e_red:
                # G-car P1-①: the env half gets its OWN marker — reusing
                # `mcp_headers_redacted` here would name the wrong stored
                # family to every reader of the response.
                out["mcp_env_redacted"] = True
            # F-car P1-2: replace whenever the projection produced a
            # DIFFERENT document — not only when a marker was set (a
            # repeated member forces a re-serialization with nothing else
            # redacted, and echoing the raw text there would be the leak).
            if text != raw_mcp:
                mc["mcp"] = text
        url, changed = _redact_url_query(mc.get("base_url"))
        if changed:
            mc["base_url"] = url
            out["base_url_query_redacted"] = True
        # P1-①: the BACKUP endpoint rows carry their own signed query — the
        # primary URL is not the only one a tokenless read must project.
        eps = mc.get("endpoints")
        if isinstance(eps, list):
            ep_changed = False
            for entry in eps:
                if not isinstance(entry, dict):
                    continue
                u, redacted = _redact_url_query(entry.get("url"))
                if redacted:
                    entry["url"] = u
                    ep_changed = True
            if ep_changed:
                out["endpoints_query_redacted"] = True
        ups, redacted = _redact_upstreams(mc.get("upstreams"))
        if redacted:
            mc["upstreams"] = ups
            out["upstreams_query_redacted"] = True
        dec = mc.get("decision")
        if isinstance(dec, dict):
            u, redacted = _redact_url_query(dec.get("url"))
            if redacted:
                dec["url"] = u
                out["decision_url_query_redacted"] = True
    # D-1 (car D): the four remaining URL families on this shape. Runtime
    # readers (the channel sender, the media engines, ledger, the metrics
    # fetch) keep reading the STORED document — only this response is
    # projected.
    ch = out.get("channels")
    wh = ch.get("webhook") if isinstance(ch, dict) else None
    if isinstance(wh, dict):
        u, q_red, p_red = _project_webhook_url(wh.get("url"))
        if q_red or p_red:
            wh["url"] = u
        if q_red:
            out["channels_webhook_query_redacted"] = True
        if p_red:
            out["channels_webhook_path_redacted"] = True
    # Security car H: the signal daemon URL is the one `channels` URL this
    # projection had not covered — its QUERY is a signature like any other.
    # Query only (the path is the daemon's own route, not a credential),
    # restored on write-back by the SAME destination-bound rules below.
    sig = ch.get("signal") if isinstance(ch, dict) else None
    if isinstance(sig, dict):
        u, redacted = _redact_url_query(sig.get("url"))
        if redacted:
            sig["url"] = u
            out["signal_url_query_redacted"] = True
    med = out.get("media")
    if isinstance(med, dict):
        med_red = False
        for key in ("image_base_url", "tts_base_url"):
            u, redacted = _redact_url_query(med.get(key))
            if redacted:
                med[key] = u
                med_red = True
        if med_red:
            out["media_urls_query_redacted"] = True
    led = out.get("ledger")
    if isinstance(led, dict):
        u, redacted = _redact_url_query(led.get("endpoint"))
        if redacted:
            led["endpoint"] = u
            out["ledger_endpoint_query_redacted"] = True
    usg = out.get("usage")
    if isinstance(usg, dict):
        u, redacted = _redact_url_query(usg.get("metrics_url"))
        if redacted:
            usg["metrics_url"] = u
            out["usage_metrics_query_redacted"] = True
    return out


def project_usage_urls(payload) -> dict:
    """Same projection for the one URL the usage panel echoes back
    (`sources.metrics` = usage.metrics_url): applied at the RESPONSE
    boundary only — the metrics fetch above already ran against the real
    value, and the shared cache dict is copied, never mutated."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    src = out.get("sources")
    if isinstance(src, dict):
        src = dict(src)
        out["sources"] = src
        u, redacted = _redact_url_query(src.get("metrics"))
        if redacted:
            src["metrics"] = u
    return out


def project_config_bits(bits) -> dict:
    """Same projection for the one URL a config/status view carries
    (`model_base_url`) — applied at the RESPONSE boundary only: the status
    panel builds its probe URL from the unredacted value."""
    if not isinstance(bits, dict):
        return bits
    out = dict(bits)
    url, changed = _redact_url_query(out.get("model_base_url"))
    if changed:
        out["model_base_url"] = url
    return out


def _reject_literal_mcp_headers(patch) -> str | None:
    """P1-1 write hardening: a LITERAL credential in an MCP HTTP header is
    refused before anything is persisted. The reason names the RULE and the
    header — never the value. `<redacted>` (the projection's sentinel) is
    not a credential and passes; the sentinel is resolved to the stored
    value later, in _apply_clean_settings.

    G-car P1-②: the verdict comes from `_mcp_header_is_secret`, the SAME
    predicate the read projection runs — so a value a tokenless GET hides is
    exactly the value this refusal rejects (`Bearer <token>` in a custom
    header name is now refused, as `Authorization` always was).

    SCOPE IS HEADERS ONLY, by the G-car P1-① asymmetry: a literal `env`
    value is still ACCEPTED on write (env carries plainly non-secret
    configuration too) and is merely never echoed on read."""
    if not isinstance(patch, dict):
        return None
    mc = patch.get("mycore")
    if not isinstance(mc, dict):
        return None
    raw = mc.get("mcp")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None                      # the validator reports the JSON error
    if not isinstance(doc, list):
        return None
    for i, entry in enumerate(doc, 1):
        if not isinstance(entry, dict):
            continue
        headers = entry.get("headers")
        if not isinstance(headers, dict):
            continue
        for key, value in headers.items():
            if isinstance(value, str) and _mcp_header_is_secret(key, value):
                return (f"mycore.mcp: server #{i} header '{key}' must be a "
                        "$SLOT reference (a literal credential is never "
                        "accepted)")
    return None


def _unredact_mcp(new_text: str, stored_text) -> tuple[str, str | None]:
    """Replace `<redacted>` values in an incoming `mycore.mcp` with the
    value the STORED document holds for the same server: a header value
    (identity = name + url), since E-car P1-2 the entry's own `url`
    QUERY (identity = name + ORIGIN — the query is precisely the part the
    projection removed, so the destination is what has to match), and since
    G-car P1-① an `env` value (identity = name + url, the header rule
    verbatim). A placeholder with no stored counterpart is an error:
    persisting it would silently break the configured credential.

    The env restore is the write half of the G-car P1-① asymmetry: the read
    face hides every non-`$SLOT` env value, so a console save that echoes
    the projection back MUST resolve each placeholder from storage or the
    final sweep would refuse every save a user with an `env` block makes
    (a 400 for a document that was never wrong). A literal env value typed
    in on write is kept as typed — it just never rides a read."""
    try:
        new_doc = json.loads(new_text)
    except ValueError:
        return new_text, None            # the validator reports the JSON error
    stored_doc = None
    if isinstance(stored_text, str) and stored_text.strip():
        try:
            parsed = json.loads(stored_text)
            stored_doc = parsed if isinstance(parsed, list) else None
        except ValueError:
            stored_doc = None
    stored_by_name = {str(e.get("name")): e for e in (stored_doc or [])
                      if isinstance(e, dict) and e.get("name") is not None}
    changed = False
    # --- E-car P1-2: the URL query half resolves FIRST, so the header
    # identity check below sees the restored url (same origin = same
    # server; a moved origin refuses with the rule, never the value). ---
    for i, entry in enumerate(new_doc if isinstance(new_doc, list) else [], 1):
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not isinstance(url, str) or not _marker_in(url):
            continue
        field = f"mycore.mcp: server #{i} url"
        shape = _placeholder_shape_error(url, field=field)
        if shape:
            return new_text, shape
        old_entry = stored_by_name.get(str(entry.get("name")))
        old_url = old_entry.get("url") if isinstance(old_entry, dict) \
            else None
        if not isinstance(old_url, str) or not old_url:
            return new_text, (f"{field} carries the redacted placeholder "
                              "but the stored document has no URL for it")
        new_dest = _url_destination(url)
        old_dest = _url_destination(old_url)
        if new_dest is None or old_dest is None:
            return new_text, (f"{field} carries the redacted placeholder "
                              "but its destination cannot be resolved — "
                              "re-enter the url")
        if new_dest != old_dest:
            return new_text, (f"{field} carries the redacted placeholder "
                              "but the destination changed — re-enter the "
                              "url")
        try:
            old_query = urllib.parse.urlsplit(old_url).query
        except ValueError:
            old_query = ""
        if not old_query or old_query == REDACTED:
            return new_text, (f"{field} carries the redacted placeholder "
                              "but the stored document has no query string "
                              "for it")
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return new_text, "mycore.mcp: url must be an http(s) URL with a host"
        entry["url"] = urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path, old_query,
             parts.fragment))
        changed = True
    for i, entry in enumerate(new_doc if isinstance(new_doc, list) else [], 1):
        if not isinstance(entry, dict):
            continue
        headers = entry.get("headers")
        if not isinstance(headers, dict):
            continue
        old_entry = stored_by_name.get(str(entry.get("name")))
        old_headers = (old_entry.get("headers")
                       if isinstance(old_entry, dict) else None)
        old_headers = old_headers if isinstance(old_headers, dict) else {}
        for key, value in list(headers.items()):
            if not isinstance(value, str) or not _marker_in(value):
                continue
            if value != REDACTED:
                # P2-③: a sentinel that is not the whole value is a
                # non-canonical spelling — never persisted, never guessed.
                return new_text, (f"mycore.mcp: server #{i} header '{key}' "
                                  "carries the redacted placeholder in an "
                                  "unsupported position — re-enter the "
                                  "value")
            kept = old_headers.get(key)
            if not isinstance(kept, str) or kept == REDACTED \
                    or not kept:
                return new_text, (f"mycore.mcp: server #{i} header '{key}' "
                                  "carries the redacted placeholder but the "
                                  "stored document has no value for it")
            # P1-④: the stored credential belongs to the SERVER the stored
            # url names (service name + url = this entry's identity). A save
            # that moved the server must re-enter the value — restoring here
            # would deliver the old header to a new host on the FIRST hop,
            # where no redirect guard can see it. The reason names the rule,
            # never either url.
            if (str(entry.get("name")), entry.get("url")) != \
                    (str(old_entry.get("name")), old_entry.get("url")):
                return new_text, (f"mycore.mcp: server #{i} header '{key}' "
                                  "carries the redacted placeholder but the "
                                  "server url changed — re-enter the value")
            headers[key] = kept
            changed = True
    # G-car P1-① (write): the stdio `env` half restores the SAME way — by
    # the stored document, keyed on the entry's identity (service name +
    # url), never guessed. Stored-availability first, then the identity
    # check, exactly like the header loop above: a placeholder whose
    # server moved is refused with the RULE and the FIELD, never a value.
    for i, entry in enumerate(new_doc if isinstance(new_doc, list) else [], 1):
        if not isinstance(entry, dict):
            continue
        env = entry.get("env")
        if not isinstance(env, dict):
            continue
        old_entry = stored_by_name.get(str(entry.get("name")))
        old_env = (old_entry.get("env") if isinstance(old_entry, dict)
                   else None)
        old_env = old_env if isinstance(old_env, dict) else {}
        for key, value in list(env.items()):
            if not isinstance(value, str) or not _marker_in(value):
                continue
            if value != REDACTED:
                # P2-③: a sentinel that is not the whole value is a
                # non-canonical spelling — never persisted, never guessed.
                return new_text, (f"mycore.mcp: server #{i} env '{key}' "
                                  "carries the redacted placeholder in an "
                                  "unsupported position — re-enter the "
                                  "value")
            kept = old_env.get(key)
            if kept is None or (isinstance(kept, str) and _marker_in(kept)):
                return new_text, (f"mycore.mcp: server #{i} env '{key}' "
                                  "carries the redacted placeholder but the "
                                  "stored document has no value for it")
            # P1-④ identity, same as headers: the stored credential belongs
            # to the SERVER the stored name+url names.
            if (str(entry.get("name")), entry.get("url")) != \
                    (str(old_entry.get("name")), old_entry.get("url")):
                return new_text, (f"mycore.mcp: server #{i} env '{key}' "
                                  "carries the redacted placeholder but the "
                                  "server url changed — re-enter the value")
            env[key] = kept
            changed = True
    # F-car P2-1: the FINAL sweep runs on the PARSED document, never on the
    # raw text — a `\u003c` escaped spelling of the placeholder is invisible
    # to a substring test on the wire form but is the very same value once
    # mycore parses it (a stdio `cwd` carrying it would be handed to the
    # runtime as a directory name). Every restore above has run, so a
    # marker left anywhere is one the restore does NOT support: refuse the
    # write with the RULE and the FIELD, never a value. This is the parse-
    # level twin of the raw-text sweep in `_unredact_settings_patch`.
    left = _sweep_placeholders(new_doc, "mycore.mcp")
    if left:
        return new_text, left
    if not changed:
        return new_text, None
    return json.dumps(new_doc, ensure_ascii=False), None


def _unredact_url(new_url: str, stored_url,
                  *, field: str = "mycore.base_url") -> tuple[str, str | None]:
    """Restore the stored query string when an incoming URL carries the
    placeholder query ("keep what is there").

    Audit P1-④: the restore is BOUND TO THE DESTINATION. The stored query
    is a credential for the scheme+host+port it was stored against; a save
    that moved the URL to another destination must re-enter it, otherwise
    the old signature would be shipped to a new host on the first hop.
    A destination that did not change restores exactly as before.

    E-car P2-①: a destination we cannot RESOLVE (a malformed port) is never
    "equal" to another unresolvable one — `None == None` must not read as
    "unchanged", or a stored query would ride onto an unknown target. An
    unresolvable side is refused like a move (rule text, no URL).
    P2-③: a sentinel anywhere but the whole query is refused first."""
    shape = _placeholder_shape_error(new_url, field=field)
    if shape:
        return new_url, shape
    try:
        parts = urllib.parse.urlsplit(new_url)
    except ValueError:
        return new_url, f"{field} must be an http(s) URL with a host"
    if parts.query != REDACTED:
        if _marker_in(new_url):
            return new_url, (f"{field}: the redacted placeholder is "
                             "only allowed as the whole query string")
        return new_url, None
    new_dest = _url_destination(new_url)
    old_dest = _url_destination(stored_url)
    if new_dest is None or old_dest is None:
        return new_url, (f"{field} carries the redacted placeholder but "
                         "its destination cannot be resolved — the stored "
                         "query cannot be restored, re-enter it")
    if new_dest != old_dest:
        return new_url, (f"{field} carries the redacted placeholder but "
                         "the destination changed — the stored query "
                         "cannot be restored to a new target, re-enter it")
    old = ""
    if isinstance(stored_url, str) and stored_url:
        try:
            old = urllib.parse.urlsplit(stored_url).query
        except ValueError:
            old = ""
    if not old or _marker_in(old):
        return new_url, (f"{field} carries the redacted placeholder "
                         "but the stored document has no query string")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                    old, parts.fragment)), None


def _unredact_url_path(new_url: str, stored_url,
                       *, field: str,
                       allow_path: bool = False) -> tuple[str, str | None]:
    """Restore the stored PATH when an incoming URL carries the path
    placeholder (`/<redacted>` — E-car P1-1: the webhook tail is an opaque
    credential on EVERY host, not only Slack/Discord).

    Destination-bound exactly like the query restore (P1-④): the stored path
    is a credential for the scheme+host+port it was stored against, so a
    placeholder only resolves when the destination did not move — a moved
    URL (or one whose port cannot be resolved, P2-①) re-enters its value.
    The incoming query is kept as it is: when the projection redacted
    BOTH, `_unredact_url` runs next and restores the query too.
    F-car P1-3: the projection no longer ships a FRAGMENT, so a restore
    puts the STORED fragment back alongside the stored path — dropping it
    would silently rewrite the stored destination's `#tail` on every echo-
    back save."""
    shape = _placeholder_shape_error(new_url, field=field,
                                     allow_path=allow_path)
    if shape:
        return new_url, shape
    dest = _url_destination(new_url)
    old_dest = _url_destination(stored_url)
    if dest is None or old_dest is None:
        return new_url, (f"{field} carries the redacted placeholder but "
                         "its destination cannot be resolved — the stored "
                         "URL cannot be restored, re-enter it")
    if dest != old_dest:
        return new_url, (f"{field} carries the redacted placeholder but "
                         "the destination changed — the stored URL cannot "
                         "be restored to a new target, re-enter it")
    if not isinstance(stored_url, str) or not stored_url:
        return new_url, (f"{field} carries the redacted placeholder but "
                         "the stored document has no URL for it")
    try:
        new_parts = urllib.parse.urlsplit(new_url)
        old_parts = urllib.parse.urlsplit(stored_url)
    except ValueError:
        return new_url, f"{field} must be an http(s) URL with a host"
    if _marker_in(old_parts.path):
        return new_url, (f"{field} carries the redacted placeholder but "
                         "the stored document has no URL for it")
    return urllib.parse.urlunsplit((new_parts.scheme, new_parts.netloc,
                                    old_parts.path, new_parts.query,
                                    old_parts.fragment)), None


def _unredact_url_field(new_blk, key: str, stored_blk, *,
                        field: str,
                        allow_path: bool = False) -> str | None:
    """Resolve ONE nested URL field of an incoming settings patch that
    echoes a projection placeholder back ("keep what is there"). Returns
    the refusal reason (naming the RULE, never a URL/token) or None.

    Path placeholder first (it restores the stored path and leaves any
    query placeholder in place), then the query placeholder — both steps
    are destination-bound, so a moved field re-enters its value instead of
    shipping an old credential to a new target. P2-③/F-car P2-2: a sentinel
    that is not in an allowed position for THIS field is refused before
    anything is restored — only channels.webhook.url ever accepts a path
    marker, and only as the whole path."""
    if not isinstance(new_blk, dict):
        return None
    val = new_blk.get(key)
    if not isinstance(val, str) or not _marker_in(val):
        return None
    shape = _placeholder_shape_error(val, field=field,
                                     allow_path=allow_path)
    if shape:
        return shape
    stored_val = stored_blk.get(key) if isinstance(stored_blk, dict) \
        else None
    if not isinstance(stored_val, str) or not stored_val:
        return (f"{field} carries the redacted placeholder but the stored "
                "document has no URL for it")
    try:
        parts = urllib.parse.urlsplit(val)
    except ValueError:
        return None                      # the validator reports the URL error
    if _marker_in(parts.path):
        fixed, err = _unredact_url_path(val, stored_val, field=field,
                                        allow_path=allow_path)
        if err:
            return err
        new_blk[key] = fixed
        val = fixed
    if _marker_in(val):
        fixed, err = _unredact_url(val, stored_val, field=field)
        if err:
            return err
        new_blk[key] = fixed
    return None


def _url_origin_path(url) -> tuple | None:
    """(origin, path) of an http(s) URL — the restore KEY (E-car P2-②).
    The query is the secret being restored, so it can never be part of the
    key; the origin (scheme+host+port) says WHERE and the path says WHICH
    endpoint. None = no destination we can reason about."""
    dest = _url_destination(url)
    if dest is None:
        return None
    try:
        path = urllib.parse.urlsplit(str(url)).path
    except (ValueError, TypeError):
        return None
    return dest, path


def _restore_query_placeholder(new_url: str, stored_urls: list,
                               used: set[int], *, field: str
                               ) -> tuple[str | None, str | None]:
    """Resolve ONE `<redacted>` query against the stored URL list (audit
    P1-④ + E-car P2-②). The stored query is a credential for the ENDPOINT
    it was stored against, so the placeholder is only ever restored onto a
    stored URL with the same ORIGIN AND PATH — two rows on one host with
    different tails used to be interchangeable (the pool matched on the
    origin alone, so either signature could land on either endpoint).
    Each stored entry is consumed at most once; no counterpart, or TWO
    candidates for the same origin+path (an ambiguous pair we cannot
    pair up honestly), is an honest 400 that names the RULE (never a URL,
    never a query). Returns (restored, None) or (None, reason)."""
    key = _url_origin_path(new_url)
    if key is None:
        return None, (f"{field} carries the redacted placeholder but has "
                      "no destination to restore it to — re-enter the "
                      "query string")
    matches: list[tuple[int, str]] = []
    for i, candidate in enumerate(stored_urls):
        if i in used or _url_origin_path(candidate) != key:
            continue
        try:
            query = urllib.parse.urlsplit(str(candidate)).query
        except ValueError:
            continue
        if not query or _marker_in(query):
            continue                      # nothing real to restore from
        matches.append((i, query))
    if not matches:
        return None, (f"{field} carries the redacted placeholder but no "
                      "stored entry points at the same destination — "
                      "re-enter the query string")
    if len(matches) > 1:
        return None, (f"{field} carries the redacted placeholder but more "
                      "than one stored entry points at the same "
                      "destination — re-enter the query string")
    pick, old_query = matches[0]
    used.add(pick)
    try:
        parts = urllib.parse.urlsplit(new_url)
    except ValueError:
        return None, f"{field} must be an http(s) URL with a host"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                    old_query, parts.fragment)), None


def _stored_url_pool(smc) -> list[str]:
    """Every URL the STORED mycore block holds for the chain — BOTH tracks.

    A save may MOVE rows from the one-line track into the structured list
    (the console ships whichever representation it renders, and
    `upstreams: ""` clears the other side), so a projected placeholder must
    be resolvable against either source instead of refusing a legitimate
    track conversion. Structured rows come first; each entry is consumed at
    most once by the caller."""
    smc = smc if isinstance(smc, dict) else {}
    pool: list[str] = []
    eps = smc.get("endpoints")
    if isinstance(eps, list):
        for entry in eps:
            if isinstance(entry, dict) and isinstance(entry.get("url"), str):
                pool.append(entry["url"])
    ups = smc.get("upstreams")
    if isinstance(ups, str) and ups.strip():
        for entry in _UPSTREAM_ENTRY_SPLIT_RE.split(ups):
            head = entry.split("|")[0]
            if head:
                pool.append(head)
    return pool


def _unredact_endpoints(new_rows, smc) -> tuple[list, str | None]:
    """The `mycore.endpoints` half of the same rule: a row whose url carries
    the placeholder keeps the STORED query of a row at the same
    destination; a row that moved (or has no counterpart) refuses the
    write instead of shipping an old signature to a new host."""
    if not isinstance(new_rows, list):
        return new_rows, None
    stored_urls = _stored_url_pool(smc)
    used: set[int] = set()
    for i, entry in enumerate(new_rows, 1):
        if not isinstance(entry, dict) or not isinstance(entry.get("url"),
                                                          str):
            continue
        try:
            query = urllib.parse.urlsplit(entry["url"]).query
        except ValueError:
            continue                       # the validator reports the URL error
        if query != REDACTED:
            shape = _placeholder_shape_error(
                entry["url"], field=f"mycore.endpoints entry {i}")
            if shape:
                return new_rows, shape     # P2-③: never persist a marker
            continue
        fixed, err = _restore_query_placeholder(
            entry["url"], stored_urls, used,
            field=f"mycore.endpoints entry {i}")
        if err:
            return new_rows, err
        entry["url"] = fixed
    return new_rows, None


def _unredact_upstreams(new_spec, smc) -> tuple[str, str | None]:
    """The one-line chain half of the same rule (audit P1-① + P1-④): every
    entry whose url carries the placeholder keeps the stored query of an
    entry at the same destination."""
    if not isinstance(new_spec, str) or not new_spec.strip():
        return new_spec, None
    stored_urls = _stored_url_pool(smc)
    used: set[int] = set()
    out: list[str] = []
    changed = False
    for i, entry in enumerate(_UPSTREAM_ENTRY_SPLIT_RE.split(new_spec), 1):
        parts = entry.split("|")
        try:
            query = urllib.parse.urlsplit(parts[0]).query
        except ValueError:
            out.append(entry)
            continue
        if query == REDACTED:
            fixed, err = _restore_query_placeholder(
                parts[0], stored_urls, used,
                field=f"mycore.upstreams entry {i}")
            if err:
                return new_spec, err
            parts[0] = fixed
            changed = True
        else:
            shape = _placeholder_shape_error(
                parts[0], field=f"mycore.upstreams entry {i}")
            if shape:
                return new_spec, shape     # P2-③: never persist a marker
        out.append("|".join(parts))
    return (",".join(out), None) if changed else (new_spec, None)


def _resolve_settings_placeholders(clean: dict,
                                   stored: dict) -> tuple[dict, str | None]:
    """Resolve the projection placeholders an incoming (already validated)
    settings patch carries back into the stored values. Returns (patch,
    error); an error refuses the write rather than persisting a placeholder
    over a real credential.

    Two rules, both audit findings: the inner `mycore.mcp` JSON is detected
    by PARSING it and comparing values (P2-⑦ — a `\u003c` escaped spelling of
    the placeholder is the same placeholder), and every restore is BOUND TO
    ITS DESTINATION (P1-④ — a moved URL/row/service re-enters its value).
    D-1 (car D) routes the four non-mycore URL families (channels.
    webhook.url, media.*_base_url, ledger.endpoint, usage.metrics_url)
    through the same two rules; E-car P1-2 adds the MCP entry `url` query.
    The public `_unredact_settings_patch` wraps this and sweeps the RESULT
    for any sentinel left behind (P2-③).
    """
    if not isinstance(clean, dict):
        return clean, None
    # D-1 (car D): the four non-mycore URL families (channels.webhook.url,
    # media.image_base_url / media.tts_base_url, ledger.endpoint,
    # usage.metrics_url) carry the SAME placeholder contract, and each
    # restore is destination-bound like every other URL in this file. This
    # runs BEFORE the mycore early-return below: a patch that carries only
    # one of these blocks must reach the restores too.
    stored_doc = stored if isinstance(stored, dict) else {}

    def _stored_blk(top: str, sub: str | None = None) -> dict:
        blk = stored_doc.get(top)
        blk = blk if isinstance(blk, dict) else {}
        if sub is None:
            return blk
        node = blk.get(sub)
        return node if isinstance(node, dict) else {}

    for top, sub, key in (("channels", "webhook", "url"),
                          ("channels", "signal", "url"),
                          ("media", None, "image_base_url"),
                          ("media", None, "tts_base_url"),
                          ("ledger", None, "endpoint"),
                          ("usage", None, "metrics_url")):
        blk = clean.get(top)
        if not isinstance(blk, dict):
            continue
        if sub is None:
            node, snode, field = blk, _stored_blk(top), f"{top}.{key}"
        else:
            node = blk.get(sub)
            if not isinstance(node, dict):
                continue
            snode = _stored_blk(top, sub)
            field = f"{top}.{sub}.{key}"
        err = _unredact_url_field(node, key, snode, field=field,
                                  allow_path=(sub == "webhook"))
        if err:
            return clean, err
    mc = clean.get("mycore")
    if not isinstance(mc, dict):
        return clean, None
    smc = stored.get("mycore") if isinstance(stored, dict) else None
    smc = smc if isinstance(smc, dict) else {}
    if isinstance(mc.get("mcp"), str) and mc["mcp"].strip():
        text, err = _unredact_mcp(mc["mcp"], smc.get("mcp"))
        if err:
            return clean, err
        mc["mcp"] = text
    if isinstance(mc.get("base_url"), str) and _marker_in(mc["base_url"]):
        text, err = _unredact_url(mc["base_url"], smc.get("base_url"))
        if err:
            return clean, err
        mc["base_url"] = text
    if isinstance(mc.get("endpoints"), list):
        rows, err = _unredact_endpoints(mc["endpoints"], smc)
        if err:
            return clean, err
        mc["endpoints"] = rows
    if isinstance(mc.get("upstreams"), str):
        spec, err = _unredact_upstreams(mc["upstreams"], smc)
        if err:
            return clean, err
        mc["upstreams"] = spec
    dec = mc.get("decision")
    if isinstance(dec, dict) and isinstance(dec.get("url"), str) \
            and _marker_in(dec["url"]):
        sdec = smc.get("decision")
        sdec = sdec if isinstance(sdec, dict) else {}
        text, err = _unredact_url(dec["url"], sdec.get("url"),
                                  field="mycore.decision.url")
        if err:
            return clean, err
        dec["url"] = text
    return clean, None


def _sweep_placeholders(node, path: str = "") -> str | None:
    """E-car P2-③, the LAST line of defence: after every restore has run,
    no `<redacted>` may remain ANYWHERE in the patch — raw or
    percent-encoded, in a URL or in a field the projection never touches.
    Persisting one would write a display form over a real value (or ship
    the literal sentinel to an endpoint). Returns the refusal reason
    (naming the FIELD, never a value) or None when the patch is clean."""
    if isinstance(node, str):
        if _marker_in(node):
            where = (path or "settings")[:80]
            return (f"{where}: the redacted placeholder must be resolved "
                    "before it is saved — re-enter the value")
        return None
    if isinstance(node, dict):
        for key, val in node.items():
            err = _sweep_placeholders(val,
                                      f"{path}.{key}" if path else str(key))
            if err:
                return err
        return None
    if isinstance(node, list):
        for idx, val in enumerate(node):
            err = _sweep_placeholders(val, f"{path}[{idx}]")
            if err:
                return err
        return None
    return None


def _unredact_settings_patch(clean: dict,
                             stored: dict) -> tuple[dict, str | None]:
    """Resolve every projection placeholder an incoming settings patch
    echoes back, then PROVE none is left (audit P2-③: the final sweep
    refuses to persist a sentinel in ANY position — a query that merely
    contains it, a path/fragment spelling, an encoded `abc%3Credacted%3E`
    — so a non-canonical placeholder can never ride along into the stored
    document). Returns (patch, reason)."""
    if not isinstance(clean, dict):
        return clean, None
    out, err = _resolve_settings_placeholders(clean, stored)
    if err:
        return out, err
    left = _sweep_placeholders(out)
    if left:
        return out, left
    return out, None


def atomic_write_json(path: Path, doc: dict) -> None:
    _atomic_write(path, (json.dumps(doc, ensure_ascii=False, indent=2)
                         + "\n").encode("utf-8"))


def _atomic_write(path: Path, data: bytes, chmod: int | None = None) -> None:
    """Atomically write `data` to `path` via a sibling temp file.

    Wrap-up audit W2-02: the old fixed `.tmp` names were predictable — a
    local attacker who pre-planted a symlink at that name got the console's
    own write to follow it (arbitrary-file clobber). The temp name now
    carries os.urandom entropy AND is created O_CREAT|O_EXCL (a planted
    entry is EEXIST, never followed; O_NOFOLLOW is belt on platforms that
    have it). `chmod`, when given, is applied to the temp file before the
    replace — mirroring the historical per-site permission contracts
    (secrets 0600 / memory files 0644); absent, the umask default applies
    exactly like the old write_text/write_bytes did."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    # W5a-01 hardening: when a final mode is given, CREATE the temp file
    # with it (mode & ~umask) — never briefly readable at the umask default
    # before the post-write chmod (the secrets 0600 contract).
    fd = os.open(tmp, flags, 0o666 if chmod is None else chmod)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if chmod is not None:
            os.chmod(tmp, chmod)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ----------------------------------------------------------- reboot watch ---
# Owner directive (2026-10-17): the console must SEE machine reboots instead
# of being blindsided — boot facts persist in .state.json, a boot-time change
# is recorded as an event that survives console restarts.


def _load_state() -> dict:
    try:
        doc = json.loads(STATE_FILE.read_text())
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def system_facts() -> dict:
    """Boot time + uptime + reboot history (detects boot changes across runs)."""
    try:
        uptime_sec = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        uptime_sec = 0.0
    boot_ts = round(time.time() - uptime_sec, 1)
    with _state_lock:
        state = _load_state()
        last = state.get("last_boot_ts")
        reboots = state.get("reboots") if isinstance(state.get("reboots"), list) else []
        if isinstance(last, (int, float)) and abs(float(last) - boot_ts) > 2:
            reboots = ([{"from": round(float(last), 1), "to": boot_ts}] + reboots)[:5]
            try:
                atomic_write_json(STATE_FILE, {"last_boot_ts": boot_ts, "reboots": reboots})
            except OSError:
                pass
        elif last is None:
            try:
                atomic_write_json(STATE_FILE, {"last_boot_ts": boot_ts, "reboots": reboots})
            except OSError:
                pass
    return {"boot_ts": boot_ts, "uptime_sec": round(uptime_sec, 1),
            "reboots": reboots, "console_boot_ts": round(_EVENTS_BOOT_TS, 1)}


# ----------------------------------------------------------------- status ----


_PREV_STATES: dict[str, str] = {}
_TRANSITIONS: deque = deque(maxlen=60)
_EVENTS_BOOT_TS = time.time()
_RAW_FAILS: dict[str, int] = {}
_EFFECTIVE: dict[str, str] = {}


def _event(level: str, src: str, text: str, ts: float | None = None, code: str | None = None) -> dict:
    ev = {"t": round(ts if ts is not None else time.time(), 3), "level": level, "src": src,
          "text": sanitize_event_text(text)}
    if code:
        ev["code"] = code
    return ev


def note_transitions(panels: list[dict]) -> None:
    """Record panel up/down flips as console events (real, server-observed)."""
    now = time.time()
    for p in panels:
        pid, state = p.get("id", "?"), p.get("state", "?")
        prev = _PREV_STATES.get(pid)
        if prev is not None and prev != state:
            level = "urgent" if state == "down" else "warn" if state == "unknown" else "info"
            _TRANSITIONS.append(_event(level, pid, f"{pid}: {prev} -> {state}", now,
                                       code=f"transition.{state}"))
        _PREV_STATES[pid] = state


def _kernel_version_line() -> str:
    """First line of the transition kernel version command (shim-present only),
    display-debranded through the env-derived token — binary output carries the
    upstream name, which this console never keeps as its own. Empty post-swap."""
    if not (SHIM_PRESENT and KERNEL_VERSION_CMD):
        return ""
    try:
        out = os.popen(f"{KERNEL_VERSION_CMD} 2>/dev/null").read()
    except OSError:
        return ""
    first = out.splitlines()[0] if out.splitlines() else ""
    return _BRAND_RE.sub("kernel", first) if _BRAND_RE else first


def _kernel_panel(svc: dict) -> dict:
    """kernel panel — phase-aware: transition kernel version while the shim
    exists; derived from the mycore service (the runtime that replaces it)
    once the wiring is deleted."""
    if SHIM_PRESENT:
        ver = _kernel_version_line()
        return {"id": "kernel", "state": "up" if "stable" in ver else "down",
                "detail": ver[:80]}
    poll_state = (svc.get("poll") or {}).get("state")
    return {"id": "kernel",
            "state": ("up" if svc["state"] == "running"
                      and poll_state != "failing" else "down"),
            "detail": mycore_service_detail(svc)}


def _gateway_panel(svc: dict) -> dict:
    """gateway panel — phase-aware: transition gateway process while the shim
    exists (with the mycore service state alongside as the incoming brain);
    an honest n/a post-swap, never an exception."""
    if SHIM_PRESENT:
        return {"id": "gateway", "state": "up" if proc_alive(KERNEL_CMD) else "down",
                "detail": f"mycore service: {svc['state']}"}
    return {"id": "gateway",
            "state": "up" if svc["state"] == "running" else "down",
            "detail": f"n/a (post-swap): channel served by mycore service ({svc['state']})"}


def _watchdog_panel(wdf: dict) -> dict:
    """watchdog panel — phase-aware: legacy watchdog session + its state file
    while the shim exists; the mycore watchdog (process/state-file freshness)
    afterwards."""
    if SHIM_PRESENT:
        detail = _read_text(PROFILE / "logs/watchdog_state").strip() or "n/a"
        return {"id": "watchdog",
                "state": "up" if proc_alive("deploy/watchdog.sh") else "down",
                "detail": detail}
    return {"id": "watchdog", "state": wdf["state"],
            "detail": wdf.get("detail") or "n/a"}


def collect_status() -> dict:
    if SHIM_PRESENT:
        mem = PROFILE / "memories/MEMORY.md"
        usr = PROFILE / "memories/USER.md"
    else:
        # Post-swap curated memory lives in the body-layer overlay (the profile
        # copy dies with the wiring); car F: per-profile body/memory when a
        # profile is active, same budgets, honest 0 when absent.
        mem, usr = profile_paths.memory_slots(REPO)
    cfg_bits = read_config_bits()
    svc = mycore_service_facts()
    wdf = mycore_watchdog_facts()
    tg_panel: dict = _telegram_panel(svc)
    panels = [
        _kernel_panel(svc),
        _gateway_panel(svc),
        _watchdog_panel(wdf),
        _model_panel(cfg_bits),
        tg_panel,
    ]
    # When the chat service is not provisioned (no bot token / allowlist),
    # the "unknown" Telegram row is a consequence, not a separate unknown:
    # label it honestly so the advisory reasons name the real cause.
    if svc.get("state") == "pending(fail-closed)":
        for p in panels:
            if p.get("id") == "telegram":
                p["state"] = "down"
                p["detail"] = ("chat service not configured ("
                               + str(svc.get("pending_reason") or "fail-closed")
                               + ")")[:240]
    # Probe hysteresis: the channel endpoint stalls 5-15s in maintenance windows
    # (observed 2026-10-17: direct probes 30/30 OK while the console saw blips).
    # A panel must fail TWO consecutive polls before it flips down/unknown, so
    # brief stalls don't spam URGENT transitions; recoveries apply immediately.
    # The raw probe value stays visible in `probe` when it differs.
    for p in panels:
        pid, raw = p["id"], p["state"]
        fails = (_RAW_FAILS.get(pid, 0) + 1) if raw != "up" else 0
        _RAW_FAILS[pid] = fails
        effective = _EFFECTIVE.get(pid)
        if raw == "up" or fails >= 2 or effective is None:
            _EFFECTIVE[pid] = raw
        if p["state"] != _EFFECTIVE[pid]:
            p["probe"] = p["state"]
        p["state"] = _EFFECTIVE[pid]
    note_transitions(panels)
    sysfacts = system_facts()
    reasons = [f"{p['id']}: {p['state']}" for p in panels if p["state"] == "down"]
    level = "urgent" if reasons else "info"
    soft = [f"{p['id']}: {p['state']}" for p in panels if p["state"] == "unknown"]
    if soft:
        level = "warn"
        reasons = soft
    return {
        "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": VERSION,
        # Car F: active profile name ("" = default profile = pre-car-F paths);
        # a bare noun, rendered verbatim by the console — no locale key.
        "profile": profile_paths.profile_name(),
        # Car HUB-10: same language fact as /api/health, for the full window
        # (which polls this doc rather than health).
        "language": str(load_settings().get("language") or ""),
        "panels": panels,
        "advisory": {"level": level, "reasons": reasons},
        "system": sysfacts,
        "mycore": {"service": svc, "watchdog": wdf},
        # Wave 3 (X6): failover health/cooling — tri-state healthy, in-process
        # scope, zero key material (see collect_modeltier).
        "modeltier": collect_modeltier(),
        "memory": {
            "curated_chars": len(mem.read_text()) if mem.exists() else 0,
            "curated_limit": 2200,
            "user_chars": len(usr.read_text()) if usr.exists() else 0,
            "user_limit": 1375,
        },
        "config": cfg_bits,
        # Car 7 (D11 tail surface): one-glance state, merged into the EXISTING
        # Overview (no second switchboard). `state` is derived, never
        # guessed: paused > budget-blocked > a turn in flight > idle.
        "tail": tail_state(),
    }


# ------------------------------------------------- car 7: control / tail ---
# Console-side in-process turn counter (this process only — the TG leg's
# turns are reported from its own log, honestly labeled).
_active_lock = threading.Lock()
_active_turns = [0]
_console_turn_lock = threading.Lock()
_console_turns: dict[str, threading.Event] = {}


def register_console_turn(turn_id: str, cancel: threading.Event) -> None:
    with _console_turn_lock:
        _console_turns[turn_id] = cancel


def finish_console_turn(turn_id: str) -> None:
    with _console_turn_lock:
        _console_turns.pop(turn_id, None)


def chat_turn_audit_line(**kw) -> str:
    """One stderr line per console turn — the trace a rare misbehaviour needs.

    Car A-2 stress finding D-12: one turn in a dense barrage answered the
    PREVIOUS turn's question and never did its own task. The transcript alone
    could not say which internal shape produced it (how many messages, how
    much of the context was folded, which model, what stopped it), and the
    audit did not reproduce it in 19 controlled trials. This line makes the
    next occurrence diagnosable without changing any behaviour: counts, the
    fold count, the stop reason and a SHORT HASH of the task text — never the
    text itself, never a credential, never a reply body.

    Keys (all optional so a caller can log a partial turn):
      turn_id model msgs wire_chars last_user_chars image folds iters tools
      stop reply_chars task8 rows
    """
    order = ("turn_id", "model", "msgs", "wire_chars", "last_user_chars",
             "image", "folds", "iters", "tools", "stop", "reply_chars",
             "task8", "rows")
    parts = ["chat turn"]
    for key in order:
        if key not in kw or kw[key] is None:
            continue
        parts.append(f"{key}={kw[key]}")
    return " ".join(parts) + "\n"


def task_fingerprint(text) -> str:
    """8 hex chars identifying one task text for the audit line (D-12).
    A digest, never the text: the session file keeps the words, the log only
    needs to say 'this turn asked the same thing as THAT row'."""
    if not isinstance(text, str) or not text:
        return "-"
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:8]


def stop_console_turn() -> bool:
    with _console_turn_lock:
        active = list(_console_turns.values())
    if not active:
        return False
    for cancel in active:
        cancel.set()
    return True


def _bump_active_turn(delta: int) -> None:
    with _active_lock:
        _active_turns[0] = max(0, _active_turns[0] + delta)


def _service_turn_working() -> bool:
    """True when the mycore service log shows a pipeline TURN_START with no
    later TURN_END/TURN_CRASH — a TG/voice/channel turn is in flight.
    Absent/unparseable log = False (honest: unknown reads as not-working,
    the panel state stays the authority for process health)."""
    lines = _tail_text(MYCORE_SERVICE_LOG, 32768).splitlines()
    last_start = ""
    last_end = ""
    for line in lines:
        m = SERVICE_LINE_RE.match(line)
        if not m:
            continue
        code = m.group(2).upper()
        if code == "TURN_START":
            last_start = m.group(1)
        elif code in ("TURN_END", "TURN_CRASH"):
            last_end = m.group(1)
    return bool(last_start) and last_start > last_end


DEFAULT_MODEL_BASE = "http://127.0.0.1:3460/v1"
BRAIN_PROBE_TTL = 60.0
_presence_lock = threading.Lock()
_brain_cache: dict = {"ts": 0.0, "value": None}


def brain_facts() -> bool:
    """True when a brain is pointed at — ONE rule, two readers.

    Car A-6: `GET /api/journey` (stage L1) and `GET /api/companion` (the
    `brain` fact) must never disagree about whether this install can talk,
    so the rule lives here: a filled MODEL_API_KEY, a non-default endpoint,
    or a 200 from the shipped KEYLESS loopback gateway (`/models`, 2 s cap,
    loopback only). The probe result is cached for 60 s — presence polls
    every 20 s and a status surface must not dial the model on every tick.
    Never raises; an unreachable gateway is honestly "no brain yet".
    """
    now = time.time()
    with _presence_lock:
        cached = _brain_cache["value"]
        if cached is not None and now - float(_brain_cache["ts"]) < BRAIN_PROBE_TTL:
            return bool(cached)
    try:
        base = str((load_settings().get("mycore") or {}).get("base_url")
                   or DEFAULT_MODEL_BASE)
    except Exception:  # noqa: BLE001 — unreadable settings = nothing configured
        base = DEFAULT_MODEL_BASE
    ok = bool(read_env_slot("MODEL_API_KEY")) or base != DEFAULT_MODEL_BASE
    if not ok:
        try:
            with urllib.request.urlopen(
                    base.rstrip("/") + "/models", timeout=2) as _r:
                ok = _r.status == 200
        except Exception:  # noqa: BLE001 — unreachable = honestly pending
            ok = False
    with _presence_lock:
        _brain_cache["ts"], _brain_cache["value"] = now, ok
    return ok


def tail_state() -> dict:
    """The tail row: state/reason/since + the honest working flags."""
    st = leash.read_state()
    with _active_lock:
        console_turns = _active_turns[0]
    status = {"state": "idle", "reason": "", "since": 0.0,
              "console_turns": console_turns,
              "service_turn": _service_turn_working()}
    if st.get("paused"):
        status.update(state="paused", reason=str(st.get("reason") or ""),
                      since=float(st.get("since") or 0.0))
        return status
    # budget block (only consulted when a cap is set — free otherwise)
    code, _ctx = _budget_code()
    if code:
        status.update(state="blocked", reason=code)
        return status
    if console_turns > 0 or status["service_turn"]:
        status["state"] = "working"
    return status


def _budget_code() -> tuple[str, dict]:
    """(code, ctx) for TODAY's budget gate without re-reading the pause flag:
    "" = allowed, else budget_usd | budget_tokens."""
    status = leash.budget_status(load_settings())
    limits = status["limits"]
    if limits["usd_day"] > 0 and status["usd"]["state"] == "over":
        return "budget_usd", {"used": status["usd"].get("used"),
                               "limit": status["usd"].get("limit")}
    if limits["token_day"] > 0 and status["tokens"]["state"] == "over":
        return "budget_tokens", {"used": status["tokens"].get("used"),
                                  "limit": status["tokens"].get("limit")}
    return "", {}


def _chat_cap_labels() -> dict:
    """hash -> the console's OWN name for the object (car B-3).

    The counter stores hashes only (zero-echo); the CONTROL table labels a
    row solely when the console ALREADY shows that object — the session list
    (tg chats), the scheduler (cron jobs) and the two shared buckets. An
    unmapped hash renders as `chat <8 hex>` in `leash.chat_status`, never a
    fabricated id."""
    labels = {chatbudget.hash_key("console"): "console",
              chatbudget.hash_key("bg"): "bg"}
    try:
        for path in chat_sessions_dir().glob("*.jsonl"):
            sid = path.stem
            if sid == CHAT_SESSION_NAME:
                continue
            labels[chatbudget.hash_key(f"tg:{sid}")] = f"tg {sid}"
    except OSError:
        pass
    try:
        from mycore import scheduler as _sched
        for job in _sched.load_jobs(_sched.default_jobs_path()) or []:
            jid = str(job.get("id") or "")
            if jid:
                labels[chatbudget.hash_key(f"cron:{jid}")] = f"cron {jid}"
    except Exception:  # noqa: BLE001 — labels are cosmetic, never fatal
        pass
    return labels


def collect_control() -> dict:
    """GET /api/control — the leash read face: pause state + budget status
    + what a NEW turn would answer right now. No secrets (numbers only)."""
    st = leash.read_state()
    settings = load_settings()
    budget = leash.budget_status(settings)
    _ok, code, ctx = leash.gate(settings)
    return {
        "paused": bool(st.get("paused")),
        "reason": str(st.get("reason") or ""),
        "since": float(st.get("since") or 0.0),
        "stop_seq": int(st.get("stop_seq") or 0),
        "budget": budget,
        # Car B-3: the per-chat cap + today's rows (hashes mapped to the
        # console's own names; nothing here leaves the machine).
        "chat_caps": leash.chat_status(settings, _chat_cap_labels()),
        "gate": {"allowed": not code, "code": code,
                 "detail": leash.block_detail(code, ctx) if code else ""},
        "tail_state": tail_state().get("state", "idle"),
        "day": "utc",
    }


# ------------------------------------------------------------------ usage ----
# Cost/usage data source: local channel metrics endpoint (Prometheus text),
# pricing numbers from the channel config (read-only), and today's request log.
# All sources are loopback/read-only personal infrastructure; the panel degrades
# honestly to "unavailable" when a source is unreachable.

_usage_lock = threading.Lock()
_usage_cache: dict = {"ts": 0.0, "data": None}
USAGE_TTL = 20.0

# ---- display currency / FX (owner 2026-10-18: default $, backend-switchable) --
# Costs are computed in source CNY (pricing config). The display conversion:
#   currency=USD (default) -> auto FX from the free open.er-api.com endpoint
#   (daily update, no key; 6h cache / 5min negative cache), overridable by
#   manual `fx_rate` (CNY per 1 display unit), and honestly marked
#   source="unavailable" (frontend shows unknown cost) when both fail.
_fx_lock = threading.Lock()
_fx_cache: dict = {"ts": 0.0, "data": None}
FX_TTL = 6 * 3600.0
FX_ERR_TTL = 300.0


def display_fx(settings: dict) -> dict:
    cur = settings.get("currency") if settings.get("currency") in CURRENCY_SYM else "USD"
    try:
        manual = float(settings.get("fx_rate") or 0)
    except (TypeError, ValueError):
        manual = 0.0
    out = {"currency": cur, "symbol": CURRENCY_SYM[cur],
           "rate_cny_per_unit": None, "source": "unavailable",
           "updated": None, "src_currency": "CNY"}
    if cur == "CNY":
        out.update(rate_cny_per_unit=1.0, source="native")
        return out
    if manual > 0:
        out.update(rate_cny_per_unit=round(manual, 6), source="manual")
        return out
    now = time.time()
    with _fx_lock:
        if (_fx_cache["data"] is not None
                and _fx_cache["data"].get("currency") == cur
                and now - _fx_cache["ts"] < (
                FX_TTL if _fx_cache["data"].get("rate_cny_per_unit") else FX_ERR_TTL)):
            cached = dict(_fx_cache["data"])
            cached["currency"], cached["symbol"] = cur, CURRENCY_SYM[cur]
            return cached
        data = dict(out)
        try:
            url = f"https://open.er-api.com/v6/latest/{cur}"
            with urllib.request.urlopen(url, timeout=8) as r:
                doc = json.loads(r.read().decode())
            rate = float((doc.get("rates") or {}).get("CNY") or 0)
            if doc.get("result") == "success" and rate > 0:
                data.update(rate_cny_per_unit=round(rate, 6), source="auto",
                            updated=doc.get("time_last_update_utc"))
        except Exception as e:  # noqa: BLE001 — honest degradation, never fake
            data["error"] = type(e).__name__
        _fx_cache["ts"], _fx_cache["data"] = now, data
        return dict(data)


def _load_pricing(path: str) -> dict:
    """Extract only the pricing numbers from the channel config (nothing else)."""
    base = {"available": False, "input_per_1m": 0.0, "output_per_1m": 0.0, "bytes_per_token": 3,
            "currency": "CNY"}
    if not path:
        return base
    try:
        cfg = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return base
    if not isinstance(cfg, dict):
        return base
    prices = cfg.get("prices") if isinstance(cfg.get("prices"), dict) else {}
    try:
        pin = float(prices.get("inputPer1M") or 0)
        pout = float(prices.get("outputPer1M") or 0)
        bpt = float(cfg.get("bytesPerToken") or 3)
    except (TypeError, ValueError):
        return base
    if bpt <= 0 or bpt > 100:
        bpt = 3
    return {"available": True, "input_per_1m": pin, "output_per_1m": pout,
            "bytes_per_token": bpt, "currency": "CNY"}


def _parse_metrics(text: str) -> dict:
    agg = {"keys_active": None, "accounts_total": None, "queue_depth": None,
           "requests_total": 0, "input_bytes": 0, "output_bytes": 0, "health": []}
    for line in text.splitlines():
        if not line or line[0] == "#":
            continue
        m = re.match(r"^([a-zA-Z_:][\w:]*)(\{[^}]*\})?\s+([-+0-9.eE]+)$", line)
        if not m:
            continue
        name, labels, val = m.group(1), m.group(2) or "", float(m.group(3))
        if name == "codex_proxy_keys_active":
            agg["keys_active"] = int(val)
        elif name == "codex_proxy_accounts_total":
            agg["accounts_total"] = int(val)
        elif name == "codex_proxy_queue_depth":
            agg["queue_depth"] = int(val)
        elif name == "codex_proxy_key_requests_total":
            agg["requests_total"] += int(val)
        elif name == "codex_proxy_key_bytes_total":
            if 'type="input"' in labels:
                agg["input_bytes"] += int(val)
            elif 'type="output"' in labels:
                agg["output_bytes"] += int(val)
        elif name == "codex_proxy_key_health_score":
            agg["health"].append(val)
    return agg


def _aggregate_file(path: Path) -> dict | None:
    """Aggregate one day's request log (bytes/duration/status/model mix)."""
    if not path.is_file():
        return None
    req = err = in_b = out_b = dur = 0
    models: dict[str, int] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(doc, dict):
                    continue
                req += 1
                status = doc.get("status")
                if isinstance(status, int) and status >= 400:
                    err += 1
                in_b += int(doc.get("inputBytes") or 0)
                out_b += int(doc.get("outputBytes") or 0)
                dur += int(doc.get("duration") or 0)
                model = str(doc.get("reqModel") or "unknown")
                models[model] = models.get(model, 0) + 1
    except OSError:
        return None
    top = sorted(models.items(), key=lambda kv: kv[1], reverse=True)[:3]
    return {"requests": req, "errors": err, "input_bytes": in_b, "output_bytes": out_b,
            "avg_ms": (dur // req) if req else 0,
            "top_models": [{"model": name, "requests": n} for name, n in top]}


def _aggregate_daily(log_dir: str) -> dict | None:
    """Aggregate today's request log (local date, per rotation naming)."""
    if not log_dir:
        return None
    return _aggregate_file(Path(log_dir) / f"{time.strftime('%Y-%m-%d')}.jsonl")


def _cost_reference(log_dir: str, bpt: float, pricing: dict) -> dict | None:
    """7-day cost baseline (days before today) — honest denominator for the
    console's energy metaphor; None when pricing or history is unavailable."""
    if not log_dir or not pricing.get("available") or not bpt:
        return None
    today_name = f"{time.strftime('%Y-%m-%d')}.jsonl"
    try:
        files = sorted(p for p in Path(log_dir).glob("*.jsonl") if p.name != today_name)
    except OSError:
        return None
    costs: list[float] = []
    for path in files[-7:]:
        agg = _aggregate_file(path)
        if not agg:
            continue
        in_t = _tokens(agg["input_bytes"], bpt)
        out_t = _tokens(agg["output_bytes"], bpt)
        costs.append(round(in_t / 1e6 * pricing["input_per_1m"] +
                           out_t / 1e6 * pricing["output_per_1m"], 4))
    if not costs:
        return None
    return {"days": len(costs),
            "avg_cost": round(sum(costs) / len(costs), 4),
            "max_cost": round(max(costs), 4)}


def _tokens(byte_count: int, bpt: float) -> int:
    return int(byte_count / bpt) if bpt else 0


def _usage_scope(cfg: dict) -> dict:
    """WHERE the usage figures come from, stated instead of implied.

    Car A-2 stress finding D-09: this panel reads the configured model
    gateway's own accounting (settings usage.metrics_url + usage.log_dir).
    On a machine that shares one gateway between several agents — the
    owner's box runs more than one — those counters include traffic that is
    NOT this product's, and the console header presented the sum as "today".
    The numbers stay exactly as they are (they are the gateway's truth); the
    payload now names the scope so the UI can label it.

    `self`      the counters come from this profile's own meter only.
    `gateway`   a loopback gateway URL or a log dir is configured: the
                figures cover everything that gateway served.
    """
    metrics_url = str(cfg.get("metrics_url", "") or "")
    log_dir = str(cfg.get("log_dir", "") or "")
    if not metrics_url and not log_dir:
        return {"scope": "self",
                "note": "no gateway source configured"}
    return {"scope": "gateway",
            "note": "figures from the configured model gateway; on a shared "
                    "gateway they include every client it served"}


def collect_usage(settings: dict) -> dict:
    now = time.time()
    with _usage_lock:
        if _usage_cache["data"] is not None and now - _usage_cache["ts"] < USAGE_TTL:
            return dict(_usage_cache["data"], display=display_fx(settings))
        cfg = settings.get("usage") if isinstance(settings.get("usage"), dict) else {}
        pricing = _load_pricing(cfg.get("pricing_config", "") or "")
        bpt = pricing["bytes_per_token"]
        metrics_url = cfg.get("metrics_url", "") or ""
        metrics_text = fetch_text(metrics_url) if metrics_url and _is_loopback_http(metrics_url) else None
        pool = None
        if metrics_text:
            raw = _parse_metrics(metrics_text)
            health = raw["health"]
            pool = {
                "keys_active": raw["keys_active"],
                "accounts_total": raw["accounts_total"],
                "queue_depth": raw["queue_depth"],
                "requests_total": raw["requests_total"],
                "input_tokens": _tokens(raw["input_bytes"], bpt),
                "output_tokens": _tokens(raw["output_bytes"], bpt),
                "health_min": round(min(health), 1) if health else None,
                "health_avg": round(sum(health) / len(health), 1) if health else None,
            }
        today_raw = _aggregate_daily(cfg.get("log_dir", "") or "")
        daily_name = f"{time.strftime('%Y-%m-%d')}.jsonl" if today_raw else None
        today = None
        if today_raw:
            in_t = _tokens(today_raw["input_bytes"], bpt)
            out_t = _tokens(today_raw["output_bytes"], bpt)
            cost = round(in_t / 1e6 * pricing["input_per_1m"] + out_t / 1e6 * pricing["output_per_1m"], 4)
            today = dict(today_raw, input_tokens=in_t, output_tokens=out_t,
                         cost=cost if pricing["available"] else None)
        data = {
            "available": pool is not None or today is not None,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sources": {"metrics": metrics_url if pool else None, "daily_log": daily_name},
            "scope": _usage_scope(cfg),
            "pricing": pricing,
            "display": display_fx(settings),
            "today": today,
            "reference": _cost_reference(cfg.get("log_dir", "") or "", bpt, pricing),
            "pool": pool,
        }
        _usage_cache["ts"], _usage_cache["data"] = now, data
        return data


# C2 B-1: GET /api/usage/self?from=&to= — an explicit UTC-day range. Both
# params travel together or neither; the grammar is validated HERE so one
# place answers 400 for the HTTP face and the in-process callers alike.
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def usage_range_error(frm: str, to: str) -> str:
    """Empty string when the request carries no range (the historical
    7-day window), otherwise the honest reason this range must be refused.
    Reasons are plain facts, never a suggestion: a half-sent pair, a
    malformed day, an impossible date (2026-02-30) and an inverted order
    are all refused, never silently defaulted into a window the caller
    did not ask for."""
    if not frm and not to:
        return ""
    if not frm or not to:
        return "from and to must be sent together"
    for name, val in (("from", frm), ("to", to)):
        if not _DAY_RE.match(val):
            return f"{name} must be YYYY-MM-DD"
        try:
            datetime.strptime(val, "%Y-%m-%d")
        except ValueError:
            return f"{name} is not a real date"
    if frm > to:                       # ISO day strings compare chronologically
        return "from must not be after to"
    return ""


def collect_usage_self(from_day: str | None = None,
                       to_day: str | None = None) -> dict:
    """GET /api/usage/self (v0.5.55) — the SELF-METERED panel: rows the
    mycore meter wrote for chat attempts in this profile (last 7 days), plus
    a CNY cost from settings usage.model_pricing.

    C2 B-1: `from_day`/`to_day` (UTC YYYY-MM-DD, both or neither) narrow the
    window to an arbitrary range; omitting both keeps the historical 7-day
    behaviour byte-for-byte. An invalid range returns {ok:false, error} and
    the route maps it to 400. A span beyond the meter's retention answers
    clamped:true (the panel says the window was trimmed, never pretends).

    Independent of the external metrics source the legacy /api/usage reads,
    so an end user without that infrastructure still sees real numbers.
    Degradations stay honest: inactive meter -> available:false; a model
    with no configured price -> cost null + listed unpriced (never 0);
    display currency conversion reuses the FX machinery of /api/usage."""
    bad = usage_range_error(from_day or "", to_day or "")
    if bad:
        return {"ok": False, "error": bad}
    ranged = bool(from_day and to_day)
    settings = load_settings()
    usage = (model_meter.read_range(from_day, to_day) if ranged
             else model_meter.read())
    out: dict = {"available": False}
    if not usage.get("available"):
        return {**out, "reason": usage.get("reason") or "inactive"}
    pricing = (settings.get("usage") or {}).get("model_pricing")
    pricing = pricing if isinstance(pricing, dict) else {}
    cost = model_meter.estimate_cost(usage, pricing)
    # car B (mass-market 5.3): a cost-transparency block for THIS month,
    # read from the SAME local meter (no new telemetry, no network). The
    # window is month-to-date in UTC: 1..31 daily files, still bounded by
    # the meter's RETENTION_DAYS. Pricing degradations stay honest: an
    # unconfigured price table -> total_cny null, never 0.
    _now = datetime.now(timezone.utc)
    _mread = model_meter.read(days=_now.day)
    _mcost = model_meter.estimate_cost(_mread, pricing)
    month = {
        "days": _now.day,
        "requests": _mread.get("requests", 0),
        "ok": _mread.get("ok", 0),
        "fail": _mread.get("fail", 0),
        "in_tokens": _mread.get("in_tokens", 0),
        "out_tokens": _mread.get("out_tokens", 0),
        "total_cny": _mcost["total_cny"],
        "unpriced": _mcost["unpriced"],
    }
    out.update({
        "available": True,
        "window_days": usage.get("days") or [],
        "files": usage.get("files", 0),
        "truncated": bool(usage.get("truncated")),
        "requests": usage.get("requests", 0),
        "ok": usage.get("ok", 0),
        "fail": usage.get("fail", 0),
        "in_tokens": usage.get("in_tokens", 0),
        "out_tokens": usage.get("out_tokens", 0),
        # G4 (prompt-cache lifecycle): the provider-reported cache reads only.
        # null while no row carried a count — silence is never a fabricated 0.
        "cached_tokens": usage.get("cached"),
        # car 5-D7 item 3: the measured prompt-cache hit rate (provider-reported
        # tokens only; null when nothing reported an input count OR a cache
        # count). Observation, not a goal — this gateway still sends no cache
        # directive of its own.
        "cached_ratio": usage.get("cached_ratio"),
        "no_usage": usage.get("no_usage", 0),
        "by_endpoint": usage.get("by_endpoint") or [],
        "by_model": usage.get("by_model") or [],
        "by_day": usage.get("by_day") or {},
        # C2 B-1: the window this answer covers. null = the default 7-day
        # face; {from,to,clamped} = an explicit range (clamped says the
        # retention window trimmed the ask).
        "range": ({"from": from_day, "to": to_day,
                   "clamped": bool(usage.get("clamped"))}
                  if ranged else None),
        "pricing": {"configured": bool(pricing),
                    "total_cny": cost["total_cny"],
                    "per_model": cost["per_model"],
                    "unpriced": cost["unpriced"]},
        "month": month,
        "display": display_fx(settings),
    })
    return out


# ----------------------------------------------------------------- events ----
# Sanitized stream for the live transcript: gateway/kernel log tails (module
# prefix dropped, credentials redacted, transitional product names normalized)
# plus state flips observed by this server. Raw logs remain authoritative.

_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+\S+")
_LOG_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+\s+(\w+)\s+[\w.]+:\s*(.*)$")


def sanitize_event_text(text: str) -> str:
    text = _TOKEN_RE.sub("[redacted]", text)
    text = _BEARER_RE.sub("Bearer [redacted]", text)
    if _BRAND_RE is not None:
        text = _BRAND_RE.sub("kernel", text)
    return text.strip()[:200]


def _tail_text(path: Path, max_bytes: int = 65536) -> str:
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                fh.readline()  # drop the partial first line
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _log_events(path: Path, src: str, cap: int = 12) -> list[dict]:
    out: list[dict] = []
    for line in _tail_text(path).splitlines():
        m = _LOG_RE.match(line)
        if not m:
            continue
        ts_s, lvl, body = m.groups()
        try:
            ts = time.mktime(time.strptime(ts_s, "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            ts = time.time()
        level = {"INFO": "info", "WARNING": "warn", "ERROR": "urgent",
                 "CRITICAL": "urgent"}.get(lvl, "info")
        out.append(_event(level, src, body, ts))
    return out[-cap:]


def _service_events(path: Path, src: str = "service", cap: int = 8) -> list[dict]:
    """Events from the mycore service log (ISO-8601Z + LEVEL + body lines).
    Real timestamps; every body passes the sanitizer (tokens/bearer/brand
    redacted). Missing file -> no events, never an exception."""
    out: list[dict] = []
    for line in _tail_text(path).splitlines():
        m = SERVICE_LINE_RE.match(line)
        if not m:
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc).timestamp()
        except ValueError:
            ts = time.time()
        code = m.group(2).upper()
        body = line[m.end():].strip()
        out.append(_event(SERVICE_EVENT_LEVEL.get(code, "info"),
                          src, f"{code} {body}".strip(), ts,
                          code=f"service.{code.lower()}"))
    return out[-cap:]


def _wd_escalation_events() -> list[dict]:
    """Car 7 (D11 watch escalation): the journal the watchdog dual-writes
    (state file `escalations`) rendered as console events — the "which
    level / which attempt / why" chain with its REAL timestamp. Absent or
    unreadable journal = no events (honest absence, never a fabrication)."""
    try:
        doc = json.loads(MYCORE_WD_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    recs = doc.get("escalations") if isinstance(doc, dict) else None
    if not isinstance(recs, list):
        return []
    out: list[dict] = []
    for rec in recs[-8:]:
        if not isinstance(rec, dict):
            continue
        try:
            ts = float(rec.get("ts") or 0.0)
        except (TypeError, ValueError):
            continue
        level = rec.get("level")
        if not isinstance(level, int) or isinstance(level, bool):
            continue
        target = str(rec.get("target") or "?")[:32]
        attempt = rec.get("attempt")
        attempt = attempt if isinstance(attempt, int) \
            and not isinstance(attempt, bool) else 0
        reason = sanitize_event_text(str(rec.get("reason") or ""))
        # level -> event severity: 0 = clear/recovered, 1 = down, 2+ = escalate
        ev_level = "info" if level <= 0 else ("warn" if level == 1 else "urgent")
        out.append(_event(ev_level, "watchdog",
                          f"L{level} {target} attempt {attempt}: {reason}",
                          ts, code="wd.escalation"))
    return out


def _mycore_watchdog_events() -> list[dict]:
    """The last mycore watchdog line as one event; file mtime is its write
    time (older lines carry no timestamp in the log, so they are not shown
    as individually-timed events — honesty over fabricated ordering)."""
    try:
        mtime = MYCORE_WD_LOG.stat().st_mtime
    except OSError:
        return []
    lines = [ln for ln in _tail_text(MYCORE_WD_LOG, 16384).splitlines() if ln.strip()]
    if not lines:
        return []
    last = lines[-1]
    low = last.lower()
    if "recovered" in low or "-> up" in low:
        level = "info"
    elif "fail" in low or "is down" in low or "-> down" in low or "\U0001f534" in last:
        level = "urgent"
    elif "⚠" in last or "still down" in low:
        level = "warn"
    else:
        level = "info"
    return [_event(level, "mycore-watchdog", last, mtime, code="mycore.watchdog")]


def _skills_revoked() -> list[str]:
    block = load_settings().get("skills")
    raw = block.get("revoked") if isinstance(block, dict) else None
    return [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else []


def _skills_disabled() -> list[str]:
    """The owner's switch-off list (settings `skills.disabled`), only ever a
    list of slug strings. Fail-soft: absent/corrupt block -> [] so every
    mounted skill reports enabled."""
    block = load_settings().get("skills")
    if isinstance(block, dict) and isinstance(block.get("disabled"), list):
        return [str(s) for s in block["disabled"]]
    return []


def _skill_source_label(root: Path, learned_dir: Path | None) -> str:
    """Gallery badge for where a row was resolved from — the four values map
    1:1 onto skill_route's ladder (car H §3.2: what the gallery shows is what
    the router sees)."""
    if root == REPO / "overlay" / "skills":
        return "body"
    if root == SKILLS_INSTALLED_DIR:
        return "installed"
    if learned_dir is not None and root == learned_dir:
        return "learned"
    return "external"


def collect_skills() -> dict:
    """Skill gallery data: real SKILL.md records resolved from the SAME roots
    the router resolves (car H §3.2 — lib/skill_route.skill_roots is the one
    source of that order: flag/env/local dirs, profile learned, one-click
    installs, shipped overlay), plus the owner's per-skill `enabled` switch.
    No fake entries, ever."""
    roots = skill_route.skill_roots(None)
    disabled = set(_skills_disabled()) | set(_skills_revoked())
    revoked = set(_skills_revoked())
    learned_dir: Path | None = None
    if profile_paths.profile_name():
        learned_dir = profile_paths.skills_dir(REPO)
    skills: list[dict] = []
    seen: set[str] = set()
    for root in roots:
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            meta = child / "SKILL.md"
            if not meta.is_file():
                continue
            try:
                head = meta.read_text(errors="replace")[:4000]
            except OSError:
                continue
            name = child.name
            desc = ""
            in_fm = False
            for line in head.splitlines():
                s = line.strip()
                if s == "---":
                    in_fm = not in_fm
                    continue
                if in_fm:
                    m = re.match(r"^(name|description):\s*(.+)$", s)
                    if m and m.group(1) == "name":
                        name = m.group(2).strip().strip("'\"")[:60]
                    elif m and m.group(1) == "description":
                        desc = m.group(2).strip().strip("'\"")
            if not desc:  # fallback: first prose line after the frontmatter
                for line in head.splitlines():
                    s = line.strip()
                    if s and not s.startswith(("#", "-", ">", "|", "---")) and len(s) > 12:
                        desc = s
                        break
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            skills.append({
                "id": child.name,
                "name": name,
                "desc": desc[:240],
                "source": _skill_source_label(root, learned_dir),
                "enabled": child.name not in disabled,
                "revoked": child.name in revoked or key in revoked,
            })
    skills.sort(key=lambda s: s["name"].lower())
    return {"skills": skills, "count": len(skills),
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# ------------------------- official skills catalog (car 4, 0.5.47) --------
# GET /api/skills/remote pulls the published catalog. The design-book ladder
# (autonomous_ops_design.md 4.4) is fail-soft end to end: remote -> the copy
# shipped with this release -> an honest empty 200; a 5xx is impossible by
# construction. The two knobs below are env seams (operator/test overrides,
# read per request the way lib.profile_paths reads its own) — the shipped
# constant carries no credential of any kind.
SKILLS_REMOTE_URL = "https://aidog.im/skills/catalog.json"
SKILLS_COPY_FILE = REPO / "site" / "skills" / "catalog.json"
# Car H (§3.2): the one-click install surface. Packages = byte copies of the
# public L2 repo staged with this release (owner ruling Q1=A: install is a
# local file copy, zero network); the install dir is gitignored machine
# state. The slug regex is the catalog's own shape — a slug can never hold
# a separator, so there is no traversal path to sanitize.
SKILLS_PACKAGES_DIR = REPO / "site" / "skills" / "packages"
SKILLS_INSTALLED_DIR = REPO / "data" / "skills"
SKILL_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SKILLS_REMOTE_TIMEOUT = 5.0   # one outbound attempt, hard ceiling
SKILLS_REMOTE_TTL = 60.0      # in-process reuse window (no stampede)
_skills_lock = threading.Lock()
_skills_cache: dict = {"ts": 0.0, "key": None, "data": None}


def _skill_rows(doc) -> list[dict]:
    """Project a catalog document onto the fixed seven-field schema
    (slug/name/category/description/version/requires/install_status).
    Non-object entries and entries without slug+name are dropped (partial
    success); unknown keys never pass through, so neither source can smuggle
    a local path, an internal id or a credential into the payload."""
    if not isinstance(doc, dict) or not isinstance(doc.get("skills"), list):
        return []
    rows: list[dict] = []
    for entry in doc["skills"]:
        if not isinstance(entry, dict):
            continue
        slug = str(entry.get("slug") or "").strip()
        name = str(entry.get("name") or "").strip()
        if not slug or not name:
            continue
        requires = entry.get("requires")
        rows.append({
            "slug": slug,
            "name": name,
            "category": str(entry.get("category") or ""),
            "description": str(entry.get("description") or ""),
            "version": str(entry.get("version") or ""),
            "requires": [str(r) for r in requires]
                        if isinstance(requires, list) else [],
            "install_status": str(entry.get("install_status") or ""),
        })
    return rows


def _availability_sources(*, refresh: bool = False
                          ) -> tuple[set[str], set[str], set[str]]:
    """Car 5 (0.5.48): the three capability sources a `requires` entry is
    checked against, all name-only:
      1) tools  — the registry SNAPSHOT (tools_off applied), the same source
                  GET /api/capabilities reports in `tools` (P1-5: the live
                  build, i.e. the MCP attach handshake, only on a Bearer
                  refresh or a cold start);
      2) slots  — credential-slot PRESENCE from secrets.env (the value is
                  read for presence and dropped; nothing serializes);
      3) routes — channel routes that report `configured`.
    A registry failure yields an empty tool set: nothing can then be
    confirmed, so tool requirements honestly land in `missing`."""
    tools, _note, _state = registry_snapshot(refresh=refresh)
    names = {str(t.get("name", "")) for t in tools if isinstance(t, dict)}
    names.discard("")
    slots = set(SECRET_SLOTS) | set(SECRET_PRESENCE_ONLY)
    present = {name for name in slots if read_env_slot(name)}
    routes = set(channel_routes())
    rows = collect_channels().get("channels")
    rows = rows if isinstance(rows, list) else []
    configured = {str(r.get("name")) for r in rows
                  if isinstance(r, dict) and r.get("configured")
                  and r.get("name")}
    return names, present, configured & routes


def _with_availability(rows: list[dict], *, refresh: bool = False
                       ) -> list[dict]:
    """Project every catalog row with `available: bool` + `missing: [..]`.

    Classification of one `requires` entry (three classes, in order):
      * a KNOWN CREDENTIAL SLOT -> ok iff that slot is set (presence only);
      * a KNOWN CHANNEL ROUTE   -> ok iff that route reports `configured`;
      * a LIVE TOOL NAME        -> ok (the registry already answers);
      * anything else           -> `missing` (honest: never guessed).
    `available` is simply `not missing`; the seven catalog fields stay
    untouched, so the static site copy (seven fields) and this projection
    remain self-consistent: projection = static + these two computed fields.
    The input rows are never mutated (the fail-soft cache owns them)."""
    tools, present, routes = _availability_sources(refresh=refresh)
    known_slots = set(SECRET_SLOTS) | set(SECRET_PRESENCE_ONLY)
    known_routes = set(channel_routes())
    out: list[dict] = []
    for row in rows:
        missing: list[str] = []
        for req in row.get("requires") or []:
            if req in known_slots:
                if req not in present:
                    missing.append(req)
            elif req in known_routes:
                if req not in routes:
                    missing.append(req)
            elif req in tools:
                continue
            else:
                missing.append(req)   # unknown requirement: unavailable
        new = dict(row)
        new["available"] = not missing
        new["missing"] = missing
        out.append(new)
    return out


def collect_skills_remote(*, refresh: bool = False) -> dict:
    """GET /api/skills/remote — the official skills catalog (car 4, 0.5.47).

    Read, loopback, no auth (same contract as GET /api/mission). Priority:
    1) the published catalog over HTTP (5s ceiling, one attempt); 2) the copy
    shipped with this release, honestly marked `source: "cache"`; 3) an
    empty `source: "unavailable"` payload. Never 5xx, never a hang: one
    in-process lock plus a 60s cache keyed by (url, copy path) allows at most
    one outbound fetch per minute per config, and concurrent callers wait out
    that single fetch instead of stacking their own.

    Car 5 (0.5.48): the two computed fields `available` / `missing` are
    projected OUTSIDE the cache on every request, so a slot that was just set
    (or cleared) reflects immediately while the fetch ladder keeps its 60s
    window. An `unavailable` payload carries an empty list — there is simply
    nothing to compute, and no availability claim is made."""
    data = _skills_remote_ladder()
    if not data.get("skills"):
        return data                       # fail-soft rung: no claim at all
    doc = dict(data)
    doc["skills"] = _with_availability(data["skills"], refresh=refresh)
    return doc


def _skills_remote_ladder() -> dict:
    """The fail-soft fetch ladder itself (cached payload, NO availability
    fields — see collect_skills_remote)."""
    url = (os.environ.get("AIDOG_SKILLS_CATALOG_URL") or "").strip() \
        or SKILLS_REMOTE_URL
    copy_file = Path((os.environ.get("AIDOG_SKILLS_CATALOG_FILE") or "").strip()
                     or SKILLS_COPY_FILE)
    now = time.time()
    key = (url, str(copy_file))
    with _skills_lock:
        cached = _skills_cache
        if (cached["data"] is not None and cached.get("key") == key
                and now - cached["ts"] < SKILLS_REMOTE_TTL):
            return cached["data"]
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        data: dict | None = None
        remote_err: str | None = None
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "aidog-console"})
            with urllib.request.urlopen(req,
                                         timeout=SKILLS_REMOTE_TIMEOUT) as resp:
                doc = json.loads(resp.read().decode("utf-8", "replace"))
            rows = _skill_rows(doc)
            if not rows:
                raise ValueError("remote catalog has no usable entries")
            data = {"source": "remote", "fetched_at": stamp,
                    "count": len(rows), "skills": rows}
        except Exception as e:  # noqa: BLE001 — offline degrades, never 500
            remote_err = type(e).__name__
        if data is None:  # fail-soft: the copy shipped with this release
            copy_err: str | None = None
            try:
                rows = _skill_rows(
                    json.loads(copy_file.read_text(encoding="utf-8")))
            except Exception as e:  # noqa: BLE001
                rows, copy_err = [], type(e).__name__
            if rows:
                data = {"source": "cache", "fetched_at": stamp,
                        "count": len(rows), "skills": rows}
            else:
                # reason only, no path and no URL: an honest type-name trio
                data = {"source": "unavailable", "fetched_at": stamp,
                        "count": 0, "skills": [],
                        "error": f"remote fetch failed ({remote_err}) and the "
                                 f"bundled copy is unusable ({copy_err})"}
        _skills_cache.update(ts=now, key=key, data=data)
        return data


# ------------------------------------------- community discussions feed ----
# Community view (product GitHub Discussions): the console reads the repo's
# discussion list ANONYMOUSLY (no token ever rides this request) and caches
# it module-wide for DISCUSSIONS_TTL so a browser reload never stacks
# upstream reads. Until the repo flips public GitHub answers 404/410 and the
# endpoint honestly reports `available:false` with a category-word `reason` —
# a designed state the UI renders as an honest card.
DISCUSSIONS_URL = "https://api.github.com/repos/AiDog-im/AiDog/discussions?per_page=20"
DISCUSSIONS_TTL = 600.0         # in-process reuse window (seconds)
DISCUSSIONS_TIMEOUT = 8.0       # one outbound attempt, hard ceiling
_discussions_lock = threading.Lock()
_discussions_cache: dict = {"ts": 0.0, "data": None, "last_fresh": 0.0}


def _discussion_rows(doc: object) -> list[dict]:
    """Map GitHub Discussions REST items to the console's six-field rows.
    Nested `category`/`user` objects degrade to "", a non-list payload maps
    to [], and only an https://github.com/ html_url survives as `url` (a
    tampered link degrades to "", which the UI renders as plain text).
    Callers filter BEFORE mapping (the upstream `?category=` param is
    ignored by GitHub — verified car F — so `collect_discussions` filters
    raw items by `category.slug` locally)."""
    out: list[dict] = []
    items = doc if isinstance(doc, list) else []
    for it in items[:20]:
        if not isinstance(it, dict):
            continue
        cat = it.get("category")
        if isinstance(cat, dict):
            cat = cat.get("name") or cat.get("slug") or ""
        user = it.get("user")
        author = user.get("login") if isinstance(user, dict) else (user or "")
        try:
            comments = int(it.get("comments") or 0)
        except (TypeError, ValueError):
            comments = 0
        num = it.get("number")
        url = str(it.get("html_url") or "")
        if not url.startswith("https://github.com/"):
            url = ""
        out.append({
            "number": num if isinstance(num, int) else None,
            "title": str(it.get("title") or ""),
            "category": str(cat or ""),
            "author": str(author or ""),
            "comments": max(0, comments),
            "updated_at": str(it.get("updated_at") or it.get("created_at") or ""),
            "url": url,
        })
    return out


def _fetch_discussions() -> dict:
    """One outbound GitHub read -> the UNFILTERED /api/discussions payload.
    Every failure path yields a category WORD (never a URL, never an
    exception string, never a credential), so the payload is always safe to
    render. Filtering by category happens in collect_discussions on the
    cached rows — one upstream fetch serves every filter."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    url = (os.environ.get("AIDOG_DISCUSSIONS_URL") or "").strip() \
        or DISCUSSIONS_URL                 # test seam, same ladder as skills
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "aidog-console",
            "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=DISCUSSIONS_TIMEOUT) as resp:
            doc = json.loads(resp.read().decode("utf-8", "replace"))
        if not isinstance(doc, list):
            raise ValueError("payload is not a list")
        return {"available": True, "discussions": _discussion_rows(doc),
                "checked_at": stamp, "_raw": doc}
    except urllib.error.HTTPError as e:
        code = getattr(e, "code", 0)
        reason = ("not_public_yet" if code in (401, 404) else
                  "not_enabled" if code == 410 else
                  "rate_limited" if code in (403, 429) else
                  "upstream_error")
        sys.stderr.write(f"discussions fetch failed code={code}\n")
    except Exception as e:  # noqa: BLE001 — offline degrades, never 500
        # ValueError here = a 200 whose body would not parse; URLError and
        # friends = transport. Both are logged as a type/code word only.
        reason = "upstream_error" if isinstance(e, ValueError) else "network"
        sys.stderr.write(f"discussions fetch failed err={type(e).__name__}\n")
    return {"available": False, "discussions": [], "checked_at": stamp,
            "reason": reason}


CAT_SLUG_MAX = 40


def _valid_cat_slug(category: str) -> bool:
    """GitHub's slug grammar: lowercase, digits, interior hyphens, 1..40."""
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", category))


def collect_discussions(fresh: bool = False, category: str = "",
                        *, privileged: bool = False) -> dict:
    """GET /api/discussions[?category=slug] — the product's GitHub
    Discussions (community panel). Read, loopback, no auth (same contract as
    GET /api/mission). One module fetch per DISCUSSIONS_TTL serves every
    category filter: the raw list is cached once and filtered locally by
    `category.slug` (GitHub ignores the upstream `?category=` param —
    verified car F, so local filtering is the only honest behavior). An
    invalid slug is a 400 BEFORE any network call; `?fresh=1` (the panel's
    refresh button) skips the cache — audit P2: only up to once per
    FRESH_MIN_INTERVAL for an anonymous caller (a valid Bearer is exempt);
    inside the window the cached rows come back with `stale: true` instead
    of another upstream read."""
    category = str(category or "").strip()
    if category and not _valid_cat_slug(category):
        return {"ok": False, "error": "validation failed",
                "details": ["category must be a slug like task-hall"]}
    now = time.time()
    stale = False
    with _discussions_lock:
        cached = _discussions_cache
        bust = False
        if fresh:
            last = float(cached.get("last_fresh") or 0.0)
            if privileged or cached["data"] is None \
                    or now - last >= FRESH_MIN_INTERVAL:
                bust = True
                cached["last_fresh"] = now
            else:
                stale = True
        if (not bust and cached["data"] is not None
                and now - cached["ts"] < DISCUSSIONS_TTL):
            data = cached["data"]
        else:
            data = _fetch_discussions()
            _discussions_cache.update(ts=time.time(), data=data)
    if category and data.get("available"):
        wanted = [it for it in (data.get("_raw") or [])
                  if isinstance(it, dict)
                  and isinstance(it.get("category"), dict)
                  and it["category"].get("slug") == category]
        out = {"available": True,
               "discussions": _discussion_rows(wanted),
               "checked_at": data.get("checked_at", "")}
        if stale:
            out["stale"] = True
        return out
    # the cached payload keeps its unmapped raw list for local filtering
    # (stripped before it leaves this module — `_raw` never reaches a client)
    out = {k: v for k, v in data.items() if k != "_raw"}
    if stale:
        out["stale"] = True
    return out


# ---------------------------------------- community writes & thread reads ---
# The READ faces below are loopback/no-auth like every other GET; the WRITE
# faces (create/comment) sit behind Bearer WEB_TOKEN. All four share
# mycore.community's classification: a failure is an HTTP status plus one
# category WORD (and, for the reads, an available:false payload) — never an
# exception string, never a URL, never a credential.
REPLIES_TTL = 60.0                # in-process thread-read reuse (seconds)
_replies_lock = threading.Lock()
_replies_cache: dict = {}         # number -> {ts, data}
# P2-⑨: the `?fresh=1` window of the THREAD face — one anonymous upstream
# hit per FRESH_MIN_INTERVAL per process (the same rule the list face and
# /api/version already run), guarded by the same lock as the cache.
# E-car P2-⑤: the window counts UPSTREAM HITS, not per-key cache misses —
# a cold number used to bypass it, so N fresh threads were N upstream
# reads. One slot per window, process-wide, whatever the key.
_replies_fresh: dict = {"last": 0.0}


def _community_status(reason: str) -> int:
    """CommunityError reason word -> HTTP status (the UI reads the word,
    the status only tells a retry from a fix-your-input)."""
    return {"bad_input": 400, "not_found": 404, "no_token": 409,
            "no_scope": 409, "busy": 429, "rate_limited": 429,
            "network": 502, "upstream_error": 502}.get(reason, 502)


def _community_error_payload(err) -> tuple[int, dict]:
    """mycore.community.CommunityError -> (status, body). `retry_s` rides
    the busy/rate_limited pair so the composer can countdown honestly."""
    payload: dict = {"ok": False, "reason": err.reason}
    if err.detail:
        payload["detail"] = err.detail
    if err.reason in ("busy", "rate_limited"):
        from mycore import community as _comm
        payload["retry_s"] = int(_comm.seconds_until_writable()) + 1
    return _community_status(err.reason), payload


def _reply_row(item: object) -> dict | None:
    """One GitHub comment -> the console's five-field reply row. Nested
    objects degrade to "", a bad html_url degrades to "" (the UI renders
    plain text then), and only str/int fields survive."""
    if not isinstance(item, dict):
        return None
    user = item.get("user")
    author = user.get("login") if isinstance(user, dict) else (user or "")
    url = str(item.get("html_url") or "")
    if not url.startswith("https://github.com/"):
        url = ""
    return {
        "id": str(item.get("id") or ""),
        "author": str(author or ""),
        "body": str(item.get("body") or "")[:4000],
        "created_at": str(item.get("created_at") or ""),
        "url": url,
    }


def collect_replies(number: object, fresh: bool = False, *,
                    privileged: bool = False) -> dict:
    """GET /api/discussions/replies?number=N — one thread's comments
    (anonymous REST read, 60s in-process cache, `?fresh=1` busts it). A bad
    number answers 400 here; an upstream failure answers the same honest
    available:false shape as the list face.

    Audit P2-⑨: `?fresh=1` is throttled exactly like the list face — an
    anonymous caller gets at most one upstream hit per FRESH_MIN_INTERVAL
    (a failure is cached too, so a broken upstream cannot turn the window
    into a flood), and inside the window the cached rows come back with an
    honest `stale: true`. A valid Bearer (the console's refresh button) is
    exempt.

    E-car P2-⑤: that window is now PROCESS-WIDE and counts every anonymous
    upstream attempt, cold or hot — a `?fresh=1` on a thread this process
    never fetched used to slip straight through ("cached is None"), and so
    did a burst of different numbers. Inside the window: the first
    anonymous miss spends the slot, every later anonymous request (cold
    number, hot force-refresh, concurrent) is served from the cache with
    `stale`/`throttled` marked, and with no cache at all it answers an
    honest empty payload marked the same way. A Bearer is exempt, so the
    console's own panel is never throttled; an anonymous read that runs
    outside the window behaves exactly as before."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        n = int(number)   # bool is an int subclass: reject it explicitly
        if isinstance(number, bool):
            raise TypeError
    except (TypeError, ValueError):
        return {"ok": False, "error": "validation failed",
                "details": ["number must be a positive integer"]}
    if n <= 0:
        return {"ok": False, "error": "validation failed",
                "details": ["number must be a positive integer"]}
    now = time.time()
    throttled = False
    with _replies_lock:
        cached = _replies_cache.get(n)
        bust = False
        # E-car P2-⑤: ANY request that would need the upstream spends the
        # window's single anonymous slot (a `?fresh=1` bust, a miss or an
        # expiry — cold numbers included); inside the window every
        # anonymous caller eats the cache instead.
        needs_upstream = fresh or cached is None \
            or now - cached["ts"] >= REPLIES_TTL
        if needs_upstream:
            last = float(_replies_fresh.get("last") or 0.0)
            if privileged or now - last >= FRESH_MIN_INTERVAL:
                _replies_fresh["last"] = now
                bust = True
            else:
                throttled = True
        if not bust:
            if cached is None:
                # Inside the window with nothing cached: an honest empty,
                # marked — never a second upstream attempt, never a fake
                # hit dressed as fresh data.
                return {"available": False, "number": n, "replies": [],
                        "reason": "throttled", "stale": True,
                        "throttled": True, "checked_at": stamp}
            data = dict(cached["data"])
            if throttled:
                data["stale"] = True
                data["throttled"] = True
            return data
    from mycore import community as _comm
    try:
        items = _comm.replies(n)
    except _comm.CommunityError as e:
        data = {"available": False, "number": n, "replies": [],
                "reason": e.reason, "checked_at": stamp}
    except Exception as e:  # noqa: BLE001 — offline degrades, never 500
        sys.stderr.write(f"replies fetch failed err={type(e).__name__}\n")
        data = {"available": False, "number": n, "replies": [],
                "reason": "network", "checked_at": stamp}
    else:
        rows = [r for r in (_reply_row(i) for i in items[:50]) if r]
        data = {"available": True, "number": n, "replies": rows,
                "checked_at": stamp}
    # Cache the OUTCOME either way (the list face does the same): within the
    # fresh window a failing upstream is answered from this record instead
    # of being retried on every anonymous `?fresh=1`.
    with _replies_lock:
        _replies_cache[n] = {"ts": time.time(), "data": dict(data)}
        while len(_replies_cache) > 20:      # bounded: threads are per-number
            _replies_cache.pop(next(iter(_replies_cache)))
    return data


def bust_replies_cache(number: object = None) -> None:
    """A successful reply invalidates that thread (called by the POST leg so
    the very next GET shows the new comment without waiting out the TTL)."""
    with _replies_lock:
        if number is None:
            _replies_cache.clear()
        else:
            try:
                _replies_cache.pop(int(number), None)
            except (TypeError, ValueError):
                pass


def collect_categories(fresh: bool = False) -> dict:
    """GET /api/discussions/categories — the post composer's category list.
    GraphQL needs the community token, so an unfilled slot is a DESIGN state:
    {available:false, reason:no_token} tells the UI exactly which slot to set.
    mycore.community caches the node ids for 10 minutes."""
    from mycore import community as _comm
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        items = _comm.categories(force=fresh)
    except _comm.CommunityError as e:
        return {"available": False, "categories": [], "reason": e.reason,
                "checked_at": stamp}
    except Exception as e:  # noqa: BLE001 — never 500 on a read face
        sys.stderr.write(f"categories fetch failed err={type(e).__name__}\n")
        return {"available": False, "categories": [], "reason": "network",
                "checked_at": stamp}
    return {"available": True,
            "categories": [{"id": c["id"], "name": c["name"],
                            "slug": c["slug"]} for c in items],
            "checked_at": stamp}


def bust_discussions_cache() -> None:
    """A successful create invalidates the 600s list cache so the panel's
    next GET (with or without ?fresh=1) shows the new discussion."""
    with _discussions_lock:
        _discussions_cache.update(ts=0.0, data=None)


# ------------------------------------------- credential-slot verification ---
# Two check levels, in one table so `verify` stays one honest code path:
#   * FORMAT — a conservative shape rule. Only rules we are sure about are
#     listed; every other slot falls back to the generic single-line rule
#     (copy-paste accidents: trailing spaces, a stray quote, a split line).
#     The expectation text is what ships to the UI — the VALUE never is.
#   * LIVE — a real remote probe with a 5s ceiling, for the four slots whose
#     usability GitHub/Telegram/OpenAI-compatible endpoints can prove.
SLOT_VERIFY_RULES: dict[str, tuple[str, str]] = {
    "WEB_TOKEN": (r"^\S{16,}$", "at least 16 chars, no spaces"),
    "MODEL_API_KEY": (r"^\S{8,}$", "at least 8 chars, no spaces"),
    "MYCORE_TG_TOKEN": (r"^\d{4,}:[A-Za-z0-9_-]{20,}$",
                         "bot token form 123456789:AA..."),
    "AIDOG_TG_ALLOWED_USERS": (r"^\d+(,\d+)*$",
                                "numeric ids, comma-separated"),
    "AIDOG_GH_PAT": (r"^\S{20,}$", "at least 20 chars, no spaces"),
    "CLOUDFLARE_API_TOKEN": (r"^\S{16,}$", "at least 16 chars, no spaces"),
    "GITHUB_TOKEN": (r"^\S{20,}$", "at least 20 chars, no spaces"),
    "AIDOG_COMMUNITY_PAT": (r"^\S{20,}$", "at least 20 chars, no spaces"),
    "MYCORE_WD_CHAT": (r"^-?\d{5,20}$", "a numeric Telegram chat id"),
    "CHANNEL_DINGTALK_WEBHOOK": (r"^https://\S+$", "an https:// webhook URL"),
}
VERIFY_TIMEOUT = 5.0             # one live probe, hard ceiling


def _verify_format(name: str, value: str) -> dict:
    """Shape check for one stored value -> {ok, reason, detail}. Never
    echoes the value; the detail names the EXPECTATION instead."""
    if value != value.strip():
        return {"ok": False, "reason": "bad_format",
                "detail": "value has leading or trailing whitespace — "
                          "retype it without spaces at the edges"}
    if any(ord(ch) < 32 or ch == 127 for ch in value):
        return {"ok": False, "reason": "bad_format",
                "detail": "value contains a control character — retype it "
                          "as one plain line"}
    if len(value) > SECRET_VALUE_MAX:
        return {"ok": False, "reason": "bad_format",
                "detail": f"value is longer than {SECRET_VALUE_MAX} chars"}
    rule = SLOT_VERIFY_RULES.get(name)
    if rule and not re.match(rule[0], value):
        return {"ok": False, "reason": "bad_format",
                "detail": f"expected {rule[1]}"}
    return {"ok": True, "reason": "ok",
            "detail": ("shape ok" if rule else
                       "generic shape ok (no slot-specific rule)")}


def _probe_community_pat(value: str) -> dict:
    """Live: the token authenticates AND can read this repo's discussions —
    exactly what posting needs (mycore.community owns the classification)."""
    from mycore import community as _comm
    res = _comm.verify_token(value)
    if res.get("ok"):
        return {"ok": True, "reason": "ok",
                "detail": f"ok — authenticated as {res.get('login', '?')}, "
                          f"discussions readable"}
    return {"ok": False, "reason": res.get("reason") or "no_scope",
            "detail": res.get("detail") or
                      "token cannot read this repository's discussions"}


def _probe_github_pat(value: str) -> dict:
    """Live: GET /user with the token. The detail may name the ACCOUNT
    (public data — the owner runs two gh identities, so this matters) but
    never the token."""
    from mycore import community as _comm
    try:
        body = _comm._request(f"{_comm.api_base()}/user", token=value)
        login = str(json.loads(body).get("login") or "")
    except _comm.CommunityError as e:
        return {"ok": False, "reason": e.reason,
                "detail": e.detail or "GitHub rejected this token"}
    except (ValueError, AttributeError, TypeError):
        return {"ok": False, "reason": "upstream_error",
                "detail": "unexpected /user payload"}
    if not login:
        return {"ok": False, "reason": "upstream_error",
                "detail": "no login in the /user response"}
    return {"ok": True, "reason": "ok",
            "detail": f"ok — authenticated as {login}"}


def _probe_bot_token(value: str) -> dict:
    """Live: Telegram getMe. The token travels in the URL (Telegram's own
    protocol), so NOTHING from a failed attempt is echoed — not the URL, not
    the exception, only this classification."""
    base = (os.environ.get("AIDOG_TG_API_URL") or "https://api.telegram.org"
            ).rstrip("/")
    url = f"{base}/bot{value}/getMe"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "aidog-console"})
        with urllib.request.urlopen(req, timeout=VERIFY_TIMEOUT) as resp:
            doc = json.loads(resp.read(64 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError:
        return {"ok": False, "reason": "unauthorized",
                "detail": "Telegram rejected this bot token"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"ok": False, "reason": "network",
                "detail": "could not reach Telegram"}
    if isinstance(doc, dict) and doc.get("ok") is True:
        username = str((doc.get("result") or {}).get("username") or "")
        return {"ok": True, "reason": "ok",
                "detail": f"ok — bot @{username}" if username else "ok"}
    return {"ok": False, "reason": "unauthorized",
            "detail": "Telegram rejected this bot token"}


def _probe_model_key(value: str) -> dict:
    """Live: GET {mycore.base_url}/models with the key. The base URL is
    deliberately NEVER echoed (settings allow credentials embedded in it) —
    the detail talks about the endpoint in words only."""
    try:
        base = str((load_settings().get("mycore") or {}).get("base_url") or "").strip()
    except Exception:  # noqa: BLE001 — a broken settings file is not a 500
        base = ""
    if not base:
        return {"ok": False, "reason": "no_endpoint",
                "detail": "no model endpoint configured in settings"}
    url = base.rstrip("/") + "/models"
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "aidog-console", "Authorization": f"Bearer {value}"})
        # P1-②: a credential-bearing probe rides mycore.netguard, so a 30x
        # that would leave this origin refuses instead of forwarding the key.
        with netguard.urlopen(req, timeout=VERIFY_TIMEOUT) as resp:
            status = getattr(resp, "status", 200)
            resp.read(64 * 1024)
    except netguard.CredentialRedirectRefused:
        return {"ok": False, "reason": "upstream_error",
                "detail": "the endpoint tried to redirect this request to "
                          "another origin — the redirect was refused"}
    except urllib.error.HTTPError as e:
        code = getattr(e, "code", 0)
        if code in (401, 403):
            return {"ok": False, "reason": "unauthorized",
                    "detail": f"the endpoint answered HTTP {code} — check "
                              f"the key"}
        return {"ok": False, "reason": "upstream_error",
                "detail": f"the endpoint answered HTTP {code}"}
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"ok": False, "reason": "network",
                "detail": "could not reach the configured model endpoint"}
    if 200 <= status < 300:
        return {"ok": True, "reason": "ok",
                "detail": "ok — endpoint accepted the key"}
    return {"ok": False, "reason": "upstream_error",
            "detail": f"the endpoint answered HTTP {status}"}


def _probe_cloudflare(value: str) -> dict:
    """Live: GET /zones (READ-ONLY) — the smallest call that proves the token
    authenticates and can see the account. Zone names are public DNS data, so
    only the COUNT is reported. The token never appears in any outcome. The
    AIDOG_CF_API_URL seam keeps the offline suite off the network."""
    base = (os.environ.get("AIDOG_CF_API_URL") or
            "https://api.cloudflare.com/client/v4").rstrip("/")
    req = urllib.request.Request(
        f"{base}/zones?per_page=1",
        headers={"User-Agent": "aidog-console",
                 "Authorization": f"Bearer {value}"})
    try:
        # P1-②: credential-bearing probe on mycore.netguard (no cross-origin
        # redirect may carry this token; the refusal never echoes a URL).
        with netguard.urlopen(req, timeout=VERIFY_TIMEOUT) as resp:
            doc = json.loads(resp.read(64 * 1024).decode("utf-8", "replace"))
    except netguard.CredentialRedirectRefused:
        return {"ok": False, "reason": "upstream_error",
                "detail": "the API tried to redirect this request to "
                          "another origin — the redirect was refused"}
    except urllib.error.HTTPError as e:
        code = getattr(e, "code", 0)
        if code in (401, 403):
            return {"ok": False, "reason": "unauthorized",
                    "detail": f"Cloudflare answered HTTP {code} — the token "
                              "was rejected or cannot read zones"}
        return {"ok": False, "reason": "upstream_error",
                "detail": f"Cloudflare answered HTTP {code}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"ok": False, "reason": "network",
                "detail": "could not reach the Cloudflare API"}
    if not isinstance(doc, dict):
        return {"ok": False, "reason": "upstream_error",
                "detail": "unexpected zones payload"}
    if doc.get("success") is not True:
        return {"ok": False, "reason": "no_scope",
                "detail": "the token authenticates but the zone list was "
                          "refused — add the Zone:Read scope"}
    info = doc.get("result_info")
    total = info.get("total_count") if isinstance(info, dict) else None
    res = doc.get("result")
    seen = len(res) if isinstance(res, list) else 0
    n = total if isinstance(total, int) else seen
    if n <= 0:
        return {"ok": True, "reason": "ok",
                "detail": "ok — token accepted, but 0 zones are visible "
                          "(grant Zone:Read if you expected some)"}
    return {"ok": True, "reason": "ok",
            "detail": f"ok — token accepted · {n} zone(s) visible "
                      "(read-only test)"}


def _probe_github_token(value: str) -> dict:
    """Live: GET /user with the Connections slot (car 6). The login is public
    data (the owner runs two identities, so it matters); the token never
    appears. X-OAuth-Scopes turns 'authenticated' into 'authenticated and
    here is what it may do' — fine-grained tokens send no scope list, and
    that is stated instead of guessed. AIDOG_GH_API_URL is the offline seam
    (the same one mycore.community already uses)."""
    base = (os.environ.get("AIDOG_GH_API_URL") or
            "https://api.github.com").rstrip("/")
    req = urllib.request.Request(
        f"{base}/user",
        headers={"User-Agent": "aidog-console",
                 "Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {value}"})
    scopes = ""
    try:
        # P1-②: credential-bearing probe on mycore.netguard (same rule as
        # the model-key and Cloudflare probes).
        with netguard.urlopen(req, timeout=VERIFY_TIMEOUT) as resp:
            scopes = (resp.headers.get("X-OAuth-Scopes") or "").strip()
            doc = json.loads(resp.read(64 * 1024).decode("utf-8", "replace"))
    except netguard.CredentialRedirectRefused:
        return {"ok": False, "reason": "upstream_error",
                "detail": "the API tried to redirect this request to "
                          "another origin — the redirect was refused"}
    except urllib.error.HTTPError as e:
        code = getattr(e, "code", 0)
        if code in (401, 403):
            return {"ok": False, "reason": "unauthorized",
                    "detail": f"GitHub answered HTTP {code} — the token was "
                              "rejected"}
        return {"ok": False, "reason": "upstream_error",
                "detail": f"GitHub answered HTTP {code}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"ok": False, "reason": "network",
                "detail": "could not reach the GitHub API"}
    login = str(doc.get("login") or "") if isinstance(doc, dict) else ""
    if not login:
        return {"ok": False, "reason": "upstream_error",
                "detail": "no login in the /user response"}
    if scopes:
        return {"ok": True, "reason": "ok",
                "detail": f"ok — authenticated as {login} · scopes: {scopes}"}
    return {"ok": True, "reason": "ok",
            "detail": f"ok — authenticated as {login} · no scope list "
                      "(fine-grained token; check its repository access)"}


# slot -> live probe (absence = format check only, stated as such)
SLOT_LIVE_PROBES = {
    "AIDOG_COMMUNITY_PAT": _probe_community_pat,
    "AIDOG_GH_PAT": _probe_github_pat,
    "MYCORE_TG_TOKEN": _probe_bot_token,
    "MODEL_API_KEY": _probe_model_key,
    "CLOUDFLARE_API_TOKEN": _probe_cloudflare,
    "GITHUB_TOKEN": _probe_github_token,
}


def _verify_slot(name: str) -> dict:
    """One slot's full check row. Unset -> ok:null/not_set (honest absence);
    a shape failure short-circuits BEFORE any network call; a live probe, if
    the slot has one, decides the final level/ok/reason/detail."""
    group = SECRET_SLOTS.get(name, "core")
    value = read_env_slot(name)
    row: dict = {"name": name, "group": group, "set": value is not None,
                 "level": "format", "ok": None, "reason": "not_set",
                 "detail": "slot is empty — nothing to verify"}
    if value is None:
        return row
    fmt = _verify_format(name, value)
    row.update(fmt)
    if not fmt["ok"]:
        return row                    # fix the shape first, no network call
    probe = SLOT_LIVE_PROBES.get(name)
    if probe is None:
        return row                    # level stays "format", detail says so
    row["level"] = "live"
    try:
        row.update(probe(value))
    except Exception as e:  # noqa: BLE001 — a probe must never 500 the route
        sys.stderr.write(f"slot verify probe failed name={name} "
                         f"err={type(e).__name__}\n")
        row.update(ok=False, reason="upstream_error",
                   detail="verification could not complete")
    return row


def _verify_slots(names: list[str]) -> list[dict]:
    """Rows for every requested slot; live probes run in parallel so
    `verify all` costs one timeout, not N of them."""
    from concurrent.futures import ThreadPoolExecutor
    if not names:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(names))) as pool:
        return list(pool.map(_verify_slot, names))


def collect_events() -> dict:
    events: list[dict] = []
    for rb in system_facts().get("reboots", []):
        try:
            when = datetime.fromtimestamp(float(rb["to"]), timezone.utc).isoformat(timespec="seconds")
        except (KeyError, TypeError, ValueError, OSError):
            when = ""
        events.append(_event("warn", "system", f"machine reboot detected ({when})",
                             float(rb.get("to") or time.time()), code="system.reboot"))
    if SHIM_PRESENT:
        events += _log_events(PROFILE / "logs/gateway_run.log", "gateway")
        events += _log_events(PROFILE / "logs/errors.log", "kernel")
    # mycore runtime lines flow in both phases (the service/watchdog already
    # run today; post-swap they are the only log sources left).
    events += _service_events(MYCORE_SERVICE_LOG)
    events += _mycore_watchdog_events()
    events += _wd_escalation_events()      # car 7: the escalation chain
    events += list(_TRANSITIONS)
    events.append(_event("info", "console", f"console online ({VERSION})",
                         _EVENTS_BOOT_TS, code="console.boot"))
    events.sort(key=lambda e: e["t"], reverse=True)
    return {"events": events[:30],
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# ------------------------------------------------------------------ voice --
# Phase ② (owner-approved pilot): edge-tts free online synthesis. Honest
# degradation: capability endpoint reports engine presence; synthesis failures
# return real 5xx codes, never a silent fake. Guards: text <= SAY_MAX_CHARS
# (re-sanitized through sanitize_event_text), sliding-window rate limit,
# JSON-only body + same-origin Origin (blocks cross-site form posts),
# on-disk cache keyed by content hash.

# Car M-B extracted the engine, the cache and the budget into mycore.tts so
# the console route and the Telegram voice leg share ONE of each. These names
# stay (the route's guards and `collect_voice` read them) as thin aliases.
SAY_MAX_CHARS = 200
SAY_RATE_LIMIT = tts.RATE_LIMIT      # synthesis requests per sliding minute
SAY_RATE_WINDOW = tts.RATE_WINDOW
SAY_TIMEOUT = tts.SYNTH_TIMEOUT      # seconds; online engine on a flaky-proxy host
SAY_VOICES = dict(tts.SAY_VOICES)
SAY_DIR = WEB_DIR / ".voice"     # gitignored audio cache (runtime state)


# HUB-6: does THIS install have a local speech engine? The window must not
# offer a microphone it cannot use — a green build whose runtime carries no
# `faster-whisper` answers 503 on the first recording, and "I did not catch
# that" would blame the operator's voice for a missing dependency. Probed
# behind a short cache: `available()` is an import attempt plus a few stat
# calls, not a model load, but /api/voice is polled.
_STT_CAP: tuple[bool, float] = (False, 0.0)
_STT_CAP_TTL = 60.0


def _stt_capable() -> bool:
    """True only when a local transcription engine can actually run here."""
    global _STT_CAP
    now = time.time()
    ok, stamp = _STT_CAP
    if stamp and now - stamp < _STT_CAP_TTL:
        return ok
    try:
        from mycore import stt as _stt
        ok = bool(_stt.available())
    except Exception:  # noqa: BLE001 — absent engine = unavailable, honestly
        ok = False
    _STT_CAP = (ok, now)
    return ok


def _tts_engine_name() -> str | None:
    """The keyless speaking engine this host can use (presence only): the
    installed/bundled edge-tts first, macOS built-in say as the offline
    fallback (car VOICE-5)."""
    try:
        if tts.edge_command():
            return "edge-tts"
        if tts.local_say_available():
            return "say"
    except Exception:  # noqa: BLE001 — a probe must never raise
        pass
    return None


def collect_voice() -> dict:
    """Voice capability — presence only, no engine internals."""
    engine_name = _tts_engine_name()
    # Car V-A: report the ACTIVE cast (a setting, not a secret) and whether a
    # probe has ever succeeded, so the console can say "approximation" or
    # "voice absent" instead of pretending.
    conv, _err = conversation.safe_config(
        (load_settings().get("mycore") or {}).get("conversation"))
    probe = voicecast.load_probe()
    return {
        "engine": engine_name,
        "available": bool(engine_name),
        "voices": dict(SAY_VOICES),
        "max_chars": SAY_MAX_CHARS,
        "rate_limit": {"max": SAY_RATE_LIMIT, "window_sec": SAY_RATE_WINDOW},
        "cast": conv.get("cast"),
        "tone": conv.get("tone"),
        "style": voicecast.style_line(str(conv.get("cast") or ""),
                                      conv.get("custom")),
        "tones": list(voicecast.tones_for(str(conv.get("cast") or ""))),
        "cast_style": bool(conv.get("cast_style")),
        # Car P-A2: the CONVERSATION card's two selects are filled from ONE
        # read model (id + the persona's own tones), so the browser never
        # keeps a second copy of the persona table that could drift from
        # mycore.voicecast. Ids, genders and tone names only — no voice-id
        # credential, no URL.
        "casts": [{"id": str(row.get("id") or ""),
                    "gender": str(row.get("gender") or ""),
                    "tones": list(row.get("tones") or [])}
                   for row in voicecast.describe()],
        # The custom persona is not a catalog row (it has no fixed voice ids),
        # so the tones it may be asked for come from the module's own union —
        # the card must not offer a tone the grammar would refuse.
        "custom_tones": list(voicecast.tones_for("custom")),
        "probe": {"voices": len(probe["voices"]),
                  "cached": bool(probe["voices"])},
        # HUB-6: the hearing half. `available` above is the SPEAKING half
        # (edge-tts on PATH); this is speech-to-text. Two booleans, because a
        # build can speak and not hear — and a window that confuses them
        # either hides a working microphone or offers a dead one.
        "stt": _stt_capable(),
    }


def _say_rate_ok() -> bool:
    """The console half of the ONE process-wide synthesis window (car M-B:
    the window itself lives in mycore.tts, so a Telegram voice reply and a
    browser request spend the same 8/min budget)."""
    return tts.rate_ok()


def _synth_say(text: str, lang: str, spec: dict | None = None) -> bytes:
    """Synthesize `text` with edge-tts; return mp3 bytes (cached on disk).

    Car M-B: a thin wrapper over `mycore.tts.synth_edge` (the engine, the
    cache and the budget are shared with the Telegram voice leg). The name
    stays because offline tests stub THIS seam. Car V-A: `spec` is the
    resolved voice cast entry ({voice, rate, pitch, volume}) from
    mycore.conversation.voice_spec; the cache key includes the whole tuple.
    Raises TtsError (a RuntimeError) on engine failure — caller maps to an
    honest 5xx."""
    return tts.synth_edge(text, lang, spec, cache_dir=SAY_DIR)


# ------------------------------------------------------------ media face --
# Car 4c (console): local speech-to-text, the image trial panel, the BYOK
# speech leg, and the `media` capability block. Rules of this face: lazy
# imports (the mycore media modules may land in a parallel wave — absent =
# honest 503, never a fake), booleans and engine/model NAMES only in the
# catalog (no credential value, no URL ever serializes), and explicit
# failures — byok never silently falls back to edge.

STT_RATE_LIMIT = 30            # transcription requests per sliding minute
STT_RATE_WINDOW = 60.0
_stt_times: deque = deque()
_stt_lock = threading.Lock()
# Car VOICE-3: the previous CLEAN transcript, kept only so `judge()` can tell a
# loop from a repeat (the two look identical without it). It is one string in
# memory and is never written to disk, logged, or returned — the judgement
# itself carries counts and class names only.
_stt_last: dict = {"text": ""}
_stt_last_lock = threading.Lock()
# W1 web3: /api/exchange/quote gets its OWN budget — sharing the STT window
# would let a market probe starve the microphone (and vice versa).
EXCHANGE_QUOTE_RATE_LIMIT = 10  # quote probes per sliding minute
EXCHANGE_QUOTE_RATE_WINDOW = 60.0
_exchange_quote_times: deque = deque()
_exchange_quote_lock = threading.Lock()
# The key-scope probe (audit #11 candidate 1) gets its own, tighter window:
# it authenticates with the owner's key, so it must not be spammable by a
# page that reloads. 6 per minute is plenty for a button a person presses.
EXCHANGE_SCOPE_RATE_LIMIT = 6
EXCHANGE_SCOPE_RATE_WINDOW = 60.0
_exchange_scope_times: deque = deque()
_exchange_scope_lock = threading.Lock()
_byok_say_lock = threading.Lock()
_byok_say_retry_at = 0.0  # monotonic, protected by the single-flight lock
BYOK_VOICE = "alloy"           # single OpenAI-compatible voice slot (both langs)
BYOK_MAX_AUDIO = 5_000_000     # upstream speech bytes read cap


def _stt_rate_ok() -> bool:
    """Independent sliding window — /api/stt must not spend /api/say's
    budget (the console can listen and speak at the same time)."""
    now = time.time()
    with _stt_lock:
        while _stt_times and now - _stt_times[0] > STT_RATE_WINDOW:
            _stt_times.popleft()
        if len(_stt_times) >= STT_RATE_LIMIT:
            return False
        _stt_times.append(now)
        return True


def _pipeline_brain(settings: dict | None = None):
    """The drafting brain for the pipeline, or None (the template). The
    brain is constructed ONLY when `pipeline.drafting` is "model" — with
    the shipped default nothing is built and no model call can happen."""
    try:
        from mycore import pipeline_brain
    except Exception:  # noqa: BLE001 — module absent = the template
        return None
    try:
        return pipeline_brain.make_brain(settings)
    except Exception:  # noqa: BLE001 — never break a pipeline action
        return None


def _exchange_quote_rate_ok() -> bool:
    """Independent sliding window for GET /api/exchange/quote — 10 probes
    per minute on a private deque (never the STT or /api/say budget)."""
    now = time.time()
    with _exchange_quote_lock:
        while (_exchange_quote_times and
               now - _exchange_quote_times[0] > EXCHANGE_QUOTE_RATE_WINDOW):
            _exchange_quote_times.popleft()
        if len(_exchange_quote_times) >= EXCHANGE_QUOTE_RATE_LIMIT:
            return False
        _exchange_quote_times.append(now)
        return True


def _exchange_scope_rate_ok() -> bool:
    """Independent sliding window for GET /api/exchange/scope — the key-scope
    probe authenticates with the owner's key, so it gets its own tight
    window (6/minute) and never spends the quote/STT budgets."""
    now = time.time()
    with _exchange_scope_lock:
        while (_exchange_scope_times and
               now - _exchange_scope_times[0] > EXCHANGE_SCOPE_RATE_WINDOW):
            _exchange_scope_times.popleft()
        if len(_exchange_scope_times) >= EXCHANGE_SCOPE_RATE_LIMIT:
            return False
        _exchange_scope_times.append(now)
        return True


# Extensions car (Phase B): /api/quotes gets its OWN budget too — a keyless
# market lookup must never spend the STT, /api/say or exchange-probe windows
# (the console can quote a symbol while the microphone is busy). Duplicated
# on purpose: the four windows are independent by contract.
QUOTES_RATE_LIMIT = 10    # keyless quote lookups per sliding minute
QUOTES_RATE_WINDOW = 60.0
_quotes_times: deque = deque()
_quotes_lock = threading.Lock()


def _quotes_rate_ok() -> bool:
    """Independent sliding window for GET /api/quotes — 10 lookups per
    minute on a private deque (never another endpoint's budget)."""
    now = time.time()
    with _quotes_lock:
        while _quotes_times and now - _quotes_times[0] > QUOTES_RATE_WINDOW:
            _quotes_times.popleft()
        if len(_quotes_times) >= QUOTES_RATE_LIMIT:
            return False
        _quotes_times.append(now)
        return True


class QuotesError(Exception):
    """Typed upstream failure for GET /api/quotes: an HTTP status plus an
    honest message. Carries no URL, no header and never a made-up number."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _quotes_get(url: str, headers: dict, timeout: float) -> bytes:
    """One read-only GET for the quote adapters. urllib honors the
    environment proxy, so a restricted network surfaces as an honest
    QuotesError (502/504) instead of a traceback, and a 404 from the
    upstream means the symbol does not exist."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise QuotesError(404, "unknown symbol upstream") from None
        raise QuotesError(502, f"quote upstream refused ({e.code})") from None
    except urllib.error.URLError as e:
        reason = str(getattr(e, "reason", "") or "")
        if "timed out" in reason.lower() or isinstance(getattr(e, "reason", None),
                                                        TimeoutError):
            raise QuotesError(504, "quote upstream timed out") from None
        raise QuotesError(502, "quote upstream unreachable") from None
    except TimeoutError:
        raise QuotesError(504, "quote upstream timed out") from None


_QUOTE_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; aidog-quotes/1.0)"}


def quotes_cn(symbol: str, timeout: float = 8.0) -> dict:
    """Sina A-share quote (keyless). The wire is GBK and the host REQUIRES a
    finance Referer; an empty row means the symbol does not exist — 404, never
    a fabricated zero. Row layout: [0] name, [2] previous close, [3] last,
    [30]/[31] Beijing date/time."""
    url = "https://hq.sinajs.cn/list=" + urllib.parse.quote(symbol)
    raw = _quotes_get(url, {**_QUOTE_HEADERS,
                            "Referer": "https://finance.sina.com.cn"}, timeout)
    text = raw.decode("gbk", errors="replace")
    m = re.search(r'"([^"]*)"', text)
    row = m.group(1).strip() if m else ""
    if not row:
        raise QuotesError(404, f"unknown A-share symbol {symbol!r}")
    f = row.split(",")
    if len(f) < 32:
        raise QuotesError(502, "unexpected Sina payload shape")
    try:
        prev = float(f[2])
        price = float(f[3])
    except (ValueError, IndexError):
        raise QuotesError(502, "unexpected Sina payload shape") from None
    change = price - prev
    pct = (change / prev * 100.0) if prev else None
    try:
        ts = int(datetime.strptime(f"{f[30]} {f[31]}", "%Y-%m-%d %H:%M:%S")
                 .replace(tzinfo=timezone(timedelta(hours=8))).timestamp())
    except Exception:  # noqa: BLE001 — odd date = fall back to "now"
        ts = int(time.time())
    return {"ok": True, "market": "cn", "symbol": symbol, "name": f[0],
            "price": price, "change": round(change, 4),
            "pct": (round(pct, 4) if pct is not None else None),
            "currency": "CNY", "ts": ts, "source": "sina"}


def quotes_us(symbol: str, timeout: float = 8.0) -> dict:
    """Yahoo Finance chart quote (keyless). An empty result with an upstream
    error description is an honest 404; a payload without a price is a 502 —
    a missing number is never rendered as 0."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol) + "?interval=1d&range=1d")
    raw = _quotes_get(url, _QUOTE_HEADERS, timeout)
    try:
        doc = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise QuotesError(502, "unexpected Yahoo payload shape") from None
    chart = doc.get("chart") if isinstance(doc, dict) else None
    chart = chart if isinstance(chart, dict) else {}
    result = chart.get("result") or []
    if not result:
        err = chart.get("error") if isinstance(chart.get("error"), dict) else {}
        desc = str(err.get("description") or "").strip()[:80]
        note = f" — {desc}" if desc else ""
        raise QuotesError(404, f"unknown US symbol {symbol!r}{note}")
    meta = result[0].get("meta") if isinstance(result[0], dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    if not isinstance(price, (int, float)):
        raise QuotesError(502, "Yahoo returned no price")
    change = (price - prev) if isinstance(prev, (int, float)) and prev else None
    pct = (change / prev * 100.0) if change is not None else None
    return {"ok": True, "market": "us",
            "symbol": str(meta.get("symbol") or symbol),
            "name": str(meta.get("shortName") or meta.get("longName") or symbol),
            "price": price,
            "change": (round(change, 4) if change is not None else None),
            "pct": (round(pct, 4) if pct is not None else None),
            "currency": str(meta.get("currency") or "USD"),
            "ts": int(meta.get("regularMarketTime") or time.time()),
            "source": "yahoo"}


def quotes_mock(base: str, market: str, symbol: str,
                timeout: float = 5.0) -> dict:
    """Offline seam (env AIDOG_QUOTES_URL): the mock answers with OUR payload
    shape so the tests exercise validation, routing and rendering without the
    internet. A mock error body maps to the same honest status codes."""
    sep = "&" if "?" in base else "?"
    url = base + sep + urllib.parse.urlencode({"market": market,
                                               "symbol": symbol})
    raw = _quotes_get(url, {"User-Agent": "aidog-quotes-test/1.0"}, timeout)
    try:
        doc = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise QuotesError(502, "mock quote payload is not JSON") from None
    if not isinstance(doc, dict):
        raise QuotesError(502, "mock quote payload is not an object")
    if doc.get("error") and doc.get("ok") is not True:
        msg = str(doc["error"])[:120]
        raise QuotesError(404 if "unknown" in msg.lower() else 502, msg)
    if doc.get("ok") is not True or not isinstance(doc.get("price"),
                                                    (int, float)):
        raise QuotesError(502, "mock quote payload missing ok/price")
    return doc


def _quotes_symbol_ok(market: str, symbol: str) -> bool:
    """Format gate, per market: cn needs the sh|sz|bj prefix (the wire has no
    exchange discriminator), us needs a bare ticker. Checked before any
    network I/O so a bad request can never reach an upstream."""
    if market == "cn":
        return bool(re.fullmatch(r"(sh|sz|bj)\d{6}", symbol))
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z.\-]{0,9}", symbol))


def _no_url(text: str) -> str:
    """Catalog reasons are names and sentences — never a URL: the smoke
    asserts zero credential material, and we go further (no URL at all)."""
    return re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://\S+", "url", text).strip()


def media_capability(settings: dict) -> dict:
    """`media` block of GET /api/capabilities — presence/booleans plus
    engine and model NAMES only: no key, no URL, no path, no slot value."""
    med = settings.get("media") if isinstance(settings.get("media"), dict) else {}
    # speech-to-text: lazy import + weight probe (module may be absent)
    stt_blk: dict = {"available": False}
    try:
        from mycore import stt as _stt
        want_eng = str(med.get("stt_engine") or "auto")
        want = str(med.get("stt_model") or "auto")
        # never loads a model: stat + import only
        facts = _stt.describe(want_eng)
        # car VOICE-2: name the engine that would answer a press, the weight an
        # `auto` request resolves to, and the one-line command that installs
        # the better engine — so the console can stop saying "auto" (a rule)
        # to someone asking "which model?". `engine` is "" when the PREFERRED
        # engine is missing: that is a different fact from "nothing works",
        # and the row says so instead of silently falling back.
        stt_blk = {"available": bool(_stt.available()),
                   "engine": facts["engine"],
                   "preferred": want_eng,
                   "model": want,
                   "installed": facts["installed"],
                   "command": facts["command"],
                   # car VOICE-4: how big the step is, in whole megabytes
                   "install_mb": int(facts.get("install_mb") or 0)}
        # car VOICE-5: one-click model download state (presence/size only).
        try:
            st = _stt.read_install_status()
            if st:
                stt_blk["install"] = {
                    "state": str(st.get("state") or ""),
                    "stage": str(st.get("stage") or ""),
                    "bytes": int(st.get("bytes") or 0),
                    "total": (int(st["total"])
                              if isinstance(st.get("total"), int) else None),
                    "reason": str(st.get("reason") or "")[:40],
                }
        except Exception:  # noqa: BLE001
            pass
        if want == "auto" and stt_blk["available"]:
            stt_blk["model_resolved"] = _stt.pick_model()
    except Exception as e:  # noqa: BLE001 — absent module = unavailable, honestly
        sys.stderr.write(f"capabilities stt probe failed err={type(e).__name__}\n")
    # image generation: configured flag + honest, URL-stripped reason
    img_blk: dict = {"configured": False}
    try:
        from mycore import imagegen as _imagegen
        ok, reason = _imagegen.configured()
        img_blk = {"configured": bool(ok)}
        if not ok:
            why = _no_url(str(reason or ""))[:160]
            if why:
                img_blk["reason"] = why
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"capabilities image probe failed err={type(e).__name__}\n")
    # tts: engine presence on this host; byok counts as configured when its
    # base URL exists and the credential policy passes (same policy as the
    # synth leg below — a loopback endpoint may run keyless, remote is closed).
    byok_ok = _tts_byok_cfg(settings)[1]
    active = med.get("tts_engine")
    active = active if active in TTS_ENGINES else "edge"
    tts_blk = {"engines": {"edge": bool(_tts_engine_name()),
                           "byok": bool(byok_ok)},
               "active": active}
    # connectors: slot presence booleans (values never leave mycore.connectors)
    conn_blk: dict = {"linear": False, "notion": False}
    try:
        from mycore import connectors as _connectors
        st = _connectors.status()
        conn_blk = {"linear": bool(st.get("linear")),
                    "notion": bool(st.get("notion"))}
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"capabilities connectors probe failed err={type(e).__name__}\n")
    return {"stt": stt_blk, "image": img_blk, "tts": tts_blk,
            "connectors": conn_blk}


def _tts_byok_cfg(settings: dict) -> tuple[str, bool, str]:
    """(base, ok, key) for the BYOK speech leg. Base URL priority: env
    AIDOG_TTS_URL > settings media.tts_base_url. Neither the chat endpoint nor
    its credential is inherited. A LOOPBACK base may run keyless —
    the same policy imagegen already applies to local gateways; any remote
    endpoint without a slot is fail-closed (ok=False)."""
    med = settings.get("media") if isinstance(settings.get("media"), dict) else {}
    base = (os.environ.get("AIDOG_TTS_URL", "").strip()
            or str(med.get("tts_base_url") or "").strip()).rstrip("/")
    if not base:
        return "", False, ""
    key = read_env_slot("TTS_API_KEY") or ""
    if key:
        return base, True, key
    return base, _is_loopback_http(base), ""


def _synth_say_byok(text: str, settings: dict) -> tuple[bytes, str]:
    """BYOK OpenAI-compatible speech leg (car 4c). Raises RuntimeError with
    an honest reason — the caller answers 503; there is NO edge fallback."""
    base, ok, key = _tts_byok_cfg(settings)
    if not base:
        raise RuntimeError("byok tts: no base URL (set AIDOG_TTS_URL or "
                           "media.tts_base_url in settings)")
    if not ok:
        raise RuntimeError("byok tts: no credential slot for a remote endpoint "
                           "(TTS_API_KEY in secrets.env)")
    med = settings.get("media") if isinstance(settings.get("media"), dict) else {}
    model = str(med.get("tts_model") or "").strip() or "tts-1"
    payload = json.dumps({"model": model, "voice": BYOK_VOICE,
                          "input": text}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(base + "/audio/speech", data=payload,
                                 method="POST", headers=headers)
    global _byok_say_retry_at
    if not _byok_say_lock.acquire(blocking=False):
        raise RuntimeError("byok tts already in progress")
    try:
        if time.monotonic() < _byok_say_retry_at:
            raise RuntimeError("byok tts cooling down after an upstream failure")
        try:
            with netguard.urlopen(req, timeout=SAY_TIMEOUT) as resp:
                ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                data = resp.read(BYOK_MAX_AUDIO + 1)
        except urllib.error.HTTPError as e:
            delay = 60 if e.code == 429 else 30
            retry_after = (e.headers.get("Retry-After") or "").strip() if e.headers else ""
            if e.code in (429, 503) and re.fullmatch(r"[0-9]{1,9}", retry_after):
                delay = max(delay, min(3600, int(retry_after)))
            _byok_say_retry_at = time.monotonic() + delay
            e.close()
            raise RuntimeError(f"byok tts upstream HTTP {e.code}") from None
        except Exception as e:  # noqa: BLE001 — DNS/timeout/refused, honest type only
            _byok_say_retry_at = time.monotonic() + 30
            raise RuntimeError(f"byok tts unreachable: {type(e).__name__}") from None
        if not data or not ctype.startswith("audio/") or len(data) > BYOK_MAX_AUDIO:
            _byok_say_retry_at = time.monotonic() + 30
            raise RuntimeError("byok tts returned an invalid audio response")
        return data, ctype
    finally:
        _byok_say_lock.release()


# ----------------------------------------------------------------- version ---
# Owner decree (2026-10-17): we cut every release; the console notifies the
# user when origin's manifest is newer. Channel: private GitHub repo now,
# public after mycore — deploy/aidog_update.py derives it from the git remote.

_update_mod = None
_version_lock = threading.Lock()
_version_cache: dict = {"ts": 0.0, "data": None, "last_fresh": 0.0}
VERSION_TTL = 300.0
# Car ANNOUNCE-1: a release note is a document, not a paragraph of JSON — one
# bound so a pathological manifest cannot inflate the version payload twice
# over (the page renders at most the same amount).
VERSION_NOTE_MAX = 20000
# Audit P2: `?fresh=1` on the anonymous read faces is rate-limited IN
# PROCESS — a loopback caller (no Bearer) can force at most one upstream
# hit per FRESH_MIN_INTERVAL per cache; every further fresh request inside
# the window is served the cached payload with an honest `stale: true`.
# A caller that presents a valid WEB_TOKEN Bearer is exempt (it is the
# console's own refresh button / an operator), so no product flow regresses.
FRESH_MIN_INTERVAL = 60.0


def _load_update_mod():
    global _update_mod
    if _update_mod is None:
        spec = importlib.util.spec_from_file_location(
            "aidog_update", REPO / "deploy/aidog_update.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _update_mod = mod
    return _update_mod


def _staging() -> dict | None:
    """Is a stage running RIGHT NOW (car HUB-17b)?

    The work is a detached child and a real download took six minutes on a real
    Mac, so the banner must not declare failure at some arbitrary deadline: it
    asks this instead. A record older than 45 minutes with no outcome is
    treated as dead — a crashed child must not make the banner spin forever.
    """
    try:
        doc = json.loads((REPO / "data" / "update_stage.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(doc, dict) or doc.get("state") != "running":
        return None
    try:
        when = datetime.fromisoformat(str(doc.get("at")))
        age = (datetime.now(timezone.utc) - when).total_seconds()
    except Exception:  # noqa: BLE001
        return None
    if not (age < 2700):
        return None
    # Car HUB-20: the download's own progress, passed through as NUMBERS or
    # not at all — a string, a negative and a bool are each refused by name,
    # because a page that prints "12 %" from the string "12" is inventing a
    # measurement. `total` absent means the release did not say how big it is.
    out = dict(doc)
    for key in ("bytes", "total"):
        v = out.get(key)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            out.pop(key, None)
    return out


def _staged() -> dict | None:
    """Where the next folder is, or the verdict of the last attempt.

    TWO files, two facts (car HUB-17b): `data/update_stage.json` is the RUN
    (running -> done | failed, written by the child), `data/update_staged.json`
    is the RECORD of an accepted destination. A failure must be reportable
    before any destination exists, so both are read here — and neither is
    cached (see `_with_stage_state`).
    """
    verdict = None
    try:
        verdict = json.loads((REPO / "data" / "update_stage.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        verdict = None
    if isinstance(verdict, dict) and verdict.get("state") == "failed":
        return {"state": "failed", "reason": verdict.get("reason"),
                "version": verdict.get("version")}
    try:
        record = json.loads((REPO / "data" / "update_staged.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if isinstance(record, dict) and record.get("dir"):
        return record
    return None


def _with_stage_state(doc: dict) -> dict:
    """Attach the two live facts a cached version read must never freeze."""
    out = dict(doc)
    out["staged"] = _staged()
    out["staging"] = _staging()
    return out


def collect_version(fresh: bool = False, *, privileged: bool = False) -> dict:
    return _with_stage_state(_collect_version(fresh, privileged=privileged))


# Update operations serialize in this console process: Desktop and a browser
# tab share one loopback server, so a second stage/apply/activate while one is
# running answers 409 instead of racing the staged folder. Stage is guarded by
# its own running record (45 min) plus an 8 s spawn grace; apply/activate have
# a 10 min ceiling because their console may exit mid-flight.
_update_job_lock = threading.Lock()
_update_job: dict = {"op": "", "at": 0.0}
_UPDATE_JOB_TTL = {"stage": 45 * 60.0, "apply": 600.0, "activate": 600.0}


def _update_conflict(op: str) -> bool:
    now = time.time()
    with _update_job_lock:
        old_op = str(_update_job.get("op") or "")
        old_at = float(_update_job.get("at") or 0.0)
        active = False
        if old_op:
            age = now - old_at
            if old_op == "stage":
                if _staging() is not None:
                    active = True
                else:
                    verdict = ""
                    try:
                        adj = json.loads((REPO / "data" / "update_stage.json")
                                         .read_text(encoding="utf-8"))
                        if isinstance(adj, dict):
                            verdict = str(adj.get("state") or "")
                    except Exception:  # noqa: BLE001
                        verdict = ""
                    active = verdict not in ("done", "failed") and age < 8.0
            else:
                active = age < _UPDATE_JOB_TTL.get(old_op, 600.0)
        if not active and old_op:
            _update_job.update(op="", at=0.0)
            old_op = ""
        if active:
            return True
        if op != "activate" and _staging() is not None:
            return True
        _update_job.update(op=op, at=now)
        return False


def _version_note(value) -> str | None:
    """One release-note body, as this server will hand it to a page.

    Car ANNOUNCE-1: `release.json` may carry `notes` (English) and `notes_zh`
    (optional Chinese). Both cross this function, so both get the same rule: a
    string or nothing, bounded — a manifest is somebody else's file and the
    console renders it as text."""
    if not isinstance(value, str) or not value.strip():
        return None
    return value[:VERSION_NOTE_MAX]


def _collect_version(fresh: bool = False, *, privileged: bool = False) -> dict:
    now = time.time()
    with _version_lock:
        if fresh:
            # `GET /api/version?fresh=1` (activation car §1.3): the update
            # banner/button must not wait out the 300s cache — additive query,
            # same payload shape as the cached read. Audit P2: the bust is
            # throttled — an ANONYMOUS fresh only really refreshes once per
            # FRESH_MIN_INTERVAL (a loopback flood must not turn into a
            # GitHub fetch flood); inside the window the cached payload comes
            # back with `stale: true` instead of a new upstream call.
            last = float(_version_cache.get("last_fresh") or 0.0)
            if privileged or _version_cache["data"] is None \
                    or now - last >= FRESH_MIN_INTERVAL:
                _version_cache["ts"] = 0.0
                _version_cache["last_fresh"] = now
            else:
                stale = dict(_version_cache["data"])
                stale["stale"] = True
                return stale
        if _version_cache["data"] is not None and now - _version_cache["ts"] < (
                30.0 if "error" in _version_cache["data"] else VERSION_TTL):
            return _version_cache["data"]
        # Car HUB-16: can this install update ITSELF? A portable folder is a
        # plain directory with no git history, so "update available" is true
        # while "apply" can never work. The banner needs to know the
        # difference BEFORE it offers a button that cannot finish.
        self_update = None
        try:
            mod = _load_update_mod()
            installed = mod.installed_version()
            try:
                self_update = bool(mod.has_git())
            except Exception:  # noqa: BLE001
                self_update = None
        except Exception as e:  # noqa: BLE001
            data = {"installed": VERSION, "latest": None, "update_available": None,
                    "self_update": None, "notes": None, "notes_zh": None,
                    "error": type(e).__name__}
            _version_cache["ts"], _version_cache["data"] = now, data
            return data
        # Car ANNOUNCE-1: both note fields exist in EVERY shape this read can
        # answer — including the failure shapes, where they are empty but
        # present. A page that sees `undefined` cannot tell "no note
        # published" from "this console is older than the field".
        data = {"installed": installed, "latest": None, "update_available": None,
                "date": None, "notes": None, "notes_zh": None,
                "self_update": self_update}
        try:
            remote = mod.fetch_manifest()
            latest = str(remote.get("version") or "0.0.0")
            data = {"installed": installed, "latest": latest,
                    "update_available": mod.newer(latest, installed),
                    "self_update": self_update,
                    "date": remote.get("date"),
                    "notes": _version_note(remote.get("notes")),
                    # Car ANNOUNCE-1: the note in the reader's own language,
                    # when the release published one. Absent stays absent (the
                    # page says "English only" instead of inventing a
                    # translation) — never an empty string that reads as
                    # "there is nothing to read".
                    "notes_zh": _version_note(remote.get("notes_zh"))}
        except Exception as e:  # noqa: BLE001
            data["error"] = type(e).__name__  # offline/honest: update state unknown
            if isinstance(e, urllib.error.HTTPError):
                data["error_status"] = e.code
        _version_cache["ts"], _version_cache["data"] = now, data
        return data


# ------------------------------------------------------------ console chat --
# One console-owned session file, same state root as the TG service (numeric
# file names there belong to chat_ids; "web" cannot collide).

def chat_sessions_dir() -> Path:
    return mycore_state_dir() / "sessions"


def chat_session_path() -> Path:
    return chat_sessions_dir() / f"{CHAT_SESSION_NAME}.jsonl"


# -------------------------------------- queueing steering (batch 4-2) -------
# While a run works on a console session, a message for the SAME session
# is admitted to the bounded, durable steering queue (mycore.steer) instead
# of racing the run over one session file — two concurrent run_turns over
# one transcript were never safe. The live run merges the queue at its next
# iteration boundary; the queue re-checks suppression on admission AND on
# merge and fails closed (nothing injected) whenever the ledger cannot be
# read or the leash gate holds the turn.
_steering_lock = threading.Lock()
# One run slot per console session: a NON-BLOCKING claim, so a request that
# loses the race queues at once instead of blocking behind a long turn.
_chat_turn_claims: dict[str, threading.Lock] = {}
MAX_STEER_CHAIN = 2          # extra runs ONE request may chain (bounded)

# Refusal code -> HTTP status for the queue admission path: `full` is a
# 409 (the running turn is the conflict), a suppression refusal a 403, an
# unavailable ledger a 503 — honest codes, never a swallowed 200.
STEER_STATUS = {"full": 409, "suppressed": 403, "too_long": 400,
                "empty": 400, "ledger_unavailable": 503, "unreadable": 503,
                "not_writable": 503, "no_active_run": 409}


def chat_turn_key(path: Path | None = None) -> str:
    """The queue key of the console session: the session FILE name, so a
    key never carries a path. The service side prefixes its own keys with
    `tg:`, so the two surfaces cannot collide inside one queue file."""
    return "console:" + ((path or chat_session_path()).name)


def claim_chat_turn(key: str) -> bool:
    """Take the run slot for `key`. True = this request owns the run (and
    must release it in a finally); False = a run already owns it, so the
    caller queues its message instead. Never blocks: a second caller must
    be answered at once, not parked behind a long turn."""
    with _steering_lock:
        lock = _chat_turn_claims.get(key)
        if lock is None:
            lock = threading.Lock()
            _chat_turn_claims[key] = lock
        return lock.acquire(blocking=False)


def release_chat_turn(key: str) -> None:
    with _steering_lock:
        lock = _chat_turn_claims.get(key)
    if lock is not None:
        try:
            lock.release()
        except RuntimeError:                   # unbalanced release: never crash
            pass


def steer_queue() -> SteerQueue:
    """This profile's queue, judged against the console's own transcripts."""
    return SteerQueue(directory=chat_sessions_dir())


def _steer_payload(items) -> list[dict]:
    """The wire shape of queue decisions: id + text + dropped flag. The
    client already holds the text it sent; the id is what lets a frame drop
    the right row, and `dropped` (a source forgotten while it waited) is
    reported WITHOUT the text ever being echoed back anywhere else."""
    return [{"id": i.get("id"), "text": i.get("text"),
             "dropped": bool(i.get("dropped"))} for i in items
            if isinstance(i, dict)]


# --------------------------------------- stage 6: the transcript filter ----
# A FORGOTTEN transcript message must not resurface through ANY read path
# (D31). The console's own faces — the live chat history, the context
# usage, the model's own context, the rewind/fork heads — therefore run the
# SAME filter every other surface runs: mycore.session.visible_session_
# messages, the ONE implementation of the rule (the message is matched by
# the digest of its NORMALISED text, the identity form the search index uses
# on both sides of the index, and the whole comparison is SKIPPED while the
# ledger holds no session-channel row — D34 — so a read face pays nothing
# when nothing is forgotten). This module holds no copy of the rule on
# purpose.


def chat_context_usage() -> dict:
    """Wave 3 (X14): read-only context usage for the console session.

    `used_chars` is the EFFECTIVE number the next model call will send:
    `compact.measure()` over (system stack + persisted session turns) with
    the loop's OWN fold applied when that measure passes `chat_budget()` —
    the exact threshold `run_turn()` fires at. The unfurled measurement is
    reported separately as `raw_chars` (plus `folded_turns`), never instead
    of the effective one: car A-2 stress found the field reporting the RAW
    session while the wire was folded, so a folded console read "over
    budget" forever and the number the user saw was not the number paid
    for. `budget_*` keeps reporting the configured value. No message
    content ever leaves this function: counts and lengths only."""
    budget = chat_budget()
    out: dict = {"available": False, "used_chars": None, "raw_chars": None,
                 "folded_turns": None,
                 "system_chars": None, "session_chars": None, "messages": None,
                 "budget_chars": budget, "threshold_chars": budget,
                 "compaction_enabled": budget is not None,
                 "over_budget": None}
    try:
        stack = build_system_stack(
            context_dirs=resolve_context_dirs(),
            user_rules=resolve_user_rules(),
            capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
            runtime_facts=cli.resolve_runtime_facts())
        history = [m for m in Session(chat_session_path()).load()
                   if m.get("role") != "system"]
        # A FORGOTTEN message is not part of the context the next model call
        # sees, so it is not counted here either (D31) — the number stays the
        # REAL one (the loop's own metric over what is actually sent).
        history = visible_session_messages(
            history, directory=chat_sessions_dir())
        sys_chars = measure(stack)
        ses_chars = measure(history)
    except Exception as e:  # noqa: BLE001 — honest degradation, no numbers
        out["note"] = f"context read failed: {type(e).__name__}"
        return out
    used = sys_chars + ses_chars
    raw = used
    folded = 0
    if budget is not None and used > budget:
        # The loop folds before every model call, so the folded size is the
        # one that will actually be paid for. Fold the SAME list the loop
        # folds (system stack + turns, timer-suffixes and markers included)
        # and report what comes out.
        try:
            wire, folded = _fold_context(list(stack) + list(history), budget)
            used = measure(wire)
        except Exception:  # noqa: BLE001 — keep the honest raw number instead
            used, folded = raw, 0
    out.update(available=True, used_chars=used, raw_chars=raw,
               folded_turns=folded,
               system_chars=sys_chars, session_chars=ses_chars,
               messages=len(stack) + len(history),
               over_budget=(None if budget is None else used > budget))
    return out


def chat_history(limit: int = CHAT_HISTORY_LIMIT,
                 before: int | None = None) -> dict:
    """Read-only session view for GET /api/chat/history: user/assistant turns
    only (system constitution and tool payloads never leave the server),
    content capped at CHAT_HISTORY_CAP. Loopback read, no bearer needed.
    `context` (X14) rides along: session-level usage counters, never content.
    Car C1 (A-2): every message carries `id` — its ABSOLUTE index in the
    session file (Session.load() order, append-only = stable), the handle
    POST /api/chat {action:'rewind'|'fork'} resolves. Ids are only as fresh
    as this read: a clear/resume/fork renumbers, so the client re-reads
    history after any of them (it already does).

    Batch 4 item 4 (bounded history): `limit` caps how many rows this answer
    carries and `before` pages BACKWARD (only ids < `before`), so a session
    of thousands of rows is read as a window, not as a whole — the server
    parses the rows a page needs, the client renders the rows it fetched,
    and `has_more` says exactly whether an older page exists. `limit` is
    validated by read_page (1..500) and a bad value raises ValueError, which
    the HTTP layer answers 400.

    A FORGOTTEN message is not shown (D31): it leaves this face at once,
    while every other message keeps its absolute id (the ids stay the file's
    own indices, so a rewind/fork handle never points at the wrong row).
    The suppression check runs on EVERY page — paged or not, a tombstoned
    row cannot appear, and an unreadable ledger still fails closed to an
    empty answer. The transcript file itself is never rewritten — the line
    stays on disk."""
    suppression = message_suppression(chat_sessions_dir())
    if not suppression.available:
        return {"messages": [], "count": 0, "suppression": "unavailable",
                "note": memforget.LEDGER_UNAVAILABLE}

    def keep(m: dict) -> bool:
        """Membership of this page: a console turn row the owner may see.
        Runs inside read_page, so a rejected row still keeps its id."""
        if m.get("role") not in ("user", "assistant"):
            return False
        if not isinstance(m.get("content"), str):
            return False
        return message_is_visible(m, suppression)   # D31, every page

    page = read_page(chat_session_path(), limit, before=before, keep=keep)
    out = [{"id": idx, "role": m["role"],
            "content": m["content"][:CHAT_HISTORY_CAP]}
           for idx, m in page["messages"]]
    return {"messages": out, "count": len(out),
            "has_more": page["has_more"],
            "context": chat_context_usage()}


def chat_budget() -> int | None:
    """Compaction budget for a console turn: settings mycore.budget when it is
    a positive int (bool excluded), else the cli default — same rule as the
    TG service, so both channels compact at the same threshold."""
    raw = (load_settings().get("mycore") or {}).get("budget")
    if isinstance(raw, bool):
        raw = None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str) and raw.isascii() and raw.isdigit():
        return int(raw) if int(raw) > 0 else None
    return cli.DEFAULT_BUDGET_CHARS


def chat_model_whitelist() -> list[str]:
    """Wave 4 (X7): allowed ids for POST /api/chat {model} — the SAME rule
    service.ChatService._allowed_models enforces for the TG /model command:
    web/settings.json mycore.models (non-empty strings; empty/absent = the
    configured model only). It reads the very document that function reads
    (see the MYCORE_KEYS note: raw-file consumers and this merged view stay
    in agreement by construction), so a console turn can never accept an id
    the TG pipeline would refuse — one whitelist, no parallel grammar."""
    mc = load_settings().get("mycore")
    raw = mc.get("models") if isinstance(mc, dict) else None
    if isinstance(raw, list):
        out = [m for m in raw if isinstance(m, str) and m]
        if out:
            return out
    return [cli.resolve_model_config().model]


def _rotate_active_session() -> Path:
    """Move the live console session file into
    archive/<stem>.<stamp>[.<n>].jsonl and return where it went. Shared by
    {action:'clear'} and the X20 resume — ONE rotation rule, one archive
    namespace, one collision counter. Raises OSError to the caller (the
    source file is never half-moved: same-directory move is atomic)."""
    src = chat_session_path()
    arch = chat_sessions_dir() / "archive"
    arch.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time())
    dst = arch / f"{CHAT_SESSION_NAME}.{stamp}.jsonl"
    n = 0
    while dst.exists():
        n += 1
        dst = arch / f"{CHAT_SESSION_NAME}.{stamp}.{n}.jsonl"
    shutil.move(str(src), str(dst))
    return dst


def clear_chat_session() -> bool:
    """Archive the console session (POST /api/chat {action:'clear'}).
    Returns True when something was rotated."""
    if not chat_session_path().is_file():
        return False
    _rotate_active_session()
    return True


def resume_chat_session(sid: str) -> tuple[int, dict]:
    """X20 live session switch (POST /api/chat {action:'resume', id}).
    Returns (http_code, payload). Steps in this exact, crash-safe order:
      1. resolve `id` — SAME grammar + resolved-parent double-check export
         uses, scope = sessions root and archive/ only (400 bad grammar /
         404 unknown, id verbatim in details[0]); the id being the LIVE file
         answers an honest no-op 200 {resumed:false, reason:'already active'};
      2. copy the target to a temp name IN THE SESSIONS ROOT (same directory
         as the active file, so the commit rename is same-directory);
      3. rotate the current active session into archive/ — the exact rotation
         {action:'clear'} uses, so the old live session survives as a copy;
      4. rename the temp onto the active path (atomic within the directory);
      5. only NOW delete the target's source copy: it moved into the live
         slot, so the list never shows it twice (a failed unlink degrades to
         an extra listed copy — never data loss, reported as
         `leftover_source:true`).
    Failures at 2/3 leave the active file byte-identical (temp removed); a
    failure at 4 restores the archived copy to the active path first — so the
    live path always ends up either the original file or the new one, never
    half of each. Nothing is deleted before the switch has committed, so the
    operation is non-destructive: the previous live session is in archive/,
    the target's only copy becomes the live session. ONE stderr audit line per
    attempt (sanitized id only — grammar-safe charset, no newlines), zero
    message content, zero credentials.

    STAGE 6 — the resume is a FILE-level move, not a message-level read, so
    it copies the transcript BYTE for byte: the copy keeps the forgotten
    message's line on disk, exactly as D31 requires (the transcript file is
    never rewritten, and this switch DELETES the source copy — filtering it
    here would destroy the last on-disk copy of that line). The suppression
    still holds on every READ of the resumed file: the console history, the
    context usage, the model's context, the session list, the export and the
    owner profile all filter the message out (D31)."""
    root = chat_sessions_dir()
    active = chat_session_path()
    audit_id = re.sub(r"[^A-Za-z0-9._/-]", "?", str(sid))[:96]

    def _audit(result: str) -> None:
        sys.stderr.write(f"chat session resume id={audit_id} result={result}\n")

    try:
        target = session_file(root, sid)
    except ValueError as e:
        _audit("bad_id")
        return 400, {"error": "validation failed", "details": [str(e)]}
    except FileNotFoundError as e:
        _audit("not_found")
        return 404, {"error": "not found", "details": [str(e)]}
    # Car B-4 (docs/design/cross_terminal_continuity_design.md D3): the X20
    # move stays for the console's OWN sessions. A foreign id (a Telegram
    # chat, an archive of one) is refused here — resuming it would MOVE the
    # thread out of the terminal that owns it — and the answer names the
    # action that copies instead (`{action:'continue'}`).
    if continuity_mod.classify(sid) != continuity_mod.CONSOLE:
        _audit("foreign")
        return 400, {"error": "validation failed",
                     "details": ["not a console session — use action "
                                 "'continue' (it copies the latest turns and "
                                 "leaves the original where it is)"]}
    try:
        same_live = target == active.resolve()
    except OSError:
        same_live = False
    if same_live:
        _audit("noop")
        return 200, {"ok": True, "resumed": False, "id": str(sid),
                     "reason": "already active"}
    def _fail(result: str, detail: str) -> tuple[int, dict]:
        _audit(result)
        return 500, {"error": "resume failed", "details": [detail]}

    # 1. copy the target next to the active file — nothing committed yet
    # (wrap-up audit W2-02: the temp name carries entropy so a pre-planted
    # symlink at a predictable name can never be followed)
    stamp = int(time.time())
    tmp = root / f"{CHAT_SESSION_NAME}.resume-{stamp}.{os.urandom(4).hex()}.jsonl.tmp"
    n = 0
    while tmp.exists():
        n += 1
        tmp = root / f"{CHAT_SESSION_NAME}.resume-{stamp}.{os.urandom(4).hex()}.{n}.jsonl.tmp"
    try:
        shutil.copy2(str(target), str(tmp))
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        return _fail(f"copy_failed:{type(e).__name__}",
                     f"copy failed ({type(e).__name__})")
    # 2. rotate the live session into archive/ (clear semantics)
    archived: Path | None = None
    if active.is_file():
        try:
            archived = _rotate_active_session()
        except OSError as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            return _fail(f"archive_failed:{type(e).__name__}",
                         f"archive failed ({type(e).__name__})")
    # 3. commit: the temp becomes the live session (atomic rename)
    try:
        os.replace(str(tmp), str(active))
    except OSError as e:
        restored = True
        if archived is not None:
            try:
                shutil.move(str(archived), str(active))
                archived = None
            except OSError:
                restored = False
        try:
            tmp.unlink()
        except OSError:
            pass
        if not restored:
            return _fail(f"rename_failed:{type(e).__name__}",
                         f"rename failed ({type(e).__name__}) and the "
                         f"archived copy could not be restored — the live "
                         f"session is in archive/ only")
        return _fail(f"rename_failed:{type(e).__name__}",
                     f"rename failed ({type(e).__name__})")
    # 4. committed — drop the target's now-duplicated source copy
    leftover = False
    try:
        target.unlink()
    except OSError:
        leftover = True
    _audit("ok_leftover" if leftover else "ok")
    payload: dict = {"ok": True, "resumed": True, "id": str(sid),
                     "archived": archived is not None}
    if leftover:
        payload["leftover_source"] = True
    return 200, payload


# ------------------------------------- car C1 (A-2): rewind / fork ----------
def _pick_age_phrase(seconds: object) -> str:
    """English age phrase for the console receipt (server copy is English by
    policy; the Telegram side uses packs — `continuity.age_parts`.)"""
    unit, n = continuity_mod.age_parts(seconds)
    return {"now": "just now", "min": f"{n} min ago", "hour": f"{n} h ago",
            "day": f"{n} d ago"}.get(unit, "just now")


def chat_continue(sid: str) -> tuple[int, dict]:
    """POST /api/chat {action:'continue', id} — car B-4 (cross-terminal
    pick-up; docs/design/cross_terminal_continuity_design.md 3.2).

    Distinct from X20 `resume` on purpose:

      * `resume` MOVES a console session into the live slot (the file-level
        switch the console owns);
      * `continue` COPIES another terminal's latest turns into the LIVE
        console session and leaves the source exactly where it is.

    The rules (which rows, which caps, which sources, D31) live in
    `mycore.continuity`; this function only maps the module's machine reason
    onto HTTP and writes the English receipt row. It never rotates, never
    deletes, and opens the source for reading only. One stderr audit line per
    attempt (sanitized id, no content, no credentials)."""
    root = chat_sessions_dir()
    audit_id = re.sub(r"[^A-Za-z0-9._/-]", "?", str(sid))[:96]

    def _audit(result: str) -> None:
        sys.stderr.write(f"chat continue id={audit_id} result={result}\n")

    planned = continuity_mod.plan(root, sid, exclude=CHAT_SESSION_NAME,
                                 now=time.time())
    if not planned.get("ok"):
        reason = str(planned.get("reason") or "")
        _audit(reason or "unknown")
        if reason == "bad_id":
            return 400, {"error": "validation failed",
                         "details": ["id must be a session id from "
                                     "GET /api/sessions"]}
        if reason == "not_found":
            return 404, {"error": "not found",
                         "details": ["no session with that id"]}
        if reason == "same":
            return 200, {"ok": True, "bridged": False, "reason": "same",
                         "note": "that is this very conversation"}
        if reason == "nothing_to_carry":
            return 200, {"ok": True, "bridged": False,
                         "reason": "nothing_to_carry",
                         "note": "nothing readable (or everything in it was "
                                 "forgotten) — nothing was written"}
        if reason in ("channel", "other"):
            return 400, {"error": "validation failed",
                         "details": ["only the console and your own Telegram "
                                     "chats can be picked up"]}
        return 503, {"error": "continuation unavailable",
                     "details": ["the conversation or its forget ledger could "
                                 "not be read; nothing was written"]}
    where = "the console" if planned.get("terminal") == continuity_mod.CONSOLE \
        else f"a Telegram chat \u2026{continuity_mod.short_id(planned.get('id'))}"
    n = planned.get("turns") or 0
    receipt = (f"Picked up {'1 turn' if n == 1 else f'{n} turns'} from {where} "
               f"({_pick_age_phrase(planned.get('age_sec'))}). "
               "The original stays there.\n"
               f"Where it stopped: {planned.get('preview') or ''}")
    try:
        continuity_mod.apply(chat_session_path(), planned, receipt,
                             now=time.time())
    except OSError as e:
        _audit("write_failed")
        sys.stderr.write(f"chat continue write err={type(e).__name__}\n")
        return 500, {"error": "continuation failed",
                     "details": ["the transcript could not be written; "
                                 "nothing was changed"]}
    _audit("ok")
    return 200, {"ok": True, "bridged": True, "id": str(sid),
                 "terminal": planned.get("terminal"),
                 "turns": n, "rows": planned.get("rows"),
                 "chars": planned.get("chars"),
                 "truncated_rows": planned.get("truncated_rows"),
                 "receipt": receipt}


def rewind_chat_session(msg_id: object) -> tuple[int, dict]:
    """POST /api/chat {action:'rewind', id} — message-level edit-resend.
    Truncates the LIVE console session to `messages[:id]` (the selected
    USER message and everything after it are dropped — the client then
    sends the edited text as a normal turn). Returns (http_code, payload).

    Crash-safe in the X20 order: (1) write the prefix to an entropy tmp IN
    THE SESSIONS ROOT (nothing committed yet), (2) rotate the current live
    session into archive/ — the pre-rewind transcript survives byte-identical
    (non-destructive: the dropped tail is recoverable from archive/), (3)
    atomic rename onto the active path; a rename failure restores the
    archived copy first, so the live path always ends whole. Validation:
    `id` must be an int index (bool rejected) into the CURRENT message list,
    pointing at a `user` row (only the user's own question is re-sendable —
    an assistant anchor answers 400; use `fork` there). 400 bad id / not a
    user row · 404 out of range. ONE sanitized stderr audit line (index
    only, never content), like every other /api/chat action.

    A FORGOTTEN message is not carried into the new live session (D31): the
    kept prefix is filtered through the same session suppressor the history
    face uses. The pre-rewind transcript still survives byte-identically in
    archive/ — the honest D10 limit (nothing is deleted, the line stays on
    disk)."""
    audit_id = "-"
    if isinstance(msg_id, bool) or not isinstance(msg_id, int):
        sys.stderr.write("chat rewind id=- result=bad_id\n")
        return 400, {"error": "validation failed",
                     "details": ["id must be an integer message index"]}
    audit_id = str(msg_id)

    def _audit(result: str) -> None:
        sys.stderr.write(f"chat rewind id={audit_id} result={result}\n")

    root = chat_sessions_dir()
    active = chat_session_path()
    try:
        sess = Session(active)
        all_msgs = sess.load()
        meta = sess.meta()
    except OSError:
        _audit("read_failed")
        return 404, {"error": "not found",
                     "details": ["no live session to rewind"]}
    if not 0 <= msg_id < len(all_msgs):
        _audit("bad_range")
        return 404, {"error": "not found",
                     "details": ["message id out of range for this session"]}
    if all_msgs[msg_id].get("role") != "user":
        _audit("not_user")
        return 400, {"error": "validation failed",
                     "details": ["only a user message can be rewound "
                                 "(use fork to branch from any message)"]}
    msgs = all_msgs[:msg_id]                          # drop target + tail
    # A FORGOTTEN message is not carried into the new live session (D31).
    msgs = visible_session_messages(msgs, directory=root)
    stamp = int(time.time())
    tmp = root / f"{CHAT_SESSION_NAME}.rewind-{stamp}." \
               f"{os.urandom(4).hex()}.jsonl.tmp"
    try:
        write_session_file(tmp, meta, msgs)          # 1. prefix, not live yet
    except OSError as e:  # noqa: BLE001 — type name only
        _audit(f"tmp_failed:{type(e).__name__}")
        return 500, {"error": "rewind failed",
                     "details": [f"prefix write failed ({type(e).__name__})"]}
    archived: Path | None = None
    if active.is_file():
        try:
            archived = _rotate_active_session()      # 2. keep the old tail
        except OSError as e:  # noqa: BLE001 — type name only
            try:
                tmp.unlink()
            except OSError:
                pass
            _audit(f"archive_failed:{type(e).__name__}")
            return 500, {"error": "rewind failed",
                         "details": [f"archive failed ({type(e).__name__})"]}
    try:
        os.replace(str(tmp), str(active))            # 3. commit
    except OSError as e:  # noqa: BLE001 — type name only
        restored = True
        if archived is not None:
            try:
                shutil.move(str(archived), str(active))
                archived = None
            except OSError:
                restored = False
        try:
            tmp.unlink()
        except OSError:
            pass
        _audit(f"rename_failed:{type(e).__name__}:{int(restored)}")
        return 500, {"error": "rewind failed",
                     "details": ["rename failed — the live session was "
                                 + ("restored" if restored
                                    else "left in archive/")]}
    _audit("ok")
    return 200, {"ok": True, "id": msg_id,
                 "dropped": len(all_msgs) - len(msgs),
                 "archived": archived is not None}


def fork_chat_session(msg_id: object) -> tuple[int, dict]:
    """POST /api/chat {action:'fork', id} — branch INTO A NEW SESSION.
    Creates `<stem>.fork.<stamp>.jsonl` in the sessions root holding
    `messages[:id+1]` (the selected message INCLUDED — one rule for both
    roles: "everything up to and including this one"), the LIVE session
    byte-untouched (no rotation, no switch — the fork appears in
    GET /api/sessions and the client switches via the existing X20 resume
    when the user chooses to; that switch archives the original exactly
    like any session open). Crash-safe: entropy tmp + atomic rename, same
    directory. Validation mirrors rewind (int index, in range) but accepts
    ANY role. Returns {ok, id, kept} — `id` is the fork's session id.

    A FORGOTTEN message is not copied into the fork (D31): the forked head
    is filtered through the same session suppressor the history face uses,
    so a forgotten message never gets a second copy on disk. The live
    session is left byte-identical either way."""
    if isinstance(msg_id, bool) or not isinstance(msg_id, int):
        sys.stderr.write("chat fork id=- result=bad_id\n")
        return 400, {"error": "validation failed",
                     "details": ["id must be an integer message index"]}
    audit_id = str(msg_id)

    def _audit(result: str) -> None:
        sys.stderr.write(f"chat fork id={audit_id} result={result}\n")

    root = chat_sessions_dir()
    try:
        meta, msgs = read_head(chat_session_path(), msg_id + 1)
    except ValueError:
        _audit("bad_range")
        return 404, {"error": "not found",
                     "details": ["message id out of range for this session"]}
    except OSError:
        _audit("read_failed")
        return 404, {"error": "not found",
                     "details": ["no live session to fork"]}
    # A FORGOTTEN message is not copied into the fork (D31) — the same
    # suppressor the history face uses.
    msgs = visible_session_messages(msgs, directory=root)
    stamp = int(time.time())
    sid = f"{CHAT_SESSION_NAME}.fork.{stamp}"
    dst = root / f"{sid}.jsonl"
    n = 0
    while dst.exists():                              # same-second collisions
        n += 1
        sid = f"{CHAT_SESSION_NAME}.fork.{stamp}.{n}"
        dst = root / f"{sid}.jsonl"
    try:
        write_session_file(dst, meta, msgs)          # atomic within root
    except OSError as e:  # noqa: BLE001 — type name only
        _audit(f"write_failed:{type(e).__name__}")
        return 500, {"error": "fork failed",
                     "details": [f"fork write failed ({type(e).__name__})"]}
    _audit("ok")
    return 200, {"ok": True, "id": sid, "kept": len(msgs)}


# ------------------------------------------- Wave 6 delta2: X12 auto-prune ---
# Opt-in session auto-prune (settings mycore.session_prune_days; 0/absent =
# off — the same opt-in stance as upstream). Audit P2: a READ never deletes.
# GET /api/sessions only REPORTS the prune state (docs/features/
# console_chat.md already promised "read-only surface: pruning only ever
# happens through the setting"); the actual deletion runs on the EXPLICIT
# paths only — a settings write that touches the key (force=True) and one
# run at process start (main()). The disk advisory is ONE-SHOWN per console
# process: the first observation of free space under DISK_LOW_FREE reports
# it, then stays silent — a nag that never stops is a bug, not a warning.

_PRUNE_LOCK = threading.Lock()
_PRUNE_STATE: dict = {"ran_at": 0.0,
                      "result": {"removed": 0, "kept": 0, "freed": 0,
                                 "errors": 0},
                      "advisory_sent": False}


def session_prune_days() -> int:
    """Threshold from settings: a positive int in 1..PRUNE_DAYS_MAX, else 0
    (off). Bools and hand-edited junk read as off — fail-silent, never a
    crash, never a delete."""
    raw = (load_settings().get("mycore") or {}).get("session_prune_days")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return 0
    return raw if 1 <= raw <= PRUNE_DAYS_MAX else 0


def disk_low_advisory(free: int | None) -> str | None:
    """X12 advisory text for `free` bytes; None = healthy or unknown (a
    failed disk_usage must never fake a warning). Pure, so the test suite
    pins both sides without filling a disk."""
    if free is None or free >= DISK_LOW_FREE:
        return None
    gib = max(int(free) // (1024 ** 3), 0)
    return (f"disk space low: {gib} GiB free — sessions and generated images "
            f"keep growing; enable session auto-prune (Settings -> Model) "
            f"or free space")


def session_prune_view(force: bool = False) -> dict:
    """X12 read face: current prune state — never a delete on its own
    (audit P2: the list read is pure; the advisory probe is a stat, not a
    write). Returns {enabled, days, removed, kept, freed, errors, ran_at,
    advisory} — honest zeros before the first explicit run.

    ``force=True`` means "an explicit caller owns this moment": the
    settings write that changed the key (apply now) and the one boot-time
    run. Only then does a prune happen — a GET caller can never make this
    function delete anything, no matter how often it polls. Never raises."""
    days = session_prune_days()
    now = time.time()
    with _PRUNE_LOCK:
        if days > 0 and force:
            try:
                res = prune_old(chat_sessions_dir(), days,
                                keep=(CHAT_SESSION_NAME,))
            except Exception as e:  # noqa: BLE001 — fail-soft, class only
                sys.stderr.write(f"session prune failed "
                                 f"err={type(e).__name__}\n")
                res = {"removed": 0, "kept": 0, "freed": 0, "errors": 1}
            _PRUNE_STATE["ran_at"] = now
            _PRUNE_STATE["result"] = res
            sys.stderr.write(f"session prune days={days} "
                             f"removed={res.get('removed', 0)} "
                             f"freed={res.get('freed', 0)}\n")
        out = {"enabled": days > 0, "days": days,
               "ran_at": _PRUNE_STATE["ran_at"] or None}
        out.update(_PRUNE_STATE["result"])
        if _PRUNE_STATE["advisory_sent"]:
            out["advisory"] = None                 # already had its one shot
            return out
        free: int | None = None
        for probe in (chat_sessions_dir(), mycore_state_dir(), REPO):
            try:
                free = shutil.disk_usage(probe).free
                break
            except OSError:
                continue
        adv = disk_low_advisory(free)
        if adv:
            _PRUNE_STATE["advisory_sent"] = True
        out["advisory"] = adv
        return out


def content_blocks_text(blocks: list) -> str:
    """X16: multimodal content blocks -> plain text: text parts joined, each
    image part an honest '[image]' marker (no base64, no URL ever re-enters
    the session file or an export)."""
    parts: list[str] = []
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif block.get("type") == "image_url":
            parts.append("[image]")
    return " ".join(parts)


def vision_rejection_note(text: str) -> str:
    """X16 honest degradation: an image-attached turn that ended in a model
    error carrying an HTTP 4xx was REFUSED by the endpoint — for an image
    payload that means no vision support, and we say so instead of implying
    an answer exists. Non-4xx failures (transport, timeout) get no note: the
    image was not proven to be the cause."""
    note = text or ""
    if "HTTP 4" in note:
        return note + (" [vision: the endpoint rejected the image input "
                       "with HTTP 4xx — image understanding (vision) "
                       "appears unsupported on this endpoint]")
    return note


# ------------------------------------------------------- webhook inbound ---
# The console answers POST /api/channels/webhook synchronously: one
# in-process turn on a webhook-OWNED session (never the console "web"
# session), no SSE — the HTTP response body itself carries the reply.

_webhook_batchers: dict = {}
_webhook_batcher_lock = threading.Lock()


def _webhook_batcher(window: float, max_batch: int) -> "eventbatch.Batcher":
    key = (round(window, 3), int(max_batch))
    with _webhook_batcher_lock:
        b = _webhook_batchers.get(key)
        if b is None:
            def _runner(sender, merged, items):
                res = _run_webhook_turn(merged, sender)
                if res.stop == "model_error":
                    return {"ok": False, "error": "turn failed"}
                return {"ok": True, "reply": res.text,
                        "merged_count": len(items)}
            b = eventbatch.Batcher(window, _runner, max_batch=max_batch)
            # The actual runner is installed per submit by RebindingBatcher:
            _webhook_batchers[key] = b
        return b


def _webhook_session_path(sender: str) -> Path:
    """Session file for the logical key webhook:<sender|default>. ':' is not
    a portable file-name character, so it maps to '_' on disk."""
    key = f"webhook:{sender or 'default'}"
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", key)
    return chat_sessions_dir() / f"{stem}.jsonl"


def _run_webhook_turn(text: str, sender: str):
    """Drive one turn synchronously on the webhook session and return the
    TurnResult (reply text through res.text). Model/tool failures are an
    honest stop, never an exception; a failed turn persists nothing so the
    caller can retry without a poisoned session."""
    cfg = cli.resolve_model_config()
    path = _webhook_session_path(sender)
    sess = Session(path)
    history = sess.load()
    if not history and not sess.meta():
        sess = Session.create(path, meta={"model": cfg.model})
        history = []
    history = [m for m in history if m.get("role") != "system"]
    # A FORGOTTEN message never reaches the model (D31) — the webhook leg
    # reads the same transcripts as every other face.
    history = visible_session_messages(
        history, directory=chat_sessions_dir())

    stack = build_system_stack(
        context_dirs=resolve_context_dirs(),
        user_rules=resolve_user_rules(),
        capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
        runtime_facts=cli.resolve_runtime_facts(cfg.model))
    messages = stack + history
    pre_ids = {id(m) for m in messages}
    messages.append({"role": "user", "content": text})

    res = run_turn(messages, ChatClient(cfg, chat_key="console").chat,
                   build_registry(disabled=resolve_disabled_tools()),
                   budget_chars=chat_budget())
    if res.stop == "model_error":
        return res  # nothing persisted: the session stays retry-clean
    delta = [m for m in messages
             if id(m) not in pre_ids and m.get("role") != "system"]
    try:
        sess.append_many(delta)
    except OSError as e:  # noqa: BLE001 — reply stays honest, log only the type
        sys.stderr.write(f"webhook session append failed err={type(e).__name__}\n")
    return res


_rate_resume_lock = threading.Lock()


def _resume_console_rate_limit(key: str) -> None:
    """One scheduled console continuation (P2-1, web leg).

    Runs the same console session/stack contract as /api/chat in a daemon
    thread; tools already executed are in the persisted transcript, so no
    action is replayed. A second limit schedules the next window."""
    if not _rate_resume_lock.acquire(blocking=False):
        return
    try:
        cfg = cli.resolve_model_config()
        path = chat_session_path()
        sess = Session(path)
        history = sess.load()
        if not history and not sess.meta():
            sess = Session.create(path, meta={"model": cfg.model})
            history = []
        history = [m for m in history if m.get("role") != "system"]
        history = visible_session_messages(history,
                                           directory=chat_sessions_dir())
        stack = build_system_stack(
            context_dirs=resolve_context_dirs(),
            user_rules=resolve_user_rules(),
            capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
            runtime_facts=cli.resolve_runtime_facts(cfg.model))
        messages = stack + history + [{
            "role": "user",
            "content": ("[mycore: usage-limit continuation — continue the "
                        "unfinished task from where you stopped; tool "
                        "results already in the conversation are complete]")}]
        pre_ids = {id(m) for m in messages}
        rescheduled = {"yes": False}
        def _again(info: dict) -> bool:
            try:
                ratelimit_mod.schedule(key, float(info.get("wait_sec") or 30.0),
                                       str(info.get("partial") or ""))
                rescheduled["yes"] = True
                return True
            except Exception:  # noqa: BLE001
                return False
        reg = build_registry(disabled=resolve_disabled_tools())
        res = run_turn_bounded(
            messages, ChatClient(cfg, chat_key="console").chat, reg,
            budget_chars=chat_budget(), rate_limit_wait=_again,
            state_key=chat_turn_key())
        if res.stop == "final":
            delta = [m for m in messages
                     if id(m) not in pre_ids and m.get("role") != "system"]
            try:
                sess.append_many(delta)
            except OSError:
                pass
            ratelimit_mod.clear(key)
            sys.stderr.write("console rate-limit continuation final\n")
        elif not rescheduled["yes"]:
            ratelimit_mod.clear(key)
            sys.stderr.write("console rate-limit continuation stop="
                             + str(res.stop) + "\n")
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("console rate-limit resume failed err="
                         + type(e).__name__ + "\n")
        ratelimit_mod.clear(key)
    finally:
        _rate_resume_lock.release()


def _rate_limit_loop() -> None:
    while True:
        time.sleep(5)
        try:
            for row in ratelimit_mod.load_pending():
                key = str(row.get("key") or "")
                if not key.startswith("console:") or row.get("cancelled"):
                    continue
                pend = ratelimit_mod.pending_for(key)
                if pend and pend.get("due_now"):
                    # Claim before running (schedule() re-creates on another
                    # limit window inside _resume_console_rate_limit).
                    ratelimit_mod.clear(key)
                    threading.Thread(target=_resume_console_rate_limit,
                                     args=(key,), daemon=True,
                                     name="rate-limit-resume").start()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("rate-limit loop err=" + type(e).__name__ + "\n")


def _startup_state_gc() -> None:
    try:
        res = stategc.prune_state()
        if res.get("total"):
            sys.stderr.write("state gc removed=" + str(res["total"]) + "\n")
    except Exception:  # noqa: BLE001
        pass


def collect_channels() -> dict:
    """GET /api/channels — adapter status rows, honestly degraded to an empty
    list plus a note when the channel module is not importable (still in
    development) or violates its contract. Never fabricates rows.
    Every row additionally carries `inbound_health` —
    {healthy: true|false|null, last_ok_age_sec, consec_fails, cursor} — the
    E3 poll-health view (null = never polled / unreadable = honest unknown,
    never a guessed false). The field is OMITTED entirely when the health
    read fails (shape-hide: the console shows nothing rather than a lie);
    existing row fields are never altered. Row-level `outbound_health` —
    {ever, ok_age_sec, fail_age_sec, ok_count, fail_count, consec_fails,
    last_reason} — is the car X-1 delivery record: `ever` is the only proof a
    route was ever attempted, and a route with `ok_count` 0 has never carried
    a message no matter how configured it reads. Omitted (never null) when the
    record cannot be read.
    Wave 4 (X8): the top-level `webhook` block is READ-ONLY inbound endpoint
    truth — the loopback address of POST /api/channels/webhook plus a
    secret_configured BOOL. The slot VALUE never enters this frame; the route
    itself lives in this file, so the facts answer even when the channel
    module does not."""
    webhook_facts = {
        "url": f"http://{HOST}:{PORT}/api/channels/webhook",
        "secret_configured": bool(read_env_slot("CHANNEL_WEBHOOK_SECRET")),
    }
    try:
        from mycore import channels as _channels
    except Exception as e:  # noqa: BLE001 — module may not exist yet
        sys.stderr.write(f"channels status unavailable err={type(e).__name__}\n")
        return {"channels": [], "note": "channel module unavailable",
                "webhook": webhook_facts}
    try:
        settings = load_settings()
        rows = _channels.status(settings, REPO)
    except Exception as e:  # noqa: BLE001 — status must never take the console down
        sys.stderr.write(f"channels status failed err={type(e).__name__}\n")
        return {"channels": [], "note": "channel status unavailable",
                "webhook": webhook_facts}
    if not isinstance(rows, list):
        return {"channels": [], "note": "channel status unavailable",
                "webhook": webhook_facts}
    try:
        health = _channels.inbound_health_map(settings, REPO)
    except Exception:  # noqa: BLE001 — honest absence, rows stay untouched
        health = {}
    if isinstance(health, dict):
        for row in rows:
            view = health.get(row.get("name")) if isinstance(row, dict) else None
            if isinstance(view, dict):
                row["inbound_health"] = view
    # Car X-1: the outbound twin. Inbound health says "we can still hear";
    # this says "we were ever heard". Same shape-hide rule: a failed read
    # omits the field so the console shows nothing rather than a guess, and
    # the vocabulary is the module's closed set — no provider text rides here.
    try:
        out_health = _channels.outbound_health_map(settings, REPO)
    except Exception:  # noqa: BLE001 — honest absence, rows stay untouched
        out_health = {}
    if isinstance(out_health, dict):
        for row in rows:
            view = (out_health.get(row.get("name"))
                    if isinstance(row, dict) else None)
            if isinstance(view, dict):
                row["outbound_health"] = view
    # Car X-2: the credential check. "Was anything delivered" (X-1) and "does
    # the key work" are different claims; this field is only ever written by an
    # explicit POST /api/channels/verify, never by page load. Shape-hide again:
    # a missing or corrupt record reads as {checked: false}, and a failed map
    # read omits the field entirely.
    try:
        verify = _channels.verify_map(settings, REPO)
    except Exception:  # noqa: BLE001 — honest absence, rows stay untouched
        verify = {}
    if isinstance(verify, dict):
        for row in rows:
            view = (verify.get(row.get("name"))
                    if isinstance(row, dict) else None)
            if isinstance(view, dict):
                row["credential_check"] = view
    # Car AA-1: static topology. "Enabled + configured" is a setting, not a
    # promise: a bot with no channel_ids, a webhook over plain http to a
    # remote host, an SMTP port that disagrees with its TLS mode — each is
    # decidable from this machine's own settings, with no network call and
    # no credential value. Shape-hide again: a failed read omits the field so
    # the console shows nothing rather than a guess.
    try:
        topo = _channels.topology_map(settings, REPO)
    except Exception:  # noqa: BLE001 — honest absence, rows stay untouched
        topo = {}
    if isinstance(topo, dict):
        for row in rows:
            view = (topo.get(row.get("name"))
                    if isinstance(row, dict) else None)
            if isinstance(view, list) and view:
                row["topology"] = view
    out: dict = {"channels": rows, "webhook": webhook_facts}
    # Car AD-1: the shared-thread block, normalized by the SAME module the
    # service reads — the console renders `bridges` (members, mirror state)
    # and `problems` (the closed refusal vocabulary) instead of re-implementing
    # the grammar in JavaScript. Read from the STORED document, not the
    # validated view: a hand-edited block that the settings grammar refuses is
    # exactly the one the owner needs to be told about. A failed read omits the
    # field (shape-hide, as everywhere else on this frame).
    try:
        stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        block = stored.get("channels") if isinstance(stored, dict) else None
        out["bridges"] = bridges_mod.normalize(
            block if isinstance(block, dict) else {})
    except Exception:  # noqa: BLE001 — honest absence, rows stay untouched
        pass
    return out


# Local fallback route table for POST /api/channels/send validation, used only
# when mycore.channels is not importable (documented route order; the module's
# CHANNELS tuple is authoritative whenever it loads).
_SEND_ROUTES_FALLBACK = ("discord", "slack", "email", "webhook",
                         "dingtalk", "feishu", "wechat", "whatsapp", "signal")


def channel_routes() -> tuple[str, ...]:
    """Known channel routes — mycore.channels.CHANNELS when importable,
    else the local fallback so validation still fails closed with an honest
    list of names."""
    try:
        from mycore import channels as _channels
        routes = tuple(_channels.CHANNELS)
        if routes:
            return routes
    except Exception:  # noqa: BLE001 — fallback keeps validation honest
        pass
    return _SEND_ROUTES_FALLBACK


# ------------------------------------------------- car 4a-W /v1 + catalog --


def _approx_tokens(chars: int) -> int:
    """Declared approximate token count = ceil(chars/4). We run no tokenizer:
    this is a documented heuristic (docs/features/openai_api_server.md),
    never a claim of exactness."""
    return (chars + 3) // 4 if chars > 0 else 0


def _usage_block(prompt_chars: int, completion_chars: int) -> dict:
    """OpenAI `usage` built from the chars/4 approximation (both sides);
    total is always the exact sum of the two reported integers."""
    p = _approx_tokens(prompt_chars)
    c = _approx_tokens(completion_chars)
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


def _openai_content_text(content) -> str | None:
    """OpenAI content value -> plain text: a string passes; an array of
    {type:'text', text} parts is concatenated; anything else (multimodal
    parts) is not representable on this path (None)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text") for p in content
                 if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "".join(parts) if parts else None
    return None


def _fold_openai_messages(messages) -> tuple[str, list[dict], str]:
    """Fold a request `messages` array into (client_system, history, input).
    Rules (feature doc):
      * the array must be non-empty and END with a user message carrying
        text — that message is this turn's input;
      * client "system" messages concatenate into one supplementary line
        appended AFTER our own system stack;
      * earlier user/assistant messages become request history, in order;
      * other roles (tool/function) and unrepresentable contents are dropped
        — v1 carries no client-side tool transcripts.
    ValueError messages are vetted: they never echo request content."""
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty array")
    for m in messages:
        if not isinstance(m, dict) or not isinstance(m.get("role"), str):
            raise ValueError("each message must be an object with a string role")
    last = messages[-1]
    if last.get("role") != "user":
        raise ValueError("messages must end with a user message")
    text = _openai_content_text(last.get("content"))
    if text is None or not text.strip():
        raise ValueError("the final user message must carry non-empty text")
    sys_parts: list[str] = []
    history: list[dict] = []
    for m in messages[:-1]:
        role = m.get("role")
        body = _openai_content_text(m.get("content"))
        if not body:
            continue
        if role == "system":
            if body.strip():
                sys_parts.append(body.strip())
        elif role in ("user", "assistant"):
            history.append({"role": role, "content": body})
    return "\n\n".join(sys_parts), history, text.strip()


# ------------------------- P1-5 directory reads never run the MCP attach ---
# Building the live registry is the ONLY place the MCP attach handshake
# happens (network POST with the owner's configured headers, stdio child
# processes). GET /api/capabilities and the skills-availability projection
# are DIRECTORY reads on a no-auth loopback route, so they must not be able
# to trigger it on demand. One in-process snapshot, TTL-bounded:
#   * a fresh snapshot (<= _REG_TTL old) is served as-is;
#   * an EXPIRED snapshot is served too, honestly marked `stale` — an
#     anonymous read never rebuilds;
#   * only a request carrying a valid WEB_TOKEN Bearer (`refresh=True`)
#     rebuilds on demand;
#   * a process with NO snapshot at all answers `unavailable` to an
#     anonymous read and builds only for a Bearer (audit P1-⑥: a cold
#     start is not a build licence — two anonymous readers could stack
#     builds, and a failing build had no honest negative answer).
# No lock is held while building, so a refresh never blocks a concurrent
# read, and a failed build keeps the previous snapshot instead of caching a
# lie (and never caches a success it did not produce). The console sends
# its Bearer on both routes, so its page keeps the full, current list.
# E-car P2-④: the BUILD itself is serialized on `_reg_build_lock`. Two
# Bearer refreshes used to build concurrently — two attach handshakes and
# an older build could land on top of a newer one. The lock is taken ONLY
# on the privileged (Bearer) path, and the waiter re-reads the cache first:
# it returns the snapshot the winner just wrote instead of building again
# (one build, both answers `live`). F-car P2-3: the winner PUBLISHES its
# snapshot before releasing that lock, so the waiter can never re-read an
# empty cache in the unlock→publish gap and build a second time. An
# anonymous read never touches the build lock, so a directory read still
# never blocks behind an in-flight build.
_REG_TTL = 60.0
_reg_lock = threading.Lock()
_reg_build_lock = threading.Lock()      # E-car P2-④: builds are serialized
_reg_cache: dict = {"snapshot": None}


def _build_registry_snapshot() -> dict | None:
    """One live registry build (THE attach point). None = failed, so the
    caller keeps whatever snapshot it already has."""
    try:
        reg = build_registry(disabled=resolve_disabled_tools())
        fns = reg.schema()
    except Exception as e:  # noqa: BLE001 — catalog must not fail the console
        sys.stderr.write(f"capabilities tools failed err={type(e).__name__}\n")
        return None
    return {
        "tools": [{"name": f.get("function", {}).get("name", ""),
                   "description": f.get("function", {}).get("description", "")}
                  for f in fns if isinstance(f, dict)],
        "exchange_note": getattr(reg, "exchange_note", None),
        "ts": time.time(),
    }


def registry_snapshot(*, refresh: bool) -> tuple[list[dict], object, str]:
    """(tools, exchange_note, state) for a directory read of the catalog.
    `state` is `live` (built/refreshed now or within the TTL), `stale`
    (expired snapshot served instead of rebuilding) or `unavailable` (no
    snapshot at all). Never raises, never blocks on another caller's build.

    Audit P1-⑥: an EMPTY snapshot is never filled in by an anonymous read —
    `unavailable` is the honest answer and the build count stays 0. Only a
    valid Bearer (`refresh=True`) builds; a failed build caches nothing, so
    the next Bearer read can retry. The lock covers the CACHE REFERENCE
    only, never a build: a reader never waits on a build in flight.

    Audit P2-④ (E-car): BUILDS are serialized on `_reg_build_lock`. The
    second Bearer to arrive WAITS (it is a privileged refresh, not a
    directory read) and then reuses the snapshot the winner just wrote —
    the builder is called exactly once and both callers answer `live`.
    F-car P2-3: the winner's cache write happens BEFORE the lock is
    released (the unlock→publish window is where a second build used to
    slip in). Anonymous reads take neither lock, so the read path is never
    blocked."""
    now = time.time()
    with _reg_lock:
        snap = _reg_cache["snapshot"]
    if snap is not None and not refresh:
        fresh = (now - snap["ts"]) < _REG_TTL
        return (list(snap["tools"]), snap.get("exchange_note"),
                "live" if fresh else "stale")
    if snap is None and not refresh:
        return [], None, "unavailable"   # P1-⑥: never build for an anonymous read
    with _reg_build_lock:
        # P2-④: a concurrent Bearer may have built while we waited — its
        # snapshot is the freshest answer, so reuse it (no second attach).
        with _reg_lock:
            snap = _reg_cache["snapshot"]
        if snap is not None and (time.time() - snap["ts"]) < _REG_TTL:
            return (list(snap["tools"]), snap.get("exchange_note"), "live")
        built = _build_registry_snapshot()
        # F-car P2-3: the PUBLISH happens INSIDE the build lock. The old
        # order (release, THEN publish) left a window where the waiter
        # acquired the lock, re-read a still-empty cache and built a SECOND
        # time — the exact race this lock exists to close. An anonymous
        # read still takes only `_reg_lock` (a reference copy, never a
        # build), so nothing deadlocks and no directory read blocks behind
        # an in-flight build.
        if built is None:
            with _reg_lock:
                old = _reg_cache["snapshot"]
            if old is None:
                return [], None, "unavailable"
            return list(old["tools"]), old.get("exchange_note"), "stale"
        with _reg_lock:
            _reg_cache["snapshot"] = built
    return list(built["tools"]), built.get("exchange_note"), "live"


def collect_capabilities(*, refresh: bool = False) -> dict:
    """GET /api/capabilities — read-only capability catalog (same no-auth
    contract as /api/status). Every field is a name/count/boolean derived
    from config presence: no credential value, no token-bearing URL, nothing
    from secrets.env ever serializes here (the smoke asserts it).
    `refresh=True` (a valid Bearer) is the ONLY way a caller can make this
    rebuild the live registry — see registry_snapshot (P1-5)."""
    settings = load_settings()
    cfg = None
    try:
        cfg = cli.resolve_model_config()
        model, upstreams_ok = cfg.model, bool(getattr(cfg, "upstreams", ()))
    except Exception as e:  # noqa: BLE001 — catalog must not fail the console
        sys.stderr.write(f"capabilities model config failed err={type(e).__name__}\n")
        model, upstreams_ok = None, False
    # v0.5.55 gateway knobs: rotation mode, global rate caps and the size of
    # the resolved chain — names/counts/booleans only (same catalog contract).
    gateway_blk = {
        "rotation": getattr(cfg, "rotation", ""),
        "max_rpm": getattr(cfg, "max_rpm", 0),
        "max_tpm": getattr(cfg, "max_tpm", 0),
        "endpoints_count": len(getattr(cfg, "upstreams", ()) or ()),
        # v0.5.124: how many endpoints declare their own caps (a count, not
        # the values — the catalog stays a names/counts/booleans contract).
        "endpoint_caps_count": len(getattr(cfg, "endpoint_caps", lambda: {})()),
    }
    # MCP: server NAMES + count only (config carries urls/env-slot refs —
    # the parse is ours; the catalog never echoes the raw config).
    mcp_block: dict = {"count": 0, "names": []}
    try:
        servers = mcp.parse_config(mcp.raw_config(REPO))
        mcp_block = {"count": len(servers), "names": [s.name for s in servers]}
    except ValueError:
        mcp_block["count"] = 0
        mcp_block["names"] = []
        mcp_block["note"] = "mcp config invalid"  # honest, reason-free
    # Official (curated) mounts are a SEPARATE closed registry — ids only,
    # never the raw list, never a url or command (phase-2 opt-in; community
    # MCP banned by owner ruling). The frontend reads `names` only; this
    # key keeps the capabilities record honest about the curated lane.
    try:
        official = mcp.parse_official_mounts(mcp.raw_official_config(REPO))
        mcp_block["official"] = [s.name for s in official]
    except ValueError:
        mcp_block["official"] = []
        mcp_block["official_note"] = "mcp_official config invalid"
    # Tools: names + descriptions from the registry SNAPSHOT (P1-5) — the
    # live build, and with it the MCP attach handshake, is not something an
    # anonymous directory read may trigger.
    tools, exchange_note, tools_state = registry_snapshot(refresh=refresh)
    # Skills: frontmatter records (read, never executed) — same source as
    # the console gallery.
    skills = [{"name": s.get("name", ""), "description": s.get("desc", "")}
              for s in collect_skills().get("skills", [])
              if isinstance(s, dict)]
    # Channels: enabled/configured NAME lists only — configured() consults
    # slot presence; no slot value is read into this payload.
    rows = collect_channels().get("channels")
    rows = rows if isinstance(rows, list) else []
    channels = {
        "all": list(channel_routes()),
        "enabled": [r.get("name") for r in rows
                    if isinstance(r, dict) and r.get("enabled")],
        "configured": [r.get("name") for r in rows
                       if isinstance(r, dict) and r.get("configured")],
    }
    # Hooks: configured events from the settings hooks block (absent block =
    # empty list — honest before the event-hooks car lands).
    hooks = settings.get("hooks")
    events = (sorted(k for k, v in hooks.items()
                     if isinstance(v, list) and v)
              if isinstance(hooks, dict) else [])
    # Cron: registry size from the scheduler state file (absent/corrupt = 0).
    try:
        from mycore import scheduler as _scheduler
        jobs = len(_scheduler.load_jobs(_scheduler.default_jobs_path()))
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"capabilities cron failed err={type(e).__name__}\n")
        jobs = 0
    # Frontend coverage 1.3: env-var NAMES exported into this process (names
    # only — a value may carry credentials) + the known-tool catalog the
    # tools_off checkboxes are rendered from.
    env_overrides = [n for n in ENV_OVERRIDE_VARS
                     if os.environ.get(n, "").strip()]
    known_tools = sorted(KNOWN_TOOL_NAMES)
    # Browser automation (car 4b): availability probe only — no launch, and
    # the six tools register in `tools` above IFF this returns True.
    try:
        from mycore import browser as _browser
        browser = {"available": _browser.available()}
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"capabilities browser failed err={type(e).__name__}\n")
        browser = {"available": False, "note": "browser probe failed"}
    # Terminal backend (car 4b): parsed KIND of settings mycore.shell only —
    # the raw spec (user@host, identity path) never serializes here.
    try:
        shell_spec = (settings.get("mycore") or {}).get("shell") or ""
        backend = terminal.parse(str(shell_spec)).kind
        terminal_blk = {"backend": backend, "spec_set": bool(str(shell_spec).strip())}
    except ValueError:
        terminal_blk = {"backend": None, "spec_set": True,
                        "note": "mycore.shell invalid"}
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"capabilities terminal failed err={type(e).__name__}\n")
        terminal_blk = {"backend": None, "spec_set": False,
                        "note": "terminal probe failed"}
    # Zero-key onboarding (car 4b): local model server detection, names only.
    # Probes are loopback with a 0.5s cap each; userinfo (if an operator ever
    # put credentials in an override URL) is stripped before serializing.
    try:
        from mycore import localmodels as _localmodels
        detected = []
        for entry in _localmodels.probe():
            url = str(entry.get("base_url") or "")
            parts = urllib.parse.urlsplit(url)
            if parts.username or parts.password:
                host = parts.hostname or ""
                netloc = (f"[{host}]:{parts.port}" if ":" in host else
                          f"{host}:{parts.port}" if parts.port else host)
                url = urllib.parse.urlunsplit(
                    (parts.scheme, netloc, parts.path, parts.query, ""))
            detected.append({"kind": str(entry.get("kind") or "local"),
                             "base_url": url,
                             "model": str(entry.get("model") or "")})
        local_models = {"count": len(detected), "detected": detected}
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"capabilities local_models failed err={type(e).__name__}\n")
        local_models = {"count": 0, "detected": [], "note": "probe failed"}
    # W1/W2 web3: exchange block — venue rows exactly as mycore.exchanges
    # returns them (names/kinds/booleans/sentences only, never a slot
    # value), the exchange_* tools present in the live registry, and the
    # registry's honest note when the account tools are withheld. W2 flips
    # the top-level promise from read-only to the REAL surface: three CEX
    # venues carry orders, and only through prepare -> console approval ->
    # execute; withdrawals and on-chain transfers do not exist here.
    # Fail-soft like every other probe: a broken module degrades to an empty
    # block + one stderr line, never a 500.
    ex_tools = [str(t.get("name", "")) for t in tools
                if str(t.get("name", "")).startswith("exchange_")]
    order_gate = "prepare -> console approval -> execute"
    try:
        from mycore import exchanges as _exchanges
        exchange_blk = {"read_only": False,
                        "orderable": list(_exchanges.ORDERABLE_VENUES),
                        "order_gate": order_gate,
                        "withdrawals": False,
                        "onchain_transfers": False,
                        "venues": list(_exchanges.catalog()),
                        "tools": ex_tools,
                        "note": exchange_note}
    except Exception as e:  # noqa: BLE001 — probe must never break the catalog
        sys.stderr.write(f"capabilities exchange probe failed err={type(e).__name__}\n")
        exchange_blk = {"read_only": False, "orderable": [],
                        "order_gate": order_gate, "withdrawals": False,
                        "onchain_transfers": False, "venues": [],
                        "tools": ex_tools, "note": "exchange probe failed"}
    # W2 web3 block: the auto-approval caps plus the plan counters — pure
    # numbers and one date, no credential, no venue data. Fail-soft: same
    # keys with zeroed values + an honest note, never a 500.
    try:
        from mycore import exchanges as _web3
        th = _web3.thresholds(settings)
        summ = _web3.plan_summary()
        web3_blk = {"auto_usd_per_tx": float(th.get("per_tx") or 0.0),
                    "auto_usd_daily": float(th.get("daily") or 0.0),
                    "pending_plans": int(summ.get("pending_plans") or 0),
                    "approved_plans": int(summ.get("approved_plans") or 0),
                    "spent_today_usd": float(summ.get("spent_today_usd") or 0.0),
                    "ledger_day": str(summ.get("ledger_day") or "")}
    except Exception as e:  # noqa: BLE001 — probe must never break the catalog
        sys.stderr.write(f"capabilities web3 probe failed err={type(e).__name__}\n")
        web3_blk = {"auto_usd_per_tx": 0.0, "auto_usd_daily": 0.0,
                    "pending_plans": 0, "approved_plans": 0,
                    "spent_today_usd": 0.0, "ledger_day": "",
                    "note": "web3 probe failed"}
    # 0.5.44 mission summary: counts + tier only (fail-soft). Goal text stays
    # off the no-auth catalog — the board lives at GET /api/mission.
    try:
        _mreg = mission.load(mission.default_path())
        _mact = mission.active_mission(_mreg)
        _mblock = settings.get("mission")
        _mtier = _mblock.get("reporting") if isinstance(_mblock, dict) else None
        if _mtier not in mission.REPORTING_TIERS:
            _mtier = mission.DEFAULT_REPORTING
        mission_blk = {"active": 1 if _mact else 0,
                       "running": bool(_mact
                                        and _mact.get("state") == "running"),
                       "total": len(_mreg.get("missions") or []),
                       "reporting": _mtier}
    except Exception as e:  # noqa: BLE001 — probe must never break the catalog
        sys.stderr.write(f"capabilities mission probe failed err={type(e).__name__}\n")
        mission_blk = {"active": 0, "running": False, "total": 0,
                       "reporting": mission.DEFAULT_REPORTING}
    economy_cfg = tokenecon.safe_config(
        tokenecon.settings_block(settings))[0]
    return {
        "version": VERSION,
        "mycore": {"model": model, "upstreams_configured": upstreams_ok,
                   "mcp_servers": mcp_block,
                   "gateway": gateway_blk,
                   "known_tools": known_tools},
        "env_overrides": env_overrides,
        "tools": tools,
        # P1-5 honesty: `live` = built within the TTL (or just refreshed by
        # this Bearer request), `stale` = an expired snapshot was served
        # instead of rebuilding, `unavailable` = no snapshot at all.
        "tools_state": tools_state,
        "skills": skills,
        "channels": channels,
        "hooks": {"events": events, "count": len(events)},
        "cron": {"jobs": jobs},
        "browser": browser,
        "terminal": terminal_blk,
        "local_models": local_models,
        # car 4c media face: stt/image/tts/connectors — booleans and names only
        "media": media_capability(settings),
        # W1/W2 web3: 9 venues (3 orderable behind the approval gate) +
        # live exchange_* tool names + the fail-closed auto-approval caps
        "exchange": exchange_blk,
        "web3": web3_blk,
        # 0.5.44: mission board summary (active count + reporting tier)
        "mission": mission_blk,
        # Car A-5: the token-economy switches plus the process-local counters
        # of what the zero-token lane answered (counts and kind names only —
        # never the question, never the reply). Read-only: this block is a
        # report of what happened, not a control surface. The switch is
        # reported as `enabled` (its doc name contains a word the catalog's
        # zero-credential rule refuses to see in ANY JSON key).
        "economy": {"enabled": bool(economy_cfg["zero_token"]),
                    **{k: v for k, v in economy_cfg.items()
                       if k != "zero_token"},
                    "stats": tokenecon.stats()},
    }



def collect_modeltier() -> dict:
    """GET /api/status -> `modeltier` block (Wave 3 X6): the failover chain's
    health/cooling state, one row per CHAIN endpoint (primary first).

    Facts come from the SAME structures ModelConfig.describe() logs:
    HealthRegistry identities are `<base_url>|<slot NAME>` — slot NAMES only —
    and the row label is sanitize_endpoint() output (no query/userinfo/
    fragment, long path segments dropped), so this block serializes ZERO key
    material by construction (the smoke sweeps it for sk-/key/secret).

    `healthy` is tri-state BY DESIGN: null = never observed in THIS process
    (cooldown state is deliberately not persisted — modeltier's stated scope),
    false = a unit of that endpoint is cooling right now, true = observed and
    not cooling. `scope` names that honesty: this is the console process's
    registry — chat turns executed by the TG service live in THAT process.
    `last_error_class` is deliberately absent: the registry stores counts and
    clocks, not error classes, and inventing one would be a lie.
    Fail-soft like every other status block: never a 500."""
    out: dict = {"available": False, "scope": "console-process",
                 "endpoints": [], "cooling": 0}
    try:
        cfg = cli.resolve_model_config()
        health = modeltier.SHARED_HEALTH
        now = time.time()
        rows: list[dict] = []
        for idx, (base_url, key_env, _model) in enumerate(cfg.chain()):
            slots = tuple(s for s in (key_env or "").split(",") if s) or ("",)
            idents = [modeltier.HealthRegistry.identity(base_url, s)
                      for s in slots]
            seen = any(health.observed(i) for i in idents)
            remaining = max((health.remaining(i) for i in idents), default=0.0)
            healthy = (None if not seen else
                       False if remaining > 0 else True)
            row: dict = {"name": sanitize_endpoint(base_url)
                         or f"endpoint-{idx + 1}",
                         "healthy": healthy, "primary": idx == 0}
            if remaining > 0:
                # registry clocks are monotonic; project the remainder onto
                # wall time so the console can show a countdown.
                row["cooling_remaining_s"] = round(remaining, 1)
                row["cooling_until"] = round(now + remaining, 1)
            rows.append(row)
        out.update(available=True, endpoints=rows,
                   cooling=sum(1 for r in rows if r.get("healthy") is False))
        return out
    except Exception as e:  # noqa: BLE001 — status must never 500 the console
        sys.stderr.write(f"modeltier status failed err={type(e).__name__}\n")
        out["note"] = f"unavailable: {type(e).__name__}"
        return out


def _fallback_chat_ok() -> bool:
    """Does this install have a fallback delivery chat (MYCORE_WD_CHAT)?

    The service owns the delivery chain; the console only reports what the
    chain would do. Same slot, same validation (`^-?[0-9]+$`), env wins over
    the secrets file — a console that guessed differently from the service
    would be a second, lying grammar. Never raises."""
    try:
        from mycore import envslots as _envslots   # noqa: PLC0415
        raw = _envslots.wd_chat_target().strip()
    except Exception:  # noqa: BLE001 — an unreadable slot reads as "none"
        return False
    return bool(raw) and raw.lstrip("-").isdigit()


def cron_row(job: dict, now: float | None = None) -> dict:
    """One display row for GET /api/cron AND the create response — the SAME
    fixed field whitelist for both, so a console-created job and a CLI/NL job
    are indistinguishable in shape (the scheduler's own display fields plus
    the optional `name` label and the car C1 controls: paused / catchup /
    missed / run_queued); no filesystem path can enter the payload by
    construction."""
    from mycore import scheduler as _scheduler   # noqa: PLC0415 — lazy import
    now = time.time() if now is None else now
    return {
        "id": str(job.get("id", "")),
        "type": str(job.get("type", "")),
        "spec": _scheduler.describe(job),
        "name": str(job.get("name", "")),
        "text": str(job.get("text", "")),
        "kind": str(job.get("kind", "")),
        "source": str(job.get("source", "")),
        "origin": job.get("origin")
                  if isinstance(job.get("origin"), (int, str)) else None,
        # car A-1: where the next fire WOULD go (origin / fallback / none)
        # and what the LAST fire actually did (label + lost counter). A job
        # that can only write a log line says so on its row instead of
        # looking healthy until the owner notices a missing reminder.
        "destination": _scheduler.destination_of(job, _fallback_chat_ok()),
        "last_delivery": (str(job.get("last_delivery"))
                          if job.get("last_delivery") else None),
        "lost_count": _scheduler.lost_of(job),
        "created_at": job.get("created_at"),
        "last_fired": job.get("last_fired"),
        "done": bool(job.get("done")),
        "paused": bool(job.get("paused")),
        "catchup": "off" if job.get("catchup") == "off" else "on",
        "missed": bool(job.get("missed")),
        "run_queued": job.get("run_requested_at") is not None,
        # car Y-1: the last "test now" verdict (None = never tested) and how
        # long a queued one has waited. A probe nobody picked up means the
        # service is not running — the row states the wait instead of
        # sounding hopeful forever.
        "probe_result": _probe_result_row(job, now),
        "probe_awaited_sec": _probe_waited(job, now),
        "due": bool(_scheduler.is_due(job, now)),
        "next": _scheduler.fmt_beijing(_scheduler.next_fire(job, now)),
    }


def _probe_result_row(job: dict, now: float) -> dict | None:
    """The display shape of a job's last probe: class + age only. The class
    comes from the scheduler's closed set (junk reads as `unknown`), and the
    AGE is computed here so no clock is stored alongside the verdict."""
    from mycore import scheduler as _scheduler   # noqa: PLC0415 — lazy import
    res = _scheduler.probe_of(job)
    if not res:
        return None
    age = int(max(0, now - res["at"])) if res["at"] else None
    row = {"class": res["class"], "age_sec": age, "label": res["label"]}
    # car AG-1: the far side's receipt, present ONLY when there was one — a
    # record without it keeps the historical shape (an absent key is not
    # "no receipt", it is "this verdict predates receipts").
    if res.get("receipt"):
        row["receipt"] = res["receipt"]
    return row


def _probe_waited(job: dict, now: float) -> float | None:
    """Seconds a queued probe has been waiting, or None when none is queued.
    This server never delivers to a chat itself, so "queued" is the honest
    answer — and this number is what lets the row stop sounding hopeful
    (a test nobody picked up means the service is not running)."""
    req = job.get("probe_pending")
    if not isinstance(req, dict):
        return None
    try:
        at = float(req.get("at") or 0)
    except (TypeError, ValueError):
        return None
    return float(max(0, int(now - at))) if at else 0.0


def collect_cron() -> dict:
    """GET /api/cron — read-only view of the natural-language cron registry
    (frontend coverage 1.4). Fail-soft by contract: an absent, unreadable or
    corrupt state file answers {"jobs": [], "count": 0}, never a 500, and
    nothing here mutates the registry (load_jobs hands back fresh dicts).

    Rows are built by `cron_row` — a fixed field whitelist (the scheduler's
    own display fields: id/spec/name/text/origin/due marks) — so no
    filesystem path can enter this payload by construction."""
    try:
        from mycore import scheduler as _scheduler
        jobs = _scheduler.load_jobs(_scheduler.default_jobs_path())
        now = time.time()
        rows = [cron_row(job, now) for job in jobs]
        # car A-1: how many jobs have fired without a destination at least
        # once — the card states it at the top instead of leaving the owner
        # to spot a missing reminder.
        lost = sum(1 for row in rows if row.get("lost_count"))
        # car V-1: whether a fallback chat EXISTS (presence only — the value
        # stays in the slot) so the console can offer to pin it in one click.
        return {"jobs": rows, "count": len(rows), "lost": lost,
                "fallback_chat": _fallback_chat_ok()}
    except Exception as e:  # noqa: BLE001 — catalog must not break the console
        sys.stderr.write(f"cron list failed err={type(e).__name__}\n")
        return {"jobs": [], "count": 0}


# ------------------------------------- agent backup (CKX-P2, car 8) ---------
CKX_JOB_NAME = "ckx-backup"            # the ONE scheduled-backup job label
CKX_DEFAULT_SPEC = "daily 03:00"        # what the console pre-fills

# The model-visible instruction behind `kind: prompt`. It is deliberately
# narrow: the tool already returns metadata only, so this text's job is to
# keep the reply to THAT and to name the two ways a run can come back short.
# Nothing here can cause a payload or a passphrase to be produced — the tool
# has no argument that would allow one.
CKX_SCHEDULE_PROMPT = (
    "Run the `backup_run` tool once (it takes no arguments) and report ONLY "
    "the JSON metadata it returns: ok, file, bytes, sha256, verified, "
    "roundtrip, ms and quota. If the tool answers with an ERROR line, report "
    "that reason verbatim and stop — do not retry more than once. Never "
    "print a backup file's contents, any exported section, or any "
    "passphrase: the tool does not return them and you must not try to read "
    "them. When quota.state is `warn`, say the free-call budget is running "
    "low; when it is `over`, say the meter must be reset in the console "
    "after checking the plan.")


def collect_backup_agent() -> dict:
    """GET /api/backup/agent — the CKX-P2 status face (car 8).

    Fail-soft by contract: a broken registry, an unreadable meter or a
    missing Node runtime each degrade to an honest field, never a 500. This
    payload carries NAMES, NUMBERS AND PRESENCE ONLY — the passphrase slot is
    reported as `set: bool`, never as a value, and no filesystem path enters
    it (the schedule row is built by the same whitelist cron_row uses)."""
    out: dict = {
        "node": {"ok": False, "version": "", "reason": "probe unavailable"},
        "password_slot": {"set": False},
        "quota": {"used": 0, "cap": 0, "warn_at": 0, "state": "unknown"},
        "scheduled": None,
        "mcp": {"enabled": False},
    }
    try:
        from mycore import ckxbackup as _ckx   # noqa: PLC0415 — lazy import
    except Exception as e:  # noqa: BLE001 — class name only
        out["node"]["reason"] = type(e).__name__
        return out
    try:
        st = _ckx.node_status()
        out["node"] = {"ok": bool(st.get("ok")),
                       "version": str(st.get("version") or ""),
                       "reason": str(st.get("reason") or "")}
        out["password_slot"] = {"set": bool(_ckx.password_value())}
        out["quota"] = _ckx.quota_status()
    except Exception as e:  # noqa: BLE001 — class name only
        out["node"]["reason"] = type(e).__name__
    # schedule row: the fixed job label, built from cron_row's whitelist
    try:
        from mycore import scheduler as _sch   # noqa: PLC0415 — lazy import
        for job in _sch.load_jobs(_cron_jobs_path()):
            if str(job.get("name") or "") == CKX_JOB_NAME:
                row = cron_row(job)
                out["scheduled"] = {"id": row["id"], "name": row["name"],
                                    "spec": row["spec"], "kind": row["kind"],
                                    "next": row["next"], "done": row["done"]}
                break
    except Exception:  # noqa: BLE001 — an absent/corrupt registry reads null
        out["scheduled"] = None
    # MCP switch: the EFFECTIVE config (env override > this server's stored
    # value), so an env override can never claim a state the runtime lacks
    # and the read face always matches what mcp_on/mcp_off just wrote.
    try:
        raw = _effective_mcp_text()
        out["mcp"] = {"enabled": any(
            isinstance(e, dict) and e.get("name") == _ckx.MCP_SERVER_NAME
            for e in (json.loads(raw) if raw.strip() else []))}
    except Exception:  # noqa: BLE001 — invalid config reads as off, honestly
        out["mcp"] = {"enabled": False}
    return out


def backup_agent_schedule(spec: str | None) -> tuple[int, dict]:
    """POST action=schedule — every pre-flight gate BEFORE the registry is
    touched, so a refusal never leaves a half-created job behind.

    Gate order (owner contract): Node >= 20 -> passphrase slot present ->
    local call meter not over (D12 quota gate) -> spec grammar -> idempotent
    same-name detection. `origin` stays None on purpose: delivery falls back
    to MYCORE_WD_CHAT, else log-only, exactly like every other console job."""
    from mycore import ckxbackup as _ckx      # noqa: PLC0415 — lazy import
    from mycore import scheduler as _sch      # noqa: PLC0415 — lazy import
    node = _ckx.node_status()
    if not node["ok"]:
        return 409, {"error": "agent backup unavailable",
                     "details": [node["reason"] or "node runtime unavailable"]}
    if not _ckx.password_value():
        return 409, {"error": "agent backup unavailable",
                     "details": [f"{_ckx.PASSWORD_SLOT} slot is not set "
                                 f"(Settings > Credentials)"]}
    quota = _ckx.quota_status()
    if quota["state"] == "over":
        return 409, {"error": "call quota exhausted",
                     "details": [f"{quota['used']}/{quota['cap']} local calls "
                                 f"counted — reset the meter after checking "
                                 f"your plan"]}
    text = spec if isinstance(spec, str) and spec.strip() else CKX_DEFAULT_SPEC
    try:
        jobs = _sch.load_jobs(_cron_jobs_path())
    except OSError as e:  # noqa: BLE001 — type name only
        return 500, {"error": f"registry unreadable: {type(e).__name__}"}
    for job in jobs:
        if str(job.get("name") or "") == CKX_JOB_NAME:
            if _sch.describe(job) == text.strip():
                return 200, {"ok": True, "already": True,
                             "job": cron_row(job)}
            return 409, {"error": "already scheduled",
                         "details": [f"{CKX_JOB_NAME} runs "
                                     f"{_sch.describe(job)} — remove it "
                                     f"before changing the schedule"]}
    try:
        job = _sch.create_job(jobs, text, CKX_SCHEDULE_PROMPT,
                              kind="prompt", source="command",
                              name=CKX_JOB_NAME)
        _sch.save_jobs(_cron_jobs_path(), jobs)
    except _sch.SpecError as e:
        return 400, {"error": "validation failed", "details": [str(e)]}
    except OSError as e:  # noqa: BLE001 — type name only
        return 500, {"error": f"registry not writable: {type(e).__name__}"}
    sys.stderr.write(f"ckx schedule spec={_sch.describe(job)} kind={job['kind']}\n")
    return 200, {"ok": True, "job": cron_row(job)}


def backup_agent_unschedule() -> tuple[int, dict]:
    """POST action=unschedule — delete by the FIXED job id lookup (name),
    never by a client-supplied id: this face owns exactly one job."""
    from mycore import scheduler as _sch      # noqa: PLC0415 — lazy import
    try:
        jobs = _sch.load_jobs(_cron_jobs_path())
    except OSError as e:  # noqa: BLE001 — type name only
        return 500, {"error": f"registry unreadable: {type(e).__name__}"}
    hit = next((j for j in jobs
                if str(j.get("name") or "") == CKX_JOB_NAME), None)
    if hit is None:
        return 404, {"error": "not scheduled"}
    if not _sch.delete_job(jobs, str(hit.get("id") or "")):
        return 404, {"error": "not scheduled"}
    try:
        _sch.save_jobs(_cron_jobs_path(), jobs)
    except OSError as e:  # noqa: BLE001 — type name only
        return 500, {"error": f"registry not writable: {type(e).__name__}"}
    return 200, {"ok": True, "removed": CKX_JOB_NAME}


def _settings_mcp_text() -> str:
    """The RAW stored mycore.mcp string (hand-written keys aside). Reading
    the file, not load_settings(): the merge view cannot be written back
    without dropping what it filtered."""
    try:
        stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    mc = stored.get("mycore") if isinstance(stored, dict) else None
    raw = mc.get("mcp") if isinstance(mc, dict) else None
    return raw if isinstance(raw, str) else ""


def _effective_mcp_text() -> str:
    """The config the runtime will actually use: env MYCORE_MCP when set,
    else the stored mycore.mcp — the SAME precedence mycore.mcp.raw_config
    applies, read through THIS server's settings seam (the file the agent
    face writes), so the read face and the write face can never disagree."""
    env = os.environ.get("MYCORE_MCP", "").strip()
    return env if env else _settings_mcp_text()


def backup_agent_mcp(on: bool) -> tuple[int, dict]:
    """POST action=mcp_on | mcp_off — insert/replace (or remove) ONLY the
    `ckx` entry of mycore.mcp; every other server the operator configured
    survives byte-identical. The result goes through the SAME
    validate_settings_patch + deep_merge-onto-RAW-store write path as the
    settings face, so an unknown hand-written key can never be dropped and a
    rejected value is refused before anything is written."""
    from mycore import ckxbackup as _ckx      # noqa: PLC0415 — lazy import
    if on:
        node = _ckx.node_status()
        if not node["ok"]:
            return 409, {"error": "agent backup unavailable",
                         "details": [node["reason"]
                                     or "node runtime unavailable"]}
        if not _ckx.password_value():
            return 409, {"error": "agent backup unavailable",
                         "details": [f"{_ckx.PASSWORD_SLOT} slot is not set "
                                     f"(Settings > Credentials)"]}
    raw = _settings_mcp_text()
    try:
        entries = json.loads(raw) if raw.strip() else []
    except ValueError:
        return 409, {"error": "mycore.mcp is not valid JSON",
                     "details": ["fix it in Settings > Model first"]}
    if not isinstance(entries, list):
        return 409, {"error": "mycore.mcp must be a JSON array",
                     "details": ["fix it in Settings > Model first"]}
    keep = [e for e in entries
            if not (isinstance(e, dict)
                    and e.get("name") == _ckx.MCP_SERVER_NAME)]
    already = len(keep) != len(entries)
    if on:
        if len(keep) >= mcp.MAX_SERVERS:
            return 409, {"error": "mcp server slots full",
                         "details": [f"at most {mcp.MAX_SERVERS} servers — "
                                     f"remove one first"]}
        keep.append(_ckx.ckx_server(REPO))
        want = True
    else:
        want = False
        if not already:
            return 200, {"ok": True, "changed": False,
                         "mcp": {"enabled": False}}
    text = json.dumps(keep, separators=(",", ":")) if keep else ""
    patch, errors = validate_settings_patch({"mycore": {"mcp": text}})
    if errors:
        return 400, {"error": "validation failed", "details": errors}
    try:
        stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    merged = deep_merge(stored, patch)
    changed = merged != stored
    if changed:
        try:
            atomic_write_json(SETTINGS_FILE, merged)
        except OSError as e:  # noqa: BLE001 — type name only
            return 500, {"error": f"persist failed: {type(e).__name__}"}
        sys.stderr.write(f"settings updated keys=mycore.mcp "
                         f"ckx={'on' if on else 'off'}\n")
    return 200, {"ok": True, "changed": changed, "mcp": {"enabled": want}}


def _repo_relative(path: object) -> str:
    """Repo-relative POSIX path, or the bare file name for a path outside the
    repo — the console never serializes a machine path (the standing rule for
    every payload this server builds)."""
    raw = str(path or "")
    if not raw:
        return ""
    p = Path(raw)
    try:
        return p.resolve().relative_to(REPO.resolve()).as_posix()
    except (OSError, ValueError):
        return p.name


def checkpoint_row(entry: dict) -> dict:
    """One X10 row for GET /api/checkpoints — METADATA ONLY: id, timestamp,
    snapshot path + size + sha256. The snapshot BYTES never leave
    mycore.checkpoint (a checkpoint may cover a credential file), so this row
    is the whole payload, always — no content, no preview, no inline base64."""
    ts = entry.get("ts")
    size = entry.get("size")
    try:
        ts_f = float(ts) if ts is not None else 0.0
    except (TypeError, ValueError):
        ts_f = 0.0
    return {
        "id": int(entry.get("id", -1)),
        "ts": ts_f,
        "when": checkpoint.fmt_when(ts_f),
        "path": _repo_relative(entry.get("path")),
        "file": str(entry.get("file") or ""),
        "size": int(size) if isinstance(size, (int, float)) else 0,
        "sha256": str(entry.get("sha256") or ""),
    }


def collect_checkpoints() -> dict:
    """GET /api/checkpoints — the X10 read face. Fail-soft by contract: an
    absent, unreadable or corrupt index answers {entries: [], count: 0}, never
    a 500 (mycore.checkpoint re-reads the index per call, so this list is live
    and needs no cache)."""
    try:
        entries = checkpoint.list_entries(limit=0)   # rotation caps at 100
    except Exception as e:  # noqa: BLE001 — catalog must not break the console
        sys.stderr.write(f"checkpoint list failed err={type(e).__name__}\n")
        return {"entries": [], "count": 0}
    rows = [checkpoint_row(e) for e in entries]
    return {"entries": rows, "count": len(rows)}


def _state_file_count(state: Path) -> int | None:
    """Files under <profile>/state — the SAME test aidog_persist's rm guard
    applies (empty dirs are scaffolding, not state). None = unreadable, which
    the catalog reports honestly and the UI treats as NOT removable."""
    try:
        return sum(1 for p in state.rglob("*") if p.is_file())
    except OSError:
        return None


def collect_profiles() -> dict:
    """GET /api/profiles — the X11 read face, the console mirror of
    `aidog profile list`. Presence / counts / port ONLY: a slot value or a
    file byte never enters the payload (an absent credential answers
    `secrets: false`, never a redacted string), and the DEFAULT row always
    describes the implicit no-AIDOG_PROFILE profile so a per-profile env can
    never skew the catalog. Fail-soft: one unreadable profile degrades to
    `state_files: null`, never a 500."""
    try:
        active = profile_paths.profile_name()   # "" = the default profile
    except Exception:  # noqa: BLE001 — an invalid env must not 500 a GET
        active = ""

    def build(name: str, state: Path, secrets: Path, settings: Path,
              port: int | None, is_default: bool) -> dict:
        files = _state_file_count(state)
        return {
            "name": name,
            "default": is_default,
            "active": (active == "") if is_default else (name == active),
            "secrets": secrets.is_file(),
            "settings": settings.is_file(),
            "web_port": port,
            "state_dir": _repo_relative(state),
            "state_files": files,
            "can_remove": (not is_default) and files == 0,
        }

    rows = [build("default", REPO / "data" / "mycore_service",
                  REPO / "secrets.env", REPO / "web" / "settings.json",
                  PORT, True)]
    root = profile_paths.profiles_root(REPO)
    if root.is_dir():
        for p in sorted(root.iterdir()):
            if not p.is_dir() or not PROFILE_NAME_RE.match(p.name):
                continue      # invalidly-named dirs are listed but never adopted
            meta: dict = {}
            try:
                doc = json.loads((p / "profile.json").read_text(encoding="utf-8"))
                meta = doc if isinstance(doc, dict) else {}
            except (OSError, ValueError):
                meta = {}
            port = meta.get("web_port")
            rows.append(build(p.name, p / "state", p / "secrets.env",
                              p / "settings.json",
                              port if isinstance(port, int) else None, False))
    return {"profiles": rows, "count": len(rows), "active": active,
            "profiles_root": _repo_relative(root)}


def collect_mission() -> dict:
    """GET /api/mission — the mission board (0.5.44). Fail-soft by contract:
    an absent, unreadable or corrupt registry answers the honest empty
    structure ({reporting, active: null, recent: [], count: 0}), never a 500.
    Rows come from mission.public_row — a fixed field whitelist: `goal` is
    user input and echoes back; origin (a personal chat id), the capability
    manifest and every internal path stay out of the payload by construction."""
    try:
        block = load_settings().get("mission")
        tier = block.get("reporting") if isinstance(block, dict) else None
    except Exception:  # noqa: BLE001 — a settings hiccup must not 500 the board
        tier = None
    if tier not in mission.REPORTING_TIERS:
        tier = mission.DEFAULT_REPORTING
    rows: list[dict] = []
    try:
        doc = mission.load(mission.default_path())
        rows = [mission.public_row(m) for m in (doc.get("missions") or [])]
    except Exception as e:  # noqa: BLE001 — catalog must not break the console
        sys.stderr.write(f"mission list failed err={type(e).__name__}\n")
    active = next((r for r in rows if r.get("state") in mission.ACTIVE_STATES), None)
    recent = [r for r in reversed(rows)
              if r.get("state") not in mission.ACTIVE_STATES][:10]
    return {"reporting": tier, "active": active, "recent": recent,
            "count": len(rows)}


def collect_mission_detail(mid: str) -> tuple[dict, int]:
    """GET /api/mission?id=<mid> — one mission for the task board (car 2).
    Same gate as the list (loopback GET, no auth) and the same whitelist
    discipline: public_row PLUS the structured plan (null for a mission that
    predates car 2 / was never planned), the scrubbed tail of the event
    stream (<=20 {ts, kind, text}) and the resolved budget with honest usage.
    Unknown id -> 404. Never credentials, origin, manifest or a path."""
    try:
        path = mission.default_path()
        doc = mission.load(path)
        rec = mission.find(doc.get("missions") or [], mid)
        if rec is None:
            return {"error": "not found", "details": ["unknown mission id"]}, 404
        detail = dict(mission.public_row(rec))
        detail["plan"] = mission.plan_detail(rec)
        detail["events"] = mission.detail_events(path, rec["id"])
        detail["budget_used"] = mission.budget_used(rec)
        return {"mission": detail}, 200
    except Exception as e:  # noqa: BLE001 — a bad record must not 500 the board
        sys.stderr.write(f"mission detail failed err={type(e).__name__}\n")
        return {"error": f"detail failed: {type(e).__name__}"}, 500


# --------------------------------------------------- SNIFF / SENSE board ---
# Read model + the two write actions of the sense board (SNIFF car). The
# whole surface is read-only with respect to the outside world: GET renders
# local state, POST runs a read-only sweep or marks a finding acknowledged.
# mycore.sniff has no actuation code path at all (asserted in core tests).
SNIFF_FINDINGS_PAGE = 50
PROFILING_PAGE = 200


def collect_bridge_status() -> dict:
    """GET /api/bridge/status — the Bridge card's read model (car 6).

    Non-secret by construction: the `bridge` settings block holds a URL, host
    patterns and a number, and an audit row holds a host, a path, a byte count
    and a reason WORD. No credential can be here, and no audit line ever
    carries a query string."""
    cfg = bridge.config()
    return {
        "enabled": bool(cfg["enabled"]),
        "worker_url": cfg["worker_url"],
        "allow": list(cfg["allow"]),
        "allow_auth": list(cfg["allow_auth"]),
        "max_bytes": cfg["max_bytes"],
        # `routing` = would a request actually be proxied right now? (It needs
        # the switch, the URL AND at least one allowed host — three ways to be
        # off, all reported honestly.)
        "routing": bool(cfg["enabled"] and cfg["worker_url"] and cfg["allow"]),
        "audit": bridge.audit_tail(),
        "audit_file": bridge.audit_file().name,
        "template": "/api/bridge/template",
        "readme": "/api/bridge/template?file=readme",
    }


def _profiling_brief(report: dict) -> dict:
    """One run's summary for the POST answer: counters and the honest reason,
    never the rows (the caller already gets the whole read model)."""
    if not isinstance(report, dict):
        return {}
    corpus = report.get("corpus") if isinstance(report.get("corpus"), dict) \
        else {}
    return {
        "skipped": str(report.get("skipped") or ""),
        "ok": report.get("ok") is True,
        "reason": str(report.get("reason") or ""),
        "error": str(report.get("error") or "")[:160],
        "keywords": len(report.get("keywords") or []),
        "messages_used": int(corpus.get("messages_used") or 0),
        "days": len(corpus.get("days") or []),
        "truncated": report.get("truncated") is True,
    }


def collect_profiling() -> dict:
    """GET /api/profiling — the OWNER ANALYSIS read model (loopback, no auth,
    same contract as GET /api/sniff / /api/pipeline).

    Config comes from settings (a hand-edited bad partition fails closed to an
    honest `config_error`), the analysis rows come from the stored profile
    document. Nothing here analyzes: this is a read of what the last run
    found, so opening the view never spends CPU or tokens.

    Every keyword carries its PROVENANCE: the admission channel
    (`profile` — a derived item) and the opaque, deterministic source id
    (mycore.memforget.source_id) of the text it owns. That is the same
    pair the forget control needs, so a row can be silenced without the
    console ever handling the token text."""
    try:
        cfg = profiling.parse_config(profiling.settings_block())
        config_error = ""
    except profiling.ProfilingError as e:
        cfg = profiling.parse_config({})
        config_error = str(e)[:160]
    doc = profiling.load_profile()
    if doc.get("suppression") == "unavailable":
        return {"keywords": [], "suppression": "unavailable",
                "config_error": memforget.LEDGER_UNAVAILABLE}
    keywords: list[dict] = []
    for row in doc.get("keywords") if isinstance(doc.get("keywords"), list) \
            else []:
        if not isinstance(row, dict):
            continue
        token = str(row.get("token") or "")
        item = dict(row)
        item["channel"] = memforget.CHANNEL_PROFILE
        item["source_id"] = (profiling.profile_source_id(token)
                             if token else "")
        keywords.append(item)
    corpus = doc.get("corpus") if isinstance(doc.get("corpus"), dict) else {}
    stored_cfg = doc.get("config") if isinstance(doc.get("config"), dict) else {}
    analyzed_since = str(stored_cfg.get("since") or "")
    cards = prosearch.load_kb()
    cards.sort(key=lambda c: float(c.get("fetched_at") or 0.0), reverse=True)
    try:
        scfg = prosearch.parse_config(prosearch.settings_block())
        search_error = ""
    except prosearch.SearchError as e:
        scfg = prosearch.parse_config({})
        search_error = str(e)[:160]
    gaps = [r for r in keywords if r.get("coverage") in ("gap", "partial")]
    gaps.sort(key=lambda r: (-float(r.get("score") or 0.0),
                              str(r.get("token") or "")))
    return {
        "enabled": cfg["enabled"],
        "since": cfg["since"],
        "top_k": cfg["top_k"],
        "half_life_days": cfg["half_life_days"],
        "interval_s": cfg["interval_s"],
        "exclude": list(cfg["exclude"]),
        "push_mode": cfg["push_mode"],
        "pinned": list(cfg["pinned"]),
        "config_error": config_error,
        "analyzed_at": float(doc.get("at") or 0.0),
        # The window the STORED profile was computed over. It can differ
        # from the current `since` (the window changed after the last run) —
        # the view shows both, never one in place of the other.
        "analyzed_since": analyzed_since,
        "window_changed": analyzed_since != cfg["since"],
        "reason": str(doc.get("reason") or ""),
        "error": str(doc.get("error") or "")[:160],
        "truncated": doc.get("truncated") is True,
        "corpus": {
            "files": int(corpus.get("files") or 0),
            "messages_scanned": int(corpus.get("messages_scanned") or 0),
            "messages_used": int(corpus.get("messages_used") or 0),
            "duplicates_collapsed": int(
                corpus.get("duplicates_collapsed") or 0),
            "chars": int(corpus.get("chars") or 0),
            "channels": corpus.get("channels")
            if isinstance(corpus.get("channels"), dict) else {},
            "days": len(corpus.get("days") or []),
            "first_day": str(corpus.get("first_day") or ""),
            "last_day": str(corpus.get("last_day") or ""),
        },
        "counts": doc.get("counts") if isinstance(doc.get("counts"), dict)
        else {},
        "rhythm": doc.get("rhythm") if isinstance(doc.get("rhythm"), dict)
        else {},
        "keywords": keywords[:PROFILING_PAGE],
        "keywords_total": len(keywords),
        "gaps": gaps[:PROFILING_PAGE],
        "gaps_total": len(gaps),
        "cards": cards[:PROFILING_PAGE],
        "cards_total": len(cards),
        "search": {
            "enabled": scfg["enabled"],
            "engine": scfg["engine"],
            "daily_cap": scfg["daily_cap"],
            "searches_per_run": scfg["searches_per_run"],
            "fetches_per_run": scfg["fetches_per_run"],
            "interval_s": scfg["interval_s"],
            "priority_domains": list(scfg["priority_domains"]),
            "config_error": search_error,
        },
        "local_only": True,
        "zero_tokens": True,
    }


def collect_fleet_plans() -> tuple[dict, int]:
    """Read the sign-off queue; unavailable is not the same as empty."""
    try:
        from mycore import fleetplan
        rows = [fleetplan.public_row(p) for p in fleetplan.load_plans()]
    except Exception as e:  # noqa: BLE001 — a failed queue must be visible
        return ({"plans": [], "read_only": True, "unavailable": True,
                 "error": f"fleet plans unavailable ({type(e).__name__})"}, 503)
    return {"plans": rows, "read_only": True}, 200


def collect_memory(query: str = "") -> dict:
    """GET /api/memory — the read-only browsable view of the curated memory
    files (Need-B B-11). Local-only, no auth, never writes; an absent file
    is an empty slot with a note, never a guess."""
    try:
        from mycore import memoryview
        return memoryview.collect(REPO, query)
    except Exception as e:  # noqa: BLE001 — the view must always answer
        return {"slots": [], "entries_total": 0, "query": "",
                "read_only": True, "local_only": True, "editable": False,
                "note": f"memory view unavailable ({type(e).__name__})"}


# ------------------------------------- the owner-facing forget control -----
# The API half of "forget this source" (stage 2 of the memory-suppression
# design). The ledger and the read filters already ship (mycore.memforget,
# stage 1); this is the surface the console calls.
#
# A forget records a TOMBSTONE — NOTHING is deleted (D1): the source stays
# in its file, and the read paths (the prompt injection, the memory view,
# the owner profile, recall, restores) drop it from the next request on, with
# no restart. Every answer carries the honest D10 limits.
#
# The slots are the ACTIVE PROFILE's own slots (car F): a named profile's
# memory lives in that profile's body root, never in the repository's
# overlay files.
FORGET_SLOTS = {
    "memory": memforget.CHANNEL_CURATED_MEMORY,   # MEMORY_curated.md
    "user": memforget.CHANNEL_CURATED_USER,       # USER_curated.md
    "learned": memforget.CHANNEL_LEARNED,         # EVOLUTION_learned.md
}


def _forget_slot_path(slot: str) -> Path:
    """The ACTIVE PROFILE's own file for one memory slot.

    Resolved at CALL time through the profile seams, so a named profile
    forgets its OWN memory and the repository's overlay files are never
    addressed by a named profile."""
    mem, usr = profile_paths.memory_slots(REPO)
    if slot == "memory":
        return mem
    if slot == "user":
        return usr
    return profile_paths.learned_path(REPO)


def _forget_affects(slot: str) -> dict:
    """Which surfaces a forget of this slot silences.

    injection: the system stack injects all three memory slots (assembly).
    memory_view: the console memory view lists all three slots — batch 4-3
    gap 3 added the learned slot to that same view.
    profile_coverage: the owner profile is built from the curated slots
    (profiling.curated_memory_text) — the learned slot is not part of it."""
    return {"injection": True,
            "memory_view": slot in ("memory", "user", "learned"),
            "profile_coverage": slot in ("memory", "user")}


def _forget_slot_error() -> dict:
    """The honest answer for an unknown slot: what the slot may be, and
    nothing else."""
    return {"error": "unknown memory slot",
            "details": ["slot must be one of: "
                        + ", ".join(sorted(FORGET_SLOTS))]}


def collect_memory_forget_preview(slot: str, title: str) -> tuple[dict, int]:
    """GET /api/memory/forget/preview — READ-ONLY, no auth (like the other
    read faces).

    What a forget of this entry WOULD do, and nothing more: the slot, the
    heading (already visible in the memory view), the admission channel, the
    opaque source id, the number of sections the forget would filter, the
    surfaces it silences and the honest D10 limits.

    It carries NO entry text, NO file path and NO credential — the source id
    is opaque by construction (D2) and the count is a number."""
    key = str(slot or "").strip().lower()
    if key not in FORGET_SLOTS:
        return _forget_slot_error(), 400
    try:
        described = memforget.describe_entry(_forget_slot_path(key), title)
    except memforget.LedgerUnavailable as exc:
        return {"error": str(exc)}, 503
    except memforget.MemforgetError as exc:
        return {"error": str(exc)}, 404
    return {
        "slot": key,
        "title": described.get("title") or str(title or "").strip(),
        "channel": described["channel"],
        "source_id": described["source_id"],
        "revision": described["revision"],
        "entries": described["entries"],
        "affects": _forget_affects(key),
        "limits": memforget.LIMITS_NOTE,
    }, 200


def apply_memory_forget(slot: str, title: str, source_id: str = "",
                        revision: str = "") -> tuple[dict, int]:
    """POST /api/memory/forget — record the tombstone for one entry.

    Nothing is deleted: the source stays in its file and the ledger records
    that it must not be shown, injected, profiled or restored again (D1).
    Repeating the same forget is a NO-OP that reports already=True, so the
    control is idempotent."""
    key = str(slot or "").strip().lower()
    if key not in FORGET_SLOTS:
        return _forget_slot_error(), 400
    if (not isinstance(source_id, str) or not re.fullmatch(r"src_[0-9a-f]+", source_id)
            or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{64}", revision)):
        return {"error": "source_id and revision from a current preview are required"}, 400
    wanted = str(title or "").strip()
    try:
        result = memforget.forget_entry(_forget_slot_path(key), wanted,
                                        expected_id=source_id, revision=revision)
    except memforget.LedgerUnavailable as exc:
        return {"error": str(exc)}, 503
    except memforget.StaleEntry as exc:
        return {"error": str(exc)}, 409
    except memforget.MemforgetError as exc:
        return {"error": str(exc)}, 404
    return {
        "ok": True,
        "id": result["id"],
        "channel": result["channel"],
        "already": bool(result["already"]),
        "limits": result["limits"],
    }, 200


# -------------------------- the owner-facing forget: a derived profile item --
# The owner profile is a memory-shaped store too: every keyword is DERIVED
# from the owner's own session transcripts, and the profile is injected into
# the prompt. A tombstone in the `profile` channel silences ONE derived
# item: the token leaves the profile, its score contribution and its
# tallies leave with it, and a re-analysis cannot reintroduce it.
#
# The honest limit (D10) stands and is the whole point: the TRANSCRIPT row
# is never touched. The words stay in the session file; only the derived
# profile stops showing and using them. The ledger row holds the opaque id
# and a content digest — never the token, never a path, never a credential.
PROFILE_FORGET_CHANNEL = memforget.CHANNEL_PROFILE
_PROFILE_SOURCE_RE = re.compile(r"^src_[0-9a-f]{32}$")


def _profiling_row_for_source(source_id: str) -> dict | None:
    """The stored profile row that owns this opaque source id.

    The id is opaque by construction (D2), so the only way back to the item
    is to recompute the id of every visible row and compare. A row that a
    tombstone already silenced is not visible any more — that case is
    answered from the ledger instead."""
    doc = profiling.load_profile()
    for row in doc.get("keywords") if isinstance(doc.get("keywords"), list) \
            else []:
        if not isinstance(row, dict):
            continue
        token = str(row.get("token") or "")
        if token and profiling.profile_source_id(token) == source_id:
            return row
    return None


def collect_profiling_forget_preview(source_id: str) -> tuple[dict, int]:
    """GET /api/profiling/forget/preview?source=<id> — READ-ONLY, no auth
    (like the other read faces).

    What a forget of this derived item WOULD do, and nothing more: the
    admission channel, the opaque source id, how many profile items the
    forget would silence, the surfaces it silences and the honest D10
    limits.

    It carries NO excerpt, NO file path and NO credential — the source id
    is opaque by construction (D2) and the counts are numbers."""
    sid = str(source_id or "").strip()
    if not sid:
        return {"error": "a source id is required"}, 400
    if not _PROFILE_SOURCE_RE.match(sid):
        return {"error": "malformed source id"}, 400
    try:
        snapshot = memforget.load_set()
    except memforget.LedgerUnavailable:
        return {"error": memforget.LEDGER_UNAVAILABLE}, 503
    if sid in snapshot.ids:
        # Already silenced: a forget would change nothing.
        return {"source_id": sid, "channel": PROFILE_FORGET_CHANNEL,
                "items": 0,
                "affects": {"profile": False, "score": False,
                            "coverage": False},
                "limits": memforget.LIMITS_NOTE}, 200
    row = _profiling_row_for_source(sid)
    if row is None:
        return {"error": "unknown profile source id"}, 404
    coverage = str(row.get("coverage") or "")
    return {
        "source_id": sid,
        "channel": PROFILE_FORGET_CHANNEL,
        "items": 1,
        "affects": {
            "profile": True,
            "score": float(row.get("score") or 0.0) > 0.0,
            "coverage": coverage in ("gap", "partial", "covered"),
        },
        "limits": memforget.LIMITS_NOTE,
    }, 200


def apply_profiling_forget(source_id: str) -> tuple[dict, int]:
    """POST /api/profiling/forget — record the tombstone for one derived item.

    Nothing is deleted: the transcript row stays in the session file and the
    ledger records that the derived item must not be shown, injected, pushed
    or re-derived again (D1/D7). Repeating the same forget is a NO-OP that
    reports already=True, so the control is idempotent."""
    sid = str(source_id or "").strip()
    if not sid:
        return {"error": "a source id is required"}, 400
    if not _PROFILE_SOURCE_RE.match(sid):
        return {"error": "malformed source id"}, 400
    try:
        snapshot = memforget.load_set()
    except memforget.LedgerUnavailable:
        return {"error": memforget.LEDGER_UNAVAILABLE}, 503
    if sid in snapshot.ids:
        return {"ok": True, "id": sid, "channel": PROFILE_FORGET_CHANNEL,
                "already": True, "limits": memforget.LIMITS_NOTE}, 200
    row = _profiling_row_for_source(sid)
    if row is None:
        return {"error": "unknown profile source id"}, 404
    token = str(row.get("token") or "")
    if not token:
        return {"error": "unknown profile source id"}, 404
    try:
        result = memforget.forget(PROFILE_FORGET_CHANNEL, token,
                                   scope=memforget.SCOPE_PROFILE)
    except memforget.MemforgetError as exc:
        return {"error": str(exc)}, 409
    return {
        "ok": True,
        "id": result["id"],
        "channel": PROFILE_FORGET_CHANNEL,
        "already": bool(result["already"]),
        "limits": result["limits"],
    }, 200


# -------------------------- the owner-facing forget: a transcript message --
# The last store a tombstone can silence (stage 6 of the memory-suppression
# design). A transcript MESSAGE is a source of its own: its opaque id is
# the usual one over (profile scope, channel `session`, digest of the
# NORMALISED message text) — the normalisation the search index already
# uses, so the id agrees on both sides of the index (D30).
#
# THE TRANSCRIPT FILE IS NEVER REWRITTEN (D31): the message stays on disk,
# append-only and reviewable, and every READ path drops it — the on-disk
# search lookup, the fold-time recall, the session list, the per-session
# export and the profiling corpus.
#
# THE SERVER RESOLVES THE SOURCE (D32): the console sends the opaque id and
# never invents one; the server locates the message by digest inside the
# EXISTING bounded scan window. A message that is gone, or that sits
# outside that window, is refused honestly — never guessed at.
#
# The honest limit (D10/D35) stands and is the whole point: the transcript
# LINE itself stays on disk, the published repository history keeps
# whatever was committed there, and the copies that already left this
# machine are untouched. The ledger row holds the opaque id and a content
# digest — never the message, never a path, never a credential.
SESSION_FORGET_CHANNEL = memforget.CHANNEL_SESSION
_SESSION_SOURCE_RE = re.compile(r"^src_[0-9a-f]{32}$")


def _session_source_error() -> dict:
    """The honest answer for an unknown or out-of-window source id."""
    return {"error": "unknown session source id"}


def collect_session_forget_preview(source_id: str) -> tuple[dict, int]:
    """GET /api/sessions/forget/preview?source=<id> — READ-ONLY, no auth
    (like the other read faces).

    What a forget of this transcript message WOULD do, and nothing more: the
    opaque source id, the admission channel, how many messages that id
    silences, the surfaces it silences and the honest D10 limits.

    It carries NO message text, NO file path and NO credential — the source
    id is opaque by construction (D2) and the counts are numbers."""
    sid = str(source_id or "").strip()
    if not sid:
        return {"error": "a source id is required"}, 400
    if not _SESSION_SOURCE_RE.match(sid):
        return {"error": "malformed source id"}, 400
    try:
        snapshot = memforget.load_set()
    except memforget.LedgerUnavailable:
        return {"error": memforget.LEDGER_UNAVAILABLE}, 503
    if sid in snapshot.ids:
        # Already silenced: a forget would change nothing.
        return {"source_id": sid, "channel": SESSION_FORGET_CHANNEL,
                "items": 0,
                "affects": {"recall": False, "session_list": False,
                            "profile": False},
                "limits": memforget.LIMITS_NOTE}, 200
    found = find_message_by_source_id(chat_sessions_dir(), sid)
    if found is None:
        return _session_source_error(), 404
    items = int(found.get("count") or 0)
    return {
        "source_id": sid,
        "channel": SESSION_FORGET_CHANNEL,
        "items": items,
        "affects": {
            "recall": items > 0,
            "session_list": items > 0,
            "profile": int(found.get("user_items") or 0) > 0,
        },
        "limits": memforget.LIMITS_NOTE,
    }, 200


def apply_session_forget(source_id: str) -> tuple[dict, int]:
    """POST /api/sessions/forget — record the tombstone for one message.

    NOTHING is deleted: the transcript file is never rewritten (D31), and
    the ledger records that the message must not be searched, recalled,
    listed, exported or profiled again (D1/D5). Repeating the same forget
    is a NO-OP that reports already=True, so the control is idempotent."""
    sid = str(source_id or "").strip()
    if not sid:
        return {"error": "a source id is required"}, 400
    if not _SESSION_SOURCE_RE.match(sid):
        return {"error": "malformed source id"}, 400
    try:
        snapshot = memforget.load_set()
    except memforget.LedgerUnavailable:
        return {"error": memforget.LEDGER_UNAVAILABLE}, 503
    if sid in snapshot.ids:
        return {"ok": True, "id": sid, "channel": SESSION_FORGET_CHANNEL,
                "already": True, "limits": memforget.LIMITS_NOTE}, 200
    found = find_message_by_source_id(chat_sessions_dir(), sid)
    if found is None:
        return _session_source_error(), 404
    try:
        result = memforget.forget(SESSION_FORGET_CHANNEL, found["text"],
                                  scope=memforget.SCOPE_SESSION)
    except memforget.MemforgetError as exc:
        return {"error": str(exc)}, 409
    if result.get("id") != sid:
        # The id the client sent and the id the ledger derived must agree;
        # if they ever do not, the honest answer is a refusal, not a
        # tombstone for something else.
        return {"error": "the session source could not be resolved"}, 409
    return {
        "ok": True,
        "id": result["id"],
        "channel": SESSION_FORGET_CHANNEL,
        "already": bool(result["already"]),
        "limits": result["limits"],
    }, 200


def collect_fleet() -> dict:
    """GET /api/fleet — local-only, read-only fleet board. Fail-soft to an
    honest empty structure when the ledger is inactive or unavailable."""
    try:
        from mycore import fleet as fleet_module
        return fleet_module.summary()
    except Exception as e:  # noqa: BLE001 — a reporting view must not 500
        return {"fleets": [], "count": 0, "clones": 0, "failed": 0,
                "clone_tokens": None, "local_only": True,
                "note": f"fleet ledger unavailable ({type(e).__name__})"}


def collect_sniff() -> dict:
    """GET /api/sniff — the SENSE board read model (loopback, no auth, same
    contract as GET /api/mission). Config comes from settings (a hand-edited
    bad partition fails closed to an honest `config_error`), statuses from
    the sweep state, findings newest-first from the local log.

    No credential material: slot NAMES only, and every finding payload was
    already field-whitelisted + truncated by mycore.sniff."""
    now = time.time()
    try:
        cfg = sniff.parse_config(sniff.settings_block(), strict_rules=False)
        config_error = ""
    except sniff.SniffError as e:
        cfg = sniff.parse_config({}, strict_rules=False)
        config_error = str(e)[:160]
    state = sniff.load_state()
    entries = state.get("sources") if isinstance(state.get("sources"), dict) else {}
    findings = sniff.load_findings()
    findings.sort(key=lambda row: float(row.get("last_seen") or 0.0),
                  reverse=True)
    return {
        "enabled": cfg["enabled"],
        "pause": cfg["pause"],
        "interval_s": cfg["interval_s"],
        "quiet_hours": cfg["quiet_hours"],
        "digest_cap": cfg["digest_cap"],
        "config_error": config_error,
        "last_swept": float(state.get("last_swept") or 0.0),
        "sources": [sniff.source_status(s, entries.get(s["id"]), now)
                    for s in cfg["sources"]],
        "rules": [{k: r[k] for k in ("id", "source", "when", "severity",
                                      "speak")} for r in cfg["rules"]],
        "rule_errors": dict(cfg["rule_errors"]),
        "findings": findings[:SNIFF_FINDINGS_PAGE],
        "findings_total": len(findings),
        "read_only": True,
    }


def collect_proactive() -> dict:
    """GET /api/proactive — the PROACTIVE card read model (loopback, no auth,
    same contract as GET /api/sniff / /api/profiling).

    Car P-A2 (docs/design/proactive_service_design.md §3.7): the card is the
    CONTROL surface for the one observation budget, so every number here is
    read out of the SAME module the gate uses — `mycore.proactive.safe_config`
    for the grammar (a hand-edited bad block degrades to the shipped defaults
    plus one honest `config_error`) and `load_state`/`check` for the counters.
    The card can therefore never print a cap the gate does not enforce.

    Nothing here generates or sends a message, and the state file carries
    counters only (day, sent, timestamps, a lane name) — no finding, no
    keyword, no path. `next_eligible_s` is reported ONLY when it is known: the
    remaining interval gap, or 0 (open now). A quiet window / a reached cap /
    a decay pause answers null rather than an invented wait."""
    try:
        block = (load_settings().get("mycore") or {}).get("proactive")
    except Exception:  # noqa: BLE001 — a settings read never breaks the card
        block = None
    cfg, config_error = proactive.safe_config(block)
    now = time.time()
    state = proactive.load_state(MYCORE_STATE_DIR)
    gate = proactive.check(cfg, state, now=now)
    reason = str(gate.get("reason") or "")
    if gate.get("ok"):
        next_eligible = 0
    elif reason == "interval":
        next_eligible = int(gate.get("gap") or 0)
    else:                       # quiet / cap / decay: not a wait we can name
        next_eligible = None
    return {
        "config": cfg,
        "config_error": config_error,
        "budget": {
            "day": str(gate.get("day") or ""),
            "used": int(gate.get("sent") or 0),
            "cap": int(gate.get("cap") or 0),
            "streak": int(state.get("unacked") or 0),
            "quiet": reason == "quiet",
            "reason": reason,
            "next_eligible_s": next_eligible,
        },
        "muted": list(cfg.get("mute_tags") or []),
        "tags": list(cfg.get("tags") or []),
        # Car B-6: what the daily small-talk lane last DID (sent / nothing /
        # held + one reason word), read from the same state file the gate
        # writes. Counters only — never the reply, never a source.
        "checkin": {"enabled": bool(cfg.get("enabled"))
                    and str(cfg.get("mode") or "") == "chatty"
                    and bool(str(cfg.get("checkin_at") or "")),
                    **checkin.last(state)},
        "read_only": True,
    }


def collect_menu() -> dict:
    """GET /api/menu — the HABITS card read model (loopback, no auth, the
    same trust class as GET /api/profiling and /api/proactive).

    Car N-B (docs/design/adaptive_menu_design.md 2.3/2.7): the card must be
    able to say "here is what I counted" without ever being able to say WHAT
    was said. So the payload is counters over a CLOSED action vocabulary,
    the effective settings block (read through the module's own
    `safe_config`, so a hand-edited block degrades to the shipped defaults
    plus one honest `config_error`), and — car N-C — the DERIVED plan:

      shortcuts   [{"template", "n"}] the FREQUENT rows that exist now
      proposals   the top three habits the dog would offer (auto_add off)
      suppressed  {template: count-at-delete} still held back by a DELETE
      preview     a read-only picture of the FREQUENT page (pack keys only)

    `derive()` is pure, so this route never writes: the counter file only
    moves through `record()` (the dispatcher), `sync()` (an inline menu
    paint, and only with `auto_add` on) and the card's own DELETE. `top`
    covers the last 7 days by the module's own window, `updated` is the last
    write's whole-second stamp (0 = never written). Nothing here reads a
    message, a prompt, a path or a query — the file holds none of those."""
    try:
        block = (load_settings().get("mycore") or {}).get("menu")
    except Exception:  # noqa: BLE001 — a settings read never breaks the card
        block = None
    cfg, config_error = menuusage.safe_config(block)
    state, read_error = menuusage.load_state(MYCORE_STATE_DIR)
    plan = menuusage.derive(state, cfg, now=time.time())
    return {
        "config": cfg,
        "config_error": config_error,
        "top": menuusage.top(state),
        "shortcuts": [{"template": t, "n": plan["counts"].get(t, 0)}
                      for t in plan["shortcuts"]],
        "proposals": plan["proposals"],
        "suppressed": plan["suppressed"],
        "preview": menu_preview(plan["shortcuts"]),
        "updated": int(menuusage.updated(state)),
        "counted": len(state.get("actions") or {}),
        "read_error": read_error,
        "read_only": True,
    }


_TURN_AGE_TTL = 10.0
_turn_age_cache: dict = {"ts": 0.0, "value": None}


def _last_turn_age(now: float) -> float | None:
    """Seconds since the newest session file was written, or None.

    Car A-6: "when did it last speak" is the one fact that separates a dog
    that just moved in from one that is awake. The console's live session and
    every TG/channel session live in ONE directory, so the newest mtime is the
    last turn on ANY surface (honest about which surface is not claimed).
    Bounded: a directory scan cached for 10 s (the strip polls every 20 s and
    the store can hold hundreds of files); an unreadable store is None, never
    a guess.
    """
    with _presence_lock:
        cached = _turn_age_cache["value"]
        if cached is not None and now - float(_turn_age_cache["ts"]) < _TURN_AGE_TTL:
            return float(cached)
    newest = 0.0
    try:
        for path in chat_sessions_dir().glob("*.jsonl"):
            try:
                newest = max(newest, path.stat().st_mtime)
            except OSError:
                continue
    except OSError:
        newest = 0.0
    age = round(now - newest, 1) if newest > 0 else None
    with _presence_lock:
        _turn_age_cache["ts"], _turn_age_cache["value"] = now, age
    return age


def _peer_fingerprint(row: dict) -> str:
    """8 hex of the pinned public half's hash, or "" when none is stored.

    A fingerprint names WHICH key without carrying it: the card prints it
    beside the peer so two installs can compare out loud."""
    from mycore import fedcrypto
    from mycore import federation as fedmod
    public = fedmod.peer_public({"peers": [row]}, str(row.get("addr") or ""))
    if public is None:
        return ""
    try:
        return fedcrypto.fingerprint(public)[:8]
    except Exception:  # noqa: BLE001 — a display extra never breaks a card
        return ""


def collect_federation() -> dict:
    """GET /api/federation — the FRIENDS card read model (loopback, no auth,
    the same trust class as GET /api/companion and /api/menu).

    Car F (F3): what the card can say without inventing anything:

      address    MY self-certifying address (`aidog:` + 26 chars), "" when
                 this install has no identity yet (the card then offers
                 GENERATE through the settings route, it never guesses)
      invite     MY invitation line — the name and the host hint come from
                 the block, the key rides along so the other side can seal
                 before any handshake exists
      config     the validated `mycore.federation` block (switches + peers)
      peers      one row per peer plus this side's thread summary (rows, the
                 newest stamp) and the last few delivered rows — always as the
                 `<<peer … untrusted: true>>` block they arrived as, display-
                 capped; never a key and never an owner turn
      listening  whether THIS console process holds the port right now, and
      bound      where — the honest answer when the console is down is "no"
      audit      the last few value-free audit lines (direction, 8-char
                 prefix, kind, bytes, outcome)

    Nothing here reads a message body, and there is no route that ever
    returns a private key: `load_identity()` is used for its public half and
    its address only."""
    try:
        stored = load_settings()
    except Exception:  # noqa: BLE001 — a settings read never breaks the card
        stored = {}
    raw = None
    if isinstance(stored, dict):
        mc = stored.get("mycore")
        raw = mc.get("federation") if isinstance(mc, dict) else None
    from mycore import federation as fedmod
    from mycore import fedlink
    cfg, config_error = fedmod.safe_config(raw)
    identity = fedmod.load_identity()
    invite = ""
    if identity is not None:
        try:
            invite = fedmod.invite(
                identity, cfg.get("my_name") or fedmod.DEFAULT_MY_NAME,
                cfg.get("advertise_host") or "")
        except fedmod.FedError:
            invite = ""
    # The invitation as a QR symbol, built HERE and never handed to a
    # renderer service (privacy rule: an address, a public key and a host
    # hint never leave this machine for pairing). The card draws the rows;
    # a payload that does not fit answers a word and the text line stands.
    qr = {"word": "", "size": 0, "mask": -1, "version": 0, "rows": []}
    if not invite:
        qr["word"] = "no_identity"
    else:
        from mycore import qr as qr_mod
        try:
            symbol = qr_mod.encode(invite)
            qr.update({"size": symbol["size"], "mask": symbol["mask"],
                       "version": symbol["version"],
                       "rows": symbol["rows"]})
        except qr_mod.QrError as e:            # a word, never a partial code
            qr["word"] = str(e) or "refused"
    fedlink.ensure(cfg)          # a peer added from Telegram reaches the wire
    live = fedlink.status()
    directory = fedmod.state_dir()
    peers = []
    for row in cfg.get("peers") or []:
        summary = fedlink.thread_summary(directory, str(row.get("addr") or ""))
        peers.append({"addr": row.get("addr"),
                      "name": row.get("name") or "",
                      "policy": row.get("policy") or "manual",
                      "host": row.get("host") or "",
                      "added": int(row.get("added") or 0),
                      # The pinned public half is a PUBLIC value, and the
                      # card must send it back on SAVE or a courier would
                      # silently lose the ability to seal. `fp` is what the
                      # card may SHOW: 8 hex of its hash, never the key.
                      "key": row.get("key") or "",
                      "fp": _peer_fingerprint(row),
                      "rows": summary["rows"], "last": summary["last"],
                      "thread": fedlink.thread_view(
                          directory, str(row.get("addr") or ""))})
    return {
        "config": cfg,
        "config_error": config_error,
        "address": identity["address"] if identity else "",
        "invite": invite,
        "qr": qr,
        "key_present": identity is not None,
        "peers": peers,
        "listening": bool(live.get("listening")),
        "bound": live.get("bound") or "",
        "audit": live.get("audit") or [],
        # The courier's outbox (car F4): sealed letters waiting for the owner
        # to carry them. Names and sizes only — the files are ciphertext and
        # nothing here reads them.
        "outbox": collect_courier_outbox(),
        "read_only": True,
    }


def collect_courier_outbox(limit: int = 20) -> list:
    """The last few sealed letters in the courier outbox, newest first.

    A name, a size and an age. No key, no address, no body: the file IS the
    message, and the console only lists it — opening one is an explicit
    POST."""
    from mycore import courier as couriermod
    try:
        folder = couriermod.outbox_dir()
        rows = [p for p in folder.glob(f"*{couriermod.SUFFIX}")
                if p.is_file()]
    except OSError:
        return []
    now = time.time()
    out = []
    for path in sorted(rows, key=lambda p: p.name):
        try:
            st = path.stat()
        except OSError:
            continue
        out.append({"name": path.name, "bytes": int(st.st_size),
                    "age_s": max(0, int(now - st.st_mtime))})
    return out[-limit:][::-1]


def collect_migrate(source: str = "auto") -> dict:
    """GET /api/migrate — the MIGRATE card read model (loopback, no auth).

    Car B-7: an inventory of one other agent's workspace, so the owner can see
    what would come over BEFORE anything is written. Read-only by
    construction (``mycore.migrate.scan`` never writes): five file names are
    opened, configuration files never are, and a refusal names the candidates
    it tried instead of guessing.
    """
    try:
        return migrate_mod.scan(source or "auto", repo=REPO)
    except Exception as e:  # noqa: BLE001 — type name only, never a path
        return {"ok": False, "error": f"scan failed: {type(e).__name__}",
                "wrote": False}


def collect_companion() -> dict:
    """GET /api/companion — the companion strip's ONE state (car A-6).

    Design: docs/design/novice_pet_experience_design.md section 1. Every
    fact is a counter, a boolean or one age, gathered from modules the
    kernel already trusts; `mycore.presence.derive` turns them into exactly
    one of its five states. Presence only, same trust class as
    GET /api/status: loopback, no auth, and by construction unable to carry
    a path, URL, chat id, message or credential — the module is handed
    nothing else.

    Each source degrades on its own: an unreadable mission registry says
    "no mission running", an unreadable cron file says "no jobs". That is
    the same conservative reading the status panels already use, and it
    keeps the strip answering while a store is being rewritten.
    """
    from mycore import scheduler as _scheduler
    now = time.time()
    with _active_lock:
        console_turns = _active_turns[0]
    facts: dict = {
        "console_turns": console_turns,
        "service_turn": _service_turn_working(),
        "mission_running": False,
        "watch_targets": 0,
        "jobs": 0,
        "brain": brain_facts(),
        "channel": False,
        "last_turn_age_s": _last_turn_age(now),
    }
    try:
        reg = mission.load(mission.default_path())
        active = mission.active_mission(reg)
        facts["mission_running"] = bool(active and active.get("state") == "running")
    except Exception as e:  # noqa: BLE001 — the strip must always answer
        sys.stderr.write(f"companion mission probe failed err={type(e).__name__}\n")
    try:
        cfg = sniff.parse_config(sniff.settings_block(), strict_rules=False)
        if cfg.get("enabled") and not cfg.get("pause"):
            facts["watch_targets"] = len(cfg.get("sources") or [])
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"companion watch probe failed err={type(e).__name__}\n")
    try:
        jobs = _scheduler.load_jobs(_scheduler.default_jobs_path())
        facts["jobs"] = len([j for j in jobs if not j.get("paused")])
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"companion jobs probe failed err={type(e).__name__}\n")
    try:
        facts["channel"] = bool(read_env_slot("MYCORE_TG_TOKEN")
                                and read_env_slot("AIDOG_TG_ALLOWED_USERS"))
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"companion channel probe failed err={type(e).__name__}\n")
    out = presence.derive(facts)
    out["read_only"] = True
    return out


def collect_pipeline() -> dict:
    """GET /api/pipeline — the acquisition pipeline read model (loopback, no
    auth, same contract as GET /api/sniff / /api/mission).

    Everything here is derived from the pipeline document and the settings
    block: the counters are record counts, the event feed is the document's own
    tail, and the route readiness row is what GET /api/channels already
    reports. No credential material (slot names only), and no mailbox bodies —
    mycore.pipeline bounds a reply to sender + subject + a 200-char excerpt.

    An unreadable state file is NOT an error here: mycore.pipeline.load()
    collapses it to an empty pipeline (the honest "nothing recorded yet"
    state), which is exactly what the view renders."""
    try:
        settings = load_settings()
    except Exception as e:  # noqa: BLE001 — the view must always answer
        return {"ok": False,
                "note": f"settings unreadable ({type(e).__name__})"}
    try:
        view = pipeline.collect(settings)
    except Exception as e:  # noqa: BLE001 — honest degradation, no internals
        return {"ok": False,
                "note": f"pipeline state unreadable ({type(e).__name__})"}
    route = {"enabled": False, "configured": False,
             "note": "channel module unavailable"}
    try:
        from mycore import channels as _channels
        for row in _channels.status(settings, REPO):
            if isinstance(row, dict) and row.get("name") == "email":
                route = {k: row.get(k) for k in ("enabled", "configured", "note")}
                break
    except Exception as e:  # noqa: BLE001 — never take the view down
        route["note"] = f"route status unavailable ({type(e).__name__})"
    view["email_route"] = route
    return view


# ------------------------------------- activation & operations (0.5.40) ----

def _http_answered(url: str, timeout: float = 1.0) -> bool:
    """True when the endpoint answers with a 2xx/3xx/4xx status line —
    an auth-gated 401/403 or a wrong-path 404 still means the TARGET
    server is alive (user reports #14/#20: zhipu's OpenAI-compatible
    /models answers 401 without a key; neither may read as 'unreachable').
    5xx is NOT answered: a 502/504 from a proxy means the upstream never
    replied, and a 5xx from the origin means it is down — both must keep
    ready=false rather than flip green (the proxy-error-page trap observed
    when a shell exports HTTP(S)_PROXY and NO_PROXY is empty). Loopback
    targets are probed DIRECT (a proxy in front of 127.0.0.1 is never the
    endpoint's own answer — RFC: loopback is not a proxied destination);
    remote targets keep the environment proxy, which real installs need to
    egress. Connection/DNS/TLS failures return False — one attempt per
candidate: the candidate list itself is the retry."""
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        return False
    if parts.hostname in ("127.0.0.1", "localhost", "::1"):
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))          # loopback = DIRECT
    else:
        opener = urllib.request.build_opener()        # env proxies as-is
    try:
        with opener.open(url, timeout=timeout):
            return True
    except urllib.error.HTTPError as e:
        return e.code < 500                          # 4xx = target answered
    except Exception:                                # noqa: BLE001
        return False                                 # refused/DNS/TLS/timeout


def endpoint_reachable(base: str, timeout: float = 1.0) -> bool:
    """Is the configured model endpoint answering? Path candidates, in
    order (each one attempt — the list is the retry):

      1. `<base>/models`      — a base that already carries a version
                                segment (`.../v1`, `.../api/paas/v4`) —
                                user report #20: zhipu is `/api/paas/v4`,
                                and the old code only ever tried
                                `/v1/models` → 404;
      2. `<base>/v1/models`   — a bare base without a version segment;
      3. `<origin>/api/models` — the gateway-style root candidate (the
                                same candidate the 0.5.83 discover car
                                added for /api/models).

 ANY 2xx/3xx/4xx status line counts as answered (see _http_answered —
 an auth-gated endpoint is reachable, not authorized; 5xx and connection
 failures are not); a refused/DNS-dead probe falls
 through to a TCP connect on the REAL host (port_open used to probe
 127.0.0.1 only, so a remote base always read False — user report #20).
 Never raises — an unparsable URL is simply unreachable."""
    if not isinstance(base, str) or not base:
        return False
    try:
        parts = urllib.parse.urlparse(base)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    probe = base.rstrip("/")
    origin = f"{parts.scheme}://{parts.netloc}"
    for url in (f"{probe}/models", f"{probe}/v1/models",
                f"{origin}/api/models"):
        if _http_answered(url, timeout=timeout):
            return True
    return port_open(port, parts.hostname)


# ----------------------------------- upstream connectivity test (Wave 3 X5) -

def sanitize_endpoint(url: object) -> str:
    """Display label for an endpoint: scheme://host[:port]/path with userinfo,
    query and fragment STRIPPED — a key or token parked anywhere in the URL
    must never serialize into a response, a log line or an assertion payload.
    Path segments of 16+ chars are dropped as well (a path-embedded credential
    is the one shape stripping cannot recognize); the short segments stay, so
    `/v1` survives while `/sk-...` does not. Empty string for a non-http(s)
    or hostless value."""
    try:
        parts = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    path = (parts.path or "").rstrip("/")
    segments = [s for s in path.split("/") if s]
    if any(len(seg) >= 16 for seg in segments):
        # a path-embedded credential is the one shape stripping cannot
        # recognize: drop only the suspicious segment(s), keep the rest
        path = "/" + "/".join(s for s in segments if len(s) < 16)
    return urllib.parse.urlunsplit(
        (parts.scheme, f"{host}:{port}" if port else host, path, "", ""))


def _probe_key(key_env: str) -> str:
    """First populated slot of an endpoint's credential pool -> used for ONE
    probe request header inside this process and dropped immediately. Env
    wins over the secrets.env slot (mycore.model's own resolution order), a
    missing slot degrades to no auth header. The value is never returned to
    a caller other than this in-process probe, never logged, never echoed."""
    for name in (s for s in (key_env or "").split(",") if s):
        try:
            value = os.environ.get(name, "") or (read_env_slot(name) or "")
        except Exception:  # noqa: BLE001 — a failed read = probe without auth
            value = ""
        if value:
            return value
    return ""


def probe_endpoint(base_url: str, key: str = "",
                   timeout: float | None = None) -> dict:
    """ONE connectivity probe: GET <base>/v1/models (the OpenAI-style list
    endpoint every configured gateway answers; <base>/models when the base
    already ends in /v1) with a 5s cap.

    Returns {name, ok, latency_ms, error_class} where `error_class` is an
    EXCEPTION CLASS NAME or "HTTP <status>" and nothing else — the response
    body, the probed query string and `key` never leave this frame (X5 red
    line). `key` rides one Authorization header in-process only; empty = an
    unauthenticated probe of a public endpoint. Never raises: every failure
    class is an honest row."""
    budget = UPSTREAM_TEST_TIMEOUT if timeout is None else timeout
    name = sanitize_endpoint(base_url) or "endpoint"
    base = str(base_url or "").rstrip("/")
    probe = f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"
    headers = {"User-Agent": "aidog-console/1"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(probe, headers=headers, method="GET")
    started = time.monotonic()

    def ms() -> int:
        return int((time.monotonic() - started) * 1000)

    try:
        with netguard.urlopen(req, timeout=budget) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            try:
                resp.read(2048)       # drain a little; bytes are never returned
            except Exception:  # noqa: BLE001 — a truncated body says nothing
                pass
    except urllib.error.HTTPError as e:
        # HTTP class only: reason / body / url stay in this frame.
        return {"name": name, "ok": False, "latency_ms": ms(),
                "error_class": f"HTTP {int(e.code)}"}
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None)
        cls = type(reason).__name__ if reason is not None else "URLError"
        return {"name": name, "ok": False, "latency_ms": ms(),
                "error_class": cls}
    except Exception as e:  # noqa: BLE001 — class name only, never the text
        return {"name": name, "ok": False, "latency_ms": ms(),
                "error_class": type(e).__name__}
    if 200 <= status < 300:
        return {"name": name, "ok": True, "latency_ms": ms(),
                "error_class": None}
    return {"name": name, "ok": False, "latency_ms": ms(),
            "error_class": f"HTTP {status}"}


def upstream_probe_targets(url: str | None = None
                           ) -> tuple[list[tuple[str, str]], str | None]:
    """(targets, error_detail) for POST /api/mycore/upstreams/test.

    Each target = (base_url, key value). With `url` given: exactly that
    endpoint (ad-hoc probe, no credential — a URL we did not configure gets
    no slot). With `url` omitted: the EFFECTIVE failover chain WITHOUT the
    primary (env > settings, the same precedence mycore.cli resolves at run
    time; the primary endpoint is already probed live by the status model
    panel). An invalid spec answers its parse reason as the detail — the
    parser never echoes a URL. Key VALUES are read here for one header and
    never travel further (zero-echo)."""
    if url is not None:
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return [], "url must be an http(s) endpoint"
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return [], "url must be an http(s) endpoint with a host"
        return [(url, "")], None
    try:
        cfg = cli.resolve_model_config()
    except Exception as e:  # noqa: BLE001 — class name only
        return [], f"model config unavailable: {type(e).__name__}"
    if not cfg.upstreams and cfg.upstreams_note:
        return [], f"mycore.upstreams: {cfg.upstreams_note}"
    return [(base, _probe_key(key_env))
            for base, key_env, _model in cfg.chain()[1:]], None


# ---------------------------------------------- D1 model discovery (round D) --
def _discover_timeout() -> float:
    """Seconds allowed to ONE discovery fetch. Default = the documented 10s
    ceiling; AIDOG_DISCOVER_TIMEOUT is the offline-test seam and is CLAMPED
    to that same ceiling, so a seam can only ever make the test faster — it
    can never ask the product to wait longer than it promises."""
    raw = (os.environ.get("AIDOG_DISCOVER_TIMEOUT") or "").strip()
    try:
        value = float(raw) if raw else DISCOVER_TIMEOUT_MAX
    except ValueError:
        value = DISCOVER_TIMEOUT_MAX
    return min(DISCOVER_TIMEOUT_MAX, max(DISCOVER_TIMEOUT_MIN, value))


def _model_id_ok(value: str) -> bool:
    """The SAME grammar POST /api/settings applies to mycore.models entries:
    a discovery answer offers only ids the save path would accept, so the
    operator can never pick a chip that the whitelist refuses later."""
    return bool(value) and value == value.strip() and len(value) <= MODEL_ID_MAX \
        and not any(ord(c) < 32 or ord(c) == 127 for c in value)


def _discover_echo(base: str) -> str:
    """The submitted endpoint echoed back WITHOUT userinfo, query or
    fragment: settings may carry a credential in any of those, and nothing
    we answer, log or raise may repeat it. The REQUEST is sent as given —
    only the echo is stripped."""
    try:
        parts = urllib.parse.urlsplit(base)
        netloc = parts.netloc.rsplit("@", 1)[-1]   # drop user:pass@host
        return urllib.parse.urlunsplit(
            (parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        return ""


def _strip_ctl(value: str) -> str:
    """Paste hygiene at the discover entry: a URL or key copied out of a
    chat/CSV line often carries a stray CR/LF/TAB in the MIDDLE (str.strip()
    only trims the ends), and urlsplit/http.client then fails on the control
    char with an opaque class instead of a directory read. Every control char
    (ord < 32 plus DEL) is dropped and the ends are trimmed; the value is
    only ever used — never echoed, never logged, never serialized."""
    return "".join(c for c in value
                   if not (ord(c) < 32 or ord(c) == 127)).strip()


def _discover_candidates(base: str) -> list[str]:
    """GET targets in order (three, never more than four). {base}/models
    first — this product stores mycore.base_url WITH the /v1 suffix (the
    same convention _probe_model_key already uses) — then {base}/v1/models
    when the path does not already end in /v1, so a bare vendor host typed
    into the field still resolves the standard directory, then the root
    /api/models some relays expose instead (deduped: a base under /api
    already produced it). All are read-only directory reads; only 404/405
    moves on to the next one."""
    try:
        parts = urllib.parse.urlsplit(base)
    except ValueError:
        return [base.rstrip("/") + "/models"]
    tail = parts.path.rstrip("/")

    def build(suffix: str) -> str:
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, tail + suffix, parts.query, ""))

    out = [build("/models")]
    if not tail.endswith("/v1"):
        out.append(build("/v1/models"))
    else:
        # A /v1 base may still serve the directory at the root (observed on
        # the local gateway: /v1/models answers an empty list while /models
        # carries the real one) — offer the root as the fallback candidate.
        out.append(urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, "/models", parts.query, "")))
    # some relays expose the directory at root /api/models instead of the
    # OpenAI paths; a base under /api already produced it above (dedupe) and
    # the list stays at three candidates (<= the promised four).
    api = urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, "/api/models", parts.query, ""))
    if api not in out:
        out.append(api)
    return out[:4]


def _discover_auth(base: str, api_key: str, slot: str = "") -> tuple[str, str]:
    """api_key rule (D1 + console fix car slot), the cases, in order:
      1. an inline key travels ONLY as this host's Authorization header;
      2. an explicit `slot` NAME resolves its saved value (process env first,
         then secrets.env — the same seam as upstreams/test); the value
         lives in this frame only and the response reports auth="slot".
         The handler already refused an unset slot, so an empty resolve
         here answers "none" — never a silent fallback to another key;
      3. an empty key against the CONFIGURED endpoint (settings
         mycore.base_url) resolves the saved MODEL_API_KEY slot — handy, and
         the value never leaves this machine;
      4. an empty key against any other endpoint sends NO Authorization, so
         an honest 401 tells the operator a key is needed.
    The returned value lives in the caller's frame only — it is never echoed,
    never logged and never serialized."""
    if api_key:
        return api_key, "key"
    if slot:
        try:
            value = (os.environ.get(slot, "") or read_env_slot(slot) or "")
        except Exception:  # noqa: BLE001 — an unreadable store reads absent
            value = ""
        if value:
            return value, "slot"
        return "", "none"
    stored = ""
    try:
        mc = load_settings().get("mycore")
        stored = (str(mc.get("base_url") or "").strip()
                  if isinstance(mc, dict) else "")
    except Exception:  # noqa: BLE001 — an unreadable store answers "no slot"
        stored = ""
    if stored and base.rstrip("/") == stored.rstrip("/"):
        try:
            value = (os.environ.get("MODEL_API_KEY")
                     or read_env_slot("MODEL_API_KEY") or "")
        except Exception:  # noqa: BLE001 — an unreadable store reads absent
            value = ""
        if value:
            return value, "slot"
    return "", "none"


def discover_models(base: str, api_key: str = "", slot: str = "") -> dict:
    """D1: read-only GETs of the endpoint's model directory — at most three
    path candidates, each tried with at most three credential shapes (a key
    degrades Bearer -> x-api-key -> x-goog-api-key on a 401/403). Directory
    reads only: zero tokens are spent and no completion is ever touched.

    Success -> {ok, base_url (sanitized echo), count, total, truncated, auth,
    models:[{id}]}; failure -> {ok:false, reason} where reason is ONLY an HTTP
    status, an exception class or one of the fixed guard words
    (body-too-large / not-compatible): never the URL, never a query, never a
    body line, never the key. `total` is what the endpoint listed, `count` is
    what we can honestly offer (grammar-clean, key-free, capped at 200), so
    `count < total` — by either cap or filter — is visible instead of silent.
    A reflecting endpoint cannot echo the key back either: an id containing
    it is dropped like a malformed one."""
    key, auth = _discover_auth(base, api_key, slot)
    try:
        parts = urllib.parse.urlsplit(base)
        scheme, host = parts.scheme, parts.hostname
    except ValueError:
        scheme, host = "", None
    if scheme not in ("http", "https") or not host:
        # defense in depth: this function is only ever reached through the
        # handler's 400, and a non-http scheme would otherwise be fetched by
        # urllib's other openers (ftp, file) — refuse here as well.
        return {"ok": False, "reason": "bad-url", "auth": auth}
    # Browser-shaped UA (owner 2026-11-10): a read-only directory GET with
    # no credential in it, but some relays/CDNs refuse a non-browser agent
    # outright — the fetch must look like the console page that drives it.
    # Credential shapes, in order, when a key travels: a relay that rejects
    # the Bearer form often names x-api-key / x-goog-api-key in its 401 —
    # try those on the SAME url before calling the endpoint unauthorized.
    # No key -> exactly ONE headerless request: an honest 401 is the answer.
    shapes: list[dict[str, str]] = (
        [{"Authorization": "Bearer " + key},
         {"x-api-key": key},
         {"x-goog-api-key": key}] if key else [{}])
    timeout = _discover_timeout()
    candidates = _discover_candidates(base)
    raw = b""
    status = 0
    reason = "HTTP 404"
    remembered: tuple[int, bytes] | None = None   # an empty-directory 200
    for i, url in enumerate(candidates):
        verdict = "fail"
        for j, shape in enumerate(shapes):
            headers = {"User-Agent": DISCOVER_UA}
            headers.update(shape)
            try:
                req = urllib.request.Request(url, headers=headers)
                with netguard.urlopen(req, timeout=timeout) as resp:
                    status = int(getattr(resp, "status", 200) or 200)
                    raw = resp.read(DISCOVER_BODY_MAX + 1)
                verdict = "ok"
            except urllib.error.HTTPError as e:
                status = int(getattr(e, "code", 0) or 0)
                reason = f"HTTP {status}"
                if status in (401, 403) and j + 1 < len(shapes):
                    verdict = "auth"   # next credential shape, SAME url
                    continue
                verdict = ("path" if status in (404, 405)
                           and i + 1 < len(candidates) else "fail")
            except urllib.error.URLError as e:
                inner = getattr(e, "reason", None)
                reason = (type(inner).__name__ if inner is not None
                          else "URLError")
                verdict = "fail"
            except Exception as e:  # noqa: BLE001 — class name only, never text
                reason = type(e).__name__
                verdict = "fail"
            break              # one verdict per url (auth retries `continue`)
        if verdict == "ok":
            # a real response: stop asking — unless it is an empty directory
            # with a fallback candidate left (the /v1-stub gateway case: the
            # empty stub must not mask a real root /models list)
            if i + 1 < len(candidates):
                try:
                    probe = json.loads(raw.decode("utf-8"))
                    ent = probe.get("data") if isinstance(probe, dict) else None
                    if isinstance(ent, list) and not ent:
                        remembered = (status, raw)
                        reason = "HTTP 404"
                        continue
                except Exception:  # noqa: BLE001 — not JSON: treat as real
                    pass
            break
        if verdict == "path":
            if remembered:                  # prefer the empty directory
                status, raw = remembered
                break
            continue                       # try the next path candidate
        # fail: honest refusal / transport error / every shape refused
        if remembered:
            status, raw = remembered
            break
        return {"ok": False, "reason": reason, "auth": auth}
    else:
        if remembered:
            status, raw = remembered
        else:
            return {"ok": False, "reason": reason, "auth": auth}
    if not (200 <= status < 300):
        return {"ok": False, "reason": f"HTTP {status}", "auth": auth}
    if len(raw) > DISCOVER_BODY_MAX:
        return {"ok": False, "reason": "body-too-large", "auth": auth}
    try:
        doc = json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001 — JSONDecodeError etc.
        return {"ok": False, "reason": type(e).__name__, "auth": auth}
    entries = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        return {"ok": False, "reason": "not-compatible", "auth": auth}
    total = len(entries)
    models: list[str] = []
    for item in entries:
        ident = item.get("id") if isinstance(item, dict) else item
        if not isinstance(ident, str) or not _model_id_ok(ident):
            continue                            # a save-refused id: not offered
        if key and key in ident:
            continue                            # zero echo: a reflecting endpoint
        models.append(ident)
        if len(models) >= DISCOVER_MODELS_MAX:
            break
    return {"ok": True, "base_url": _discover_echo(base),
            "count": len(models), "total": total,
            "truncated": len(models) < total, "auth": auth,
            "models": [{"id": m} for m in models]}


def _slot_present(name: str) -> bool:
    """Presence of ONE model-key slot: process env first (operator override
    wins), then the secrets.env slot the console writes. Value never leaves
    this boolean."""
    try:
        return bool(os.environ.get(name) or read_env_slot(name))
    except Exception:  # noqa: BLE001 — an unreadable store reads as absent
        return False


def _decision_row(mc: dict | None = None) -> dict:
    """Car 4 (D6): The Model panel's decision endpoint row. Presence/flags
    only — the key VALUE never serializes, and `url`/`model` echo the stored
    strings (empty = the vendor default) so the form round-trips instead of
    painting the defaults into the inputs. P1-①: `url` rides the read-side
    QUERY projection — this row is part of the tokenless endpoint list, and
    the write-back restores the stored query when the destination did not
    change. Fail-soft: an unreadable client still answers a well-formed row
    with an honest reason WORD."""
    try:
        from mycore import decision as _deci      # noqa: PLC0415 — lazy import
    except Exception as e:  # noqa: BLE001 — class name only
        return {"enabled": False, "url": "", "model": "", "router_model": "",
                "key_slot": "DECISION_API_KEY", "key_set": False,
                "active": False, "reason": type(e).__name__}
    if mc is None:
        settings = load_settings()
        raw = settings.get("mycore") if isinstance(settings.get("mycore"), dict) else None
        mc = raw if isinstance(raw, dict) else {}
    block = mc.get("decision") if isinstance(mc, dict) else None
    block = block if isinstance(block, dict) else {}
    try:
        cfg = _deci.config()
        reason, active, key_set = cfg["reason"], cfg["active"], cfg["key_set"]
    except Exception as e:  # noqa: BLE001 — class name only
        reason, active, key_set = type(e).__name__, False, False
    return {"enabled": block.get("enabled") is True,
            "url": _redact_url_query(
                block.get("url") if isinstance(block.get("url"), str) else ""
            )[0],
            "model": block.get("model") if isinstance(block.get("model"), str) else "",
            "router_model": (block.get("router_model")
                             if isinstance(block.get("router_model"), str) else ""),
            "key_slot": _deci.KEY_ENV, "key_set": key_set,
            "active": active, "reason": reason}


def collect_endpoint_cooldown() -> dict:
    """Read only the configured units' backoff in this console process.

    The exact runtime URL and slot name are used for lookup only. Return
    positions for both and a display label only for known model-key slots;
    the legacy operator-level upstream grammar permits arbitrary slot names.
    This reads no credentials and makes no requests to model providers.
    """
    out: dict = {"scope": "console-process", "available": False,
                 "endpoints": []}
    try:
        cfg = cli.resolve_model_config()
    except Exception as e:  # noqa: BLE001 — never echo a config error
        sys.stderr.write(f"endpoint cooldown unavailable err={type(e).__name__}\n")
        return out
    health = modeltier.SHARED_HEALTH
    endpoints = []
    for index, (base, key_env, _model) in enumerate(cfg.chain(), 1):
        slots = (s for s in (key_env or "").split(",") if s)
        keys = []
        for position, slot in enumerate(tuple(slots) or ("",), 1):
            ident = health.identity(base, slot)
            seen = health.observed(ident)
            remaining = health.remaining(ident)
            row = {"index": position, "state": (
                "cooling" if remaining > 0 else
                "not-cooling" if seen else "unobserved")}
            if slot in MODEL_KEY_SLOTS:
                row["label"] = slot
            if remaining > 0:
                row["remaining_s"] = remaining
            keys.append(row)
        endpoints.append({"index": index, "slots": keys})
    out.update(available=True, endpoints=endpoints)
    return out


def collect_endpoints() -> dict:
    """GET /api/mycore/endpoints (v0.5.55) — the normalized chain for the
    Model panel. `source` names which track configured it:
    env | endpoints (structured) | upstreams (one-line) | none | invalid.

    Each row is {url, model, keys:[{slot, set}], primary:bool} — slot NAMES
    and presence booleans only, never a value (zero-echo), so the panel can
    render chips and route per-key probes without ever seeing a secret.
    The one-line track parses into the SAME row shape (dual-track UI: an old
    config looks identical to a new one). Fail-soft: a parse problem answers
    200 with source=invalid + note, never a 500."""
    settings = load_settings()
    mc = settings.get("mycore") if isinstance(settings.get("mycore"), \
                                               dict) else {}
    out: dict = {"source": "none", "endpoints": [],
                 "rotation": "", "max_rpm": 0, "max_tpm": 0,
                 "decision": _decision_row(mc), "note": ""}
    if isinstance(mc, dict):
        out["rotation"] = mc.get("rotation") if mc.get("rotation") in (
            "ordered", "round_robin") else ""
        for key, attr, ceiling in (("max_rpm", "max_rpm", modeltier.MAX_RPM),
                                   ("max_tpm", "max_tpm", modeltier.MAX_TPM)):
            val = mc.get(key)
            if type(val) is int and 0 <= val <= ceiling:
                out[attr] = val
    env_spec = (os.environ.get("MYCORE_UPSTREAMS") or "").strip()
    structured = mc.get("endpoints") if isinstance(mc, dict) else None
    line_spec = (mc.get("upstreams") if isinstance(mc, dict) else "") or ""
    chain: list[tuple[str, str, str]] = []
    try:
        cfg = cli.resolve_model_config()
        primary = (cfg.base_url, cfg.api_key_env, cfg.model)
    except Exception as e:  # noqa: BLE001 — class name only
        return {**out, "note": f"model config unavailable: {type(e).__name__}"}
    if env_spec:
        chain = [primary] + list(cfg.upstreams)
        if cfg.upstreams or not cfg.upstreams_note:
            out["source"] = "env"
        else:
            out["source"] = "invalid"
            out["note"] = f"MYCORE_UPSTREAMS: {cfg.upstreams_note}"
    elif isinstance(structured, list) and structured:
        chain = [primary] + list(cfg.upstreams)
        if cfg.upstreams or not cfg.upstreams_note:
            out["source"] = "endpoints"
        else:
            out["source"] = "invalid"
            out["note"] = f"mycore.endpoints: {cfg.upstreams_note}"
    elif line_spec.strip():
        chain = [primary] + list(cfg.upstreams)
        if cfg.upstreams or not cfg.upstreams_note:
            out["source"] = "upstreams"
        else:
            out["source"] = "invalid"
            out["note"] = f"mycore.upstreams: {cfg.upstreams_note}"
    else:
        chain = [primary]
    rows: list[dict] = []
    for idx, item in enumerate(chain):
        # chain mixes the primary (plain 3-tuple) with cfg.upstreams entries
        # (Upstream dataclasses) — normalize to (base, key_env, model).
        if isinstance(item, modeltier.Upstream):
            base, key_env, model = (item.base_url, item.key_env, item.model)
        else:
            base, key_env, model = item
        slots = [s for s in (key_env or "").split(",") if s] or [""]
        # P1-①: EVERY row's query is projected, not only the primary's — a
        # backup endpoint can carry a signed query just like base_url, and
        # this is a tokenless read. The endpoint editor writes non-primary
        # row urls back (they ride the settings save), so the `<redacted>`
        # query doubles as the "keep the stored value" sentinel resolved by
        # _unredact_endpoints; the primary row is never written back here.
        url, redacted = _redact_url_query(base)
        if redacted:
            if idx == 0:
                out["base_url_query_redacted"] = True
            else:
                out["endpoints_query_redacted"] = True
        row = {
            "url": url,
            "model": model,
            "primary": idx == 0,
            "keys": [{"slot": s, "set": _slot_present(s)} if s else
                     {"slot": "", "set": False} for s in slots],
        }
        # v0.5.124: a structured endpoint may declare its OWN rate caps.
        # Numbers only (a declared 0 = "no cap here") — absent means the
        # endpoint inherits the global knobs, which the panel shows from the
        # top-level max_rpm/max_tpm fields beside it.
        if isinstance(item, modeltier.Upstream):
            if item.rpm is not None:
                row["rpm"] = item.rpm
            if item.tpm is not None:
                row["tpm"] = item.tpm
        rows.append(row)
    out["endpoints"] = rows
    # full model-key catalog presence so the panel can render
    # pool chips for slots no endpoint references yet — presence booleans
    # only, values never (zero-echo). P1-4: OPENAI_API_TOKEN is the INBOUND
    # gate token and is no longer a model-key slot.
    out["key_presence"] = {name: _slot_present(name)
                           for name in MODEL_KEY_SLOTS}
    return out


def collect_console() -> dict:
    """GET /api/console — the console's own address facts (loopback READ,
    no auth — same trust class as /api/status: a status surface a browser
    on this machine may paint without a token; it carries no secret).

    Car A2 (port standard): the UI must show WHERE the console listens and
    TELL THE TRUTH about the source, so an env override is never silently
    overwritten by the settings card."""
    pinned = None
    try:
        pinned = int((WEB_DIR / "port.local").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pass
    return {
        "host": HOST,
        "port": PORT,
        "source": PORT_SOURCE,          # env | file | default
        "pinned_port": pinned if 1024 <= (pinned or 0) <= 65535 else None,
        "restart_required": pinned is not None and pinned != PORT,
        "default_port": 19167,
        "url": f"http://{HOST}:{PORT}",
        # Novice recovery (owner ask 2026-11-01): the install folder, so the
        # console can tell a lost-token user WHERE to run the grep. The
        # console binds loopback only — a browser on this machine IS the
        # machine's owner; a path is not a credential.
        "repo": str(REPO),
    }


# ------------------------------------ car K: recovery center (read face) ------
def _old_log_files(days: int = 7) -> list[Path]:
    """Our OWN log artifacts older than N days (car K B7): `*.log` under
    repo/data and repo/deploy ONLY — never secrets, never settings, never
    backups, never today's live logs (their mtime is recent by definition)."""
    cutoff = time.time() - days * 86400
    out: list[Path] = []
    for root in (REPO / "data", REPO / "deploy"):
        try:
            for p in root.glob("**/*.log"):
                try:
                    if p.stat().st_mtime < cutoff:
                        out.append(p)
                except OSError:
                    continue
        except OSError:
            continue
    return out


def _git_dirty_files(limit: int = 20) -> list[str]:
    """B6 (diagnosis ONLY): the dirty worktree's file NAMES — the operator
    decides (commit/stash/discard); this product never auto-cleans."""
    try:
        proc = subprocess.run(["git", "status", "--porcelain"], cwd=str(REPO),
                              capture_output=True, text=True, timeout=5)
    except Exception:  # noqa: BLE001 — git absent = no diagnosis, no error
        return []
    if proc.returncode != 0:
        return []
    return [ln[3:].strip() for ln in proc.stdout.splitlines()
            if ln.strip()][:limit]


def collect_recovery() -> dict:
    """GET /api/recovery — the recovery center's read face (car K; loopback
    no-auth like /api/status). Diagnose-only facts; every ACTION endpoint is
    Bearer-gated separately. Each block is fail-soft: an unreadable source
    degrades to an honest unknown, never a 500."""
    wdf = mycore_watchdog_facts()
    # B9: settings.json unparsable -> the server silently runs on defaults;
    # the recovery card must SAY so (an honest banner, never a silent drop)
    try:
        json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        settings_bad = False
    except (OSError, ValueError):
        settings_bad = True
    # B8: the console restart-loop counters live in the watchdog's state
    # file (its own verdict, not a guess)
    cstate: dict = {}
    try:
        doc = json.loads(MYCORE_WD_STATE.read_text(encoding="utf-8"))
        cstate = (doc.get("targets") or {}).get("console") or {}
    except (OSError, ValueError):
        pass
    # B10: clock sanity — a watchdog state file mtime in the FUTURE is a
    # real, offline-detectable clock failure (negative age).
    age = wdf.get("age_sec")
    # B5: the two retired transition-era sessions
    leftovers = [s for s in ("aidog_gw", "aidog_wd")
                 if _tmux_session_exists(s)]
    # B4: proxy mode (deploy/proxy.local wins over the env chain at restart)
    pf = REPO / "deploy" / "proxy.local"
    mode = "default"
    if pf.is_file():
        try:
            mode = "custom" if pf.read_text(encoding="utf-8").strip() \
                else "direct"
        except OSError:
            mode = "unknown"
    logs = _old_log_files()
    return {
        "watchdog": {"process": wdf.get("process"),
                     "state": wdf.get("state"),
                     "age_sec": age,
                     "targets": wdf.get("targets"),
                     "escalation": wdf.get("escalation")},
        "settings_unreadable": settings_bad,
        "console_restarts": int(cstate.get("restart_attempts") or 0),
        "clock_skew_sec": (-age if isinstance(age, int) and age < -30
                           else None),
        "leftovers": leftovers,
        "old_logs": {"count": len(logs),
                     "bytes": sum(p.stat().st_size for p in logs
                                  if p.is_file())},
        "proxy": {"mode": mode},
        "git_dirty": _git_dirty_files(),
    }


def collect_journey() -> dict:
    """GET /api/journey — the adoption ladder + the five ritual moments
    (car D, the L0–L4 doctrine: each level adds ONE concept; a user parked
    at ANY level is a success; the five moments are first-class objects
    with local, credential-free acceptance facts). No new telemetry — the
    moment-arrival METRICS instrumentation stays owner-gated per the
    2026-10-31 ruling; this endpoint only computes the owner's own local
    state so the console can celebrate it."""
    from mycore import sniff as _sniff
    # ---- stages: L0 always; L1 = a brain is pointed at (key slot filled
    # or a non-default endpoint); L2 = a learned skill exists; L3 = TG
    # configured; L4 = always available (the advanced surfaces never left).
    # Car A-6: the L1 rule (including the keyless loopback probe) lives in
    # `brain_facts()` — one truth shared with GET /api/companion.
    l1 = brain_facts()
    try:
        sdir = profile_paths.skills_dir(REPO)
        learned = [p for p in sdir.iterdir()] if sdir.is_dir() else []
    except OSError:
        learned = []
    l2 = len(learned) > 0
    l3 = (bool(read_env_slot("MYCORE_TG_TOKEN"))
          and bool(read_env_slot("AIDOG_TG_ALLOWED_USERS")))
    nxt = ("l1" if not l1 else "l2" if not l2
           else "l3" if not l3 else "l4")
    # ---- moments: 1 first bark (a sniff finding landed); 2 first response
    # (curated memory exists); 3 first job (a learned skill was adopted);
    # 4 pocket (TG configured AND actually polling); 5 remembers you
    # (memory exists AND a real chat session happened).
    try:
        m1 = len(_sniff.load_findings()) > 0
    except Exception:  # noqa: BLE001 — absent store = moment not yet
        m1 = False
    try:
        mem, _usr = profile_paths.memory_slots(REPO)
        m2 = bool(mem.read_text(encoding="utf-8").strip())
    except (OSError, ValueError, IndexError):
        m2 = False
    m3 = l2
    m4 = bool(l3 and tg_polling())
    m5 = False
    try:
        sdir2 = chat_sessions_dir()
        m5 = m2 and any(p.is_file() and p.stat().st_size > 100
                        for p in sdir2.glob("*.jsonl"))
    except OSError:
        m5 = False
    return {
        "stages": {"l0": True, "l1": l1, "l2": l2, "l3": l3, "l4": True},
        "next": nxt,
        "moments": {"bark": m1, "response": m2, "job": m3,
                    "pocket": m4, "remembers": m5},
    }


def _wsl_to_windows(path: str) -> str:
    """Translate a WSL drive spelling into the Windows one, else return "".

    Car HUB-8b (owner report, 2026-12-11): the Access card handed a person on
    Windows a Linux mount path to open with `findstr`, which cannot see it.
    One folder, two honest spellings, decided here instead of by the reader.
    """
    m = re.fullmatch(r"/mnt/([a-zA-Z])(/.*)?", path)
    if not m:
        return ""
    drive, rest = m.group(1).upper(), (m.group(2) or "").replace("/", "\\")
    return drive + ":" + (rest or "\\")


def _lock_hint(store_state: str) -> dict:
    """Where the missing passphrase file belongs, when the store is locked.

    Car HUB-8c: an encrypted store whose passphrase file is absent fails
    closed, so no command can produce a key until that file is back. The card
    used to say "restore the passphrase file" without naming it -- a sentence
    a person cannot act on. The PATH is not a secret (it is where a secret
    would be read from); its VALUE never leaves the disk.
    """
    if store_state != "locked":
        return {}
    try:
        pw = str(secrets_store.passphrase_path())
    except Exception:                      # a broken env override is not a 500
        pw = ""
    return {"passphrase": pw, "passphrase_env": "AIDOG_SECRETS_PASSPHRASE_FILE"}


def _token_recipe(store_state: str, token_set: bool) -> dict:
    """How a person reads a console key that already exists (car HUB-8b).

    Commands only, never a value and never a credential -- the browser gets
    instructions it could have written itself. WHICH instructions is decided
    by the store's own shape, because a claim that cannot work is worse than
    no claim: this machine's `secrets.env` is an encrypted envelope, so the
    `grep`/`findstr` line the first version of this card showed could never
    have produced a token (the owner proved it in one paste).
    """
    lock = _lock_hint(store_state)
    if not token_set:
        return {"store": store_state, "folder": "", "folder_win": "",
                "file": "", "file_win": "", "lines": [], **lock}
    repo = str(REPO)
    file = str(SECRETS)
    folder_win = _wsl_to_windows(repo) or (repo if ":" in repo[:3] else "")
    file_win = (folder_win + "\\secrets.env") if folder_win else ""
    if store_state == "plain":
        # A plaintext store is exactly what a text search can read.
        lines = [{"os": "posix",
                  "cmd": "grep '^WEB_TOKEN=' " + shlex.quote(file)},
                 {"os": "win",
                  "cmd": 'findstr /B WEB_TOKEN "' + (file_win or file) + '"'}]
    else:
        # Encrypted (or locked): only the store's own reader can answer, and
        # that reader is a command run INSIDE the install folder.
        runtime = REPO / "runtime"
        win_py = ("runtime\\python.exe"
                  if (runtime / "python.exe").is_file() else "python")
        posix_py = ("runtime/bin/python3"
                    if (runtime / "bin" / "python3").is_file() else "python3")
        lines = [{"os": "posix",
                  "cmd": posix_py + " deploy/aidog_secrets.py shell-env"
                                    " --bare WEB_TOKEN"},
                 {"os": "win",
                  "cmd": win_py + " deploy\\aidog_secrets.py shell-env"
                                  " --bare WEB_TOKEN"}]
    return {"store": store_state, "folder": repo, "folder_win": folder_win,
            "file": file, "file_win": file_win, "lines": lines, **lock}


def collect_setup() -> dict:
    """GET /api/setup — the activation checklist (loopback READ, no auth).

    Presence/booleans only: every row carries a state word and a hint, never a
    value (the credential values stay inside read_env_slot). Item order is
    fixed (SETUP_ITEMS + model_endpoint + service) and `ready` = every
    REQUIRED row ok + the model endpoint reachable — the wizard's own
    `aidog setup --check` pending semantics, mirrored. Car I: under
    region.code == "cn" the two Telegram slots report required=False (Q5 —
    a Feishu/DingTalk-only install can reach ready); global is byte-identical
    to the pre-car-I behavior. The service row is not part of `ready`: a bot
    may be deliberately off (fail-closed pending).
    """
    settings = load_settings()
    region_code = str((settings.get("region") or {}).get("code") or "global")
    tg_optional = region_code == "cn"
    items: list[dict] = []
    for item_id, slot, hint_key, hint_en in SETUP_ITEMS:
        value = read_env_slot(slot)
        required = slot in REQUIRED_SLOTS and not (
            tg_optional and slot in TG_SLOTS_OPTIONAL_UNDER_CN)
        present = bool(value)
        # An EMPTY value is pending (not a format violation); a non-empty value
        # that breaks the mirrored wizard pattern is invalid (fmt False).
        fmt = (not present) or bool(re.match(SLOT_PATTERNS[slot], value))
        state = "empty" if not present else ("set" if fmt else "invalid")
        ok = (state == "set") if required else (state != "invalid")
        items.append({"id": item_id, "required": required, "ok": ok,
                      "fmt": fmt, "state": state,
                      "hint": hint_key, "hint_en": hint_en})
    base = str((settings.get("mycore") or {}).get("base_url") or "")
    url_fmt = bool(re.match(r"^https?://\S+$", base))
    reachable = endpoint_reachable(base) if url_fmt else False
    if not base:
        ep_state = "empty"
    elif not url_fmt:
        ep_state = "invalid"
    else:
        ep_state = "reachable" if reachable else "unreachable"
    items.append({"id": "model_endpoint", "required": True,
                  "ok": bool(url_fmt and reachable), "fmt": url_fmt,
                  "state": ep_state, "hint": "act.hint.model_endpoint",
                  "hint_en": "any http(s) OpenAI-compatible base_url"})
    svc_state = mycore_service_facts()["state"]
    items.append({"id": "service", "required": False,
                  "ok": svc_state == "running", "fmt": None,
                  "state": svc_state, "hint": "act.hint.service",
                  "hint_en": "chat service (Telegram bot) state"})
    # Car T-1: a fresh folder (the portable build has no installer and no
    # secrets.env at all) can create its own console token from the UI — see
    # POST /api/setup/token. The flag is honest about the ONE condition the
    # route enforces: the slot is empty AND the store is readable. Presence
    # only, never a value.
    # Car HUB-8 (owner report, 2026-12-11): the Access card must be able to
    # say "the key exists, here is where to read it" WITHOUT letting the
    # browser read it. `token_set` is presence only -- the same fact
    # /api/secrets already exposes for this slot, never its value.
    token_set = bool(read_env_slot("WEB_TOKEN"))
    store_state = secrets_store.state(SECRETS)   # absent|plain|locked|unlocked
    can_create_token = (not token_set and store_state != "locked")
    ready = all(i["ok"] for i in items if i["required"])
    # P1-①: `/api/setup` is a loopback read with NO token — the endpoint it
    # reports must carry the same query projection every other settings
    # surface applies. The reachability probe above uses the REAL url.
    endpoint, _redacted = _redact_url_query(base)
    return {"ready": ready, "items": items, "service": svc_state,
            "model": {"endpoint": endpoint, "reachable": reachable},
            "can_create_token": can_create_token,
            "token_set": token_set,
            "secrets_state": store_state,
            "token_recipe": _token_recipe(store_state, token_set)}


def _tmux_session_exists(name: str) -> bool:
    """tmux session probe for the restart gate — read-only, 5s cap, never
    raises (a missing tmux binary reads as 'no session' = honest 409)."""
    try:
        return subprocess.run(["tmux", "has-session", "-t", name],
                              capture_output=True, timeout=5).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def restart_chat_service() -> tuple[int, dict]:
    """POST /api/service/restart core (§1.2): restart ONLY the chat-service
    tmux session. (Car K: the console gained its OWN separate restart target
    that answers 202 first — see restart_console_self; THIS function still
    never touches the console.)

    Session names are the real ones: `aidog_svc` for the default profile
    (deploy/boot_services.sh) and `aidog_svc_<name>` for a named profile, whose
    start interface is `deploy/profile_ctl.sh start <name>` (idempotent: it only
    creates the console session when it is missing, so it never bounces this
    console). Logs carry the session name and a return code — nothing else.
    """
    try:
        profile = profile_paths.profile_name()
    except Exception as e:  # noqa: BLE001 — ProfileError: fail-closed, no guess
        return 503, {"error": f"profile resolution failed: {type(e).__name__}"}
    session = f"aidog_svc_{profile}" if profile else "aidog_svc"
    if not _tmux_session_exists(session):
        # Native mode (Windows/macOS portable folders without tmux): restart
        # the folder's own detached service process instead of refusing.
        if os.name == "nt" or not shutil.which("tmux"):
            try:
                from lib import stack_activate  # noqa: PLC0415
                res = stack_activate.restart_service(
                    REPO, port=PORT, python=sys.executable)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"service restart native failed "
                                 f"err={type(e).__name__}\n")
                return 500, {"error": "service restart failed",
                             "target": "service"}
            ok = bool(res.get("ok"))
            sys.stderr.write(
                f"service restart native ok={ok} "
                f"service={(res.get('service') or {}).get('state')} "
                f"pending={bool(res.get('pending'))}\n")
            return (200 if ok else 409), res
        return 409, {"error": "chat service not running under tmux",
                     "target": "service"}
    try:
        subprocess.run(["tmux", "kill-session", "-t", session],
                       capture_output=True, timeout=10)   # rc ignored by design
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"service restart kill failed session={session} "
                         f"rc={type(e).__name__}\n")
        return 500, {"error": "session kill failed"}
    if profile:
        cmd = ["bash", str(REPO / "deploy/profile_ctl.sh"), "start", profile]
    else:
        cmd = ["bash", str(REPO / "deploy/boot_services.sh"), "start"]
    rc = -1
    try:
        rc = subprocess.run(cmd, cwd=str(REPO), capture_output=True,
                            timeout=25).returncode
    except subprocess.TimeoutExpired:
        sys.stderr.write(f"service restart requested target=service "
                         f"session={session} rc=timeout\n")
        return 504, {"error": "service start timed out"}
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"service restart requested target=service "
                         f"session={session} rc={type(e).__name__}\n")
        return 500, {"error": "service start failed"}
    sys.stderr.write(f"service restart requested target=service "
                     f"session={session} rc={rc}\n")
    if rc != 0:
        return 500, {"error": "service start failed", "rc": rc}
    return 200, {"ok": True, "target": "service"}


def restart_watchdog_recycle() -> tuple[int, dict]:
    """Car K B1: recycle the mycore watchdog session — the same class of
    action as the config-snapshot guard in boot_services start_mwd, exposed
    to the web. Kill ONLY python processes matching our own pattern (a bare
    pattern match would reap an operator's grep — the self-match class the
    guard already documents), then boot_services start brings a fresh
    session up with the CURRENT config. Detached + answered: the request
    never blocks on the ~8s bring-up; the recovery card refreshes the
    facts."""
    sh = ("tmux kill-session -t aidog_mwd 2>/dev/null; "
          "for p in $(pgrep -f 'python3 -m mycore\\.watchdog'); do "
          "c=$(ps -o comm= -p \"$p\" 2>/dev/null | tr -d ' '); "
          "case \"$c\" in python*) kill \"$p\" 2>/dev/null;; esac; done; "
          f"bash {REPO}/deploy/boot_services.sh start "
          f">> {REPO}/data/recovery_watchdog.log 2>&1")
    try:
        subprocess.Popen(["/bin/sh", "-c", sh], cwd=str(REPO),
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
    except OSError as e:  # noqa: BLE001
        sys.stderr.write(f"recovery action=watchdog_restart spawn="
                         f"{type(e).__name__}\n")
        return 500, {"error": f"spawn failed: {type(e).__name__}"}
    sys.stderr.write("recovery action=watchdog_restart result=issued\n")
    return 200, {"ok": True, "target": "watchdog", "issued": True,
                 "note": "watchdog recycling — facts refresh within one "
                         "cycle (≤60s)"}


def restart_console_self() -> tuple[int, dict]:
    """Car K B3: the console restarts ITSELF — the ONE self-referential
    action, so the contract is explicit: answer 202 FIRST (the reply lands
    before anything dies), then a detached child kills THIS process after a
    2s grace and runs boot_services start. In production the tmux session
    ends and the watchdog (or boot) brings the console back; the UI tells
    the user the page will drop for a moment. The child kills the CONSOLE'S
    OWN PID — never a session name — so an isolated test console can never
    take the production session with it."""
    pid = os.getpid()
    sh = (f"sleep 2; kill {pid} 2>/dev/null; "
          f"bash {REPO}/deploy/boot_services.sh start "
          f">> {REPO}/data/console_restart.log 2>&1")
    try:
        subprocess.Popen(["/bin/sh", "-c", sh], cwd=str(REPO),
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
    except OSError as e:  # noqa: BLE001
        sys.stderr.write(f"recovery action=console_restart spawn="
                         f"{type(e).__name__}\n")
        return 500, {"error": f"spawn failed: {type(e).__name__}"}
    sys.stderr.write("recovery action=console_restart result=queued\n")
    return 202, {"ok": True, "target": "console", "queued": True,
                 "note": "the console restarts in ~2s — this page drops and "
                         "comes back (the watchdog brings it up)"}


def _cron_jobs_path() -> Path:
    """Cron registry seam (one line so tests can point POST /api/cron at a
    temp registry). Production callers never pass anything."""
    from mycore import scheduler as _scheduler   # noqa: PLC0415 — lazy import
    return _scheduler.default_jobs_path()


def cron_delete(job_id: str) -> tuple[int, dict]:
    """POST /api/cron {action:'del'} — mirrors the CLI `--del` semantics of
    mycore.scheduler exactly: load -> delete_job -> save, unknown id = a plain
    refusal (404 here, rc 1 there) and NOTHING is written when nothing matched."""
    from mycore import scheduler as _scheduler   # noqa: PLC0415 — lazy import
    try:
        jobs = _scheduler.load_jobs(_cron_jobs_path())
        if not _scheduler.delete_job(jobs, job_id):
            return 404, {"error": "unknown job id"}
        _scheduler.save_jobs(_cron_jobs_path(), jobs)
    except OSError as e:  # noqa: BLE001 — type name only, never a path/value
        sys.stderr.write(f"cron del failed err={type(e).__name__}\n")
        return 500, {"error": f"persist failed: {type(e).__name__}"}
    return 200, {"ok": True, "id": job_id, "count": len(jobs)}


def cron_create(name: str, schedule: str, prompt: str,
                kind: str = "message") -> tuple[int, dict]:
    """POST /api/cron {action:'create'} — console-side create through the SAME
    write path as every other entry point (one registry, one grammar):
    load_jobs -> scheduler.create_job -> save_jobs on `_cron_jobs_path()`
    (production: default_jobs_path, the file the CLI and the model tool use).
    `parse_spec` decides the schedule, `create_job` decides name/text/kind —
    its SpecError maps to 400 with the scheduler's own operator-facing
    reason, so no second validation grammar exists. The response row comes
    from `cron_row`, i.e. byte-identical in shape to a GET /api/cron row.
    `source='command'` marks the structured console/CLI family (SOURCES)."""
    from mycore import scheduler as _scheduler   # noqa: PLC0415 — lazy import
    try:
        jobs = _scheduler.load_jobs(_cron_jobs_path())
        job = _scheduler.create_job(jobs, schedule, prompt, kind=kind,
                                    source="command", name=name)
        _scheduler.save_jobs(_cron_jobs_path(), jobs)
    except _scheduler.SpecError as e:
        return 400, {"error": "validation failed", "details": [str(e)]}
    except OSError as e:  # noqa: BLE001 — type name only, never a path/value
        sys.stderr.write(f"cron create failed err={type(e).__name__}\n")
        return 500, {"error": f"persist failed: {type(e).__name__}"}
    sys.stderr.write(f"cron create ok kind={job.get('kind')} "
                     f"type={job.get('type')}\n")
    row = cron_row(job)
    payload = {"ok": True, "job": row}
    # car A-1: a job with nowhere to deliver is still created (fail-soft —
    # the registry is the owner's, not ours to refuse), but the answer says
    # it out loud so the console can warn instead of promising a reminder.
    if row.get("destination") == "none":
        payload["warning"] = ("no destination — this job can only write a "
                              "log line until a chat target is configured")
    return 200, payload


def cron_control(action: str, job_id: str,
                 value: str | None = None) -> tuple[int, dict]:
    """POST /api/cron {action:'pause'|'resume'|'run'|'catchup'|'target', id,
    value?} — the console leg of the car C1 controls, through the SAME
    scheduler helpers the /cron command, the model tool and the ops CLI
    call (one grammar, four entries). pause/resume/catchup mutate the job
    and answer the updated `cron_row`; `run` queues `run_requested_at` and
    answers `run_queued:true` — the SERVICE process executes it at its next
    60 s tick through the one shared fire path (this server never delivers
    to a chat itself), so the response stays honest about the timing.
    404 unknown id · 400 a catchup value other than on/off · 500 class-only
    on a persist failure — mirroring cron_delete.

    Car V-1 adds `target`: the operator can finally FIX a job the card warned
    about. `value` is the same grammar `destination_of` accepts, parsed by
    `scheduler.parse_target` (one authority), `""` clears the target and
    `"@fallback"` pins the MYCORE_WD_CHAT slot's current chat id — the slot
    value is read here and never echoed back."""
    from mycore import scheduler as _scheduler   # noqa: PLC0415 — lazy import
    if action == "catchup" and value not in ("on", "off"):
        return 400, {"error": "validation failed",
                     "details": ["value must be one of: on | off"]}
    if action == "target":
        if value is None:
            return 400, {"error": "validation failed",
                         "details": ["value must be a chat id, a "
                                     "route:target, @fallback, or \"\" to "
                                     "clear"]}
        try:
            target = _scheduler.parse_target(value)
        except _scheduler.SpecError as e:
            return 400, {"error": "validation failed", "details": [str(e)]}
        if target == _scheduler.FALLBACK_TARGET:
            # the slot is the environment's answer, not the console's: read it
            # here, copy the VALUE into this job, and never echo it back.
            from mycore import envslots as _envslots   # noqa: PLC0415
            raw = _envslots.wd_chat_target().strip()
            if not raw or not raw.lstrip("-").isdigit():
                return 400, {"error": "validation failed",
                             "details": ["no fallback chat is configured — "
                                         "set the MYCORE_WD_CHAT slot first"]}
            target = int(raw)
    try:
        jobs = _scheduler.load_jobs(_cron_jobs_path())
        if action == "pause":
            ok = _scheduler.set_paused(jobs, job_id, True)
        elif action == "resume":
            ok = _scheduler.set_paused(jobs, job_id, False)
        elif action == "run":
            ok = _scheduler.request_run(jobs, job_id)
        elif action == "catchup":
            ok = _scheduler.set_catchup(jobs, job_id, value or "")
        elif action == "target":
            ok = _scheduler.set_target(jobs, job_id, target)
        elif action == "probe":
            # car Y-1: one explicit "test now". Queued, never sent by THIS
            # process — the service owns every chat delivery, so the test
            # travels the exact road a real fire does (and therefore proves
            # that road, not ours). `busy` is a refusal, never two queued.
            verdict = _scheduler.request_probe(jobs, job_id, now=time.time())
            if verdict == "unknown":
                return 404, {"error": "unknown job id"}
            if verdict == "busy":
                return 409, {"error": "a test is already waiting for the "
                                      "service — one at a time per job"}
            ok = True
        else:                                   # caller filters; belt+braces
            return 400, {"error": "validation failed",
                         "details": ["action must be one of: pause | resume | "
                                     "run | catchup | target | probe"]}
        if not ok:
            return 404, {"error": "unknown job id"}
        job = _scheduler.get_job(jobs, job_id)
        _scheduler.save_jobs(_cron_jobs_path(), jobs)
    except OSError as e:  # noqa: BLE001 — type name only, never a path/value
        sys.stderr.write(f"cron control failed action={action} "
                         f"err={type(e).__name__}\n")
        return 500, {"error": f"persist failed: {type(e).__name__}"}
    sys.stderr.write(f"cron control ok action={action}\n")
    return 200, {"ok": True, "job": cron_row(job),
                 "queued": action in ("run", "probe")}


# ------------------------------------------------- car V-3: model router ---
# The console is the DECIDER half of the routing slots: it picks one of three
# slots for a turn (cheap model / configured model / configured model with
# raised thinking) before the first token is spent, and it settles the
# ledger row of the PREVIOUS turn when the next one starts — because the owner
# coming back on the same question is the only signal that the cheap answer
# was not enough, and that signal only exists one turn later.
#
# Two rules keep this from being a second job for the turn:
#   * nothing here may raise: a routing decision that breaks a turn would cost
#     more than every token it saves (every call below answers a default);
#   * nothing here calls a model. The policy is characters and counters.
_ROUTE_MARK: dict[str, dict] = {}
_ROUTE_MARK_MAX = 32


def route_cues() -> tuple[str, ...]:
    """The deep-question cue words, from BOTH locale packs (car V-3).

    The words live in the packs (`route.cues`), never in `mycore/route.py`:
    the policy must not know one language's vocabulary, and a hand-edited pack
    must not be able to turn every turn into a dictionary scan (both are
    bounded by `route.clean_cues`). Both languages are read at once because
    the machine does not know which one the owner will type."""
    words: list[str] = []
    try:
        packs = i18n.load()
    except Exception:  # noqa: BLE001 — a broken pack tree means length alone
        return ()
    for lang in sorted(packs or {}):
        raw = (packs[lang] or {}).get("route.cues")
        if isinstance(raw, str) and raw.strip():
            words.append(raw)
    return route_mod.clean_cues(words)


def route_begin_turn(key: str, cfg, text, *, image: object = None,
                     history_turns: int = 0,
                     explicit_model: bool = False) -> dict:
    """Decide THIS turn's slot, and settle the previous turn's ledger row.

    Called once per console turn, after the model config is resolved and
    before the first token is spent. It mutates `cfg` in place (the cheap
    model, or a raised reasoning setting) exactly like the router call site
    above it, and returns what it decided so the stream can say so.

    A turn with no cheap model configured changes NOTHING: `route.armed` is
    false, the decision is `standard`, and no ledger row is opened — a
    machine that routes nothing must not report a saving."""
    decision = {"slot": "standard", "why": "no-cheaper-model",
                "applied": False, "shape": "", "armed": False}
    try:
        block, cfg_err = route_mod.live_settings()
        if cfg_err:
            return decision
        is_armed, arm_why = route_mod.armed(block)
        doc = route_mod.load()
        # Settle the previous turn for this chat first: its shape and slot were
        # recorded when it STARTED, and only now can it be called clean or
        # escalated (a turn that died, or the owner asking the same thing
        # again, is a comeback).
        prev = _ROUTE_MARK.pop(key, None)
        if prev and prev.get("slot"):
            escalated = bool(prev.get("stop") != "final" and prev.get("stop"))
            if not escalated and route_mod.same_question(prev.get("text"), text):
                escalated = True
            doc, _row = route_mod.record(
                doc, prev.get("shape"), prev.get("slot"),
                tokens_in=prev.get("in") or 0,
                tokens_out=prev.get("out") or 0, escalated=escalated)
            route_mod.save(doc)
        if not is_armed:
            decision.update({"why": arm_why or "no-cheaper-model"})
            return decision
        got = route_mod.choose(text, block=block, doc=doc, cues=route_cues(),
                               history_turns=history_turns,
                               attachments=1 if image else 0)
        decision.update({"slot": got["slot"], "why": got["why"],
                         "shape": got["shape"], "armed": True,
                         "avoided": got.get("avoided", False)})
        if explicit_model:
            # An explicit pick in the model picker is the owner's own choice:
            # the router never overrules it (it only fills in the slot).
            decision["why"] = "explicit-model"
            return decision
        if got["slot"] == "instant" and got.get("model") == "cheap":
            cheap = block.get("cheap_model") or ""
            if cheap:
                cfg.model = cheap
                decision["applied"] = True
        elif got["slot"] == "deep" and isinstance(getattr(cfg, "extra_body", None), dict) \
                and cfg.extra_body.get("reasoning_effort"):
            # Only a model the owner ALREADY told this build to send a
            # reasoning setting to is raised: inventing the parameter for an
            # endpoint that never accepted it would turn a saving into a 400.
            cfg.extra_body = dict(cfg.extra_body,
                                  reasoning_effort=str(got.get("thinking")
                                                       or "high"))
            decision["applied"] = True
        elif got["slot"] == "deep":
            decision["thinking"] = None
        if is_armed:
            _ROUTE_MARK[key] = {"shape": got["shape"], "slot": got["slot"],
                                "text": (text or "")[:4000], "stop": None,
                                "in": 0, "out": 0}
            while len(_ROUTE_MARK) > _ROUTE_MARK_MAX:
                _ROUTE_MARK.pop(next(iter(_ROUTE_MARK)), None)
    except Exception as e:  # noqa: BLE001 — routing never breaks a turn
        sys.stderr.write(f"route decide failed err={type(e).__name__}\n")
        return decision
    return decision


def route_finish_turn(key: str, res) -> None:
    """Remember how the turn ended, so the NEXT turn can judge it.

    The verdict (clean or a comeback) is deliberately not this turn's to give:
    an answer cannot know whether it was enough. It records the facts only."""
    mark = _ROUTE_MARK.get(key)
    if not isinstance(mark, dict):
        return
    try:
        mark["stop"] = getattr(res, "stop", None) or "unknown"
        mark["in"] = int(getattr(res, "in_tok", 0) or 0)
        mark["out"] = int(getattr(res, "out_tok", 0) or 0)
    except Exception:  # noqa: BLE001 — a missing number is 0, never a crash
        pass


# ------------------------------------------------- car V-4: away mode ----
# The console is the WITNESS half of away mode: it knows whether a client is
# still looking (a beacon per browser window), and it publishes one event per
# finished turn that nobody watched. It never sends a Telegram message — the
# chat service owns every outbound TG leg — so the turn's `done` frame is
# never delayed by a network call.

def away_settings() -> tuple[dict, str]:
    """The live `away` block -> (clean block, parse error text)."""
    try:
        raw = load_settings().get("away")
    except Exception:  # noqa: BLE001 — a broken settings file must not break a turn
        return dict(away_mod.AWAY_DEFAULTS), "unreadable settings"
    return away_mod.settings_block(raw)


def away_pending_snapshot() -> dict:
    """The approvals waiting for the owner RIGHT NOW, keyed by kind.

    Two stores, both local: agent settings plans (car C) and prepared orders
    (W2). Only ids and one-line titles travel — never a patch body, never a
    credential. A store that cannot be read is honestly empty: an unknown
    plan is not an approval to announce."""
    rows: dict[str, dict[str, str]] = {"s": {}, "x": {}}
    try:
        from mycore import agentplan as _agentplan
        for plan in _agentplan.load_plans():
            if plan.get("status") != "pending":
                continue
            pid = str(plan.get("id") or "")
            if not pid:
                continue
            try:
                keys = _agentplan.top_keys(plan.get("patch"))
            except Exception:  # noqa: BLE001 — a title is a nicety
                keys = []
            rows["s"][pid] = ", ".join(keys)[:away_mod.TITLE_CHARS]
    except Exception:  # noqa: BLE001 — store absent = nothing pending
        pass
    try:
        from mycore import exchanges as _exchanges
        for plan in _exchanges.list_plans():
            if plan.get("status") != "pending":
                continue
            pid = str(plan.get("id") or "")
            if not pid:
                continue
            title = " ".join(str(plan.get(k) or "") for k in
                              ("side", "symbol"))
            venue = str(plan.get("venue") or "")
            label = (title + (" @ " + venue if venue else "")).strip()
            rows["x"][pid] = label[:away_mod.TITLE_CHARS]
    except Exception:  # noqa: BLE001 — store absent = nothing pending
        pass
    return rows


def away_new_plans(before: dict, after: dict) -> list[dict]:
    """The approvals that appeared DURING this turn (a diff, not a list):
    an older pending plan is somebody else's news, not this turn's."""
    out: list[dict] = []
    for kind in ("s", "x"):
        old = before.get(kind) if isinstance(before, dict) else None
        new = after.get(kind) if isinstance(after, dict) else None
        if not isinstance(new, dict):
            continue
        known = set(old) if isinstance(old, dict) else set()
        for pid, title in new.items():
            if pid in known:
                continue
            out.append({"kind": kind, "id": pid, "title": title})
    return out[:away_mod.MAX_PLANS]


# ----------------------------------------------------------------- server ----

MIME = {
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",   # car G: console PWA manifest
}


class Handler(BaseHTTPRequestHandler):
    server_version = "AiDogConsole/0.3"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _locale_pack(self, name: str) -> None:
        """GET /static/i18n/<lang>.json — packs come from overlay/locales/
        (single source of truth), NOT from a static-file copy: the request is
        resolved through the loader's discovered language set, so an unknown
        or malformed code is a 404 (fail-closed) and no path ever escapes
        into the filesystem."""
        code = name[:-5] if name.endswith(".json") else ""
        if not code or not i18n.has_lang(code):
            return self._json({"error": "not found"}, 404)
        return self._json(i18n.pack(code))

    def _host_ok(self) -> bool:
        """DNS-rebinding guard (wrap-up audit W1-1): the console trusts
        loopback clients, so a request must carry a LOOPBACK Host header —
        or none at all (HTTP/1.0-style clients; browsers always send one, so
        a rebind page can never omit it). A rebind arrives as
        `Host: attacker.example:19167` and is refused before any route runs.
        Hostname only — the port is ignored (the client's URL already chose
        which loopback port to dial). Fail-closed: a PRESENT but unrecognised
        host is a 403."""
        host = self.headers.get("Host")
        if host is None:
            return True
        name = host.strip()
        if name.startswith("["):                    # [::1]:19167
            name = name[1:].split("]", 1)[0]
        elif name.count(":") == 1:                  # name:port (not bare IPv6)
            name = name.rsplit(":", 1)[0]
        return name.lower() in ("127.0.0.1", "localhost", "::1")

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._json({"error": "forbidden host"}, 403)
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/health":
            # Car HUB-10: the UI language rides along, so a window already open
            # follows a switch in the console within one poll instead of
            # waiting for a reload (a real Mac showed the stale case: the
            # console said zh, the window stayed English until ⌘R).
            payload = {"status": "ok", "version": VERSION, "ts": time.time(),
                       "language": str(load_settings().get("language") or "")}
            # Wrap-up audit W4-02: an OPTIONAL challenge (`?nonce=<hex>`) makes
            # the health answer prove knowledge of WEB_TOKEN — the desktop
            # shell verifies it before loading the console origin (a hostile
            # local listener that stole the port cannot forge the sig without
            # the token, and a replay dies on the fresh nonce). No nonce ->
            # byte-identical legacy response for every existing probe.
            nonce = ""
            if "?" in self.path:
                nonce = (urllib.parse.parse_qs(
                    self.path.split("?", 1)[1]).get("nonce") or [""])[0]
            if re.fullmatch(r"[0-9a-f]{16,64}", nonce or ""):
                _tok = read_env_slot("WEB_TOKEN")
                if _tok:
                    payload["sig"] = hmac.new(
                        _tok.encode("utf-8"), nonce.encode("utf-8"),
                        hashlib.sha256).hexdigest()
            return self._json(payload)
        if path == "/api/away":
            # Car V-4: read face — counts only. No client id, no chat id, no
            # plan id, no text: the console renders state, and the phone is
            # the only place the message itself appears.
            return self._handle_away_state()
        if path == "/api/ladder":
            # Car V-1: read face — the four steps and the kept tasks, numbers
            # only. The ledger is WRITTEN by the agent's own `ladder` tool, so
            # this page can never invent a measurement it did not observe.
            return self._handle_ladder_state()
        if path == "/api/route":
            # Car V-3: read face — the three slots, the shapes this machine
            # has routed and the honest `saved` answer. There is NO write
            # route: the ledger is written by the turn itself, so a page can
            # never claim a saving it did not make.
            return self._handle_route_state()
        if path == "/api/eyes":
            # Car V-7a: read face — what this machine could look with, and
            # whether the owner has allowed it. NOTHING on screen is returned
            # here: a page may ask what the eyes ARE, never what they saw. A
            # read happens only through the `eyes` tool, behind the switch.
            return self._handle_eyes_state()
        if path == "/api/wallet":
            # P4 wallet permissions read model: policy matrix, pending owner
            # approvals and bounded audit. Tokenless read like /api/broker:
            # no balance, no address, no credential.
            return self._handle_wallet_policy_state()
        if path == "/api/aipay":
            # AI wallet read face: live READ-ONLY probes (runtime/tool status,
            # TokensHubs balance) plus persisted never-secret receipt state.
            # Bearer-gated like /api/security because it names wallet balances.
            return self._handle_aipay_state()
        if path == "/api/home":
            # Car HOME-1: read face — what the house says right now, or why it
            # could not be read. There is no write route on purpose: turning a
            # light on is an ACTION, and this product's actions pass an
            # approval gate, not a settings page.
            return self._handle_home_state()
        if path == "/api/home/plans":
            # Car HOME-3: the queue of acts the dog has ASKED for. Read face —
            # entity, action, status and the two states it saw; the console
            # decides through the sibling POST, and `POST /api/home` itself
            # stays 404 (do_POST has no branch for it).
            return self._handle_home_plans()
        if path == "/api/desk":
            # P0 desk toolkit read face: measured document/media/print
            # capabilities and the print-request queue. Tokenless read, no
            # absolute paths and no credentials.
            return self._handle_desk_state()
        if path == "/api/desk/plans":
            return self._handle_desk_plans()
        if path == "/api/routines":
            # Car V-5: read face — the routines this machine has learned from
            # confirmed presses, and the exact line that runs one. There is no
            # POST route: a page that can start a routine is a page that can
            # press five buttons, and the console is a reader.
            return self._handle_routines_state()
        if path == "/api/broker":
            # Car V-2: read face — what is waiting for a signature, and the
            # exact command that signs it. The console can LIST and never
            # DECIDE (there is no POST route here; see _handle_broker_state).
            return self._handle_broker_state()
        if path == "/api/studio/file":
            # Car STUDIO-1: the Studio pane's preview. Bearer-gated because a
            # file's text is the most private thing this console holds; the
            # guards (relative path, owned roots, text suffixes, 64 KB cap) live
            # in mycore/filepeek.py so the suite can test every refusal without
            # a socket. Read-only by construction: there is no POST sibling.
            return self._handle_studio_file()
        if path == "/api/stack":
            # Local stack state for the visible one-click restore affordance:
            # {console, service, watchdog, healthy, ok, pending}. Read-only,
            # loopback, no secrets — same contract as /api/status.
            try:
                from lib import stack_activate  # noqa: PLC0415
                payload = stack_activate.status(
                    REPO, port=PORT, python=sys.executable)
            except Exception as e:  # noqa: BLE001
                return self._json({"error": "stack status unavailable",
                                   "reason": type(e).__name__}, 503)
            return self._json(payload)
        if path == "/api/status":
            payload = collect_status()
            # P1-1: the config view is a tokenless read — project the base_url
            # query here (collect_status itself keeps the real value to probe).
            payload["config"] = project_config_bits(payload.get("config"))
            return self._json(payload)
        if path == "/api/control":
            # Car 7 (D11): the leash read face — pause state + budget status.
            # No auth (same contract as /api/status: names/numbers, no secrets).
            return self._json(collect_control())
        if path == "/api/config":
            return self._json(project_config_bits(read_config_bits()))
        if path == "/api/settings":
            return self._json(project_settings(load_settings()))
        if path == "/api/console":
            return self._json(collect_console())
        if path == "/api/recovery":
            return self._json(collect_recovery())
        if path == "/api/journey":
            return self._json(collect_journey())
        if path == "/api/security":
            # car E (#6): the security self-check — Bearer-gated like the
            # settings write (the report names local exposure facts), fresh
            # probes on every call (the RUN CHECK semantics). Never raises.
            if not self._require_token():
                return
            try:
                report = security.run_checks(console_port=PORT)
            except Exception as e:  # noqa: BLE001 — belt: run_checks itself
                # is fail-soft, but a report must never take the route down
                return self._json({"error": "security check unavailable",
                                   "reason": type(e).__name__}, 503)
            return self._json(report)
        if path == "/api/backup/export":
            return self._handle_backup_export()
        if path == "/api/backup/agent":
            return self._handle_backup_agent_get()
        if path == "/api/setup":
            return self._json(collect_setup())
        if path == "/api/usage":
            # D-1 (car D): sources.metrics echoes usage.metrics_url — the
            # same response-boundary projection every settings surface
            # applies (the fetch above already used the real value).
            return self._json(project_usage_urls(
                collect_usage(load_settings())))
        if path == "/api/usage/self":
            q = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
                if "?" in self.path else {}
            payload = collect_usage_self(
                from_day=(q.get("from") or [""])[0] or None,
                to_day=(q.get("to") or [""])[0] or None)
            if payload.get("ok") is False:   # local range validation, 400
                return self._json(payload, 400)
            return self._json(payload)
        if path == "/api/mycore/endpoints":
            # Separate projection so a cooldown read never transmits the
            # endpoint editor's raw URLs or legacy operator-level slot names.
            q = urllib.parse.parse_qs(self.path.partition("?")[2])
            if q.get("view") == ["cooldown"]:
                return self._json(collect_endpoint_cooldown())
            return self._json(collect_endpoints())
        if path == "/api/events":
            return self._json(collect_events())
        if path == "/api/evolution":
            return self._json(evolution.status_summary())
        if path == "/api/ledger":
            # D2 card status: settings + the local state dir, no secrets and
            # no full install id (prefix only — a local cross-check handle).
            cfg = ledger.effective_settings(load_settings())
            return self._json({
                "enabled": cfg["enabled"],
                "has_endpoint": bool(cfg["endpoint"]),
                "last_report": ledger.last_report_day(MYCORE_STATE_DIR / "ledger"),
                "install_id_prefix": ledger.install_id_prefix_at(
                    MYCORE_STATE_DIR / "ledger"),
            })
        if path == "/api/chat/history":
            # Batch 4 item 4: ?limit= (page size) and ?before= (exclusive
            # absolute id) page the transcript backwards. A non-integer or an
            # out-of-range value is a local validation failure -> 400, never
            # a silently clamped answer the client would page against.
            query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
                if "?" in self.path else {}
            raw_limit = (query.get("limit") or [""])[0].strip()
            # ascii+isdigit first ("²" is a digit but not int()-able), then
            # int() itself: 4300+ digit strings refuse inside int() too.
            # Either way a validation 400 — never an unhandled ValueError
            # that drops the connection (audit 2026-12-04, P2).
            if raw_limit and not (raw_limit.isascii()
                                  and raw_limit.isdigit()):
                return self._json({"error": "validation failed",
                                   "details": ["limit must be a positive "
                                               "integer"]}, 400)
            try:
                limit = int(raw_limit) if raw_limit else CHAT_HISTORY_LIMIT
            except ValueError:
                return self._json({"error": "validation failed",
                                   "details": ["limit must be a positive "
                                               "integer"]}, 400)
            if not 1 <= limit <= CHAT_HISTORY_LIMIT_MAX:
                return self._json({"error": "validation failed",
                                   "details": [f"limit must be 1.."
                                               f"{CHAT_HISTORY_LIMIT_MAX}"]},
                                  400)
            raw_before = (query.get("before") or [""])[0].strip()
            if raw_before and not (raw_before.isascii()
                                   and raw_before.isdigit()):
                return self._json({"error": "validation failed",
                                   "details": ["before must be a non-negative "
                                               "integer"]}, 400)
            try:
                before = int(raw_before) if raw_before else None
            except ValueError:
                return self._json({"error": "validation failed",
                                   "details": ["before must be a non-negative "
                                               "integer"]}, 400)
            return self._json(chat_history(limit=limit, before=before))
        if path == "/api/version":
            query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
                if "?" in self.path else {}
            fresh = query.get("fresh", [""])[0] == "1"
            # audit P2: an ANONYMOUS fresh is throttled in-process; a valid
            # Bearer (the console's own refresh) is exempt — no UI flow
            # changes, a flood stops being an upstream flood.
            return self._json(collect_version(
                fresh=fresh, privileged=self._has_valid_token()))
        if path == "/api/skills":
            return self._json(collect_skills())
        if path == "/api/skills/remote":
            # P1-5: only a valid Bearer may make the availability projection
            # rebuild the live registry (MCP attach). An anonymous read is
            # served from the snapshot.
            return self._json(collect_skills_remote(
                refresh=self._has_valid_token()))
        if path == "/api/discussions":
            q = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
                if "?" in self.path else {}
            payload = collect_discussions(
                fresh=q.get("fresh", [""])[0] == "1",
                category=(q.get("category") or [""])[0],
                privileged=self._has_valid_token())
            if payload.get("ok") is False:      # local validation, not upstream
                return self._json(payload, 400)
            return self._json(payload)
        if path == "/api/discussions/categories":
            q = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
                if "?" in self.path else {}
            return self._json(collect_categories(
                fresh=q.get("fresh", [""])[0] == "1"))
        if path == "/api/discussions/replies":
            q = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
                if "?" in self.path else {}
            raw = (q.get("number") or [None])[0]
            # P2-⑨: the fresh window applies to an anonymous caller; a valid
            # Bearer (the console's refresh button) is exempt — same rule as
            # the discussions list face.
            payload = collect_replies(
                raw, fresh=q.get("fresh", [""])[0] == "1",
                privileged=self._has_valid_token())
            if payload.get("ok") is False:      # local validation, not upstream
                return self._json(payload, 400)
            return self._json(payload)
        if path == "/api/voice":
            return self._json(collect_voice())
        if path == "/api/computer/screenshots":
            return self._handle_computer_screenshots()
        if path.startswith("/api/computer/screenshots/"):
            return self._handle_computer_screenshots(
                urllib.parse.unquote(path[len("/api/computer/screenshots/"):]))
        if path == "/api/computer/capability":
            probe = computer_use.platform_probe()
            try:
                cfg = computer_use.read_settings()
                probe = dict(probe)
                probe["enabled"] = bool(cfg.get("enabled"))
                probe["input_enabled"] = bool(cfg.get("input_enabled"))
                probe["approval"] = str(cfg.get("approval") or "high")
                probe["narrate_alerts"] = bool(cfg.get("narrate_alerts"))
                try:
                    from mycore import desktop_input as _di
                    probe["input"] = _di.capability()
                    probe["narrate"] = _di.narrate_capability()
                except Exception:  # noqa: BLE001
                    probe["input"] = {"available": False, "why": "unavailable"}
                    probe["narrate"] = {"available": False, "why": "unavailable"}
                try:
                    from mycore import screensense as _ss
                    probe["ocr"] = _ss.ocr_preflight()
                except Exception:  # noqa: BLE001
                    probe["ocr"] = {"available": False, "langs": [],
                                    "why": "unavailable"}
            except Exception:  # noqa: BLE001 — capability face never 500s
                pass
            return self._json(probe)
        if path == "/api/voice/session":
            if not self._require_token():
                return
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            sid = (qs.get("id") or [""])[0]
            since = int((qs.get("since") or ["0"])[0] or 0)
            sess = voice_session.get(sid)
            if sess is None:
                return self._json({"error": "unknown voice session"}, 404)
            payload = sess.events_since(since)
            self._reject_timed_out_voice_plans(payload.get("events") or [])
            return self._json(payload)
        if path == "/api/machines":
            return self._json({"hosts": machines_mod.status_all(),
                               **machines_mod.settings()})
        if path == "/api/selfrepair":
            return self._json({"plans": selfrepair_mod.summarize()})
        if path == "/api/cache":
            return self._json(cachelife.status())
        if path == "/api/rate-limit":
            if not self._require_token():
                return
            rows = []
            for row in ratelimit_mod.load_pending():
                key = str(row.get("key") or "")
                if row.get("cancelled"):
                    continue
                rows.append({"key": key[:160],
                             "due_in": max(0.0, float(row.get("due") or 0) - time.time()),
                             "wait_sec": row.get("wait_sec"),
                             "partial_chars": row.get("partial_chars", 0),
                             "console": key.startswith("console:")})
            return self._json({"pending": rows})
        if path == "/api/suggest":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            prefix = (qs.get("prefix") or [""])[0][:200]
            try:
                hist = [m for m in Session(chat_session_path()).load()
                        if m.get("role") in ("user", "assistant")]
                hist = visible_session_messages(hist,
                                                directory=chat_sessions_dir())
            except Exception:  # noqa: BLE001
                hist = []
            return self._json(suggest_mod.suggest(hist, prefix))
        if path == "/api/job-suggestions":
            return self._json({"suggestions": jobsuggest.list_cards()})
        if path == "/api/automation-reviews":
            return self._json({"reviews": routinereview.list_reviews()})
        if path == "/api/channels":
            return self._json(collect_channels())
        if path == "/v1/models":
            return self._handle_openai_models()
        if path == "/api/capabilities":
            # P1-5: same rule as /api/skills/remote — a directory read serves
            # the snapshot; only a valid Bearer refreshes the live registry.
            return self._json(collect_capabilities(
                refresh=self._has_valid_token()))
        if path == "/api/secrets":
            return self._handle_secrets_get()
        if path == "/api/cron":
            return self._json(collect_cron())
        if path == "/api/checkpoints":
            return self._handle_checkpoints_get()
        if path == "/api/profiles":
            return self._json(collect_profiles())
        if path == "/api/sessions":
            return self._handle_sessions_get()
        if path == "/api/sessions/forget/preview":
            params = {}
            if "?" in self.path:
                params = urllib.parse.parse_qs(self.path.split("?", 1)[1])
            payload, code = collect_session_forget_preview(
                (params.get("source") or [""])[0])
            return self._json(payload, code)
        if path == "/api/artifacts":
            return self._handle_artifacts_get()
        if path == "/api/mission":
            mid = ""
            if "?" in self.path:
                mid = (urllib.parse.parse_qs(
                    self.path.split("?", 1)[1]).get("id") or [""])[0].strip()
            if mid:
                payload, code = collect_mission_detail(mid)
                return self._json(payload, code)
            return self._json(collect_mission())
        if path == "/api/fleet":
            return self._json(collect_fleet())
        if path == "/api/fleet/plans":
            payload, code = collect_fleet_plans()
            return self._json(payload, code)
        if path.startswith("/api/fleet/plans/"):
            if not self._require_token():
                return
            from mycore import fleetplan
            pid = urllib.parse.unquote(path[len("/api/fleet/plans/"):])
            try:
                preview = fleetplan.owner_preview(pid)
            except (OSError, ValueError, RuntimeError, OverflowError):
                return self._json({"error": fleetplan.UNAVAILABLE}, 503)
            if preview is None:
                return self._json({"error": "no current approval preview"}, 404)
            return self._json(preview)
        if path == "/api/memory":
            q = ""
            if "?" in self.path:
                q = (urllib.parse.parse_qs(
                    self.path.split("?", 1)[1]).get("q") or [""])[0]
            return self._json(collect_memory(q))
        if path == "/api/memory/forget/preview":
            params = {}
            if "?" in self.path:
                params = urllib.parse.parse_qs(self.path.split("?", 1)[1])
            payload, code = collect_memory_forget_preview(
                (params.get("slot") or [""])[0],
                (params.get("title") or [""])[0])
            return self._json(payload, code)
        if path == "/api/sniff":
            return self._json(collect_sniff())
        if path == "/api/proactive":
            return self._json(collect_proactive())
        if path == "/api/menu":
            return self._json(collect_menu())
        if path == "/api/federation":
            return self._json(collect_federation())
        if path == "/api/migrate":
            params = (
                urllib.parse.parse_qs(self.path.split("?", 1)[1])
                if "?" in self.path else {})
            return self._json(collect_migrate(
                (params.get("source") or ["auto"])[0]))
        if path == "/api/companion":
            return self._json(collect_companion())
        if path == "/api/profiling":
            return self._json(collect_profiling())
        if path == "/api/profiling/forget/preview":
            params = {}
            if "?" in self.path:
                params = urllib.parse.parse_qs(self.path.split("?", 1)[1])
            payload, code = collect_profiling_forget_preview(
                (params.get("source") or [""])[0])
            return self._json(payload, code)
        if path == "/api/pipeline":
            return self._json(collect_pipeline())
        if path == "/api/bridge/status":
            return self._json(collect_bridge_status())
        if path == "/api/bridge/template":
            return self._handle_bridge_template()
        if path == "/api/exchange/quote":
            return self._handle_exchange_quote()
        if path == "/api/exchange/scope":
            return self._handle_exchange_scope()
        if path == "/api/quotes":
            return self._handle_quotes()
        if path == "/api/exchange/plans":
            return self._handle_exchange_plans()
        if path == "/api/agent/settings-plans":
            return self._handle_agent_settings_plans()
        if path.startswith("/api/media/"):
            return self._serve_media(path[len("/api/media/"):])
        if path == "/app" or path == "/app/":
            target = DESKTOP_APP / "index.html"
            if target.is_file():
                return self._send(200, target.read_bytes(),
                                  "text/html; charset=utf-8")
            return self._json({"error": "not found"}, 404)
        if path.startswith("/app/"):
            rel = urllib.parse.unquote(path[len("/app/"):])
            target = (DESKTOP_APP / rel).resolve()
            if target.is_relative_to(DESKTOP_APP.resolve()) and target.is_file():
                return self._send(200, target.read_bytes(),
                                  MIME.get(target.suffix,
                                           "text/plain; charset=utf-8"))
            return self._json({"error": "not found"}, 404)
        if path.startswith("/static/i18n/"):
            return self._locale_pack(path[len("/static/i18n/"):])
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = (STATIC / rel).resolve()
            # Component-wise containment (wrap-up audit W1-2): the old string
            # prefix test also matched a SIBLING whose name starts with
            # "static" (web/staticX/...). is_relative_to compares components.
            if target.is_relative_to(STATIC.resolve()) and target.is_file():
                return self._send(200, target.read_bytes(), MIME.get(target.suffix, "text/plain; charset=utf-8"))
            return self._json({"error": "not found"}, 404)
        return self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/api/aipay/webhook":
            # AIPAY's signed callback may arrive through an owner-run public
            # tunnel with a public Host header. The HMAC over the raw body is
            # the authentication; no console token rides to a third party.
            return self._handle_aipay_webhook()
        if not self._host_ok():
            return self._json({"error": "forbidden host"}, 403)
        if path == "/api/setup/token":
            return self._handle_setup_token()
        if path == "/api/settings":
            return self._handle_settings_write()
        if path == "/api/memory/forget":
            return self._handle_memory_forget()
        if path == "/api/console/port":
            return self._handle_console_port_write()
        if path == "/api/control":
            return self._handle_control()
        if path == "/api/secrets":
            return self._handle_secrets_write()
        if path == "/api/backup/restore":
            return self._handle_backup_restore()
        if path == "/api/backup/agent":
            return self._handle_backup_agent_post()
        if path == "/api/extensions/intent":
            return self._handle_intent()
        if path == "/api/slots/verify":
            return self._handle_slot_verify()
        if path == "/api/discussions/create":
            return self._handle_discussion_write("create")
        if path == "/api/discussions/comment":
            return self._handle_discussion_write("comment")
        if path == "/api/voice/probe":
            return self._handle_voice_probe()
        if path == "/api/say":
            return self._handle_say()
        if path == "/api/selfrepair":
            if not self._require_token():
                return
            doc = self._read_json_body(64 * 1024)
            if doc is None:
                return
            pid = str(doc.get("id") or "")
            action = str(doc.get("action") or "")
            if action in ("cancel", "reject"):
                plan, err = selfrepair_mod.cancel_plan(pid, action)
                if err:
                    return self._json({"error": err}, 400)
                return self._json({"ok": True, "plan": plan})
            if action == "approve":
                from mycore import scheduler as _sched
                jobs_path = profile_paths.state_dir(REPO) / _sched.STATE_FILE_NAME
                plan, err = selfrepair_mod.approve(pid, jobs_path)
                if plan is None:
                    return self._json({"error": err}, 400)
                return self._json({"ok": True, "plan": plan, "note": err})
            return self._json({"error": "action must be approve | cancel | reject"}, 400)
        if path == "/api/machines":
            if not self._require_token():
                return
            doc = self._read_json_body(64 * 1024)
            if doc is None:
                return
            action = doc.get("action")
            if action == "add":
                try:
                    host = machines_mod.add_host(doc.get("host") or {
                        k: doc.get(k) for k in
                        ("name", "user", "host", "port", "credential_slot",
                         "host_key", "policy", "note") if k in doc})
                except machines_mod.MachineError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"ok": True, "host": host})
            if action == "remove":
                return self._json({"ok": machines_mod.remove_host(
                    str(doc.get("name") or ""))})
            if action == "probe":
                return self._json(machines_mod.probe(str(doc.get("name") or "")))
            if action == "rotate":
                try:
                    host = machines_mod.rotate_host_key(
                        str(doc.get("name") or ""),
                        expected=str(doc.get("host_key") or ""))
                except machines_mod.MachineError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"ok": True, "host": host})
            return self._json({"error": "action must be add | remove | probe | rotate"}, 400)
        if path == "/api/stt":
            return self._handle_stt()
        if path == "/api/stt/install":
            return self._handle_stt_install()
        if path == "/api/update/activate":
            return self._handle_update_activate()
        if path == "/api/services/activate":
            return self._handle_services_activate()
        if path == "/api/image":
            return self._handle_image()
        if path == "/api/learn":
            return self._handle_learn()
        if path == "/api/skills/preview":
            return self._handle_skill_preview()
        if path == "/api/skills/install":
            return self._handle_skill_install()
        if path == "/api/skills/uninstall":
            return self._handle_skill_uninstall()
        if path == "/api/skills/toggle":
            return self._handle_skill_toggle()
        if path == "/api/outbound_proxy/test":
            return self._handle_outbound_proxy_test()
        if path == "/api/evolution":
            return self._handle_evolution()
        if path == "/api/away":
            # Car V-4: one browser window saying whether anyone is looking.
            # Bearer-gated like every other write: an unauthenticated page
            # could otherwise silence the phone for the real owner.
            return self._handle_away_beacon()
        if path == "/api/automation-reviews":
            if not self._require_token():
                return
            doc = self._read_json_body(64 * 1024)
            if doc is None:
                return
            rid = str(doc.get("id") or "")
            action = str(doc.get("action") or "")
            if action == "approve":
                from mycore import scheduler as _sched
                jobs_path = profile_paths.state_dir(REPO) / _sched.STATE_FILE_NAME
                card, err = routinereview.approve(rid, jobs_path)
                if card is None:
                    return self._json({"error": err or "failed"}, 400)
                if err:
                    return self._json({"error": err, "review": card}, 400)
                return self._json({"ok": True, "review": card})
            if action == "reject":
                card, err = routinereview.reject(rid)
                if card is None:
                    return self._json({"error": err or "failed"}, 400)
                return self._json({"ok": True, "review": card})
            return self._json({"error": "action must be approve | reject"}, 400)
        if path == "/api/job-suggestions":
            if not self._require_token():
                return
            doc = self._read_json_body(64 * 1024)
            if doc is None:
                return
            cid = str(doc.get("id") or "")
            action = str(doc.get("action") or "")
            if action == "approve":
                from mycore import scheduler as _sched
                jobs_path = profile_paths.state_dir(REPO) / _sched.STATE_FILE_NAME
                card, err = jobsuggest.approve(cid, jobs_path)
                if card is None:
                    return self._json({"error": err or "failed"}, 400)
                if err:
                    return self._json({"error": "invalid schedule",
                                       "details": [err], "card": card}, 400)
                return self._json({"ok": True, "card": card})
            if action == "dismiss":
                card, err = jobsuggest.dismiss(cid)
                if err or card is None:
                    return self._json({"error": err or "failed"}, 400)
                return self._json({"ok": True, "card": card})
            return self._json({"error": "action must be approve | dismiss"}, 400)
        if path == "/api/rate-limit":
            if not self._require_token():
                return
            doc = self._read_json_body(64 * 1024)
            if doc is None:
                return
            action = str(doc.get("action") or "cancel")
            if action == "cancel-all":
                n = 0
                for row in ratelimit_mod.load_pending():
                    if not row.get("cancelled") and str(row.get("key") or "").startswith("console:"):
                        ratelimit_mod.cancel(str(row.get("key")))
                        n += 1
                return self._json({"ok": True, "cancelled": n})
            key = str(doc.get("key") or "")
            if not key or not key.startswith("console:"):
                return self._json({"error": "key must name a console pending row"}, 400)
            return self._json({"ok": True, "cancelled": 1 if ratelimit_mod.cancel(key) else 0})
        if path == "/api/computer/ocr":
            return self._handle_computer_ocr()
        if path == "/api/computer/see":
            return self._handle_computer_see()
        if path == "/api/computer/narrate":
            return self._handle_computer_narrate()
        if path == "/api/computer/plan":
            if not self._require_token():
                return
            doc = self._read_json_body(64 * 1024)
            if doc is None:
                return
            return self._json(computer_use.plan_batch(doc.get("steps") or []))
        if path == "/api/computer/run":
            if not self._require_token():
                return
            doc = self._read_json_body(64 * 1024)
            if doc is None:
                return
            out = computer_use.execute_batch(
                doc.get("steps") or [],
                approval=str(doc.get("approval") or ""))
            return self._json(out, 200 if out.get("ok") else 409
                              if out.get("error") in ("approval_required",
                                                      "approval_invalid",
                                                      "computer_use_disabled",
                                                      "platform_unavailable")
                              else 400)
        if path == "/api/voice/session":
            return self._handle_voice_session()
        if path == "/api/chat/side":
            return self._handle_chat_side()
        if path == "/api/chat":
            return self._handle_chat()
        if path == "/api/channels/webhook":
            return self._handle_channel_webhook()
        if path == "/api/channels/send":
            return self._handle_channel_send()
        if path == "/api/channels/verify":
            return self._handle_channel_verify()
        if path == "/v1/chat/completions":
            return self._handle_openai_chat()
        if path == "/api/cron":
            return self._handle_cron_post()
        if path == "/api/checkpoints":
            return self._handle_checkpoints_post()
        if path == "/api/profiles":
            return self._handle_profiles_post()
        if path == "/api/mycore/upstreams/test":
            return self._handle_upstreams_test()
        if path == "/api/models/discover":
            return self._handle_models_discover()
        if path == "/api/mission":
            return self._handle_mission_post()
        if path == "/api/sniff":
            return self._handle_sniff_post()
        if path == "/api/proactive":
            return self._handle_proactive_post()
        if path == "/api/menu":
            return self._handle_menu_post()
        if path == "/api/federation":
            return self._handle_federation_post()
        if path == "/api/migrate":
            return self._handle_migrate_post()
        if path == "/api/profiling":
            return self._handle_profiling_post()
        if path == "/api/profiling/forget":
            return self._handle_profiling_forget()
        if path == "/api/sessions/forget":
            return self._handle_session_forget()
        if path == "/api/pipeline":
            return self._handle_pipeline_post()
        if path == "/api/service/restart":
            return self._handle_service_restart()
        if path == "/api/recovery/watchdog/retry":
            return self._handle_recovery_retry()
        if path == "/api/recovery/cleanup":
            return self._handle_recovery_cleanup()
        if path == "/api/recovery/leftovers":
            return self._handle_recovery_leftovers()
        if path == "/api/recovery/proxy":
            return self._handle_recovery_proxy()
        if path == "/api/update/apply":
            return self._handle_update_apply()
        if path == "/api/update/stage":
            return self._handle_update_stage()
        if path == "/api/doctor/run":
            return self._handle_doctor_run()
        if path == "/api/wallet/policy":
            return self._handle_wallet_policy_write()
        if path.startswith("/api/wallet/approvals/"):
            return self._handle_wallet_approval_decide(
                path[len("/api/wallet/approvals/"):])
        if path == "/api/aipay/refresh":
            return self._handle_aipay_state()
        if path == "/api/aipay/topup":
            return self._handle_aipay_topup()
        if path == "/api/aipay/receiving/apply":
            return self._handle_aipay_receiving_apply()
        if path == "/api/aipay/attempt/cancel":
            return self._handle_aipay_cancel()
        if path == "/api/aipay/safety/resume":
            return self._handle_aipay_resume()
        if path == "/api/aipay/subwallet/import":
            return self._handle_aipay_subwallet_import()
        if path == "/api/aipay/cloud/webhook":
            return self._handle_aipay_cloud_webhook()
        if path.startswith("/api/exchange/plans/"):
            return self._handle_exchange_plan_decide(
                path[len("/api/exchange/plans/"):])
        if path.startswith("/api/home/plans/"):
            # Car HOME-3: the owner's button. Bearer inside the handler; the
            # model holds no token, so this route is the only approval path in
            # the product. POST /api/home itself has NO branch here on purpose
            # (a bare write route would skip the plan), and the console smoke
            # suite pins that it answers 404.
            return self._handle_home_plan_decide(
                path[len("/api/home/plans/"):])
        if path.startswith("/api/desk/plans/"):
            return self._handle_desk_plan_decide(
                path[len("/api/desk/plans/"):])
        if path == "/api/desk/generate":
            return self._handle_desk_generate()
        if path == "/api/desk/upload":
            return self._handle_desk_upload()
        if path.startswith("/api/agent/settings-plans/"):
            return self._handle_agent_settings_plan_decide(
                path[len("/api/agent/settings-plans/"):])
        if path.startswith("/api/fleet/plans/"):
            return self._handle_fleet_plan_decision(
                path[len("/api/fleet/plans/"):])
        return self._json({"error": "not found"}, 404)

    # ------------------------------------------ credential-slot endpoints ---
    def _secrets_authed(self) -> bool:
        """Optional Bearer WEB_TOKEN check for GET /api/secrets: lengths are
        revealed only to the valid token. Absent/invalid token omits them and
        answers 200 — presence stays readable like the rest of the catalog
        (no 401). The token value itself never appears in any output."""
        token = read_env_slot("WEB_TOKEN")
        if not token:
            return False
        auth = self.headers.get("Authorization", "")
        provided = auth[7:] if auth.startswith("Bearer ") else ""
        return bool(provided) and hmac.compare_digest(provided.encode(),
                                                       token.encode())

    @staticmethod
    def _secret_row(name: str, group: str, authed: bool,
                    writable: bool = True) -> dict:
        """One catalog row: name/group/presence (+ length only for a valid
        token). The value is read for presence and immediately dropped — it
        never leaves this frame."""
        val = read_env_slot(name)
        present = val is not None
        return {"name": name, "group": group, "set": present,
                "length": (len(val) if present else 0) if authed else None,
                "writable": writable}

    def _handle_secrets_get(self) -> None:
        """GET /api/secrets — the console credential-slot catalog (loopback,
        optional auth). Slot VALUES are never present in this payload.
        `store` is the E2 at-rest state (absent|plain|locked|unlocked) so a
        locked store reads as LOCKED instead of silently looking empty —
        the locked/unset distinction lives here, in doctor and in the
        security self-check (rule 3)."""
        authed = self._secrets_authed()
        rows = [self._secret_row(name, group, authed)
                for group, names in SECRET_GROUPS.items()
                for name in names]
        # WEB_TOKEN: presence only — the gate never rewrites itself.
        token = read_env_slot("WEB_TOKEN")
        rows.append({"name": "WEB_TOKEN", "group": "core",
                     "set": token is not None, "length": None,
                     "writable": False})
        st = secrets_store.state(SECRETS)
        return self._json({"slots": rows, "writable": bool(token),
                           "store": {
                               "state": st,
                               "encrypted": st in ("locked", "unlocked"),
                               "locked": st == "locked",
                               # Car SEC-1: what actually protects the file
                               # on this machine (kind + a copyable command),
                               # measured, not assumed: on Windows a 0600
                               # chmod is a no-op, so a plain store there is
                               # guarded by the user account alone.
                               "protection": secrets_store.protection(SECRETS)}})

    def _handle_setup_token(self) -> None:
        """POST /api/setup/token — mint the console token on a fresh folder.

        Car T-1 (2026-12-10): the portable build has no installer and ships no
        secrets.env, so nothing ever minted WEB_TOKEN — every write route
        answered 503 and the first-run hand-off dead-ended on "token
        required". The green build's promise ("no installer") only holds if
        the console can create its own key.

        Deliberately narrow:
          * ONLY while the slot is empty — this is first-run bootstrap, not a
            reset. Once a token exists the owner rotates it in the file/CLI
            (a loopback "reset" would let any local process lock the owner
            out);
          * a JSON content type is required, which makes a browser send a
            CORS preflight — a page on another origin cannot blind-fire this;
          * the loopback Host gate from do_POST applies first.
        The value travels ONCE, in this response, because the browser has to
        store it; it never reaches stderr, the activation read, or
        /api/secrets (the slot stays presence-only there).
        """
        ctype = (self.headers.get("Content-Type") or "").split(";")[0]
        if ctype.strip().lower() != "application/json":
            return self._json({"error": "content-type must be "
                                        "application/json"}, 400)
        with _token_mint_lock:
            if read_env_slot("WEB_TOKEN"):
                return self._json({"error": "already configured — the console "
                                            "token exists; paste it in the "
                                            "Access card"}, 409)
            if secrets_store.state(SECRETS) == "locked":
                return self._json({"error": "store locked — secrets.env is "
                                            "encrypted and the passphrase is "
                                            "unavailable"}, 503)
            tok = secrets.token_urlsafe(32)      # 43 chars: ^\S{16,}$
            try:
                if not SECRETS.exists():
                    SECRETS.parent.mkdir(parents=True, exist_ok=True)
                    _atomic_write(SECRETS,
                                  FIRST_SECRETS_HEADER.encode("utf-8"),
                                  chmod=0o600)
                write_env_slot("WEB_TOKEN", tok)
            except (OSError, SecretsStoreError) as e:
                # type name only: the path is already public (the card paints
                # the folder) and the value must never reach an error line.
                return self._json({"error": "could not write secrets.env "
                                            f"({type(e).__name__})"}, 500)
        sys.stderr.write(f"console token created (len={len(tok)})\n")
        self._json({"ok": True, "token": tok, "file": SECRETS.name,
                    "length": len(tok)}, 201)

    def _handle_secrets_write(self) -> None:
        """POST /api/secrets — set/clear one allowlisted slot.

        Gate order: Bearer WEB_TOKEN -> body cap (MAX_BODY via
        _read_json_body) -> name allowlist -> value rules. Nothing is
        written before every check passes. The VALUE never appears in the
        response, the stderr line, or an exception — only name, set, length."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        name = doc.get("name")
        value = doc.get("value")
        if not isinstance(name, str) or not name:
            return self._json({"error": "validation failed",
                               "details": ["name must be a non-empty string"]}, 400)
        group = SECRET_SLOTS.get(name)
        if group is None and MODEL_KEY_SLOT_RE.match(name):
            # v0.5.55: the 8 model-key pool slots (MODEL_UP_K1..K8) are
            # writable here but deliberately NOT listed by GET /api/secrets
            # (the fixed catalog stays 35 rows) — the Model endpoints panel
            # shows their presence instead. Same value rules as every slot.
            group = "model"
        if group is None:
            detail = ("slot is not writable: WEB_TOKEN"
                      if name in SECRET_PRESENCE_ONLY
                      else f"unknown slot: {name[:64]}")
            return self._json({"error": "validation failed",
                               "details": [detail]}, 400)
        if not isinstance(value, str):
            return self._json({"error": "validation failed",
                               "details": ["value must be a string"]}, 400)
        if len(value) > SECRET_VALUE_MAX:
            return self._json({"error": "validation failed",
                               "details": [f"value too long (max {SECRET_VALUE_MAX} chars)"]}, 400)
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            return self._json({"error": "validation failed",
                               "details": ["value must be a single line (no control characters)"]}, 400)
        if value != value.strip():
            # a value the own-line reader could not round-trip is refused
            # rather than silently stored shorter than what was sent.
            return self._json({"error": "validation failed",
                               "details": ["value must not start or end with whitespace"]}, 400)
        fmt_pat = SLOT_WRITE_PATTERNS.get(name)
        if fmt_pat is None and MODEL_KEY_SLOT_RE.match(name):
            # same shape rule as MODEL_API_KEY (the wizard's mirror): any
            # provider's key — one line, no spaces; empty = keyless endpoint
            # (owner ruling 2026-11-01: the old 8+ floor is gone).
            fmt_pat = SLOT_PATTERNS["MODEL_API_KEY"]
        if value and fmt_pat and not re.match(fmt_pat, value):
            # per-slot shape rule (activation car §1.9): the refusal names
            # the RULE in plain words — never the value, never the raw
            # regex a user cannot act on.
            return self._json({"error": "validation failed",
                               "details": [f"invalid format for {name}: "
                                           + _slot_format_reason(name)]}, 400)
        try:
            changed = write_env_slot(name, value)
        except SecretsStoreError as e:
            # E2: encrypted store, no usable passphrase — 409 with the
            # reason word ("store locked"); never a plaintext fallback.
            return self._json({"error": str(e)}, 409)
        except OSError as e:  # noqa: BLE001 — type name only, never the value
            return self._json({"error": f"persist failed: {type(e).__name__}"}, 500)
        sys.stderr.write(f"secrets slot updated name={name} "
                         f"set={bool(value)} len={len(value)}\n")
        return self._json({"ok": True, "changed": changed,
                           "slot": {"name": name, "group": group,
                                    "set": bool(value),
                                    "length": len(value)}})

    # ---------------------------------- backup / restore (CKX-P1) ----------
    def _handle_backup_export(self) -> None:
        """GET /api/backup/export — THE ONLY route in this server that returns
        a credential slot VALUE (car 3, D4).

        Gate order: Bearer WEB_TOKEN first (401 / 503 — never a partial read),
        then the `include` allowlist (400). WEB_TOKEN itself is presence-only
        and cannot ride: it is not in BACKUP_SECRET_SLOTS. This response is
        never written to stderr, to the event stream or to any log line; the
        access log carries the request PATH (section names) and nothing else.
        Loopback only, like every other route here."""
        if not self._require_token():
            return
        raw = None
        if "?" in self.path:
            raw = (urllib.parse.parse_qs(
                self.path.split("?", 1)[1]).get("include") or [None])[0]
        if raw is None or not raw.strip():
            include = BACKUP_INCLUDES
        else:
            parts = [p.strip() for p in raw.split(",") if p.strip()]
            unknown = [p for p in parts if p not in BACKUP_INCLUDES]
            if not parts or unknown:
                bad = unknown[0][:64] if unknown else raw[:64]
                return self._json(
                    {"error": "validation failed",
                     "details": ["include must be a comma list of "
                                 f"{','.join(BACKUP_INCLUDES)} (bad: {bad})"]},
                    400)
            include = tuple(dict.fromkeys(parts))
        try:
            payload = backup_payload(include)
        except BackupReadError as e:
            return self._json({"error": "backup read failed",
                               "reason": e.reason}, e.status)
        return self._json({"ok": True, "schema": BACKUP_SCHEMA,
                           "schemaVersion": BACKUP_SCHEMA_VERSION,
                           "created": int(time.time()),
                           "payload": payload})

    def _handle_backup_restore(self) -> None:
        """POST /api/backup/restore — apply a decrypted backup envelope.

        Envelope validation is all-or-nothing (400: schema / version / shape —
        nothing is written before every check passes). Section CONTENT problems
        are honest PARTIAL results: 200 when everything requested landed, 503
        with per-slot / per-file reasons when any section refused. The log
        lines below carry names and counts only — never a value."""
        if not self._require_token():
            return
        doc = self._read_json_body(limit=BACKUP_MAX_BODY)
        if doc is None:
            return
        details: list[str] = []
        if doc.get("schema") != BACKUP_SCHEMA:
            details.append(f"schema must be {BACKUP_SCHEMA}")
        if doc.get("schemaVersion") != BACKUP_SCHEMA_VERSION:
            details.append(f"schemaVersion must be {BACKUP_SCHEMA_VERSION}")
        payload = doc.get("payload")
        if not isinstance(payload, dict):
            details.append("payload must be an object")
        apply = doc.get("apply")
        if not isinstance(apply, dict):
            details.append("apply must be an object")
            apply = {}
        for key in apply:
            if key not in BACKUP_INCLUDES:
                details.append(f"unknown apply section: {str(key)[:32]}")
            elif not isinstance(apply[key], bool):
                details.append(f"apply.{key} must be a boolean")
        if isinstance(payload, dict):
            for key in BACKUP_INCLUDES:
                if apply.get(key) is True and not isinstance(payload.get(key),
                                                              dict):
                    details.append(f"payload.{key} must be an object")
        if details:
            return self._json({"error": "validation failed",
                               "details": details}, 400)
        if not any(apply.get(key) is True for key in BACKUP_INCLUDES):
            return self._json(
                {"error": "validation failed",
                 "details": ["apply must select at least one section"]}, 400)
        out: dict = {}
        if apply.get("secrets") is True:
            out["secrets"] = backup_apply_secrets(payload.get("secrets") or {})
        if apply.get("settings") is True:
            out["settings"] = backup_apply_settings(payload.get("settings") or {})
        if apply.get("memory") is True:
            out["memory"] = backup_apply_memory(payload.get("memory") or {},
                                                 payload.get("tombstones"))
        if apply.get("skills") is True:
            out["skills"] = backup_apply_skills(payload.get("skills") or {})
        ok = True
        if "secrets" in out:
            ok = ok and not out["secrets"]["failed"]
        if "settings" in out:
            ok = ok and out["settings"].get("applied") is True
        if "memory" in out:
            ok = ok and not out["memory"]["failed"]
        if "skills" in out:
            ok = ok and not out["skills"]["failed"]
        return self._json({"ok": ok, **out}, 200 if ok else 503)

    # ---------------------- agent backup control (CKX-P2, car 8) ----------
    def _handle_backup_agent_get(self) -> None:
        """GET /api/backup/agent — the CKX-P2 status face. NO auth (same
        contract as /api/status and /api/cron: names, numbers and presence
        only), never a slot value, never a file path, never a payload."""
        return self._json(collect_backup_agent())

    def _handle_backup_agent_post(self) -> None:
        """POST /api/backup/agent {action[, spec]} — Bearer WEB_TOKEN: this
        face WRITES (a cron job, the MCP config, the call meter), so it sits
        behind the same gate as every other write here. The value of the
        passphrase slot never enters this frame's response, its stderr line
        or an exception."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action == "schedule":
            spec = doc.get("spec")
            if spec is not None and (not isinstance(spec, str)
                                     or len(spec) > 120
                                     or any(ord(c) < 32 for c in spec)):
                return self._json(
                    {"error": "validation failed",
                     "details": ["spec must be a single line of at most "
                                 "120 chars"]}, 400)
            code, body = backup_agent_schedule(spec)
            return self._json(body, code)
        if action == "unschedule":
            code, body = backup_agent_unschedule()
            return self._json(body, code)
        if action == "quota_reset":
            from mycore import ckxbackup as _ckx  # noqa: PLC0415 — lazy import
            try:
                quota = _ckx.quota_reset()
            except _ckx.CkxError as e:
                return self._json({"error": str(e)}, 500)
            sys.stderr.write("ckx quota reset\n")
            return self._json({"ok": True, "quota": quota})
        if action in ("mcp_on", "mcp_off"):
            if os.environ.get("MYCORE_MCP", "").strip():
                return self._json(
                    {"error": "mcp configured by environment",
                     "details": ["MYCORE_MCP overrides settings — unset it "
                                 "to switch MCP from the console"]}, 409)
            code, body = backup_agent_mcp(action == "mcp_on")
            return self._json(body, code)
        return self._json(
            {"error": "validation failed",
             "details": ["action must be one of: schedule | unschedule | "
                         "quota_reset | mcp_on | mcp_off"]}, 400)

    def _handle_intent(self) -> None:
        """POST /api/extensions/intent — car 4 (D6) call site 1: which
        Extensions tab owns this request.

        Bearer WEB_TOKEN is required because this is the ONE route that
        forwards operator-typed text to the configured decision endpoint —
        it is never anonymous and never automatic (the operator presses the
        button). Every non-success is an honest 200 {available:false, reason:
        WORD} so the UI can say "no fast path" instead of inventing a tab;
        a bad body is a 400 and a missing token a 401/503, the usual ladder.
        The text itself never reaches a log line."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        text = doc.get("text")
        if not isinstance(text, str) or not text.strip():
            return self._json({"error": "validation failed",
                               "details": ["text must be a non-empty string"]}, 400)
        if len(text) > INTENT_TEXT_MAX:
            return self._json(
                {"error": "validation failed",
                 "details": [f"text too long (max {INTENT_TEXT_MAX} chars)"]}, 400)
        try:
            from mycore import decision as _deci   # noqa: PLC0415 — lazy import
        except Exception as e:  # noqa: BLE001 — class name only
            return self._json({"available": False, "reason": type(e).__name__})
        try:
            got = _deci.route_intent(text)
        except _deci.DecisionError as e:
            return self._json({"available": False, "reason": e.reason})
        except Exception as e:  # noqa: BLE001 — class name only, never the text
            return self._json({"available": False, "reason": type(e).__name__})
        return self._json({"available": True, **got})

    # -------------------------------- community writes (0.5.54) -----------
    def _handle_discussion_write(self, action: str) -> None:
        """POST /api/discussions/create|comment — Bearer WEB_TOKEN, then one
        mycore.community write. Validation answers 400 before any outbound
        call; every upstream failure lands on the shared ladder (404/409/429/
        502) with a category WORD plus an upstream-safe detail — never the
        token, never a traceback. A successful write refreshes the list
        cache and (for a reply) that thread's cache so the very next GET
        shows the new content without waiting out the TTL."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        from mycore import community as _comm
        details: list[str] = []
        body = doc.get("body")
        if not isinstance(body, str) or not body.strip():
            details.append("body is required")
        elif len(body) > _comm.BODY_MAX:
            details.append(f"body too long (max {_comm.BODY_MAX} chars)")
        if action == "create":
            title = doc.get("title")
            if not isinstance(title, str) or not title.strip():
                details.append("title is required")
            elif len(title) > _comm.TITLE_MAX:
                details.append(f"title too long (max {_comm.TITLE_MAX} chars)")
            category = doc.get("category")
            if not isinstance(category, str) or not category.strip():
                details.append("category is required")
        else:
            number = doc.get("number")
            if isinstance(number, bool) or not isinstance(number, int) \
                    or number <= 0:
                details.append("number must be a positive integer")
        if details:
            return self._json({"error": "validation failed",
                               "details": details}, 400)
        try:
            if action == "create":
                res = _comm.create(doc.get("title"), body,
                                   doc.get("category"))
                bust_discussions_cache()
            else:
                res = _comm.comment(doc.get("number"), body)
                bust_replies_cache(res.get("number"))
        except _comm.CommunityError as e:
            status, payload = _community_error_payload(e)
            return self._json(payload, status)
        except Exception as e:  # noqa: BLE001 — honest degradation, no internals
            sys.stderr.write(f"discussion write failed err={type(e).__name__}\n")
            return self._json({"ok": False, "reason": "upstream_error"}, 502)
        return self._json({"ok": True, **res})

    # -------------------------------- slot verification (0.5.54) -----------
    def _handle_slot_verify(self) -> None:
        """POST /api/slots/verify {name}|{all:true} — Bearer WEB_TOKEN, then
        one check row per requested slot: {name, group, set, level, ok,
        reason, detail}. Two levels, both honest about what they proved:
          format — the stored VALUE's shape against a conservative rule
                   (never echoed back, only the rule's expectation);
          live   — a real remote probe for the six slots that have one
                   (community PAT -> Discussions scope, GH PAT -> /user,
                   bot token -> getMe, model key -> GET {base}/models,
                   Cloudflare token -> GET /zones (read-only),
                   connections GitHub token -> GET /user + scope list).
        Unset slots answer ok:null / reason not_set — absence is information,
        not a failure. Every live probe runs with a 5s ceiling and reports
        a category word only; the model key probe never echoes the base URL
        (it may carry embedded credentials) nor the key itself."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        name = doc.get("name")
        all_slots = doc.get("all") is True
        if all_slots:
            names = list(SECRET_SLOTS) + list(SECRET_PRESENCE_ONLY)
        elif isinstance(name, str) and name:
            if name in SECRET_SLOTS or name in SECRET_PRESENCE_ONLY:
                names = [name]
            else:
                return self._json({"error": "validation failed",
                                   "details": [f"unknown slot: {name[:64]}"]},
                                  400)
        else:
            return self._json({"error": "validation failed",
                               "details": ["pass a slot name or all:true"]},
                              400)
        # one row per name; live probes run in parallel so `all` stays snappy
        rows = _verify_slots(names)
        return self._json({"results": rows,
                           "checked_at": datetime.now(timezone.utc)
                           .isoformat(timespec="seconds")})

    # -------------------------------------- bridge (car 6, line 5 / D9) ----
    BRIDGE_TEMPLATES: dict = {
        "worker": ("deploy/bridge/worker.js", "text/javascript; charset=utf-8"),
        "readme": ("deploy/bridge/README.md", "text/markdown; charset=utf-8"),
    }

    def _handle_bridge_template(self) -> None:
        """GET /api/bridge/template[?file=worker|readme] — the guided Worker
        template straight from the repo, so the console, the docs and the
        shipped file can never drift into two versions of the same script.
        Read-only and unauthenticated like every other GET here; the file
        carries no credential by construction."""
        which = "worker"
        if "?" in self.path:
            which = (urllib.parse.parse_qs(
                self.path.split("?", 1)[1]).get("file") or ["worker"])[0]
        entry = self.BRIDGE_TEMPLATES.get(which)
        if entry is None:
            return self._json({"error": "not found"}, 404)
        rel, mime = entry
        try:
            data = (REPO / rel).read_bytes()
        except OSError:
            return self._json({"error": "template unavailable"}, 503)
        return self._send(200, data, mime)

    # ------------------------------------ activation & operations (0.5.40) ---
    def _handle_service_restart(self) -> None:
        """POST /api/service/restart — Bearer gate, then the target check.
        Targets: 'service' (the chat service, synchronous — the §1.2
        original) | 'watchdog' (car K B1: recycle the mycore watchdog
        session, detached + answered) | 'console' (car K B3: answer 202
        first, then this process dies and boot_services brings it back).
        400 bad target · 409 no tmux session (honest) · 503/401 from the
        standard gate."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        target = doc.get("target")
        if target not in ("service", "watchdog", "console"):
            return self._json({"error": "validation failed",
                               "details": ["target must be 'service' | "
                                           "'watchdog' | 'console'"]}, 400)
        if target == "watchdog":
            code, out = restart_watchdog_recycle()
            return self._json(out, code)
        if target == "console":
            code, out = restart_console_self()
            return self._json(out, code)
        code, out = restart_chat_service()
        return self._json(out, code)

    # ---------------------------- car K: recovery actions (all Bearer) -----
    def _handle_recovery_retry(self) -> None:
        """POST /api/recovery/watchdog/retry {target} — car K B2. The
        escalation circuit is the watchdog's IN-MEMORY state (the state file
        is its output), so the owner's retry arrives through the command
        channel the watchdog consumes at its next cycle start. The honest
        refusal: a healthy target is a 409 — nothing to retry."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        target = doc.get("target")
        if target not in ("service", "console", "model-e"):
            return self._json({"error": "validation failed", "details":
                               ["target must be 'service' | 'console' | "
                                "'model-e'"]}, 400)
        try:
            state = json.loads(MYCORE_WD_STATE.read_text(encoding="utf-8"))
            esc = int(((state.get("targets") or {}).get(target) or {})
                      .get("esc_level") or 0)
        except (OSError, ValueError):
            return self._json({"error": "watchdog state unreadable — retry "
                               "not queued"}, 503)
        if esc < 1:
            return self._json({"error": f"{target} is healthy — nothing to "
                               "retry"}, 409)
        # the SAME derivation mycore.watchdog uses: <state-stem>.cmd.json
        cmd_path = MYCORE_WD_STATE.parent / (
            MYCORE_WD_STATE.stem + ".cmd.json")
        try:
            _atomic_write(cmd_path, json.dumps({"action": "retry", "target": target,
                                                "ts": round(time.time(), 3)}
                                               ).encode("utf-8"))
        except OSError as e:  # noqa: BLE001
            return self._json({"error": f"queue failed: {type(e).__name__}"},
                              500)
        sys.stderr.write(f"recovery action=watchdog_retry target={target} "
                         "result=queued\n")
        return self._json({"ok": True, "queued": True, "target": target,
                           "note": "applied within one watchdog cycle (≤60s)"})

    def _handle_recovery_cleanup(self) -> None:
        """POST /api/recovery/cleanup {kind:'logs'} — car K B7. Deletes our
        OWN log artifacts older than 7 days (repo/data + repo/deploy
        *.log only) and reports counts + bytes. Never secrets, settings,
        backups, or today's live logs."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        if doc.get("kind") != "logs":
            return self._json({"error": "validation failed",
                               "details": ["kind must be 'logs'"]}, 400)
        deleted = freed = 0
        for p in _old_log_files():
            try:
                freed += p.stat().st_size
                p.unlink()
                deleted += 1
            except OSError:
                continue
        sys.stderr.write(f"recovery action=cleanup kind=logs files={deleted} "
                         f"bytes={freed}\n")
        return self._json({"ok": True, "files": deleted, "bytes": freed})

    def _handle_recovery_leftovers(self) -> None:
        """POST /api/recovery/leftovers — car K B5. Kills ONLY the two known
        retired transition-era tmux sessions (aidog_gw / aidog_wd) — never a
        broad pkill; absent sessions are an honest no-op."""
        if not self._require_token():
            return
        killed: list[str] = []
        for name in ("aidog_gw", "aidog_wd"):
            if not _tmux_session_exists(name):
                continue
            try:
                subprocess.run(["tmux", "kill-session", "-t", name],
                               capture_output=True, timeout=10)
                killed.append(name)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"recovery action=leftovers session={name} "
                                 f"rc={type(e).__name__}\n")
        sys.stderr.write(f"recovery action=leftovers killed={','.join(killed) or 'none'}\n")
        return self._json({"ok": True, "killed": killed})

    def _handle_recovery_proxy(self) -> None:
        """POST /api/recovery/proxy {mode:'direct'|'default'} — car K B4.
        Writes deploy/proxy.local (empty = DIRECT MODE, absent = the env
        chain wins) — the SAME file boot_services reads, so the switch is
        one machine-local truth. Honest restart_required: the change applies
        on the next service restart, never a live re-bind."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        mode = doc.get("mode")
        if mode not in ("direct", "default"):
            return self._json({"error": "validation failed", "details":
                               ["mode must be 'direct' | 'default'"]}, 400)
        pf = REPO / "deploy" / "proxy.local"
        try:
            if mode == "direct":
                pf.parent.mkdir(parents=True, exist_ok=True)
                pf.write_text("", encoding="utf-8")   # empty = direct
            else:
                try:
                    pf.unlink()
                except FileNotFoundError:
                    pass
        except OSError as e:  # noqa: BLE001
            return self._json({"error": f"write failed: {type(e).__name__}"},
                              500)
        sys.stderr.write(f"recovery action=proxy mode={mode} "
                         "result=written restart_required\n")
        return self._json({"ok": True, "mode": mode,
                           "restart_required": True,
                           "note": "applies on the next service restart — "
                                   "RESTART CHAT SERVICE (or boot_services.sh "
                                   "restart for the whole stack)"})

    def _handle_services_activate(self) -> None:
        """POST /api/services/activate — one-click restore of the local stack.

        Bearer-gated. Starts the chat service (when provisioned) and the
        watchdog beside the already-running console, using detached native
        processes so it works on Windows/macOS portable folders without tmux.
        Returns the same state words the status panel uses; pending bot
        credentials are reported honestly, never as a fake success.
        """
        if not self._require_token():
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            return self._json({"error": f"body too large (max {MAX_BODY} bytes)"},
                              413)
        if length:
            self.rfile.read(length)
        try:
            from lib import stack_activate  # noqa: PLC0415
            res = stack_activate.activate(REPO, port=PORT, python=sys.executable,
                                          start_console=False)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"services activate failed err={type(e).__name__}\n")
            return self._json({"error": "activation failed",
                               "detail": type(e).__name__}, 500)
        sys.stderr.write(
            f"services activate actions={','.join(res.get('actions') or [])} "
            f"service={((res.get('service') or {}).get('state'))} "
            f"watchdog={((res.get('watchdog') or {}).get('state'))}\n")
        return self._json(res, 200 if res.get("ok") else 500)

    def _handle_update_activate(self) -> None:
        """POST /api/update/activate — swap a ready staged folder into place.

        Folder installs only: the staged record is re-validated here (sibling
        folder, newer VERSION, product shape) so a forged local request cannot
        move arbitrary directories. The swap runs detached; this console exits
        shortly after answering and the helper starts the new one on the same
        loopback port.
        """
        if not self._require_token():
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            return self._json({"error": f"body too large (max {MAX_BODY} bytes)"},
                              413)
        if length:
            self.rfile.read(length)
        try:
            mod = _load_update_mod()
            if mod.has_git():
                return self._json({"error": "git checkout: use apply"}, 409)
        except Exception:  # noqa: BLE001
            return self._json({"error": "update module unavailable"}, 503)
        try:
            rec = json.loads((REPO / "data" / "update_staged.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self._json({"error": "nothing staged"}, 409)
        if not isinstance(rec, dict):
            return self._json({"error": "nothing staged"}, 409)
        staged_ver = str(rec.get("version") or "")
        try:
            new = Path(str(rec.get("dir") or "")).resolve()
            cur = REPO.resolve()
        except OSError:
            return self._json({"error": "bad staged path"}, 409)
        if (not new.is_dir() or new.parent != cur.parent
                or not new.name.startswith(cur.name + "-v")
                or not (new / "web" / "server.py").is_file()):
            return self._json({"error": "bad staged folder"}, 409)
        try:
            nver = (new / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            nver = ""
        if (not nver or nver != staged_ver
                or not mod.newer(nver, mod.installed_version())):
            return self._json({"error": "staged folder is not newer"}, 409)
        if _update_conflict("activate"):
            return self._json({"error": "update already running",
                               "code": "update_busy"}, 409)
        try:
            tmp = Path(tempfile.mkdtemp(prefix="aidog-activate-"))
            script = tmp / "activate.py"
            shutil.copy2(REPO / "deploy" / "aidog_update.py", script)
            log = open(tmp / "activate.log", "ab")
            env = dict(os.environ)
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            try:
                subprocess.Popen(
                    [sys.executable, str(script), "activate",
                     "--current", str(cur), "--new", str(new),
                     "--port", str(PORT), "--wait-pid", str(os.getpid())],
                    cwd=str(tmp), env=env, stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT,
                    start_new_session=True, close_fds=True)
            finally:
                log.close()
        except OSError as e:  # noqa: BLE001
            with _update_job_lock:
                _update_job.update(op="", at=0.0)

            return self._json({"error": f"queue failed: {type(e).__name__}"},
                              500)
        sys.stderr.write(f"update activate queued -> {nver}\n")
        # Let the response leave the socket, then exit so the helper can move
        # this folder aside (Windows locks a running process's files).
        threading.Timer(1.2, os._exit, args=(0,)).start()
        return self._json({"ok": True, "queued": True, "version": nver}, 202)

    def _handle_update_stage(self) -> None:
        """POST /api/update/stage — the folder install's road (car HUB-17).

        A portable folder has no git history, so `apply` can never move it;
        what a person CAN act on is "a newer folder, with your things already
        inside". Staging can take minutes (131 MB on Linux), so it runs in a
        detached child exactly like `apply` and answers 202 at once; the
        outcome is readable from `GET /api/version.staged` (the script writes
        data/update_staged.json) and in data/update_stage.log.
        """
        if not self._require_token():
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            return self._json({"error": f"body too large (max {MAX_BODY} bytes)"},
                              413)
        if length:
            self.rfile.read(length)
        if _update_conflict("stage"):
            return self._json({"error": "update already running",
                               "code": "update_busy"}, 409)
        log = REPO / "data" / "update_stage.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            fh = open(log, "ab")
            try:
                fh.write(("--- update stage queued "
                          f"{datetime.now(timezone.utc).isoformat()} "
                          "(console) ---\n").encode("utf-8"))
                fh.flush()
                subprocess.Popen(
                    [sys.executable, "deploy/aidog_update.py", "stage"],
                    cwd=str(REPO), stdin=subprocess.DEVNULL,
                    stdout=fh, stderr=subprocess.STDOUT,
                    start_new_session=True, close_fds=True)
            finally:
                fh.close()
        except OSError as e:  # noqa: BLE001 — type name only
            with _update_job_lock:
                _update_job.update(op="", at=0.0)

            return self._json({"error": f"queue failed: {type(e).__name__}"}, 500)
        sys.stderr.write("update stage queued\n")
        return self._json({"ok": True, "queued": True}, 202)

    def _handle_update_apply(self) -> None:
        """POST /api/update/apply — queue `aidog_update.py apply` in a
        DETACHED child and answer 202 immediately: apply ends with
        `boot_services.sh restart`, so this console may die mid-flight (the
        design). stdout+stderr append to data/update_apply.log; the request
        body is drained but never logged. The script's own dirty-worktree
        guard decides whether anything actually runs."""
        if not self._require_token():
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            return self._json({"error": f"body too large (max {MAX_BODY} bytes)"},
                              413)
        if length:
            self.rfile.read(length)
        if _update_conflict("apply"):
            return self._json({"error": "update already running",
                               "code": "update_busy"}, 409)          # drained, never inspected/logged
        log = REPO / "data" / "update_apply.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            fh = open(log, "ab")
            try:
                fh.write(("--- update apply queued "
                          f"{datetime.now(timezone.utc).isoformat()} "
                          "(console) ---\n").encode("utf-8"))
                fh.flush()
                subprocess.Popen(
                    [sys.executable, "deploy/aidog_update.py", "apply"],
                    cwd=str(REPO), stdin=subprocess.DEVNULL,
                    stdout=fh, stderr=subprocess.STDOUT,
                    start_new_session=True, close_fds=True)
            finally:
                fh.close()
        except OSError as e:  # noqa: BLE001 — type name only
            with _update_job_lock:
                _update_job.update(op="", at=0.0)

            return self._json({"error": f"queue failed: {type(e).__name__}"}, 500)
        sys.stderr.write("update apply queued\n")
        return self._json({"ok": True, "queued": True}, 202)

    def _handle_doctor_run(self) -> None:
        """POST /api/doctor/run — run deploy/aidog_doctor.py once (60s cap),
        parse its own summary line and pass up to 80 output lines through
        verbatim. Doctor's contract: values are never printed, so the payload
        carries no credential material. A NON-ZERO exit is not an error —
        FAIL/WARN counts are honest output and still answer 200."""
        if not self._require_token():
            return
        try:
            proc = subprocess.run([sys.executable, "deploy/aidog_doctor.py"],
                                  cwd=str(REPO), capture_output=True, text=True,
                                  timeout=60)
        except subprocess.TimeoutExpired:
            return self._json({"error": "doctor run timed out (60s)"}, 504)
        except OSError as e:  # noqa: BLE001
            return self._json({"error": f"launch failed: {type(e).__name__}"}, 500)
        text = (proc.stdout or "")
        if (proc.stderr or "").strip():
            text += ("\n" if text and not text.endswith("\n") else "") + proc.stderr
        lines = text.splitlines()
        m = re.search(r"(\d+) checks · (\d+) FAIL · (\d+) WARN", text)
        summary = m.group(0) if m else None
        return self._json({
            "checks": int(m.group(1)) if m else None,
            "fail": int(m.group(2)) if m else None,
            "warn": int(m.group(3)) if m else None,
            "summary": summary,
            "rc": proc.returncode,
            "lines": lines[:80],
        })

    def _handle_cron_post(self) -> None:
        """POST /api/cron {action:'del', id} | {action:'create', name,
        schedule, prompt, kind?} | car C1: {action:'pause'|'resume'|'run',
        id}, {action:'catchup', id, value:'on'|'off'}, car V-1
        {action:'target', id, value} and car Y-1 {action:'probe', id} —
        Bearer gate,
        then either the CLI `--del` semantics (404 unknown id), `cron_create`
        (400 on a bad spec/name/size, 200 + the same row shape GET /api/cron
        serves) or `cron_control` (200 + updated row; `run` answers
        queued:true because the SERVICE fires it at its next tick). Any
        other action is refused with the allowed set."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action == "create":
            return self._cron_create(doc)
        if action in ("pause", "resume", "run", "catchup", "target",
                      "probe"):
            job_id = doc.get("id")
            if not isinstance(job_id, str) or not job_id.strip():
                return self._json({"error": "validation failed",
                                   "details": ["id must be a non-empty "
                                               "string"]}, 400)
            value = doc.get("value")
            if action == "catchup" and not isinstance(value, str):
                return self._json({"error": "validation failed",
                                   "details": ["value must be one of: "
                                               "on | off"]}, 400)
            code, out = cron_control(action, job_id.strip(),
                                     value.strip() if isinstance(value, str)
                                     else None)
            if code != 200:
                sys.stderr.write(f"cron control refused action={action} "
                                 f"rc={code}\n")
            return self._json(out, code)
        if action != "del":
            return self._json({
                "error": "validation failed",
                "details": ["action must be one of: create | del | pause | "
                            "resume | run | catchup | target | probe"]}, 400)
        job_id = doc.get("id")
        if not isinstance(job_id, str) or not job_id.strip():
            return self._json({"error": "validation failed",
                               "details": ["id must be a non-empty string"]},
                              400)
        code, out = cron_delete(job_id.strip())
        if code != 200:
            sys.stderr.write(f"cron del refused action=del rc={code}\n")
        else:
            sys.stderr.write(f"cron del ok count={out.get('count')}\n")
        return self._json(out, code)

    def _cron_create(self, doc: dict) -> None:
        """The create leg: shape/type checks here (all problems reported in
        one `details` list), grammar/limits inside scheduler.create_job —
        one source of truth for what a valid job IS."""
        name = doc.get("name")
        schedule = doc.get("schedule")
        prompt = doc.get("prompt")
        kind = doc.get("kind", "message")
        details: list[str] = []
        if not isinstance(name, str) or not name.strip():
            details.append("name must be a non-empty string")
        if not isinstance(schedule, str) or not schedule.strip():
            details.append("schedule must be one of: every 30m | daily 08:00 | "
                           "weekly mon 08:00 | once 2026-10-26 09:00")
        if not isinstance(prompt, str) or not prompt.strip():
            details.append("prompt must be a non-empty string")
        elif len(prompt) > CRON_PROMPT_MAX:
            details.append(f"prompt too long (max {CRON_PROMPT_MAX} chars)")
        if details:
            return self._json({"error": "validation failed",
                               "details": details}, 400)
        # name format / spec grammar / job limits / kind all belong to
        # scheduler.create_job — one grammar, mapped straight to 400.
        code, out = cron_create(name.strip(), schedule.strip(), prompt, kind)
        if code != 200:
            sys.stderr.write(f"cron create refused rc={code}\n")
        return self._json(out, code)

    # -------------------------------------- Wave 5 delta1: X10 checkpoints ---
    def _handle_checkpoints_get(self) -> None:
        """GET /api/checkpoints[?id=<n>] — the X10 read face (loopback, no
        auth, same contract as every GET). `?id=` answers ONE row (400 on a
        non-numeric id, honest 404 on an unknown one); without it the whole
        catalog. Metadata only: the snapshot bytes never leave
        mycore.checkpoint, so a credential file's content cannot render."""
        payload = collect_checkpoints()
        entries = payload.get("entries") or []
        query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
            if "?" in self.path else {}
        if "id" not in query:
            return self._json(payload)
        raw = (query.get("id") or [""])[0].strip()
        if not raw.isdigit():
            return self._json({"error": "validation failed",
                               "details": ["id must be a non-negative integer"]},
                              400)
        eid = int(raw)
        row = next((r for r in entries if r.get("id") == eid), None)
        if row is None:
            return self._json({"error": "not found",
                               "details": [f"no checkpoint with id {eid}"]}, 404)
        return self._json({"entry": row})

    def _handle_checkpoints_post(self) -> None:
        """POST /api/checkpoints {action:"restore", id} — Bearer gate, then the
        CLI `--restore` semantics mirrored one for one: bad shape -> 400, an
        unknown id -> 404 (checked BEFORE the write, same message the CLI
        prints), a missing/corrupt snapshot or an io failure -> 409 with
        mycore.checkpoint's own honest message in details[0]. Every attempt —
        refused or successful — writes exactly one audit line to stderr."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        if doc.get("action") != "restore":
            return self._json({"error": "validation failed",
                               "details": ["action must be one of: restore"]},
                              400)
        raw = doc.get("id")
        sid = (str(raw).strip()
               if isinstance(raw, (int, str)) and not isinstance(raw, bool)
               else "")
        if not sid.isdigit():
            return self._json({"error": "validation failed",
                               "details": ["id must be a non-negative integer"]},
                              400)
        entry_id = int(sid)
        known = any(e.get("id") == entry_id
                    for e in (collect_checkpoints().get("entries") or []))
        if not known:
            sys.stderr.write(f"checkpoint restore refused id={entry_id} "
                             f"reason=unknown\n")
            return self._json({"error": "not found",
                               "details": [f"no checkpoint with id {entry_id}"]},
                              404)
        try:
            entry = checkpoint.restore(entry_id)
        except checkpoint.CheckpointError as e:   # honest module message
            sys.stderr.write(f"checkpoint restore failed id={entry_id} "
                             f"detail={e}\n")
            return self._json({"error": "restore failed",
                               "details": [str(e)]}, 409)
        except OSError as e:  # noqa: BLE001 — type name only, never a path
            sys.stderr.write(f"checkpoint restore failed id={entry_id} "
                             f"err={type(e).__name__}\n")
            return self._json({"error": f"restore failed: {type(e).__name__}"},
                              500)
        sys.stderr.write(f"checkpoint restore ok id={entry_id} "
                         f"size={entry.get('size')} snap={entry.get('file')}\n")
        return self._json({"ok": True, "entry": checkpoint_row(entry)})

    # ------------------------------------------ Wave 5 delta1: X11 profiles ---
    def _handle_profiles_post(self) -> None:
        """POST /api/profiles {action:"create"|"rm", name} — Bearer gate, then
        the SAME rules `aidog profile create|rm` enforces: shape/name checks
        here (400 with the CLI's own wording) and the rest delegated to
        deploy/aidog_persist.py so there is ONE source of truth for the name
        grammar, the reserved default and the state-file guard. Its first
        output line travels up VERBATIM as details[0].

        Red lines: the reserved default is refused BEFORE any subprocess runs,
        `--force` is never passed (a profile with state files can never be
        removed from the console), and a refusal touches no profile byte."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action not in ("create", "rm"):
            sys.stderr.write("profile post refused reason=action\n")
            return self._json({"error": "validation failed",
                               "details": ["action must be one of: create | rm"]},
                              400)
        name = doc.get("name")
        if not isinstance(name, str) or not name.strip():
            sys.stderr.write(f"profile {action} refused name= "
                             f"reason=name\n")
            return self._json({"error": "validation failed",
                               "details": ["name must be a non-empty string"]},
                              400)
        name = name.strip()
        if not PROFILE_NAME_RE.match(name):
            sys.stderr.write(f"profile {action} refused name={name} "
                             f"reason=grammar\n")
            return self._json({
                "error": "validation failed",
                "details": [f"invalid profile name {name!r}: expected "
                            f"[a-z0-9][a-z0-9_-]{{0,31}}"]}, 400)
        if name in PROFILE_RESERVED:
            detail = (f"{name!r} is reserved for the default profile — "
                      f"pick another name" if action == "create" else
                      "the default profile has no directory and can never "
                      f"be removed")
            sys.stderr.write(f"profile {action} refused name={name} "
                             f"reason=reserved\n")
            return self._json({"error": "validation failed",
                               "details": [detail]}, 400)
        try:
            proc = subprocess.run(
                [sys.executable, "deploy/aidog_persist.py",
                 "profile", action, name],
                cwd=str(REPO), capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return self._json({"error": "profile op timed out (60s)"}, 504)
        except OSError as e:  # noqa: BLE001 — type name only
            return self._json({"error": f"launch failed: {type(e).__name__}"},
                              500)
        lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if proc.returncode != 0:
            err = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()]
            details = (lines or err or
                       [f"profile {action} failed (rc {proc.returncode})"])[:3]
            sys.stderr.write(f"profile {action} refused name={name} "
                             f"rc={proc.returncode} detail={details[0]}\n")
            return self._json({"error": "validation failed",
                               "details": details}, 400)
        sys.stderr.write(f"profile {action} ok name={name}\n")
        # success output carries no credential (only slot NAMES and next-step
        # hints); the repo prefix is stripped so no machine path serializes.
        rel = [ln.replace(str(REPO) + os.sep, "").replace(str(REPO), "")
               for ln in lines[:12]]
        return self._json({"ok": True, "action": action, "name": name,
                           "lines": rel})

    def _handle_upstreams_test(self) -> None:
        """POST /api/mycore/upstreams/test {url?, slot?} — Bearer gate, then
        ONE 5s probe per target, answered as a bare JSON array
        [{name, ok, latency_ms, error_class}].

        Target selection (v0.5.55):
          {}            -> the configured failover chain (unchanged);
          {url}         -> that endpoint, NO credential (unchanged);
          {url, slot}   -> that endpoint with the slot's KEY VALUE for one
                           probe header (per-key TEST from the Model panel).
                           `slot` must be a console MODEL slot — the value
                           never travels beyond this frame (same X5 rule:
                           no body, no query, no echo), and the capability
                           is no more than save-then-test: the same admin
                           could store the pair in settings and probe it.
          {slot} (bare) -> 400: a key probe always needs its endpoint.
        `error_class` is an exception class name or 'HTTP <status>' and
        NOTHING else: never the probed query/userinfo, never a response
        body, never a key."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        url = doc.get("url")
        slot = doc.get("slot")
        if slot is not None:
            if not isinstance(slot, str) or not slot.strip():
                return self._json({"error": "validation failed",
                                   "details": ["slot must be a non-empty "
                                               "string"]}, 400)
            slot = slot.strip()
            if not MODEL_KEY_SLOT_RE.match(slot):
                # defense in depth: only model slots are probeable — any
                # other credential name is refused before a value resolves.
                return self._json({"error": "validation failed",
                                   "details": ["slot must be a model key "
                                               "slot (MODEL_API_KEY|"
                                               "MODEL_UP_K*)"]},
                                  400)
            if url is None:
                return self._json({"error": "validation failed",
                                   "details": ["slot requires url (a key "
                                               "probe needs its endpoint)"]},
                                  400)
        if url is not None:
            if not isinstance(url, str) or not url.strip():
                return self._json({"error": "validation failed",
                                   "details": ["url must be a non-empty string"]},
                                  400)
            if len(url) > UPSTREAM_TEST_URL_MAX:
                return self._json({"error": "validation failed",
                                   "details": [f"url too long (max "
                                               f"{UPSTREAM_TEST_URL_MAX} chars)"]},
                                  400)
            url = url.strip()
        targets, detail = upstream_probe_targets(url)
        if detail:
            return self._json({"error": "validation failed",
                               "details": [detail]}, 400)
        if slot is not None and url is not None:
            key = os.environ.get(slot, "") or (read_env_slot(slot) or "")
            if not key:
                return self._json({"error": "validation failed",
                                   "details": [f"slot {slot} is not set"]}, 400)
            targets = [(url, key)]           # value lives in this frame only
        results = [probe_endpoint(base, key=key) for base, key in targets]
        # counts only — URL, key and body never enter this line
        sys.stderr.write("upstream test n=%d ok=%d slot=%s\n" %
                         (len(results),
                          sum(1 for r in results if r.get("ok")),
                          "yes" if slot else "no"))
        return self._json(results)

    def _handle_models_discover(self) -> None:
        """POST /api/models/discover {base_url, api_key? | slot?} — Bearer
        gate, then read-only GETs of the endpoint's model directory (D1):
        up to three path candidates x three credential shapes, every one a
        directory read, so a discovery spends **zero tokens** and never
        reaches a completion.

        Console fix car (owner 2026-11-05): the optional `slot` lets ANY
        endpoint row discover WITH its saved key — the same model-slot
        grammar, presence check and zero-echo frame as
        /api/mycore/upstreams/test (a slot value never leaves this request).
        `api_key` and `slot` are mutually exclusive (the UI sends one or the
        other; precedence is never guessed).

        Same trust posture as /api/mycore/upstreams/test: the console Bearer
        IS the owner, and the existing hook editor can already write argv, so
        an owner-gated outbound fetch sits inside the established boundary.
        The guards below are still enforced (comment kept with the promise):
        http(s) only · <=10s per fetch · body <=1MB · at most 200 models ·
        counts only in the log line. base_url and api_key are control-char
        cleaned on entry (paste hygiene): a value is only ever used.

        api_key never echoes, never logs, never enters an exception: it
        leaves this frame as one Authorization header for that host and
        nowhere else (see discover_models/_discover_auth for the three
        rules). Validation failures answer 400 with an expectation, never
        with a value; probe failures answer 200 {ok:false, reason} with an
        HTTP status or an exception class only — the same honest shape the
        upstream probe uses."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        base = doc.get("base_url")
        if not isinstance(base, str):
            return self._json({"error": "validation failed",
                               "details": ["base_url must be a non-empty "
                                           "string"]}, 400)
        # paste hygiene (owner 2026-11-10): drop control chars — a copied
        # URL often carries a mid-string CR/LF that urlsplit keeps and
        # http.client then refuses with an opaque class — before any length
        # or grammar check; the value is only ever used.
        base = _strip_ctl(base)
        if not base:
            return self._json({"error": "validation failed",
                               "details": ["base_url must be a non-empty "
                                           "string"]}, 400)
        if len(base) > UPSTREAM_TEST_URL_MAX:
            return self._json({"error": "validation failed",
                               "details": [f"base_url too long (max "
                                           f"{UPSTREAM_TEST_URL_MAX} "
                                           f"chars)"]}, 400)
        base = base.strip()
        try:
            parts = urllib.parse.urlsplit(base)
            host, scheme = parts.hostname, parts.scheme
        except ValueError:
            host, scheme = None, ""
        if scheme not in ("http", "https") or not host:
            return self._json({"error": "validation failed",
                               "details": ["base_url must be an http(s) "
                                           "endpoint with a host"]}, 400)
        key = doc.get("api_key", "")
        if key is None:
            key = ""
        if not isinstance(key, str):
            return self._json({"error": "validation failed",
                               "details": ["api_key must be a string"]}, 400)
        key = _strip_ctl(key)            # same paste hygiene; the value
        if len(key) > DISCOVER_KEY_MAX:  # still never echoes anywhere
            return self._json({"error": "validation failed",
                               "details": [f"api_key too long (max "
                                           f"{DISCOVER_KEY_MAX} chars)"]}, 400)
        slot = doc.get("slot")
        if slot is not None:
            if not isinstance(slot, str) or not slot.strip():
                return self._json({"error": "validation failed",
                                   "details": ["slot must be a non-empty "
                                               "string"]}, 400)
            slot = slot.strip()
            if not MODEL_KEY_SLOT_RE.match(slot):
                # defense in depth: only model slots resolve here — the same
                # grammar as upstreams/test, checked before any value reads.
                return self._json({"error": "validation failed",
                                   "details": ["slot must be a model key slot "
                                               "(MODEL_API_KEY|"
                                               "MODEL_UP_K*)"]},
                                  400)
            if key:
                return self._json({"error": "validation failed",
                                   "details": ["api_key and slot are "
                                               "mutually exclusive (send "
                                               "one)"]}, 400)
            try:
                resolved = os.environ.get(slot, "") or (read_env_slot(slot) or "")
            except Exception:  # noqa: BLE001 — an unreadable store reads absent
                resolved = ""
            if not resolved:
                return self._json({"error": "validation failed",
                                   "details": [f"slot {slot} is not set"]}, 400)
            key = ""                  # only the NAME travels below
        result = discover_models(base, key, slot=slot or "")
        # counts + a boolean only — endpoint, key and body stay out of the log
        sys.stderr.write("models discover ok=%s n=%s total=%s auth=%s\n" %
                         ("yes" if result.get("ok") else "no",
                          result.get("count", 0), result.get("total", 0),
                          result.get("auth", "none")))
        return self._json(result)

    def _handle_mission_post(self) -> None:
        """POST /api/mission {action: start|stop|pause|resume, goal?, id?,
        reporting?, budget?, deadline?, redlines?, deliverable?} — Bearer
        gate, then the mycore.mission state machine.
        400 bad action/goal/reporting/constraint · 404 unknown id · 409
        conflict (an active mission exists, or the move does not fit the
        state — a console pause while an order awaits approval stays 409).
        The three car-3 start constraints are optional: deadline = ISO8601
        in the future, redlines <= 500 chars, deliverable <= 200 chars —
        validated in mycore.mission.create (one grammar, every path).
        This route only writes the registry under the board lock: the chat
        service's mission leg executes slices — a console action never runs
        a model turn, and stop seals with evidence (F4: no silent ends)."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action not in ("start", "stop", "pause", "resume", "continue",
                          "unblock"):
            return self._json({"error": "validation failed",
                               "details": ["action must be one of: "
                                           "start|stop|pause|resume|continue|"
                                           "unblock"]}, 400)
        reporting = doc.get("reporting", None)
        if reporting is not None and reporting not in mission.REPORTING_TIERS:
            return self._json({"error": "validation failed",
                               "details": ["reporting must be one of: "
                                           + "|".join(mission.REPORTING_TIERS)]},
                              400)
        path = mission.default_path()
        with _mission_lock:
            reg = mission.load(path)
            # NOTE: load() always sets the key — never `or []` here, that
            # would detach the very list create() appends to (empty-list bug).
            missions = reg["missions"]
            now = time.time()
            if action == "start":
                goal = doc.get("goal")
                if not isinstance(goal, str) or not goal.strip() \
                        or len(goal) > mission.MAX_GOAL_CHARS:
                    return self._json({"error": "validation failed",
                                       "details": [
                                           f"goal must be a non-empty string of "
                                           f"at most {mission.MAX_GOAL_CHARS} chars"]},
                                      400)
                active = mission.active_mission(reg)
                if active is not None:
                    return self._json({"error": "mission already active",
                                       "mission_id": active.get("id"),
                                       "state": active.get("state")}, 409)
                if len(missions) >= mission.MAX_MISSIONS:
                    return self._json({"error": "mission history is full",
                                       "details": [f"at most {mission.MAX_MISSIONS} "
                                                   "missions — retire old ones first"]},
                                      409)
                settings = load_settings()
                # F1 capability manifest frozen at start: tools after the
                # tools_off set + probe gates, enabled channels, credential
                # slot key names with a presence BOOL (never a value), web3.
                manifest = mission.build_manifest(
                    settings, list(SECRET_SLOTS),
                    lambda name: read_env_slot(name) is not None)
                block = settings.get("mission")
                tier = block.get("reporting") if isinstance(block, dict) else None
                if tier not in mission.REPORTING_TIERS:
                    tier = mission.DEFAULT_REPORTING
                # Car 2 budget: settings defaults at THIS moment, overlaid by
                # the optional per-start override; the resolved values are
                # validated and frozen into the mission record (later settings
                # edits never touch a running mission).
                budget_doc = doc.get("budget")
                if budget_doc is not None and not isinstance(budget_doc, dict):
                    return self._json({"error": "validation failed",
                                       "details": ["budget must be an object"]},
                                      400)
                try:
                    eff_budget = mission.validate_budget(
                        {**mission.settings_budget(block),
                         **(budget_doc or {})})
                except mission.MissionError as e:
                    return self._json({"error": "validation failed",
                                       "details": [str(e)]}, 400)
                try:
                    rec = mission.create(missions, goal,
                                         reporting=reporting or tier,
                                         budget=eff_budget,
                                         origin=None, manifest=manifest,
                                         # car 3 A-face constraints (all
                                         # optional; validated inside create)
                                         deadline=doc.get("deadline"),
                                         redlines=doc.get("redlines"),
                                         deliverable=doc.get("deliverable"),
                                         now=now)
                    mission.transition(rec, "running", now,
                                       reason="console start")
                    mission.save(path, reg)
                except mission.MissionError as e:
                    return self._json({"error": "validation failed",
                                       "details": [str(e)]}, 400)
                except OSError as e:  # noqa: BLE001 — type name only
                    return self._json({"error": f"persist failed: {type(e).__name__}"},
                                      500)
                mission.append_event(path, rec["id"], "state",
                                     {"to": "running", "via": "api"})
                sys.stderr.write(f"mission start id={rec['id']} "
                                 f"tier={rec.get('reporting')}\n")
                return self._json({"ok": True,
                                   "mission": mission.public_row(rec)})
            # stop / pause / resume: id first, then the state gate
            mid = doc.get("id")
            if not isinstance(mid, str) or not mid.strip():
                return self._json({"error": "validation failed",
                                   "details": ["id must be a non-empty string"]},
                                  400)
            rec = mission.find(missions, mid.strip())
            if rec is None:
                return self._json({"error": "not found",
                                   "details": ["unknown mission id"]}, 404)
            state = rec.get("state")
            if action == "pause" and state not in ("running", "degraded"):
                return self._json({"error": "conflict",
                                   "details": [f"pause: state {state} cannot "
                                               "pause — allowed states: "
                                               "running, degraded"]}, 409)
            if action == "resume" and state not in ("paused_user", "degraded"):
                return self._json({"error": "conflict",
                                   "details": [f"resume: state {state} cannot "
                                               "resume — allowed states: "
                                               "paused_user, degraded"]}, 409)
            if action == "continue" and state not in ("running", "degraded"):
                return self._json({"error": "conflict",
                                   "details": [f"continue: state {state} cannot "
                                               "continue — allowed states: "
                                               "running, degraded"]}, 409)
            if action == "unblock" and state not in ("running", "degraded"):
                return self._json({"error": "conflict",
                                   "details": [f"unblock: state {state} cannot "
                                               "unblock — allowed states: "
                                               "running, degraded"]}, 409)
            if action == "stop" and state in mission.TERMINAL_STATES:
                return self._json({"error": "conflict",
                                   "details": [f"stop: mission already {state} "
                                               "— allowed from any non-terminal "
                                               "state (planned, running, "
                                               "paused_user, degraded, "
                                               "paused_approve)"]}, 409)
            if action == "continue":
                n = doc.get("n", 1)
                if isinstance(n, bool) or not isinstance(n, int):
                    return self._json({"error": "validation failed",
                                       "details": ["n must be an integer"]}, 400)
                block = load_settings().get("mission")
                limit = mission.settings_max_continue(block)
                try:
                    info = mission.grant_continue(rec, n, now, limit=limit)
                except mission.MissionError as e:
                    return self._json({"error": "conflict",
                                       "details": [str(e)]}, 409)
                try:
                    mission.save(path, reg)
                except OSError as e:  # noqa: BLE001
                    return self._json({"error": f"persist failed: {type(e).__name__}"}, 500)
                mission.append_event(path, rec["id"], "continue", info)
                return self._json({"ok": True, "continue": info,
                                   "mission": mission.public_row(rec)})
            if action == "unblock":
                note = doc.get("note")
                note = note.strip()[:200] if isinstance(note, str) else ""
                try:
                    reopened = mission.clear_blockers(rec, note, now)
                    mission.save(path, reg)
                except (mission.MissionError, OSError) as e:
                    return self._json({"error": "conflict",
                                       "details": [str(e)[:200]]}, 409)
                mission.append_event(path, rec["id"], "unblock",
                                     {"reopened": reopened, "note": note})
                return self._json({"ok": True, "reopened": reopened,
                                   "mission": mission.public_row(rec)})
            target = {"pause": "paused_user", "resume": "running",
                      "stop": "sealed"}[action]
            evidence = ["stopped via the console"] if action == "stop" else None
            try:
                mission.transition(rec, target, now, evidence=evidence,
                                   reason=f"{action} via api")
                if action == "stop":
                    # car A-1: this process never talks to a chat, so the
                    # final report is QUEUED here and delivered by the chat
                    # service's mission leg (same four sections a bot-side
                    # stop sends). A crash between the two loses one report,
                    # never duplicates one.
                    rec["report_pending"] = {"at": now, "via": "console stop"}
                mission.save(path, reg)
            except mission.MissionError as e:
                return self._json({"error": "conflict",
                                   "details": [str(e)]}, 409)
            except OSError as e:  # noqa: BLE001 — type name only
                return self._json({"error": f"persist failed: {type(e).__name__}"},
                                  500)
            mission.append_event(path, rec["id"], "state",
                                 {"to": target, "via": "api"})
            sys.stderr.write(f"mission {action} id={rec['id']} "
                             f"state={target}\n")
            payload = {"ok": True, "mission": mission.public_row(rec)}
            if action == "stop":
                # honest about the second half: the phone gets the final
                # report only if this install has a destination for it.
                payload["report"] = {
                    "queued": True,
                    "destination": ("fallback" if _fallback_chat_ok()
                                    else "none")}
            return self._json(payload)

    # ------------------------------------------ Wave 6 delta2: X13/X17 faces ---
    def _handle_artifacts_get(self) -> None:
        """GET /api/artifacts[?limit=&offset=] — the X17 gallery catalog:
        metadata rows for generated images in MEDIA_DIR, newest first,
        bounded pages. Loopback read like every GET. An unreadable directory
        is an honest 503; an empty one is a truthful {images: [], count: 0} —
        never a fabricated sample row."""
        query = (urllib.parse.parse_qs(self.path.split("?", 1)[1])
                 if "?" in self.path else {})

        def page_of(key: str, default: int) -> int | None:
            raw = (query.get(key) or [""])[0].strip()
            if not raw:
                return default
            return int(raw) if raw.isdigit() else None

        limit = page_of("limit", ARTIFACTS_LIMIT)
        offset = page_of("offset", 0)
        if limit is None or offset is None or not 1 <= limit <= ARTIFACTS_MAX \
                or not 0 <= offset <= 100000:
            return self._json({
                "error": "validation failed",
                "details": [f"limit must be 1..{ARTIFACTS_MAX} and offset a "
                            "non-negative integer"]}, 400)
        try:
            entries: list[tuple] = []
            for p in MEDIA_DIR.iterdir():
                if not p.is_file() or not IMAGE_NAME_RE.match(p.name):
                    continue
                if p.suffix.lower() not in MEDIA_MIME:
                    continue
                st = p.stat()
                entries.append((st.st_mtime, st.st_size, p.name))
        except OSError as e:  # noqa: BLE001 — type name only
            sys.stderr.write(f"artifacts list failed err={type(e).__name__}\n")
            return self._json({"error": "media directory unavailable"}, 503)
        entries.sort(reverse=True)
        total = len(entries)
        page = entries[offset:offset + limit]
        images = [{"name": name, "url": "/api/media/" + name, "size": size,
                   "when": round(mtime, 3),
                   "ext": name.rsplit(".", 1)[-1].lower()}
                  for mtime, size, name in page]
        return self._json({"images": images, "count": total, "limit": limit,
                           "offset": offset,
                           "truncated": offset + len(images) < total})

    def _handle_sessions_get(self) -> None:
        """GET /api/sessions[?q=&limit=&offset=] | ?id=<sid>&format=json|md —
        the X13 read face (loopback, no bearer: same contract as every GET).
        Content
        is the chat content /api/chat/history already renders — never a
        credential slot value; summaries strip control chars. ?id= answers
        ONE export with an attachment content-type (400 bad id/format, 404
        unknown id). The list additionally carries the X12 prune VIEW (audit
        P2: a read never deletes — the view only reports state plus the
        one-shown disk advisory; the prune itself runs on the explicit
        settings-write path and once at boot)."""
        query = (urllib.parse.parse_qs(self.path.split("?", 1)[1])
                 if "?" in self.path else {})
        sid = (query.get("id") or [""])[0].strip()
        if sid:
            fmt = (query.get("format") or ["json"])[0]
            try:
                text, mime = export_session(chat_sessions_dir(), sid, fmt)
            except memforget.LedgerUnavailable:
                return self._json({"error": memforget.LEDGER_UNAVAILABLE}, 503)
            except ValueError as e:
                return self._json({"error": "validation failed",
                                   "details": [str(e)]}, 400)
            except FileNotFoundError as e:
                return self._json({"error": "not found",
                                   "details": [str(e)]}, 404)
            except OSError as e:  # noqa: BLE001 — type name only
                sys.stderr.write(f"session export failed "
                                 f"err={type(e).__name__}\n")
                return self._json({"error": "export unavailable"}, 503)
            return self._send(200, text.encode("utf-8"), mime)
        q = (query.get("q") or [""])[0]
        if len(q) > SESSIONS_Q_MAX:
            return self._json({"error": "validation failed",
                               "details": [f"q must be at most "
                                           f"{SESSIONS_Q_MAX} chars"]}, 400)
        raw_limit = (query.get("limit") or [""])[0].strip()
        if raw_limit and not (raw_limit.isascii() and raw_limit.isdigit()):
            return self._json({"error": "validation failed",
                               "details": ["limit must be a positive integer"]},
                              400)
        try:
            limit = int(raw_limit) if raw_limit else SESSION_LIST_LIMIT
        except ValueError:
            return self._json({"error": "validation failed",
                               "details": ["limit must be a positive integer"]},
                              400)
        if not 1 <= limit <= SESSION_LIST_MAX:
            return self._json({"error": "validation failed",
                               "details": [f"limit must be 1.."
                                           f"{SESSION_LIST_MAX}"]}, 400)
        raw_offset = (query.get("offset") or [""])[0].strip()
        if raw_offset and not (raw_offset.isascii() and raw_offset.isdigit()):
            return self._json({"error": "validation failed",
                               "details": ["offset must be a non-negative "
                                           "integer"]}, 400)
        try:
            offset = int(raw_offset) if raw_offset else 0
        except ValueError:
            return self._json({"error": "validation failed",
                               "details": ["offset must be a non-negative "
                                           "integer"]}, 400)
        if not 0 <= offset <= SESSION_OFFSET_MAX:
            return self._json({"error": "validation failed",
                               "details": [f"offset must be 0.."
                                           f"{SESSION_OFFSET_MAX}"]}, 400)
        try:
            payload = list_sessions(chat_sessions_dir(), q=q or None,
                                    limit=limit, offset=offset)
        except Exception as e:  # noqa: BLE001 — fail-soft, class only
            sys.stderr.write(f"session list failed err={type(e).__name__}\n")
            return self._json({"error": "sessions unavailable"}, 503)
        if q:
            # Batch 4 item 1: the SAME query at MESSAGE level across every
            # transcript and every memory slot, ranked BM25 + recency
            # (mycore.recall). Additive `messages` field — the session-level
            # contract above is untouched. recall fail-closes on an unknown
            # suppression ledger and never raises; the belt below withholds
            # rather than invents hits if it ever did.
            try:
                payload["messages"] = session_recall.recall(
                    q, directory=chat_sessions_dir(),
                    limit=SESSION_RECALL_LIMIT)
            except Exception as e:  # noqa: BLE001 — withhold, never guess
                sys.stderr.write(f"session recall failed "
                                 f"err={type(e).__name__}\n")
                payload["messages"] = {
                    "query": q, "method": "none", "fallback": True,
                    "reason": "internal_error", "hits": [], "count": 0,
                    "truncated": False, "limit": SESSION_RECALL_LIMIT,
                    "suppression": "unavailable",
                    "note": "recall unavailable; affected data withheld"}
        payload["prune"] = session_prune_view()
        return self._json(payload)

    # ------------------------------------------------------ evolution legs ---
    # ------------------------------------------------------- sniff board ---
    def _handle_sniff_post(self) -> None:
        """POST /api/sniff {action: sweep|ack|resume, signature?} — Bearer gate.
        `sweep` runs ONE read-only sweep now; `ack` marks a finding
        acknowledged in the local log; `resume` turns the board back on
        (`enabled=true, pause=false` persisted through the strict sniff
        partition gate) and then sweeps. Neither action can touch a device or
        a vehicle: mycore.sniff carries no actuation surface at all (the
        core suite asserts the absence)."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action == "resume":
            # The one-click reopen (need-A line 1): persist the switch first
            # (survives a restart), then run the wanted sweep. A write that
            # the grammar refuses is reported, never silently swallowed.
            block = dict(sniff.settings_block())
            block["enabled"] = True
            block["pause"] = False
            try:
                sniff.parse_config(block, strict_rules=False)
            except sniff.SniffError as e:
                return self._json({"error": "validation failed",
                                   "details": [f"mycore.sniff: {e}"]}, 400)
            code, body = self._apply_clean_settings(
                {"mycore": {"sniff": block}})
            if code != 200:
                return self._json(body, code)
            report = sniff.tick(force=True)
            return self._json({"ok": True, "resumed": True,
                               "sweep": report, "sniff": collect_sniff()})
        if action == "sweep":
            resume = doc.get("resume") is True
            if resume:
                block = dict(sniff.settings_block())
                block["enabled"] = True
                block["pause"] = False
                try:
                    sniff.parse_config(block, strict_rules=False)
                except sniff.SniffError as e:
                    return self._json({"error": "validation failed",
                                       "details": [f"mycore.sniff: {e}"]},
                                      400)
                code, body = self._apply_clean_settings(
                    {"mycore": {"sniff": block}})
                if code != 200:
                    return self._json(body, code)
            report = sniff.tick(force=True)
            return self._json({"ok": True, "sweep": report,
                               "sniff": collect_sniff()})
        if action == "ack":
            sig = doc.get("signature")
            if not isinstance(sig, str) or not sig or len(sig) > 64:
                return self._json({"error": "validation failed",
                                   "details": ["signature must be a non-empty "
                                               "string of at most 64 chars"]},
                                  400)
            rows = sniff.load_findings()
            if not sniff.ack_finding(rows, sig):
                return self._json({"error": "not found",
                                   "details": ["unknown finding signature"]},
                                  404)
            try:
                sniff.save_findings(rows)
            except OSError as e:  # noqa: BLE001
                return self._json(
                    {"error": f"persist failed: {type(e).__name__}"}, 500)
            return self._json({"ok": True, "sniff": collect_sniff()})
        return self._json({"error": "validation failed",
                           "details": ["action must be one of: "
                                       "sweep|ack|resume"]},
                          400)

    def _handle_profiling_post(self) -> None:
        """POST /api/profiling {action: ...} — Bearer gate.

          analyze   ONE local analysis over the session history (no tokens,
                    no network call: the module it calls has neither a model
                    client nor a transport seam — both absences are asserted
                    by the core suite)
          search    ONE outer-web accumulation pass (the feature's only
                    egress; it needs `mycore.search.enabled`, which ships
                    false)
          push      raise the L1+keen rows as SNIFF findings (the OWN
                    delivery chain speaks them; the push mode decides whether
                    they are spoken at all — it ships `passive`)
          propose   the propose-only program operations: this action RETURNS
                    proposals and writes NOTHING. The owner clicks one, and
                    the console then writes it through the strict partition
                    gate.
        """
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action == "analyze":
            report = profiling.tick(force=True)
            if report.get("skipped") == "config":
                return self._json({"error": "validation failed",
                                   "details": [str(report.get("error") or
                                                   "bad mycore.profiling")]},
                                  400)
            return self._json({"ok": True, "report": _profiling_brief(report),
                               "profiling": collect_profiling()})
        if action == "search":
            report = prosearch.tick(force=True)
            if report.get("skipped") == "config":
                return self._json({"error": "validation failed",
                                   "details": [str(report.get("error") or
                                                   "bad mycore.search")]},
                                  400)
            return self._json({"ok": True, "report": report,
                               "profiling": collect_profiling()})
        if action == "push":
            profile = profiling.load_profile()
            try:
                cfg = profiling.parse_config(profiling.settings_block())
            except profiling.ProfilingError as e:
                return self._json({"error": "validation failed",
                                   "details": [str(e)[:160]]}, 400)
            result = propush.raise_findings(
                profile, mode=cfg["push_mode"],
                muted=propush.muted_slugs(
                    proactive.safe_config(
                        (load_settings().get("mycore") or {})
                        .get("proactive"))[0]))
            return self._json({"ok": True, "report": result,
                               "profiling": collect_profiling()})
        if action == "propose":
            keyword = doc.get("keyword")
            if not isinstance(keyword, str) or not keyword.strip() \
                    or len(keyword) > 120:
                return self._json({"error": "validation failed",
                                   "details": ["keyword must be a non-empty "
                                               "string of at most 120 chars"]},
                                  400)
            url = doc.get("url")
            if url is not None and (not isinstance(url, str)
                                    or len(url) > 256):
                return self._json({"error": "validation failed",
                                   "details": ["url must be a string of at "
                                               "most 256 chars"]}, 400)
            try:
                proposals = propush.proposals_for(keyword.strip(),
                                                  url=url or "")
            except propush.PushError as e:
                return self._json({"error": "validation failed",
                                   "details": [str(e)[:160]]}, 400)
            return self._json({"ok": True, "proposals": proposals,
                               "note": "proposals only — nothing was written",
                               "profiling": collect_profiling()})
        return self._json({"error": "validation failed",
                           "details": ["action must be one of: "
                                       "analyze|search|push|propose"]}, 400)

    def _handle_profiling_forget(self) -> None:
        """POST /api/profiling/forget — Bearer WEB_TOKEN; {source_id}.

        The owner-facing forget control for a DERIVED profile item. It
        records a TOMBSTONE (D1): NOTHING is deleted — the transcript row
        stays in the session file, and the derived profile stops showing,
        injecting and re-deriving the item from the next read on (no
        restart, no tick).

        The write is gated like every other write route, and the answer
        carries the opaque id, the channel, the already flag and the honest
        D10 limits — never the token text, never a path, never a
        credential."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        source_id = doc.get("source_id")
        if not isinstance(source_id, str) or not source_id.strip():
            return self._json({"error": "validation failed",
                               "details": ["source_id is required"]}, 400)
        payload, code = apply_profiling_forget(source_id)
        if code == 200:
            sys.stderr.write("profiling forget source=%s already=%s\n"
                             % (payload.get("id"), payload.get("already")))
        return self._json(payload, code)

    def _handle_session_forget(self) -> None:
        """POST /api/sessions/forget — Bearer WEB_TOKEN; {source_id}.

        The owner-facing forget control for ONE transcript message (the
        last store a tombstone can silence). It records a TOMBSTONE (D1):
        NOTHING is deleted — the transcript file is never rewritten (D31),
        and the message leaves the search, the fold-time recall, the
        session list, the export and the owner profile at once (no restart,
        no tick).

        The SERVER resolves the source (D32): the console sends the opaque
        id, the server locates the message by digest inside the existing
        bounded scan window. An id that names nothing answers an honest
        error, never a guess.

        The write is gated like every other write route, and the answer
        carries the opaque id, the channel, the already flag and the honest
        D10 limits — never the message text, never a path, never a
        credential."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        source_id = doc.get("source_id")
        if not isinstance(source_id, str) or not source_id.strip():
            return self._json({"error": "validation failed",
                               "details": ["source_id is required"]}, 400)
        payload, code = apply_session_forget(source_id)
        if code == 200:
            sys.stderr.write("session forget source=%s already=%s\n"
                             % (payload.get("id"), payload.get("already")))
        return self._json(payload, code)

    def _handle_pipeline_post(self) -> None:
        """POST /api/pipeline {action, ...} — Bearer gate (the settings write's
        contract). The acquisition pipeline's write face:

          run                 one automatic pass (source/qualify/draft, NEVER sends)
          source.discussions  collect our own public forum threads as leads
          lead.add            {name, email, org, signal}
          lead.import         {text} — one `name <addr> | org | signal` per line
          lead.qualify        score every new lead
          lead.suppress       {email} — permanent, honored before any draft
          draft.make          draft for every qualified lead with an address
          draft.edit          {id, subject, body}
          draft.approve       {id, send?} — `send: true` approves AND sends once
          draft.reject        {id, reason?}
          draft.send          {id} — the ONLY send path (every gate re-checked)
          reply.handle        {id} — mark a triaged reply reviewed

        Sending is never implicit: `draft.send` is the only action that can put
        a message on the wire, `draft.approve` only when the caller passes
        `send: true`, and every refusal comes back as an honest reason string."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if not isinstance(action, str) or not action:
            return self._json({"error": "validation failed",
                               "details": ["action is required"]}, 400)
        try:
            settings = load_settings()
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"settings unavailable: "
                                       f"{type(e).__name__}"}, 500)
        # ONE read-modify-write at a time (auditor P2-1): the console
        # server is a ThreadingHTTPServer and the service leg is a second
        # process — the lock spans load -> mutate -> send -> save so two
        # concurrent sends can never both pass the daily-cap check.
        with pipeline.mutation_lock():
            state = pipeline.load()
            payload: dict = {}
            try:
                if action == "run":
                    payload["report"] = pipeline.auto_tick(
                        state, settings, brain=_pipeline_brain(settings))
                elif action == "source.discussions":
                    payload["report"] = pipeline.source_discussions(state)
                elif action == "lead.add":
                    lead = pipeline.add_lead(
                        state, name=doc.get("name"), email=doc.get("email"),
                        org=doc.get("org"), signal=doc.get("signal"))
                    payload["lead"] = lead
                elif action == "lead.import":
                    if not isinstance(doc.get("text"), str):
                        raise pipeline.PipelineError("text is required")
                    payload["report"] = pipeline.import_leads(state, doc["text"])
                elif action == "lead.qualify":
                    payload["qualified"] = pipeline.qualify_all(state)
                elif action == "lead.suppress":
                    payload["suppressed"] = pipeline.suppress(
                        state, doc.get("email"), note="owner decision")
                elif action == "draft.make":
                    payload["drafted"] = pipeline.draft_ready(
                        state, settings, brain=_pipeline_brain(settings))
                elif action == "draft.edit":
                    payload["draft"] = pipeline.edit_draft(
                        state, self._pipeline_id(doc), subject=doc.get("subject"),
                        body=doc.get("body"))
                elif action == "draft.approve":
                    payload["draft"] = pipeline.approve(
                        state, self._pipeline_id(doc))
                elif action == "draft.reject":
                    payload["draft"] = pipeline.reject(
                        state, self._pipeline_id(doc), reason=doc.get("reason"))
                elif action == "draft.send":
                    draft_id = self._pipeline_id(doc)
                    pipeline.require_draft(state, draft_id)   # unknown id -> 400
                    route = self._pipeline_channel(settings)
                    payload["send"] = pipeline.send_approved(
                        state, draft_id, settings, route)
                elif action == "reply.handle":
                    payload["reply"] = pipeline.handle_reply(
                        state, self._pipeline_id(doc))
                else:
                    return self._json(
                        {"error": "validation failed",
                         "details": ["unknown action"]}, 400)
            except pipeline.PipelineError as e:
                return self._json({"error": "validation failed",
                                   "details": [str(e)]}, 400)
            except OSError as e:              # unwritable state = honest 500
                return self._json(
                    {"error": f"persist failed: {type(e).__name__}"}, 500)
            try:
                pipeline.save(state)
            except OSError as e:              # noqa: BLE001
                return self._json(
                    {"error": f"persist failed: {type(e).__name__}"}, 500)
            out = {"ok": True, **payload}
            if action == "draft.approve" and doc.get("send") is True:
                route = self._pipeline_channel(settings)
                draft_id = (payload.get("draft") or {}).get("id") or ""
                out["send"] = pipeline.send_approved(state, draft_id, settings,
                                                     route)
                try:
                    pipeline.save(state)
                except OSError as e:          # noqa: BLE001
                    return self._json(
                        {"error": f"persist failed: {type(e).__name__}"}, 500)
            out["pipeline"] = collect_pipeline()
            return self._json(out)

    @staticmethod
    def _pipeline_id(doc: dict) -> str:
        """The `id` of a pipeline row, validated as the short opaque token the
        module issues (L1/D1/R1 …) — a missing or malformed id is a 400, never
        an empty-string lookup."""
        value = doc.get("id")
        if not isinstance(value, str) or not value or len(value) > 16:
            raise pipeline.PipelineError("id is required")
        return value

    @staticmethod
    def _pipeline_channel(settings: dict):
        """The email route adapter, or None when the channel module cannot be
        loaded (mycore.pipeline then refuses with an honest reason instead of
        raising). Built per call so a settings edit applies immediately."""
        try:
            from mycore import channels as _channels
            return _channels.load_channels(REPO, settings).get("email")
        except Exception:  # noqa: BLE001 — the send path reports the gap
            return None

    def _has_valid_token(self) -> bool:
        """Silent sibling of _require_token: does THIS request carry the
        right Bearer? Writes nothing, reads the slot once — used where the
        token only GRANTS A PRIVILEGE (a registry refresh, P1-5) instead of
        gating the route, so an anonymous read still gets its honest
        answer."""
        token = read_env_slot("WEB_TOKEN")
        if not token:
            return False
        auth = self.headers.get("Authorization", "")
        provided = auth[7:] if auth.startswith("Bearer ") else ""
        return bool(provided) and hmac.compare_digest(provided.encode(),
                                                       token.encode())

    def _require_token(self) -> bool:
        """Bearer WEB_TOKEN gate (same contract as the settings write). The
        token value never appears in any response, log line, or exception."""
        token = read_env_slot("WEB_TOKEN")
        if not token:
            # E2: a locked store reads as "no token" — say the ROOT cause
            # instead of "not configured" (the slot may be filled; we just
            # cannot read it). Fail-closed either way (503, no write).
            if secrets_store.state(SECRETS) == "locked":
                self._json({"error": "store locked — secrets.env is "
                                     "encrypted and the passphrase is "
                                     "unavailable"}, 503)
                return False
            self._json({"error": "WEB_TOKEN not configured in secrets.env"}, 503)
            return False
        if not self._has_valid_token():
            self._json({"error": "unauthorized"}, 401)
            return False
        return True

    def _read_json_body(self, limit: int = MAX_BODY) -> dict | None:
        """Length/JSON/dict validation with responses on failure (None = a
        response was already sent). `limit` lets a caller that expects an
        image attachment (X16: /api/chat -> CHAT_BODY_MAX) raise the body
        budget without moving any other route's cap."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json({"error": "bad content-length"}, 400)
            return None
        if length <= 0:
            self._json({"error": "empty body"}, 400)
            return None
        if length > limit:
            self._json({"error": f"body too large (max {limit} bytes)"}, 413)
            return None
        try:
            doc = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json({"error": "invalid JSON body"}, 400)
            return None
        if not isinstance(doc, dict):
            self._json({"error": "body must be a JSON object"}, 400)
            return None
        return doc

    @staticmethod
    def _repo_rel(path: object) -> str:
        p = Path(str(path))
        try:
            return p.resolve().relative_to(REPO.resolve()).as_posix()
        except (OSError, ValueError):
            return p.name

    def _handle_memory_forget(self) -> None:
        """POST /api/memory/forget — Bearer WEB_TOKEN; {slot, title}.

        The owner-facing forget control. It records a TOMBSTONE (D1):
        NOTHING is deleted — the source stays in its file and the read paths
        (the prompt injection, the memory view, the owner profile, recall,
        restores) drop it from the next request on, with no restart.

        The write is gated like every other write route, and the answer
        carries the opaque id, the channel, the already flag and the honest
        D10 limits — never the entry text, never a path, never a credential."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        if "slot" not in doc:
            return self._json({"error": "validation failed",
                               "details": ["slot is required"]}, 400)
        if "title" not in doc:
            return self._json({"error": "validation failed",
                               "details": ["title is required"]}, 400)
        slot = doc.get("slot")
        title = doc.get("title")
        if not isinstance(slot, str) or not isinstance(title, str):
            return self._json({"error": "validation failed",
                               "details": ["slot and title must be strings"]},
                              400)
        payload, code = apply_memory_forget(slot, title, doc.get("source_id"),
                                            doc.get("revision"))
        if code == 200:
            sys.stderr.write("memory forget slot=%s already=%s\n"
                             % (str(slot).strip().lower(),
                                payload.get("already")))
        return self._json(payload, code)

    def _handle_learn(self) -> None:
        """Console leg of /learn: same gate (lint + skill_route pre-screen),
        same artifact rules. Shape errors answer 400 before any write; lint
        rejects answer 400 with rule ids and write nothing."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        kind = doc.get("kind")
        if kind == "memory":
            text = doc.get("text")
            if not isinstance(text, str) or not text.strip():
                return self._json({"error": "validation failed",
                                   "details": ["text is required (kind=memory)"]}, 400)
            res = evolution.learn_memory(text)
        elif kind == "skill":
            fields = {k: doc.get(k) for k in ("name", "description", "body")}
            bad = [k for k, v in fields.items()
                   if not isinstance(v, str) or not v.strip()]
            if bad:
                return self._json({"error": "validation failed",
                                   "details": ["missing or empty: "
                                               + ", ".join(sorted(bad))]}, 400)
            res = evolution.learn_skill(fields["name"].strip(),
                                        fields["description"].strip(),
                                        fields["body"].strip())
        else:
            return self._json({"error": "validation failed",
                               "details": ["kind must be 'skill' or 'memory'"]}, 400)
        if not res.ok:
            if "source-suppressed" in res.errors:
                # The suppression ledger refused this source (D5). This is
                # NOT a lint failure — the text is fine, it is simply
                # suppressed. Say so honestly instead of blaming the lint.
                sys.stderr.write("evolution learn refused kind=memory "
                                 "rule=source-suppressed\n")
                return self._json({"error": "source suppressed",
                                   "details": res.errors,
                                   "prescreen": res.prescreen}, 409)
            sys.stderr.write(f"evolution learn rejected kind={kind} "
                             f"rules={','.join(res.errors)}\n")
            return self._json({"error": "lint rejected",
                               "details": res.errors}, 400)
        sys.stderr.write(f"evolution learn kind={kind} "
                         f"path={self._repo_rel(res.path)}\n")
        return self._json({"ok": True, "kind": kind,
                           "path": self._repo_rel(res.path),
                           "prescreen": res.prescreen})

    def _handle_evolution(self) -> None:
        """Console leg of /reflect (explicit trigger; the window key is
        marked done exactly like the cron leg)."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        if doc.get("action", "reflect") != "reflect":
            return self._json({"error": "validation failed",
                               "details": ["action must be 'reflect'"]}, 400)
        period = doc.get("period", "daily")
        if period not in evolution.PERIODS:
            return self._json({"error": "validation failed",
                               "details": ["period must be one of: "
                                           + ",".join(evolution.PERIODS)]}, 400)
        try:
            res = evolution.reflect(period)
        except (OSError, ValueError) as e:
            sys.stderr.write(f"evolution reflect failed period={period} "
                             f"err={type(e).__name__}\n")
            return self._json({"error": "reflect failed"}, 500)
        sys.stderr.write(f"evolution reflect period={period} "
                         f"created={int(res.created)} "
                         f"path={self._repo_rel(res.path)}\n")
        return self._json({"ok": True, "period": period,
                           "created": res.created,
                           "path": self._repo_rel(res.path),
                           "facts": {"skills": len(res.facts.get("skills") or []),
                                     "entries": sum((res.facts.get("entries")
                                                     or {}).values()),
                                     "commits": (res.facts.get("git") or {}) \
                                         .get("count")}})

    # ---------------------------------------------------------- console chat -
    def _console_fleet_report(self, fleets: list) -> None:
        """Write the Stream-visible fleet log row and fire its opt-in hook.
        A reporting failure never changes the streamed model reply."""
        try:
            clones = sum(len(f.get("clones") or []) for f in fleets)
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            with MYCORE_SERVICE_LOG.open("a", encoding="utf-8") as fh:
                fh.write(f"{stamp} FLEET fleets={len(fleets)} clones={clones} "
                         "origin=console\n")
        except OSError:
            pass
        try:
            hooks.fire("fleet", repo=REPO, log=lambda *_: None)
        except Exception:  # noqa: BLE001 — reporting never breaks the reply
            pass

    def _sse_start(self) -> None:
        """Switch the response into an SSE stream (HTTP/1.0 handler: no
        Content-Length, so the browser reader runs until close_connection).
        Called only after validation has passed — 401/400 stay plain JSON."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _sse(self, event: str, data: dict) -> bool:
        """Write one SSE frame. False = the client went away (stop the turn
        observer cleanly; the model call itself still finishes server-side)."""
        frame = (f"event: {event}\n"
                 f"data: {json.dumps(data, ensure_ascii=False)}\n\n")
        try:
            self.wfile.write(frame.encode("utf-8"))
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def _handle_away_state(self) -> None:
        """GET /api/away — the read face (car V-4).

        Tokenless, and deliberately blind: counts and one audience word, the
        same shape `/api/status` and `/api/control` answer with. A client id
        names a browser window, an event key names a turn and a row names a
        plan — none of those leave the files they live in."""
        try:
            cfg, cfg_err = away_settings()
            facts = away_mod.summary()
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"away state failed err={type(e).__name__}\n")
            return self._json({"enabled": False, "audience": "away"})
        return self._json({"enabled": cfg["enabled"],
                           "config_error": cfg_err or None,
                           "audience": facts["audience"],
                           "clients": facts["clients"],
                           "events": facts["events"],
                           "sent_last_hour": facts["sent_last_hour"]})

    def _handle_ladder_state(self) -> None:
        """GET /api/ladder — the read face (car V-1).

        Tokenless, and read-only by construction: the console cannot write the
        ledger, only the agent's own `ladder` tool can. What leaves the file is
        per-step counts (with `rate: null` where nothing was ever measured), a
        `blocked` code for a step this build has no executor for, and up to
        eight task names with their numbers. No paths, no reasons text, no
        environment."""
        try:
            cfg, cfg_err = ladder_mod.live_settings()
            facts = ladder_mod.summary(ladder_mod.load())
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"ladder state failed err={type(e).__name__}\n")
            return self._json({"enabled": False, "tiers": [], "tasks": 0,
                               "reused": 0, "top": []})
        return self._json({"enabled": cfg["enabled"],
                           "config_error": cfg_err or None,
                           "tiers": facts["tiers"],
                           "tasks": facts["tasks"],
                           "reused": facts["reused"],
                           "top": facts["top"]})

    # ------------------------------------------- car V-3: model router ---
    def _handle_route_state(self) -> None:
        """GET /api/route — the read face (car V-3).

        Tokenless and read-only by construction: the console cannot route a
        turn and cannot write the ledger, so every number here was produced by
        a real turn. What leaves the file is per-slot counts, per-shape counts
        (a shape is four characters, never the owner's words), the honest
        `saved` answer — which is `None` with the reason `unmeasured`, because
        what the capable model WOULD have spent is not a fact this machine
        holds — and whether the router can do anything at all (`armed`)."""
        try:
            cfg, cfg_err = route_mod.live_settings()
            facts = route_mod.summary(route_mod.load(), cfg)
            if cfg_err:
                facts["config_error"] = cfg_err
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"route state failed err={type(e).__name__}\n")
            return self._json({"enabled": True, "armed": False,
                               "why": "no-cheaper-model", "slots": [],
                               "shapes": 0, "moved": 0,
                               "saved": {"tokens": None, "money": None,
                                          "why": "unmeasured"},
                               "top": []})
        return self._json(facts)

    def _handle_eyes_state(self) -> None:
        """GET /api/eyes — the read face (car V-7a).

        Answers capability only: platform, backend, available, and whether the
        switch is on. Never a window title, never an element name, never a
        count of what was seen — the console shows what the eyes could do, and
        a caller that wants a screen asks the tool (behind the switch)."""
        try:
            facts = eyes_mod.probe()
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"eyes probe failed err={type(e).__name__}\n")
            facts = {"enabled": False, "platform": "unknown", "backend": "",
                     "available": False,
                     "why": "the eyes could not report their own state",
                     "max_elements": eyes_mod.MAX_ELEMENTS,
                     "default_limit": eyes_mod.DEFAULT_LIMIT}
        return self._json(facts)

    # ---------------------------------------------------- AI wallet (AIPAY) ---
    def _handle_computer_screenshots(self, name: str | None = None) -> None:
        """GET /api/computer/screenshots[/name] (Bearer) — local shot list/PNG."""
        if not self._require_token():
            return
        try:
            from mycore import desktop_input as _di
        except Exception:  # noqa: BLE001
            return self._json({"error": "desktop input unavailable"}, 503)
        if name is None:
            return self._json({"shots": _di.list_shots(20)})
        try:
            p = _di.resolve_shot(name)
            data = p.read_bytes()
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "InputError":
                return self._json({"error": str(e)}, 404)
            return self._json({"error": "screenshot unavailable"}, 404)
        self._send(200, data, "image/png")

    def _handle_computer_ocr(self) -> None:
        """POST /api/computer/ocr (Bearer) — optional local tesseract read."""
        if not self._require_token():
            return
        doc = self._read_json_body(64 * 1024)
        if doc is None:
            return
        try:
            from mycore import desktop_input as _di
        except Exception:  # noqa: BLE001
            return self._json({"error": "desktop input unavailable"}, 503)
        name = doc.get("name")
        lang = str(doc.get("lang") or "auto").strip() or "auto"
        try:
            path = _di.resolve_shot(name) if name else None
            if lang == "auto":
                from mycore import screensense as _ss
                res = _ss.ocr_auto(path)
            else:
                res = _di.ocr(path, lang=lang)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "InputError":
                return self._json({"error": str(e)}, 400)
            return self._json({"error": "OCR failed"}, 500)
        return self._json({"ok": True, **res})

    def _handle_computer_see(self) -> None:
        """POST /api/computer/see (Bearer) — one vision description turn."""
        if not self._require_token():
            return
        doc = self._read_json_body(64 * 1024)
        if doc is None:
            return
        name = doc.get("name")
        question = doc.get("question")
        if question is not None and not isinstance(question, str):
            return self._json({"error": "question must be text"}, 400)
        if isinstance(question, str) and len(question) > 500:
            return self._json({"error": "question is too long"}, 400)
        try:
            from mycore import desktop_input as _di
            from mycore import screensense as _ss
            path = _di.resolve_shot(name) if name else None
            res = _ss.describe(path, question=question or None)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "InputError":
                return self._json({"error": str(e)}, 400)
            sys.stderr.write(f"computer see failed err={type(e).__name__}\n")
            return self._json({"error": "vision request failed"}, 502)
        return self._json({"ok": True, **res})

    def _handle_computer_narrate(self) -> None:
        """POST /api/computer/narrate (Bearer) — speak a short test phrase."""
        if not self._require_token():
            return
        doc = self._read_json_body(8 * 1024)
        if doc is None:
            return
        text = doc.get("text")
        if text is None:
            text = "This is AiDog speaking on this computer."
        if not isinstance(text, str) or not text.strip() or len(text) > 300:
            return self._json({"error": "text must be 1..300 characters"}, 400)
        try:
            from mycore import desktop_input as _di
            res = _di.speak(text.strip())
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "InputError":
                return self._json({"error": str(e)}, 400)
            sys.stderr.write(f"computer narrate failed err={type(e).__name__}\n")
            return self._json({"error": "speech failed"}, 500)
        return self._json({"ok": True, **res})

    def _handle_wallet_policy_state(self) -> None:
        """GET /api/wallet — P4 owner policy matrix + pending approvals."""
        try:
            from mycore import walletpolicy
            doc = walletpolicy.summary()
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"wallet policy read failed err={type(e).__name__}\n")
            return self._json({"error": "wallet policy unavailable"}, 503)
        return self._json({"ok": True, **doc})

    def _handle_wallet_policy_write(self) -> None:
        """POST /api/wallet/policy (Bearer) — two-step policy edits."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        try:
            from mycore import walletpolicy
            if action == "propose":
                patch = doc.get("patch")
                if not isinstance(patch, dict):
                    return self._json({"error": "invalid patch",
                                       "details": ["patch must be an object"]}, 400)
                res = walletpolicy.propose_change(patch, actor="console")
            elif action == "confirm":
                res = walletpolicy.confirm_change(doc.get("challenge_id"),
                                                  actor="console")
            elif action == "cancel":
                res = walletpolicy.cancel_change(doc.get("challenge_id"),
                                                 actor="console")
            else:
                return self._json(
                    {"error": "invalid action",
                     "details": ["action must be one of propose|confirm|cancel"]},
                    400)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "PolicyError":
                return self._json({"error": str(e)}, 400)
            sys.stderr.write(f"wallet policy write failed err={type(e).__name__}\n")
            return self._json({"error": "wallet policy write failed"}, 503)
        if not res.get("ok"):
            err = str(res.get("error") or "refused")
            code = 409 if "already used" in err else (
                404 if "unknown" in err else 400)
            return self._json({"error": err}, code)
        out = dict(res)
        if isinstance(out.get("policy"), dict):
            out.pop("policy", None)
        return self._json(out)

    def _handle_wallet_approval_decide(self, wa_id: str) -> None:
        """POST /api/wallet/approvals/<wa_id> (Bearer) — owner console decision."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action not in ("approve", "reject"):
            return self._json({"error": "invalid action",
                               "details": ["action must be approve|reject"]}, 400)
        try:
            from mycore import walletpolicy
            res = walletpolicy.console_decide(
                urllib.parse.unquote(wa_id), action, actor="console")
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"wallet approval failed err={type(e).__name__}\n")
            return self._json({"error": "wallet approval failed"}, 503)
        if not res.get("ok"):
            return self._json({"error": str(res.get("error") or "refused")},
                              int(res.get("code") or 409))
        return self._json(res)

    def _handle_aipay_state(self) -> None:
        """GET /api/aipay and POST /api/aipay/refresh (Bearer WEB_TOKEN).

        Read-only: probes the local AIPAY runtime, the signed-policy state and
        the TokensHubs balance, then returns the cached attempt/receipt facts.
        Slot names and presence only; never a key, passphrase, checkout URL,
        approval token or raw provider body. Fail-soft: 503 with an exception
        class name, never a stack trace."""
        if not self._require_token():
            return
        try:
            doc = aipay_mod.collect_status(load_settings())
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"aipay status failed err={type(e).__name__}\n")
            return self._json({"ok": False, "error": "aipay status unavailable",
                               "reason": type(e).__name__}, 503)
        return self._json(doc)

    def _handle_aipay_topup(self) -> None:
        """POST /api/aipay/topup (Bearer) — one bounded tick now.

        Still bound by the signed AIPAY capability, low-water line, daily and
        monthly caps and the held/safety rules; a button is not an approval."""
        if not self._require_token():
            return
        try:
            res = aipay_mod.run_topup(load_settings())
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"aipay topup failed err={type(e).__name__}\n")
            return self._json({"ok": False, "error": "aipay top-up unavailable",
                               "reason": type(e).__name__}, 503)
        sys.stderr.write("aipay topup action=" + str(res.get("action") or "?")[:32]
                         + " reason=" + str(res.get("reason") or "")[:48] + "\n")
        return self._json(res)

    def _handle_aipay_receiving_apply(self) -> None:
        """POST /api/aipay/receiving/apply (Bearer) — write the local AIPAY
        merchant profile from SAVED settings. No funds move and no callback
        is registered."""
        if not self._require_token():
            return
        try:
            res = aipay_mod.apply_receiving(load_settings())
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"aipay receiving apply failed err={type(e).__name__}\n")
            return self._json({"ok": False, "reason": "unavailable"}, 503)
        sys.stderr.write("aipay receiving apply ok=" + str(bool(res.get("ok")))[:5]
                         + " reason=" + str(res.get("reason") or "")[:48] + "\n")
        return self._json(res, 200 if res.get("ok") else 400)

    def _handle_aipay_cancel(self) -> None:
        """POST /api/aipay/attempt/cancel (Bearer) — cancel only an unpaid
        order the provider still reports pending; never a possibly-paid one."""
        if not self._require_token():
            return
        try:
            res = aipay_mod.cancel_attempt()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"aipay cancel failed err={type(e).__name__}\n")
            return self._json({"ok": False, "reason": "unavailable"}, 503)
        sys.stderr.write("aipay cancel ok=" + str(bool(res.get("ok")))[:5]
                         + " reason=" + str(res.get("reason") or "")[:48] + "\n")
        return self._json(res, 200 if res.get("ok") else 409)

    def _handle_aipay_subwallet_import(self) -> None:
        """POST /api/aipay/subwallet/import (Bearer) {package, passphrase}.

        Both values are write-only: the package JSON is validated/written to a
        0600 temp file for the local runtime and removed; the passphrase goes
        to the child environment and then the write-only secret slot. Neither
        is echoed, logged, or returned."""
        if not self._require_token():
            return
        doc = self._read_json_body(limit=131072)
        if doc is None:
            return
        package = doc.get("package")
        passphrase = doc.get("passphrase")
        try:
            aipay_mod.validate_import_package(package, passphrase)
        except aipay_mod.AipayError as e:
            sys.stderr.write("aipay import rejected reason=" + e.code + "\n")
            return self._json({"ok": False, "reason": e.code}, 400)
        try:
            write_env_slot(aipay_mod.PASSPHRASE_SLOT, str(passphrase))
        except Exception:  # noqa: BLE001 -- never echo the passphrase
            sys.stderr.write("aipay import passphrase store failed\n")
            return self._json({"ok": False, "reason": "passphrase_save_failed"}, 409)
        try:
            res = aipay_mod.import_subwallet(package, passphrase)
        except aipay_mod.AipayError as e:
            sys.stderr.write("aipay import failed reason=" + e.code + "\n")
            return self._json({"ok": False, "reason": e.code}, 400)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("aipay import failed err=" + type(e).__name__ + "\n")
            return self._json({"ok": False, "reason": "import_failed"}, 500)
        sub = res.get("subwallet") if isinstance(res, dict) else None
        sys.stderr.write("aipay subwallet imported passphrase_saved=1\n")
        return self._json({"ok": True, "imported": True,
                           "passphrase_saved": True,
                           "subwallet": sub if isinstance(sub, dict) else None})

    def _handle_aipay_cloud_webhook(self) -> None:
        """POST /api/aipay/cloud/webhook (Bearer): configure the hosted
        merchant callback URL for SAVED settings and run AIPAY's signed
        self-test. The returned document carries the diagnostic and whether a
        write-only signing secret was stored; never the secret or API key."""
        if not self._require_token():
            return
        def store_secret(value: str) -> None:
            write_env_slot(aipay_mod.WEBHOOK_SECRET_SLOT, str(value))
        try:
            res = aipay_mod.configure_cloud_webhook(
                load_settings(), store_secret=store_secret,
                state_dir=mycore_state_dir())
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("aipay cloud webhook failed err=" + type(e).__name__ + "\n")
            return self._json({"ok": False, "reason": "unavailable"}, 503)
        sys.stderr.write("aipay cloud webhook ok=" + str(bool(res.get("ok")))[:5]
                         + " reason=" + str(res.get("reason") or "")[:48]
                         + " secret_saved=" + str(bool(res.get("secret_saved")))[:5] + "\n")
        return self._json(res)

    def _handle_aipay_webhook(self) -> None:
        """POST /api/aipay/webhook — AIPAY signed callback receiver.

        No Bearer token: authentication is the HMAC-SHA256 signature over the
        raw body with AIPAY_WEBHOOK_SECRET (fail-closed when that slot is
        unset). Reachable through an owner-run HTTPS tunnel. Never logs the
        body, signature, secret or payload contents."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except (TypeError, ValueError):
            return self._json({"ok": False, "error": "bad_length"}, 400)
        if length <= 0:
            return self._json({"ok": False, "error": "empty_body"}, 400)
        if length > aipay_mod.WEBHOOK_BODY_MAX:
            return self._json({"ok": False, "error": "body_size"}, 413)
        try:
            raw = self.rfile.read(length)
        except OSError:
            return self._json({"ok": False, "error": "bad_body"}, 400)
        if len(raw) != length:
            return self._json({"ok": False, "error": "bad_body"}, 400)
        hdrs = {str(k).lower(): str(v) for k, v in self.headers.items()}
        try:
            secret = read_env_slot(aipay_mod.WEBHOOK_SECRET_SLOT) or ""
            status, body = aipay_mod.receive_webhook(
                raw, hdrs, secret=secret, state_dir=mycore_state_dir())
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("aipay webhook failed err=" + type(e).__name__ + "\n")
            return self._json({"ok": False, "error": "unavailable"}, 500)
        sys.stderr.write("aipay webhook status=" + str(int(status)) + "\n")
        return self._json(body, int(status))

    def _handle_aipay_resume(self) -> None:
        """POST /api/aipay/safety/resume (Bearer) {confirm:"checked"}.

        Clearing a safety hold is an explicit owner act. The held attempt is
        kept: the next tick resumes verification/idempotent replay, never a
        second order."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        try:
            res = aipay_mod.clear_hold(confirm=doc.get("confirm"))
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"aipay resume failed err={type(e).__name__}\n")
            return self._json({"ok": False, "reason": "unavailable"}, 503)
        sys.stderr.write("aipay resume ok=" + str(bool(res.get("ok")))[:5]
                         + " reason=" + str(res.get("reason") or "")[:48] + "\n")
        return self._json(res, 200 if res.get("ok") else 400)

    def _handle_home_state(self) -> None:
        """GET /api/home — the read face (car HOME-1).

        One on-demand read of the owner's Home Assistant, bounded and
        attribute-free: entity id, display name, state, unit and when it last
        changed. The token rides one request header inside `mycore.home` and is
        never part of this answer; a failure names its CLASS (unauth /
        unreachable / unknown), never a URL with a query or a credential."""
        try:
            model = home_mod.read_states()
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"home read failed err={type(e).__name__}\n")
            model = {"enabled": False, "state": "unknown", "missing": [],
                     "entities": [], "count": None, "truncated": False,
                     "max_entities": home_mod.DEFAULT_MAX, "reason":
                     "the house could not report its own state",
                     "base_url": "", "sense_urls": []}
        # A drift hint is a READ of the SENSE board's config, never a write to
        # it: if the two forms point at different hubs, the card says so
        # instead of letting a person wonder which one is live.
        try:
            model["sense_urls"] = home_mod.other_urls()
        except Exception:  # noqa: BLE001 — a hint is never worth a 500
            model["sense_urls"] = []
        return self._json(model)

    def _handle_home_plans(self) -> None:
        """GET /api/home/plans — the asks waiting for the owner (car HOME-3).

        Read, no token (same contract as every GET): entity id, the action,
        the status and the two states the house reported. No address, no
        token, no request body. Fail-soft: an unavailable store answers 503
        {error}, never a 500 — a console that cannot list the queue must still
        paint the rest of the card."""
        try:
            from mycore import homeact as _homeact
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"home plans import failed err={type(e).__name__}\n")
            return self._json({"error": "request store unavailable"}, 503)
        try:
            rows = _homeact.summarize()
        except Exception as e:  # noqa: BLE001 — store trouble = honest 503
            sys.stderr.write(f"home plans list failed err={type(e).__name__}\n")
            return self._json({"error": "request store unavailable"}, 503)
        return self._json({"plans": rows, "ttl_sec": _homeact.TTL_S,
                           "max_pending": _homeact.MAX_PENDING,
                           "domains": list(_homeact.DOMAINS),
                           "services": list(_homeact.SERVICES)})

    def _handle_home_plan_decide(self, plan_id: str) -> None:
        """POST /api/home/plans/<id> — THE approval surface (car HOME-3).

        Bearer WEB_TOKEN first (the model has no token and therefore no
        approve path), then {action: approve|reject}. Approve decides AND
        executes in one gesture, because "do it" that only marks a plan
        approved would leave the owner with a second button to press. The
        execution is fail-closed in `mycore.homeact.execute` (approved → not
        expired → settings → re-read what the house is doing → POST → read
        back), so this handler never sends a service call of its own.

        The answer carries the plan row and the house's own result word; a
        refused/expired/stale outcome is still HTTP 200, because the request
        was served — the HOUSE said no, and the word says which of the eight
        it was. Unknown id 404, an already-decided plan 409."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if not isinstance(action, str) or action not in ("approve", "reject"):
            return self._json(
                {"error": "invalid action",
                 "details": ["action must be one of approve|reject"]}, 400)
        pid = str(urllib.parse.unquote(plan_id) or "").strip()
        if not pid:
            return self._json({"error": "not found"}, 404)
        try:
            from mycore import homeact as _homeact
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"home plan decide import failed "
                             f"err={type(e).__name__}\n")
            return self._json({"error": "request store unavailable"}, 503)
        plan = _homeact.get_plan(pid)
        if plan is None:
            return self._json({"error": "unknown request id"}, 404)
        if plan.get("status") != _homeact.PENDING:
            return self._json(
                {"error": f"that request is {plan.get('status')}, not waiting"},
                409)
        decided, err = _homeact.decide(pid, action)
        if decided is None:
            return self._json({"error": err or "decision failed"}, 409)
        if action == "reject":
            return self._json({"ok": True, "plan_id": pid,
                               "status": "rejected",
                               "plan": _homeact.row(decided)})
        try:
            result, err = _homeact.execute(pid)
        except Exception as e:  # noqa: BLE001 — never a 500 at the owner
            sys.stderr.write(f"home plan execute failed "
                             f"err={type(e).__name__}\n")
            return self._json({"error": "the action could not be carried out",
                               "plan_id": pid}, 502)
        if result is None:
            return self._json({"error": err or "unknown request id"}, 404)
        row = _homeact.get_plan(pid)
        return self._json({"ok": result.get("state") == "ok", "plan_id": pid,
                           "status": (row or {}).get("status"),
                           "plan": _homeact.row(row or {}),
                           "result": result})

    def _handle_desk_state(self) -> None:
        """GET /api/desk — P0 desk capabilities (measured, tokenless read)."""
        try:
            from mycore import docgen, media, printjob
            docs = docgen.detect()
            med = media.detect()
            printers = printjob.list_printers()
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"desk read failed err={type(e).__name__}\n")
            return self._json({"error": "desk capabilities unavailable"}, 503)
        outputs = []
        try:
            from mycore import verifier as _vr
            for r in _vr.load_outputs()[:10]:
                outputs.append({"name": Path(str(r.get("path") or "")).name,
                                "kind": str(r.get("kind") or ""),
                                "bytes": int(r.get("bytes") or 0),
                                "ts": r.get("ts")})
        except Exception:  # noqa: BLE001 — ledger is optional
            outputs = []
        return self._json({
            "documents": docs,
            "media": med,
            "printers": printers,
            "print_waiting": len([x for x in printjob.summarize(50)
                                  if x.get("status") == "pending"]),
            "outputs": outputs,
        })

    def _handle_desk_plans(self) -> None:
        """GET /api/desk/plans — print requests waiting for the owner."""
        try:
            from mycore import printjob
            rows = printjob.summarize()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"desk plans read failed err={type(e).__name__}\n")
            return self._json({"error": "print request store unavailable"}, 503)
        safe = []
        for r in rows:
            item = dict(r)
            item.pop("path", None)
            safe.append(item)
        return self._json({"plans": safe, "ttl_sec": printjob.TTL_S,
                           "max_pending": printjob.MAX_PENDING,
                           "read_only": True})

    def _handle_desk_plan_decide(self, plan_id: str) -> None:
        """POST /api/desk/plans/<id> — the owner's print decision (Bearer)."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if not isinstance(action, str) or action not in ("approve", "reject"):
            return self._json(
                {"error": "invalid action",
                 "details": ["action must be one of approve|reject"]}, 400)
        pid = str(urllib.parse.unquote(plan_id) or "").strip()
        if not pid:
            return self._json({"error": "not found"}, 404)
        try:
            from mycore import printjob
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"desk decide import failed err={type(e).__name__}\n")
            return self._json({"error": "print request store unavailable"}, 503)
        plan = printjob.get_plan(pid)
        if plan is None:
            return self._json({"error": "unknown request id"}, 404)
        if plan.get("status") != printjob.PENDING:
            return self._json(
                {"error": f"that request is {plan.get('status')}, not waiting"},
                409)
        decided, err = printjob.decide(pid, action)
        if decided is None:
            return self._json({"error": err or "decision failed"}, 409)
        if action == "reject":
            return self._json({"ok": True, "plan_id": pid,
                               "status": "rejected",
                               "plan": printjob.row(decided)})
        try:
            result, err = printjob.execute(
                pid, roots=(str(REPO.resolve()), str(MYCORE_STATE_DIR.resolve()),
                            str(Path(tempfile.gettempdir()).resolve())))
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"desk print failed err={type(e).__name__}\n")
            return self._json({"error": "the print request could not be carried out",
                               "plan_id": pid}, 502)
        if result is None:
            return self._json({"error": err or "unknown request id"}, 404)
        row = printjob.get_plan(pid)
        return self._json({"ok": result.get("state") == "ok",
                           "plan_id": pid,
                           "status": (row or {}).get("status"),
                           "plan": printjob.row(row or {}),
                           "result": result})

    def _handle_desk_generate(self) -> None:
        """POST /api/desk/generate — Bearer-gated document/media generation."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        kind = str(doc.get("kind") or "").strip().lower()
        if kind not in ("pdf", "html", "md", "csv", "xlsx", "chart",
                        "report", "video"):
            return self._json(
                {"error": "invalid kind",
                 "details": ["kind must be one of pdf|html|md|csv|xlsx|"
                             "chart|report|video"]}, 400)
        out_dir = (MYCORE_STATE_DIR / "desk" / "outputs").resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        default_name = {"pdf": "report.pdf", "html": "report.html",
                        "md": "report.md", "csv": "data.csv",
                        "xlsx": "data.xlsx", "chart": "chart.svg",
                        "report": "report.pdf", "video": "video.mp4"}[kind]
        raw_name = str(doc.get("filename") or default_name)
        safe_name = "".join(c for c in raw_name
                            if c.isalnum() or c in "._-")[:120] or default_name
        if not safe_name.lower().endswith("." + default_name.rsplit(".", 1)[1]):
            safe_name = default_name
        out = (out_dir / safe_name).resolve()
        if out_dir not in out.parents:
            return self._json({"error": "invalid filename"}, 400)
        try:
            from mycore import docgen, media, tools, verifier
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"desk unavailable ({type(e).__name__})"},
                              503)
        try:
            if kind == "report":
                res = docgen.make_report(
                    out, title=str(doc.get("title") or "Report"),
                    content=str(doc.get("content") or ""),
                    rows=doc.get("rows"), chart=doc.get("chart")
                    if isinstance(doc.get("chart"), dict) else None,
                    lang=str(doc.get("lang") or "en"))
            elif kind == "chart":
                res = docgen.make_chart(
                    str(doc.get("chart_kind") or "bar"),
                    doc.get("labels") or [], doc.get("values") or [], out,
                    title=str(doc.get("title") or ""))
            elif kind == "video":
                roots = (str(REPO.resolve()), str(MYCORE_STATE_DIR.resolve()),
                         str(Path(tempfile.gettempdir()).resolve()))
                imgs = [str(tools.resolve_inside(str(x), roots))
                        for x in (doc.get("images") or [])]
                audio = doc.get("audio")
                if audio:
                    audio = str(tools.resolve_inside(str(audio), roots))
                subs = doc.get("subtitles")
                if subs:
                    subs = str(tools.resolve_inside(str(subs), roots))
                res = media.make_video(
                    imgs, out, audio=audio, subtitles=subs,
                    narration_text=doc.get("narration_text"),
                    lang=str(doc.get("lang") or "en"),
                    seconds_per_image=doc.get("seconds_per_image") or 3.0)
            else:
                res = docgen.make_document(
                    kind, out, title=str(doc.get("title") or "Report"),
                    content=str(doc.get("content") or ""),
                    rows=doc.get("rows"), sheets=doc.get("sheets"),
                    labels=doc.get("labels"), values=doc.get("values"),
                    chart_kind=str(doc.get("chart_kind") or "bar"),
                    lang=str(doc.get("lang") or "en"),
                    renderer=doc.get("renderer"))
        except tools.ToolError as e:
            return self._json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001 — module refusals carry sentences
            if type(e).__name__ in ("DocError", "MediaError"):
                return self._json({"error": str(e)}, 400)
            sys.stderr.write(f"desk generate failed err={type(e).__name__}\n")
            return self._json({"error": "generation failed"}, 500)
        verifier.record_output(res["path"], res["format"],
                               source="desk_http", meta=res)
        check = verifier.verify(res["path"], {"kind": res["format"]})
        out_doc = dict(res)
        out_doc["verified"] = check["ok"]
        out_doc.pop("path", None)
        out_doc["output_name"] = Path(res["path"]).name
        if not check["ok"]:
            return self._json({"error": "generated file failed verification",
                               "failures": check["failures"]}, 500)
        return self._json({"ok": True, "name": out_doc["output_name"],
                           **{k: v for k, v in out_doc.items()
                              if k != "output_name"}})

    def _handle_desk_upload(self) -> None:
        """POST /api/desk/upload — Bearer + confirm: attach a local file to a
        file input in the open headless browser (owner console only; no model
        tool reaches this)."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        if doc.get("confirm") is not True:
            return self._json(
                {"error": "confirmation required",
                 "details": ["set confirm: true to upload a local file"]}, 400)
        ref = str(doc.get("ref") or "")
        path = str(doc.get("path") or "")
        try:
            from mycore import browser
            roots = (str(REPO.resolve()), str(MYCORE_STATE_DIR.resolve()),
                     str(Path(tempfile.gettempdir()).resolve()))
            msg = browser.upload_file(ref, path, roots=roots, confirm=True)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "ToolError":
                return self._json({"error": str(e)}, 400)
            sys.stderr.write(f"desk upload failed err={type(e).__name__}\n")
            return self._json({"error": "upload failed"}, 500)
        return self._json({"ok": True, "detail": msg})

    def _handle_studio_file(self) -> None:
        """GET /api/studio/file?path=<relative> -- one text file, one read.

        A preview that renders a file it did not read is a screenshot; a preview
        that renders a file the browser asked for is a file-open API. The
        difference is entirely in the guard and in what the answer admits: this
        one says how big the file is, how much of it was shown, and whether the
        rest was cut.
        """
        if not self._require_token():
            return
        raw = ""
        if "?" in self.path:
            raw = (urllib.parse.parse_qs(self.path.split("?", 1)[1])
                   .get("path") or [""])[0]
        roots = [Path(REPO)]
        try:
            roots.append(Path(MYCORE_STATE_DIR))
        except Exception:  # noqa: BLE001 - a missing profile dir is not a 500
            pass
        try:
            facts = filepeek_mod.peek(raw, roots)
        except filepeek_mod.PeekError as e:
            return self._json(e.payload(), e.status)
        except Exception as e:  # noqa: BLE001 - a read face never 500s
            sys.stderr.write(f"studio file read failed err={type(e).__name__}\n")
            return self._json({"error": "the file could not be read",
                               "code": "not-readable"}, 503)
        return self._json(facts)

    def _handle_routines_state(self):
        """GET /api/routines — the read face (car V-5).

        Names, sizes and the command; never a keystroke, never a value (a
        routine has no values by construction — it presses controls)."""
        try:
            facts = routine_mod.catalog()
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"routines read failed err={type(e).__name__}\n")
            facts = {"routines": [], "journal": 0,
                     "max_steps": routine_mod.MAX_STEPS, "read_only": True,
                     "why": "the routines could not report their own state"}
        return self._json(facts)

    # ------------------------------------------ car V-2: approval broker ---
    def _broker_state(self) -> dict:
        """The read model both the route and the gate builders share."""
        try:
            cfg, cfg_err = broker_mod.live_settings()
        except Exception:  # noqa: BLE001 — a missing module is not a 500
            cfg, cfg_err = dict(broker_mod.DEFAULTS), "settings unreadable"
        try:
            facts = broker_mod.summary(block=cfg)
        except Exception as e:  # noqa: BLE001 — a read face never 500s
            sys.stderr.write(f"broker summary failed err={type(e).__name__}\n")
            facts = {"enabled": bool(cfg.get("enabled")),
                     "gate": str(cfg.get("gate")), "ttl_sec": 0,
                     "counts": {"rows": 0, "valid": 0, "invalid": 0,
                                "pending": 0, "approved": 0, "consumed": 0},
                     "pending": [], "waiting": 0}
        facts["config_error"] = cfg_err or None
        return facts

    def _handle_broker_state(self) -> None:
        """GET /api/broker — the read face (car V-2).

        Tokenless and read-only, like the other state reads: who is waiting
        for a signature, for which plan, with a digest PREFIX (never the full
        digest), an expiry countdown, and the command a person types. There is
        no route that decides: `POST /api/broker` answers 404/405 by
        construction, so a page cannot approve anything and neither can the
        model."""
        return self._json(self._broker_state())

    def _broker_gate(self, kind: str, ref: str, digest: str,
                     summary: str) -> "bool | None":
        """Consume a signature for this exact ask, or answer 409 asking for
        one. `None` == the caller may proceed.

        The shape of the 409 is the product decision: it names the request id,
        the digest prefix and the ONE command, because "needs approval" with
        no road is the dead end car HUB-16 spent a release removing."""
        try:
            cfg, _err = broker_mod.live_settings()
        except Exception:  # noqa: BLE001 — defaults are the safe reading
            cfg = dict(broker_mod.DEFAULTS)
        try:
            armed = broker_mod.gate_applies(kind, cfg)
        except Exception:  # noqa: BLE001 — never block a decision on the gate
            armed = False
        if not armed:
            return None
        try:
            broker_mod.consume(kind, ref, digest)
            return None
        except broker_mod.BrokerError:
            pass
        except Exception as e:  # noqa: BLE001 — an unreadable ledger asks, not 500s
            sys.stderr.write(f"broker consume failed err={type(e).__name__}\n")
        try:
            row = broker_mod.request(kind, ref, digest, summary, block=cfg)
        except broker_mod.BrokerError as exc:
            try:
                return self._json({"error": str(exc),
                                   "needs_signature": True}, 409)
            except Exception:  # noqa: BLE001 — answer already sent
                return False
        except Exception as e:  # noqa: BLE001 — store trouble, not a 500
            sys.stderr.write(f"broker request failed err={type(e).__name__}\n")
            return self._json({"error": "approval ledger unavailable"}, 502)
        left = int(max(0.0, float(row.get("expires") or 0) - time.time()))
        return self._json(
            {"error": "a money approval needs a signature from a terminal",
             "needs_signature": True,
             "request": {"id": row.get("id"),
                         "ref": ref,
                         "digest": str(row.get("digest") or "")[:12],
                         "expires_in_sec": left,
                         "command": broker_mod.command_for(str(row.get("id")))}},
            409)

    def _broker_gate_for_exchange(self, exchanges_mod, plan_id: str):
        """/api/exchange/plans/<id> approve — bound to the plan's own fields.

        Only an OPEN plan is gated: a closed one is reported by `plan_decide`
        itself (and a signature must not be burned on a plan that cannot
        move). Any read trouble means "ask for a signature", never "let it
        through"."""
        try:
            plan = next((p for p in exchanges_mod.plans_list()
                         if isinstance(p, dict) and p.get("id") == plan_id), None)
        except Exception as e:  # noqa: BLE001 — unreadable store = ask anyway
            sys.stderr.write(f"broker exchange plan read failed "
                             f"err={type(e).__name__}\n")
            plan = None
        if plan is None or plan.get("status") != "pending":
            return None
        try:
            digest = broker_mod.digest_of(_broker_exchange_fields(plan))
        except Exception:  # noqa: BLE001 — no digest = no gate, plan_decide rules
            return None
        summary = _broker_exchange_summary(plan)
        return self._broker_gate("exchange-plan", plan_id, digest, summary)

    def _broker_gate_for_fleet(self, fleetplan_mod, plan_id: str):
        """Fleet dispatches already carry their own preview digest; the broker
        signs that exact digest, so the second signature cannot approve a
        different brief than the one the owner read."""
        try:
            plan = fleetplan_mod.get_plan(plan_id)
        except Exception as e:  # noqa: BLE001 — unreadable store = ask anyway
            sys.stderr.write(f"broker fleet plan read failed "
                             f"err={type(e).__name__}\n")
            return None
        if not isinstance(plan, dict) or plan.get("status") != "pending":
            return None
        digest = str(plan.get("digest") or "")
        if not broker_mod.DIGEST_RE.match(digest):
            return None
        clones = plan.get("clones")
        tools = plan.get("tools") if isinstance(plan.get("tools"), list) else []
        summary = (f"{clones} clone(s) · " + ", ".join(str(t) for t in tools[:3])
                   if clones else "fleet dispatch")
        return self._broker_gate("fleet-plan", plan_id, digest, summary)

    def _handle_away_beacon(self) -> None:
        """POST /api/away — one window's word about itself (car V-4).

        Body {client, state} with state in present|away. The client id is a
        random name the page mints per load and keeps in this tab only; it
        is never a user id, never a fingerprint and never stored anywhere but
        the presence file (bounded, pruned after `PRESENT_TTL`).

        Answers the audience the server now believes, so a page can prove the
        beacon landed instead of assuming."""
        if not self._require_token():
            return
        doc = self._read_json_body(4096)
        if doc is None:
            return
        client = doc.get("client")
        state = doc.get("state")
        if not isinstance(client, str) or not away_mod.CLIENT_RE.match(client):
            return self._json({"error": "validation failed",
                               "details": ["client must be 6..40 chars of "
                                           "A-Za-z0-9_-"]}, 400)
        if state not in away_mod.STATES:
            return self._json({"error": "validation failed",
                               "details": ["state must be present|away"]},
                              400)
        now = time.time()
        try:
            doc_presence = away_mod.load_presence()
            updated = away_mod.presence_update(doc_presence, client, state, now)
            ok = away_mod.save_presence(updated)
        except Exception as e:  # noqa: BLE001 — a beacon must never 500 the page
            sys.stderr.write(f"away beacon failed err={type(e).__name__}\n")
            return self._json({"ok": False, "error": "presence store failed"},
                              503)
        if not ok:
            return self._json({"ok": False, "error": "presence store failed"},
                              503)
        return self._json({"ok": True,
                           "audience": away_mod.audience(updated, now),
                           "clients": len(updated["clients"])})

    def _away_note_turn(self, turn_id: str, stop: str, text: str,
                        before: dict, *, surface: str = "console") -> None:
        """Car V-4: publish ONE event for a finished turn nobody watched.

        Three decisions, in this order, and each one leaves a log line:
          1. the switch is off -> nothing is recorded at all (`off`);
          2. a client is looking right now -> nothing is recorded
             (`watched`) — the console in front of them IS the delivery;
          3. otherwise the turn becomes an event the chat service will speak.
        Nothing here touches the network: the `done` frame must never wait
        for Telegram, and the service owns every outbound TG leg.
        """
        try:
            cfg, cfg_err = away_settings()
            if not cfg["enabled"]:
                sys.stderr.write(f"away turn={turn_id} result=off\n")
                return
            now = time.time()
            audience_now = away_mod.audience(away_mod.load_presence(), now)
            if audience_now == "present":
                sys.stderr.write(f"away turn={turn_id} result=watched\n")
                return
            plans = away_new_plans(before, away_pending_snapshot())
            event = away_mod.make_event(key=turn_id, stop=stop, text=text,
                                        plans=plans, audience_now=audience_now,
                                        at=now, surface=surface)
            ok = away_mod.append_event(event)
            sys.stderr.write(
                f"away turn={turn_id} result={'queued' if ok else 'failed'} "
                f"plans={len(plans)} chars={event['chars']}"
                + (f" config={cfg_err}" if cfg_err else "") + "\n")
        except Exception as e:  # noqa: BLE001 — bookkeeping never breaks a turn
            sys.stderr.write(f"away note failed err={type(e).__name__}\n")

    def _reject_voice_plan(self, plan_id: str) -> None:
        try:
            plan = _fleetplan.get_plan(str(plan_id or ""))
            if plan and plan.get("status") == "pending":
                _fleetplan.decide(str(plan_id), "reject",
                                  str(plan.get("digest") or ""))
        except Exception:  # noqa: BLE001 — expiry cleanup never crashes polls
            pass

    def _reject_timed_out_voice_plans(self, events: list) -> None:
        for ev in events:
            if not isinstance(ev, dict) or ev.get("type") != "approval_decision":
                continue
            data = ev.get("data") or {}
            if data.get("decision") == "timeout" and data.get("plan_id"):
                self._reject_voice_plan(str(data["plan_id"]))

    def _handle_voice_session(self) -> None:
        """POST /api/voice/session — half-duplex realtime voice control.

        Actions: start | start_listening | transcript | barge_in | cancel |
        steer | reply_done | close | approval_request | approval. Responses
        carry the session state and the newest event cursor; a client polls
        GET /api/voice/session?id=&since= for deltas. The model turn runs on a
        background thread and stops on barge-in/cancel (should_stop); only
        the owner's Bearer can create or steer a session. Audio stays on the
        existing /api/stt and /api/say legs (no paid provider hardcoded)."""
        if not self._require_token():
            return
        doc = self._read_json_body(64 * 1024)
        if doc is None:
            return
        action = str(doc.get("action") or "")
        sid = str(doc.get("id") or "")
        if action == "start":
            def _runner_factory(session_id):
                def _runner(text, should_stop, steer, emit):
                    cfg = cli.resolve_model_config()
                    # Realtime voice shares the console transcript so a
                    # spoken turn and a typed turn are one history; the
                    # voice session only owns the turn state/cancel leg.
                    path = chat_session_path()
                    sess = Session(path)
                    history = sess.load()
                    if not history and not sess.meta():
                        sess = Session.create(path, meta={"model": cfg.model})
                        history = []
                    history = [m for m in history if m.get("role") != "system"]
                    history = visible_session_messages(
                        history, directory=chat_sessions_dir())
                    stack = build_system_stack(
                        context_dirs=resolve_context_dirs(),
                        user_rules=resolve_user_rules(),
                        capability_path=resolve_capability_path(),
                        cast_style=resolve_cast_style(),
                        peer_rule=resolve_peer_rule(),
                        runtime_facts=cli.resolve_runtime_facts(cfg.model))
                    messages = stack + history + [
                        {"role": "user", "content": text}]
                    pre_ids = {id(m) for m in messages}
                    registry = build_registry(
                        disabled=resolve_disabled_tools())
                    res = run_turn(
                        messages, ChatClient(cfg, chat_key=f"voice:{session_id}").chat,
                        registry, budget_chars=chat_budget(),
                        should_stop=should_stop, steer=steer,
                        on_event=lambda k, d: (emit("progress", {"stage": k,
                                                                  "name": d.get("name", "")})
                                               if k in ("model_call", "tool_call",
                                                        "compact", "compact_preflight")
                                               else None),
                        state_key=f"voice-{session_id}")
                    if res.stop == "final":
                        delta = [m for m in messages
                                 if id(m) not in pre_ids
                                 and m.get("role") != "system"]
                        try:
                            sess.append_many(delta)
                        except OSError:
                            pass
                    return {"text": res.text or "", "stop": res.stop}
                return _runner
            sess = voice_session.get(sid)
            if sess is None:
                sid = ""
            # create needs runner bound to the id; make a temp id first
            temp = voice_session.VoiceSession()
            sid = temp.id
            sess = voice_session.create(_runner_factory(sid), session_id=sid)
            sess.start_listening()
            return self._json({"ok": True, **sess.snapshot(),
                               "events": sess.events_since(0)["events"]})
        sess = voice_session.get(sid)
        if sess is None:
            return self._json({"error": "unknown voice session"}, 404)
        if action == "start_listening":
            return self._json(sess.start_listening())
        if action in ("transcript", "ask"):
            return self._json(sess.transcript(doc.get("text") or ""))
        if action == "barge_in":
            return self._json(sess.barge_in())
        if action == "cancel":
            return self._json(sess.cancel("operator"))
        if action == "steer":
            return self._json(sess.steer(doc.get("text") or ""))
        if action == "reply_done":
            return self._json(sess.reply_done())
        if action == "close":
            return self._json(sess.close())
        if action == "approval_request":
            return self._json(sess.request_approval(
                str(doc.get("plan_id") or ""), str(doc.get("summary") or "")))
        if action == "approval":
            decision = str(doc.get("decision") or "")
            out = sess.answer_approval(decision)
            if out.get("ok") and out.get("plan_id"):
                try:
                    plan = _fleetplan.get_plan(str(out["plan_id"]))
                    if plan and plan.get("status") == "pending":
                        _fleetplan.decide(str(out["plan_id"]),
                                          "approve" if decision == "approve"
                                          else "reject",
                                          str(plan.get("digest") or ""))
                except Exception:  # noqa: BLE001 — approval record never crashes
                    pass
            elif out.get("error") == "approval_expired" and out.get("plan_id"):
                self._reject_voice_plan(str(out["plan_id"]))
            return self._json(out, 409 if out.get("error") == "approval_expired"
                              else 200)
        return self._json({"error": "action must be one of start|start_listening|"
                           "transcript|barge_in|cancel|steer|reply_done|close|"
                           "approval_request|approval"}, 400)

    def _handle_chat_side(self) -> None:
        """POST /api/chat/side {question, files?} — a side question answered
        from the current console history (P2-3). Never writes the session and
        never claims the main turn lock, so it cannot interrupt a running
        turn. Files are optional explicit paths read through the safe path
        guard."""
        if not self._require_token():
            return
        doc = self._read_json_body(64 * 1024)
        if doc is None:
            return
        question = doc.get("question")
        if not isinstance(question, str) or not question.strip():
            return self._json({"error": "validation failed",
                               "details": ["question must be a non-empty string"]}, 400)
        files = doc.get("files")
        if files is not None and (not isinstance(files, list)
                                  or not all(isinstance(f, str) for f in files)
                                  or len(files) > sideask.MAX_FILES):
            return self._json({"error": "validation failed",
                               "details": ["files must be up to 4 strings"]}, 400)
        q = question.strip()
        refs = list(files or []) + sideask.explain_file_refs(q, [])
        try:
            hist = Session(chat_session_path()).load()
            hist = [m for m in hist if m.get("role") != "system"]
            hist = visible_session_messages(hist,
                                            directory=chat_sessions_dir())
        except Exception:  # noqa: BLE001 — an empty history is legitimate
            hist = []
        try:
            cfg = cli.resolve_model_config()
            from mycore import tools as _tools
            roots = (str(REPO), __import__("tempfile").gettempdir(),
                     *_tools._settings_extra_roots())
            client = ChatClient(cfg, chat_key="console:side")
            result = sideask.run_side(client.chat, hist, q, files=refs[:4],
                                      roots=roots)
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": type(e).__name__,
                               "answer": ""})
        result["side"] = True
        return self._json(result)

    def _handle_chat(self) -> None:
        """POST /api/chat — one streamed agent turn (same loop/stack/session
        contract as the TG pipeline), or {action:'clear'} to archive,
        or {action:'resume', id} (X20) to switch the live session,
        or {action:'continue', id} (car B-4) to COPY another terminal's
        latest turns into this one (the source keeps its own thread).

        Events: meta {model} · delta {text} · tool {name, ok} ·
                progress {server, tool, message, progress} (MCP progress,
                message truncated to 200 chars — never long free text) ·
                done {text, stop, iterations, tool_calls} · error {error}.
        `done` always carries the authoritative final text — deltas are only
        a live preview the browser replaces wholesale.

        Wave 4 (X7): an OPTIONAL `model` field applies the whitelist gate
        BEFORE anything else runs — unknown id answers 400 with the allowed
        list verbatim, so the console picker and the TG /model command share
        one accept/reject rule. A valid id rides into `_run_chat_turn` for
        that turn only."""
        if not self._require_token():
            return
        doc = self._read_json_body(CHAT_BODY_MAX)
        if doc is None:
            return
        model = doc.get("model")
        if model is not None:
            if not isinstance(model, str) or not model.strip():
                return self._json({"error": "validation failed",
                                   "details": ["model must be a non-empty string"]},
                                  400)
            model = model.strip()
            allowed = chat_model_whitelist()
            if model not in allowed:
                return self._json({"error": "validation failed",
                                   "details": ["model must be one of: "
                                               + ", ".join(allowed)]}, 400)
        # Car HUB-3: which surface asked. Only the desktop app sends it; an
        # absent field keeps every existing client byte-identical.
        surface = doc.get("surface")
        if surface not in (None, "desktop"):
            return self._json({"error": "validation failed",
                               "details": ["surface must be 'desktop' "
                                           "when present"]}, 400)
        input_kind = doc.get("input") or "typed"
        if input_kind not in ("typed", "voice"):
            return self._json({"error": "validation failed",
                               "details": ["input must be typed|voice"]}, 400)
        if doc.get("action") == "clear":
            return self._json({"ok": True, "archived": clear_chat_session()})
        if doc.get("action") == "resume":
            # X20 live session switch — dispatched BEFORE the text gate (like
            # clear): it carries `id`, never `text`. Same bearer gate as every
            # /api/chat write; 400/404/500 come back as honest JSON.
            sid = doc.get("id")
            if not isinstance(sid, str) or not sid.strip():
                sys.stderr.write("chat session resume id=- result=no_id\n")
                return self._json({"error": "validation failed",
                                   "details": ["id is required (a session "
                                               "id from GET /api/sessions)"]},
                                  400)
            code, payload = resume_chat_session(sid.strip())
            return self._json(payload, code)
        if doc.get("action") == "continue":
            # Car B-4: pick up another TERMINAL's latest turns (a copy, never
            # a move — see chat_continue). Same bearer gate as every /api/chat
            # write, and the SAME run slot: a bridge must never interleave
            # with a live turn over this transcript.
            sid = doc.get("id")
            if not isinstance(sid, str) or not sid.strip():
                sys.stderr.write("chat continue id=- result=no_id\n")
                return self._json({"error": "validation failed",
                                   "details": ["id is required (a session "
                                               "id from GET /api/sessions)"]},
                                  400)
            key = chat_turn_key()
            if not claim_chat_turn(key):
                return self._json({"error": "chat_busy",
                                   "details": ["a turn is running in this "
                                               "chat — wait for it to finish"]},
                                  409)
            try:
                code, payload = chat_continue(sid.strip())
            finally:
                release_chat_turn(key)
            return self._json(payload, code)
        if doc.get("action") in ("rewind", "fork"):
            # Car C1 (A-2): message-level rewind/fork — dispatched BEFORE the
            # text gate like clear/resume (they carry `id`, never `text`).
            # rewind drops the selected user row + tail (the client then
            # sends the edited text as a normal turn); fork snapshots
            # messages[:id+1] into a NEW session, live untouched.
            mid = doc.get("id")
            if isinstance(mid, bool) or not isinstance(mid, int):
                return self._json({"error": "validation failed",
                                   "details": ["id is required (an integer "
                                               "message index from GET "
                                               "/api/chat/history)"]}, 400)
            if doc.get("action") == "rewind":
                code, payload = rewind_chat_session(mid)
            else:
                code, payload = fork_chat_session(mid)
            return self._json(payload, code)
        text = doc.get("text")
        if not isinstance(text, str) or not text.strip():
            return self._json({"error": "validation failed",
                               "details": ["text is required"]}, 400)
        text = text.strip()
        if len(text) > CHAT_MAX_CHARS:
            return self._json({"error": "validation failed",
                               "details": [f"text too long (max {CHAT_MAX_CHARS} chars)"]},
                              400)
        image = doc.get("image")
        if image is not None:
            # X16: strict shape gate BEFORE the stream opens. The data URL is
            # bounded and suffix-whitelisted; a non-string, a script URL or a
            # truncated base64 blob is a 400, never a half-turn.
            if not isinstance(image, str) or len(image) > VISION_MAX_CHARS \
                    or not VISION_URL_RE.match(image):
                return self._json({"error": "validation failed",
                                   "details": ["image must be a "
                                               "data:image/(png|jpeg|webp);"
                                               "base64 URL of 64.."
                                               f"{VISION_MAX_CHARS} chars"]},
                                  400)

        # Car 7 (D11 restraint): the leash gate — pause and budget refuse a NEW
        # turn BEFORE the stream opens, with the same {error, details} shape
        # the composer already renders. 409 = held (pause), 429 = over-limit.
        allowed, code, ctx = leash.gate(load_settings())
        if not allowed:
            return self._json({"error": code,
                               "details": [leash.block_detail(code, ctx)],
                               "params": ctx},
                              409 if code == "paused" else 429)
        # Car B-3: the per-chat cap — the console session is ONE owner
        # conversation (`console`), checked at the same entry point.
        ok_chat, chat_code, chat_ctx = leash.chat_gate(load_settings(),
                                                       "console")
        if not ok_chat:
            return self._json({"error": chat_code,
                               "details": [leash.block_detail(chat_code,
                                                              chat_ctx)],
                               "params": chat_ctx}, 429)

        # Queueing steering (batch 4-2): a message for a session that is
        # already running goes into the bounded, durable queue and answers
        # 202 + depth — the run is not interrupted, the message is merged at
        # its next iteration boundary. The run slot is claimed
        # NON-BLOCKING, so a caller that loses the race (or announces
        # itself with `queue:true`) is never parked behind a long turn and
        # never starts a second one over the same transcript.
        key = chat_turn_key()
        claimed = claim_chat_turn(key)
        if claimed and doc.get("queue") is True:
            # The client announced a hand-off but no run is live: an honest
            # 409 instead of a second stream it did not ask for.
            release_chat_turn(key)
            return self._json(
                {"error": "no_active_run",
                 "details": ["no turn is running — send it as a normal "
                             "message"]}, 409)
        if not claimed:
            if image is not None:
                # An attachment is a one-shot per turn: refuse it rather
                # than let the queue silently pair it with another message.
                return self._json(
                    {"error": "image_busy",
                     "details": ["finish the current turn before sending "
                                 "an image"]}, 409)
            try:
                info = steer_queue().enqueue(key, text)
            except SteerError as e:
                return self._json({"error": e.code, "details": [e.detail]},
                                  STEER_STATUS.get(e.code, 409))
            return self._json({"ok": True, "queued": True, **info}, 202)

        try:
            self._sse_start()
            ok = self._run_chat_turn(text, model, image=image,
                                     desktop=(surface == "desktop"),
                                     input_kind=input_kind)
        except Exception as e:  # noqa: BLE001 — never leak internals to the stream
            sys.stderr.write(f"chat turn failed err={type(e).__name__}\n")
            self._sse("error", {"error": "internal"})
            return
        finally:
            release_chat_turn(key)     # the slot is free the instant it ends
        if not ok:
            return

    def _run_chat_turn(self, text: str, model: str | None = None,
                       image: str | None = None, *, desktop: bool = False,
                       input_kind: str = "typed") -> bool:
        """Drive one turn over the console session and stream its events.
        Returns False when the client disconnected (observers must stop).
        `model` (X7) is a whitelist member already validated by the caller:
        only cfg.model moves for THIS turn — endpoint and failover chain stay
        put, exactly like the TG per-chat override does.
        `image` (X16) is one validated data-URL: it rides the outgoing user
        message as an image_url block for THIS turn only — the session file
        keeps a textified '[image]' marker (no base64 persists, nothing gets
        resent next turn), and a 4xx refusal gets vision_rejection_note's
        honest sentence in the final `done.text`."""
        from mycore import fleet as fleet_module
        fleet_module.begin_turn()
        cfg = cli.resolve_model_config()
        if model:
            cfg.model = model
        else:
            # Car 4 (D6) call site 4 — the model router (console leg). An
            # explicit picker choice (X7 whitelist id) always wins; every
            # other outcome — router off, Jev said main, weak calibration,
            # unreachable — leaves cfg exactly as resolved above, and the
            # routed model is what the `meta` event reports.
            decision.apply_router(cfg, {"source": "console",
                                        "chars": len(text or ""),
                                        "has_image": bool(image)})
        path = chat_session_path()
        key = chat_turn_key(path)
        sess = Session(path)
        history = sess.load()
        if not history and not sess.meta():
            sess = Session.create(path, meta={"model": cfg.model})
            history = []
        # car C1 (A-2): absolute base index of THIS turn's rows in the file —
        # load() counts every persisted message line (system rows are never
        # persisted, but counting the raw list keeps the arithmetic honest)
        base_len = len(history)
        history = [m for m in history if m.get("role") != "system"]
        # A FORGOTTEN message never reaches the model (D31): the model's own
        # context is a READ path like any other. The base index above stays
        # the RAW row count, so the ids of this turn's rows still point at
        # the file's own rows (the filtered rows are still ON disk).
        history = visible_session_messages(
            history, directory=chat_sessions_dir())

        # Car V-3: pick this turn's model slot BEFORE the first token is
        # spent, and settle the previous turn's ledger row in the same call
        # (the owner coming back on the same question is the only signal that
        # the cheap slot was not enough, and it only exists one turn later).
        # Never raises; a turn with no cheap model configured is untouched.
        route_decided = route_begin_turn(
            key, cfg, text, image=image,
            history_turns=len([m for m in history if m.get("role") == "user"]),
            explicit_model=bool(model))

        # Car A-5 (token economy), console leg: the zero-token lane answers a
        # state question (tools / credential presence / runtime / usage) from
        # local facts; the capability snapshot rides the stack so the model
        # never probes for what is already known; and the tool schemas are
        # advertised in two stages when the registry is big enough to make
        # that worth it. Every piece is turn-scoped and switchable
        # (mycore.tokenecon); all three at their pre-car state == today's
        # behavior byte for byte.
        te_settings = load_settings()
        te_block = tokenecon.settings_block(te_settings)
        te_cfg = tokenecon.safe_config(te_block)[0]
        te_lang = str(te_settings.get("language") or i18n.DEFAULT_LANG)
        registry = build_registry(disabled=resolve_disabled_tools())
        zero = None
        if image is None:
            zero = tokenecon.try_answer(
                text, registry=registry,
                version=tokenecon.version_string(), model=cfg.model,
                t=lambda key, **kw: i18n.fmt(te_lang, key, None, **kw),
                block=te_block)
        lazy_state = ({"armed": False}
                      if zero is not None
                      else tokenecon.arm_lazy(registry, te_block))
        digest_text = None
        if te_cfg["digest"]:
            digest_text = tokenecon.digest(
                registry=registry, roster=bool(lazy_state.get("armed")),
                version=tokenecon.version_string(), model=cfg.model)

        stack = build_system_stack(
            context_dirs=resolve_context_dirs(),
            user_rules=resolve_user_rules(),
            capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
            runtime_facts=cli.resolve_runtime_facts(cfg.model),
            capability_digest=digest_text)
        messages = stack + history
        pre_ids = {id(m) for m in messages}

        # Car A-5: the zero-token lane answered this turn from local facts —
        # no model call, no tokens, no queue consumption. The exchange is
        # persisted as an ordinary row pair so the transcript stays honest,
        # and the client gets the same delta/done frames the model path sends.
        if zero is not None:
            # Car V-3: a turn answered from local facts spent no tokens and
            # consulted no model, so it settles no routing row either — the
            # marker is dropped rather than recorded as a clean cheap turn.
            _ROUTE_MARK.pop(key, None)
            if not self._sse("meta", {"model": cfg.model}):
                return False
            persisted = True
            try:
                sess.append_many([{"role": "user", "content": text},
                                  {"role": "assistant",
                                   "content": zero["text"]}])
            except OSError as e:  # noqa: BLE001 — the answer still leaves
                persisted = False
                sys.stderr.write("chat session append failed "
                                 f"err={type(e).__name__}\n")
            sys.stderr.write(f"ZERO_TOKEN kind={zero['kind']} "
                             "calls_saved=1 origin=console\n")
            if not self._sse("delta", {"text": zero["text"]}):
                return False
            ids = ({"user": base_len, "assistant": base_len + 1}
                   if persisted else None)
            # Car V-4: a local answer is still an answer — if nobody is at the
            # screen it rides the same away road as a model turn (one event,
            # no second delivery code path).
            self._away_note_turn(secrets.token_hex(8), "final", zero["text"],
                                 {}, surface="desktop" if desktop else "console")
            return self._sse("done", {"text": zero["text"],
                                       "stop": "final", "iterations": 0,
                                       "tool_calls": 0, "ids": ids,
                                       "queued": None})

        # Queueing steering (batch 4-2). Two reads, both fail-closed:
        # `recover` decides the items a PREVIOUS run took but never
        # persisted (in the transcript -> done, missing -> back to pending),
        # `take` then hands over whatever that run never got to. Both land
        # BEFORE the owner's own message so the transcript keeps its
        # chronological order, and both are reported to the client as one
        # `steer` frame below.
        queue = steer_queue()
        taken: list[dict] = []
        decided: list[dict] = []
        try:
            queue.recover(key, [m.get("content") for m in history
                                if m.get("role") == "user"
                                and isinstance(m.get("content", ""), str)])
            decided = queue.take(key)
        except SteerError as e:
            sys.stderr.write(f"steer queue err code={e.code}\n")
        live = [i for i in decided if not i.get("dropped")]
        taken.extend(live)          # committed with the rest of this turn's
        for item in live:           # rows once they are on disk
            messages.append({"role": "user", "content": item["text"]})

        content = text
        if image:
            content = [{"type": "text", "text": text},
                       {"type": "image_url", "image_url": {"url": image}}]
        # The owner's OWN row: identified by object, because the queued rows
        # above it are user rows too and `ids.user` must never point at one
        # of them (edit/fork would rewind the wrong message).
        owner_row = {"role": "user", "content": content}
        messages.append(owner_row)

        def steer_gate_open() -> bool:
            """Pause and today's budget hold the merge exactly as they hold
            a NEW turn: a held run takes no instruction from the queue."""
            try:
                return bool(leash.gate(load_settings())[0])
            except Exception:                  # noqa: BLE001 — never break a turn
                return False

        def steer_take() -> list[str]:
            """The run's merge point (loop.run_turn's `steer`): gate, take,
            announce. A refusal or an unreadable queue injects NOTHING and
            leaves the items where they are — fail-closed is the queue's
            contract, so a broken queue can never cost a turn."""
            if not steer_gate_open():
                return []
            try:
                items = queue.take(key)
            except SteerError as e:
                sys.stderr.write(f"steer queue err code={e.code}\n")
                return []
            if items:
                self._sse("steer", {"items": _steer_payload(items)})
                live = [i for i in items if not i.get("dropped")]
                taken.extend(live)
                return [i["text"] for i in live]
            return []

        # Console STOP is per-request and process-local; it never shares the
        # persisted leash.stop_seq watched by the independent TG service.
        cancel = threading.Event()
        turn_id = secrets.token_hex(8)
        register_console_turn(turn_id, cancel)
        _bump_active_turn(1)
        alive = [True]
        try:
            if not self._sse("meta", {"model": cfg.model,
                                     "slot": route_decided.get("slot"),
                                     "slot_why": route_decided.get("why")}):
                return False
            if decided:
                # The queued rows are already in the transcript above (or
                # dropped for being forgotten); the client settles them on
                # this frame.
                self._sse("steer", {"items": _steer_payload(decided)})

            return self._drive_chat_turn(
                messages, pre_ids, cfg, image, content, sess, alive,
                cancel, turn_id, base_len, queue=queue, key=key,
                taken=taken, owner_row=owner_row, steer_take=steer_take,
                steer_gate_open=steer_gate_open, registry=registry,
                desktop=desktop, input_kind=input_kind)
        finally:
            # Car A-5: the lazy schema window closes with the turn — success,
            # error or an early zero-token answer. The registry is built per
            # request here, so this is belt-and-braces for a future reuse.
            tokenecon.disarm_lazy(registry, lazy_state)
            finish_console_turn(turn_id)
            _bump_active_turn(-1)

    def _drive_chat_turn(self, messages, pre_ids, cfg, image, content, sess,
                         alive, cancel, turn_id, base_len=0, *, queue=None,
                         key="", taken=None, owner_row=None, steer_take=None,
                         steer_gate_open=None, registry=None,
                         desktop: bool = False,
                         input_kind: str = "typed") -> bool:
        """The model/observer half of _run_chat_turn (split so the
        active-turn counter in the caller covers the whole turn in a
        finally — a crash must not leave the tail stuck at "working")."""

        def send_frame(event: str, data: dict) -> bool:
            ok = self._sse(event, data)
            if not ok:
                cancel.set()
            return ok

        # per-turn: the repo-relative path of each open tool call, keyed by
        # tool name (the stream is sequential, so name lookup is exact).
        open_paths: dict[str, str] = {}

        def on_event(kind: str, data: dict) -> None:
            # Names only — tool ARGUMENTS may carry machine paths, never sent.
            # HUB-4 carves exactly one exception out of that rule: a `path`
            # argument that resolves inside the repository (the operator typed
            # it), plus the result's own three numbers — how long the tool ran,
            # how much came back, how many lines. Shapes, never content.
            if kind == "tool_call":
                name = data.get("name", "?")
                hint = _tool_path_hint(data.get("args"))
                if hint:
                    open_paths[name] = hint
                frame = {"name": name, "ok": None}
                if hint:
                    frame["path"] = hint
                alive[0] = send_frame("tool", frame)
            elif kind == "tool_result":
                name = data.get("name", "?")
                frame = {"name": name, "ok": bool(data.get("ok"))}
                for key in ("ms", "chars", "lines"):
                    value = data.get(key)
                    if type(value) is int and value >= 0:
                        frame[key] = value
                hint = open_paths.pop(name, "")
                if hint:
                    frame["path"] = hint
                alive[0] = send_frame("tool", frame)

        def on_delta(piece: str) -> None:
            if alive[0]:
                alive[0] = send_frame("delta", {"text": piece})

        def on_mcp_progress(payload: dict) -> None:
            """MCP progress -> one bounded SSE frame (car 4a-M3). Truncate
            again at this edge: a sink must never forward long free text."""
            if not alive[0]:
                return
            prog = payload.get("progress")
            alive[0] = send_frame("progress", {
                "server": str(payload.get("server") or "")[:64],
                "tool": str(payload.get("tool") or "")[:64],
                "message": str(payload.get("message") or "")[:200],
                "progress": (prog if isinstance(prog, (int, float))
                             and not isinstance(prog, bool) else None)})

        registry = registry or build_registry(disabled=resolve_disabled_tools())
        # L4 (owner2026-11-07): while the model stays silent >=20s the
        # stream shows a "thinking" progress line instead of dead air
        # (prior art typed-progress parity; TG typing already covers its
        # channel). turn_lock keeps the timer's frame from interleaving
        # with a delta landing at the same instant.
        turn_lock = threading.Lock()
        last_act = [time.monotonic()]
        orig_event, orig_delta, orig_prog = on_event, on_delta, on_mcp_progress

        def _busy_event(kind: str, data: dict) -> None:
            with turn_lock:
                last_act[0] = time.monotonic()
                if kind == "compact":
                    folds[0] += 1        # D-12 audit: how much of the context folded
                orig_event(kind, data)

        folds = [0]

        def _busy_delta(piece: str) -> None:
            with turn_lock:
                last_act[0] = time.monotonic()
                orig_delta(piece)

        def _busy_progress(payload: dict) -> None:
            with turn_lock:
                last_act[0] = time.monotonic()
                orig_prog(payload)

        registry.bind_progress(_busy_progress)
        # Car V-8: this turn's own receipt — the bytes it wrote and read, and
        # the host they went to. One per turn; a turn with no model call has
        # none (the surfaces must not claim a request that never happened).
        from mycore import trust as _trust
        turn_receipt = _trust.Turn()
        # Car V-4: the approvals waiting BEFORE this turn — the diff after it
        # is what the phone is told to decide (an older pending plan is not
        # this turn's news).
        away_before = away_pending_snapshot()
        chat_fn = ChatClient(cfg, chat_key="console", trust=turn_receipt).chat

        def _on_failover(facts: dict) -> None:
            """Car B-5 (D-04): a dead primary is announced, never silent.
            Hosts and an error class only (no key, no path, no query); the
            frame rides the existing progress lane the composer already
            renders, and a dead socket drops it like any other frame."""
            msg = ("primary endpoint did not answer — retrying on a backup "
                   f"({facts.get('reason') or 'error'})")
            try:
                sys.stderr.write("chat failover "
                                 f"reason={facts.get('reason') or 'error'}\n")
            except Exception:  # noqa: BLE001
                pass
            if alive[0]:
                send_frame("progress", {"server": "", "tool": "model",
                                         "message": msg, "progress": None})

        hb_stop = threading.Event()

        def _heartbeat() -> None:
            # 5s tick, 20s threshold: a 10s tick that lands at 19.99s of
            # silence skips the frame and the next one only comes at 30s — a
            # turn that stalls for 26s would then say nothing at all.
            while not hb_stop.wait(5):
                silent = time.monotonic() - last_act[0]
                if silent >= 20 and alive[0]:
                    with turn_lock:
                        if alive[0] and not send_frame(
                                "progress",
                                # Car U-1: silence is a FACT with two
                                # numbers — `slow_sec` (how long nothing has
                                # landed) and `timeout_sec` (the budget this
                                # endpoint will actually be held to; loopback
                                # gateways relax theirs). The client composes
                                # the localized sentence; `message` stays as
                                # the plain fallback an older browser renders.
                                {"server": "", "tool": "model",
                                 "message": f"model thinking ({int(silent)}s)",
                                 "progress": None,
                                 "slow_sec": int(silent),
                                 "timeout_sec": int(round(
                                     effective_timeout(cfg)))}):
                            alive[0] = False

        hb = threading.Thread(target=_heartbeat, daemon=True,
                              name="chat-think-heartbeat")
        hb.start()
        rate_wait: dict = {}
        def _on_rate_limit(info: dict) -> bool:
            try:
                sec = float(info.get("wait_sec") or 30.0)
                ratelimit_mod.schedule("console:" + str(key), sec,
                                       str(info.get("partial") or ""))
                rate_wait["wait_sec"] = sec
                rate_wait["limit"] = True
                sys.stderr.write("console rate limit wait="
                                 + str(int(sec)) + "s\n")
                return True
            except Exception as e:  # noqa: BLE001
                sys.stderr.write("rate-limit schedule failed err="
                                 + type(e).__name__ + "\n")
                return False
        sent: set[int] = set()          # rows already flushed to the session
        persisted = True                # every chunk so far made it to disk
        chain = 0
        try:
            while True:
                # 2026-12-07: a long answer continues across segments
                # instead of ending at the first tool budget (same rule as
                # the Telegram path; STOP/cancel still wins, and the turn's
                # wall clock is resolved inside run_turn).
                res = run_turn_bounded(messages, chat_fn, registry,
                                       on_event=_busy_event if alive[0] else None,
                                       budget_chars=chat_budget(),
                                       on_delta=_busy_delta,
                                       on_failover=_on_failover,
                                       should_stop=cancel.is_set,
                                       steer=steer_take,
                                       rate_limit_wait=_on_rate_limit,
                                   state_key=chat_turn_key())
                # Persist THIS chunk only (identity-based: compaction
                # rewrites list slots, so an index slice would misalign).
                chunk = [m for m in messages
                         if id(m) not in pre_ids and id(m) not in sent
                         and m.get("role") != "system"]
                if image:
                    # X16: persist the MARKER, not the bytes — the session
                    # stays small, later turns never resend the image, and
                    # chat history / export render an honest '[image]'
                    # instead of vanishing.
                    for m in chunk:
                        if isinstance(m.get("content"), list):
                            m["content"] = content_blocks_text(m["content"])
                    if res.stop == "model_error":
                        res.text = vision_rejection_note(res.text)
                if chunk:
                    try:
                        sess.append_many(chunk)
                        sent.update(id(m) for m in chunk)
                    except OSError as e:  # noqa: BLE001 — honest, log the type
                        persisted = False
                        sys.stderr.write("chat session append failed "
                                         f"err={type(e).__name__}\n")
                # The queue's commit point: rows on disk -> the merged items
                # leave the queue for good; rows NOT on disk -> released, so
                # they ride the next turn instead of vanishing with this one.
                if queue is not None and taken:
                    if persisted:
                        queue.commit(taken)
                    else:
                        queue.release(taken)
                    taken.clear()
                if not persisted:
                    break
                # An instruction that landed during the LAST model call has
                # no iteration left to merge into: chain one more run so it
                # is answered now rather than waiting for the owner's next
                # message. Bounded, gated, and only while the queue really
                # still holds something.
                if (queue is not None and steer_take is not None
                        and steer_gate_open is not None
                        and not cancel.is_set() and chain < MAX_STEER_CHAIN
                        and steer_gate_open() and queue.remaining(key)):
                    chain += 1
                    continue
                break
        finally:
            hb_stop.set()
            hb.join(timeout=2.0)

        delta = ([m for m in messages
                  if id(m) not in pre_ids and m.get("role") != "system"]
                 if persisted else None)
        # car C1 (A-2): absolute ids of THIS turn's persisted rows, so the
        # client can offer edit/fork on the bubbles it just drew without a
        # refetch. `user` is the OWNER's row by identity — a row merged from
        # the steering queue is a user row too and must never take it.
        # Omitted (null) when the append failed — an id must never point at
        # a row that is not there.
        ids = None
        if delta:
            found: dict = {}
            for i, m in enumerate(delta):
                if m is owner_row:
                    found["user"] = base_len + i
                elif m.get("role") == "assistant":
                    found["assistant"] = base_len + i   # keep the LAST one
            ids = found or None
        from mycore import fleet as fleet_module
        # Novice pass (2026-12-06) + car U-1 (2026-12-10): the LIVE console
        # shows an actionable locale line instead of the raw machine note
        # (the vetted raw note stays in the server log and in the session
        # history as the honest record). Car U-1 splits it by CAUSE — a 401,
        # a provider 500 and an unreachable socket are three different
        # sentences now — and rides `error_kind` on the done frame so the
        # client can offer the one jump that fixes it (Settings -> Model).
        # The vision-rejection note is precise and image-specific, so it
        # keeps the explicit text.
        error_kind = None
        if res.stop == "model_error":
            sys.stderr.write(f"console model error: {res.text or 'unknown'}\n")
            if "vision:" in (res.text or ""):
                reply_text = res.text
            else:
                error_kind, reply_text = failurecopy.render(
                    lambda key, **kw: i18n.fmt(
                        load_settings().get("language", "en"), key, **kw),
                    res.text, timeout_sec=effective_timeout(cfg))
        elif res.stop == "rate_limited":
            reply_text = i18n.fmt(
                load_settings().get("language", "en"),
                "err.rate_limited_auto",
                n=int(rate_wait.get("wait_sec") or 30))
        elif res.stop == "max_iters":
            reply_text = i18n.fmt(load_settings().get("language", "en"),
                                  "err.max_iters", n=res.iterations)
        else:
            reply_text = res.text
        # C3 L1: the console reply is outbound too (it lands in the session
        # log and on screen) — mask secret shapes before it leaves.
        try:
            from mycore import redact as _redact
            reply_text, masked_hits = _redact.mask_secrets(reply_text)
            if masked_hits:
                sys.stderr.write(f"outbound mask hits={masked_hits}\n")
        except Exception:  # noqa: BLE001 — masking never breaks the stream
            pass  # reply_text is already set above
        # P2-5: suggestion card from the owner's message (pending only —
        # nothing is scheduled until approved in the console).
        try:
            if res.stop == "final" and not any(
                    isinstance(e, dict) and e.get("name") == "cron"
                    for e in (res.tool_log or [])):
                jobsuggest.propose(content or "", chat_key="console",
                                   origin=None)
        except Exception:  # noqa: BLE001
            pass
        receipt = fleet_module.attach_receipt(
            reply_text, "console",
            lambda key, **kw: i18n.fmt(
                load_settings().get("language", "en"), key, **kw),
            on_fleets=lambda fs: self._console_fleet_report(fs),
            parent_usage={"in_tok": res.in_tok, "out_tok": res.out_tok,
                          "usage_complete": res.usage_complete})
        if not alive[0]:
            return False
        try:
            queued_left = queue.remaining(key) if queue is not None else 0
        except SteerError:                 # an unreadable queue is honest null
            queued_left = None
        # D-12 audit (one line per turn, counts + a task HASH only): a future
        # "answered the wrong question" leaves a trail a human can follow.
        # The owner text is read from `owner_row` — `content` is an image block
        # list when an attachment rode this turn.
        try:
            raw_owner = (owner_row or {}).get("content") \
                if isinstance(owner_row, dict) else content
            owner_text = raw_owner if isinstance(raw_owner, str) else ""
            # Car V-3: remember how this turn ended — the verdict (clean or a
            # comeback) belongs to the NEXT turn, which is the only place that
            # fact exists.
            route_finish_turn(key, res)
            sys.stderr.write(chat_turn_audit_line(
                turn_id=turn_id, model=cfg.model, msgs=len(messages),
                wire_chars=measure(messages),
                last_user_chars=len(owner_text),
                image=int(bool(image)), folds=folds[0],
                iters=res.iterations, tools=res.tool_calls, stop=res.stop,
                reply_chars=len(reply_text or ""),
                task8=task_fingerprint(owner_text),
                rows=(len(ids or {}) if ids else 0)))
        except Exception as e:  # noqa: BLE001 — the audit never breaks the stream
            sys.stderr.write(f"chat turn audit failed err={type(e).__name__}\n")
        # Car V-4: nobody confirmed they are looking -> the finished turn
        # becomes one event for the chat service (file write only; the stream
        # never waits for a network leg).
        self._away_note_turn(turn_id, res.stop, receipt or "", away_before,
                             surface="desktop" if desktop else "console")
        payload = {"text": receipt, "stop": res.stop,
                   "iterations": res.iterations,
                   "tool_calls": res.tool_calls,
                   "error_kind": error_kind,
                   "ids": ids, "queued": queued_left,
                   # Car V-8: what this turn sent and read back, by host.
                   "trust": turn_receipt.summary()}
        if desktop:
            # Car HUB-3: ONE decision, made here. The desktop app never reads
            # the reply matrix itself — it asks this turn and plays what the
            # same `conversation.reply_modality` every other delivery path
            # calls has already decided ("voice"/"both" -> speak; a reply
            # longer than max_voice_chars is text only, never truncated).
            try:
                conv_cfg, _conv_err = conversation.safe_config(
                    (load_settings().get("mycore") or {}).get("conversation"))
                modality = conversation.reply_modality(
                    conv_cfg, "desktop", input_kind, chars=len(receipt or ""))
                payload["speak"] = modality in ("voice", "both")
                if payload["speak"]:
                    payload["speak_lang"] = str(conv_cfg.get("voice_lang") or "auto")
            except Exception as e:  # noqa: BLE001 — never break a finished turn
                sys.stderr.write(f"desktop speak decision failed "
                                 f"err={type(e).__name__}\n")
        return self._sse("done", payload)

    # ------------------------------------------------- OpenAI v1 gateway ---
    def _openai_error(self, code: int, message: str, type_: str) -> None:
        """OpenAI-shaped error body: {error:{message,type,code}}. Callers pass
        vetted messages only — a secrets slot value never reaches one."""
        self._json({"error": {"message": message, "type": type_, "code": None}},
                   code)

    def _require_openai_token(self) -> bool:
        """Bearer gate for /v1/* on the DEDICATED slot OPENAI_API_TOKEN (own
        secrets.env line, same contract as CHANNEL_WEBHOOK_SECRET): missing
        slot = 503 naming the slot, wrong/absent bearer = 401, the value is
        never echoed to any response, log line, or exception."""
        token = read_env_slot("OPENAI_API_TOKEN")
        if not token:
            self._openai_error(503, "OPENAI_API_TOKEN not configured in secrets.env",
                               "server_error")
            return False
        auth = self.headers.get("Authorization", "")
        provided = auth[7:] if auth.startswith("Bearer ") else ""
        if not provided or not hmac.compare_digest(provided.encode(),
                                                   token.encode()):
            self._openai_error(401, "unauthorized", "invalid_request_error")
            return False
        return True

    def _read_openai_body(self) -> dict | None:
        """Body read with OpenAI-shaped refusals (None = already answered)."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._openai_error(400, "invalid JSON body", "invalid_request_error")
            return None
        if length <= 0:
            self._openai_error(400, "invalid JSON body", "invalid_request_error")
            return None
        if length > MAX_BODY:
            self._openai_error(413, f"body too large (max {MAX_BODY} bytes)",
                               "invalid_request_error")
            return None
        try:
            doc = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._openai_error(400, "invalid JSON body", "invalid_request_error")
            return None
        if not isinstance(doc, dict):
            self._openai_error(400, "body must be a JSON object",
                               "invalid_request_error")
            return None
        return doc

    @staticmethod
    def _openai_prepare(client_system: str, history: list[dict], text: str):
        """Build the one-turn message list: OUR system stack first (same
        build_system_stack as /api/chat), then the client system line, the
        folded request history, and this turn's user input. Stateless: no
        Session file is opened or written on this path."""
        cfg = cli.resolve_model_config()
        messages = build_system_stack(
            context_dirs=resolve_context_dirs(),
            user_rules=resolve_user_rules(),
            capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
            runtime_facts=cli.resolve_runtime_facts(cfg.model))
        if client_system:
            messages.append({"role": "system", "content": client_system})
        messages.extend(history)
        messages.append({"role": "user", "content": text})
        prompt_chars = sum(len(str(m.get("content") or "")) for m in messages)
        return cfg, messages, prompt_chars

    @staticmethod
    def _openai_run(cfg, messages, on_delta=None):
        """One turn over the shared agent loop — same ChatClient, same tool
        registry, same compaction budget as /api/chat. run_turn never raises
        for model/tool failures (model_error arrives via TurnResult.stop)."""
        return run_turn(messages, ChatClient(cfg, chat_key="console").chat,
                        build_registry(disabled=resolve_disabled_tools()),
                        budget_chars=chat_budget(), on_delta=on_delta)

    def _handle_openai_models(self) -> None:
        """GET /v1/models — one entry: the actually configured model. `created`
        is the product build time (VERSION mtime), not a provenance claim
        about any upstream model."""
        if not self._require_openai_token():
            return
        try:
            model = cli.resolve_model_config().model
        except Exception as e:  # noqa: BLE001 — internals stay server-side
            sys.stderr.write(f"v1 models config failed err={type(e).__name__}\n")
            return self._openai_error(502, "internal", "server_error")
        try:
            created = int((REPO / "VERSION").stat().st_mtime)
        except OSError:
            created = 0
        self._json({"object": "list",
                    "data": [{"id": model, "object": "model",
                              "created": created, "owned_by": "local"}]})

    def _handle_openai_chat(self) -> None:
        """POST /v1/chat/completions — OpenAI chat shape over our agent loop.
        Stateless gateway: the request's messages fold into ONE turn (rules in
        _fold_openai_messages) and nothing persists to any Session file.
        Accepted-and-ignored request fields (feature doc): client `tools` are
        never executed (our agent uses its own registry), the `model` id is
        echoed back as the configured model, sampling params are unused.
        Usage numbers are the declared chars/4 approximation — no tokenizer,
        never claimed exact."""
        if not self._require_openai_token():
            return
        doc = self._read_openai_body()
        if doc is None:
            return
        try:
            client_system, history, text = _fold_openai_messages(doc.get("messages"))
        except ValueError as e:
            return self._openai_error(400, str(e), "invalid_request_error")
        if len(text) > CHAT_MAX_CHARS:
            return self._openai_error(400,
                                      f"text too long (max {CHAT_MAX_CHARS} chars)",
                                      "invalid_request_error")
        # Car 7 (D11): the /v1 gateway issues NEW turns too — same pause /
        # budget gate (OpenAI-shaped bodies: 429 held-or-over, honest text).
        allowed, code, ctx = leash.gate(load_settings())
        if not allowed:
            return self._openai_error(429, leash.block_detail(code, ctx),
                                      "rate_limit_error")
        # Car B-3: the per-chat cap rides the same entry point.
        ok_chat, chat_code, chat_ctx = leash.chat_gate(load_settings(),
                                                       "console")
        if not ok_chat:
            return self._openai_error(429,
                                      leash.block_detail(chat_code, chat_ctx),
                                      "rate_limit_error")
        try:
            cfg, messages, prompt_chars = self._openai_prepare(client_system,
                                                               history, text)
        except Exception as e:  # noqa: BLE001 — internals stay server-side
            sys.stderr.write(f"v1 turn setup failed err={type(e).__name__}\n")
            return self._openai_error(502, "internal", "server_error")
        if doc.get("stream") is True:
            return self._v1_stream(cfg, messages, prompt_chars,
                                   doc.get("stream_options"))
        try:
            res = self._openai_run(cfg, messages)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"v1 turn failed err={type(e).__name__}\n")
            return self._openai_error(502, "internal", "server_error")
        if res.stop == "model_error":
            # audit P2: the client gets a fixed class (numeric status only);
            # the full vetted ModelError text — reason phrase + the endpoints
            # a crossed-endpoint failure tried — stays in the server log so
            # failover diagnosis is untouched.
            sys.stderr.write(f"v1 model error: {res.text or 'unknown'}\n")
            return self._openai_error(502,
                                      public_error_class(res.text or ""),
                                      "server_error")
        created = int(time.time())
        cid = "chatcmpl-" + hashlib.sha1(
            f"{created}:{prompt_chars}".encode()).hexdigest()[:24]
        self._json({
            "id": cid,
            "object": "chat.completion",
            "created": created,
            "model": cfg.model,
            "choices": [{"index": 0,
                         "message": {"role": "assistant", "content": res.text},
                         "finish_reason": "stop" if res.stop == "final"
                                          else "length"}],
            "usage": _usage_block(prompt_chars, len(res.text)),
        })

    def _v1_data(self, payload: str) -> bool:
        """One OpenAI SSE `data:` frame (no event: lines — that is the /v1
        dialect). False = the client went away."""
        try:
            self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def _v1_stream(self, cfg, messages, prompt_chars: int,
                   stream_options) -> None:
        """`\"stream\": true` leg — chat.completion.chunk frames: a role
        chunk, content chunks from the live preview, a finish_reason chunk
        (then an optional choices=[] usage chunk when
        stream_options.include_usage), then `data: [DONE]`. A model failure
        surfaces as one {"error": …} frame — never an exception, never a
        raise through the stream."""
        self._sse_start()
        created = int(time.time())
        cid = "chatcmpl-" + hashlib.sha1(
            f"{created}:{len(messages)}".encode()).hexdigest()[:24]
        include_usage = (isinstance(stream_options, dict)
                         and bool(stream_options.get("include_usage")))
        alive = [True]

        def emit(choices, usage=None) -> bool:
            if not alive[0]:
                return False
            frame = {"id": cid, "object": "chat.completion.chunk",
                     "created": created, "model": cfg.model,
                     "choices": choices}
            if usage is not None:
                frame["usage"] = usage
            alive[0] = self._v1_data(json.dumps(frame, ensure_ascii=False))
            return alive[0]

        emit([{"index": 0, "delta": {"role": "assistant", "content": ""},
               "finish_reason": None}])

        def on_delta(piece: str) -> None:
            if alive[0]:
                emit([{"index": 0, "delta": {"content": piece},
                       "finish_reason": None}])

        try:
            res = self._openai_run(cfg, messages, on_delta=on_delta)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"v1 stream turn failed err={type(e).__name__}\n")
            if alive[0]:
                self._v1_data(json.dumps({"error": {"message": "internal",
                                                     "type": "server_error",
                                                     "code": None}}))
                self._v1_data("[DONE]")
            return
        if not alive[0]:
            return  # client disconnected; the turn just finishes server-side
        if res.stop == "model_error":
            # audit P2: same rule as the non-stream leg — fixed class out,
            # full text to the server log only (frames are public bytes).
            sys.stderr.write(f"v1 model error: {res.text or 'unknown'}\n")
            self._v1_data(json.dumps({"error": {
                "message": public_error_class(res.text or ""),
                "type": "server_error", "code": None}}))
            self._v1_data("[DONE]")
            return
        emit([{"index": 0, "delta": {},
               "finish_reason": "stop" if res.stop == "final" else "length"}])
        if include_usage:
            emit([], usage=_usage_block(prompt_chars, len(res.text)))
        self._v1_data("[DONE]")

    def _require_webhook_secret(self) -> bool:
        """Bearer gate for the inbound webhook route: the secret lives in its
        own secrets.env slot (CHANNEL_WEBHOOK_SECRET). Missing slot = honest
        503 naming the slot; the value never appears in any response, log
        line, or exception."""
        secret = read_env_slot("CHANNEL_WEBHOOK_SECRET")
        if not secret:
            self._json({"error": "CHANNEL_WEBHOOK_SECRET not configured in secrets.env"}, 503)
            return False
        auth = self.headers.get("Authorization", "")
        provided = auth[7:] if auth.startswith("Bearer ") else ""
        if not provided or not hmac.compare_digest(provided.encode(),
                                                   secret.encode()):
            self._json({"error": "unauthorized"}, 401)
            return False
        return True

    def _handle_channel_webhook(self) -> None:
        """POST /api/channels/webhook — inbound webhook leg: Bearer secret,
        then {text, sender?} -> one in-process turn -> {ok, reply}. No SSE;
        the console 'web' session is never touched; the session key is
        webhook:<sender|default>. Failures answer with honest, generic codes
        — never internal detail."""
        if not self._require_webhook_secret():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        text = doc.get("text")
        if not isinstance(text, str) or not text.strip():
            return self._json({"error": "validation failed",
                               "details": ["text is required"]}, 400)
        text = text.strip()
        if len(text) > CHAT_MAX_CHARS:
            return self._json({"error": "validation failed",
                               "details": [f"text too long (max {CHAT_MAX_CHARS} chars)"]},
                              400)
        sender = doc.get("sender", "default")
        if not isinstance(sender, str):
            return self._json({"error": "validation failed",
                               "details": ["sender must be a string"]}, 400)
        sender = sender.strip() or "default"
        if not re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", sender):
            return self._json({"error": "validation failed",
                               "details": ["sender must be 1..64 chars of [A-Za-z0-9._@-]"]},
                              400)
        # Car 7 (D11): an inbound webhook turn is a NEW turn too — the same
        # pause/budget gate applies (409 held / 429 over-limit, honest detail).
        allowed, code, ctx = leash.gate(load_settings())
        if not allowed:
            return self._json({"error": code,
                               "details": [leash.block_detail(code, ctx)]},
                              409 if code == "paused" else 429)
        # Car B-3: the webhook session is the console's own conversation.
        ok_chat, chat_code, chat_ctx = leash.chat_gate(load_settings(),
                                                       "console")
        if not ok_chat:
            return self._json({"error": chat_code,
                               "details": [leash.block_detail(chat_code,
                                                              chat_ctx)]}, 429)
        try:
            sb = eventbatch.read_settings()
            win = float(sb.get("batch_window_sec") or 0)
            if win > 0:
                # P2-6: a short burst of events for the same sender merges
                # into ONE model run (window/bounds are conservative; 0=off).
                out = _webhook_batcher(win, int(sb.get("batch_max") or 20)).submit(
                    sender, text)
                if not out.get("ok"):
                    return self._json({"error": out.get("error") or "turn failed"}, 500)
                return self._json(out)
            res = _run_webhook_turn(text, sender)
        except Exception as e:  # noqa: BLE001 — internals never reach the caller
            sys.stderr.write(f"webhook turn failed err={type(e).__name__}\n")
            return self._json({"error": "turn failed"}, 500)
        if res.stop == "model_error":
            sys.stderr.write("webhook turn stopped reason=model_error\n")
            return self._json({"error": "turn failed"}, 500)
        return self._json({"ok": True, "reply": res.text})

    def _handle_channel_verify(self) -> None:
        """POST /api/channels/verify — {route}: run that route's READ-ONLY
        credential probe and record the outcome (car X-2).

        This answers "does the key open the door", never "did a message
        arrive". The probe authenticates and reads one endpoint; it posts
        nothing. Two routes have no read-only call at all (webhook, dingtalk —
        every request there IS a message), so they answer class `unsupported`
        instead of a fake green.

        Contract: Bearer WEB_TOKEN (401), {route} required and known (400),
        module missing (503), else 200 {ok, class, credential_check}.
        `class` comes from the module's closed set; no provider text, no
        credential, no URL ever reaches the caller."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        details: list[str] = []
        known = channel_routes()
        route = doc.get("route")
        if route is None:
            details.append("route is required")
        elif not isinstance(route, str):
            details.append("route must be a string")
        elif route not in known:
            details.append("route must be one of: " + ",".join(known))
        if details:
            return self._json({"error": "validation failed",
                               "details": details}, 400)
        try:
            from mycore import channels as _channels
            chans = _channels.load_channels(REPO, load_settings())
            chan = chans.get(route)
            if chan is None:
                raise KeyError(route)
        except Exception as e:  # noqa: BLE001 — honest degradation, no internals
            sys.stderr.write(f"channels verify unavailable err={type(e).__name__}\n")
            return self._json({"ok": False,
                               "error": "channel module unavailable"}, 503)
        cls = chan.verify()
        view = chan.verify_state()
        return self._json({"ok": cls == "ok", "class": cls,
                           "credential_check": view}, 200)

    def _handle_channel_send(self) -> None:
        """POST /api/channels/send — outbound console trigger: Bearer WEB_TOKEN
        (same gate and 503/401 contract as the settings write), then
        {route, target, text}. Validation answers 400 with details; a disabled
        route or a missing credential slot answers 409 with a reason that
        names the slot/setting key only (never a value); a failed delivery
        answers 502 — the adapter logged the detail server-side, so internals
        never reach the caller."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        details: list[str] = []
        known = channel_routes()
        route = doc.get("route")
        if route is None:
            details.append("route is required")
        elif not isinstance(route, str):
            details.append("route must be a string")
        elif route not in known:
            details.append("route must be one of: " + ",".join(known))
        target = doc.get("target")
        if not isinstance(target, str):
            details.append("target must be a string")
        else:
            if any(ord(c) < 32 or ord(c) == 127 for c in target):
                details.append("target must not contain control characters")
            if not target.strip():
                details.append("target is required")
            elif len(target) > 256:
                details.append("target must be at most 256 chars")
        text = doc.get("text")
        if not isinstance(text, str):
            details.append("text must be a string")
        elif not text.strip():
            details.append("text is required")
        elif len(text) > CHAT_MAX_CHARS:
            details.append(f"text too long (max {CHAT_MAX_CHARS} chars)")
        if details:
            return self._json({"error": "validation failed",
                               "details": details}, 400)
        try:
            from mycore import channels as _channels
            chans = _channels.load_channels(REPO, load_settings())
            chan = chans.get(route)
            if chan is None:
                raise KeyError(route)
        except Exception as e:  # noqa: BLE001 — honest degradation, no internals
            sys.stderr.write(f"channels send unavailable err={type(e).__name__}\n")
            return self._json({"ok": False,
                               "error": "channel module unavailable"}, 503)
        if not chan.enabled:
            # The attempt still happened: record the refusal so the row stops
            # claiming "never attempted" the moment the owner tries (X-1).
            try:
                chan.record_refusal("disabled")
            except Exception:  # noqa: BLE001 — a record must never block a 409
                pass
            return self._json({"ok": False,
                               "error": "route disabled in settings"}, 409)
        try:
            ok, reason = chan.configured()
        except Exception as e:  # noqa: BLE001 — status must not take the console down
            sys.stderr.write(f"channels send config check failed err={type(e).__name__}\n")
            return self._json({"ok": False,
                               "error": "channel config check unavailable"}, 503)
        if not ok:
            # reason names a slot/settings key only — never a value
            try:
                chan.record_refusal("unconfigured")
            except Exception:  # noqa: BLE001 — a record must never block a 409
                pass
            return self._json({"ok": False,
                               "error": reason or "route not configured"}, 409)
        try:
            sent = chan.send(target.strip(), text.strip())
        except Exception as e:  # noqa: BLE001 — contract says send never raises
            sys.stderr.write(f"channels send failed err={type(e).__name__}\n")
            sent = False
        if not sent:
            return self._json({"ok": False, "error": "delivery failed"}, 502)
        return self._json({"ok": True})

    def _handle_proactive_post(self) -> None:
        """POST /api/proactive — Bearer WEB_TOKEN; {action: more|mute, tag}.

        Cars P-A2/P-B (design §3.4/§3.7): the two owner controls that shape
        which interest tags may speak. The RULE is not implemented here —
        `mycore.proactive.tag_action` owns it (MUTE and MORE are mutually
        exclusive: `mute` adds the slug to `mute_tags` and takes it out of
        `tags`; `more` does the reverse, both deduplicated in existing order),
        and `mycore.proactive.normalize_tag` owns the slug grammar. The bot's
        MUTE/MORE buttons call the same rule; only the persistence differs
        (this surface keeps its validated whole-document save).

        The write goes through the SAME path every other settings write uses
        (validate_settings_patch -> _apply_clean_settings -> atomic write), so
        a downgrade/unknown-key refusal stays the documented failure mode, and
        the whole block is sent so no sibling field is ever clobbered. Every
        refusal answers with a field name and a shape, never a value."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action not in proactive.TAG_ACTIONS:
            return self._json({"error": "validation failed",
                               "details": ["action must be one of: "
                                           + "|".join(proactive.TAG_ACTIONS)]},
                              400)
        try:
            block = proactive.tag_action(
                action, doc.get("tag"),
                (load_settings().get("mycore") or {}).get("proactive"))
        except proactive.ProactiveError as e:
            return self._json({"error": "validation failed",
                               "details": [str(e)[:160]]}, 400)
        clean, errors = validate_settings_patch(
            {"mycore": {"proactive": block}})
        if errors:
            return self._json({"error": "validation failed",
                               "details": errors}, 400)
        code, body = self._apply_clean_settings(clean)
        if code != 200:
            return self._json(body, code)
        sys.stderr.write(f"proactive tag action={action} "
                         f"muted={len(block['mute_tags'])} "
                         f"tags={len(block['tags'])}\n")
        return self._json({"ok": True, "muted": list(block["mute_tags"]),
                           "tags": list(block["tags"]),
                           "changed": bool(body.get("changed"))})

    def _handle_menu_post(self) -> None:
        """POST /api/menu — Bearer WEB_TOKEN; {action: "clear" | "delete"}.

        Two writes, both about the counter file and nothing else:

        * `clear` deletes the file (design N12: deleting it IS the reset — no
          tombstone, no half-empty document), which also drops the derived
          shortcuts, so the card repaints from the read model afterwards.
        * `delete` forgets ONE shortcut (car N-C) and records the count it
          had, so the dog does not re-add what the owner just removed until
          the habit doubles (`mycore.menuusage.suppress`). `shortcut` must be
          a member of the closed template registry — anything else is a 400
          and ZERO writes.

        Nothing else is writable here: the switches go through the settings
        route like every other partition, so there is exactly one writer per
        document."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action == "delete":
            template = doc.get("shortcut")
            if not menuusage.valid_shortcut(template):
                return self._json(
                    {"error": "validation failed",
                     "details": ["shortcut must be one of: "
                                 + ", ".join(menuusage.TEMPLATE_NAMES)]},
                    400)
            try:
                res = menuusage.suppress(MYCORE_STATE_DIR, template,
                                         now=time.time())
            except Exception as e:  # noqa: BLE001 — honest class, no trace
                return self._json({"ok": False, "error": type(e).__name__}, 503)
            if not res.get("ok"):
                return self._json({"ok": False, "error": "write failed"}, 503)
            sys.stderr.write(f"menu delete shortcut={template} "
                             f"n={int(res.get('n') or 0)}\n")
            return self._json({"ok": True, "template": template,
                               "n": int(res.get("n") or 0)})
        if action != "clear":
            return self._json({"error": "validation failed",
                               "details": ["action must be: clear | delete"]},
                              400)
        try:
            res = menuusage.clear(MYCORE_STATE_DIR)
        except Exception as e:  # noqa: BLE001 — honest class, no traceback
            return self._json({"ok": False, "error": type(e).__name__}, 503)
        if not res.get("ok"):
            return self._json({"ok": False, "error": "write failed"}, 503)
        sys.stderr.write(f"usage clear removed={int(res.get('removed') or 0)}\n")
        return self._json({"ok": True, "removed": int(res.get("removed") or 0),
                           "top": [], "shortcuts": []})

    def _handle_federation_post(self) -> None:
        """POST /api/federation — Bearer WEB_TOKEN; the FRIENDS card's
        six writes (car F, F3).

        One rule above every branch: the OWNER is the only door. No agent
        path reaches this method, and `send` is the only branch that puts
        anything on a wire.

          generate  create the X25519 identity ONCE (private half into the
                    `secrets.env` slot, 0600; it is never returned)
          save      the whole `mycore.federation` block through the ONE
                    settings writer
          pair      paste one invitation line -> one peer row
          remove    drop one peer
          policy    manual | auto for one peer
          host      set one peer's dial host (what DISCOVER found)
          discover  resolve `_aidog.<domain>` TXT -> candidates (a HINT)
          send      one message right now, because the owner pressed SEND
          seal      one message as a sealed .aidog file in the outbox (F4)
          open      one .aidog file the owner carried here, into the thread

        Every write re-matches the listener to the block that just landed
        (off closes the port, a new peer opens it). No branch echoes a key,
        a message body or an invitation value: a refusal names the FIELD."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        from mycore import federation as fedmod
        from mycore import fedlink
        action = doc.get("action")
        if not isinstance(action, str) or action not in (
                "generate", "save", "pair", "remove", "policy", "host",
                "discover", "send", "seal", "open"):
            return self._json(
                {"error": "validation failed",
                 "details": ["action must be one of: generate | save | pair "
                             "| remove | policy | host | discover | send | "
                             "seal | open"]},
                400)
        if action == "generate":
            if fedmod.load_identity() is not None:
                return self._json({"error": "an identity already exists"}, 409)
            try:
                _private, slot_line, _addr = fedmod.generate_identity()
                write_env_slot(fedmod.KEY_ENV, slot_line.split("=", 1)[1])
            except Exception as e:  # noqa: BLE001 — type name only
                return self._json({"ok": False, "error": type(e).__name__}, 503)
            sys.stderr.write("federation identity generated\n")
            return self._json(dict(collect_federation(), ok=True))

        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        mc = stored.get("mycore")
        cfg, _why = fedmod.safe_config(
            mc.get("federation") if isinstance(mc, dict) else None)

        def persist(block: dict) -> bool:
            """Write the whole block, re-match the listener, answer errors
            here (True = the caller may answer success)."""
            code, body = self._apply_clean_settings(
                {"mycore": {"federation": block}})
            if code != 200:
                self._json(body, code)
                return False
            try:
                fedlink.activate()
            except Exception as e:  # noqa: BLE001 — never fail the save
                sys.stderr.write(
                    f"fedlink activate failed err={type(e).__name__}\n")
            return True

        def bad_addr(value, field: str = "addr") -> bool:
            if not isinstance(value, str) or not fedmod.ADDR_RE.match(value):
                self._json({"error": "validation failed",
                            "details": [f"{field} must be an aidog: address"]},
                           400)
                return True
            return False

        if action == "discover":
            # Car F (F5): `_aidog.<domain>` TXT -> a HINT, never a pairing.
            # The DNS record carries no key, so nothing here can create a
            # peer row: it names an address and where that address says it
            # dials. A record for an address this install already paired is
            # marked `paired`, which is exactly what the card's USE THIS HOST
            # button consumes. One query, one UDP packet (mycore.feddns).
            domain = doc.get("domain")
            if not isinstance(domain, str) or not domain.strip() \
                    or len(domain) > 253 or any(c.isspace() for c in domain):
                return self._json(
                    {"error": "validation failed",
                     "details": ["domain must be one hostname, ascii, at "
                                 "most 253 chars"]}, 400)
            from mycore import feddns
            try:
                found = feddns.discover(domain)
            except Exception as e:  # noqa: BLE001 — a socket never breaks a card
                sys.stderr.write("federation discover failed "
                                 f"err={type(e).__name__}\n")
                return self._json({"ok": False, "word": "internal",
                                   "candidates": []}, 502)
            paired = {str(r.get("addr")) for r in (cfg.get("peers") or [])}
            for row in found.get("candidates") or []:
                row["paired"] = row.get("addr") in paired
            sys.stderr.write("federation discover "
                             f"ok={int(bool(found.get('ok')))} "
                             f"word={found.get('word') or '-'} "
                             f"n={len(found.get('candidates') or [])}\n")
            return self._json(found)          # `ok`/`word` carries the verdict
        if action == "save":
            block = doc.get("block")
            if not isinstance(block, dict):
                return self._json({"error": "validation failed",
                                   "details": ["block must be an object"]},
                                  400)
            try:
                clean_block = fedmod.parse_config(block)
            except fedmod.FedError as e:
                return self._json({"error": "validation failed",
                                   "details": [str(e)]}, 400)
            if not persist(clean_block):
                return
            return self._json(dict(collect_federation(), ok=True))
        if action == "pair":
            try:
                info = fedmod.parse_invitation(doc.get("invite"))
            except fedmod.FedError as e:
                return self._json({"error": "validation failed",
                                   "details": [str(e)]}, 400)
            mine = fedmod.load_identity()
            if mine is not None and info["addr"] == mine["address"]:
                return self._json(
                    {"error": "validation failed",
                     "details": ["an invitation must come from another "
                                 "install"]}, 400)
            if fedmod.peer_row(cfg, info["addr"]) is not None:
                return self._json({"error": "already paired"}, 409)
            rows = list(cfg.get("peers") or [])
            if len(rows) >= fedmod.PEERS_MAX:
                return self._json(
                    {"error": "validation failed",
                     "details": [f"at most {fedmod.PEERS_MAX} peers are "
                                 "supported"]}, 400)
            rows.append({"addr": info["addr"], "name": info["name"],
                         "policy": "manual", "host": info["host"],
                         "added": int(time.time()),
                         # Car F4: the PUBLIC half rides along so a courier
                         # letter can be sealed offline. It is checked against
                         # the address on every read (federation.parse_config),
                         # so a tampered file cannot redirect a letter.
                         "key": fedmod.peer_key_text(info["public"])})
            if not persist(dict(cfg, peers=rows)):
                return
            sys.stderr.write(f"federation pair prefix={info['addr'][6:14]}\n")
            return self._json(dict(collect_federation(), ok=True))
        if action == "remove":
            addr = doc.get("addr")
            if bad_addr(addr):
                return
            rows = [r for r in (cfg.get("peers") or [])
                    if r.get("addr") != addr]
            if len(rows) == len(cfg.get("peers") or []):
                return self._json({"error": "not found"}, 404)
            if not persist(dict(cfg, peers=rows)):
                return
            sys.stderr.write(f"federation remove prefix={addr[6:14]}\n")
            return self._json(dict(collect_federation(), ok=True))
        if action == "policy":
            addr = doc.get("addr")
            policy = doc.get("policy")
            if bad_addr(addr):
                return
            if policy not in fedmod.POLICIES:
                return self._json(
                    {"error": "validation failed",
                     "details": ["policy must be one of: "
                                 + " | ".join(fedmod.POLICIES)]}, 400)
            current = cfg.get("peers") or []
            rows = [dict(r, policy=policy) if r.get("addr") == addr else r
                    for r in current]
            if not any(r.get("addr") == addr for r in current):
                return self._json({"error": "not found"}, 404)
            if not persist(dict(cfg, peers=rows)):
                return
            return self._json(dict(collect_federation(), ok=True))
        if action == "host":
            addr = doc.get("addr")
            host = doc.get("host")
            if bad_addr(addr):
                return
            if not isinstance(host, str):
                return self._json({"error": "validation failed",
                                   "details": ["host must be a string"]}, 400)
            clean_host = host.strip()
            if clean_host and (len(clean_host) > fedmod.HOST_MAX
                               or any(c.isspace() for c in clean_host)):
                return self._json(
                    {"error": "validation failed",
                     "details": ["host must be one token of at most "
                                 f"{fedmod.HOST_MAX} chars"]}, 400)
            current = cfg.get("peers") or []
            if not any(r.get("addr") == addr for r in current):
                return self._json({"error": "not found"}, 404)
            rows = [dict(r, host=clean_host) if r.get("addr") == addr else r
                    for r in current]
            if not persist(dict(cfg, peers=rows)):
                return
            sys.stderr.write(f"federation host prefix={addr[6:14]} "
                             f"set={int(bool(clean_host))}\n")
            return self._json(dict(collect_federation(), ok=True))
        if action in ("seal", "open"):
            # Car F4 — the courier's console half. `seal` writes ONE
            # envelope file into the outbox; `open` reads ONE file the owner
            # carried here and delivers it into the sender's thread as the
            # same untrusted block the wire lane writes. Neither branch
            # sends anything: the product brokers no delivery.
            from mycore import courier as couriermod
            if action == "seal":
                addr = doc.get("addr")
                text = doc.get("text")
                if bad_addr(addr):
                    return
                if not isinstance(text, str) or not text.strip():
                    return self._json(
                        {"error": "validation failed",
                         "details": ["text must be one non-empty letter"]},
                        400)
                gate = couriermod.file_allowed(cfg)
                if gate:
                    return self._json({"ok": False, "error": gate,
                                       "word": gate}, 400)
                sealed = couriermod.save_for_peer(cfg, addr, text)
                if not sealed.get("ok"):
                    reason = str(sealed.get("reason") or "write")
                    code = 400 if reason in ("off", "no_identity",
                                             "unknown_peer", "no_key",
                                             "empty_text", "too_long",
                                             "seal") else 502
                    return self._json({"ok": False, "error": reason,
                                       "word": reason}, code)
                sys.stderr.write("federation seal prefix=%s bytes=%d\n"
                                 % (addr[6:14], int(sealed.get("bytes") or 0)))
                return self._json({"ok": True, "name": sealed.get("name"),
                                   "bytes": int(sealed.get("bytes") or 0),
                                   "fp": sealed.get("fp") or "",
                                   "outbox": collect_courier_outbox()})
            name = doc.get("name")
            if not isinstance(name, str) or not name \
                    or len(name) > 120 or "/" in name or "\\" in name \
                    or name.startswith(".") or not name.endswith(
                        couriermod.SUFFIX):
                return self._json(
                    {"error": "validation failed",
                     "details": ["name must be one file name from the "
                                 "outbox, never a path"]}, 400)
            gate = couriermod.file_allowed(cfg)
            if gate:
                return self._json({"ok": False, "error": gate,
                                   "word": gate}, 400)
            opened = couriermod.open_file(cfg, couriermod.outbox_dir() / name)
            if not opened.get("ok"):
                reason = str(opened.get("reason") or "shape")
                code = 404 if reason == "missing" else 400
                return self._json({"ok": False, "error": reason,
                                   "word": reason}, code)
            sys.stderr.write("federation open prefix=%s bytes=%d\n"
                             % (str(opened.get("addr") or "")[6:14],
                                len(str(opened.get("text") or ""))))
            payload = dict(collect_federation(), ok=True)
            payload["opened"] = {"name": name,
                                 "addr": opened.get("addr"),
                                 "chars": len(str(opened.get("text") or ""))}
            return self._json(payload)
        # send
        addr = doc.get("addr")
        text = doc.get("text")
        if bad_addr(addr):
            return
        if not isinstance(text, str) or not text.strip():
            return self._json({"error": "validation failed",
                               "details": ["text must be one non-empty "
                                           "message"]}, 400)
        if len(text) > int(cfg.get("max_message_chars")
                           or fedmod.TEXT_MAX_CHARS):
            return self._json({"error": "validation failed",
                               "details": ["text is longer than "
                                           "max_message_chars"]}, 400)
        result = fedlink.dial(fedmod.load_identity(), cfg, addr, text,
                              max_chars=cfg.get("max_message_chars"))
        if result.get("ok"):
            sys.stderr.write(f"federation send prefix={addr[6:14]} "
                             f"bytes={int(result.get('bytes') or 0)}\n")
            return self._json({"ok": True,
                               "bytes": int(result.get("bytes") or 0),
                               "host": str(result.get("host") or ""),
                               "port": int(result.get("port") or 0)})
        reason = str(result.get("reason") or "send failed")
        code = 400 if reason in ("no_identity", "off", "unknown_peer",
                                 "no_host", "seal") else 502
        return self._json({"ok": False, "error": reason}, code)

    def _handle_migrate_post(self) -> None:
        """POST /api/migrate {source} — Bearer WEB_TOKEN; import one workspace.

        Car B-7. One branch, one write path: `mycore.migrate.apply` re-reads
        the source under its caps, puts memory into
        `data/imported/<label>-<stamp>/` (suppression-filtered) and promotes
        only lint-clean skills into `data/skills/`. The response carries counts,
        file names, slugs and rule ids — never a file body, never a credential
        value, never a configuration file (none is opened at all).
        """
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        source = doc.get("source", "auto")
        if not isinstance(source, str) or len(source) > 400:
            return self._json(
                {"error": "validation failed",
                 "details": ["source must be a string: auto | a directory | "
                             "a bare name"]}, 400)
        try:
            out = migrate_mod.apply(source or "auto", repo=REPO)
        except Exception as e:  # noqa: BLE001 — type name only, never a path
            return self._json({"error": f"import failed: {type(e).__name__}"},
                              500)
        if out.get("ok"):
            counts = out.get("counts") or {}
            sys.stderr.write(
                "migrate apply memory=%d persona=%d skills=%d skipped=%d\n"
                % (len((out.get("written") or {}).get("memory") or []),
                   len((out.get("written") or {}).get("persona") or []),
                   len(out.get("promoted") or []),
                   len(out.get("skipped") or [])))
            return self._json(out)
        reason = str(out.get("error") or "no workspace")
        code = 404 if reason in ("no workspace found", "directory not found",
                                 "not a workspace") else 400
        return self._json(out, code)

    def _handle_voice_probe(self) -> None:
        """POST /api/voice/probe — refresh the cast's voice list.

        Car V-A: the probe is the only part of the cast that touches the
        network, so it is an explicit action (the card's REFRESH) rather than
        something a page load triggers. Bearer-gated because it spends the
        owner's network; the answer carries counts and an error CLASS, never
        a URL or a path.
        """
        if not self._require_token():
            return
        try:
            res = voicecast.probe(force=True)
        except Exception as e:  # noqa: BLE001 — honest class, no traceback
            return self._json({"ok": False, "error": type(e).__name__}, 503)
        if not res.get("ok"):
            return self._json({"ok": False, "voices": res.get("voices", 0),
                               "cached": bool(res.get("cached")),
                               "error": str(res.get("error")
                                            or "probe failed")[:120]}, 503)
        return self._json({"ok": True, "voices": res.get("voices", 0),
                           "cached": bool(res.get("cached"))})

    def _handle_say(self) -> None:
        """Speech synthesis. JSON-only + same-origin Origin guard the write
        path; rate limit bounds the online-engine cost. The `edge` leg is
        tokenless (loopback console feature); the `byok` leg spends the
        OWNER's TTS credential, so it requires the WEB_TOKEN Bearer (P1-3).
        The spoken text never appears in any log line here (only status codes
        are logged by log_message)."""
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return self._json({"error": "Content-Type must be application/json"}, 415)
        origin = self.headers.get("Origin")
        if origin:
            try:
                host = urllib.parse.urlparse(origin).netloc.split("@")[-1].split(":")[0]
            except ValueError:
                host = ""
            if host not in ("127.0.0.1", "localhost", "::1"):
                return self._json({"error": "cross-origin request refused"}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._json({"error": "bad content-length"}, 400)
        if length <= 0:
            return self._json({"error": "empty body"}, 400)
        if length > MAX_BODY:
            return self._json({"error": f"body too large (max {MAX_BODY} bytes)"}, 413)
        try:
            doc = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json({"error": "invalid JSON body"}, 400)
        if not isinstance(doc, dict):
            return self._json({"error": "body must be a JSON object"}, 400)
        text = doc.get("text")
        lang = doc.get("lang", "en")
        if not isinstance(text, str) or not text.strip():
            return self._json({"error": "text is required"}, 400)
        if lang not in LANGS:
            return self._json({"error": "lang must be one of: " + "|".join(LANGS)}, 400)
        if len(text) > SAY_MAX_CHARS:
            return self._json({"error": f"text too long (max {SAY_MAX_CHARS} chars)"}, 400)
        # engine selection (car 4c): explicit {engine: edge|byok} beats the
        # settings media.tts_engine choice; absent both = "edge" (the original
        # chain, byte-for-byte unchanged). Validation happens before the rate
        # budget — a bad engine must not spend a synthesis slot.
        engine = doc.get("engine", "")
        if engine is None:
            engine = ""
        if not isinstance(engine, str):
            return self._json({"error": "engine must be one of: edge|byok"}, 400)
        say_settings = load_settings()
        say_media = (say_settings.get("media")
                     if isinstance(say_settings.get("media"), dict) else {})
        engine = engine.strip() or str(say_media.get("tts_engine") or "edge")
        if engine not in TTS_ENGINES:
            return self._json({"error": "engine must be one of: "
                               + "|".join(TTS_ENGINES)}, 400)
        # P1-3: the byok leg spends the OWNER's TTS credential and uploads
        # arbitrary text to their endpoint, so it sits behind the same
        # WEB_TOKEN gate every other owner-credential route uses (401 shape
        # identical to _require_token). The edge leg has no owner credential
        # in it and stays tokenless — the local voice UX does not regress.
        # Checked before the rate window: a refused request spends no budget.
        if engine == "byok" and not self._require_token():
            return
        text = sanitize_event_text(text)   # redact tokens/bearer/brand + strip
        if not text:
            return self._json({"error": "text empty after sanitization"}, 400)
        # Rate limit sits after validation: rejected requests must not spend
        # the online-engine budget (what we protect is the engine, not parsing).
        if not _say_rate_ok():
            self.send_response(429)
            self.send_header("Retry-After", str(int(SAY_RATE_WINDOW)))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            body = json.dumps({"error": "voice rate limit reached",
                               "retry_after_sec": int(SAY_RATE_WINDOW)}).encode()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if engine == "byok":
            # Honest failure only: unconfigured/upstream problems answer 503
            # with the real reason — we never pretend byok fell back to edge.
            try:
                audio, say_ctype = _synth_say_byok(text, say_settings)
            except RuntimeError as e:
                return self._json({"error": str(e)[:160]}, 503)
            return self._send(200, audio, say_ctype)
        if not tts.engine_available():
            return self._json({"error": "voice engine not installed"}, 503)
        # Car A-4/V-A: the story the owner picked decides the engine arguments.
        # A malformed block degrades to the shipped pair, never to silence.
        say_conv, say_err = conversation.safe_config(
            (say_settings.get("mycore") or {}).get("conversation")
            if isinstance(say_settings.get("mycore"), dict) else None)
        if say_err:
            sys.stderr.write(f"say config: {say_err}\n")
        say_lang = conversation.reply_lang(say_conv, lang)
        say_spec = conversation.voice_spec(
            say_conv, say_lang, available=voicecast.available())
        if say_spec.get("fallback"):
            sys.stderr.write(
                f"say voice absent: cast={say_spec.get('cast')} "
                f"lang={say_lang}\n")
        audio = None
        ctype = "audio/mpeg"
        try:
            audio = _synth_say(text, lang, say_spec)
        except RuntimeError as e:
            # Audit P2: the engine's stderr can name any path on this
            # machine — the full text stays in the SERVER log, the client
            # gets one fixed error class (no stderr line, no path, no argv).
            sys.stderr.write(f"say failed: {str(e)[:400]}\n")
            # car VOICE-5: macOS's built-in say is the offline fallback when
            # the online edge engine is unreachable/absent. A working local
            # engine is still a real answer, not a silent fake.
            if tts.local_say_available():
                try:
                    audio = tts.synth_local_say(text, lang, say_spec,
                                                cache_dir=SAY_DIR)
                    ctype = "audio/wav"
                except Exception as e2:  # noqa: BLE001
                    sys.stderr.write(
                        f"local say failed: {type(e2).__name__}\n")
            if audio is None:
                low = str(e).lower()
                cls = ("timeout" if "timed out" in low
                       else "unavailable" if "unavailable" in low
                       else "engine")
                return self._json({"error": "synthesis failed",
                                   "class": cls}, 502)
        if isinstance(audio, (bytes, bytearray)) and audio[:4] == b"RIFF":
            ctype = "audio/wav"
        return self._send(200, audio, ctype)

    def _handle_stt_install(self) -> None:
        """POST /api/stt/install — download the local speech model once.

        Bearer-gated write (starts a detached installer). Status is read from
        the same JSON the CLI writes; progress is polled by the console. The
        install never runs inline: a 163 MB download must not hold a request.
        """
        if not self._require_token():
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            return self._json({"error": f"body too large (max {MAX_BODY} bytes)"},
                              413)
        if length:
            self.rfile.read(length)
        try:
            from mycore import stt as _stt
        except Exception:  # noqa: BLE001
            return self._json({"error": "speech-to-text unavailable"}, 503)
        if _stt.sensevoice_ready():
            return self._json({"ok": True, "installed": True,
                               "state": "done"})
        # Avoid spawning a second installer while a live one is running.
        st = _stt.read_install_status()
        if st.get("state") == "running":
            pid = st.get("pid")
            alive = False
            if isinstance(pid, int) and pid > 0:
                try:
                    os.kill(pid, 0)
                    alive = True
                except OSError:
                    alive = False
            if alive:
                return self._json({"ok": True, "queued": False,
                                   "running": True}, 202)
        log = REPO / "data" / "stt_install.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            fh = open(log, "ab")
            try:
                env = dict(os.environ)
                env["PYTHONUTF8"] = "1"
                env["PYTHONIOENCODING"] = "utf-8"
                subprocess.Popen(
                    [sys.executable, "-m", "mycore.stt", "install"],
                    cwd=str(REPO), stdin=subprocess.DEVNULL,
                    stdout=fh, stderr=subprocess.STDOUT, env=env,
                    start_new_session=True, close_fds=True)
            finally:
                fh.close()
        except OSError as e:  # noqa: BLE001 — type name only
            sys.stderr.write(
                f"stt install queue failed err={type(e).__name__}\n")
            return self._json({"error": f"queue failed: {type(e).__name__}"},
                              500)
        sys.stderr.write("stt install queued\n")
        return self._json({"ok": True, "queued": True}, 202)

    def _handle_stt(self) -> None:
        """POST /api/stt — local speech-to-text (car 4c). Same local
        contract as the tokenless `edge` leg of /api/say: no bearer (the
        transcriber runs here, no owner credential is spent),
        loopback-only Origin, JSON nowhere in this path — the body IS the
        audio, read on the independent STT_MAX_BODY budget instead of
        MAX_BODY, and covered by its own sliding rate window. The transcriber
        is imported lazily (a parallel wave may not have landed it yet) and
        every failure answers with the real reason."""
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if not ctype.startswith("audio/"):
            return self._json({"error": "Content-Type must be an audio payload "
                               "(audio/webm, ogg, mpeg, wav, mp4)"}, 415)
        origin = self.headers.get("Origin")
        if origin:
            try:
                host = urllib.parse.urlparse(origin).netloc.split("@")[-1].split(":")[0]
            except ValueError:
                host = ""
            if host not in ("127.0.0.1", "localhost", "::1"):
                return self._json({"error": "cross-origin request refused"}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._json({"error": "bad content-length"}, 400)
        if length <= 0:
            return self._json({"error": "empty body"}, 400)
        if length > STT_MAX_BODY:
            return self._json({"error": f"audio too large "
                               f"(max {STT_MAX_BODY} bytes)"}, 413)
        data = self.rfile.read(length)
        if not data:
            return self._json({"error": "empty body"}, 400)
        if not _stt_rate_ok():
            self.send_response(429)
            self.send_header("Retry-After", str(int(STT_RATE_WINDOW)))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            body = json.dumps({"error": "transcription rate limit reached",
                               "retry_after_sec": int(STT_RATE_WINDOW)}).encode()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        stt_settings = load_settings()
        stt_media = (stt_settings.get("media")
                     if isinstance(stt_settings.get("media"), dict) else {})
        model = str(stt_media.get("stt_model") or "auto")
        engine = str(stt_media.get("stt_engine") or "auto")
        language = str(stt_media.get("stt_language") or "auto")
        try:
            from mycore import stt as _stt   # lazy: lands with the media wave
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"stt import failed err={type(e).__name__}\n")
            return self._json({"error": "speech-to-text unavailable "
                               "(stt module not loaded)"}, 503)
        try:
            up = bool(_stt.available())
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"stt probe failed err={type(e).__name__}\n")
            return self._json({"error": f"speech-to-text unavailable "
                               f"({type(e).__name__})"}, 503)
        if not up:
            return self._json({"error": "speech-to-text unavailable "
                               "(local model weights not present)"}, 503)
        try:
            res = _stt.transcribe(data, engine=engine, model=model,
                                 language=language)
        except Exception as e:  # noqa: BLE001
            # Audit P2: the transcriber's message can name a model path or
            # a temp file — full text to the SERVER log only; the client
            # gets a fixed class word. The status rule is unchanged
            # (SttError = bad/undecodable audio -> 422; anything else, and
            # an "unavailable" SttError, is server-side -> 503).
            reason = str(e).strip() or type(e).__name__
            sys.stderr.write(f"stt failed {type(e).__name__}: "
                             f"{reason[:400]}\n")
            unavail = "unavailable" in reason.lower()
            code = 503 if (type(e).__name__ != "SttError"
                           or unavail) else 422
            if code == 503:
                return self._json({"error": "transcription unavailable",
                                   "class": "unavailable"}, 503)
            return self._json({"error": "audio could not be transcribed",
                               "class": "bad-audio"}, 422)
        try:
            text = str(res.get("text") or "")
            lang = str(res.get("language") or "")
            dur = float(res.get("duration") or 0.0)
            # Which engine actually heard the clip (car VOICE-2): the console
            # shows it, because "auto" that silently means whisper-small is
            # exactly the ambiguity this car exists to end.
            heard = str(res.get("engine") or "")
        except (AttributeError, TypeError, ValueError):
            return self._json({"error": "speech-to-text returned an "
                               "unexpected result"}, 503)
        if dur > STT_MAX_DURATION:
            return self._json({"error": f"audio too long ({dur:.0f}s — "
                               f"limit {STT_MAX_DURATION}s)"}, 422)
        # Car VOICE-3: what the ears can say about their own answer, from facts
        # this call already has. Pure arithmetic in mycore.stt (no second model
        # call, no stored text). An older module simply has no judge, and then
        # the key is ABSENT rather than false — a console must not call a
        # transcript doubtful because the server is old.
        quality = None
        try:
            with _stt_last_lock:
                previous = str(_stt_last.get("text") or "")
                if text.strip():
                    _stt_last["text"] = text.strip()
            judge = getattr(_stt, "judge", None)
            if callable(judge):
                quality = judge(text, duration=dur, engine=heard,
                                model=str(res.get("model") or ""),
                                previous=previous)
        except Exception as e:  # noqa: BLE001 — a verdict never breaks a clip
            sys.stderr.write(f"stt judge failed err={type(e).__name__}\n")
            quality = None
        out = {"text": text.strip(), "language": lang,
               "duration": round(max(dur, 0.0), 3),
               "engine": heard,
               "model": str(res.get("model") or "")}
        if quality is not None:
            out["quality"] = quality
        return self._json(out)

    def _handle_image(self) -> None:
        """POST /api/image — image trial panel (car 4c). Bearer WEB_TOKEN;
        the prompt stays in-process (never logged); upstream failures map to
        honest 503 (unconfigured) / 502 (upstream) / 500 (unexpected)."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        prompt = doc.get("prompt")
        size = doc.get("size", "1024x1024")
        if not isinstance(prompt, str) \
                or not (1 <= len(prompt.strip()) <= IMAGE_MAX_PROMPT):
            return self._json({"error": f"prompt must be a string of "
                               f"1..{IMAGE_MAX_PROMPT} chars"}, 400)
        if size is None:
            size = "1024x1024"
        if not isinstance(size, str) or not re.fullmatch(r"\d{2,5}x\d{2,5}",
                                                         size.strip()):
            return self._json({"error": "size must be WxH (e.g. 1024x1024)"}, 400)
        try:
            from mycore import imagegen as _imagegen  # lazy (parallel wave)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"imagegen import failed err={type(e).__name__}\n")
            return self._json({"error": "image generation unavailable "
                               f"({type(e).__name__})"}, 503)
        try:
            ok, reason = _imagegen.configured()
        except Exception as e:  # noqa: BLE001
            return self._json({"error": "image config check unavailable "
                               f"({type(e).__name__})"}, 503)
        if not ok:
            why = sanitize_event_text(str(reason or "") or "not configured")[:160]
            return self._json({"error": why}, 503)
        try:
            paths = _imagegen.generate(prompt.strip(), size=size.strip())
            # Panel images are console-local previews: drop them from the
            # module outbox so they never accumulate here (the TG service
            # drains ITS own process copy; nothing consumes web's one).
            _imagegen.drain_outbox()
        except Exception as e:  # noqa: BLE001
            reason = sanitize_event_text(str(e).strip() or type(e).__name__)[:160]
            code = 502 if type(e).__name__ == "ImageError" else 500
            return self._json({"error": reason}, code)
        images: list[dict] = []
        for p in paths or []:
            name = Path(str(p)).name
            if IMAGE_NAME_RE.match(name):
                images.append({"name": name, "url": "/api/media/" + name})
        return self._json({"images": images})

    def _handle_exchange_quote(self) -> None:
        """GET /api/exchange/quote?venue=<key>&symbol=<sym> — W1 public
        market probe. READ-ONLY public data only: account reads (portfolio /
        orders) never reach HTTP in this car. Answers 200 {venue, symbol,
        lines} where `symbol` echoes the requested pair or the venue's
        default; ExchangeError (unknown venue, bad symbol, dead upstream,
        missing slot) -> 400 {error} with an honest message that names slots
        but never carries a value; its OWN sliding window (10/60s) -> 429."""
        if not _exchange_quote_rate_ok():
            return self._json({"error": "rate limited"}, 429)
        try:
            from mycore import exchanges as _exchanges
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"exchange quote import failed err={type(e).__name__}\n")
            return self._json({"error": "exchange module unavailable"}, 503)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        venue = (query.get("venue") or [""])[0].strip()
        symbol = (query.get("symbol") or [""])[0].strip() or None
        try:
            text = _exchanges.quote(venue, symbol, timeout=10.0)
        except _exchanges.ExchangeError as e:
            return self._json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001 — never a 500 on a probe
            sys.stderr.write(f"exchange quote failed err={type(e).__name__}\n")
            return self._json({"error": "exchange probe failed"}, 502)
        # reported symbol: the request's, else the venue's default from the
        # catalog (names only — never a credential, never a slot value).
        if not symbol:
            for row in _exchanges.catalog():
                if isinstance(row, dict) and row.get("key") == venue:
                    symbol = str(row.get("symbol") or "")
                    break
        lines = [ln for ln in str(text).splitlines() if ln.strip()]
        return self._json({"venue": venue, "symbol": symbol or "",
                           "lines": lines})

    def _handle_exchange_scope(self) -> None:
        """GET /api/exchange/scope?venue=<key> — the OBSERVED key scope
        (audit #11 candidate 1). The venue is asked, with the owner's own
        key, what that key is granted; the answer is reduced to whitelisted
        names and booleans before it leaves the module. READ-ONLY by
        construction: three account-permission queries, no order path, no
        transfer path, no key echo. Answers 200 {venue, observed, requested,
        flags}; an unknown venue -> 400; a venue without a key -> 200 with
        state 'not_configured' (honest, and no request is sent); its own
        sliding window (6/60s) -> 429."""
        # P1-3: every venue probe is SIGNED with the owner's exchange key,
        # so the whole endpoint is owner-credential surface -> Bearer first,
        # before the rate window is spent (401 shape identical to
        # _require_token). An unauthenticated caller never reaches a venue.
        if not self._require_token():
            return
        if not _exchange_scope_rate_ok():
            return self._json({"error": "rate limited"}, 429)
        try:
            from mycore import exchange_scope as _scope
            from mycore import exchanges as _exchanges
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"exchange scope import failed err={type(e).__name__}\n")
            return self._json({"error": "exchange scope module unavailable"},
                              503)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        venue = (query.get("venue") or [""])[0].strip().lower()
        if venue not in _scope.SCOPED_VENUES:
            return self._json(
                {"error": "unknown venue",
                 "details": ["venue must be one of: " +
                             ", ".join(_scope.SCOPED_VENUES)]}, 400)
        try:
            result = _scope.probe(
                venue, transport=_exchanges._urllib_transport, timeout=12.0)
        except Exception as e:  # noqa: BLE001 — never a 500 on a probe
            sys.stderr.write(f"exchange scope failed err={type(e).__name__}\n")
            return self._json({"error": "scope probe failed"}, 502)
        return self._json(result)

    def _handle_quotes(self) -> None:
        """GET /api/quotes?market=cn|us&symbol=<sym> — Extensions car (Phase B):
        keyless READ-ONLY public quotes. cn -> Sina (GBK + mandatory Referer),
        us -> Yahoo chart JSON; AIDOG_QUOTES_URL swaps the ADAPTER for a mock
        (offline smoke). Answers 200 {ok, market, symbol, name, price, change,
        pct, currency, ts, source} with honest failures — 400 invalid
        market/format (rejected before any network I/O), 404 unknown symbol,
        502 upstream refused or shapeless, 504 upstream timeout — and never a
        fabricated number. Budget: its OWN 10/60s window -> 429, spent only by
        requests that actually reach an upstream (a 400 is free local work),
        so this route can never drain the STT, /api/say or exchange-probe
        windows."""
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        market = (query.get("market") or [""])[0].strip().lower()
        raw_symbol = (query.get("symbol") or [""])[0].strip()
        if market not in ("cn", "us"):
            return self._json(
                {"error": "invalid market",
                 "details": ["market must be one of cn|us"]}, 400)
        symbol = raw_symbol.lower() if market == "cn" else raw_symbol
        if not _quotes_symbol_ok(market, symbol):
            want = ("sh600519 — prefix sh|sz|bj plus 6 digits" if market == "cn"
                    else "AAPL — 1..10 letters, dots or dashes")
            return self._json(
                {"error": "invalid symbol",
                 "details": [f"symbol must look like {want}"]}, 400)
        mock = os.environ.get("AIDOG_QUOTES_URL", "").strip()
        if not _quotes_rate_ok():
            return self._json({"error": "rate limited"}, 429)
        try:
            if mock:
                doc = quotes_mock(mock, market, symbol)
            elif market == "cn":
                doc = quotes_cn(symbol)
            else:
                doc = quotes_us(symbol)
        except QuotesError as e:
            return self._json({"error": e.message}, e.code)
        except Exception as e:  # noqa: BLE001 — a probe never answers 500
            sys.stderr.write(f"quotes failed market={market} "
                             f"err={type(e).__name__}\n")
            return self._json({"error": "quote fetch failed"}, 502)
        return self._json(doc)

    def _handle_exchange_plans(self) -> None:
        """GET /api/exchange/plans — the stored W2 plans, newest first.
        Read, no token (same contract as every GET): the payload carries
        plan parameters and counters only, never a credential. Fail-soft:
        an unavailable plan store answers 503 {error}, never a 500."""
        try:
            from mycore import exchanges as _exchanges
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"exchange plans import failed err={type(e).__name__}\n")
            return self._json({"error": "plan store unavailable"}, 503)
        try:
            plans = _exchanges.plans_list()
            baseline = _exchanges.activity_baseline()
        except Exception as e:  # noqa: BLE001 — store trouble = honest 503
            sys.stderr.write(f"exchange plans list failed err={type(e).__name__}\n")
            return self._json({"error": "plan store unavailable"}, 503)
        return self._json({"plans": plans, "activity": baseline})

    def _handle_exchange_plan_decide(self, plan_id: str) -> None:
        """POST /api/exchange/plans/<id> — THE approval surface (W2).
        Bearer WEB_TOKEN first (the model has no token and therefore no
        approve path), then {action: approve|reject|cancel}. An unknown
        plan id is a 404, every other ExchangeError a 400 carrying the
        module's honest text verbatim. The token value never appears in a
        response, a log line, or an exception."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if not isinstance(action, str) \
                or action not in ("approve", "reject", "cancel"):
            return self._json(
                {"error": "invalid action",
                 "details": ["action must be one of approve|reject|cancel"]},
                400)
        pid = str(urllib.parse.unquote(plan_id) or "").strip()
        if not pid:
            return self._json({"error": "not found"}, 404)
        try:
            from mycore import exchanges as _exchanges
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"exchange plan decide import failed "
                             f"err={type(e).__name__}\n")
            return self._json({"error": "plan store unavailable"}, 503)
        if action == "approve":
            # Car V-2: the money approval needs a second signature, and this
            # route is not allowed to give one. A signed record for exactly
            # this plan and digest is CONSUMED here; anything else answers
            # 409 with the one command that signs it. Reject/cancel stay
            # un-gated on purpose: saying no must never be harder than yes.
            stop = self._broker_gate_for_exchange(_exchanges, pid)
            if stop is not None:
                return stop
        try:
            plan = _exchanges.plan_decide(pid, action, decided_by="console")
        except _exchanges.ExchangeError as e:
            msg = str(e)
            if msg.startswith("unknown plan_id"):
                return self._json({"error": msg}, 404)
            return self._json({"error": msg}, 400)
        except Exception as e:  # noqa: BLE001 — store trouble, not a 500
            sys.stderr.write(f"exchange plan decide failed err={type(e).__name__}\n")
            return self._json({"error": "plan decision failed"}, 502)
        return self._json({"plan": plan})

    # ------------------------------------ car C: agent settings plans ------
    def _handle_agent_settings_plans(self) -> None:
        """GET /api/agent/settings-plans — the owner-facing approval list
        (car C, agent foundation). Read face like the exchange plans: newest
        first, with a DRY validation verdict per pending plan — the SAME
        validate_settings_patch a hand-typed save runs — so the owner sees
        an invalid proposal honestly BEFORE clicking. Settings keys only,
        never a credential (settings.json holds none by design)."""
        try:
            from mycore import agentplan as _agentplan
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"agent plans import failed err={type(e).__name__}\n")
            return self._json({"error": "plan store unavailable"}, 503)
        rows: list[dict] = []
        try:
            for row in _agentplan.summarize():
                valid, errors = None, []
                if row.get("status") == "pending":
                    plan = _agentplan.get_plan(str(row.get("id") or ""))
                    _clean, errs = validate_settings_patch(
                        plan.get("patch") if plan else None)
                    valid = not errs
                    errors = errs[:4]
                rows.append({**row, "valid": valid, "errors": errors})
        except Exception as e:  # noqa: BLE001 — store trouble, not a 500
            sys.stderr.write(f"agent plans read failed err={type(e).__name__}\n")
            return self._json({"error": "plan store unreadable"}, 502)
        return self._json({"plans": rows})

    def _handle_fleet_plan_decision(self, plan_id: str) -> None:
        """POST /api/fleet/plans/<id> — the owner's sign-off for a
        write-capable clone fleet (Need-B P1b). Bearer first (the model has
        no token and therefore no approve path), then
        {action: approve|reject|cancel}. An approval authorizes ONE dispatch
        and is consumed by it. Unknown id 404, closed plan 409."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if not isinstance(action, str) or action not in (
                "approve", "reject", "cancel"):
            return self._json(
                {"error": "invalid action",
                 "details": ["action must be one of approve|reject|cancel"]},
                400)
        pid = str(urllib.parse.unquote(plan_id) or "").strip()
        try:
            from mycore import fleetplan as _fleetplan
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"fleet plans import failed err={type(e).__name__}\n")
            return self._json({"error": "plan store unavailable"}, 503)
        if action == "approve":
            stop = self._broker_gate_for_fleet(_fleetplan, pid)
            if stop is not None:
                return stop
        plan, err = _fleetplan.decide(pid, action, doc.get("digest"))
        if plan is None:
            code = {"unknown plan id": 404, _fleetplan.UNAVAILABLE: 503}.get(err, 409)
            return self._json({"error": err or "decision failed"}, code)
        return self._json({"ok": True, "plan_id": pid,
                           "status": plan.get("status")})

    def _handle_agent_settings_plan_decide(self, plan_id: str) -> None:
        """POST /api/agent/settings-plans/<id> — THE approval surface (car C).
        Bearer first (the model has no token and therefore no approve path),
        then {action: approve|reject}. Approve RE-VALIDATES the stored patch
        through validate_settings_patch — the same validator as a hand-typed
        save — and applies it through the same write core; an invalid plan
        is refused with the validator's honest details and STAYS pending
        (the owner can reject it). Unknown id 404, closed plan 409."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if not isinstance(action, str) or action not in ("approve", "reject"):
            return self._json(
                {"error": "invalid action",
                 "details": ["action must be one of approve|reject"]}, 400)
        pid = str(urllib.parse.unquote(plan_id) or "").strip()
        try:
            from mycore import agentplan as _agentplan
        except Exception as e:  # noqa: BLE001 — module absent = honest 503
            sys.stderr.write(f"agent plans import failed err={type(e).__name__}\n")
            return self._json({"error": "plan store unavailable"}, 503)
        plan = _agentplan.get_plan(pid)
        if plan is None:
            return self._json({"error": "unknown plan id"}, 404)
        if plan.get("status") != "pending":
            return self._json(
                {"error": f"plan is {plan.get('status')}, not pending"}, 409)
        if action == "reject":
            ok, err = _agentplan.record(pid, "rejected",
                                        result="rejected by owner")
            if not ok:
                return self._json({"error": err or "reject failed"}, 409)
            return self._json({"ok": True, "plan_id": pid,
                               "status": "rejected"})
        # approve: re-validate, then apply through the SAME write core
        clean, errors = validate_settings_patch(plan.get("patch"))
        if errors:
            return self._json({"error": "validation failed",
                               "details": errors[:6], "plan_id": pid}, 400)
        detail = _reject_literal_mcp_headers(plan.get("patch"))
        if detail:
            return self._json({"error": "validation failed",
                               "details": [detail], "plan_id": pid}, 400)
        code, body = self._apply_clean_settings(clean)
        if code != 200:
            return self._json(body, code)
        _agentplan.record(pid, "approved",
                          result="changed" if body.get("changed")
                                 else "no change")
        return self._json({"ok": True, "plan_id": pid,
                           "changed": bool(body.get("changed"))})

    def _serve_media(self, name: str) -> None:
        """GET /api/media/<name> — one generated image, and nothing else:
        the name must match the [A-Za-z0-9_.-] whitelist, resolve to a file
        DIRECTLY inside data/images/ (parent check kills traversal), and carry
        a known image suffix. Anything else is a plain 404."""
        if not IMAGE_NAME_RE.match(name):
            return self._json({"error": "not found"}, 404)
        try:
            root = MEDIA_DIR.resolve()
            target = (root / name).resolve()
            if target.parent != root or not target.is_file():
                return self._json({"error": "not found"}, 404)
            mime = MEDIA_MIME.get(target.suffix.lower())
            if mime is None:
                return self._json({"error": "not found"}, 404)
            data = target.read_bytes()
        except OSError:
            return self._json({"error": "not found"}, 404)
        self._send(200, data, mime)

    def _handle_control(self) -> None:
        """POST /api/control {action: stop|pause|resume[, reason]} — Bearer.
        STOP cancels active Console Chat requests in this web process only;
        PAUSE/RESUME remain persisted cross-surface turn gates."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        action = doc.get("action")
        if action not in ("stop", "pause", "resume"):
            return self._json({
                "error": "validation failed",
                "details": ["action must be one of: stop | pause | resume"]},
                400)
        reason = doc.get("reason")
        if reason is not None and (
                not isinstance(reason, str) or len(reason) > 200
                or any(ord(c) < 32 and c not in "\t" for c in reason)):
            return self._json({
                "error": "validation failed",
                "details": ["reason must be a single line of at most 200 chars"]},
                400)
        if action == "stop":
            if not stop_console_turn():
                return self._json({"error": "no active console chat turn"}, 409)
            return self._json({"ok": True, "action": action,
                               "scope": "console_chat"})
        try:
            if action == "pause":
                state = leash.pause(str(reason or "manual"))
            else:
                state = leash.resume()
        except OSError:
            return self._json({"error": "control state write failed"}, 500)
        sys.stderr.write(f"control action={action} paused={int(state['paused'])} "
                         f"stop_seq={state['stop_seq']}\n")
        return self._json({"ok": True, "action": action, "control": {
            "paused": state["paused"], "reason": state["reason"],
            "since": state["since"], "stop_seq": state["stop_seq"]}})

    def _handle_outbound_proxy_test(self) -> None:
        """POST /api/outbound_proxy/test — Bearer (car H §3.4). One live
        diagnostic fetch THROUGH the owner's configured proxy (fail-closed
        path, 8s ceiling) -> {ok, reason_word, ms}. Any HTTP status counts
        as ok; an off block answers the honest word "disabled", an unusable
        URL "bad_url". A body is OPTIONAL (bare POST = the owned default
        target, which is what the skill documents); `{"target": ...}` may
        override it — bearer-gated loopback, http(s) only (enforced by
        outbound_probe), no credential attached to the target request. The
        proxy URL is never echoed in any outcome."""
        if not self._require_token():
            return
        doc: dict = {}
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > 0:
            parsed = self._read_json_body()
            if parsed is None:
                return          # _read_json_body already answered (400/413)
            doc = parsed
        raw_target = doc.get("target")
        target = raw_target if isinstance(raw_target, str) else SKILLS_REMOTE_URL
        return self._json(outbound_probe(target, timeout=8.0))

    def _handle_skill_preview(self) -> None:
        """POST /api/skills/preview {slug, source?} — read-only pre-install
        review (description, file manifest, source, scan findings). Any
        non-staged source is refused; a revoked slug reports revoked: true."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        slug = doc.get("slug")
        if not isinstance(slug, str) or not SKILL_SLUG_RE.match(slug):
            return self._json({"error": "validation failed",
                               "details": ["slug must be a lowercase "
                                           "hyphenated id"]}, 400)
        entry = next((r for r in (_skills_remote_ladder().get("skills") or [])
                      if isinstance(r, dict) and r.get("slug") == slug), None)
        allowed, why = skillguard.source_allowed(doc, entry)
        if not allowed:
            return self._json({"error": "source refused",
                               "details": [why]}, 403)
        pkg = SKILLS_PACKAGES_DIR / slug
        if not pkg.is_dir() or pkg.resolve().parent != SKILLS_PACKAGES_DIR.resolve():
            review = {"slug": slug, "ok": False, "reason": "package_missing",
                      "revoked": skillguard.is_revoked(slug),
                      "files": [], "findings": [], "source": "staged"}
            return self._json({"review": review}, 404)
        review = skillguard.review_package(
            pkg, slug, source=str(doc.get("source") or "staged"))
        return self._json({"review": review})

    def _handle_skill_install(self) -> None:
        """POST /api/skills/install {slug} — Bearer (car H §3.2; owner
        rulings Q1=A staged source, Q2=A one click). The whole action is a
        file copy from the staged package that shipped with this release:
        no network, no execution, deny-by-default on the slug (catalog
        membership first — a slug outside the official catalog can never
        land on disk). The response carries counts and words only, never a
        path."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        slug = doc.get("slug")
        if not isinstance(slug, str) or not SKILL_SLUG_RE.match(slug):
            return self._json({"error": "validation failed",
                               "details": ["slug must be a lowercase "
                                           "hyphenated id"]}, 400)
        rows = _skills_remote_ladder().get("skills") or []
        entry = next((r for r in rows if isinstance(r, dict)
                      and r.get("slug") == slug), None)
        if entry is None:
            return self._json({"error": "not found",
                               "details": ["slug is not in the official "
                                           "catalog"]}, 404)
        allowed, why = skillguard.source_allowed(doc, entry)
        if not allowed:
            return self._json({"error": "source refused",
                               "details": [why]}, 403)
        if entry.get("install_status") == "bundled" or \
                (REPO / "overlay" / "skills" / slug).is_dir():
            return self._json({"error": "conflict",
                               "details": ["bundled skills ship mounted "
                                           "already"]}, 409)
        pkg = SKILLS_PACKAGES_DIR / slug
        target = SKILLS_INSTALLED_DIR / slug
        if not pkg.is_dir() or pkg.resolve().parent != SKILLS_PACKAGES_DIR.resolve():
            return self._json({"error": "unavailable",
                               "details": ["staged package is not shipped "
                                           "with this release"]}, 409)
        review = skillguard.review_package(
            pkg, slug, source=str(doc.get("source") or "staged"))
        if not review.get("ok"):
            return self._json({"error": "review failed",
                               "details": [str(review.get("reason") or "blocked")],
                               "review": review}, 409)
        if target.exists():
            return self._json({"error": "conflict",
                               "details": ["already installed"]}, 409)
        try:
            SKILLS_INSTALLED_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copytree(pkg, target)
        except OSError as e:  # noqa: BLE001 — type word only, no path
            return self._json({"error": f"install failed: {type(e).__name__}"},
                              500)
        files = sum(1 for p in target.rglob("*") if p.is_file())
        sys.stderr.write(f"skills install slug={slug} files={files}\n")
        return self._json({"ok": True, "slug": slug, "files": files,
                           "source": "staged", "review": review})

    def _handle_skill_uninstall(self) -> None:
        """POST /api/skills/uninstall {slug} — Bearer (car H §3.2). Deletes
        ONLY under data/skills — the target must resolve inside that root,
        so the shipped overlay is untouchable by construction. Bundled
        skills answer an honest 404 (not installed): they are disabled via
        the toggle, never removed."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        slug = doc.get("slug")
        if not isinstance(slug, str) or not SKILL_SLUG_RE.match(slug):
            return self._json({"error": "validation failed",
                               "details": ["slug must be a lowercase "
                                           "hyphenated id"]}, 400)
        target = SKILLS_INSTALLED_DIR / slug
        try:
            inside = target.resolve().parent == SKILLS_INSTALLED_DIR.resolve()
        except OSError:
            inside = False
        if not target.is_dir() or not inside:
            return self._json({"error": "not found",
                               "details": ["not installed"]}, 404)
        files = sum(1 for p in target.rglob("*") if p.is_file())
        try:
            shutil.rmtree(target)
        except OSError as e:  # noqa: BLE001 — type word only
            return self._json({"error": f"remove failed: {type(e).__name__}"},
                              500)
        sys.stderr.write(f"skills uninstall slug={slug} files={files}\n")
        return self._json({"ok": True, "slug": slug, "removed": files})

    def _handle_skill_toggle(self) -> None:
        """POST /api/skills/toggle {slug, enabled} — Bearer (car H §3.2).
        Writes settings.skills.disabled through the settings grammar and the
        single file writer (deep_merge replaces the list), so the Settings
        view's dirty tracking stays the only OTHER writer and nothing here
        can persist an unvalidated shape. Idempotent; responds with the full
        new list so the card can repaint without a refetch."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        slug = doc.get("slug")
        if not isinstance(slug, str) or not SKILL_SLUG_RE.match(slug):
            return self._json({"error": "validation failed",
                               "details": ["slug must be a lowercase "
                                           "hyphenated id"]}, 400)
        enabled = doc.get("enabled")
        if not isinstance(enabled, bool):
            return self._json({"error": "validation failed",
                               "details": ["enabled must be a boolean"]}, 400)
        current = _skills_disabled()
        # D-10 (car A-2 stress): the slug must NAME something. A typo used to
        # be accepted with 200 and written into settings.skills.disabled — a
        # dangling id that would silently switch off a skill installed under
        # that name later. An id already in the deny-list is still accepted
        # so a stale entry (its skill deleted from disk) can be cleaned up.
        known = {s.get("slug") or s.get("id")
                 for s in (collect_skills().get("skills") or [])}
        if slug not in known and slug not in current:
            return self._json({"error": "not found",
                               "details": ["no skill with that slug"]}, 404)
        if enabled:
            want = [s for s in current if s != slug]
        else:
            want = current if slug in current else [*current, slug]
        clean, errors = validate_settings_patch({"skills": {"disabled": want}})
        if errors:
            return self._json({"error": "validation failed",
                               "details": errors}, 400)
        code, body = self._apply_clean_settings(clean)
        if code >= 400:
            return self._json(body, code)
        return self._json({"ok": True, "slug": slug, "enabled": enabled,
                           "disabled": want})

    def _handle_settings_write(self) -> None:
        """Validated, idempotent settings write. The token value never appears
        in any response, log line, or exception message."""
        token = read_env_slot("WEB_TOKEN")
        if not token:
            return self._json({"error": "WEB_TOKEN not configured in secrets.env"}, 503)
        auth = self.headers.get("Authorization", "")
        provided = auth[7:] if auth.startswith("Bearer ") else ""
        if not provided or not hmac.compare_digest(provided.encode(), token.encode()):
            return self._json({"error": "unauthorized"}, 401)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._json({"error": "bad content-length"}, 400)
        if length <= 0:
            return self._json({"error": "empty body"}, 400)
        if length > MAX_BODY:
            return self._json({"error": f"body too large (max {MAX_BODY} bytes)"}, 413)
        try:
            patch = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json({"error": "invalid JSON body"}, 400)
        # P1-1 write hardening: a literal credential in an MCP header is
        # refused here, before the merge — the reason names the rule, never
        # the value.
        detail = _reject_literal_mcp_headers(patch)
        if detail:
            return self._json({"error": "validation failed",
                               "details": [detail]}, 400)
        clean, errors = validate_settings_patch(patch)
        if errors:
            return self._json({"error": "validation failed", "details": errors}, 400)
        code, body = self._apply_clean_settings(clean)
        return self._json(body, code)

    def _apply_clean_settings(self, clean: dict) -> tuple[int, dict]:
        """THE settings write core (shared by the console save and the car-C
        agent-plan approve): merge onto the RAW stored document — never onto
        load_settings()'s filtered view (bug fix §1.7): an unknown hand-
        written key must survive a console save. GET keeps the validated
        view (fail-closed display); only the validated patch is written."""
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        # P1-1: a patch that echoes the projection's `<redacted>` placeholder
        # means "keep the stored value" — resolve it against the document we
        # are merging onto, so a console save can never clobber a real
        # credential with its own display form.
        clean, redact_err = _unredact_settings_patch(clean, stored)
        if redact_err:
            return 400, {"error": "validation failed",
                         "details": [redact_err]}
        merged = deep_merge(stored, clean)
        changed = merged != stored
        if changed:
            try:
                atomic_write_json(SETTINGS_FILE, merged)
            except OSError as e:  # noqa: BLE001
                return 500, {"error": f"persist failed: {type(e).__name__}"}
            sys.stderr.write(f"settings updated keys={','.join(sorted(clean))}\n")
            mc_patch = clean.get("mycore")
            if isinstance(mc_patch, dict) and "federation" in mc_patch:
                # Car F (F2b/F3): the inbound listener matches the block that
                # just landed — off closes the port, a first peer opens it.
                # Best effort: a bind failure is one stderr line naming the
                # error class, never a failed settings save.
                try:
                    from mycore import fedlink as _fedlink
                    _fedlink.activate()
                except Exception as e:  # noqa: BLE001
                    sys.stderr.write(
                        f"fedlink activate failed err={type(e).__name__}\n")
            if isinstance(mc_patch, dict) and "session_prune_days" in mc_patch:
                # X12: applying the switch prunes now (force beats the hourly
                # lazy cadence — the operator just asked for it).
                session_prune_view(force=True)
            # 0.5.122 (novice item: the console and the bot kept two
            # disconnected language stores): a CHANGED language pick is the
            # user's own action, so it is mirrored into the bot's one file —
            # <state>/lang.json. Only on a real change (a save that merely
            # re-sends the current language never touches the bot), only for a
            # discovered pack, and strictly best-effort: the settings write is
            # already durable, so a mirror failure is one stderr line, never a
            # failed save and never a credential/path in the message.
            if "language" in clean and merged.get("language") != (
                    service_reply_language()):
                _mirror_lang_to_service(merged.get("language"))
            # display currency / fx / usage paths affect the next usage render
            if {"currency", "fx_rate", "usage"} & set(clean):
                with _usage_lock:
                    _usage_cache["ts"], _usage_cache["data"] = 0.0, None
        return 200, {"ok": True, "changed": changed,
                     # P2-⑧: the WRITE answer is projected exactly like the
                     # GET — app.js merges it into its settings view, and a
                     # projection only ever changes the SHAPE of sensitive
                     # values (never drops a field).
                     "settings": project_settings(load_settings())}

    def _handle_console_port_write(self) -> None:
        """POST /api/console/port {port: 1024..65535} — the settings card's
        port editor (car A2, owner decree 2026-11-01).

        Bearer-gated (it changes machine-local state). Writes web/port.local
        (one integer line, atomic) and answers restart_required=true — the
        console NEVER re-binds mid-response; applying the new port is an
        operator restart (boot_services.sh / watchdog), which is what the UI
        tells the user. Honesty rules: an active AIDOG_WEB_PORT env override
        refuses the write (the file would be silently ignored), and a port
        already owned by another local process is refused before it is
        pinned."""
        if not self._require_token():
            return
        doc = self._read_json_body()
        if doc is None:
            return
        raw = doc.get("port")
        try:
            port = int(raw)
        except (TypeError, ValueError):
            port = -1
        errors = []
        if not 1024 <= port <= 65535:
            errors.append("port must be an integer between 1024 and 65535")
        if PORT_SOURCE == "env":
            # The env var outranks the file — writing it would be a lie the
            # operator discovers only after a restart.
            return self._json({
                "error": "port is pinned by the AIDOG_WEB_PORT environment "
                         "variable on this console; unset it to manage the "
                         "port from the UI"}, 409)
        if not errors and port != PORT:
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((HOST, port))
                errors = []
            except OSError:
                errors = [f"port {port} is already in use by another local "
                          "service; pick a free port"]
            finally:
                probe.close()
        if errors:
            return self._json({"error": "validation failed", "details": errors}, 400)
        try:
            _atomic_write(WEB_DIR / "port.local", f"{port}\n".encode("utf-8"))
        except OSError as e:  # noqa: BLE001
            return self._json({"error": f"persist failed: {type(e).__name__}"}, 500)
        sys.stderr.write(f"console port pinned={port} (restart required)\n")
        return self._json({"ok": True, "port": port,
                           "restart_required": port != PORT,
                           "note": "restart the console (boot_services.sh) to "
                                   "bind the new port" if port != PORT
                                   else "already the running port"})

    def log_message(self, fmt: str, *args) -> None:  # quiet default
        sys.stderr.write("%s %s\n" % (datetime.now().strftime("%H:%M:%S"), fmt % args))


def _startup_fleet_reconcile() -> None:
    """Resolve runs this machine can prove are dead (car A-2). Fail-soft: one
    sanitized stderr line, never a boot delay, never a value."""
    try:
        from mycore import fleet as _fleet   # noqa: PLC0415 — lazy import
        cut_off = _fleet.resolve_interrupted()
    except Exception as e:  # noqa: BLE001 — boot must not depend on a ledger
        sys.stderr.write(f"fleet reconcile failed err={type(e).__name__}\n")
        return
    if cut_off:
        sys.stderr.write(f"fleet reconcile resolved={len(cut_off)}\n")


def main() -> None:
    # v0.5.55: console-run chat legs meter into the same state-dir log the
    # service writes (per-day files, O_APPEND-safe across both processes).
    model_meter.activate()
    # 0.5.122: the one-time language hand-off. A fresh install has no bot
    # choice yet; the console's own language is the honest default, so it is
    # seeded ONCE (never overriding a choice the bot already stored — that
    # direction is `/lang` writing settings.language, see mycore.service).
    _seed_lang_from_console()
    from mycore import fleet as fleet_module
    fleet_module.activate()
    global PORT
    try:
        srv = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as bind_err:
        # A Windows port reservation (WinError 10013/10048) can leave the
        # preferred loopback port unavailable to this process while a local
        # loopback forward still publishes it. Try the next few loopback ports
        # so the console still starts; the Desktop health probe uses the
        # forwarded port and everything stays reachable at the configured URL.
        code = getattr(bind_err, "winerror", None) or bind_err.errno
        if os.name != "nt" or code not in (10013, 10048, 13, 48, 98):
            raise
        fallback = None
        for cand in range(int(PORT) + 1, min(65535, int(PORT) + 10) + 1):
            try:
                fallback = ThreadingHTTPServer((HOST, cand), Handler)
                sys.stderr.write(f"console port {PORT} unavailable; bound fallback {cand}\n")
                PORT = cand
                break
            except OSError:
                continue
        if fallback is None:
            raise
        srv = fallback
    # car E (#6): the startup security self-check — six read-only probes,
    # ONE sanitized line (states + ids only, never a value), and a daemon
    # thread so a slow backend can never delay boot (fail-soft by contract).
    threading.Thread(target=_startup_security_check,
                     kwargs={"console_port": PORT},
                     daemon=True).start()
    # Batch 4 item 4: the first sentence must not pay the body layer's cold
    # read. One daemon thread primes the read cache, the suppression ledger
    # snapshot and the console transcript's page anchor; a turn that arrives
    # before it finishes simply does its own reads (there is nothing to wait
    # for), and the warm-up itself never writes a byte of product state.
    threading.Thread(target=_startup_warm_body,
                     kwargs={"session_path": chat_session_path()},
                     daemon=True, name="warm-body").start()
    threading.Thread(target=_rate_limit_loop, daemon=True,
                     name="rate-limit-loop").start()
    threading.Thread(target=_startup_state_gc, daemon=True,
                     name="state-gc").start()
    # Audit P2: the ONE retention prune besides an explicit settings write —
    # a read never deletes, so the boot run is what keeps an enabled
    # `mycore.session_prune_days` from depending on a poll. Fail-soft by
    # contract (session_prune_view never raises).
    threading.Thread(target=session_prune_view, kwargs={"force": True},
                     daemon=True, name="session-prune").start()
    # Car F (F2b): bring the federation listener up to match the stored block
    # — off (the shipped state) opens no socket at all, and a bind failure is
    # one sanitized stderr line, never a boot delay.
    threading.Thread(target=_startup_fedlink, daemon=True,
                     name="fed-link").start()
    # Car A-2: durable-subagent reconciliation from THIS process too. The web
    # console runs chat turns (and therefore `delegate` fan-outs) in its own
    # process, so a console-only restart used to leave those runs claiming to
    # be in flight until someone restarted the SERVICE. Ownership-aware:
    # a row whose recorded pid is still alive is never touched, so this can
    # never mis-resolve the service's live work.
    threading.Thread(target=_startup_fleet_reconcile, daemon=True,
                     name="fleet-reconcile").start()
    print(f"I'm AiDog console -> http://{HOST}:{PORT}/  (loopback only, {VERSION})")
    srv.serve_forever()


def _startup_fedlink() -> None:
    """Boot the federation listener when the stored block allows it. Never
    raises: the outcome word is all that reaches stderr."""
    try:
        from mycore import fedlink
        state = fedlink.activate()
    except Exception as e:  # noqa: BLE001 — fail-soft by contract
        sys.stderr.write(f"fedlink boot: unavailable ({type(e).__name__})\n")
        return
    reason = str(state.get("reason") or "")
    if reason:
        sys.stderr.write(f"fedlink boot: {reason}\n")
    elif state.get("bound"):
        sys.stderr.write(f"fedlink boot: listening on {state.get('bound')}\n")


def _startup_warm_body(session_path: Path | None = None) -> None:
    """Boot warm-up (batch 4 item 4): build the system stack once off the
    critical path. Never raises and never logs content — one sanitized line
    with the outcome word only."""
    try:
        from mycore import assembly
        err = assembly.warm_startup(session_path)
    except Exception as e:  # noqa: BLE001 — belt over the fail-soft contract
        err = type(e).__name__
    if err:
        sys.stderr.write(f"warm body layer: unavailable ({err})\n")


def _seed_lang_from_console() -> None:
    """Seed the bot's language from the console ONCE (see main()).

    Only when `<state>/lang.json` does not exist: after that the bot owns the
    file and the console only ever writes it on a real CHANGE. Fail-soft —
    an unreadable settings document simply seeds nothing.
    """
    try:
        if (mycore_state_dir() / MYCORE_LANG_FILE).exists():
            return
        code = load_settings().get("language")
    except Exception:  # noqa: BLE001 — a boot nicety must never block boot
        return
    _mirror_lang_to_service(code)


def _startup_security_check(console_port: int) -> None:
    """Run the security self-check once at boot and write its one sanitized
    line to stderr (car E). Never raises — an unavailable check still logs an
    honest line so the boot record never pretends it ran."""
    try:
        report = security.run_checks(console_port=console_port)
        line = security.startup_line(report)
    except Exception as e:  # noqa: BLE001 — belt over the fail-soft contract
        line = f"security self-check: unavailable ({type(e).__name__})"
    sys.stderr.write(line + "\n")


if __name__ == "__main__":
    main()
