# The approval broker — the agent may ask, never decide

Car V-2 (release 0.5.181). Source of the requirement: the prior art survey's
V-2 row (`docs/research/violoop_competitive_survey.md`, owner-only vault — not
shipped). Its strongest claim was not speed or a model: its approval button did
not hang off the agent's own computer. A separate chip held the key, so the
agent could **apply for a decision and never make one**.

Software cannot buy that chip. What it can do is take the decision off every
surface the agent can reach — and say plainly where that stops.

## What it decides, in the owner's words

1. Something wants to move money: a prepared order, a fleet dispatch that can
   write on several machines.
2. The console's approve button no longer approves. It **files a request** and
   answers with the one command that signs it.
3. You sign in one of two places only:
   - a real terminal — `aidog broker approve <request id>` prints the ask, the
     digest and a countdown, then waits for `y`;
   - your own chat with the bot — `/approve <request id>`, which only a message
     from your allowlisted chat can even reach.
4. The signature is one row in a tamper-evident ledger: HMAC over the record,
   **single use**, bound to the plan's own digest, expiring in 15 minutes by
   default.
5. A hand-edited row verifies as altered and is **never honoured**, so "the file
   says approved" is not the same sentence as "an approval happened".

Saying **no** is never gated: reject and cancel stay one click. Making a refusal
harder than a yes is how a safety feature turns into a trap.

## Where the decision can be made — and where it cannot

| Surface | May ask | May decide |
|---|---|---|
| The agent's own tools (`mycore/tools.py`) | — | **no** — there is no tool |
| The console (`web/server.py`) | yes (`409` + the command) | **no** — no route exists |
| `aidog broker approve` (CLI) | yes | **yes**, with `stdin` a real terminal |
| `/approve` in the owner's chat | yes | **yes**, only from an allowlisted chat |

The two "yes" cells are the only call sites of `broker.decide(..., by_human=True)`
in the tree, and the core lane asserts that count.

## What a signature is bound to

Every request carries the **digest** of the plan's deciding fields — venue,
side, symbol, order type, quantity, price, notional, plan id — and a signature
authorises exactly that digest. So:

- approving a `$10` order cannot approve a `$10,000` one;
- approving one plan cannot approve another;
- a request replayed after use finds nothing to spend.

The row shows a **12-character prefix** of the digest, which is enough to
compare against the plan and not enough to be a secret worth copying.

## Files and knobs

- `data/state/broker_ledger.json` — the ledger (0600, atomic replace, bounded
  to 64 records).
- `data/state/broker.key` — the HMAC key (0600, created on first use).
- `settings.json` → `broker`:

  | Key | Values | Default |
  |---|---|---|
  | `enabled` | `true` / `false` | `true` |
  | `gate` | `off` / `money` / `all` | `money` |
  | `ttl_sec` | `60`…`7200` | `900` |
  | `max_pending` | `1`…`64` | `16` |

  An unknown key is refused by name; a typo can never silently disarm the gate.

## Reading it

- Console: the **Approval broker** card (Advanced tier) lists what is waiting —
  the ask, the digest prefix, the countdown and the command, with a copy button.
  Its only control is that copy button.
- `aidog broker status` — armed or off, the gate, and the ledger's counts.
- `aidog broker list` / `show <id>` — the queue and one request in full.
- `GET /api/broker` — the same read model, tokenless and read-only.
- `aidog doctor` → `mycore.broker` — armed or off, how many requests wait, how
  many records no longer match their signature.

## The honest limit

This stops the model, a bug, a replayed or forged record, and a confused click.
It does **not** stop a program that already runs as the owner and reads the
owner's files: such a program can read the key. That is not a gap in this
implementation, it is the reason the prior art ships a second chip. The card
and the docs say so in the same sentence the user reads before trusting it.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **6710/6710** ·
  `python3 tests/web_console_p3.py` → **1450/1450** ·
  `python3 tests/frontend_touch4.py` → **1536/1536** · locale packs **4235**
  keys per pack.

The lanes: core `broker:` (59 legs — the ask/decide split, the four refusals a
human-less caller gets, the digest binding, replay, expiry, the altered record,
the bounds and privacy, the corrupt-file read, the settings grammar, the chat
command end to end, and the source scans that prove no tool and no route can
decide); smoke (the tokenless read face, four verbs that answer 404/405/501, a
waiting row carrying its command, the switch, and an altered record surfaced as
altered); frontend V2-1…V2-14 (the card in a real browser, en and zh: the ask,
the digest prefix, the countdown, the command, the copy-only control, the empty
and switched-off sentences, the altered warning, and that reading never posts).

## Not in this car

- **Screen control** (car V-7) stays off by default and comes after this car,
  because a click that can land on the wrong button needs a decision path that
  software cannot forge.
- **Hardware isolation** — a signature collected on a device the agent's
  process cannot touch is the prior art's real advantage and is not
  reproducible in software.
- **A second signature for non-money families** — `gate: "all"` is wired, but
  today's only two families are the money ones (exchange plans, fleet
  dispatches); adding a family is one `KINDS` entry plus its own tests.


## TOTP helper for light approvals (SSOT Phase B, E-AUTH-2, 2026-12-29)

`mycore/totp.py` adds a pure stdlib RFC 6238 TOTP foundation for the light
approval tier (Phase B; no UI or secret storage yet):

- `generate_secret()` (20 random bytes base32), `normalize_secret()` (spaces/
  hyphens/case tolerant, validates base32 and minimum length);
- `code()` / `code_at_step()` (HMAC-SHA1/256/512, 6–8 digits, 30s default);
- `verify()` accepts ±window steps (0…5), compares constant-time, and refuses
  a replayed step when the caller passes `last_step`; returns `{ok,
  matched_step, delta, error}`; malformed input returns a typed error rather
  than raising at the verify boundary;
- `seconds_remaining()` and `otpauth_uri()` (issuer `AiDog`, label
  `AiDog:owner`, secret in URI by design for enrollment QR — callers must
  treat it as secret and never log it).

Core coverage: `test_totp` (5 checks) pins RFC 6238 vectors (94287082 /
287082 / 07081804), generation/normalization/URI shape, drift acceptance,
replay refusal, wrong code, malformed input, and algorithm/digit validation.
Core gate is now 6432/6432; modules 121; LOC 74.3k; packs 4002 unchanged.


## Light-approval TOTP storage and API (SSOT Phase B, E-AUTH-2, 2026-12-29)

The TOTP secret is stored only in `secrets.env` under the fixed,
console-catalog-invisible slot `AIDOG_TOTP_SECRET` through the same
`write_env_slot` path (0600, encrypted-store aware, locked store refuses
without a plaintext fallback). Enrollment state (`enabled`, `pending`,
`last_step`, `updated_at`) lives in `state/auth/totp.json` (mode 0600, atomic
replace); it never contains the secret.

- `GET /api/auth/totp` — tokenless presence-only status
  `{ok, configured, pending, enabled, digits, period, issuer, account}`; never
  returns the secret or provisioning URI.
- `POST /api/auth/totp` — Bearer required. `action=enroll` (or `replace:true`)
  generates a fresh secret, stores it, and returns the `otpauth://` URI once
  to the authenticated console; `confirm`/`verify` with a 6-digit `code`
  accepts ±1 step, enables on success, advances `last_step` so a code cannot
  replay, and rate-limits failures (8 per 60 s → 429 with Retry-After);
  `disable` clears the slot and state; `status` repeats presence-only status.
- The secret is never logged or echoed in errors; only the one-time enrollment
  URI carries it. This covers L2/L3 light approvals only — L4/L5 stay bound to
  the im-CryptoKey QR ceremony and can never downgrade to TOTP.

Tests: core `test_totp` includes enroll/confirm/replay/disable and 0600 state
checks; smoke covers presence-only GET, 401 without Bearer, and status POST.

### Phone-code card in Settings

The Security card carries a small phone-code block (`#totpBlock`) wired to
the API above: one Set up button enrolls and renders the one-time `otpauth://`
QR SVG locally (only rects and numbers, payload never printed as text), then
a single 6-digit field (Enter or Confirm) verifies and enables. Messages are
short and plain (off / scan / on / mismatch / used / too many tries), every
write is Bearer-authenticated, and Turn off disables and clears the secret.
The block stays hidden in the guided tier until Security is shown or
Advanced is selected; no secret value enters browser storage.

Test: `test_totp_card` TC-1…TC-7 (enrollment QR, wrong code, Enter confirm,
disable, Bearer on every write, Chinese copy, zero page errors; frontend gate
1536/1536).


## im-CryptoKey (CKX-K) authority and approval challenges (Phase B E-AUTH-3/4)

`mycore/ckxk.py` is a pure-standard-library port of the official CKX-K
reference protocol (v0.5 / wire 0x04, Ed25519 RFC 8032, official M and
CKXKE1 envelope bytes, canonical `tx` binding). Its tests pin the RFC 8032
vector, byte-for-byte M/envelope/signature compatibility with the official
SDK, origin/tx refusal rules, and fingerprint `KZDV-VJ2U` for a fixed test
key. The RP identity uses the HTTPS origin `https://aidog.im` (the official
protocol rejects non-HTTPS and IP-literal origins); the desktop console
performs pairing and verification locally with no network requirement.

`mycore/ckxk_authority.py` stores only public keys, pending challenges
(one-shot, TTL-bound, epoch/auth_seq fenced), recovery-code hashes and a
bounded audit tail in `state/auth/ckxk.json` (mode 0600). The RP Ed25519
seed lives only in the `AIDOG_CKXK_RP_KEY` slot of `secrets.env` via the
standard slot reader/writer, never in state or logs.

- `GET /ckxk/rp` — public discovery (`rpId`, `origin`, `pub`, `kid`,
  `alg`, `algs`, `label`, `fingerprint`).
- `GET /api/auth/ckxk` — Bearer; status, devices, discovery and audit tail.
- `POST /api/auth/ckxk` — Bearer; actions `pair`, `enroll/challenge`
  (optional `replaces`), `enroll/complete`, `approval/challenge`
  (`approval_id`, canonical `tx`, TTL 30–600s), `approval/verify`,
  `devices`, `revoke`, `recovery/rotate`, `recovery/use`, `audit`, `status`.
  Challenges return an `otpauth`-independent CKX-K QR payload plus a local
  SVG QR. Verification consumes the challenge on any attempt, refuses
  changed `tx` (`CKXK_TX_MISMATCH`), stale `auth_seq`/epoch, wrong
  credential or signature (`CKXK_ASSERTION_INVALID`), and increments
  `auth_seq` only on success. Enrollment returns 8 one-time recovery codes
  once (stored as SHA-256 hashes); revocation bumps `epoch` and clears
  pending challenges.

Tests: core `test_ckxk` covers RFC vectors, official SDK byte compatibility,
origin/tx validation, envelope/signature verification, one-use challenges,
tx mismatch, expiry, recovery codes, revocation, state mode 0600 and audit
tail without secrets.


## Assurance ladder and credential-bound approvals (Phase B E-AUTH-1)

`mycore/broker.py` now binds every request to a risk level and a required
assurance from the fixed matrix: L0/L1/L2 → `click`, L3 → `totp`,
L4/L5 → `keyqr`. Rows store `level`, `required_assurance`, `assurance`,
`credential_id` and `action_digest` alongside the existing digest/expiry/
one-use fields; `public_row` exposes only the prefix and labels, never a
signature or key. `decide()` refuses a lower assurance than required (for
example click or TOTP for L4/L5, with a clear "needs a keyqr approval"
refusal) and refuses to mint a `keyqr` approval directly.

New credential-bound paths:
- `decide_keyqr(request_id, proof=...)` — requires a verified proof whose
  `approval_id` and transaction `nonce` equal the request id and whose
  `resource` carries the exact action digest; records `at="keyqr"` and the
  credential id. Click/TOTP paths cannot reach it.
- `decide_totp(request_id, code=..., verify_fn=...)` — verifies the code
  through the caller's local TOTP verifier (rate-limited/replay-safe) and
  records `assurance="totp"`; refuses keyqr-level requests.
- `consume()` re-checks that the approved row's assurance satisfies the
  requirement, so an old click row cannot satisfy an L4/L5 ask.
- `ckxk_revoked(cred_id)` invalidates unconsumed keyqr approvals tied to a
  revoked credential (revocation bumps the epoch and clears challenges).

HTTP surface (Bearer for every write):
- `POST /api/auth/ckxk` action `broker/challenge` with `{request_id}` —
  builds a canonical CKX-K `tx` from the pending broker row
  (`resource = aidog:<kind>:<digest>`, `nonce = request id`, summary as
  `note`), returns a short-TTL challenge QR + plain summary.
- `POST /api/broker/approve` with `{request_id, response}` verifies the
  CKX-K response through the local authority and calls `decide_keyqr`;
  `{request_id, code}` verifies a fresh TOTP code through the existing
  rate limiter and calls `decide_totp`. No click route exists: old paths
  (`POST/PUT /api/broker`, `POST /api/broker/<id>/approve`) still answer
  404/405/501.

Tests: core `test_broker_assurance` (policy matrix, L4/L5 click/TOTP/bypass
refusals, digest-bound proof, one-use consume, L3 TOTP, L2 compatibility,
L5 keyqr-only, revocation invalidation); smoke checks the no-token 401 and
missing/malformed response refusals; existing broker chat/CLI tests keep
working for L2 click rows.


## Phone-key setup, QR ceremony and audit card (Phase B E-AUTH-3/4/5)

The Settings → Security card now carries a Phone key block (`#ckxkBlock`)
with plain-language steps:
1. **Add phone key** calls `pair` and shows the RP fingerprint plus the
   one-time pairing QR (for the phone's im-CryptoKey).
2. After confirming the pairing, **Phone paired — add key** calls
   `enroll/challenge` and shows the enrollment QR; the phone's response
   QR/text is entered by **Scan with camera** (camera page sends the decoded
   value over the desktop `camera:qr` IPC bridge), paste, or **Upload
   response file** — no click-only fallback exists.
3. **Finish adding** calls `enroll/complete`; recovery codes are shown once
   and the paired device/fingerprint appears in the list with **Remove**
   (revokes and bumps the epoch). A **New recovery codes** button rotates
   them; the recent audit tail is listed underneath.

Pending broker requests are listed in the same block. `keyqr` rows show
**Scan to approve**, which calls `broker/challenge`, displays the large
challenge QR with the plain action summary, and submits the scanned/pasted
response to `POST /api/broker/approve`; `totp` rows show a 6-digit field and
**Enter phone code**. All writes carry the Bearer token; the private phone
key never leaves the phone.

Tests: `test_phone_key_card` PK-1…PK-8 (pair QR, enroll QR, recovery codes,
device removal, approval QR + submit, Bearer on every write, Chinese copy,
zero page errors; frontend gate 1536/1536).


## Desktop action approval path (SSOT Phase C, E-SKY-8/11)

`broker.KINDS` adds `desktop-action`. `TakeoverJob.run()` accepts an optional
`approve_fn(action, observation)`: when the safety gate returns
`requires_approval` (destructive shortcuts such as Alt+F4 or Cmd/Ctrl+Q),
the job pauses with `pause_reason:"approval"` instead of executing or
failing; calling `resume()` retries the gate with the same observation
binding. Without an `approve_fn` the action stays hard-blocked as before.
`TakeoverService` supplies a broker-backed callback: it computes a stable
digest over the action digest plus window/title, consumes an approved
`desktop-action` row when present, otherwise opens a pending request with a
plain summary ("Desktop action needs approval: key") and returns false until
a human approves it via the normal broker human path.
Tests: core `test_safety_gate` verifies pause → resume → approved execution.
