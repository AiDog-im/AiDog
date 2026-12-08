# Command reference

Two command surfaces exist:

- **Telegram commands** — sent to your bot from an allowlisted chat. Commands
  are parsed only when the message text starts with `/`; messages from
  accounts outside the allowlist are ignored like any other message.
- **Local CLI** — run on the machine that hosts the service.

Send `/help` in Telegram to get the same list, one line per command, from the
bot itself.

## Telegram commands

### `/start`

- **Purpose:** the beginner welcome — one line saying what the companion is
  (a personal AI running on your own machine), the reminder that plain
  messages are enough (no commands to memorize), three try-me examples and
  a pointer to `/help`. Telegram's **Start** button sends exactly this
  command, so it must never answer "unknown command".
- **Example:** `/start`

### `/help`

- **Purpose:** list every command with one-line descriptions.
- **Example:** `/help`

### `/reset`

- **Purpose:** archive this chat's session file (rotated into
  `sessions/archive/`) and start a fresh session.
- **Example:** `/reset`

### `/rewind [n]` · `/rewind` (as a reply)

- **Purpose:** message-level session rewind (car C1, A-2). `/rewind <n>`
  drops the last **n visible (user/assistant)** messages — tool rows are not
  counted, since the chat never saw them. `/rewind` sent **as a reply** to a
  message drops that message and everything after it (matched from the end
  by content), so you can re-ask from that point.
- **Safety:** the pre-rewind transcript is rotated into
  `sessions/archive/` first (crash-safe: prefix → temp file → rotate →
  atomic rename); a rewind that would empty the chat is refused — use
  `/reset` for that.
- **Example:** `/rewind 3` · reply to an old message with `/rewind`

### `/image <what to draw>`

- **Purpose:** draw a picture. This is **one ordinary chat turn** with a fixed
  prefix (`cmd.image.turn`) — the model reaches for its existing
  `generate_image` tool, so the turn spends tokens like any other turn and the
  picture's path comes back in the reply. It is not a new gate and not a new
  bypass.
- **Example:** `/image a calm harbour at sunrise`

### `/research <goal>`

- **Purpose:** start a **mission** on the goal (design §2.2's `mission.start`).
  The mission runs on the normal slice loop, reports at the tier you chose,
  and this chat becomes its **origin** — progress arrives here. One mission
  runs at a time: a second start answers the running mission's id instead of
  queueing another.
- **Limits:** the goal is bounded by the mission module's own
  `MAX_GOAL_CHARS`; the history is bounded by `MAX_MISSIONS`.
- **Example:** `/research compare three open-source speech engines`

### `/memory [<query>]` · `/memory learn|forget …`

- **Purpose:** show what is remembered — a count per memory slot plus the two
  ways to search — with no argument. A bare query is a **read-only** search
  over the slots (at most five matching titles). `learn` and `forget` are
  routers onto `/learn` and `/forget`, so one grammar and one gate serve both
  doors.
- **Examples:** `/memory` · `/memory harbour` · `/memory learn memory the dog
  runs one mission at a time` · `/memory forget harbour`

### `/sessions [reset|rewind [n]]`

- **Purpose:** show recent conversations (this chat's turn count and how many
  sessions are archived) and offer the two actions. `reset` and `rewind` are
  routers onto `/reset` and `/rewind` — identical semantics, including the
  pre-rotation archive.
- **Examples:** `/sessions` · `/sessions reset` · `/sessions rewind 3`

### `/voice [<character> | tone <tone> | custom]`

- **Purpose:** who the dog sounds like (car N-D, design
  [voice_cast_design.md](design/voice_cast_design.md) §4).
  - no argument — **read-only**: character, tone, the persona's wording line,
    whether the speech engine is installed, and how to change it
  - `/voice <character>` — switch persona; a tone the new persona does not own
    falls back to its first legal tone and **says so**
  - `/voice tone <tone>` — switch tone; an illegal one answers with that
    persona's legal set (the input is never echoed)
  - `/voice custom` — the custom persona's voice ids live on the console's
    Conversation card, so this answers the pointer instead of a value
- **Writes:** one strict partition write of `mycore.conversation` (siblings
  untouched), one confirmation line, and a `VOICE_SET cast=… tone=…` log line
  — names only, never a voice id.
- **Examples:** `/voice` · `/voice child` · `/voice tone shy`

### `/model [id]`

- **Purpose:** with no argument, show the current model id and endpoint host
  (never the key). With an argument, set a **per-chat** model override.
- **Allowed ids:** the ids in `web/settings.json` `mycore.models` when that
  key is present, otherwise only the currently configured id — anything else
  is rejected with the allowed list.
- **Examples:**
  - `/model` — show what this chat is using
  - `/model <id>` — switch this chat to an allowed id

### `/status`

- **Purpose:** one line of session state — turn count, current model,
  service uptime.
- **Example:** `/status` → `turns=12 model=… uptime=3d 04:11`

### `/lang [code]`

- **Purpose:** with no argument, show the reply language and the available
  packs. With a code, switch the language **service-wide** and persist it to
  `<state>/lang.json`. Packs are discovered in `overlay/locales/`, default
  `en`.
- **Examples:**
  - `/lang` — show current language + available codes
  - `/lang zh` — switch to Chinese

### `/learn memory <text>` · `/learn skill <slug> :: <desc> :: <body>`

- **Purpose:** record one experience as an institutional artifact (the
  self-evolution loop). **The lint gate and the `skill_route` pre-screen run
  BEFORE any write**; a rejection changes nothing and is logged to
  `service.log` only. Slug charset: `a-z0-9._-`.
- **Examples:**
  - `/learn memory Ships the daily report at 09:00 — ask for it after breakfast.`
  - `/learn skill ship-report :: Ships the daily report at 09:00 :: Fetch the metrics, format them as three bullets, and send them to the owner chat.`

### `/reflect [daily|weekly|monthly]`

- **Purpose:** generate the period reflect skeleton — facts only (skills,
  entries, counts); the **Human conclusion** section stays the owner's to
  write. Defaults to the current period when omitted.
- **Examples:**
  - `/reflect`
  - `/reflect weekly`
  - `/reflect monthly`

### `/evolution`

- **Purpose:** self-evolution loop status — schedule (daily / weekly /
  monthly), whether a period is due, last runs, artifact counts and the log
  tail.
- **Example:** `/evolution`

### `/cron [add [message|prompt] <spec> :: <text> | del <id> | pause <id> | resume <id> | run <id> | catchup <id> on|off]`

- **Purpose:** natural-language cron job registry (fail-closed until
  enabled). No argument lists the jobs (id · spec · kind · next fire · text
  preview).
- **Specs** (Beijing time): `every 30m` · `daily 08:00` ·
  `weekly mon 08:00` · `once YYYY-MM-DD HH:MM`
- **Kinds:** `message` = the text is delivered as-is · `prompt` = one model
  turn runs and its result is delivered.
- **Per-job controls (0.5.84, same grammar on every entry — the model
  `cron` tool, the ops CLI and the console buttons): `pause <id>` /
  `resume <id>` stop and restore automatic fires (a manual run still works);
  `run <id>` executes it now through the scheduler's own fire path (the
  schedule is never consumed early — an early run does not eat a future
  one-shot); `catchup <id> on|off` sets the missed-window policy — `off`
  skips a window stale beyond five minutes instead of firing it late.
- **Delivery on fire:** the origin chat that created the job, else
  `MYCORE_WD_CHAT`, else log-only — never an error; the fire still runs and
  is recorded as `CRON_FIRE` in `service.log`.
- **Examples:**
  - `/cron` — list jobs
  - `/cron add daily 08:00 :: drink water`
  - `/cron add message every 30m :: check the build`
  - `/cron add prompt daily 21:00 :: summarize today's session for me`
  - `/cron add weekly mon 08:00 :: send the weekly digest`
  - `/cron add once 2026-11-11 09:00 :: remind me of the release`
  - `/cron del 3` — remove a job by id

### `/checkpoint [restore <id>]`

- **Purpose:** `write_file` / `edit_file` snapshot the previous file before
  every write. No argument lists the recent checkpoints (newest first);
  `restore <id>` puts that file back. `run_bash` changes are **not**
  covered.
- **Examples:**
  - `/checkpoint` — list recent checkpoints
  - `/checkpoint restore 42` — put checkpoint #42 back

### `/version`

- **Purpose:** installed vs latest release — honest `unknown` when the
  release repository cannot be reached. Once per UTC day the loop also
  stages a one-shot "new release" notice for your next message.
- **Example:** `/version`

## Local CLI

| Command | What it does |
|---|---|
| `bash deploy/install.sh` | One command: provision + boot + verify. Exit `0` ready · `2` credential/model slots still pending (fail-closed) · `1` hard failure. Idempotent — safe to re-run. |
| `aidog setup` | Guided wizard that prompts only for slots still empty, hides input, validates every write, never echoes a value. Flags: `--check` (read-only report) · `--yes` (non-interactive) · `--no-boot` (provision without starting services). |
| `aidog doctor` | Health gate — the checks every release runs green on. |
| `aidog start` | Start the runtime (console + chat service + watchdog). Idempotent: already-running sessions are left alone. Self-checks the console entry point and repairs it — a dead/hung session is recycled, a wedged process we own is restarted, a FOREIGN process on the port is reported and never killed (set `AIDOG_WEB_PORT` to move), and after an update a console still running the OLD build is recycled so new code actually goes live (the running `/api/health` version is compared against the `VERSION` file). Exit 0 = all green. |
| `aidog status` | Report runtime status (exit 0 = all green). |
| `aidog stop` | Stop the runtime sessions (maintenance). |
| `aidog update apply` | Upgrade: dirty-tree guard → fetch → fast-forward merge → service restart (forwards to `deploy/aidog_update.py`). Use `aidog update` for a read-only version-channel query. |

Full install guide: [`docs/installation.md`](installation.md).

---

**56 capability documents** — one honest doc per feature (what it does and
where its boundaries are):
https://github.com/AiDog-im/AiDog/tree/main/docs/features
