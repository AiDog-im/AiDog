# One failed call, one named cause (v0.5.149)

A model call can fail in ways a person must be able to tell apart. Before this
car every one of them produced the same sentence — "the model could not answer
this turn" — so a mistyped key, a provider outage and an unreachable socket
looked identical, and the only advice on offer was the same advice.

## 1. The classifier

`mycore/failurecopy.py` is a closed set: `auth`, `notfound`, `rate`,
`request`, `server`, `other_http`, `timeout`, `network`, `protocol`,
`noupstream`, `other`. It reads the note the loop already writes (the vetted
`ModelError` text, `transport failure: …`, `response is not JSON`), not the
provider's body:

| Note | Kind | Key |
|---|---|---|
| `HTTP 401` / `HTTP 403` | `auth` | `err.model.auth` |
| `HTTP 404` | `notfound` | `err.model.notfound` |
| `HTTP 429` | `rate` | `err.model.rate` |
| `HTTP 400` / `405` / `413` / `415` / `422` | `request` | `err.model.request` |
| `HTTP 5xx` | `server` | `err.model.server` |
| any other status | `other_http` | `err.model.other_http` |
| `transport failure: TimeoutError` | `timeout` | `err.model.timeout` (or `…timeoutAt` with the budget) |
| `transport failure: URLError` / `ConnectionError` | `network` | `err.model.network` |
| `response is not JSON` / missing `choices` | `protocol` | `err.model.protocol` |
| no upstream configured | `noupstream` | `err.model.noupstream` |
| anything else | `other` | `err.model` (the old generic line) |

Two rules keep it honest:

- **Only a 3-digit status leaves the note.** The reason phrase and the
  provider's own message never reach the reader — a test asserts that
  "Incorrect API key provided" cannot appear in the reply even when it appears
  in the note.
- **A number is only quoted when the caller knows it.** The timeout line says
  "within {sec}s" only when the caller passes the budget this endpoint is
  actually held to (`effective_timeout(cfg)`: `cfg.timeout` for a public
  endpoint, the L1 loopback floor for a local gateway). Without a budget it
  says "within the endpoint's own timeout" — no invented seconds.

`render(fmt, note, timeout_sec=…)` returns `(kind, line)`. A broken pack entry
falls back to the English generic sentence, and if even that fails the console
renders its own "(no output)" — copy never breaks a turn.

## 2. Where it is used

| Surface | Behaviour |
|---|---|
| Console (`web/server.py`, `POST /api/chat`) | the `done` frame carries `error_kind`; the text is the localized line. The vision-rejection note keeps its own precise text |
| Telegram / cron (`mycore/service.py`) | the same classified line, through the service's own translator |
| OpenAI gateway (`/v1/*`) | unchanged: a fixed class string (numeric status only), the full note stays in the log |
| Session history | unchanged and deliberate: the raw note is persisted as the honest record, while the screen and the wire get the advice |

## 3. The silence line

A turn that stalls is a fact with two numbers, and the server owns both. The
console's heartbeat (a 5 s tick, a 20 s threshold) sends a `progress` frame
carrying `slow_sec` (how long nothing has landed) and `timeout_sec` (the budget
this endpoint will be held to). The client composes the sentence in the
reader's language (`chat.slowLine` / `chat.slowLineCap`), paints the badge
`slow · Ns`, and returns to "thinking" the moment any other frame arrives.

Why the tick is 5 s: with a 10 s tick the first check after a 26 s stall can
land at 19.99 s of silence, skip the frame, and the next one would come at
30 s — a turn that holds the reader for half a minute would say nothing at all.
The smoke suite drives a real 26 s stall and asserts the frame.

## 4. The one jump that fixes it

`error_kind` also drives the client: every kind except `other` renders one
button under the failure bubble (`OPEN MODEL SETTINGS`) that jumps straight to
the Model card. A kind the console has no advice for renders no button — never
a dead one.

## 5. Gates

| Suite | Result |
|---|---|
| `python3 -m mycore.tests.run` | **5023/5023** (U-1: 28 legs — the closed set, the status-only rule, the reason phrase never travelling, the budget rule, zh parity, the fail-soft translator, `effective_timeout`) |
| `python3 tests/web_console_p3.py` | **1024/1024** (11 legs: a 401 and a 500 through the real console, the raw note kept in the transcript while the screen gets the advice, the 26 s stall's frame with its two numbers and the plain fallback message, the turn still finishing) |
| `python3 tests/frontend_touch4.py` | **600/600** (10 legs: the wait line and the slow badge in en + zh, the reset on the next frame, an ordinary progress frame staying plain, the button's presence, its label, and the jump landing on the Model card) |
| the rest of the gate table | unchanged |

## 6. Known limits (honest)

- The classifier reads the kernel's note, not the provider's JSON: a provider
  that reports "insufficient quota" inside a `500` is still a `server` failure.
  Naming it would mean trusting text the product deliberately never quotes.
- The quoted timeout is the budget, not the observed wait: a turn that gives
  up after 120 s does not say which of the two numbers it hit.
- The `progress` frame is additive; a browser running an older build keeps the
  plain `model thinking (Ns)` message and simply ignores the new fields.
