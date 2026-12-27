"""mycore.printjob — OS print subsystem with an owner approval gate (P0).

Printing is an action with physical consequences, so the model can only FILE
a request; the owner approves it in the console (Bearer token), and only then
does this module hand the file to the operating system's own print subsystem:

  * Windows: PowerShell `Start-Process -Verb PrintTo` against a named queue,
    then `Get-Printer` / `Get-PrintJob` for status;
  * macOS/Linux: CUPS `lp` (optionally `-d <printer>`) then `lpstat` for the
    queue/printer state.

Vendor printer apps are never automated. Every outcome is reported with the
subsystem's own words (exit code, queue status) and a job is never called
successful when the spooler refused it or the printer is stopped.

Store: `<state>/desk/print_plans.json` (atomic writes, bounded pending rows).
English-only source (repo i18n policy).
"""
from __future__ import annotations

import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402

STATE_DIR = "desk"
STATE_FILE = "print_plans.json"
TTL_S = 300
MAX_PENDING = 4
TERMINAL_KEEP = 12
REASON_MAX = 160
JOB_TIMEOUT_S = 30.0
ALLOWED_SUFFIXES = (".pdf", ".txt", ".png", ".jpg", ".jpeg")

PENDING = "pending"
APPROVED = "approved"
TERMINAL = ("rejected", "withdrawn", "done", "failed", "expired", "refused",
            "stale")


class PrintError(Exception):
    """A refusal shown verbatim."""


def _path_store() -> Path:
    return pp.state_dir(REPO) / STATE_DIR / STATE_FILE


def _sid() -> str:
    return f"pr_{int(time.time())}_{os.urandom(3).hex()}"


def _clean(value: object, cap: int) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return " ".join(str(value).split())[:cap]


def load_plans() -> list[dict]:
    try:
        doc = json.loads(_path_store().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, list):
        return []
    return [p for p in doc if isinstance(p, dict) and p.get("id")]


def _save(plans: list[dict]) -> None:
    path = _path_store()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plans, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def _trim(plans: list[dict]) -> list[dict]:
    open_rows = [p for p in plans if p.get("status") not in TERMINAL]
    closed = [p for p in plans if p.get("status") in TERMINAL]
    return open_rows + closed[:TERMINAL_KEEP]


def get_plan(plan_id: object) -> dict | None:
    pid = str(plan_id or "").strip()
    if not pid:
        return None
    for p in load_plans():
        if p.get("id") == pid:
            return p
    return None


def row(plan: dict) -> dict:
    return {"id": str(plan.get("id") or ""), "ts": plan.get("ts"),
            "expires_at": plan.get("expires_at"),
            "status": str(plan.get("status") or PENDING),
            "path": str(plan.get("path") or ""),
            "name": str(plan.get("name") or ""),
            "printer": str(plan.get("printer") or ""),
            "copies": int(plan.get("copies") or 1),
            "job_id": str(plan.get("job_id") or ""),
            "result": str(plan.get("result") or ""),
            "verified": bool(plan.get("verified")),
            "reason": str(plan.get("reason") or "")}


def summarize(limit: int = 20) -> list[dict]:
    cap = max(1, min(int(limit or 20), TERMINAL_KEEP + MAX_PENDING))
    return [row(p) for p in load_plans()[:cap]]


def _check_path(path: object, roots: tuple[str, ...] | list[str] | None) -> Path:
    raw = str(path or "").strip()
    if not raw:
        raise PrintError("path is required")
    p = Path(raw).expanduser()
    try:
        p = p.resolve(strict=True)
    except OSError:
        raise PrintError(f"file not found: {raw[:120]}") from None
    if not p.is_file():
        raise PrintError("print target must be a regular file")
    if p.stat().st_size <= 0:
        raise PrintError("print target is empty")
    if p.stat().st_size > 100 * 1024 * 1024:
        raise PrintError("print target is larger than 100 MB")
    if p.suffix.lower() not in ALLOWED_SUFFIXES:
        raise PrintError("can print only: " + ", ".join(ALLOWED_SUFFIXES))
    if roots:
        allowed = False
        for root in roots:
            try:
                p.relative_to(Path(root).resolve())
                allowed = True
                break
            except (ValueError, OSError):
                continue
        if not allowed:
            raise PrintError("print target is outside the allowed folders")
    return p


def _clean_printer(raw: object) -> str:
    name = _clean(raw, 120)
    if name and not re.fullmatch(r"[A-Za-z0-9 _.()#@+:-]{1,120}", name):
        raise PrintError("printer name has unsupported characters")
    return name


def _clean_copies(raw: object) -> int:
    if raw is None:
        return 1
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 20:
        raise PrintError("copies must be an integer in 1..20")
    return raw


def prepare(path: object, printer: object = None, copies: object = 1,
            *, roots: tuple[str, ...] | list[str] | None = None) -> tuple[dict | None, str]:
    """File ONE print request. Nothing is sent to the spooler here."""
    try:
        p = _check_path(path, roots)
        pr = _clean_printer(printer)
        cp = _clean_copies(copies)
    except PrintError as e:
        return None, str(e)
    plans = load_plans()
    pending = [x for x in plans if x.get("status") == PENDING]
    if len(pending) >= MAX_PENDING:
        return None, (f"too many print requests waiting ({MAX_PENDING}) — "
                      "the owner must answer those first")
    if any(x.get("path") == str(p) and x.get("printer") == pr
           and int(x.get("copies") or 1) == cp for x in pending):
        return None, "the same print request is already waiting for the owner"
    now = round(time.time(), 3)
    plan = {"id": _sid(), "ts": now, "expires_at": round(now + TTL_S, 3),
            "status": PENDING, "path": str(p), "name": p.name,
            "printer": pr, "copies": cp}
    plans.insert(0, plan)
    _save(_trim(plans))
    return plan, ""


def withdraw(plan_id: object) -> tuple[bool, str]:
    pid = str(plan_id or "").strip()
    plans = load_plans()
    for p in plans:
        if p.get("id") == pid:
            if p.get("status") != PENDING:
                return False, f"that request is {p.get('status')}, not waiting"
            p["status"] = "withdrawn"
            p["closed_ts"] = round(time.time(), 3)
            _save(_trim(plans))
            return True, ""
    return False, "unknown request id"


def decide(plan_id: object, action: object) -> tuple[dict | None, str]:
    """Owner-only approval/rejection (console route behind the Bearer token)."""
    pid = str(plan_id or "").strip()
    act = str(action or "").strip().lower()
    if act not in ("approve", "reject"):
        return None, "action must be approve or reject"
    plans = load_plans()
    for p in plans:
        if p.get("id") != pid:
            continue
        if p.get("status") != PENDING:
            return None, f"that request is {p.get('status')}, not waiting"
        now = round(time.time(), 3)
        if act == "reject":
            p["status"] = "rejected"
            p["closed_ts"] = now
            p["result"] = "rejected"
            _save(_trim(plans))
            return p, ""
        p["status"] = APPROVED
        p["approved_ts"] = now
        _save(_trim(plans))
        return p, ""
    return None, "unknown request id"


def _finish(plan: dict, state: str, *, reason: str = "", job_id: str = "",
            verified: bool = False, status: str | None = None) -> dict:
    plans = load_plans()
    for p in plans:
        if p.get("id") != plan.get("id"):
            continue
        p["result"] = state
        if status is None:
            status = ("done" if state == "ok" else
                      state if state in ("expired", "stale") else "failed")
        p["status"] = status
        p["closed_ts"] = round(time.time(), 3)
        if reason:
            p["reason"] = _clean(reason, REASON_MAX)
        if job_id:
            p["job_id"] = _clean(job_id, 80)
        p["verified"] = bool(verified)
        plan = p
        _save(_trim(plans))
        break
    model = row(plan)
    model["state"] = state
    return model


def _run(cmd: list[str], timeout: float = JOB_TIMEOUT_S) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {int(timeout)}s"
    except OSError as e:
        return 127, "", f"{type(e).__name__}: {e}"
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _runner(kind: str, cmd: list[str], runner=None) -> tuple[int, str, str]:
    if runner is None:
        return _run(cmd)
    return runner(kind, cmd)


def list_printers(*, runner=None, sys_platform: str | None = None) -> dict:
    """Query the OS print subsystem for queues and the default printer."""
    plat = (sys_platform or sys.platform).lower()
    try:
        if plat.startswith("win"):
            ps = ("$ErrorActionPreference='Stop';"
                  "$d=(Get-CimInstance Win32_Printer | Where-Object {$_.Default -eq $true} "
                  "| Select-Object -ExpandProperty Name -First 1);"
                  "$p=@(Get-Printer | ForEach-Object { @{name=$_.Name; "
                  "status=[string]$_.PrinterStatus; default=($_.Name -eq $d)} });"
                  "ConvertTo-Json -InputObject @{printers=$p; default=[string]$d} "
                  "-Depth 4 -Compress")
            rc, out, err = _runner(
                "list", ["powershell.exe", "-NoProfile", "-NonInteractive",
                         "-Command", ps], runner)
            if rc != 0:
                return {"printers": [], "default": "",
                        "error": (err.strip().splitlines()[-1:] or ["query failed"])[0][:160]}
            doc = json.loads(out or "{}")
            rows = doc.get("printers") or []
            if isinstance(rows, dict):
                rows = [rows]
            return {"printers": [
                {"name": str(r.get("name") or ""),
                 "default": bool(r.get("default")),
                 "status": str(r.get("status") or "")}
                for r in rows if isinstance(r, dict) and r.get("name")],
                "default": str(doc.get("default") or ""), "error": ""}
        if not (shutil.which("lpstat") or shutil.which("lp")):
            return {"printers": [], "default": "",
                    "error": "CUPS tools missing (lpstat/lp not found)"}
        default = ""
        which = shutil.which("lpstat")
        if which:
            rc, out, _err = _runner("default", [which, "-d"], runner)
            m = re.search(r"system default destination:\s*(\S+)", out or "")
            if m:
                default = m.group(1).strip()
        rows: list[dict] = []
        if which:
            rc, out, _err = _runner("list", [which, "-a"], runner)
            for line in (out or "").splitlines():
                m = re.match(r"^(\S+)\s+(.*)$", line.strip())
                if m:
                    rows.append({"name": m.group(1),
                                 "status": m.group(2).strip()[:80],
                                 "default": m.group(1) == default})
        elif shutil.which("lp"):
            rc, out, _err = _runner("list", [shutil.which("lp"), "-d"], runner)
            for line in (out or "").splitlines():
                if ":" in line:
                    rows.append({"name": line.split(":", 1)[0].strip(),
                                 "status": "unknown",
                                 "default": line.strip().endswith("default")})
        return {"printers": rows, "default": default, "error": ""}
    except Exception as e:  # noqa: BLE001 — a list query never crashes a console
        return {"printers": [], "default": "",
                "error": f"printer query failed ({type(e).__name__})"}


def execute(plan_id: object, *, runner=None, sys_platform: str | None = None,
            which=shutil.which, roots: tuple[str, ...] | list[str] | None = None
            ) -> tuple[dict | None, str]:
    """Send ONE approved plan to the OS spooler, then query its status."""
    plan = get_plan(plan_id)
    if plan is None:
        return None, "unknown request id"
    status = str(plan.get("status") or PENDING)
    if status != APPROVED:
        if status in TERMINAL:
            model = row(plan)
            model["state"] = "refused"
            model["reason"] = f"that request is {status}, not approved"
            return model, ""
        return _finish(plan, "refused",
                       reason=f"that request is {status}, not approved"), ""
    now = time.time()
    try:
        expires = float(plan.get("expires_at") or 0)
    except (TypeError, ValueError):
        expires = 0.0
    if expires and now > expires:
        return _finish(plan, "expired",
                       reason=f"a print request is good for {TTL_S}s"), ""
    try:
        target = _check_path(plan.get("path"), roots)
        printer = _clean_printer(plan.get("printer"))
        copies = _clean_copies(plan.get("copies"))
    except PrintError as e:
        return _finish(plan, "stale", reason=str(e)), ""
    plat = (sys_platform or sys.platform).lower()
    try:
        if plat.startswith("win"):
            return _execute_windows(plan, target, printer, copies, runner)
        return _execute_posix(plan, target, printer, copies, runner, which)
    except Exception as e:  # noqa: BLE001 — never crash the console route
        return _finish(plan, "failed",
                       reason=f"printer dispatch failed ({type(e).__name__})"), ""


def _execute_posix(plan: dict, target: Path, printer: str, copies: int,
                   runner, which) -> tuple[dict, str]:
    lp = which("lp") if which else None
    if not lp:
        return _finish(plan, "unconfigured",
                       reason="CUPS lp command not found; no job was sent"), ""
    if printer and which and not which("lpstat"):
        pass  # lp itself validates the destination name
    lpstat = which("lpstat") if which else None
    if printer and lpstat:
        rc_p, out_p, _err = _runner("printer", [lpstat, "-p", printer], runner)
        text_p = (out_p or "").lower()
        if rc_p != 0:
            return _finish(plan, "stale",
                           reason=f"the selected printer is not configured "
                                  f"({printer})"), ""
        if "disabled" in text_p or "not accepting" in text_p:
            return _finish(plan, "failed",
                           reason="printer is disabled or not accepting jobs"), ""
    cmd = [lp]
    if printer:
        cmd += ["-d", printer]
    if copies > 1:
        cmd += ["-n", str(copies)]
    cmd.append(str(target))
    rc, out, err = _runner("print", cmd, runner)
    if rc != 0:
        tail = (err or out or "").strip().splitlines()[-1:] or ["no message"]
        return _finish(plan, "failed",
                       reason=f"lp refused the job (exit {rc}): {tail[0][:120]}"), ""
    m = re.search(r"request id is (\S+)", out or "")
    job_id = m.group(1) if m else ""
    # Verify with the spooler: whether the job is visible.
    if not lpstat:
        return _finish(plan, "ok", job_id=job_id, verified=False,
                       reason="job accepted by lp; lpstat missing so queue "
                              "status was not verified"), ""
    verified = False
    if job_id:
        rc_j, out_j, _err = _runner("job", [lpstat, "-W", "all", "-o", job_id],
                                    runner)
        if rc_j == 0 and (out_j or "").strip():
            verified = True
            line = out_j.strip().splitlines()[0].lower()
            if any(w in line for w in ("held", "canceled", "cancelled")):
                return _finish(plan, "failed", job_id=job_id, verified=True,
                               reason=f"spooler reports the job is {line[:60]}"), ""
        elif rc_j == 0:
            # Job completed between submission and query: spooler no longer
            # lists it — accepted and drained is a real, verified success.
            verified = True
    return _finish(plan, "ok", job_id=job_id, verified=verified,
                   reason="" if verified else
                   "job accepted by lp; queue entry not confirmed by lpstat"), ""


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _execute_windows(plan: dict, target: Path, printer: str, copies: int,
                     runner) -> tuple[dict, str]:
    ps_exe = "powershell.exe"
    printer_expr = (_ps_quote(printer) if printer else
                    "(Get-CimInstance Win32_Printer | Where-Object {$_.Default -eq $true} "
                    "| Select-Object -ExpandProperty Name -First 1)")
    # Query printer state first: a stopped/offline queue is reported honestly.
    probe = ("$ErrorActionPreference='Stop';"
             f"$n={printer_expr};"
             "if(-not $n){Write-Output 'NO_PRINTER';exit 2};"
             "$p=Get-Printer -Name $n -ErrorAction Stop;"
             "Write-Output ('PRINTER|'+$p.Name+'|'+[string]$p.PrinterStatus)")
    rc, out, err = _runner("printer", [ps_exe, "-NoProfile",
                                        "-NonInteractive", "-Command", probe],
                           runner)
    if rc != 0:
        return _finish(plan, "unconfigured" if "NO_PRINTER" in (out or "")
                       else "stale",
                       reason=("no default printer is configured"
                               if "NO_PRINTER" in (out or "") else
                               "printer query failed: "
                               + (err or out or "unknown")[:120])), ""
    line = (out or "").strip().splitlines()[-1:] or [""]
    parts = line[0].split("|")
    pname = parts[1] if len(parts) > 1 else printer
    pstatus = parts[2] if len(parts) > 2 else ""
    low = pstatus.lower()
    if any(w in low for w in ("offline", "error", "paper", "paused",
                              "stopped", "not available")):
        return _finish(plan, "failed",
                       reason=f"printer '{pname}' reports {pstatus[:80]}"), ""
    script = ("$ErrorActionPreference='Stop';"
              "$before=@(Get-PrintJob -PrinterName "
              + _ps_quote(pname) + " -ErrorAction SilentlyContinue).Count;"
              "Start-Process -FilePath "
              + _ps_quote(str(target)) + " -Verb PrintTo -ArgumentList "
              + _ps_quote('"' + pname + '"') + " -Wait -ErrorAction Stop;"
              "$jobs=@(Get-PrintJob -PrinterName " + _ps_quote(pname)
              + " -ErrorAction SilentlyContinue);"
              "$j=$jobs | Sort-Object JobId -Descending | Select-Object -First 1;"
              "if($j){Write-Output ('JOB|'+[string]$j.Id+'|'+[string]$j.JobStatus)}"
              "else{Write-Output ('JOB|'+[string]$before+'|submitted')}")
    rc, out, err = _runner("print", [ps_exe, "-NoProfile",
                                      "-NonInteractive", "-Command", script],
                           runner)
    if rc != 0:
        tail = (err or out or "").strip().splitlines()[-1:] or ["no message"]
        return _finish(plan, "failed",
                       reason=f"print dispatch failed (exit {rc}): {tail[0][:120]}"), ""
    jline = (out or "").strip().splitlines()[-1:] or [""]
    jp = jline[0].split("|")
    job_id = jp[1] if len(jp) > 1 and jp[0] == "JOB" else ""
    jstatus = jp[2] if len(jp) > 2 else ""
    if any(w in jstatus.lower() for w in ("error", "deleted", "blocked")):
        return _finish(plan, "failed", job_id=job_id, verified=True,
                       reason=f"spooler job status: {jstatus[:80]}"), ""
    return _finish(plan, "ok", job_id=job_id, verified=bool(job_id),
                   reason="" if job_id else
                   "print dispatched; spooler job id not reported"), ""


def tool_answer(action: object = "status", path: object = None,
                printer: object = None, copies: object = 1,
                id: object = None, *, roots=None) -> str:
    """The `print_doc` tool's answer: request | status | withdraw only."""
    act = str(action if action is not None else "status").strip().lower()
    if act == "request":
        plan, why = prepare(path, printer, copies, roots=roots)
        if plan is None:
            raise PrintError(why)
        return (f"asked — printing '{plan['name']}'"
                + (f" on '{plan['printer']}'" if plan.get("printer") else "")
                + f" is waiting for the owner in Settings, Desk (request "
                f"{plan['id']}, good for {TTL_S // 60} minutes). NOTHING has "
                "been sent to the printer: the owner presses the button, not "
                "you.")
    if act == "status":
        rows = [r for r in summarize() if r.get("status") == PENDING]
        if not rows:
            return "no print request is waiting for the owner"
        lines = [f"{len(rows)} print request(s) waiting for the owner"]
        for r in rows:
            lines.append(f"  {r['id']}  {r['name']}"
                         + (f" -> {r['printer']}" if r.get("printer") else "")
                         + (f" x{r['copies']}" if r.get("copies", 1) > 1 else ""))
        lines.append("  the owner approves or refuses in Settings, Desk; "
                     "this tool has no approval verb")
        return "\n".join(lines)
    if act == "withdraw":
        ok, why = withdraw(id)
        if not ok:
            raise PrintError(why)
        return f"print request {id} withdrawn — the owner will not see it"
    raise PrintError("action must be one of: request | status | withdraw")
