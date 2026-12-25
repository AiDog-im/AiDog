# The action ladder — the same task, the most predictable means first

Car V-1 (release 0.5.181). Source of the requirement: the prior art survey's
V-1 row (`docs/research/violoop_competitive_survey.md`, owner-only vault — not
shipped), which named the gap: one task ("open the settings window", "export
the invoices") was attempted by whatever the model felt like that day, every
attempt cost a model call, and nothing remembered that a means had already
worked.

## What it decides, in the owner's words

1. You ask for something that has to touch this machine.
2. Before spending a model call, the answer is: **which means is the most
   predictable for this task?** A script or an API call assumes the machine's
   own interfaces. A keyboard shortcut assumes the application's documented
   key. The accessibility tree assumes a description of the screen. A click on
   a pixel assumes a picture still looks the way it looked.
3. If this task has worked before, that step is used **without asking the
   model at all** — the second run of a task costs nothing but the work.
4. If the step fails, the memory drops it: the next attempt goes back through
   a model call instead of repeating a means that just failed. The
   measurement is never deleted, so the history stays readable.
5. A step this build cannot perform is reported **blocked, with the missing
   piece** — never as a success rate of 0%, because "never measured" and
   "measured and failed" are different sentences.

## The ladder, as shipped

| Step | Installed here | What it assumes | Why not yet |
|---|---|---|---|
| `script` | **yes** | a command or an HTTP call this build can already reach | — |
| `shortcut` | no — `keys` | the application's own documented key | no keyboard injector in this build |
| `ax` | no — `ax` | the accessibility tree describes the element | no accessibility driver (macOS AX / Windows UIA) |
| `click` | no — `screen` | the picture still looks the way it looked | screen control is car **V-7**, after the approval broker (car V-2), and stays off by default |

The order is an order of **assumption**, not a measurement: nothing in
`TIERS` may be reordered to make a number look better.

## Surfaces

- `mycore/ladder.py` — the DECISION half, pure: `settings_block` /
  `live_settings`, `task_key` / `normalise`, `load` / `save`, `observe`,
  `mark_recall`, `forget`, `plan`, `rate`, `tier_report`, `summary`,
  `export_rows`. No clock inside a decision (the caller passes `now`), no
  file, no network, no locale, and — deliberately — no executor at all.
- `mycore/tools.py` — the agent's one write path: the `ladder` tool
  (`action: plan | record | forget`) with `ladder` in `KNOWN_TOOL_NAMES`
  (33 tools).
- `web/server.py` — `GET /api/ladder` (tokenless, read-only: `enabled`,
  `config_error`, the four steps with their own numbers, the kept tasks, the
  hand-over count). There is **no** write route: `POST /api/ladder` is
  404/405, because the ledger belongs to the tool that performed the step.
- `web/static/index.html` + `app.js` + `style.css` — `#ladderCard` on the
  settings wall (`data-setgroup="general"`, an Advanced card): the four steps
  in their order, each with its rate or its blocked reason, the remembered
  tasks with their hand-over counts, and one status line. Zero controls.

## The file it keeps

| File | Written by | Holds |
|---|---|---|
| `<state>/action_ladder.json` | the `ladder` tool only | per task: per-step `tries`/`ok`/`first`/`last`, the failure reasons (at most `MAX_REASONS` distinct codes per step), and the remembered `route` (tier + streak) |

Written atomically (`<file>.tmp` → `os.replace`), `0700` directory, `0600`
file, bounded at `MAX_TASKS` (64) — the oldest by `last` is pruned. A file a
machine has to carry must not grow without end, and a corrupt file reads as an
empty one instead of taking the console down.

## The rules, and why they are the rules

- **No executor, no promise.** Nothing in this car presses a key, moves a
  pointer or reads a screen. `plan()` answers which step a caller should take;
  `record()` writes down what happened; the caller performs the step through
  whatever it already owns. A lane-level source scan proves the module holds no
  keystroke or screen path, so "the ladder cannot click" is a fact about the
  code, not a promise in a document.
- **A step with no executor is BLOCKED, not 0%.** The console maps the
  `keys` / `ax` / `screen` codes to its own sentences (`ladder.blocked.*`), so
  an English reason never leaks into a Chinese page — and no reader is told
  "0 of 0 worked" about a step that was never attempted.
- **Never guess.** The remembered step is used only while it has a live streak
  (a success since its last failure). One failure drops the streak to zero,
  which sends the next attempt back through a model call.
- **Free text is not a reason.** A reason is a word or two (`timeout`,
  `not found`), stored as a slug; a sentence is refused rather than truncated
  — cutting at a character count produces a word nobody wrote.
- **The task name IS the key.** The same short name matches the memory;
  different words are a different task. Keys the writer would never produce
  are dropped, not renamed.
- **Read-only means read-only.** The console reads counts (never a timestamp,
  never a path, never a task's free text) and can write nothing: the one
  writer is the tool that performed the step, so the page cannot invent a
  measurement it never observed.

## Settings

`ladder.enabled` (default `true`). Absent block = on: a machine should use
what it already learned without being taught to. An unknown key inside the
block is a refusal (400 with `unknown ladder key: …`), and a non-boolean is
refused (`ladder.enabled must be true|false`) — a typo must not look like a
working switch. Switched off, `plan` refuses in words and `record` writes
nothing.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **5912/5912** ·
  `python3 tests/web_console_p3.py` → **1293/1293** ·
  `python3 tests/frontend_touch4.py` → **1374/1374** · locale packs **3363**
  keys per pack.

The lanes: core `ladder:` (57 legs — the four steps and their order, the
pure policy's verdicts, success/remembered/failure-demoted, every refusal,
the bounds and the corrupt-file read, the settings grammar, the read face, the
tool as the only writer, and the source scan that proves there is no
executor); smoke +12 (the two HTTP facts: the tokenless read, and 404/405
where a write route would be); frontend V1-1…V1-14 (the card in a real
browser, en and zh: blocked steps name the missing piece, an untried step says
so, the card carries no control, and reading never writes).

## Not in this car

- No keyboard, accessibility or screen executor — cars V-2 (approval broker)
  and V-7 (screen control, off by default) come first.
- No signed skill export yet: `export_rows()` returns plain data (every task
  with its numbers, newest first) so a later car can sign it without changing
  what is measured here.
- No cross-machine sharing: the ledger is this machine's own record.
