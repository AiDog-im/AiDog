"""mycore.simplemode \u2014 simple-mode home, mission state machine and plain UI.

Implements the beginner-facing backend pieces of SSOT \u00a73 and \u00a711:

  * mission task state machine (DRAFT -> PLANNED -> WAITING_APPROVAL ->
    RUNNING -> PAUSED/SUCCEEDED/PARTIAL/FAILED ... REJECTED/CANCELLED/EXPIRED)
    with pause/resume/cancel/approve/reject/expire semantics;
  * SUCCEEDED is evidence-gated through mycore.assessor and is refused when
    evidence is unmet/unknown or unknown actions remain;
  * UI mapping translates every state into plain words (English + Chinese)
    for cards: queued/working/waiting/paused/done/partial/failed/cancelled/
    expired/needs-check, with consistent progress and action flags;
  * the simple-mode home lists exactly five core entries (talk, ongoing
    tasks, device/computer status, waiting-for-you approvals, memory and
    preferences); advanced settings stay folded away;
  * ``plain_language`` scrubs internal jargon from user-facing strings, and
    ``fix_entry`` turns classified errors into one plain fix/check button.

Stdlib only. English source; Chinese copy is unicode escapes.
"""
from __future__ import annotations

import re

from mycore import assessor as _assessor
from mycore import errorguide as _errorguide

MISSION_STATES = ("DRAFT", "PLANNED", "WAITING_APPROVAL", "RUNNING",
                  "PAUSED", "SUCCEEDED", "PARTIAL", "FAILED", "REJECTED",
                  "CANCELLED", "EXPIRED")
TERMINAL_STATES = ("SUCCEEDED", "PARTIAL", "FAILED", "REJECTED",
                   "CANCELLED", "EXPIRED")
TRANSITIONS = {
    "DRAFT": ("PLANNED", "CANCELLED"),
    "PLANNED": ("WAITING_APPROVAL", "RUNNING", "CANCELLED"),
    "WAITING_APPROVAL": ("RUNNING", "REJECTED", "CANCELLED", "EXPIRED"),
    "RUNNING": ("PAUSED", "SUCCEEDED", "PARTIAL", "FAILED",
                "WAITING_APPROVAL", "CANCELLED"),
    "PAUSED": ("RUNNING", "CANCELLED"),
    "SUCCEEDED": (),
    "PARTIAL": (),
    "FAILED": (),
    "REJECTED": (),
    "CANCELLED": (),
    "EXPIRED": (),
}
ACTIONS = {
    "plan": ("DRAFT", "PLANNED"),
    "start": ("PLANNED", "RUNNING"),
    "approve": ("WAITING_APPROVAL", "RUNNING"),
    "reject": ("WAITING_APPROVAL", "REJECTED"),
    "expire": ("WAITING_APPROVAL", "EXPIRED"),
    "pause": ("RUNNING", "PAUSED"),
    "resume": ("PAUSED", "RUNNING"),
    "cancel": (None, "CANCELLED"),
    "ask_approval": (None, "WAITING_APPROVAL"),
    "partial": ("RUNNING", "PARTIAL"),
    "fail": ("RUNNING", "FAILED"),
    "succeed": ("RUNNING", "SUCCEEDED"),
}

_BANNED = ("noca", "skydive", "controller", "sandbox", "assessor")
_REPLACE = {"noca": "helper", "skydive": "helper", "controller": "helper",
            "sandbox": "safe space", "assessor": "checker"}

SIMPLE_HOME = (
    {"id": "talk", "title_en": "Talk to AiDog",
     "title_zh": "\u548c AiDog \u8bf4\u8bdd",
     "hint_en": "Type or speak; ask for anything.",
     "hint_zh": "\u6253\u5b57\u6216\u8bf4\u8bdd\uff0c\u76f4\u63a5\u8bf4\u4f60\u60f3\u505a\u7684\u4e8b\u3002"},
    {"id": "tasks", "title_en": "What is in progress",
     "title_zh": "\u6b63\u5728\u529e\u7684\u4e8b",
     "hint_en": "One card per task with progress and stop.",
     "hint_zh": "\u6bcf\u4ef6\u4e8b\u4e00\u5f20\u5361\u7247\uff0c\u53ef\u770b\u8fdb\u5ea6\u548c\u505c\u6b62\u3002"},
    {"id": "status", "title_en": "Device and computer status",
     "title_zh": "\u8bbe\u5907/\u7535\u8111\u72b6\u6001",
     "hint_en": "Plain words: computer fine, camera ready, printer offline.",
     "hint_zh": "\u7528\u767d\u8bdd\u8bf4\u660e\uff1a\u7535\u8111\u6b63\u5e38\u3001\u6444\u50cf\u5934\u53ef\u7528\u3001\u6253\u5370\u673a\u79bb\u7ebf\u3002"},
    {"id": "approvals", "title_en": "Waiting for your confirmation",
     "title_zh": "\u5f85\u4f60\u786e\u8ba4",
     "hint_en": "Sensitive actions wait here for one click.",
     "hint_zh": "\u654f\u611f\u64cd\u4f5c\u4f1a\u505c\u5728\u8fd9\u91cc\uff0c\u7b49\u4f60\u70b9\u4e00\u4e0b\u3002"},
    {"id": "memory", "title_en": "Memory and preferences",
     "title_zh": "\u8bb0\u5fc6\u4e0e\u504f\u597d",
     "hint_en": "See what was remembered and forget an item.",
     "hint_zh": "\u770b\u770b\u8bb0\u4f4f\u4e86\u4ec0\u4e48\uff0c\u4e5f\u53ef\u4ee5\u5fd8\u6389\u67d0\u4e00\u6761\u3002"},
)

_UI_LABELS = {
    "DRAFT": ("Queued", "\u6392\u961f\u4e2d", "queued"),
    "PLANNED": ("Ready", "\u5df2\u6392\u597d", "queued"),
    "WAITING_APPROVAL": ("Waiting for you", "\u7b49\u4f60\u786e\u8ba4", "waiting"),
    "RUNNING": ("Working", "\u6b63\u5728\u505a", "working"),
    "PAUSED": ("Paused", "\u5df2\u6682\u505c", "paused"),
    "SUCCEEDED": ("Done", "\u5df2\u5b8c\u6210", "done"),
    "PARTIAL": ("Partly done", "\u90e8\u5206\u5b8c\u6210", "partial"),
    "FAILED": ("Failed", "\u5931\u8d25", "failed"),
    "REJECTED": ("Rejected", "\u5df2\u9a73\u56de", "cancelled"),
    "CANCELLED": ("Cancelled", "\u5df2\u53d6\u6d88", "cancelled"),
    "EXPIRED": ("Expired", "\u5df2\u8fc7\u671f", "expired"),
}


class SimpleModeError(RuntimeError):
    def __init__(self, message: str, code: str = "error", detail=None):
        super().__init__(message)
        self.code = code
        self.detail = detail


def can_transition(state: str, target: str) -> bool:
    return target in TRANSITIONS.get(str(state or "").upper(), ())


def transition(state: str, target: str, *, requirements=None, evidence=None,
               assessor_fn=None, unknown_actions: int = 0, now=None) -> dict:
    """Validate one state transition; SUCCEEDED is evidence-gated."""
    current = str(state or "").upper()
    nxt = str(target or "").upper()
    if current not in MISSION_STATES:
        raise SimpleModeError("unknown mission state", "bad_state")
    if nxt not in MISSION_STATES:
        raise SimpleModeError("unknown target state", "bad_state")
    if not can_transition(current, nxt):
        raise SimpleModeError("transition not allowed", "bad_transition",
                              detail={"from": current, "to": nxt})
    result = {"ok": True, "from": current, "to": nxt,
              "terminal": nxt in TERMINAL_STATES, "assessment": None}
    if nxt == "SUCCEEDED":
        if int(unknown_actions or 0) > 0:
            raise SimpleModeError("unknown actions block completion",
                                  "unknown_actions",
                                  detail={"unknown_actions": int(unknown_actions)})
        assessment = _assessor.assess(requirements or [], evidence or [],
                                      assessor_fn=assessor_fn, now=now)
        result["assessment"] = assessment
        if not assessment.get("ok"):
            raise SimpleModeError("requirements are not satisfied by evidence",
                                  "evidence_required", detail=assessment)
        if int(assessment.get("required_count") or 0) <= 0:
            raise SimpleModeError("at least one required requirement must pass",
                                  "evidence_required", detail=assessment)
    return result


def apply_action(mission: dict, action: str, *, requirements=None,
                 evidence=None, assessor_fn=None, unknown_actions: int = 0,
                 now=None) -> dict:
    """Apply a mission action by name with consistent pause/cancel semantics."""
    if not isinstance(mission, dict):
        raise SimpleModeError("mission must be an object", "bad_mission")
    verb = str(action or "").strip().lower()
    if verb not in ACTIONS:
        raise SimpleModeError("unknown action", "bad_action")
    current = str(mission.get("state") or "").upper()
    allowed_from, target = ACTIONS[verb]
    if allowed_from is not None and current != allowed_from:
        raise SimpleModeError("action not allowed in this state",
                              "bad_transition",
                              detail={"from": current, "action": verb})
    if target == "CANCELLED" and current in TERMINAL_STATES:
        raise SimpleModeError("mission already finished", "bad_transition",
                              detail={"from": current, "action": verb})
    reqs = requirements if requirements is not None else mission.get(
        "requirements")
    evs = evidence if evidence is not None else mission.get("evidence")
    unknown = unknown_actions if unknown_actions else int(
        mission.get("unknown_actions") or 0)
    checked = transition(current, target, requirements=reqs, evidence=evs,
                         assessor_fn=assessor_fn, unknown_actions=unknown,
                         now=now)
    updated = dict(mission)
    updated["state"] = target
    updated["unknown_actions"] = 0 if target in ("SUCCEEDED", "PARTIAL",
                                                 "FAILED", "CANCELLED",
                                                 "REJECTED", "EXPIRED") else unknown
    updated["assessment"] = checked.get("assessment")
    return updated


def ui_label(state: str) -> dict:
    key = str(state or "").upper()
    if key not in _UI_LABELS:
        return {"state": key or "UNKNOWN", "label_en": "Unknown, needs a check",
                "label_zh": "\u7ed3\u679c\u672a\u77e5\uff0c\u9700\u8981\u6838\u67e5", "tone": "unknown",
                "needs_check": True}
    en, zh, tone = _UI_LABELS[key]
    return {"state": key, "label_en": en, "label_zh": zh, "tone": tone,
            "needs_check": False}


def ui_mapping() -> list[dict]:
    rows = []
    for state in MISSION_STATES:
        row = ui_label(state)
        row["terminal"] = state in TERMINAL_STATES
        rows.append(row)
    return rows


def ui_card(mission: dict) -> dict:
    """Translate a mission row into one consistent simple-mode card."""
    if not isinstance(mission, dict):
        mission = {}
    state = str(mission.get("state") or "RUNNING").upper()
    label = ui_label(state)
    try:
        total = max(0, int(mission.get("total") or mission.get("steps_total")
                          or 0))
    except (TypeError, ValueError):
        total = 0
    try:
        done = max(0, int(mission.get("done") or mission.get("steps_done")
                          or 0))
    except (TypeError, ValueError):
        done = 0
    if total and done > total:
        done = total
    percent = int(round(done * 100.0 / total)) if total else (
        100 if state == "SUCCEEDED" else 0)
    progress = f"{done} of {total}" if total else ""
    active = state not in TERMINAL_STATES
    return {
        "ok": True,
        "state": state,
        "label_en": label["label_en"],
        "label_zh": label["label_zh"],
        "tone": label["tone"],
        "needs_check": label["needs_check"]
        or int(mission.get("unknown_actions") or 0) > 0,
        "percent": percent,
        "progress_text": progress,
        "stop_allowed": active,
        "pause_allowed": state == "RUNNING",
        "resume_allowed": state == "PAUSED",
        "approval_required": state == "WAITING_APPROVAL",
        "cancel_allowed": active,
    }


def simple_home() -> dict:
    """The five simple-mode entries; advanced settings are not listed."""
    return {"ok": True, "mode": "simple",
            "entries": [dict(e) for e in SIMPLE_HOME],
            "advanced_hidden": True}


def banned_terms() -> tuple:
    return _BANNED


def plain_language(text: str) -> str:
    """Replace internal jargon words in user-facing copy with plain words."""
    out = str(text or "")
    for term in _BANNED:
        out = re.sub(r"(?i)\b" + re.escape(term) + r"\b", _REPLACE[term], out)
    return out


def has_jargon(text: str) -> bool:
    low = str(text or "").lower()
    return any(term in low for term in _BANNED)


def fix_entry(error=None, *, status=None, message: str = "",
              kind: str = "") -> dict:
    """One plain fix/check button for a classified error."""
    classified = (error if isinstance(error, dict) and "type" in error
                  and "next" in error else
                  _errorguide.classify_error(error, status=status,
                                             message=message, kind=kind))
    if classified.get("retry"):
        action, en, zh = "retry", "Try again", "\u518d\u8bd5\u4e00\u6b21"
    elif classified.get("fix_config"):
        action, en, zh = "open_settings", "Check settings", "\u68c0\u67e5\u8bbe\u7f6e"
    elif classified.get("switch_route"):
        action, en, zh = "open_settings", "Check the connection", "\u68c0\u67e5\u8fde\u63a5"
    elif classified.get("ask_user"):
        action, en, zh = "ask_owner", "Ask the owner", "\u8bf7\u4e3b\u4eba\u5904\u7406"
    else:
        action, en, zh = "check_details", "Check details", "\u67e5\u770b\u8be6\u60c5"
    return {"ok": True, "type": classified.get("type", "unknown"),
            "action": action, "label_en": en, "label_zh": zh,
            "what": classified.get("what", ""),
            "why": classified.get("why", ""),
            "next": classified.get("next", "")}


def plain_status(items) -> dict:
    """Device/computer status sentences in plain words (en + zh)."""
    rows = []
    offline = 0
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "device")[:60]
        ok = bool(item.get("ok"))
        if not ok:
            offline += 1
        rows.append({
            "name": name, "ok": ok,
            "en": f"{name} is ready" if ok else f"{name} is offline",
            "zh": (f"{name} \u6b63\u5e38" if ok else f"{name} \u79bb\u7ebf"),
        })
    if not rows:
        sentence_en, sentence_zh = "Nothing is connected yet", "\u8fd8\u6ca1\u6709\u8fde\u63a5\u8bbe\u5907"
    elif offline == 0:
        sentence_en = "Everything is working"
        sentence_zh = "\u4e00\u5207\u6b63\u5e38"
    else:
        sentence_en = f"{offline} of {len(rows)} are offline"
        sentence_zh = f"\u5171 {len(rows)} \u9879\uff0c\u6709 {offline} \u9879\u79bb\u7ebf"
    return {"ok": True, "items": rows, "offline": offline,
            "sentence_en": sentence_en, "sentence_zh": sentence_zh}
