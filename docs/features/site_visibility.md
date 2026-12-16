# Site visibility (aidog.im): PWA icons, AI-readable surface, visit counter

Scope: everything under `site/` that makes the marketing site installable,
machine-readable and countable. Design decisions and degradation semantics
for the three pieces shipped together (owner instruction, 2026-10-22).

## 1. PWA — installable, correct "Add to Home Screen" logo

Problem: the page only linked a 128 px `favicon.png`; mobile install prompts
therefore picked a wrong/low-res image. The canonical logo is
`site/assets/logo.jpg` (1192x1167, opaque, background already the page white).

Generated assets (`site/assets/icons/`, derived from `logo.jpg` with PIL —
regenerate any time by re-running the same script; sizes are asserted by
`deploy/deploy_site.sh --check` reaching them over the network):

| File | Size | Treatment |
|---|---|---|
| `icon-192.png` | 192x192 | square centre crop, full bleed |
| `icon-512.png` | 512x512 | square centre crop, full bleed |
| `icon-maskable-512.png` | 512x512 | logo at ~76% (12% safe-zone padding) on opaque `#fcfcfa`, `purpose: maskable` |
| `apple-touch-icon.png` | 180x180 | opaque `#fcfcfa` base + cover logo (JPEG has no alpha, so the base colour is painted first) |

`site/manifest.webmanifest`: name `I'm AiDog`, short name `AiDog`,
`start_url: /`, `display: standalone`, `background_color: #fcfcfa`,
`theme_color: #2892ff`, all four icons (maskable carries
`"purpose": "maskable"`). `<head>` links: `rel=manifest`,
`rel=apple-touch-icon`, `<meta name="theme-color" content="#2892ff">`.

## 2. AI-readable surface (pure English, verifiable facts only)

- `site/llms.txt` — llmstxt.org format: H1 + one-line blockquote positioning,
  then `## Product` / `## Interfaces` / `## Live stats` / `## Links`.
  Policy: only facts a reader can verify on the live site (permanently free,
  local-first console, self-developed core, Telegram-first channels, section
  anchors, the visits endpoint contract). No version numbers unless verified,
  no third-party brand words (the publish gate scans for them), no claims
  about endpoints that do not exist.
- `site/robots.txt` — `User-agent: * / Allow: /` plus the sitemap line.
- `site/sitemap.xml` — single URL `https://aidog.im/` with `lastmod`.

## 3. Visit counter (record + public display, Cloudflare free tier)

### Architecture

- **Storage**: Cloudflare **D1** database `aidog-site-ledger` (free tier:
  100k rows written/day vs KV's 1,000 — the binding constraint that forced
  the D2 migration; see `docs/design/usage_ledger_design.md`). The counter
  lives in table `site_visits`; its historical KV count was seeded once
  (max-seed, idempotent, re-run by `deploy/deploy_site.sh`) so the public
  number continues instead of restarting at zero. The legacy KV namespace
  `aidog-site-visits` and its `VISITS` binding stay provisioned this car —
  zero cost, instant rollback to the previous `visits.js`.
- **Endpoint**: `site/functions/api/visits.js`, a Pages Function (bundled into
  the Pages project; no extra Worker, no separate hostname).
  - `GET /api/visits` → `200`
    `{"count":<int>,"unit":"page views","note":"approximate, includes crawlers and refreshes"}`
  - `GET /api/visits?format=text` → `200` `text/plain` body `visits: <int>`
    (the AI/CLI-friendly form).
  - `Cache-Control: no-store` on every response.
  - **Failure semantics (red line)**: D1 binding missing or a D1 call throws →
    `503 {"error":"counter not configured"}`. The function never returns a
    fabricated number; the frontend never renders a fabricated number.
- **Binding**: the D1 database is attached to the Pages project's
  `deployment_configs` (both `production` and `preview`) as binding name
  `LEDGER`, via the same GET → merge → PATCH pattern as the KV binding, so
  re-runs are idempotent and can never drop other bindings/vars. The schema
  (`deploy/d1_migrations/0001_init.sql`, `CREATE ... IF NOT EXISTS`) is
  applied idempotently by the deploy script via `wrangler d1 execute --remote`.
- **Wrangler quirk (measured)**: `wrangler pages deploy` resolves the Pages
  Functions directory as `<process cwd>/functions`, *not* `<output>/functions`.
  The deploy step therefore runs from `site/`, where `functions/api/visits.js`
  lives. The functions directory is on wrangler's static-asset ignore list, so
  it is compiled into the Functions bundle only — fetching
  `/functions/api/visits.js` publicly falls back to `index.html` (no source
  exposure), which the deploy verification relies on.

### Counting semantics (honest scope)

One increment per endpoint GET. The footer block fetches once per page load,
so loads, refreshes and crawlers all count — approximate by design, stated in
the `note` field and in `llms.txt`. Deploy verification itself performs two
GETs (that is how increment is asserted).

### Frontend + i18n

- `site/index.html` footer: `<span id="visitsWrap" hidden>` wrapping a
  `data-i18n="footer.views"` label and `<span id="visits">` count.
- `site/assets/main.js`: one `fetch("/api/visits", {cache:"no-store"})` on
  load; on any failure (network error, non-2xx, non-numeric count) the whole
  block stays `hidden`. Success reveals it with the integer.
- Locale packs (`site/i18n/en.json`, `zh.json`, 307 keys each, same-name
  parity): `footer.views` = `"Page views:"` / `"页面浏览："`.

### Degradation ladder (what happens when a permission is missing)

1. D1 `D1 Edit` on the API token → database + binding + schema ensured → live
   200 counter (current state).
2. Binding/schema ensure fails → deploy still succeeds; `/api/visits`
   answers `503` honestly, `deploy_site.sh --check` prints `PENDING` (not a
   failure), footer block hidden, report carries the missing permission.
3. Worker custom-domain fallback and "hide the block" are the last resorts;
   no path ever displays a fake zero.

## 4. Verification gates

- `bash deploy/deploy_site.sh --check` (no writes) publicly asserts:
  `/llms.txt` 200 + first line `# I'm AiDog`, `/robots.txt`, `/sitemap.xml`,
  `/manifest.webmanifest` 200 + valid JSON with `name`/`icons`,
  `/assets/icons/icon-512.png`, `/assets/icons/apple-touch-icon.png`,
  `/api/stats` 200 with the aggregate shape (or `PENDING` on an honest 503),
  `/api/visits` 200 with two-GET increment + `?format=text` (or `PENDING`
  with an `error` body when the binding is absent). All curl calls use
  `--noproxy '*'`.
- `node tmp/shoot_site.js` (Playwright, local static server) — 62 assertions,
  including per-shot: manifest link in head, apple-touch-icon in head,
  theme-color `#2892ff`, footer visits block `hidden` without an endpoint or
  strictly numeric with one. The local server has no Pages Function, so that
  one legitimate 404 is filtered out of the js-clean console check (with a
  comment in the script); the real counter is asserted against the public
  domain by the deploy check instead.

## 5. Usage ledger + public charts (D2 car, 2026-10-31)

The same D1 database backs the anonymous usage ledger: installs report once
per UTC day (`mycore/ledger.py`, owner collect-by-default),
`POST /api/ledger` upserts the whitelist-exact payload, `GET /api/stats`
serves the public aggregates and the models-section chart renders them
(`site/assets/main.js`, honest placeholder until the endpoint answers).
Full design — schema, privacy whitelist, scenario rules, quota account,
rollback: `docs/design/usage_ledger_design.md`.

## 6. Site dynamics (car G, 2026-11-02): pulse snapshot, /models, platforms, PWA

- **Dated GitHub pulse, now auto-synced (owner report 2026-12-06)** — two
  honest sources for the `#pulse` card. The page loads **`GET /api/gh`**
  first: a Pages Function (`site/functions/api/gh.js`) reading the public
  GitHub API **unauthenticated** (no token at the edge — zero credential
  surface), one shared edge cache for 10 minutes, exact `/data/gh.json`
  shape — a new release appears within the TTL instead of waiting for the
  next site deploy. On any GitHub failure the function falls back to the
  **deploy-time snapshot** `site/data/gh.json` (written by
  `deploy_site.sh` stage 0 with the env-only `AIDOG_COMMUNITY_PAT`;
  stale-but-honest, always carrying its own `fetched_at`, re-checked
  within a minute so a recovery is not held hostage to the edge TTL).
  Zero KV cost either way — the free-tier KV write ceiling stays reserved
  for the visits counter. With neither source the card hides entirely;
  values render only from those two sources, so a stale number is visibly
  dated and nothing is ever fabricated client-side. `site/data/` is
  gitignored (machine state, not source); the deploy verify step asserts
  `/data/gh.json` **and** `/api/gh` 200 + shape after every upload (a
  version mismatch against the tree VERSION is a WARN, never a pass).
- **`/models` statistics page** — a self-contained sibling of `skills.html`
  rendering the FULL `/api/stats` document (all-time totals, last seven UTC
  days, per-model and per-scenario breakdowns) behind
  `models.html` + the home-page Models section links to it; listed in
  `sitemap.xml` (one `<loc>` per `<url>`) and `llms.txt`. Failure states
  copy the home chart: unreachable says so, zero data waits for the first
  report.
- **Platforms matrix** — an honest `#platforms` section on the home page
  (Linux reference path / Windows via WSL2 / macOS verified on arm64 /
  iOS-Android via bot + site), mirrored by a `Platforms:` line in
  `llms.txt` and a paragraph in both READMEs; the nav stays at its eleven
  anchors (the section indices run 01,01b…10 with `platforms`=02,
  `pulse`=10 — pinned by `tmp/e2e_site_redesign.js` and
  `tmp/roundc_site_probe.js`).
- **Console PWA (manifest only)** — `web/static/manifest.webmanifest`
  (served `application/manifest+json` via the `MIME` map) + manifest link,
  `theme-color` and apple-touch-icon in the console head, PWA icons in
  `web/static/`, and an honest LAN note in the Access card
  (`onb.accessLan`: loopback-only, SSH tunnel, no cloud endpoint; the
  install chip only appears once the page answers over HTTPS). **No service
  worker, by owner adjudication** — the console always reflects live local
  state, so there is deliberately no offline copy of it.
- **Gates**: `tmp/roundc_site_probe.js` carries the car G legs (34 checks),
  `tmp/e2e_frontend_ui.js` leg U14 covers the console PWA surface, and
  `deploy_site.sh` verify gained `/models` + `/data/gh.json`. The E2E suite
  inventory stays **22** — car G extended existing probes, never added one.
  The pulse legs now cover both sources: `node tests/site_pulse.mjs` pins
  the `/api/gh` function offline (live shape, teaser parity, fallback,
  503, cache reuse), and `python3 tests/deploy_site_cf.py` pins the
  deploy verify order including `/api/gh`.

## 3. First-screen weight (car SITE-2, 0.5.181)

Owner's ask: a beginner on a phone should be able to read the front page
without waiting. Measured on the wire (gzip -9 of every stylesheet, script,
eager image, favicon and manifest `site/index.html` names):

| First screen | Before | After |
|---|---|---|
| `index.html` | 17.5 KB | 18.2 KB |
| `assets/style.css` | 15.6 KB | 16.0 KB |
| `assets/main.js` | 10.4 KB | 10.7 KB |
| logo (the hero plate + two small marks) | **353.9 KB** | 18.6 KB WebP (816 @2x) **or** 32.8 KB JPEG fallback, + 2.2 KB mark |
| `favicon.png` | 31.0 KB | 13.8 KB |
| manifest | 0.4 KB | 0.4 KB |
| **total** | **429 KB** | **94.5 KB** (ceiling: the gate charges both hero candidates) |

What was wrong: one line of HTML. Every logo on the site — a 30 px header
mark, a 28 px footer mark, two 26 px badges and the 408 px hero plate —
pointed at the same 1192x1167, 363 KB JPEG, so a visitor downloaded 363 KB
before the first screen was readable, and three times over (the browser
caches it once). The favicon was a 31 KB 128px PNG saved without
optimisation.

What shipped:

- `deploy/optimize_site_images.py` — the generator (PIL, `--force` to
  regenerate): `logo-816.webp` / `logo-408.webp` / `logo-408.jpg` /
  `logo-64.jpg`, all derived from `site/assets/logo.jpg`. The source stays
  in the repo and **nothing on the site points at it**, so it is the
  generator's input, never a download.
- The hero is a `<picture>`: `srcset` 408w + 816w WebP, `sizes="(max-width:
  720px) 92vw, 408px"`, JPEG 408 fallback, `fetchpriority="high"`. Sizes
  come from the DISPLAYED size (`min(440px, 100%)` minus 16px padding = 408
  CSS px), not from a round number — which is why the WebP is 816px only at
  2x, and the JPEG fallback is deliberately the 1x size (a retina browser
  also supports WebP, so the 816px file exists in WebP only).
- Every 26–30 px mark points at the 2 KB `logo-64.jpg`; footer marks and
  badge images carry `loading="lazy" decoding="async"`; `favicon.png` was
  palette-quantised (31 KB → 13.8 KB, same 128x128 dimensions).
- `tests/site_weight.py` is the gate: it resolves each first-screen
  reference to a local file, gzips it at level 9, and fails when the total
  exceeds **200 KB**, when any first-screen image exceeds **60 KB**, when
  any page mentions the retired `assets/logo.jpg` again, or when a footer
  image is not deferred. A missing local file is a failure, never a zero. It
  prints the third-party references it did NOT count (today: the Cloudflare
  beacon) so "under 200 KB" can never be read as "no third party is
  contacted". The iOS `apple-touch-icon` is reported separately (55.8 KB) —
  it is fetched when somebody adds the app, not when the page loads.

Verified in Chromium at 1280px @1x (picks `logo-408.webp`), 1280px @2x and
390px @3x (both pick `logo-816.webp`): one hero file per load, the plate
still 406 CSS px wide, the small mark `logo-64.jpg`.

## 4. The order a stranger walks (car SITE-3, 0.5.181)

Owner's question: does the front page actually *sell the product*, and is the
order right for somebody who has never heard of it?

**What was wrong.** Two things, both about the person rather than the pixels:

1. **The desktop app was not on the page as a product.** The `#desktop` card
   still described a "Desktop HUD shell" — attach/detach mechanics, Linux/
   Windows/macOS build notes, "desktop suite 37/37" — that is, the shell as we
   built it in November. It never said the thing that now happens: you download
   **one file**, it fetches the product into `~/AiDog`, opens it, and leaves an
   `AiDog Desktop` shortcut on your desktop. A visitor was told how the shell
   attaches to a console they have not installed yet.
2. **The order started with philosophy.** After the hero came the engraved
   watch (four marks: SENSE / COUNSEL / PROTOCOL / RECOVER) — true, and the
   densest copy on the page — before anything said what you get, on which
   machine, or how to start.

**What shipped.**

| Position | Before | After |
|---|---|---|
| 1 | hero | hero (unchanged) |
| 2 | The engraved watch | **Get Started** (the hero CTA lands here) |
| 3 | Get Started | What you can do right after installing |
| 4 | First scenes | Run it on the system you already own |
| 5 | Platforms | **The desktop app — one file, and a door on your desktop** |
| 6 | Skills | Capabilities |
| 7 | Capabilities | Skills |
| 8 | Desktop | The engraved watch (why it behaves the way it does) |
| 9–13 | Sniff, Console, Models, Security, Pulse | Console, Sniff, Models, Security, Pulse |

- The nav follows the same path (`Home · Start · Download · Desktop ·
  Capabilities · Skills · Console · Sniff · Models · Security · Architecture ·
  Docs`), because a menu in a different order from the page is a second story.
- Section indices were renumbered (`01`–`11`; the watch carries its own
  eyebrow) — they had drifted to `01 / 01b / 02 …` with a duplicate.
- The download page now leads with **the window** (`01 · SIMPLEST`) and puts
  the folder table second (`02 · THE FOLDER`): the window installs the folder,
  so it is the shorter road, not an extra.
- `caps.c7B`, `desk.*` and `dl.windowSub` were rewritten in plain language in
  both site packs (no build-workflow jargon on the product's front door), and
  the honest status is stated once, in its own line: Windows/Linux builds are
  selftest-verified, the macOS build is unsigned (right-click → Open), and
  there is no code-signing certificate yet, so Windows shows an
  unknown-publisher prompt.

**The gate.** These numbers had four copies and three different values
(`desktop suite 37/37` in the HTML fallback, `38/38` in the packs, `135/135`
in the fact strip while the suite measured 140) because `scan_site` only pins
the numbers that existed when it was written. `tests/docs_numbers.py` now has
`scan_desktop_claims()`: the fact tile, the `caps.c7B` fallback, the same claim
in both site packs, and both llms surfaces must all state the HANDOVER §3
`desktop shell` figure — proven by flipping one of them to `135/135` and
watching the gate exit 1.

## 5. The five things that stop people (car SITE-4, 0.5.181)

The site had no FAQ, and the questions that actually stop a first install were
answered only inside `docs/` — which is where a person goes *after* giving up,
not before. The download page now answers five, on the same page as the table:

| Question | Why it is on this list |
|---|---|
| "Windows says unknown publisher — is my file broken?" | the honest answer is "no code-signing certificate yet"; SmartScreen warns on every unsigned program, and silence reads as a virus |
| "My network cannot reach github.com" | the shell already has a second road (`api.github.com`); a person on a blocked network otherwise assumes the product is broken |
| "Which line is my machine?" | about-this-mac wording, not "arm64/x64" |
| "It opened, but says something is not configured" | the first state is honest, not broken, and the banner names the missing slot |
| "Which version am I running?" | the console shows it, `aidog --version` prints it, and nothing auto-updates silently |

Every answer is a present-tense statement about the build in the table above;
none promises anything for later. `dl.faq*` carries 12 keys (title, sub, five
questions, five answers) in both site packs.

Gate: `docs_numbers.py::scan_site_faq()` — the page must name at least five
questions, questions must equal answers, every key must be non-empty in **both**
packs (a question whose answer exists in one language renders as a heading
followed by nothing), an answer under 40 characters is not an answer, and an
answer cannot quote something credential-shaped.

## 6. The console picture is a capture now (car SITE-5, 0.5.181)

`#console` used to be a hand-drawn mock — honestly labelled ("STATIC PREVIEW"),
but still a drawing: a visitor could not tell whether the product looks like that.
It now leads with a **real capture** of the console, and the mock stays below it
as the full-layout drawing it always was.

### How the shot is taken (and why that needed a car first)
`deploy/capture_site_shots.py` boots the **real** server against three throwaway
paths — `AIDOG_MC_STATE`, `AIDOG_SECRETS_FILE`, `AIDOG_SETTINGS_FILE` (the seam
car SEC-2 added) — with an **empty** secrets file, then screenshots two routes with
the cached Chromium:

| Route | What it shows | Why it is safe to publish |
|---|---|---|
| `/` (after dismissing the boot curtain) | Overview: Welcome card + "Get to your first working bot" checklist with live ticks | cropped to those cards — a throwaway run's red "Chat service not running" banner and the services table stay out of frame, and the machine's own uptime is not in the crop |
| `/app` | the everyday window: one sphere, one composer, "fold into HUD" | shipped static UI, no state at all |

Both captures are used: the console one leads `#console`, the window one sits in
`#desktop` beside the "one file, and a door on your desktop" copy — that section
argued its case in words, and a beginner had no idea what the window looks like.
The gate reads **every** `assets/shot-*` reference on the page, so a second
capture cannot slip in unchecked.

Without SEC-2 this script would have photographed **this machine's** real
`secrets.env` and `web/settings.json` — keys and channels on a public page. That
is why the seam car came first.

### Contract
- Nothing is staged, faked or filled in: the capture shows a **fresh install**,
  which is exactly what a visitor is about to get. No demo data, no invented
  numbers (the site's standing rule).
- Below-the-fold, `loading="lazy"`, `decoding="async"`, explicit `width`/`height`
  (no layout shift), 25.4 KB WebP at 1200 px — inside `site_weight`'s budget
  (first screen 94.5 KB of 200 KB, unchanged because the image is lazy).
- Alt text and caption live in both site packs (`console.shotAlt` /
  `console.shotCap`, plus `console.window*` for the window shot).

Gate: `docs_numbers.py::scan_site_shot()` — the page must point at an existing
`assets/shot-*` file under 60 KB, carrying `loading="lazy"` and a translated alt,
with every `console.shot*` / `console.window*` key non-empty in **both** packs.

### Regenerating
```
python3 deploy/capture_site_shots.py            # writes site/assets/shot-*.webp
```
The script prints each file with its size; a shot that grows past 60 KB fails the
gate rather than silently slowing the page.

## 7. A link that lands nowhere (car SITE-7)

Car SITE-3 reordered the front page by **renaming every section id**. The nav
followed in the same edit, so nothing was broken that day — but nothing was
checking either, and a renamed id would have left twelve links landing at the
top of the page with no error anywhere: no 404, no console warning, just a
beginner clicking "The desktop app" and arriving back at the hero.

`tests/docs_numbers.py::scan_site_anchors()` now resolves **every in-site link**
(the 30-odd `href` values that name a page or a `#fragment`) against the files
on disk: the target page must exist and the fragment must be an id that page
really carries. Proven by renaming one nav anchor to `#desktopp` — the gate
prints the exact link and page.

Scope is deliberate: `http`, `mailto`, `//host` and **root-relative routes**
(`/docs`, `/skills`, `/llms.txt`) are skipped — those are answered by the
server, and a file-level gate cannot see the server's routes. `deploy_site_cf.py`
and `site_openapi_contract.py` cover that half.

## 8. The header has to fit the screen you actually have (car SITE-8)

The owner's standing question — "does the site's UX still need work?" — was
answered by measuring instead of guessing, and the measurement found a real
defect on a very ordinary machine:

| viewport | what shipped before |
|---|---|
| 1920 | fine (this is the width the site was built on) |
| **1366x768** | `nav-right` hung **37.4px past the right edge** — the language toggle and the GitHub button were clipped, not wrapped |
| **1280**, **1440** | "ARCHITECTURE" and "DOCS" printed **on top of** "ZH" and "GITHUB" (measured: 160px and 18.7px of overlap) |
| open menu, any width under 1200 | the header is glass, so the hero's sphere and both buttons **read through the twelve links** |

Three fixes, none of them cosmetic-only:

1. **The burger owns everything below 1520.** The full row fits from 1441, but at
   1441 the wordmark and "Home" are 18px apart and the twelve links read as one
   run-on line; at 1520 the gap relaxes to 37px. Below that, twelve uppercase
   links are a paragraph, not a menu.
2. **The right-hand controls no longer shrink** (`flex: 0 0 auto`), the link row
   may (`min-width: 0`), and the wordmark keeps `white-space: nowrap` plus an
   8px buffer — its last letter-spaced glyph used to paint past its own box and
   touch "HOME".
3. **While the menu is open the header stops being glass.** A twelve-row menu
   that covers the hero was a blurred hero you could read the page through.

`tests/site_nav_fit.py` is the gate: eight widths (390, 768, 1024, 1280, 1366,
1440, 1600, 1920), each checked for a control painting outside the viewport, a
sideways scroll, a link wrapping to two lines, the wordmark/link ink gap, the
link row running into the right-hand controls, and — with the menu open — an
opaque header and every link inside the viewport.

**One measurement lesson worth keeping**: the first version of that gate
measured the `.nav-links` container, and it passed the broken build. A flex row
whose children cannot shrink still reports the container's own width, so the
overflow lives in the children. The gate now measures `Math.max(...link.right)`,
and the broken build is caught with its exact numbers (160.2px at 1280).

## 9. Does the site sell what the product can actually do? (car SITE-9)

The owner's question — "does the site promote the product's power, and what is
missing?" — has an answer that can be measured: take the capability words out of
the page's own packs and ask, term by term, whether the site can say them.

Covered before this car: away mode, the approval gate, the trust receipt, model
routing slots, the HUD fold, the tray, the desktop shortcut, voice, missions,
subagents, hooks, memory, cron, skills, MCP, Home Assistant, finance quotes,
vehicle signals, bridges, budget, profiles, doctor, backup, the constitution,
self-evolution, artifacts, and the loopback console.

**Missing, and not because they are small**: `eyes` and `hands` (reading a
window's controls and pressing one by name), `routines` (teach it by doing), and
the action ladder. Those are the computer-use half of the product — the thing a
person means when they ask "can it actually operate my computer?" — and the site
said nothing about it. Two cards now say it, in the console's own careful words:
two separate permissions, `--yes` is the difference between a plan and an act,
the shell refuses the acting verb so no model can press a button by itself, a
control with no accessible name is not a target, and an ambiguous name is refused
with the candidates listed rather than guessed. A routine presses controls and
never types a value.

The rule for what may appear here is the one the rest of the page follows: a card
may only state what the release gates and the capability docs state. That is why
the two new cards end on limits ("it does not type values", "it refuses rather
than guesses") instead of adjectives — a capability card that reads like a
brochure is the one nobody believes.

## 10. Three things that read as engineering, measured and fixed (car SITE-10)

The owner's words were "很准" about the three defects named in SITE-9's report.
Each one is a measurement, not a taste:

**The hero ended in three bordered pills.** Three equal-weight bordered boxes
stacked like warnings is how a machine brags. The middle one repeated
`90 modules · 5756/5756 tests` — a number the fact strip forty pixels below
already prints, in a second place that can disagree. The pills became one quiet
line: the free promise in the same coral the rest of the page uses for "this
costs nothing", the local-first sentence beside it in muted mono, no borders, no
second copy of any number. `tests/docs_numbers.py` now fails if the retired
`Self-developed core ·` badge ever comes back, because a returning badge carries
numbers this gate no longer checks.

**Eleven sections in one white rhythm.** A page you lose your place in. Four
group bands now signpost it — *get it running*, *what it does*, *what you see*,
*why you can trust it* — each a hairline-free 2px ink rule with a mono label
above and one sentence below. They deliberately carry **no number**: the
sections already count 01..11, and two counters on one page is a puzzle. The
bands are signposts, not content — delete one and nothing is lost but the
signpost.

**Nineteen capability cards in a row is a scroll, not a read.** The grid first
shipped folded to six with one button that names the number behind it
(`Show all 18 capabilities`); **the fold was removed in §16 (car SITE-18)**, so
all eighteen cards are on the page and the gate is now
`tests/site_caps_grid.py` (formerly `site_caps_fold.py`). What survives of the
original argument: the fold was the *script's* decision, so with JS off every
card was visible even then — losing the shape is acceptable, losing the content
is not.

Measured effect on the desktop page (1440x1000): **20,033px → 19,632px folded**
(the hidden twelve cards are four rows of three), and the capability section
now ends after six cards instead of sixteen.

## 10. Which file is mine (car SITE-12, 0.5.181)

The download page lists seven archives in two tables and, until this car, said
nothing about which one belongs to the person reading it. That is the exact
moment a first-time visitor leaves: not because the page is wrong, but because
"portable" is a word they have to interpret on a page that also says "window".

The browser already knows. So `site/assets/main.js` now marks the rows that
match the machine the page is open on, and says it in a sentence above the
tables (`This page is open on Windows. The row marked "this computer" is the one
for it.`).

**What the hint refuses to guess.** macOS ships two archives — Apple Silicon and
Intel — and no browser can tell them apart (`navigator.platform` says
`MacIntel` on both, and on an iPad too). So a Mac visitor gets **both** macOS
rows marked, plus the one instruction that actually resolves it: *Apple menu →
About This Mac → "Chip"*. A coin-flip pick here would send an M3 owner to an
Intel build that will not start, and the page would have done the damage with a
green stripe.

**An iPad is not a Mac.** iPadOS reports `MacIntel`; without a guard, a tablet
gets told to install a desktop build it cannot run. `navigator.maxTouchPoints >
1` is the tell, and an iPad falls through to the honest unknown: *this browser
does not say which machine you are on — every machine is listed, pick the one
you are sitting at.*

**Nothing is hidden.** Every row stays in place, in the same order; a marked row
gets a background tint, a bolder machine name and a `this computer` badge inside
its own cell (so it still reads as one row on a phone). With JS off, nothing is
inserted and nothing is removed.

**Gates**: `tests/site_dl_pick.py` drives the real page with five real user
agents — Windows (2 rows, both Windows files), macOS (4 rows: two window builds
+ two folders, plus the chip sentence), Linux (1 row), iPad (0 rows, and the
page still says something), no-JS (7 rows, no badges, no line, nothing hidden) —
and then switches to 中文 on the fly to prove the line, the badge and the chip
note all translate together. Proven to bite: removing the touch-point guard
turns iPad into 4 marked rows and the gate fails. Site packs **493 → 500** (7
new keys: `dl.pickKnown`, `dl.pickUnknown`, `dl.pickMac`, `dl.mine`, `dl.osMac`,
`dl.osWin`, `dl.osLinux`). While here: this page was using `--sp-5`, which is not
a token on the scale (4/8/12/16/24/32) — an undefined `var()` that silently did
nothing to the list indent; it now uses `--sp-4`.

## 11. The docs page lists every document it promises (car SITE-13, 0.5.181)

`site/docs.html` says *every feature ships with its own document in the
repository* and then linked **38 of the 87** documents in `docs/features/`. The
other 49 shipped, were in the public repository, and were reachable only by
browsing GitHub — which is to say, by someone who already knew they were there.

The curated groups stay: they are the guided path, written by hand, ordered by
what a person wants first. What this car adds is the **completeness floor** under
them — a final group, *Every document*, listing all of them.

**Generated, not typed.** `deploy/gen_site_docs.py` writes the block between
`<!-- docs:all:begin … -->` and `<!-- docs:all:end -->` from the tree, in name
order, and `tests/docs_numbers.py::scan_site_docs_all` regenerates it in memory
and compares. A new document cannot ship invisible; a deleted one cannot leave a
dead row; a reworded heading cannot leave a stale label.

**The title comes from the document.** Each row carries that file's own `# `
heading — not a second summary somebody has to keep in sync. A file with no
heading is a hard error in the generator (the page would have to invent a name
for it).

**36 of the 87 headings carried the development process** — `(car V-7a,
0.5.161)`, `Feature spec — … (task 2 / Phase C)`, `— car 2-D5`. That is
provenance, not product: somebody reading an index of what the dog can do does
not know what a car is. So the generator's own rule (`short_title`) removes the
process parenthetical from the **visible** label and keeps the untouched heading
in the link's `title` attribute — nothing hidden, only sorted into the place it
belongs. The rule is a pure function, which is why the gate can enforce both
halves: the label must equal `short_title(heading)`, and the `title` attribute
must equal the heading itself.

**One doc's title was Chinese** (`Pipeline — … (owner concept: 自动获客)`) and
that row would have printed mixed-script into an English page. The heading is
English now; the owner's phrase moved into the paragraph below it, as a quote —
which is where a citation belongs.

**Gates**: `scan_site_docs_all` — completeness both directions, no duplicates, a
code that matches its stem, label = `short_title(heading)`, `title` attribute =
heading, HTML-escaping (12 `&amp;` on the page: eight headings carry `&`, `<`
or an apostrophe), the block byte-for-byte as generated, and every curated link
pointing at a file that exists. Proven to bite three ways: dropping a row →
*"1 shipped document(s) are not in the list: ['x402']"*; paraphrasing a label →
*"row 'mcp' reads 'MCP client (a tool)' but the generator's rule makes it
'MCP client (`mycore/mcp.py`)'"*; stripping a `title` attribute → the same leg
plus the byte-for-byte leg. Site packs **500 → 502** (`docs.allTitle`,
`docs.allNote`). The page grew 19,632 → ~7,300px of *docs page* total; mobile
390px still has no horizontal scroll.

## 12. The three steps described one of the two roads (car SITE-14, 0.5.181)

The download page offers **two roads**: a window app you double-click, and a
folder archive you unzip and start with a script. Above both tables sit three
steps, and they described the folder road as if it were the only one:

- step 3 was headed *"Unzip, double-click Start"* — a person who chose the
  window app was ordered to unzip something that is not an archive;
- step 2 said *"Nothing is installed into the system"* about both, which is
  true of neither in the way a novice reads it (the window app does install an
  app; the folder does not);
- step 1 named macOS and Windows and forgot the Linux row that is on the same
  page, one screen below.

Now each step names both roads in the same breath: the window file is *an app
you double-click*, the folder file *an archive you unzip*; step 3 starts with
the window and then the folder, and its heading is just *Start it*. No key was
added — the same four `dl.step*` keys carry the corrected sentences in both
packs, and the page's inline fallbacks were rewritten to match, because a reader
without scripts is the one who cannot ask a script for help.

**Gates** (all in `tests/site_dl_pick.py::check_steps`, on the packs, no
browser): step 3 must name the window road and the folder road, step 2 must
name both kinds of file, step 3's heading must not order an unzip, and each of
the four inline fallbacks in `download.html` must equal the English pack
sentence. Proven three ways: restoring the old heading → *"step 3's heading
still orders an unzip"*; dropping the window sentence → *"step 3 never names the
window road"*; restoring the old inline heading → *"the inline dl.step3Title is
not the pack's sentence — a reader without scripts gets the old one"*. Site
packs stay **502** (four keys rewritten, none added).

## 13. Every site key is used, and every used key exists (car SITE-15, 0.5.181)

A translation pack invites two failures, and neither is visible on the page:

- a **dead key** — a sentence nobody renders any more. It costs nothing at
  runtime and misleads twice: the next person translates it, and they trust it
  as a description of the page;
- a **missing key** — a page asks for `caps.mor` instead of `caps.more`. The
  lookup returns nothing, the JS falls back to the English the author typed into
  the call site, and the page looks perfect in English and stays English in
  Chinese.

`tests/site_i18n_keys.py` answers both by walking the same two lists: what the
packs hold, and what the site asks for. The ways a key can be *asked for* are
six — `data-i18n`, `data-i18n-alt`, `data-i18n-href`, `tt(...)`, `dictVal(...)`,
and `setAttribute("data-i18n", "…")` — so all six are scanned. Two shapes cannot
be read as literals and are declared instead: key **families** built from data
(`skills.card.`, `skills.cat.`, `skills.catd.` come from `catalog.json` slugs;
`dl.os…` comes from the `OS_KEY` map) and three keys **chosen into a variable**
and applied later (`caps.less` in the fold button's ternary, the two
`skills.badge*`). The registry refuses a stale entry: a name declared as
"unreadable at runtime" that has started being referenced literally is a lie the
registry tells about itself, and the gate says so.

**What it found**: 15 keys looked dead to a naive scan, 13 were real uses through
the mechanisms above, and **two were genuinely dead** — `console.grpSense`
("Sense", from the old SENSE mock sidebar whose nav groups are Work / Browse /
System today) and `models.livePill` (the statistics pill the live chart
replaced). Both deleted from both packs: **502 → 500 keys**.

**Gates**: en/zh key sets identical, no empty value, every reference resolves in
*both* packs, every key is used, no stale registry entry. Proven both ways: a
made-up key → *"1 key(s) are en only"* plus *"rendered by nothing"*; a typo'd
reference → *"site/index.html asks for 'caps.mor', which is not in
site/i18n/en.json — the page will silently keep its English fallback"* (both
packs named); a stale declaration → *"drop the registry entry"*.

## 14. The download page named a file that does not exist (car SITE-16, 0.5.181)

The three window rows spelled their files `aidog-desktop-VERSION-mac-arm64.zip`,
`…-mac-x64.zip`, `…-win-x64.exe`. The intent was honest — the note under the
table says *"the window files carry the release number in their name, so they
link to the release page instead of one fixed address"* — but the artifact is
not: **`VERSION` is not a release number, it is the name of a text file in this
repository.** A person who reads *"pick the row with your machine"* copies
`aidog-desktop-VERSION-mac-arm64.zip`, searches the newest release for it, and
finds three assets, none of them that name. The page that exists to end
confusion was manufacturing a second one, on the row that a novice can only
reach by first being unsure which chip they own.

The fix is the real number (`aidog-desktop-0.5.181-mac-arm64.zip`), and the
reason it can be the real number is the gate: `tests/docs_numbers.py` now pulls
every `aidog-desktop-<number>-<suffix>` out of `site/download.html` and requires
the number to equal `VERSION` (three filenames, checked one by one), and
`deploy_site.sh` asserts the same three names against the **live** page. A
release that bumps `VERSION` and forgets the download page fails the pinned
numbers gate before it can ship; one that ships without running it fails the
deploy.

Proven by rolling the page back one release: *"site/download.html: window
filename aidog-desktop-0.5.180-mac-arm64.zip = '0.5.180', expected '0.5.181'"*.

The copy is unchanged on purpose: it already said the number is in the name —
now the name agrees with it. No locale key changed (site packs stay **500**);
no asset was added or removed.

## 15. The page said "what you see" twice (car SITE-17)

The page is cut into four stretches, each opened by a group band — a
small mono word ("GET IT RUNNING") and one line of prose. The third band was
*"WHAT YOU SEE — the console, the nose that speaks first, and the models behind
it"*, and directly above it the second band had already said *"WHAT IT DOES"*.
Read in sequence the page announced two headings for one stretch of work and
then a third for the download page's neighbour, so a reader scrolling past was
told, in effect, *the capabilities end here and the looks begin here* — a border
that exists only so a band could exist.

What the band actually separated is the console screenshots, the engraved watch,
and the models table. Those are things the dog **does**; the eye is the subject
of all of them, not a separate part of the product. So the band is gone
(`site/index.html`, `#group-watch`), its three sections continue under
**WHAT IT DOES**, and the page keeps three bands for three stretches: get it
running, what it does, how you know it is safe.

Nothing under the band changed, and the page barely got shorter (§V1 measured
19468 → 19304 px at 1440). Two keys became dead the moment the markup went —
`grp.g3` / `grp.g3S` — and were dropped from both packs: **500 → 498 keys**.

**Gate**: `tests/site_caps_fold.py` asserted *four* bands; it now asserts
three (`BANDS = 3`), still requiring every band to carry a non-empty label and
to be followed by a `<section>` — a band with nothing under it is a heading
that lies about what comes next. `tests/site_i18n_keys.py` independently
refuses the two leftovers ("rendered by nothing"), so the keys could not have
been forgotten while the gate was being edited.

## 16. Eighteen cards, and nobody asked to click for them (car SITE-18)

Car SITE-10 folded the capabilities grid to six and put a button under it
(*"Show all 18 capabilities"*) with a note that said the quiet part out loud:
*"Six cards is what fits on a screen; the rest are one click away."* The
sentence was written to explain the fold, not to describe a good page. This is
the one place on the site where the eighteen things the dog does are named —
a reader who scrolled here came for the list — and the fold put a click
between that reader and the reason they were on the page. On a phone the six
cards are one and a half screens, so the button was the only thing below the
fold that most people ever saw.

The fold is gone, in all four places it lived:

* markup — the `.caps-more` wrapper, the `#capsMore` button, and the
  `.caps-more-note` line (`site/index.html`);
* script — the "capabilities: six first" block, including the
  `scrollIntoView` call it needed because it had just made the reader lose
  their place (`site/assets/main.js`);
* style — everything that made the fold look like a decision:
  `.js .caps-grid.is-folded .feature:nth-child(n + 7) { display: none }` plus the
  `.caps-more*` rules (`site/assets/style.css`);
* copy — `caps.more` / `caps.less` / `caps.moreNote`, both packs, **495 keys**
  (from 498).

**Gate**: `tests/site_caps_grid.py` (renamed from `site_caps_fold.py` — a gate
called "fold" that proves there is no fold is a gate nobody reads twice). It
counts eighteen cards and requires all eighteen *visible* at 1440 and at 390,
with scripts and without — a fold that survives at one width is the same bug
half-fixed. It also refuses `#capsMore`, any `.caps-more` element, a grid that
still carries `.is-folded`, and any of the three keys in either pack, so the
copy that promised a fold cannot come back softly. `tests/site_i18n_keys.py`
lost its `caps.less` entry from the runtime-chosen registry in the same car,
because a registry that names a key no pack holds is the lie it exists to
catch.

Measured at 1440x1000: the capability section now runs the full eighteen cards,
and the page is **taller** than the folded version by design — the twelve cards
that used to be behind a button are four rows of three. The win is not height,
it is that the list is complete when the reader arrives.

## 17. The mark moved to the file it points at (car SITE-19)

The download page tells a visitor which row is theirs (car SITE-12): the
browser names the machine, the matching rows are tinted, and a pill reading
*"this computer"* sat in the **machine** cell of each of them.

The pill answered the question it was standing next to. A person on this page
is looking for a **filename** — they came to copy the name or click the link
beside it — and the mark that said *this is yours* was one column to the left
of the thing being chosen. On a phone the table becomes one card per file, the
machine line is the first line inside it, and the pill sat above the filename
it belonged to, reading as a label for the machine rather than for the file.

So the mark is now an **arrow in front of the filename** (`.dl-mark` /
`.dl-arrow`, `site/assets/main.js` builds it on the same rows as before), and
the badge is gone — markup, CSS and all. The arrow is `aria-hidden="true"`:
a screen reader never hears *"right arrow"*.

**What a screen reader hears is the copy, not the glyph.** Each marked file
cell carries a `.sr-only` span reading the pack's own word plus a colon —
`this computer: aidog-desktop-0.5.181-win-x64.exe` / *"这台电脑：
aidog-…"* — so *yours* survives without sight of a shape or a tint. The row
tint and the bold machine name stay as the *visual* cue; they are not the only
one. The line above the table changed with it: *"the row with the arrow → is
the one for it"* (`dl.pickKnown`, both packs — no key added or removed, the
site packs stay **495**).

**Gate**: `tests/site_dl_pick.py` reads the accessible text, not the picture —
the arrow exists on every marked row, it is `aria-hidden`, the sr-only words
are non-empty, the mark precedes the `<code>` in document order, no `.dl-mine`
badge survives anywhere, and the Chinese page says *"这台电脑"* to a screen
reader (a translated page that still announces English is the failure this leg
exists for). Everything SITE-12 already held still holds: seven rows,
no-JS unchanged, an iPad marked as unknown, macOS marked twice with the chip
sentence.
