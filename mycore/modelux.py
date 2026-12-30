"""mycore.modelux — saved model routes, thinking depth, usage log and context ring.

Local model UX store under ``<state>/modelux/`` (0600 files, 0700 folders):

  modelux.json  saved routes (multiple per provider, each with its own
                key slot NAME — never a key value), the active route, the
                5-level thinking depth, the compaction threshold and the
                current turn snapshot
  usage.jsonl   bounded metadata-only usage/cache log (token counts,
                duration, ok — never prompt/response content or secrets)

Key contracts:
  * selecting a route saves it as the global active route; its base_url and
    key_slot travel together so changing an address never borrows another
    route's key;
  * thinking depth has five levels (default/off/low/medium/high); an
    unsupported model gets a disabled explanation and stays on default; a
    change applies to the NEXT turn because the current turn holds a
    snapshot taken by begin_turn();
  * usage/cache rows are queryable without content or credentials;
  * context ring/threshold is adjustable and reports when compaction is due;
  * settings, routes, thinking depth and threshold survive across calls and
    restarts (every call reads the persisted store).

Stdlib only. English source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "modelux"
FILE_NAME = "modelux.json"
USAGE_NAME = "usage.jsonl"

THINKING_LEVELS = ("default", "off", "low", "medium", "high")
EFFORTS = {"default": None, "off": "none", "low": "low",
           "medium": "medium", "high": "high"}
KEY_SLOT_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")

MAX_ROUTES = 48
MAX_MODELS = 200
MAX_NAME = 80
MAX_URL = 300
MAX_MODEL = 120
MAX_USAGE_ROWS = 1000
MAX_USAGE_READ = 200
DEFAULT_THRESHOLD = 80
THRESHOLD_MIN = 50
THRESHOLD_MAX = 95

_LOCK = threading.RLock()


class ModelUxError(RuntimeError):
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


def _empty() -> dict:
    return {"version": 1, "routes": {}, "active_id": "",
            "thinking": "default", "context_threshold": DEFAULT_THRESHOLD,
            "turn": None}


def _load(root: Path) -> dict:
    path = root / FILE_NAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return _empty()
    if not isinstance(doc, dict) or not isinstance(doc.get("routes"), dict):
        return _empty()
    if doc.get("thinking") not in THINKING_LEVELS:
        doc["thinking"] = "default"
    try:
        th = int(doc.get("context_threshold"))
    except (TypeError, ValueError):
        th = DEFAULT_THRESHOLD
    doc["context_threshold"] = max(THRESHOLD_MIN, min(THRESHOLD_MAX, th))
    if not isinstance(doc.get("active_id"), str):
        doc["active_id"] = ""
    if not isinstance(doc.get("turn"), dict):
        doc["turn"] = None
    return doc


def _save(root: Path, doc: dict) -> None:
    _atomic_write(_private(root) / FILE_NAME,
                  json.dumps(doc, ensure_ascii=True, sort_keys=True,
                             indent=1).encode("utf-8"))


def _public_route(row: dict) -> dict:
    return {k: row.get(k) for k in
            ("id", "provider", "name", "base_url", "key_slot", "model",
             "saved_at", "models", "active")}


def _check_slot(value: str) -> str:
    slot = str(value or "").strip().upper()
    if not KEY_SLOT_RE.match(slot):
        raise ModelUxError("key must be a KEY_SLOT name, never a raw key",
                           "raw_key_refused")
    return slot


def save_route(name: str, base_url: str, key_slot: str, model: str,
               *, provider: str = "custom", route_id: str = "",
               state: Path | str | None = None, repo: Path | None = None,
               now: float | None = None) -> dict:
    """Save one route (multiple per provider); values stay tied together."""
    now = float(now if now is not None else time.time())
    clean_name = str(name or "").strip()
    if not clean_name or len(clean_name) > MAX_NAME:
        raise ModelUxError("name must be 1..80 characters", "bad_name")
    clean_provider = str(provider or "custom").strip().lower()
    if not PROVIDER_RE.match(clean_provider):
        raise ModelUxError("bad provider id", "bad_provider")
    url = str(base_url or "").strip()
    if not url or len(url) > MAX_URL or not url.startswith(("http://", "https://")):
        raise ModelUxError("base_url must be an http(s) URL", "bad_url")
    slot = _check_slot(key_slot)
    clean_model = str(model or "").strip()
    if len(clean_model) > MAX_MODEL:
        raise ModelUxError("model name too long", "bad_model")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        rid = str(route_id or "").strip()
        if rid:
            row = doc["routes"].get(rid)
            if not isinstance(row, dict):
                raise ModelUxError("route not found", "not_found")
        else:
            if len(doc["routes"]) >= MAX_ROUTES:
                raise ModelUxError("too many saved routes", "too_many")
            rid = "mr_" + uuid.uuid4().hex[:8]
            row = {"created": now, "models": []}
        for other_id, other in doc["routes"].items():
            if other_id == rid:
                continue
            if (other.get("provider") == clean_provider
                    and str(other.get("name", "")).casefold()
                    == clean_name.casefold()):
                raise ModelUxError("a route with this provider and name exists",
                                   "duplicate")
        for field in ("name", "provider", "base_url", "key_slot", "model"):
            row[field] = {"name": clean_name, "provider": clean_provider,
                          "base_url": url, "key_slot": slot,
                          "model": clean_model}[field]
        row["id"] = rid
        row["saved_at"] = now
        row["models"] = list(row.get("models") or [])[:MAX_MODELS]
        if not doc.get("active_id"):
            doc["active_id"] = rid
        row["active"] = doc.get("active_id") == rid
        doc["routes"][rid] = row
        _save(root, doc)
    return {"ok": True, "route": _public_route(row),
            "active": doc.get("active_id") == rid}


def list_routes(*, provider: str | None = None,
                state: Path | str | None = None,
                repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load(root)
    rows = []
    for row in doc["routes"].values():
        if provider is not None and row.get("provider") != str(provider).lower():
            continue
        pub = _public_route(row)
        pub["active"] = row.get("id") == doc.get("active_id")
        rows.append(pub)
    rows.sort(key=lambda r: (str(r.get("provider")), str(r.get("name"))))
    active = next((r for r in rows if r.get("active")), None)
    return {"routes": rows, "count": len(rows), "active_id": doc.get("active_id"),
            "active": active}


def select_route(route_id: str, *, state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    """Select a saved route as the global active route (persisted)."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        row = doc["routes"].get(str(route_id or ""))
        if not isinstance(row, dict):
            raise ModelUxError("route not found", "not_found")
        doc["active_id"] = row["id"]
        doc["active_selected_at"] = now
        _save(root, doc)
    return {"ok": True, "active": _public_route({**row, "active": True})}


def delete_route(route_id: str, *, state: Path | str | None = None,
                 repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        if str(route_id or "") not in doc["routes"]:
            raise ModelUxError("route not found", "not_found")
        doc["routes"].pop(str(route_id))
        if doc.get("active_id") == route_id:
            doc["active_id"] = ""
        _save(root, doc)
    return {"ok": True, "removed": route_id,
            "active_id": doc.get("active_id", "")}


def resolve_active(*, state: Path | str | None = None,
                   repo: Path | None = None) -> dict | None:
    """The active route with its key SLOT name and model (never a key)."""
    root = _state_dir(repo, state)
    doc = _load(root)
    row = doc["routes"].get(doc.get("active_id") or "")
    if not isinstance(row, dict):
        return None
    return {"id": row["id"], "provider": row.get("provider"),
            "name": row.get("name"), "base_url": row.get("base_url"),
            "key_slot": row.get("key_slot"), "model": row.get("model")}


def fetch_models(route_id: str, fetcher=None, *,
                 state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    """Fetch the model list for a route through an injection seam.

    No network is attempted without a callable fetcher; the fetcher receives
    only the route's public fields (base_url, key_slot) — never a key value."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    doc = _load(root)
    row = doc["routes"].get(str(route_id or ""))
    if not isinstance(row, dict):
        raise ModelUxError("route not found", "not_found")
    if not callable(fetcher):
        raise ModelUxError("model list fetch needs a fetcher",
                           "fetch_unavailable")
    try:
        result = fetcher({"base_url": row.get("base_url"),
                          "key_slot": row.get("key_slot"),
                          "provider": row.get("provider")})
    except Exception as exc:  # noqa: BLE001
        raise ModelUxError(f"fetch failed ({type(exc).__name__})",
                           "fetch_failed")
    if isinstance(result, dict):
        items = result.get("models") or result.get("data") or []
    elif isinstance(result, (list, tuple)):
        items = list(result)
    else:
        items = []
    models: list[str] = []
    for item in list(items)[:MAX_MODELS]:
        token = item.get("id") if isinstance(item, dict) else item
        if isinstance(token, str) and token.strip() and token.strip() not in models:
            models.append(token.strip()[:MAX_MODEL])
    with _LOCK:
        doc = _load(root)
        row = doc["routes"].get(str(route_id or ""))
        if not isinstance(row, dict):
            raise ModelUxError("route not found", "not_found")
        row["models"] = models
        row["models_fetched_at"] = now
        _save(root, doc)
    return {"ok": True, "route_id": row["id"], "models": models,
            "count": len(models)}


def pick_model(route_id: str, model: str, *,
               state: Path | str | None = None,
               repo: Path | None = None,
               now: float | None = None) -> dict:
    """Pick a model on a route; picking on the active route is global."""
    now = float(now if now is not None else time.time())
    clean = str(model or "").strip()
    if not clean or len(clean) > MAX_MODEL:
        raise ModelUxError("bad model name", "bad_model")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        row = doc["routes"].get(str(route_id or ""))
        if not isinstance(row, dict):
            raise ModelUxError("route not found", "not_found")
        row["model"] = clean
        row["model_picked_at"] = now
        doc["routes"][row["id"]] = row
        _save(root, doc)
    return {"ok": True, "route_id": row["id"], "model": clean,
            "active": doc.get("active_id") == row["id"]}


# ------------------------------------------------------------ thinking -----

def set_thinking_depth(level: str, *, state: Path | str | None = None,
                       repo: Path | None = None,
                       now: float | None = None) -> dict:
    clean = str(level or "").strip().lower()
    if clean not in THINKING_LEVELS:
        raise ModelUxError("unknown thinking depth", "bad_level")
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        doc["thinking"] = clean
        doc["thinking_updated_at"] = now
        _save(root, doc)
    return {"ok": True, "level": clean,
            "applies_to": "next_turn"}


def thinking_plan(*, model_support=True,
                  state: Path | str | None = None,
                  repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load(root)
    current = doc.get("thinking") or "default"
    support = bool(model_support)
    options = []
    for level in THINKING_LEVELS:
        enabled = True if level == "default" else support
        explanation = ""
        if not enabled:
            explanation = "This model does not support thinking depth; stays on default."
        options.append({"level": level, "effort": EFFORTS[level],
                        "enabled": enabled,
                        "selected": level == current,
                        "explanation": explanation})
    effective_level = current if (current == "default" or support) else "default"
    return {"ok": True, "current": current,
            "effective_level": effective_level,
            "effort": EFFORTS[effective_level],
            "supported": support,
            "options": options,
            "explanation": ("" if support or current == "default" else
                            "This model does not support thinking depth; the "
                            "default level is used."),
            "applies_to": "next_turn"}


# ------------------------------------------------------------ turn snapshot

def begin_turn(*, model_support=True, state: Path | str | None = None,
               repo: Path | None = None,
               now: float | None = None) -> dict:
    """Snapshot the active route and thinking depth for the current turn."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        if isinstance(doc.get("turn"), dict):
            return {"ok": True, "reused": True, "turn": doc["turn"]}
        route = resolve_active(state=state, repo=repo)
        plan = thinking_plan(model_support=model_support, state=state,
                             repo=repo)
        turn = {"id": "turn_" + uuid.uuid4().hex[:8], "started": now,
                "route": route,
                "thinking": {"level": plan["effective_level"],
                             "effort": plan["effort"]}}
        doc["turn"] = turn
        _save(root, doc)
    return {"ok": True, "reused": False, "turn": turn}


def current_turn(*, state: Path | str | None = None,
                 repo: Path | None = None) -> dict:
    doc = _load(_state_dir(repo, state))
    return {"ok": True, "turn": doc.get("turn")}


def end_turn(*, state: Path | str | None = None,
             repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        ended = doc.get("turn")
        doc["turn"] = None
        _save(root, doc)
    return {"ok": True, "ended": bool(ended)}


def effective_next(*, model_support=True,
                   state: Path | str | None = None,
                   repo: Path | None = None) -> dict:
    """Settings that will apply to the NEXT turn."""
    route = resolve_active(state=state, repo=repo)
    plan = thinking_plan(model_support=model_support, state=state, repo=repo)
    return {"ok": True, "route": route,
            "thinking": {"level": plan["effective_level"],
                         "effort": plan["effort"],
                         "explanation": plan["explanation"]}}


# ------------------------------------------------------------- usage log ---

def _usage_path(root: Path) -> Path:
    return _private(root) / USAGE_NAME


def record_usage(*, route_id: str = "", input_tokens: int = 0,
                 output_tokens: int = 0, cache_hit_tokens: int = 0,
                 cache_creation_tokens: int = 0, duration_ms: int = 0,
                 ok: bool = True, provider: str = "", model: str = "",
                 state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    """Append one metadata-only usage row (no content, no credentials)."""
    now = float(now if now is not None else time.time())
    nums = {}
    for name, value in (("input_tokens", input_tokens),
                        ("output_tokens", output_tokens),
                        ("cache_hit_tokens", cache_hit_tokens),
                        ("cache_creation_tokens", cache_creation_tokens),
                        ("duration_ms", duration_ms)):
        if isinstance(value, bool):
            raise ModelUxError(f"{name} must be a number", "bad_usage")
        try:
            iv = int(value)
        except (TypeError, ValueError):
            raise ModelUxError(f"{name} must be a number", "bad_usage")
        if iv < 0:
            raise ModelUxError(f"{name} must be non-negative", "bad_usage")
        nums[name] = iv
    root = _state_dir(repo, state)
    doc = _load(root)
    row = {"ts": now, "route_id": str(route_id or "")[:80],
           "provider": str(provider or "")[:40],
           "model": str(model or "")[:120], "ok": bool(ok), **nums}
    if not row["provider"]:
        saved = doc["routes"].get(str(route_id or ""))
        if isinstance(saved, dict):
            row["provider"] = saved.get("provider") or ""
            row["model"] = row["model"] or saved.get("model") or ""
    line = (json.dumps(row, ensure_ascii=True, sort_keys=True) + "\n").encode()
    path = _usage_path(root)
    with _LOCK:
        try:
            existing = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            existing = []
        existing.append(line.decode().rstrip())
        if len(existing) > MAX_USAGE_ROWS:
            existing = existing[-MAX_USAGE_ROWS:]
        _atomic_write(path, ("\n".join(existing) + "\n").encode("utf-8"))
    return {"ok": True, "row": row}


def usage_log(*, limit: int = 50, since: float | None = None,
              state: Path | str | None = None,
              repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    path = _usage_path(root)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    rows: list[dict] = []
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(row, dict):
            continue
        if since is not None and float(row.get("ts") or 0) < float(since):
            continue
        rows.append(row)
    totals = {"requests": len(rows), "input_tokens": 0, "output_tokens": 0,
              "cache_hit_tokens": 0, "cache_creation_tokens": 0,
              "cache_hit_rate": 0.0}
    for row in rows:
        for key in ("input_tokens", "output_tokens", "cache_hit_tokens",
                    "cache_creation_tokens"):
            totals[key] += int(row.get(key) or 0)
    prompt_side = (totals["input_tokens"] + totals["cache_hit_tokens"]
                   + totals["cache_creation_tokens"])
    totals["cache_hit_rate"] = round(
        totals["cache_hit_tokens"] / prompt_side, 3) if prompt_side else 0.0
    cap = max(1, min(int(limit or 50), MAX_USAGE_READ))
    recent = list(reversed(rows[-cap:]))
    return {"rows": recent, "count": len(rows), "totals": totals,
            "truncated": len(rows) > len(recent)}


def clear_usage(*, state: Path | str | None = None,
                repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    path = _usage_path(root)
    with _LOCK:
        if path.exists():
            _atomic_write(path, b"")
    return {"ok": True, "cleared": True}


# ---------------------------------------------------------- context ring ---

def set_context_threshold(percent: int, *, state: Path | str | None = None,
                          repo: Path | None = None) -> dict:
    if isinstance(percent, bool) or not isinstance(percent, int):
        raise ModelUxError("threshold must be an integer percent", "bad_threshold")
    if not THRESHOLD_MIN <= percent <= THRESHOLD_MAX:
        raise ModelUxError(f"threshold must be {THRESHOLD_MIN}..{THRESHOLD_MAX}",
                           "bad_threshold")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        doc["context_threshold"] = percent
        _save(root, doc)
    return {"ok": True, "threshold": percent}


def context_ring(used_tokens: int, limit_tokens: int, *,
                 threshold: int | None = None,
                 state: Path | str | None = None,
                 repo: Path | None = None) -> dict:
    for name, value in (("used_tokens", used_tokens),
                        ("limit_tokens", limit_tokens)):
        if isinstance(value, bool):
            raise ModelUxError(f"{name} must be a number", "bad_usage")
        try:
            iv = int(value)
        except (TypeError, ValueError):
            raise ModelUxError(f"{name} must be a number", "bad_usage")
        if iv < 0:
            raise ModelUxError(f"{name} must be non-negative", "bad_usage")
    if int(limit_tokens) <= 0:
        raise ModelUxError("limit_tokens must be positive", "bad_usage")
    root = _state_dir(repo, state)
    doc = _load(root)
    th = doc["context_threshold"] if threshold is None else threshold
    if isinstance(th, bool) or not isinstance(th, int):
        raise ModelUxError("bad threshold", "bad_threshold")
    used = int(used_tokens)
    limit = int(limit_tokens)
    percent = round(min(100.0, used * 100.0 / limit), 1)
    state_word = ("compact" if percent >= th else
                  ("near" if percent >= max(0, th - 10) else "ok"))
    width = 20
    filled = min(width, int(round(percent * width / 100.0)))
    ring = "[" + "#" * filled + "-" * (width - filled) + f"] {percent:.1f}%"
    return {"ok": True, "used_tokens": used, "limit_tokens": limit,
            "percent": percent, "threshold": th, "state": state_word,
            "compact_due": percent >= th, "ring": ring,
            "remaining_tokens": max(0, limit - used)}


# --------------------------------------------------------- auto summary ----

def auto_summary(content, *, max_chars: int = 240) -> dict:
    """Deterministic bounded summary for long task text or messages."""
    if isinstance(content, (list, tuple)):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("content") or ""))
            else:
                parts.append(str(item or ""))
        text = "\n".join(parts)
    else:
        text = str(content or "")
    source_chars = len(text)
    cap = max(60, min(int(max_chars or 240), 1000))
    collapsed = " ".join(text.split())
    if len(collapsed) <= cap:
        return {"ok": True, "summary": collapsed, "chars": len(collapsed),
                "source_chars": source_chars, "truncated": False}
    chunks = [c.strip() for c in re.split(r"(?<=[.!?])\s+|\n+", text)
              if c.strip()]
    head = ""
    for chunk in chunks[:2]:
        candidate = (head + " " + " ".join(chunk.split())).strip()
        if len(candidate) <= cap - 20:
            head = candidate
        else:
            break
    tail = " ".join(chunks[-1].split()) if chunks else collapsed[-60:]
    out = head
    if len(out) + len(tail) + 8 <= cap:
        out = (out + " ... " + tail).strip()
    if len(out) > cap:
        out = out[:cap]
    if len(out) < cap:
        stamp = f" ({len(collapsed)} chars summarized)"
        if len(out) + len(stamp) <= cap:
            out += stamp
    return {"ok": True, "summary": out[:cap], "chars": len(out[:cap]),
            "source_chars": source_chars, "truncated": True}


def state_summary(*, state: Path | str | None = None,
                  repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load(root)
    return {"ok": True, "active": resolve_active(state=state, repo=repo),
            "routes": len(doc["routes"]), "thinking": doc["thinking"],
            "context_threshold": doc["context_threshold"],
            "turn_active": bool(doc.get("turn"))}
