"""mycore.wake — self-wake reminders: specs, categories, missed 7-day review.

Persistent wake registry under ``<state>/wake/wakes.json`` (0600 atomic
writes). Schedule specs (Beijing time +08:00, same convention as scheduler):

  HH:MM[,HH:MM...]          daily at one or more times (also "daily ...")
  weekly mon[,wed] HH:MM    weekly on one or more weekdays
  every Nm | every Nh       interval (1..10080 minutes)
  hourly                    hourly interval (60 minutes)
  in Nm | +Nm | Nm          one-shot N minutes from creation

Wake categories: urgent / temporary / recent / long_term.

Missed reminders are never auto-fired beyond a short grace (120 s): an
occurrence older than grace but within 7 days becomes a pending missed row
for an explicit owner decision (``do`` or ``skip``); an occurrence older
than 7 days is dropped and reported. Every read/decision honors the owner
auth state: when ``AIDOG_OWNER_AUTH`` is truthy and the caller is not
authenticated, due lists, missed rows and decisions are blocked.

System-level trigger support: ``system_timer_text()`` renders a systemd user
timer/service or launchd plist invoking ``python3 -m mycore.wake --due`` so
the owner can run wakes from the OS timer instead of a poll loop.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "wake"
FILE_NAME = "wakes.json"
AUTH_ENV = "AIDOG_OWNER_AUTH"
AUTH_TRUTHY = ("1", "true", "yes", "on")

BEIJING = timezone(timedelta(hours=8), "+08:00")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CATEGORIES = ("urgent", "temporary", "recent", "long_term")
GRACE_SEC = 120
MISSED_WINDOW_SEC = 7 * 86400
MAX_WAKES = 200
MAX_MISSED = 300
MAX_TEXT = 2000
MAX_TIMES = 12

_TIME_RE = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_ONCE_RE = re.compile(r"(?:in\s+|\+\s*)?([0-9]+)\s*(m|h)$", re.I)
_INTERVAL_RE = re.compile(r"(?:every\s+)?([0-9]+)\s*(m|h)$", re.I)
_ID_RE = re.compile(r"^(wk|ms)_[0-9a-f]{8}$")

_LOCK = threading.RLock()


class WakeError(RuntimeError):
    """A wake operation failed. ``code`` is a stable word."""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


class AuthRequired(WakeError):
    def __init__(self):
        super().__init__("owner authentication required", "auth_required")


def auth_required(environ: dict | None = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(AUTH_ENV, "")).strip().lower() in AUTH_TRUTHY


def _state_dir(repo: Path | None = None,
               state: Path | str | None = None) -> Path:
    if state is not None:
        return Path(state) / DIR_NAME
    from lib import profile_paths as pp
    root = Path(repo) if repo is not None else REPO
    return Path(pp.state_dir(root)) / DIR_NAME


def _private(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _atomic_write(path: Path, data: bytes) -> None:
    _private(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load(root: Path) -> dict:
    path = _private(root) / FILE_NAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"version": 1, "wakes": {}, "missed": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("wakes"), dict):
        return {"version": 1, "wakes": {}, "missed": []}
    if not isinstance(doc.get("missed"), list):
        doc["missed"] = []
    return doc


def _save(root: Path, doc: dict) -> None:
    wakes = doc.get("wakes") if isinstance(doc.get("wakes"), dict) else {}
    if len(wakes) > MAX_WAKES:
        order = sorted(wakes.values(), key=lambda w: float(w.get("created") or 0))
        for row in order[:len(wakes) - MAX_WAKES]:
            wakes.pop(row.get("id"), None)
    doc["wakes"] = wakes
    doc["missed"] = list(doc.get("missed") or [])[-MAX_MISSED:]
    path = _private(root) / FILE_NAME
    _atomic_write(path, json.dumps(doc, ensure_ascii=True, sort_keys=True,
                                   indent=1).encode("utf-8"))


def _parse_times(text: str) -> list[str]:
    times: list[str] = []
    for part in str(text or "").split(","):
        token = part.strip()
        if not token:
            continue
        if not _TIME_RE.fullmatch(token):
            raise WakeError(f"bad time {token!r}: expected HH:MM", "bad_spec")
        if token not in times:
            times.append(token)
    if not times or len(times) > MAX_TIMES:
        raise WakeError("one to twelve HH:MM times are required", "bad_spec")
    return times


def parse_wake_spec(spec: str) -> dict:
    """Parse one wake spec into schedule fields (Beijing time)."""
    text = " ".join(str(spec or "").strip().split())
    if not text:
        raise WakeError("empty wake spec", "bad_spec")
    low = text.lower()
    if low in ("hourly", "every hour"):
        return {"type": "interval", "minutes": 60}
    if low.startswith("weekly "):
        rest = text[7:].strip().split()
        if len(rest) != 2:
            raise WakeError("usage: weekly mon,wed HH:MM", "bad_spec")
        wds = []
        for wd in rest[0].lower().split(","):
            token = wd.strip()
            if token not in WEEKDAYS:
                raise WakeError(f"bad weekday {token!r}", "bad_spec")
            if token not in wds:
                wds.append(token)
        if not wds:
            raise WakeError("at least one weekday is required", "bad_spec")
        return {"type": "weekly", "weekdays": wds,
                "times": _parse_times(rest[1])}
    if low.startswith("daily "):
        return {"type": "daily", "times": _parse_times(text[6:])}
    if low.startswith("everyday "):
        return {"type": "daily", "times": _parse_times(text[9:])}
    if low.startswith("every "):
        m = _INTERVAL_RE.fullmatch(text)
        if not m:
            raise WakeError("usage: every Nm | every Nh", "bad_spec")
        minutes = int(m.group(1)) * (60 if m.group(2).lower() == "h" else 1)
        if not 1 <= minutes <= 10080:
            raise WakeError("interval must be 1..10080 minutes", "bad_spec")
        return {"type": "interval", "minutes": minutes}
    m = _ONCE_RE.fullmatch(text)
    if m:
        minutes = int(m.group(1)) * (60 if m.group(2).lower() == "h" else 1)
        if not 1 <= minutes <= 10080:
            raise WakeError("relative minutes must be 1..10080", "bad_spec")
        return {"type": "once", "minutes": minutes}
    if re.fullmatch(r"[0-9]{2}:[0-9]{2}(?:,[0-9]{2}:[0-9]{2})*", text):
        return {"type": "daily", "times": _parse_times(text)}
    raise WakeError("unknown wake spec", "bad_spec")


def _epoch_at(time_text: str, day: datetime) -> float:
    hour, minute = (int(x) for x in time_text.split(":"))
    return day.replace(hour=hour, minute=minute, second=0,
                       microsecond=0).timestamp()


def _latest_occurrence(job: dict, now: float) -> float | None:
    """Latest scheduled occurrence <= now, or None."""
    sched = job.get("schedule") or {}
    typ = sched.get("type")
    if typ == "once":
        at = job.get("at")
        at = float(sched.get("at") or 0) if at is None else float(at)
        return at if at and at <= now else None
    if typ == "interval":
        try:
            minutes = int(sched.get("minutes"))
        except (TypeError, ValueError):
            return None
        if minutes <= 0:
            return None
        step = minutes * 60
        base = float(job.get("last_fired") or job.get("created") or 0)
        if base <= 0 or now < base + step:
            return None
        windows = int((now - base) // step)
        return base + windows * step if windows >= 1 else None
    local_now = datetime.fromtimestamp(now, BEIJING)
    if typ in ("daily", "weekly"):
        times = sched.get("times") or []
        weekdays = sched.get("weekdays")
        for back in range(0, 8):
            day = local_now - timedelta(days=back)
            if weekdays is not None:
                if WEEKDAYS[day.weekday()] not in weekdays:
                    continue
            for t in sorted(times, reverse=True):
                try:
                    occ = _epoch_at(t, day)
                except ValueError:
                    continue
                if occ <= now:
                    return occ
        return None
    return None


def _next_occurrence(job: dict, now: float) -> float | None:
    if job.get("done"):
        return None
    sched = job.get("schedule") or {}
    typ = sched.get("type")
    if typ == "once":
        at = float(sched.get("at") or 0)
        return at if at > now else None
    if typ == "interval":
        minutes = int(sched.get("minutes") or 0)
        if minutes <= 0:
            return None
        base = float(job.get("last_fired") or job.get("created") or now)
        step = minutes * 60
        if base + step > now:
            return base + step
        windows = int((now - base) // step) + 1
        return base + windows * step
    local_now = datetime.fromtimestamp(now, BEIJING)
    times = sched.get("times") or []
    weekdays = sched.get("weekdays")
    for ahead in range(0, 15):
        day = local_now + timedelta(days=ahead)
        if weekdays is not None and WEEKDAYS[day.weekday()] not in weekdays:
            continue
        for t in sorted(times):
            try:
                occ = _epoch_at(t, day)
            except ValueError:
                continue
            if occ > now:
                return occ
    return None


def create_wake(text: str, spec: str, *, category: str = "temporary",
                now: float | None = None, state: Path | str | None = None,
                repo: Path | None = None) -> dict:
    now = float(now if now is not None else time.time())
    body = str(text or "").strip()
    if not body or len(body) > MAX_TEXT:
        raise WakeError("text must be 1..2000 characters", "bad_input")
    if category not in CATEGORIES:
        raise WakeError("unknown wake category", "bad_category")
    sched = parse_wake_spec(spec)
    if sched.get("type") == "once":
        sched = {**sched, "at": now + int(sched["minutes"]) * 60}
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        wake_id = "wk_" + uuid.uuid4().hex[:8]
        job = {"id": wake_id, "text": body, "category": category,
               "spec": str(spec).strip(), "schedule": sched,
               "created": now, "last_fired": None, "done": False,
               "paused": False, "fired_count": 0}
        doc["wakes"][wake_id] = job
        _save(root, doc)
    return {"ok": True, "wake": job,
            "next": _next_occurrence(job, now)}


def list_wakes(*, include_done: bool = False,
               category: str | None = None,
               state: Path | str | None = None,
               repo: Path | None = None) -> dict:
    if category is not None and category not in CATEGORIES:
        raise WakeError("unknown wake category", "bad_category")
    root = _state_dir(repo, state)
    rows = [w for w in _load(root)["wakes"].values()
            if (include_done or not w.get("done"))
            and (category is None or w.get("category") == category)]
    rows.sort(key=lambda w: float(w.get("created") or 0))
    return {"wakes": rows, "count": len(rows),
            "categories": list(CATEGORIES)}


def update_wake(wake_id: str, action: str, *,
                state: Path | str | None = None, repo: Path | None = None,
                now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    if action not in ("pause", "resume", "done", "delete"):
        raise WakeError("unknown wake action", "bad_action")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        job = doc["wakes"].get(str(wake_id or ""))
        if not isinstance(job, dict):
            raise WakeError("wake not found", "not_found")
        if action == "delete":
            doc["wakes"].pop(wake_id, None)
            _save(root, doc)
            return {"ok": True, "id": wake_id, "deleted": True}
        if action == "pause":
            job["paused"] = True
        elif action == "resume":
            job["paused"] = False
        else:
            job["done"] = True
        job["updated"] = now
        doc["wakes"][wake_id] = job
        _save(root, doc)
    return {"ok": True, "wake": job}


def _add_missed(root: Path, doc: dict, job: dict, occurrence: float,
                now: float) -> dict:
    mid = "ms_" + hashlib.sha1(
        (job["id"] + str(occurrence)).encode("utf-8")).hexdigest()[:8]
    row = {"id": mid, "wake_id": job["id"], "text": job.get("text", ""),
           "category": job.get("category", "temporary"),
           "occurrence": occurrence, "detected": now, "status": "pending"}
    existing = [m for m in doc["missed"] if m.get("id") == mid]
    if not existing:
        doc["missed"].append(row)
    return row


def scan(now: float | None = None, *, authenticated: bool = False,
         state: Path | str | None = None,
         repo: Path | None = None) -> dict:
    """Evaluate wakes at ``now``.

    Occurrences within GRACE_SEC are returned as ``due`` (left unfired until
    ``fire``); older occurrences within 7 days become pending missed rows
    (window consumed); occurrences older than 7 days are dropped and counted.
    When the owner auth switch is on, an unauthenticated call is blocked."""
    now = float(now if now is not None else time.time())
    if auth_required() and not authenticated:
        return {"due": [], "missed": [], "dropped": 0, "blocked": True,
                "auth_required": True}
    root = _state_dir(repo, state)
    due: list[dict] = []
    missed_new: list[dict] = []
    dropped = 0
    with _LOCK:
        doc = _load(root)
        changed = False
        for job in doc["wakes"].values():
            if job.get("done") or job.get("paused"):
                continue
            occ = _latest_occurrence(job, now)
            if occ is None:
                continue
            last = job.get("last_fired")
            if last is not None and occ <= float(last):
                continue
            late = now - occ
            if late <= GRACE_SEC:
                due.append({"id": job["id"], "text": job.get("text", ""),
                            "category": job.get("category", "temporary"),
                            "occurrence": occ, "late_sec": int(late),
                            "spec": job.get("spec", "")})
                continue
            # consume the window so it is reported once
            job["last_fired"] = occ
            changed = True
            if late <= MISSED_WINDOW_SEC:
                present = {m.get("id") for m in doc["missed"]}
                row = _add_missed(root, doc, job, occ, now)
                if row["id"] not in present:
                    missed_new.append(row)
                if (job.get("schedule") or {}).get("type") == "once":
                    job["done"] = True
            else:
                dropped += 1
                if (job.get("schedule") or {}).get("type") == "once":
                    job["done"] = True
        if changed:
            _save(root, doc)
    return {"due": due, "missed": missed_new, "dropped": dropped,
            "blocked": False, "auth_required": auth_required()}


def fire(wake_id: str, *, now: float | None = None,
         sender=None, authenticated: bool = False,
         state: Path | str | None = None,
         repo: Path | None = None) -> dict:
    """Mark a due wake fired; when ``sender`` is given it must accept the
    text before the window is consumed (a failed push stays due)."""
    now = float(now if now is not None else time.time())
    if auth_required() and not authenticated:
        raise AuthRequired()
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        job = doc["wakes"].get(str(wake_id or ""))
        if not isinstance(job, dict):
            raise WakeError("wake not found", "not_found")
        occ = _latest_occurrence(job, now)
        if occ is None or job.get("done") or job.get("paused"):
            raise WakeError("wake is not due", "not_due")
        if sender is not None:
            try:
                accepted = bool(sender(job.get("text", "")))
            except Exception:  # noqa: BLE001 — failed push stays pending
                accepted = False
            if not accepted:
                return {"ok": False, "sent": False, "wake": job,
                        "fired": False}
        job["last_fired"] = now
        job["fired_count"] = int(job.get("fired_count") or 0) + 1
        job["updated"] = now
        if (job.get("schedule") or {}).get("type") == "once":
            job["done"] = True
        doc["wakes"][wake_id] = job
        _save(root, doc)
    return {"ok": True, "sent": sender is not None, "fired": True,
            "wake": job, "occurrence": occ}


def push_due(sender, now: float | None = None, *,
             authenticated: bool = False,
             state: Path | str | None = None,
             repo: Path | None = None) -> dict:
    """Scan and push each due wake through ``sender`` once."""
    now = float(now if now is not None else time.time())
    scanned = scan(now, authenticated=authenticated, state=state, repo=repo)
    if scanned.get("blocked"):
        return {"sent": 0, "failed": 0, "blocked": True,
                "auth_required": True, "due": 0}
    sent = 0
    failed = 0
    for item in scanned["due"]:
        res = fire(item["id"], now=now, sender=sender,
                   authenticated=authenticated, state=state, repo=repo)
        if res.get("fired") and res.get("sent"):
            sent += 1
        else:
            failed += 1
    return {"sent": sent, "failed": failed, "blocked": False,
            "due": len(scanned["due"]), "missed_new": len(scanned["missed"])}


def missed_list(*, authenticated: bool = False,
                state: Path | str | None = None,
                repo: Path | None = None) -> dict:
    if auth_required() and not authenticated:
        return {"missed": [], "count": 0, "blocked": True,
                "auth_required": True}
    root = _state_dir(repo, state)
    rows = [m for m in _load(root)["missed"]
            if m.get("status") == "pending"]
    rows.sort(key=lambda m: float(m.get("occurrence") or 0))
    return {"missed": rows, "count": len(rows), "blocked": False,
            "auth_required": auth_required()}


def decide(missed_id: str, choice: str, *,
           authenticated: bool = False,
           state: Path | str | None = None,
           repo: Path | None = None,
           now: float | None = None) -> dict:
    """Owner decision on a missed wake: ``do`` (execute) or ``skip``."""
    now = float(now if now is not None else time.time())
    if auth_required() and not authenticated:
        raise AuthRequired()
    if choice not in ("do", "skip"):
        raise WakeError("choice must be do or skip", "bad_choice")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        hit = None
        for row in doc["missed"]:
            if row.get("id") == missed_id and row.get("status") == "pending":
                hit = row
                break
        if hit is None:
            raise WakeError("missed wake not found", "not_found")
        hit["status"] = "done" if choice == "do" else "skipped"
        hit["decided"] = now
        _save(root, doc)
    return {"ok": True, "id": missed_id, "choice": choice,
            "execute": choice == "do", "text": hit.get("text", ""),
            "category": hit.get("category", "temporary"),
            "wake_id": hit.get("wake_id", "")}


def next_wake(now: float | None = None, *, state: Path | str | None = None,
              repo: Path | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    rows = []
    for job in _load(root)["wakes"].values():
        if job.get("done") or job.get("paused"):
            continue
        nxt = _next_occurrence(job, now)
        if nxt is not None:
            rows.append({"id": job["id"], "text": job.get("text", ""),
                         "category": job.get("category"), "next": nxt,
                         "in_sec": max(0.0, nxt - now)})
    rows.sort(key=lambda r: r["next"])
    return {"next": rows[0] if rows else None, "count": len(rows)}


def system_timer_text(kind: str = "systemd", *, python: str = "python3",
                      repo: Path | None = None,
                      workdir: str | None = None) -> str:
    """Text of an OS-level timer invoking ``python3 -m mycore.wake --due``."""
    root = str(Path(repo) if repo is not None else REPO)
    cwd = workdir or root
    if kind == "systemd":
        return ("[Unit]\nDescription=AiDog self-wake tick\n\n"
                "[Service]\nType=oneshot\n"
                f"WorkingDirectory={cwd}\n"
                f"ExecStart={python} -m mycore.wake --due --json\n\n"
                "[Install]\nWantedBy=default.target\n---\n"
                "[Unit]\nDescription=AiDog self-wake timer\n\n"
                "[Timer]\nOnCalendar=*:0/1\nPersistent=true\n\n"
                "[Install]\nWantedBy=timers.target\n")
    if kind == "launchd":
        return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
                "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
                "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
                "<plist version=\"1.0\"><dict>"
                "<key>Label</key><string>im.aidog.wake</string>"
                "<key>ProgramArguments</key><array>"
                f"<string>{python}</string><string>-m</string>"
                "<string>mycore.wake</string><string>--due</string>"
                "<string>--json</string></array>"
                f"<key>WorkingDirectory</key><string>{cwd}</string>"
                "<key>StartInterval</key><integer>60</integer>"
                "</dict></plist>\n")
    raise WakeError("kind must be systemd or launchd", "bad_kind")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mycore.wake")
    parser.add_argument("--due", action="store_true",
                        help="scan, report due/missed and exit")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--authenticated", action="store_true")
    args = parser.parse_args(argv)
    if args.due:
        res = scan(authenticated=args.authenticated)
        if args.json:
            print(json.dumps(res, ensure_ascii=True, sort_keys=True))
        else:
            print(f"due={len(res['due'])} missed={len(res['missed'])} "
                  f"dropped={res['dropped']} blocked={res['blocked']}")
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
