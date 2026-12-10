# Channel credential check (car X-2, 0.5.153)

**The problem this ends:** a row could say `enabled · configured` while the
token behind it had been revoked weeks ago. `configured` proves the *shape* —
the slots have values in them — and nothing about whether the provider still
accepts that value. Sending a real message is the only perfect test, and doing
that on a settings page would be a side effect nobody asked for.

So there is a third question, next to inbound health (*can we still hear?*)
and the delivery record (*were we ever heard?*):

> **Does the key open the door?**

`POST /api/channels/verify {route}` answers it with a **read-only probe** — a
call that authenticates and reads one endpoint, and posts nothing.

## Where it lives

| Piece | File |
|---|---|
| the probe | `Channel._probe()` — one override per route; the base answers `unsupported` |
| the runner | `Channel.verify()` — enabled → configured → probe → classify → record; never raises |
| the record | `<state>/channels/<route>.verify` (JSON, atomic temp + `os.replace`) |
| the view | `Channel.verify_state()` → `verify_map()` → `GET /api/channels` row field `credential_check` |
| the trigger | `POST /api/channels/verify` (Bearer `WEB_TOKEN`), console button per route |
| the sentence | `web/static/app.js` `paintVerifyNotes()` + `#chanList [data-chan-verify-note]` |

```json
{"last_ts": 1796883926.07, "ok": true, "class": "ok"}
```

Three fields. No credential, no URL, no provider text — `class` is coerced
into a closed set, so nothing else can be stored even by a future caller:

| class | means |
|---|---|
| `ok` | the provider accepted the credential and answered the read |
| `disabled` | the route is off in settings (no call made) |
| `no_credentials` | a slot or setting is empty (no call made) |
| `unauthorized` | HTTP 401/403, or the provider's own auth-error code |
| `rejected` | a 4xx that is not auth, or a 200 carrying an error body |
| `unreachable` | 5xx, DNS/TLS/timeout, or any unexpected exception |
| `unsupported` | this route has **no read-only call at all** |
| `unknown` | the record itself was unusable (coerced, never invented) |

## What each route probes

| route | call | read-only because |
|---|---|---|
| `discord` | `GET /api/v10/users/@me` | returns the bot identity |
| `slack` | `auth.test` | the canonical token check; body decides (`ok:false` is a refusal, not a 200) |
| `email` | SMTP `STARTTLS` + `LOGIN` + `NOOP` + `QUIT` | authenticates, reads no mailbox, sends no mail |
| `feishu` | `POST /auth/v3/tenant_access_token/internal` | that exchange **is** the credential check |
| `wechat` | `GET /cgi-bin/token` | fetches the access token; message-free |
| `whatsapp` | `GET /{phone_number_id}` | reads the number node's metadata |
| `signal` | `GET {url}/v1/about` | reaching the local daemon is the whole check |
| `webhook` | — | **every** request to a webhook URL *is* a message |
| `dingtalk` | — | same: the URL is the group, the POST is the delivery |

The last two answer `unsupported`, and the console says so in words instead of
showing a green tick it did not earn:

> `credentials: this route has no read-only check — only a real message proves it`

That sentence is the honest answer, not a gap to be papered over. A webhook
probe would have to deliver a payload to a real group chat; "check my
credentials" must never mean "post to a customer's room".

## What the row says

| record | the row |
|---|---|
| nothing on file / unreadable | **nothing at all** (shape-hide — "never checked" is silence, not a green tick) |
| `class: ok` | `credentials: valid · 2m ago` (green) |
| `class: unauthorized` | `credentials: refused by the provider · 45s ago` (red) |
| `class: no_credentials` | `credentials: slots are empty · 5s ago` (red) |
| `class: unreachable` | `credentials: the provider could not be reached · 1m ago` (red) |
| `class: unsupported` | `credentials: this route has no read-only check — only a real message proves it` (grey, no age: nothing was checked) |
| a class the console does not know | the class word itself, verbatim (evidence over vocabulary) |

## Decisions

- **Explicit trigger only.** No page load, no poll, no timer ever probes. A
  probe opens sockets; a settings page must not do that because someone
  looked at it.
- **A separate file from `<route>.out`.** "The key works" and "something was
  delivered" are different claims, and neither may stand in for the other: a
  route can check green and still never have sent (that is exactly the pair
  X-1 and X-2 now make visible side by side).
- **The body decides when the status is 200.** Slack answers `200 {"ok":
  false}`; feishu and wechat answer `200` with a numeric error code. Trusting
  the status alone would paint a revoked token green.
- **Store only the class.** Provider error text can echo a secret fragment
  (wechat's `errmsg` famously can), so it never leaves the adapter — not into
  the file, not into the API, not into the console.
- **One probe per press, per route.** No "check all" button: nine probes at
  once would be nine sockets and nine rate-limit entries the owner did not ask
  for.

## Honest limits

- **`ok` proves the credential, not the configuration.** Discord can accept
  the bot token while the bot lacks `Send Messages` in a particular channel;
  that only fails on a real send.
- **Some routes are authenticated but not authorized per target.** WhatsApp may
  return the node and still refuse a template; a probe does not walk ACLs.
- **`unsupported` is permanent for webhook/dingtalk** unless a provider ships
  a dry-run endpoint — deliberately not faked with an empty POST.
- **Age is displayed on purpose.** A check from three days ago says three days
  ago; it is a record of a past probe, not a standing guarantee.
- **The check does not run itself after a settings change.** Editing a slot and
  then pressing the button is the loop; a green row plus a stale age is the
  clue that you have not done it yet.

## Gates

- core **+61** (`test_channel_credential_probe`, 61 legs): every probed route's happy path, the URL each probe hits (and
  that none of them targets a message endpoint), status→class mapping,
  body-decided refusals, disabled/empty-slot/unsupported answering with zero
  transport calls, an unsmuggable class, a corrupt record as honest unknown
  *and* rebuilt by the next probe, no temp file left, never raising, and the
  map covering all nine routes.
- console smoke **+7** on the real HTTP surface: 401 without the token, 400 for
  a missing/unknown route, a 200 whose body is exactly `{ok, class,
  credential_check}`, no slot name / token / URL in the answer, the row
  carrying the check afterwards, and `unsupported` said out loud.
- console UI **+16**: five classes rendered in en and zh, an unknown class
  printed as itself, a never-checked route showing nothing, the button asking
  for *that* route and repainting from the server's record, translated labels
  after a language switch, a 24px thumb target at 390px, and the `url` field
  labelled by its ROUTE (a signal daemon address, not a webhook receiver).

## A number with no gate is a number that lies

`site/llms.txt` and `llms-full.txt` state the capability-doc count inside their
Evidence line, and nothing read it: while every other surface said 69, the
machine-readable summary still said **63** — six documents behind. Found by
this car, fixed here, and now pinned by `tests/docs_numbers.py` (with a
reverse-proof: setting it back to 63 fails the suite).
