# Feature spec — Memory (dual layer) & Skill routing (deterministic pre-router)

Owner-approved pain points addressed: memory wall (upstream issue #5320, 2200-char wall),
default-load bloat / token waste (prior art #9157), cold-start/model-swap skill
selection. Status: **both live in P2**.

## 1. Dual-layer memory

| Layer | Where | Budget | Access |
|---|---|---|---|
| Curated top slots | `<home>/MEMORY.md` (≤2200 chars), `<home>/USER.md` (≤1375) — `<home>` = the resolved memory home (chain below) | enforced by tool `status` (exit 2 on breach) | memory tool loads every turn |
| Full archive | `<home>/ARCHIVE/MEMORY_full.md` + `ARCHIVE/daily/*.md` + `USER_full.md` | unlimited | file tools on demand |

- Source of truth (dual-brain phase): pi project memory — **one-way snapshot**
  (`python3 deploy/aidog_memory.py sync`, idempotent).
- Curated content authored in repo: `overlay/memory/*_curated.md` (versioned).
- Productization path: at P5 (`~/.aidog/`) the same layout becomes the user's
  own memory home; sync becomes `aidog memory sync/refresh` (self-contained,
  no cross-project source).

### Memory home — portable 4-step chain (P5-4)

`aidog_memory.py sync|status` (DST) and `aidog import` destinations resolve the
memory home through the same chain — first hit wins:

| # | Step | Label printed by `status` |
|---|---|---|
| 1 | env `AIDOG_MEMORY_HOME` | `env AIDOG_MEMORY_HOME` |
| 2 | `MEMORY_HOME` in `deploy/memory_sources.local` (gitignored machine config) | `local MEMORY_HOME` |
| 3 | `$HOME/.aidog/memories` — **post-swap default**; this step hits only when the portable home already exists (materialized by an earlier `sync`/`import`) | `default ~/.aidog/memories` |
| 4 | `<AIDOG_PROFILE_DIR>/memories` — **RETIRED at P5-5**: legacy transition fallback, read only while `deploy/upstream_shim.env` existed (deleted in that same car); post-swap this step never matches | `legacy shim profile` |
| — | no shim → step 3 becomes the final fallback; `sync` creates the home (`mkdir -p`) so a fresh machine never fails | `default ~/.aidog/memories` |

- `status` prints the **resolved** home as its first line:
  `home: <path> (source=<label>)` (paths are fine in output; secrets never).
- Post-P5-5 (shim gone, no override) the identical chain lands on **`$HOME/.aidog/memories`**;
  no code edit was needed at deletion time. (While the shim existed — transition —
  the resolved home stayed the legacy profile path.)
- Single source of truth: `deploy/aidog_memory.py resolve_memory_home()`;
  `aidog_persist.py` imports it (export source chain step 4 + import `memory/`
  destination). Bundle layout and `manifest format_version 1` are unchanged.
- **Rename migration (`~/.legacy` → `~/.aidog`, pre-rename leftover)**: nothing
  is moved automatically (the product never writes outside its homes by
  surprise). One-line manual migration:
  `mv ~/.legacy/memory ~/.aidog/memory` and `mv ~/.legacy/persona ~/.aidog/persona`.
  Until migrated, point the chain at the old location with env
  `AIDOG_MEMORY_HOME` (home) / `AIDOG_MEMORY_SRC` (export source) or the same
  keys in `deploy/memory_sources.local` — env override always wins.
  Persona extraction keeps a legacy-compat read: it restores to
  `$HOME/.aidog/persona`, using `$HOME/.legacy/persona` only while the default
  does not exist yet, and prints the one-line migration hint when it does.

## 2. Skill routing (deterministic pre-router)

- Upstream already lazy-loads skill **bodies** (`skill_view` on demand —
  docs/user-guide/features/skills.md:152); descriptions stay resident as cheap
  triggers. Bloat pain is therefore mostly solved upstream — **do not market it**.
- Our addition: `lib/skill_route.py` (wrapper `lib/skill_route.sh`) —
  deterministic TOP3 router (stdlib, reproducible scoring, exit 0=hit / 3=no-hit
  / 2=bad-args) that replaces "model intuition" when the model swaps or
  cold-starts; TOP1 must-load, max 2 bodies per turn.
- **Vendored at P4 (2026-10-18)**: genericized copy now lives in `lib/` —
  English output, self-derived repo paths, skill roots from `--dirs` /
  `AIDOG_SKILL_DIRS` / `SKILL_DIRS` in `deploy/memory_sources.local` /
  `overlay/skills` / profile config `external_dirs:` (legacy, shim-gated —
  the shim was deleted at P5-5, so this step never matches post-swap).
  No cross-project exec; ranking verified equivalent to the transition
  original (same TOP3 order on shared queries).

  **Root resolution order (P5-4)**: `--dirs` > env `AIDOG_SKILL_DIRS` > local
  `SKILL_DIRS` (os.pathsep-separated) > repo-embedded `<repo>/overlay/skills`
  > legacy profile `external_dirs:` (shim-gated — dies with P5-5). Existing
  dirs only, deduplicated; scoring/ranking behavior is unchanged.

### Skill frontmatter compatibility (car 1-D3, 2026-10-20)

`lib/skill_route.py` parses `SKILL.md` frontmatter with a **conservative YAML
subset**, field-wise aligned with the `SKILL.md` + YAML frontmatter convention
that the in-repo skills-ecosystem survey records as the de-facto standard
(anthropics/skills, `docs/research/` survey §B [S1]) and with the
agentskills.io open standard [S2]. **Spec caveat**: this car had no network,
so field details come from that survey, not a live spec fetch — re-verify
against the survey/spec before widening the surface.

- **Aligned/parsed fields**: `name` and `description` as plain, `'…'` / `"…"`
  quoted, multi-line quoted, and `|` / `>` block scalars (with `+`/`-`
  chomping and indentation indicators). `license`, `allowed-tools` and
  `version` additionally surface **per hit** in `--json` output, present-only
  (a skill that declares none simply lacks the key); no existing JSON key is
  renamed, removed or reordered for skills that declare nothing.
- **Tolerance contract (never fatal)**: unknown keys (`unknown-field: …`),
  nested-looking indents (`metadata:` sub-lines are skipped, not interpreted),
  comments and malformed lines never raise — `parse_frontmatter_fields`
  fail-softs to `{}`. Absent **or unterminated** frontmatter keeps the
  pre-existing behavior exactly: H1 + first prose line fallback
  (`fallback_desc`), name falls back to the directory name.
- **Ranking unchanged**: corpus stays `name + description + directory name`
  and the score formula is untouched; a multi-line description enters the
  corpus verbatim (no truncation, no first-line-only shortcut). Regression
  wall: `python3 tests/skill_route_p4.py` = **30/30** (the original 15
  contract checks unchanged, 15 new frontmatter checks added).
- **Cross-language skill selection (v0.5.207)** — English skill descriptions
  stay the single source of truth, with NO per-language skill copies:
  - `mycore/assembly.py` appends a bounded English **trigger catalog**
    (`lib/skill_route.py::catalog_text`: ≤40 skills, 160-char descriptions,
    ≤3600 chars) to the skill hint every turn. The model matches the user's
    INTENT by meaning across any language (for example a Chinese request can
    select an English skill), then calls `skill_route` with English keywords
    or reads the chosen `SKILL.md` directly.
  - `skill_route` keeps its deterministic lexical scoring for English/Latin
    overlap; on a lexical miss (`mycore/tools.py::_skill_route`) it now
    returns the same compact catalog instead of only "no matching skill",
    so a non-English query can still be resolved semantically by the model.
  - Bodies stay lazy — only the compact trigger catalog is resident; TOP1
    body only, max 2 bodies per turn.
  - The Windows child-process decode path (`mycore/execute_code.py`,
    `mycore/terminal.py`) forces UTF-8 for Python children and falls back
    through locale/GB18030 on raw output, so Chinese output no longer triggers
    `UnicodeDecodeError` loops.
- **Progressive disclosure (body lazy-load) is already in force** — evidence:
  - `mycore/assembly.py` — compact English trigger catalog is injected; skill
    bodies stay on disk and load lazily after semantic selection;
  - `mycore/assembly.py` — system rule: match by meaning in ANY language,
    then call `skill_route` or read the chosen SKILL.md (TOP1 only, max 2
    bodies per turn);
  - `mycore/tools.py:2305` — `skill_route` description states query may be in
    any language and returns the catalog on a lexical miss;
  - `mycore/tools.py:292` / `:295` — the tool returns the verdict the loop
    reads before any body load (registration blurb `:416`: "TOP3 before
    loading any SKILL.md body");
  - this document:55 — upstream body loading is on demand (`skill_view`);
  - `lib/skill_route.py:2` — "TOP3 before any SKILL.md body load".
  So a third-party skill's frontmatter alone drives selection; its body is
  read only after TOP1 is chosen — the frontmatter subset above is therefore
  the full surface that needs standards alignment today.
- **Honest boundaries**: parser/field compatibility only — **no runtime
  auto-install**, no registry integration (skills stay owner-installed from
  trusted sources: browse-then-adopt, catalogue ≠ endorsement); no full YAML
  validation (subset parser, fail-soft by design); nested structured values
  are tolerated but not interpreted.

## 3. GA checklist (deltas from transition)

- [x] memory sync self-contained (env `AIDOG_MEMORY_SRC` > `deploy/memory_sources.local`
      > portable default `$HOME/.aidog/memory` materialized by `./aidog import` —
      no machine-specific absolute path required on a fresh machine; P4 2026-10-18,
      see "Cross-machine portability" below)
- [x] memory **home** repo-agnostic (P5-4 2026-10-19: env `AIDOG_MEMORY_HOME` >
      local `MEMORY_HOME` > `$HOME/.aidog/memories` > legacy shim profile
      (**RETIRED at P5-5** — `deploy/upstream_shim.env` deleted, so that step
      never matches; see "Memory home" above)
- [x] router vendored + skill paths config-driven (`--dirs` / `AIDOG_SKILL_DIRS` /
      local `SKILL_DIRS` / profile `skills.external_dirs` (shim-gated) /
      `overlay/skills`; GA next step: read `config.yaml skills.extraDirs`
      directly once the product config schema lands)
- [ ] budgets surfaced on the web console (status API already exposes numbers)
- [x] skill count surfaced on the web console — Overview `#capGrid`
      (frontend car 0.5.39, names/counts only; evidence
      `tmp/e2e_frontend_ui.js` `U5` — the catalog itself stays value-free
      per `tmp/e2e_frontend_coverage.py` `L1` — see
      [frontend_coverage.md](frontend_coverage.md))

## 4. Memory suppression — the tombstone ledger (stage 1, v0.5.103)

Memory now has a **suppression** path, shipped as stage 1 in v0.5.103:
`mycore/memforget.py` keeps a per-profile ledger of opaque source ids
(`<state>/memforget/tombstones.jsonl`, one JSON object per line: `id`,
`channel`, `scope`, `digest`, `ts` — no content, no path, no credential).

- A source id is `src_<32 hex>` = sha256(profile scope ‖ admission channel ‖
  content digest): **opaque and deterministic**, so re-admitting the same
  content maps to the same id and a forgotten source stays forgotten.
- **Three filtering points**: admission (a tombstoned source is refused and
  the refusal is reported), read (prompt injection, the console memory view
  and the owner profile) and restore (a restored slot is filtered before it
  is written).
- The set **travels with backups**: a payload carries `tombstones` next to
  the memory section, so a restore on another machine cannot silently
  un-forget a source.
- **Per store**: the admission channel is part of the id, so forgetting the
  learned copy does not silence the curated copy — the owner forgets each
  store separately.
- **Nothing is deleted**: the original transcript, copies that already left
  the machine, the public history and older backups stay untouched. Session
  transcripts are out of this slice.
- **No user-facing control yet** — the ledger and the filters ship first; the
  console has no forget button by design.

Full contract, CLI and evidence:
[memory_suppression.md](memory_suppression.md) · design authority:
[../design/memory_suppression_design.md](../design/memory_suppression_design.md).

## Cross-machine portability (P4, 2026-10-18)

Product rule: the memory sync source must be **self-contained** (a fresh machine
must not depend on machine-specific absolute paths of another project), and the
**private memory repository** is the single source of truth across machines.
Both are implemented by the `./aidog` CLI (root shim → `deploy/aidog_persist.py`,
stdlib only).

### Source-resolution chain

Export (and `aidog_memory.py sync`) resolve the memory source through this chain;
the first step that yields a value wins:

| # | Step | Applies to |
|---|---|---|
| 1 | explicit `--src DIR` / `--persona DIR` | `aidog export` only |
| 2 | env `AIDOG_MEMORY_SRC` / `AIDOG_MEMORY_PERSONA` | export + sync |
| 3 | `MEMORY_SRC` / `MEMORY_PERSONA` in `deploy/memory_sources.local` (gitignored machine config) | export + sync |
| 4 | portable default `$HOME/.aidog/memory` (materialized by a previous `aidog import`) | export only |
| 5 | memory-home chain (step 4 of it): `<AIDOG_PROFILE_DIR>/memories` → `source_kind=profile-fallback` — **RETIRED at P5-5, only while `deploy/upstream_shim.env` existed; never matches post-swap** (see "Memory home" above) | export only |

Rules: a configured-but-missing path (steps 1–3) is a **hard error** — never
silently export the wrong snapshot, never invent paths; step 4 only applies when
the directory exists; `aidog_memory.py sync` uses steps 1–3 and errors when none
resolves. `deploy/memory_sources.local` is written by `aidog import` **only when
it does not exist** (an existing machine-local config is never clobbered; its
pointers are printed instead).

### CLI

```bash
./aidog export [--src DIR] [--persona DIR] [--out DIR] [--tag NAME]
./aidog import <tarball> [--dest-profile DIR] [--source-home DIR] [--persona-home DIR]
./aidog list [--dir DIR]          # default dir: <repo>/exports
./aidog --help
```

Exit codes: `0` ok · `1` source/verification/config error · `3` credential-gate
refusal (export only). All output is English; secrets are never printed
(file + pattern label / counts only).

### Bundle layout

```
exports/aidog_memory_<YYYYMMDD-HHMM>[_tag].tar.gz      # UTC stamp
exports/aidog_memory_<YYYYMMDD-HHMM>[_tag].tar.gz.sha256   # sidecar: "<sha>  <name>"
└── inside the tarball:
    manifest.json   # format_version 1, created_at (UTC ISO), tag, source_kind
                    # (pi-memory | profile-fallback), totals, and per-file
                    # {path, size, sha256} — RELATIVE bundle paths only,
                    # no absolute machine paths (artifact may be shared in-repo)
    memory/**       # full source snapshot (pi memory home or profile memories,
                    #   ARCHIVE/ layout preserved)
    persona/**      # optional persona references
```

Import verifies, in order, before writing **anything**: sidecar sha256 (when
present) → hardened tar reader (refuses absolute paths, `..`, symlinks/hardlinks,
foreign prefixes — tar-slip defense) → per-file sha256 against `manifest.json`
(no missing, no extra, no size/hash mismatch). On any failure: exit 1, nothing
extracted. On success it restores `memory/` into the resolved memory home
(same 4-step chain as `aidog_memory.py`; `--dest-profile DIR` forces
`DIR/memories`) and into the source home (`--source-home`, default
`$HOME/.aidog/memory`), restores `persona/` into `--persona-home` (default
`$HOME/.aidog/persona`, legacy `$HOME/.legacy/persona` only while the default is
absent), writes `deploy/memory_sources.local` when absent, then runs
`aidog_memory.status` for the budget report (files restored + budget ok/OVER).

### Credential gate (export)

*Development-repository only: `deploy/check_publish.py` is release tooling of
the development checkout, never part of a user install.*

Every payload file is scanned before the tarball is written; a hit refuses the
export (exit 3, **no tarball**) and prints `REFUSED <file> [<label>]` — the
matched value is never echoed.

| Refused (credential-shaped) | Allowed (private memory repo bundle) |
|---|---|
| `filled-credential`, `personal-tg` labels from `deploy/check_publish.py` `leak_patterns()` (single source of truth) | machine paths (`/mnt/...`, `/root/...`) |
| `ghp_` / `github_pat_` / `AKIA` keys | upstream brand words |
| `sk-` API keys | repo / project names |
| bot-token shape `123456789:AAAA...` | ordinary prose, memory content |
| inline `TOKEN|PAT|SECRET|PASSWORD|API_KEY = <value>` assignments | |

Machine paths, brand words and repo names are deliberately allowed: this bundle
goes only to the **private** memory repository (the public-repo gate
(`check_publish.py`) still applies separately to the product repo itself).

### Fresh-machine revival flow

1. Clone the product repo (private origin).
2. Clone the private memory repository (holds raw memory + `exports/*.tar.gz`).
3. `./aidog import <memory repo>/…/aidog_memory_*.tar.gz` — verifies sidecar +
   per-file hashes, restores the memory home (4-step chain above), materializes
   the self-contained source at `$HOME/.aidog/memory`, and writes
   `deploy/memory_sources.local` (only if absent).
4. `python3 deploy/aidog_memory.py sync` — refreshes the curated budgeted
   snapshot from the now-local source (and creates the home on a fresh machine).
5. `./aidog list` — audit bundles (OK/BAD per bundle; exit 1 if any BAD).

Tests: `python3 tests/memory_persist_p4.py` (offline, writes only under /tmp;
58 checks — roundtrip, credential gate, tar-slip, missing source, config
non-clobber, list verify, `aidog_memory` import contract, P5-4 memory-home
chain).


## Local wiki, owner profile and authenticated recall (Phase D E-AIVY-5)

`mycore/knowledge.py` adds a local-only three-layer knowledge store under
`<state>/knowledge/`: `raw/` captured notes (layer 1), `pages/` curated
Markdown pages with frontmatter metadata (layer 2) and a derived master index
(layer 3). Writes are atomic (temp file + fsync + replace, mode 0600), each
update keeps up to 20 prior versions in `versions/<slug>/`, and every write
appends one metadata-only row (operation, target, digest, bytes, actor — never
the text) to a 0600 `audit.jsonl`.

- `[[Title]]` / `[[Title|label]]` links resolve to pages; `backlinks()` and
  `get_page()` report outbound links (with an honest `exists: false` for a
  missing target) and incoming backlinks.
- Conflicts never overwrite silently: `save_page(..., expected_digest=...)`
  with a stale digest raises `KnowledgeConflict`, storing old and new texts
  side by side in `conflicts.json` for `resolve_page_conflict(id, old|new|merge)`.
  Duplicate pages are proposed by `duplicates()` (same normalised title or
  body token similarity) and `merge_pages()` folds one into another without
  losing the source version.
- Search is local and model-free (`method: "local_hybrid"`): weighted lexical
  terms over title/tags/links/body, CJK bigrams for Chinese, small link
  neighbour expansion and `since`/`until` time bounds (epoch or `YYYY-MM-DD`
  UTC day) on `updated_at`; results carry bounded snippets.
- The owner profile stores facts in closed categories (`identity`,
  `preferences`, `work`, `habits`, `devices`, `relationships`, `goals`,
  `health`, `other`), keyed by `[a-z0-9][a-z0-9_.-]{0,63}`; a changed value
  becomes a pending conflict resolved with `old`, `new` or `merge`.
- `index_injection()` returns the bounded master index (categories, pages,
  backlink counts, profile summary) for prompt injection. When
  `AIDOG_KNOWLEDGE_AUTH` is truthy, unauthenticated `search`, `profile_get`,
  `index_injection` and `overview` return blocked empty results; callers that
  verified the owner pass `authenticated=True`.
- Console surfaces: `GET /api/knowledge` (read model, `?q=` search,
  `?title=` page detail), Bearer `POST /api/knowledge` (`save_page`,
  `delete_page`, `restore_version`, `merge_pages`, `resolve_page_conflict`,
  `profile_set`, `profile_delete`, `resolve_profile_conflict`, `capture_raw`,
  `promote_raw`) and the read-only HTML page `GET /knowledge` (search box,
  profile groups, pages, conflicts old/new side by side, version list, index;
  every stored string is HTML-escaped and the page carries no script).
- Bounds: 500 pages, 64 KiB page body, 20 KiB raw note, 20 versions per page,
  20 search hits, 8 KiB index, 100 audit rows returned. Deleting a page keeps
  its version snapshots and takes effect immediately on search and lists.
