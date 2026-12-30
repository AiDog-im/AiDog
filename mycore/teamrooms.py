"""Employee team rooms (SSOT Phase C E-SKY-7).

Named employees carry role, skills, tools, optional model, temperature and
thinking depth. A room invites 2+ members (or external agents) with a hard
member/turn/message cap; messages are bounded and a room closes only with an
explicit final delivery from the coordinator — a failed or unfinished room
reports needs_owner/failed, never a faked result. State lives in one 0600
file `state/teamrooms.json`, bounded and atomically replaced. English source.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

MAX_EMPLOYEES = 25
MAX_CUSTOM_ROLES = 20
MAX_SKILLS = 5
MAX_MCP = 3
MAX_PERSONA = 2000
MAX_CHAT = 50
MAX_MEMORIES = 50
MAX_ROOMS = 8
MAX_MEMBERS = 8
MAX_TURNS = 24
MAX_MESSAGES = 200
MAX_TEXT = 4000
DEPTHS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
STATUSES = ("idle", "working", "waiting", "stuck", "failed")
ID_RE = re.compile(r"^(emp|room|ext|role)_[0-9a-f]{8,16}$")
FILE = "teamrooms.json"

DEFAULT_ROLES = (
    {"id": "scout", "name": "Scout", "summary": "find sources and facts",
     "builtin": True},
    {"id": "analyst", "name": "Analyst", "summary": "compare and conclude",
     "builtin": True},
    {"id": "executor", "name": "Executor", "summary": "do the work and edit",
     "builtin": True},
    {"id": "reviewer", "name": "Reviewer", "summary": "check work before merge",
     "builtin": True},
    {"id": "monitor", "name": "Monitor", "summary": "watch events and schedules",
     "builtin": True},
)


class TeamError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _path(state_dir=None) -> Path:
    if state_dir is not None:
        base = Path(state_dir)
    else:
        from lib import profile_paths as pp
        base = pp.state_dir(Path(__file__).resolve().parent.parent)
    return base / "teamrooms" / FILE


def _load(state_dir=None) -> dict:
    try:
        doc = json.loads(_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("employees", [])
    doc.setdefault("rooms", [])
    doc.setdefault("roles", [])
    doc.setdefault("chats", {})
    doc.setdefault("memories", {})
    doc.setdefault("forwarded", [])
    return doc


def _save(doc: dict, state_dir=None) -> None:
    path = _path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _text(value, limit: int, code: str, *, allow_empty=False) -> str:
    s = str(value or "").strip()
    if not s:
        if allow_empty:
            return ""
        raise TeamError(code)
    if len(s) > limit:
        raise TeamError(code)
    return s


def _tags(value, max_n: int) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise TeamError("bad_list")
    out = []
    for item in value:
        s = str(item or "").strip()
        if not s or len(s) > 60:
            raise TeamError("bad_list")
        if s not in out:
            out.append(s)
        if len(out) > max_n:
            raise TeamError("bad_list")
    return out


def _float_temp(value) -> float:
    if isinstance(value, bool):
        raise TeamError("bad_temperature")
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise TeamError("bad_temperature") from None
    if not (0.0 <= v <= 2.0):
        raise TeamError("bad_temperature")
    return round(v, 2)


def _employee(doc: dict, emp_id: str) -> dict:
    for row in doc.get("employees", []):
        if row.get("id") == emp_id:
            return row
    raise TeamError("unknown_employee")


def _room(doc: dict, room_id: str) -> dict:
    for row in doc.get("rooms", []):
        if row.get("id") == room_id:
            return row
    raise TeamError("unknown_room")


def _emp_status(doc: dict, emp_id: str, state_dir=None, now=None) -> str:
    job_states: list[str] = []
    try:
        from mycore import taskjournal as tj
        view = tj.background_view(state=state_dir, now=now)
        for job in view.get("jobs", []):
            if str(job.get("owner") or "") == str(emp_id):
                job_states.append(str(job.get("state") or ""))
    except Exception:  # noqa: BLE001 — status read degrades to room state
        job_states = []
    if "failed" in job_states:
        return "failed"
    if "stuck_warn" in job_states or "stuck_check" in job_states:
        return "stuck"
    if "working" in job_states:
        return "working"
    if "waiting" in job_states:
        return "waiting"
    for room in doc.get("rooms", []):
        if room.get("status") == "open" and any(
                m.get("id") == emp_id and m.get("kind") == "employee"
                for m in room.get("members", [])):
            return "working"
    return "idle"


def _roles_all(doc: dict) -> list[dict]:
    return [dict(r) for r in DEFAULT_ROLES] + [
        dict(r) for r in doc.get("roles", []) if isinstance(r, dict)]


def list_roles(state_dir=None) -> dict:
    doc = _load(state_dir)
    rows = _roles_all(doc)
    return {"ok": True, "roles": rows, "default_count": len(DEFAULT_ROLES),
            "custom_count": len(doc.get("roles", [])),
            "max_custom": MAX_CUSTOM_ROLES}


def add_role(name, *, summary="", persona="", state_dir=None,
             now=None) -> dict:
    doc = _load(state_dir)
    if len(doc.get("roles", [])) >= MAX_CUSTOM_ROLES:
        raise TeamError("too_many_roles")
    clean = _text(name, 40, "bad_role_name")
    for row in _roles_all(doc):
        if str(row.get("name", "")).casefold() == clean.casefold():
            raise TeamError("role_exists")
    row = {"id": "role_" + secrets.token_hex(4), "name": clean,
           "summary": str(summary or "").strip()[:200],
           "persona": str(persona or "").strip()[:MAX_PERSONA],
           "builtin": False,
           "created_at": round(float(now if now is not None else time.time()), 3)}
    doc["roles"].append(row)
    _save(doc, state_dir)
    return {"ok": True, "role": row}


def remove_role(role_id: str, state_dir=None) -> dict:
    doc = _load(state_dir)
    found = None
    rest = []
    for row in doc.get("roles", []):
        if row.get("id") == role_id:
            found = row
        else:
            rest.append(row)
    if found is None:
        raise TeamError("unknown_role")
    if any(e.get("role_id") == role_id for e in doc.get("employees", [])):
        raise TeamError("role_in_use")
    doc["roles"] = rest
    _save(doc, state_dir)
    return {"ok": True, "removed": role_id}


def list_employees(state_dir=None, now=None) -> dict:
    doc = _load(state_dir)
    rows = []
    for e in doc["employees"]:
        rows.append({**e, "status": _emp_status(doc, e.get("id", ""),
                                                state_dir, now)})
    return {"ok": True, "employees": rows}


def _check_bool(value, code: str) -> bool:
    if not isinstance(value, bool):
        raise TeamError(code)
    return value


def _concurrency(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TeamError("bad_concurrency")
    if not 1 <= value <= 10:
        raise TeamError("bad_concurrency")
    return value


def _role_by_id(doc: dict, role_id: str) -> dict | None:
    for row in _roles_all(doc):
        if row.get("id") == role_id:
            return row
    return None


def add_employee(name, role="assistant", *, skills=None, tools=None,
                 model=None, temperature=0.7, thinking_depth="medium",
                 persona="", avatar="", concurrency=5, run_commands=False,
                 mcp=None, role_id="", state_dir=None, now=None) -> dict:
    doc = _load(state_dir)
    if len(doc["employees"]) >= MAX_EMPLOYEES:
        raise TeamError("too_many_employees")
    rid = str(role_id or "").strip()
    if rid and _role_by_id(doc, rid) is None:
        raise TeamError("unknown_role")
    if not isinstance(run_commands, bool):
        raise TeamError("bad_flag")
    if str(persona or "") and len(str(persona)) > MAX_PERSONA:
        raise TeamError("bad_persona")
    if str(avatar or "") and len(str(avatar)) > 200:
        raise TeamError("bad_avatar")
    emp = {
        "id": "emp_" + secrets.token_hex(4),
        "name": _text(name, 40, "bad_name"),
        "role": _text(role or "assistant", 80, "bad_role"),
        "role_id": rid,
        "skills": _tags(skills, MAX_SKILLS),
        "tools": _tags(tools, 20),
        "mcp": _tags(mcp, MAX_MCP),
        "model": str(model or "").strip()[:120],
        "temperature": _float_temp(temperature),
        "thinking_depth": str(thinking_depth or "medium").strip().lower(),
        "persona": str(persona or "").strip()[:MAX_PERSONA],
        "avatar": str(avatar or "").strip()[:200],
        "concurrency": _concurrency(concurrency),
        "run_commands": run_commands,
        "created_at": round(float(now if now is not None else time.time()), 3),
    }
    if emp["thinking_depth"] not in DEPTHS:
        raise TeamError("bad_thinking_depth")
    doc["employees"].append(emp)
    _save(doc, state_dir)
    return {"ok": True, "employee": {**emp, "status": "idle"}}


def update_employee(emp_id: str, patch: dict, state_dir=None) -> dict:
    if not isinstance(patch, dict):
        raise TeamError("bad_patch")
    doc = _load(state_dir)
    row = _employee(doc, str(emp_id or ""))
    allowed = {"name", "role", "skills", "tools", "model",
               "temperature", "thinking_depth", "role_id", "persona",
               "avatar", "concurrency", "run_commands", "mcp"}
    if set(patch) - allowed:
        raise TeamError("unknown_field")
    if "name" in patch:
        row["name"] = _text(patch["name"], 40, "bad_name")
    if "role" in patch:
        row["role"] = _text(patch["role"], 80, "bad_role")
    if "role_id" in patch:
        rid = str(patch["role_id"] or "").strip()
        if rid and _role_by_id(doc, rid) is None:
            raise TeamError("unknown_role")
        row["role_id"] = rid
    if "skills" in patch:
        row["skills"] = _tags(patch["skills"], MAX_SKILLS)
    if "tools" in patch:
        row["tools"] = _tags(patch["tools"], 20)
    if "mcp" in patch:
        row["mcp"] = _tags(patch["mcp"], MAX_MCP)
    if "model" in patch:
        row["model"] = str(patch["model"] or "").strip()[:120]
    if "temperature" in patch:
        row["temperature"] = _float_temp(patch["temperature"])
    if "thinking_depth" in patch:
        depth = str(patch["thinking_depth"] or "").strip().lower()
        if depth not in DEPTHS:
            raise TeamError("bad_thinking_depth")
        row["thinking_depth"] = depth
    if "persona" in patch:
        text = str(patch["persona"] or "").strip()
        if len(text) > MAX_PERSONA:
            raise TeamError("bad_persona")
        row["persona"] = text
    if "avatar" in patch:
        text = str(patch["avatar"] or "").strip()
        if len(text) > 200:
            raise TeamError("bad_avatar")
        row["avatar"] = text
    if "concurrency" in patch:
        row["concurrency"] = _concurrency(patch["concurrency"])
    if "run_commands" in patch:
        row["run_commands"] = _check_bool(patch["run_commands"], "bad_flag")
    _save(doc, state_dir)
    return {"ok": True, "employee": {**row, "status": _emp_status(doc, row["id"], state_dir)}}


def remove_employee(emp_id: str, state_dir=None) -> dict:
    doc = _load(state_dir)
    row = _employee(doc, str(emp_id or ""))
    for room in doc["rooms"]:
        if room.get("status") == "open" and any(
                m.get("id") == row["id"] for m in room.get("members", [])):
            raise TeamError("employee_in_open_room")
    doc["employees"] = [e for e in doc["employees"] if e.get("id") != row["id"]]
    _save(doc, state_dir)
    return {"ok": True, "removed": row["id"]}


def create_room(title, purpose="", member_ids=None, *, external=None,
                coordinator=None, max_turns=12, state_dir=None,
                now=None) -> dict:
    doc = _load(state_dir)
    if len([r for r in doc["rooms"] if r.get("status") == "open"]) >= MAX_ROOMS:
        raise TeamError("too_many_rooms")
    ids = []
    for mid in (member_ids or []):
        _employee(doc, str(mid or ""))
        if str(mid) not in ids:
            ids.append(str(mid))
    ext_rows = []
    for ext in (external or []):
        if not isinstance(ext, dict):
            raise TeamError("bad_external")
        ename = _text(ext.get("name"), 40, "bad_external")
        ext_rows.append({"id": "ext_" + secrets.token_hex(4), "kind": "external",
                         "name": ename, "role": str(ext.get("role") or "external")[:60]})
    total = len(ids) + len(ext_rows)
    if total < 2:
        raise TeamError("need_two_members")
    if total > MAX_MEMBERS:
        raise TeamError("too_many_members")
    if isinstance(max_turns, bool) or not isinstance(max_turns, int) \
            or not (1 <= max_turns <= MAX_TURNS):
        raise TeamError("bad_max_turns")
    if coordinator is not None and str(coordinator) not in ids:
        raise TeamError("bad_coordinator")
    members = [{"id": i, "kind": "employee"} for i in ids] + ext_rows
    room = {
        "id": "room_" + secrets.token_hex(4),
        "title": _text(title, 80, "bad_title"),
        "purpose": str(purpose or "").strip()[:400],
        "members": members,
        "coordinator": str(coordinator) if coordinator is not None else ids[0],
        "max_turns": max_turns,
        "turns": 0,
        "messages": [{"kind": "system", "sender": "system",
                      "text": "room opened", "at": round(float(
                          now if now is not None else time.time()), 3)}],
        "status": "open",
        "delivery": None,
        "created_at": round(float(now if now is not None else time.time()), 3),
    }
    doc["rooms"].append(room)
    _save(doc, state_dir)
    return {"ok": True, "room": room}


def _member(room: dict, sender: str):
    if sender == "owner" or sender == "coordinator":
        return {"id": sender, "kind": sender}
    for m in room.get("members", []):
        if m.get("id") == sender:
            return m
    raise TeamError("not_a_member")


def post_message(room_id: str, sender: str, text: str, *,
                 state_dir=None, now=None) -> dict:
    doc = _load(state_dir)
    room = _room(doc, str(room_id or ""))
    if room.get("status") != "open":
        raise TeamError("room_closed")
    _member(room, str(sender or ""))
    body = _text(text, MAX_TEXT, "bad_message")
    if int(room.get("turns") or 0) >= int(room.get("max_turns") or 0):
        raise TeamError("room_turn_limit")
    msg = {"kind": "message", "sender": str(sender), "text": body,
           "at": round(float(now if now is not None else time.time()), 3)}
    room["messages"] = (room["messages"] + [msg])[-MAX_MESSAGES:]
    room["turns"] = int(room.get("turns") or 0) + 1
    _save(doc, state_dir)
    return {"ok": True, "message": msg, "turns": room["turns"],
            "remaining": room["max_turns"] - room["turns"]}


def finish_room(room_id: str, delivery: str, *, summary: str = "",
                sender: str = "coordinator", state_dir=None,
                now=None) -> dict:
    doc = _load(state_dir)
    room = _room(doc, str(room_id or ""))
    if room.get("status") != "open":
        raise TeamError("room_closed")
    if sender not in ("coordinator", room.get("coordinator")):
        raise TeamError("not_coordinator")
    final = _text(delivery, MAX_TEXT, "bad_delivery")
    stamp = round(float(now if now is not None else time.time()), 3)
    if str(summary or "").strip():
        room["messages"] = (room["messages"] + [{
            "kind": "summary", "sender": str(sender),
            "text": str(summary).strip()[:MAX_TEXT], "at": stamp}])[-MAX_MESSAGES:]
    room["delivery"] = {"text": final, "at": stamp}
    room["status"] = "closed"
    _save(doc, state_dir)
    return {"ok": True, "room": {k: room[k] for k in
                                 ("id", "title", "status", "delivery", "turns")}}


def run_room(room_id: str, task: str, speaker_fn, *, state_dir=None,
             now=None, max_rounds: int = 2) -> dict:
    """Bounded discussion: each turn calls speaker_fn(member, room_snapshot,
    last_text) -> str | {"text": str, "done": bool}. Exceptions are recorded
    as system errors (never faked); the room is never auto-delivered — the
    caller must call finish_room with the coordinator's real delivery."""
    if not callable(speaker_fn):
        raise TeamError("bad_speaker")
    doc = _load(state_dir)
    room = _room(doc, str(room_id or ""))
    if room.get("status") != "open":
        raise TeamError("room_closed")
    post_message(room_id, "owner", _text(task, MAX_TEXT, "bad_task"),
                 state_dir=state_dir, now=now)
    emp_members = [m for m in room["members"] if m.get("kind") == "employee"]
    if not emp_members:
        return {"ok": False, "error": "no_employee_members", "room": room_id}
    errors = 0
    last = str(task)
    idx = 0
    hard_cap = min(MAX_TURNS, int(room["max_turns"]))
    while True:
        doc = _load(state_dir)
        room = _room(doc, str(room_id or ""))
        if room.get("status") != "open":
            break
        if int(room.get("turns") or 0) >= hard_cap:
            break
        if int(room.get("turns") or 0) == 0 and hard_cap <= 0:
            break
        progress = int(room.get("turns") or 0)
        if progress >= max_rounds * len(emp_members) + 1:
            break
        member = emp_members[idx % len(emp_members)]
        idx += 1
        emp = next((e for e in doc["employees"] if e["id"] == member["id"]), None)
        if emp is None:
            continue
        try:
            out = speaker_fn(emp, {"id": room["id"], "title": room["title"],
                                   "turns": room["turns"],
                                   "messages": list(room["messages"][-6:])}, last)
            if isinstance(out, dict):
                text = str(out.get("text") or "").strip()
                done = out.get("done") is True
            else:
                text = str(out or "").strip()
                done = False
            if not text:
                raise TeamError("empty_reply")
            post_message(room_id, member["id"], text,
                         state_dir=state_dir, now=now)
            last = text
            if done:
                break
        except Exception as e:  # noqa: BLE001
            errors += 1
            doc = _load(state_dir)
            room = _room(doc, str(room_id or ""))
            code = e.code if isinstance(e, TeamError) else type(e).__name__
            msg = {"kind": "system", "sender": "system",
                   "text": f"worker {member['id']} failed: {code}"[:200],
                   "at": round(float(now if now is not None else time.time()), 3)}
            room["messages"] = (room["messages"] + [msg])[-MAX_MESSAGES:]
            doc["employees"] = [dict(e, last_error=str(code)[:80])
                                if e.get("id") == member["id"] else e
                                for e in doc["employees"]]
            _save(doc, state_dir)
            if errors >= max(1, len(emp_members)):
                break
    doc = _load(state_dir)
    room = _room(doc, str(room_id or ""))
    return {"ok": True, "room_id": room["id"], "turns": room["turns"],
            "status": room["status"], "errors": errors,
            "needs_owner": room["status"] == "open"}


def get_room(room_id: str, state_dir=None) -> dict:
    doc = _load(state_dir)
    room = _room(doc, str(room_id or ""))
    return {"ok": True, "room": room}


def list_rooms(state_dir=None) -> dict:
    doc = _load(state_dir)
    rows = [{"id": r["id"], "title": r["title"], "status": r["status"],
             "turns": r.get("turns", 0), "max_turns": r.get("max_turns", 0),
             "members": len(r.get("members", []))}
            for r in doc["rooms"]]
    return {"ok": True, "rooms": rows}

# ------------------------------------------------------- model workers ---
def _default_client_factory(emp: dict):
    from mycore import cli, model
    import dataclasses
    base = cli.resolve_model_config()
    overrides = {"temperature": float(emp.get("temperature", base.temperature))}
    if emp.get("model"):
        overrides["model"] = str(emp["model"])[:120]
    cfg = dataclasses.replace(base, **overrides)
    return model.ChatClient(cfg, chat_key="team:" + str(emp.get("id") or ""))


def _reply_text(doc) -> str:
    try:
        choices = doc.get("choices") if isinstance(doc, dict) else None
        if choices:
            return str((choices[0].get("message") or {}).get("content") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def run_room_model(room_id: str, task: str, *, client_factory=None,
                   state_dir=None, now=None, max_rounds: int = 2) -> dict:
    """Run a bounded room discussion with one model client per employee.

    Prompt carries the employee's own name/role/skills/temperature/thinking
    depth plus the room task and recent messages; a `DONE:` prefix marks the
    worker's contribution as final for that turn. Model errors are recorded
    by run_room as system failures; the room still needs an explicit
    coordinator delivery via finish_room_model/finish_room.
    """
    factory = client_factory or _default_client_factory

    def speaker(emp: dict, snap: dict, last: str) -> dict:
        client = factory(emp)
        recent = []
        for m in snap.get("messages", [])[-6:]:
            recent.append(f"{m.get('sender', '')}: {str(m.get('text') or '')[:500]}")
        system = (
            f"You are {emp.get('name', '')}, role {emp.get('role', '')}. "
            f"Skills: {', '.join(emp.get('skills') or []) or 'general'}. "
            f"Temperature {emp.get('temperature', 0.7)}; thinking depth "
            f"{emp.get('thinking_depth', 'medium')}. Work with the team; "
            "answer briefly and concretely. Prefix DONE: when you believe "
            "your contribution completes your part."
        )
        user = ("Room: " + str(snap.get("title") or "") + "\n" +
                "Task: " + str(task or "")[:500] + "\n" +
                "Recent:\n" + "\n".join(recent) + "\n" +
                "Last message: " + str(last or "")[:1000])
        doc = client.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ], tools=None)
        text = _reply_text(doc)
        done = False
        if text.upper().startswith("DONE:"):
            done = True
            text = text[5:].strip() or text
        return {"text": text or "OK", "done": done}

    return run_room(room_id, task, speaker, state_dir=state_dir, now=now,
                    max_rounds=max_rounds)


def finish_room_model(room_id: str, *, client_factory=None, state_dir=None,
                      now=None) -> dict:
    """Ask the coordinator employee for the real final delivery and close."""
    doc = _load(state_dir)
    room = _room(doc, str(room_id or ""))
    if room.get("status") != "open":
        raise TeamError("room_closed")
    coord = next((e for e in doc["employees"]
                  if e.get("id") == room.get("coordinator")), None)
    if coord is None:
        raise TeamError("no_coordinator_employee")
    factory = client_factory or _default_client_factory
    client = factory(coord)
    lines = [f"{m.get('sender', '')}: {str(m.get('text') or '')[:800]}"
             for m in room.get("messages", [])[-12:]]
    doc_reply = client.chat([
        {"role": "system", "content": (
            f"You are {coord.get('name', '')}, the coordinator "
            f"({coord.get('role', '')}). Summarize the team work into one "
            "clear final result for the owner. Reply with the result only.")},
        {"role": "user", "content": "Room: " + str(room.get("title") or "") +
            "\nPurpose: " + str(room.get("purpose") or "") + "\n" +
            "\n".join(lines)},
    ], tools=None)
    final = _reply_text(doc_reply)
    if not final:
        raise TeamError("delivery_failed")
    return finish_room(room_id, final, summary="coordinator summary",
                       sender="coordinator", state_dir=state_dir, now=now)


# ------------------------------------------------ employee cards / chat ----
def _emp_jobs(emp_id: str, state_dir=None) -> list[dict]:
    try:
        from mycore import taskjournal as tj
        view = tj.background_view(state=state_dir)
    except Exception:  # noqa: BLE001 — a card degrades without the journal
        return []
    return [j for j in view.get("jobs", [])
            if str(j.get("owner") or "") == str(emp_id)]


def employee_card(emp_id: str, state_dir=None, now=None) -> dict:
    """One employee card: status, progress, changes, dialogue, memory/config."""
    doc = _load(state_dir)
    emp = _employee(doc, str(emp_id or ""))
    status = _emp_status(doc, emp["id"], state_dir, now)
    jobs = _emp_jobs(emp["id"], state_dir)
    active = [j for j in jobs
              if j.get("state") in ("queued", "working", "waiting",
                                    "stuck_warn", "stuck_check")]
    progress = {
        "jobs_total": len(jobs),
        "active": len(active),
        "done": sum(1 for j in jobs if j.get("state") == "done"),
        "failed": sum(1 for j in jobs if j.get("state") == "failed"),
        "items": [{"id": j.get("id"), "label": j.get("label"),
                   "state": j.get("state")} for j in jobs[:10]],
    }
    chats = list(doc.get("chats", {}).get(emp["id"], []))[-20:]
    notes = list(doc.get("memories", {}).get(emp["id"], []))
    try:
        from mycore import workmerge as wm
        changes = wm.list_changes(emp_id=emp["id"], state=state_dir,
                                  limit=10)["changes"]
    except Exception:  # noqa: BLE001 — changes degrade to an empty list
        changes = []
    config = {key: emp.get(key) for key in
              ("name", "role", "role_id", "skills", "tools", "mcp",
               "model", "temperature", "thinking_depth", "persona",
               "avatar", "concurrency", "run_commands")}
    return {"ok": True, "employee": {**emp, "status": status},
            "status": status, "progress": progress, "changes": changes,
            "dialogue": chats, "memory": {"notes": notes},
            "config": config}


def chat_with_employee(emp_id: str, text: str, *, responder=None,
                       urgent: bool = False, state_dir=None,
                       now=None) -> dict:
    """Direct chat with one employee without interrupting its current task.

    A busy employee records the message as deferred (the responder is not
    called). ``urgent=True`` forwards the message to the main brain list."""
    if not isinstance(urgent, bool):
        raise TeamError("bad_flag")
    stamp = round(float(now if now is not None else time.time()), 3)
    doc = _load(state_dir)
    emp = _employee(doc, str(emp_id or ""))
    body = _text(text, MAX_TEXT, "bad_message")
    status = _emp_status(doc, emp["id"], state_dir, now)
    busy = status != "idle"
    row = {"from": "owner", "text": body, "at": stamp,
           "urgent": urgent, "deferred": busy}
    chats = list(doc.get("chats", {}).get(emp["id"], []))
    chats.append(row)
    reply = None
    if urgent:
        forwarded = list(doc.get("forwarded", []))
        forwarded.append({"emp_id": emp["id"], "name": emp.get("name"),
                          "text": body, "at": stamp, "status": status})
        doc["forwarded"] = forwarded[-50:]
    if callable(responder) and not busy:
        try:
            out = responder({**emp, "status": status}, body)
            if out is not None:
                reply = str(out).strip()[:MAX_TEXT]
                if reply:
                    chats.append({"from": "employee", "text": reply,
                                  "at": stamp})
        except Exception as exc:  # noqa: BLE001 — reply failure is reported
            reply = None
            row["error"] = type(exc).__name__
    doc.setdefault("chats", {})[emp["id"]] = chats[-MAX_CHAT:]
    if urgent:
        doc["forwarded"] = doc.get("forwarded", [])[-50:]
    _save(doc, state_dir)
    return {"ok": True, "status": status, "deferred": busy,
            "forwarded_to_main": urgent, "reply": reply,
            "messages": len(doc["chats"][emp["id"]])}


def employee_chat(emp_id: str, state_dir=None) -> dict:
    doc = _load(state_dir)
    emp = _employee(doc, str(emp_id or ""))
    chats = list(doc.get("chats", {}).get(emp["id"], []))[-MAX_CHAT:]
    forwarded = [f for f in doc.get("forwarded", [])
                 if f.get("emp_id") == emp["id"]][-20:]
    return {"ok": True, "employee_id": emp["id"], "messages": chats,
            "forwarded": forwarded}


def remember_employee(emp_id: str, note: str, *, state_dir=None,
                      now=None) -> dict:
    """Append one bounded note to an employee's memory list."""
    stamp = round(float(now if now is not None else time.time()), 3)
    doc = _load(state_dir)
    emp = _employee(doc, str(emp_id or ""))
    text = _text(note, 400, "bad_note")
    rows = list(doc.get("memories", {}).get(emp["id"], []))
    rows.append({"text": text, "at": stamp})
    doc.setdefault("memories", {})[emp["id"]] = rows[-50:]
    _save(doc, state_dir)
    return {"ok": True, "employee_id": emp["id"],
            "notes": doc["memories"][emp["id"]]}


def employee_enqueue(emp_id: str, label: str, *, task_id: str = "",
                     state_dir=None, now=None) -> dict:
    """Enqueue a background job for an employee under its own concurrency
    limit (and the team cap of 10)."""
    from mycore import taskjournal as tj
    doc = _load(state_dir)
    emp = _employee(doc, str(emp_id or ""))
    cap = int(emp.get("concurrency") or 5)
    queued = tj.enqueue(label, task_id=task_id, owner=emp["id"],
                        state=state_dir, now=now)
    promoted = tj.promote_next(state=state_dir, now=now,
                               owner_caps={emp["id"]: cap})
    job_id = queued["job"]["id"]
    job = next((j for j in tj.background_view(state=state_dir,
                                              now=now)["jobs"]
                if j.get("id") == job_id), queued["job"])
    return {"ok": True, "job": job,
            "promoted": job_id in promoted["started"],
            "queued": promoted["queued"],
            "caps": {"per_employee": cap, "team": tj.TEAM_CAP}}


def reviewer_gate(emp_id: str, state_dir=None) -> dict:
    """Whether this employee is a reviewer (built-in or custom role)."""
    doc = _load(state_dir)
    emp = _employee(doc, str(emp_id or ""))
    rid = str(emp.get("role_id") or "")
    role = _role_by_id(doc, rid) if rid else None
    text = " ".join([str(emp.get("role") or ""),
                     str((role or {}).get("name") or ""),
                     str((role or {}).get("summary") or "")]).casefold()
    is_reviewer = rid == "reviewer" or "review" in text
    return {"ok": True, "employee_id": emp["id"],
            "is_reviewer": is_reviewer, "role_id": rid}


def list_forwarded(state_dir=None) -> dict:
    doc = _load(state_dir)
    rows = list(doc.get("forwarded", []))[-50:]
    return {"ok": True, "forwarded": rows, "count": len(rows)}
