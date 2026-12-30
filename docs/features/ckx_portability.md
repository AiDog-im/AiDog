# Feature spec — the CKX portability bundle (cross-machine)

Car CKX-P3 (2026-12-09). One encrypted `.ckx` file carries this machine's
settings, credentials, memory and installed skills; a terminal is enough to
create it, check it and apply it on the next machine. The design and its
decisions live in `docs/design/ckx_cross_machine_design.md`.

## Two faces, one format

| Face | Who it is for | Where |
|---|---|---|
| Browser card | a newcomer with the console in front of them | Settings → Backup & Restore (`#backupCard`) |
| `aidog backup` | a terminal, a headless box, a phone SSH session | `mycore/ckxcross.py` (the CLI is a thin forwarder) |

Both write the **same envelope** (`aidog.backup.v1`, `schemaVersion` 1) and
both restore through the **same applier** — the console's own
`POST /api/backup/restore`. There is no second implementation of the section
rules, so the two faces cannot drift apart.

## What rides — and what does not

| Section | Contents | Restore semantics |
|---|---|---|
| `secrets` | the console-editable credential slots that are set (47 today) | slot by slot; a refusal is reported, the others still land. `WEB_TOKEN` never rides (it is presence-only). |
| `settings` | the whole settings document | through the existing all-or-nothing validator, merged onto what is stored |
| `memory` | `MEMORY_curated.md`, `USER_curated.md`, `EVOLUTION_learned.md` + the travelling suppression set | whole-file overwrite, filtered by the local ledger **and** the travelling set; the memory timeline records the change |
| `skills` | `data/skills/<slug>/SKILL.md` (+ a small `PROVENANCE.json`) | never overwrites an existing slug (`present`), refuses a body whose lint rules name a secret shape |

**Not in the bundle, on purpose:**

- the constitution (`overlay/constitution/SOUL.md`) — it is the governance
  layer, owner-owned, excluded from every write tool. A portable credential
  file must never be a governance-change vehicle;
- skills that ship with the repository (`overlay/skills`) — they travel with
  the code;
- anything outside those four sections: no sessions, no logs, no cron
  registry, no checkpoint store, no `.env` files other than the slot values
  the console itself can edit;
- `data/skills` is **machine-level** (shared by every profile), while the
  other three sections are **profile-scoped**. Restoring profile A's bundle
  can add skills profile B also sees. Stated, not hidden.

## Bounds (both directions)

| Limit | Value | What happens at the limit |
|---|---|---|
| skills per bundle | 40 | further skill folders are skipped and counted (`skills_skipped` travels in the envelope) |
| one `SKILL.md` | 128 KiB | skipped (export) / refused per slug (restore) |
| all skill text | 1 MiB | skipped and counted |
| one memory slot | 512 KiB | the export refuses honestly (never a half-truth) |
| restore body | 4 MiB | the channel's existing budget; the CLI refuses before sending |
| one `.ckx` file | 64 MiB | `verify` refuses before the decoder runs |

## Commands

```bash
aidog backup status                 # node runtime, passphrase presence, call meter, artifacts, is the console up
aidog backup make --include skills,settings
aidog backup verify ~/usb/aidog-20261209T031500Z.ckx
aidog backup restore ~/usb/aidog-….ckx --dry-run     # the plan, nothing written
aidog backup restore ~/usb/aidog-….ckx --apply secrets,settings,memory,skills
```

`python3 -m mycore.ckxcross …` is the same surface (the `aidog` verb forwards
verbatim), so a machine without the launcher on `PATH` still works.

Exit codes: `0` everything requested landed · `2` partial (a section absent
from the file, or an item refused) · `1` refused/failed.

## The passphrase

1. `AIDOG_CKX_PASSWORD` in the process environment;
2. else the profile `secrets.env` slot of the same name;
3. else a no-echo prompt — **only** when stdin is a terminal.

It is handed to one child environment (the vendored CKX CLI reads it through
`--password-env`). It never appears in argv, a log line, a receipt, a return
value or the model's context. No TTY and no slot is an honest refusal, never
a guess. `verify` needs no passphrase at all.

There is no recovery path and no escrow: lose the passphrase and the file is
opaque — not to us either.

## Restore ordering (why `--dry-run` exists)

1. `ckx.mjs verify` — structural, password-free;
2. decrypt **in memory** (never to disk, never through the model);
3. envelope validation — `schema`, `schemaVersion`, section shapes;
4. `--dry-run` stops here and prints the plan (counts per section);
5. the plaintext POSTs to `127.0.0.1/api/backup/restore` with this machine's
   own `WEB_TOKEN`;
6. the console applies section by section and answers per item; the CLI
   renders `applied` / `partial` / `refused` with the console's own short
   reasons.

Because of step 5 the console must be running on the target machine
(`aidog start`). `status` says whether it is. There is no "offline apply"
mode: an offline applier would be a second set of rules.

## Honest limits

- **A snapshot, not a sync.** Restoring an old file over a newer machine
  overwrites the newer memory slots (whole-file contract) and merges settings
  key by key; nothing merges memories, nothing reconciles conflicts.
- **No partial resume.** One request; the console applies what it accepts.
- **No transport.** No upload, no relay, no QR service, no "cloud backup" —
  the only socket is 127.0.0.1. Move the file yourself (USB, your own private
  repository, your own tunnel).
- **Skills are code-shaped instructions.** A restored skill becomes part of
  the model's instructions on the next turn; that is why the secret lint runs
  on restore and why nothing is ever overwritten.
- **The passphrase strength is yours.** The page shows a rough strength
  line, and the CLI takes whatever the slot holds.

## Tests / gates

- `mycore/tests/run.py::test_ckxcross` — envelope validation, the counts-only
  plan, the POST body, the 400/401/500/503/2xx mapping, the absent-section
  partial, `--dry-run` writing nothing, `status()`, CLI exit codes, and a real
  container round-trip (verify / decrypt / wrong passphrase) when Node ≥ 20 is
  present. Zero echo of the passphrase or any section value is asserted on
  every receipt.
- `tests/web_console_p3.py` — the fourth section over real endpoints: export
  with `include=skills`, apply (written / present / bad name / secret shape /
  non-object 400), a pre-CKX-P3 envelope still restoring, and the **headless CLI
  leg end to end** as a real subprocess (make → verify → dry-run → restore →
  "already here" → wrong passphrase) against the disposable console.
- `tests/frontend_touch4.py` — the card's fourth box, the `include` list, the
  preview counts, `apply.skills` in the one write, the partial receipt, both
  packs.
- `node tests/ckx_roundtrip.mjs` — the vendored codec's own round-trip (the
  unchanged gate every release runs).

## Related

- Modules: `mycore/ckxbackup.py` (create, model-facing, metadata only),
  `mycore/ckxcross.py` (headless portability leg)
- Console: `web/server.py` (`backup_payload`, `backup_apply_*`,
  `backup_skills_*`), `web/static/app.js` (`bkScope` / `bkCounts` / `bkApply`)
- Design: `docs/design/ckx_cross_machine_design.md` · vendoring:
  `deploy/ckx/VENDOR.md`
- Neighbours: `docs/features/migration.md` (importing *another agent's*
  workspace), `docs/features/memory_suppression.md` (the travelling set)


## Data inventory, confirmed clear and uninstall guidance (Phase C)

`mycore/data_lifecycle.py` inventories names/sizes per data category (memory,
settings, encrypted keys, missions/checkpoints, devices/policies, audit,
skills/extensions, desktop screenshots, cache) without exposing file contents;
reports which categories are covered by backup, a `protected` list, and
clearable categories. `clear_category` requires the exact phrase
`CLEAR <category>`, refuses protected/unknown categories and removes only that
category. `uninstall_guide` provides plain keep-data vs delete-everything
choices and steps (including stopping peripheral services). Local APIs:
`GET /api/data/inventory`, Bearer `POST /api/data/clear`.

The Settings **Data & uninstall** card (`#dataCard`) shows the local inventory
summary, offers a clearable-category selector with an explicit typed
confirmation phrase, and displays the plain keep-data/delete-everything
uninstall guidance. Backend clear still enforces the exact confirmation and
refuses protected categories.
