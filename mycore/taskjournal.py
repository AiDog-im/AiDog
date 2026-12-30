"""mycore.taskjournal — persistent task journal, background queue and webhooks.

One local store under ``<state>/journal/`` (0600 files, 0700 folders, atomic
temp+fsync+replace writes):

  tasks.json     persistent tasks with steps, lessons and status; monitor
                 definitions for webhook-driven work; bounded event log
  background.json  background jobs: queue caps (5 per owner, 10 per team),
                 activity timestamps, stuck classification (5 min warn,
                 20 min auto-check), one-time result delivery and restart
                 reconciliation

Design contracts:
  * Persistent across conversations/restarts: every call reads the store;
    completed results stay ``delivered: false`` until consumed once, and
    ``delivered: true`` is never delivered again.
  * Honest states: queued/working/waiting/stuck_warn/stuck_check/done/failed/
    stopped/interrupted are explicit; nothing pretends to run after restart.
  * Process tree stop refuses pid <= 1 and signals the process group first;
    the kill seam is injectable for tests.
  * Webhook monitor secrets are stored as sha256 digests and compared in
    constant time; payloads are bounded; unknown keys are refused.
  * Bounded: 200 tasks, 50 steps/task, 100 background jobs, 500 webhook
    events, 4000-char result text, 16 KiB webhook payload.

Stdlib only. English source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import signal
import tempfile
import threading
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "journal"
TASKS_FILE = "tasks.json"
BG_FILE = "background.json"

TASK_KINDS = ("task", "monitor", "scheduled", "project")
TASK_STATUSES = ("open", "doing", "done", "blocked", "stopped")
STEP_STATUSES = ("todo", "doing", "done")
BG_TERMINAL = ("done", "failed", "stopped", "interrupted")
STUCK_WARN_SEC = 300
STUCK_CHECK_SEC = 1200

PER_OWNER_CAP = 5
TEAM_CAP = 10

MAX_TASKS = 200
MAX_STEPS = 50
MAX_TITLE = 200
MAX_STEP_TEXT = 400
MAX_LESSONS = 50
MAX_LESSON_TEXT = 400
MAX_BG = 100
MAX_EVENTS = 500
MAX_PAYLOAD = 16384
MAX_RESULT = 4000
MAX_EVENT_READ = 100
MAX_JOURNAL_READ = 100
MAX_INJECT = 2000

_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

_LOCK = threading.RLock()


class JournalError(RuntimeError):
    """A journal/background operation failed. ``code`` is a stable word."""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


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


def _atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    _private(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_json(path: Path, default: dict) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return json.loads(json.dumps(default))
    if not isinstance(doc, dict):
        return json.loads(json.dumps(default))
    return doc


def _tasks_path(root: Path) -> Path:
    return _private(root) / TASKS_FILE


def _bg_path(root: Path) -> Path:
    return _private(root) / BG_FILE


def _load_tasks(root: Path) -> dict:
    doc = _load_json(_tasks_path(root),
                     {"version": 1, "tasks": {}, "monitors": {}, "events": []})
    if not isinstance(doc.get("tasks"), dict):
        doc["tasks"] = {}
    if not isinstance(doc.get("monitors"), dict):
        doc["monitors"] = {}
    if not isinstance(doc.get("events"), list):
        doc["events"] = []
    return doc


def _save_tasks(root: Path, doc: dict) -> None:
    tasks = doc.get("tasks") if isinstance(doc.get("tasks"), dict) else {}
    if len(tasks) > MAX_TASKS:
        order = sorted(tasks.values(),
                       key=lambda t: float(t.get("updated") or 0))
        for row in order[:len(tasks) - MAX_TASKS]:
            tasks.pop(row.get("id"), None)
    doc["tasks"] = tasks
    doc["events"] = list(doc.get("events") or [])[-MAX_EVENTS:]
    path = _tasks_path(root)
    _atomic_write(path, json.dumps(doc, ensure_ascii=True, sort_keys=True,
                                   indent=1).encode("utf-8"))


def _load_bg(root: Path) -> dict:
    doc = _load_json(_bg_path(root), {"version": 1, "jobs": {}})
    if not isinstance(doc.get("jobs"), dict):
        doc["jobs"] = {}
    return doc


def _save_bg(root: Path, doc: dict) -> None:
    jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
    if len(jobs) > MAX_BG:
        order = sorted(jobs.values(),
                       key=lambda j: float(j.get("finished")
                                           or j.get("created") or 0))
        for row in order[:len(jobs) - MAX_BG]:
            jobs.pop(row.get("id"), None)
    doc["jobs"] = jobs
    _atomic_write(_bg_path(root),
                  json.dumps(doc, ensure_ascii=True, sort_keys=True,
                             indent=1).encode("utf-8"))


def _new_id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:8]


def _clean_text(value, *, name: str, limit: int, required: bool = True) -> str:
    text = "" if value is None else str(value).strip()
    if required and not text:
        raise JournalError(f"{name} must not be empty", "bad_input")
    if len(text) > limit:
        raise JournalError(f"{name} too long (max {limit})", "too_large")
    return text


# ----------------------------------------------------------- task journal ---

def _normalize_steps(steps) -> list[dict]:
    if steps is None:
        return []
    if isinstance(steps, str):
        steps = [s for s in steps.splitlines() if s.strip()]
    if not isinstance(steps, (list, tuple)):
        raise JournalError("steps must be a list", "bad_steps")
    if len(steps) > MAX_STEPS:
        raise JournalError("too many steps", "bad_steps")
    out: list[dict] = []
    for item in steps:
        if isinstance(item, dict):
            text = _clean_text(item.get("text"), name="step", limit=MAX_STEP_TEXT)
            status = item.get("status") or "todo"
        else:
            text = _clean_text(item, name="step", limit=MAX_STEP_TEXT)
            status = "todo"
        if status not in STEP_STATUSES:
            raise JournalError("unknown step status", "bad_steps")
        out.append({"text": text, "status": status})
    return out


def create_task(title: str, *, kind: str = "task", steps=None,
                source: str = "owner", state: Path | str | None = None,
                repo: Path | None = None, now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    if kind not in TASK_KINDS:
        raise JournalError("unknown task kind", "bad_kind")
    clean_title = _clean_text(title, name="title", limit=MAX_TITLE)
    step_rows = _normalize_steps(steps)
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_tasks(root)
        task_id = _new_id("tj_")
        task = {"id": task_id, "title": clean_title, "kind": kind,
                "status": "open", "steps": step_rows, "lessons": [],
                "source": _clean_text(source, name="source", limit=60,
                                      required=False) or "owner",
                "created": now, "updated": now, "last_activity": now}
        doc["tasks"][task_id] = task
        _save_tasks(root, doc)
    return {"ok": True, "task": task}


def get_task(task_id: str, *, state: Path | str | None = None,
             repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    task = _load_tasks(root)["tasks"].get(str(task_id or ""))
    if not isinstance(task, dict):
        raise JournalError("task not found", "not_found")
    return task


def update_task(task_id: str, *, title: str | None = None,
                status: str | None = None, steps=None,
                add_step: str | None = None, add_lesson: str | None = None,
                touch: bool = True, state: Path | str | None = None,
                repo: Path | None = None, now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_tasks(root)
        task = doc["tasks"].get(str(task_id or ""))
        if not isinstance(task, dict):
            raise JournalError("task not found", "not_found")
        if title is not None:
            task["title"] = _clean_text(title, name="title", limit=MAX_TITLE)
        if status is not None:
            if status not in TASK_STATUSES:
                raise JournalError("unknown task status", "bad_status")
            task["status"] = status
        if steps is not None:
            task["steps"] = _normalize_steps(steps)
        if add_step is not None:
            rows = list(task.get("steps") or [])
            if len(rows) >= MAX_STEPS:
                raise JournalError("too many steps", "bad_steps")
            rows.append({"text": _clean_text(add_step, name="step",
                                             limit=MAX_STEP_TEXT),
                         "status": "todo"})
            task["steps"] = rows
        if add_lesson is not None:
            lessons = list(task.get("lessons") or [])
            if len(lessons) >= MAX_LESSONS:
                lessons = lessons[-(MAX_LESSONS - 1):]
            lessons.append(_clean_text(add_lesson, name="lesson",
                                       limit=MAX_LESSON_TEXT))
            task["lessons"] = lessons
        task["updated"] = now
        if touch:
            task["last_activity"] = now
        doc["tasks"][task_id] = task
        _save_tasks(root, doc)
    return {"ok": True, "task": task}


def set_step(task_id: str, index: int, status: str, *,
             state: Path | str | None = None, repo: Path | None = None,
             now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    if status not in STEP_STATUSES:
        raise JournalError("unknown step status", "bad_steps")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_tasks(root)
        task = doc["tasks"].get(str(task_id or ""))
        if not isinstance(task, dict):
            raise JournalError("task not found", "not_found")
        rows = task.get("steps") or []
        try:
            idx = int(index)
        except (TypeError, ValueError):
            raise JournalError("step index must be a number", "bad_steps")
        if idx < 0 or idx >= len(rows):
            raise JournalError("step index out of range", "bad_steps")
        rows[idx]["status"] = status
        task["steps"] = rows
        task["updated"] = now
        task["last_activity"] = now
        doc["tasks"][task_id] = task
        _save_tasks(root, doc)
    return {"ok": True, "task": task}


def journal(*, status: str | None = None, kind: str | None = None,
            limit: int = 50, state: Path | str | None = None,
            repo: Path | None = None) -> dict:
    if status is not None and status not in TASK_STATUSES:
        raise JournalError("unknown task status", "bad_status")
    if kind is not None and kind not in TASK_KINDS:
        raise JournalError("unknown task kind", "bad_kind")
    root = _state_dir(repo, state)
    tasks = list(_load_tasks(root)["tasks"].values())
    rows = [t for t in tasks
            if (status is None or t.get("status") == status)
            and (kind is None or t.get("kind") == kind)]
    rows.sort(key=lambda t: -float(t.get("updated") or 0))
    cap = max(1, min(int(limit or 50), MAX_JOURNAL_READ))
    out = []
    for task in rows[:cap]:
        steps = task.get("steps") or []
        done = sum(1 for s in steps if s.get("status") == "done")
        out.append({**task, "progress": {"total": len(steps), "done": done}})
    return {"tasks": out, "count": len(rows), "truncated": len(rows) > cap}


def todo_progress(task_id: str | None = None, *,
                  state: Path | str | None = None,
                  repo: Path | None = None) -> dict:
    """Todo progress bar data for one task or all active tasks."""
    root = _state_dir(repo, state)
    doc = _load_tasks(root)
    if task_id is not None:
        task = doc["tasks"].get(str(task_id))
        if not isinstance(task, dict):
            raise JournalError("task not found", "not_found")
        rows = [task]
    else:
        rows = [t for t in doc["tasks"].values()
                if t.get("status") in ("open", "doing", "blocked")]
    total = 0
    done = 0
    for task in rows:
        for step in task.get("steps") or []:
            total += 1
            if step.get("status") == "done":
                done += 1
    width = 10
    filled = int(round(done * width / total)) if total else 0
    bar = "[" + "#" * filled + "-" * (width - filled) + "]"
    percent = int(round(done * 100 / total)) if total else 0
    label = f"todo {done}/{total}"
    return {"done": done, "total": total, "percent": percent, "bar": bar,
            "text": f"{bar} {label}", "tasks": len(rows),
            "task_id": task_id or ""}


def render_injection(max_chars: int = 1200, *,
                     state: Path | str | None = None,
                     repo: Path | None = None,
                     now: float | None = None) -> str:
    """Compact task + background summary for prompt injection."""
    cap = max(120, min(int(max_chars or 1200), MAX_INJECT))
    root = _state_dir(repo, state)
    doc = _load_tasks(root)
    active = [t for t in doc["tasks"].values()
              if t.get("status") in ("open", "doing", "blocked")]
    active.sort(key=lambda t: -float(t.get("updated") or 0))
    lines = []
    if active:
        lines.append(f"# Active tasks ({len(active)})")
        for task in active[:8]:
            prog = todo_progress(task.get("id"), state=state, repo=repo)
            step = ""
            for row in task.get("steps") or []:
                if row.get("status") != "done":
                    step = row.get("text", "")[:60]
                    break
            line = f"- [{task.get('status')}] {task.get('title')} ({prog['text']})"
            if step:
                line += f" next: {step}"
            lines.append(line)
    bg = background_view(state=state, repo=repo, now=now)["jobs"]
    live = [j for j in bg if j.get("state") in
            ("queued", "working", "waiting", "stuck_warn", "stuck_check")]
    if live:
        lines.append(f"# Background ({len(live)})")
        for job in live[:8]:
            lines.append(f"- {job.get('id')} [{job.get('state')}] {job.get('label')}")
    if not lines:
        return ""
    text = "\n".join(lines)
    if len(text) > cap:
        text = text[:cap - 18].rstrip() + "\n... [truncated]"
    return text


# ------------------------------------------------------ background jobs -----

def _job_counts(jobs: dict) -> tuple[dict, int]:
    per_owner: dict = {}
    total = 0
    for job in jobs.values():
        if job.get("state") in ("running", "waiting"):
            owner = str(job.get("owner") or "main")
            per_owner[owner] = per_owner.get(owner, 0) + 1
            total += 1
    return per_owner, total


def enqueue(label: str, *, task_id: str = "", owner: str = "main",
            state: Path | str | None = None, repo: Path | None = None,
            now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    clean = _clean_text(label, name="label", limit=MAX_TITLE)
    owner_name = _clean_text(owner, name="owner", limit=40,
                             required=False) or "main"
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_bg(root)
        job_id = _new_id("bg_")
        job = {"id": job_id, "label": clean, "task_id": str(task_id or ""),
               "owner": owner_name, "state": "queued", "pid": None,
               "created": now, "started": None, "finished": None,
               "last_activity": now, "result_text": "", "result_digest": "",
               "error": "", "delivered": False}
        doc["jobs"][job_id] = job
        _save_bg(root, doc)
        per_owner, total = _job_counts(doc["jobs"])
    queued_ahead = sum(1 for j in doc["jobs"].values()
                       if j.get("state") == "queued"
                       and float(j.get("created") or 0) < now)
    return {"ok": True, "job": job, "queue_position": queued_ahead + 1,
            "owner_active": per_owner.get(owner_name, 0),
            "team_active": total,
            "caps": {"per_owner": PER_OWNER_CAP, "team": TEAM_CAP}}


def promote_next(*, state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None,
                 owner_caps: dict | None = None) -> dict:
    """Start queued jobs while owner (5, or a per-owner override such as an
    employee's concurrency limit) and team (10) caps allow."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    started: list[str] = []
    overrides = owner_caps if isinstance(owner_caps, dict) else {}
    with _LOCK:
        doc = _load_bg(root)
        per_owner, total = _job_counts(doc["jobs"])
        queued = sorted([j for j in doc["jobs"].values()
                         if j.get("state") == "queued"],
                        key=lambda j: float(j.get("created") or 0))
        for job in queued:
            owner = str(job.get("owner") or "main")
            cap = PER_OWNER_CAP
            if owner in overrides:
                try:
                    cap = max(1, min(TEAM_CAP, int(overrides[owner])))
                except (TypeError, ValueError):
                    cap = PER_OWNER_CAP
            if per_owner.get(owner, 0) >= cap:
                continue
            if total >= TEAM_CAP:
                continue
            job["state"] = "running"
            job["started"] = now
            job["last_activity"] = now
            per_owner[owner] = per_owner.get(owner, 0) + 1
            total += 1
            started.append(job["id"])
        if started:
            _save_bg(root, doc)
        waiting = sum(1 for j in doc["jobs"].values()
                      if j.get("state") == "queued")
    return {"ok": True, "started": started, "queued": waiting,
            "caps": {"per_owner": PER_OWNER_CAP, "team": TEAM_CAP}}


def start_job(job_id: str, *, pid: int | None = None,
              state: Path | str | None = None, repo: Path | None = None,
              now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_bg(root)
        job = doc["jobs"].get(str(job_id or ""))
        if not isinstance(job, dict):
            raise JournalError("job not found", "not_found")
        if job.get("state") in BG_TERMINAL:
            raise JournalError("job already finished", "bad_state")
        job["state"] = "running"
        job["started"] = job.get("started") or now
        job["last_activity"] = now
        if pid is not None:
            job["pid"] = int(pid)
        _save_bg(root, doc)
    return {"ok": True, "job": job}


def touch_job(job_id: str, *, state: Path | str | None = None,
              repo: Path | None = None, now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_bg(root)
        job = doc["jobs"].get(str(job_id or ""))
        if not isinstance(job, dict):
            raise JournalError("job not found", "not_found")
        job["last_activity"] = now
        if job.get("state") == "queued":
            job["state"] = "waiting"
        _save_bg(root, doc)
    return {"ok": True, "job": job}


def wait_job(job_id: str, *, state: Path | str | None = None,
             repo: Path | None = None, now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_bg(root)
        job = doc["jobs"].get(str(job_id or ""))
        if not isinstance(job, dict):
            raise JournalError("job not found", "not_found")
        if job.get("state") in BG_TERMINAL:
            raise JournalError("job already finished", "bad_state")
        job["state"] = "waiting"
        job["last_activity"] = now
        _save_bg(root, doc)
    return {"ok": True, "job": job}


def finish_job(job_id: str, *, result: str = "", ok: bool = True,
               state: Path | str | None = None, repo: Path | None = None,
               now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    text = str(result or "")[:MAX_RESULT]
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_bg(root)
        job = doc["jobs"].get(str(job_id or ""))
        if not isinstance(job, dict):
            raise JournalError("job not found", "not_found")
        if job.get("state") in BG_TERMINAL:
            return {"ok": True, "job": job, "duplicate": True}
        job["state"] = "done" if ok else "failed"
        job["result_text"] = text
        job["result_digest"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        job["error"] = "" if ok else text[:400]
        job["finished"] = now
        job["last_activity"] = now
        job["delivered"] = False
        _save_bg(root, doc)
    return {"ok": True, "job": job, "duplicate": False}


def stop_job(job_id: str, *, reason: str = "stopped",
             state: Path | str | None = None, repo: Path | None = None,
             now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_bg(root)
        job = doc["jobs"].get(str(job_id or ""))
        if not isinstance(job, dict):
            raise JournalError("job not found", "not_found")
        if job.get("state") in BG_TERMINAL:
            raise JournalError("job already finished", "bad_state")
        job["state"] = "stopped"
        job["error"] = str(reason or "stopped")[:200]
        job["finished"] = now
        job["last_activity"] = now
        job["delivered"] = True
        _save_bg(root, doc)
    return {"ok": True, "job": job}


def classify(job: dict, now: float) -> str:
    state = job.get("state")
    if state in BG_TERMINAL or state == "queued":
        return str(state)
    stamp = float(job.get("last_activity") or job.get("started")
                  or job.get("created") or 0)
    idle = max(0.0, float(now) - stamp)
    if idle >= STUCK_CHECK_SEC:
        return "stuck_check"
    if idle >= STUCK_WARN_SEC:
        return "stuck_warn"
    return "working" if state == "running" else "waiting"


def background_view(*, state: Path | str | None = None,
                    repo: Path | None = None,
                    now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    doc = _load_bg(root)
    rows = []
    for job in doc["jobs"].values():
        computed = classify(job, now)
        stamp = float(job.get("last_activity") or 0)
        row = {**job, "state": computed,
               "idle_sec": int(max(0.0, now - stamp)) if stamp else 0,
               "needs_attention": computed in ("stuck_warn", "stuck_check")}
        rows.append(row)
    rows.sort(key=lambda j: -float(j.get("created") or 0))
    pending_done = sum(1 for j in rows
                       if j.get("state") in ("done", "failed")
                       and not j.get("delivered"))
    return {"jobs": rows, "pending_results": pending_done,
            "stuck": sum(1 for j in rows if j.get("needs_attention")),
            "caps": {"per_owner": PER_OWNER_CAP, "team": TEAM_CAP}}


def stuck_jobs(*, state: Path | str | None = None,
               repo: Path | None = None,
               now: float | None = None) -> dict:
    view = background_view(state=state, repo=repo, now=now)
    rows = [j for j in view["jobs"] if j.get("needs_attention")]
    return {"jobs": rows, "count": len(rows)}


def pending_results(*, task_id: str | None = None,
                    state: Path | str | None = None,
                    repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load_bg(root)
    rows = [j for j in doc["jobs"].values()
            if j.get("state") == "done" and not j.get("delivered")
            and (task_id is None or j.get("task_id") == task_id)]
    rows.sort(key=lambda j: float(j.get("finished") or 0))
    return {"results": rows, "count": len(rows)}


def take_results(*, task_id: str | None = None,
                 state: Path | str | None = None,
                 repo: Path | None = None, now: float | None = None) -> dict:
    """Return pending completed results once and mark them delivered."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    taken: list[dict] = []
    with _LOCK:
        doc = _load_bg(root)
        changed = False
        for job in doc["jobs"].values():
            if (job.get("state") == "done" and not job.get("delivered")
                    and (task_id is None or job.get("task_id") == task_id)):
                job["delivered"] = True
                job["delivered_at"] = now
                taken.append({**job})
                changed = True
        if changed:
            _save_bg(root, doc)
    taken.sort(key=lambda j: float(j.get("finished") or 0))
    return {"results": taken, "count": len(taken)}


def fuse_into_messages(messages: list[dict], *,
                       state: Path | str | None = None,
                       repo: Path | None = None,
                       now: float | None = None) -> dict:
    """Append one context note with pending background results (once)."""
    taken = take_results(state=state, repo=repo, now=now)
    if not taken["count"]:
        return {"appended": 0, "count": 0}
    lines = ["[Background results]"]
    for job in taken["results"]:
        lines.append(f"- {job.get('label')} ({job.get('id')}): "
                     f"{str(job.get('result_text') or '')[:600]}")
    messages.append({"role": "user", "content": "\n".join(lines)})
    return {"appended": 1, "count": taken["count"]}


def deliver_results(sender, *, state: Path | str | None = None,
                    repo: Path | None = None,
                    now: float | None = None) -> dict:
    """Send each pending result through ``sender(text)`` exactly once.

    A result is marked delivered only after the sender accepts it; a failed
    send leaves it pending for the next attempt."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    delivered = 0
    failed = 0
    with _LOCK:
        doc = _load_bg(root)
        changed = False
        for job in doc["jobs"].values():
            if job.get("state") != "done" or job.get("delivered"):
                continue
            text = str(job.get("result_text") or "")
            try:
                accepted = sender(text if text else str(job.get("label") or ""))
            except Exception:  # noqa: BLE001 — a failed send stays pending
                accepted = False
            if not accepted:
                failed += 1
                continue
            job["delivered"] = True
            job["delivered_at"] = now
            delivered += 1
            changed = True
        if changed:
            _save_bg(root, doc)
    return {"delivered": delivered, "failed": failed}


def reconcile_after_restart(*, state: Path | str | None = None,
                            repo: Path | None = None,
                            now: float | None = None) -> dict:
    """After a restart: running/waiting jobs are interrupted, never re-run;
    completed undelivered results stay queued for one-time delivery."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    interrupted: list[str] = []
    pending: list[str] = []
    with _LOCK:
        doc = _load_bg(root)
        changed = False
        for job in doc["jobs"].values():
            if job.get("state") in ("running", "waiting"):
                job["state"] = "interrupted"
                job["finished"] = now
                job["last_activity"] = now
                job["error"] = "interrupted by restart"
                job["delivered"] = True
                interrupted.append(job["id"])
                changed = True
            elif job.get("state") == "done" and not job.get("delivered"):
                pending.append(job["id"])
        if changed:
            _save_bg(root, doc)
    return {"interrupted": interrupted, "pending": pending}


def stop_process_tree(pid: int, *, kill_fn=None, pgid_fn=None,
                      state: Path | str | None = None,
                      repo: Path | None = None,
                      now: float | None = None) -> dict:
    """Terminate a process group (SIGTERM then SIGKILL); pid <= 1 refused."""
    try:
        target = int(pid)
    except (TypeError, ValueError):
        raise JournalError("pid must be a number", "bad_pid")
    if target <= 1:
        raise JournalError("refusing to signal pid <= 1", "bad_pid")
    signals: list[str] = []
    group = False
    if pgid_fn is not None:
        try:
            group = bool(pgid_fn(target))
        except OSError:
            group = False
    elif hasattr(os, "getpgid"):
        try:
            group = os.getpgid(target) == target
        except OSError:
            group = False

    def _send(sig) -> bool:
        if kill_fn is not None:
            try:
                kill_fn(target, sig, group)
                return True
            except ProcessLookupError:
                return False
        try:
            if group and hasattr(os, "killpg"):
                os.killpg(target, sig)
            else:
                os.kill(target, sig)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            raise JournalError("permission denied", "forbidden")

    sent_any = False
    try:
        alive = _send(signal.SIGTERM)
        signals.append("SIGTERM")
        sent_any = sent_any or alive
        if alive:
            alive = _send(signal.SIGKILL)
            signals.append("SIGKILL")
            sent_any = sent_any or alive
    except JournalError:
        raise
    except OSError as exc:
        raise JournalError(f"signal failed ({type(exc).__name__})", "io_error")
    return {"ok": True, "pid": target, "group": group, "signals": signals,
            "signaled": sent_any, "gone": not sent_any}


# ---------------------------------------------------- webhook monitors ------

def _secret_digest(secret: str) -> str:
    return hashlib.sha256(("aidog-hook:" + str(secret)).encode("utf-8")).hexdigest()


def create_monitor(key: str, title: str, *, secret: str = "",
                   steps=None, source: str = "owner",
                   state: Path | str | None = None,
                   repo: Path | None = None,
                   now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    clean_key = str(key or "").strip().lower()
    if not _KEY_RE.match(clean_key):
        raise JournalError("key must be [a-z0-9][a-z0-9_-]{0,39}", "bad_key")
    secret_text = str(secret or "")
    if len(secret_text) > 128:
        raise JournalError("secret too long", "bad_input")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_tasks(root)
        if clean_key in doc["monitors"]:
            raise JournalError("monitor key already exists", "duplicate")
        created = create_task(title, kind="monitor", steps=steps,
                              source=source, state=state, repo=repo, now=now)
        task = created["task"]
        doc = _load_tasks(root)
        task = doc["tasks"][task["id"]]
        task["monitor_key"] = clean_key
        doc["monitors"][clean_key] = {
            "key": clean_key, "task_id": task["id"],
            "secret_digest": _secret_digest(secret_text) if secret_text else "",
            "created": now}
        _save_tasks(root, doc)
    return {"ok": True, "task": task,
            "monitor": {"key": clean_key, "task_id": task["id"],
                        "secret_set": bool(secret_text)}}


def post_webhook(key: str, payload, *, token: str = "",
                 state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    clean_key = str(key or "").strip().lower()
    if not _KEY_RE.match(clean_key):
        raise JournalError("bad monitor key", "bad_key")
    if not isinstance(payload, (dict, list, str, int, float)) or isinstance(
            payload, bool):
        raise JournalError("payload must be JSON-shaped", "bad_payload")
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True)
    if len(raw.encode("utf-8")) > MAX_PAYLOAD:
        raise JournalError("payload too large", "too_large")
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_tasks(root)
        monitor = doc["monitors"].get(clean_key)
        if not isinstance(monitor, dict):
            raise JournalError("monitor not found", "not_found")
        want = str(monitor.get("secret_digest") or "")
        if want:
            got = _secret_digest(token or "") if token else ""
            if not got or not hmac.compare_digest(got, want):
                raise JournalError("webhook token rejected", "forbidden")
        event_id = _new_id("ev_")
        event = {"id": event_id, "key": clean_key, "ts": now,
                 "digest": digest, "size": len(raw.encode("utf-8")),
                 "payload": payload}
        doc["events"].append(event)
        doc["events"] = doc["events"][-MAX_EVENTS:]
        task = doc["tasks"].get(monitor.get("task_id"))
        if isinstance(task, dict):
            task["last_activity"] = now
            task["updated"] = now
            steps = list(task.get("steps") or [])
            if len(steps) < MAX_STEPS:
                steps.append({"text": f"webhook event {event_id} "
                                      f"({digest[:8]})", "status": "todo"})
                task["steps"] = steps
            task["events"] = int(task.get("events") or 0) + 1
            doc["tasks"][task["id"]] = task
        _save_tasks(root, doc)
    return {"ok": True, "event_id": event_id, "key": clean_key,
            "digest": digest, "task_id": monitor.get("task_id"),
            "matched": True}


def webhook_events(*, key: str | None = None, limit: int = 50,
                   include_payload: bool = True,
                   state: Path | str | None = None,
                   repo: Path | None = None) -> dict:
    if key is not None:
        clean_key = str(key).strip().lower()
        if not _KEY_RE.match(clean_key):
            raise JournalError("bad monitor key", "bad_key")
    root = _state_dir(repo, state)
    events = _load_tasks(root)["events"]
    rows = [e for e in events
            if isinstance(e, dict) and (key is None or e.get("key") == clean_key)]
    cap = max(1, min(int(limit or 50), MAX_EVENT_READ))
    rows = rows[-cap:]
    if not include_payload:
        rows = [{k: v for k, v in e.items() if k != "payload"} for e in rows]
    return {"events": rows, "count": len(rows),
            "truncated": len(rows) >= cap and len(events) > cap}


def monitors(*, state: Path | str | None = None,
             repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load_tasks(root)
    rows = []
    for key, monitor in doc["monitors"].items():
        task = doc["tasks"].get(monitor.get("task_id"))
        rows.append({"key": key, "task_id": monitor.get("task_id"),
                     "secret_set": bool(monitor.get("secret_digest")),
                     "created": monitor.get("created"),
                     "task": task if isinstance(task, dict) else None})
    return {"monitors": rows, "count": len(rows)}


# ------------------------------------------------------------- missions ----

def create_mission(kind: str, title: str, *, spec: str = "",
                   goal: str = "", category: str = "temporary",
                   steps=None, source: str = "owner",
                   state: Path | str | None = None,
                   repo: Path | None = None,
                   now: float | None = None) -> dict:
    """Create a scheduled/project mission task (monitor has its own door)."""
    if kind not in ("scheduled", "project"):
        raise JournalError("kind must be scheduled or project", "bad_kind")
    if category not in ("urgent", "temporary", "recent", "long_term"):
        raise JournalError("unknown wake category", "bad_category")
    extra: dict = {"category": category}
    if kind == "scheduled":
        from mycore import scheduler
        try:
            parsed = scheduler.parse_spec(spec)
        except Exception as exc:  # noqa: BLE001 — scheduler.SpecError
            raise JournalError(str(exc), "bad_spec")
        extra["spec"] = spec.strip()
        extra["schedule"] = parsed
    else:
        goal_text = _clean_text(goal, name="goal", limit=4000)
        extra["goal"] = goal_text
    created = create_task(title, kind=kind, steps=steps, source=source,
                          state=state, repo=repo, now=now)
    task_id = created["task"]["id"]
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_tasks(root)
        task = doc["tasks"].get(task_id)
        if isinstance(task, dict):
            task.update(extra)
            task["paused"] = False
            doc["tasks"][task_id] = task
            _save_tasks(root, doc)
    return {"ok": True, "task": task}


def mission_action(task_id: str, action: str, *,
                   state: Path | str | None = None,
                   repo: Path | None = None,
                   now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    if action not in ("pause", "resume", "complete", "stop"):
        raise JournalError("unknown mission action", "bad_action")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load_tasks(root)
        task = doc["tasks"].get(str(task_id or ""))
        if not isinstance(task, dict):
            raise JournalError("mission not found", "not_found")
        if action == "pause":
            task["paused"] = True
            task["status"] = "blocked"
        elif action == "resume":
            task["paused"] = False
            task["status"] = "doing"
        elif action == "complete":
            task["status"] = "done"
            task["paused"] = False
        else:
            task["status"] = "stopped"
            task["paused"] = False
        task["updated"] = now
        doc["tasks"][task_id] = task
        _save_tasks(root, doc)
    return {"ok": True, "task": task}


def missions(*, kind: str | None = None, active_only: bool = True,
             state: Path | str | None = None,
             repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    tasks = _load_tasks(root)["tasks"].values()
    rows = []
    for task in tasks:
        if task.get("kind") not in ("monitor", "scheduled", "project"):
            continue
        if kind is not None and task.get("kind") != kind:
            continue
        if active_only and task.get("status") in ("done", "stopped"):
            continue
        rows.append(task)
    rows.sort(key=lambda t: -float(t.get("updated") or 0))
    return {"missions": rows, "count": len(rows)}
