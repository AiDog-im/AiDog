"""mycore/routine.py — do it once by hand, then run it as one command (V-5).

The beginner pain this closes is not "the dog cannot press buttons" (V-7b gave
it hands). It is that pressing five buttons once a week means describing five
buttons every week, in order, without forgetting one.

So a routine is LEARNED FROM WATCHING, not written from a configuration file:
every confirmed act is journalled by `mycore/eyes.py::act`, and `learn` turns
the last N of them into a named sequence. The sentence a person reads is "you
pressed these four things; next time it is one command", not "write a YAML
manifest".

Three boundaries, all of them deliberate:

- **A routine presses controls; it does not type.** `value` never enters a
  routine, so a routine file can never hold a password that was typed once.
  A single `setvalue` stays a single hand.
- **Running it is still an act.** Every step goes through
  `eyes.act(..., yes=...)`, so the eyes switch, the `--yes` flag and the
  `run_bash` refusal apply per step — a routine is not a way around the safety
  rules, it is a shorter way to obey them.
- **The console can only read.** `GET /api/routines` lists them; `POST` is a
  404 like every other act surface. A page that can run a routine is a page
  that can click five things.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile state seam)
from . import eyes  # noqa: E402  (a routine is made of the hands' own steps)

STORE_NAME = "routines.json"
MAX_STEPS = 20              # one routine is a short habit, not a script
MAX_ROUTINES = 50
MAX_NOTE = 120
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")
# Only this verb may be learned: a routine is a sequence of presses. Typing is
# excluded on purpose (see the module docstring), and a verb this build does not
# have is refused by name rather than stored and discovered later.
ROUTINE_VERBS = ("activate",)


class RoutineError(RuntimeError):
    """A routine that cannot be learned or run, said out loud."""


# ------------------------------------------------------------------- storage --
def store_path(repo: Path | None = None) -> Path:
    return pp.state_dir(repo or REPO) / STORE_NAME


def load(repo: Path | None = None) -> dict:
    """The whole store: `{"routines": {name: {...}}}`. A broken file is an
    error string's worth of nothing, never a crash on import."""
    path = store_path(repo)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"routines": {}}
    rows = doc.get("routines") if isinstance(doc, dict) else None
    clean: dict = {}
    if isinstance(rows, dict):
        for name, row in rows.items():
            if isinstance(row, dict) and isinstance(row.get("steps"), list):
                clean[str(name)] = row
    return {"routines": clean}


def save(doc: dict, repo: Path | None = None) -> None:
    """Write the store atomically (a half-written routine is a routine that
    runs half of itself)."""
    path = store_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


# --------------------------------------------------------------------- shape --
def _step(raw: object, where: str) -> dict:
    """One step, validated by the HANDS' own grammar.

    Reusing `eyes._hand_params` is the point: a routine can never contain a
    step the hands would refuse (a bad role word, a value on an activate), so
    "it worked when I learned it, it is refused when I run it" cannot happen for
    the shape's sake — only because the screen really changed."""
    if not isinstance(raw, dict):
        raise RoutineError(f"{where} must be an object")
    unknown = [k for k in raw if k not in ("window", "role", "name", "verb",
                                            "note")]
    if unknown:
        raise RoutineError(f"{where} has no field {unknown[0]!r}")
    verb = str(raw.get("verb") or "activate").strip().lower()
    if verb not in ROUTINE_VERBS:
        raise RoutineError(
            f"{where}: a routine presses controls, it does not {verb!r} "
            "\u2014 a value is a single hand, never a stored step")
    try:
        params = eyes._hand_params(raw.get("window"), raw.get("role"),
                                   raw.get("name"), verb, None)
    except eyes.EyesError as e:
        # One exception type leaves this module: a caller (the CLI, the card's
        # reader) should not have to know which layer refused a step.
        raise RoutineError(f"{where}: {e}") from None
    step = {"verb": verb, "window": params["window"], "role": params["role"],
            "name": params["name"]}
    note = str(raw.get("note") or "").strip()[:MAX_NOTE]
    if note:
        step["note"] = note
    return step


def build(name: object, steps: object, note: object = "") -> dict:
    """A validated routine. Pure: no I/O, so every refusal is testable."""
    slug = str(name or "").strip().lower()
    if not NAME_RE.match(slug):
        raise RoutineError(f"{name!r} is not a routine name \u2014 use 2-31 "
                           "lowercase letters, digits or dashes (a name is "
                           "something a person types)")
    if not isinstance(steps, (list, tuple)) or not steps:
        raise RoutineError("a routine needs at least one step")
    if len(steps) > MAX_STEPS:
        raise RoutineError(f"a routine holds at most {MAX_STEPS} steps "
                           f"(this one has {len(steps)})")
    clean = [_step(step, f"step {i}") for i, step in enumerate(steps, 1)]
    return {"name": slug, "steps": clean,
            "note": str(note or "").strip()[:MAX_NOTE],
            "learned_at": int(time.time())}


def describe(step: dict) -> str:
    """One step as a sentence: which control, in which window."""
    name = step.get("name") or "(unnamed)"
    role = step.get("role") or "control"
    window = step.get("window") or ""
    head = f"press {role}: {name}"
    return f"{head} in {window!r}" if window else head


def render_routine(row: dict) -> str:
    """What a person is told about a routine: what it will press, in order,
    and the one line that runs it."""
    steps = row.get("steps") or []
    lines = [f"routine: {row.get('name', '?')} "
             f"({len(steps)} {'press' if len(steps) == 1 else 'presses'})"]
    if row.get("note"):
        lines.append(f"note: {row['note']}")
    for i, step in enumerate(steps, 1):
        lines.append(f"{i:>3}  {describe(step)}")
    lines.append("to run it: " + run_command(row.get("name") or ""))
    lines.append("each step is resolved again when it runs, so a screen that "
                 "changed is refused by name instead of pressed blind")
    return "\n".join(lines)


def run_command(name: str) -> str:
    return f"python3 -m mycore.routine run {name} --yes"


# -------------------------------------------------------------------- learn ---
def learn(name: object, *, last: int = 5, note: object = "",
          repo: Path | None = None) -> dict:
    """Turn the last N confirmed acts into a named routine.

    Only `activate` acts are eligible (see ROUTINE_VERBS); the acts keep their
    order, which is the order a person pressed them."""
    if isinstance(last, bool) or not isinstance(last, int) or not 1 <= last <= MAX_STEPS:
        raise RoutineError(f"--last must be an integer in 1..{MAX_STEPS}")
    acts = [row for row in eyes.read_journal(repo)
            if str(row.get("verb") or "").lower() in ROUTINE_VERBS]
    if not acts:
        raise RoutineError("nothing to learn yet \u2014 a routine is learned "
                           "from acts you confirmed, and none are journalled")
    if last > len(acts):
        raise RoutineError(f"--last {last} asks for more acts than the journal "
                           f"holds ({len(acts)})")
    steps = [{"verb": "activate", "window": row.get("window") or "",
              "role": row.get("role") or "", "name": row.get("name") or ""}
             for row in acts[-last:]]
    row = build(name, steps, note)
    doc = load(repo)
    if row["name"] not in doc["routines"] and len(doc["routines"]) >= MAX_ROUTINES:
        raise RoutineError(f"at most {MAX_ROUTINES} routines \u2014 forget one "
                           "first")
    row["replaced"] = row["name"] in doc["routines"]
    doc["routines"][row["name"]] = row
    save(doc, repo)
    return row


def find(name: object, repo: Path | None = None) -> dict:
    slug = str(name or "").strip().lower()
    doc = load(repo)
    row = doc["routines"].get(slug)
    if not row:
        known = ", ".join(sorted(doc["routines"])) or "none"
        raise RoutineError(f"no routine called {name!r} \u2014 known: {known}")
    return row


def forget(name: object, repo: Path | None = None) -> dict:
    slug = str(name or "").strip().lower()
    doc = load(repo)
    if slug not in doc["routines"]:
        raise RoutineError(f"no routine called {name!r}")
    row = doc["routines"].pop(slug)
    save(doc, repo)
    return row


def catalog(repo: Path | None = None) -> dict:
    """The console's read: names, sizes and the command — never a step value,
    because a step has none."""
    doc = load(repo)
    rows = []
    for name in sorted(doc["routines"]):
        row = doc["routines"][name]
        steps = row.get("steps") or []
        rows.append({
            "name": name,
            "steps": len(steps),
            "note": row.get("note") or "",
            "command": run_command(name),
            "preview": [describe(s) for s in steps[:5]],
        })
    return {"routines": rows, "journal": len(eyes.read_journal(repo)),
            "max_steps": MAX_STEPS, "read_only": True}


# ---------------------------------------------------------------------- run ---
def run(name: object, *, yes: bool = False, repo: Path | None = None,
        runner=None, cfg: dict | None = None) -> dict:
    """Resolve every step, then (only with `yes`) press them in order.

    A refusal stops the routine at the step that refused: pressing the rest of
    a sequence whose next button was not there is how a half-finished routine
    leaves a program in a state nobody described."""
    row = find(name, repo)
    steps = row.get("steps") or []
    seen: list[dict] = []
    for i, step in enumerate(steps, 1):
        try:
            if yes:
                out = eyes.act(window=step.get("window"), role=step.get("role"),
                               name=step.get("name"),
                               verb=step.get("verb") or "activate",
                               yes=True, runner=runner, cfg=cfg)
            else:
                # A plan is resolved by the read-only half, so every step is
                # checked (not just the first one) and `ok` keeps its meaning:
                # "this control is here, exactly once".
                out = eyes.plan(window=step.get("window"),
                                role=step.get("role"), name=step.get("name"),
                                verb=step.get("verb") or "activate",
                                runner=runner, cfg=cfg)
        except eyes.EyesError as e:
            # The switch, the platform, a parameter refusal: a routine that
            # cannot even look is a routine that stopped at this step, and a
            # person should read one sentence about that step, not a traceback.
            out = {"ok": False, "done": False, "why": str(e),
                   "role": step.get("role") or "", "name": step.get("name") or ""}
        out["step"] = i
        seen.append(out)
        if not out.get("ok"):
            return {"name": row.get("name"), "steps": len(steps), "done": False,
                    "stopped_at": i, "why": str(out.get("why") or ""),
                    "results": seen}
    return {"name": row.get("name"), "steps": len(steps), "done": bool(yes),
            "stopped_at": 0, "why": "", "results": seen}


def render_run(result: dict) -> str:
    """The sentence after a run: how far it got, and what stopped it."""
    name = result.get("name") or "?"
    total = result.get("steps") or 0
    if result.get("done"):
        head = (f"ran {name}: {total} "
                f"{'press' if total == 1 else 'presses'}, all confirmed")
    elif result.get("stopped_at"):
        head = (f"stopped {name} at step {result['stopped_at']} of {total} "
                "\u2014 nothing after it was pressed")
    else:
        head = (f"planned {name}: {total} "
                f"{'press' if total == 1 else 'presses'}, none pressed yet "
                "(add --yes to run it)")
    lines = [head]
    if result.get("why"):
        lines.append(f"why: {result['why']}")
    for out in result.get("results") or []:
        state = "pressed" if out.get("done") else (
            "resolved" if out.get("ok") else "refused")
        target = out.get("name") or "(unnamed)"
        lines.append(f"{out.get('step', 0):>3}  {state} {out.get('role', '?')}: "
                     f"{target}")
    return "\n".join(lines)


# ---------------------------------------------------------------------- cli ---
def _cli(argv: list | None = None) -> int:
    """`python3 -m mycore.routine {list|learn|show|run|forget}`.

    `run` lives on a terminal and nowhere else: `run_bash` refuses the verb, so
    a model cannot press five buttons by remembering four."""
    import argparse
    ap = argparse.ArgumentParser(prog="python3 -m mycore.routine")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list", help="the routines this machine remembers")
    learn_p = sub.add_parser("learn", help="turn the last acts into a routine")
    learn_p.add_argument("name")
    learn_p.add_argument("--last", type=int, default=5)
    learn_p.add_argument("--note", default="")
    for name in ("show", "forget", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("name")
        if name == "run":
            sp.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)

    def say(text: str, code: int = 0) -> int:
        print(text)
        return code

    try:
        if args.cmd in (None, "list"):
            rows = catalog()["routines"]
            if not rows:
                return say("no routines yet \u2014 press something twice, then "
                           "`python3 -m mycore.routine learn <name> --last N`")
            return say("\n".join(
                f"{row['name']}  ({row['steps']} "
                f"{'press' if row['steps'] == 1 else 'presses'})"
                + (f"  \u2014 {row['note']}" if row["note"] else "")
                for row in rows))
        if args.cmd == "learn":
            row = learn(args.name, last=args.last, note=args.note)
            head = "replaced" if row.get("replaced") else "learned"
            return say(f"{head} {row['name']} from {len(row['steps'])} "
                       "presses\n" + render_routine(row))
        if args.cmd == "show":
            return say(render_routine(find(args.name)))
        if args.cmd == "forget":
            row = forget(args.name)
            return say(f"forgot {row.get('name')!r} "
                       f"({len(row.get('steps') or [])} steps)")
        res = run(args.name, yes=bool(args.yes))
        say(render_run(res))
        # A plan is informational (exit 0); a run that stopped is a failure a
        # script must be able to notice.
        return 0 if (not args.yes or res.get("done")) else 2
    except RoutineError as e:
        return say(str(e), 2)
    except eyes.EyesError as e:          # the switch, the platform, a refusal
        return say(str(e), 2)


if __name__ == "__main__":
    import sys
    sys.exit(_cli())
