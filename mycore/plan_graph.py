"""Plan DAG validation, execution and checkpoint/resume (SSOT Phase C).

Steps have an id, an action label, optional depends_on list, resource (for
serializing conflicting steps), retries and risk. A plan is rejected on
duplicate/missing ids, unknown dependencies, cycles, bad risk/retry values or
too many steps. Execution runs ready steps in deterministic order, retries
failed/unevidenced steps within the limit, stops on first permanent failure,
requires evidence for each step and verifies the plan with the caller's
verify_fn before reporting done (otherwise unverified). Optional JSON
checkpoint (0600) allows resuming without repeating completed steps. English
source; no step inputs/secrets are written into the audit.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

MAX_STEPS = 50
RISKS = ("low", "medium", "high")
STATUSES = ("pending", "done", "failed")


class PlanError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def validate_plan(steps, *, max_steps: int = MAX_STEPS) -> list[dict]:
    if not isinstance(steps, list) or not steps:
        raise PlanError("empty_plan")
    if len(steps) > max_steps:
        raise PlanError("too_many_steps")
    ids = set()
    clean = []
    for raw in steps:
        if not isinstance(raw, dict):
            raise PlanError("bad_step")
        sid = str(raw.get("id") or "").strip()
        if not sid or len(sid) > 60 or sid in ids:
            raise PlanError("bad_step_id")
        ids.add(sid)
        action = str(raw.get("action") or "").strip()
        if not action or len(action) > 120:
            raise PlanError("bad_action")
        deps = raw.get("depends_on") or []
        if not isinstance(deps, (list, tuple)) or len(deps) > 20:
            raise PlanError("bad_depends_on")
        deps = [str(d) for d in deps]
        if len(set(deps)) != len(deps):
            raise PlanError("bad_depends_on")
        risk = str(raw.get("risk") or "low")
        if risk not in RISKS:
            raise PlanError("bad_risk")
        try:
            retries = int(raw.get("retries", 0) or 0)
        except (TypeError, ValueError):
            raise PlanError("bad_retries") from None
        if isinstance(raw.get("retries", 0), bool) or not 0 <= retries <= 3:
            raise PlanError("bad_retries")
        idem = raw.get("idempotent", True)
        if not isinstance(idem, bool):
            raise PlanError("bad_idempotent")
        clean.append({"id": sid, "action": action, "depends_on": deps,
                      "resource": str(raw.get("resource") or "")[:60],
                      "risk": risk, "retries": retries,
                      "idempotent": idem})
    for row in clean:
        for d in row["depends_on"]:
            if d not in ids or d == row["id"]:
                raise PlanError("unknown_dependency")
    # cycle check (Kahn)
    indeg = {r["id"]: len(r["depends_on"]) for r in clean}
    adj = {r["id"]: [] for r in clean}
    for r in clean:
        for d in r["depends_on"]:
            adj[d].append(r["id"])
    queue = [sid for sid, n in indeg.items() if n == 0]
    seen = 0
    while queue:
        cur = queue.pop(0)
        seen += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if seen != len(clean):
        raise PlanError("cycle")
    return clean


def _save_state(path, state) -> None:
    if path is None:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(state, ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def execute_plan(steps, run_fn, *, verify_task=None, max_steps: int = MAX_STEPS,
                 state_path=None, now=None, resume=False,
                 max_runs: int | None = None) -> dict:
    if not callable(run_fn):
        raise PlanError("bad_runner")
    clean = validate_plan(steps, max_steps=max_steps)
    by_id = {r["id"]: r for r in clean}
    if max_runs is None:
        max_runs = 200
    if isinstance(max_runs, bool) or not isinstance(max_runs, int) \
            or not 1 <= max_runs <= 10000:
        raise PlanError("bad_max_runs")
    stamp = now or time.time
    if resume and state_path is not None:
        try:
            state = json.loads(Path(state_path).read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                state = {}
        except (OSError, ValueError):
            state = {}
    else:
        state = {}
    status = state.get("status") if isinstance(state.get("status"), dict) else {}
    evidence = state.get("evidence") if isinstance(state.get("evidence"), list) else []
    attempts = state.get("attempts") if isinstance(state.get("attempts"), dict) else {}
    audit = state.get("audit") if isinstance(state.get("audit"), list) else []
    sig = [[r["id"], r["action"], list(r["depends_on"]), bool(r["idempotent"])]
           for r in clean]
    # reset unknown/stale entries from a changed plan
    for sid in list(status):
        if sid not in by_id:
            status.pop(sid, None)
    if state.get("plan_sig") != sig:
        status = {}
        evidence = []
        attempts = {}
        audit = []
        runs_total = 0
    else:
        runs_total = int(state.get("runs_total") or 0)
    done_ids = {sid for sid, s in status.items() if s == "done"}
    uncertain_ids = {sid for sid, s in status.items() if s == "uncertain"}
    run_count = 0
    budget_hit = False
    while True:
        ready = [r for r in clean
                 if r["id"] not in done_ids
                 and status.get(r["id"]) not in ("failed", "uncertain")
                 and all(d in done_ids for d in r["depends_on"])]
        if not ready:
            break
        step = ready[0]
        sid = step["id"]
        tries = int(attempts.get(sid, 0))
        while tries <= step["retries"]:
            if runs_total >= max_runs:
                budget_hit = True
                audit.append({"event": "budget_exhausted", "step": sid,
                              "at": round(float(stamp()), 3)})
                break
            tries += 1
            run_count += 1
            runs_total += 1
            attempts[sid] = tries
            try:
                out = run_fn(dict(step), {"done": sorted(done_ids),
                                          "evidence": list(evidence)})
            except Exception as e:  # noqa: BLE001
                out = {"ok": False, "error": type(e).__name__, "uncertain": True}
            ok = isinstance(out, dict) and out.get("ok") is True
            ev = out.get("evidence") if isinstance(out, dict) else None
            if ok and ev:
                if callable(verify_task):
                    try:
                        ok = bool(verify_task(dict(step), out))
                    except Exception:  # noqa: BLE001
                        ok = False
            else:
                ok = False
            if ok:
                status[sid] = "done"
                done_ids.add(sid)
                evidence.append({"step": sid, "action": step["action"],
                                 "evidence": (dict(ev) if isinstance(ev, dict)
                                              else str(ev)[:200]),
                                 "at": round(float(stamp()), 3)})
                audit.append({"event": "done", "step": sid,
                              "at": round(float(stamp()), 3)})
                break
            uncertain = (isinstance(out, dict)
                         and out.get("uncertain") is True)
            if uncertain and not step["idempotent"]:
                status[sid] = "uncertain"
                uncertain_ids.add(sid)
                audit.append({"event": "uncertain", "step": sid,
                              "at": round(float(stamp()), 3)})
                break
            reason = "verify_failed" if (isinstance(out, dict) and out.get("evidence") and out.get("ok")) else (
                "no_evidence" if isinstance(out, dict) and out.get("ok") else
                str((out or {}).get("error") or "step_failed")[:60])
            audit.append({"event": "attempt_failed", "step": sid,
                          "attempt": tries, "reason": reason,
                          "at": round(float(stamp()), 3)})
            if tries > step["retries"]:
                status[sid] = "failed"
                audit.append({"event": "failed", "step": sid,
                              "at": round(float(stamp()), 3)})
                break
        _save_state(state_path, {
            "plan_sig": sig,
            "status": status, "evidence": evidence, "attempts": attempts,
            "audit": audit[-200:], "runs_total": runs_total})
        if status.get(sid) == "failed" or status.get(sid) == "uncertain" \
                or budget_hit:
            break
    failed = [r["id"] for r in clean if status.get(r["id"]) == "failed"]
    uncertain = [r["id"] for r in clean if status.get(r["id"]) == "uncertain"]
    pending = [r["id"] for r in clean if r["id"] not in done_ids]
    if budget_hit:
        final = "budget_exhausted"
    elif failed:
        final = "failed"
    elif uncertain:
        final = "uncertain"
    elif pending:
        final = "blocked"
    else:
        verified = None
        if callable(verify_task):
            try:
                verified = bool(verify_task({"id": "plan", "action": "plan"},
                                            {"evidence": evidence}))
            except Exception:  # noqa: BLE001
                verified = False
        final = "done" if verified is True else "unverified"
    _save_state(state_path, {
        "plan_sig": sig,
        "status": status, "evidence": evidence, "attempts": attempts,
        "audit": audit[-200:], "runs_total": runs_total, "final": final})
    return {"ok": final == "done", "status": final, "failed": failed,
            "uncertain": uncertain, "pending": pending, "done": sorted(done_ids),
            "evidence": evidence, "audit": audit[-100:],
            "attempts": run_count, "max_runs": max_runs,
            "budget_exhausted": budget_hit}
