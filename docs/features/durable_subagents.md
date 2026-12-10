# Durable subagents — in-flight runs survive a restart (car G3)

Status: shipped in the G3 car (`mycore/fleet.py` in-flight rows +
`resolve_interrupted`, `mycore/subagent.py` dispatch record,
`mycore/service.py` startup reconciliation, board + locale surface). Design
authority: the P2 gap in
[../design/swarm_clones_design.md](../design/swarm_clones_design.md)
(D7: no long-lived daemons, no DAG orchestration — this car records and
resolves runs, it does not keep them alive).

## What it does

A `delegate` fan-out is now a *recorded* run, not memory that dies with the
process.

- **In-flight record, written before the first clone starts.**
  `mycore.subagent.run_tasks` appends one `state: "running"` row per
  dispatched clone to the EXISTING fleet ledger (`mycore/fleet.py`,
  `record_inflight`) — fleet id, clone id, model/role/tool set, start time
  and the linted task reference (digest + path-redacted excerpt, same
  credential-lint contract as every other ledger row). No second store, no
  daemon, no scheduler: the ledger the fleet board already reads is the
  durable store.
- **Honest restart behaviour.** `mycore.fleet.resolve_interrupted()` resolves
  every recorded run that was still in flight with no terminal record to a
  truthful **`interrupted`** row: it states that the process owning the run
  ended while it was in flight and that the outcome is unknown. Such a run is
  never left claiming to be running, never reported as completed and never
  silently dropped. The reconciliation is idempotent (one record per run,
  ever) and fail-soft (a ledger problem logs one honest line, never blocks
  startup). The log carries `FLEET_INTERRUPTED n=<count> runs=<fleet>.<clone>:<digest>`
  so the owner can see exactly what was cut off.
- **Ownership, not timing (car A-2, v0.5.147).** Every in-flight row now
  records its owner `pid`, and a row whose pid is **still alive** is skipped
  — never resolved. That single rule is what lets ANY process reconcile at
  ANY time without inventing an interruption for someone else's live run:
  the service reconciles at startup and again on a `FLEET_SWEEP_SEC` (300s)
  sweep inside the poll loop, and the console reconciles once at its own
  startup (chat turns and their `delegate` fan-outs run in the console
  process). Rows written by an older version carry no pid and keep the old
  start-only semantics. A dead pid is named in the row's reason; PID reuse
  can DELAY one reconciliation, it can never invent one.
- **Surfaced.** The Stream board (`GET /api/fleet`) renders an interrupted
  run as its own clone card: status **Failed** with the terminal reason
  **Interrupted by restart**, no tokens claimed (usage stays `Unknown`).
  The board stays terminal history: a live `running` row is
  reconciliation evidence, not a result, and never renders as a card; one
  row per (fleet, clone), newest wins, so a late terminal row still
  supersedes an earlier interruption record.
- **Resume = an explicit re-delegate, not an automatic re-run.**
  `mycore.fleet.interrupted_runs()` returns the interrupted runs' brief
  REFERENCES (fleet id, clone id, digest, linted excerpt, model, role,
  start/end, reason) so the parent can re-delegate the brief deliberately
  from its own context. Nothing re-runs by itself, ever.

## Honest limits

- **No "continue the same conversation".** The clone's transcript and the
  full brief are deliberately NOT stored (the ledger's credential-lint and
  row-size contracts would both be broken by them). Resuming means an
  explicit `delegate` call with the same brief from the parent's context;
  carrying a live transcript across a restart is the persistent-squad
  design that D7 ruled **not scheduled**.
- **Reconciliation is ownership-based, so every process may run it.** A
  console-only restart used to leave its own cut-off runs `running` on disk
  until someone restarted the service (invisible to the board, never shown
  as completed); with the pid rule the next sweep resolves them, and the
  price is honest: a machine that cannot enumerate processes (an exotic
  platform, a permission error) treats "unknown" as **alive** and resolves
  nothing — staying silent beats inventing an interruption.
- **A one-shot CLI dispatch whose process exits while the run is still
  recorded** is resolved with the dead pid in its reason — that is what was
  observed; if it finishes afterwards, its terminal row still wins on the
  board.
- **"No record" is still possible.** The row is written fail-soft: a
  disabled, full (2000 rows/day) or contended ledger writes nothing and
  the dispatch proceeds — the honest absence the board already labels, not
  a fabricated state. A fleet that never dispatched leaves no row.
- **Outcome unknown, not failed-by-fault.** An interrupted record carries
  no tokens and no stop reason from the model — the run's result is
  unknowable after the fact, and the card says so instead of guessing.

## Evidence

- **`mycore/tests/run.py::test_fleet_inflight`** — 10 offline checks, no
  network, no credential: the in-flight row is on disk BEFORE the clone
  runs; a finished run's terminal row supersedes the running record and is
  never marked interrupted; a simulated restart resolves the in-flight run
  to `interrupted` (idempotent, one record ever); nothing on the board
  claims a completion that did not happen; the brief reference is
  recoverable through `interrupted_runs()`; resume is an explicit
  re-delegate with a new run id; two runs never collide (distinct ids, one
  terminal record per clone); every row stays within the ledger's size and
  lint contracts.
- **Standing gates**: `python3 -m mycore.tests.run` → **4981/4981** ·
  `python3 tests/web_console_p3.py` → **1019/1019** · locale packs **2565**
  keys per pack.
