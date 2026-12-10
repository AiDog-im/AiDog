# Cross-instance federation — peer to peer, no relay of ours (phases F1–F4)

Status: **F1 + F2a + F2b + F3 + F4(file) shipped** (car F, 2026-12-09).
Design authority and the full decision record:
[../design/federation_design.md](../design/federation_design.md).
Optional and later: F4's Telegram courier leg, F5 (`_aidog.` DNS TXT
discovery), and a locally rendered QR next to the pasteable pairing line.

The owner's question was blunt: can two I'm AiDog installs reach each other,
does the conversation have to pass through the developer, and can it work
without the Cloudflare / GitHub servers? The answers, in order: **yes**, **no,
never**, and **yes**.

The phase shipped the **offline half** first — identity, pairing, and sealed
envelopes — because that half is what everything else stands on, and because
it is the half that can be proven without a single socket. F2 then added the
wire and F3 the surfaces; the shipped default is still OFF.

## What F1 ships

| Piece | Where | What it proves |
|---|---|---|
| Three primitives | `mycore/fedcrypto.py` | X25519 (RFC 7748), ChaCha20-Poly1305 (RFC 8439), HKDF-SHA256 (RFC 5869) — each pinned by the RFC's own test vectors |
| Identity | `mycore/federation.py` | one X25519 static keypair in the `secrets.env` slot `AIDOG_FED_ID_KEY`; address = `aidog:` + base32(sha256(pub)[:16]) |
| Pairing | same | one pasteable line `aidog:v1:pair:<addr>:<name>:<host>:<pub>` — works with no network |
| Envelopes | same | `{"aidog":"fed/1","from","to","id","sent","ttl_s","kind","nonce","body"}`, body = one AEAD frame keyed from both static keys |
| Peer store | settings `mycore.federation` | shipped `{"enabled": false, "peers": []}`; the module validates and returns (one writer: the console) |
| Delivered-id store | `<state>/federation/seen.json` | duplicate ids dropped, bounded at 512 |

**Self-certifying identity.** The address IS a hash of the public key, so the
key an invitation carries must hash to the address in the same line — a
mismatch is refused. There is no CA, no DNS trust and no directory that could
impersonate a peer; pairing is the only way in.

**Fail-closed everywhere.** `enabled: false` (the shipped state) means no peer
is reachable; an unknown address is dropped silently with no bounce; an
envelope for another address, one older than its TTL, a duplicate id, an
oversized frame and a tampered tag are all refused with a WORD (`wrong_to` /
`stale` / `duplicate` / `oversized` / `tamper` / `shape`) and never a partial
plaintext.

**Phase boundary, enforced by a test:** F1 imports no `socket`, `urllib`,
`http`, `ssl` or `subprocess` — there is no wire to misuse yet.

## Phase F2a — the handshake and the framing (shipped)

`mycore/noise.py` implements **Noise_XX_25519_ChaChaPoly_SHA256** over the F1
primitives: the symmetric state (chaining key + handshake hash), the three
XX flights (`-> e`, `<- e, ee, s, es`, `-> s, se`), the transport split, and
length-prefixed transport frames whose AEAD nonce is a monotonic counter. Four
properties are pinned by legs: both sides complete and agree on the transcript
hash; one message crosses each way; a **replayed** frame, a **truncated** frame
and an **oversized** frame are each refused; and a **downgraded prologue**
(`aidog/fed/1`) cannot complete.

The address check is the second half of the authentication and lives in
`federation.verify_handshake()`: the peer's static key must hash to the
address the owner paired with, so XX cannot authenticate a stranger.

**Peer text is data.** `federation.peer_block()` wraps one received message
as an untrusted quotation (`<<peer <name> untrusted: true>> … <<end peer>>`,
bounded at 8 000 chars, dict tagged `untrusted: True`) and
`federation.peer_rule()` returns the one system-stack sentence that says no
tool may be called, no file opened, no credential used and no setting changed
because a peer asked. That sentence is the whole prompt-injection defense: an
agent that obeys another agent's text is a remote-code-execution primitive
with a chat interface. Nothing in a received envelope can name a tool, a path,
a slot or a setting — and a leg asserts the rule itself never names one.

**F2b(1) — the rate bucket and the stack rule (shipped).** `federation.RateBucket`
is a bounded per-peer token bucket: `rate_per_min` from the settings block, an
hour ceiling of `rate_per_min × 10` (so a burst cannot drain an hour in ten
seconds, and there is no second knob to misconfigure), buckets pruned after an
idle hour and capped in number. An over-limit envelope is **dropped silently**
with one audit line — no bounce that would confirm an address exists. And the
untrusted-text rule now actually reaches the model: `assembly.resolve_peer_rule()`
reads the live block and every production turn path passes
`build_system_stack(peer_rule=…)`, which appends **one** message directly under
the user rules (a safety rule belongs high). No peers → an empty string → the
pre-F2b stack byte-for-byte.

**F2b(2) — the TCP transport (shipped, `mycore/fedlink.py`).** The only
module in the tree that opens a socket, and the only one that may:

- **A listener exists only when `enabled` is true AND at least one peer is
  paired.** Default `127.0.0.1:42167` (`listen_host` / `listen_port`), which is
  loopback on purpose — opening an interface is an owner decision, and the
  shipped state reaches no wire at all.
- **One connection = one `noise.HandshakeState`.** A connection carries at
  most 32 frames, each frame one `fed/1` envelope (the same object a courier
  would carry), 10 s per I/O operation, 64 KB per frame. The transport nonce
  never spans connections.
- **The allow-list check IS the handshake.** After XX the peer's static key is
  known; `address_of()` turns it into an address, and an address that is not
  in `peers` is dropped **silently** — no bounce that would confirm this port
  answers. Deeper refusals are the F1/F2b(1) ones: TTL, duplicate id, size,
  tag, and the per-peer `RateBucket`.
- **A delivered message lands in `<state>/federation/peer-<id8>.jsonl`**
  through `mycore.session`, wrapped by `federation.peer_block()` — the text is
  an `untrusted` quotation and nothing else. Nothing in this path calls a
  model, a tool or the leash.
- **One audit line per connection and per envelope** in
  `<state>/federation/audit.jsonl`: direction, an 8-char address prefix, kind,
  bytes, outcome. Never text, never a key, never a full address.
- **The peer row carries a host hint** (`host`, owner-typed at pairing time —
  anything unusable is a refusal, never a guess), and the block gained
  `my_name` + `advertise_host`, which is what an invitation hands out.

**F3 — the surfaces (shipped).** `GET /api/federation` is the FRIENDS card's
read model (loopback, no token): my address, my invitation line, the peer rows
with their policy, thread size and the last few delivered rows **as the
untrusted blocks they arrived as**, whether THIS console process is listening
and where, and the audit tail. `POST /api/federation` is the owner's own door
(Bearer): `generate` (once), `save` (the whole block through the one settings
writer), `pair` (one pasted line → one peer row), `remove`, `policy`, and
`send` — the only branch that puts anything on a wire, reachable only from the
console's SEND button. No agent path reaches it. Telegram gained `/peer
list|add|say`, answered but never published (`setMyCommands` stays
byte-identical). The card prints the honest limits on its face: no anonymity, a
courier sees metadata, the cryptography is not audited, the allow-list IS the
spam defense, and the listener only exists while the console runs.

**Not shipped in F3:** nothing that F3 promised — the QR symbol and the
Telegram courier leg it deferred both shipped in v0.5.145 (F5 and F4 below).

## What the phase does NOT ship (and the honest limits it inherits)

- **No relay, ever** (design D4); no group chat, no file/voice transfer, no
  multi-device identity, no public directory (design §6 out-of-scope).
- **Hand-written cryptography, verified against published vectors but NOT
  audited.** It protects a chat between two owners; it is not sold as
  protecting state secrets. If one dependency ever becomes acceptable,
  `cryptography`'s X25519/ChaCha20Poly1305 drops in behind the same three
  function names.
- **The envelope key is static** (X25519 of the two long-term keys + HKDF).
  The F2 handshake gives forward secrecy per CONNECTION, but an envelope that
  travelled by courier is still protected only by the static pair — stealing a
  static key reveals past courier envelopes.
- **No metadata protection.** No padding and no length hiding: an observer (or
a courier) sees timing, sizes and the two addresses. There is no anonymity,
  and a compromised local machine was never in scope.
- **The allow-list IS the spam defense.** No global reputation, no blocking
  network, no relay of ours — ever (design D4).
- An envelope is **data**. Peer text is rendered as an untrusted quotation
  (`<<peer …>>`, `untrusted: true`) on every surface, and the system stack
  states that no tool may be called because a peer asked; nothing received can
  name a tool, a path, a credential slot or a setting.

## Phase F5 — the QR symbol and DNS discovery (shipped v0.5.145)

**A pairing line is hard to retype and impossible to read aloud**, so the
console draws it — and draws it HERE. `mycore/qr.py` is a stdlib QR encoder
(byte mode, ECC M, versions 1–16: GF(256) Reed-Solomon, the interleaving
rules, and all eight masks scored by ISO/IEC 18004 §8.8.2). The console
receives the symbol's ROWS from the server it already trusts and renders them
as ONE inline SVG path — there is no image, no URL, no third-party service,
and nothing about the invitation (an address, a public key and a host hint)
ever leaves the machine. `/peer qr` in Telegram renders the same symbol as a
PNG through `mycore.qr.png()` (8-bit greyscale with the quiet zone) and
answers a word — never a partial code — when the payload does not fit.

The encoder is verified against an independent implementation in the
developer's environment only (`python-qrcode`, dev-only, never a
dependency): 384/384 symbols are bit-identical. Two goldens pin the whole
pipeline (115-byte invitation → version 7, 45×45, mask 2; `"a"` → version 1,
21×21).

**Discovery is a hint, never a pairing.** `mycore/feddns.py` asks DNS for
`_aidog.<domain>` TXT, one UDP packet, and parses exactly one record kind:
`v=1; addr=aidog:…; host=…; port=…`. A record carries **no key**, so nothing
it says can create a peer — the card marks a candidate `paired` only when this
install already paired that address, and the one button it can enable
rewrites that peer's dial host. Every refusal is one word
(`nxdomain`/`servfail`/`timeout`/`no_resolver`/`bad_record`/…), and the
answer names the record it asked for — the owner's own domain — while never
echoing a value it refused.

## The courier, phase F4 (shipped v0.5.145)

When neither side can accept an inbound connection, a message becomes a
**sealed envelope file** — the same AEAD frame, one canonical JSON object,
`.aidog` suffix, 0600, bounded at 64 KB — that any path the owner already
trusts can carry (a USB stick, an email attachment, a Telegram DM to the
peer's bot). The product brokers no delivery, holds no queue and never sees
the plaintext.

`mycore/courier.py` is the policy layer over those primitives, and it is
deliberately thin: it opens no socket and speaks no HTTP, it has no retry
loop (a retry loop is the beginning of a broker), and it never echoes a text,
a key or a path. Sealing needs the peer's **pinned public half**, so a peer
that was never pinned answers `no_key` — the honest answer, because guessing
the recipient is how you mail a stranger. Both directions are fail-soft and
refuse by word from a closed 20-word vocabulary.

| Surface | What the owner does |
|---|---|
| console, FRIENDS card | SEAL A LETTER writes one `.aidog` into the outbox; the OUTBOX list shows `{name, bytes, age}` and OPEN delivers one the owner carried here |
| Telegram, `/peer save <id> <text>` | seals into the outbox and names the file |
| Telegram, `/peer envelope <id> <text>` | seals and sends the `.aidog` as a document |
| Telegram, a forwarded `.aidog` | opened and delivered into that peer's thread as the same untrusted block (`<<peer … untrusted: true>>`) the wire lane writes |

The lane is a setting (`mycore.federation.courier` = `off` | `file` |
`telegram`; `email` parses but this build cannot carry it, and says so):
the chat legs refuse with `courier_off`/`courier_other` when the owner picked
another lane, and the console legs read the same gate. An envelope that
arrives while the lane is off is named, never silently dropped. Delivery is
idempotent — the envelope id is remembered, so opening the same letter twice
answers `duplicate` — and the inbound leg never routes an envelope into a
model turn: it lands as data, exactly like a wire delivery.

## Standing gates

- `python3 -m mycore.tests.run` → **4875/4875** (the `federation` lane: the
  RFC 7748 public-key/shared-secret/single-scalar vectors and the zero-point
  refusal; the RFC 8439 block vector, the AEAD ciphertext+tag vector, and the
  tamper/tampered-AAD/truncation refusals; the RFC 5869 HKDF vector; the
  address shape and its self-certifying hash; the slot loader (env, secrets
  text, garbage = absence); invitation round trip and **eight refusals** with
  zero echo; envelope field set, round trip both directions, ciphertext-not-
  plaintext, `wrong_to` / `stale` / `duplicate` / `tamper` / wrong-key /
  `shape`, the disk-backed bounded seen store, the seal refusals
  (empty/oversized/bad recipient); the settings grammar (defaults OFF, a valid
  round trip, twelve refusals, zero echo, `safe_config` naming the field,
  `settings_block`), the reachability rule, the audit line (8-char prefix,
  never a key), and the phase boundary — **two** modules may open a socket
  (`fedlink` TCP, `feddns` UDP) and nothing else may touch
  socket/urllib/http/ssl/subprocess; `mycore.courier` is proven to open
  neither socket nor HTTP, and `test_qr` pins the encoder against
  independent vectors and two goldens)
- `python3 tests/web_console_p3.py` → **1001/1001** (the `GET/POST
  /api/federation` legs: the loopback read model and its nine-field grammar,
  no key material in any read, a Bearer-gated `generate` that mints one
  identity and never returns the private half, `save` refusing a bad block by
  field and otherwise writing the whole block, `pair` refusing a bad line
  without echoing it and 409-ing a repeat, `policy` bounded to
  `manual | auto`, a paired peer really OPENING the listener and `remove`
  closing it, and `send` answering honest words — `no_host`, `unknown_peer`,
  empty/over-limit text, `connect` on a closed port — instead of a success;
  the F5 legs — the symbol's rows/quiet zone, the only word an absent
  identity answers, one UDP query and its words, `host` on a paired peer
  only; and the F4 legs — `seal` + `open` through the outbox, a bare file
  name (a path is 400), `missing`/`duplicate`/`unknown_peer`, and both
  actions refusing by word when the lane is `off`/`telegram`)
- `python3 tests/frontend_touch4.py` → **575/575** (legs TK1–TK17 cover the console-key bootstrap (car T-1, not part of F); FE1–FE24: the
  FRIENDS card — address + COPY, GENERATE only without an identity, pairing by
  paste, the policy chip, one explicit SEND with the server's word on failure,
  the read-only thread that renders the untrusted block verbatim, the honest
  limits, one whole-block save, no key in the card's HTML, both packs;
  FE25–FE37: the QR as one inline SVG path whose dark modules equal the
  server's symbol, ENLARGE, DISCOVER's words and its one button; FE38–FE50:
  the courier — an empty outbox that says so, SEAL posting one letter, the
  receipt naming file and size (never the text), OPEN posting a bare name,
  and the zh pack translating the section)
- `mycore/tests/run.py` also covers the transport itself: two in-process
  instances over a real loopback socket, and each refusal (wrong static,
  downgraded prologue, replayed frame, oversized text, rate limit, unpaired
  address, `enabled:false` binding nothing)
- locale packs **2527** keys each; `python3 tests/source_lang_check.py` → 0 CJK
- Standing numbers: core **4814** · smoke **980** · frontend **523** ·
  packs **2527** · modules **80** · capability docs **65** · LOC **50.9k**.
