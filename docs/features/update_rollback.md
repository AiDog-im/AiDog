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
