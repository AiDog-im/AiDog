# Deep Research — bounded multi-round cited research (car G5)

Status: shipped in the G5/P4 car (`mycore/research.py` + the `deep_research`
tool in `mycore/tools.py`, the ledger/ACP classifications). Design authority:
the G5 gap in
[../research/full_gap_audit_2026-12-01.md](../research/full_gap_audit_2026-12-01.md)
(kept in the owner-only citation vault) — the honest, bounded version of a
built-in "Deep Research" mode.

## What it does

A question goes in, a Markdown report comes out, and every line of that
report can be checked against this machine's own activity:

- **One gate, the existing one.** The whole tool (search AND seed-URL
  fetches) requires settings `mycore.search.enabled`, which ships **OFF**
  (the profiling car's D3 ruling — one switch, one egress). Disabled → an
  honest `ERROR:` line and **zero network calls**; a bad `mycore.search`
  block → an honest config refusal, also zero calls. There is no new
  settings partition and no new validation path: the run rides
  `prosearch.parse_config` exactly like the profiling leg does.
- **Same engine, same proxy policy, one day ledger.** Search is
  `prosearch.search` (keyless RSS), page reads are `prosearch.http_get`
  (the owner's outbound proxy policy + anti-bot detection — never
  re-implemented). Searches count against the shared
  `mycore.search.daily_cap` and a `blocked_until_day` raised by either leg
  stops this one too; `searched` and `last_run` are NEVER touched — those
  belong to the profiling leg's keyword ledger and interval, and research
  is an explicit owner action, not the autonomous accumulation tick.
- **Non-public addresses never get a socket.** A seed URL or a search hit
  may name an internal host; `prosearch.address_refusal` resolves the
  target BEFORE any request (an IP literal needs no DNS) and refuses
  loopback, RFC1918/ULA, link-local (cloud metadata), multicast,
  unspecified and reserved addresses — re-checked on every redirect hop and
  on the URL the transport finally reports. The report lists it as
  `blocked: private address` under "Not verified", never cites it, and a
  private target does NOT stop the day (that is the anti-bot answer's job).
- **Multi-round within hard bounds.** Each round runs one query (the
  question first, then caller `queries`, then a deterministic follow-up
  derived from the pages already read — a stopword-filtered term-frequency
  pick, zero model tokens) and fetches up to `FETCHES_PER_ROUND` new pages.
- **A report that cannot hallucinate.** There is no model client in
  `mycore/research.py` (source-asserted: no `urllib`, `requests`, `socket`
  or `.model` import). Every finding is a VERBATIM excerpt from a page this
  run actually fetched, carrying that page's URL and access date; unfetched
  search results, failed fetches, a blocked engine, exhausted budgets and
  skipped rounds all land under "Not verified / could not be checked" with
  their reason, and the report states plainly that anything in that section
  must not be cited from it.

## Bounds (all enforced before each network operation)

| Bound | Value |
|---|---|
| rounds | 1..4 (default 3) |
| follow-up queries | ≤ 3 (≤ 120 chars each) |
| seed URLs | ≤ 4 (http/https only, never echoed in errors) |
| page fetches | ≤ 12 total, ≤ 4 per round |
| per page | ≤ 400 KB on the wire (capped at the remaining budget) |
| per run | ≤ 1.6 MB total — each read is capped at the remainder, so wire bytes cannot exceed it |
| wall clock | ≤ 90 s, checked between operations, per-request timeout clamped to the time left |
| findings | ≤ 12, excerpts ≤ 400 chars |
| report | ≤ 9,500 chars (tool result cap 10,000) |
| model tokens | **0** — no model client exists in the module |

## Address-safety trust boundary (E-car, P1-3 / P1-4)

The address classifier is `is_global` **and** none of loopback / private /
link-local / multicast / unspecified / reserved. Requiring `is_global` is
what closes the shared-address-space hole: CGNAT `100.64.0.0/10` (and the
benchmarking range `198.18.0.0/15`) is *not* `is_private` on this Python,
so an "absent from the deny list" test admitted it. The explicit deny list
stays as well — `is_global` alone is true for a multicast address on some
Python versions. The seams stay injectable (`resolver` / `classifier` on
every entry point), so tests classify without touching the network.

Two egress paths, two honest guarantees:

- **Direct (no outbound proxy configured)** — end-to-end pinned: the
  target is resolved once, every address it publishes is classified, and
  the socket dials the approved address under the original Host header /
  TLS server name. A DNS rebinding between check and connect cannot swap
  it.
- **Owner-proxied (`mycore.tools.outbound_config` reports `ready`)** — the
  proxy resolves the name and dials it, so this process cannot pin the
  connect. What still holds on that path: a fail-closed local pre-flight of
  the first URL, a re-check of every redirect hop, and a re-check of the
  final URL before its body is read. The address actually connected to is
  the **proxy's own DNS/ACL decision** — and the owner-configured proxy is
  a trusted, product-level premise (it is owner infrastructure, like any
  other owner-configured egress). Pinning the proxy leg would mean either
  bypassing the proxy (defeating its egress-IP masking) or trusting the
  proxy's `CONNECT` answer anyway, so the boundary is documented rather
  than pretended.

Nothing here moves the search gate: `mycore.search.enabled` still ships
OFF, and a refusal still reports `private` / `unusable` without echoing
the URL.

## Honest limits (deliberately NOT built)

- **No model synthesis.** An LLM summary could invent a source; verbatim
  excerpts cannot. The calling model may discuss the report afterwards, but
  the artifact itself is rules-only.
- **No paid API, no scraper, no JS rendering.** Keyless RSS + GET only —
  a JS-only page yields whatever its raw HTML carries, and an anti-bot page
  is reported as `blocked`, never retried in a loop.
- **No persisted or resumable report.** The report IS the tool result;
  there is no second store to leak from and no session to resume. Re-running
  the tool is a fresh, bounded run.
- **No console panel and no new locale keys.** The tool appears in the
  existing tools-off grid and capability catalog automatically (both render
  from `KNOWN_TOOL_NAMES` / `build_registry().schema()`); the report is
  delivered in-chat.
- **Not granted to sub-agents or fleet roles by default.** It is in
  `KNOWN_TOOL_NAMES`, so it can be granted by name explicitly; the
  read-only defaults stay unchanged.
- **Not a mission.** A run is one bounded tool call (≤ 90 s), not a
  never-sleeps mission slice; the mission/loop progress primitives were
  deliberately not wired in.

## Surfaces

- Tool `deep_research` (`question`, `rounds`, `queries`, `seeds`) —
  always registered, gate at call time (the `backup_run` "no registration
  gate" contract); result cap 10,000.
- `mycore/ledger.py`: `deep_research` classifies a turn as `research`.
- `mycore/acp.py`: `TOOL_KINDS["deep_research"] = "search"`.

- **Standing gates**: `python3 -m mycore.tests.run` → **4875/4875** ·
  `python3 tests/web_console_p3.py` → **1001/1001** · locale packs **2527**
  keys per pack.
