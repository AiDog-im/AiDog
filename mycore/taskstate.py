"""mycore.taskstate — structured task state, artifact manifest and preflight.

P1-1 (prior art closure: the surveyed 9-section task-state compaction / the reference agent
idle compaction): plain folding kept constraints but lost the SHAPE of the
work (goal, decisions, unfinished items, files produced this turn). This
module derives a small, deterministic, redacted task-state snapshot from the
live message list, renders it as one system marker that compaction never
folds, and persists it per session/turn key so an idle preflight can prepare
the snapshot before the wire budget is actually crossed.

Contracts:
  * deterministic and offline — stdlib only, zero model calls;
  * bounded — every list and the rendered marker are capped by settings,
    so a state marker can never re-grow the context it is meant to protect;
  * secret-safe — every stored/rendered string goes through
    mycore.redact.mask_secrets; tool argument contents are never stored,
    only file paths (the artifact manifest);
  * opt-in/fail-soft — settings under `mycore.compaction` with safe defaults;
    an unreadable settings file yields the defaults, never an exception.

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402
from .redact import mask_secrets

STATE_MARKER_PREFIX = "[task-state "
STATE_VERSION = 1
DEFAULTS = {
    "enabled": True,          # structured task-state marker on compaction
    "preflight": True,        # prepare the snapshot before the budget is hit
    "prepare_ratio": 0.80,    # 80% of the char budget triggers preflight
    "state_max_chars": 1200,  # hard cap for the rendered marker
    "artifacts_max": 20,      # artifact manifest entries kept
}
_LIMITS = {
    "state_max_chars": (200, 6000),
    "artifacts_max": (1, 100),
    "prepare_ratio": (0.3, 0.98),
}

_ARTIFACT_TOOLS = {
    "write_file": "write", "edit_file": "edit", "append_file": "append",
    "delete_file": "delete", "move_file": "move", "copy_file": "copy",
    "stage_file": "stage", "read_file": "read",
}
_PATH_KEYS = ("path", "file", "target", "source", "src", "dst", "dest")
_DECISION_RE = re.compile(
    r"(?i)\b(decided|decision|we will|we'll|use [a-z0-9]|must|never|"
    r"do not|don't|always|keep|constraint|rule)\b|"
    r"[\u51b3\u5b9a\u91c7\u7528\u89c4\u5219\u7ea6\u675f\u5fc5\u987b\u7981\u6b62]")
_OPEN_RE = re.compile(
    r"(?i)\b(todo|tbd|pending|unfinished|remaining|next step|follow[- ]?up|"
    r"awaiting|not yet|still need|needs? to)\b|"
    r"[\u5f85\u529e\u672a\u5b8c\u6210\u5269\u4f59\u4e0b\u4e00\u6b65\u5f85\u5904\u7406]")
_URL_RE = re.compile(r"https?://[^\s)\]>'\"]+")
_FILE_RE = re.compile(
    r"(?:[A-Za-z]:\\|/)?(?:[\w.-]+/)*[\w.-]+\.(?:py|js|mjs|ts|tsx|json|md|"
    r"txt|yml|yaml|toml|sh|css|html|sql|log|csv)\b")


def settings(repo: Path | None = None) -> dict:
    """Read `mycore.compaction` lazily with clamped, fail-soft defaults."""
    out = dict(DEFAULTS)
    try:
        path = pp.settings_path(repo or pp.REPO)
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        blk = ((doc.get("mycore") or {}).get("compaction")
               if isinstance(doc, dict) else None)
        if isinstance(blk, dict):
            for key in ("enabled", "preflight"):
                if isinstance(blk.get(key), bool):
                    out[key] = blk[key]
            for key, (lo, hi) in _LIMITS.items():
                v = blk.get(key)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    if key == "prepare_ratio":
                        out[key] = max(lo, min(hi, float(v)))
                    else:
                        out[key] = max(lo, min(hi, int(v)))
    except Exception:  # noqa: BLE001 — unreadable settings -> defaults
        pass
    return out


def _clean(text: object, limit: int) -> str:
    raw = " ".join(str(text or "").split())
    if not raw:
        return ""
    masked, _ = mask_secrets(raw)
    return masked[:limit]


def empty_state() -> dict:
    return {"version": STATE_VERSION, "goal": "", "decisions": [],
            "open_items": [], "artifacts": [], "references": [],
            "updated": 0.0}


def _dedupe_add(items: list, value, limit: int) -> None:
    if not value:
        return
    if value in items:
        items.remove(value)
    items.append(value)
    if len(items) > limit:
        del items[:len(items) - limit]


def _message_text(msg: dict) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(c.get("text", "")) if isinstance(c, dict)
                        else str(c) for c in content)
    return ""


def _artifact_from_call(name: str, args: object) -> list[tuple[str, str]]:
    op = _ARTIFACT_TOOLS.get(name)
    if not op or not isinstance(args, dict):
        return []
    out = []
    for key in _PATH_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            out.append((_clean(val, 240), op))
    return out


def _scan_line(lines: list[str], text: str, limit: int = 8) -> None:
    for raw in text.splitlines():
        line = _clean(raw, 180)
        if not line or line.startswith("[compacted ") or line.startswith("[task-state"):
            continue
        if line in lines:
            lines.remove(line)
        lines.append(line)
        if len(lines) > limit:
            del lines[:len(lines) - limit]


def extract_state(messages: list[dict], prior: dict | None = None, *,
                  artifacts_max: int = 20) -> dict:
    """Derive the structured state from `messages`, merged over `prior`."""
    st = empty_state()
    if isinstance(prior, dict):
        for key in ("decisions", "open_items", "artifacts", "references"):
            if isinstance(prior.get(key), list):
                st[key] = list(prior[key])
        st["goal"] = str(prior.get("goal") or "")
    tool_names: dict[str, str] = {}
    latest_user = ""
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        text = _message_text(msg)
        if role == "user":
            snippet = _clean(text, 240)
            if snippet and not snippet.startswith("[mycore:"):
                latest_user = snippet
        if role == "assistant":
            for call in (msg.get("tool_calls") or []):
                fn = call.get("function") or {}
                name = str(fn.get("name") or "")
                raw = fn.get("arguments")
                try:
                    args = json.loads(raw) if isinstance(raw, str) else raw
                except Exception:  # noqa: BLE001
                    args = None
                if call.get("id"):
                    tool_names[str(call["id"])] = name
                for path, op in _artifact_from_call(name, args):
                    rec = f"{path} ({op})"
                    if rec in st["artifacts"]:
                        st["artifacts"].remove(rec)
                    st["artifacts"].append(rec)
        if role in ("user", "assistant"):
            for line in text.splitlines():
                cleaned = _clean(line, 180)
                if cleaned and _DECISION_RE.search(cleaned):
                    _dedupe_add(st["decisions"], cleaned, 8)
                if cleaned and _OPEN_RE.search(cleaned):
                    _dedupe_add(st["open_items"], cleaned, 8)
                for m in _URL_RE.findall(line):
                    _dedupe_add(st["references"], _clean(m, 200), 8)
                for m in _FILE_RE.findall(line):
                    _dedupe_add(st["references"], _clean(m, 200), 8)
    # Artifact paths mentioned in tool results (e.g. "wrote <path>") too.
    for msg in messages:
        if isinstance(msg, dict) and msg.get("role") == "tool":
            for m in _FILE_RE.findall(_message_text(msg)):
                name = tool_names.get(str(msg.get("tool_call_id") or ""), "")
                if name in _ARTIFACT_TOOLS:
                    rec = f"{_clean(m, 240)} ({_ARTIFACT_TOOLS[name]})"
                    if rec not in st["artifacts"]:
                        st["artifacts"].append(rec)
    if st["artifacts"]:
        st["artifacts"] = st["artifacts"][-max(1, artifacts_max):]
    st["goal"] = latest_user or st["goal"]
    st["references"] = st["references"][-8:]
    st["updated"] = time.time()
    return st


def render(state: dict, max_chars: int = 1200) -> str:
    """Render one bounded, redacted system marker for `state`."""
    if not isinstance(state, dict):
        return ""
    max_chars = max(200, int(max_chars or 1200))
    parts = [f"goal: {state.get('goal') or '(none)'}"]
    for label, key in (("decisions", "decisions"), ("open", "open_items"),
                       ("artifacts", "artifacts"), ("refs", "references")):
        items = state.get(key)
        if isinstance(items, list) and items:
            body = "; ".join(str(i) for i in items)
            parts.append(f"{label}: {body}")
    body = " | ".join(parts)
    masked, _ = mask_secrets(body)
    body = " ".join(masked.split())
    overhead = len(f"[task-state v{STATE_VERSION} #task ]")
    room = max(20, max_chars - overhead)
    if len(body) > room:
        body = body[:room - 1] + "…"
    return f"[task-state v{STATE_VERSION} #task {body}]"


def is_marker(msg: object) -> bool:
    return (isinstance(msg, dict) and msg.get("role") == "system"
            and isinstance(msg.get("content"), str)
            and msg["content"].startswith(STATE_MARKER_PREFIX))


def install(messages: list[dict], state: dict, max_chars: int = 1200) -> bool:
    """Insert/replace THE task-state marker; returns True when installed."""
    marker = render(state, max_chars)
    if not marker:
        return False
    messages[:] = [m for m in messages if not is_marker(m)]
    idx = 0
    while idx < len(messages) and isinstance(messages[idx], dict) \
            and messages[idx].get("role") == "system":
        idx += 1
    messages.insert(idx, {"role": "system", "content": marker})
    return True


def summary(state: dict) -> dict:
    """Counts only (safe for logs/events/UI never carrying content)."""
    return {
        "goal": bool(state.get("goal")),
        "decisions": len(state.get("decisions") or []),
        "open_items": len(state.get("open_items") or []),
        "artifacts": len(state.get("artifacts") or []),
        "references": len(state.get("references") or []),
    }


def _safe_key(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(key or "default"))[:120]


def store_dir(repo: Path | None = None) -> Path:
    return pp.state_dir(repo or pp.REPO) / "task_states"


def snapshot_path(key: str, repo: Path | None = None) -> Path:
    return store_dir(repo) / f"{_safe_key(key)}.json"


def load(key: str, repo: Path | None = None) -> dict | None:
    try:
        doc = json.loads(snapshot_path(key, repo).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) and "goal" in doc else None
    except Exception:  # noqa: BLE001
        return None


def save(key: str, state: dict, repo: Path | None = None) -> bool:
    try:
        path = snapshot_path(key, repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=0),
                       encoding="utf-8")
        tmp.replace(path)
        return True
    except Exception:  # noqa: BLE001
        return False


def needs_preflight(messages: list[dict], budget_chars: int | None,
                    cfg: dict | None = None) -> bool:
    """True when the payload crossed the preflight ratio of the budget."""
    if not budget_chars or budget_chars <= 0:
        return False
    cfg = cfg or settings()
    if not cfg.get("enabled") or not cfg.get("preflight"):
        return False
    from .compact import measure
    return measure(messages) >= int(budget_chars * float(cfg["prepare_ratio"]))


def update_from_messages(messages: list[dict], *, key: str = "",
                         cfg: dict | None = None) -> dict:
    """Build (merging the persisted prior when `key` is set) and persist."""
    cfg = cfg or settings()
    prior = load(key) if key else None
    st = extract_state(messages, prior, artifacts_max=int(cfg["artifacts_max"]))
    if key:
        save(key, st)
    return st
