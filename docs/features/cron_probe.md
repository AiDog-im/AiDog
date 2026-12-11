# Test now — does this job reach anyone? (car Y-1)

A cron job could be created, pointed at a chat, and then nothing happened for
a day. The owner had two ways to find out whether it works: wait for the
schedule, or press **run** — which executes the job for real (a `prompt` job
spends a model turn, and a `message` job sends text the owner will read as the
job's output).

A probe is the third question, and the cheapest one: *can this job reach me at
all?*

## What a probe is

`POST /api/cron {action:"probe", id}` queues one test. The **service** delivers
it — the console never sends to a chat itself — through the exact chain a real
fire uses (`_cron_deliver` → `_origin_deliver`: channel route → int chat →
fallback slot → log-only). A test that went around that chain would prove
nothing about the chain.

The line it sends says what it is:

```
[test] Cron "Standup" — this is a test message. Nothing was scheduled.
【测试】定时任务「Standup」—— 这是一条测试消息，没有触发任何计划。
```

The job's name rides the message so a test arriving out of schedule can never
be mistaken for which reminder it belonged to, and the sentence states that
nothing fired.

## What a probe is NOT

| it never… | because |
|---|---|
| advances the schedule | `mark_fired` is untouched: a `once` job stays pending, an interval job keeps its window |
| touches `lost_count` | that counter describes **scheduled** fires that went nowhere; a test moving it would corrupt the job's own reliability record |
| runs the job | no model turn, no tokens — that is what `run` already does |
| calls the chain when there is nowhere to go | `_origin_deliver` answers "none" by draining the outbox for someone else's turn; a probe that cannot deliver must not disturb a pending send |
| claims a delivery it did not observe | the class is what happened, not what was hoped for |

## The verdict

Closed set (`mycore/scheduler.PROBE_CLASSES`):

| class | meaning |
|---|---|
| `sent` | the delivery chain handed the line to a transport (the label says which road: `origin`, `wd`, `channel:<route>`) |
| `no_target` | the job has nowhere to deliver — nothing was attempted |
| `failed` | the transport raised (an honest failure line, one per probe) |
| `unknown` | the class word on disk was junk — a record we cannot parse is not a verdict |

Stored on the job as `probe_result = {at, class, label}`; the read side
(`probe_of`) coerces junk to `unknown` and absent to `None`. The console
computes the **age** — no clock is stored next to the verdict.

## Queue, not a call

The flag is `probe_pending = {at}` on the job, claimed by
`scheduler.take_probes()` **mark-first**: the flag is cleared and persisted
before the send, so a crash loses one test message and never duplicates one.

Three answers to the request, never one invented one:

- `queued` → 200, `queued: true`, the row shows the wait
- `busy` → 409, one test at a time per job (two queued tests are two messages)
- `unknown` → 404

If the service is not running, nothing consumes the flag. The row therefore
shows the **wait**: `test queued (waiting 12s)` while it is fresh, and
`test queued 4m ago — is the service running?` past a minute. A console that
kept saying "sending…" would be lying about a process that is not there.

## On the row

`GET /api/cron` rows carry `probe_result` (`{class, age_sec, label}`) and
`probe_awaited_sec` (a number while queued, `null` otherwise — never `0` for a
finished test, which would read as "queued 0s"; a live finding fixed in this
car).

The row shows one sentence and one button:

- `test message sent via signal · 11m ago`
- `test not sent — this job has nowhere to deliver · 30s ago`
- `test failed — the route refused it · 5s ago`
- `test result unknown (unreadable record)`
- `test queued (waiting 12s) — the service sends it within a minute`
- `test queued 4m ago — is the service running?`
- never tested → **nothing at all** (no invented verdict)

An unrecognised class word is printed as itself (evidence over vocabulary).
Colour echoes the class; the sentence is the truth, so a colour-blind reader
loses nothing. The button is a 24px thumb target on a phone.

## Standing gates

- core **5089** (`test_cron_probe`, 38 legs: the three queue answers,
  mark-first, the closed set, junk-to-unknown, the REAL chain with the send
  point stubbed, the test line's own words, schedule/lost/`last_delivery`
  untouched, `no_target` without touching the chain, a raising transport,
  the failure line's type-name-only rule, and every UI key in both packs)
- console smoke **1028** (7 legs: queued + flag on the job, the row's waiting
  age, 409 for a second request, 401 without the bearer, 404 for an unknown
  id, the display shape of a verdict, junk surfaced as `unknown`)
- console UI **780/780** (21 probe legs: the button asks for its own job, the queued
  sentence + disabled button, five verdicts in en and zh, a finished test not
  reading as queued, an unknown class printed verbatim, nothing for a
  never-tested job, the service-absent question, a 24px phone target)
- locale packs en + zh, one key per sentence (`cron.probe.*`), plus the
  service-side line (`cron.probe.text`)

## A receipt is not a send (car AG-1)

`sent` says the chain handed the line to a transport. That is not the same
claim as *the platform took it*: Telegram's send answer carries a
`message_id`, which means the API accepted the message and gave it an
identity. The probe records that as `receipt: "ack"` and the row adds
`· acknowledged by the platform`.

Three rules keep the claim honest:

1. **Only evidence produces it.** The receipt is appended where the send
   answer is inspected, so a transport that returns nothing (or raises)
   produces no receipt — never a hopeful one.
2. **Only one route can prove it today.** A channel adapter (`Channel.send`)
   answers a bool, so no `ack` is ever recorded for `channel:<route>`; a leg
   asserts the plain-acceptance row does not use the receipt sentence.
3. **The closed set is enforced twice.** `note_probe` stores `"ack"` and
   nothing else (an invented word is dropped), and `probe_of` refuses a junk
   `receipt` found on disk — a record without a receipt keeps the exact shape
   it had before this car (`"receipt" not in probe_of(...)`, not
   `"receipt": ""`).

The log line names the receipt class and never the id:
`CRON_PROBE … receipt=ack`.

## A number in a page's own footnote

The `caps.sub` sentence in `site/index.html` is the no-JS fallback for the card
subtitle, and it carries the capability-doc count in prose ("…the capability
docs, 70 of them in the repository today…"). v0.5.154 shipped it one release
behind (69) because `docs_numbers` pinned the fact **tile** and the i18n JSON
but not that sentence; only the dev CI's `deploy_site` run noticed, after the
release was public. `tests/docs_numbers.py` now pins every `N of them` copy
too (reverse-proofed: putting 69 back prints
`FAIL site/index.html: caps.sub capability docs = '69', expected '70'`).
Same rule as v0.5.152's llms Evidence line: a human-readable number without a
local gate is a number that will eventually lie.
