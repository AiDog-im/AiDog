# Update rollback & scheduled auto-update

Status: shipped in the G2 car (`deploy/aidog_update.py`, `mycore/service.py`
auto-update leg, `web/server.py` setting; offline suite
`tests/update_rollback.py`).

## What it does

Every update is reversible, and applying an update on a schedule is opt-in.

- **`aidog update snapshot`** — record a rollback point: the current HEAD sha,
  the describe output, the branch, the installed version and a UTC timestamp,
  written as JSON under the product state root (located through
  `lib/profile_paths`, so a named profile never writes into another
  profile's state). It refuses on a dirty worktree: an uncommitted tree is
  not a known-good point, and guessing otherwise would make the rollback
  target a lie. Output carries git facts only — never a credential.
- **`aidog update apply`** — records that same rollback point through the
  same code path, immediately before the merge, and only when a fast-forward
  is actually pending. A refused, diverged or already-up-to-date apply
  changes nothing, so it records nothing; if recording fails, the update
  aborts before anything moved.
- **`aidog update rollback`** — move the local branch back to the recorded
  point and restart the runtime the way `apply` does. It refuses unless a
  point exists, the sha is well formed, the worktree is clean, the commit
  still exists locally **and is an ancestor of HEAD**; the restore is a local
  `reset --keep` to that ancestor, so nothing is rewritten on any remote and
  no force is involved. When there is nothing to undo it says so and exits
  non-zero rather than reporting a success that did not happen.
- **`mycore.update.auto_apply`** (boolean, default **false**) — when an
  operator turns it on, the service runs the ordinary apply path once per
  UTC day from the idle loop: 600-second throttle, the same pause gate as
  the other non-essential legs, the day marked *before* the attempt so a
  crash waits for tomorrow instead of retrying in a loop, and exactly one
  `AUTOUPDATE` log line per outcome. Absent, malformed or `false` all mean
  the same thing: never auto-apply (fail-closed).

## Honest limits

- A rollback restores **code**, not state. Data written by the new version is
  not reverted; the diverged-install recovery drill
  (`tests/diverged_recovery_drill.py`) is still the answer for a broken
  install, and its backup-first tar-plus-bundle round trip is unchanged.
- Auto-update applies whatever `fetch` + `ff-only` yields, with no staged
  rollout and no canary. It is off by default precisely because an
  unattended install must not surprise its owner.
- There is no console toggle in this car; the setting is written through the
  ordinary settings API and validated as a boolean (unknown keys are
  refused, and no value is echoed back in an error).
- `aidog update check` still only *reports*; the console banner is unchanged.
  Scheduling the check is not the same as scheduling the apply — the latter
  needs `mycore.update.auto_apply` set to `true` on purpose.

## Evidence

- **`tests/update_rollback.py`** — 31 offline checks over local git fixtures
  with a local bare remote: snapshot refuses a dirty tree, records the right
  sha, apply records before merging, rollback restores, rollback refuses the
  four refusal cases, and a non-boolean `auto_apply` fails closed. No
  network, no credential read or write, state confined to temp dirs.
- Core suite, source-language lint, the publish gate and `aidog doctor` all
  pass with this change in the tree.


## Upgrade safety, data lifecycle and unified error guide (Phase D E-AIVY-12)

`mycore/upgradeguard.py` covers install/upgrade/startup safety:

- **Data separation**: `verify_separation(program_dir, state_dir, secrets_path)`
  reports whether state sits outside the program tree and whether the secrets
  file is private (0600) with named checks.
- **Upgrade backup**: `prepare_upgrade(paths, backup_dir, from/to_version)`
  copies every existing data area (settings/memory/skills/tasks/config/access)
  into a 0700 backup directory with 0600 files and a sha256 `manifest.json`
  (files, bytes, digest per area, missing areas listed);
  `restore_backup` verifies digests before restoring and refuses missing or
  tampered entries (`bad_manifest`, `digest_mismatch`).
- **Config repair/archive**: `load_or_repair` repairs BOM/trailing-comma JSON
  in place while archiving the broken input; an unrepairable file is archived
  byte-for-byte (never silently deleted), a fresh default is written and a
  rebuild guide is returned.
- **Uninstall choices**: `uninstall_plan` lists locations/sizes and the
  keep-data vs delete-everything choices; `apply_uninstall` requires an
  explicit `UNINSTALL` confirmation and reports removed/kept paths.
- **Update notice**: `compare_versions`/`update_notice` report availability
  honestly and drop unsafe download URLs (`url_safe: false`).
- **Step progress**: `step_progress`/`advance_step` compute percent and
  labels (including failure) for startup/upgrade steps.
- **Proxy support**: `parse_proxy`/`proxy_env` accept HTTP(S), SOCKS5 and
  SOCKS5H proxies (default ports for HTTP/SOCKS), validate host/port, mark
  basic auth without echoing credentials, and keep loopback in `NO_PROXY`.
- **Reconnect**: `backoff_delay` doubles 1→2→4… capped at 60s;
  `reconnect_tick` tracks attempts/next retry and resets on success;
  `reconnect_due` lists components ready to retry after a network/background
  restart.

`mycore/errorguide.py` turns every failure into one three-part answer:

- `classify_error(error, status, message, kind)` maps HTTP statuses and
  message keywords to ten stable types (`network`, `auth`, `rate_limit`,
  `timeout`, `config`, `permission`, `not_found`, `validation`, `upstream`,
  `unknown`), returns `what`/`why`/`next` plus model guidance (`retry`,
  `switch_route`, `ask_user`, `fix_config`) and a Chinese `voice_text` for
  spoken errors; `render_ui` formats the three-part block.
- `partial_result` keeps completed results and states unfinished counts and
  timeout; `search_gap` never claims completeness when sources are missing,
  partial or truncated; `preserve_conversation` returns the conversation
  unchanged with `reset: false` / `context_intact: true` when a failure
  happens.
- **HTTP**: `GET /api/errorguide` (classification without echoing the
  message), Bearer `POST /api/errorguide` (`classify`, `partial_result`,
  `search_gap`, `preserve_conversation`) and read-only
  `GET /api/upgradeguard` (`view=notice|proxy|progress`).
