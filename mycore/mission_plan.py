"""Link mission records to plan_graph execution (SSOT Phase C E-MISSION-1).

Creates a mission whose tasks mirror validated plan steps, executes the plan
with evidence/retry/checkpoint semantics, updates task statuses and advances
the mission state machine (done only when plan verified done; failures or
unverified runs seal with an evidence pack, never a silent stop).
"""
from __future__ import annotations

import time
from pathlib import Path

from mycore import assessor as assessor_mod
from mycore import engine_router as er
from mycore import mission as mission_mod
from mycore import plan_graph as pg

PLAN_KEY = "plan_graph"


def _engine_dir(registry_path) -> Path:
    return Path(registry_path).resolve().parent


def start_plan_mission(goal: str, steps: list[dict], *, registry_path,
                       budget: dict | None = None,
                       requirements: list[dict] | None = None,
                       mode: str = "auto",
                       now: float | None = None) -> dict:
    clean = pg.validate_plan(steps)
    try:
        clean_reqs = assessor_mod.normalize_requirements(requirements)
    except assessor_mod.AssessorError as exc:
        raise mission_mod.MissionError(str(exc))
    stamp = time.time() if now is None else float(now)
    doc = mission_mod.load(registry_path)
    m = mission_mod.create(doc["missions"], goal,
                           tasks=[s["action"] for s in clean],
                           budget=budget, now=stamp)
    m[PLAN_KEY] = {"steps": clean,
                   "state": str(Path(registry_path).with_name(
                       "mission-" + m["id"] + ".json"))}
    if clean_reqs:
        m["requirements"] = clean_reqs
    try:
        route = er.create_route(m["id"], goal, _engine_dir(registry_path),
                                override=mode, now=stamp)
    except er.RouterError as exc:
        raise mission_mod.MissionError(str(exc))
    m["mode"] = route["mode"]
    m["engine"] = {"mode": route["mode"], "override": route["override"],
                   "reason": route["reason"],
                   "confidence": route["confidence"],
                   "signals": route["signals"]}
    mission_mod.save(registry_path, doc)
    return m


def switch_mission_mode(registry_path, mission_id: str, mode: str, *,
                        now: float | None = None) -> dict:
    stamp = time.time() if now is None else float(now)
    doc = mission_mod.load(registry_path)
    m = mission_mod.find(doc["missions"], str(mission_id or ""))
    if m is None:
        raise mission_mod.MissionError("unknown mission")
    if m.get("state") in mission_mod.TERMINAL_STATES:
        raise mission_mod.MissionError("mission already terminal")
    try:
        route = er.switch_mode(m["id"], mode, _engine_dir(registry_path),
                               now=stamp)
    except er.RouterError as exc:
        raise mission_mod.MissionError(str(exc))
    m["mode"] = route["mode"]
    engine = m.get("engine") if isinstance(m.get("engine"), dict) else {}
    engine.update({"mode": route["mode"], "override": route["override"],
                   "reason": route["reason"]})
    m["engine"] = engine
    m["updated_at"] = stamp
    mission_mod.save(registry_path, doc)
    return route


def run_mission_plan(registry_path, mission_id: str, run_fn, *,
                     verify_task=None, resume: bool = False,
                     assessor_fn=None, now: float | None = None) -> dict:
    stamp = time.time() if now is None else float(now)
    doc = mission_mod.load(registry_path)
    m = mission_mod.find(doc["missions"], str(mission_id or ""))
    if m is None:
        raise mission_mod.MissionError("unknown mission")
    plan = m.get(PLAN_KEY)
    if not isinstance(plan, dict) or not isinstance(plan.get("steps"), list):
        raise mission_mod.MissionError("mission has no plan_graph")
    if m.get("state") in mission_mod.TERMINAL_STATES:
        raise mission_mod.MissionError("mission already terminal")
    if m.get("state") == "planned":
        mission_mod.transition(m, "running", stamp)
    res = pg.execute_plan(plan["steps"], run_fn,
                          verify_task=verify_task,
                          state_path=plan.get("state"), resume=resume,
                          now=lambda: stamp)
    done = set(res.get("done") or [])
    failed = set(res.get("failed") or [])
    step_actions = [s["action"] for s in plan["steps"]]
    for i, task in enumerate(m.get("tasks") or []):
        sid = plan["steps"][i]["id"] if i < len(plan["steps"]) else ""
        if i < len(step_actions):
            task["text"] = step_actions[i]
        if sid in done:
            task["status"] = "done"
        elif sid in failed:
            task["status"] = "blocked"
        elif res.get("status") in ("failed", "uncertain", "budget_exhausted"):
            task["status"] = "blocked"
    ev = [f"{e.get('step')}:{str(e.get('evidence'))[:120]}"
          for e in (res.get("evidence") or []) if isinstance(e, dict)]
    plan["last"] = {"status": res.get("status"),
                    "at": stamp, "attempts": res.get("attempts")}
    assessment = None
    reqs = m.get("requirements") or []
    if res.get("status") == "done" and reqs:
        assessment = assessor_mod.assess(
            reqs, res.get("evidence") or [], assessor_fn=assessor_fn, now=stamp)
        plan["last"]["assessment"] = assessment
        req_lines = ["requirement " + r["id"] + " (" + r["kind"] + "): " +
                     r["status"] for r in assessment.get("requirements") or []]
        if not assessment.get("ok"):
            pack = ev + req_lines + [
                "requirements unverified: " + str(assessment.get("reason") or "")]
            mission_mod.transition(m, "sealed", stamp, evidence=pack,
                                   reason="requirements_unverified")
            mission_mod.save(registry_path, doc)
            return {"ok": False, "mission": m["id"],
                    "mission_state": m["state"], "plan": res,
                    "requirements": assessment}
        ev = ev + req_lines
    if res.get("status") == "done":
        m["evidence"] = ev[:mission_mod.MAX_EVIDENCE]
        mission_mod.transition(m, "done", stamp)
    else:
        pack = ev + [f"plan {res.get('status')}: failed={res.get('failed')} pending={res.get('pending')}"]
        mission_mod.transition(m, "sealed", stamp, evidence=pack,
                               reason=str(res.get("status") or "failed"))
    try:
        er.record_event(m["id"], "run_finished", _engine_dir(registry_path),
                        now=stamp, status=res.get("status"))
    except Exception:  # noqa: BLE001 - routing log is advisory
        pass
    mission_mod.save(registry_path, doc)
    return {"ok": res.get("status") == "done",
            "mission": m["id"], "mission_state": m["state"],
            "plan": res, "requirements": assessment}
