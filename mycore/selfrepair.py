"""mycore.selfrepair — scheduled-job diagnosis and owner-approved repair (P1-4).

When a cron/scheduled job fails (a delivery went nowhere, or the scheduler
reported an error), the product derives a readable diagnosis and a concrete,
SAFE repair proposal. Nothing runs silently: a repair is applied only after
the owner approves it in the console (Bearer route); after applying, one
verification run is queued and its outcome recorded on the proposal.

Hard contracts:
  * no shell, no payment, no model call — proposals are bounded structured
    patches over scheduler job fields (retry, pause, resume, reschedule);
  * only the console's approval route applies a plan (no tool wrapper);
  * every plan is bounded and stored under `<state>/selfrepair_plans.json`;
  * diagnosis text is fixed English vocabulary + redacted job excerpt, never
    raw error bodies with potential secrets;
  * cancel / reject / ignore are terminal and never execute anything.

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402
from .redact import mask_secrets

REPO = Path(__file__).resolve().parent.parent
STATE_FILE = "selfrepair_plans.json"
MAX_PLANS = 32
TERMINAL_KEEP = 24
PENDING_KEEP = 12
TERMINAL = ("verified", "verify_failed", "cancelled", "rejected", "applied")
FIX_KINDS = ("retry_now", "pause", "resume", "reschedule", "manual")


def _path() -> Path:
    return pp.state_dir(REPO) / STATE_FILE


def load_plans() -> list[dict]:
    try:
        doc = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [p for p in doc if isinstance(p, dict) and p.get("id")] \
        if isinstance(doc, list) else []


def _save(plans: list[dict]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = [p for p in plans if p.get("status") == "pending"][:PENDING_KEEP]
    terminal = [p for p in plans if p.get("status") != "pending"][:TERMINAL_KEEP]
    path.write_text(json.dumps((pending + terminal)[:MAX_PLANS],
                               ensure_ascii=False, indent=1),
                    encoding="utf-8")


def _excerpt(text: object, limit: int = 120) -> str:
    raw = " ".join(str(text or "").split())
    masked, _ = mask_secrets(raw)
    return masked[:limit]


def diagnose(job: dict, failure: str = "", detail: dict | None = None) -> dict:
    """Deterministic diagnosis + one concrete safe fix for a failed job."""
    failure_l = (str(failure or "") + " " + json.dumps(detail or {},
                                                       ensure_ascii=True)).lower()
    kind = str(job.get("kind") or "prompt")
    if any(k in failure_l for k in ("timeout", "timed out", "deadline")):
        code, summary = "timeout", "the scheduled run timed out"
        fix = {"kind": "retry_now",
               "label": "Retry the job once now; if it times out again, widen the schedule or shorten the task"}
    elif any(k in failure_l for k in ("401", "403", "auth", "token", "denied",
                                      "credential", "unauthorized")):
        code, summary = "auth", "the destination or model rejected the credentials"
        fix = {"kind": "pause",
               "label": "Pause the job and check the credential slot before resuming"}
    elif any(k in failure_l for k in ("no_target", "delivered=none", "not found",
                                      "missing", "unknown target")):
        code, summary = "no_target", "there is no reachable destination for this job"
        fix = {"kind": "manual",
               "label": "Reconnect the channel or set a destination, then retry"}
    elif any(k in failure_l for k in ("429", "rate", "quota", "limit")):
        code, summary = "rate_limit", "the provider rate-limited this run"
        fix = {"kind": "reschedule",
               "label": "Shift the schedule by a few minutes to avoid the rate window"}
    elif any(k in failure_l for k in ("spec", "parse", "invalid", "schedule")):
        code, summary = "invalid_schedule", "the schedule expression is no longer valid"
        fix = {"kind": "manual",
               "label": "Edit the job schedule expression in the console"}
    else:
        code, summary = "unknown", "the run failed before a delivery was observed"
        fix = {"kind": "retry_now",
               "label": "Retry the job once now and inspect the result"}
    return {"code": code, "summary": summary,
            "evidence": _excerpt(failure or "delivery=none"),
            "fix": fix, "job_kind": kind}


def propose(job: dict, failure: str = "", detail: dict | None = None,
            now: float | None = None) -> dict | None:
    """Create (or reuse) a pending repair proposal for `job`."""
    jid = str(job.get("id") or "")
    if not jid:
        return None
    plans = load_plans()
    for p in plans:
        if p.get("status") == "pending" and p.get("job_id") == jid:
            return p
    diag = diagnose(job, failure, detail)
    now = time.time() if now is None else now
    plan = {
        "id": f"sr_{int(now)}-{secrets.token_hex(4)}",
        "job_id": jid,
        "job_label": _excerpt(job.get("name") or job.get("text") or jid, 80),
        "job_kind": diag["job_kind"],
        "diagnosis": diag,
        "fix": diag["fix"],
        "status": "pending",
        "created": now, "updated": now,
        "verify": {"requested_at": None, "result": "", "checked_at": None},
    }
    # Safety: the only patch data ever stored is a small schedule delta for
    # reschedule; no arbitrary text may enter the plan store.
    if plan["fix"].get("kind") == "reschedule":
        plan["fix"]["delta_jitter"] = 300
    _save([plan] + plans)
    return plan


def _find(plans: list[dict], plan_id: str) -> int:
    return next((i for i, p in enumerate(plans) if p.get("id") == plan_id), -1)


def get_plan(plan_id: str) -> dict | None:
    return next((p for p in load_plans() if p.get("id") == plan_id), None)


def cancel_plan(plan_id: str, action: str, now: float | None = None) -> tuple[dict | None, str]:
    """Cancel/reject a pending proposal (never executes anything)."""
    if action not in ("cancel", "reject"):
        return None, "action must be cancel | reject"
    plans = load_plans()
    idx = _find(plans, plan_id)
    if idx < 0:
        return None, "unknown repair plan"
    plan = plans[idx]
    if plan.get("status") != "pending":
        return None, f"plan is already {plan.get('status')}"
    plan["status"] = "cancelled" if action == "cancel" else "rejected"
    plan["updated"] = time.time() if now is None else now
    _save(plans)
    return plan, ""


def approve(plan_id: str, jobs_path: str | Path, now: float | None = None) -> tuple[dict | None, str]:
    """Owner-approved apply. Mutates scheduler jobs through their own module,
    queues ONE verification run, and records the final state. Never runs a
    shell and never pays for anything."""
    from . import scheduler
    now = time.time() if now is None else now
    plans = load_plans()
    idx = _find(plans, plan_id)
    if idx < 0:
        return None, "unknown repair plan"
    plan = plans[idx]
    if plan.get("status") != "pending":
        return None, f"plan is already {plan.get('status')}"
    jobs = scheduler.load_jobs(jobs_path)
    job = scheduler.get_job(jobs, str(plan.get("job_id") or ""))
    if job is None:
        plan["status"] = "rejected"
        plan["updated"] = now
        plan["verify"]["result"] = "job_missing"
        _save(plans)
        return plan, "the job no longer exists"
    kind = str((plan.get("fix") or {}).get("kind") or "manual")
    applied = ""
    if kind == "retry_now":
        scheduler.request_run(jobs, job["id"], now)
        applied = "retry_requested"
    elif kind == "pause":
        scheduler.set_paused(jobs, job["id"], True)
        applied = "paused"
    elif kind == "resume":
        scheduler.set_paused(jobs, job["id"], False)
        applied = "resumed"
        scheduler.request_run(jobs, job["id"], now)
    elif kind == "reschedule":
        # Safe bounded jitter: shift the job's next run by a few minutes via
        # the existing per-job jitter field when the scheduler supports it.
        job["repair_jitter_sec"] = int((plan.get("fix") or {}).get("delta_jitter") or 300)
        scheduler.request_run(jobs, job["id"], now)
        applied = "jittered_retry_requested"
    else:
        plan["status"] = "applied"
        plan["updated"] = now
        plan["verify"]["result"] = "manual_step_only"
        _save(plans)
        return plan, "this proposal is manual guidance only — no automatic change"
    job.setdefault("selfrepair", {})
    job["selfrepair"] = {"plan_id": plan_id, "verify_pending": True,
                         "applied": applied, "at": now}
    try:
        scheduler.save_jobs(jobs_path, jobs)
    except Exception as e:  # noqa: BLE001
        return None, f"could not save jobs ({type(e).__name__})"
    plan["status"] = "applied"
    plan["applied"] = applied
    plan["updated"] = now
    plan["verify"]["requested_at"] = now
    _save(plans)
    return plan, ""


def record_run(job: dict, ok: bool, detail: str = "",
               now: float | None = None) -> dict | None:
    """Called after the verification run: finalize the plan's verify state."""
    info = job.get("selfrepair")
    if not isinstance(info, dict) or not info.get("verify_pending"):
        return None
    plan_id = str(info.get("plan_id") or "")
    plans = load_plans()
    idx = _find(plans, plan_id)
    now = time.time() if now is None else now
    if idx >= 0:
        plan = plans[idx]
        plan["status"] = "verified" if ok else "verify_failed"
        plan["updated"] = now
        plan["verify"].update({
            "result": _excerpt(detail or ("delivered" if ok else "not delivered"), 80),
            "checked_at": now})
        _save(plans)
    job["selfrepair"] = {**info, "verify_pending": False,
                         "verified": bool(ok), "checked_at": now}
    return plans[idx] if idx >= 0 else None


def summarize(limit: int = 20) -> list[dict]:
    return load_plans()[:max(1, int(limit))]
