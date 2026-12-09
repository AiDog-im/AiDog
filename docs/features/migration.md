# Bringing another agent's memory over (car B-7, v0.5.142)

Status: shipped in **v0.5.142**. Engine `mycore/migrate.py` (new, 75th
module) · CLI `deploy/aidog_persist.py` (`aidog import --from …`) · server
`GET|POST /api/migrate` · console card `#migCard` (Settings → advanced,
immediately above FRIENDS).

Someone who used another agent before has a folder of memories, a persona and
a pile of skills. This feature reads that folder and puts what is safe into
layers this product already owns, so the first day with AiDog is not an empty
one.

## The one promise the code enforces

The source is **read-only**, and exactly five file names are ever opened:

```
MEMORY.md   USER.md   SOUL.md   AGENTS.md   SKILL.md
```

No configuration file is opened at all — not one, not "just for the model
name". That is why the feature cannot leak a key: the bytes never enter the
process. `config.yaml`-style files in the same folder are simply not part of
the shape.

## Where the bytes land

| Source shape | Destination | Notes |
|---|---|---|
| `MEMORY.md`, `USER.md` (root, `memories/`, `memory/`) | `data/imported/<label>-<stamp>/` + `MANIFEST.json` | gitignored runtime state; `read_file` / `grep` can reach it. Filtered through the suppression ledger first. |
| `SOUL.md`, `AGENTS.md` | same folder, under `PERSONA/` | **never** into `overlay/constitution/` — the constitution is this product's governance layer and an import is not a governance change. |
| `skills/<name>/SKILL.md` (or one folder deeper) | `data/skills/<slug>/SKILL.md` + `PROVENANCE.json` | the SAME user-installed layer the one-click installer writes, already in the router's ladder. Never overwrites an existing slug (shipped, learned or installed). |

A repeat run of the same workspace is a **no-op**: the archive digest matches
the last manifest, so `unchanged: true` comes back and nothing is written
twice.

## Rules

- **Secrets block, everything else normalizes.** The lint gate `/learn` uses
  (`mycore/evolution.py::lint_text`) is applied to every file. Four rules —
  `secret-assignment`, `secret-shape`, `private-key`, `bearer` — **refuse the
  file**, and only the rule id is reported. A machine path, a long description
  or a bot handle is *not* contraband: it is normalized (description cut at a
  word boundary) and reported as a note.
- **Bounded.** 40 skills, 512 KiB per file, 4 MiB per run, depth-limited walk,
  400 entries inspected per level. A symlinked `SKILL.md` is refused
  (`symlink`), a directory passed through a symlink is skipped.
- **Suppression wins (D10).** Imported memory goes through
  `memforget.filter_text` with the local ledger, so a section the owner forgot
  never comes back through an import.
- **Two steps, never one.** `scan()` writes nothing; `apply()` re-reads the
  source under the caps (a caller-supplied plan is never trusted) and writes
  only inside `data/imported/` and `data/skills/`.

## Source resolution (`--from`)

| Value | Meaning |
|---|---|
| `auto` (default) | `AIDOG_IMPORT_HOME` if set, else the first sibling workspace found under your home directory |
| a path | `~`, relative or absolute directory |
| a bare word | `~/.<word>`, then `~/<word>`, then `~/.config/<word>` |

A refusal (`no workspace found`) lists the candidates it tried — shortened to
`~/…` — instead of guessing, and never sleeps on a network call.

## Surfaces

```
aidog import --from auto --dry-run        # report only, writes nothing
aidog import --from ~/my-old-agent        # import it
aidog import --from my-old-agent --home ~ # explicit home for `auto`
```

- CLI: `deploy/aidog_persist.py` → `_import_from_workspace` (exit 0 ok, 1
  refusal; a bundle path still restores a `.tar.gz` memory bundle).
- HTTP: `GET /api/migrate?source=…` (loopback, no token — the read model the
  card paints) and `POST /api/migrate {source}` (Bearer; re-reads and writes;
  `404` for a source that is not a workspace, `400` for a non-string source).
- Console: the MIGRATE card — one box, SCAN, IMPORT (disabled until something
  is importable and a token is present), rows carrying name, size, verdict and
  rule ids. The receipt is the write's own answer; the card then re-reads, so a
  promoted skill flips to "already here" by itself.

## Honest limits

- A refusal names rules, never values — read a refusal as "this file carries
  something that looks like a credential", not as a diagnosis of which line.
- Memory is copied as text into a folder; it is **not** merged into the
  curated slots (`overlay/memory/*_curated.md` stay the owner's 2200/1375-char
  budget, written by `/learn` and the console).
- Skills arrive without their original side files (`scripts/`, assets): only
  `SKILL.md` is read, so a skill that depends on a shipped helper will say so
  the first time it is used.
- No network, no telemetry, no auto-import: nothing happens until the owner
  presses IMPORT (or passes `--from` without `--dry-run`).

## Gates

`mycore/tests/run.py::test_migrate` (29 checks: resolution, read-only scan,
rule-blocked secrets, caps, symlinks, idempotent repeat, suppression) ·
`tests/web_console_p3.py` (8 legs: loopback read, auth, refusal, a
blocked-only workspace writing nothing) · `tests/frontend_touch4.py`
(`MG1–MG16`: placement, disabled start, honest refusal, counts, rule ids,
receipt from the write, zh pack).
