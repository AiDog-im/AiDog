# AI wallet — bounded model-credit top-up and optional receiving

Status: implemented in v0.5.186. Module `mycore/aipay.py`; contract routes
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
