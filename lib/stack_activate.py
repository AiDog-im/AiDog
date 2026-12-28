"""AiDog stack activation — ensure console, chat service and watchdog run.

Beginner path: after a reboot a person double-clicks the Desktop app (or opens
the console). The Desktop already starts/attaches to the console; this module
starts the remaining local services in the same folder without tmux or bash:
`mycore.service` (only when credentials/channel-only readiness is real) and
`mycore.watchdog`. All processes are detached children of the current
interpreter (portable runtime on a green folder), logs stay inside the folder,
and every failure is reported as a short state word, never a guessed success.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WATCHDOG_FORMAT = 2
_ACTIVATE_LOCK = threading.RLock()


def _hidden_kwargs() -> dict:
    """No console window for background children on Windows."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def resolve_port(repo: Path, explicit: int | str | None = None) -> int:
    if explicit is not None:
        try:
            n = int(explicit)
            if 1024 <= n <= 65535:
                return n
        except (TypeError, ValueError):
            pass
    raw = str(os.environ.get("AIDOG_WEB_PORT") or "").strip()
    if raw.isdigit() and 1024 <= int(raw) <= 65535:
        return int(raw)
    try:
        n = int((Path(repo) / "web" / "port.local").read_text(encoding="utf-8").strip())
        if 1024 <= n <= 65535:
            return n
    except (OSError, ValueError):
        pass
    # The console records the port it really bound (primary or fallback from a
    # Windows port reservation). Watchdog/activation must follow that same
    # port, or they keep restarting a console that is already healthy on the
    # fallback and spawn a new server on every cycle.
    try:
        n = int((_state_dir(Path(repo)) / "console.port").read_text(encoding="utf-8").split()[0])
        if 1024 <= n <= 65535:
            return n
    except (OSError, ValueError, IndexError):
        pass
    return 19167


def _state_dir(repo: Path) -> Path:
    try:
        if str(repo) not in sys.path:
            sys.path.insert(0, str(repo))
        from lib import profile_paths  # noqa: PLC0415
        return Path(profile_paths.state_dir(repo))
    except Exception:  # noqa: BLE001
        raw = os.environ.get("AIDOG_MC_STATE", "").strip()
        return Path(raw) if raw else Path(repo) / "data" / "mycore_service"


def read_slots(repo: Path) -> dict[str, str]:
    """Presence/value reader for the two service slots (never logged)."""
    text = ""
    try:
        if str(repo) not in sys.path:
            sys.path.insert(0, str(repo))
        from mycore import secrets_store  # noqa: PLC0415
        text = secrets_store.secrets_text(Path(repo) / "secrets.env")
    except Exception:  # noqa: BLE001
        try:
            raw = (Path(repo) / "secrets.env").read_bytes()
            if not raw.startswith(b"SAFE"):
                text = raw.decode("utf-8", "replace")
        except OSError:
            text = ""
    out: dict[str, str] = {}
    for key in ("AIDOG_TG_ALLOWED_USERS", "MYCORE_TG_TOKEN"):
        m = re.search(rf"(?m)^{key}=(\S[^\r\n]*)$", text)
        out[key] = m.group(1).strip() if m else ""
    return out


def service_env(repo: Path, base: dict | None = None) -> dict:
    env = dict(base if base is not None else os.environ)
    slots = read_slots(repo)
    for key, val in slots.items():
        if val and not str(env.get(key) or "").strip():
            env[key] = val
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONHOME", None)
    return env


def service_check(repo: Path) -> tuple[bool, int]:
    """(ready, rc) mirroring deploy/run_service.sh --check (3 allowlist, 4 token).

    Pure Python so Windows portable folders work without bash. Channel-only
    installs are judged by the service's own `--channel-only-check`."""
    env = service_env(repo)
    allow = str(env.get("AIDOG_TG_ALLOWED_USERS") or "").strip()
    token = str(env.get("MYCORE_TG_TOKEN") or "").strip()
    if allow and token:
        return True, 0
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "mycore.service", "--channel-only-check"],
            cwd=str(repo), env=env, capture_output=True, timeout=20,
            **_hidden_kwargs())
        if proc.returncode == 0:
            return True, 0
    except Exception:  # noqa: BLE001
        pass
    if not allow:
        return False, 3
    if not token:
        return False, 4
    return False, 3


def pid_alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 1:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED = 0x1000
            STILL_ACTIVE = 259
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _write_pid(path: Path, pid: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{pid}\n", encoding="utf-8")
    except OSError:
        pass


def _service_pid(repo: Path) -> int | None:
    pid = _read_pid(_state_dir(repo) / "mycore_service.pid")
    return pid if pid_alive(pid) else None


def _watchdog_pidfile(repo: Path) -> Path:
    return Path(repo) / "data" / "mycore_watchdog.pid"


def _watchdog_pid(repo: Path) -> int | None:
    pid = _read_pid(_watchdog_pidfile(repo))
    if pid and pid_alive(pid):
        return pid
    try:
        out = subprocess.run(["pgrep", "-f", "mycore.watchdog"],
                             capture_output=True, text=True, timeout=5,
                             **_hidden_kwargs())
        if out.returncode == 0:
            for line in out.stdout.splitlines():
                if not line.strip().isdigit():
                    continue
                candidate = int(line.strip())
                if candidate == os.getpid():
                    continue
                cmd = ""
                try:
                    if Path("/proc").is_dir():
                        cmd = Path(f"/proc/{candidate}/cmdline").read_bytes().replace(
                            b"\x00", b" ").decode("utf-8", "replace")
                    else:
                        cmd = subprocess.run(
                            ["ps", "-p", str(candidate), "-o", "command="],
                            capture_output=True, text=True, timeout=5,
                            **_hidden_kwargs()).stdout
                except Exception:  # noqa: BLE001
                    continue
                if (" -m mycore.watchdog" in cmd
                        and "aidog_activate" not in cmd):
                    return candidate
    except Exception:  # noqa: BLE001
        pass
    return None


def _console_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{int(port)}/api/health", timeout=2) as res:
            return res.status == 200
    except Exception:  # noqa: BLE001
        return False


def _spawn(cmd: list[str], cwd: Path, env: dict, log_path: Path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log_path, "ab")
    kwargs = dict(cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                  stdout=fh, stderr=subprocess.STDOUT, close_fds=True)
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(cmd, **kwargs)
    finally:
        try:
            fh.close()
        except OSError:
            pass


def _watchdog_config_ok(cfg: Path, repo: Path, port: int,
                        python: str) -> bool:
    """True only when the local watchdog config is native to THIS folder,
    runtime and platform. A stale config from another OS (the old bash/tmux
    Linux file sharing a dual-boot checkout) must never launch WSL windows."""
    if not cfg.is_file():
        return False
    try:
        doc = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(doc, dict):
        return False
    if doc.get("aidog_watchdog_format") != WATCHDOG_FORMAT:
        return False
    if doc.get("dry_run") is not False:
        return False
    if str(doc.get("python") or "") != str(python):
        return False
    try:
        if int(doc.get("port") or 0) != int(port):
            return False
    except (TypeError, ValueError):
        return False
    raw = json.dumps(doc).lower()
    if '"bash"' in raw or "tmux" in raw:
        return False
    script = str(Path(repo) / "deploy" / "aidog_activate.py")
    restart = [str(python), script, "start"]
    targets = [t for t in (doc.get("targets") or []) if isinstance(t, dict)]
    by_name = {t.get("name"): t for t in targets}
    console = by_name.get("console")
    service = by_name.get("service")
    if not isinstance(console, dict) or not isinstance(service, dict):
        return False
    if (console.get("kind") != "http"
            or console.get("value") != f"http://127.0.0.1:{int(port)}/api/health"
            or console.get("restart") != restart):
        return False
    if (service.get("kind") != "process"
            or service.get("pidfile") != str(_state_dir(repo) / "mycore_service.pid")
            or service.get("pending_if") != [str(python), script, "check-service"]
            or service.get("restart") != restart):
        return False
    return True


def _watchdog_config(repo: Path, port: int, python: str) -> tuple[Path, bool]:
    cfg = Path(repo) / "deploy" / "watchdog.mycore.local"
    python = str(python)
    if _watchdog_config_ok(cfg, repo, port, python):
        return cfg, False
    script = str(Path(repo) / "deploy" / "aidog_activate.py")
    pidfile = str(_state_dir(repo) / "mycore_service.pid")
    restart = [python, script, "start"]
    doc = {
        "aidog_watchdog_format": WATCHDOG_FORMAT,
        "python": python,
        "port": int(port),
        "dry_run": False,
        "interval_sec": 60,
        "throttle_sec": 300,
        "heartbeat_bj": "09:00",
        "targets": [
            {"name": "console", "kind": "http",
             "value": f"http://127.0.0.1:{int(port)}/api/health",
             "restart": restart},
            {"name": "service", "kind": "process", "value": "mycore.service",
             "pidfile": pidfile,
             "pending_if": [python, script, "check-service"],
             "restart": restart},
        ],
    }
    try:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        tmp = cfg.with_name(cfg.name + ".tmp")
        tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, cfg)
        # A stale state file from a foreign config would resurrect old outage
        # escalations; the rewritten native watchdog starts a clean journal.
        try:
            Path(str(cfg) + ".state.json").unlink()
        except OSError:
            pass
        return cfg, True
    except OSError:
        return cfg, False


def _actual_port(repo: Path, port: int) -> int:
    """When a port forward/desktop proxy answers on the requested port while
    the console records another port it actually bound, use the recorded port
    so watchdog config and restart commands agree on one value."""
    try:
        n = int((_state_dir(repo) / "console.port").read_text(
            encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return port
    if 1024 <= n <= 65535 and n != int(port) and _console_up(n):
        return n
    return port


def status(repo: Path | None = None, port: int | None = None,
           python: str | None = None) -> dict:
    repo = Path(repo or ROOT)
    python = python or sys.executable
    port = _actual_port(repo, resolve_port(repo, port))
    spid = _service_pid(repo)
    wpid = _watchdog_pid(repo)
    c_up = _console_up(port)
    if spid:
        svc = {"state": "running", "pid": spid}
    else:
        ready, code = service_check(repo)
        if not ready:
            env = service_env(repo)
            missing = []
            if not str(env.get("AIDOG_TG_ALLOWED_USERS") or "").strip():
                missing.append("AIDOG_TG_ALLOWED_USERS")
            if not str(env.get("MYCORE_TG_TOKEN") or "").strip():
                missing.append("MYCORE_TG_TOKEN")
            svc = {"state": "pending", "reason": "bot_not_configured",
                   "missing": "allowlist" if code == 3 else "token",
                   "missing_slots": missing}
        else:
            svc = {"state": "stopped"}
    optional_pending = svc["state"] == "pending"
    return {
        "ok": c_up and svc["state"] in ("running", "pending"),
        "healthy": bool(c_up and wpid and (spid or optional_pending)),
        "optional_pending": optional_pending,
        "pending": svc["state"] == "pending",
        "actions": [],
        "console": {"state": "running" if c_up else "stopped", "port": port},
        "service": svc,
        "watchdog": {"state": "running", "pid": wpid} if wpid else {"state": "stopped"},
        "python": Path(python).name,
        "can_autoconfigure": bool(_console_up(port) and _can_autoconfigure(
            repo, port)),
        "next_step": ("configure_bot" if svc.get("state") == "pending"
                      else "restore"),
    }


def _console_request(repo: Path, port: int, method: str, path: str,
                     body: dict | None = None) -> tuple[int, dict]:
    """Loopback call to THIS folder's console with its own WEB_TOKEN
    (resolved from secrets.env in-process; never logged, never argv)."""
    try:
        from mycore import secrets_store  # noqa: PLC0415
        text = secrets_store.secrets_text(Path(repo) / "secrets.env")
    except Exception:  # noqa: BLE001
        try:
            raw = (Path(repo) / "secrets.env").read_bytes()
            text = "" if raw.startswith(b"SAFE") else raw.decode("utf-8", "replace")
        except OSError:
            text = ""
    m = re.search(r"(?m)^WEB_TOKEN=(\S[^\r\n]*)$", text)
    token = m.group(1).strip() if m else ""
    if not token:
        return 0, {"error": "no_console_token"}
    url = f"http://127.0.0.1:{int(port)}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=8) as res:
            raw = res.read()
            try:
                return res.status, json.loads(raw.decode("utf-8"))
            except ValueError:
                return res.status, {}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return e.code, {}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": type(e).__name__}


def _can_autoconfigure(repo: Path, port: int) -> bool:
    """True when the subset of bot credentials needed to start the service
    is missing AND a second Telegram bot token is readable from THIS
    machine's OWN live config (owner ruling 2026-12-28: one-click restore
    may reuse the locally present bot token rather than ask the owner to
    paste it again; the dedicated poll bot slot is then written once).

    Fail-closed: only the live env / own secrets.env slots are considered.
    Nothing is read from another project's files, no token is ever printed."""
    env = service_env(repo)
    allow_ok = bool(str(env.get("AIDOG_TG_ALLOWED_USERS") or "").strip())
    token_ok = bool(str(env.get("MYCORE_TG_TOKEN") or "").strip())
    if allow_ok and token_ok:
        return False
    need_allow = not allow_ok
    need_token = not token_ok
    if need_token:
        live = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if not live:
            try:
                from mycore import secrets_store  # noqa: PLC0415
                text = secrets_store.secrets_text(Path(repo) / "secrets.env")
                mm = re.search(r"(?m)^TELEGRAM_BOT_TOKEN=(\S[^\r\n]*)$", text)
                live = mm.group(1).strip() if mm else ""
            except Exception:  # noqa: BLE001
                live = ""
        if not re.fullmatch(r"\d{4,}:[A-Za-z0-9_-]{20,}", live or ""):
            return False
    if need_allow:
        live_allow = (os.environ.get("TELEGRAM_ALLOWED_USERS") or "").strip()
        if not live_allow:
            try:
                from mycore import secrets_store  # noqa: PLC0415
                text = secrets_store.secrets_text(Path(repo) / "secrets.env")
                mm = re.search(r"(?m)^TELEGRAM_ALLOWED_USERS=(\S[^\r\n]*)$", text)
                live_allow = mm.group(1).strip() if mm else ""
            except Exception:  # noqa: BLE001
                live_allow = ""
        if not re.fullmatch(r"\d+(,\d+)*", live_allow or ""):
            return False
    return True


def _autoconfigure_bot(repo: Path, port: int) -> tuple[bool, list[str]]:
    """Write the missing dedicated poll bot slots from the live config.

    Only called when `_can_autoconfigure` is True. Values are resolved in
    process and sent to the console's own Bearer-gated /api/secrets route
    (one writer for secrets.env); the response carries presence only."""
    env = service_env(repo)
    written: list[str] = []
    if not str(env.get("MYCORE_TG_TOKEN") or "").strip():
        live = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if not live:
            try:
                from mycore import secrets_store  # noqa: PLC0415
                text = secrets_store.secrets_text(Path(repo) / "secrets.env")
                mm = re.search(r"(?m)^TELEGRAM_BOT_TOKEN=(\S[^\r\n]*)$", text)
                live = mm.group(1).strip() if mm else ""
            except Exception:  # noqa: BLE001
                live = ""
        status, doc = _console_request(repo, port, "POST", "/api/secrets",
                                       {"name": "MYCORE_TG_TOKEN",
                                        "value": live})
        if status != 200 or not (isinstance(doc, dict) and doc.get("ok")):
            return False, written
        written.append("MYCORE_TG_TOKEN")
    if not str(env.get("AIDOG_TG_ALLOWED_USERS") or "").strip():
        live_allow = (os.environ.get("TELEGRAM_ALLOWED_USERS") or "").strip()
        if not live_allow:
            try:
                from mycore import secrets_store  # noqa: PLC0415
                text = secrets_store.secrets_text(Path(repo) / "secrets.env")
                mm = re.search(r"(?m)^TELEGRAM_ALLOWED_USERS=(\S[^\r\n]*)$", text)
                live_allow = mm.group(1).strip() if mm else ""
            except Exception:  # noqa: BLE001
                live_allow = ""
        status, doc = _console_request(repo, port, "POST", "/api/secrets",
                                       {"name": "AIDOG_TG_ALLOWED_USERS",
                                        "value": live_allow})
        if status != 200 or not (isinstance(doc, dict) and doc.get("ok")):
            return False, written
        written.append("AIDOG_TG_ALLOWED_USERS")
    return True, written


def _acquire_file_lock(repo: Path, wait: float = 28.0) -> Path | None:
    path = Path(repo) / "data" / ".stack_activate.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()}\n")
            return path
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > 120:
                    path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.25)
        except OSError:
            return None


def _release_file_lock(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _busy_result(repo: Path, port: int, python: str) -> dict:
    res = status(repo, port=port, python=python)
    res.update({"ok": False, "errors": ["activate:busy"], "actions": []})
    return res


def activate(repo: Path | None = None, port: int | None = None,
             python: str | None = None, start_console: bool = True) -> dict:
    repo = Path(repo or ROOT)
    python = python or sys.executable
    port = _actual_port(repo, resolve_port(repo, port))
    with _ACTIVATE_LOCK:
        lock = _acquire_file_lock(repo)
        if lock is None:
            return _busy_result(repo, port, python)
        try:
            return _activate_locked(repo, port, python, start_console)
        finally:
            _release_file_lock(lock)


def _activate_locked(repo: Path, port: int, python: str,
                     start_console: bool) -> dict:
    env = service_env(repo)
    actions: list[str] = []
    errors: list[str] = []
    made = False

    # Console: already running when called from the server endpoint.
    if not _console_up(port) and start_console:
        log = Path(repo) / "deploy" / "web_console.log"
        spawn_env = {**env, "AIDOG_WEB_PORT": str(port)}
        try:
            _spawn([python, "server.py"], Path(repo) / "web", spawn_env, log)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not _console_up(port):
                # A Windows port reservation can push the server to its next
                # free loopback port; adopt the port it recorded instead of
                # failing this cycle and retrying forever.
                try:
                    n = int((_state_dir(repo) / "console.port").read_text(
                        encoding="utf-8").split()[0])
                except (OSError, ValueError, IndexError):
                    n = 0
                if n and n != int(port) and _console_up(n):
                    port = n
                    break
                time.sleep(0.4)
            if _console_up(port):
                actions.append("console")
        except OSError as e:
            errors.append(f"console:{type(e).__name__}")
    console = {"state": "running" if _console_up(port) else "stopped", "port": port}

    # Chat service: fail-closed pending is a state, never a fake start.
    configured: list[str] = []
    autoconf = False
    spid = _service_pid(repo)
    if spid:
        service = {"state": "running", "pid": spid}
    else:
        ready, code = service_check(repo)
        if not ready and _console_up(port) and _can_autoconfigure(repo, port):
            autoconf = True
        if not ready and autoconf:
            ok_auto, configured = _autoconfigure_bot(repo, port)
            if ok_auto:
                actions.append("autoconfigure")
                env = service_env(repo)
                ready, code = service_check(repo)
        if not ready:
            env_now = service_env(repo)
            missing = []
            if not str(env_now.get("AIDOG_TG_ALLOWED_USERS") or "").strip():
                missing.append("AIDOG_TG_ALLOWED_USERS")
            if not str(env_now.get("MYCORE_TG_TOKEN") or "").strip():
                missing.append("MYCORE_TG_TOKEN")
            service = {"state": "pending", "reason": "bot_not_configured",
                       "missing": "allowlist" if code == 3 else "token",
                       "missing_slots": missing}
        else:
            state_dir = _state_dir(repo)
            state_dir.mkdir(parents=True, exist_ok=True)
            try:
                _spawn([python, "-m", "mycore.service"], repo, env,
                       state_dir / "activate_service.log")
                deadline = time.monotonic() + 8
                pid = None
                while time.monotonic() < deadline:
                    pid = _service_pid(repo)
                    if pid:
                        break
                    time.sleep(0.25)
                if pid:
                    service = {"state": "running", "pid": pid}
                    actions.append("service")
                else:
                    service = {"state": "stopped", "reason": "did_not_start"}
                    errors.append("service:did_not_start")
            except OSError as e:
                service = {"state": "stopped", "reason": type(e).__name__}
                errors.append(f"service:{type(e).__name__}")

    # Watchdog: generated native config; a config from another OS/runtime is
    # replaced and its old process stopped so no WSL/tmux command windows run.
    cfg = Path(repo) / "deploy" / "watchdog.mycore.local"
    wpid = _watchdog_pid(repo)
    if wpid and not _watchdog_config_ok(cfg, repo, port, python):
        _terminate_pid(wpid)
        wpid = None
        actions.append("watchdog_replaced")
    cfg, made = _watchdog_config(repo, port, python)
    if wpid:
        watchdog = {"state": "running", "pid": wpid}
    else:
        if not cfg.is_file():
            watchdog = {"state": "stopped", "reason": "config_unavailable"}
            errors.append("watchdog:config_unavailable")
        else:
            try:
                proc = _spawn(
                    [python, "-m", "mycore.watchdog",
                     "--config", str(cfg), "--execute"],
                    repo, env, Path(repo) / "data" / "mycore_watchdog.log")
                _write_pid(_watchdog_pidfile(repo), proc.pid)
                time.sleep(0.8)
                if pid_alive(proc.pid):
                    watchdog = {"state": "running", "pid": proc.pid}
                    actions.append("watchdog")
                else:
                    watchdog = {"state": "stopped", "reason": "did_not_start"}
                    errors.append("watchdog:did_not_start")
            except OSError as e:
                watchdog = {"state": "stopped", "reason": type(e).__name__}
                errors.append(f"watchdog:{type(e).__name__}")

    ok = (console["state"] == "running"
          and service["state"] in ("running", "pending")
          and watchdog["state"] == "running"
          and not errors)
    return {
        "ok": ok,
        "healthy": bool(ok and service["state"] == "running"),
        "pending": service["state"] == "pending",
        "actions": actions,
        "errors": errors,
        "console": console,
        "service": service,
        "watchdog": watchdog,
        "config_generated": bool(made),
        "autoconfigured": configured,
        "next_step": ("configure_bot" if service.get("state") == "pending"
                      else "none"),
    }


def _terminate_pid(pid: int) -> bool:
    """Ask one owned child to exit, escalating only after a grace window."""
    if not pid_alive(pid):
        return True
    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError:
        pass
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.2)
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                           capture_output=True, timeout=10, **_hidden_kwargs())
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.2)
    return not pid_alive(pid)


def restart_service(repo: Path | None = None, port: int | None = None,
                    python: str | None = None) -> dict:
    """Restart the native chat service in this folder (no tmux needed).

    Stops only the owned service PID from the folder's pidfile, then runs the
    same idempotent activation path as the one-click button. Credential-pending
    remains an honest state; a refusal to die is reported, never covered up."""
    repo = Path(repo or ROOT)
    python = python or sys.executable
    port = resolve_port(repo, port)
    with _ACTIVATE_LOCK:
        lock = _acquire_file_lock(repo)
        if lock is None:
            res = _busy_result(repo, port, python)
            res.update({"target": "service", "restarted": False})
            return res
        try:
            old = _service_pid(repo)
            if old and not _terminate_pid(old):
                cur = status(repo, port=port, python=python)
                cur.update({"ok": False, "error": "service still running",
                            "target": "service", "restarted": False})
                return cur
            res = dict(_activate_locked(repo, port, python, False))
            res["target"] = "service"
            res["restarted"] = bool(old)
            return res
        finally:
            _release_file_lock(lock)
