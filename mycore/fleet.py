"""mycore.fleet — the visible fleet: a per-clone ledger and the split receipt.

Why this module exists (need-B, design `docs/design/swarm_clones_design.md`
§4.2). The shipped `delegate` path fans out sub-agents but writes NOTHING
down, so the owner can never learn how a turn was split, what each clone did,
what it cost, or whether it failed; and every clone's output is a
self-report, so a parent turn may simply not mention the split at all.

Four contracts, each deliberately small:

  * LEDGER — one bounded JSONL row per clone under `<state>/fleet/`
    (`<YYYY-MM-DD>.jsonl`, the meter's day-file pattern). Activation-gated
    (inert by default), retention-pruned, row-capped, and it NEVER raises:
    a ledger problem degrades to "no record", never to a failed turn.
  * RECEIPT — a system-generated one-line summary of the turn's fleets,
    appended to the owner's reply by the CALLER. The model cannot omit it
    (the delegate tool result is capped and model-written; this is not).
  * LINT — a clone's task text is credential-linted (evolution.lint_text)
    and path-redacted before it is stored; only a digest of the full text is
    kept, and a secret-class hit stores NO excerpt at all.
  * NO TOKEN, NO TRANSPORT — this module never calls a model and never
    touches the network; it only records what the turn already spent. The
    owner-facing string is produced from the locale packs (the caller passes
    a translator), so the receipt speaks the owner's language.

Stdlib only; English comments (repo i18n policy).
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:  # Native Windows desktop attaches to the WSL core.
    fcntl = None

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (car F: per-profile seam)

RETENTION_DAYS = 30          # day files kept (pruned on activate)
MAX_ROW_CHARS = 2048         # hard cap per JSONL row
MAX_ROWS_PER_DAY = 2000      # hard cap on clone rows per day
_LOCK_WAIT = 0.25            # seconds before dropping a contended write
_LOCK_RETRY = 0.005
_SCAN_CHUNK = 64 * 1024
EXCERPT_CAP = 200            # hard cap on the stored task excerpt
READ_MAX_BYTES = 256 * 1024  # per-file read cap (largest file -> truncated)
READ_MAX_ROWS = 400          # hard cap on the rows one read may return
MAX_FLEETS = 40              # hard cap on the fleets one board read returns
PUBLIC_TOOL_NAMES = frozenset(("read_file", "grep", "glob", "http_fetch",
                               "skill_route"))

# Lint classes that must never reach the disk (evolution.lint_text ids).
SECRET_LINTS = ("secret-assignment", "secret-shape", "private-key",
                "bearer", "bot-handle")
# Keep a task excerpt only when every local lint is clean; this makes new lint
# classes fail closed by default. Path hits carry an owner-specific path too.

_PATH_RE = re.compile(r"(?:/mnt/|/home/|/root/|/Users/)[^\s'\"`,;)]*")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s'\"`,;)]*")
_DAY_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

_lock = threading.Lock()    # protects activation state, not the ledger
_dir: Path | None = None     # None = inactive (the default)
_local = threading.local()  # the CURRENT turn's pending fleets


def _open_nonblocking(path: str, flags: int) -> int:
    # Opening a non-regular path must not bypass the bounded lock wait.
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0)
                   | getattr(os, "O_NOFOLLOW", 0), 0o666)


@contextmanager
def _mutation_lock(directory: Path):
    """Serialize writers and pruning on Linux/WSL and macOS. The lock file
    must stay in place so all processes lock the same inode. Closing it
    (including on process exit) releases the lock."""
    if fcntl is None:
        raise OSError(errno.ENOSYS, "fleet ledger requires POSIX flock")
    with open(directory / ".lock", "a+b", opener=_open_nonblocking) as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(errno.EINVAL, "fleet lock is not a regular file")
        deadline = time.monotonic() + _LOCK_WAIT
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if (remaining <= 0 or exc.errno not in
                        (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK)):
                    raise
                time.sleep(min(_LOCK_RETRY, remaining))
        yield


# --------------------------------------------------------------- activation --
def activate(directory: Path | str | None = None) -> Path:
    """Enable the ledger under `<state>/fleet/` (or `directory`, a test
    seam) and prune files older than RETENTION_DAYS. Idempotent; returns the
    active directory. Call at process startup (service / cli / console)."""
    global _dir
    d = Path(directory) if directory is not None else (
        pp.state_dir(REPO) / "fleet")
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return d
    try:
        with _mutation_lock(d):
            cutoff = time.time() - RETENTION_DAYS * 86400
            today = f"{_today()}.jsonl"
            for old in d.glob("*.jsonl"):
                try:
                    if old.name != today and old.stat().st_mtime < cutoff:
                        old.unlink()
                except OSError:
                    pass
    except OSError:
        pass  # skip pruning if the lock is unavailable
    with _lock:
        _dir = d
    return d


def deactivate() -> None:
    """Stop new writes (the receipt keeps working — it is in-memory)."""
    global _dir
    with _lock:
        _dir = None


def active() -> bool:
    """True when the ledger is enabled (the receipt does not need this)."""
    with _lock:
        return _dir is not None


def active_dir() -> Path | None:
    """The active ledger directory (None = inactive)."""
    with _lock:
        return _dir


# ------------------------------------------------------------------ writing --
def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _append_if_room(path: Path, line: bytes) -> bool:
    """Count physical rows, including damaged rows, under the mutation lock."""
    # UTF-8 uses at most four bytes per character. Allow for legacy CRLF.
    max_bytes = MAX_ROWS_PER_DAY * (4 * MAX_ROW_CHARS + 2)
    with open(path, "a+b", buffering=0, opener=_open_nonblocking) as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            return False
        count = 0
        last = b"\n"
        fh.seek(0)
        remaining = info.st_size
        while remaining:
            chunk = fh.read(min(remaining, _SCAN_CHUNK))
            if not chunk:
                return False  # unexpected EOF: cannot verify room
            remaining -= len(chunk)
            count += chunk.count(b"\n")
            if count >= MAX_ROWS_PER_DAY:
                return False
            last = chunk[-1:]
        if last != b"\n":
            # A crash or short write may leave a final unterminated row.
            # Count its slot and separate it from the next complete row.
            count += 1
            line = b"\n" + line
        if count >= MAX_ROWS_PER_DAY or info.st_size + len(line) > max_bytes:
            return False
        return fh.write(line) == len(line)


def record_clone(row: dict) -> bool:
    """Append ONE clone row. A disabled, full, contended or unverifiable
    ledger drops the row without failing the turn."""
    d = active_dir()
    if d is None:
        return False
    try:
        day = str(row.get("day") or _today())
        if not _DAY_RE.fullmatch(day):
            return False
        text = json.dumps(row, ensure_ascii=False, separators=(",", ":"),
                          default=str)
        if len(text) > MAX_ROW_CHARS:
            return False
        line = (text + "\n").encode("utf-8")
    except Exception:  # noqa: BLE001 — serialization cannot break a turn
        return False
    try:
        with _mutation_lock(d):
            return _append_if_room(d / f"{day}.jsonl", line)
    except OSError:
        return False


def record_inflight(rows: list[dict]) -> int:
    """Persist ONE `running` row per clone BEFORE the fan-out starts (car
    G3, durable subagents). This row is the only evidence that survives a
    crash mid-run: fleet id, clone id, linted task reference, model/role/
    tool set and the start time, so the next service start can recognise
    the run and resolve it honestly (`resolve_interrupted`).
    Fail-soft like `record_clone`: a disabled, full or contended ledger
    writes nothing and the dispatch still proceeds — "no record" is
    honest, a failed turn is not."""
    written = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        doc = dict(row)
        doc["state"] = "running"
        # car A-2: the OWNER pid, so any process can later ask "is this run
        # still in flight?" instead of assuming that only a service restart
        # can have interrupted it.
        doc.setdefault("pid", os.getpid())
        if record_clone(doc):
            written += 1
    return written


def _pid_alive(pid: object) -> bool:
    """Is this PID a live process on THIS machine (car A-2)?

    Used to tell "a run is still in flight" from "the process that owned it
    is gone". Unknown answers True on purpose: resolving a live clone would
    invent an interruption that never happened, while leaving a dead one
    `running` only delays honesty (the next sweep tries again)."""
    try:
        n = int(pid)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if n <= 0:
        return False
    if os.name == "nt":                    # no signal 0 on Windows
        try:
            import ctypes
            k32 = ctypes.windll.kernel32       # type: ignore[attr-defined]
            handle = k32.OpenProcess(0x1000, False, n)   # QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok) and code.value == 259   # STILL_ACTIVE
            finally:
                k32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 — unknown -> assume alive
            return True
    try:
        os.kill(n, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True                        # EPERM and friends: assume alive
    return True


def _ledger_pairs() -> tuple[list[dict], set[tuple[str, str]]]:
    """(in-flight rows, resolved (fleet, clone) keys) over the whole
    retention window, newest file first. A key counts as resolved as soon
    as ANY non-running row exists for it — the terminal row written by
    `take_fleets`, or an earlier interruption record (idempotence)."""
    with _lock:
        d = _dir
    if d is None:
        return [], set()
    try:
        paths = sorted(d.glob("*.jsonl"), reverse=True)
    except OSError:
        return [], set()
    running: list[dict] = []
    resolved: set[tuple[str, str]] = set()
    for path in paths:
        for row in _read_tail(path):
            key = (str(row.get("fleet") or ""),
                   str(row.get("clone") or ""))
            if not key[0] or not key[1]:
                continue
            if str(row.get("state") or "") == "running":
                running.append(row)
            else:
                resolved.add(key)
    return running, resolved


def resolve_interrupted(now: float | None = None) -> list[dict]:
    """Honest restart behaviour (car G3): append an `interrupted` record
    for every recorded run that was in flight with no terminal record.
    A resolved run is never left claiming to be running, never reported as
    completed and never dropped: the record states that the process that
    owned the run ended while it was in flight and that its outcome is
    unknown. Idempotent (a second call appends nothing); a later terminal
    row still wins on the board.

    Car A-2: a row whose owning `pid` is STILL ALIVE is skipped, not
    resolved — that is what makes the call safe from ANY process at ANY
    time (the console reconciles at its own startup and the service sweeps
    periodically, so a run cut off by a console-only restart no longer sits
    on disk pretending to run). Rows written before `pid` existed keep the
    old start-only semantics; a dead pid is resolved with its number in the
    reason. PID reuse can delay one reconciliation — it cannot invent one.
    Returns the records it appended; empty when the ledger is inactive or
    nothing was in flight."""
    running, resolved = _ledger_pairs()
    stamp = time.time() if now is None else float(now)
    out: list[dict] = []
    for row in running:
        key = (str(row.get("fleet") or ""), str(row.get("clone") or ""))
        if key in resolved:
            continue
        if _pid_alive(row.get("pid")):
            continue                       # genuinely in flight: not ours to end
        resolved.add(key)          # one interruption record per run, ever
        rec = {"fleet": key[0], "clone": key[1], "state": "interrupted",
               "stop": "interrupted",
               "task_digest": row.get("task_digest"),
               "task_excerpt": row.get("task_excerpt"),
               "lint": row.get("lint"), "model": row.get("model"),
               "role": row.get("role"), "tools": row.get("tools"),
               "ts": row.get("ts"), "ended": stamp,
               "pid": row.get("pid"),
               "usage_complete": False, "tool_calls": 0,
               "reason": ("process ended while this run was in flight "
                          "(no terminal record was ever written)")}
        if record_clone(rec):
            out.append(rec)
    return out


def interrupted_runs(limit: int = 20) -> list[dict]:
    """The explicit resume seam (car G3): the brief REFERENCES of runs a
    restart cut off — fleet id, clone id, linted digest/excerpt, model,
    role, start/end time and the interruption reason — so the parent can
    RE-DELEGATE deliberately.

    This is deliberately NOT a resume engine: nothing re-runs
    automatically, and neither the full brief nor the clone transcript is
    stored (the ledger's credential-lint and row-size contracts still
    apply). Continuing means an explicit `delegate` call with the same
    brief from the parent's own context; "continue the same conversation"
    would need the persistent-squad design that D7 ruled unscheduled.
    Only resolved `interrupted` runs are listed — a live `running` row is
    never offered as a resume candidate (re-delegating a run that is still
    going would collide with it)."""
    try:
        limit = max(1, min(int(limit), READ_MAX_ROWS))
    except (TypeError, ValueError):
        limit = 20
    out: list[dict] = []
    for row in read_rows(limit=READ_MAX_ROWS):
        if str(row.get("state") or "") != "interrupted":
            continue
        out.append({"fleet": row.get("fleet"),
                    "clone": row.get("clone"),
                    "task_digest": row.get("task_digest"),
                    "task_excerpt": row.get("task_excerpt"),
                    "lint": row.get("lint"),
                    "model": row.get("model"),
                    "role": row.get("role"),
                    "ts": row.get("ts"), "ended": row.get("ended"),
                    "reason": row.get("reason")})
        if len(out) >= limit:
            break
    return out


def begin_turn() -> None:
    """Clear stale thread-local receipts at a top-level turn entry. Do not
    call from nested clone turns (a one-clone dispatch runs in the parent's
    thread)."""
    _local.fleets = []


def note_fleet(fleet: dict, parent_usage: dict | None = None) -> None:
    """Register one dispatched fleet for the CURRENT turn. Called by the
    delegate path in the parent thread (the clone rows are collected before
    the fold returns), so the pending list is thread-local by construction:
    a clone thread never touches it."""
    pending = getattr(_local, "fleets", None)
    if pending is None:
        pending = []
        _local.fleets = pending
    pending.append({**fleet, "parent_usage": dict(parent_usage or {
        "usage_complete": False})})


def take_fleets(origin: str) -> list[dict]:
    """Pop the current turn's fleets, stamp the origin and persist their
    clone rows. Returns the fleet list (empty when nothing was dispatched)."""
    pending = getattr(_local, "fleets", None)
    if not pending:
        return []
    _local.fleets = []
    for fleet_rec in pending:
        fleet_rec["origin"] = str(origin or "")[:32]
        dropped = 0
        for row in fleet_rec.get("clones") or []:
            row["fleet"] = fleet_rec.get("id", "")
            row["origin"] = fleet_rec["origin"]
            if not record_clone(row):
                dropped += 1
        # car A-2: a full/contended ledger drops rows by design, but the
        # receipt must not then claim the board is complete — the count
        # travels with the fleet so the line can say it.
        if dropped:
            fleet_rec["ledger_dropped"] = dropped
    return pending


# ------------------------------------------------------------------ reading --
def _read_tail(path: Path, cap: int = READ_MAX_BYTES) -> list[dict]:
    """Read the tail of one day file; torn lines are skipped, never fatal."""
    rows: list[dict] = []
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > cap:
                fh.seek(size - cap)
                fh.readline()          # drop the partial first line
            for raw in fh:
                try:
                    doc = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(doc, dict):
                    rows.append(doc)
    except OSError:
        return []
    return rows


def read_rows(limit: int = READ_MAX_ROWS) -> list[dict]:
    """Recent clone rows, newest first (bounded: days x bytes x rows)."""
    try:
        limit = max(1, min(int(limit), READ_MAX_ROWS))
    except (TypeError, ValueError):
        limit = READ_MAX_ROWS
    with _lock:
        d = _dir
    if d is None:
        return []
    days: list[Path] = []
    try:
        days = sorted(d.glob("*.jsonl"), reverse=True)
    except OSError:
        return []
    rows: list[dict] = []
    for path in days:
        for row in reversed(_read_tail(path)):
            rows.append(row)
            if len(rows) >= limit:
                return rows
    return rows


# --------------------------------------------------------------- the digest --
def digest(text: str) -> str:
    """A short, stable digest of a task text (never the text itself)."""
    return hashlib.sha256(str(text).encode("utf-8", "replace")).hexdigest()[:12]


def redact_paths(text: str) -> str:
    """Mask machine paths in a task excerpt (the owner's tasks legitimately
    mention paths; a path is not the secret, but it is not public either)."""
    out = _PATH_RE.sub("<path>", str(text))
    return _WIN_PATH_RE.sub("<path>", out)


def task_excerpt(task: str) -> tuple[str, str]:
    """(digest, excerpt, lint) for a clone task. A secret-class lint stores
    NO excerpt (the digest still proves which task ran); a path-class lint
    keeps a path-redacted excerpt."""
    from .evolution import lint_text   # local import: keeps the graph acyclic
    try:
        hits = list(lint_text(str(task)))
    except Exception:  # noqa: BLE001 — lint errors fail closed
        return digest(task), "", "lint-unavailable"
    note = ",".join(hits)
    if hits:
        return digest(task), "", note
    text = redact_paths(task).strip()
    if len(text) > EXCERPT_CAP:
        text = text[:EXCERPT_CAP]
    return digest(task), text, note


# ---------------------------------------------------------- the receipt ------
def fleet_totals(fleets: list[dict], parent_usage: dict | None = None) -> dict:
    """Aggregate one turn's fleet and parent model usage. Any missing
    provider usage makes that subtotal unknown (never a partial exact total)."""
    clones = 0
    ok = 0
    failed = 0
    clone_tokens = 0
    complete = True
    for fleet in fleets:
        for row in fleet.get("clones") or []:
            clones += 1
            if str(row.get("stop")) == "final":
                ok += 1
            else:
                failed += 1
            it = row.get("in_tok")
            ot = row.get("out_tok")
            if row.get("usage_complete") is True and type(it) is int \
                    and type(ot) is int:
                clone_tokens += it + ot
            else:
                complete = False
    parent_complete = bool(parent_usage and parent_usage.get("usage_complete") is True
                           and type(parent_usage.get("in_tok")) is int
                           and type(parent_usage.get("out_tok")) is int)
    parent_tokens = (parent_usage["in_tok"] + parent_usage["out_tok"]
                     if parent_complete else None)
    clones_value = clone_tokens if complete and clones else None
    combined = (parent_tokens + clones_value
                if parent_tokens is not None and clones_value is not None else None)
    # the band's own verdict (why the split was worth it) and the roles the
    # clones ran with — the owner reads the receipt, not the board.
    band = ""
    roles: list[str] = []
    for fleet_rec in fleets:
        if not band and isinstance(fleet_rec.get("band"), str):
            band = fleet_rec["band"]
        for row in fleet_rec.get("clones") or []:
            role = row.get("role")
            if isinstance(role, str) and role and role not in roles:
                roles.append(role)
    return {"fleets": len(fleets), "clones": clones, "ok": ok,
            "failed": failed, "parent_tokens": parent_tokens,
            "clone_tokens": clones_value, "tokens": combined,
            "band": band, "roles": ", ".join(roles[:4])}


def _token_text(total: int | None) -> str:
    if total is None:
        return "?"
    if total >= 1000:
        return f"{total / 1000:.1f}k"
    return str(total)


def _sub_clause(key: str, t, kw: dict, fallback: str) -> str:
    """One localized sub-clause (the band / the roles). Falls back to the
    English shape when no translator is supplied."""
    if t is not None:
        try:
            value = t(key, **kw)
            if value:
                return value
        except Exception:  # noqa: BLE001 — a locale gap never breaks a receipt
            pass
    out = fallback
    for name, val in kw.items():
        out = out.replace("{" + name + "}", str(val))
    return out


def receipt_text(fleets: list[dict], t=None,
                 parent_usage: dict | None = None) -> str:
    """The owner-visible receipt line for one turn's fleets. Localized
    through the locale packs (`t` is the caller's translator); without a
    translator the English default is used."""
    if not fleets:
        return ""
    agg = fleet_totals(fleets, parent_usage or fleets[0].get("parent_usage"))
    one = agg["fleets"] == 1
    ident = str(fleets[0].get("id") or "") if one else ""
    # the band and the roles are SUBCLAUSES: they only appear when there is
    # something to say, so the receipt never reads "band ·".
    band_clause = ""
    if agg.get("band"):
        band_clause = _sub_clause("fleet.receipt.band", t,
                                  {"band": agg["band"]}, " · judged {band} "
                                  "(complexity band)")
    roles_clause = ""
    if agg.get("roles"):
        roles_clause = _sub_clause("fleet.receipt.roles", t,
                                   {"roles": agg["roles"]},
                                   " · roles: {roles}")
    kw = {"fleets": agg["fleets"], "clones": agg["clones"], "ok": agg["ok"],
          "failed": agg["failed"], "tokens": _token_text(agg["tokens"]),
          "parent_tokens": _token_text(agg["parent_tokens"]),
          "clone_tokens": _token_text(agg["clone_tokens"]),
          "band": band_clause, "roles": roles_clause,
          "id": ident}
    key = "fleet.receipt.one" if one else "fleet.receipt.many"
    body = ""
    if t is not None:
        try:
            body = t(key, **kw)
        except Exception:  # noqa: BLE001 — a locale gap must not break a reply
            body = ""
    if not body:
        body = _default_receipt(key, kw)
    dropped = sum(int(f.get("ledger_dropped") or 0) for f in fleets
                  if isinstance(f, dict))
    dropped_clause = ""
    if dropped:
        dropped_clause = _sub_clause(
            "fleet.receipt.dropped", t, {"n": dropped},
            f" \u00b7 {dropped} row(s) not kept on the board (ledger full)")
    claims = ""
    if agg["clones"]:
        try:
            claims = t("fleet.receipt.claims") if t is not None else ""
        except Exception:  # noqa: BLE001
            claims = ""
        if not claims:
            claims = " · clone claims are self-reported (unverified)"
    return body + claims + dropped_clause


def _default_receipt(key: str, kw: dict) -> str:
    """The English fallback receipt (used when no translator is supplied)."""
    if key == "fleet.receipt.one":
        head = (f"fleet {kw['id']} · {kw['clones']} clone(s) · "
                f"{kw['ok']} ok / {kw['failed']} failed")
    else:
        head = (f"{kw['fleets']} fleets · {kw['clones']} clone(s) · "
                f"{kw['ok']} ok / {kw['failed']} failed")
    return (f"🧬 {head} · parent {kw['parent_tokens']} tokens · "
            f"clones {kw['clone_tokens']} tokens · combined {kw['tokens']} tokens"
            f"{kw.get('band', '')}{kw.get('roles', '')}")


def attach_receipt(text: str, origin: str, t=None, on_fleets=None,
                   parent_usage: dict | None = None) -> str:
    """Append the turn's fleet receipt to the owner's reply. Called by the
    reply path (the model cannot omit it). A turn without clones returns
    the text unchanged. `on_fleets` (optional) receives the popped fleet
    list exactly once — the caller's seam for a log line / hook event."""
    fleets = take_fleets(origin)
    if not fleets:
        return text
    if on_fleets is not None:
        try:
            on_fleets(fleets)
        except Exception:  # noqa: BLE001 — reporting never breaks a reply
            pass
    line = receipt_text(fleets, t, parent_usage)
    if not line:
        return text
    body = (text or "").strip()
    return f"{body}\n\n{line}" if body else line


# -------------------------------------------------------------- the board ----
def public_clone(row: dict) -> dict:
    """A fixed field whitelist for one clone row (the board never echoes a
    raw ledger row)."""
    raw_tools = row.get("tools")
    safe_tools = [name for name in raw_tools if name in PUBLIC_TOOL_NAMES] \
        if isinstance(raw_tools, list) else []
    raw_model = row.get("model")
    safe_model = raw_model if isinstance(raw_model, str) and len(raw_model) <= 80 \
        and re.fullmatch(r"[A-Za-z0-9._:/-]+", raw_model) else "custom"
    return {
        "clone": row.get("clone"),
        "fleet": row.get("fleet"),
        "origin": row.get("origin"),
        "stop": row.get("stop"),
        "tool_calls": row.get("tool_calls"),
        "in_tok": row.get("in_tok"),
        "out_tok": row.get("out_tok"),
        "usage_complete": row.get("usage_complete") is True,
        "model": safe_model,
        "role": (row.get("role") if isinstance(row.get("role"), str)
                 and len(str(row.get("role"))) <= 20 else ""),
        "band": (row.get("band") if isinstance(row.get("band"), str)
                 and len(str(row.get("band"))) <= 4 else ""),
        "tools": safe_tools,
        "task_digest": row.get("task_digest"),
        "lint": row.get("lint"),
        "failed": bool(row.get("stop") not in ("final", "", None)),
    }


def summary(limit: int = MAX_FLEETS) -> dict:
    """The fleet board payload: recent fleets with their clones, an
    aggregate and the honest coverage note. Fail-soft: an inactive or
    unreadable ledger answers the honest empty structure, never an error.
    Car G3: the board is TERMINAL history. An in-flight (`running`) row is
    restart-reconciliation evidence, not a result — it never renders as a
    clone card — and a run resolved to `interrupted` renders as one. One
    row per (fleet, clone): the newest row wins, so a late terminal row
    still supersedes an earlier interruption record."""
    rows = read_rows(limit=READ_MAX_ROWS)
    visible = [r for r in rows
               if str(r.get("state") or "") != "running"]
    fleets: list[dict] = []
    index: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()
    for row in visible:
        ident = str(row.get("fleet") or "")
        key = (ident, str(row.get("clone") or ""))
        if key in seen:
            continue
        seen.add(key)
        entry = index.get(ident)
        if entry is None:
            entry = {"id": ident, "origin": row.get("origin"),
                     "ts": row.get("ts"), "clone_total": row.get("clone_total"),
                     "clones": []}
            index[ident] = entry
            fleets.append(entry)
        entry["clones"].append(public_clone(row))
    fleets = fleets[:max(1, min(int(limit), MAX_FLEETS))]
    for item in fleets:
        expected = max((int(c.get("clone_total") or 0) for c in visible
                        if str(c.get("fleet") or "") == item["id"]), default=0)
        item["incomplete"] = bool(expected and len(item["clones"]) < expected)
        item["expected_clones"] = expected or len(item["clones"])
    clones = sum(len(f["clones"]) for f in fleets)
    tokens = 0
    known = False
    complete = True
    for f in fleets:
        for c in f["clones"]:
            if c.get("usage_complete") is not True:
                complete = False
            for key in ("in_tok", "out_tok"):
                if type(c.get(key)) is int:
                    tokens += c[key]
                    known = True
    failed = sum(1 for f in fleets for c in f["clones"] if c["failed"])
    interrupted = sum(1 for f in fleets for c in f["clones"]
                      if str(c.get("stop") or "") == "interrupted")
    return {
        "fleets": fleets,
        "count": len(fleets),
        "clones": clones,
        "failed": failed,
        "interrupted": interrupted,
        "clone_tokens": tokens if known and complete else None,
        "incomplete": any(f.get("incomplete") for f in fleets),
        "local_only": True,
        "coverage": ("some fleet rows are outside the bounded read window; "
                     "visible clone lists may be incomplete" if any(
                         f.get("incomplete") for f in fleets) else
                     "terminal records only: a run cut off by a restart is "
                     "recorded as interrupted at the next service start; a "
                     "fleet that never dispatched leaves no row"),
    }
