# Cost and CI guardrails (ops car OPS-1, 2026-12-14)

Two ways this project could quietly become expensive or unreliable, both fixed
here. Neither was triggered by our own traffic; both were triggered elsewhere
(BitTorrent-style resource exhaustion deserves the same defence).

## 1. Cloudflare D1: row reads are the currency

Free tier: **5,000,000 row reads/day**; Pages/Workers: 100,000 requests/day.

Measured today (seven-day p95 from the hourly sampler,
`python3 deploy/free_tier_report.py`):

| metric | p95 daily | limit | fraction |
|---|---|---|---|
| pages requests | 9,178 | 100,000 | 9.2 % |
| d1 rows read | 3,295 | 5,000,000 | 0.066 % |
| d1 rows written | 20 | 100,000 | 0.02 % |
| kv reads | 13 | 100,000 | 0.013 % |

So the account is nowhere near the limit. The danger was structural, not
present: `/api/stats` aggregates with `COUNT(*)`/`SUM()` over the whole ledger
plus a 5,000-row model read, and it only cached **per isolate**. Cloudflare runs
many isolates, so N warm isolates × M crawler hits = N×M full scans, and the
cost of one scan grows with the table. At a few tens of thousands of rows that
path is 200k rows per cold call — 25 calls and the daily budget is gone.

Fix: one **edge cache entry per URL** (`caches.default`, keyed on the
production origin), `/api/stats` 300 s and `/api/health` 60 s, in
`site/functions/api/_ledger_lib.js::edgeCached`. Same helper, same reasoning as
`/api/gh` already used. A cache miss still costs what it costs; a cache hit
costs nothing and never reaches D1.

Rules that follow:

- Any new D1-backed endpoint gets `edgeCached` with a TTL that matches how fresh
  its data must be. No exceptions, including "it is only a health check".
- Never aggregate over an unbounded table inside a request. If a number must be
  exact and cheap, keep a rollup row written by the ingest path.
- `deploy/free_tier_report.py` is the meter. A metric at 70 % of its limit is a
  fix-now, not a watch-this.

## 2. GitHub Actions: minutes are the currency

Private repos bill included minutes; **macOS runners bill at 10×**, Windows at
2×, Linux at 1×. Our desktop and portable workflows each run a 3-4 OS matrix.

The workflows used to trigger on `push: tags: v*`. A release night with three
version bumps therefore started **21 heavy jobs** (seven of them macOS), which
exhausted the included minutes within the evening. The symptoms looked like
infrastructure faults, not quota: macOS jobs sat `queued` for hours while Linux
jobs of the same run finished, and `upload-artifact` returned
`401 Server failed to authenticate the request` because artifact storage was
refusing writes.

Fix:

- **No tag trigger.** `desktop-build.yml` and `portable-build.yml` are now
  `workflow_dispatch` only — a manual safety net. Releases are built locally
  (the documented chain in `portable_build.md`), so CI was paying twice for the
  same artifacts.
- **Artifact retention 14 → 3 days.** Nothing reads a CI artifact after the
  release it belongs to is uploaded.
- `private-quality.yml` stays on branch push: one Ubuntu job, no matrix, no
  artifacts.

### 2.1 Platform legs are tripwires, not gates (car OPS-4)

Every gate above runs on `ubuntu-latest`, and Ubuntu is not where the product is
used: the portable build ships a **Windows** `.exe` and the desktop client is an
Electron app. Two platform bugs were found by hand, not by CI — `os.chmod(0600)`
is a documented no-op on Windows (so the secrets file was protected by the
account profile, not by the mode the code claimed), and path handling differs
enough that a green Linux run says nothing about drive letters.

So `private-quality.yml` gained a `windows` job — and it is deliberately **not**
on push:

| | gate (Ubuntu) | tripwire (Windows) |
|---|---|---|
| trigger | every push to `main`/`dev` | weekly (`17 3 * * 1`) + `workflow_dispatch` |
| billing | 1x | 2x |
| runs | core + smoke + site + deploy lanes | **core suite only** |
| a red run means | do not merge | investigate the platform |

The shell/deploy lanes (`portable_build`, `deploy_site_cf`, `site_pulse`) stay
Linux-only on purpose: they are bash scripts asserting POSIX behaviour, and
"make it pass on Windows" would mean deleting the assertions that make them
worth running.

Rules that follow:

- A CI job that could be a local script is a local script. CI is for things that
  must run on a clean machine (or on an OS we do not have).
- Never put a 3-4 OS matrix behind a trigger that a release automates.
- If a job sits `queued` while its siblings finish, suspect quota, not code —
  and if artifacts answer 401, suspect it too.

## 3. What "healthy" looks like

- `python3 deploy/free_tier_report.py` → `ok` for every metric, seven-day p95.
- GitHub: no `queued` run older than an hour; `private-quality` green on `dev`.
- A release never starts more CI jobs than a person would.
