"""mycore.suggest — opt-in next-step prompts and history completion (P2-8).

Defaults are OFF (both switches false) and the feature is local/deterministic:
zero extra model calls, zero extra token spend. When enabled:

  * `complete()` offers prefix matches from the owner's own recent user
    prompts (the active session history), sanitised and bounded;
  * `next_steps()` derives up to 3 short follow-up prompts from the latest
    assistant answer and explicit open items — deterministic heuristics.

Credential safety is a hard filter: any candidate whose text triggers a
secret-shape match is DROPPED (never stored, never returned). Prompts are
not written to any new store; history is read from the session on demand.

English comments per repo i18n policy.
"""
from __future__ import annotations

import re

from .redact import kinds_found

DEFAULTS = {"enabled": False, "next_step": False, "history_complete": False,
            "max_items": 3, "max_history": 30}
MAX_ITEMS = 5
MAX_HISTORY = 50
MAX_PROMPT_CHARS = 160

_OPEN_RE = re.compile(
    r"(?i)\b(todo|next step|pending|unfinished|remaining|follow[- ]?up|"
    r"still need|not yet)\b|"
    r"[\u5f85\u529e\u4e0b\u4e00\u6b65\u672a\u5b8c\u6210\u5269\u4f59]")


def settings_block(raw: object) -> tuple[dict, str]:
    if raw is None:
        return dict(DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(DEFAULTS), "suggestions must be an object"
    out = dict(DEFAULTS)
    for key, val in raw.items():
        if key not in DEFAULTS:
            return out, f"unknown suggestions key: {key}"
        if key in ("enabled", "next_step", "history_complete"):
            if not isinstance(val, bool):
                return out, f"suggestions.{key} must be true|false"
            out[key] = val
        else:
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 1 <= val <= (MAX_ITEMS if key == "max_items"
                                        else MAX_HISTORY):
                return out, (f"suggestions.{key} must be an integer in 1.."
                             f"{MAX_ITEMS if key == 'max_items' else MAX_HISTORY}")
            out[key] = val
    return out, ""


def read_settings() -> dict:
    import json
    from lib import profile_paths as pp
    out = dict(DEFAULTS)
    try:
        doc = json.loads(pp.settings_path(pp.REPO).read_text(encoding="utf-8"))
        blk = doc.get("suggestions") if isinstance(doc, dict) else None
        clean, err = settings_block(blk)
        if not err:
            out = clean
    except Exception:  # noqa: BLE001
        pass
    return out


def _safe_prompt(text: object) -> str:
    raw = " ".join(str(text or "").split()).strip()
    if not raw or len(raw) > MAX_PROMPT_CHARS * 2:
        return ""
    if kinds_found(raw):
        return ""                       # credential-shaped prompt is dropped
    if raw.startswith("/"):
        return ""                       # commands are not completions
    return raw[:MAX_PROMPT_CHARS]


def user_prompts(history: list[dict]) -> list[str]:
    """Recent user prompts, oldest -> newest, sanitised and deduped."""
    out: list[str] = []
    seen: set[str] = set()
    for msg in history or []:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if not isinstance(content, str):
            continue
        clean = _safe_prompt(content)
        if not clean or clean.lower() in seen:
            continue
        seen.add(clean.lower())
        out.append(clean)
    return out


def complete(history: list[dict], prefix: str, limit: int = 3) -> list[str]:
    p = str(prefix or "").strip().lower()
    if not p or len(p) > MAX_PROMPT_CHARS:
        return []
    rows = user_prompts(history)
    hits = [x for x in reversed(rows) if x.lower().startswith(p)
            and x.lower() != p]
    return hits[:max(1, min(MAX_ITEMS, int(limit or 3)))]


def next_steps(history: list[dict], limit: int = 3) -> list[str]:
    """Deterministic, bounded follow-up suggestions from the last exchange."""
    last_user = ""
    last_assistant = ""
    for msg in reversed(history or []):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")
        if not isinstance(content, str):
            continue
        if role == "assistant" and not last_assistant:
            last_assistant = content
        elif role == "user" and not last_user:
            last_user = content
        if last_user and last_assistant:
            break
    out: list[str] = []

    def add(text: str) -> None:
        t = _safe_prompt(text)
        if t and t not in out and len(out) < max(1, min(MAX_ITEMS, int(limit or 3))):
            out.append(t)

    low = last_assistant.lower()
    if any(k in low for k in ("unfinished", "pending", "next step", "remaining",
                              "todo", "\u5f85\u529e", "\u4e0b\u4e00\u6b65")):
        add("Continue with the next step you listed")
    if any(k in low for k in ("test", "tests", "pytest", "unittest", "not run")):
        add("Run the tests and report the result")
    if any(k in low for k in ("changed", "modified", "edited", "wrote",
                              "added", "diff", "updated")):
        add("Summarize the changes and show the file paths")
    if any(k in low for k in ("error", "failed", "failure", "exception")):
        add("Explain the failure and propose a fix")
    if not out and last_user:
        add("Explain that in simpler terms")
        add("What should I do next?")
    return out


def suggest(history: list[dict], prefix: str = "", *,
            cfg: dict | None = None) -> dict:
    """One response for GET/POST /api/suggest (honest disabled shape)."""
    cfg = cfg or read_settings()
    if not cfg.get("enabled"):
        return {"enabled": False, "complete": [], "next": [],
                "token_cost": 0, "note": "suggestions are off in settings"}
    limit = int(cfg.get("max_items") or 3)
    out = {"enabled": True, "complete": [], "next": [],
           "token_cost": 0, "note": "local deterministic suggestions"}
    if cfg.get("history_complete"):
        out["complete"] = complete(history, prefix, limit=limit)
    if cfg.get("next_step"):
        out["next"] = next_steps(history, limit=limit)
    return out
