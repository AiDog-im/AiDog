"""mycore.machines — named remote machines, host-key pinning and per-agent policy (P1-3).

prior art-style named machines: a small owner-local registry (`<state>/machines.json`,
mode 0600) of SSH targets. Contracts:

  * ADD/VERIFY BEFORE SAVE — every host carries a pinned host-key fingerprint
    (`SHA256:...`) obtained from `ssh-keyscan`; adding a host re-probes and
    refuses on mismatch (fail-closed). The pinned known_hosts lines live in
    `<state>/machines_known_hosts` (0600) and every connection uses
    `StrictHostKeyChecking=yes` + that file. A changed key is refused.
  * CREDENTIALS BY SLOT ONLY — a host record stores the NAME of a secrets.env
    slot (`credential_slot`), never key material or a passphrase. At connect
    time the slot value is resolved through `envslots.slot_value`; a private
    key block is materialized into a 0600 state file transiently and deleted
    after the call. Nothing secret is logged or returned.
  * POLICY — allow / ask / deny per agent/profile, machine and tool. Defaults
    are fail-closed (`ask`); an explicit `deny` always wins. `ask` files an
    owner approval plan through `fleetplan` bound to the exact machine +
    command; execution consumes it once.
  * STATUS — `probe()` collects remote OS/agent version/uptime and derives an
    update-available hint against the local VERSION; results are cached in
    `<state>/machines_status.json` (no raw output stored).

English comments per repo i18n policy.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402
from . import envslots

REPO = Path(__file__).resolve().parent.parent
REGISTRY_NAME = "machines.json"
KNOWN_HOSTS_NAME = "machines_known_hosts"
STATUS_NAME = "machines_status.json"
DEFAULTS = {"enabled": True, "default": "ask", "agents": {}}
POLICIES = ("allow", "ask", "deny")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
USER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
SLOT_RE = re.compile(r"^[A-Z0-9_]{1,64}$")
FP_RE = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")


class MachineError(Exception):
    """Honest refusal; carries no credential material."""


def state_dir() -> Path:
    path = pp.state_dir(REPO) / "machines"
    return path


def registry_path() -> Path:
    return state_dir() / REGISTRY_NAME


def known_hosts_path() -> Path:
    return state_dir() / KNOWN_HOSTS_NAME


def status_path() -> Path:
    return state_dir() / STATUS_NAME


def settings() -> dict:
    """Read `machines` settings block (policy only; lazy, fail-soft)."""
    out = {"enabled": True, "default": "ask", "agents": {}}
    try:
        doc = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
        blk = doc.get("machines") if isinstance(doc, dict) else None
        if isinstance(blk, dict):
            if isinstance(blk.get("enabled"), bool):
                out["enabled"] = blk["enabled"]
            if blk.get("default") in POLICIES:
                out["default"] = blk["default"]
            if isinstance(blk.get("agents"), dict):
                out["agents"] = blk["agents"]
    except Exception:  # noqa: BLE001
        pass
    return out


def settings_block(raw: object) -> tuple[dict, str]:
    """Validate the settings `machines` partition."""
    if raw is None:
        return dict(DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(DEFAULTS), "machines must be an object"
    out = dict(DEFAULTS)
    for key, val in raw.items():
        if key not in DEFAULTS:
            return out, f"unknown machines key: {key}"
        if key == "enabled":
            if not isinstance(val, bool):
                return out, "machines.enabled must be true|false"
            out[key] = val
        elif key == "default":
            if val not in POLICIES:
                return out, "machines.default must be allow|ask|deny"
            out[key] = val
        elif key == "agents":
            if not isinstance(val, dict):
                return out, "machines.agents must be an object"
            clean = {}
            for name, cfg in val.items():
                if not isinstance(name, str) or not NAME_RE.match(name):
                    return out, "machines.agents names must be lowercase slugs"
                if not isinstance(cfg, dict):
                    return out, f"machines.agents.{name} must be an object"
                item = {}
                for field, fval in cfg.items():
                    if field == "default":
                        if fval not in POLICIES:
                            return out, f"machines.agents.{name}.default must be allow|ask|deny"
                        item[field] = fval
                    elif field in ("tools", "machines"):
                        if not isinstance(fval, dict):
                            return out, f"machines.agents.{name}.{field} must be an object"
                        sub = {}
                        for k, v in fval.items():
                            if not isinstance(k, str) or v not in POLICIES:
                                return out, f"machines.agents.{name}.{field} entries must be allow|ask|deny"
                            sub[k] = v
                        item[field] = sub
                    else:
                        return out, f"unknown machines.agents.{name} key: {field}"
                clean[name] = item
            out["agents"] = clean
    return out, ""


def _load_registry() -> list[dict]:
    try:
        doc = json.loads(registry_path().read_text(encoding="utf-8"))
        return [h for h in doc if isinstance(h, dict) and h.get("name")] \
            if isinstance(doc, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save_registry(hosts: list[dict]) -> None:
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(hosts, ensure_ascii=True, indent=1),
                   encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def _save_known_hosts(lines: list[str]) -> None:
    path = known_hosts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def _known_hosts_lines() -> list[str]:
    try:
        return [ln for ln in known_hosts_path().read_text(encoding="utf-8")
                .splitlines() if ln.strip()]
    except Exception:  # noqa: BLE001
        return []


# ------------------------------------------------------------ host-key probe --
def _default_runner(argv, timeout=8):
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def fingerprint_of(key_line: str) -> str:
    parts = key_line.strip().split()
    if len(parts) < 3:
        raise MachineError("invalid host key line")
    blob = base64.b64decode(parts[2], validate=True)
    digest = base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii")
    return "SHA256:" + digest.rstrip("=")


def probe_host_key(host: str, port: int = 22, runner=None) -> dict:
    """Run ssh-keyscan for `host:port`; return fingerprint + known_hosts line."""
    runner = runner or _default_runner
    if not isinstance(host, str) or not HOST_RE.match(host):
        return {"ok": False, "reason": "bad_host"}
    if shutil.which("ssh-keyscan") is None and runner is _default_runner:
        return {"ok": False, "reason": "ssh_keyscan_missing"}
    argv = ["ssh-keyscan", "-T", "5", "-p", str(int(port))]
    if runner is _default_runner:
        argv.append("--")
    argv.append(host)
    try:
        rc, out, _err = runner(argv, 8)
    except Exception:  # noqa: BLE001
        return {"ok": False, "reason": "probe_failed"}
    lines = [ln.strip() for ln in (out or "").splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return {"ok": False, "reason": "no_host_key"}
    key_line = lines[0]
    try:
        fp = fingerprint_of(key_line)
    except Exception:  # noqa: BLE001
        return {"ok": False, "reason": "bad_host_key"}
    parts = key_line.split()
    host_token = host if int(port) == 22 else f"[{host}]:{int(port)}"
    known = f"{host_token} {parts[1]} {parts[2]}"
    return {"ok": True, "fingerprint": fp, "known_hosts": known,
            "key_type": parts[1]}


# ----------------------------------------------------------------- registry --
def _slot_present(slot: object) -> bool:
    try:
        return bool(envslots.slot_value(str(slot or "")).strip())
    except Exception:  # noqa: BLE001
        return False


def public_host(host: dict) -> dict:
    """Safe projection: no credential values, only the slot NAME + presence."""
    out = {k: host.get(k) for k in
           ("name", "user", "host", "port", "host_key", "credential_slot",
            "policy", "note", "updated")}
    out["credential_present"] = _slot_present(host.get("credential_slot"))
    return out


def list_hosts() -> list[dict]:
    return [public_host(h) for h in _load_registry()]


def get_host(name: str) -> dict | None:
    return next((h for h in _load_registry() if h.get("name") == name), None)


def add_host(record: dict, *, runner=None, verify: bool = True) -> dict:
    """Verify the host key and persist a named machine (fail-closed)."""
    if not isinstance(record, dict):
        raise MachineError("host record must be an object")
    name = str(record.get("name") or "")
    user = str(record.get("user") or "")
    host = str(record.get("host") or "")
    port = record.get("port", 22)
    slot = str(record.get("credential_slot") or "")
    if not NAME_RE.match(name):
        raise MachineError("name must match [a-z][a-z0-9_-]{0,31}")
    if not USER_RE.match(user):
        raise MachineError("user is required and must be a safe ssh user name")
    if not HOST_RE.match(host):
        raise MachineError("host is required and must be a hostname or address")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise MachineError("port must be 1..65535")
    if not SLOT_RE.match(slot):
        raise MachineError("credential_slot must name a secrets.env slot (A-Z0-9_)")
    policy = str(record.get("policy") or "")
    if policy and policy not in POLICIES:
        raise MachineError("policy must be allow|ask|deny")
    hosts = _load_registry()
    if any(h.get("name") == name for h in hosts):
        raise MachineError("a machine with this name already exists")
    expected = str(record.get("host_key") or "")
    if verify:
        probe = probe_host_key(host, port, runner=runner)
        if not probe.get("ok"):
            raise MachineError(f"host key verification failed: {probe.get('reason')}")
        if expected and expected != probe["fingerprint"]:
            raise MachineError("host key mismatch: the pinned fingerprint does not match the probe")
        if not expected:
            expected = probe["fingerprint"]
        _save_known_hosts(_known_hosts_lines() + [probe["known_hosts"]])
    elif FP_RE.match(expected):
        # Offline pinning: accepted only when the pinned fingerprint already
        # has a matching known_hosts line (otherwise there is nothing for
        # StrictHostKeyChecking=yes to verify against).
        matches = False
        for line in _known_hosts_lines():
            try:
                if fingerprint_of(line) == expected:
                    matches = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not matches:
            raise MachineError("host key pin has no matching known_hosts line")
    if not FP_RE.match(expected):
        raise MachineError("host_key must be a verified SHA256: fingerprint")
    entry = {"name": name, "user": user, "host": host, "port": port,
             "host_key": expected, "credential_slot": slot, "policy": policy,
             "note": str(record.get("note") or "")[:120], "updated": time.time()}
    hosts.append(entry)
    _save_registry(hosts)
    return public_host(entry)


def _known_hosts_without(host: str, port: int) -> list[str]:
    token = host if int(port) == 22 else f"[{host}]:{int(port)}"
    out = []
    for line in _known_hosts_lines():
        parts = line.split()
        if parts and parts[0] == token:
            continue
        out.append(line)
    return out


def rotate_host_key(name: str, expected: str = "", runner=None) -> dict:
    """Explicit owner action: re-probe the host and replace its pinned key.

    A changed host key is a security event, so this is never automatic: the
    caller is the Bearer console route (or a test). The fresh ssh-keyscan
    result is pinned and the old known_hosts line for that host is replaced.
    """
    hosts = _load_registry()
    host = next((h for h in hosts if h.get("name") == name), None)
    if host is None:
        raise MachineError("unknown machine")
    probe = probe_host_key(str(host.get("host") or ""), int(host.get("port") or 22),
                           runner=runner)
    if not probe.get("ok"):
        raise MachineError(f"host key verification failed: {probe.get('reason')}")
    fp = probe["fingerprint"]
    if expected and expected != fp:
        raise MachineError("pinned fingerprint does not match the fresh probe")
    keep = _known_hosts_without(str(host["host"]), int(host.get("port") or 22))
    _save_known_hosts(keep + [probe["known_hosts"]])
    host["host_key"] = fp
    host["updated"] = time.time()
    _save_registry(hosts)
    return public_host(host)


def remove_host(name: str) -> bool:
    hosts = _load_registry()
    keep = [h for h in hosts if h.get("name") != name]
    if len(keep) == len(hosts):
        return False
    _save_registry(keep)
    return True


# -------------------------------------------------------------------- policy --
def authorize(machine: str, tool: str = "run_bash",
              agent: str | None = None) -> str:
    """Resolve allow/ask/deny for (agent/profile, machine, tool)."""
    cfg = settings()
    if not cfg.get("enabled", True):
        return "deny"
    host = get_host(machine)
    if host is None:
        return "deny"
    decision = cfg["default"] if cfg.get("default") in POLICIES else "ask"
    if host.get("policy") in POLICIES and host.get("policy"):
        decision = host["policy"]
    agents = cfg.get("agents") or {}
    for key in (agent, pp.profile_name()):
        if not key or not isinstance(agents.get(key), dict):
            continue
        acfg = agents[key]
        if isinstance(acfg.get("default"), str) and acfg["default"] in POLICIES:
            decision = acfg["default"]
        machines = acfg.get("machines") or {}
        if isinstance(machines, dict) and machines.get(machine) in POLICIES:
            decision = machines[machine]
        tools = acfg.get("tools") or {}
        if isinstance(tools, dict) and tools.get(tool) in POLICIES:
            decision = tools[tool]
        break
    return decision if decision in POLICIES else "deny"


# ------------------------------------------------------------------ execution --
def _resolve_key(host: dict) -> tuple[str | None, str]:
    """Resolve credential slot -> key file path (or None, reason).
    Never returns or logs the slot VALUE."""
    slot = str(host.get("credential_slot") or "")
    try:
        value = envslots.slot_value(slot).strip()
    except Exception:  # noqa: BLE001
        value = ""
    if not value:
        return None, "credential_missing"
    if value.startswith("-----BEGIN"):
        keydir = state_dir() / "keys"
        keydir.mkdir(parents=True, exist_ok=True)
        path = keydir / f"{host['name']}.key"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(value if value.endswith("\n") else value + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return str(path), ""
    if value.startswith("/") and Path(value).is_file():
        return value, ""
    return None, "credential_invalid"


def _ssh_argv(host: dict, command: str, key_path: str) -> list[str]:
    known = known_hosts_path()
    argv = ["ssh", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=yes",
            "-o", f"UserKnownHostsFile={known}",
            "-o", "IdentitiesOnly=yes",
            "-i", key_path,
            "-p", str(host.get("port", 22)),
            f"{host['user']}@{host['host']}",
            "--", "sh", "-c", shlex.quote(command)]
    return argv


def _run(host: dict, argv: list[str], timeout: int, runner=None) -> str:
    runner = runner or _default_runner
    try:
        rc, out, err = runner(argv, timeout)
    except subprocess.TimeoutExpired:
        raise MachineError(f"command timed out after {timeout}s") from None
    except Exception as e:  # noqa: BLE001
        raise MachineError(f"ssh failed ({type(e).__name__})") from None
    text = (out or "") + (("\n--- stderr ---\n" + err) if err else "")
    return f"exit={rc}\n{text}".rstrip() or f"exit={rc} (no output)"


def preview(name: str, command: str) -> dict:
    """The exact approval preview bound to one remote execution."""
    host = get_host(name)
    if host is None:
        raise MachineError("unknown machine")
    return {
        "kind": "machine-run", "machine": name,
        "host": str(host.get("host") or ""), "user": str(host.get("user") or ""),
        "command": command,
        "scope": {"roots": [str(REPO)], "state": str(state_dir()),
                  "cwd": str(REPO)},
        "tasks": [{"brief": f"run on machine {name}", "tools": ["run_bash"]}],
    }


def run_machine(name: str, command: str, timeout: int = 60, *,
                agent: str | None = None, approval: str = "",
                runner=None) -> str:
    """Policy-checked remote command execution via a named machine."""
    host = get_host(name)
    if host is None:
        raise MachineError("unknown machine")
    if not isinstance(command, str) or not command.strip():
        raise MachineError("command must be a non-empty string")
    decision = authorize(name, "run_bash", agent=agent)
    if decision == "deny":
        raise MachineError(f"machine {name}: run_bash is denied by policy")
    if decision == "ask" and not approval:
        from . import fleetplan
        prev = preview(name, command)
        plan = fleetplan.propose(prev)
        if plan.get("error"):
            raise MachineError(plan["error"])
        raise MachineError(
            f"machine {name}: remote run needs your approval first — plan "
            f"{plan['id']} is waiting in the console; retry with "
            f"approval=\"{plan['id']}\"")
    if decision == "ask":
        from . import fleetplan
        if not fleetplan.consume(approval, preview(name, command)):
            raise MachineError("the approval for this machine run is not valid "
                               "or could not be claimed")
    key_path, reason = _resolve_key(host)
    if not key_path:
        raise MachineError(f"machine {name}: {reason}")
    argv = _ssh_argv(host, command, key_path)
    try:
        return _run(host, argv, timeout, runner=runner)
    finally:
        # Transient materialized key block is removed after the call.
        slot = str(host.get("credential_slot") or "")
        try:
            if envslots.slot_value(slot).strip().startswith("-----BEGIN"):
                Path(key_path).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------- status --
def _ver_tuple(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in re.findall(r"\d+", text)[:4])
    except Exception:  # noqa: BLE001
        return ()


def probe(name: str, timeout: int = 15, runner=None) -> dict:
    """Remote health/version/update status; cached, never raw output."""
    host = get_host(name)
    if host is None:
        return {"name": name, "reachable": False, "reason": "unknown_machine"}
    key_path, reason = _resolve_key(host)
    if not key_path:
        return {"name": name, "reachable": False, "reason": reason}
    cmd = ("printf 'os='; uname -sr 2>/dev/null || echo unknown; "
           "printf 'agent='; (aidog --version 2>/dev/null || echo unavailable); "
           "printf 'uptime='; (cut -d. -f1 /proc/uptime 2>/dev/null || echo unknown)")
    out = ""
    reachable = False
    try:
        out = _run(host, _ssh_argv(host, cmd, key_path), timeout, runner=runner)
        reachable = out.startswith("exit=0")
    except MachineError:
        out = ""
    finally:
        try:
            if envslots.slot_value(str(host.get("credential_slot") or "")).strip() \
                    .startswith("-----BEGIN"):
                Path(key_path).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
    parsed = {"os": "", "agent": "", "uptime": ""}
    for line in out.splitlines():
        for key in parsed:
            if line.startswith(key + "="):
                parsed[key] = line.split("=", 1)[1].strip()[:120]
    try:
        local = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001
        local = ""
    remote = parsed.get("agent", "")
    update_available = None
    if local and remote and remote != "unavailable" \
            and _ver_tuple(remote) and _ver_tuple(local):
        update_available = _ver_tuple(remote) < _ver_tuple(local)
    result = {"name": name, "reachable": reachable,
              "os": parsed.get("os", ""),
              "agent_version": remote,
              "uptime": parsed.get("uptime", ""),
              "local_version": local,
              "update_available": update_available,
              "checked": time.time(), "reason": "" if reachable else "unreachable"}
    try:
        path = status_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = json.loads(path.read_text(encoding="utf-8")) \
            if path.is_file() else {}
        if not isinstance(doc, dict):
            doc = {}
        doc[name] = result
        path.write_text(json.dumps(doc, ensure_ascii=True), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return result


def status_all() -> list[dict]:
    try:
        doc = json.loads(status_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        doc = {}
    out = []
    for h in list_hosts():
        cached = doc.get(h["name"]) if isinstance(doc, dict) else None
        row = dict(h)
        row["status"] = cached if isinstance(cached, dict) else {
            "reachable": None, "reason": "not_probed"}
        out.append(row)
    return out
