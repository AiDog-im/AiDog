# C3 — Security hardening: output-side masking and a narrow shell hard block

Status: shipped in v0.5.96 (2026-11-20). (Previously read "implemented in the development tree (not yet released)".)

The gap this closes (audit items #16 / B-3 and #17 / B-4, from the
2026-11-09 audit plan in the private citation vault): the slot discipline
stops a secret from being **injected**, but nothing stopped a credential that
`run_bash` or a file read picked up from flowing back **out** in a reply, a
channel message or a mission report; and `run_bash` had no hard block on the
handful of command shapes that pipe a download into a privileged shell or
wipe a system path.

## L1 — output-side secret masking (`mycore/redact.py`)

A narrow, high-confidence shape set runs over **outbound text** only:

| Shape | Example |
|---|---|
| openai-like key | `sk-…` |
| github token | `ghp_…` |
| slack token | `xoxb-…` |
| aws access key id | `AKIA…` |
| azure storage key | `AccountKey=…` |
| connection-string password | `password=…` |
| assigned secret literal | `api_key = …`, `token: …` |
| private key block | `-----BEGIN … PRIVATE KEY-----` |
| telegram bot token | `123456:AA…` |
| jwt | `eyJ….….…` |

Rules:

- the mask replaces the VALUE and keeps the shape (`sk-***`), so the owner
  still sees that a credential was there;
- the matched value is never printed, logged or returned; the count is the
  only fact that leaves;
- the outbound points are the three that exist: the Telegram send
  (`ChatService._send`), the shared outbound fallback chain
  (`ChatService._origin_deliver` → channel / cron / mission) and the console
  chat reply (`web/server.py`).
- the model's INPUT is untouched (masking what the model reads would break
  legitimate work), and `run_bash` keeps its declared trust boundary — the
  2026-10-31 ruling holds: we never pretend the shell is constrained.
- a shape that does not match is left alone; the matcher never guesses.

## L2 — a narrow hard block on high-risk shell shapes

`run_bash` refuses these shapes fail-closed, with a reason and a pointer
to the human:

- a download piped into a shell (`curl … | sh`, `curl … | sudo bash`);
- a download piped into a privileged shell;
- a recursive force delete of `/`, `~` or `$HOME` (and the `sudo` variant);
- a write into `/etc` (a redirect or `tee` — reading `/etc` is fine);
- formatting a device (`mkfs`, `dd of=/dev/…`);
- `chmod 777 /`;
- shutting the machine down;
- erasing shell history or system logs.

The refusal text says plainly that **`run_bash` is not a sandbox** and that
the owner should run the command themselves or narrow it. The list is
deliberately narrow: `rm -rf ./build`, `cat /etc/hostname`,
`curl … | jq`, `echo x > /tmp/x` and the rest of an ordinary day still run.

## L3 — `http_fetch` private-address guard (security car H)

`http_fetch` (the agent's GET tool) refuses a **non-public target by
default** — fail-closed, on both egress legs (direct and the optional
owner proxy) and on **every redirect hop**, before any socket opens:

- refused classes: loopback, RFC1918/ULA private, link-local (including
  the cloud-metadata address), multicast, unspecified, reserved and
  shared/CGNAT address space — plus a host whose addresses cannot be
  resolved and classified (an unreadable URL is never fetched);
- every address the resolver publishes is classified: one public record
  never licenses a private sibling;
- the report is an honest word — `refused: private address` /
  `refused: unusable address` — and never the URL, the resolved addresses
  or any resolver detail;
- the classification rule is the one `mycore.prosearch` already runs on
  its search legs (one rule, two surfaces — the two cannot drift).

**The owner's explicit action: `mycore.http_fetch.allow_private`.** The
settings boolean ships **false** (fail-closed); setting it to `true` is a
deliberate owner decision to allow private targets — a local fixture, an
internal dashboard, a LAN service — and it is the only way to reach them
through this tool. It is a plain boolean in the settings document (the
console does not render it; no other surface carries it), validated with
the rest of the settings grammar, and it changes nothing about the other
egress rules above it. A bridge-routed request is unaffected: there the
owner's own Worker dials the target from the public internet, never this
process.

Tests: `mycore/tests/run.py::test_http_fetch_private_guard` (refusals with
an opener canary proving zero sockets, the injected-resolver count, the
opt-in, the redirect hop, the public shape) plus the settings-grammar legs
in `tests/web_console_p3.py`.

## Scope ruling for #11 (preventive detection)

- **Candidate 1 — key-scope display** (observed provider grants vs the
  requested ones): **shipped in v0.5.100** (`docs/features/key_scope.md`).
  It needs per-venue scope endpoints and a design pass per venue; it is not
  a generic mechanism, and a half-measure here would show a partial truth —
  so a venue that exposes no scope endpoint answers `not_observable` rather
  than a guess.
- **Candidate 2 — an unexpected-activity prompt** (a bounded local
  baseline of executed orders vs today): **shipped in v0.5.96** (`26dd76d`,
  landed paragraph below). The D2 ledger already records the executed orders
  per day; the baseline window and threshold were decided as the
  trailing-days maximum rather than left as an open product decision.

Both stay inside the standing red lines: local facts only, no telemetry, no
automatic remediation, the human decides.

**Candidate 2 landed** (`26dd76d`): `mycore/exchanges.py::activity_baseline`
reads the order ledger (the same Beijing-day rows the auto-approval caps
use) and compares today's count + notional against the MAXIMUM of the
trailing days (default 7, clamped 1..30, today excluded). The console shows
ONE line on the Exchange panel's ORDER APPROVAL card when the baseline is
exceeded; with no earlier activity the baseline is an honest zero and
nothing is shown; a corrupt store degrades to the same honest zero. It is a
nudge: nothing is blocked, reversed or reported, and the product makes no
network call. It lives on the Exchange panel (the fact is about trading
activity) rather than the SECURITY card (credential/permission health).

## L4 — what protects the store at rest, said out loud (car SEC-1, 2026-12-15)

The gap this closes: the product called `os.chmod(secrets.env, 0o600)` on
every platform, and **on Windows that call succeeds and changes nothing**.
The file was therefore protected only by the user account — any program
running as that user can read it — while the product's own behaviour implied
a permission nobody had applied. A store that is plainly readable looked
exactly like one that nobody else can read, in the CLI and in the console
alike. The defect is not the missing encryption (E2 stays opt-in by decree);
it is the **missing sentence**.

One measured fact, four shapes, each one a different sentence because each one
means something different to the person reading it
(`mycore/secrets_store.py::protection()`):

| kind | what it means | fix offered |
|---|---|---|
| `e2` | the bytes are ciphertext — a copy of the file is useless without the passphrase file | none (nothing is wrong) |
| `file-mode` | POSIX permissions with no group/other bits | none |
| `world-readable` | POSIX permissions that let another **account** read it | `chmod 600 secrets.env` |
| `os-acl` | Windows: no per-file narrowing exists, so the user account is the only guard | `python3 deploy/aidog_secrets.py enable` |
| `absent` | no file yet | none |
| `unknown` | this build could not measure it | none — an unmeasurable mode is admitted, never assumed private |

Rules:

- **measured, never guessed.** The kind is read from the file (`detect`) and
  the platform (`sys.platform`) at call time. `platform` and `mode` are
  injectable so every branch is testable on any host — the test does not need
  a Windows box to know what Windows must say.
- **one tuple, one vocabulary.** `PROTECT_KINDS` is the only list; the server
  ships it, the console's five sentences are keyed by it, and the CLI's
  `PROTECT_WORDS` names it. No surface can invent a sixth word.
- **a warning is a warning.** `os-acl` and `world-readable` are drawn in the
  refusal colour, because the point of the sentence is that a beginner should
  be able to tell the two cases apart at a glance.
- **the console is a reader.** The fix is a command with a copy button; the
  page never runs it, and a leg asserts the click writes nothing. An encrypted
  store shows no door at all — a permanent button beside a healthy store is
  noise, and noise is how buttons stop being read.
- **the payload carries no value and no path.** `{kind, advice}` only; a smoke
  leg checks the serialized block for every fixture secret value and for the
  filename itself.

Surfaces: `GET /api/secrets` → `store.protection`; the Access card's
`#accessProtect` + `#protectDoor`; `python3 deploy/aidog_secrets.py status`
prints `at rest: …` and, where a fix exists, `fix: …`.

Honest gaps: the Windows branch names the account as the guard, but does not
*strengthen* it — turning E2 on is the only real narrowing on that platform
(`aidog secrets enable`), and until then the sentence is the whole
protection; and the POSIX branch reads permission bits only, not ACLs or a
mount's own access rules (a `0600` file inside an NFS export someone else can
read is still their export's business).

## Test evidence

`mycore/tests/run.py::test_store_protection` (11 assertions, car SEC-1):
an encrypted store answers `e2` on every platform, an absent file answers
`absent`, Windows answers `os-acl` with the command that really encrypts, a
private POSIX mode names permissions as the guard while a `0644` one is a
warning carrying `chmod 600`, an unmeasurable mode is admitted, the kinds live
in one tuple, the real store on this host answers a known kind, the answer
carries exactly `{kind, advice}` and never a value, and every kind the server
can send has a sentence in both packs.
`tests/web_console_p3.py` (+3, car SEC-1): `GET /api/secrets` carries
`store.protection` with that exact shape and a kind that agrees with the
store's own state, and the serialized block holds no secret value and no
filename.
`tests/frontend_touch4.py::test_store_protection_card` (SP-1…SP-10): the card
says the pack's sentence for the kind it was given, draws the two warning
kinds in the refusal colour, offers exactly one copyable command (and copies
it, writing nothing to the server), shows no door for an encrypted store,
draws NOTHING when the payload carries no fact, and speaks Chinese in a
Chinese console.
`mycore/tests/run.py::test_c3_security` (13 assertions): every high-risk
shape has a reason; ordinary commands are not refused; the refusal text
says "not a sandbox"; a secret shape is masked and the value never appears
in the output; a normal reply and a plain word ("token count is 12") are
untouched; a non-string input never raises.


## Owner auth, guest mode, session lock and local-only boundary (Phase D E-AIVY-10)

`mycore/access.py` keeps access state in `<state>/access/access.json`
(0600, atomic), archives locked/offline conversations under `archive/`
(0600, last 50 kept) and stores an internal channel token in
`internal.token` (0600). Owner passwords and remote passphrases are stored
only as salted PBKDF2-HMAC-SHA256 hashes; plaintext never lands on disk.

- **Optional owner auth**: `set_owner_password` enforces 8..200 chars;
  `set_auth_mode` (`off`/`optional`/`required`, optional `require_startup`)
  requires a password first. `authenticate` sets the live authenticated
  flag, `logout` clears it and `begin_startup` clears it when the mode is
  `required` or `require_startup` is set. `check_access` reads state on every
  call: with auth on, guests get only `chat` and `safe_read`, while `files`,
  `commands`, `desktop` and `memory` require authentication; `access_matrix`
  returns the whole matrix. A logout/lock takes effect immediately for
  background capability checks.
- **Session self-lock / offline**: `lock_session` archives the current
  conversation, sets `locked`, hides the conversation view
  (`conversation_view` returns no messages) and blocks every input and
  capability; `unlock_session` requires the owner password when one is set.
  `engage_offline` archives the conversation immediately and arms
  `offline_pending`; `next_turn_gate` applies offline+locked at the next turn
  boundary exactly once.
- **Credential masking**: `mask_secret` returns a fixed `********` for any
  non-empty value (no length/character echo) and `secret_field_descriptor`
  describes a password input with an empty value and `never_persist: true`.
- **Local-only boundary**: `check_connection` refuses non-loopback
  connections unless remote access was explicitly enabled with a passphrase
  (`enable_remote` requires 8+ chars, `verify_remote_passphrase`,
  `disable_remote`), rejects foreign `Host` headers (`host_allowed`) and
  requires a matching loopback `Origin` for state-changing methods
  (`origin_allowed`; missing/null/foreign/mismatched-port origins are
  refused). `ensure_internal_token`/`verify_internal_token` manage a separate
  rotatable channel token; `local_service_bypass` marks loopback/private-LAN
  services as proxy-bypassing. `access_readout` exposes flags only — never
  hashes, salts or tokens.
- **HTTP**: `GET /api/access` (secret-free readout) and Bearer
  `POST /api/access` (`set_password`, `set_auth_mode`, `authenticate`,
  `logout`, `begin_startup`, `check_access`, `access_matrix`, `lock`,
  `unlock`, `offline`, `next_turn`, `input_allowed`, `connection`,
  `enable_remote`, `disable_remote`, `internal_token`).


## Optional execution boundary, secret injection and file transfer gate (Phase C E-NOCA-8)

`mycore/sandbox.py` provides the controlled local boundary without new
dependencies:

- `policy_config` validates `mode` (`off|workspace|strict`), workspace roots
  (bounded), network toggle, max transfer bytes and overwrite-approval flag;
  the default is `mode: off` (shipped behavior unchanged).
- `command_boundary` refuses literal secret shapes in commands always and,
  when a policy is active, blocks network tools (strict/disabled network) and
  strict-mode absolute paths outside allowed roots (`outside_workspace`).
- `inject_secrets` resolves only the named `$SLOT` variables through a
  resolver, raises `secret_missing` instead of falling back to plaintext or
  empty values, and keeps resolved values out of metadata/diagnostics.
- `params_digest` / `make_approval` / `verify_approval` bind approvals to the
  canonical sha256 of tool parameters; tampered parameters or a used approval
  fail closed (`digest_mismatch`, `approval_used`).
- `file_transfer_plan` / `apply_file_transfer` enforce root containment,
  size limits, sha256 digest and explicit overwrite approval
  (`overwrite_requires_approval`), and re-verify the digest after copying.
- `sandbox_wrapper` produces an optional OS sandbox command using `bwrap`
  (Linux) or `sandbox-exec` (macOS); requesting a sandbox whose tool is
  missing raises `sandbox_unavailable` instead of silently running unconfined.
