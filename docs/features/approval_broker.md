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

- **Standing gates**: `python3 -m mycore.tests.run` → **5912/5912** ·
  `python3 tests/web_console_p3.py` → **1282/1282** ·
  `python3 tests/frontend_touch4.py` → **1364/1364** · locale packs **3347**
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
