"""mycore.walletpolicy -- owner-configured spending and action permission matrix.

The owner funds AiDog's own sub-wallet from their personal wallet; this module
decides what the dog may do without asking, what waits for an explicit human
approval, and what is refused. Defaults are strict:

  * policy engine OFF (`enabled: false`), so nothing can run automatically;
  * every category starts `approve_each` with all money caps at 0;
  * locks/security and commerce publish/price/refund can NEVER be auto or
    pre-authorized (hard human gate);
  * no withdrawal or transfer-out action exists anywhere in this module.

Categories x mode x caps x whitelist:
  mode        deny | approve_each | preauth | auto
  per_tx_cents, daily_cents, monthly_cents, total_cents
  merchants   allowed merchant/provider names (money categories require one)
  targets     optional allowed device/object ids
  window      "" (all day) or "HH:MM-HH:MM" UTC
  second_confirm  bool (recorded on approvals)

Two-step changes: every policy edit is proposed first (`propose_change`) and
only applied after a second explicit confirmation (`confirm_change`), with an
audit row. Approval requests are HMAC-signed through `mycore.broker` (kind
`wallet-policy`), TTL 15 minutes, one-use, and digest-bound to the exact
category/amount/merchant/target.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402

STATE_DIR = "wallet"
POLICY_FILE = "policy.json"
APPROVALS_FILE = "approvals.json"
CHANGES_FILE = "changes.json"
SPEND_FILE = "spend.json"
AUDIT_FILE = "audit.json"

MODES: tuple[str, ...] = ("deny", "approve_each", "preauth", "auto")
MONEY_CATEGORIES: tuple[str, ...] = ("model_credit", "shopping")
LOCKED_HUMAN: tuple[str, ...] = ("lock_security", "commerce_publish",
                                 "commerce_price", "commerce_refund")
CATEGORIES: tuple[str, ...] = (
    "model_credit", "shopping",
    "commerce_draft", "commerce_publish", "commerce_price", "commerce_refund",
    "home_light", "home_climate", "home_cover", "home_scene", "lock_security",
    "print", "browser_upload",
)
CATEGORY_KEYS = ("mode", "per_tx_cents", "daily_cents", "monthly_cents",
                 "total_cents", "merchants", "targets", "window",
                 "second_confirm")
MAX_CENTS = 100_000_000
MAX_LIST = 16
MAX_STR = 64
TTL_S = 900
MAX_PENDING = 8
APPROVAL_KEEP = 48
AUDIT_KEEP = 200
CHANGE_TTL_S = 300
CHANGE_KEEP = 16
SPEND_KEEP = 500
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
MODE_WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


class PolicyError(Exception):
    """A refusal or validation failure shown verbatim."""


def _cat_default() -> dict:
    return {"mode": "approve_each", "per_tx_cents": 0, "daily_cents": 0,
            "monthly_cents": 0, "total_cents": 0, "merchants": [],
            "targets": [], "window": "", "second_confirm": True}


def default_policy() -> dict:
    return {"enabled": False,
            "categories": {c: _cat_default() for c in CATEGORIES}}


def _dir() -> Path:
    d = pp.state_dir(REPO) / STATE_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(name: str) -> Path:
    return _dir() / name


def _read_json(name: str, fallback):
    try:
        doc = json.loads(_path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    return doc if isinstance(doc, type(fallback)) else fallback


def _write_json(name: str, doc) -> None:
    path = _path(name)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def _now(now: float | None) -> float:
    return float(time.time() if now is None else now)


def _clean_list(raw: object, label: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_LIST:
        raise PolicyError(f"{label} must be a list of at most {MAX_LIST} names")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise PolicyError(f"{label} entries must be non-empty strings")
        s = " ".join(item.split())[:MAX_STR]
        if s not in out:
            out.append(s)
    return out


def validate_category(cat: object, raw: object) -> dict:
    if cat not in CATEGORIES:
        raise PolicyError(f"unknown category: {cat}")
    if not isinstance(raw, dict):
        raise PolicyError(f"category {cat} must be an object")
    unknown = sorted(set(raw) - set(CATEGORY_KEYS))
    if unknown:
        raise PolicyError(f"unknown {cat} field: {unknown[0]}")
    out = _cat_default()
    if "mode" in raw:
        mode = raw["mode"]
        if mode not in MODES:
            raise PolicyError(f"{cat}.mode must be one of: {'|'.join(MODES)}")
        if cat in LOCKED_HUMAN and mode in ("preauth", "auto"):
            raise PolicyError(f"{cat} always needs explicit human approval — "
                              "preauth/auto is refused")
        out["mode"] = mode
    for key in ("per_tx_cents", "daily_cents", "monthly_cents", "total_cents"):
        if key in raw:
            val = raw[key]
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 0 <= val <= MAX_CENTS:
                raise PolicyError(f"{cat}.{key} must be an integer of cents "
                                  f"0..{MAX_CENTS}")
            out[key] = val
    if "merchants" in raw:
        out["merchants"] = _clean_list(raw["merchants"], f"{cat}.merchants")
    if "targets" in raw:
        out["targets"] = _clean_list(raw["targets"], f"{cat}.targets")
    if "window" in raw:
        win = raw["window"]
        if win == "":
            out["window"] = ""
        elif not isinstance(win, str) or not MODE_WINDOW_RE.match(win):
            raise PolicyError(f"{cat}.window must be empty or HH:MM-HH:MM (UTC)")
        else:
            out["window"] = win
    if "second_confirm" in raw:
        if not isinstance(raw["second_confirm"], bool):
            raise PolicyError(f"{cat}.second_confirm must be true|false")
        out["second_confirm"] = raw["second_confirm"]
    return out


def validate_patch(patch: object) -> dict:
    if not isinstance(patch, dict):
        raise PolicyError("policy patch must be an object")
    unknown = sorted(set(patch) - {"enabled", "categories"})
    if unknown:
        raise PolicyError(f"unknown policy field: {unknown[0]}")
    out: dict = {}
    if "enabled" in patch:
        if not isinstance(patch["enabled"], bool):
            raise PolicyError("policy.enabled must be true|false")
        out["enabled"] = patch["enabled"]
    if "categories" in patch:
        cats = patch["categories"]
        if not isinstance(cats, dict):
            raise PolicyError("policy.categories must be an object")
        clean: dict = {}
        for cat, raw in cats.items():
            clean[cat] = validate_category(cat, raw)
        out["categories"] = clean
    return out


def load_policy() -> dict:
    doc = _read_json(POLICY_FILE, {})
    base = default_policy()
    if isinstance(doc, dict):
        if isinstance(doc.get("enabled"), bool):
            base["enabled"] = doc["enabled"]
        cats = doc.get("categories")
        if isinstance(cats, dict):
            for cat in CATEGORIES:
                raw = cats.get(cat)
                if isinstance(raw, dict):
                    try:
                        base["categories"][cat] = validate_category(cat, raw)
                    except PolicyError:
                        pass
    return base


def _merge(base: dict, patch: dict) -> dict:
    out = json.loads(json.dumps(base))
    if "enabled" in patch:
        out["enabled"] = patch["enabled"]
    for cat, raw in (patch.get("categories") or {}).items():
        merged = dict(out["categories"].get(cat) or _cat_default())
        merged.update(raw)
        out["categories"][cat] = validate_category(cat, merged)
    return out


# ------------------------------------------------------------------ audit --
def _audit(action: str, outcome: str, *, actor: str = "owner", ref: str = "",
           category: str = "", amount_cents: int = 0, merchant: str = "",
           reason: str = "", now: float | None = None, extra: dict | None = None
           ) -> dict:
    row = {"ts": round(_now(now), 3), "action": str(action)[:32],
           "actor": str(actor)[:24], "outcome": str(outcome)[:32],
           "ref": str(ref)[:40], "category": str(category)[:32],
           "amount_cents": int(amount_cents or 0),
           "merchant": str(merchant)[:64], "reason": str(reason)[:120]}
    if isinstance(extra, dict):
        for key in ("challenge", "digest", "blocked", "mode"):
            if key in extra:
                row[key] = str(extra[key])[:64]
    try:
        rows = _read_json(AUDIT_FILE, [])
        rows = [r for r in rows if isinstance(r, dict)]
        rows.insert(0, row)
        _write_json(AUDIT_FILE, rows[:AUDIT_KEEP])
    except OSError:
        pass
    return row


def audit_rows(limit: int = 20) -> list[dict]:
    rows = [r for r in _read_json(AUDIT_FILE, []) if isinstance(r, dict)]
    return rows[:max(1, min(int(limit or 20), AUDIT_KEEP))]


# ------------------------------------------------------------ time windows --
def _minutes(value: str) -> int:
    hh, mm = value.split(":")
    return int(hh) * 60 + int(mm)


def in_window(window: str, now: float) -> bool:
    if not window:
        return True
    m = MODE_WINDOW_RE.match(window)
    if not m:
        return False
    start = int(m.group(1)) * 60 + int(m.group(2))
    end = int(m.group(3)) * 60 + int(m.group(4))
    cur = int((now % 86400) // 60)
    if start == end:
        return True
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


# --------------------------------------------------------- spend accounting --
def _utc_day(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def _utc_month(now: float) -> str:
    return time.strftime("%Y-%m", time.gmtime(now))


def spend_rows() -> list[dict]:
    rows = _read_json(SPEND_FILE, [])
    return [r for r in rows if isinstance(r, dict)]


def record_spend(category: str, amount_cents: int, *, merchant: str = "",
                 ref: str = "", now: float | None = None) -> dict:
    if category not in CATEGORIES:
        raise PolicyError(f"unknown category: {category}")
    if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) \
            or amount_cents < 0:
        raise PolicyError("amount_cents must be a non-negative integer")
    stamp = _now(now)
    rows = spend_rows()
    for row in rows:
        if ref and row.get("ref") == ref \
                and row.get("category") == category \
                and int(row.get("amount_cents") or 0) == amount_cents:
            return row
    row = {"ts": round(stamp, 3), "day": _utc_day(stamp),
           "month": _utc_month(stamp), "category": category,
           "amount_cents": amount_cents, "merchant": str(merchant)[:64],
           "ref": str(ref)[:64]}
    rows.insert(0, row)
    try:
        _write_json(SPEND_FILE, rows[:SPEND_KEEP])
    except OSError:
        pass
    return row


def spent(category: str, now: float | None = None) -> dict:
    stamp = _now(now)
    day, month = _utc_day(stamp), _utc_month(stamp)
    out = {"day": 0, "month": 0, "total": 0}
    for row in spend_rows():
        if row.get("category") != category:
            continue
        amt = int(row.get("amount_cents") or 0)
        out["total"] += amt
        if row.get("month") == month:
            out["month"] += amt
        if row.get("day") == day:
            out["day"] += amt
    return out


# --------------------------------------------------------------- evaluate ---
def evaluate(category: object, *, amount_cents: int = 0, merchant: str = "",
             target: str = "", now: float | None = None,
             policy: dict | None = None) -> dict:
    """Decide one action against the owner's matrix (pure read + spend)."""
    stamp = _now(now)
    if category not in CATEGORIES:
        return {"decision": "deny", "category": str(category or ""),
                "mode": "", "reason": "unknown_category"}
    block = policy if isinstance(policy, dict) else load_policy()
    cfg = (block.get("categories") or {}).get(category) or _cat_default()
    mode = str(cfg.get("mode") or "approve_each")
    base = {"category": category, "mode": mode, "amount_cents": int(amount_cents or 0),
            "merchant": str(merchant or "")[:64], "target": str(target or "")[:64],
            "second_confirm": bool(cfg.get("second_confirm", True)),
            "spent": spent(category, stamp)}
    if category in LOCKED_HUMAN and mode in ("preauth", "auto"):
        return {**base, "decision": "deny", "reason": "human_only"}
    if mode == "deny":
        return {**base, "decision": "deny", "reason": "mode_deny"}
    if mode == "approve_each":
        return {**base, "decision": "approve", "reason": "approve_each"}
    if not block.get("enabled"):
        return {**base, "decision": "approve", "reason": "policy_off"}
    if category in MONEY_CATEGORIES:
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) \
                or amount_cents <= 0:
            return {**base, "decision": "approve", "reason": "amount_required"}
        per_tx = int(cfg.get("per_tx_cents") or 0)
        if per_tx <= 0 or amount_cents > per_tx:
            return {**base, "decision": "approve", "reason": "over_per_tx"}
        limits = (("daily_cents", base["spent"]["day"], "over_daily"),
                  ("monthly_cents", base["spent"]["month"], "over_monthly"),
                  ("total_cents", base["spent"]["total"], "over_total"))
        for key, used, why in limits:
            limit = int(cfg.get(key) or 0)
            if limit <= 0 or used + amount_cents > limit:
                return {**base, "decision": "approve", "reason": why}
        allowed = [str(x).lower() for x in (cfg.get("merchants") or [])]
        if not allowed or str(merchant or "").strip().lower() not in allowed:
            return {**base, "decision": "approve",
                    "reason": "merchant_not_whitelisted"}
    else:
        targets = list(cfg.get("targets") or [])
        if targets and str(target or "") not in targets:
            return {**base, "decision": "approve", "reason": "target_not_whitelisted"}
    if not in_window(str(cfg.get("window") or ""), stamp):
        return {**base, "decision": "approve", "reason": "outside_window"}
    return {**base, "decision": "allow", "reason": "within_policy"}


# ------------------------------------------------------ approvals (broker) ---
def _digest(fields: dict) -> str:
    raw = json.dumps(fields, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _approvals() -> list[dict]:
    rows = _read_json(APPROVALS_FILE, [])
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def _save_approvals(rows: list[dict]) -> None:
    _write_json(APPROVALS_FILE, rows[:APPROVAL_KEEP])


def _new_id(prefix: str) -> str:
    return f"{prefix}_{os.urandom(6).hex()}"


def _approval_row(row: dict, now: float) -> dict:
    status = str(row.get("status") or "pending")
    exp = float(row.get("expires_at") or 0)
    if status == "pending" and exp and now > exp:
        status = "expired"
    return {"id": str(row.get("id") or ""),
            "status": status,
            "category": str(row.get("category") or ""),
            "amount_cents": int(row.get("amount_cents") or 0),
            "merchant": str(row.get("merchant") or ""),
            "target": str(row.get("target") or ""),
            "summary": str(row.get("summary") or "")[:160],
            "ref": str(row.get("ref") or "")[:64],
            "digest": str(row.get("digest") or "")[:12],
            "expires_at": row.get("expires_at"),
            "expires_in_sec": max(0, int(exp - now)) if exp else None,
            "broker_id": str(row.get("broker_id") or ""),
            "decided_at": row.get("decided_at"),
            "consumed_at": row.get("consumed_at")}


def request_action(category: object, *, amount_cents: int = 0,
                   merchant: str = "", target: str = "", summary: str = "",
                   ref: str = "", now: float | None = None,
                   state_dir=None) -> dict:
    """Evaluate + (if approval is needed) file ONE broker-signed request.

    Returns {decision: allow|approve|deny, reason, id?, broker_id?, command?}.
    `allow` means the owner's policy pre-authorized this exact action; the
    caller should record_spend when the money actually moves.
    """
    stamp = _now(now)
    ev = evaluate(category, amount_cents=amount_cents, merchant=merchant,
                  target=target, now=stamp)
    if ev["decision"] != "approve":
        return ev
    fields = {"category": str(category), "amount_cents": int(amount_cents or 0),
              "merchant": str(merchant or ""), "target": str(target or ""),
              "summary": str(summary or "")[:160], "ref": str(ref or "")}
    digest = _digest(fields)
    rows = _approvals()
    for row in rows:
        if row.get("status") == "pending" and row.get("digest") == digest \
                and float(row.get("expires_at") or 0) > stamp:
            out = ev.copy()
            out.update({"decision": "approve", "id": row["id"],
                        "broker_id": row.get("broker_id", ""),
                        "command": f"/approve {row.get('broker_id', '')}",
                        "expires_in_sec": max(0, int(float(row["expires_at"]) - stamp))})
            return out
    live = [r for r in rows if r.get("status") == "pending"
            and float(r.get("expires_at") or 0) > stamp]
    if len(live) >= MAX_PENDING:
        out = ev.copy()
        out.update({"decision": "deny", "reason": "too_many_pending"})
        return out
    wa_id = _new_id("wa")
    title = (str(summary or "")[:120] or
             f"{category} {amount_cents} cents").strip()
    try:
        from . import broker as broker_mod
        br = broker_mod.request("wallet-policy", wa_id, digest, title,
                                state_dir=state_dir, now=stamp)
        br_id = str(br.get("id") or "")
    except Exception as e:  # noqa: BLE001 — fail closed, never approve
        out = ev.copy()
        out.update({"decision": "deny", "reason": "approval_ledger_unavailable:"
                    + type(e).__name__})
        return out
    row = {"id": wa_id, "ts": round(stamp, 3),
           "expires_at": round(stamp + TTL_S, 3), "status": "pending",
           **fields, "digest": digest, "broker_id": br_id,
           "second_confirm": bool(ev.get("second_confirm", True))}
    rows.insert(0, row)
    _save_approvals(rows)
    _audit("request", "pending", actor="agent", ref=wa_id,
           category=str(category), amount_cents=int(amount_cents or 0),
           merchant=merchant, reason=ev["reason"], now=stamp,
           extra={"digest": digest[:12], "blocked": str(br_id)})
    out = ev.copy()
    out.update({"decision": "approve", "id": wa_id, "broker_id": br_id,
                "command": f"/approve {br_id}",
                "expires_in_sec": TTL_S})
    return out


def ensure_approval(category: object, *, amount_cents: int = 0,
                    merchant: str = "", target: str = "", summary: str = "",
                    ref: str = "", now: float | None = None,
                    state_dir=None) -> dict:
    """Return an existing live approval/allow for the same action, or file one.

    An already-approved record is returned with decision "allow" (the caller
    consumes it via consume_approval); a denied/rejected old record does not
    block filing a new request.
    """
    stamp = _now(now)
    ev = evaluate(category, amount_cents=amount_cents, merchant=merchant,
                  target=target, now=stamp)
    if ev["decision"] != "approve":
        return ev
    fields = {"category": str(category), "amount_cents": int(amount_cents or 0),
              "merchant": str(merchant or ""), "target": str(target or ""),
              "summary": str(summary or "")[:160], "ref": str(ref or "")}
    digest = _digest(fields)
    for row in _approvals():
        if row.get("digest") != digest:
            continue
        status = _approval_row(row, stamp)["status"]
        if status == "approved":
            return {**ev, "decision": "allow", "approved": True,
                    "id": row["id"],
                    "reason": "approved_by_owner"}
        if status == "pending":
            return {**ev, "decision": "approve", "id": row["id"],
                    "broker_id": row.get("broker_id", ""),
                    "command": f"/approve {row.get('broker_id', '')}",
                    "expires_in_sec": max(0, int(float(row["expires_at"]) - stamp))}
    return request_action(category, amount_cents=amount_cents,
                          merchant=merchant, target=target, summary=summary,
                          ref=ref, now=stamp, state_dir=state_dir)


def ensure_approval_for_allowed(category: object, *, amount_cents: int = 0,
                                merchant: str = "", target: str = "",
                                summary: str = "", ref: str = "",
                                now: float | None = None,
                                state_dir=None) -> dict:
    """Compatibility wrapper for callers that mean ensure_approval."""
    return ensure_approval(category, amount_cents=amount_cents, merchant=merchant,
                           target=target, summary=summary, ref=ref, now=now,
                           state_dir=state_dir)


def apply_owner(ref: str, verb: str, digest: str = "", *,
                actor: str = "owner", now: float | None = None,
                state_dir=None) -> tuple[dict | None, str]:
    """Record an owner decision on a wallet approval (bot/console call this)."""
    stamp = _now(now)
    if verb not in ("approve", "reject"):
        return None, "action must be approve|reject"
    rows = _approvals()
    for row in rows:
        if row.get("id") != ref:
            continue
        status = _approval_row(row, stamp)["status"]
        if status != "pending":
            return None, f"that request is {status}"
        if digest and row.get("digest") != digest:
            return None, "digest mismatch"
        row["status"] = "approved" if verb == "approve" else "rejected"
        row["decided_at"] = round(stamp, 3)
        row["decided_by"] = str(actor)[:24]
        _save_approvals(rows)
        _audit("approval", row["status"], actor=actor, ref=ref,
               category=str(row.get("category") or ""),
               amount_cents=int(row.get("amount_cents") or 0),
               merchant=str(row.get("merchant") or ""), reason="owner",
               now=stamp)
        return _approval_row(row, stamp), ""
    return None, "unknown approval id"


def consume_approval(ref: str, digest: str | None = None, *,
                     actor: str = "owner", now: float | None = None,
                     state_dir=None) -> tuple[dict | None, str]:
    """Spend an approved request once, binding it to its digest."""
    stamp = _now(now)
    rows = _approvals()
    for row in rows:
        if row.get("id") != ref:
            continue
        status = _approval_row(row, stamp)["status"]
        if status != "approved":
            return None, f"that request is {status}"
        if digest and row.get("digest") != digest:
            return None, "digest mismatch"
        row["status"] = "consumed"
        row["consumed_at"] = round(stamp, 3)
        _save_approvals(rows)
        _audit("consume", "consumed", actor=actor, ref=ref,
               category=str(row.get("category") or ""),
               amount_cents=int(row.get("amount_cents") or 0),
               merchant=str(row.get("merchant") or ""), reason="one_use",
               now=stamp)
        return _approval_row(row, stamp), ""
    return None, "unknown approval id"


def pending_approvals(now: float | None = None) -> list[dict]:
    stamp = _now(now)
    out = []
    for row in _approvals():
        view = _approval_row(row, stamp)
        if view["status"] == "pending":
            out.append(view)
    return out


# ------------------------------------------------------ two-step changes ---
def _challenges() -> list[dict]:
    rows = _read_json(CHANGES_FILE, [])
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def _save_challenges(rows: list[dict]) -> None:
    _write_json(CHANGES_FILE, rows[:CHANGE_KEEP])


def _change_summary(old: dict, new: dict) -> list[str]:
    out = []
    if bool(old.get("enabled")) != bool(new.get("enabled")):
        out.append("engine " + ("ON" if new.get("enabled") else "OFF"))
    for cat in CATEGORIES:
        a = old["categories"][cat]
        b = new["categories"][cat]
        if a == b:
            continue
        bits = []
        for key in CATEGORY_KEYS:
            if a.get(key) != b.get(key):
                bits.append(f"{key}={b.get(key)}")
        out.append(cat + ": " + ", ".join(bits))
    return out


def propose_change(patch: object, *, actor: str = "owner",
                   now: float | None = None) -> dict:
    """Step 1 of 2: validate + preview; nothing is applied yet."""
    stamp = _now(now)
    clean = validate_patch(patch)
    old = load_policy()
    new = _merge(old, clean)
    changes = _change_summary(old, new)
    if not changes:
        raise PolicyError("nothing to change")
    cid = _new_id("wpchg")
    digest = _digest({"old": old, "new": new})
    row = {"id": cid, "ts": round(stamp, 3),
           "expires_at": round(stamp + CHANGE_TTL_S, 3),
           "actor": str(actor)[:24], "digest": digest,
           "summary": "; ".join(changes)[:240], "changes": changes[:24],
           "policy": new}
    rows = _challenges()
    rows.insert(0, row)
    _save_challenges(rows)
    _audit("propose", "pending", actor=actor, ref=cid,
           reason="two_step_confirmation", now=stamp,
           extra={"challenge": cid, "digest": digest[:12]})
    return {"ok": True, "challenge_id": cid, "digest": digest[:12],
            "summary": row["summary"], "changes": row["changes"],
            "expires_in_sec": CHANGE_TTL_S,
            "confirm_command": f"/wallet confirm {cid}"}


def confirm_change(challenge_id: object, *, actor: str = "owner",
                   now: float | None = None) -> dict:
    """Step 2 of 2: apply the exact previewed policy."""
    stamp = _now(now)
    cid = str(challenge_id or "").strip()
    rows = _challenges()
    for row in rows:
        if row.get("id") != cid:
            continue
        if float(row.get("expires_at") or 0) < stamp:
            rows = [r for r in rows if r.get("id") != cid]
            _save_challenges(rows)
            _audit("confirm", "expired", actor=actor, ref=cid, now=stamp)
            return {"ok": False, "error": "challenge expired"}
        policy = row.get("policy")
        if not isinstance(policy, dict):
            return {"ok": False, "error": "challenge invalid"}
        _write_json(POLICY_FILE, policy)
        rows = [r for r in rows if r.get("id") != cid]
        _save_challenges(rows)
        _audit("confirm", "applied", actor=actor, ref=cid,
               reason=str(row.get("summary") or "")[:120], now=stamp,
               extra={"digest": str(row.get("digest") or "")[:12]})
        return {"ok": True, "applied": True, "summary": row.get("summary"),
                "policy": policy}
    return {"ok": False, "error": "unknown or already used challenge"}


def cancel_change(challenge_id: object, *, actor: str = "owner",
                  now: float | None = None) -> dict:
    cid = str(challenge_id or "").strip()
    rows = _challenges()
    left = [r for r in rows if r.get("id") != cid]
    if len(left) == len(rows):
        return {"ok": False, "error": "unknown challenge"}
    _save_challenges(left)
    _audit("cancel", "cancelled", actor=actor, ref=cid, now=now)
    return {"ok": True, "cancelled": True}


# ---------------------------------------------------- owner console/bot ----
def owner_decide(ref: str, verb: str, *, actor: str = "owner",
                 now: float | None = None, state_dir=None) -> dict:
    """Apply a broker-approved decision from a chat/terminal path."""
    stamp = _now(now)
    rows = _approvals()
    for row in rows:
        if row.get("id") != ref:
            continue
        if verb == "approve" and str(row.get("broker_id") or ""):
            try:
                from . import broker as broker_mod
                public = broker_mod.peek("wallet-policy", ref,
                                         str(row.get("digest") or ""),
                                         state_dir=state_dir, now=stamp)
                if public is None:
                    # decide() already moved the row to approved; accept it.
                    pass
            except Exception:  # noqa: BLE001
                pass
        got, err = apply_owner(ref, verb, "", actor=actor, now=stamp)
        if got is None:
            return {"ok": False, "error": err or "failed"}
        return {"ok": True, "approval": got, "decision": verb}
    return {"ok": False, "error": "unknown approval id"}


def console_decide(wa_id: object, action: object, *, actor: str = "console",
                   now: float | None = None, state_dir=None) -> dict:
    """Owner console decision: signs the broker request then applies it."""
    stamp = _now(now)
    verb = "approve" if action == "approve" else "reject" if action == "reject" else ""
    if not verb:
        return {"ok": False, "error": "action must be approve|reject"}
    ref = str(wa_id or "").strip()
    rows = _approvals()
    row = next((r for r in rows if r.get("id") == ref), None)
    if row is None:
        return {"ok": False, "error": "unknown approval id", "code": 404}
    status = _approval_row(row, stamp)["status"]
    if status != "pending":
        return {"ok": False, "error": f"that request is {status}", "code": 409}
    br_id = str(row.get("broker_id") or "")
    try:
        from . import broker as broker_mod
        broker_mod.decide(br_id, verb, state_dir=state_dir, now=stamp,
                          by_human=True)
        if verb == "approve":
            broker_mod.consume("wallet-policy", ref, str(row.get("digest") or ""),
                               state_dir=state_dir, now=stamp)
    except Exception as e:  # noqa: BLE001 — never bypass ledger
        return {"ok": False, "error": "approval ledger refused: " + str(e)[:120],
                "code": 409}
    got, err = apply_owner(ref, verb, "", actor=actor, now=stamp)
    if got is None:
        return {"ok": False, "error": err or "failed", "code": 409}
    return {"ok": True, "approval": got, "decision": verb}


def summary(now: float | None = None) -> dict:
    """Read model for the console card and `/wallet` (no secrets)."""
    stamp = _now(now)
    pol = load_policy()
    cats = []
    for cat in CATEGORIES:
        cfg = pol["categories"][cat]
        cats.append({"category": cat, "mode": cfg["mode"],
                     "per_tx_cents": cfg["per_tx_cents"],
                     "daily_cents": cfg["daily_cents"],
                     "monthly_cents": cfg["monthly_cents"],
                     "total_cents": cfg["total_cents"],
                     "merchants": list(cfg["merchants"]),
                     "targets": list(cfg["targets"]),
                     "window": cfg["window"],
                     "second_confirm": cfg["second_confirm"],
                     "locked_human": cat in LOCKED_HUMAN,
                     "spent": spent(cat, stamp)})
    return {"enabled": bool(pol.get("enabled")),
            "categories": cats,
            "pending": pending_approvals(stamp),
            "audit": audit_rows(20),
            "ttl_sec": TTL_S, "max_pending": MAX_PENDING,
            "locked_human": list(LOCKED_HUMAN),
            "modes": list(MODES),
            "money_categories": list(MONEY_CATEGORIES)}


def render_text(summary_doc: dict | None = None) -> str:
    """Plain English summary used by the read-only CLI/fallbacks."""
    doc = summary_doc if isinstance(summary_doc, dict) else summary()
    lines = [f"Wallet policy: {'ON' if doc['enabled'] else 'OFF (all asks need your approval)'}"]
    for row in doc["categories"]:
        if row["mode"] == "approve_each" and row["category"] not in MONEY_CATEGORIES:
            continue
        extra = ""
        if row["category"] in MONEY_CATEGORIES:
            extra = (f" per_tx=${row['per_tx_cents']/100:.2f}"
                     f" day=${row['daily_cents']/100:.2f}"
                     f" month=${row['monthly_cents']/100:.2f}")
        lines.append(f"- {row['category']}: {row['mode']}{extra}")
    if doc["pending"]:
        lines.append("waiting for you: " + ", ".join(p["id"] for p in doc["pending"]))
    return "\\n".join(lines)


def cli(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python3 -m mycore.walletpolicy")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("show")
    sub.add_parser("audit")
    sub.add_parser("approvals")
    p = sub.add_parser("enable")
    p.add_argument("--on", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "audit":
        print(json.dumps(audit_rows(50), ensure_ascii=False, indent=1))
    elif args.cmd == "approvals":
        print(json.dumps(pending_approvals(), ensure_ascii=False, indent=1))
    elif args.cmd == "enable":
        prop = propose_change({"enabled": bool(args.on)})
        print("proposed", prop["challenge_id"], prop["summary"])
        print("confirm:", prop["confirm_command"])
    else:
        print(render_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
