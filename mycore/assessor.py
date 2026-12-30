"""Typed requirement assessment for evidence-gated completion (SSOT Phase C).

A planner may declare requirements, but completion is decided by an
independent assessor over recorded evidence. The deterministic rules here
never trust a planner/model claim: each typed requirement must be backed by
matching evidence, and manual requirements need an explicit assessor callback.
Unknown or missing evidence remains unmet/unknown (fail-closed).
"""
from __future__ import annotations

import time

MAX_REQUIREMENTS = 32
MAX_TEXT = 500
KINDS = ("file_exists", "file_contains", "text_state", "url_state",
         "device_state", "manual")
NEEDS_TARGET = {"file_exists", "file_contains", "text_state", "url_state",
                "device_state"}
NEEDS_EXPECT = {"file_contains", "text_state", "url_state", "device_state"}


class AssessorError(ValueError):
    pass


def _text(value: object, field: str, cap: int = MAX_TEXT) -> str:
    if not isinstance(value, str):
        raise AssessorError(field + " must be a string")
    s = value.strip()
    if len(s) > cap:
        raise AssessorError(field + " is too long")
    return s


def normalize_requirements(items: object) -> list[dict]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise AssessorError("requirements must be a list")
    if len(items) > MAX_REQUIREMENTS:
        raise AssessorError("too many requirements")
    out: list[dict] = []
    seen: set[str] = set()
    for idx, raw in enumerate(items, 1):
        if not isinstance(raw, dict):
            raise AssessorError("requirement must be an object")
        kind = _text(raw.get("kind"), "kind", 40)
        if kind not in KINDS:
            raise AssessorError("unknown requirement kind: " + kind[:40])
        rid = _text(raw.get("id") or f"req-{idx}", "id", 40)
        if rid in seen:
            raise AssessorError("duplicate requirement id: " + rid)
        seen.add(rid)
        target = _text(raw.get("target") or "", "target", 800)
        expect = raw.get("expect")
        if expect is None:
            expect = ""
        if isinstance(expect, bool):
            expect = "true" if expect else "false"
        elif not isinstance(expect, str):
            expect = str(expect)
        expect = expect.strip()[:MAX_TEXT]
        if kind in NEEDS_TARGET and not target:
            raise AssessorError("target is required for " + kind)
        if kind in NEEDS_EXPECT and not expect:
            raise AssessorError("expect is required for " + kind)
        out.append({"id": rid, "kind": kind, "target": target,
                    "expect": expect,
                    "required": bool(raw.get("required", True))})
    return out


def _evidence_rows(evidence: object) -> list[dict]:
    rows: list[dict] = []
    if not isinstance(evidence, list):
        return rows
    for item in evidence:
        if not isinstance(item, dict):
            continue
        inner = item.get("evidence")
        if isinstance(inner, dict):
            rows.append(inner)
        elif isinstance(inner, list):
            rows.extend(x for x in inner if isinstance(x, dict))
        else:
            rows.append(item)
    return rows


def _matches(evs: list[dict], kind: str, target: str) -> list[dict]:
    hits = []
    for e in evs:
        if str(e.get("kind") or "") != kind:
            continue
        if str(e.get("target") or "") != target:
            continue
        if e.get("ok") is False or e.get("exists") is False:
            continue
        hits.append(e)
    return hits


def _content(e: dict) -> str:
    value = e.get("content")
    if value is None:
        value = e.get("value")
    if value is None:
        value = e.get("text")
    return "" if value is None else str(value)


def _check_one(req: dict, evs: list[dict], assessor_fn) -> dict:
    kind = req["kind"]
    target = req["target"]
    expect = req["expect"]
    row = {"id": req["id"], "kind": kind, "required": req["required"],
           "status": "unknown", "note": ""}
    if kind == "manual":
        if not callable(assessor_fn):
            row["note"] = "assessor_required"
            return row
        try:
            res = assessor_fn(dict(req), list(evs))
        except Exception as exc:  # noqa: BLE001
            row["note"] = "assessor_error:" + type(exc).__name__
            return row
        if isinstance(res, bool):
            ok, note = res, ""
        elif isinstance(res, dict) and isinstance(res.get("ok"), bool):
            ok, note = res["ok"], str(res.get("note") or "")[:MAX_TEXT]
        else:
            row["note"] = "assessor_invalid"
            return row
        row["status"] = "met" if ok else "unmet"
        row["note"] = note
        return row
    hits = _matches(evs, kind, target)
    if kind == "file_exists":
        if hits:
            row["status"] = "met"
        else:
            row["note"] = "no_matching_evidence"
        return row
    for hit in hits:
        content = _content(hit)
        if expect in content or content == expect:
            row["status"] = "met"
            row["note"] = "evidence_matched"
            return row
    row["status"] = "unmet"
    row["note"] = "expectation_not_found" if hits else "no_matching_evidence"
    return row


def assess(requirements: object, evidence: object, *,
           assessor_fn=None, now: float | None = None) -> dict:
    """Assess evidence against requirements; fail closed on missing proof."""
    try:
        reqs = normalize_requirements(requirements)
    except AssessorError as exc:
        return {"ok": False, "status": "unverified", "reason": "bad_requirements",
                "error": str(exc), "requirements": [], "checked_at":
                time.time() if now is None else float(now)}
    stamp = time.time() if now is None else float(now)
    if not reqs:
        return {"ok": False, "status": "unverified",
                "reason": "no_requirements", "requirements": [],
                "met_count": 0, "unmet_count": 0, "unknown_count": 0,
                "checked_at": stamp}
    evs = _evidence_rows(evidence)
    rows = [_check_one(r, evs, assessor_fn) for r in reqs]
    met = sum(1 for r in rows if r["status"] == "met")
    unmet = sum(1 for r in rows if r["status"] == "unmet")
    unknown = sum(1 for r in rows if r["status"] == "unknown")
    required_bad = [r for r in rows if r["required"] and r["status"] != "met"]
    ok = not required_bad
    return {"ok": ok, "status": "verified" if ok else "unverified",
            "reason": "all_met" if ok else "requirements_unmet",
            "requirements": rows, "met_count": met, "unmet_count": unmet,
            "unknown_count": unknown,
            "required_count": sum(1 for r in rows if r["required"]),
            "optional_count": sum(1 for r in rows if not r["required"]),
            "checked_at": stamp}
