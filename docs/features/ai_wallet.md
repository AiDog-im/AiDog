# AI wallet — bounded model-credit top-up and optional receiving

Status: implemented in v0.5.186; console key-package import and cloud callback verification added in v0.5.187. Module `mycore/aipay.py`; contract routes
`GET /api/aipay`, `POST /api/aipay/refresh`, `POST /api/aipay/topup`,
`POST /api/aipay/receiving/apply`, `POST /api/aipay/attempt/cancel`,
`POST /api/aipay/safety/resume` (all Bearer `WEB_TOKEN`); settings block
`aipay.*`; secret slots `AIPAY_SUBWALLET_PASSPHRASE` and optional
`AIPAY_API_KEY`; console card `#walletCard` (Settings → Model / Credentials,
ADVANCED tier only); background pass in `mycore.service` every five minutes
while enabled.

The card lets the owner point a bounded AIPAY sub-wallet at TokensHubs model
credits: when the active TokensHubs endpoint's balance falls below the
owner-set line, AiDog prepares a fixed-tier recharge order, quotes it with the
local AIPAY runtime, and pays only when the owner-signed capability returns
`allow`. It marks a top-up complete only after TokensHubs confirms the payment
**and** a fresh `/v1/balance` read is higher than before the order.

## What ships on and what stays off

- `aipay.enabled` and `aipay.auto_topup.enabled` both ship **OFF**. Enabling
  auto top-up requires a non-zero daily and monthly cap with
  `monthly >= daily >= tier_cents`; `tier_cents` is one of TokensHubs' fixed
  tiers: 500, 1000, 5000, 10000 cents.
- The auto-top-up block reuses the key slot of the active TokensHubs model
  endpoint (normally `MODEL_API_KEY`). It does not copy a key into a second
  slot; if several slots are filled the account is ambiguous and nothing runs.
- `aipay.receiving.enabled` is separate: it applies a local AIPAY merchant
  profile (shop name + a receiving address the owner controls). No funds move
  at apply time, no callback is registered and AiDog never holds received
  money.

## Credentials and the owner-only boundary

| Slot / input | Where | Purpose |
|---|---|---|
| `AIPAY_SUBWALLET_PASSPHRASE` | `secrets.env` slot, write-only | unlocks the imported encrypted sub-wallet key for unattended top-up; presence only in every response |
| `AIPAY_API_KEY` | `secrets.env` slot, optional | cloud merchant orders only |
| active TokensHubs model key slot | existing model-key slot | balance, order create, verify; never duplicated |
| mother-wallet recovery phrase, wallet PIN, backup password, approval key and its passphrase | **never enters AiDog** | owner-only browser/terminal actions |

The console never accepts or uploads the encrypted key package. The owner
imports it in a terminal with:

```
python3 -m mycore.aipay import-subwallet --package <your-package.json>
```

The helper prompts for the package passphrase (hidden, no echo) and passes it
to the child runtime through the environment, never argv. Signing a capability
uses the same pattern:

```
python3 -m mycore.aipay grant --chain <chain> --asset <asset> --to <recipient> \
  --per-payment <n> --per-window <n> --window-seconds <86400> --total <n> \
  --approval-mode auto --escalate-above <n> --expiry <ISO-8601>
```

The approval-key passphrase is typed only in that terminal prompt. The web
process and the chat service can read the policy status but can never sign,
grant, approve, kill or mint a wallet. The runtime bridge only invokes an
allowlisted set of read/quote/pay/merchant-profile tools; approval, grant and
key-management tools are refused (`tool_not_allowed`), and forbidden
passphrase/mnemonic environment variables are stripped from the child.

## State machine and safety invariants

- `data/mycore_service/aipay_state.json` (mode 0600, atomic replace, bounded
  history) holds one attempt at a time, the safety hold, receipts and UTC
  day/month committed caps. It never stores a key, passphrase, approval token,
  raw provider body or **checkout URL in any response** (the URL stays in the
  private state file while an attempt is live, and is never logged).
- A low balance first creates one TokensHubs order with a persisted
  `Idempotency-Key`; quote may return `deny`/`escalate` with
  `capability_missing` (or another policy reason). The order stays unpaid and
  the console shows a copyable human-only grant command built from the signed
  caps. A repeated tick with the same policy/settings fingerprint does not
  re-quote or re-order.
- The signed AIPAY capability is the real ceiling; the local daily/monthly
  caps only narrow it. Caps count reserved + paid orders; a cancelled or
  expired never-paid order releases its reservation. A completed order keeps
  its committed amount.
- Payment uses a stable idempotency key derived from the order number. Any
  unclear result (`pay_*`, provider timeout, malformed order, conflict) puts
  the loop on **hold** and asks the owner to press `I CHECKED — RESUME`. The
  same attempt/order/key is kept, so resuming cannot open a second payment.
- A top-up is `done` only after `POST .../verify` + `GET .../orders/{no}`
  report `credited` and a higher `GET /v1/balance`. Delayed credits or an
  unchanged balance time out into a hold; no second order is created.
- Cancelling via the card is allowed only while the order is provably unpaid
  and has no transaction hash; a possibly paid attempt answers
  `payment_maybe_sent`.
- A corrupt state file reads as `held: state_unreadable`; nothing starts and
  the hold cannot be cleared until the file is repaired.

## TokensHubs and AIPAY endpoints used

- `GET https://api.tokenshubs.com/v1/balance` — credits, 1 credit = 1/1,000,000
  USD; read-only, no charge.
- `POST https://api.tokenshubs.com/agent/v1/recharge/orders` — body
  `{"tier_cents": N}` and `Idempotency-Key`; no email/user fields.
- `GET .../orders/{order_no}`, `POST .../verify`, `POST .../cancel`.
- Local `aipay-agent` runtime (external, Node >= 22.18, installed by the
  operator; this product never downloads or npm-installs it) via one-shot
  `tool` calls: `aipay_subwallet_list`, `aipay_policy_status`, `aipay_quote`,
  `aipay_pay`, `aipay_merchant_profile_set`, `aipay_merchant_profile_get`.

No OAuth, no inbound callback and no webhook are required. The console is
loopback-only; all provider reads are pull-based from the backend.

## Console card

Settings → **AI wallet** (Advanced). It shows runtime/version, imported
sub-wallets, policy summary, passphrase presence, TokensHubs endpoint/key-slot
name, credit balance, auto state, current order, transaction hash, exact grant
command when a signed limit is missing, hold/resume controls, committed spend
and recent receipts. Labels and dynamic status words live in both locale packs
(`wallet.*`, `sec.wallet`); the table and state machine are covered by the core
suite, and the HTTP/secret/UI contract by the console smoke and frontend
suites.

## Bounds (honest limits)

- AIPAY is non-custodial: it cannot freeze, recover or sweep a sub-wallet; the
  balance and the signed capability are the limits. The runtime is an external
  dependency with its own dependency tree; first release detects it and shows
  copyable commands instead of installing it silently.
- Storing the sub-wallet passphrase in `secrets.env` enables unattended top-up
  and is an at-rest risk until the separate E2 encryption work is adopted; the
  UI states this and offers a clear button.
- TokensHubs credits are prepaid service value: no cash-out or refund API.
  A confirmed payment does not prove delivery. The loop is deliberately not
  connected to receiving: received money never funds the sub-wallet.
- Cloud merchant orders need the optional `AIPAY_API_KEY`; no webhook is
  supported in this car. Owner authorization for capability scope still needs
  Phase-0 live verification against the current TokensHubs checkout recipient.

## Console key-package import (v0.5.186 UX revision)

The owner no longer needs a terminal helper for the key package. Inside
Settings → AI wallet → AIPAY sub-wallet:

1. paste the encrypted `aipay-subaccount-key-v1` JSON into a write-only
   textarea (it is cleared on success and never echoed back);
2. type the package passphrase in the write-only password field;
3. press **IMPORT PACKAGE & SAVE PASSPHRASE**.

`POST /api/aipay/subwallet/import` (Bearer) validates the JSON and passphrase,
writes the passphrase to the `AIPAY_SUBWALLET_PASSPHRASE` slot, then hands the
package to the local runtime through a `0600` temporary file under the private
`AIPAY_AGENT_HOME`; the passphrase goes only through the child environment, the
temporary file is removed in a `finally` block, and the response contains only
`{ok, imported, passphrase_saved, subwallet:{family,address}}`. The automatic
top-up loop reads the saved slot at signing time, so the owner does not have to
retype it. The old terminal helper remains only as an advanced fallback path.

## TokensHubs onboarding for a beginner

The auto-top-up heading carries a **TokensHubs guide** badge linking to
`https://tokenshubs.com/docs#agent-recharge`, plus a collapsed first-time
checklist:

1. open `tokenshubs.com` in a browser and sign in / create an account (keep the
   password, email code and 2FA out of chat);
2. create a standard `sk-TH-` API key in their console; the compatible base
   URL is `https://api.tokenshubs.com/v1`;
3. in Settings → Model, press the TokensHubs preset (it fills the endpoint),
   paste the key into the model-key slot, pick a model and save. The wallet
   card reads the active endpoint and that key automatically.

The AIPAY email-only recharge path (TokensHubs shadow accounts / Mode L4:
`POST /agent/v1/recharge/intents`, then a human opens the emailed approval
link, and a shadow account must be claimed before it can log in or hold an API
key) is **not** called by AiDog. It cannot be unattended, would require mailbox
or one-time-code access (a credential this product refuses to ask for), and
would still leave the account unable to use the normal API key until claimed.
The card states this in plain words; the supported path is the owner's own
`sk-TH-` key.

## Cloud merchant callback + verification (v0.5.186 UX revision)

When **Also use cloud merchant orders** is ticked, the receiving fold reveals a
**Callback URL** field and **SAVE CALLBACK & TEST** button. AIPAY production
requires HTTPS (plain HTTP is only for loopback in non-production), so the
owner enters an HTTPS address that forwards to this console's
`POST /api/aipay/webhook` through their own tunnel/reverse proxy; AiDog itself
has no public ingress.

The action is `POST /api/aipay/cloud/webhook` (Bearer). It reads the SAVED
`aipay.receiving.webhook_url`, calls
`PATCH https://api.aipay.im/v1/merchants/me {"webhookUrl": ...}` with
`AIPAY_API_KEY` (never in a query or argv), stores any one-time
`webhookSecret` in the write-only `AIPAY_WEBHOOK_SECRET` slot and, if AIPAY
does not return one because a callback already existed, performs one
`PATCH {"rotateWebhookSecret": true}` to obtain one for this install. It then
calls `POST /v1/merchants/me/notifications/test {"channel":"webhook"}` — a
real signed test delivery with `test:true` and no sale behind it — and returns
only `{ok, reason, callback:{ok,status,error,duration_ms}, secret_saved}`.
The latest result is stored without secrets in the wallet state and shown on
the card. No API key, signing secret, response preview or raw provider body
ever comes back to the page.

`POST /api/aipay/webhook` accepts AIPAY deliveries even when a tunnel presents
a public Host header (the route runs before the loopback-Host guard; the HMAC
is the authentication). It verifies `X-AIPAY-Signature` over the exact raw
body as `sha256=HMAC-SHA256(secret, "<X-AIPAY-Timestamp>.<raw body>")`, rejects
timestamps outside five minutes, admits only `order.confirmed`,
`order.expired`, `order.cancelled`, `payout.confirmed`, `payout.failed` and
`webhook.test`, acknowledges self-tests, and records a bounded, idempotent
receipt ledger by `X-AIPAY-Delivery` (`data/mycore_service/aipay_webhook.json`,
mode 0600). It returns 503 when `AIPAY_WEBHOOK_SECRET` is unset, 401 on a bad
or stale signature, 400 on bad input/event and 500 on a failed receipt write
so AIPAY retries. No body, signature or secret is logged. The referenced flow
and signature formula come from AIPAY's published docs
(`merchant-order-service.md` §5.1, `integration.md`).
