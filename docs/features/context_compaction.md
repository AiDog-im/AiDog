# Context compaction — what a fold may shrink, and what it may never lose

Status: car D-06 shipped 2026-12-09. Code: `mycore/compact.py` (the fold) +
`mycore/loop.py` (when it runs, and the recall marker that follows it).

Every channel — Telegram, console chat, ACP, sub-agents, missions — drives the
same `run_turn`, so every channel folds the same way. The transcript on disk is
never edited: **a fold is a per-call projection of the payload**, and
`sessions/*.jsonl` keeps every word.

## 1. When a fold happens

Before EVERY model call (`loop.run_turn`), not once per turn:

- **char budget** — `mycore.budget` from settings, CLI default `24000`
  characters (~6k tokens). Over it, the oldest non-system rows fold.
- **token rule** — only once this turn's own `usage.prompt_tokens` reports a
  real chars→tokens ratio; before that it is mathematically identical to the
  char rule, so an uncalibrated turn behaves exactly as it did before.

Never folded, in this order of precedence:

1. `system` rows — the constitution and the body layer outlive any fold;
2. the newest `KEEP_TAIL_TURNS = 6` rows;
3. **the live question** — the newest `user` row. Folding it would hide the
   task from the model and drop the user's row from the persisted delta.
4. an existing marker (`[compacted …]`) — markers never nest.

If the protected region alone exceeds the budget, nothing is deleted: the
module stops honestly and the call is simply long.

## 2. What one marker keeps

```
[compacted <role> turn #<position>: <160-char snippet> | keep: <constraint lines>]
```

- **provenance** — role and source position, so the model knows what it is
  reading;
- a 160-character snippet (a tool-calling row becomes `tools used -> a, b`);
- up to **3 constraint lines** (`KEEP_MAX_LINES`), 120 chars each, matched by
  `_KEEP_RE`: negations, permission edges, unfinished work, keep-these orders —
  including the no-space-script negatives `不 勿 禁 切 绝 必 仅 只 待 未`, kept as
  `\u` escapes so the source stays ASCII. A fold must not lose more negations
  in Chinese than in English.

## 3. Consolidation, and the D-06 repair (2026-12-09)

Markers are content too. When the payload is still over budget after the fold
loop (typically: a fat tail of tool output that the fold may not touch), the
markers merge into ONE line, capped at 460 joined characters plus one
constraint clause.

**Measured defect (D-06, `tmp/stress/defects.md`).** Before this car the merge
swallowed the user's own statements along with everything else. On the only
long real session on this machine (the main Telegram chat's session file, 234 rows,
39 user turns, 278 KB):

| turn | what the wire carried |
|---|---|
| 10–16 | folding starts at turn 10 (26%); every earlier statement still visible as its own snippet |
| **17** | markers collapse to one line — **1 of 16** earlier user statements left on the wire |
| 23–39 | the collapsed shape is the steady state (17 of 39 turns, 44%) — **3 of 38** statements left at the last turn |

The constraints survived (that is what car 5-D7 promised); what the user
actually *said* did not.

**The rule now.** Consolidation pins the newest user-derived markers as their
own rows — at most `USER_KEEP_MARKERS = 6`, at most `USER_KEEP_CHARS = 900`
characters total, newest first — and merges only the rest. The budget still
wins: when the remaining rows cannot pay for the pins, the oldest pin rejoins
the merge (down to zero pins if need be), so the reachable-budget contract is
unchanged and the overage a pinned session may carry is a constant under ~1k
characters. Replaying the same real session after the change: 13 of 38
statements on the wire at the last turn instead of 3, payload still under
budget at every turn.

A consolidated marker (`[compacted N turns: …]`) has no single origin, so it is
never pinned — mixed history is exactly what the merged line is for.

## 4. Recall after a fold (`loop._recall_into`)

After a fold the loop re-injects ONLY what matches the live task: an FTS5 pass
over the rows the fold just dropped, ≤ `RECALL_LIMIT = 3` snippets of ≤ 240
chars, in one `[recalled …]` system marker that is never stacked and never
persisted. Nothing matched → the marker is removed, so an empty turn carries no
extra token at all. This is why a folded fact can still come back when the user
asks about it by name — and why it cannot come back when they ask something
unrelated.

## 5. Honest limits

- The **middle** of a very long dialogue is summarized, not preserved: the
  merged line keeps the oldest snippets, the pins keep the newest statements,
  and the space between them survives only through `keep:` clauses and recall.
- A single user message longer than 160 characters is truncated in its marker
  (constraint lines are appended separately). Numbers and names stated in the
  tail of such a message can leave the wire; the transcript still has them.
- Recall is task-matched, not guaranteed: a statement about something the user
  never asks about again is gone from the wire by design.
- Raising `mycore.budget` raises every one of these thresholds proportionally
  and is the only knob; there is no per-channel fold setting on purpose (all
  channels must fold at the same threshold, or the console and Telegram would
  disagree about the same session).

## Standing gates

- `python3 -m mycore.tests.run` → core suite (the `compact` block: reachable
  budget met, honest overage when the tail alone is over, markers are system
  rows and never nest, consolidation still folds the bulk, **the newest user
  statement survives consolidation**, pins stay inside their own bounds,
  everything else lands in ONE merged line, the payload stays below the
  source, and marker origin parsing)
- `python3 tests/docs_numbers.py` → this page's numbers match the tree


## Handoff, archive paging and screenshot downgrade (Phase C)

`mycore/compaction_upgrade.py` adds three bounded helpers without changing the
existing fold contract: a five-section informational handoff
(`goal/constraints/progress/evidence/open_questions`, plus optional screenshot
notes) explicitly marked non-authoritative (`can_change_permissions:false`,
`can_approve:false`); a local `compaction_archive.jsonl` archive written 0600
with paged recall (bounded page size and filename validation); and
`downgrade_old_screenshots`, which replaces old image/large payload rows with
`[old screenshot omitted]` while preserving the newest rows. Tests cover
bounds, authority flags, paging, 0600 mode, traversal refusal and payload
reduction.
